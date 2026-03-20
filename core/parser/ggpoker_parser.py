"""
ggpoker_parser.py
-----------------
Parses GGPoker hand histories for cash games and tournaments.

Cash header:
    Poker Hand #HD1234567890: Hold'em No Limit ($1/$2) - 2024/03/15 10:30:00

Tournament header:
    Poker Hand #HD1234567890: Tournament #98765, Hold'em No Limit,
    $10+$1 USD - Level III (75/150) - 2024/03/15 10:30:00

Run-it-twice markers:
    *** FIRST RIVER *** [board] [card]
    *** SECOND RIVER *** [board] [card]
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
# Regex patterns  (single backslash — written as raw strings)
# ---------------------------------------------------------------------------

RE_CASH_HEADER = re.compile(
    r"Poker Hand #(HD\d+): Hold'em No Limit \(\$?(?P<sb>[\d,]+(?:\.\d+)?)/\$?(?P<bb>[\d,]+(?:\.\d+)?)\)"
    r"(?:\s*-\s*(?P<ts>.+))?"
)
RE_TOURN_HEADER = re.compile(
    r"Poker Hand #(HD\d+): Tournament #(?P<tid>\d+)[,\s]+"
    r"(?P<tname>[^,]+),\s*(?P<buyin>[^-]+)-\s*Level\s*(?P<level>[IVXLCDM\d]+)\s*"
    r"\((?P<sb>[\d,]+)/(?P<bb>[\d,]+)\)"
    r"(?:\s*-\s*(?P<ts>.+))?"
)

RE_TABLE = re.compile(
    r"Table '(?P<n>[^']+)'\s+(?P<size>\d+)-[Mm]ax\s+Seat\s+#(?P<btn>\d+)\s+is the button"
)

# \$? makes the dollar sign optional — tournament stacks have no $ prefix
RE_SEAT = re.compile(
    r"Seat\s+(?P<num>\d+):\s+(?P<n>.+?)\s+\(\$?(?P<stack>[\d,]+(?:\.\d+)?)\s+in chips\)"
    r"(?:\s+(?P<bounty>BOUNTY.+))?"
)

RE_POST = re.compile(
    r"(?P<n>.+?):\s+posts\s+(?P<type>small blind|big blind|ante|the ante|big blind ante|straddle)"
    r"\s+\$?(?P<amount>[\d,]+(?:\.\d+)?)"
)

RE_HOLE_CARDS = re.compile(r"Dealt to (?P<n>.+?) \[(?P<cards>[^\]]+)\]")

RE_FLOP   = re.compile(r"\*\*\* FLOP \*\*\*\s+\[(?P<cards>[^\]]+)\]")
RE_TURN   = re.compile(r"\*\*\* TURN \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")
RE_RIVER  = re.compile(r"\*\*\* RIVER \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")
RE_RIT_R1 = re.compile(r"\*\*\* FIRST RIVER \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")
RE_RIT_R2 = re.compile(r"\*\*\* SECOND RIVER \*\*\*\s+\[[^\]]+\]\s+\[(?P<card>[^\]]+)\]")

RE_ACTION = re.compile(
    r"^(?P<n>.+?):\s+"
    r"(?P<verb>folds|checks|calls|bets|raises)"
    r"(?:\s+\$?(?P<amount>[\d,]+(?:\.\d+)?))?"
    r"(?:\s+to\s+\$?(?P<raise_to>[\d,]+(?:\.\d+)?))?"
    r"(?P<allin>\s+and is all-in)?"
    r"\s*$"
)

RE_SHOWS     = re.compile(r"(?P<n>.+?): shows \[(?P<cards>[^\]]+)\]")
RE_COLLECT   = re.compile(r"(?P<n>.+?) collected \$?(?P<amount>[\d,]+(?:\.\d+)?) from (?P<pot>.+)")
RE_TOTAL_POT = re.compile(
    r"Total pot \$?(?P<pot>[\d,]+(?:\.\d+)?)"
    r"(?:\s*\|\s*Rake\s+\$?(?P<rake>[\d,]+(?:\.\d+)?))?"
)
RE_SUMMARY_SEAT = re.compile(
    r"Seat\s+\d+:\s+(?P<n>.+?)\s+"
    r"(?:showed \[(?P<cards>[^\]]+)\] and (?:won|lost)|mucked \[(?P<muck>[^\]]+)\]|folded)"
)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

class GGPokerParser(BaseHandParser):

    @property
    def site(self) -> Site:
        return Site.GGPOKER

    def can_parse(self, raw_hand: str) -> bool:
        first = raw_hand.strip().splitlines()[0] if raw_hand.strip() else ""
        return first.startswith("Poker Hand #HD")

    def parse_hand(self, raw_hand: str) -> ParsedHand:
        hand = ParsedHand(hand_id="", site=Site.GGPOKER,
                          game_type=GameType.CASH, raw_text=raw_hand)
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
            hand.hand_id = _extract_hand_id(line)
            hand.tournament_id = m.group("tid")
            hand.tournament_name = m.group("tname").strip()
            hand.buyin = m.group("buyin").strip()
            hand.level = _roman_to_int(m.group("level"))
            hand.small_blind_chips = float(m.group("sb").replace(",", ""))
            hand.big_blind_chips = float(m.group("bb").replace(",", ""))
            hand.timestamp = m.group("ts")
            return

        m = RE_CASH_HEADER.search(line)
        if m:
            hand.game_type = GameType.CASH
            hand.hand_id = _extract_hand_id(line)
            hand.small_blind_chips = strip_amount(m.group("sb"))
            hand.big_blind_chips = strip_amount(m.group("bb"))
            hand.timestamp = m.group("ts")
            return

        self._warn(hand, f"Could not parse header: {line[:80]}")

    # ------------------------------------------------------------------
    # Table + seats
    # ------------------------------------------------------------------

    def _parse_table_and_seats(self, lines: list[str], hand: ParsedHand) -> None:
        for line in lines:
            s = line.strip()
            if s.startswith("Table "):
                m = RE_TABLE.search(s)
                if m:
                    hand.table_name = m.group("n")
                    hand.table_size = int(m.group("size"))
                    hand.button_seat = int(m.group("btn"))
                continue
            m = RE_SEAT.match(s)
            if m:
                hand.seats.append(PlayerSeat(
                    seat_number=int(m.group("num")),
                    player_name=m.group("n").strip(),
                    stack_chips=strip_amount(m.group("stack")),
                ))
                continue
            if s.startswith("***"):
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
            s = line.strip()

            if s.startswith("*** HOLE CARDS ***"):
                current = "preflop"; continue

            m = RE_FLOP.match(s)
            if m:
                board_flop = parse_cards_string(m.group("cards"))
                current = "flop"; continue

            m = RE_TURN.match(s)
            if m:
                c = parse_cards_string(m.group("card"))
                board_turn_card = c[0] if c else None
                current = "turn"; continue

            m = RE_RIT_R1.match(s)
            if m:
                c = parse_cards_string(m.group("card"))
                river_card_1 = c[0] if c else None
                rit_active = True
                current = "river_1"; continue

            m = RE_RIT_R2.match(s)
            if m:
                c = parse_cards_string(m.group("card"))
                river_card_2 = c[0] if c else None
                current = "river_2"; continue

            m = RE_RIVER.match(s)
            if m and not rit_active:
                c = parse_cards_string(m.group("card"))
                river_card = c[0] if c else None
                current = "river"; continue

            if s.startswith("***"):
                continue

            blocks[current].append(line)

        # --- Build streets ---
        preflop_pot = self._calc_preflop_pot(lines, hand)
        pf_actions = self._parse_actions(blocks["preflop"])
        compute_pot_after(pf_actions, 0.0)
        hand.preflop = StreetData(street=Street.PREFLOP, board_cards=[],
                                  actions=pf_actions, pot_start_chips=0.0,
                                  pot_end_chips=preflop_pot)

        if board_flop:
            fl_actions = self._parse_actions(blocks["flop"])
            hand.flop = StreetData(street=Street.FLOP, board_cards=board_flop,
                                   actions=fl_actions, pot_start_chips=preflop_pot,
                                   pot_end_chips=compute_pot_after(fl_actions, preflop_pot))

        if board_turn_card and hand.flop:
            tu_actions = self._parse_actions(blocks["turn"])
            hand.turn = StreetData(street=Street.TURN, board_cards=[board_turn_card],
                                   actions=tu_actions, pot_start_chips=hand.flop.pot_end_chips,
                                   pot_end_chips=compute_pot_after(tu_actions, hand.flop.pot_end_chips))

        river_start = (hand.turn.pot_end_chips if hand.turn else
                       hand.flop.pot_end_chips if hand.flop else preflop_pot)

        if rit_active:
            rit = RunItTwiceData(enabled=True,
                                 river_card_1=river_card_1, river_card_2=river_card_2)
            r1 = self._parse_actions(blocks["river_1"])
            rit.river_1 = StreetData(street=Street.RIVER,
                                     board_cards=[river_card_1] if river_card_1 else [],
                                     actions=r1, pot_start_chips=river_start,
                                     pot_end_chips=compute_pot_after(r1, river_start))
            r2 = self._parse_actions(blocks["river_2"])
            rit.river_2 = StreetData(street=Street.RIVER_2,
                                     board_cards=[river_card_2] if river_card_2 else [],
                                     actions=r2, pot_start_chips=river_start,
                                     pot_end_chips=compute_pot_after(r2, river_start))
            self._parse_rit_winners(lines, rit)
            hand.run_it_twice = rit

        elif river_card:
            rv_actions = self._parse_actions(blocks["river"])
            hand.river = StreetData(street=Street.RIVER, board_cards=[river_card],
                                    actions=rv_actions, pot_start_chips=river_start,
                                    pot_end_chips=compute_pot_after(rv_actions, river_start))

        self._parse_hole_cards(lines, hand)

    # ------------------------------------------------------------------
    # Action parsing
    # ------------------------------------------------------------------

    def _parse_actions(self, lines: list[str]) -> list[StreetAction]:
        actions = []
        for line in lines:
            s = line.strip()
            if not s or s.startswith("Dealt to") or RE_POST.match(s):
                continue
            m = RE_ACTION.match(s)
            if m:
                actions.append(StreetAction(
                    player_name=m.group("n").strip(),
                    action_type=action_string_to_type(m.group("verb")),
                    amount_chips=strip_amount(m.group("amount") or "0"),
                    raise_to_chips=strip_amount(m.group("raise_to") or "0"),
                    is_all_in=bool(m.group("allin")),
                ))
        return actions

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _calc_preflop_pot(self, lines: list[str], hand: ParsedHand) -> float:
        pot = 0.0
        in_preflop = False
        for line in lines:
            s = line.strip()
            if s.startswith("*** HOLE CARDS ***"):
                in_preflop = True; continue
            if s.startswith("*** FLOP ***"):
                break
            m = RE_POST.match(s)
            if m:
                amount = strip_amount(m.group("amount"))
                pot += amount
                pt = m.group("type").lower()
                if pt in ("ante", "the ante"):
                    hand.ante_chips += amount
                elif pt == "big blind ante":
                    hand.bb_ante_chips += amount
                continue
            if in_preflop:
                m = RE_ACTION.match(s)
                if m and m.group("verb") in ("calls", "bets", "raises"):
                    rt = m.group("raise_to") or "0"
                    amt = m.group("amount") or "0"
                    pot += strip_amount(rt) if (m.group("verb") == "raises" and rt != "0") else strip_amount(amt)
        return round(pot, 2)

    def _parse_hole_cards(self, lines: list[str], hand: ParsedHand) -> None:
        for line in lines:
            m = RE_HOLE_CARDS.match(line.strip())
            if m:
                player_name = m.group("n").strip()
                seat = hand.get_player_seat(player_name)
                if seat:
                    seat.hole_cards = parse_cards_string(m.group("cards"))
                    # Exported histories can anonymize hero as "Hero".
                    # The dealt hole-cards line is the reliable hero marker.
                    hand.hero_name = player_name
        for line in lines:
            m = RE_SHOWS.match(line.strip())
            if m:
                seat = hand.get_player_seat(m.group("n").strip())
                if seat:
                    cards = parse_cards_string(m.group("cards"))
                    seat.showed_cards = cards
                    if not seat.hole_cards:
                        seat.hole_cards = cards

    def _parse_rit_winners(self, lines: list[str], rit: RunItTwiceData) -> None:
        pat = re.compile(
            r"(?P<n>.+?) collected \$?(?P<amount>[\d,]+(?:\.\d+)?)"
            r".*\(run (?P<run>[12])\)"
        )
        for line in lines:
            m = pat.search(line.strip())
            if m:
                run = int(m.group("run"))
                name = m.group("n").strip()
                amt = strip_amount(m.group("amount"))
                if run == 1:
                    rit.winners_run_1[name] = rit.winners_run_1.get(name, 0) + amt
                else:
                    rit.winners_run_2[name] = rit.winners_run_2.get(name, 0) + amt

    def _parse_summary(self, lines: list[str], hand: ParsedHand) -> None:
        in_summary = False
        for line in lines:
            s = line.strip()
            if s.startswith("*** SUMMARY ***"):
                in_summary = True; continue
            if not in_summary:
                continue
            m = RE_TOTAL_POT.match(s)
            if m:
                hand.total_pot_chips = strip_amount(m.group("pot"))
                if m.group("rake"):
                    hand.rake_chips = strip_amount(m.group("rake"))
                continue
            m = RE_COLLECT.match(s)
            if m and not hand.run_it_twice.enabled:
                hand.pot_allocations.append(PotAllocation(
                    pot_index=0, amount_chips=strip_amount(m.group("amount")),
                    winner=m.group("n").strip()))
            m = RE_SUMMARY_SEAT.match(s)
            if m:
                seat = hand.get_player_seat(m.group("n").strip())
                if seat:
                    cards_str = m.group("cards") or m.group("muck")
                    if cards_str:
                        if not seat.showed_cards:
                            seat.showed_cards = parse_cards_string(cards_str)
                        if not seat.hole_cards:
                            seat.hole_cards = seat.showed_cards

    def _compute_postflop_player_count(self, hand: ParsedHand) -> None:
        if not hand.flop:
            return
        actors = {a.player_name for a in hand.flop.actions}
        hand.num_players_postflop = len(actors)
        hand.is_multiway = hand.num_players_postflop >= 3


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_hand_id(line: str) -> str:
    m = re.search(r"#(HD\d+)", line)
    return m.group(1) if m else "UNKNOWN"


def _roman_to_int(s: str) -> int:
    try:
        return int(s)
    except ValueError:
        pass
    roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    result, prev = 0, 0
    for ch in reversed(s.upper()):
        val = roman.get(ch, 0)
        result += val if val >= prev else -val
        prev = val
    return result
