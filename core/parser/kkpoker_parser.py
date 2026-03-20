"""
kkpoker_parser.py
-----------------
Parses KKPoker hand histories (cash and tournament).

KKPoker format reference
------------------------
KKPoker hand histories share structural similarities with PokerStars format
but differ in several key ways:

  1. Header identifier: "KKPoker Hand #" prefix
  2. Stakes format: ($0.50/$1.00 USD) or chip-based for tournaments
  3. Street markers: identical to PokerStars (*** FLOP ***, etc.)
  4. Run-it-twice: "*** FIRST BOARD ***" / "*** SECOND BOARD ***" 
     (different from GGPoker's FIRST/SECOND RIVER)
  5. Antes: posted before blinds, shown as separate lines
  6. All-in: "and is all-in" suffix, same as GGPoker
  7. Tournament header includes level and blind level in parentheses

Example cash header:
    KKPoker Hand #1234567890: Hold'em No Limit ($0.50/$1.00 USD) - 2024/01/15 14:30:00

Example tournament header:
    KKPoker Hand #1234567890: Tournament #98765 Hold'em No Limit
    Level 10 (500/1000 Ante 100) - 2024/01/15 14:30:00

NOTE: KKPoker format has some variation across app versions. This parser
targets the most common export format. If you encounter a hand that fails
to parse, check hand.parse_warnings for diagnostics.
"""

from __future__ import annotations
import re
from typing import Optional

from .models import (
    ActionType, GameType, ParsedHand, PlayerSeat, PotAllocation,
    RunItTwiceData, Site, Street, StreetAction, StreetData,
)
from .base_parser import (
    BaseHandParser, action_string_to_type, compute_pot_after,
    parse_cards_string, strip_amount,
)


# ---------------------------------------------------------------------------
# Compiled regex patterns
# ---------------------------------------------------------------------------

RE_CASH_HEADER = re.compile(
    r"KKPoker Hand #(?P<id>\d+):\s+Hold'em No Limit"
    r"\s+\((?P<sb>\$?[\d,]+(?:\.\d+)?)/(?P<bb>\$?[\d,]+(?:\.\d+)?)(?:\s+\w+)?\)"
    r"(?:\s*-\s*(?P<ts>.+))?"
)
RE_TOURN_HEADER = re.compile(
    r"KKPoker Hand #(?P<id>\d+):\s+Tournament #(?P<tid>\d+)\s+"
    r"Hold'em No Limit\s+Level\s+(?P<level>\d+)\s*"
    r"\((?P<sb>[\d,]+)/(?P<bb>[\d,]+)(?:\s+Ante\s+(?P<ante>[\d,]+))?\)"
    r"(?:\s*-\s*(?P<ts>.+))?"
)

RE_TABLE = re.compile(
    r"Table\s+['\"]?(?P<n>[^'\"]+?)['\"]?\s+(?P<size>\d+)-[Mm]ax\s+Seat\s+#(?P<btn>\d+)\s+is the button"
)

RE_SEAT = re.compile(
    r"Seat\s+(?P<num>\d+):\s+(?P<n>.+?)\s+\(\$?(?P<stack>[\d,]+(?:\.\d+)?)\s+in chips\)"
)

RE_POST = re.compile(
    r"(?P<n>.+?):\s+posts\s+(?P<type>small blind|big blind|ante|the ante|big blind ante|straddle)"
    r"\s+\$?(?P<amount>[\d,]+(?:\.\d+)?)"
)

RE_HOLE_CARDS = re.compile(r"Dealt to (?P<n>.+?) \[(?P<cards>[^\]]+)\]")

# Street markers — KKPoker uses same format as PokerStars/GGPoker for standard streets
RE_FLOP   = re.compile(r"\*\*\* FLOP \*\*\*\s+\[(?P<cards>[^\]]+)\]")
RE_TURN   = re.compile(r"\*\*\* TURN \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")
RE_RIVER  = re.compile(r"\*\*\* RIVER \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")

