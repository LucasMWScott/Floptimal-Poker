"""
base_parser.py
--------------
Abstract base class shared by GGPoker and KKPoker parsers.
Contains utilities that are site-agnostic: card validation,
pot tracking, action-string → ActionType mapping, etc.
"""

from __future__ import annotations
import re
from abc import ABC, abstractmethod
from typing import Optional

from .models import (
    ActionType, ParsedHand, PlayerSeat, Position,
    Site, Street, StreetAction, StreetData,
)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

RANKS = set("23456789TJQKA")
SUITS = set("hsdc")

# Maps number of active players → list of positions in seat order starting
# from UTG (first to act preflop, i.e. seat after BB).
# Index 0 = BTN relative position 0 (UTG), last = BB.
POSITION_MAPS: dict[int, list[Position]] = {
    2: [Position.BTN, Position.BB],   # BTN posts SB heads-up
    3: [Position.BTN, Position.SB, Position.BB],
    4: [Position.UTG, Position.BTN, Position.SB, Position.BB],
    5: [Position.UTG, Position.CO, Position.BTN, Position.SB, Position.BB],
    6: [Position.UTG, Position.HJ, Position.CO, Position.BTN, Position.SB, Position.BB],
    7: [Position.UTG, Position.UTG1, Position.HJ, Position.CO, Position.BTN, Position.SB, Position.BB],
    8: [Position.UTG, Position.UTG1, Position.MP, Position.HJ, Position.CO, Position.BTN, Position.SB, Position.BB],
    9: [Position.UTG, Position.UTG1, Position.MP, Position.HJ, Position.CO, Position.BTN, Position.SB, Position.BB],
}


# ---------------------------------------------------------------------------
# Utility helpers (module-level, used by both parsers)
# ---------------------------------------------------------------------------

def parse_card(token: str) -> Optional[str]:
    """
    Validate and normalise a card token like 'Ah', 'Tc', '2d'.
    Returns None if the token is not a valid card.
    """
    token = token.strip()
    if len(token) == 2 and token[0].upper() in RANKS and token[1].lower() in SUITS:
        return token[0].upper() + token[1].lower()
    return None


def parse_cards_string(raw: str) -> list[str]:
    """
    Parse a space-separated or bracket-wrapped card string.
    E.g. '[Ah Kd Qc]' → ['Ah', 'Kd', 'Qc']
    """
    raw = raw.strip().strip("[]")
    tokens = re.split(r"[\s,]+", raw)
    cards = [parse_card(t) for t in tokens if t]
    return [c for c in cards if c is not None]


def action_string_to_type(verb: str) -> ActionType:
    """Map a raw verb from the hand history to an ActionType enum."""
    verb = verb.lower().strip()
    mapping = {
        "folds": ActionType.FOLD,
        "fold": ActionType.FOLD,
        "checks": ActionType.CHECK,
        "check": ActionType.CHECK,
        "calls": ActionType.CALL,
        "call": ActionType.CALL,
        "bets": ActionType.BET,
        "bet": ActionType.BET,
        "raises": ActionType.RAISE,
        "raise": ActionType.RAISE,
        "posts small blind": ActionType.POST_SB,
        "posts big blind": ActionType.POST_BB,
        "posts ante": ActionType.POST_ANTE,
        "posts the ante": ActionType.POST_ANTE,
        "posts big blind ante": ActionType.POST_ANTE,
        "posts straddle": ActionType.POST_STRADDLE,
    }
    return mapping.get(verb, ActionType.CHECK)


