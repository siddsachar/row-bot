"""The Mac app leaves the menu-bar item to a 5.6 launcher, and draws its own when that launcher doesn't (S13).

Builds installer/macos/RowBotTrayHost.m with clang into a Row-Bot.app whose bundled "Python" is a shell script that
plays a launcher: it claims the item (creates the file ROW_BOT_HOST_MENU_CLAIM names, failing if it is there), stays
silent, claims late, gives the item back, quits or ends. The app says in launcher-host.log who drew the item
(``menu_bar owner=launcher`` or ``menu_bar owner=host reason=...``). The launcher's side is
tests/subsystem/client_host/test_macos_menu_bar_launcher.py.
"""
from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from row_bot import install_layout as layout
from row_bot import profile_restore


pytestmark = [
    pytest.mark.subsystem,
    pytest.mark.installer,
    pytest.mark.platform,
    pytest.mark.skipif(sys.platform != "darwin", reason="the macOS app"),
]

SOURCE = Path("installer/macos/RowBotTrayHost.m")

# Says how it was started, then plays the launcher ROW_BOT_TEST_MODE asks for, and runs until it is stopped.
LAUNCHER = '''#!/bin/sh
trap 'exit 0' TERM
here="$(basename "$(dirname "$(dirname "$(dirname "$0")")")")"
echo "start $here claim=${ROW_BOT_HOST_MENU_CLAIM:+set} args=$*" >> "$ROW_BOT_TEST_RECORD"
claim() {
    [ -n "$ROW_BOT_HOST_MENU_CLAIM" ] || return 0
    if ( set -C; echo "launcher $$" > "$ROW_BOT_HOST_MENU_CLAIM" ) 2>/dev/null; then
        echo drew >> "$ROW_BOT_TEST_RECORD"
    else
        echo lost >> "$ROW_BOT_TEST_RECORD"
    fi
}
case "$ROW_BOT_TEST_MODE" in
    claim) claim ;;
    late) sleep 3; claim ;;
    quit) claim; sleep 1; exit 0 ;;
    give_back) claim; sleep 1; rm -f "$ROW_BOT_HOST_MENU_CLAIM"; echo gave_back >> "$ROW_BOT_TEST_RECORD" ;;
    end) exit 1 ;;
    hand_over) exit 0 ;;
esac
while :; do sleep 0.1; done
'''


