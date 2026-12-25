"""Nightly browser specs a pull request may break without removing a word from the client.

The browser smoke already runs the nightly specs that look for words a change removed
(browser_affected_specs.py). A change can also break a spec by moving a control or adding a row (#1892, #1926:
the nightly's settings and home-overview specs failed). This picks the nightly specs nearest to the changed
client files: those that look for the most words these files show, a word counting for less the more files show it.

It is a guess, so it only warns. CI's "Nearby browser specs" job runs the picks and always ends green; a failing
test becomes a warning that names the spec and the changed file. The ``changed`` tier prints the picks.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import browser_affected_specs as words  # noqa: E402

# Tried on the 134 merges with client changes of 20 to 25 December 2026: at this score it picks on 79 of them.
NEAR = 3.0
MOST = 2
# A run shorter than this would only start its backend.
SHORTEST = 45
EVIDENCE = ".local/evidence/browser-near"


@dataclass(frozen=True)
class Near:
    """A spec near the change, how near, and the changed file that counted most."""

    spec: str
    score: float
    file: str


@dataclass(frozen=True)
class Failed:
    spec: str
    size: str
    line: int
    title: str


def near_specs(changed: Iterable[str], client: dict[str, str], specs: dict[str, str]) -> list[Near]:
    """The nearest of *specs* (name to text) to the *changed* files of *client* (path to code), nearest first."""

    looked_for = {name: {words._unescape(single or double) for single, double in words._LOOKED_FOR.findall(text)}
                  for name, text in specs.items()}
    wanted = set().union(*looked_for.values()) if looked_for else set()
    shown_in: dict[str, set[str]] = defaultdict(set)
    for path, code in client.items():
        for line in code.splitlines():
            for word in words._strings(line) & wanted:
                shown_in[word].add(path)
    touched = set(changed)
    found = []
    for name, wants in looked_for.items():
        by_file: dict[str, float] = defaultdict(float)
        for word in wants:
            for path in shown_in[word] & touched:
                by_file[path] += 1 / len(shown_in[word]) ** 2
        if (score := sum(by_file.values())) >= NEAR:
            found.append(Near(name, score, min(by_file, key=lambda path: (-by_file[path], path))))
    return sorted(found, key=lambda item: (-item.score, item.spec))[:MOST]


def pick(changed: Iterable[str], root: Path = ROOT) -> list[Near]:
    """The nightly-only specs nearest to the changed client files, in *root* as it is now."""

    from scripts import run_test_matrix as matrix

    changed = [path for path in (name.replace("\\", "/") for name in changed) if words._client_source(path)]
    if not changed:
        return []
    client = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8", errors="replace")
              for path in (root / words.CLIENT).rglob("*.ts*")}
    nightly = {*matrix.BROWSER_NIGHTLY_SPECS, *matrix.BROWSER_APPS_SPECS, *matrix.BROWSER_UNIFIED_SPECS}
    return near_specs(changed, {path: code for path, code in client.items() if words._client_source(path)},
                      {name: text for name, text in words._specs_now(root).items() if name in nightly})


def describe(picks: list[Near]) -> list[str]:
    return [f"nearby browser spec: {item.spec} (it looks for words that {item.file} shows)" for item in picks]


def runs(picks: list[Near], size: str, root: Path = ROOT) -> list[Near]:
    """The picks to run at *size* (at phone size only those the nightly runs there), the shorter spec first."""

    from scripts.run_test_matrix import BROWSER_PHONE_SPECS

    texts = words._specs_now(root)
    return sorted((item for item in picks if size == "desktop" or item.spec in BROWSER_PHONE_SPECS),
                  key=lambda item: len(texts.get(item.spec, "")))


def read_results(results: dict, spec: str, size: str) -> tuple[int, int, list[Failed]]:
    """How many tests of a Playwright JSON report passed, how many never ran to their end, and which failed.

    A test that skips itself (it isn't for this size) is none of these.
    """

    passed = waiting = 0
    failed: list[Failed] = []

    def walk(suite: dict, titles: tuple[str, ...]) -> None:
        nonlocal passed, waiting
        for item in suite.get("specs", ()):
            for test in item.get("tests", ()):
                ends = [result.get("status") for result in test.get("results", ())]
                if test.get("status") == "unexpected":
                    failed.append(Failed(spec, size, int(item.get("line", 1)), " › ".join((*titles, item["title"]))))
                elif ends and ends[-1] == "passed":
                    passed += 1
                elif test.get("expectedStatus") != "skipped":
                    waiting += 1
        for inner in suite.get("suites", ()):
            walk(inner, (*titles, inner.get("title", "")))

    for file in results.get("suites", ()):
        walk(file, ())
    return passed, waiting, failed


def _run(spec: str, size: str, seconds: int) -> dict | None:
    """Run one spec at one size for at most *seconds*; Playwright's report, or None when it made none."""

    from scripts.run_test_matrix import NIGHTLY_RETRY, _browser, _specs

    evidence = ROOT / EVIDENCE / f"{spec}-{size}"
    # Playwright stops itself first, so that it writes its report; the runner and this wait are behind it.
    os.environ["ROW_BOT_BROWSER_TIMEOUT"] = str(seconds - 10)
    command = _browser(f"browser-near-{size}", *NIGHTLY_RETRY, f"--project=chromium-{size}",
                       f"--global-timeout={(seconds - 25) * 1000}", *_specs(spec))
    print(f":: {command.name}: {command.display()}", flush=True)
    try:
        subprocess.run(command.argv, cwd=ROOT, check=False, timeout=seconds,
                       env={**os.environ, **command.env, "ROW_BOT_BROWSER_EVIDENCE": str(evidence)})
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"{spec} at {size} size stopped: {type(error).__name__}", flush=True)
    for report in evidence.glob("*/playwright-results.json"):
        try:
            return json.loads(report.read_text(encoding="utf-8"))
        except ValueError:
            return None
    return None


