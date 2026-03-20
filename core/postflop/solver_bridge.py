"""
solver_bridge.py
----------------
Mode A postflop engine: interfaces with TexasSolver via subprocess.

TexasSolver CLI reference
-------------------------
TexasSolver accepts commands on stdin (interactive mode) or via a script file.
The key commands for a postflop solve are:

    set_board    Qh 7d 2c
    set_range_ip AA:1,KK:1,AKs:0.9,...   (in-position player range)
    set_range_oop AA:1,KK:1,...           (out-of-position player range)
    set_pot      0 15 200                  (oop_invest ip_invest effective_stack)
    set_bet_sizes b33,b50,b100,allin       (bet sizes as % of pot)
    set_raise_sizes 2.5x,3x,allin
    set_turn_sizes ...
    set_river_sizes ...
    build_tree
    solve
    show_node r:0                         (root node)
    show_node r:0:c:b50                   (after check-bet 50%)
    dump_node r:0 results.txt

Remote mode: commands are identical but sent over SSH via subprocess.
The solver binary path and optional remote host are set in config.

Output format
-------------
TexasSolver's `show_node` response (stdout) looks like:

    Node: IP Bet
    Total combinations: 1326
    EV: OOP=8.24 IP=6.76
    Strategy:
    AhKh:check:0.12 AhKh:bet50:0.88
    AhKd:check:0.21 AhKd:bet50:0.79
    ...

We parse this into a PostflopSolution.
"""

from __future__ import annotations
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .engine_interface import (
    PostflopEngineInterface, PostflopState, PostflopSolution,
)
from ..preflop.range_loader import canonicalize_hand


# ---------------------------------------------------------------------------
# TexasSolver script builder
# ---------------------------------------------------------------------------

