"""Shared UI theme tokens for a cleaner, consistent look across views."""

from __future__ import annotations


APP_BG = "#0b1220"
SIDEBAR_BG = "#111b2f"
PANEL_BG = "#13213a"
CARD_BG = "#1a2b49"
CARD_BG_SOFT = "#22375d"
BORDER = "#2a416d"

ACCENT = "#2dd4bf"
ACCENT_HOVER = "#14b8a6"
TEXT_PRIMARY = "#edf2ff"
TEXT_MUTED = "#9cb2d8"
SUCCESS = "#4ade80"
WARNING = "#facc15"
DANGER = "#fb7185"

SEVERITY_COLORS = {
    "none": TEXT_MUTED,
    "minor": "#60a5fa",
    "moderate": WARNING,
    "major": "#fb923c",
    "critical": DANGER,
}

FONT_HEADING = ("Montserrat", 20, "bold")
FONT_SUBHEAD = ("Montserrat", 13, "bold")
FONT_BODY = ("Montserrat", 12)
FONT_MONO = ("JetBrains Mono", 11)
FONT_SMALL = ("Montserrat", 10)


def blend_hex(color_a: str, color_b: str, t: float) -> str:
    """Blend two hex colors with t in [0,1]."""
    t = max(0.0, min(1.0, t))
    a = color_a.lstrip("#")
    b = color_b.lstrip("#")
    ar, ag, ab = int(a[0:2], 16), int(a[2:4], 16), int(a[4:6], 16)
    br, bg, bb = int(b[0:2], 16), int(b[2:4], 16), int(b[4:6], 16)
    r = int(ar + (br - ar) * t)
    g = int(ag + (bg - ag) * t)
    b = int(ab + (bb - ab) * t)
    return f"#{r:02x}{g:02x}{b:02x}"
