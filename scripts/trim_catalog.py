"""Leave out of the shipped Registry snapshot what Row-Bot has no use for (a release-preparation step).

    python scripts/trim_catalog.py

Runs after ``build_catalog_signals.py``, on the snapshot and the signals together, and says how many
records each rule left out. The rules are in ``row_bot/integrations/registry_rules.py``: a record Row-Bot
can't set up, and one whose publisher already lists the same address or package. Running it again changes
nothing. It contacts no network. ``catalog_pack.py check`` refuses a snapshot it hasn't been through.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

REASONS = {"nothing_to_set_up": "Row-Bot can't set up", "same_address": "whose publisher already lists one that connects exactly alike"}


def trim(snapshot_path: Path, signals_path: Path) -> dict[str, int]:
    """Rewrite both files without the records left out; how many each rule left out, earlier runs included."""
    from row_bot.integrations import index, registry_rules
    from row_bot.mcp_client import registry_signals, registry_snapshot
    from scripts.build_catalog_signals import github_repositories
    snapshot, header = registry_snapshot.read_snapshot(snapshot_path), registry_signals.read_header(signals_path)
    if header["snapshot_digest"] != snapshot["digest"]:
        raise SystemExit("The quality signals were read for another Registry snapshot (scripts/build_catalog_signals.py).")
    repositories, records = registry_signals.read_all(signals_path)
    staged = index.Staged()
    try:
        for entry in snapshot["entries"]:
            staged[index.canonical(entry)] = entry
        found = registry_rules.settle((), staged, lambda name: records.get(name, (0, 0))[0])
        entries = [staged[name] for name in staged]
    finally:
        staged.close()
    before = snapshot.get("left_out") or {}
    left_out = {reason: before.get(reason, 0) + len(names) for reason, names in found.items()}
    data = registry_snapshot.build_snapshot(entries, captured_at=snapshot["captured_at"], watermark=snapshot["watermark"],
                                            complete=snapshot["complete"], left_out=left_out)
    snapshot_path.write_bytes(data)
    names, linked = {index.canonical(entry) for entry in entries}, set(github_repositories(entries))
    signals_path.write_bytes(registry_signals.encode(
        captured_at=header["captured_at"], snapshot_digest=registry_snapshot.read_header(snapshot_path)["digest"],
        repositories={name: found for name, found in repositories.items() if name in linked},
        records={name: found for name, found in records.items() if name in names}))
    return left_out


def main() -> None:
    from row_bot.integrations import pack
    from row_bot.mcp_client import registry_snapshot
    snapshot, signals = pack.shipped("registry_snapshot.jsonl.xz"), pack.shipped("registry_signals.json.xz")
    left_out = trim(snapshot, signals)
    print(f"The Registry snapshot has {registry_snapshot.read_header(snapshot)['count']:,} servers. Left out:")
    for reason, words in REASONS.items():
        print(f"  {left_out[reason]:,} {words}")
    print(f"{snapshot.stat().st_size / 1e6:.1f} MB of records and {signals.stat().st_size / 1e6:.1f} MB of signals")


if __name__ == "__main__":
    if not os.environ.get("ROW_BOT_DATA_DIR"):  # Never the person's own data, even for an import.
        with tempfile.TemporaryDirectory(prefix="row-bot-trim-") as scratch:
            os.environ["ROW_BOT_DATA_DIR"] = scratch
            main()
    else:
        main()