# KKPoker RIT uses FIRST/SECOND BOARD rather than FIRST/SECOND RIVER
RE_RIT_BOARD1 = re.compile(r"\*\*\* FIRST BOARD \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")
RE_RIT_BOARD2 = re.compile(r"\*\*\* SECOND BOARD \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")
# Some KKPoker versions use FIRST/SECOND RIVER as well (same as GGPoker)
RE_RIT_RIVER1 = re.compile(r"\*\*\* FIRST RIVER \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")
RE_RIT_RIVER2 = re.compile(r"\*\*\* SECOND RIVER \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")

RE_ACTION = re.compile(
    r"^(?P<n>.+?):\s+"
    r"(?P<verb>folds|checks|calls|bets|raises)"
    r"(?:\s+\$?(?P<amount>[\d,]+(?:\.\d+)?))?"
    r"(?:\s+to\s+\$?(?P<raise_to>[\d,]+(?:\.\d+)?))?"
    r"(?P<allin>\s+and is all-in)?"
    r"\s*$"
)

RE_SHOWS   = re.compile(r"(?P<n>.+?): shows \[(?P<cards>[^\]]+)\]")
RE_COLLECT = re.compile(
    r"(?P<n>.+?) collected \$?(?P<amount>[\d,]+(?:\.\d+)?) from"
    r"(?:\s+(?:main pot|side pot(?:\s+#?\d+)?))?(?:\s+\(run (?P<run>[12])\))?"
)
RE_TOTAL_POT = re.compile(
    r"Total pot\s+\$?(?P<pot>[\d,]+(?:\.\d+)?)"
    r"(?:\s*\|\s*Rake\s+\$?(?P<rake>[\d,]+(?:\.\d+)?))?"
)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