@pytest.fixture(scope="module")
def host(tmp_path_factory) -> Path:
    if shutil.which("xcrun") is None:
        pytest.skip("needs the Xcode command line tools")
    program = tmp_path_factory.mktemp("host") / "row-bot"
    result = subprocess.run(
        ["xcrun", "clang", "-fobjc-arc", "-fblocks", "-framework", "Cocoa", "-framework", "Security",
         "-mmacosx-version-min=14.0", str(SOURCE.resolve()), "-o", str(program)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return program


def _version_folder(folder: Path) -> None:
    python = folder / "python" / "bin" / "python3"
    python.parent.mkdir(parents=True)
    python.write_text(LAUNCHER, encoding="utf-8")
    python.chmod(0o755)
    (folder / "app").mkdir()
    (folder / "app" / "launcher.py").write_text("", encoding="utf-8")


class _App:
    """A Row-Bot.app of version BUNDLE, its install root with the updates STAGED, and what its launchers did."""

    def __init__(self, host: Path, tmp_path: Path, bundle: str, staged: tuple[str, ...] = ()) -> None:
        contents = tmp_path / "Row-Bot.app" / "Contents"
        (contents / "MacOS").mkdir(parents=True)
        self.program = Path(shutil.copy2(host, contents / "MacOS" / "row-bot"))
        (contents / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "ai.row-bot.assistant", "CFBundleExecutable": "row-bot",
            "CFBundlePackageType": "APPL", "CFBundleShortVersionString": bundle}))
        self.install = tmp_path / "install"
        _version_folder(contents / "Resources")
        for version in staged:
            _version_folder(self.install / "versions" / version)
        self.data = tmp_path / "data"
        self.record = tmp_path / "launchers.txt"
        self.log = self.data / "launcher-host.log"
        self.env = {**os.environ, "ROW_BOT_DATA_DIR": str(self.data), "ROW_BOT_INSTALL_ROOT": str(self.install),
                    "ROW_BOT_INSTALL_COUNT": "0", "ROW_BOT_NO_MOVE_TO_APPLICATIONS": "1",
                    "ROW_BOT_TEST_RECORD": str(self.record), "ROW_BOT_HOST_MENU_WAIT": "1"}
        self.running: subprocess.Popen | None = None
        self.started = 0.0

    def open(self, mode: str, *words: str, wait: str = "1") -> _App:
        self.started = time.monotonic()
        self.running = subprocess.Popen([str(self.program), *words],
                                        env={**self.env, "ROW_BOT_TEST_MODE": mode, "ROW_BOT_HOST_MENU_WAIT": wait})
        return self

    def close(self) -> None:
        if self.running is not None and self.running.poll() is None:
            self.running.terminate()
            try:
                self.running.wait(timeout=30)
            finally:
                self.running.kill()

    def lines(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def launchers(self) -> list[str]:
        return self.record.read_text(encoding="utf-8").splitlines() if self.record.exists() else []

    def first_launcher(self, timeout: float = 15.0) -> str:
        """How the first launcher was started, once it has written it (the app may log its choice first)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.launchers():
                return self.launchers()[0]
            time.sleep(0.05)
        raise AssertionError(f"no launcher started; the log: {self.lines()}")

    def wait_for(self, text: str, timeout: float = 15.0) -> float:
        """Seconds from opening the app until its log says TEXT."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if any(text in line for line in self.lines()):
                return time.monotonic() - self.started
            time.sleep(0.05)
        raise AssertionError(f"{text!r} never came; the log: {self.lines()}; the launchers: {self.launchers()}")

    def owners(self) -> list[str]:
        return [line.split("menu_bar ", 1)[1] for line in self.lines() if "menu_bar owner=" in line]


@pytest.fixture
def app(host, tmp_path):
    made: list[_App] = []

    def make(bundle: str, staged: tuple[str, ...] = ()) -> _App:
        made.append(_App(host, tmp_path, bundle, staged))
        return made[-1]

    yield make
    for each in made:
        each.close()


@pytest.mark.parametrize("bundle", ["5.6.0", "5.6.0-rc.1"])
def test_a_launcher_that_claims_the_item_draws_it_and_the_app_draws_none(app, bundle) -> None:
    mac = app(bundle).open("claim")

    mac.wait_for("menu_bar owner=launcher")
    time.sleep(2.0)  # past the app's wait: it still draws none

    assert [owner.split(" version=")[0] for owner in mac.owners()] == ["owner=launcher"]
    first = mac.first_launcher()
    assert first.startswith("start Resources claim=set args=")  # asked by its variable alone:
    assert first.endswith("app/launcher.py --no-tray --native")  # the arguments are as they always were
    assert mac.launchers()[1:] == ["drew"]


def test_a_launcher_that_never_answers_gets_the_apps_item_within_the_wait(app) -> None:
    mac = app("5.6.0").open("silent")

    seconds = mac.wait_for("menu_bar owner=host reason=no_answer")

    assert seconds < 1 + 4  # the wait, plus the app's own start
    assert mac.owners() == ["owner=host reason=no_answer"]


def test_a_launcher_that_answers_late_draws_no_second_item(app) -> None:
    mac = app("5.6.0").open("late")

    mac.wait_for("menu_bar owner=host reason=no_answer")
    deadline = time.monotonic() + 10
    while "lost" not in mac.launchers() and time.monotonic() < deadline:
        time.sleep(0.05)

    assert mac.launchers()[1:] == ["lost"]  # the app won the claim: the launcher draws none
    assert mac.owners() == ["owner=host reason=no_answer"]
    [claim] = mac.data.glob("launcher-menu-*.claim")
    assert claim.read_text(encoding="ascii") == "host\n"
    assert profile_restore.kept_in_place(claim.name)  # never in a backup, never touched by a restore


def test_a_launcher_that_ends_gets_the_apps_item_at_once(app) -> None:
    """It ended (a crash, a failed start) without drawing the item: the app draws it, so Row-Bot can be opened."""
    mac = app("5.6.0").open("end", wait="20")

    seconds = mac.wait_for("menu_bar owner=host reason=launcher_ended")

    assert seconds < 10  # long before the 20 s wait
    assert mac.running.poll() is None  # the app stays, as before


def test_an_item_the_launcher_gives_back_is_drawn_by_the_app(app) -> None:
    mac = app("5.6.0").open("give_back")

    mac.wait_for("menu_bar owner=launcher")
    mac.wait_for("menu_bar owner=host reason=launcher_gave_back")

    assert [owner.split(" version=")[0] for owner in mac.owners()] == [
        "owner=launcher", "owner=host reason=launcher_gave_back"]


def test_quit_from_the_launchers_item_quits_the_app_and_starts_nothing_again(app) -> None:
    mac = app("5.6.0").open("quit")

    mac.wait_for("menu_bar owner=launcher")
    assert mac.running.wait(timeout=20) == 0

    assert any("launcher_quit host_follows" in line for line in mac.lines())
    assert [line for line in mac.launchers() if line.startswith("start ")] == mac.launchers()[:1]  # no relaunch
    assert not any("owner=host" in owner for owner in mac.owners())


def test_an_older_bundled_launcher_is_not_asked(app) -> None:
    """A 5.5 launcher wouldn't draw it: the app draws its own at once, and starts it as it always has."""
    mac = app("5.5.2").open("claim", wait="20")

    seconds = mac.wait_for("menu_bar owner=host reason=old_launcher")

    assert seconds < 10
    assert mac.first_launcher().startswith("start Resources claim= args=")
    assert mac.first_launcher().endswith(" --no-tray --native")
    assert "drew" not in mac.launchers() and "lost" not in mac.launchers()


def test_a_rollback_to_an_older_launcher_is_not_asked(app) -> None:
    """New app, old launcher: the update 5.6.1 failed twice and the previous version was 5.5.2."""
    mac = app("5.6.0", staged=("5.6.1", "5.5.2"))
    layout.write_state(mac.install, layout.InstallState(active="5.6.1", previous="5.5.2", pending_verification=True,
                                                        unverified_launches=2))
    mac.open("claim", wait="20")

    mac.wait_for("menu_bar owner=host reason=old_launcher")

    assert mac.first_launcher().startswith("start 5.5.2 claim= args=")
    assert layout.read_state(mac.install).active == "5.5.2"


def test_a_launcher_given_its_own_tray_or_server_is_not_asked(app) -> None:
    mac = app("5.6.0").open("claim", "--", "--server", "--port", "8301", wait="20")

    mac.wait_for("menu_bar owner=host reason=launcher_mode")

    assert mac.first_launcher().startswith("start Resources claim= args=")


# A launcher.py for a real Python: says what macOS calls its process, then claims the item and runs until stopped.
AS_ROW_BOT = '''import os, subprocess, sys, time
claim = os.environ.get("ROW_BOT_HOST_MENU_CLAIM")
name = subprocess.run(["ps", "-o", "comm=", "-p", str(os.getpid())], capture_output=True, text=True).stdout.strip()
with open(os.environ["ROW_BOT_TEST_RECORD"], "a") as record:
    record.write(f"python as={os.path.basename(name)} claim={'set' if claim else ''}\\n")
if claim:
    os.close(os.open(claim, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
while True:
    time.sleep(0.1)
'''


def test_a_launcher_that_draws_the_item_runs_as_row_bot_so_macos_names_it_so(app) -> None:
    """Run directly, the bundled interpreter is "python3" to macOS, and System Settings > Menu Bar listed the item
    under that name. A launcher that draws it runs inside the app's own program (--run-python), as the window does."""
    home = Path(sys.base_prefix)
    if not any((home / "lib").glob("libpython3.*.dylib")) or not (home / "bin" / "python3").exists():
        pytest.skip("needs a Python with its shared library")
    mac = app("5.6.0")
    resources = mac.program.parent.parent / "Resources"
    shutil.rmtree(resources / "python")
    (resources / "python").symlink_to(home, target_is_directory=True)
    (resources / "app" / "launcher.py").write_text(AS_ROW_BOT, encoding="utf-8")

    mac.open("claim", wait="20").wait_for("menu_bar owner=launcher")

    assert mac.first_launcher() == "python as=row-bot claim=set"
    assert [line for line in mac.lines() if "python_launched" in line and " as=row-bot " in line]


@pytest.mark.parametrize("command", [["mcp", "--editor", "cursor"], ["access", "list"], ["plugins", "--help"],
                                     ["--help"], ["run", "hello"]], ids=lambda words: words[0])
def test_a_terminal_command_never_inherits_a_claim_and_the_app_draws_no_item(app, command) -> None:
    """`row-bot mcp` (E4), `access`, `plugins`, `run` and `--help` run the launcher as a terminal command (for
    `mcp`, stdout is the editor's MCP protocol). A claim in the app's own environment never reaches it, the app
    starts no menu bar of its own and writes nothing to stdout around it."""
    mac = app("5.6.0")
    result = subprocess.run([str(mac.program), *command],
                            env={**mac.env, "ROW_BOT_TEST_MODE": "end", "ROW_BOT_HOST_MENU_CLAIM": "/tmp/not-for-it"},
                            capture_output=True, timeout=30, check=False)

    assert result.stdout == b""
    started = mac.first_launcher()
    assert "claim= " in started and started.endswith(" ".join(command))
    assert not [line for line in mac.lines() if "menu_bar" in line]


def _launcher_state(app: _App, pid: int) -> None:
    (app.data / "launcher_state.json").write_text(json.dumps({"app": "row-bot", "pid": pid, "port": 1}), encoding="utf-8")


def _children(pid: int) -> list[int]:
    found = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, check=False).stdout
    return [int(line) for line in found.split()]


@pytest.mark.slow
def test_a_second_app_that_showed_the_open_one_ends(app) -> None:
    """U18: it stayed for good, with a second menu-bar item; opened from a terminal it never returned."""
    first = app("5.6.0").open("claim")
    first.wait_for("menu_bar owner=launcher")
    _launcher_state(first, _children(first.running.pid)[0])

    second = subprocess.Popen([str(first.program)], env={**first.env, "ROW_BOT_TEST_MODE": "hand_over"})
    try:
        assert second.wait(timeout=30) == 0
    finally:
        second.kill()
    assert first.running.poll() is None
    assert any("handed_over" in line for line in first.lines())


@pytest.mark.slow
def test_an_app_that_showed_a_launcher_left_without_its_app_stays_as_its_menu_bar_item(app) -> None:
    left = subprocess.Popen(["/bin/sleep", "60"])  # started by no Row-Bot app
    try:
        made = app("5.6.0")
        made.data.mkdir()
        _launcher_state(made, left.pid)
        made.open("hand_over")
        made.wait_for("launcher_exited")
        made.wait_for("menu_bar owner=host")
        assert made.running.poll() is None
    finally:
        left.kill()
        left.wait()
