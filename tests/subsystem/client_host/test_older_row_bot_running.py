"""A new Row-Bot started while an earlier version of the same install is still open (U39): the person is asked, and
with their yes the earlier one quits and the new one starts. Anything else that runs is left alone, as before."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from row_bot import install_layout, launcher, older_running
from row_bot.access.launcher_control import LauncherControlStatus
from row_bot.install_layout import InstallKind, InstallLayout
from row_bot.older_running import OlderRunning

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _running(monkeypatch, command: list[object], program: object | None = None) -> None:
    monkeypatch.setattr(older_running, "_command_line", lambda _pid: [str(part) for part in command])
    monkeypatch.setattr(older_running, "_program_file", lambda _pid: str(program or ""))


def _installed(root: Path, version: str = "5.6.0") -> InstallLayout:
    return InstallLayout(InstallKind.WINDOWS, root, version, root / "versions" / version)


def _mac_app(tmp_path: Path) -> InstallLayout:
    resources = tmp_path / "Applications" / "Row-Bot.app" / "Contents" / "Resources"
    (resources / "python" / "bin").mkdir(parents=True)
    (resources / "python" / "bin" / "python3").write_bytes(b"5.6.0")
    return InstallLayout(InstallKind.MACOS, tmp_path / "support", "5.6.0", resources, seed=True)


@pytest.mark.parametrize("running, found", [
    ("5.5.2", OlderRunning("5.5.2")),
    ("5.6.0-rc.1", OlderRunning("5.6.0-rc.1")),
    ("5.6.0", None),
    ("5.7.0", None),  # the earlier version was opened: the newer one that runs is shown
])
def test_only_an_earlier_version_of_this_install_counts(tmp_path, monkeypatch, running, found):
    folder = tmp_path / "versions" / running
    _running(monkeypatch, [folder / "python" / "python.exe", folder / "app" / "launcher.py"], folder / "python" / "python.exe")

    assert older_running.find(7, _installed(tmp_path)) == found


@pytest.mark.parametrize("layout", [
    InstallLayout(InstallKind.DEV), InstallLayout(InstallKind.CONTAINER), InstallLayout(InstallKind.UNKNOWN)])
def test_a_source_checkout_or_a_container_asks_about_nothing(tmp_path, monkeypatch, layout):
    _running(monkeypatch, [tmp_path / "versions" / "5.5.2" / "python" / "python.exe"])

    assert older_running.find(7, layout) is None


def test_another_install_on_the_same_data_folder_is_left_alone(tmp_path, monkeypatch):
    _running(monkeypatch, [tmp_path / "portable" / "versions" / "5.5.2" / "python" / "python.exe"])

    assert older_running.find(7, _installed(tmp_path / "mine")) is None


def test_a_mac_app_whose_files_were_replaced_under_it_counts(tmp_path, monkeypatch):
    layout = _mac_app(tmp_path)
    python = layout.version_root / "python" / "bin" / "python3"
    launcher_file = layout.version_root / "app" / "launcher.py"

    _running(monkeypatch, [python, launcher_file], python)
    assert older_running.find(7, layout) is None, "it runs the file that is there"

    trashed = tmp_path / "Trash" / "python3"
    trashed.parent.mkdir()
    trashed.write_bytes(b"5.5.2")
    _running(monkeypatch, [python, launcher_file], trashed)
    assert older_running.find(7, layout) == OlderRunning()

    _running(monkeypatch, [python, launcher_file])  # its file was deleted
    assert older_running.find(7, layout) == OlderRunning()

    _running(monkeypatch, [tmp_path / "Volumes" / "Row-Bot.app" / "Contents" / "MacOS" / "row-bot"])
    assert older_running.find(7, layout) is None, "another copy of the app"


def test_a_downloaded_version_still_open_under_a_newer_mac_app_counts(tmp_path, monkeypatch):
    layout = _mac_app(tmp_path)
    folder = tmp_path / "support" / "versions" / "5.5.2"
    # As Row-Bot.app runs it: the app's own program, then the version's folder.
    _running(monkeypatch, [layout.version_root.parent / "MacOS" / "row-bot", "--run-python", folder / "python",
                           folder / "app" / "launcher.py"])

    assert older_running.find(7, layout) == OlderRunning("5.5.2")


@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="Windows keeps a running program's file in place")
def test_a_real_process_whose_file_was_swapped_is_seen(tmp_path):
    """The program a process runs is asked of the system: its command line still names the old path."""
    layout = _mac_app(tmp_path)
    program = layout.version_root / "python" / "bin" / "sleep"
    if sys.platform == "darwin":
        # Not a copy of this Python: a framework one starts another program, under that one's name. Nor of the
        # system's own programs, which may refuse to run from elsewhere.
        if shutil.which("xcrun") is None:
            pytest.skip("needs the Xcode command line tools")
        source = tmp_path / "sleep.c"
        source.write_text("#include <unistd.h>\nint main(void) { sleep(60); return 0; }\n", encoding="utf-8")
        subprocess.run(["xcrun", "clang", str(source), "-o", str(program)], check=True)
    else:
        shutil.copy2(os.path.realpath(shutil.which("sleep") or "/bin/sleep"), program)
    process = subprocess.Popen([str(program), "60"])
    try:
        assert older_running.find(process.pid, layout) is None
        assert Path(older_running._program_file(process.pid)).samefile(program)
        program.rename(tmp_path / "moved")
        program.write_bytes(b"the new version's")
        if sys.platform == "darwin":
            assert older_running.find(process.pid, layout) == OlderRunning()
        assert Path(older_running._program_file(process.pid)).samefile(tmp_path / "moved")
    finally:
        process.kill()
        process.wait()


# -- The second start ---------------------------------------------------------------------------------------------


@pytest.fixture
def running(tmp_path, monkeypatch):
    """5.5.2 holds the data folder and 5.6.0 is started; returns what happened, in order."""
    root, data = tmp_path / "install", tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    (data / "launcher_state.json").write_text(json.dumps({
        "pid": os.getpid(), "phase": "running", "port": 8080, "control_port": 1, "open_token": "o", "quit_token": "q"}),
        encoding="utf-8")
    monkeypatch.setattr(install_layout, "detect", lambda: _installed(root))
    _running(monkeypatch, [root / "versions" / "5.5.2" / "python" / "python.exe"])
    done: list[str] = []
    held = [True]

    def quit_it(_port: int, token: str) -> LauncherControlStatus:
        done.append(f"quit {token}")
        held[0] = False
        return LauncherControlStatus.ACCEPTED

    monkeypatch.setattr(launcher, "_claim_instance", lambda: not held[0])
    monkeypatch.setattr(launcher, "request_quit", quit_it)
    monkeypatch.setattr(launcher, "request_open_window",
                        lambda _port, _token: done.append("shown") or LauncherControlStatus.ACCEPTED)
    monkeypatch.setattr(older_running, "tell", lambda text: done.append(text))
    return done


def _start(*words: str) -> int | None:
    return launcher._hand_off_to_running_instance(launcher._build_arg_parser().parse_args(list(words)))


def test_with_a_yes_the_earlier_version_quits_and_this_start_goes_on(running, monkeypatch):
    asked = []
    monkeypatch.setattr(older_running, "ask", lambda older, version: asked.append((older.version, version)) or True)

    assert _start() is None
    assert asked == [("5.5.2", "5.6.0")] and running == ["quit q"]


@pytest.mark.parametrize("answer", [False, None])
def test_without_a_yes_the_earlier_version_is_shown_and_nothing_is_stopped(running, monkeypatch, answer):
    monkeypatch.setattr(older_running, "ask", lambda _older, _version: answer)

    assert _start() == 0
    assert running == ["shown"]


def test_an_earlier_version_that_will_not_quit_is_named_and_left(running, monkeypatch):
    monkeypatch.setattr(older_running, "ask", lambda _older, _version: True)
    monkeypatch.setattr(launcher, "request_quit", lambda _port, _token: LauncherControlStatus.ERROR)

    assert _start() == 0
    assert len(running) == 1 and running[0].startswith("Row-Bot 5.5.2 is still open. Quit it")


def test_opening_it_again_while_it_asks_shows_no_second_question(running, monkeypatch):
    questions = []

    def ask(_older: OlderRunning, _version: str) -> bool:
        questions.append(1)
        assert len(questions) == 1, "a second question"
        assert _start() == 0 and running == []  # opened again meanwhile
        return False

    monkeypatch.setattr(older_running, "ask", ask)

    assert _start() == 0
    assert questions == [1] and running == ["shown"]


def test_a_server_start_never_asks(running, monkeypatch):
    monkeypatch.setattr(older_running, "ask", lambda _older, _version: pytest.fail("asked"))
    monkeypatch.setattr(launcher, "_INSTANCE_WAIT_SECONDS", 0.0)

    assert _start("--no-open") == 1
    assert running == []


def test_the_question_names_both_versions_and_says_what_stops():
    asked = older_running.question(OlderRunning("5.5.2"), "5.6.0")
    assert asked.startswith("Row-Bot 5.5.2 is still open. Restart to use 5.6.0?")
    assert "stops a reply, workflow or other work" in asked and "chats, memories and settings stay" in asked
    assert older_running.question(OlderRunning(), "5.6.0").startswith("An earlier Row-Bot is still open.")
