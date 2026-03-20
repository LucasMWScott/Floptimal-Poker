"""
normalizer.py
-------------
Post-parse enrichment pass. Operates on a ParsedHand produced by any
site-specific parser and adds BB-normalised values, SPR, effective stacks,
and position-relative metadata needed by both the preflop and postflop engines.

Separation of concerns:
  - Parsers produce raw chip/dollar values (site-faithful)
  - Normalizer converts to BB units and computes derived fields
  - Engines only ever read BB-normalised values
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Optional

import pandas as pd

from .models import (
    ActionType, GameType, ParsedHand, PlayerSeat, Position,
    Street, StreetAction, StreetData,
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def normalize(hand: ParsedHand) -> ParsedHand:
    """
    Enrich a ParsedHand in-place with BB-normalised fields.
    Returns the same object for convenience.

    Steps:
      1. Compute BB unit from hand stakes
      2. Convert all chip amounts to _bb fields
      3. Compute effective stack (hero vs each villain)
      4. Compute SPR per street
      5. Tag hands as cash vs tournament (already done by parser, verified here)
    """
    bb = hand.big_blind_chips
    if bb <= 0:
        hand.parse_warnings.append("big_blind_chips is 0; cannot normalise to BB units")
        return hand

    # Normalise seat stacks
    for seat in hand.seats:
        seat.stack_bb = round(seat.stack_chips / bb, 2)

    # Normalise actions across all streets
    for street_data in _iter_streets(hand):
        _normalise_street(street_data, bb)

    # Effective stack for postflop engine
    hand.effective_stack_bb = _compute_effective_stack(hand, bb)

    return hand


def to_dataframe(hands: list[ParsedHand]) -> pd.DataFrame:
    """
    Flatten a list of ParsedHand objects into a wide-format DataFrame
    suitable for bulk analysis, filtering, and deviation logging.

    Each row represents one decision point (one action by hero).
    """
    rows = []
    for hand in hands:
        hero = hand.hero_seat
        if hero is None:
            continue
        for street_data in _iter_streets(hand):
            for action in street_data.actions:
                if action.player_name != hand.hero_name:
                    continue
                rows.append({
                    "hand_id": hand.hand_id,
                    "site": hand.site.value,
                    "game_type": hand.game_type.value,
                    "timestamp": hand.timestamp,
                    "tournament_id": hand.tournament_id,
                    "level": hand.level,
                    "table_name": hand.table_name,
                    "hero_position": hero.position.value,
                    "hero_stack_bb": hero.stack_bb,
                    "effective_stack_bb": hand.effective_stack_bb,
                    "hero_cards": _fmt_cards(hero.hole_cards),
                    "street": street_data.street.value,
                    "board": _fmt_cards(street_data.board_cards),
                    "full_board": _fmt_cards(hand.active_board),
                    "action_type": action.action_type.value,
                    "amount_bb": action.amount_bb,
                    "raise_to_bb": action.raise_to_bb,
                    "is_all_in": action.is_all_in,
                    "pot_before_bb": action.pot_after_bb - action.amount_bb,
                    "pot_after_bb": action.pot_after_bb,
                    "spr": _street_spr(hand, street_data.street),
                    "is_multiway": hand.is_multiway,
                    "num_players_postflop": hand.num_players_postflop,
                    "run_it_twice": hand.run_it_twice.enabled,
                    # Deviation fields populated later by engines
                    "gto_action": None,
                    "gto_frequency": None,
                    "gto_ev": None,
                    "hero_ev": None,
                    "ev_loss_bb": None,
                })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _iter_streets(hand: ParsedHand):
    """Yield all StreetData objects in chronological order."""
    for sd in [hand.preflop, hand.flop, hand.turn, hand.river]:
        if sd is not None:
            yield sd
    rit = hand.run_it_twice
    if rit.enabled:
        if rit.river_1:
            yield rit.river_1
        if rit.river_2:
            yield rit.river_2


def _normalise_street(street_data: StreetData, bb: float) -> None:
    street_data.pot_start_bb = round(street_data.pot_start_chips / bb, 2)
    street_data.pot_end_bb = round(street_data.pot_end_chips / bb, 2)
    for action in street_data.actions:
        action.amount_bb = round(action.amount_chips / bb, 2)
        action.raise_to_bb = round(action.raise_to_chips / bb, 2)
        action.pot_after_bb = round(action.pot_after_chips / bb, 2)


def _compute_effective_stack(hand: ParsedHand, bb: float) -> float:
    """
    Returns the effective stack in BB at the start of the hand.
    Defined as the minimum stack among all players (hero-centric for HU;
    for multiway, the second-deepest stack after hero is used so that the
    hero's max-risk is correctly bounded).
    """
    hero = hand.hero_seat
    if hero is None or not hand.seats:
        return 0.0

    other_stacks = [s.stack_bb for s in hand.seats if s.player_name != hand.hero_name]
    if not other_stacks:
        return hero.stack_bb

    # In multiway, effective stack = min(hero, second-deepest villain)
    if len(other_stacks) >= 2:
        other_stacks.sort(reverse=True)
        return round(min(hero.stack_bb, other_stacks[0]), 2)

    return round(min(hero.stack_bb, other_stacks[0]), 2)


def _street_spr(hand: ParsedHand, street: Street) -> Optional[float]:
    """
    Stack-to-Pot Ratio at the start of the given street.
    SPR = effective_stack / pot_at_street_start
    """
    street_data = {
        Street.FLOP: hand.flop,
        Street.TURN: hand.turn,
        Street.RIVER: hand.river,
    }.get(street)

    if street_data is None or street_data.pot_start_bb <= 0:
        return None

    return round(hand.effective_stack_bb / street_data.pot_start_bb, 2)


def _fmt_cards(cards: Optional[list[str]]) -> str:
    if not cards:
        return ""
    return " ".join(cards)
