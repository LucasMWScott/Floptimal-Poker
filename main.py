"""
main.py
-------
Entry point for the GTO Analyzer desktop application.

Usage:
    python main.py                      # prompts for hero name if not configured
    python main.py --hero YourName
    python main.py --hero YourName --headless --file session.txt   # CLI only, no UI

Config file: data/config.json
    {
        "hero_name": "YourScreenName",
        "ranges_dir": "data/preflop_ranges",
        "db_path": "data/sessions.db"
    }
"""

from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

CONFIG_PATH = Path("data/config.json")
DEFAULT_CONFIG = {
    "hero_name": "",
    "ranges_dir": "data/preflop_ranges",
    "db_path": "data/sessions.db",
}


# ---------------------------------------------------------------------------
# Config management
# ---------------------------------------------------------------------------

def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text())
            return {**DEFAULT_CONFIG, **data}
        except Exception:
            pass
    return dict(DEFAULT_CONFIG)


def save_config(cfg: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))


# ---------------------------------------------------------------------------
# CLI argument parsing
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="GTO Analyzer — poker hand history analysis tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py                            Launch GUI (uses saved config)
  python main.py --hero Villain99           Launch GUI with specified hero name
  python main.py --hero Villain99 --headless --file session.txt
                                            CLI-only import (no GUI)
  python main.py --headless --stats         Print DB stats and exit
        """,
    )
    parser.add_argument("--hero", type=str, help="Your poker screen name")
    parser.add_argument(
        "--headless", action="store_true",
        help="Run without GUI (pipeline only)",
    )
    parser.add_argument(
        "--file", type=str,
        help="Hand history file or directory to import (headless mode)",
    )
    parser.add_argument(
        "--stats", action="store_true",
        help="Print DB summary stats and exit",
    )
    parser.add_argument(
        "--min-severity", default="minor",
        choices=["minor", "moderate", "major", "critical"],
        help="Minimum severity for deviation report (headless mode)",
    )
    parser.add_argument(
        "--db", type=str, help="Override DB path"
    )
    parser.add_argument(
        "--ranges", type=str, help="Override preflop ranges directory"
    )
    return parser.parse_args()


# ---------------------------------------------------------------------------
# Hero name prompt (GUI dialog shown on first run)
# ---------------------------------------------------------------------------

def prompt_hero_name_gui() -> str:
    """Show a simple CustomTkinter dialog to get the hero name."""
    try:
        import customtkinter as ctk

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        dialog = ctk.CTk()
        dialog.title("GTO Analyzer — Setup")
        dialog.geometry("400x200")
        dialog.resizable(False, False)
        dialog.configure(fg_color="#1a1a2e")

        result = {"name": ""}

        ctk.CTkLabel(
            dialog,
            text="Enter your poker screen name",
            font=("Inter", 14, "bold"),
            text_color="#eaeaea",
        ).pack(pady=(30, 8))

        entry = ctk.CTkEntry(
            dialog, width=280,
            font=("Inter", 13),
            fg_color="#0f3460",
            border_color="#e94560",
            text_color="#eaeaea",
            placeholder_text="e.g. Villain99",
        )
        entry.pack(pady=4)
        entry.focus()

        def on_confirm():
            name = entry.get().strip()
            if name:
                result["name"] = name
                dialog.destroy()

        entry.bind("<Return>", lambda e: on_confirm())

        ctk.CTkButton(
            dialog, text="Start", width=120,
            fg_color="#e94560", hover_color="#c73652",
            text_color="#ffffff", font=("Inter", 12, "bold"),
            command=on_confirm,
        ).pack(pady=12)

        dialog.mainloop()
        return result["name"]

    except Exception:
        return input("Enter your poker screen name: ").strip()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    args = parse_args()
    cfg  = load_config()

    # Override config with CLI args
    if args.hero:
        cfg["hero_name"] = args.hero
    if args.db:
        cfg["db_path"] = args.db
    if args.ranges:
        cfg["ranges_dir"] = args.ranges

    # ── Stats-only mode ───────────────────────────────────────────────
    if args.stats:
        from core.deviation.deviation_log import DeviationLog
        db = DeviationLog(cfg["db_path"])
        stats = db.summary_stats()
        print(f"\nDB: {cfg['db_path']}")
        print(f"Hands analysed:       {stats['total_hands_analysed']}")
        print(f"Preflop deviations:   {stats['total_preflop_deviations']}")
        print(f"Total EV loss:        {stats['total_ev_loss_bb']:.2f}bb")
        print("\nBy severity:")
        for sev, data in sorted(stats.get("by_severity", {}).items()):
            print(f"  {sev:10s} {data['count']:5d} errors   {data['ev_loss']:.2f}bb")
        if stats.get("worst_spots"):
            print("\nWorst spots (≥2 occurrences):")
            for spot in stats["worst_spots"][:5]:
                print(f"  {spot['position']:5s} {spot['hand']:4s}  "
                      f"{spot['scenario']:25s}  "
                      f"avg {spot['avg_loss_bb']:.3f}bb  ×{spot['occurrences']}")
        return

    # ── Headless pipeline mode ────────────────────────────────────────
    if args.headless:
        if not cfg["hero_name"]:
            print("ERROR: --hero is required in headless mode")
            sys.exit(1)
        if not args.file:
            print("ERROR: --file is required in headless mode")
            sys.exit(1)

        from pipeline import AnalysisPipeline
        pipeline = AnalysisPipeline(
            hero_name=cfg["hero_name"],
            ranges_dir=cfg["ranges_dir"],
            db_path=cfg["db_path"],
            verbose=True,
        )
        input_path = Path(args.file)
        if input_path.is_dir():
            results = pipeline.run_directory(input_path)
        else:
            results = pipeline.run_file(input_path)

        print(results.summary())

        df = pipeline.query_worst_spots(min_severity=args.min_severity)
        if not df.empty:
            print(f"\nTop deviations (≥ {args.min_severity}):")
            print(df[[
                "hero_position", "hero_hand", "scenario",
                "hero_action", "gto_primary_action",
                "ev_loss_bb", "severity",
            ]].head(20).to_string(index=False))
        return

    # ── GUI mode ──────────────────────────────────────────────────────
    try:
        import customtkinter  # noqa — check availability
    except ImportError as exc:
        missing_module = getattr(exc, "name", "")
        if missing_module in {"tkinter", "_tkinter"}:
            print("ERROR: tkinter is not available in this Python installation.")
            print("Install system package (Debian/Ubuntu):  sudo apt install python3-tk")
            print("Or run in CLI mode:  python main.py --headless --file <hand_history.txt> --hero <name>")
        else:
            print("ERROR: customtkinter not installed.")
            print("Install with:  pip install -r requirements.txt")
        sys.exit(1)

    # Get hero name — from config, CLI arg, or setup dialog
    if not cfg["hero_name"]:
        cfg["hero_name"] = prompt_hero_name_gui()
        if not cfg["hero_name"]:
            print("No hero name provided. Exiting.")
            sys.exit(0)
        save_config(cfg)

    from ui.app import launch
    launch(
        hero_name=cfg["hero_name"],
        ranges_dir=cfg["ranges_dir"],
        db_path=cfg["db_path"],
    )


if __name__ == "__main__":
    main()
