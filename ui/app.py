"""
app.py
------
Main CustomTkinter application window.

Layout (dark mode, 3-panel):
    ┌──────────────┬────────────────────────────┬──────────────────┐
    │  LEFT PANEL  │      CENTRE (main view)     │   RIGHT PANEL    │
    │  Navigation  │                             │  Hand Detail /   │
    │  + Stats     │  Dashboard / Hand Review /  │  Range Grid      │
    │  Summary     │  Session Import             │                  │
    └──────────────┴────────────────────────────┴──────────────────┘

Panels swap their content via the nav buttons on the left.
"""

from __future__ import annotations
from typing import Optional

import customtkinter as ctk

from pipeline import AnalysisPipeline
from core.deviation.deviation_log import DeviationLog
from .views.dashboard_view import DashboardView
from .views.hand_review_view import HandReviewView
from .views.import_view import ImportView
from .views.preflop_review_view import PreflopReviewView
from .theme import (
    ACCENT,
    APP_BG,
    CARD_BG,
    DANGER,
    FONT_BODY,
    FONT_SMALL,
    PANEL_BG,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)


# ---------------------------------------------------------------------------
# Main App
# ---------------------------------------------------------------------------

class GTOAnalyzerApp(ctk.CTk):

    def __init__(
        self,
        hero_name: str,
        ranges_dir: str = "data/preflop_ranges",
        db_path: str = "data/sessions.db",
    ):
        super().__init__()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("GTO Analyzer")
        self.geometry("1460x860")
        self.minsize(1100, 650)
        self.configure(fg_color=APP_BG)

        self.hero_name = hero_name
        self.pipeline = AnalysisPipeline(
            hero_name=hero_name,
            ranges_dir=ranges_dir,
            db_path=db_path,
            verbose=False,
        )
        self.db = DeviationLog(db_path)
        self._active_view: Optional[str] = None
        self._view_map: dict[str, ctk.CTkFrame] = {}

        self._build_layout()
        self._show_view("dashboard")

    # ------------------------------------------------------------------
    # Layout construction
    # ------------------------------------------------------------------

    def _build_layout(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Left sidebar
        self.sidebar = self._build_sidebar()
        self.sidebar.grid(row=0, column=0, sticky="nsw", padx=0, pady=0)

        # Centre content area
        self.content_frame = ctk.CTkFrame(self, fg_color=APP_BG, corner_radius=0)
        self.content_frame.grid(row=0, column=1, sticky="nsew", padx=0, pady=0)
        self.content_frame.grid_columnconfigure(0, weight=1)
        self.content_frame.grid_rowconfigure(0, weight=1)

        # View instances (lazy-loaded into content_frame)
        self.dashboard_view   = DashboardView(self.content_frame, self.db, self)
        self.preflop_review_view = PreflopReviewView(self.content_frame, self.db, self)
        self.hand_review_view = HandReviewView(self.content_frame, self.db, self)
        self.import_view      = ImportView(self.content_frame, self.pipeline, self)

        self._view_map = {
            "dashboard": self.dashboard_view,
            "preflop_review": self.preflop_review_view,
            "hand_review": self.hand_review_view,
            "import": self.import_view,
        }

    def _build_sidebar(self) -> ctk.CTkFrame:
        sidebar = ctk.CTkFrame(self, width=236, fg_color=PANEL_BG, corner_radius=0)
        sidebar.grid_propagate(False)
        sidebar.grid_rowconfigure(10, weight=1)  # push bottom section down

        # App title
        title_frame = ctk.CTkFrame(sidebar, fg_color="transparent")
        title_frame.grid(row=0, column=0, padx=16, pady=(20, 4), sticky="w")

        ctk.CTkLabel(
            title_frame, text="GTO", font=("Montserrat", 22, "bold"),
            text_color=ACCENT
        ).pack(side="left")
        ctk.CTkLabel(
            title_frame, text=" Analyzer", font=("Montserrat", 22, "bold"),
            text_color=TEXT_PRIMARY
        ).pack(side="left")

        ctk.CTkLabel(
            sidebar, text=f"Hero: {self.hero_name}",
            font=FONT_SMALL, text_color=TEXT_MUTED
        ).grid(row=1, column=0, padx=16, pady=(0, 16), sticky="w")

        # Divider
        ctk.CTkFrame(sidebar, height=1, fg_color="#2a2a4a").grid(
            row=2, column=0, sticky="ew", padx=12, pady=4
        )

        # Nav buttons
        nav_items = [
            ("dashboard", "Dashboard"),
            ("preflop_review", "Preflop Review"),
            ("hand_review", "Hand Review"),
            ("import", "Import Session"),
        ]
        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        for i, (view_id, label) in enumerate(nav_items):
            btn = ctk.CTkButton(
                sidebar, text=label, anchor="w",
                fg_color="transparent", hover_color="#26406b",
                text_color=TEXT_PRIMARY, font=FONT_BODY,
                height=42, corner_radius=10,
                command=lambda v=view_id: self._show_view(v),
            )
            btn.grid(row=3 + i, column=0, padx=8, pady=2, sticky="ew")
            self._nav_buttons[view_id] = btn

        # Bottom: stats summary card
        self._stats_card = StatsSummaryCard(sidebar, self.db)
        self._stats_card.grid(row=11, column=0, padx=8, pady=16, sticky="ew")

        return sidebar

    # ------------------------------------------------------------------
    # View switching
    # ------------------------------------------------------------------

    def _show_view(self, view_id: str) -> None:
        # Hide all views
        for view in self._view_map.values():
            view.grid_forget()

        # Highlight active nav button
        for vid, btn in self._nav_buttons.items():
            btn.configure(
                fg_color=CARD_BG if vid == view_id else "transparent",
                text_color=TEXT_PRIMARY,
                font=("Montserrat", 12, "bold") if vid == view_id else FONT_BODY,
            )

        # Show target view
        view = self._view_map.get(view_id)
        if view:
            view.grid(row=0, column=0, sticky="nsew")
            view.refresh()

        self._active_view = view_id

    def refresh_stats(self) -> None:
        """Called after import completes to update sidebar stats."""
        self._stats_card.refresh()
        active = self._view_map.get(self._active_view or "")
        if active is not None:
            active.refresh()


# ---------------------------------------------------------------------------
# Sidebar stats summary card
# ---------------------------------------------------------------------------

class StatsSummaryCard(ctk.CTkFrame):

    def __init__(self, parent, db: DeviationLog):
        super().__init__(parent, fg_color=CARD_BG, corner_radius=10)
        self.db = db
        self._build()
        self.refresh()

    def _build(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            self, text="SESSION STATS", font=("Montserrat", 9, "bold"),
            text_color=TEXT_MUTED
        ).grid(row=0, column=0, padx=10, pady=(10, 4), sticky="w")

        self._labels: dict[str, ctk.CTkLabel] = {}
        metrics = [
            ("hands",      "Hands analysed"),
            ("deviations", "Deviations"),
            ("ev_loss",    "EV lost (BB)"),
        ]
        for i, (key, label_text) in enumerate(metrics):
            ctk.CTkLabel(
                self, text=label_text, font=FONT_SMALL, text_color=TEXT_MUTED
            ).grid(row=1 + i * 2, column=0, padx=10, pady=(4, 0), sticky="w")

            lbl = ctk.CTkLabel(
                self, text="—", font=("Montserrat", 16, "bold"), text_color=TEXT_PRIMARY
            )
            lbl.grid(row=2 + i * 2, column=0, padx=10, pady=(0, 4), sticky="w")
            self._labels[key] = lbl

    def refresh(self) -> None:
        try:
            stats = self.db.summary_stats()
            self._labels["hands"].configure(
                text=str(stats.get("total_hands_analysed", 0))
            )
            self._labels["deviations"].configure(
                text=str(stats.get("total_preflop_deviations", 0))
            )
            ev = stats.get("total_ev_loss_bb", 0.0)
            self._labels["ev_loss"].configure(
                text=f"{ev:.1f}",
                text_color=DANGER if ev > 5 else WARNING if ev > 1 else SUCCESS,
            )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def launch(hero_name: str, ranges_dir: str = "data/preflop_ranges",
           db_path: str = "data/sessions.db") -> None:
    app = GTOAnalyzerApp(hero_name=hero_name, ranges_dir=ranges_dir, db_path=db_path)
    app.mainloop()
