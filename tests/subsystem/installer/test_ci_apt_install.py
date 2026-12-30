"""CI's Ubuntu packages: a slow mirror costs a job a minute, not the job."""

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
    # Never on Windows or macOS: bash there can be WSL's, or lacks `timeout`.
    pytest.mark.skipif(sys.platform != "linux" or not shutil.which("timeout"), reason="runs an Ubuntu runner's script"),
]

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "ci_apt_install.sh"
MIRRORS = ["http://first.invalid/ubuntu/", "https://second.invalid/ubuntu/", "https://third.invalid/ubuntu/"]
FAKES = {
    "sudo": 'exec "$@"',
    "sleep": "exit 0",
    # Playwright's list of what is missing.
    "node": 'echo "Missing system dependencies (2):"; echo "  libnss3"; echo "  xvfb"; exit 1',
    # Downloads from the mirror that comes first; a slow one never gets there.
    "apt-get": """mirror="$(head -1 "$ROW_BOT_APT_MIRRORS" | cut -f1)"
echo "$mirror $*" >> "$LOG"
case "$*" in *--no-download*) exit 0;; esac
case " $SLOW " in *" $mirror "*) exec tail -f /dev/null;; esac
case " $BROKEN " in *" $mirror "*) exit 100;; esac
""",
}


def _run(tmp_path: Path, *arguments: str, slow: str = "", broken: str = "") -> tuple[int, str, list[tuple[str, str]]]:
    """Its exit code, what it said, and every apt-get call as (mirror, arguments)."""
    fakes, work = tmp_path / "bin", tmp_path / "work"
    fakes.mkdir()
    (work / "frontend").mkdir(parents=True)
    for name, body in FAKES.items():
        (fakes / name).write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
        (fakes / name).chmod(0o755)
    mirrors, log = tmp_path / "apt-mirrors.txt", tmp_path / "calls"
    mirrors.write_text("".join(f"{url}\tpriority:{n}\n" for n, url in enumerate(MIRRORS, 1)), encoding="utf-8")
    log.touch()
    result = subprocess.run(
        ["bash", str(SCRIPT), *arguments], cwd=work, capture_output=True, text=True, timeout=20,
        env={"PATH": f"{fakes}{os.pathsep}/usr/bin:/bin", "LOG": str(log), "SLOW": slow, "BROKEN": broken,
             "ROW_BOT_APT_MIRRORS": str(mirrors), "ROW_BOT_APT_TRY_SECONDS": "0.2 0.2 0.2"},
    )
    calls = [tuple(line.split(" ", 1)) for line in log.read_text(encoding="utf-8").splitlines()]
    return result.returncode, result.stdout + result.stderr, calls


def _installs(calls: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [call for call in calls if "--no-download" in call[1]]


def test_packages_are_downloaded_and_then_installed(tmp_path):
    code, said, calls = _run(tmp_path, "ffmpeg", "libgl1")

    assert code == 0, said
    assert {mirror for mirror, _ in calls} == {MIRRORS[0]}
    assert [arguments.split()[0] for _, arguments in calls] == ["update", "install", "install"]
    assert "--download-only ffmpeg libgl1" in calls[1][1]
    assert _installs(calls) == [calls[2]] and calls[2][1].endswith("ffmpeg libgl1")
    assert "::warning::" not in said


@pytest.mark.parametrize("trouble", ["slow", "broken"])
def test_a_mirror_that_is_slow_or_refuses_gives_way_to_the_next(tmp_path, trouble):
    code, said, calls = _run(tmp_path, "ffmpeg", **{trouble: " ".join(MIRRORS[:2])})

    assert code == 0, said
    assert list(dict.fromkeys(mirror for mirror, _ in calls)) == MIRRORS
    assert [mirror for mirror, _ in _installs(calls)] == [MIRRORS[2]]
    assert said.count("::warning::") == 2


def test_it_gives_up_after_the_last_mirror_and_installs_nothing(tmp_path):
    code, said, calls = _run(tmp_path, "ffmpeg", slow=" ".join(MIRRORS))

    assert code == 1
    assert "::error::" in said
    assert _installs(calls) == []


def test_a_browser_gets_the_packages_playwright_misses(tmp_path):
    code, said, calls = _run(tmp_path, "--browser", "chromium")

    assert code == 0, said
    assert _installs(calls)[0][1].endswith("--no-download libnss3 xvfb")