def _escape(text: str, *, inside: bool = False) -> str:
    """*text* for a workflow command: a test's title can't end the command or begin another."""

    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if inside else text


def warning(failed: Failed, file: str) -> str:
    return (f"::warning file={_escape(f'{words.SPECS}/{failed.spec}.spec.ts', inside=True)},line={failed.line},"
            f"title={_escape('A nearby nightly browser spec fails', inside=True)}::"
            + _escape(f"{failed.spec}.spec.ts:{failed.line} fails at {failed.size} size: {failed.title}. This pull "
                      f"request changes {file}, which shows words the spec looks for. The nightly would fail here "
                      "too, unless main already does. It never blocks the pull request."))


def _plain(text: str) -> str:
    """*text* in the summary's Markdown, as words only."""

    return " ".join(text.split()).replace("`", "'").replace("<", "&lt;").replace("|", "\\|")


def _tell(lines: list[str]) -> None:
    print("\n".join(lines), flush=True)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")


def _output(name: str, value: str) -> None:
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as file:
            file.write(f"{name}={value}\n")


def run(picks: list[Near], size: str, seconds: float, *, ready: bool = True, run_one=_run) -> list[Failed]:
    """Run the picks at *size* within *seconds*; the summary says what passed, what failed and what didn't run."""

    end = time.monotonic() + seconds
    lines, failures = [f"### Nearby browser specs, {size} size", "",
                       "The nightly specs nearest to the client files this pull request changes. They only warn.", ""], []
    for item in runs(picks, size):
        name = f"- `{item.spec}.spec.ts` (near `{item.file}`): "
        left = int(end - time.monotonic())
        if not ready:
            lines.append(name + "**didn't run**, the job's setup failed.")
            continue
        if left < SHORTEST:
            lines.append(name + "**didn't run**, the time was up.")
            continue
        report = run_one(item.spec, size, left)
        passed, waiting, failed = read_results(report or {}, item.spec, size)
        if not passed and not waiting and not failed:
            lines.append(name + "**didn't run**, its browser run ended without results.")
            continue
        said = f"{passed} passed, {len(failed)} failed"
        lines.append(name + said + (f", **{waiting} didn't run**, the time was up." if waiting else "."))
        for one in failed:
            lines.append(f"  - ⚠️ line {one.line}: {_plain(one.title)}")
            print(warning(one, item.file), flush=True)
        failures += failed
    _tell(lines)
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pick", "run"), help="Say the picks, or run them and warn.")
    parser.add_argument("--size", choices=("desktop", "phone"), default="desktop", help="The window to run them in.")
    parser.add_argument("--base", default="origin/main", help="The commit to compare HEAD with.")
    parser.add_argument("--until", type=float, help="When to stop, in seconds since 1970 (default: 8 minutes from now).")
    parser.add_argument("--setup-failed", action="store_true", help="Run nothing, and say that the setup failed.")
    args = parser.parse_args(argv)
    diff = subprocess.run(["git", "diff", "--name-only", args.base, "HEAD", "--", words.CLIENT], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if diff.returncode != 0:
        _tell([f"Nearby browser specs: none; git couldn't compare {args.base} with HEAD."])
        return 0
    picks = pick(diff.stdout.splitlines())
    if args.action == "pick":
        here = runs(picks, args.size)
        _output("found", "true" if here else "false")
        if here:
            print("\n".join(describe(here)))
        else:
            _tell([f"Nearby browser specs, {args.size} size: none is near this pull request's client files."])
        return 0
    shutil.rmtree(ROOT / EVIDENCE, ignore_errors=True)
    seconds = args.until - time.time() if args.until else 480
    _output("failed", "true" if run(picks, args.size, seconds, ready=not args.setup_failed) else "false")
    return 0  # Never the failing tests' code: the job warns, and a red job would stop a merge.


if __name__ == "__main__":
    raise SystemExit(main())
