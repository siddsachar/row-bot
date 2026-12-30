"""Python for the person's projects (L3-5): a command that needs Python on a computer without one asks once to
install it, then runs; a computer with its own Python is never asked, and its Python comes first."""

from __future__ import annotations

import json
import os
import platform
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.platform

EXE = "python.exe" if os.name == "nt" else "python3"


@pytest.fixture
def shell(tmp_path, reload_for_data_dir, monkeypatch):
    approval_gate, shell_tool = reload_for_data_dir(
        tmp_path / "data", "row_bot.tools.approval_gate", "row_bot.tools.shell_tool")
    monkeypatch.delenv("ROW_BOT_DOWNLOADS_DIR", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    return shell_tool


def _program(folder: Path, name: str = EXE) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / name
    program.write_text("#!/bin/sh\n", encoding="utf-8")
    program.chmod(0o755)
    return program


def _fake_uv(monkeypatch, calls: list[list[str]]):
    """uv as it behaves: installs a CPython with its EXTERNALLY-MANAGED marker into UV_PYTHON_INSTALL_DIR, links
    "cpython-3.13-test" to it (a junction on Windows) and finds it through that link."""
    from row_bot import python_runtime

    def run(args, env):
        calls.append(list(args))
        root = Path(env["UV_PYTHON_INSTALL_DIR"])
        home, minor = root / "cpython-3.13.9-test", root / "cpython-3.13-test"
        program = Path(EXE) if os.name == "nt" else Path("bin") / EXE
        if args[1:3] == ["python", "install"]:
            _program((home / program).parent, EXE)
            marker = home / "Lib" if os.name == "nt" else home / "lib" / "python3.13"
            marker.mkdir(parents=True, exist_ok=True)
            (marker / "EXTERNALLY-MANAGED").write_text("[externally-managed]\n", encoding="utf-8")
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(home), str(minor))
            else:
                minor.symlink_to(home, target_is_directory=True)
            return ""
        if args[1:3] == ["python", "find"]:
            return str(minor / program)
        return "Python 3.13.9"

    monkeypatch.setattr(python_runtime, "_uv", lambda: "uv")
    monkeypatch.setattr(python_runtime, "_run", run)


class _Session:
    def __init__(self, cwd: str, ran: list[str]) -> None:
        self.cwd, self.ran = cwd, ran

    def run_command(self, command: str, **_kwargs) -> dict:
        self.ran.append(command)
        return {"output": "Python 3.13.9", "exit_code": 0, "duration": 0.0, "cwd": self.cwd}


def _cards(shell, monkeypatch, answer: str) -> list[dict]:
    """Every approval asked, answered *answer* ("allow" or "deny") as the person would."""
    cards: list[dict] = []

    def approval_check(request, *, risks=(), blocked_message="", cancelled_message=""):
        cards.append(request)
        return ("", "Approval: allowed by you") if answer == "allow" else (cancelled_message, "")

    monkeypatch.setattr(shell.approval_gate, "approval_check", approval_check)
    return cards


def test_a_command_needing_python_asks_once_then_runs_with_the_one_installed(shell, monkeypatch, tmp_path):
    from row_bot import python_runtime

    cards, calls, ran = _cards(shell, monkeypatch, "allow"), [], []
    _fake_uv(monkeypatch, calls)
    monkeypatch.setattr(shell._session_manager, "get_session", lambda *_: _Session(str(tmp_path), ran))

    theirs = tmp_path / "their-python" / "Lib"
    theirs.mkdir(parents=True)
    (theirs / "EXTERNALLY-MANAGED").write_text("[externally-managed]\n", encoding="utf-8")

    first = shell.ShellTool().execute("pip show requests")
    second = shell.ShellTool().execute("pip list")

    assert [card["label"] for card in cards] == ["Install Python"], "asked once, then silent"
    assert cards[0]["question"] == "Install Python for your projects?"
    size = {"win32": "22", "darwin": "25"}.get(sys.platform, "35")
    assert cards[0]["description"].startswith("This command needs Python, and this computer has none. Row-Bot "
                                              f"downloads Python 3.13 (about {size} MB) and uv, the tool that installs "
                                              "it (about 17 MB), from GitHub, checks it,")
    assert cards[0]["args"]["kept in"] and cards[0]["args"]["from"] == "github.com, by uv", "the rest under Details"
    assert ran == ["pip show requests", "pip list"] and "Python 3.13.9" in first and "Python 3.13.9" in second
    install = next(call for call in calls if call[1:3] == ["python", "install"])
    assert "--no-bin" in install and "--no-registry" in install, "nothing outside Row-Bot's folder"
    find = next(call for call in calls if call[1:3] == ["python", "find"])
    assert "--managed-python" in find and "--system" in find, "never the computer's or a project's Python"
    found = python_runtime.installed()
    assert found is not None and found["version"] == "3.13.9"
    assert not list(python_runtime.install_root().rglob("EXTERNALLY-MANAGED")), "pip install works in it"
    assert (theirs / "EXTERNALLY-MANAGED").is_file(), "a Python of the computer's own keeps its marker"
    assert [child.name for child in python_runtime.install_root().iterdir() if child.is_dir()] == [
        "cpython-3.13.9-test"], "uv's link is gone: it would count Python twice and dangle after a move"


