"""Which variables a local MCP server's program really gets, however Row-Bot found the program.

Each test starts a small stand-in server and compares the names it reports; values are never written or shown."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from row_bot import sandbox_places, secret_store
from row_bot.mcp_client import auth, requirements, runtime
from tests.fixtures.mcp import server_that_reports, start_and_read
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = [pytest.mark.subsystem, pytest.mark.platform, pytest.mark.mcp_transport]

# In Row-Bot's own environment, all made up: a provider's key, Row-Bot's own secret, and a token of the person's.
KEYS = {"OPENAI_API_KEY", "ROW_BOT_LAUNCH_SECRET"}
OTHERS_TOKEN = "MADE_UP_CLOUD_TOKEN"
ASKED = "MADE_UP_ASKED_FOR"
NAME = "Stand-in"


@pytest.fixture(autouse=True)
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    for name in (*KEYS, OTHERS_TOKEN, ASKED):
        monkeypatch.setenv(name, "made-up-value")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.test:8080")
    secret_store._set_backend_for_tests(MemoryKeyring())
    yield
    secret_store._set_backend_for_tests(None)


@pytest.fixture
def report(tmp_path) -> Path:
    return tmp_path / "report.json"


def _program(folder: Path, name: str, script: Path) -> None:
    """A program called *name* in *folder* that runs *script*, as npm's and uv's own are found."""
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        (folder / f"{name}.cmd").write_text(f'@"{sys.executable}" -I "{script}" %*\r\n', encoding="utf-8")
        return
    path = folder / name
    path.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{script}" "$@"\n', encoding="utf-8")
    path.chmod(0o755)


def _server(command: str, args: list[str] | None = None, **fields) -> runtime.McpServerRuntime:
    """A server with its own variable, a key saved for it, one name it inherits, and one it never may."""
    cfg = {"transport": "stdio", "command": command, "args": args or [], "env": {"SERVER_OWN": "own"},
           "inherit_env": [ASKED, "ROW_BOT_LAUNCH_SECRET"], "connect_timeout": 30, **fields}
    ref = uuid4().hex
    auth.write_credentials(ref, {"binding": auth.binding(NAME, cfg), "values": {"token": "made-up-saved-key"}})
    cfg["auth"] = {"mode": "api_key", "credential_ref": ref, "binding": auth.binding(NAME, cfg),
                   "bindings": [{"kind": "env", "name": "SERVER_SAVED_KEY", "key": "token"}]}
    return runtime.McpServerRuntime(NAME, cfg)


@pytest.mark.parametrize("found", ["by its name on PATH", "by its full path"])
def test_a_server_found_on_this_computer_gets_its_own_variables_and_nobody_elses(tmp_path, monkeypatch, report, found):
    script = tmp_path / "server.py"
    script.write_text(server_that_reports(report), encoding="utf-8")
    if found == "by its full path":
        server = _server(sys.executable, ["-I", str(script)])
    else:
        _program(tmp_path / "bin", "stand-in-server", script)
        monkeypatch.setenv("PATH", str(tmp_path / "bin") + os.pathsep + os.environ["PATH"])
        server = _server("stand-in-server")

    names, _places = start_and_read(server, report)

    assert {"SERVER_OWN", "SERVER_SAVED_KEY", ASKED, "HTTPS_PROXY", "PATH"} <= names
    assert not {*KEYS, OTHERS_TOKEN} & names
    assert not [name for name in names if name.startswith("ROW_BOT_")]
    assert os.environ[OTHERS_TOKEN]  # Row-Bot's own environment stays as it was.


def test_a_server_on_the_node_row_bot_downloaded_gets_its_own_variables(tmp_path, monkeypatch, report):
    script = tmp_path / "server.py"
    script.write_text(server_that_reports(report), encoding="utf-8")
    folder = requirements.runtimes_dir() / "node" / "bin"
    _program(folder, "npx", script)
    requirements._write_manifest("node", {"version": "made-up", "bin_dir": str(folder), "root": str(folder)})
    (tmp_path / "nothing").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))

    names, _places = start_and_read(_server("npx"), report)

    assert {"SERVER_OWN", "SERVER_SAVED_KEY", ASKED, "HTTPS_PROXY", "PATH"} <= names
    assert not KEYS & names


def test_a_server_in_a_sandbox_keeps_the_sandboxs_places(tmp_path, monkeypatch, report):
    places = sandbox_places.variables(tmp_path / "sandbox")
    monkeypatch.setenv("ROW_BOT_SANDBOX", "1")
    for name, value in places.items():
        monkeypatch.setenv(name, value)

    server = _server(sys.executable, ["-I", "-c", server_that_reports(report, *places)])
    names, kept = start_and_read(server, report)

    assert kept == places
    assert {"SERVER_OWN", "SERVER_SAVED_KEY"} <= names and not {*KEYS, OTHERS_TOKEN} & names


def test_a_server_that_names_a_missing_variable_is_quoted_without_the_values_it_got(monkeypatch):
    monkeypatch.setenv(ASKED, "made-up-inherited-value")
    says = f"import os, sys; sys.exit('NOTES_TOKEN is not set (got ' + os.environ[{ASKED!r}] + ')')"
    try:
        result = runtime.probe_server(NAME, dict(_server(sys.executable, ["-I", "-c", says]).cfg))
        assert result["ok"] is False
        assert runtime.stderr_tails()[NAME] == ["NOTES_TOKEN is not set (got …)"]
        assert "made-up" not in json.dumps(result)
    finally:
        runtime.shutdown()
