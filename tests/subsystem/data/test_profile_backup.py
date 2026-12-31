"""Back up and restore the local profile (decision 21): no secrets, no silent overwrite."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from row_bot import profile_restore
from row_bot.application import profile_backup as backup
from row_bot.data_folder_lock import DataFolderLock

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

KEY = "sk-live-SYNTHETIC-DO-NOT-ARCHIVE-1234567890"
WEBHOOK = "webhook-SYNTHETIC-secret-abcdef"
MCP_KEY = "mcp-SYNTHETIC-header-key-xyz"


@pytest.fixture(autouse=True)
def keychain():
    """The sign-ins a backup lists are read from the keychain: this process's memory, never the computer's."""
    from row_bot import secret_store

    backend = secret_store.MemoryBackend()
    secret_store._set_backend_for_tests(backend)
    yield backend
    secret_store._set_backend_for_tests(None)


def _db(path: Path, statements: list[str]) -> None:
    with closing(sqlite3.connect(path)) as conn, conn:
        for statement in statements:
            conn.execute(statement)


def _rows(path: Path, query: str) -> list:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(query).fetchall()


def _profile(root: Path) -> Path:
    data = root / "profile"
    data.mkdir()
    (data / "api_keys.json").write_text(json.dumps({"openai": KEY}), encoding="utf-8")
    (data / "gmail").mkdir()
    (data / "gmail" / "token.json").write_text(json.dumps({"token": KEY}), encoding="utf-8")
    (data / "browser_profile").mkdir()
    (data / "browser_profile" / "Cookies").write_text(KEY, encoding="utf-8")
    (data / "whatsapp_session").mkdir()
    (data / "whatsapp_session" / "session").write_text(KEY, encoding="utf-8")
    (data / "runtime").mkdir()
    (data / "runtime" / "launch.json").write_text(KEY, encoding="utf-8")
    (data / "cache").mkdir()
    (data / "cache" / "big.bin").write_bytes(b"x" * 1024)
    (data / "logs").mkdir()
    (data / "logs" / "row_bot.log").write_text("log line", encoding="utf-8")
    (data / "model_catalog_cache.json").write_text("{}", encoding="utf-8")
    (data / "launcher-abc-splash.ready").write_text("", encoding="utf-8")
    (data / "tools_config.json.lock").write_text("", encoding="utf-8")
    # B179: leftovers of atomic writes and the checkpoint lock folder.
    (data / ".skills_activation.x7k2m9qa.json").write_text("{}", encoding="utf-8")
    (data / ".checkpoint-locks").mkdir()
    (data / ".checkpoint-locks" / "thread.lock").write_text("", encoding="utf-8")
    # B214: the running launcher's lock and state (its open-window token) stay on this machine.
    (data / "launcher.lock").write_text("0", encoding="utf-8")
    (data / "launcher_state.json").write_text(json.dumps({"open_token": "t" * 43}), encoding="utf-8")
    _db(data / "mobile.db", ["CREATE TABLE sessions(token TEXT)", f"INSERT INTO sessions VALUES ('{KEY}')"])
    _db(data / "threads.db", ["CREATE TABLE threads(id TEXT, title TEXT)",
                               "INSERT INTO threads VALUES ('t1', 'Kept conversation')"])
    _db(data / "tasks.db", ["CREATE TABLE tasks(id TEXT, name TEXT, trigger TEXT)",
                             "INSERT INTO tasks VALUES ('w1', 'Hook', '" + json.dumps({"type": "webhook", "secret": WEBHOOK}) + "')",
                             "INSERT INTO tasks VALUES ('w2', 'Daily', NULL)"])
    (data / "mcp_servers.json").write_text(json.dumps({"servers": {"search": {
        "transport": "streamable_http", "url": "https://example.invalid/mcp",
        "headers": {"x-api-key": MCP_KEY}, "env": {}}}}), encoding="utf-8")
    (data / "providers.json").write_text(json.dumps({"providers": {
        "openai": {"api_key_ref": "keyring:openai"}, "ollama": {"host": "http://127.0.0.1:11434"}}}), encoding="utf-8")
    (data / "designer").mkdir()
    (data / "designer" / "projects").mkdir()
    (data / "designer" / "projects" / "deck.json").write_text(json.dumps({"name": "Deck"}), encoding="utf-8")
    (data / "tools_config.json").write_text(json.dumps({"enabled": ["web_search"]}), encoding="utf-8")
    return data


def _archive_text(archive: Path) -> str:
    with zipfile.ZipFile(archive) as bundle:
        return "\n".join(bundle.read(name).decode("utf-8", "replace") for name in bundle.namelist())


def _accounts(data: Path, destination: Path) -> list[str]:
    result = backup.create_backup(data, destination, now=datetime(2026, 10, 31, 9, 0))
    manifest = json.loads(zipfile.ZipFile(result["path"]).read(backup.MANIFEST))
    return [item["name"] for item in manifest["sign_in_again"] if item["kind"] == "account"]


def test_a_backup_lists_only_the_accounts_signed_in_on_this_computer(tmp_path, monkeypatch):
    """Gmail, Calendar and X make their folders whenever Row-Bot loads them: a folder is no sign-in."""
    from row_bot import account_tokens

    data = tmp_path / "profile"
    for folder in ("gmail", "calendar", "x"):
        (data / folder).mkdir(parents=True)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    assert _accounts(data, tmp_path / "first") == []

    account_tokens.write("google", {"token": "fixture-access", "refresh_token": "fixture-refresh",
                                    "scopes": list(account_tokens.GOOGLE_SCOPES)})
    account_tokens.write("microsoft", {"refresh_token": "fixture-refresh", "account": "pat@example.com"})
    assert _accounts(data, tmp_path / "second") == ["Gmail", "Google Calendar", "Outlook"]


def test_a_backup_holds_the_profile_without_secrets_caches_or_logs(tmp_path):
    data = _profile(tmp_path)
    result = backup.create_backup(data, tmp_path / "Backups", now=datetime(2026, 9, 29, 7, 10))
    archive = Path(result["path"])
    assert archive.name == "Row-Bot backup 2026-09-29 0710.zip"
    with zipfile.ZipFile(archive) as bundle:
        names = set(bundle.namelist())
    assert {"threads.db", "tasks.db", "mcp_servers.json", "providers.json", "tools_config.json",
            "designer/projects/deck.json", backup.MANIFEST} <= names
    for left_out in ("api_keys.json", "gmail/token.json", "browser_profile/Cookies",
                     "whatsapp_session/session", "runtime/launch.json", "cache/big.bin",
                     "logs/row_bot.log", "model_catalog_cache.json", "mobile.db",
                     "launcher-abc-splash.ready", "tools_config.json.lock",
                     ".skills_activation.x7k2m9qa.json", ".checkpoint-locks/thread.lock",
                     "launcher.lock", "launcher_state.json"):
        assert left_out not in names
    text = _archive_text(archive)
    assert KEY not in text and WEBHOOK not in text and MCP_KEY not in text
    manifest = json.loads(zipfile.ZipFile(archive).read(backup.MANIFEST))
    assert manifest["format"] == "row-bot-backup" and manifest["format_version"] == 1
    assert {"kind": "provider", "name": "openai"} in manifest["sign_in_again"]
    assert {"kind": "account", "name": "Gmail"} in manifest["sign_in_again"]
    assert {"kind": "mcp", "name": "search"} in manifest["sign_in_again"]
    assert {"kind": "webhooks", "name": "1 webhook workflow"} in manifest["sign_in_again"]
    assert backup.backup_state(data)["name"] == archive.name
    # The live profile is untouched.
    assert WEBHOOK in json.dumps(_rows(data / "tasks.db", "SELECT trigger FROM tasks"))


def test_a_backup_leaves_out_every_copy_of_a_removed_documents_text(tmp_path):
    data = _profile(tmp_path)
    folder = data / "document_ingestion"
    for place in ("retired/0a1b2c/Lease.txt", "held/20261224/recovery/0a1b2c/Lease.txt", "work/9f8e/Lease.txt",
                  "../vault/raw/.row-bot-retired/0123456789abcdef0123456789abcdef/Lease.txt",
                  "../vector_store.retired-0123456789abcdef0123456789abcdef/index.pkl",
                  "../vector_store.legacy-backup-0123/index.pkl",
                  "../document_index.rebuild-backup-0123/documents/a/chunks.json",
                  "../document_index.retired-20261224T101500/documents/a/chunks.json"):
        (folder / place).parent.mkdir(parents=True, exist_ok=True)
        (folder / place).write_text("the words of the lease", encoding="utf-8")

    archive = Path(backup.create_backup(data, tmp_path / "Backups")["path"])

    with zipfile.ZipFile(archive) as bundle:
        assert not [name for name in bundle.namelist() if "retired" in name or name.startswith(
            ("document_ingestion", "vector_store", "document_index"))]
        assert not any(b"the words of the lease" in bundle.read(name) for name in bundle.namelist())


def test_a_backup_never_holds_what_the_person_forgot(tmp_path):
    # Forget by source keeps a copy for 30 days only so Undo can bring it back (5.6 F2); a backup that held it
    # would keep it past the 30 days the person was told.
    data = _profile(tmp_path)
    (data / "knowledge_forget").mkdir()
    (data / "knowledge_forget" / ("a" * 32 + ".json")).write_text(
        json.dumps({"entities": [{"subject": "Private clinic appointment"}]}), encoding="utf-8")
    archive = Path(backup.create_backup(data, tmp_path / "Backups", now=datetime(2026, 12, 24, 9, 0))["path"])
    with zipfile.ZipFile(archive) as bundle:
        assert not [name for name in bundle.namelist() if name.startswith("knowledge_forget")]
    assert "Private clinic appointment" not in _archive_text(archive)


def test_a_backup_holds_the_persons_saved_pronunciations_and_a_restore_brings_them_back(tmp_path, monkeypatch):
    """M9 (22 Nov): the names someone taught the voice are theirs, kept with the rest of the profile."""
    from row_bot import sound

    data = _profile(tmp_path)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    sound.remember_pronunciations({"Qwen": "Kwen"})
    archive = Path(backup.create_backup(data, tmp_path / "Backups", now=datetime(2026, 11, 22, 9, 0))["path"])
    with zipfile.ZipFile(archive) as bundle:
        assert json.loads(bundle.read(sound.PRONUNCIATIONS_FILE)) == {"Qwen": "Kwen"}

    target = tmp_path / "other"
    target.mkdir()
    backup.stage_restore(archive, target, source_name=archive.name)
    assert profile_restore.apply_pending(target)["status"] == "applied"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(target))
    assert sound.saved_pronunciations() == {"Qwen": "Kwen"}


def _zip(path: Path, members: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as bundle:
        for name, text in members.items():
            bundle.writestr(name, text)
    return path


def _manifest(**changes) -> str:
    return json.dumps({"format": "row-bot-backup", "format_version": 1, "app_version": "1.0.0",
                       "created_at": "2026-09-29T07:10:00", **changes})


@pytest.mark.parametrize("members, code", [
    ({"notes.txt": "hello"}, "backup_not_row_bot"),
    ({backup.MANIFEST: json.dumps({"format": "something-else"})}, "backup_not_row_bot"),
    ({backup.MANIFEST: _manifest(format_version=2)}, "backup_newer"),
    ({backup.MANIFEST: _manifest(app_version="99.0.0")}, "backup_newer"),
    ({backup.MANIFEST: _manifest(), "../outside.txt": "x"}, "backup_invalid"),
    ({backup.MANIFEST: _manifest(), "api_keys.json": "{}"}, "backup_invalid"),
    ({backup.MANIFEST: _manifest(), "gmail/token.json": "{}"}, "backup_invalid"),
])
def test_foreign_newer_or_unsafe_archives_are_refused(tmp_path, members, code):
    archive = _zip(tmp_path / "candidate.zip", members)
    with pytest.raises(backup.BackupError, match=code):
        backup.inspect_backup(archive, app_version="4.9.1")
    data = tmp_path / "profile"
    data.mkdir()
    with pytest.raises(backup.BackupError, match=code):
        backup.stage_restore(archive, data, source_name="candidate.zip", app_version="4.9.1")
    assert not (data / profile_restore.PENDING_MARKER).exists()
    assert not (data / profile_restore.PENDING_DIR).exists()
    (tmp_path / "plain.txt").write_text("not a zip", encoding="utf-8")
    with pytest.raises(backup.BackupError, match="backup_not_row_bot"):
        backup.inspect_backup(tmp_path / "plain.txt", app_version="4.9.1")


def test_a_restore_applies_on_the_next_start_and_keeps_the_current_profile_aside(tmp_path):
    source = _profile(tmp_path)
    archive = Path(backup.create_backup(source, tmp_path / "Backups")["path"])
    target = tmp_path / "other"
    target.mkdir()
    _db(target / "threads.db", ["CREATE TABLE threads(id TEXT, title TEXT)",
                                 "INSERT INTO threads VALUES ('t9', 'Current conversation')"])
    (target / "api_keys.json").write_text(json.dumps({"openai": "this-computer-key"}), encoding="utf-8")
    (target / "logs").mkdir()
    (target / "logs" / "row_bot.log").write_text("current log", encoding="utf-8")
    staged = backup.stage_restore(archive, target, source_name=archive.name)
    assert staged["staged"] is True
    # Staging never changes the profile in use.
    titles = _rows(target / "threads.db", "SELECT title FROM threads")
    assert titles == [("Current conversation",)]
    applied = profile_restore.apply_pending(target, now=datetime(2026, 9, 29, 8, 0))
    assert applied["status"] == "applied" and applied["kept_aside"] == "before-restore-20260929-080000"
    assert _rows(target / "threads.db", "SELECT title FROM threads") == [("Kept conversation",)]
    aside = target / applied["kept_aside"]
    assert _rows(aside / "threads.db", "SELECT title FROM threads") == [("Current conversation",)]
    # What a backup never holds stays where it was.
    assert json.loads((target / "api_keys.json").read_text(encoding="utf-8")) == {"openai": "this-computer-key"}
    assert (target / "logs" / "row_bot.log").read_text(encoding="utf-8") == "current log"
    assert (target / "designer" / "projects" / "deck.json").exists()
    assert profile_restore.pending(target) is None
    assert profile_restore.result(target)["sign_in_again"]
    # Nothing pending: the next start changes nothing.
    assert profile_restore.apply_pending(target) is None


def test_a_failed_restore_puts_the_current_profile_back(tmp_path, monkeypatch):
    source = _profile(tmp_path)
    archive = Path(backup.create_backup(source, tmp_path / "Backups")["path"])
    target = tmp_path / "other"
    target.mkdir()
    (target / "tools_config.json").write_text(json.dumps({"enabled": ["mine"]}), encoding="utf-8")
    backup.stage_restore(archive, target, source_name=archive.name)
    real_move = profile_restore.file_replace.rename
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if ".restore-pending" in str(src) and calls["n"] > 2:
            raise PermissionError("file in use")
        return real_move(src, dst)

    monkeypatch.setattr(profile_restore.file_replace, "rename", flaky)
    outcome = profile_restore.apply_pending(target, now=datetime(2026, 9, 29, 9, 0))
    assert outcome["status"] == "failed"
    assert json.loads((target / "tools_config.json").read_text(encoding="utf-8")) == {"enabled": ["mine"]}
    assert not any(path.name.startswith("before-restore-") for path in target.iterdir())
    assert profile_restore.pending(target) is None


def test_cancel_drops_a_staged_restore_without_touching_the_profile(tmp_path):
    source = _profile(tmp_path)
    archive = Path(backup.create_backup(source, tmp_path / "Backups")["path"])
    target = tmp_path / "other"
    target.mkdir()
    (target / "tools_config.json").write_text("{}", encoding="utf-8")
    backup.stage_restore(archive, target, source_name=archive.name)
    assert profile_restore.cancel(target) is True
    assert profile_restore.apply_pending(target) is None
    assert (target / "tools_config.json").read_text(encoding="utf-8") == "{}"


# Runs the real root app.py as __main__ with uvicorn.run faked: no server starts.
_SERVER_START_PROBE = textwrap.dedent('''
    import json, runpy, sys
    import uvicorn
    import row_bot.profile_restore as restore
    seen = {}
    real = restore.apply_pending
    def spy(*args, **kwargs):
        seen["loaded"] = sorted(m for m in sys.modules if m == "row_bot" or m.startswith("row_bot."))
        return real(*args, **kwargs)
    restore.apply_pending = spy
    def fake_run(app, **kwargs):
        print(json.dumps({"host": kwargs["host"], "proxy_headers": kwargs["proxy_headers"], **seen}))
        raise SystemExit(0)
    uvicorn.run = fake_run
    runpy.run_path("app.py", run_name="__main__")
''')


@pytest.mark.slow
def test_the_server_start_restores_first_and_listens_on_loopback(tmp_path):
    source = _profile(tmp_path)
    archive = Path(backup.create_backup(source, tmp_path / "Backups")["path"])
    target = tmp_path / "other"
    target.mkdir()
    _db(target / "threads.db", ["CREATE TABLE threads(id TEXT, title TEXT)",
                                "INSERT INTO threads VALUES ('t9', 'Current conversation')"])
    backup.stage_restore(archive, target, source_name=archive.name)
    env = {**os.environ, "ROW_BOT_DATA_DIR": str(target), "ROW_BOT_TEST_MODE": "1"}
    env.pop("ROW_BOT_HOST", None)

    result = subprocess.run([sys.executable, "-c", _SERVER_START_PROBE], cwd=Path(__file__).resolve().parents[3],
                            env=env, capture_output=True, text=True, timeout=120)

    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert report["host"] == "127.0.0.1"
    assert report["proxy_headers"] is False
    # Nothing that opens the profile was loaded when the restore ran. log_redaction (PAY2) protects the console's
    # handler first, and access.launcher_control takes the launcher's key out of the environment (#1589): they and
    # the modules they import open nothing.
    assert report["loaded"] == ["row_bot", "row_bot.access", "row_bot.access.launcher_control", "row_bot.access.models",
                                "row_bot.brand", "row_bot.data_folder_lock", "row_bot.data_paths",
                                "row_bot.environment_secrets", "row_bot.file_replace", "row_bot.log_redaction",
                                "row_bot.profile_restore", "row_bot.version"]
    assert _rows(target / "threads.db", "SELECT title FROM threads") == [("Kept conversation",)]


def test_an_older_backup_with_files_now_left_out_still_restores_without_them(tmp_path):
    """B181: entries a newer version treats as machine-local are skipped, not refused."""
    archive = _zip(tmp_path / "older.zip", {
        backup.MANIFEST: _manifest(),
        "tools_config.json": "{}",
        ".skills_activation.x7k2m9qa.json": "{}",
        ".checkpoint-locks/thread.lock": "",
        "logs/row_bot.log": "old log",
    })
    info = backup.inspect_backup(archive, app_version="4.9.1")
    assert info["bytes"] == len("{}")
    data = tmp_path / "profile"
    data.mkdir()
    backup.stage_restore(archive, data, source_name="older.zip", app_version="4.9.1")
    staged = data / profile_restore.PENDING_DIR / "files"
    assert sorted(path.name for path in staged.rglob("*") if path.is_file()) == ["tools_config.json"]
    # Secrets are still refused outright.
    with pytest.raises(backup.BackupError, match="backup_invalid"):
        backup.inspect_backup(_zip(tmp_path / "keys.zip", {backup.MANIFEST: _manifest(),
                                                           "x/token.json": "{}"}), app_version="4.9.1")


@pytest.mark.platform
def test_a_backup_leaves_out_upload_staging_and_live_reply_files_but_keeps_attachments(tmp_path):
    """B289: on Windows an attachment upload's open staging file can't be read; it is never user data."""
    import tempfile

    data = tmp_path / "profile"
    media = data / "media" / "conversation-1"
    media.mkdir(parents=True)
    (media / "upload_notes.pdf").write_bytes(b"%PDF-1.4 kept")
    with tempfile.TemporaryFile(mode="w+b", dir=media, prefix="upload_") as staging, \
            tempfile.TemporaryFile(mode="w+b", dir=media, prefix="live_") as live:
        # A running reply's streaming text (U11): rewritten every moment, and saved with the chat once done.
        staging.write(b"chunk")
        staging.flush()
        live.write(b'{"text": "Half an answer"}')
        live.flush()
        result = backup.create_backup(data, tmp_path / "out", now=datetime(2026, 10, 7, 9, 0))

    with zipfile.ZipFile(result["path"]) as archive:
        names = archive.namelist()
    assert "media/conversation-1/upload_notes.pdf" in names
    assert [name for name in names if name.startswith("media/") and name != "media/conversation-1/upload_notes.pdf"] == []
    assert result["skipped"] == []


def test_a_backup_leaves_out_what_downloads_or_renders_again_but_keeps_the_videos_and_projects(tmp_path):
    """F13: a few hours of video made an 858 MB backup, mostly working renders, the managed ffmpeg and catalogs."""
    data = tmp_path / "profile"
    files = {
        "video-projects/conversation-1/vid-1.json": b'{"scenes": []}',
        "video-projects/conversation-1/vid-1-words/scene-1.json": b'{"words": []}',
        "video-projects/conversation-1/vid-1-scenes/1920x1080-abc.mkv": b"drawn clip",
        "video-projects/conversation-1/vid-1-scenes/score-abc.wav": b"music",
        "media/conversation-1/the-first-snow.mp4": b"finished video",
        "ffmpeg/bin/ffmpeg.exe": b"tool",
        "catalogs/registry.json": b"{}",
    }
    for name, content in files.items():
        (data / name).parent.mkdir(parents=True, exist_ok=True)
        (data / name).write_bytes(content)

    result = backup.create_backup(data, tmp_path / "out", now=datetime(2026, 11, 25, 9, 0))

    with zipfile.ZipFile(result["path"]) as archive:
        names = set(archive.namelist()) - {backup.MANIFEST}
    assert names == {
        "video-projects/conversation-1/vid-1.json",
        "video-projects/conversation-1/vid-1-words/scene-1.json",
        "media/conversation-1/the-first-snow.mp4",
    }
    assert result["skipped"] == []


def test_a_file_that_cant_be_read_is_named_instead_of_failing_the_backup(tmp_path, monkeypatch):
    data = tmp_path / "profile"
    (data / "media" / "c").mkdir(parents=True)
    (data / "media" / "c" / "locked.png").write_bytes(b"png")
    (data / "media" / "c" / "photo.png").write_bytes(b"png")
    write = zipfile.ZipFile.write

    def locked(self, filename, arcname=None, *args, **kwargs):
        if arcname == "media/c/locked.png":
            raise PermissionError(13, "The process cannot access the file")
        return write(self, filename, arcname, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "write", locked)
    result = backup.create_backup(data, tmp_path / "out", now=datetime(2026, 10, 7, 9, 0))

    with zipfile.ZipFile(result["path"]) as archive:
        manifest = json.loads(archive.read(backup.MANIFEST))
        assert "media/c/photo.png" in archive.namelist()
    assert result["skipped"] == manifest["skipped"] == ["media/c/locked.png"]
    assert result["files"] == 1


@pytest.fixture
def package_run(tmp_path):
    """Builds a profile while a package runs: its run's folder, with a file open in it, and the lock Row-Bot holds."""
    held, opened = [], []

    def start(name: str, *, exclusive: bool = False) -> Path:
        data = tmp_path / name
        run = data / "plugin_worker_runs" / "0123456789ab"
        run.mkdir(parents=True)
        (run / "cache.db").write_bytes(b"half written")
        opened.append((run / "output.txt").open("w", encoding="utf-8"))
        (data / "tools_config.json").write_text("{}", encoding="utf-8")
        lock = DataFolderLock(data / "plugin_worker_runs.lock")
        assert lock.acquire(exclusive=exclusive)
        held.append(lock)
        return data

    yield start
    for file in opened:
        file.close()
    for lock in held:
        lock.release()


