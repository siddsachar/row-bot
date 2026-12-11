"""`row-bot --quit` on the Mac quits the Row-Bot that runs, and starts no second menu-bar app (R20).

Builds installer/macos/RowBotTrayHost.m with clang next to a fake bundled Python that only
records how it was started, then runs the host with ``--quit``.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


pytestmark = [
    pytest.mark.subsystem,
    pytest.mark.installer,
    pytest.mark.platform,
    pytest.mark.skipif(sys.platform != "darwin", reason="the macOS tray host"),
]

SOURCE = Path("installer/macos/RowBotTrayHost.m")


@pytest.fixture(scope="module")
def host(tmp_path_factory) -> Path:
    if shutil.which("xcrun") is None:
        pytest.skip("needs the Xcode command line tools")
    folder = tmp_path_factory.mktemp("host")
    program = folder / "row-bot"
    result = subprocess.run(
        ["xcrun", "clang", "-fobjc-arc", "-fblocks", "-framework", "Cocoa", "-framework", "Security",
         "-mmacosx-version-min=14.0", str(SOURCE.resolve()), "-o", str(program)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    # A bare program's bundle is its folder: python/ and app/ beside it are the "bundled" version.
    python = folder / "python" / "bin" / "python3"
    python.parent.mkdir(parents=True)
    python.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" > "$ROW_BOT_TEST_RECORD"\nexit "${ROW_BOT_TEST_EXIT:-0}"\n',
        encoding="utf-8",
    )
    python.chmod(0o755)
    (folder / "app").mkdir()
    (folder / "app" / "launcher.py").write_text("", encoding="utf-8")
    return program


def _quit(host: Path, tmp_path: Path, code: int) -> tuple[subprocess.CompletedProcess, list[str]]:
    record = tmp_path / "args.txt"
    env = {
        **os.environ,
        "ROW_BOT_DATA_DIR": str(tmp_path / "data"),
        "ROW_BOT_INSTALL_ROOT": str(tmp_path / "install"),
        "ROW_BOT_INSTALL_COUNT": "0",
        "ROW_BOT_TEST_RECORD": str(record),
        "ROW_BOT_TEST_EXIT": str(code),
    }
    result = subprocess.run([str(host), "--quit"], env=env, capture_output=True, text=True,
                            timeout=30, check=False)
    started = record.read_text(encoding="utf-8").splitlines() if record.exists() else []
    return result, started


@pytest.mark.parametrize("code", [0, 1])
def test_quit_runs_the_launchers_quit_and_returns_its_answer(host, tmp_path, code) -> None:
    result, started = _quit(host, tmp_path, code)

    assert started[1:] == ["--quit"] and started[0].endswith("app/launcher.py")
    assert result.returncode == code


def test_quit_opens_no_menu_bar_app_and_touches_no_launch_state(host, tmp_path) -> None:
    result, _started = _quit(host, tmp_path, 0)

    assert result.returncode == 0  # it returned: no menu-bar app's run loop was entered
    assert not (tmp_path / "install" / "state.json").exists()  # no launch was counted or rolled back
