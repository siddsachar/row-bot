"""Write tests/shard_weights.json, each test file's seconds in the CI pull-request pass.

CI deals test files to the Python shards by these weights (``tests/conftest.py``,
``shard_files``). Refresh them from the JUnit files a CI run keeps (the
``coverage-python-*`` artifacts' ``python-tests.xml``) when the shards drift apart:

    gh run download <run id> -p "coverage-python-*" -D .tmp/ci-times
    uv run python scripts/shard_weights.py .tmp/ci-times/*/python-tests.xml
"""

from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS = ROOT / "tests" / "shard_weights.json"


def file_of(classname: str) -> str:
    """The test file a JUnit classname names (``tests.a.test_b`` or ``tests.a.test_b.TestC``)."""
    parts = classname.split(".")
    while parts and not (ROOT / Path(*parts)).with_suffix(".py").is_file():
        parts.pop()
    if not parts:
        raise ValueError(f"no test file for {classname!r}")
    return Path(*parts).with_suffix(".py").as_posix()


def weights(reports: list[Path]) -> dict[str, float]:
    seconds: Counter[str] = Counter()
    for report in reports:
        for case in ET.parse(report).getroot().iter("testcase"):  # noqa: S314 - CI's own report
            seconds[file_of(case.get("classname", ""))] += float(case.get("time") or 0)
    return {path: round(max(value, 0.1), 1) for path, value in sorted(seconds.items())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reports", nargs="+", type=Path)
    found = weights(parser.parse_args().reports)
    WEIGHTS.write_text(json.dumps(found, indent=0, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(found)} files, {sum(found.values()):.0f} s, written to {WEIGHTS.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
