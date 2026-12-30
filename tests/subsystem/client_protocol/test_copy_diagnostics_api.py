"""Copy diagnostics (P2-10): Settings › System › Logs shows this text, and the person alone copies it.

What it says: which Row-Bot this is, its providers and switches, and the last warnings and errors of its logs.
What it never says: a key or token, the home folder or an email address."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot import diagnostics_copy
from row_bot.version import __version__
from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

KEY = "sk-live" + "Q7w9e2r4t6y8u0i1o3p5a7s9d1f3g5h7"
TOKEN_LINE = "api_key=" + "hunter2hunter2hunter2"
EMAIL = "pat.example@example.com"


@pytest.fixture
def logs(tmp_path, monkeypatch):
    data = tmp_path / "profile"
    log_dir = data / "logs"
    log_dir.mkdir(parents=True)
    home = tmp_path / "home" / "pat"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr("row_bot.logging_config.get_log_dir", lambda: log_dir)
    monkeypatch.setattr(
        "row_bot.providers.client_status.read_provider_snapshot",
        lambda **_: SimpleNamespace(providers=(
            SimpleNamespace(provider_id="openai", enabled=True, model_count=5),
            SimpleNamespace(provider_id="anthropic", enabled=False, model_count=5),  # switched off
            SimpleNamespace(provider_id="ollama", enabled=None, model_count=2),  # never switched: on
            SimpleNamespace(provider_id="groq", enabled=None, model_count=None))))  # no models
    # No chat model chosen: the module keeps the last one saved in this process, which an earlier test may have set.
    monkeypatch.setattr("row_bot.models.get_current_model", lambda: "")
    monkeypatch.setattr("row_bot.install_layout.detect",
                        lambda **_: SimpleNamespace(kind=diagnostics_copy_kind("WINDOWS")))
    return SimpleNamespace(data=data, log_dir=log_dir, home=home)


def _entry(level: str, message: str, **extra: str) -> str:
    return json.dumps({"ts": "2026-12-24 00:10:00.123", "level": level, "logger": "row_bot.test", "msg": message,
                       **extra})


def _read(client) -> dict:
    _, headers = bootstrap(client)
    response = client.get("/api/v1/system/diagnostics", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_key_an_email_and_the_home_folder_never_reach_the_copied_text(logs):
    structured = [_entry("INFO", "a chat said something private: book the dentist"),
                  _entry("WARNING", f"provider refused {KEY} for {EMAIL}"),
                  _entry("ERROR", f"couldn't open {logs.home / 'Documents' / 'plan.txt'}",
                         exc=f"Traceback\nOSError: {TOKEN_LINE}"),
                  _entry("WARNING", 'settings {"authorization": "Bearer abcdefghijklmnop"}')]
    (logs.log_dir / "row_bot.log").write_text("\n".join(structured) + "\n", encoding="utf-8")
    (logs.data / "launcher.log").write_text(
        "2026-12-24 00:09:00,001 INFO launcher.process_start elapsed_ms=1\n"
        f"2026-12-24 00:09:01,002 WARNING the window couldn't start from C:\\Users\\someone\\AppData {EMAIL}\n"
        f"2026-12-24 00:09:02,003 ERROR {TOKEN_LINE}\n"
        "Traceback (most recent call last):\n", encoding="utf-8")

    client, _, _ = client_app()
    with client:
        found = _read(client)
    text = found["text"]

    for secret in (KEY, "hunter2hunter2", EMAIL, "abcdefghijklmnop", str(logs.home), "someone"):
        assert secret not in text
    assert "[hidden]" in text and "[email]" in text
    assert "~/Documents/plan.txt" in text.replace("\\", "/")
    # Only warnings and errors: an ordinary line, and what a chat said in it, stay out.
    assert "book the dentist" not in text and "process_start" not in text and "Traceback" not in text
    assert found["log_lines"] == 5
    assert f"Version: {__version__}" in text
    assert "Runs: on this computer" in text
    assert "Model providers in use: ollama, openai" in text


def test_the_chat_models_provider_is_always_in_use(logs, monkeypatch):
    """Its catalog may not list models yet (a local runtime still starting): the chat line and the providers line
    never contradict each other."""
    monkeypatch.setattr("row_bot.models.get_current_model", lambda: "model:llamacpp:qwen3.8-8b")
    text = diagnostics_copy.build()["text"]

    assert "Chat model from: llamacpp" in text
    assert "Model providers in use: llamacpp, ollama, openai" in text


def _checkout(app: Path, head: str, *, ref: str = "", packed: bool = False) -> None:
    git = app / ".git"
    git.mkdir(parents=True)
    (git / "HEAD").write_text(f"ref: {ref}\n" if ref else f"{head}\n", encoding="utf-8")
    if ref and packed:
        (git / "packed-refs").write_text(f"# pack-refs\n{head} {ref}\n", encoding="utf-8")
    elif ref:
        (git / ref).parent.mkdir(parents=True)
        (git / ref).write_text(f"{head}\n", encoding="utf-8")


@pytest.mark.parametrize("ref,packed", [("", False), ("refs/heads/main", False), ("refs/heads/main", True)])
def test_a_source_run_says_dev_and_its_commit(logs, tmp_path, monkeypatch, ref, packed):
    app = tmp_path / "checkout"
    _checkout(app, "7d7d4d3" + "0" * 33, ref=ref, packed=packed)
    monkeypatch.setattr("row_bot.runtime_paths.app_root", lambda: app)
    monkeypatch.setattr("row_bot.install_layout.detect",
                        lambda **_: SimpleNamespace(kind=diagnostics_copy_kind("DEV")))

    assert f"Version: {__version__} (dev, 7d7d4d3)\n" in diagnostics_copy.build()["text"]


def test_an_installed_build_says_only_its_version(logs, tmp_path, monkeypatch):
    app = tmp_path / "checkout"
    _checkout(app, "7d7d4d3" + "0" * 33)
    monkeypatch.setattr("row_bot.runtime_paths.app_root", lambda: app)
    monkeypatch.setattr("row_bot.install_layout.detect",
                        lambda **_: SimpleNamespace(kind=diagnostics_copy_kind("WINDOWS")))

    assert f"Version: {__version__}\n" in diagnostics_copy.build()["text"]


def diagnostics_copy_kind(name: str):
    from row_bot.install_layout import InstallKind

    return InstallKind[name]


def test_at_most_fifty_warnings_from_each_log_and_the_newest_are_kept(logs):
    (logs.log_dir / "row_bot.log").write_text(
        "\n".join(_entry("WARNING", f"warning number {index}") for index in range(80)) + "\n", encoding="utf-8")
    found = diagnostics_copy.build()

    assert found["log_lines"] == diagnostics_copy.LOG_LINES == 50
    assert "warning number 79" in found["text"] and "warning number 30" in found["text"]
    assert "warning number 29" not in found["text"]
    assert "launcher.log: no warnings or errors" in found["text"]


@pytest.mark.parametrize("text,kept", [
    ("token: abcdefgh12345678", "token: [hidden]"),
    ("Authorization: Bearer eyJhbGciOi.eyJzdWIiOiIx.c2lnbmF0dXJl", "Authorization: [hidden]"),
    ("ghp_" + "a" * 36, "[hidden]"),
    ("write to someone@example.org now", "write to [email] now"),
    ("/home/someone/.row-bot/logs", "~/.row-bot/logs"),
])
def test_redact_hides_each_kind(text, kept):
    assert diagnostics_copy.redact(text) == kept
