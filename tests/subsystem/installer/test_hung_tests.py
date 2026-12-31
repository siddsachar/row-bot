"""A test that never ends names itself in CI (tests/helpers/hung_tests.py)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.installer, pytest.mark.slow]

ROOT = Path(__file__).resolve().parents[3]
NEVER_ENDS = """
import subprocess, sys, threading

def test_waits_for_ever():
    background = threading.Thread(target=threading.Event().wait, name="background", daemon=True)
    background.start()
    background.join()

def test_waits_for_a_program():
    subprocess.run([sys.executable, "-c", "import time; time.sleep(600)"])
"""
STUBBORN = """
import threading

def test_will_not_be_interrupted():
    while True:
        try:
            threading.Event().wait()
        except BaseException:
            pass
"""
CRASHES = """
import faulthandler
from row_bot import stability

def test_ends_the_whole_process(tmp_path, monkeypatch):
    monkeypatch.setattr(stability, "_CRASH_DIR", tmp_path / "crashes")
    monkeypatch.setattr(stability, "_INSTALLED", False)
    stability.setup_stability_monitoring()
    faulthandler._read_null()
"""


def _run(folder: Path, *, fail_after: float, end_after: float) -> str:
    """What a run of this folder with two workers says, all of it."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", str(folder), "--rootdir", str(folder), "-c", str(folder / "pytest.ini"),
         "-p", "tests.helpers.hung_tests", "-p", "no:cacheprovider", "-q", "-n", "2", "--dist", "loadfile",
         "--max-worker-restart=0", "-o", f"hung_test_seconds={fail_after}", "-o", f"faulthandler_timeout={end_after}",
         "-o", "faulthandler_exit_on_timeout=true"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    return result.stdout + result.stderr


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_fine.py").write_text("def test_fine():\n    pass\n", encoding="utf-8")
    return tmp_path


@pytest.mark.skipif(sys.platform == "win32", reason="needs a signal that interrupts a wait")
def test_a_hung_test_fails_with_its_stacks_and_the_run_goes_on(folder):
    (folder / "test_hung.py").write_text(NEVER_ENDS, encoding="utf-8")

    said = _run(folder, fail_after=2, end_after=60)

    assert "2 failed, 1 passed" in said
    for name in ("test_waits_for_ever", "test_waits_for_a_program"):
        assert f"Hung test: test_hung.py::{name} is still running after 2 seconds." in said
        assert f"in {name}\n" in said


def test_a_test_that_cannot_be_interrupted_ends_its_worker_and_is_named(folder):
    (folder / "test_hung.py").write_text(STUBBORN, encoding="utf-8")

    said = _run(folder, fail_after=0, end_after=3)

    assert "crashed while running 'test_hung.py::test_will_not_be_interrupted'" in said
    assert "in test_will_not_be_interrupted\n" in said
    assert "1 failed, 1 passed" in said


def test_a_crash_leaves_its_stacks_and_exit_code_in_the_log_also_with_row_bots_own_crash_reports_on(folder):
    (folder / "test_crash.py").write_text(CRASHES, encoding="utf-8")

    said = _run(folder, fail_after=0, end_after=60)

    assert "crashed while running 'test_crash.py::test_ends_the_whole_process'" in said
    assert "in test_ends_the_whole_process\n" in said
    assert f"exit code {3221225477 if sys.platform == 'win32' else -11} (" in said
