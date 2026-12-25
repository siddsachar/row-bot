"""The nightly browser specs nearest to a pull request's client files run as advice: they warn and never block."""

from __future__ import annotations

import pytest

import scripts.browser_near_specs as near
from scripts.browser_near_specs import Failed, Near

pytestmark = [pytest.mark.subsystem, pytest.mark.installer]

HOME = "frontend/src/features/home/OverviewHome.tsx"
PANEL = "frontend/src/features/home/MemoryPanel.tsx"
CLIENT = {
    HOME: "<h2>All quiet.</h2>\n<Button>New workflow</Button>\n<h3>Needs you</h3>\n<h3>Today</h3>\n",
    PANEL: "<Tab>Graph</Tab>\n<Tab>Memories</Tab>\n<Tab>Clean up</Tab>\n<h3>Today</h3>\n",
}


def _spec(*looked_for: str) -> str:
    return "\n".join(f"await expect(page.getByText('{words}')).toBeVisible();" for words in looked_for)


SPECS = {
    "home-overview": _spec("All quiet.", "New workflow", "Needs you"),
    "settings": _spec("Graph", "Memories", "Clean up", "Today"),
    "terminal": _spec("Open a terminal", "Today"),
}


def test_the_specs_that_look_for_a_changed_files_words_are_picked_though_no_word_went() -> None:
    assert near.near_specs([HOME], CLIENT, SPECS) == [Near("home-overview", 3.0, HOME)]
    both = near.near_specs([HOME, PANEL], CLIENT, SPECS)
    assert [(item.spec, item.file) for item in both] == [("settings", PANEL), ("home-overview", HOME)]


def test_words_shown_everywhere_bring_in_no_spec_and_at_most_two_are_picked() -> None:
    everywhere = {f"frontend/src/{index}.tsx": CLIENT[HOME] for index in range(6)}
    assert near.near_specs(everywhere, everywhere, SPECS) == []
    alike = {f"spec-{index}": SPECS["home-overview"] for index in range(4)}
    assert [item.spec for item in near.near_specs([HOME], CLIENT, alike)] == ["spec-0", "spec-1"]


def test_only_client_code_is_compared() -> None:
    assert near.pick(["src/row_bot/tasks.py", "docs-site/docs/index.mdx",
                      "frontend/src/features/home/OverviewHome.test.tsx"]) == []


def _report(*tests: tuple) -> dict:
    """Playwright's JSON report of (title, line, status, how each try ended, what was expected if not a pass)."""

    return {"suites": [{"title": "home-overview.spec.ts", "suites": [{"title": "Home", "specs": [
        {"title": title, "line": line, "tests": [{"status": status, "expectedStatus": expected,
                                                  "results": [{"status": end} for end in ends]}]}
        for title, line, status, ends, expected in ((*test, "passed")[:5] for test in tests)]}]}]}


def test_a_failing_spec_is_a_warning_with_its_line_and_the_changed_file(monkeypatch, tmp_path, capsys) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    report = _report(
        ("opens", 10, "expected", ["passed"]), ("settles", 20, "flaky", ["failed", "passed"]),
        ("only on a desktop", 30, "skipped", ["skipped"], "skipped"),
        ("an empty profile\n::error::x", 396, "unexpected", ["failed", "failed"]),
        # The time was up in the middle of one, and before the next.
        ("a busy profile", 430, "skipped", ["interrupted"]), ("a long list", 460, "skipped", []))

    failures = near.run([Near("home-overview", 3.5, HOME)], "phone", 400, run_one=lambda *asked: report)

    assert failures == [Failed("home-overview", "phone", 396, "Home › an empty profile\n::error::x")]
    commands = [line for line in capsys.readouterr().out.splitlines() if line.startswith("::")]
    [warned] = commands  # The title's own line break and "::error" stay inside the one warning.
    assert warned.startswith("::warning file=frontend/tests/browser/home-overview.spec.ts,line=396,title=")
    assert HOME in warned and "phone size" in warned
    assert "2 passed, 1 failed, **2 didn't run**, the time was up." in summary.read_text(encoding="utf-8")


def test_what_could_not_run_is_said(monkeypatch, capsys) -> None:
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    picks = [Near("home-overview", 3.5, HOME)]
    asked: list[str] = []

    def no_report(spec, size, left):
        asked.append(spec)

    assert near.run(picks, "desktop", 400, run_one=no_report) == []
    assert "**didn't run**, its browser run ended without results." in capsys.readouterr().out
    assert near.run(picks, "desktop", 20, run_one=no_report) == []
    assert "**didn't run**, the time was up." in capsys.readouterr().out
    assert near.run(picks, "desktop", 400, ready=False, run_one=no_report) == []
    assert "**didn't run**, the job's setup failed." in capsys.readouterr().out
    assert asked == ["home-overview"]


def test_a_failing_spec_never_fails_the_job(monkeypatch, tmp_path) -> None:
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(near, "EVIDENCE", str(tmp_path / "evidence"))
    monkeypatch.setattr(near, "pick", lambda changed: [Near("home-overview", 3.5, HOME)])
    monkeypatch.setattr(near, "run", lambda *args, **kwargs: [Failed("home-overview", "phone", 396, "empty")])

    assert near.main(["run", "--base", "HEAD"]) == 0
    assert output.read_text(encoding="utf-8") == "failed=true\n"
    assert near.main(["run", "--base", "no-such-commit"]) == 0


def test_a_spec_runs_at_phone_size_only_where_the_nightly_does() -> None:
    picks = [Near("settings", 9.0, PANEL), Near("home-overview", 3.5, HOME), Near("memory-review", 3.1, PANEL)]

    desktop, phone = ([item.spec for item in near.runs(picks, size)] for size in ("desktop", "phone"))

    assert sorted(desktop) == ["home-overview", "memory-review", "settings"]
    assert phone == ["home-overview", "settings"]
    assert desktop[-1] == "settings"  # The longest last, so that it alone meets the time limit.
