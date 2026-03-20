"""
preflop_engine.py
-----------------
Compares the hero's preflop action against the GTO range and
produces a PreflopAnalysis result.

Scenario detection logic
------------------------
The engine infers the correct range scenario from the hand's
preflop action sequence:

1. Count how many raises have occurred before the hero acts.
   0 raises → hero is the first aggressor → "RFI"
   1 raise  → hero faces an open → either call/3bet ("vs_{opener}_steal")
              or hero is the opener and someone 3-bet them
   2 raises → 4-bet spot
   etc.

2. Map hero's position + facing_action → scenario filename.

GTO deviation severity
----------------------
    EV loss < 0.10bb   → MINOR    (mixed strategy, both actions close)
    0.10bb – 0.50bb    → MODERATE
    0.50bb – 2.00bb    → MAJOR
    > 2.00bb           → CRITICAL
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from ..parser.models import (
    ActionType, ParsedHand, Position, StreetAction, StreetData,
)
from .range_loader import RangeEntry, RangeLoader, canonicalize_hand


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------

class DeviationSeverity(str, Enum):
    NONE     = "none"
    MINOR    = "minor"       # EV loss < 0.10bb
    MODERATE = "moderate"    # 0.10 – 0.50bb
    MAJOR    = "major"       # 0.50 – 2.00bb
    CRITICAL = "critical"    # > 2.00bb


@dataclass
class PreflopAnalysis:
    """
    Result of analysing one preflop decision point by hero.
    Attached to a specific hand_id + action.
    """
    hand_id: str
    street: str = "preflop"

    # What hero actually did
    hero_position: str = ""
    hero_hand: str = ""          # Canonical, e.g. "AKo"
    hero_action: str = ""        # e.g. "raises" / "folds" / "calls"
    hero_action_normalised: str = "" # Maps to range action key, e.g. "raise_2.5bb"
    hero_amount_bb: float = 0.0

    # Scenario matched
    scenario: str = ""           # e.g. "BTN_RFI"
    scenario_found: bool = False

    # GTO recommendation
    gto_actions: dict[str, float] = field(default_factory=dict)  # {action: freq}
    gto_primary_action: str = ""
    gto_ev: Optional[float] = None
    hero_ev: Optional[float] = None    # GTO EV of the action hero took

    # Deviation
    is_deviation: bool = False
    ev_loss_bb: float = 0.0
    severity: DeviationSeverity = DeviationSeverity.NONE
    note: str = ""                     # Human-readable explanation


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class PreflopEngine:
    """
    Analyses hero's preflop decisions against GTO ranges.

    Usage:
        engine = PreflopEngine(RangeLoader("data/preflop_ranges"), hero_name="Hero")
        analyses = engine.analyse_hand(parsed_hand)
    """

    # EV loss thresholds in BB
    _SEVERITY_THRESHOLDS = [
        (0.10, DeviationSeverity.MINOR),
        (0.50, DeviationSeverity.MODERATE),
        (2.00, DeviationSeverity.MAJOR),
    ]

    def __init__(self, range_loader: RangeLoader, hero_name: str):
        self.loader = range_loader
        self.hero_name = hero_name

    def analyse_hand(self, hand: ParsedHand) -> list[PreflopAnalysis]:
        """
        Analyse all hero preflop actions in a hand.
        A hand typically has exactly one hero preflop action (their decision
        in the action sequence), but can have more in multi-street scenarios
        (e.g. hero opens, gets 3-bet, decides again).
        """
        if not hand.preflop:
            return []

        hero_seat = hand.hero_seat
        if hero_seat is None or not hero_seat.hole_cards:
            return []

        hero_player_name = hero_seat.player_name
        hero_hand = canonicalize_hand("".join(hero_seat.hole_cards))
        hero_position = hero_seat.position.value
        player_positions = {
            seat.player_name: seat.position.value
            for seat in hand.seats
        }
        stack_depth_bb = int(min(hero_seat.stack_bb, 200))  # cap at 200bb for lookup
        stack_depth_bb = _snap_to_nearest_depth(stack_depth_bb)

        results: list[PreflopAnalysis] = []
        action_history: list[StreetAction] = []

        for action in hand.preflop.actions:
            if action.action_type in (
                ActionType.POST_SB, ActionType.POST_BB,
                ActionType.POST_ANTE, ActionType.POST_STRADDLE,
            ):
                continue

            if action.player_name == hero_player_name:
                analysis = self._analyse_action(
                    hand_id=hand.hand_id,
                    hero_name=hero_player_name,
                    hero_hand=hero_hand,
                    hero_position=hero_position,
                    hero_action=action,
                    action_history=action_history,
                    player_positions=player_positions,
                    game_type=hand.game_type.value,
                    stack_depth_bb=stack_depth_bb,
                )
                results.append(analysis)

            action_history.append(action)

        return results

    # ------------------------------------------------------------------
    # Core analysis
    # ------------------------------------------------------------------

    def _analyse_action(
        self,
        hand_id: str,
        hero_name: str,
        hero_hand: str,
        hero_position: str,
        hero_action: StreetAction,
        action_history: list[StreetAction],
        player_positions: dict[str, str],
        game_type: str,
        stack_depth_bb: int,
    ) -> PreflopAnalysis:

        analysis = PreflopAnalysis(
            hand_id=hand_id,
            hero_position=hero_position,
            hero_hand=hero_hand,
            hero_action=hero_action.action_type.value,
            hero_amount_bb=hero_action.amount_bb,
        )

        # Determine scenario
        scenario_name = _detect_scenario(
            hero_name=hero_name,
            hero_position=hero_position,
            action_history=action_history,
            player_positions=player_positions,
        )
        analysis.scenario = scenario_name

        # Load range
        entry = self.loader.get_by_scenario(
            scenario_name,
            game_type=game_type,
            stack_depth_bb=stack_depth_bb,
        )

        if entry is None:
            analysis.note = f"No range data found for scenario '{scenario_name}'"
            return analysis

        analysis.scenario_found = True

        # GTO recommendation
        gto_actions = entry.get_recommended_action(hero_hand)
        analysis.gto_actions = gto_actions
        analysis.gto_primary_action = entry.get_primary_action(hero_hand) or ""
        analysis.gto_ev = entry.get_ev(hero_hand)

        if not gto_actions:
            analysis.note = f"Hand '{hero_hand}' not found in scenario '{scenario_name}'"
            return analysis

        # Map hero's raw action to a range action key
        hero_action_key = _map_action_to_range_key(
            hero_action, entry.actions, action_history
        )
        analysis.hero_action_normalised = hero_action_key

        # Hero EV = GTO EV (adjusted later when surrogate/solver per-action EVs are wired in).
        analysis.hero_ev = analysis.gto_ev  # Base: if pure GTO, EV is unchanged

        # Compute EV loss — runs regardless of whether ev_by_hand covers this hand
        hero_freq = entry.get_frequency(hero_action_key, hero_hand)
        ev_loss = _estimate_ev_loss(hero_action_key, hero_hand, entry)
        analysis.ev_loss_bb = round(ev_loss, 3)
        # Zero-frequency action = always a deviation (pure error), even when
        # the hand's base EV is so small it doesn't cross the numeric threshold
        analysis.is_deviation = (hero_freq == 0.0) or (ev_loss > 0.05)
        # Force at least MINOR severity for zero-frequency raises so the DB
        # query (which filters on severity) picks them up correctly
        if analysis.is_deviation and ev_loss <= 0.05:
            analysis.severity = DeviationSeverity.MINOR
        else:
            analysis.severity = _classify_severity(ev_loss, self._SEVERITY_THRESHOLDS)

        # Build human-readable note
        analysis.note = _build_note(analysis, gto_actions, hero_action_key)

        return analysis


# ---------------------------------------------------------------------------
# Scenario detection
# ---------------------------------------------------------------------------

def _detect_scenario(
    hero_name: str,
    hero_position: str,
    action_history: list[StreetAction],
    player_positions: dict[str, str],
) -> str:
    """
    Infer the preflop scenario name from what has happened before hero acts.

    Returns a scenario name that matches a range file, e.g.:
        "BTN_RFI", "BB_vs_BTN_steal", "BTN_vs_UTG_3bet"
    """
    pos = _normalise_position_key(hero_position)

    # Filter to meaningful aggression (not blind posts)
    aggressive = [
        a for a in action_history
        if a.action_type in (ActionType.RAISE, ActionType.BET, ActionType.ALL_IN)
    ]

    if not aggressive:
        # No one has raised yet — hero is first to act aggressively
        return f"{pos}_RFI"

    if len(aggressive) == 1:
        # One raise before hero → hero facing an open
        opener_action = aggressive[0]
        opener_pos = _infer_position_from_name(opener_action.player_name, player_positions)
        if opener_pos:
            return f"{pos}_vs_{opener_pos}_steal"
        return f"{pos}_vs_open"

    if len(aggressive) == 2:
        # Two raises → facing a 3-bet
        original_opener = aggressive[0]
        threebettor = aggressive[1]

        # If hero was the original opener, they are now facing the 3-bettor.
        if original_opener.player_name == hero_name:
            threebettor_pos = _infer_position_from_name(
                threebettor.player_name, player_positions
            )
            if threebettor_pos:
                return f"{pos}_vs_{threebettor_pos}_3bet"
            return f"{pos}_vs_3bet"

        opener_pos = _infer_position_from_name(
            original_opener.player_name, player_positions
        )
        if opener_pos:
            return f"{pos}_vs_{opener_pos}_3bet"
        return f"{pos}_vs_3bet"

    # 4-bet+
    last_raiser_pos = _infer_position_from_name(
        aggressive[-1].player_name, player_positions
    )
    if last_raiser_pos:
        return f"{pos}_vs_{last_raiser_pos}_4bet"
    return f"{pos}_vs_4bet"


def _infer_position_from_name(
    player_name: str,
    player_positions: dict[str, str],
) -> Optional[str]:
    raw_pos = player_positions.get(player_name)
    if not raw_pos:
        return None

    pos = _normalise_position_key(raw_pos)
    return None if pos == "UNKNOWN" else pos


def _normalise_position_key(position: str) -> str:
    return position.upper().replace("+", "")


# ---------------------------------------------------------------------------
# Action mapping
# ---------------------------------------------------------------------------

def _map_action_to_range_key(
    action: StreetAction,
    available_actions: list[str],
    action_history: list[StreetAction],
) -> str:
    """
    Map a parsed StreetAction to the closest key in the range's action list.

    Range keys look like: "raise_2.5bb", "raise_3bb", "call", "fold", "3bet", "4bet"
    We match by action type first, then by size if multiple raise options exist.
    """
    atype = action.action_type

    if atype == ActionType.FOLD:
        return next((a for a in available_actions if "fold" in a), "fold")

    if atype == ActionType.CALL:
        return next((a for a in available_actions if "call" in a), "call")

    if atype in (ActionType.RAISE, ActionType.BET, ActionType.ALL_IN):
        # Find all raise-type keys
        raise_keys = [a for a in available_actions if any(
            kw in a for kw in ("raise", "bet", "3bet", "4bet", "allin", "jam")
        )]
        if not raise_keys:
            return "raise"
        if len(raise_keys) == 1:
            return raise_keys[0]

        # Multiple raise sizes — match by amount_bb
        amount = action.raise_to_bb or action.amount_bb
        return _closest_raise_key(raise_keys, amount)

    return action.action_type.value


def _closest_raise_key(keys: list[str], amount_bb: float) -> str:
    """
    From a list like ["raise_2bb", "raise_2.5bb", "raise_3bb"],
    return the one whose size is closest to amount_bb.
    """
    best_key = keys[0]
    best_diff = float("inf")
    for key in keys:
        # Extract numeric part from key (e.g. "raise_2.5bb" → 2.5)
        import re
        m = re.search(r"([\d.]+)", key)
        if m:
            size = float(m.group(1))
            diff = abs(size - amount_bb)
            if diff < best_diff:
                best_diff = diff
                best_key = key
    return best_key


# ---------------------------------------------------------------------------
# EV loss estimation
# ---------------------------------------------------------------------------

def _estimate_ev_loss(
    hero_action_key: str,
    hero_hand: str,
    entry: RangeEntry,
) -> float:
    """
    Estimate how many BBs the hero lost by their action choice.

    This is a heuristic approximation used until the surrogate model is ready:
      - If the hero chose the highest-frequency (primary) GTO action → 0 loss
      - If the hero took a mixed action (e.g. 30% frequency) → small loss
      - If the hero took a pure mistake (0% frequency) → larger loss

    The formula: ev_loss ≈ EV_best × (1 - frequency_of_hero_action)
    Capped to avoid extreme values from small EV hands.

    A proper implementation will replace this with solver/surrogate output.
    """
    hero_freq = entry.get_frequency(hero_action_key, hero_hand)
    best_ev = entry.get_ev(hero_hand)

    if best_ev is None:
        return 0.0

    # No mistake if hero took a frequent action
    if hero_freq >= 0.90:
        return 0.0

    # Partial mistake proportional to how far from GTO frequency
    # We scale by abs(EV) so mistakes in big-EV hands hurt more
    ev_magnitude = abs(best_ev)
    loss = ev_magnitude * (1.0 - hero_freq) * 0.3   # 0.3 damping factor
    return round(min(loss, 5.0), 3)                   # cap at 5bb


# ---------------------------------------------------------------------------
# Severity classification
# ---------------------------------------------------------------------------

def _classify_severity(
    ev_loss: float,
    thresholds: list[tuple[float, DeviationSeverity]],
) -> DeviationSeverity:
    if ev_loss <= 0.05:
        return DeviationSeverity.NONE
    for threshold, severity in thresholds:
        if ev_loss < threshold:
            return severity
    return DeviationSeverity.CRITICAL


# ---------------------------------------------------------------------------
# Human-readable notes
# ---------------------------------------------------------------------------

def _build_note(
    analysis: PreflopAnalysis,
    gto_actions: dict[str, float],
    hero_action_key: str,
) -> str:
    if not analysis.scenario_found:
        return analysis.note
    if not analysis.is_deviation:
        freq = gto_actions.get(hero_action_key, 0.0)
        return f"GTO play ({hero_action_key}, {freq:.0%} frequency)"

    # Build deviation note
    primary = analysis.gto_primary_action
    primary_freq = gto_actions.get(primary, 0.0)
    hero_freq = gto_actions.get(hero_action_key, 0.0)
    ev_loss = analysis.ev_loss_bb

    if hero_freq == 0.0:
        note = (f"Pure error: {analysis.hero_hand} should never {hero_action_key} here. "
                f"GTO: {primary} ({primary_freq:.0%}). "
                f"Est. EV loss: {ev_loss:.2f}bb.")
    else:
        note = (f"Frequency deviation: {analysis.hero_hand} should {hero_action_key} "
                f"only {hero_freq:.0%} of the time. "
                f"Primary GTO action: {primary} ({primary_freq:.0%}). "
                f"Est. EV loss: {ev_loss:.2f}bb.")
    return note


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_STANDARD_DEPTHS = [50, 75, 100, 125, 150, 200]

def _snap_to_nearest_depth(stack_bb: int) -> int:
    """Snap stack depth to the nearest available range file depth."""
    return min(_STANDARD_DEPTHS, key=lambda d: abs(d - stack_bb))