@pytest.mark.parametrize("uv", [None, "uv"])
def test_the_card_names_uv_only_where_it_has_to_be_fetched_too(shell, monkeypatch, uv):
    from row_bot import python_runtime

    monkeypatch.setattr("row_bot.mcp_client.requirements.managed_command_path", lambda _runtime, _command: uv)
    said = python_runtime.consent_request("run_command")["description"]

    first = "" if uv else " and uv, the tool that installs it (about 17 MB),"
    assert f"downloads Python 3.13 ({python_runtime.size_words()}){first} from GitHub, checks it," in said


def test_looking_whether_python_is_there_never_offers_to_install_it(shell, monkeypatch, tmp_path):
    """U107: "python --version" among a video's first checks asked for a 22 MB download the video never needed."""
    cards, calls, ran = _cards(shell, monkeypatch, "allow"), [], []
    _fake_uv(monkeypatch, calls)
    monkeypatch.setattr(shell._session_manager, "get_session", lambda *_: _Session(str(tmp_path), ran))

    output = shell.ShellTool().execute("python --version")

    assert cards == [] and calls == [] and ran == ["python --version"]
    assert "Python isn't on this computer yet. If the work needs it, run the command that uses it" in output
    for look in ("python -V; pip --version", "py --version 2>&1", "where.exe ffmpeg; python --version; echo done"):
        assert not shell._runs(shell._PYTHON_COMMAND, look), look


def test_ffprobe_is_never_a_reason_to_download_and_the_answer_says_what_reads_a_video(shell, monkeypatch, tmp_path):
    """U107: Row-Bot's ffmpeg has no ffprobe, so its download never helped, and the model went on to look for Python."""
    from row_bot import ffmpeg_runtime

    cards, ran = _cards(shell, monkeypatch, "allow"), []
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: None)
    monkeypatch.setattr(shell.ShellTool, "_gate", lambda *_a, **_k: ("", ""))
    monkeypatch.setattr(shell._session_manager, "get_session", lambda *_: _Session(str(tmp_path), ran))

    output = shell.ShellTool().execute("ffprobe walk.mp4")

    assert not [card for card in cards if card["label"] == "Download ffmpeg"]
    assert ran == ["ffprobe walk.mp4"] and "There is no ffprobe here, and none is needed: video, edit_video" in output


@pytest.mark.parametrize("command", ["python --version; python tidy.py", "python --version -c 'print(1)'"])
def test_a_command_that_also_runs_python_still_offers_it(shell, command):
    assert shell._runs(shell._PYTHON_COMMAND, command)


def test_declining_installs_nothing_and_the_command_does_not_run(shell, monkeypatch, tmp_path):
    from row_bot import python_runtime

    _cards(shell, monkeypatch, "deny")
    calls, ran = [], []
    _fake_uv(monkeypatch, calls)
    monkeypatch.setattr(shell._session_manager, "get_session", lambda *_: _Session(str(tmp_path), ran))

    output = shell.ShellTool().execute("pip list")

    assert ran == [] and calls == [] and python_runtime.installed() is None
    assert output.endswith("$ pip list\nThe person said no: Row-Bot didn't install Python, and the command "
                           "didn't run. Don't install Python another way unless they ask.")


def test_on_block_nothing_is_installed_or_run(shell, monkeypatch, tmp_path):
    from row_bot import python_runtime

    monkeypatch.setattr(shell.approval_gate, "current_approval_mode", lambda: "block")
    calls, ran = [], []
    _fake_uv(monkeypatch, calls)
    monkeypatch.setattr(shell._session_manager, "get_session", lambda *_: _Session(str(tmp_path), ran))

    output = shell.ShellTool().execute("pip show requests")

    assert output.endswith("$ pip show requests\nBLOCKED: This command needs Python, which this computer doesn't "
                           "have, and installing it needs approval, but this chat is on Block. Ask the person to "
                           "install Python themselves or change the approval level.")
    assert ran == [] and calls == [] and python_runtime.installed() is None