@pytest.mark.parametrize("exclusive", [False, True], ids=["package running", "start clearing up"])
def test_a_backup_made_while_a_package_runs_holds_nothing_of_the_run(tmp_path, package_run, exclusive):
    """A database the package is still writing can't be copied, and would fail the whole backup."""
    result = backup.create_backup(package_run("profile", exclusive=exclusive), tmp_path / "out")

    with zipfile.ZipFile(result["path"]) as archive:
        assert set(archive.namelist()) == {"tools_config.json", backup.MANIFEST}
    assert result["skipped"] == []


def test_a_restore_leaves_the_folders_of_package_runs_where_they_are(tmp_path, package_run):
    """A program a crash left behind can still use its folder, which Windows then won't move."""
    data = package_run("profile")
    older = _zip(tmp_path / "older.zip", {backup.MANIFEST: _manifest(), "tools_config.json": '{"enabled": []}',
                                          "plugin_worker_runs/ba9876543210/cache.txt": "another computer's"})
    backup.stage_restore(older, data, source_name="older.zip", app_version="4.9.1")

    applied = profile_restore.apply_pending(data)

    assert applied["status"] == "applied"
    assert (data / "tools_config.json").read_text(encoding="utf-8") == '{"enabled": []}'
    assert [run.name for run in (data / "plugin_worker_runs").iterdir()] == ["0123456789ab"]
    assert [entry.name for entry in (data / applied["kept_aside"]).iterdir()] == ["tools_config.json"]


