"""
import_view.py
--------------
Session import panel. Lets the user pick a file or directory,
runs the pipeline in a background thread, and streams progress
into a live log widget.
"""

from __future__ import annotations
import threading
import time
from pathlib import Path
from tkinter import filedialog
from typing import TYPE_CHECKING

import customtkinter as ctk

if TYPE_CHECKING:
    from ..app import GTOAnalyzerApp

from pipeline import AnalysisPipeline, PipelineResults
from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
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


class ImportView(ctk.CTkFrame):

    def __init__(self, parent, pipeline: AnalysisPipeline, app: "GTOAnalyzerApp"):
        super().__init__(parent, fg_color=DARK_BG, corner_radius=0)
        self.pipeline = pipeline
        self.app = app
        self._importing = False
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build()

    def refresh(self) -> None:
        pass  # nothing to reload on switch

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def _build(self) -> None:
        # Header
        ctk.CTkLabel(
            self, text="Import Session", font=FONT_HEADING, text_color=TEXT_PRIMARY
        ).grid(row=0, column=0, sticky="w", padx=24, pady=(20, 0))

        body = ctk.CTkFrame(self, fg_color=DARK_BG, corner_radius=0)
        body.grid(row=1, column=0, sticky="nsew", padx=24, pady=16)
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(3, weight=1)

        # ── Drop zone / file selection ─────────────────────────────────
        drop_card = ctk.CTkFrame(body, fg_color=PANEL_BG, corner_radius=12)
        drop_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        drop_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            drop_card, text="Hand history file or folder",
            font=FONT_SUBHEAD, text_color=TEXT_PRIMARY
        ).grid(row=0, column=0, columnspan=3, padx=16, pady=(14, 6), sticky="w")

        self._path_var = ctk.StringVar(value="No file selected")
        ctk.CTkLabel(
            drop_card, textvariable=self._path_var,
            font=FONT_SMALL, text_color=TEXT_MUTED, anchor="w"
        ).grid(row=1, column=0, padx=16, pady=(0, 12), sticky="ew", columnspan=2)

        btn_row = ctk.CTkFrame(drop_card, fg_color="transparent")
        btn_row.grid(row=2, column=0, columnspan=3, padx=14, pady=(0, 14), sticky="w")

        ctk.CTkButton(
            btn_row, text="📄  Select File", width=130,
            fg_color=CARD_BG, hover_color="#1a3a5c",
            text_color=TEXT_PRIMARY, font=FONT_BODY,
            command=self._pick_file,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            btn_row, text="📁  Select Folder", width=140,
            fg_color=CARD_BG, hover_color="#1a3a5c",
            text_color=TEXT_PRIMARY, font=FONT_BODY,
            command=self._pick_folder,
        ).pack(side="left", padx=(0, 8))

        self._import_btn = ctk.CTkButton(
            btn_row, text="▶  Run Import", width=130,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            text_color="#ffffff", font=("Inter", 12, "bold"),
            command=self._start_import,
            state="disabled",
        )
        self._import_btn.pack(side="left")

        # ── Options row ────────────────────────────────────────────────
        opts = ctk.CTkFrame(body, fg_color=PANEL_BG, corner_radius=12)
        opts.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        opts.grid_columnconfigure((0, 1, 2), weight=1)

        ctk.CTkLabel(
            opts, text="Options", font=FONT_SUBHEAD, text_color=TEXT_PRIMARY
        ).grid(row=0, column=0, columnspan=3, padx=16, pady=(12, 6), sticky="w")

        self._skip_dupes = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opts, text="Skip duplicate hands",
            variable=self._skip_dupes,
            font=FONT_BODY, text_color=TEXT_PRIMARY,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
        ).grid(row=1, column=0, padx=16, pady=(0, 12), sticky="w")

        self._verbose_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opts, text="Verbose log",
            variable=self._verbose_var,
            font=FONT_BODY, text_color=TEXT_PRIMARY,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
        ).grid(row=1, column=1, padx=16, pady=(0, 12), sticky="w")

        # ── Progress bar ───────────────────────────────────────────────
        progress_frame = ctk.CTkFrame(body, fg_color="transparent")
        progress_frame.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        progress_frame.grid_columnconfigure(0, weight=1)

        self._progress = ctk.CTkProgressBar(
            progress_frame, height=8,
            progress_color=ACCENT, fg_color=CARD_BG,
        )
        self._progress.set(0)
        self._progress.grid(row=0, column=0, sticky="ew", padx=0, pady=(0, 4))

        self._status_var = ctk.StringVar(value="Ready to import.")
        ctk.CTkLabel(
            progress_frame, textvariable=self._status_var,
            font=FONT_SMALL, text_color=TEXT_MUTED, anchor="w"
        ).grid(row=1, column=0, sticky="w")

        # ── Live log ───────────────────────────────────────────────────
        log_frame = ctk.CTkFrame(body, fg_color=PANEL_BG, corner_radius=12)
        log_frame.grid(row=3, column=0, sticky="nsew", pady=0)
        log_frame.grid_columnconfigure(0, weight=1)
        log_frame.grid_rowconfigure(1, weight=1)

        log_header = ctk.CTkFrame(log_frame, fg_color="transparent")
        log_header.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))

        ctk.CTkLabel(
            log_header, text="Import Log",
            font=FONT_SUBHEAD, text_color=TEXT_PRIMARY
        ).pack(side="left")

        ctk.CTkButton(
            log_header, text="Clear", width=60,
            fg_color=CARD_BG, hover_color="#1a3a5c",
            text_color=TEXT_MUTED, font=FONT_SMALL,
            height=24,
            command=self._clear_log,
        ).pack(side="right")

        self._log = ctk.CTkTextbox(
            log_frame, fg_color="#0d1117",
            text_color=TEXT_PRIMARY,
            font=FONT_MONO,
            state="disabled",
            corner_radius=8,
        )
        self._log.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))

        # ── Results summary card (hidden until import completes) ───────
        self._results_card = ResultsSummaryCard(body)
        # not gridded until import finishes

    # ------------------------------------------------------------------
    # File picking
    # ------------------------------------------------------------------

    def _pick_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Select hand history file",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if path:
            self._set_path(path)

    def _pick_folder(self) -> None:
        path = filedialog.askdirectory(title="Select hand history folder")
        if path:
            self._set_path(path)

    def _set_path(self, path: str) -> None:
        self._selected_path = Path(path)
        # Truncate display if long
        display = str(self._selected_path)
        if len(display) > 70:
            display = "…" + display[-67:]
        self._path_var.set(display)
        self._import_btn.configure(state="normal")

    # ------------------------------------------------------------------
    # Import flow
    # ------------------------------------------------------------------

    def _start_import(self) -> None:
        if self._importing:
            return
        path = getattr(self, "_selected_path", None)
        if not path:
            return

        self._importing = True
        self._import_btn.configure(state="disabled", text="Importing…")
        self._progress.set(0)
        self._results_card.grid_forget()
        self._log_line("─" * 60)
        self._log_line(f"Starting import: {path}")
        self._log_line("─" * 60)

        # Update pipeline settings from checkboxes
        self.pipeline.skip_duplicates = self._skip_dupes.get()

        thread = threading.Thread(
            target=self._run_import_thread,
            args=(path,),
            daemon=True,
        )
        thread.start()

    def _run_import_thread(self, path: Path) -> None:
        """Runs in background thread — uses after() to push UI updates."""
        try:
            self._update_status("Parsing hand histories…", 0.1)

            # Monkey-patch pipeline's verbose output to our log widget
            original_verbose = self.pipeline.verbose
            self.pipeline.verbose = False

            # Intercept print calls by wrapping _process_hands
            results = self._run_with_live_log(path)

            self.pipeline.verbose = original_verbose
            self._update_status("Finalising…", 0.95)
            time.sleep(0.2)

            # Push results to UI on main thread
            self.after(0, lambda: self._import_done(results))

        except Exception as e:
            self.after(0, lambda: self._import_error(str(e)))

    def _run_with_live_log(self, path: Path) -> PipelineResults:
        """Run pipeline and emit per-hand log lines into the log widget."""
        from core.parser import HandParser

        parser = HandParser(hero_name=self.pipeline.hero_name)

        if path.is_dir():
            files = sorted(path.glob("**/*.txt"))
            self._log_line(f"Found {len(files)} file(s)")
        else:
            files = [path]

        all_results = PipelineResults()
        total_files = len(files)

        for fi, fp in enumerate(files):
            progress = 0.1 + (fi / max(total_files, 1)) * 0.85
            self._update_status(f"Processing {fp.name}…", progress)

            hands = parser.parse_file(fp)
            n = len(hands)
            self._log_line(f"\n[{fp.name}] — {n} hand(s)")

            for hand in hands:
                if self.pipeline.skip_duplicates and self.pipeline.db.hand_exists(hand.hand_id):
                    all_results.hands_skipped += 1
                    continue

                try:
                    is_new = self.pipeline.db.insert_hand(hand)
                    all_results.hands_new += 1 if is_new else 0
                    all_results.hands_parsed += 1

                    analyses = self.pipeline.preflop_engine.analyse_hand(hand)
                    if analyses:
                        self.pipeline.db.insert_preflop_analyses(analyses)
                        all_results.preflop_decisions += len(analyses)
                        devs = [a for a in analyses if a.is_deviation]
                        all_results.preflop_deviations += len(devs)
                        all_results.total_ev_loss_bb += sum(a.ev_loss_bb for a in devs)

                        for dev in devs:
                            sev = dev.severity.value if hasattr(dev.severity, "value") else str(dev.severity)
                            color_tag = sev
                            icon = {"minor": "·", "moderate": "⚠", "major": "▲", "critical": "✕"}.get(sev, "·")
                            if self._verbose_var.get():
                                self._log_line(
                                    f"  {icon} [{sev.upper():8s}] {hand.hand_id}  "
                                    f"{dev.hero_position} {dev.hero_hand}  "
                                    f"→ {dev.hero_action} (GTO: {dev.gto_primary_action})  "
                                    f"−{dev.ev_loss_bb:.3f}bb",
                                    tag=color_tag,
                                )
                except Exception as e:
                    all_results.parse_errors += 1
                    self._log_line(f"  ERROR {hand.hand_id}: {e}", tag="critical")

        return all_results

    def _import_done(self, results: PipelineResults) -> None:
        self._importing = False
        self._import_btn.configure(state="normal", text="▶  Run Import")
        self._progress.set(1.0)
        self._update_status(
            f"Done — {results.hands_new} new hands, "
            f"{results.preflop_deviations} deviations found.", 1.0
        )
        self._log_line("\n" + "─" * 60)
        self._log_line(results.summary())
        self._log_line("─" * 60)

        self._results_card.set_results(results)
        self._results_card.grid(row=4, column=0, sticky="ew", pady=(12, 0))

        # Notify app to refresh sidebar stats + dashboard
        self.app.refresh_stats()

    def _import_error(self, msg: str) -> None:
        self._importing = False
        self._import_btn.configure(state="normal", text="▶  Run Import")
        self._progress.set(0)
        self._update_status(f"Import failed: {msg}", 0)
        self._log_line(f"\nFATAL ERROR: {msg}", tag="critical")

    # ------------------------------------------------------------------
    # Log helpers (thread-safe via after())
    # ------------------------------------------------------------------

    _SEVERITY_TAG_COLORS = {
        "minor":    "#60a5fa",
        "moderate": WARNING,
        "major":    "#fb923c",
        "critical": DANGER,
    }

    def _log_line(self, text: str, tag: str = "") -> None:
        """Thread-safe log append."""
        def _append():
            self._log.configure(state="normal")
            if tag and tag in self._SEVERITY_TAG_COLORS:
                self._log.insert("end", text + "\n")
            else:
                self._log.insert("end", text + "\n")
            self._log.see("end")
            self._log.configure(state="disabled")
        self.after(0, _append)

    def _update_status(self, text: str, progress: float) -> None:
        def _update():
            self._status_var.set(text)
            self._progress.set(progress)
        self.after(0, _update)

    def _clear_log(self) -> None:
        self._log.configure(state="normal")
        self._log.delete("1.0", "end")
        self._log.configure(state="disabled")