def test_a_computer_with_its_own_python_is_never_asked(shell, monkeypatch, tmp_path):
    cards, ran = _cards(shell, monkeypatch, "allow"), []
    _program(tmp_path / "their-python")
    monkeypatch.setenv("PATH", str(tmp_path / "their-python"))
    monkeypatch.setattr(shell._session_manager, "get_session", lambda *_: _Session(str(tmp_path), ran))

    shell.ShellTool().execute("pip show requests")

    assert cards == [] and ran == ["pip show requests"]


def test_the_windows_store_stand_in_is_not_python(shell):
    from row_bot import python_runtime

    store = Path(os.environ["PATH"]).parent / "AppData" / "Local" / "Microsoft" / "WindowsApps"
    _program(store)

    assert python_runtime.on_path(str(store)) is None


def _apples_python3(monkeypatch, *, platform: str, tools: bool) -> list[str]:
    """/usr/bin/python3 is there, as on every Mac, behind the no-Python note (R14); whether it's real depends on
    Apple's command-line tools. Returns the programs run: never the stub itself."""
    import shutil
    import subprocess

    from row_bot.developer import runtime

    from row_bot.mcp_client.requirements import runtimes_dir

    note = _program(runtimes_dir() / "no-python").parent
    which = shutil.which
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(shutil, "which", lambda name, path=None: "/usr/bin/python3"
                        if path == "/usr/bin" and name == "python3" else which(name, path=path))
    monkeypatch.setattr(runtime, "_apple_tools_found", tools)
    ran: list[str] = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda args, *a, **k: ran.append(args[0]) or real(args, *a, **k))
    monkeypatch.setenv("PATH", os.pathsep.join([str(note), "/usr/bin"]))
    return ran


def test_a_mac_without_apples_tools_is_asked_to_install_python(shell, monkeypatch):
    """Apple's python3 only opens the tools' install dialog: the Mac has no Python, so the card is shown (R14)."""
    from row_bot import python_runtime

    ran = _apples_python3(monkeypatch, platform="darwin", tools=False)
    cards = _cards(shell, monkeypatch, "deny")

    assert python_runtime.on_path(os.environ["PATH"]) is None
    found, said = python_runtime.ensure("shell", os.environ["PATH"])

    assert [card["question"] for card in cards] == ["Install Python for your projects?"]
    assert found is None and said.startswith("The person said no")
    assert "/usr/bin/python3" not in ran, "the stub is never run to check it"


def test_a_mac_with_apples_tools_uses_its_python3_as_before(shell, monkeypatch):
    from row_bot import python_runtime

    _apples_python3(monkeypatch, platform="darwin", tools=True)
    cards = _cards(shell, monkeypatch, "allow")

    assert python_runtime.ensure("shell", os.environ["PATH"]) == (None, "")
    assert python_runtime.on_path(os.environ["PATH"]) == "/usr/bin/python3" and cards == []


def test_elsewhere_usr_bin_python3_is_the_computers_own(shell, monkeypatch):
    """On Windows and Linux (this runner's own platform; Linux when the runner is a Mac) nothing changes."""
    from row_bot import python_runtime

    _apples_python3(monkeypatch, platform="linux" if sys.platform == "darwin" else sys.platform, tools=False)
    cards = _cards(shell, monkeypatch, "allow")

    assert python_runtime.on_path(os.environ["PATH"]) == "/usr/bin/python3"
    assert python_runtime.ensure("shell", os.environ["PATH"]) == (None, "") and cards == []


def test_its_python_comes_after_the_computers_own_and_before_the_store_stand_in(shell, monkeypatch, tmp_path):
    from row_bot import python_runtime
    from row_bot.developer.runtime import command_environment

    _fake_uv(monkeypatch, [])
    python_runtime.install()
    folder = str(Path(python_runtime.installed()["executable"]).parent)
    store = str(_program(tmp_path / "Microsoft" / "WindowsApps").parent)
    theirs = str(_program(tmp_path / "their-python").parent)

    monkeypatch.setenv("PATH", os.pathsep.join([store, theirs]))
    assert command_environment()["PATH"].split(os.pathsep)[:3] == [store, theirs, folder]

    monkeypatch.setenv("PATH", store)
    assert command_environment()["PATH"].split(os.pathsep)[0] == folder


def test_moving_the_models_and_runtimes_takes_it_along_and_remove_deletes_it(shell, monkeypatch, tmp_path):
    from row_bot import python_runtime

    _fake_uv(monkeypatch, [])
    python_runtime.install()
    record = json.loads((python_runtime.install_root() / "install.json").read_text(encoding="utf-8"))
    assert not Path(record["executable"]).is_absolute()
    moved = tmp_path / "Models"
    python_runtime.install_root().parent.parent.rename(moved)
    monkeypatch.setenv("ROW_BOT_DOWNLOADS_DIR", str(moved))

    assert python_runtime.installed() is not None and python_runtime.install_root().is_relative_to(moved)
    python_runtime.remove()
    assert python_runtime.installed() is None and not python_runtime.install_root().exists()


