"""
range_loader.py
---------------
Loads and caches preflop GTO range JSON files.

Usage:
    loader = RangeLoader("data/preflop_ranges")
    entry = loader.get("BTN", "RFI", stack_depth_bb=100)
    freq  = entry.get_frequency("raise_2.5bb", "AKo")   # → 1.0
    ev    = entry.get_ev("AKo")                           # → 2.89
"""

from __future__ import annotations
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class RangeEntry:
    """
    Loaded and validated representation of one preflop scenario JSON file.
    All hand keys are normalised to canonical form (e.g. 'AKo', 'AKs', 'AA').
    """
    scenario: str
    position: str
    facing_action: str
    stack_depth_bb: int
    game_type: str
    actions: list[str]
    # ranges[action][hand] = frequency 0.0-1.0
    ranges: dict[str, dict[str, float]]
    # ev_by_hand[hand] = EV in BB
    ev_by_hand: dict[str, float]

    def get_frequency(self, action: str, hand: str) -> float:
        """
        Return the GTO frequency for a specific action + hand combo.
        Returns 0.0 if the action or hand is not found in this scenario.
        """
        hand = canonicalize_hand(hand)
        action_range = self.ranges.get(action, {})
        return action_range.get(hand, 0.0)

    def get_recommended_action(self, hand: str) -> dict[str, float]:
        """
        Return {action: frequency} for all actions for a given hand.
        Frequencies sum to ~1.0 (mixed strategies).
        """
        hand = canonicalize_hand(hand)
        result = {}
        for action in self.actions:
            freq = self.ranges.get(action, {}).get(hand, 0.0)
            if freq > 0:
                result[action] = freq
        return result

    def get_ev(self, hand: str) -> Optional[float]:
        """Return the GTO EV in BB for this hand in this scenario."""
        hand = canonicalize_hand(hand)
        return self.ev_by_hand.get(hand)

    def get_primary_action(self, hand: str) -> Optional[str]:
        """Return the highest-frequency action for this hand."""
        recs = self.get_recommended_action(hand)
        if not recs:
            return None
        return max(recs, key=recs.get)


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

class RangeLoader:
    """
    Loads preflop range JSON files from a directory tree.

    Directory structure expected:
        {base_dir}/
            cash_100bb/
                BTN_RFI.json
                BB_vs_BTN_steal.json
                ...
            cash_150bb/
                ...
            tournament/
                ...

    Files are loaded lazily and cached in memory.
    """

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self._cache: dict[str, RangeEntry] = {}
        # Build index of available scenarios on init
        self._index: dict[str, Path] = {}
        self._build_index()

    def _build_index(self) -> None:
        """
        Walk the base directory and map scenario keys to file paths.
        Key format: "{game_type}_{stack_depth}/{scenario_filename_stem}"
        e.g. "cash_100bb/BTN_RFI"
        """
        if not self.base_dir.exists():
            return
        for json_file in self.base_dir.rglob("*.json"):
            relative = json_file.relative_to(self.base_dir)
            # Key = "cash_100bb/BTN_RFI" (no .json)
            key = str(relative.with_suffix("")).replace("\\", "/")
            self._index[key.lower()] = json_file

    def get(
        self,
        position: str,
        facing_action: str,
        stack_depth_bb: int = 100,
        game_type: str = "cash",
    ) -> Optional[RangeEntry]:
        """
        Look up a range scenario by position + facing action.

        position:      "BTN", "BB", "UTG", etc.
        facing_action: "RFI", "vs_BTN_steal", "vs_UTG_3bet", etc.

        The method tries multiple filename conventions to find the right file.
        Returns None if no matching file is found.
        """
        if game_type == "cash":
            subdirs = self._cash_subdirs_by_proximity(stack_depth_bb)
        else:
            subdirs = ["tournament"]

        for subdir in subdirs:
            candidates = [
                f"{subdir}/{position}_{facing_action}",
                f"{subdir}/{position}_vs_{facing_action}",
                f"{subdir}/{position.upper()}_{facing_action.upper()}",
            ]

            for candidate in candidates:
                key = candidate.lower()
                if key in self._index:
                    return self._load_file(self._index[key])

        return None

    def get_by_scenario(self, scenario: str, game_type: str = "cash",
                        stack_depth_bb: int = 100) -> Optional[RangeEntry]:
        """
        Direct lookup by full scenario name (e.g. 'BTN_RFI', 'BB_vs_BTN_steal').
        """
        if game_type == "cash":
            subdirs = self._cash_subdirs_by_proximity(stack_depth_bb)
        else:
            subdirs = ["tournament"]

        for subdir in subdirs:
            key = f"{subdir}/{scenario}".lower()
            if key in self._index:
                return self._load_file(self._index[key])
        return None

    def list_scenarios(self, game_type: str = "cash", stack_depth_bb: int = 100) -> list[str]:
        """List all available scenario names for a given game type and stack depth."""
        prefix = f"cash_{stack_depth_bb}bb/" if game_type == "cash" else "tournament/"
        return [
            k.split("/", 1)[1]
            for k in self._index
            if k.startswith(prefix.lower())
        ]

    def _load_file(self, path: Path) -> Optional[RangeEntry]:
        cache_key = str(path)
        if cache_key in self._cache:
            return self._cache[cache_key]

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"[RangeLoader] Failed to load {path}: {e}")
            return None

        meta = data.get("meta", {})

        # Normalise all hand keys in ranges and ev_by_hand
        ranges = {}
        for action, action_data in data.get("ranges", {}).items():
            if isinstance(action_data, dict) and "hands" in action_data:
                hands = action_data["hands"]
            elif isinstance(action_data, dict):
                hands = action_data
            else:
                hands = {}
            ranges[action] = {canonicalize_hand(h): float(v) for h, v in hands.items()}

        ev_by_hand = {
            canonicalize_hand(h): float(v)
            for h, v in data.get("ev_by_hand", {}).items()
        }

        entry = RangeEntry(
            scenario=meta.get("scenario", path.stem),
            position=meta.get("position", ""),
            facing_action=meta.get("facing_action", ""),
            stack_depth_bb=int(meta.get("stack_depth_bb", 100)),
            game_type=meta.get("game_type", "cash"),
            actions=data.get("actions", list(ranges.keys())),
            ranges=ranges,
            ev_by_hand=ev_by_hand,
        )
        self._cache[cache_key] = entry
        return entry

    def clear_cache(self) -> None:
        self._cache.clear()

    def _cash_subdirs_by_proximity(self, stack_depth_bb: int) -> list[str]:
        depths: set[int] = set()
        for key in self._index.keys():
            m = re.match(r"cash_(\d+)bb/", key)
            if m:
                depths.add(int(m.group(1)))

        if not depths:
            return [f"cash_{stack_depth_bb}bb"]

        ordered = sorted(depths, key=lambda d: abs(d - stack_depth_bb))
        return [f"cash_{d}bb" for d in ordered]