# ---------------------------------------------------------------------------
# Results summary card (shown post-import)
# ---------------------------------------------------------------------------

class ResultsSummaryCard(ctk.CTkFrame):

    def __init__(self, parent):
        super().__init__(parent, fg_color=PANEL_BG, corner_radius=12)
        self.grid_columnconfigure((0, 1, 2, 3), weight=1)

        ctk.CTkLabel(
            self, text="Import Complete",
            font=FONT_SUBHEAD, text_color=SUCCESS
        ).grid(row=0, column=0, columnspan=4, padx=16, pady=(12, 6), sticky="w")

        self._fields: dict[str, ctk.CTkLabel] = {}
        metrics = [
            ("hands_parsed",         "Hands parsed"),
            ("preflop_deviations",   "Deviations found"),
            ("total_ev_loss_bb",     "Est. EV lost"),
            ("parse_errors",         "Parse errors"),
        ]
        for col, (key, label) in enumerate(metrics):
            ctk.CTkLabel(
                self, text=label, font=FONT_SMALL, text_color=TEXT_MUTED
            ).grid(row=1, column=col, padx=16, pady=(4, 0), sticky="w")
            lbl = ctk.CTkLabel(
                self, text="—", font=("Inter", 18, "bold"), text_color=TEXT_PRIMARY
            )
            lbl.grid(row=2, column=col, padx=16, pady=(0, 12), sticky="w")
            self._fields[key] = lbl

    def set_results(self, r: PipelineResults) -> None:
        self._fields["hands_parsed"].configure(text=str(r.hands_parsed))
        self._fields["preflop_deviations"].configure(
            text=str(r.preflop_deviations),
            text_color=DANGER if r.preflop_deviations > 0 else SUCCESS,
        )
        self._fields["total_ev_loss_bb"].configure(
            text=f"{r.total_ev_loss_bb:.2f}bb",
            text_color=WARNING if r.total_ev_loss_bb > 0 else SUCCESS,
        )
        self._fields["parse_errors"].configure(
            text=str(r.parse_errors),
            text_color=DANGER if r.parse_errors > 0 else SUCCESS,
        )
