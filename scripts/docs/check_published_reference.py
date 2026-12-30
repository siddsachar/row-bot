"""Release check: the docs reference pages a release carries match the code it releases.

The reference pages in ``docs-site/docs/reference/generated`` are generated from the code when the docs
are published (``scripts/docs/publish.py``, which ``scripts/cut_release.py`` runs). A change merged after
that publish leaves them describing other code, and the Docs workflow on the release's tag fails. The
release gate (``release.yml``) runs this before anything builds: a real release is refused, a dry run
only warns.

Inventory collection imports Row-Bot, so a scratch data folder is used unless ``ROW_BOT_DATA_DIR`` is set.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

ADVICE = (
    "Publish the docs after the last change (python scripts/docs/publish.py), commit what it changed, "
    "and release that commit: publishing is the last step before the tag (docs/RELEASING.md)."
)


def stale_pages() -> list[str]:
    """What differs between the committed reference pages and the ones the code makes now (empty: none)."""

    os.environ.setdefault("ROW_BOT_DATA_DIR", tempfile.mkdtemp(prefix="row-bot-release-docs-"))
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts.docs import generate_mdx

    return generate_mdx.check_pages(generate_mdx.render_pages(generate_mdx.load_inventory(None)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="only warn: a dry run publishes nothing")
    args = parser.parse_args(argv)

    problems = stale_pages()
    if not problems:
        print("The docs reference pages match the code.")
        return 0
    for problem in problems:
        print(f"  {problem}")
    message = f"The docs reference pages don't match the code being released ({len(problems)} pages). {ADVICE}"
    if args.dry_run:
        print(f"::warning::{message}")
        return 0
    print(f"::error::{message}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