class TexasSolverScript:
    """
    Builds the command sequence sent to TexasSolver for a given PostflopState.

    All monetary values are expressed in chips (not BB) because TexasSolver
    works in absolute amounts. The script is returned as a single string with
    newline-separated commands.
    """

    # Default bet-sizing trees — conservative set that solves quickly
    _DEFAULT_BET_SIZES = {
        "flop":  ["33", "50", "75", "100", "allin"],
        "turn":  ["33", "50", "75", "100", "allin"],
        "river": ["33", "50", "75", "100", "allin"],
    }
    _DEFAULT_RAISE_SIZES = ["2.5x", "3x", "allin"]

    def __init__(
        self,
        bet_sizes: Optional[dict] = None,
        raise_sizes: Optional[list] = None,
        accuracy: float = 0.5,          # Stop when EV diff < accuracy (chips)
        max_iterations: int = 500,
        threads: int = 4,
    ):
        self.bet_sizes = bet_sizes or self._DEFAULT_BET_SIZES
        self.raise_sizes = raise_sizes or self._DEFAULT_RAISE_SIZES
        self.accuracy = accuracy
        self.max_iterations = max_iterations
        self.threads = threads

    def build(self, state: PostflopState) -> str:
        """
        Convert a PostflopState into a TexasSolver command script.
        Returns the full script as a string.
        """
        lines: list[str] = []

        # --- Board ---
        board = state.board
        if not board:
            raise ValueError("PostflopState must have at least a flop board")
        lines.append(f"set_board {' '.join(board)}")

        # --- Ranges ---
        ip_range, oop_range = self._build_ranges(state)
        lines.append(f"set_range_ip {ip_range}")
        lines.append(f"set_range_oop {oop_range}")

        # --- Pot & stacks ---
        # TexasSolver pot format: "oop_invest ip_invest effective_stack"
        # Both players start with 0 invested (pot already accumulated)
        eff_stack_chips = int(state.hero_stack_bb * state.pot_bb)  # rough — see note
        # NOTE: proper conversion requires storing actual chip amounts on
        # PostflopState. For now we use pot_bb as a proxy multiplied by BB.
        # This will be fixed when the parser feeds real chip values.
        lines.append(
            f"set_pot {int(state.pot_bb)} {int(state.pot_bb)} "
            f"{int(state.hero_stack_bb)}"
        )

        # --- Bet/raise sizes ---
        street = state.street.lower()
        b_sizes = ",".join(self.bet_sizes.get(street, self.bet_sizes["flop"]))
        r_sizes = ",".join(self.raise_sizes)
        lines.append(f"set_bet_sizes {b_sizes}")
        lines.append(f"set_raise_sizes {r_sizes}")

        # --- Solver config ---
        lines.append(f"set_accuracy {self.accuracy}")
        lines.append(f"set_max_iteration {self.max_iterations}")
        lines.append(f"set_threads {self.threads}")

        # --- Build tree and solve ---
        lines.append("build_tree")
        lines.append("solve")

        # --- Query hero's spot ---
        node_path = self._build_node_path(state)
        lines.append(f"show_node {node_path}")
        lines.append("quit")

        return "\n".join(lines) + "\n"

    def _build_ranges(self, state: PostflopState) -> tuple[str, str]:
        """
        Return (ip_range_str, oop_range_str) for TexasSolver.
        Each is a comma-separated list of "hand:frequency" pairs.

        If full ranges are available on the state, use them; otherwise fall
        back to a reasonable default (all hands at frequency 1.0).
        """
        if state.hero_range:
            hero_str = _range_dict_to_str(state.hero_range)
        else:
            hero_str = "AA:1,KK:1,QQ:1,JJ:1,TT:1,99:1,88:1,77:1,66:1,55:1,44:1,33:1,22:1,AKs:1,AQs:1,AJs:1,ATs:1,A9s:1,A8s:1,A7s:1,A6s:1,A5s:1,A4s:1,A3s:1,A2s:1,AKo:1,AQo:1,AJo:1,ATo:1,A9o:1,KQs:1,KJs:1,KTs:1,K9s:1,KQo:1,KJo:1,QJs:1,QTs:1,JTs:1,T9s:1,98s:1,87s:1,76s:1,65s:1,54s:1"

        if state.villain_range:
            villain_str = _range_dict_to_str(state.villain_range)
        else:
            villain_str = hero_str  # symmetric default

        # IP/OOP assignment based on position
        ip_positions = {"BTN", "CO", "HJ", "UTG", "UTG+1", "MP"}
        if state.hero_position in ip_positions:
            return hero_str, villain_str
        else:  # BB/SB = OOP
            return villain_str, hero_str

    def _build_node_path(self, state: PostflopState) -> str:
        """
        Reconstruct the TexasSolver node path from the action sequence.
        Root is 'r:0'. Each action appends a token:
            c  = check
            b{pct} = bet (e.g. b50 = 50% pot bet)
            r{pct} = raise
            f  = fold
        """
        path = "r:0"
        for action in state.action_sequence:
            act = action.get("action", "")
            size = action.get("size_bb", 0)
            pot = action.get("pot_bb", state.pot_bb)

            if act == "check":
                path += ":c"
            elif act == "fold":
                path += ":f"
            elif act in ("bet", "raise") and pot > 0:
                pct = int(round(size / pot * 100))
                prefix = "b" if act == "bet" else "r"
                path += f":{prefix}{pct}"
            elif act == "call":
                path += ":c"  # TexasSolver uses 'c' for both check and call

        return path


# ---------------------------------------------------------------------------
# Output parser
# ---------------------------------------------------------------------------

@dataclass
class SolverNodeResult:
    """Parsed result from a TexasSolver `show_node` response."""
    node_path: str
    ev_oop: float = 0.0
    ev_ip: float = 0.0
    # strategy[hand] = {action: frequency}
    strategy: dict[str, dict[str, float]] = None

    def __post_init__(self):
        if self.strategy is None:
            self.strategy = {}


