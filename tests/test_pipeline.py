"""
tests/test_pipeline.py
----------------------
End-to-end integration test: parser → preflop engine → deviation log.
Uses synthetic hand histories; does NOT require real range data for most tests
(falls back gracefully when scenario not found).
"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import tempfile
from pathlib import Path

from core.parser import HandParser
from core.preflop.range_loader import RangeLoader, canonicalize_hand
from core.preflop.preflop_engine import PreflopEngine, DeviationSeverity
from core.deviation.deviation_log import DeviationLog
from pipeline import AnalysisPipeline


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

RANGES_DIR = Path(__file__).parent.parent / "data" / "preflop_ranges"

BTN_OPEN_HAND = """Poker Hand #HD2000000001: Hold'em No Limit ($1/$2) - 2024/04/01 09:00:00
Table 'Table1' 6-Max Seat #3 is the button
Seat 1: Alice ($200 in chips)
Seat 2: Bob ($200 in chips)
Seat 3: Hero ($200 in chips)
Seat 4: Dave ($200 in chips)
Seat 5: Eve ($200 in chips)
Seat 6: Frank ($200 in chips)
Dave: posts small blind $1
Eve: posts big blind $2
*** HOLE CARDS ***
Dealt to Hero [7c 2d]
Frank: folds
Alice: folds
Bob: folds
Hero: raises $4 to $6
Dave: folds
Eve: folds
Hero collected $4 from pot
*** SUMMARY ***
Total pot $4 | Rake $0
"""

BTN_OPEN_GTO_HAND = """Poker Hand #HD2000000002: Hold'em No Limit ($1/$2) - 2024/04/01 09:01:00
Table 'Table1' 6-Max Seat #3 is the button
Seat 1: Alice ($200 in chips)
Seat 2: Bob ($200 in chips)
Seat 3: Hero ($200 in chips)
Seat 4: Dave ($200 in chips)
Seat 5: Eve ($200 in chips)
Seat 6: Frank ($200 in chips)
Dave: posts small blind $1
Eve: posts big blind $2
*** HOLE CARDS ***
Dealt to Hero [Ah Kd]
Frank: folds
Alice: folds
Bob: folds
Hero: raises $4 to $6
Dave: folds
Eve: folds
Hero collected $4 from pot
*** SUMMARY ***
Total pot $4 | Rake $0
"""

BB_DEFEND_HAND = """Poker Hand #HD2000000003: Hold'em No Limit ($1/$2) - 2024/04/01 09:02:00
Table 'Table2' 6-Max Seat #1 is the button
Seat 1: Alice ($200 in chips)
Seat 2: Bob ($200 in chips)
Seat 3: Hero ($200 in chips)
Seat 4: Dave ($200 in chips)
Seat 5: Eve ($200 in chips)
Seat 6: Frank ($200 in chips)
Eve: posts small blind $1
Frank: posts big blind $2
*** HOLE CARDS ***
Dealt to Hero [Qh Jh]
Alice: raises $6 to $6
Bob: folds
Dave: folds
Eve: folds
Hero: calls $4
*** FLOP *** [Ts 9c 2h]
Hero: checks
Alice: bets $8
Hero: folds
*** SUMMARY ***
Total pot $12 | Rake $0
"""


# ---------------------------------------------------------------------------
# Unit: RangeLoader
# ---------------------------------------------------------------------------

class TestRangeLoader:

    def setup_method(self):
        self.loader = RangeLoader(RANGES_DIR)

    def test_index_built(self):
        assert len(self.loader._index) > 0

    def test_load_btn_rfi(self):
        entry = self.loader.get("BTN", "RFI", stack_depth_bb=100)
        assert entry is not None
        assert entry.position == "BTN"

    def test_get_frequency_known_hand(self):
        entry = self.loader.get("BTN", "RFI", stack_depth_bb=100)
        freq = entry.get_frequency("raise_2.5bb", "AA")
        assert freq == 1.0

    def test_get_frequency_bluff_trash(self):
        entry = self.loader.get("BTN", "RFI", stack_depth_bb=100)
        freq = entry.get_frequency("raise_2.5bb", "72o")
        assert freq == 0.0

    def test_primary_action_premium(self):
        entry = self.loader.get("BTN", "RFI", stack_depth_bb=100)
        action = entry.get_primary_action("AKs")
        assert action == "raise_2.5bb"

    def test_ev_lookup(self):
        entry = self.loader.get("BTN", "RFI", stack_depth_bb=100)
        ev = entry.get_ev("AA")
        assert ev is not None and ev > 3.0

    def test_get_by_scenario(self):
        entry = self.loader.get_by_scenario("BTN_RFI")
        assert entry is not None

    def test_get_by_scenario_depth_fallback(self):
        entry = self.loader.get_by_scenario("BTN_RFI", stack_depth_bb=87)
        assert entry is not None

    def test_get_depth_fallback(self):
        entry = self.loader.get("BTN", "RFI", stack_depth_bb=87)
        assert entry is not None

    def test_list_scenarios(self):
        scenarios = self.loader.list_scenarios()
        assert len(scenarios) >= 1
        assert "btn_rfi" in [s.lower() for s in scenarios]


# ---------------------------------------------------------------------------
# Unit: canonicalize_hand
# ---------------------------------------------------------------------------

class TestHandCanonicalisation:
    def test_hole_cards_offsuit(self):
        assert canonicalize_hand("AhKd") == "AKo"

    def test_hole_cards_suited(self):
        assert canonicalize_hand("AcKc") == "AKs"

    def test_already_canonical(self):
        assert canonicalize_hand("AKo") == "AKo"
        assert canonicalize_hand("AKs") == "AKs"
        assert canonicalize_hand("AA") == "AA"

    def test_rank_ordering(self):
        # Higher rank always first
        assert canonicalize_hand("2hAd") == "A2o"
        assert canonicalize_hand("KdAh") == "AKo"

    def test_pair(self):
        assert canonicalize_hand("AsAd") == "AA"
        assert canonicalize_hand("AA") == "AA"

    def test_two_char_no_suit(self):
        assert canonicalize_hand("AK") == "AKo"


# ---------------------------------------------------------------------------
# Unit: PreflopEngine
# ---------------------------------------------------------------------------

class TestPreflopEngine:

    def setup_method(self):
        self.loader = RangeLoader(RANGES_DIR)
        self.engine = PreflopEngine(self.loader, hero_name="Hero")
        self.parser = HandParser(hero_name="Hero")

    def test_btn_open_trash_flagged(self):
        hands = self.parser.parse_text(BTN_OPEN_HAND)
        analyses = self.engine.analyse_hand(hands[0])
        assert len(analyses) == 1
        a = analyses[0]
        assert a.scenario == "BTN_RFI"
        assert a.scenario_found is True
        # 72o raised from BTN is a pure deviation
        assert a.is_deviation is True
        assert a.severity != DeviationSeverity.NONE

    def test_btn_open_aks_not_flagged(self):
        hands = self.parser.parse_text(BTN_OPEN_GTO_HAND)
        analyses = self.engine.analyse_hand(hands[0])
        assert len(analyses) == 1
        a = analyses[0]
        assert a.is_deviation is False
        assert a.severity == DeviationSeverity.NONE

    def test_hero_hand_canonical(self):
        hands = self.parser.parse_text(BTN_OPEN_HAND)
        analyses = self.engine.analyse_hand(hands[0])
        assert analyses[0].hero_hand == "72o"

    def test_hero_position_detected(self):
        hands = self.parser.parse_text(BTN_OPEN_HAND)
        analyses = self.engine.analyse_hand(hands[0])
        assert analyses[0].hero_position == "BTN"

    def test_bb_vs_btn_scenario_detected(self):
        hands = self.parser.parse_text(BB_DEFEND_HAND)
        analyses = self.engine.analyse_hand(hands[0])
        assert len(analyses) == 1
        a = analyses[0]
        assert a.hero_position == "BB"
        assert a.scenario == "BB_vs_BTN_steal"
        assert a.scenario_found is True

    def test_no_hero_cards_returns_empty(self):
        """Hand without hero hole cards should return empty analyses."""
        hand = self.parser.parse_text(BTN_OPEN_HAND)[0]
        hand.hero_seat.hole_cards = None
        analyses = self.engine.analyse_hand(hand)
        assert analyses == []


# ---------------------------------------------------------------------------
# Unit: DeviationLog
# ---------------------------------------------------------------------------

class TestDeviationLog:

    def setup_method(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db = DeviationLog(self.tmp.name)
        self.parser = HandParser(hero_name="Hero")
        self.loader = RangeLoader(RANGES_DIR)
        self.engine = PreflopEngine(self.loader, hero_name="Hero")

    def teardown_method(self):
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_insert_hand(self):
        hand = self.parser.parse_text(BTN_OPEN_HAND)[0]
        is_new = self.db.insert_hand(hand)
        assert is_new is True

    def test_duplicate_hand_not_double_inserted(self):
        hand = self.parser.parse_text(BTN_OPEN_HAND)[0]
        self.db.insert_hand(hand)
        is_new = self.db.insert_hand(hand)
        assert is_new is False

    def test_hand_exists(self):
        hand = self.parser.parse_text(BTN_OPEN_HAND)[0]
        assert not self.db.hand_exists(hand.hand_id)
        self.db.insert_hand(hand)
        assert self.db.hand_exists(hand.hand_id)

    def test_insert_and_query_preflop_analysis(self):
        hand = self.parser.parse_text(BTN_OPEN_HAND)[0]
        analyses = self.engine.analyse_hand(hand)
        self.db.insert_hand(hand)
        self.db.insert_preflop_analyses(analyses)
        df = self.db.query_deviations(min_severity="minor")
        assert len(df) >= 1
        assert "gto_actions_json" in df.columns

    def test_query_preflop_analyses_includes_non_deviations(self):
        hand_1 = self.parser.parse_text(BTN_OPEN_HAND)[0]
        hand_2 = self.parser.parse_text(BTN_OPEN_GTO_HAND)[0]
        analyses_1 = self.engine.analyse_hand(hand_1)
        analyses_2 = self.engine.analyse_hand(hand_2)

        self.db.insert_hand(hand_1)
        self.db.insert_preflop_analyses(analyses_1)
        self.db.insert_hand(hand_2)
        self.db.insert_preflop_analyses(analyses_2)

        df = self.db.query_preflop_analyses(limit=20)
        assert len(df) >= 2
        assert {0, 1}.issubset(set(df["is_deviation"].astype(int).tolist()))

    def test_list_hands_with_preflop_summary(self):
        hand = self.parser.parse_text(BTN_OPEN_HAND)[0]
        analyses = self.engine.analyse_hand(hand)
        self.db.insert_hand(hand)
        self.db.insert_preflop_analyses(analyses)

        df = self.db.list_hands_with_preflop_summary(limit=10)
        assert "preflop_decisions" in df.columns
        assert "preflop_deviations" in df.columns
        assert "max_severity" in df.columns
        assert len(df[df["hand_id"] == hand.hand_id]) == 1

    def test_query_filter_by_position(self):
        hand = self.parser.parse_text(BTN_OPEN_HAND)[0]
        analyses = self.engine.analyse_hand(hand)
        self.db.insert_hand(hand)
        self.db.insert_preflop_analyses(analyses)
        df_btn = self.db.query_deviations(position="BTN")
        df_utg = self.db.query_deviations(position="UTG")
        assert len(df_btn) >= 1
        assert len(df_utg) == 0

    def test_summary_stats_structure(self):
        hand = self.parser.parse_text(BTN_OPEN_HAND)[0]
        analyses = self.engine.analyse_hand(hand)
        self.db.insert_hand(hand)
        self.db.insert_preflop_analyses(analyses)
        stats = self.db.summary_stats()
        assert "total_hands_analysed" in stats
        assert "total_preflop_deviations" in stats
        assert "total_ev_loss_bb" in stats
        assert stats["total_hands_analysed"] == 1


# ---------------------------------------------------------------------------
# Integration: full pipeline
# ---------------------------------------------------------------------------

class TestPipeline:

    def setup_method(self):
        self.tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.pipeline = AnalysisPipeline(
            hero_name="Hero",
            ranges_dir=RANGES_DIR,
            db_path=self.tmp_db.name,
            verbose=False,
        )

    def teardown_method(self):
        Path(self.tmp_db.name).unlink(missing_ok=True)

    def test_run_text_two_hands(self):
        text = BTN_OPEN_HAND + "\n\n" + BTN_OPEN_GTO_HAND
        results = self.pipeline.run_text(text)
        assert results.hands_parsed == 2
        assert results.hands_new == 2
        assert results.preflop_decisions == 2

    def test_deviation_detected_for_trash(self):
        results = self.pipeline.run_text(BTN_OPEN_HAND)
        assert results.preflop_deviations == 1

    def test_no_deviation_for_aks(self):
        results = self.pipeline.run_text(BTN_OPEN_GTO_HAND)
        assert results.preflop_deviations == 0

    def test_skip_duplicates(self):
        self.pipeline.run_text(BTN_OPEN_HAND)
        results2 = self.pipeline.run_text(BTN_OPEN_HAND)
        assert results2.hands_skipped == 1
        assert results2.hands_new == 0

    def test_ev_loss_accumulated(self):
        results = self.pipeline.run_text(BTN_OPEN_HAND)
        assert results.total_ev_loss_bb > 0

    def test_query_worst_spots(self):
        self.pipeline.run_text(BTN_OPEN_HAND)
        df = self.pipeline.query_worst_spots(min_severity="minor")
        assert len(df) >= 1
        assert "ev_loss_bb" in df.columns

    def test_summary_stats_after_run(self):
        self.pipeline.run_text(BTN_OPEN_HAND + "\n\n" + BTN_OPEN_GTO_HAND)
        stats = self.pipeline.get_summary_stats()
        assert stats["total_hands_analysed"] == 2
        assert stats["total_preflop_deviations"] >= 1

    def test_hero_alias_from_dealt_to_line(self):
        alias_pipeline = AnalysisPipeline(
            hero_name="DeuceySevens",
            ranges_dir=RANGES_DIR,
            db_path=self.tmp_db.name,
            verbose=False,
        )
        results = alias_pipeline.run_text(BTN_OPEN_HAND)
        assert results.hands_parsed == 1
        assert results.preflop_decisions == 1

    def test_duplicate_hand_backfills_missing_preflop_analysis(self):
        # Simulate old import state: hand exists but no preflop rows.
        hand = self.pipeline.parser.parse_text(BTN_OPEN_HAND)[0]
        self.pipeline.db.insert_hand(hand)
        assert self.pipeline.db.has_preflop_analysis(hand.hand_id) is False

        results = self.pipeline.run_text(BTN_OPEN_HAND)
        assert results.hands_skipped == 1
        assert results.preflop_decisions == 1
        assert self.pipeline.db.has_preflop_analysis(hand.hand_id) is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