class KKPokerParser(BaseHandParser):

    @property
    def site(self) -> Site:
        return Site.KKPOKER

    def can_parse(self, raw_hand: str) -> bool:
        first_line = raw_hand.strip().splitlines()[0] if raw_hand.strip() else ""
        return first_line.startswith("KKPoker Hand #")

    def parse_hand(self, raw_hand: str) -> ParsedHand:
        hand = ParsedHand(
            hand_id="",
            site=Site.KKPOKER,
            game_type=GameType.CASH,
            raw_text=raw_hand,
        )
        hand.hero_name = self.hero_name

        lines = raw_hand.splitlines()
        self._parse_header(lines[0], hand)
        self._parse_table_and_seats(lines, hand)
        self._parse_streets(lines, hand)
        self._parse_summary(lines, hand)

        self._mark_hero(hand)
        self._assign_positions(hand)
        self._compute_postflop_player_count(hand)

        return hand

    # ------------------------------------------------------------------
    # Header
    # ------------------------------------------------------------------

    def _parse_header(self, line: str, hand: ParsedHand) -> None:
        m = RE_TOURN_HEADER.search(line)
        if m:
            hand.game_type = GameType.TOURNAMENT
            hand.hand_id = m.group("id")
            hand.tournament_id = m.group("tid")
            hand.level = int(m.group("level"))
            hand.small_blind_chips = float(m.group("sb").replace(",", ""))
            hand.big_blind_chips = float(m.group("bb").replace(",", ""))
            if m.group("ante"):
                hand.ante_chips = float(m.group("ante").replace(",", ""))
            hand.timestamp = m.group("ts")
            return

        m = RE_CASH_HEADER.search(line)
        if m:
            hand.game_type = GameType.CASH
            hand.hand_id = m.group("id")
            hand.small_blind_chips = strip_amount(m.group("sb"))
            hand.big_blind_chips = strip_amount(m.group("bb"))
            hand.timestamp = m.group("ts")
            return

        self._warn(hand, f"Could not parse KKPoker header: {line[:80]}")

    # ------------------------------------------------------------------
    # Table + seats
    # ------------------------------------------------------------------

    def _parse_table_and_seats(self, lines: list[str], hand: ParsedHand) -> None:
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("Table "):
                m = RE_TABLE.search(stripped)
                if m:
                    hand.table_name = m.group("n").strip()
                    hand.table_size = int(m.group("size"))
                    hand.button_seat = int(m.group("btn"))
                continue

            m = RE_SEAT.match(stripped)
            if m:
                seat = PlayerSeat(
                    seat_number=int(m.group("num")),
                    player_name=m.group("n").strip(),
                    stack_chips=strip_amount(m.group("stack")),
                )
                hand.seats.append(seat)
                continue

            if stripped.startswith("***"):
                break

    # ------------------------------------------------------------------
    # Streets
    # ------------------------------------------------------------------

    def _parse_streets(self, lines: list[str], hand: ParsedHand) -> None:
        blocks: dict[str, list[str]] = {
            "preflop": [], "flop": [], "turn": [],
            "river": [], "river_1": [], "river_2": [],
        }
        current = "preflop"
        rit_active = False
        board_flop: list[str] = []
        board_turn_card: Optional[str] = None
        river_card: Optional[str] = None
        river_card_1: Optional[str] = None
        river_card_2: Optional[str] = None

        for line in lines:
            stripped = line.strip()

            if stripped.startswith("*** HOLE CARDS ***"):
                current = "preflop"
                continue

            m = RE_FLOP.match(stripped)
            if m:
                board_flop = parse_cards_string(m.group("cards"))
                current = "flop"
                continue

            m = RE_TURN.match(stripped)
            if m:
                board_turn_card = parse_cards_string(m.group("card"))[0]
                current = "turn"
                continue

            # Check both FIRST BOARD and FIRST RIVER variants
            m = RE_RIT_BOARD1.match(stripped) or RE_RIT_RIVER1.match(stripped)
            if m:
                river_card_1 = parse_cards_string(m.group("card"))[0]
                rit_active = True
                current = "river_1"
                continue

            m = RE_RIT_BOARD2.match(stripped) or RE_RIT_RIVER2.match(stripped)
            if m:
                river_card_2 = parse_cards_string(m.group("card"))[0]
                current = "river_2"
                continue

            m = RE_RIVER.match(stripped)
            if m and not rit_active:
                river_card = parse_cards_string(m.group("card"))[0]
                current = "river"
                continue

            if stripped.startswith("***"):
                continue

            blocks[current].append(line)

        # Build hand streets — identical logic to GGPoker
        preflop_pot = self._calculate_preflop_pot(lines, hand)
        preflop_actions = self._parse_action_block(blocks["preflop"])
        compute_pot_after(preflop_actions, 0.0)
        hand.preflop = StreetData(
            street=Street.PREFLOP,
            board_cards=[],
            actions=preflop_actions,
            pot_start_chips=0.0,
            pot_end_chips=preflop_pot,
        )

        if board_flop:
            flop_actions = self._parse_action_block(blocks["flop"])
            hand.flop = StreetData(
                street=Street.FLOP,
                board_cards=board_flop,
                actions=flop_actions,
                pot_start_chips=preflop_pot,
                pot_end_chips=compute_pot_after(flop_actions, preflop_pot),
            )

        if board_turn_card and hand.flop:
            turn_actions = self._parse_action_block(blocks["turn"])
            hand.turn = StreetData(
                street=Street.TURN,
                board_cards=[board_turn_card],
                actions=turn_actions,
                pot_start_chips=hand.flop.pot_end_chips,
                pot_end_chips=compute_pot_after(turn_actions, hand.flop.pot_end_chips),
            )

        river_start = (
            hand.turn.pot_end_chips if hand.turn else
            hand.flop.pot_end_chips if hand.flop else preflop_pot
        )

        if rit_active:
            rit = RunItTwiceData(enabled=True)
            rit.river_card_1 = river_card_1
            rit.river_card_2 = river_card_2

            r1_actions = self._parse_action_block(blocks["river_1"])
            rit.river_1 = StreetData(
                street=Street.RIVER,
                board_cards=[river_card_1] if river_card_1 else [],
                actions=r1_actions,
                pot_start_chips=river_start,
                pot_end_chips=compute_pot_after(r1_actions, river_start),
            )

            r2_actions = self._parse_action_block(blocks["river_2"])
            rit.river_2 = StreetData(
                street=Street.RIVER_2,
                board_cards=[river_card_2] if river_card_2 else [],
                actions=r2_actions,
                pot_start_chips=river_start,
                pot_end_chips=compute_pot_after(r2_actions, river_start),
            )

            self._parse_rit_winners(lines, rit)
            hand.run_it_twice = rit

        elif river_card:
            river_actions = self._parse_action_block(blocks["river"])
            hand.river = StreetData(
                street=Street.RIVER,
                board_cards=[river_card],
                actions=river_actions,
                pot_start_chips=river_start,
                pot_end_chips=compute_pot_after(river_actions, river_start),
            )

        self._parse_hole_cards(lines, hand)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _parse_action_block(self, lines: list[str]) -> list[StreetAction]:
        actions: list[StreetAction] = []
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("Dealt to"):
                continue
            if RE_POST.match(stripped):
                continue
            m = RE_ACTION.match(stripped)
            if m:
                verb = m.group("verb")
                amount = strip_amount(m.group("amount") or "0")
                raise_to = strip_amount(m.group("raise_to") or "0")
                atype = action_string_to_type(verb)
                actions.append(StreetAction(
                    player_name=m.group("n").strip(),
                    action_type=atype,
                    amount_chips=amount,
                    raise_to_chips=raise_to,
                    is_all_in=bool(m.group("allin")),
                ))
        return actions

    def _calculate_preflop_pot(self, lines: list[str], hand: ParsedHand) -> float:
        pot = 0.0
        in_preflop = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("*** HOLE CARDS ***"):
                in_preflop = True
                continue
            if stripped.startswith("*** FLOP ***"):
                break
            m = RE_POST.match(stripped)
            if m:
                pot += strip_amount(m.group("amount"))
                continue
            if in_preflop:
                m = RE_ACTION.match(stripped)
                if m and m.group("verb") in ("calls", "bets", "raises"):
                    raise_to_raw = m.group("raise_to") or "0"
                    amount_raw = m.group("amount") or "0"
                    if m.group("verb") == "raises" and raise_to_raw != "0":
                        pot += strip_amount(raise_to_raw)
                    else:
                        pot += strip_amount(amount_raw)
        return round(pot, 2)

    def _parse_hole_cards(self, lines: list[str], hand: ParsedHand) -> None:
        for line in lines:
            m = RE_HOLE_CARDS.match(line.strip())
            if m:
                player = m.group("n").strip()
                cards = parse_cards_string(m.group("cards"))
                seat = hand.get_player_seat(player)
                if seat:
                    seat.hole_cards = cards
                    # The dealt-to line identifies the hero seat in exported histories.
                    hand.hero_name = player
            m2 = RE_SHOWS.match(line.strip())
            if m2:
                player = m2.group("n").strip()
                cards = parse_cards_string(m2.group("cards"))
                seat = hand.get_player_seat(player)
                if seat:
                    seat.showed_cards = cards
                    if not seat.hole_cards:
                        seat.hole_cards = cards

    def _parse_rit_winners(self, lines: list[str], rit: RunItTwiceData) -> None:
        for line in lines:
            m = RE_COLLECT.search(line.strip())
            if m and m.group("run"):
                run = int(m.group("run"))
                name = m.group("n").strip()
                amount = strip_amount(m.group("amount"))
                if run == 1:
                    rit.winners_run_1[name] = rit.winners_run_1.get(name, 0) + amount
                else:
                    rit.winners_run_2[name] = rit.winners_run_2.get(name, 0) + amount

    def _parse_summary(self, lines: list[str], hand: ParsedHand) -> None:
        in_summary = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("*** SUMMARY ***"):
                in_summary = True
                continue
            if not in_summary:
                continue
            m = RE_TOTAL_POT.match(stripped)
            if m:
                hand.total_pot_chips = strip_amount(m.group("pot"))
                if m.group("rake"):
                    hand.rake_chips = strip_amount(m.group("rake"))
                continue
            m = RE_COLLECT.search(stripped)
            if m and not hand.run_it_twice.enabled:
                hand.pot_allocations.append(PotAllocation(
                    pot_index=0,
                    amount_chips=strip_amount(m.group("amount")),
                    winner=m.group("n").strip(),
                ))

    def _compute_postflop_player_count(self, hand: ParsedHand) -> None:
        if not hand.flop:
            return
        actors = {a.player_name for a in hand.flop.actions}
        hand.num_players_postflop = len(actors)
        hand.is_multiway = hand.num_players_postflop >= 3
