"""
pipeline.py
-----------
The main analysis pipeline. Wires together:

    HandParser → PreflopEngine → DeviationLog

Usage (command line):
    python pipeline.py path/to/hand_history.txt --hero YourScreenName

Usage (programmatic):
    from pipeline import AnalysisPipeline

    pipeline = AnalysisPipeline(
        hero_name="YourScreenName",
        ranges_dir="data/preflop_ranges",
        db_path="data/sessions.db",
    )
    results = pipeline.run_file("path/to/history.txt")
    print(results.summary())
"""

from __future__ import annotations
import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from core.parser import HandParser, ParsedHand
from core.preflop.range_loader import RangeLoader
from core.preflop.preflop_engine import PreflopEngine, PreflopAnalysis
from core.deviation.deviation_log import DeviationLog


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class PipelineResults:
    hands_parsed: int = 0
    hands_new: int = 0
    hands_skipped: int = 0       # Already in DB
    parse_errors: int = 0
    preflop_decisions: int = 0
    preflop_deviations: int = 0
    total_ev_loss_bb: float = 0.0
    failed_hands: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = [
            "=" * 52,
            "  GTO Analyzer — Session Results",
            "=" * 52,
            f"  Hands parsed:          {self.hands_parsed}",
            f"  New (inserted):        {self.hands_new}",
            f"  Skipped (duplicate):   {self.hands_skipped}",
            f"  Parse errors:          {self.parse_errors}",
            "",
            f"  Preflop decisions:     {self.preflop_decisions}",
            f"  Preflop deviations:    {self.preflop_deviations}",
            f"  Estimated EV loss:     {self.total_ev_loss_bb:.2f} BB",
            "=" * 52,
        ]
        if self.failed_hands:
            lines.append(f"  Failed hand IDs: {', '.join(self.failed_hands[:5])}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

class AnalysisPipeline:
    """
    Orchestrates the full parse → analyse → store flow.

    skip_duplicates: If True (default), hands already in the DB are skipped.
    This means you can safely re-run on the same file without double-counting.
    """

    def __init__(
        self,
        hero_name: str,
        ranges_dir: str | Path = "data/preflop_ranges",
        db_path: str | Path = "data/sessions.db",
        skip_duplicates: bool = True,
        verbose: bool = True,
    ):
        self.hero_name = hero_name
        self.skip_duplicates = skip_duplicates
        self.verbose = verbose

        self.parser = HandParser(hero_name=hero_name)
        self.range_loader = RangeLoader(ranges_dir)
        self.preflop_engine = PreflopEngine(self.range_loader, hero_name=hero_name)
        self.db = DeviationLog(db_path)

        if verbose:
            scenarios = self.range_loader.list_scenarios()
            print(f"[Pipeline] Loaded {len(scenarios)} preflop scenarios from {ranges_dir}")

    def run_file(self, file_path: str | Path) -> PipelineResults:
        """Parse and analyse a single hand history file."""
        file_path = Path(file_path)
        if not file_path.exists():
            print(f"[Pipeline] ERROR: File not found: {file_path}")
            return PipelineResults()

        if self.verbose:
            print(f"[Pipeline] Processing: {file_path.name}")

        hands = self.parser.parse_file(file_path)
        return self._process_hands(hands)

    def run_directory(
        self,
        directory: str | Path,
        glob: str = "**/*.txt",
    ) -> PipelineResults:
        """Parse and analyse all hand history files in a directory."""
        directory = Path(directory)
        total = PipelineResults()

        files = sorted(directory.glob(glob))
        if self.verbose:
            print(f"[Pipeline] Found {len(files)} files in {directory}")

        for fp in files:
            if self.verbose:
                print(f"  → {fp.name}")
            result = self.run_file(fp)
            # Merge results
            total.hands_parsed += result.hands_parsed
            total.hands_new += result.hands_new
            total.hands_skipped += result.hands_skipped
            total.parse_errors += result.parse_errors
            total.preflop_decisions += result.preflop_decisions
            total.preflop_deviations += result.preflop_deviations
            total.total_ev_loss_bb += result.total_ev_loss_bb
            total.failed_hands.extend(result.failed_hands)

        return total

    def run_text(self, raw_text: str) -> PipelineResults:
        """Parse and analyse raw hand history text (useful for testing/UI paste)."""
        hands = self.parser.parse_text(raw_text)
        return self._process_hands(hands)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _process_hands(self, hands: list[ParsedHand]) -> PipelineResults:
        results = PipelineResults(hands_parsed=len(hands))

        for hand in hands:
            if hand.parse_warnings:
                for w in hand.parse_warnings:
                    if self.verbose:
                        print(f"  [WARN] {hand.hand_id}: {w}")

            # Skip duplicates
            if self.skip_duplicates and self.db.hand_exists(hand.hand_id):
                try:
                    # Refresh metadata in case hero detection/parser logic improved.
                    self.db.insert_hand(hand)
                except Exception as e:
                    print(f"  [ERROR] Failed to refresh hand {hand.hand_id}: {e}")
                    results.parse_errors += 1

                if not self.db.has_preflop_analysis(hand.hand_id):
                    try:
                        analyses = self.preflop_engine.analyse_hand(hand)
                        if analyses:
                            self.db.insert_preflop_analyses(analyses)
                            results.preflop_decisions += len(analyses)
                            deviations = [a for a in analyses if a.is_deviation]
                            results.preflop_deviations += len(deviations)
                            results.total_ev_loss_bb += sum(a.ev_loss_bb for a in deviations)
                    except Exception as e:
                        print(f"  [ERROR] Preflop backfill failed for {hand.hand_id}: {e}")
                        results.parse_errors += 1
                results.hands_skipped += 1
                continue

            # Store hand metadata
            try:
                is_new = self.db.insert_hand(hand)
                results.hands_new += 1 if is_new else 0
            except Exception as e:
                print(f"  [ERROR] Failed to insert hand {hand.hand_id}: {e}")
                results.parse_errors += 1
                results.failed_hands.append(hand.hand_id)
                continue

            # Preflop analysis
            try:
                analyses = self.preflop_engine.analyse_hand(hand)
                if analyses:
                    self.db.insert_preflop_analyses(analyses)
                    results.preflop_decisions += len(analyses)
                    deviations = [a for a in analyses if a.is_deviation]
                    results.preflop_deviations += len(deviations)
                    results.total_ev_loss_bb += sum(a.ev_loss_bb for a in deviations)

                    if self.verbose and deviations:
                        for dev in deviations:
                            print(f"    ⚠  [{dev.severity.upper()}] {hand.hand_id}: "
                                  f"{dev.hero_position} {dev.hero_hand} — {dev.note}")
            except Exception as e:
                print(f"  [ERROR] Preflop analysis failed for {hand.hand_id}: {e}")
                results.parse_errors += 1

        return results

    def get_summary_stats(self) -> dict:
        """Retrieve aggregate stats from the DB."""
        return self.db.summary_stats()

    def query_worst_spots(
        self,
        min_severity: str = "moderate",
        position: Optional[str] = None,
    ):
        """Return a DataFrame of the worst preflop spots."""
        return self.db.query_deviations(
            min_severity=min_severity, position=position
        )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="GTO Analyzer — parse hand histories and find preflop leaks"
    )
    parser.add_argument("path", help="Hand history file or directory")
    parser.add_argument("--hero", required=True, help="Your screen name")
    parser.add_argument("--ranges", default="data/preflop_ranges",
                        help="Path to preflop ranges directory")
    parser.add_argument("--db", default="data/sessions.db",
                        help="Path to SQLite database")
    parser.add_argument("--min-severity", default="minor",
                        choices=["minor", "moderate", "major", "critical"],
                        help="Minimum severity for deviation report")
    parser.add_argument("--quiet", action="store_true",
                        help="Suppress per-hand output")
    args = parser.parse_args()

    pipeline = AnalysisPipeline(
        hero_name=args.hero,
        ranges_dir=args.ranges,
        db_path=args.db,
        verbose=not args.quiet,
    )

    input_path = Path(args.path)
    if input_path.is_dir():
        results = pipeline.run_directory(input_path)
    else:
        results = pipeline.run_file(input_path)

    print(results.summary())

    # Print worst spots
    df = pipeline.query_worst_spots(min_severity=args.min_severity)
    if not df.empty:
        print(f"\nTop deviations (≥ {args.min_severity}):")
        print(df[["hero_position", "hero_hand", "scenario",
                   "hero_action", "gto_primary_action",
                   "ev_loss_bb", "severity", "note"]
                 ].head(20).to_string(index=False))

    # Overall stats
    stats = pipeline.get_summary_stats()
    print(f"\nDB totals: {stats['total_hands_analysed']} hands, "
          f"{stats['total_preflop_deviations']} deviations, "
          f"{stats['total_ev_loss_bb']:.2f}bb total EV loss")


if __name__ == "__main__":
    main()
