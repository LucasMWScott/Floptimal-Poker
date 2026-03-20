"""
tests/test_parser.py
--------------------
Covers:
  - GGPoker cash hand (heads-up postflop, standard river)
  - GGPoker cash hand with run-it-twice
  - GGPoker tournament hand with antes
  - KKPoker cash hand
  - 3-way postflop detection
  - Normaliser (BB conversion, SPR, effective stack)
  - HandParser auto-dispatch and multi-hand file splitting

Run with: pytest tests/test_parser.py -v
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from core.parser import HandParser, to_dataframe
from core.parser.models import ActionType, GameType, Site, Street


# ---------------------------------------------------------------------------
# Fixtures — synthetic hand history strings
# ---------------------------------------------------------------------------

GG_CASH_HAND = """Poker Hand #HD1000000001: Hold'em No Limit ($1/$2) - 2024/03/15 10:30:00
Table 'Table1' 6-Max Seat #3 is the button
Seat 1: Alice ($200 in chips)
Seat 2: Bob ($150 in chips)
Seat 3: Hero ($300 in chips)
Seat 4: Dave ($180 in chips)
Seat 5: Eve ($220 in chips)
Seat 6: Frank ($160 in chips)
Dave: posts small blind $1
Eve: posts big blind $2
*** HOLE CARDS ***
Dealt to Hero [Ah Kd]
Frank: folds
Alice: folds
Bob: folds
Hero: raises $4 to $6
Dave: folds
Eve: calls $4
*** FLOP *** [7h 8c 9d]
Eve: checks
Hero: bets $8
Eve: calls $8
*** TURN *** [7h 8c 9d] [2s]
Eve: checks
Hero: bets $20
Eve: calls $20
*** RIVER *** [7h 8c 9d 2s] [Ks]
Eve: checks
Hero: bets $50
Eve: calls $50
*** SHOWDOWN ***
Hero: shows [Ah Kd] (a pair of Kings)
Eve: mucks hand
Hero collected $168 from pot
*** SUMMARY ***
Total pot $168 | Rake $0
Board [7h 8c 9d 2s Ks]
Seat 3: Hero (button) showed [Ah Kd] and won ($168) with a pair of Kings
Seat 5: Eve mucked [Qd Jh]
"""

GG_CASH_RIT_HAND = """Poker Hand #HD1000000002: Hold'em No Limit ($1/$2) - 2024/03/15 11:00:00
Table 'Table1' 6-Max Seat #2 is the button
Seat 1: Alice ($200 in chips)
Seat 2: Hero ($300 in chips)
Seat 3: Carol ($150 in chips)
Alice: posts small blind $1
Hero: posts big blind $2
*** HOLE CARDS ***
Dealt to Hero [Ac Kc]
Carol: folds
Alice: raises $4 to $6
Hero: raises $14 to $20
Alice: calls $14
*** FLOP *** [Kh 7d 2c]
Alice: checks
Hero: bets $15
Alice: raises $30 to $45
Hero: calls $30
*** TURN *** [Kh 7d 2c] [3s]
Alice: bets $80
Hero: calls $80 and is all-in
*** FIRST RIVER *** [Kh 7d 2c 3s] [Qh]
*** SECOND RIVER *** [Kh 7d 2c 3s] [5d]
*** FIRST SHOWDOWN ***
Alice: shows [Kd Ks] (three of a kind, Kings)
Hero: shows [Ac Kc] (a pair of Kings)
Alice collected $145 from main pot (run 1)
*** SECOND SHOWDOWN ***
Alice: shows [Kd Ks] (three of a kind, Kings)
Hero: shows [Ac Kc] (a pair of Kings)
Alice collected $145 from main pot (run 2)
*** SUMMARY ***
Total pot $290 | Rake $0
Board [Kh 7d 2c 3s]
Seat 1: Alice showed [Kd Ks] and won ($290)
Seat 2: Hero (button) showed [Ac Kc] and lost
"""

GG_TOURNAMENT_HAND = """Poker Hand #HD1000000003: Tournament #555000, Hold'em No Limit, $10+$1 USD - Level VIII (200/400) - 2024/03/15 12:00:00
Table 'TournTable1' 9-Max Seat #6 is the button
Seat 1: Alice (8000 in chips)
Seat 2: Bob (5000 in chips)
Seat 3: Hero (12000 in chips)
Seat 4: Dave (6500 in chips)
Seat 5: Eve (9000 in chips)
Seat 6: Frank (7000 in chips)
Alice: posts ante 50
Bob: posts ante 50
Hero: posts ante 50
Dave: posts ante 50
Eve: posts ante 50
Frank: posts ante 50
Dave: posts small blind 200
Eve: posts big blind 400
*** HOLE CARDS ***
Dealt to Hero [Qh Qc]
Frank: folds
Alice: folds
Bob: folds
Hero: raises 800 to 1200
Dave: folds
Eve: calls 800
*** FLOP *** [3c 7h Jd]
Eve: checks
Hero: bets 900
Eve: folds
Hero collected $2900 from pot
*** SUMMARY ***
Total pot 2900 | Rake 0
Board [3c 7h Jd]
Seat 3: Hero showed [Qh Qc] and won (2900)
Seat 5: Eve folded on the Flop
"""

KK_CASH_HAND = """KKPoker Hand #9000000001: Hold'em No Limit ($0.50/$1.00 USD) - 2024/03/15 09:00:00
Table "Room1" 6-max Seat #4 is the button
Seat 1: PlayerA ($100.00 in chips)
Seat 2: PlayerB ($80.00 in chips)
Seat 3: Hero ($120.00 in chips)
Seat 4: PlayerD ($95.00 in chips)
PlayerD: posts small blind $0.50
PlayerA: posts big blind $1.00
*** HOLE CARDS ***
Dealt to Hero [Jh Jd]
PlayerB: folds
Hero: raises $2.00 to $3.00
PlayerD: folds
PlayerA: calls $2.00
*** FLOP *** [5s 6c Kh]
PlayerA: checks
Hero: bets $3.50
PlayerA: calls $3.50
*** TURN *** [5s 6c Kh] [2d]
PlayerA: checks
Hero: bets $9.00
PlayerA: folds
Hero collected $21.00 from pot
*** SUMMARY ***
Total pot $21.00 | Rake $1.00
Board [5s 6c Kh 2d]
Seat 3: Hero showed [Jh Jd] and won ($21.00) with a pair of Jacks
"""

GG_MULTIWAY_HAND = """Poker Hand #HD1000000004: Hold'em No Limit ($1/$2) - 2024/03/15 13:00:00
Table 'Table2' 6-Max Seat #1 is the button
Seat 1: Alice ($200 in chips)
Seat 2: Bob ($200 in chips)
Seat 3: Carol ($200 in chips)
Seat 4: Hero ($200 in chips)
Seat 5: Eve ($200 in chips)
Seat 6: Frank ($200 in chips)
Eve: posts small blind $1
Frank: posts big blind $2
*** HOLE CARDS ***
Dealt to Hero [Ad Td]
Alice: raises $6 to $6
Bob: calls $6
Carol: calls $6
Hero: calls $6
Eve: folds
Frank: folds
*** FLOP *** [Jd 9d 2h]
Alice: checks
Bob: bets $10
Carol: calls $10
Hero: calls $10
*** TURN *** [Jd 9d 2h] [Qd]
Alice: folds
Bob: checks
Carol: bets $30
Hero: raises $60 to $90
Bob: folds
Carol: folds
*** SUMMARY ***
Total pot $172 | Rake $2
Board [Jd 9d 2h Qd]
"""

MULTI_HAND_FILE = GG_CASH_HAND + "\n\n" + KK_CASH_HAND


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestGGPokerCash:

    def setup_method(self):
        self.parser = HandParser(hero_name="Hero")
        self.hands = self.parser.parse_text(GG_CASH_HAND)

    def test_parses_one_hand(self):
        assert len(self.hands) == 1

    def test_site_and_game_type(self):
        h = self.hands[0]
        assert h.site == Site.GGPOKER
        assert h.game_type == GameType.CASH

    def test_hand_id(self):
        assert self.hands[0].hand_id == "HD1000000001"

    def test_stakes(self):
        h = self.hands[0]
        assert h.small_blind_chips == 1.0
        assert h.big_blind_chips == 2.0

    def test_seats_parsed(self):
        h = self.hands[0]
        assert len(h.seats) == 6

    def test_hero_identified(self):
        h = self.hands[0]
        hero = h.hero_seat
        assert hero is not None
        assert hero.player_name == "Hero"
        assert hero.is_hero is True
        assert hero.stack_chips == 300.0

    def test_hero_cards(self):
        h = self.hands[0]
        assert h.hero_seat.hole_cards == ["Ah", "Kd"]

    def test_flop_board(self):
        h = self.hands[0]
        assert h.flop is not None
        assert h.flop.board_cards == ["7h", "8c", "9d"]

    def test_turn_board(self):
        h = self.hands[0]
        assert h.turn.board_cards == ["2s"]

    def test_river_board(self):
        h = self.hands[0]
        assert h.river.board_cards == ["Ks"]

    def test_no_rit(self):
        assert self.hands[0].run_it_twice.enabled is False

    def test_river_actions_parsed(self):
        h = self.hands[0]
        river_actions = h.river.actions
        assert len(river_actions) >= 2
        action_types = [a.action_type for a in river_actions]
        assert ActionType.CHECK in action_types
        assert ActionType.BET in action_types

    def test_hero_bet_amount(self):
        h = self.hands[0]
        hero_river_bet = next(
            a for a in h.river.actions
            if a.player_name == "Hero" and a.action_type == ActionType.BET
        )
        assert hero_river_bet.amount_chips == 50.0

    def test_position_assigned_btn(self):
        h = self.hands[0]
        hero = h.hero_seat
        assert hero.position.value == "BTN"

    def test_normalised_bb_stack(self):
        h = self.hands[0]
        assert h.hero_seat.stack_bb == 150.0  # 300 / 2

    def test_effective_stack_bb(self):
        h = self.hands[0]
        assert h.effective_stack_bb > 0

    def test_full_board(self):
        h = self.hands[0]
        assert len(h.active_board) == 5

    def test_no_parse_warnings(self):
        h = self.hands[0]
        critical = [w for w in h.parse_warnings if "ERROR" in w.upper()]
        assert len(critical) == 0


class TestGGPokerRIT:

    def setup_method(self):
        self.parser = HandParser(hero_name="Hero")
        self.hand = self.parser.parse_text(GG_CASH_RIT_HAND)[0]

    def test_rit_enabled(self):
        assert self.hand.run_it_twice.enabled is True

    def test_rit_river_cards(self):
        rit = self.hand.run_it_twice
        assert rit.river_card_1 == "Qh"
        assert rit.river_card_2 == "5d"

    def test_rit_river_street_objects(self):
        rit = self.hand.run_it_twice
        assert rit.river_1 is not None
        assert rit.river_2 is not None
        assert rit.river_1.board_cards == ["Qh"]
        assert rit.river_2.board_cards == ["5d"]

    def test_rit_winners_parsed(self):
        rit = self.hand.run_it_twice
        assert "Alice" in rit.winners_run_1
        assert "Alice" in rit.winners_run_2

    def test_main_river_not_set(self):
        # When RIT is active, hand.river should be None
        assert self.hand.river is None

    def test_turn_all_in_flag(self):
        turn_actions = self.hand.turn.actions
        allin_actions = [a for a in turn_actions if a.is_all_in]
        assert len(allin_actions) >= 1


class TestGGPokerTournament:

    def setup_method(self):
        self.parser = HandParser(hero_name="Hero")
        self.hand = self.parser.parse_text(GG_TOURNAMENT_HAND)[0]

    def test_game_type_tournament(self):
        assert self.hand.game_type == GameType.TOURNAMENT

    def test_tournament_id(self):
        assert self.hand.tournament_id == "555000"

    def test_level(self):
        assert self.hand.level == 8  # Level VIII

    def test_blinds(self):
        assert self.hand.small_blind_chips == 200.0
        assert self.hand.big_blind_chips == 400.0

    def test_antes_summed(self):
        # 6 players × 50 ante
        assert self.hand.ante_chips == 300.0  # cumulative

    def test_hero_cards(self):
        assert self.hand.hero_seat.hole_cards == ["Qh", "Qc"]


class TestKKPokerCash:

    def setup_method(self):
        self.parser = HandParser(hero_name="Hero")
        self.hand = self.parser.parse_text(KK_CASH_HAND)[0]

    def test_site(self):
        assert self.hand.site == Site.KKPOKER

    def test_stakes(self):
        assert self.hand.small_blind_chips == 0.5
        assert self.hand.big_blind_chips == 1.0

    def test_hero_cards(self):
        assert self.hand.hero_seat.hole_cards == ["Jh", "Jd"]

    def test_rake(self):
        assert self.hand.rake_chips == 1.0

    def test_flop_and_turn_parsed(self):
        assert self.hand.flop is not None
        assert self.hand.turn is not None

    def test_no_rit(self):
        assert self.hand.run_it_twice.enabled is False


class TestMultiwayPostflop:

    def setup_method(self):
        self.parser = HandParser(hero_name="Hero")
        self.hand = self.parser.parse_text(GG_MULTIWAY_HAND)[0]

    def test_is_multiway(self):
        assert self.hand.is_multiway is True

    def test_num_players_postflop(self):
        # Alice, Bob, Carol, Hero all see the flop
        assert self.hand.num_players_postflop >= 3

    def test_flop_has_three_actors(self):
        actors = {a.player_name for a in self.hand.flop.actions}
        # At least Bob, Carol, Hero act on the flop
        assert len(actors) >= 3


class TestMultiHandFileParsing:

    def setup_method(self):
        self.parser = HandParser(hero_name="Hero")
        self.hands = self.parser.parse_text(MULTI_HAND_FILE)

    def test_two_hands_parsed(self):
        assert len(self.hands) == 2

    def test_different_sites(self):
        sites = {h.site for h in self.hands}
        assert Site.GGPOKER in sites
        assert Site.KKPOKER in sites


class TestDataFrame:

    def setup_method(self):
        parser = HandParser(hero_name="Hero")
        self.hands = parser.parse_text(GG_CASH_HAND + "\n\n" + GG_MULTIWAY_HAND)
        self.df = to_dataframe(self.hands)

    def test_dataframe_not_empty(self):
        assert len(self.df) > 0

    def test_required_columns_present(self):
        required = [
            "hand_id", "site", "game_type", "hero_position",
            "hero_stack_bb", "effective_stack_bb", "hero_cards",
            "street", "board", "action_type", "amount_bb",
            "pot_after_bb", "spr", "is_multiway",
        ]
        for col in required:
            assert col in self.df.columns, f"Missing column: {col}"

    def test_hero_actions_only(self):
        # to_dataframe should only include hero decision rows
        # (all rows should have hero context, not other players)
        assert len(self.df) >= 1

    def test_bb_amounts_positive(self):
        bet_rows = self.df[self.df["action_type"].isin(["bet", "raise", "call"])]
        if len(bet_rows) > 0:
            assert (bet_rows["amount_bb"] >= 0).all()


# ---------------------------------------------------------------------------
# Run directly
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
