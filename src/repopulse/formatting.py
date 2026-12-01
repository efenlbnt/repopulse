"""Small, pure formatting helpers shared by the metrics details and the reports."""

DASH = "—"
"""Placeholder for a value that could not be measured."""


def format_hours(hours: float | None) -> str:
    """Human-readable duration: ``"38m"`` below 1 h, ``"5.6h"`` below 1 day, else ``"3.2d"``.

    Formula:
        ``h < 1`` -> ``round(h * 60)`` minutes; ``h < 24`` -> ``h`` with one decimal;
        otherwise ``h / 24`` days with one decimal. ``None`` (nothing measured) is ``"—"``.
    """
    if hours is None:
        return DASH
    if hours < 1:
        return f"{round(hours * 60)}m"
    if hours < 24:
        return f"{hours:.1f}h"
    return f"{hours / 24:.1f}d"


def format_size(size: int) -> str:
    """Format a byte count in decimal units: ``999 B``, ``1.2 kB``, ``3.4 MB``."""
    if size < 1000:
        return f"{size} B"
    if size < 999_950:  # anything larger would round to "1000.0 kB"
        return f"{size / 1000:.1f} kB"
    return f"{size / 1_000_000:.1f} MB"
