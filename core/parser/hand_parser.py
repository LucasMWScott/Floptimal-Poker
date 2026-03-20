"""
hand_parser.py
--------------
Public API for the parser layer.

Usage
-----
    from core.parser import HandParser
    import pandas as pd

    parser = HandParser(hero_name="YourScreenName")

    # Parse a single file
    hands = parser.parse_file("path/to/session.txt")

    # Parse an entire directory of files
    hands = parser.parse_directory("path/to/hand_histories/")

    # Convert to DataFrame for analysis
    from core.parser.normalizer import to_dataframe
    df = to_dataframe(hands)

Architecture
------------
    HandParser
        ├── detects site from first line of each hand block
        ├── dispatches to GGPokerParser or KKPokerParser
        ├── calls Normalizer on each ParsedHand
        └── returns list[ParsedHand]
"""

from __future__ import annotations
import re
from pathlib import Path
from typing import Optional

from .models import ParsedHand, Site
from .base_parser import BaseHandParser
from .ggpoker_parser import GGPokerParser
from .kkpoker_parser import KKPokerParser
from .normalizer import normalize


# A hand block starts with a site-specific hand header.
# We split on these lines to separate multi-hand files.
HAND_SPLIT_PATTERNS = [
    re.compile(r"^Poker Hand #HD\d+"),    # GGPoker
    re.compile(r"^KKPoker Hand #\d+"),    # KKPoker
]


class HandParser:
    """
    Top-level parser. Accepts file paths or raw strings; auto-detects
    the site for each hand block; returns normalised ParsedHand objects.
    """

    def __init__(self, hero_name: str):
        self.hero_name = hero_name
        self._parsers: list[BaseHandParser] = [
            GGPokerParser(hero_name),
            KKPokerParser(hero_name),
        ]

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def parse_file(self, path: str | Path) -> list[ParsedHand]:
        """
        Parse all hands in a single .txt hand history file.
        Returns an empty list (with a warning printed) if the file
        cannot be read or contains no recognisable hand blocks.
        """
        path = Path(path)
        if not path.exists():
            print(f"[HandParser] File not found: {path}")
            return []
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            print(f"[HandParser] Could not read {path}: {e}")
            return []
        return self.parse_text(raw)

    def parse_directory(
        self,
        directory: str | Path,
        glob: str = "**/*.txt",
    ) -> list[ParsedHand]:
        """
        Recursively parse all .txt files in a directory.
        Returns all ParsedHand objects sorted by timestamp (best-effort).
        """
        directory = Path(directory)
        all_hands: list[ParsedHand] = []
        for file_path in sorted(directory.glob(glob)):
            hands = self.parse_file(file_path)
            all_hands.extend(hands)
        # Sort by timestamp string (ISO-like; lexicographic sort works)
        all_hands.sort(key=lambda h: h.timestamp or "")
        return all_hands

    def parse_text(self, raw_text: str) -> list[ParsedHand]:
        """
        Parse raw text that may contain one or more hand blocks.
        Splits on hand header lines, dispatches each block to the
        appropriate site parser, and normalises the result.
        """
        blocks = _split_into_hand_blocks(raw_text)
        hands: list[ParsedHand] = []
        for block in blocks:
            if not block.strip():
                continue
            hand = self._parse_single_hand(block)
            if hand is not None:
                normalize(hand)
                hands.append(hand)
        return hands

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _parse_single_hand(self, raw_hand: str) -> Optional[ParsedHand]:
        for parser in self._parsers:
            if parser.can_parse(raw_hand):
                try:
                    return parser.parse_hand(raw_hand)
                except Exception as exc:
                    # Never crash on a single bad hand; log and continue
                    hand_id = _quick_extract_id(raw_hand)
                    print(f"[HandParser] ERROR parsing hand {hand_id}: {exc}")
                    # Return a minimal shell so the hand ID is at least logged
                    hand = ParsedHand(hand_id=hand_id, site=parser.site,
                                     game_type=parser.site.value,  # type: ignore
                                     raw_text=raw_hand)
                    hand.parse_warnings.append(f"Parse exception: {exc}")
                    return hand
        # No parser recognised the hand
        first_line = raw_hand.strip().splitlines()[0] if raw_hand.strip() else ""
        print(f"[HandParser] No parser recognised hand starting with: {first_line[:60]}")
        return None


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

def _split_into_hand_blocks(raw: str) -> list[str]:
    """
    Split a multi-hand file into individual hand text blocks.
    A new block starts whenever a line matches any of the header patterns.
    """
    lines = raw.splitlines(keepends=True)
    blocks: list[str] = []
    current_lines: list[str] = []

    for line in lines:
        is_header = any(p.match(line.strip()) for p in HAND_SPLIT_PATTERNS)
        if is_header and current_lines:
            blocks.append("".join(current_lines))
            current_lines = [line]
        else:
            current_lines.append(line)

    if current_lines:
        blocks.append("".join(current_lines))

    return blocks


def _quick_extract_id(raw: str) -> str:
    """Best-effort hand ID extraction for error reporting."""
    m = re.search(r"#(HD\d+|\d{9,})", raw[:200])
    return m.group(1) if m else "UNKNOWN"
