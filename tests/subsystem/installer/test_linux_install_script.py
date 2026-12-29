"""The Linux package's install.sh while Row-Bot is open: it says which version stays open, and never replaces
the release that runs.

Runs the real script on a small package whose python3 hands install_layout.py to this interpreter. The Row-Bot
that is open is a copy of `sleep` inside its release, started under the lock bin/row-bot holds.
"""

from __future__ import annotations

import json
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
    pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("flock"),
                       reason="install.sh reads /proc and the launcher's flock"),
]

SCRIPT = Path("installer/linux/install.sh").resolve()
LAYOUT = Path("src/row_bot/install_layout.py").resolve()


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


def _install(tmp_path: Path, home: Path, version: str) -> subprocess.CompletedProcess[str]:
    package = tmp_path / f"package-{version}"
    if not package.exists():
        for folder in ("bin", "python/bin", "app/src/row_bot", "share/applications"):
            (package / folder).mkdir(parents=True)
        shutil.copy2(SCRIPT, package / "install.sh")
        shutil.copy2(LAYOUT, package / "app/src/row_bot/install_layout.py")
        (package / "app/launcher.py").write_text("", encoding="utf-8")
        (package / "install_info.json").write_text(json.dumps({"version": version}), encoding="utf-8")
        for program, text in (("bin/row-bot", "#!/bin/sh\n"),
                              ("python/bin/python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')):
            (package / program).write_text(text, encoding="utf-8")
            (package / program).chmod(0o755)
        for entry, command in (("RowBot", "row-bot"), ("RowBot.OpenLink", "row-bot --open-link %u")):
            (package / f"share/applications/ai.row-bot.{entry}.desktop").write_text(f"Exec={command}\n", encoding="utf-8")
    environment = {"PATH": os.environ["PATH"], "HOME": str(home), "XDG_DATA_HOME": str(home / "share")}
    return subprocess.run(["bash", str(package / "install.sh")], env=environment, capture_output=True, text=True,
                          timeout=60, check=False)


@pytest.fixture
def open_row_bot(home):
    """Start a program from an installed release, holding the launcher's lock as bin/row-bot does."""
    running = []

    def start(version: str) -> subprocess.Popen:
        root = home / "share/row-bot"
        program = root / "releases" / version / "python/bin/sleep"
        shutil.copy2(shutil.which("sleep"), program)
        process = subprocess.Popen(["flock", "-n", "--no-fork", str(root / ".launcher-1.lock"), str(program), "60"])
        running.append(process)
        while os.readlink(f"/proc/{process.pid}/exe") != str(program.resolve()):
            assert process.poll() is None
        return process

    yield start
    for process in running:
        process.kill()
        process.wait()


def test_a_newer_version_installs_and_says_which_one_is_still_open(tmp_path, home, open_row_bot):
    assert _install(tmp_path, home, "5.5.2").returncode == 0
    row_bot = open_row_bot("5.5.2")

    result = _install(tmp_path, home, "5.6.0")

    assert result.returncode == 0, result.stderr
    assert "Row-Bot 5.5.2 is still open" in result.stdout and "--quit" in result.stdout
    assert os.readlink(home / "share/row-bot/current") == "releases/5.6.0"
    assert row_bot.poll() is None


def test_the_release_that_runs_is_never_replaced(tmp_path, home, open_row_bot):
    assert _install(tmp_path, home, "5.6.0").returncode == 0
    row_bot = open_row_bot("5.6.0")
    program = home / "share/row-bot/releases/5.6.0/python/bin/sleep"

    refused = _install(tmp_path, home, "5.6.0")

    assert refused.returncode == 1 and "Nothing was changed" in refused.stderr
    assert program.is_file() and row_bot.poll() is None

    row_bot.kill()
    row_bot.wait()
    assert _install(tmp_path, home, "5.6.0").returncode == 0
    assert not program.exists()  # replaced whole


def test_with_row_bot_closed_it_says_nothing_about_an_open_one(tmp_path, home):
    assert _install(tmp_path, home, "5.5.2").returncode == 0

    result = _install(tmp_path, home, "5.6.0")

    assert result.returncode == 0 and "still open" not in result.stdout + result.stderr