def test_a_full_disk_says_so_and_nothing_runs(shell, monkeypatch, tmp_path):
    from row_bot import disk_space, python_runtime

    _cards(shell, monkeypatch, "allow")
    calls, ran = [], []
    _fake_uv(monkeypatch, calls)
    monkeypatch.setattr(disk_space, "free_bytes", lambda _path: 10_000_000)
    monkeypatch.setattr(shell._session_manager, "get_session", lambda *_: _Session(str(tmp_path), ran))

    output = shell.ShellTool().execute("pip show requests")

    assert "Python couldn't be installed: Needs" in output and "Don't delete files to make room." in output
    assert ran == [] and calls == [] and python_runtime.installed() is None


def test_a_failed_install_says_to_tell_the_person_never_to_try_again(shell, monkeypatch, tmp_path):
    """uv couldn't be installed: its own message, cut short, and no "try again" (the next command would ask again)."""
    from row_bot import python_runtime
    from row_bot.mcp_client import requirements

    _cards(shell, monkeypatch, "allow")
    ran: list[str] = []
    monkeypatch.setattr(requirements, "managed_command_path", lambda *_: None)
    monkeypatch.setattr(requirements, "install_managed_runtime", lambda _runtime: requirements.RuntimeInstallResult(
        False, "uv", "Failed to install uv: " + "the download stopped " * 40))
    monkeypatch.setattr(shell._session_manager, "get_session", lambda *_: _Session(str(tmp_path), ran))

    output = shell.ShellTool().execute("pip list")

    said = output.split("$ pip list\n", 1)[1]
    assert said.startswith("Python couldn't be installed: Failed to install uv: the download stopped")
    assert said.endswith(". Tell the person; don't install Python another way unless they ask.")
    assert len(said) < 420 and "again" not in said.lower()
    assert ran == [] and python_runtime.installed() is None


def test_removing_uvs_link_never_follows_it_into_the_install(shell, monkeypatch):
    """The link is removed as a link (a junction's own entry, a symlink's own file), never by deleting through it."""
    from row_bot import python_runtime

    _fake_uv(monkeypatch, [])
    uv = python_runtime._run
    written: dict[Path, str] = {}

    def run(args, env):
        said = uv(args, env)
        if args[1:3] == ["python", "install"]:  # the rest of an install, beside the program
            home = Path(env["UV_PYTHON_INSTALL_DIR"]) / "cpython-3.13.9-test"
            for name in ("Lib/os.py", "Lib/site-packages/pip/__init__.py", "DLLs/_ssl.pyd", "LICENSE.txt"):
                (home / name).parent.mkdir(parents=True, exist_ok=True)
                (home / name).write_text(name, encoding="utf-8")
            written.update({path: path.read_text(encoding="utf-8") for path in home.rglob("*")
                            if path.is_file() and path.name != "EXTERNALLY-MANAGED"})
        return said

    monkeypatch.setattr(python_runtime, "_run", run)
    python_runtime.install()

    root = python_runtime.install_root()
    assert not os.path.lexists(root / "cpython-3.13-test"), "the link itself is gone"
    assert len(written) == 5, written
    assert all(path.is_file() and path.read_text(encoding="utf-8") == text for path, text in written.items()), (
        "everything it pointed at is still there, unchanged")


def test_a_models_folder_too_deep_for_windows_is_said_before_python_downloads(tmp_path, monkeypatch):
    """uv puts Python in cpython-<version>-windows-<machine>-none: Windows must start it there, libraries and all."""
    from row_bot import python_runtime, windows_start_paths

    monkeypatch.setattr(windows_start_paths, "_WINDOWS", True)
    models = tmp_path / ("m" * (220 - len(str(tmp_path)) - 1))
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ROW_BOT_DOWNLOADS_DIR", str(models))
    monkeypatch.setattr(python_runtime, "_uv", lambda: pytest.fail("uv ran"))

    with pytest.raises(python_runtime.PythonRuntimeError) as refused:
        python_runtime.install()

    assert str(refused.value).startswith("Row-Bot can't start Python: its longest file's path is")
    fits = int(re.search(r"Choose a models folder with a shorter path of (\d+) characters", str(refused.value))[1])
    # Its longest library, 250 characters at most: past that Windows won't load it.
    library = "\\python\\cpython-3.13.99-windows-x86_64-none\\DLLs\\_multiprocessing.pyd"
    if platform.machine().lower() in {"amd64", "x86_64"}:
        assert fits + len(str(python_runtime.install_root().parent)) - len(str(models)) + len(library) == 250
    assert not python_runtime.install_root().exists()
