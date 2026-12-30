"""How old the app directory's reviews are, and what that stops.

    python scripts/catalog_review.py                  as a pull request is judged: against the newest review
    python scripts/catalog_review.py --today          as a release and the weekly report are: against today

A featured app whose review is older than 120 days fails; any app past 240 days is a warning. A pull request
is judged against the newest review in the directory, not the clock, so an unrelated change never fails
because time passed: only editing the directory moves the line. No network.
"""
from __future__ import annotations

import argparse
from collections.abc import Iterable
from datetime import date
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FEATURED_DAYS = 120
ANY_DAYS = 240
_ENDED = {"deprecated", "archived"}


def directory() -> list[dict]:
    from row_bot.integrations import pack
    return json.loads(pack.shipped("apps.json").read_text(encoding="utf-8"))["apps"]


def dates(row: dict) -> list[date]:
    """When each thing the app still offers was last reviewed; the record's own check when it lists no ways."""
    ways = [way for way in row.get("ways", ()) if way.get("lifecycle", "active") not in _ENDED]
    found = [way.get("reviewed", "") for way in ways] or [(row.get("facts") or {}).get("checked", "")]
    return [date.fromisoformat(value) if value else date.min for value in found]


def newest(rows: Iterable[dict]) -> date:
    return max((day for row in rows for day in dates(row)), default=date.min)


def problems(rows: list[dict], as_of: date) -> tuple[list[str], list[str]]:
    """What fails and what only warns, one line each. The oldest review of an app is the one that counts."""
    failures, warnings = [], []
    for row in rows:
        oldest = min(dates(row))
        age = (as_of - oldest).days
        said = "has no review date" if oldest == date.min else f"was last reviewed {oldest.isoformat()}, {age} days before"
        if row.get("featured_rank") is not None and age > FEATURED_DAYS:
            failures.append(f"{row['name']} is featured and {said} (at most {FEATURED_DAYS})")
        elif age > ANY_DAYS:
            warnings.append(f"{row['name']} {said} (at most {ANY_DAYS})")
    return failures, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--today", action="store_true", help="judge against today instead of the newest review")
    args = parser.parse_args(argv)
    rows = directory()
    as_of = date.today() if args.today else newest(rows)
    failures, warnings = problems(rows, as_of)
    for line in warnings:
        print(f"warning: {line}")
    for line in failures:
        print(f"error: {line}", file=sys.stderr)
    print(f"App directory reviews: {len(rows)} apps as of {as_of.isoformat()}, {len(failures)} too old, {len(warnings)} ageing")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