def _container(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """A container's layout: the home is the data folder, so the workspace sits inside it."""
    data = tmp_path / "data"
    data.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(data))
    _db(data / "threads.db", ["CREATE TABLE threads(id TEXT, title TEXT)",
                               "INSERT INTO threads VALUES ('t1', 'Kept conversation')"])
    (data / "tools_config.json").write_text(json.dumps({"enabled": ["web_search"]}), encoding="utf-8")
    workspace = data / "Documents" / "Row-Bot"
    (workspace / "Drafts").mkdir(parents=True)
    (workspace / "Drafts" / "notes.md").write_text("my notes", encoding="utf-8")
    (workspace / "Backups").mkdir()
    (workspace / "Backups" / "Row-Bot backup 2026-10-01 0900.zip").write_bytes(b"an earlier backup")
    (data / ".ssh").mkdir()
    (data / ".ssh" / "id_ed25519").write_text("SYNTHETIC-PRIVATE-KEY", encoding="utf-8")
    (data / ".gitconfig").write_text("[user]\n", encoding="utf-8")
    return data, workspace


@pytest.mark.platform
def test_a_container_backup_never_holds_itself_the_workspace_or_the_homes_own_files(tmp_path, monkeypatch):
    data, workspace = _container(tmp_path, monkeypatch)
    result = backup.create_backup(data, workspace / "Backups", now=datetime(2026, 10, 11, 9, 0),
                                  outside=(workspace,))
    with zipfile.ZipFile(result["path"]) as archive:
        names = set(archive.namelist())
    assert names == {"threads.db", "tools_config.json", backup.MANIFEST}
    assert result["files"] == 2
    assert "SYNTHETIC-PRIVATE-KEY" not in _archive_text(Path(result["path"]))


