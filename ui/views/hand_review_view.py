"""Per-hand review focused on preflop decision quality."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Optional

import customtkinter as ctk
import pandas as pd

if TYPE_CHECKING:
    from ..app import GTOAnalyzerApp

from core.deviation.deviation_log import DeviationLog
from ui.theme import (
    ACCENT,
    APP_BG,
    CARD_BG,
    DANGER,
    FONT_BODY,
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

SUIT_COLORS = {
    "h": "#ef4444",
    "d": "#3b82f6",
    "c": "#22c55e",
    "s": "#e2e8f0",
}
SUIT_SYMBOLS = {"h": "♥", "d": "♦", "c": "♣", "s": "♠"}


class HandReviewView(ctk.CTkFrame):

    def __init__(self, parent, db: DeviationLog, app: "GTOAnalyzerApp"):
        super().__init__(parent, fg_color=APP_BG, corner_radius=0)
        self.db = db
        self.app = app
        self._selected_hand_id: Optional[str] = None
        self._all_rows: list[dict] = []

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build()

    def refresh(self) -> None:
        self._load_hand_list()

    def _build(self) -> None:
        left = ctk.CTkFrame(self, fg_color=PANEL_BG, corner_radius=0, width=320)
        left.grid(row=0, column=0, sticky="nsew")
        left.grid_propagate(False)
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(
            left,
            text="Hand Review",
            font=("Montserrat", 18, "bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=14, pady=(14, 4), sticky="w")

        ctk.CTkLabel(
            left,
            text="Browse every imported hand and inspect your preflop decisions.",
            font=FONT_SMALL,
            text_color=TEXT_MUTED,
            wraplength=280,
            justify="left",
        ).grid(row=1, column=0, padx=14, pady=(0, 10), sticky="w")

        self._filter_var = ctk.StringVar()
        self._filter_var.trace_add("write", lambda *_: self._apply_filter())
        ctk.CTkEntry(
            left,
            textvariable=self._filter_var,
            placeholder_text="Filter by hand id, cards, position...",
            fg_color=CARD_BG,
            border_color="#314d7e",
            text_color=TEXT_PRIMARY,
            font=FONT_SMALL,
            height=32,
        ).grid(row=2, column=0, padx=10, pady=(0, 8), sticky="ew")

        self._hand_list = ctk.CTkScrollableFrame(left, fg_color="transparent")
        self._hand_list.grid(row=3, column=0, sticky="nsew", padx=6, pady=(0, 8))
        self._hand_list.grid_columnconfigure(0, weight=1)

        self._detail = HandDetailPanel(self, self.db)
        self._detail.grid(row=0, column=1, sticky="nsew")

    def _load_hand_list(self) -> None:
        try:
            df = self.db.list_hands_with_preflop_summary(limit=600)
        except Exception:
            df = pd.DataFrame()

        self._all_rows = df.to_dict("records") if not df.empty else []

        if self._all_rows and self._selected_hand_id is None:
            self._selected_hand_id = str(self._all_rows[0].get("hand_id", ""))

        self._apply_filter()
        if self._selected_hand_id:
            self._detail.load_hand(self._selected_hand_id)

    def _apply_filter(self) -> None:
        query = self._filter_var.get().strip().lower()
        filtered = [
            row for row in self._all_rows
            if not query or any(
                query in str(v).lower()
                for v in (
                    row.get("hand_id", ""),
                    row.get("hero_position", ""),
                    row.get("hero_cards", ""),
                    row.get("site", ""),
                    row.get("game_type", ""),
                )
            )
        ]
        self._render_hand_list(filtered)

    def _render_hand_list(self, rows: list[dict]) -> None:
        for widget in self._hand_list.winfo_children():
            widget.destroy()

        if not rows:
            ctk.CTkLabel(
                self._hand_list,
                text="No hands match your filter.",
                font=FONT_SMALL,
                text_color=TEXT_MUTED,
            ).grid(row=0, column=0, padx=14, pady=22)
            return

        for idx, row in enumerate(rows):
            hand_id = str(row.get("hand_id", ""))
            is_selected = hand_id == self._selected_hand_id
            max_sev = str(row.get("max_severity", "none"))
            sev_color = SEVERITY_COLORS.get(max_sev, TEXT_MUTED)
            ev_loss = float(row.get("total_ev_loss_bb", 0.0) or 0.0)

            row_frame = ctk.CTkFrame(
                self._hand_list,
                fg_color=CARD_BG if is_selected else "transparent",
                corner_radius=8,
            )
            row_frame.grid(row=idx, column=0, sticky="ew", padx=4, pady=3)
            row_frame.grid_columnconfigure(1, weight=1)
            row_frame.bind("<Button-1>", lambda _, hid=hand_id: self._select_hand(hid))

            ctk.CTkLabel(
                row_frame,
                text="●",
                text_color=sev_color,
                font=("Montserrat", 11),
                width=16,
            ).grid(row=0, column=0, padx=(8, 4), pady=(8, 4), sticky="n")

            info = ctk.CTkFrame(row_frame, fg_color="transparent")
            info.grid(row=0, column=1, sticky="ew", pady=6)
            info.bind("<Button-1>", lambda _, hid=hand_id: self._select_hand(hid))

            ctk.CTkLabel(
                info,
                text=f"{row.get('hero_position', '?')}  {row.get('hero_cards', '')}",
                text_color=TEXT_PRIMARY,
                font=("Montserrat", 11, "bold"),
                anchor="w",
            ).pack(anchor="w")

            ctk.CTkLabel(
                info,
                text=(
                    f"{hand_id[-10:]}   "
                    f"{int(row.get('preflop_deviations', 0) or 0)}/"
                    f"{int(row.get('preflop_decisions', 0) or 0)} deviations"
                ),
                text_color=TEXT_MUTED,
                font=FONT_SMALL,
                anchor="w",
            ).pack(anchor="w")

            ctk.CTkLabel(
                row_frame,
                text=f"-{ev_loss:.2f}bb" if ev_loss > 0 else "0.00bb",
                text_color=sev_color if ev_loss > 0 else TEXT_MUTED,
                font=FONT_SMALL,
            ).grid(row=0, column=2, padx=8, pady=(8, 4), sticky="ne")

    def _select_hand(self, hand_id: str) -> None:
        self._selected_hand_id = hand_id
        self._apply_filter()
        self._detail.load_hand(hand_id)


class HandDetailPanel(ctk.CTkScrollableFrame):

    def __init__(self, parent, db: DeviationLog):
        super().__init__(parent, fg_color=APP_BG, corner_radius=0)
        self.db = db
        self.grid_columnconfigure(0, weight=1)
        self._show_placeholder()

    def _show_placeholder(self) -> None:
        for widget in self.winfo_children():
            widget.destroy()
        ctk.CTkLabel(
            self,
            text="Select a hand from the left to inspect preflop decisions.",
            text_color=TEXT_MUTED,
            font=FONT_SUBHEAD,
        ).grid(row=0, column=0, padx=28, pady=70)

    def load_hand(self, hand_id: str) -> None:
        for widget in self.winfo_children():
            widget.destroy()

        hand = self.db.get_hand(hand_id)
        if not hand:
            self._show_placeholder()
            return

        analyses_df = self.db.query_preflop_analyses(hand_id=hand_id, limit=30)

        row = 0
        header = ctk.CTkFrame(self, fg_color=PANEL_BG, corner_radius=12)
        header.grid(row=row, column=0, sticky="ew", padx=20, pady=(14, 8))
        header.grid_columnconfigure(1, weight=1)
        row += 1

        cards_frame = ctk.CTkFrame(header, fg_color="transparent")
        cards_frame.grid(row=0, column=0, padx=14, pady=12, sticky="nw")
        cards = str(hand.get("hero_cards", "") or "").split()
        for card in cards:
            CardWidget(cards_frame, card).pack(side="left", padx=2)

        meta = ctk.CTkFrame(header, fg_color="transparent")
        meta.grid(row=0, column=1, padx=8, pady=12, sticky="w")
        ctk.CTkLabel(
            meta,
            text=(
                f"{hand.get('hero_position', '?')}  |  "
                f"{hand.get('site', '').upper()} {hand.get('game_type', '')}  |  "
                f"{float(hand.get('hero_stack_bb', 0.0) or 0.0):.0f}bb"
            ),
            text_color=TEXT_PRIMARY,
            font=FONT_SUBHEAD,
        ).pack(anchor="w")
        ctk.CTkLabel(
            meta,
            text=f"{hand_id}  |  {str(hand.get('timestamp', '') or '')[:19]}",
            text_color=TEXT_MUTED,
            font=FONT_SMALL,
        ).pack(anchor="w", pady=(2, 0))

        board = []
        for key in ("board_flop", "board_turn", "board_river"):
            value = str(hand.get(key, "") or "").strip()
            if value:
                board.extend(value.split())
        if board:
            board_frame = ctk.CTkFrame(header, fg_color="transparent")
            board_frame.grid(row=1, column=0, columnspan=2, padx=14, pady=(0, 12), sticky="w")
            ctk.CTkLabel(
                board_frame,
                text="Board:",
                font=FONT_SMALL,
                text_color=TEXT_MUTED,
            ).pack(side="left", padx=(0, 6))
            for card in board:
                CardWidget(board_frame, card, size="sm").pack(side="left", padx=2)

        ctk.CTkLabel(
            self,
            text="Preflop Decision Points",
            text_color=TEXT_PRIMARY,
            font=FONT_SUBHEAD,
        ).grid(row=row, column=0, padx=24, pady=(10, 4), sticky="w")
        row += 1

        if analyses_df.empty:
            ctk.CTkLabel(
                self,
                text="No preflop decision rows were recorded for this hand.",
                text_color=TEXT_MUTED,
                font=FONT_SMALL,
            ).grid(row=row, column=0, padx=24, pady=14, sticky="w")
            return

        for _, decision in analyses_df.iterrows():
            widget = DecisionWidget(self, decision)
            widget.grid(row=row, column=0, sticky="ew", padx=20, pady=5)
            row += 1


class DecisionWidget(ctk.CTkFrame):

    ACTION_COLORS = {
        "raise": "#34d399",
        "3bet": "#34d399",
        "4bet": "#22c55e",
        "call": "#60a5fa",
        "fold": "#6b7280",
    }

    def __init__(self, parent, row: pd.Series):
        super().__init__(parent, fg_color=PANEL_BG, corner_radius=10)
        self.grid_columnconfigure(1, weight=1)
        self._build(row)

    def _build(self, row: pd.Series) -> None:
        severity = str(row.get("severity", "none"))
        sev_color = SEVERITY_COLORS.get(severity, TEXT_MUTED)
        hero_action = str(row.get("hero_action_normalised") or row.get("hero_action") or "")
        gto_primary = str(row.get("gto_primary_action", ""))
        ev_loss = float(row.get("ev_loss_bb", 0.0) or 0.0)

        ctk.CTkFrame(self, fg_color=sev_color, width=4, corner_radius=2).grid(
            row=0, column=0, rowspan=5, sticky="ns", padx=(10, 8), pady=10
        )

        ctk.CTkLabel(
            self,
            text=f"{row.get('hero_position', '')} {row.get('hero_hand', '')}  |  {row.get('scenario', '')}",
            text_color=TEXT_PRIMARY,
            font=("Montserrat", 12, "bold"),
            anchor="w",
        ).grid(row=0, column=1, padx=4, pady=(10, 2), sticky="w")

        ctk.CTkLabel(
            self,
            text=f"You: {hero_action}   |   GTO primary: {gto_primary}",
            text_color=TEXT_MUTED,
            font=FONT_SMALL,
            anchor="w",
        ).grid(row=1, column=1, padx=4, pady=(0, 2), sticky="w")

        gto_mix = _safe_json_dict(row.get("gto_actions_json"))
        if gto_mix:
            ActionMixWidget(self, gto_mix, hero_action).grid(
                row=2, column=1, padx=4, pady=(2, 4), sticky="ew"
            )

        ctk.CTkLabel(
            self,
            text=f"EV loss: {ev_loss:.3f}bb",
            text_color=sev_color if ev_loss > 0 else TEXT_MUTED,
            font=FONT_SMALL,
        ).grid(row=3, column=1, padx=4, pady=(0, 2), sticky="w")

        note = str(row.get("note", "") or "")
        if note and note != "nan":
            ctk.CTkLabel(
                self,
                text=note,
                text_color=TEXT_MUTED,
                font=FONT_SMALL,
                wraplength=760,
                justify="left",
                anchor="w",
            ).grid(row=4, column=1, padx=4, pady=(0, 10), sticky="w")


class ActionMixWidget(ctk.CTkFrame):

    def __init__(self, parent, action_mix: dict[str, float], hero_action: str):
        super().__init__(parent, fg_color=CARD_BG, corner_radius=8)
        self.grid_columnconfigure(1, weight=1)

        sorted_actions = sorted(action_mix.items(), key=lambda item: item[1], reverse=True)
        top_actions = sorted_actions[:4]

        for i, (action, freq) in enumerate(top_actions):
            color = self._action_color(action)
            label = ctk.CTkLabel(
                self,
                text=action,
                text_color=color,
                font=FONT_SMALL,
                width=110,
                anchor="w",
            )
            label.grid(row=i, column=0, padx=(8, 6), pady=3, sticky="w")

            bar = ctk.CTkProgressBar(
                self,
                height=8,
                progress_color=color,
                fg_color="#314d7e",
            )
            bar.set(max(0.0, min(1.0, float(freq))))
            bar.grid(row=i, column=1, padx=4, pady=3, sticky="ew")

            freq_text = f"{float(freq) * 100:.0f}%"
            if action == hero_action:
                freq_text += "  <- you"
            ctk.CTkLabel(
                self,
                text=freq_text,
                text_color=TEXT_MUTED,
                font=FONT_SMALL,
                width=70,
                anchor="e",
            ).grid(row=i, column=2, padx=(6, 8), pady=3, sticky="e")

    @staticmethod
    def _action_color(action: str) -> str:
        a = action.lower()
        if "fold" in a:
            return "#6b7280"
        if "call" in a:
            return "#60a5fa"
        if "raise" in a or "bet" in a or "3bet" in a or "4bet" in a:
            return "#34d399"
        return "#8b9fc4"


class CardWidget(ctk.CTkFrame):

    SIZE_CONFIGS = {
        "md": {"width": 38, "height": 52, "font_rank": ("Montserrat", 16, "bold"), "font_suit": ("Montserrat", 12)},
        "sm": {"width": 30, "height": 42, "font_rank": ("Montserrat", 12, "bold"), "font_suit": ("Montserrat", 9)},
    }

    def __init__(self, parent, card: str, size: str = "md"):
        cfg = self.SIZE_CONFIGS.get(size, self.SIZE_CONFIGS["md"])
        super().__init__(
            parent,
            fg_color="#f8fafc",
            corner_radius=5,
            width=cfg["width"],
            height=cfg["height"],
        )
        self.grid_propagate(False)

        if len(card) < 2:
            return

        rank = card[0].upper()
        suit = card[1].lower()
        color = SUIT_COLORS.get(suit, "#ffffff")
        symbol = SUIT_SYMBOLS.get(suit, suit)

        ctk.CTkLabel(
            self,
            text=rank,
            font=cfg["font_rank"],
            text_color=color,
            fg_color="transparent",
        ).place(relx=0.5, rely=0.38, anchor="center")

        ctk.CTkLabel(
            self,
            text=symbol,
            font=cfg["font_suit"],
            text_color=color,
            fg_color="transparent",
        ).place(relx=0.5, rely=0.72, anchor="center")


def _safe_json_dict(raw_value) -> dict[str, float]:
    if raw_value is None:
        return {}
    text = str(raw_value).strip()
    if not text or text == "nan":
        return {}
    try:
        data = json.loads(text)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}

    clean: dict[str, float] = {}
    for key, value in data.items():
        try:
            clean[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    return clean
