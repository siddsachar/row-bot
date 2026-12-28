from __future__ import annotations

from pathlib import Path

import pytest

from tests.browser.client_workspace import run_browser


pytestmark = pytest.mark.subsystem


def test_fixture_build_is_isolated_and_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[tuple[str, ...], Path, dict[str, str], bool]] = []
    environment = {"PATH": "documented-node-path", "PRIVATE": "retained"}
    destination = tmp_path / "fixture-assets"
    monkeypatch.setattr(
        run_browser.shutil,
        "which",
        lambda name, *, path: "C:/documented/node.exe"
        if name == "node" and path == environment["PATH"]
        else None,
    )
    monkeypatch.setattr(
        run_browser.subprocess,
        "run",
        lambda command, *, cwd, env, check: calls.append(
            (tuple(command), cwd, dict(env), check)
        ),
    )

    run_browser._build_fixture_assets(destination, environment)

    assert destination.is_dir()
    assert len(calls) == 2
    assert calls[0][0][-3:] == ("--outDir", str(destination), "--emptyOutDir")
    assert calls[1][0][-1] == str(destination)
    assert all(call[1] == run_browser.ROOT / "frontend" for call in calls)
    assert all(call[2]["VITE_ENABLE_FIXTURES"] == "1" for call in calls)
    assert all(call[3] is True for call in calls)
    assert "VITE_ENABLE_FIXTURES" not in environment



def test_the_browser_tests_app_is_never_counted_as_an_installation(tmp_path: Path, monkeypatch) -> None:
    from tests.browser.client_foundation.run_browser import private_environment

    monkeypatch.setenv("ROW_BOT_INSTALL_COUNT", "1")

    assert private_environment(tmp_path / "run", 8126, "token")["ROW_BOT_INSTALL_COUNT"] == "0"


def test_a_failed_runs_summary_names_the_tests_that_did_not_pass_and_why() -> None:
    from tests.browser.client_foundation.run_browser import failure_summary

    log = "\n".join([
        "Running 3 tests using 1 worker",
        "  ✓  1 [chromium-desktop] › tests/browser/a.spec.ts:5:1 › opens (2.1s)",
        "  ✘  2 [chromium-desktop] › tests/browser/wake-word.spec.ts:102:1 › listens (9.0s)",
        "",
        "  1) [chromium-desktop] › tests/browser/wake-word.spec.ts:102:1 › listens ──────",
        "    Error: Unexplained console errors",
        "",
        "  1 failed",
        "    [chromium-desktop] › tests/browser/wake-word.spec.ts:102:1 › listens",
        "  1 flaky",
        "    [chromium-desktop] › tests/browser/b.spec.ts:7:1 › saves",
        "  1 passed (21.3s)",
    ])

    summary = failure_summary(log)

    assert summary[0].startswith("  1) [chromium-desktop] › tests/browser/wake-word.spec.ts:102:1")
    assert "    Error: Unexplained console errors" in summary
    assert "    [chromium-desktop] › tests/browser/wake-word.spec.ts:102:1 › listens" in summary
    assert summary[-1] == "  1 passed (21.3s)"


def test_a_long_failure_keeps_its_first_error_and_its_closing_summary() -> None:
    from tests.browser.client_foundation.run_browser import failure_summary

    errors = [f"    at frame {n}" for n in range(500)]
    log = "\n".join(["  1) [chromium-desktop] › tests/browser/a.spec.ts:5:1 › opens", *errors,
                     "  1 failed", "    [chromium-desktop] › tests/browser/a.spec.ts:5:1 › opens", "  2 passed (3.0s)"])

    summary = failure_summary(log, limit=40)

    assert len(summary) <= 40
    assert summary[0] == "  1) [chromium-desktop] › tests/browser/a.spec.ts:5:1 › opens"
    assert summary[-3:] == ["  1 failed", "    [chromium-desktop] › tests/browser/a.spec.ts:5:1 › opens",
                            "  2 passed (3.0s)"]


def test_a_run_that_died_without_a_summary_shows_its_last_lines() -> None:
    from tests.browser.client_foundation.run_browser import failure_summary

    log = "\n".join(f"line {n}" for n in range(100))

    assert failure_summary(log) == [f"line {n}" for n in range(70, 100)]


def test_a_run_out_of_time_says_so_with_how_far_it_got_and_what_was_running() -> None:
    """#2168: 211 of 221 tests had passed, none failed, and the log said only "Browser result: 1"."""
    from tests.browser.client_foundation.run_browser import out_of_time

    log = "\n".join([
        "Running 4 tests using 1 worker",
        "  start [chromium-desktop] › tests/browser/a.spec.ts:5 › opens",
        "\x1b[32m  ✓  1 \x1b[39m[chromium-desktop] › tests/browser/a.spec.ts:5:1 › opens (3.0s)",
        "  -  2 [chromium-desktop] › tests/browser/a.spec.ts:9:1 › on a phone only",
        "  start [chromium-desktop] › tests/browser/b.spec.ts:7 › closes",
        "  ✘  3 [chromium-desktop] › tests/browser/b.spec.ts:7:1 › closes (9.0s)",
        "  start [chromium-desktop] › tests/browser/b.spec.ts:7 › closes",
        "  ✓  4 [chromium-desktop] › tests/browser/b.spec.ts:7:1 › closes (retry #1) (2.0s)",
        "  start [chromium-desktop] › tests/browser/c.spec.ts:12 › the details card",
        "",
    ])

    said = out_of_time(log, 1680)

    assert "OUT OF TIME" in said and "1680 s" in said and "3 of 4 tests" in said
    assert said.endswith("[chromium-desktop] › tests/browser/c.spec.ts:12 › the details card")
    assert "no test had started" in out_of_time("", 1680)


def test_playwrights_output_reaches_the_console_as_it_comes_with_the_runs_secrets_redacted() -> None:
    """A run stopped at a CI job's limit still shows the tests it started, never its control token or launch
    secret, nor the checkout's path."""
    import io

    from tests.browser.client_foundation.run_browser import ROOT, relay

    lines = ["  start [chromium-desktop] › tests/browser/a.spec.ts:5 › opens\n",
             f"  GET http://127.0.0.1:9/x?token=secret-token&launch=launch-secret from {ROOT}\\frontend\n"]
    log, console = io.StringIO(), io.StringIO()

    relay(io.StringIO("".join(lines)), log, console,
          {"secret-token": "<fixture-control>", "launch-secret": "<launch-secret>"})

    assert log.getvalue() == "".join(lines)
    assert console.getvalue() == (
        "  start [chromium-desktop] › tests/browser/a.spec.ts:5 › opens\n"
        "  GET http://127.0.0.1:9/x?token=<fixture-control>&launch=<launch-secret> from <checkout>\\frontend\n")