@pytest.mark.platform
def test_a_container_restore_leaves_the_workspace_and_the_homes_own_files_where_they_are(tmp_path, monkeypatch):
    data, workspace = _container(tmp_path, monkeypatch)
    # An archive an earlier version wrote in a container: it held the workspace and the home's files.
    archive = _zip(tmp_path / "older.zip", {
        backup.MANIFEST: _manifest(),
        "tools_config.json": json.dumps({"enabled": ["restored"]}),
        "Documents/Row-Bot/Drafts/notes.md": "old notes",
        ".ssh/id_ed25519": "OLD-KEY",
    })
    backup.stage_restore(archive, data, source_name="older.zip", app_version="4.9.1", outside=(workspace,))
    staged = data / profile_restore.PENDING_DIR / "files"
    assert sorted(path.name for path in staged.rglob("*") if path.is_file()) == ["tools_config.json"]

    applied = profile_restore.apply_pending(data, now=datetime(2026, 10, 11, 9, 30))

    assert applied["status"] == "applied"
    assert json.loads((data / "tools_config.json").read_text(encoding="utf-8")) == {"enabled": ["restored"]}
    assert (workspace / "Drafts" / "notes.md").read_text(encoding="utf-8") == "my notes"
    assert (workspace / "Backups" / "Row-Bot backup 2026-10-01 0900.zip").read_bytes() == b"an earlier backup"
    assert (data / ".ssh" / "id_ed25519").read_text(encoding="utf-8") == "SYNTHETIC-PRIVATE-KEY"
    aside = data / applied["kept_aside"]
    assert _rows(aside / "threads.db", "SELECT title FROM threads") == [("Kept conversation",)]
    assert not (aside / "Documents" / "Row-Bot").exists() and not (aside / ".ssh").exists()
    assert not [path for path in data.iterdir() if path.name.startswith(profile_restore.PARKED_PREFIX)]


