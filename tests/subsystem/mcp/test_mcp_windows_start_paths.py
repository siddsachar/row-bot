"""App connections from a deep data folder: short folders, and plain words when Windows can't start one.

Windows refuses a program whose path is over 259 characters and a working folder over 258. A server
that names no folder starts in one of its own (5.5: named after the server, up to 62 characters
past the data folder; now 12 digits), and a locked package lives in a 12-digit folder (5.5: 32).
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys
import textwrap

import pytest

from row_bot import windows_start_paths
from row_bot.mcp_client import packages
from row_bot.mcp_client import runtime
from row_bot.mcp_client.safety import sanitize_name_component

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

SERVER = "Notes, calendars and reminders for the whole family"


def _deep(base: Path, length: int) -> Path:
    path = base / ("d" * (length - len(str(base)) - 1))
    assert len(str(path)) == length
    return path


def _echo_server(folder: Path) -> Path:
    script = folder / "echo_server.py"
    script.write_text(textwrap.dedent("""
        from mcp.server.fastmcp import FastMCP

        mcp = FastMCP("Row-Bot deep folder test")


        @mcp.tool()
        def echo(message: str) -> str:
            return "echo:" + message


        if __name__ == "__main__":
            mcp.run("stdio")
    """).lstrip(), encoding="utf-8")
    return script


@pytest.mark.skipif(os.name != "nt", reason="Windows' limit on the working folder of a program it starts")
def test_a_server_starts_from_a_deep_data_folder(tmp_path, monkeypatch):
    """A data folder of 197 characters: 5.5's folder for this server was 259 and Windows refused to start it."""
    if not runtime.sdk_available():
        pytest.skip("the mcp SDK is not installed")
    earlier_name = f"{sanitize_name_component(SERVER)[:40]}-{'0' * 8}"
    data_length = windows_start_paths.FOLDER_LIMIT + 1 - len(f"\\mcp_servers\\{earlier_name}")
    if len(str(tmp_path)) > data_length - 8:
        pytest.skip("the test folder is already deeper than the data folder this test needs")
    data = _deep(tmp_path, data_length)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    script = _echo_server(tmp_path)

    result = runtime.probe_server(SERVER, {"transport": "stdio", "command": sys.executable, "args": [str(script)],
                                           "connect_timeout": 30})

    assert result["ok"], result
    assert [tool["name"] for tool in result["tools"]] == ["echo"]
    (folder,) = (data / "mcp_servers").iterdir()
    assert folder.name.isdigit() and len(folder.name) == 12
    assert len(str(folder)) <= windows_start_paths.FOLDER_LIMIT < len(str(data / "mcp_servers" / earlier_name))


