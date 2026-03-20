"""
deviation_log.py
----------------
Persists hand analysis results (preflop deviations, postflop deviations)
to a local SQLite database.

Schema
------
    hands           — one row per parsed hand (metadata)
    preflop_analysis — one row per hero preflop decision
    postflop_analysis — one row per hero postflop decision (filled by postflop engine)
    deviations       — unified view of all mistakes, queryable by severity/position/hand

Usage:
    db = DeviationLog("data/sessions.db")
    db.insert_hand(parsed_hand)
    db.insert_preflop_analyses(analyses)
    df = db.query_deviations(min_severity="moderate")
"""

from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Generator, Optional

import pandas as pd

from ..parser.models import ParsedHand
from ..preflop.preflop_engine import DeviationSeverity, PreflopAnalysis


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS hands (
    hand_id          TEXT PRIMARY KEY,
    site             TEXT NOT NULL,
    game_type        TEXT NOT NULL,
    timestamp        TEXT,
    tournament_id    TEXT,
    level            INTEGER,
    table_name       TEXT,
    big_blind_chips  REAL,
    hero_name        TEXT,
    hero_position    TEXT,
    hero_stack_bb    REAL,
    effective_stack_bb REAL,
    hero_cards       TEXT,
    board_flop       TEXT,
    board_turn       TEXT,
    board_river      TEXT,
    is_multiway      INTEGER DEFAULT 0,
    num_players_postflop INTEGER DEFAULT 0,
    run_it_twice     INTEGER DEFAULT 0,
    total_pot_chips  REAL,
    rake_chips       REAL,
    inserted_at      TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS preflop_analysis (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    hand_id          TEXT NOT NULL REFERENCES hands(hand_id),
    hero_position    TEXT,
    hero_hand        TEXT,
    hero_action      TEXT,
    hero_action_normalised TEXT,
    hero_amount_bb   REAL,
    scenario         TEXT,
    scenario_found   INTEGER,
    gto_primary_action TEXT,
    gto_actions_json TEXT,   -- JSON: {"raise_2.5bb": 0.8, "fold": 0.2}
    gto_ev           REAL,
    hero_ev          REAL,
    is_deviation     INTEGER DEFAULT 0,
    ev_loss_bb       REAL DEFAULT 0.0,
    severity         TEXT DEFAULT 'none',
    note             TEXT,
    inserted_at      TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS postflop_analysis (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    hand_id          TEXT NOT NULL REFERENCES hands(hand_id),
    street           TEXT,
    hero_position    TEXT,
    hero_hand        TEXT,
    board            TEXT,
    hero_action      TEXT,
    hero_amount_bb   REAL,
    pot_bb           REAL,
    spr              REAL,
    is_multiway      INTEGER DEFAULT 0,
    engine_used      TEXT,
    recommended_actions_json TEXT,
    gto_ev           REAL,
    hero_ev          REAL,
    is_deviation     INTEGER DEFAULT 0,
    ev_loss_bb       REAL DEFAULT 0.0,
    severity         TEXT DEFAULT 'none',
    confidence       REAL,
    note             TEXT,
    inserted_at      TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_preflop_hand_id   ON preflop_analysis(hand_id);
CREATE INDEX IF NOT EXISTS idx_postflop_hand_id  ON postflop_analysis(hand_id);
CREATE INDEX IF NOT EXISTS idx_preflop_severity  ON preflop_analysis(severity);
CREATE INDEX IF NOT EXISTS idx_postflop_severity ON postflop_analysis(severity);
CREATE INDEX IF NOT EXISTS idx_hands_timestamp   ON hands(timestamp);
CREATE INDEX IF NOT EXISTS idx_hands_hero_pos    ON hands(hero_position);
"""


# ---------------------------------------------------------------------------
# DeviationLog
# ---------------------------------------------------------------------------

class DeviationLog:
    """
    SQLite-backed store for all hand analysis results.
    Thread-safe via connection-per-call pattern (WAL mode).
    """

    def __init__(self, db_path: str | Path = "data/sessions.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    # ------------------------------------------------------------------
    # Insertion
    # ------------------------------------------------------------------

    def insert_hand(self, hand: ParsedHand) -> bool:
        """
        Insert or replace a hand record.
        Returns True if new, False if already existed.
        """
        hero = hand.hero_seat
        board_flop = " ".join(hand.flop.board_cards) if hand.flop else None
        board_turn = " ".join(hand.turn.board_cards) if hand.turn else None
        board_river = (" ".join(hand.river.board_cards) if hand.river else
                       hand.run_it_twice.river_card_1 if hand.run_it_twice.enabled else None)

        with self._conn() as conn:
            existing = conn.execute(
                "SELECT 1 FROM hands WHERE hand_id = ?", (hand.hand_id,)
            ).fetchone()

            conn.execute("""
                INSERT OR REPLACE INTO hands (
                    hand_id, site, game_type, timestamp, tournament_id, level,
                    table_name, big_blind_chips, hero_name, hero_position,
                    hero_stack_bb, effective_stack_bb, hero_cards,
                    board_flop, board_turn, board_river,
                    is_multiway, num_players_postflop, run_it_twice,
                    total_pot_chips, rake_chips
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                hand.hand_id,
                hand.site.value,
                hand.game_type.value,
                hand.timestamp,
                hand.tournament_id,
                hand.level,
                hand.table_name,
                hand.big_blind_chips,
                hand.hero_name,
                hero.position.value if hero else None,
                hero.stack_bb if hero else None,
                hand.effective_stack_bb,
                " ".join(hero.hole_cards) if hero and hero.hole_cards else None,
                board_flop,
                board_turn,
                board_river,
                int(hand.is_multiway),
                hand.num_players_postflop,
                int(hand.run_it_twice.enabled),
                hand.total_pot_chips,
                hand.rake_chips,
            ))
            return existing is None

    def insert_preflop_analyses(self, analyses: list[PreflopAnalysis]) -> None:
        """Bulk-insert preflop analysis results."""
        import json
        rows = []
        for a in analyses:
            rows.append((
                a.hand_id,
                a.hero_position,
                a.hero_hand,
                a.hero_action,
                a.hero_action_normalised,
                a.hero_amount_bb,
                a.scenario,
                int(a.scenario_found),
                a.gto_primary_action,
                json.dumps(a.gto_actions),
                a.gto_ev,
                a.hero_ev,
                int(a.is_deviation),
                a.ev_loss_bb,
                a.severity.value,
                a.note,
            ))

        with self._conn() as conn:
            conn.executemany("""
                INSERT INTO preflop_analysis (
                    hand_id, hero_position, hero_hand, hero_action,
                    hero_action_normalised, hero_amount_bb,
                    scenario, scenario_found, gto_primary_action,
                    gto_actions_json, gto_ev, hero_ev,
                    is_deviation, ev_loss_bb, severity, note
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, rows)

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def query_deviations(
        self,
        min_severity: str = "minor",
        position: Optional[str] = None,
        hand: Optional[str] = None,
        limit: int = 500,
    ) -> pd.DataFrame:
        """
        Return all preflop deviations meeting the criteria as a DataFrame.

        min_severity: "minor" | "moderate" | "major" | "critical"
        position:     filter by hero position, e.g. "BTN"
        hand:         filter by hero hand, e.g. "AKo"
        """
        severity_rank = {
            "none": 0, "minor": 1, "moderate": 2, "major": 3, "critical": 4
        }
        min_rank = severity_rank.get(min_severity.lower(), 1)
        qualifying = [s for s, r in severity_rank.items() if r >= min_rank]
        placeholders = ",".join("?" * len(qualifying))

        where_clauses = [f"severity IN ({placeholders})"]
        params: list = list(qualifying)

        if position:
            where_clauses.append("p.hero_position = ?")
            params.append(position.upper())
        if hand:
            where_clauses.append("hero_hand = ?")
            params.append(hand)

        params.append(limit)
        sql = f"""
            SELECT
                p.hand_id,
                h.timestamp,
                h.site,
                h.game_type,
                p.hero_position,
                p.hero_hand,
                p.hero_action,
                p.hero_action_normalised,
                p.hero_amount_bb,
                p.scenario,
                p.gto_primary_action,
                p.gto_actions_json,
                p.gto_ev,
                p.hero_ev,
                p.ev_loss_bb,
                p.severity,
                p.note,
                h.hero_stack_bb,
                h.effective_stack_bb,
                h.is_multiway
            FROM preflop_analysis p
            JOIN hands h ON h.hand_id = p.hand_id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY p.ev_loss_bb DESC
            LIMIT ?
        """
        with self._conn() as conn:
            return pd.read_sql_query(sql, conn, params=params)

    def query_preflop_analyses(
        self,
        hand_id: Optional[str] = None,
        position: Optional[str] = None,
        limit: int = 5000,
    ) -> pd.DataFrame:
        """
        Return all preflop decision rows (including correct decisions),
        optionally filtered by hand ID and/or hero position.
        """
        where_clauses: list[str] = []
        params: list = []

        if hand_id:
            where_clauses.append("p.hand_id = ?")
            params.append(hand_id)
        if position:
            where_clauses.append("p.hero_position = ?")
            params.append(position.upper())

        where_sql = ""
        if where_clauses:
            where_sql = "WHERE " + " AND ".join(where_clauses)

        params.append(limit)
        sql = f"""
            SELECT
                p.id,
                p.hand_id,
                h.timestamp,
                h.site,
                h.game_type,
                h.hero_cards,
                h.is_multiway,
                p.hero_position,
                p.hero_hand,
                p.hero_action,
                p.hero_action_normalised,
                p.hero_amount_bb,
                p.scenario,
                p.scenario_found,
                p.gto_primary_action,
                p.gto_actions_json,
                p.gto_ev,
                p.hero_ev,
                p.is_deviation,
                p.ev_loss_bb,
                p.severity,
                p.note
            FROM preflop_analysis p
            JOIN hands h ON h.hand_id = p.hand_id
            {where_sql}
            ORDER BY h.timestamp DESC, p.id DESC
            LIMIT ?
        """
        with self._conn() as conn:
            return pd.read_sql_query(sql, conn, params=params)

    def list_hands_with_preflop_summary(self, limit: int = 500) -> pd.DataFrame:
        """
        List parsed hands with preflop summary metrics for hand review panels.
        Includes hands with and without preflop analysis rows.
        """
        sql = """
            SELECT
                h.hand_id,
                h.timestamp,
                h.site,
                h.game_type,
                h.hero_position,
                h.hero_cards,
                h.is_multiway,
                COUNT(p.id) AS preflop_decisions,
                COALESCE(SUM(CASE WHEN p.is_deviation = 1 THEN 1 ELSE 0 END), 0)
                    AS preflop_deviations,
                COALESCE(SUM(p.ev_loss_bb), 0.0) AS total_ev_loss_bb,
                CASE MAX(
                    CASE p.severity
                        WHEN 'critical' THEN 4
                        WHEN 'major' THEN 3
                        WHEN 'moderate' THEN 2
                        WHEN 'minor' THEN 1
                        ELSE 0
                    END
                )
                    WHEN 4 THEN 'critical'
                    WHEN 3 THEN 'major'
                    WHEN 2 THEN 'moderate'
                    WHEN 1 THEN 'minor'
                    ELSE 'none'
                END AS max_severity
            FROM hands h
            LEFT JOIN preflop_analysis p ON p.hand_id = h.hand_id
            GROUP BY h.hand_id
            ORDER BY h.timestamp DESC
            LIMIT ?
        """
        with self._conn() as conn:
            return pd.read_sql_query(sql, conn, params=[limit])

    def summary_stats(self) -> dict:
        """
        Return aggregate stats across all analysed hands.
        Useful for the dashboard summary cards.
        """
        with self._conn() as conn:
            total_hands = conn.execute("SELECT COUNT(*) FROM hands").fetchone()[0]
            total_deviations = conn.execute(
                "SELECT COUNT(*) FROM preflop_analysis WHERE is_deviation = 1"
            ).fetchone()[0]
            total_ev_loss = conn.execute(
                "SELECT COALESCE(SUM(ev_loss_bb), 0) FROM preflop_analysis"
            ).fetchone()[0]
            by_severity = conn.execute("""
                SELECT severity, COUNT(*), COALESCE(SUM(ev_loss_bb), 0)
                FROM preflop_analysis
                WHERE is_deviation = 1
                GROUP BY severity
            """).fetchall()
            worst_spots = conn.execute("""
                SELECT hero_position, hero_hand, scenario, AVG(ev_loss_bb) as avg_loss,
                       COUNT(*) as occurrences
                FROM preflop_analysis
                WHERE is_deviation = 1
                GROUP BY hero_position, hero_hand, scenario
                HAVING occurrences >= 2
                ORDER BY avg_loss DESC
                LIMIT 10
            """).fetchall()

        return {
            "total_hands_analysed": total_hands,
            "total_preflop_deviations": total_deviations,
            "total_ev_loss_bb": round(total_ev_loss, 2),
            "by_severity": {row[0]: {"count": row[1], "ev_loss": round(row[2], 2)}
                            for row in by_severity},
            "worst_spots": [
                {"position": r[0], "hand": r[1], "scenario": r[2],
                 "avg_loss_bb": round(r[3], 3), "occurrences": r[4]}
                for r in worst_spots
            ],
        }

    def get_hand(self, hand_id: str) -> Optional[dict]:
        """Retrieve a single hand record by ID."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM hands WHERE hand_id = ?", (hand_id,)
            ).fetchone()
            if row:
                cols = [d[0] for d in conn.execute(
                    "SELECT * FROM hands LIMIT 0").description]
                return dict(zip(cols, row))
        return None

    def hand_exists(self, hand_id: str) -> bool:
        with self._conn() as conn:
            return bool(conn.execute(
                "SELECT 1 FROM hands WHERE hand_id = ?", (hand_id,)
            ).fetchone())

    def has_preflop_analysis(self, hand_id: str) -> bool:
        with self._conn() as conn:
            return bool(conn.execute(
                "SELECT 1 FROM preflop_analysis WHERE hand_id = ? LIMIT 1", (hand_id,)
            ).fetchone())

    def clear_all(self) -> None:
        """Wipe all data. Useful for testing."""
        with self._conn() as conn:
            conn.execute("DELETE FROM postflop_analysis")
            conn.execute("DELETE FROM preflop_analysis")
            conn.execute("DELETE FROM hands")

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)

    @contextmanager
    def _conn(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