@pytest.mark.platform
def test_a_failed_container_restore_puts_the_workspace_back_too(tmp_path, monkeypatch):
    data, workspace = _container(tmp_path, monkeypatch)
    archive = _zip(tmp_path / "backup.zip", {backup.MANIFEST: _manifest(), "tools_config.json": "{}"})
    backup.stage_restore(archive, data, source_name="backup.zip", app_version="4.9.1", outside=(workspace,))
    real_move = profile_restore.file_replace.rename

    def flaky(src, dst):
        if ".restore-pending" in str(src):
            raise PermissionError("file in use")
        return real_move(src, dst)

    monkeypatch.setattr(profile_restore.file_replace, "rename", flaky)
    outcome = profile_restore.apply_pending(data, now=datetime(2026, 10, 11, 9, 45))

    assert outcome["status"] == "failed"
    assert (workspace / "Drafts" / "notes.md").read_text(encoding="utf-8") == "my notes"
    assert json.loads((data / "tools_config.json").read_text(encoding="utf-8")) == {"enabled": ["web_search"]}
    assert not [path for path in data.iterdir()
                if path.name.startswith((profile_restore.PARKED_PREFIX, profile_restore.ASIDE_PREFIX))]


CLAUDE_TOKEN = "sk-ant-oat-SYNTHETIC-claude-sign-in"


