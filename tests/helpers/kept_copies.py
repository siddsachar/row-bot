"""The days after an update in which nothing an earlier version kept is deleted."""
from __future__ import annotations


def first_days_over() -> None:
    """As on a data folder where this version has run for more than 30 days."""
    from row_bot import kept_copies

    kept_copies.write(kept_copies.folder(kept_copies.FIRST_DAYS), {
        "schema_version": 1, "waited": float(kept_copies.KEEP_SECONDS), "held": [], "gap": True,
        "seen": float(kept_copies.now())})
