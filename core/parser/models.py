"""
models.py
---------
Pure dataclasses representing a fully-parsed poker hand.
No parsing logic lives here — only structure definitions.

Design notes:
  - Every field that is "unknown until parsed" is Optional with a None default.
  - RunItTwice bundles both boards so the postflop engine receives a single
    coherent object rather than flat card lists.
  - StreetAction is site-agnostic; amounts are always in BB units after
    normalisation by the Normalizer.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class Site(str, Enum):
    GGPOKER = "ggpoker"
    KKPOKER = "kkpoker"
    UNKNOWN = "unknown"


class GameType(str, Enum):
    CASH = "cash"
    TOURNAMENT = "tournament"


class Street(str, Enum):
    PREFLOP = "preflop"
    FLOP = "flop"
    TURN = "turn"
    RIVER = "river"
    RIVER_2 = "river_2"   # Second run-it-twice board


class ActionType(str, Enum):
    FOLD = "fold"
    CHECK = "check"
    CALL = "call"
    BET = "bet"
    RAISE = "raise"
    ALL_IN = "all_in"       # Captured when player goes all-in mid-action
    POST_SB = "post_sb"
    POST_BB = "post_bb"
    POST_ANTE = "post_ante"
    POST_STRADDLE = "post_straddle"


class Position(str, Enum):
    """
    6-max positions. For fewer players the mapping shifts
    (e.g. 4-handed: BTN, SB, BB, UTG only).
    """
    UTG = "UTG"
    UTG1 = "UTG+1"
    MP = "MP"
    HJ = "HJ"
    CO = "CO"
    BTN = "BTN"
    SB = "SB"
    BB = "BB"
    UNKNOWN = "UNKNOWN"


# ---------------------------------------------------------------------------
# Sub-objects
# ---------------------------------------------------------------------------

@dataclass
class PlayerSeat:
    seat_number: int
    player_name: str
    stack_chips: float          # Raw chip/dollar amount from history
    stack_bb: float = 0.0       # Populated by Normalizer
    position: Position = Position.UNKNOWN
    is_hero: bool = False
    hole_cards: Optional[list[str]] = None   # e.g. ["Ah", "Kd"]
    showed_cards: Optional[list[str]] = None # Shown at showdown
    final_stack_chips: Optional[float] = None
    bounty: Optional[float] = None          # PKO tournaments


@dataclass
class StreetAction:
    """A single action by a single player on a single street."""
    player_name: str
    action_type: ActionType
    amount_chips: float = 0.0    # Raw amount (call/bet/raise size)
    amount_bb: float = 0.0       # Populated by Normalizer
    raise_to_chips: float = 0.0  # For raises: the total bet amount
    raise_to_bb: float = 0.0
    is_all_in: bool = False
    pot_after_chips: float = 0.0 # Running pot after this action (chips)
    pot_after_bb: float = 0.0


@dataclass
class StreetData:
    """All actions and board state for one street."""
    street: Street
    board_cards: list[str] = field(default_factory=list)
    actions: list[StreetAction] = field(default_factory=list)
    pot_start_chips: float = 0.0  # Pot entering this street
    pot_end_chips: float = 0.0    # Pot after all actions
    pot_start_bb: float = 0.0
    pot_end_bb: float = 0.0


@dataclass
class RunItTwiceData:
    """
    When RIT is triggered, the river splits into two independent boards.
    Each board has its own StreetData (actions may differ if players are not
    all-in — rare but possible on some sites).
    """
    enabled: bool = False
    river_1: Optional[StreetData] = None    # First runout
    river_2: Optional[StreetData] = None    # Second runout
    # Cards only (convenience access)
    river_card_1: Optional[str] = None
    river_card_2: Optional[str] = None
    # Per-board winners (player_name -> amount won)
    winners_run_1: dict[str, float] = field(default_factory=dict)
    winners_run_2: dict[str, float] = field(default_factory=dict)


@dataclass
class PotAllocation:
    """Final pot distribution (may be multiple side pots)."""
    pot_index: int          # 0 = main pot, 1+ = side pots
    amount_chips: float
    eligible_players: list[str] = field(default_factory=list)
    winner: Optional[str] = None
    winning_hand: Optional[str] = None  # e.g. "a flush, Ace high"


# ---------------------------------------------------------------------------
# Main hand object
# ---------------------------------------------------------------------------

@dataclass
class ParsedHand:
    """
    The canonical representation of one poker hand after parsing.
    All raw amounts are preserved; BB-normalised amounts are added
    by the Normalizer and stored alongside.
    """
    # --- Identity ---
    hand_id: str
    site: Site
    game_type: GameType
    timestamp: Optional[str] = None

    # --- Stakes ---
    small_blind_chips: float = 0.0
    big_blind_chips: float = 0.0
    ante_chips: float = 0.0         # Per-player ante (cash games)
    bb_ante_chips: float = 0.0      # Big blind ante (common in tournaments)

    # --- Tournament metadata (None for cash) ---
    tournament_id: Optional[str] = None
    tournament_name: Optional[str] = None
    level: Optional[int] = None
    buyin: Optional[str] = None

    # --- Table ---
    table_name: str = ""
    table_size: int = 6            # Max seats at the table
    button_seat: int = 0

    # --- Players ---
    seats: list[PlayerSeat] = field(default_factory=list)
    hero_name: str = ""            # Set from config; matched against seat names

    # --- Streets ---
    preflop: Optional[StreetData] = None
    flop: Optional[StreetData] = None
    turn: Optional[StreetData] = None
    river: Optional[StreetData] = None   # None if RIT; use run_it_twice instead
    run_it_twice: RunItTwiceData = field(default_factory=RunItTwiceData)

    # --- Pot & rake ---
    total_pot_chips: float = 0.0
    rake_chips: float = 0.0
    jackpot_rake_chips: float = 0.0
    pot_allocations: list[PotAllocation] = field(default_factory=list)

    # --- Computed by Normalizer ---
    effective_stack_bb: float = 0.0    # min(hero_stack, villain_stack at start)
    num_players_postflop: int = 0      # Players who saw the flop
    is_multiway: bool = False          # True if 3+ players see the flop

    # --- Parse metadata ---
    parse_warnings: list[str] = field(default_factory=list)
    raw_text: Optional[str] = None     # Original hand text (for debugging)

    # --- Convenience properties ---

    @property
    def hero_seat(self) -> Optional[PlayerSeat]:
        for seat in self.seats:
            if seat.is_hero:
                return seat
        return None

    @property
    def active_board(self) -> list[str]:
        """Return the primary board (or river_1 if RIT)."""
        cards: list[str] = []
        if self.flop:
            cards += self.flop.board_cards
        if self.turn:
            cards += self.turn.board_cards
        if self.river:
            cards += self.river.board_cards
        elif self.run_it_twice.enabled and self.run_it_twice.river_1:
            cards += self.run_it_twice.river_1.board_cards
        return cards

    @property
    def all_players_preflop(self) -> list[str]:
        return [s.player_name for s in self.seats]

    def get_player_seat(self, name: str) -> Optional[PlayerSeat]:
        for seat in self.seats:
            if seat.player_name == name:
                return seat
        return None
