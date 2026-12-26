"""Run the docs drift checks: the public docs against the code they describe.

    python scripts/docs/drift/run.py               # fail on anything new, or on a known item now fixed
    python scripts/docs/drift/run.py --list-known  # print every finding as drift.yml's known list

``docs-content/metadata/drift.yml`` has two lists. ``allowed`` is what is right on purpose (another
product's buttons, a page's history), each with why. ``known`` is what was already wrong when the checks
were added; fixing one fails the run until its entry is removed, so the list only shrinks. Needs only
PyYAML: the Docs drift workflow runs it on every change to the docs or the app.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import yaml

from scripts.docs.drift import (
    capture_targets,
    cli_commands,
    env_vars,
    metadata_routes,
    settings_paths,
    ui_labels,
    version_words,
)
from scripts.docs.drift.common import ROOT, Finding

LEDGER = ROOT / "docs-content" / "metadata" / "drift.yml"
CHECKS: tuple[Callable[[], list[Finding]], ...] = (
    settings_paths.check,
    ui_labels.check,
    capture_targets.check,
    env_vars.check,
    cli_commands.check,
    metadata_routes.check,
    version_words.check,
)


def load_ledger(path: Path = LEDGER) -> dict[str, list[dict[str, Any]]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {"allowed": list((data or {}).get("allowed") or []), "known": list((data or {}).get("known") or [])}


def _matches(entry: dict[str, Any], finding: Finding) -> bool:
    return (
        entry.get("check") == finding.check
        and entry.get("text") == finding.text
        and entry.get("page", finding.page) == finding.page
    )


def judge(findings: Iterable[Finding], ledger: dict[str, list[dict[str, Any]]]) -> tuple[list[Finding], list[str]]:
    """The findings the ledger doesn't cover, and the ledger entries that no longer match anything."""

    findings = list(findings)
    new = [
        finding for finding in findings
        if not any(_matches(entry, finding) for entry in ledger["allowed"] + ledger["known"])
    ]
    stale = []
    for kind in ("allowed", "known"):
        for entry in ledger[kind]:
            if not any(_matches(entry, finding) for finding in findings):
                stale.append(f"{kind}: {entry.get('check')} | {entry.get('page', 'any page')} | {entry.get('text')}")
    return new, stale


def _annotation(finding: Finding) -> str:
    file = finding.page if finding.page.startswith("docs-content/") else f"docs-site/docs/{finding.page}"
    line = f",line={finding.line}" if finding.line else ""
    message = f"[{finding.check}] {finding.text}" + (f": {finding.hint}" if finding.hint else "")
    return f"::error file={file}{line}::{message}"


def known_list(findings: Iterable[Finding]) -> str:
    """The findings as drift.yml's known list, one entry a line."""

    lines, seen = ["known:"], set()
    for finding in findings:
        if finding.key() not in seen:
            seen.add(finding.key())
            entry = {"check": finding.check, "page": finding.page, "text": finding.text}
            flow = yaml.safe_dump(entry, allow_unicode=True, sort_keys=False, default_flow_style=True, width=1000)
            lines.append(f"  - {flow.strip()}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list-known", action="store_true", help="print the findings the ledger doesn't allow")
    args = parser.parse_args(argv)

    findings = [finding for check in CHECKS for finding in check()]
    ledger = load_ledger()
    if args.list_known:
        allowed = {"allowed": ledger["allowed"], "known": []}
        print(known_list(judge(findings, allowed)[0]), end="")
        return 0
    new, stale = judge(findings, ledger)
    for finding in new:
        print(_annotation(finding))
    for entry in stale:
        print(f"::error file={LEDGER.relative_to(ROOT).as_posix()}::No longer found, remove it: {entry}")
    known = len(findings) - len(new)
    print(f"Docs drift: {len(new)} new, {len(stale)} stale ledger entries, {known} allowed or known.")
    return 1 if new or stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