def parse_solver_output(raw: str, state: PostflopState) -> Optional[SolverNodeResult]:
    """
    Parse TexasSolver stdout from a `show_node` command into a SolverNodeResult.

    Expected format (each hand on one line):
        AhKh:check:0.12 AhKh:bet50:0.88
        AhKd:check:0.21 AhKd:bet50:0.79
    """
    result = SolverNodeResult(node_path=state.action_sequence[-1].get("action", "root")
                              if state.action_sequence else "root")

    # Parse EV line: "EV: OOP=8.24 IP=6.76"
    ev_match = re.search(r"EV:\s*OOP=([\d.]+)\s+IP=([\d.]+)", raw)
    if ev_match:
        result.ev_oop = float(ev_match.group(1))
        result.ev_ip = float(ev_match.group(2))

    # Parse strategy lines: "AhKh:check:0.12 AhKh:bet50:0.88"
    # Pattern: HAND:ACTION:FREQ (repeated, space-separated)
    strategy_pattern = re.compile(
        r"([2-9TJQKA][hsdc][2-9TJQKA][hsdc]):(\w+):([\d.]+)"
    )
    for match in strategy_pattern.finditer(raw):
        hand_4card = match.group(1)   # e.g. "AhKh"
        action = match.group(2)       # e.g. "check", "bet50"
        freq = float(match.group(3))

        hand_canonical = canonicalize_hand(hand_4card)
        if hand_canonical not in result.strategy:
            result.strategy[hand_canonical] = {}
        result.strategy[hand_canonical][action] = freq

    return result


def solver_result_to_solution(
    node_result: SolverNodeResult,
    state: PostflopState,
    engine_name: str = "solver_bridge",
) -> PostflopSolution:
    """
    Convert a SolverNodeResult into the PostflopSolution format
    that the UI and deviation log consume.
    """
    hero_hand = canonicalize_hand("".join(state.hero_hand))
    hero_strategy = node_result.strategy.get(hero_hand, {})

    # Sort actions by frequency, highest first
    recommended_actions = [
        {"action": action, "frequency": freq, "ev": None}
        for action, freq in sorted(hero_strategy.items(), key=lambda x: x[1], reverse=True)
    ]

    # Determine hero's actual action from action_sequence
    hero_action_taken = ""
    if state.action_sequence:
        last = state.action_sequence[-1]
        if last.get("actor") == state.hero_position:
            hero_action_taken = last.get("action", "")

    # EV based on position
    ip_positions = {"BTN", "CO", "HJ", "UTG", "UTG+1", "MP"}
    optimal_ev = (node_result.ev_ip if state.hero_position in ip_positions
                  else node_result.ev_oop)

    # Hero EV: best action × its frequency (approximation until per-action EV is queried)
    hero_freq = hero_strategy.get(hero_action_taken, 0.0)
    best_action = recommended_actions[0]["action"] if recommended_actions else ""
    best_freq = hero_strategy.get(best_action, 0.0)
    hero_ev = optimal_ev * (hero_freq / best_freq) if best_freq > 0 else 0.0
    ev_loss = max(0.0, round(optimal_ev - hero_ev, 3))

    return PostflopSolution(
        hand_id=state.hand_id,
        street=state.street,
        recommended_actions=recommended_actions,
        hero_action_taken=hero_action_taken,
        hero_ev=round(hero_ev, 3),
        optimal_ev=round(optimal_ev, 3),
        ev_loss=ev_loss,
        engine_used=engine_name,
        confidence=None,
        raw_output=None,
    )


# ---------------------------------------------------------------------------
# SolverBridge implementation
# ---------------------------------------------------------------------------

