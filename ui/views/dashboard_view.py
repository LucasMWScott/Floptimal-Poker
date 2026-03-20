"""
dashboard_view.py
-----------------
Main dashboard: session overview, EV-loss by position/hand heatmap,
and a sortable worst-spots table.
"""

from __future__ import annotations
from typing import TYPE_CHECKING

import customtkinter as ctk
import pandas as pd

if TYPE_CHECKING:
    from ..app import GTOAnalyzerApp

from core.deviation.deviation_log import DeviationLog
from ui.theme import (
    APP_BG as DARK_BG,
    CARD_BG,
    DANGER,
    FONT_BODY,
    FONT_HEADING,
    FONT_MONO,
    FONT_SMALL,
    FONT_SUBHEAD,
    PANEL_BG,
    SEVERITY_COLORS,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)

POSITIONS = ["UTG", "HJ", "CO", "BTN", "SB", "BB"]


class DashboardView(ctk.CTkFrame):

    def __init__(self, parent, db: DeviationLog, app: "GTOAnalyzerApp"):
        super().__init__(parent, fg_color=DARK_BG, corner_radius=0)
        self.db = db
        self.app = app
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build()

    def _build(self) -> None:
        # Header
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 0))
        ctk.CTkLabel(header, text="Dashboard",
                     font=FONT_HEADING, text_color=TEXT_PRIMARY).pack(side="left")

        # Scrollable body
        body = ctk.CTkScrollableFrame(self, fg_color=DARK_BG, corner_radius=0)
        body.grid(row=1, column=0, sticky="nsew", padx=0, pady=0)
        body.grid_columnconfigure(0, weight=1)

        # ── Row 0: KPI cards ──────────────────────────────────────────
        self._kpi_row = KPIRow(body, self.db)
        self._kpi_row.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))

        # ── Row 1: Position heat + severity breakdown ─────────────────
        mid = ctk.CTkFrame(body, fg_color="transparent")
        mid.grid(row=1, column=0, sticky="ew", padx=20, pady=8)
        mid.grid_columnconfigure(0, weight=2)
        mid.grid_columnconfigure(1, weight=1)

        self._pos_heat = PositionHeatmap(mid, self.db)
        self._pos_heat.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        self._severity_chart = SeverityBreakdown(mid, self.db)
        self._severity_chart.grid(row=0, column=1, sticky="nsew")

        # ── Row 2: Worst spots table ───────────────────────────────────
        ctk.CTkLabel(body, text="Biggest Leaks",
                     font=FONT_SUBHEAD, text_color=TEXT_PRIMARY).grid(
            row=2, column=0, sticky="w", padx=24, pady=(16, 4))

        self._leaks_table = DeviationTable(body, self.db)
        self._leaks_table.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 20))

    def refresh(self) -> None:
        self._kpi_row.refresh()
        self._pos_heat.refresh()
        self._severity_chart.refresh()
        self._leaks_table.refresh()


# ---------------------------------------------------------------------------
# KPI Row (4 summary cards)
# ---------------------------------------------------------------------------

class KPIRow(ctk.CTkFrame):

    def __init__(self, parent, db: DeviationLog):
        super().__init__(parent, fg_color="transparent")
        self.db = db
        self.grid_columnconfigure((0, 1, 2, 3), weight=1)
        self._cards: list[KPICard] = []
        kpis = [
            ("total_hands_analysed", "Hands Analysed", "", TEXT_PRIMARY),
            ("total_preflop_deviations", "Preflop Mistakes", "", DANGER),
            ("total_ev_loss_bb", "EV Lost (BB)", ".1f", WARNING),
            ("_win_rate_proxy", "Major+ Errors", "", "#fb923c"),
        ]
        for col, (key, label, fmt, color) in enumerate(kpis):
            card = KPICard(self, label=label, color=color, fmt=fmt)
            card.grid(row=0, column=col, padx=4, sticky="nsew")
            self._cards.append((key, card))

    def refresh(self) -> None:
        try:
            stats = self.db.summary_stats()
            major_plus = sum(
                v["count"] for k, v in stats.get("by_severity", {}).items()
                if k in ("major", "critical")
            )
            stats["_win_rate_proxy"] = major_plus
            for key, card in self._cards:
                val = stats.get(key, 0)
                card.set_value(val)
        except Exception:
            pass