@pytest.mark.platform
@pytest.mark.parametrize("layout", ["image", "home_inside", "config_dir"])
def test_a_backup_never_reads_claude_codes_sign_in_or_install(tmp_path, monkeypatch, layout):
    """In the image the home is the data folder, so Claude Code's sign-in and install sit beside the profile
    (H14). A backup leaves them out without opening them, Claude's credential file included, and a restore
    leaves them where they are."""
    from tests.helpers.open_audit import watch_opens

    data = tmp_path / "data"
    data.mkdir()
    home = data if layout == "image" else data / "home"
    home.mkdir(exist_ok=True)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    claude = home / ".claude"
    if layout == "config_dir":
        claude = data / "claude-config"
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    claude.mkdir()
    (claude / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": CLAUDE_TOKEN}}),
                                              encoding="utf-8")
    (claude / "settings.json").write_text(json.dumps({"note": CLAUDE_TOKEN}), encoding="utf-8")
    (home / ".claude.json").write_text(json.dumps({"oauthAccount": CLAUDE_TOKEN}), encoding="utf-8")
    (home / ".local" / "share" / "claude" / "versions").mkdir(parents=True)
    (home / ".local" / "share" / "claude" / "versions" / "2.1.300").write_bytes(b"claude " + CLAUDE_TOKEN.encode())
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".local" / "bin" / "claude").write_bytes(b"launcher " + CLAUDE_TOKEN.encode())
    _db(data / "threads.db", ["CREATE TABLE threads(id TEXT)", "INSERT INTO threads VALUES ('t1')"])

    with watch_opens(claude, home / ".claude.json", home / ".local") as opened:
        result = backup.create_backup(data, tmp_path / "out", now=datetime(2026, 10, 30, 23, 0))
        backup.stage_restore(Path(result["path"]), data, source_name="backup.zip")  # by this Row-Bot
        applied = profile_restore.apply_pending(data, now=datetime(2026, 10, 30, 23, 5))

    assert opened == []
    assert CLAUDE_TOKEN not in _archive_text(Path(result["path"]))
    assert applied["status"] == "applied"
    assert json.loads((claude / ".credentials.json").read_text(encoding="utf-8"))["claudeAiOauth"]
    assert (home / ".local" / "bin" / "claude").exists()


def test_this_computers_own_download_folders_stay_with_it(tmp_path):
    """Where downloads are kept, and the old copies still to delete there, are paths of one computer: a restore on
    another would install into a folder of that name, or delete one."""
    data = _profile(tmp_path)
    here = {"downloads_location.json": '{"path": "D:/Models"}', "downloads_leftovers.json": '["D:/Old/kokoro"]'}
    for name, text in here.items():
        (data / name).write_text(text, encoding="utf-8")
    made = backup.create_backup(data, tmp_path / "out")
    assert not set(here) & set(zipfile.ZipFile(made["path"]).namelist())
    assert not any("Knowledge" in item for item in made["left_out"])  # It has no documents.
    # When it was made is read on a computer in any time zone (U130).
    assert datetime.fromisoformat(made["created_at"]).tzinfo is not None

    with zipfile.ZipFile(made["path"], "a") as older:  # A Row-Bot before 5.6 kept them in its backups.
        for name in here:
            older.writestr(name, '["/Users/previousowner/Models"]')
    backup.stage_restore(Path(made["path"]), data, source_name="older.zip")
    assert profile_restore.apply_pending(data)["status"] == "applied"
    assert {name: (data / name).read_text(encoding="utf-8") for name in here} == here