def strip_amount(raw: str) -> float:
    """
    Convert a raw amount string like '$12.50', '12.50', '1,200'
    to a float. Returns 0.0 on failure.
    """
    cleaned = re.sub(r"[^\d.]", "", raw.replace(",", ""))
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def compute_pot_after(actions: list[StreetAction], pot_start: float) -> float:
    """
    Walk through a list of StreetActions and compute the running pot
    at each step, writing pot_after_chips into each action in-place.
    Returns the final pot size.
    """
    pot = pot_start
    for action in actions:
        if action.action_type in (
            ActionType.CALL,
            ActionType.BET,
            ActionType.POST_SB,
            ActionType.POST_BB,
            ActionType.POST_ANTE,
            ActionType.POST_STRADDLE,
        ):
            pot += action.amount_chips
        elif action.action_type == ActionType.RAISE:
            # For raises, use raise_to_chips - previous bet (net addition).
            # The parser sets amount_chips = net raise amount already.
            pot += action.amount_chips
        action.pot_after_chips = round(pot, 2)
    return round(pot, 2)


# ---------------------------------------------------------------------------
# Abstract base
# ---------------------------------------------------------------------------

class BaseHandParser(ABC):
    """
    Contract that every site-specific parser must fulfil.
    Each parser receives the raw text of a single hand and returns
    a ParsedHand instance.
    """

    def __init__(self, hero_name: str):
        self.hero_name = hero_name

    @property
    @abstractmethod
    def site(self) -> Site:
        """Which site this parser handles."""
        ...

    @abstractmethod
    def can_parse(self, raw_hand: str) -> bool:
        """
        Quick heuristic check (header line match) to decide if this
        parser should handle the given raw text.
        """
        ...

    @abstractmethod
    def parse_hand(self, raw_hand: str) -> ParsedHand:
        """
        Parse a single hand text block and return a ParsedHand.
        Must not raise; instead append to hand.parse_warnings.
        """
        ...

    # ------------------------------------------------------------------
    # Shared helpers available to all subclasses
    # ------------------------------------------------------------------

    def _assign_positions(self, hand: ParsedHand) -> None:
        """
        Assign Position enum values to each PlayerSeat based on seat
        number relative to the button.
        Works for any table size 2-9.
        """
        active_seats = sorted(hand.seats, key=lambda s: s.seat_number)
        n = len(active_seats)
        if n < 2:
            return

        positions = POSITION_MAPS.get(n, POSITION_MAPS[6])

        # Find index of the button seat in the sorted list
        btn_idx = next(
            (i for i, s in enumerate(active_seats) if s.seat_number == hand.button_seat),
            0,
        )

        # SB is immediately left of BTN → index btn_idx + 1 (wrapping)
        # BB is btn_idx + 2, etc.
        # Positions list is [UTG, ..., BTN, SB, BB] — BTN is at index n-3,
        # SB at n-2, BB at n-1.
        # We map: position[0] → seat that is UTG (3 seats left of button).
        # UTG = btn_idx + 1 + (n - 3) seats after SB... easier: work backwards.

        # Seat order starting from SB (btn+1):
        order_from_sb = [(btn_idx + 1 + i) % n for i in range(n)]
        # order_from_sb[0] = SB, [1] = BB, [2] = UTG, ..., [-1] = BTN

        # positions list: [UTG, UTG+1, ..., BTN, SB, BB]
        # Rearrange to [SB, BB, UTG, UTG+1, ..., BTN]
        pos_from_sb = positions[-2:] + positions[:-2]   # [SB, BB, UTG, ...]

        for rank, seat_idx in enumerate(order_from_sb):
            active_seats[seat_idx].position = pos_from_sb[rank]

    def _mark_hero(self, hand: ParsedHand) -> None:
        target_name = hand.hero_name or self.hero_name
        for seat in hand.seats:
            seat.is_hero = (seat.player_name == target_name)

    def _build_empty_street(self, street: Street, board: list[str], pot_start: float) -> StreetData:
        return StreetData(
            street=street,
            board_cards=board,
            actions=[],
            pot_start_chips=pot_start,
            pot_end_chips=pot_start,
        )

    def _warn(self, hand: ParsedHand, msg: str) -> None:
        hand.parse_warnings.append(f"[{self.site.value}] {msg}")