class KPICard(ctk.CTkFrame):

    def __init__(self, parent, label: str, color: str, fmt: str = ""):
        super().__init__(parent, fg_color=CARD_BG, corner_radius=12)
        self._fmt = fmt
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(self, text=label, font=FONT_SMALL,
                     text_color=TEXT_MUTED).grid(row=0, column=0,
                     padx=14, pady=(12, 2), sticky="w")
        self._value_lbl = ctk.CTkLabel(self, text="—",
                                        font=("Inter", 26, "bold"),
                                        text_color=color)
        self._value_lbl.grid(row=1, column=0, padx=14, pady=(0, 12), sticky="w")

    def set_value(self, val) -> None:
        if isinstance(val, float) and self._fmt:
            text = f"{val:{self._fmt}}"
        else:
            text = str(int(val)) if isinstance(val, (int, float)) else str(val)
        self._value_lbl.configure(text=text)


# ---------------------------------------------------------------------------
# Position EV-loss heatmap (text-based grid)
# ---------------------------------------------------------------------------

class PositionHeatmap(ctk.CTkFrame):

    def __init__(self, parent, db: DeviationLog):
        super().__init__(parent, fg_color=PANEL_BG, corner_radius=12)
        self.db = db
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(self, text="EV Loss by Position",
                     font=FONT_SUBHEAD, text_color=TEXT_PRIMARY).grid(
            row=0, column=0, padx=14, pady=(12, 8), sticky="w")

        self._grid_frame = ctk.CTkFrame(self, fg_color="transparent")
        self._grid_frame.grid(row=1, column=0, padx=14, pady=(0, 12), sticky="ew")

    def refresh(self) -> None:
        # Clear old widgets
        for w in self._grid_frame.winfo_children():
            w.destroy()

        try:
            df = self.db.query_preflop_analyses(limit=50000)
        except Exception:
            return

        if df.empty:
            ctk.CTkLabel(self._grid_frame, text="No preflop analysis data yet. Import/re-import a session.",
                         font=FONT_SMALL, text_color=TEXT_MUTED).grid(row=0, column=0)
            return

        # Aggregate EV loss per position
        agg = df.groupby("hero_position")["ev_loss_bb"].agg(["sum", "count"]).reset_index()
        max_loss = float(agg["sum"].max() or 0.0)
        if max_loss <= 0:
            max_loss = 1.0

        for col, (_, row) in enumerate(agg.iterrows()):
            pos = row["hero_position"]
            total_loss = row["sum"]
            count = int(row["count"])
            intensity = total_loss / max_loss

            # Color: green → yellow → red based on intensity
            r = int(min(255, intensity * 2 * 255))
            g = int(min(255, (1 - intensity) * 2 * 255))
            cell_color = f"#{r:02x}{g:02x}40"

            cell = ctk.CTkFrame(self._grid_frame, fg_color=cell_color, corner_radius=8)
            cell.grid(row=0, column=col, padx=4, pady=4, ipadx=8, ipady=6)

            ctk.CTkLabel(cell, text=pos, font=("Inter", 11, "bold"),
                         text_color=TEXT_PRIMARY).pack()
            ctk.CTkLabel(cell, text=f"{total_loss:.1f}bb",
                         font=FONT_SMALL, text_color=WARNING).pack()
            ctk.CTkLabel(cell, text=f"{count} spots",
                         font=FONT_SMALL, text_color=TEXT_MUTED).pack()


# ---------------------------------------------------------------------------
# Severity breakdown
# ---------------------------------------------------------------------------