# ---------------------------------------------------------------------------
# Hand canonicalisation
# ---------------------------------------------------------------------------

RANK_ORDER = "23456789TJQKA"

def canonicalize_hand(hand: str) -> str:
    """
    Normalise a hand string to canonical two-card notation.

    Accepts:
        "AhKd" (hole cards) → "AKo"
        "AcKc"              → "AKs"
        "AK"                → "AKo" (assumes offsuit if no suit info)
        "AKs", "AKo"        → unchanged
        "AA", "KK"          → unchanged (pairs)

    Rules:
        - Higher rank first (K > J, so KJ not JK)
        - Pairs: "AA", "KK"
        - Suited/offsuit suffix: 's' or 'o'
        - If suit information is absent, offsuit is assumed
    """
    hand = hand.strip()

    # Already in canonical form (e.g. "AKo", "AKs", "AA")
    if len(hand) == 3 and hand[2] in ("s", "o"):
        r1, r2 = hand[0].upper(), hand[1].upper()
        return _canonical_two(r1, r2) + hand[2]
    if len(hand) == 2 and hand[0].upper() == hand[1].upper():
        return hand[0].upper() * 2  # pair

    # Four-char form with suits: "AhKd", "AcKc"
    if len(hand) == 4 and hand[1].lower() in "hsdc" and hand[3].lower() in "hsdc":
        r1 = hand[0].upper()
        s1 = hand[1].lower()
        r2 = hand[2].upper()
        s2 = hand[3].lower()
        suited = "s" if s1 == s2 else "o"
        if r1 == r2:
            return r1 * 2
        return _canonical_two(r1, r2) + suited

    # Two-char no-suit: assume offsuit
    if len(hand) == 2:
        r1, r2 = hand[0].upper(), hand[1].upper()
        if r1 == r2:
            return r1 * 2
        return _canonical_two(r1, r2) + "o"

    return hand  # fallback: return as-is


def _canonical_two(r1: str, r2: str) -> str:
    """Return higher rank first."""
    if RANK_ORDER.index(r1) >= RANK_ORDER.index(r2):
        return r1 + r2
    return r2 + r1