def test_a_server_keeps_the_folder_an_earlier_row_bot_gave_it(tmp_path, monkeypatch):
    """What a server wrote in its folder stays where it is: nothing is moved or rebuilt."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    digest = hashlib.sha256(SERVER.encode()).hexdigest()[:8]
    earlier = tmp_path / "mcp_servers" / f"{sanitize_name_component(SERVER)[:40]}-{digest}"
    earlier.mkdir(parents=True)
    monkeypatch.setattr(windows_start_paths, "leaves_room", lambda _folder: False)

    assert runtime._own_folder(SERVER) == str(earlier)
    fresh = Path(runtime._own_folder("another app"))
    assert fresh.parent == tmp_path / "mcp_servers" and fresh.name.isdigit() and len(fresh.name) == 12
    assert runtime._own_folder("another app") == str(fresh)


@pytest.mark.parametrize("deep", [False, True])
def test_a_new_server_starts_in_the_folder_5_5_looks_in_unless_the_data_folder_is_deep(tmp_path, monkeypatch, deep):
    """Back in 5.5 the server finds what it wrote here, and what it writes there is found here again."""
    monkeypatch.setattr(windows_start_paths, "_WINDOWS", deep)  # Only Windows has a limit.
    data = tmp_path / ("d" * max(8, 200 - len(str(tmp_path)))) if deep else tmp_path
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    folder = Path(runtime._own_folder("Notes"))
    if deep:
        assert folder.name.isdigit() and len(folder.name) == 12
    else:
        assert folder.name == "notes-" + hashlib.sha256(b"Notes").hexdigest()[:8]
    monkeypatch.setattr(windows_start_paths, "_WINDOWS", False)
    assert runtime._own_folder("Notes") == str(folder)  # Once made, it stays the one that is used.


def test_a_folder_windows_would_refuse_is_said_in_plain_words_and_nothing_starts(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(windows_start_paths, "_WINDOWS", True)
    monkeypatch.setattr(runtime, "stdio_client", lambda *a, **k: pytest.fail("a server started"))
    if not runtime.sdk_available():
        pytest.skip("the mcp SDK is not installed")
    folder = _deep(tmp_path / "elsewhere", 300)  # Never made: the words come first.

    result = runtime.probe_server("notes", {"transport": "stdio", "command": sys.executable, "cwd": str(folder),
                                            "connect_timeout": 10})

    assert not result["ok"]
    assert result["error"].startswith(
        "Row-Bot can't start this MCP server: its folder path is 300 characters, longer than Windows allows (258).")
    assert str(tmp_path) not in result["error"]


def test_a_python_package_too_deep_to_start_is_refused_before_anything_is_installed(tmp_path, monkeypatch):
    data = _deep(tmp_path, 230)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    monkeypatch.setattr(windows_start_paths, "_WINDOWS", True)
    monkeypatch.setattr(packages, "_run", lambda *a, **k: pytest.fail("a tool ran"))
    lock = {"kind": "pypi", "name": "notes-server", "version": "1.0.0", "entry": "notes-server", "digest": "x",
            "integrity": "sha256:" + "0" * 64, "items": [{"name": "notes-server", "version": "1.0.0"}]}

    with pytest.raises(windows_start_paths.StartPathTooLong) as refused:
        packages.inspect("owner", {"transport": "stdio", "command": "uvx", "args": ["notes-server==1.0.0"]}, lock)

    assert "Move Row-Bot's data folder to a shorter path of" in str(refused.value)
    assert not (data / "mcp_packages").exists() or not any((data / "mcp_packages").iterdir())


@pytest.mark.parametrize("config", [
    {"transport": "stdio", "command": "uvx", "args": ["notes-server==1.0.0"]},
    {"transport": "stdio", "command": "python", "bundle": {"name": "notes"}},
])
def test_a_package_whose_python_would_not_start_is_refused_before_python_downloads(tmp_path, monkeypatch, config):
    """Its own program would fit at this depth; the Python uv downloads for it wouldn't load its libraries."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(_deep(tmp_path, 185)))
    monkeypatch.setattr(windows_start_paths, "_WINDOWS", True)
    monkeypatch.setattr(packages, "_uv", lambda: "uv")
    monkeypatch.setattr(packages, "_run", lambda *a, **k: pytest.fail("a tool ran"))
    prepare = packages._bundle_python if "bundle" in config else lambda check: packages._pypi_lock(config, check)

    with pytest.raises(windows_start_paths.StartPathTooLong) as refused:
        prepare(lambda: None)

    assert str(refused.value).startswith("Row-Bot can't start the Python this package needs: its longest file's path is")
    assert "Move Row-Bot's data folder to a shorter path of" in str(refused.value)


def test_a_package_prepared_by_an_earlier_row_bot_still_has_its_folder(tmp_path, monkeypatch):
    """5.5 named a package's folder with 32 hex digits; 5.6 with 12. Both launch; nothing else does."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    bundle = {"transport": "stdio", "bundle": {"name": "notes"}}
    for launch_id in ("a" * 32, "b" * 12):
        assert packages.bundle_root({**bundle, "managed_launch": {"id": launch_id}}) == str(
            tmp_path / "mcp_packages" / launch_id)
    assert packages.bundle_root({**bundle, "managed_launch": {"id": "c" * 16}}) == ""


def test_a_program_a_tool_started_that_windows_refused_is_said_in_plain_words(tmp_path, monkeypatch):
    """uv starts a Python of its own while it prepares a package; Windows' refusal comes back in uv's words."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    failing = [sys.executable, "-c", "import sys; sys.stderr.write('error: Failed to query Python interpreter: "
               "The filename or extension is too long. (os error 206)'); sys.exit(2)"]

    with pytest.raises(windows_start_paths.StartPathTooLong) as refused:
        packages._run(failing, env=dict(os.environ))

    assert "started a program whose path is longer than Windows allows." in str(refused.value)
    assert "Move Row-Bot's data folder to a shorter path, such as C:\\RowBot" in str(refused.value)