class SeverityBreakdown(ctk.CTkFrame):

    def __init__(self, parent, db: DeviationLog):
        super().__init__(parent, fg_color=PANEL_BG, corner_radius=12)
        self.db = db
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(self, text="By Severity",
                     font=FONT_SUBHEAD, text_color=TEXT_PRIMARY).grid(
            row=0, column=0, padx=14, pady=(12, 8), sticky="w")

        self._rows_frame = ctk.CTkFrame(self, fg_color="transparent")
        self._rows_frame.grid(row=1, column=0, padx=14, pady=(0, 12), sticky="ew")
        self._rows_frame.grid_columnconfigure(1, weight=1)

    def refresh(self) -> None:
        for w in self._rows_frame.winfo_children():
            w.destroy()

        try:
            stats = self.db.summary_stats()
            by_sev = stats.get("by_severity", {})
        except Exception:
            return

        severities = ["critical", "major", "moderate", "minor"]
        for i, sev in enumerate(severities):
            data = by_sev.get(sev, {"count": 0, "ev_loss": 0.0})
            color = SEVERITY_COLORS.get(sev, TEXT_MUTED)

            ctk.CTkLabel(
                self._rows_frame,
                text=f"● {sev.capitalize()}",
                font=FONT_SMALL, text_color=color, anchor="w",
            ).grid(row=i, column=0, padx=4, pady=3, sticky="w")

            bar_val = min(data["count"] / max(1, sum(
                by_sev.get(s, {}).get("count", 0) for s in severities
            )), 1.0)
            bar = ctk.CTkProgressBar(
                self._rows_frame, height=8,
                progress_color=color, fg_color="#2a2a4a",
            )
            bar.set(bar_val)
            bar.grid(row=i, column=1, padx=8, pady=3, sticky="ew")

            ctk.CTkLabel(
                self._rows_frame,
                text=f"{data['count']}  ({data['ev_loss']:.1f}bb)",
                font=FONT_SMALL, text_color=TEXT_MUTED, anchor="e",
            ).grid(row=i, column=2, padx=4, pady=3, sticky="e")


# ---------------------------------------------------------------------------
# Deviation table
# ---------------------------------------------------------------------------

class DeviationTable(ctk.CTkFrame):
    """
    Scrollable table showing the top preflop deviations sorted by EV loss.
    Rows are colour-coded by severity.
    """

    COL_DEFS = [
        ("Position", 60),
        ("Hand",     55),
        ("Scenario", 140),
        ("Hero",     80),
        ("GTO",      80),
        ("EV Loss",  70),
        ("Severity", 80),
        ("Note",     300),
    ]

    def __init__(self, parent, db: DeviationLog):
        super().__init__(parent, fg_color=PANEL_BG, corner_radius=12)
        self.db = db
        self.grid_columnconfigure(0, weight=1)
        self._build_header()
        self._body_frame = ctk.CTkScrollableFrame(
            self, fg_color="transparent", height=280
        )
        self._body_frame.grid(row=1, column=0, sticky="ew", padx=0, pady=(0, 4))
        for col, (_, w) in enumerate(self.COL_DEFS):
            self._body_frame.grid_columnconfigure(col, minsize=w)

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=8)
        header.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 2))
        for col, (label, width) in enumerate(self.COL_DEFS):
            ctk.CTkLabel(
                header, text=label, font=("Inter", 10, "bold"),
                text_color=TEXT_MUTED, width=width, anchor="w"
            ).grid(row=0, column=col, padx=6, pady=6, sticky="w")

    def refresh(self) -> None:
        for w in self._body_frame.winfo_children():
            w.destroy()

        try:
            df = self.db.query_deviations(min_severity="minor", limit=50)
        except Exception:
            return

        if df.empty:
            ctk.CTkLabel(
                self._body_frame,
                text="No deviations recorded yet.",
                font=FONT_SMALL, text_color=TEXT_MUTED
            ).grid(row=0, column=0, columnspan=len(self.COL_DEFS),
                   padx=16, pady=16)
            return

        cols_map = [
            "hero_position", "hero_hand", "scenario",
            "hero_action", "gto_primary_action",
            "ev_loss_bb", "severity", "note",
        ]

        for row_idx, (_, row) in enumerate(df.iterrows()):
            row_bg = "#1e2a3a" if row_idx % 2 == 0 else "transparent"
            sev_color = SEVERITY_COLORS.get(str(row.get("severity", "none")), TEXT_MUTED)

            for col_idx, col_key in enumerate(cols_map):
                val = row.get(col_key, "")
                if col_key == "ev_loss_bb":
                    text = f"{float(val):.3f}bb"
                    color = sev_color
                elif col_key == "severity":
                    text = str(val).upper()
                    color = sev_color
                elif col_key == "note":
                    # Truncate long notes
                    text = str(val)[:60] + "…" if len(str(val)) > 60 else str(val)
                    color = TEXT_MUTED
                else:
                    text = str(val)
                    color = TEXT_PRIMARY

                _, width = self.COL_DEFS[col_idx]
                lbl = ctk.CTkLabel(
                    self._body_frame,
                    text=text, font=FONT_SMALL,
                    text_color=color, anchor="w",
                    width=width,
                )
                lbl.grid(row=row_idx, column=col_idx,
                         padx=6, pady=3, sticky="w")
