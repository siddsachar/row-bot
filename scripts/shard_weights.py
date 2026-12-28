"""Write how long CI's tests take, so its jobs share them evenly.

``tests/shard_weights.json`` has each test file's seconds in the pull-request pass. CI deals test files to the
Python shards by these weights (``tests/conftest.py``,
``shard_files``). Refresh them from the JUnit files a CI run keeps (the
``python-test-times-*`` artifacts) when the shards drift apart:

    gh run download <run id> -p "python-test-times-*" -D .tmp/ci-times
    uv run python scripts/shard_weights.py .tmp/ci-times/*/python-tests.xml

``tests/browser_spec_weights.json`` has each browser spec's seconds at the computer's size, the middle of several
runs (runners differ by a third). CI deals the browser smoke by them (``run_test_matrix.py``, ``smoke_shard``).
Refresh them from the logs of some green "Browser smoke" and "Browser nightly set" jobs:

    gh api repos/<owner>/<repo>/actions/jobs/<job id>/logs > .tmp/ci-times/<job id>.log
    uv run python scripts/shard_weights.py --browser .tmp/ci-times/*.log
"""

from __future__ import annotations

import argparse
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS = ROOT / "tests" / "shard_weights.json"
BROWSER_WEIGHTS = ROOT / "tests" / "browser_spec_weights.json"

# A passed test in Playwright's list: "  ✓  12 [chromium-desktop] › tests/browser/shell.spec.ts:5:1 › … (3.0s)".
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
_BROWSER_TEST = re.compile(r"(?:✓|\bok)\s+\d+ \[chromium-(?:desktop|buddy-overlay)\] › (?:.*[\\/])?([\w-]+)\.spec\.ts:\d+"
                           r".* \(([\d.]+)(ms|s|m)\)$")
_SECONDS = {"ms": 0.001, "s": 1.0, "m": 60.0}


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


def browser_weights(logs: list[str]) -> dict[str, float]:
    """Each browser spec's seconds, the middle of the runs whose job *logs* are given."""
    runs: defaultdict[str, list[float]] = defaultdict(list)
    for log in logs:
        seconds: Counter[str] = Counter()
        for line in log.splitlines():
            if found := _BROWSER_TEST.search(_COLOUR.sub("", line).rstrip()):
                seconds[found[1]] += float(found[2]) * _SECONDS[found[3]]
        for spec, value in seconds.items():
            runs[spec].append(value)
    return {spec: round(max(median(values), 0.1), 1) for spec, values in sorted(runs.items())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--browser", action="store_true", help="the files are browser jobs' logs")
    parser.add_argument("reports", nargs="+", type=Path)
    options = parser.parse_args()
    if options.browser:
        target = BROWSER_WEIGHTS
        found = browser_weights([path.read_text(encoding="utf-8", errors="replace") for path in options.reports])
    else:
        target, found = WEIGHTS, weights(options.reports)
    target.write_text(json.dumps(found, indent=0, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(found)} files, {sum(found.values()):.0f} s, written to {target.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
