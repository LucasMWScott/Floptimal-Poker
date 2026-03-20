"""Position-by-position preflop review with played-range and optimal-gap heatmaps."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import customtkinter as ctk
import pandas as pd

if TYPE_CHECKING:
    from ..app import GTOAnalyzerApp

from core.deviation.deviation_log import DeviationLog
from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    APP_BG,
    CARD_BG,
    DANGER,
    FONT_BODY,
    FONT_HEADING,
    FONT_MONO,
    FONT_SMALL,
    FONT_SUBHEAD,
    PANEL_BG,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
    blend_hex,
)

RANKS = list("AKQJT98765432")
POSITIONS = ["UTG", "HJ", "CO", "BTN", "SB", "BB"]


class PreflopReviewView(ctk.CTkFrame):

    def __init__(self, parent, db: DeviationLog, app: "GTOAnalyzerApp"):
        super().__init__(parent, fg_color=APP_BG, corner_radius=0)
        self.db = db
        self.app = app
        self._df = pd.DataFrame()
        self._active_position = "UTG"
        self._position_buttons: dict[str, ctk.CTkButton] = {}

        self._metric_var = ctk.StringVar(value="aggressive")
        self._metric_var.trace_add("write", lambda *_: self._render_position_view())

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build()

    def refresh(self) -> None:
        self._load_data()
        self._render_position_buttons()
        self._render_position_view()

    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=22, pady=(16, 6))
        header.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            header,
            text="Preflop Review",
            text_color=TEXT_PRIMARY,
            font=FONT_HEADING,
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            header,
            text=(
                "Click a position to inspect your played ranges and how far each combo is "
                "from GTO action frequencies."
            ),
            text_color=TEXT_MUTED,
            font=FONT_SMALL,
            anchor="e",
            justify="right",
        ).grid(row=0, column=1, sticky="e")

        body = ctk.CTkScrollableFrame(self, fg_color=APP_BG, corner_radius=0)
        body.grid(row=1, column=0, sticky="nsew", padx=0, pady=0)
        body.grid_columnconfigure(0, weight=1)

        # Position selector
        self._position_bar = ctk.CTkFrame(body, fg_color="transparent")
        self._position_bar.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 10))
        self._position_bar.grid_columnconfigure(tuple(range(len(POSITIONS))), weight=1)

        # Summary cards
        cards = ctk.CTkFrame(body, fg_color="transparent")
        cards.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 10))
        cards.grid_columnconfigure((0, 1, 2, 3), weight=1)

        self._summary_cards = {
            "decisions": StatCard(cards, "Decisions", TEXT_PRIMARY),
            "deviation_rate": StatCard(cards, "Deviation Rate", DANGER),
            "avg_gap": StatCard(cards, "Avg GTO Gap", WARNING),
            "total_ev": StatCard(cards, "Total EV Loss", WARNING),
        }
        self._summary_cards["decisions"].grid(row=0, column=0, padx=4, sticky="ew")
        self._summary_cards["deviation_rate"].grid(row=0, column=1, padx=4, sticky="ew")
        self._summary_cards["avg_gap"].grid(row=0, column=2, padx=4, sticky="ew")
        self._summary_cards["total_ev"].grid(row=0, column=3, padx=4, sticky="ew")

        # Controls
        controls = ctk.CTkFrame(body, fg_color=PANEL_BG, corner_radius=12)
        controls.grid(row=2, column=0, sticky="ew", padx=20, pady=(0, 10))
        controls.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            controls,
            text="Played Range Metric",
            text_color=TEXT_PRIMARY,
            font=FONT_SUBHEAD,
        ).grid(row=0, column=0, padx=14, pady=10, sticky="w")

        ctk.CTkOptionMenu(
            controls,
            variable=self._metric_var,
            values=["aggressive", "call", "fold", "dealt_share"],
            fg_color=CARD_BG,
            button_color=ACCENT,
            button_hover_color=ACCENT_HOVER,
            text_color=TEXT_PRIMARY,
            dropdown_fg_color=CARD_BG,
            dropdown_text_color=TEXT_PRIMARY,
            font=FONT_BODY,
            width=180,
        ).grid(row=0, column=1, padx=14, pady=10, sticky="e")

        # Matrix row
        matrix_row = ctk.CTkFrame(body, fg_color="transparent")
        matrix_row.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 12))
        matrix_row.grid_columnconfigure(0, weight=1)
        matrix_row.grid_columnconfigure(1, weight=1)

        self._played_matrix = ComboMatrixPanel(
            matrix_row,
            title="Played Range Heatmap",
            subtitle="Frequency by combo based on selected metric",
            high_color="#2dd4bf",
        )
        self._played_matrix.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        self._gap_matrix = ComboMatrixPanel(
            matrix_row,
            title="Distance From Optimal",
            subtitle="Average 1 - GTO frequency for the action you chose",
            high_color="#fb7185",
        )
        self._gap_matrix.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        # Worst combo table
        self._table_card = ctk.CTkFrame(body, fg_color=PANEL_BG, corner_radius=12)
        self._table_card.grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 20))
        self._table_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self._table_card,
            text="Most Off Combos",
            text_color=TEXT_PRIMARY,
            font=FONT_SUBHEAD,
        ).grid(row=0, column=0, padx=14, pady=(10, 6), sticky="w")

        self._table_body = ctk.CTkFrame(self._table_card, fg_color="transparent")
        self._table_body.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))

    def _load_data(self) -> None:
        df = self.db.query_preflop_analyses(limit=50000)
        if df.empty:
            self._df = df
            return

        df = df.copy()
        df["hero_position"] = df["hero_position"].fillna("").astype(str)
        df["hero_hand"] = df["hero_hand"].fillna("").astype(str)
        df["hero_action_normalised"] = df["hero_action_normalised"].fillna("").astype(str)
        df["ev_loss_bb"] = pd.to_numeric(df["ev_loss_bb"], errors="coerce").fillna(0.0)
        df["is_deviation"] = pd.to_numeric(df["is_deviation"], errors="coerce").fillna(0).astype(int)
        df["scenario_found"] = pd.to_numeric(df["scenario_found"], errors="coerce").fillna(0).astype(int)

        df["action_bucket"] = df["hero_action_normalised"].apply(_action_bucket)
        df["gto_mix"] = df["gto_actions_json"].apply(_safe_json_dict)
        df["hero_gto_freq"] = df.apply(
            lambda row: float(row["gto_mix"].get(row["hero_action_normalised"], 0.0)),
            axis=1,
        )
        df["gap_pct"] = 1.0 - df["hero_gto_freq"]
        df.loc[df["scenario_found"] != 1, "gap_pct"] = pd.NA

        self._df = df

        available_positions = [
            p for p in POSITIONS if not self._df[self._df["hero_position"] == p].empty
        ]
        if available_positions and self._active_position not in available_positions:
            self._active_position = available_positions[0]

    def _render_position_buttons(self) -> None:
        for widget in self._position_bar.winfo_children():
            widget.destroy()
        self._position_buttons.clear()

        for i, pos in enumerate(POSITIONS):
            available = not self._df.empty and not self._df[self._df["hero_position"] == pos].empty
            btn = ctk.CTkButton(
                self._position_bar,
                text=pos,
                height=34,
                fg_color=CARD_BG if pos == self._active_position else "#1a2740",
                hover_color=ACCENT_HOVER,
                text_color=TEXT_PRIMARY if available else TEXT_MUTED,
                font=("Montserrat", 11, "bold"),
                state="normal",
                command=lambda p=pos: self._set_position(p),
            )
            btn.grid(row=0, column=i, padx=4, pady=4, sticky="ew")
            self._position_buttons[pos] = btn

    def _set_position(self, position: str) -> None:
        self._active_position = position
        self._render_position_buttons()
        self._render_position_view()

    def _render_position_view(self) -> None:
        if self._df.empty:
            self._set_empty_state()
            return

        pos_df = self._df[self._df["hero_position"] == self._active_position].copy()
        if pos_df.empty:
            self._set_empty_state()
            return

        self._summary_cards["decisions"].set_value(f"{len(pos_df)}")
        self._summary_cards["deviation_rate"].set_value(f"{pos_df['is_deviation'].mean() * 100:.1f}%")

        gap_series = pd.to_numeric(pos_df["gap_pct"], errors="coerce")
        gap_value = float(gap_series.mean()) if gap_series.notna().any() else 0.0
        self._summary_cards["avg_gap"].set_value(f"{gap_value * 100:.1f}%")
        self._summary_cards["total_ev"].set_value(f"{pos_df['ev_loss_bb'].sum():.2f}bb")

        played_values, played_counts = self._played_values(pos_df, self._metric_var.get())
        self._played_matrix.render(played_values, played_counts)

        gap_values, gap_counts = self._gap_values(pos_df)
        self._gap_matrix.render(gap_values, gap_counts)

        self._render_worst_combo_table(pos_df)

    def _set_empty_state(self) -> None:
        self._summary_cards["decisions"].set_value("0")
        self._summary_cards["deviation_rate"].set_value("0.0%")
        self._summary_cards["avg_gap"].set_value("0.0%")
        self._summary_cards["total_ev"].set_value("0.00bb")
        self._played_matrix.render({}, {})
        self._gap_matrix.render({}, {})

        for widget in self._table_body.winfo_children():
            widget.destroy()
        ctk.CTkLabel(
            self._table_body,
            text=(
                "No preflop analysis rows found yet.\n"
                "Re-import your hand-history folder to build preflop stats."
            ),
            text_color=TEXT_MUTED,
            font=FONT_SMALL,
        ).grid(row=0, column=0, padx=8, pady=8, sticky="w")

    def _played_values(self, df: pd.DataFrame, metric: str) -> tuple[dict[str, float], dict[str, int]]:
        values: dict[str, float] = {}
        counts: dict[str, int] = {}

        if df.empty:
            return values, counts

        total_rows = len(df)
        grouped = df.groupby("hero_hand")
        for hand, group in grouped:
            if not hand:
                continue
            counts[hand] = len(group)

            if metric == "dealt_share":
                values[hand] = len(group) / total_rows
            else:
                values[hand] = float((group["action_bucket"] == metric).mean())

        return values, counts

    def _gap_values(self, df: pd.DataFrame) -> tuple[dict[str, float], dict[str, int]]:
        values: dict[str, float] = {}
        counts: dict[str, int] = {}

        valid = df.dropna(subset=["gap_pct"])
        if valid.empty:
            return values, counts

        grouped = valid.groupby("hero_hand")
        for hand, group in grouped:
            if not hand:
                continue
            counts[hand] = len(group)
            values[hand] = float(pd.to_numeric(group["gap_pct"], errors="coerce").mean())

        return values, counts

    def _render_worst_combo_table(self, df: pd.DataFrame) -> None:
        for widget in self._table_body.winfo_children():
            widget.destroy()

        if df.empty:
            ctk.CTkLabel(
                self._table_body,
                text="No combos to display.",
                text_color=TEXT_MUTED,
                font=FONT_SMALL,
            ).grid(row=0, column=0, padx=8, pady=8, sticky="w")
            return

        summary = (
            df.groupby("hero_hand")
            .agg(
                samples=("hero_hand", "size"),
                dev_rate=("is_deviation", "mean"),
                avg_gap=("gap_pct", "mean"),
                avg_ev=("ev_loss_bb", "mean"),
            )
            .reset_index()
        )

        if summary.empty:
            ctk.CTkLabel(
                self._table_body,
                text="No combos to display.",
                text_color=TEXT_MUTED,
                font=FONT_SMALL,
            ).grid(row=0, column=0, padx=8, pady=8, sticky="w")
            return

        summary["avg_gap"] = pd.to_numeric(summary["avg_gap"], errors="coerce").fillna(0.0)
        summary = summary.sort_values(["avg_gap", "avg_ev"], ascending=False).head(12)

        headers = ["Combo", "Samples", "Deviation", "Avg Gap", "Avg EV"]
        widths = [80, 80, 110, 90, 90]

        for i, (name, width) in enumerate(zip(headers, widths)):
            ctk.CTkLabel(
                self._table_body,
                text=name,
                width=width,
                anchor="w",
                text_color=TEXT_MUTED,
                font=("Montserrat", 10, "bold"),
            ).grid(row=0, column=i, padx=4, pady=(2, 6), sticky="w")

        for row_idx, (_, row) in enumerate(summary.iterrows(), start=1):
            ctk.CTkLabel(
                self._table_body,
                text=str(row["hero_hand"]),
                text_color=TEXT_PRIMARY,
                font=FONT_MONO,
                width=80,
                anchor="w",
            ).grid(row=row_idx, column=0, padx=4, pady=2, sticky="w")

            ctk.CTkLabel(
                self._table_body,
                text=f"{int(row['samples'])}",
                text_color=TEXT_PRIMARY,
                font=FONT_SMALL,
                width=80,
                anchor="w",
            ).grid(row=row_idx, column=1, padx=4, pady=2, sticky="w")

            ctk.CTkLabel(
                self._table_body,
                text=f"{float(row['dev_rate']) * 100:.1f}%",
                text_color=DANGER if float(row["dev_rate"]) > 0.5 else WARNING,
                font=FONT_SMALL,
                width=110,
                anchor="w",
            ).grid(row=row_idx, column=2, padx=4, pady=2, sticky="w")

            ctk.CTkLabel(
                self._table_body,
                text=f"{float(row['avg_gap']) * 100:.1f}%",
                text_color=DANGER if float(row["avg_gap"]) > 0.5 else WARNING,
                font=FONT_SMALL,
                width=90,
                anchor="w",
            ).grid(row=row_idx, column=3, padx=4, pady=2, sticky="w")

            ctk.CTkLabel(
                self._table_body,
                text=f"{float(row['avg_ev']):.3f}bb",
                text_color=WARNING,
                font=FONT_SMALL,
                width=90,
                anchor="w",
            ).grid(row=row_idx, column=4, padx=4, pady=2, sticky="w")


class StatCard(ctk.CTkFrame):

    def __init__(self, parent, label: str, color: str):
        super().__init__(parent, fg_color=CARD_BG, corner_radius=10)
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self,
            text=label,
            text_color=TEXT_MUTED,
            font=FONT_SMALL,
            anchor="w",
        ).grid(row=0, column=0, padx=12, pady=(9, 2), sticky="w")

        self._value = ctk.CTkLabel(
            self,
            text="-",
            text_color=color,
            font=("Montserrat", 18, "bold"),
            anchor="w",
        )
        self._value.grid(row=1, column=0, padx=12, pady=(0, 10), sticky="w")

    def set_value(self, value: str) -> None:
        self._value.configure(text=value)


class ComboMatrixPanel(ctk.CTkFrame):

    def __init__(self, parent, title: str, subtitle: str, high_color: str):
        super().__init__(parent, fg_color=PANEL_BG, corner_radius=12)
        self.high_color = high_color

        self.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            self,
            text=title,
            text_color=TEXT_PRIMARY,
            font=FONT_SUBHEAD,
        ).grid(row=0, column=0, padx=12, pady=(10, 2), sticky="w")

        ctk.CTkLabel(
            self,
            text=subtitle,
            text_color=TEXT_MUTED,
            font=FONT_SMALL,
        ).grid(row=1, column=0, padx=12, pady=(0, 8), sticky="w")

        self._grid = ctk.CTkFrame(self, fg_color="transparent")
        self._grid.grid(row=2, column=0, padx=10, pady=(0, 10), sticky="nsew")

    def render(self, values: dict[str, float], counts: dict[str, int]) -> None:
        for widget in self._grid.winfo_children():
            widget.destroy()

        ctk.CTkLabel(
            self._grid,
            text="",
            width=28,
            font=FONT_SMALL,
            text_color=TEXT_MUTED,
        ).grid(row=0, column=0, padx=1, pady=1)

        for col, rank in enumerate(RANKS, start=1):
            ctk.CTkLabel(
                self._grid,
                text=rank,
                width=28,
                text_color=TEXT_MUTED,
                font=("Montserrat", 9, "bold"),
            ).grid(row=0, column=col, padx=1, pady=1)

        for r_idx, r1 in enumerate(RANKS, start=1):
            ctk.CTkLabel(
                self._grid,
                text=r1,
                width=28,
                text_color=TEXT_MUTED,
                font=("Montserrat", 9, "bold"),
            ).grid(row=r_idx, column=0, padx=1, pady=1)

            for c_idx, r2 in enumerate(RANKS, start=1):
                combo = _combo_from_indices(r_idx - 1, c_idx - 1)
                value = float(values.get(combo, 0.0) or 0.0)
                sample_count = int(counts.get(combo, 0) or 0)

                text = ""
                if sample_count > 0:
                    text = f"{int(round(value * 100))}"

                bg = "#17263f"
                if sample_count > 0:
                    intensity = max(0.0, min(1.0, value))
                    bg = blend_hex("#17263f", self.high_color, intensity)

                ctk.CTkLabel(
                    self._grid,
                    text=text,
                    width=28,
                    height=20,
                    fg_color=bg,
                    corner_radius=3,
                    text_color=TEXT_PRIMARY,
                    font=("Montserrat", 7, "bold"),
                ).grid(row=r_idx, column=c_idx, padx=1, pady=1)


def _combo_from_indices(r_idx: int, c_idx: int) -> str:
    r1 = RANKS[r_idx]
    r2 = RANKS[c_idx]
    if r_idx == c_idx:
        return r1 + r2
    if r_idx < c_idx:
        return r1 + r2 + "s"
    return r2 + r1 + "o"


def _action_bucket(action: str) -> str:
    a = (action or "").lower()
    if "fold" in a:
        return "fold"
    if "call" in a:
        return "call"
    return "aggressive"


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

    parsed: dict[str, float] = {}
    for key, value in data.items():
        try:
            parsed[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    return parsed