class SolverBridge(PostflopEngineInterface):
    """
    Mode A: Shells out to TexasSolver binary (local or remote via SSH).

    Config keys:
        solver_path   Path to the texas_solver binary.
                      Default: "./bin/texas_solver"
        remote_host   Optional SSH host for remote solver.
                      e.g. "192.168.1.50"
        remote_user   SSH username. Default: "solver"
        timeout       Max seconds to wait for solve. Default: 120
        accuracy      Solver convergence target. Default: 0.5
        max_iterations  Default: 500
        threads       CPU threads. Default: 4
    """

    def __init__(self, config: Optional[dict] = None):
        cfg = config or {}
        self.solver_path = cfg.get("solver_path", "./bin/texas_solver")
        self.remote_host = cfg.get("remote_host")
        self.remote_user = cfg.get("remote_user", "solver")
        self.timeout = cfg.get("timeout_seconds", 120)
        self._script_builder = TexasSolverScript(
            accuracy=cfg.get("accuracy", 0.5),
            max_iterations=cfg.get("max_iterations", 500),
            threads=cfg.get("threads", 4),
        )

    def get_engine_name(self) -> str:
        return "solver_bridge"

    def is_available(self) -> bool:
        """
        Check if the solver binary is reachable.
        For remote: attempts SSH connection with short timeout.
        For local: checks if the binary exists and is executable.
        """
        try:
            if self.remote_host:
                result = subprocess.run(
                    ["ssh", "-o", "ConnectTimeout=3",
                     f"{self.remote_user}@{self.remote_host}",
                     f"{self.solver_path} --version"],
                    capture_output=True, timeout=8,
                )
                return result.returncode == 0
            else:
                path = Path(self.solver_path)
                return path.exists() and path.stat().st_mode & 0o111
        except Exception:
            return False

    def solve(self, state: PostflopState) -> PostflopSolution:
        """
        Build a TexasSolver script for the given state, run it,
        parse the output, and return a PostflopSolution.
        """
        script = self._script_builder.build(state)

        try:
            raw_output = self._run_solver(script)
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                f"TexasSolver timed out after {self.timeout}s. "
                "Consider increasing timeout or reducing tree complexity."
            )
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"TexasSolver failed (exit {e.returncode}): {e.stderr}")

        node_result = parse_solver_output(raw_output, state)
        if node_result is None:
            raise RuntimeError("Failed to parse TexasSolver output")

        return solver_result_to_solution(node_result, state, self.get_engine_name())

    def _run_solver(self, script: str) -> str:
        """
        Execute the solver script and return its stdout.

        Two modes:
          Local:  pipe script to solver via stdin
          Remote: write script to temp file, scp to remote, run via ssh
        """
        if self.remote_host:
            return self._run_remote(script)
        return self._run_local(script)

    def _run_local(self, script: str) -> str:
        result = subprocess.run(
            [self.solver_path],
            input=script,
            capture_output=True,
            text=True,
            timeout=self.timeout,
        )
        if result.returncode != 0:
            raise subprocess.CalledProcessError(
                result.returncode, self.solver_path, stderr=result.stderr
            )
        return result.stdout

    def _run_remote(self, script: str) -> str:
        """
        SSH-based remote execution:
          1. Write script to a local temp file
          2. SCP the temp file to the remote machine
          3. Run the solver on the remote machine pointing at the temp file
          4. Return stdout

        The remote machine must have TexasSolver installed at solver_path
        and the SSH key must be configured for passwordless login.
        """
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, prefix="gto_script_"
        ) as tmp:
            tmp.write(script)
            local_script_path = tmp.name

        remote_script_path = f"/tmp/gto_script_{Path(local_script_path).stem}.txt"

        try:
            # Step 1: SCP script to remote
            subprocess.run(
                ["scp", "-o", "ConnectTimeout=5",
                 local_script_path,
                 f"{self.remote_user}@{self.remote_host}:{remote_script_path}"],
                check=True, capture_output=True, timeout=15,
            )

            # Step 2: Execute solver on remote
            result = subprocess.run(
                ["ssh", f"{self.remote_user}@{self.remote_host}",
                 f"{self.solver_path} < {remote_script_path}"],
                capture_output=True, text=True, timeout=self.timeout,
            )

            # Step 3: Cleanup remote file (best-effort)
            subprocess.run(
                ["ssh", f"{self.remote_user}@{self.remote_host}",
                 f"rm -f {remote_script_path}"],
                capture_output=True, timeout=5,
            )

            if result.returncode != 0:
                raise subprocess.CalledProcessError(
                    result.returncode, "ssh solver", stderr=result.stderr
                )
            return result.stdout

        finally:
            Path(local_script_path).unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _range_dict_to_str(range_dict: dict[str, float]) -> str:
    """
    Convert a {hand: frequency} dict to TexasSolver range string.
    e.g. {"AA": 1.0, "KK": 0.5} → "AA:1,KK:0.5"
    Only includes hands with frequency > 0.
    """
    parts = [f"{hand}:{freq}" for hand, freq in range_dict.items() if freq > 0]
    return ",".join(parts)
