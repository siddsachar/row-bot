"""Passive Settings snapshot and reviewed saved-field mutations."""

from __future__ import annotations

import copy
import dataclasses

import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from row_bot.api.v1.routes import create_client_platform_app
from row_bot.api.v1.schemas import SettingsSnapshot, TrackerEntryPage, WikiCopies
from row_bot.api.v1.security import ClientSecurity
from tests.subsystem.client_protocol.test_protocol_application import _isolated_service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.helpers.access import person_window

pytestmark = pytest.mark.subsystem
BASE = "/api/v1/settings/snapshot"


def _write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _tree(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
    }


def _seed_tracker(data: Path) -> Path:
    path = data / "tracker" / "tracker.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE trackers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            type TEXT NOT NULL,
            unit TEXT,
            icon TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE entries (
            id TEXT PRIMARY KEY,
            tracker_id TEXT NOT NULL REFERENCES trackers(id) ON DELETE CASCADE,
            timestamp TEXT NOT NULL,
            value TEXT NOT NULL,
            notes TEXT,
            created_at TEXT NOT NULL
        );
        INSERT INTO trackers VALUES
            ('water', 'Water', 'counter', 'glasses', 'drop', '2026-01-01'),
            ('sleep', 'Sleep', 'duration', 'hours', 'bed', '2026-01-01');
        INSERT INTO entries VALUES
            ('entry-1', 'water', '2026-01-02T09:00:00', '1', NULL, '2026-01-02'),
            ('entry-2', 'sleep', '2026-01-03T09:00:00', '8', NULL, '2026-01-03');
        """
    )
    connection.commit()
    connection.close()
    return path


@pytest.fixture
def api(tmp_path, monkeypatch):
    data = tmp_path / "row-bot"
    data.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    _write(
        data / "voice_runtime_settings.json",
        {"captions_enabled": False, "talk_model": "saved-talk", "retained": True},
    )
    _write(data / "voice_settings.json", {"whisper_model": "base"})
    _write(data / "tts_settings.json", {"voice": "af_bella", "speed": 1.25})
    _write(data / "embedding_config.json", {"provider": "local", "dimension": 768})
    _write(
        data / "processed_files.json",
        ["synthetic-one.pdf", "synthetic-two.txt", "synthetic-one.pdf"],
    )
    _write(
        data / "buddy_config.json",
        {
            "enabled": True,
            "visible": True,
            "placement": "desktop",
            "collapsed": True,
            "personality": "curious_scholar",
            "personality_description": "Synthetic saved companion",
            "bubble_verbosity": "chatty",
            "hatch_prompt": "Synthetic familiar",
            "pack_id": "hatch-synthetic",
            "latest_hatch_preview": "PRIVATE_PATH_SENTINEL",
        },
    )
    _write(
        data / "buddy" / "packs" / "hatch-synthetic" / "manifest.json",
        {
            "id": "hatch-synthetic",
            "name": "Buddy Synthetic",
            "version": "2.0.0",
            "runtime": "generated_still",
            "preview": "preview.png",
            "private": "PRIVATE_PACK_SENTINEL",
        },
    )
    (data / "buddy" / "packs" / "hatch-synthetic" / "preview.png").write_bytes(
        b"synthetic-preview"
    )
    vault = data / "saved-vault"
    _write(
        data / "wiki_config.json",
        {
            "enabled": True,
            "vault_path": str(vault),
            "wiki_command": "PRIVATE_WIKI_SENTINEL",
        },
    )
    (vault / "wiki" / "fact").mkdir(parents=True)
    (vault / "wiki" / "fact" / "one.md").write_text("one", encoding="utf-8")
    (vault / "wiki" / "index.md").write_text("index", encoding="utf-8")
    (vault / "conversations").mkdir(parents=True)
    (vault / "conversations" / "thread.md").write_text("thread", encoding="utf-8")
    graph = sqlite3.connect(data / "memory.db")
    graph.execute(
        """CREATE TABLE entities (
            id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, subject TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '', aliases TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '', properties TEXT NOT NULL DEFAULT '{}',
            source TEXT NOT NULL DEFAULT 'live', created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    graph.execute(
        """CREATE TABLE relations (
            id TEXT PRIMARY KEY, source_id TEXT NOT NULL, target_id TEXT NOT NULL,
            relation_type TEXT NOT NULL, confidence REAL NOT NULL DEFAULT 1.0,
            properties TEXT NOT NULL DEFAULT '{}', source TEXT NOT NULL DEFAULT 'live',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )"""
    )
    graph.executemany(
        """INSERT INTO entities
           (id, entity_type, subject, created_at, updated_at)
           VALUES (?, ?, ?, '2026-01-01', '2026-01-01')""",
        [("a", "fact", "A"), ("b", "fact", "B"), ("c", "person", "C")],
    )
    graph.execute(
        """INSERT INTO relations
           (id, source_id, target_id, relation_type, created_at, updated_at)
           VALUES ('r1', 'a', 'b', 'related_to', '2026-01-01', '2026-01-01')"""
    )
    graph.execute(
        "UPDATE entities SET properties = ? WHERE id = 'c'",
        (json.dumps({"status": "archived"}),),
    )
    graph.executescript(
        """
        CREATE TABLE knowledge_projection_state (
            singleton INTEGER PRIMARY KEY,
            revision INTEGER NOT NULL DEFAULT 0,
            generation TEXT,
            vector_revision INTEGER NOT NULL DEFAULT -1,
            vector_error TEXT,
            lexical_error TEXT
        );
        INSERT INTO knowledge_projection_state
            (singleton, generation, vector_error)
        VALUES (1, 'synthetic', NULL);
        CREATE TABLE knowledge_projection_work (
            entity_id TEXT PRIMARY KEY,
            semantic_pending INTEGER NOT NULL,
            revision INTEGER NOT NULL DEFAULT 0,
            wiki_pending INTEGER NOT NULL DEFAULT 1,
            deleted_type TEXT,
            deleted_source TEXT
        );
        INSERT INTO knowledge_projection_work (entity_id, semantic_pending)
        VALUES ('a', 1);
        """
    )
    graph.commit()
    graph.close()
    _write(
        data / "tools_config.json",
        {
            "tools": {"shell": True, "tracker": False, "gmail": True},
            "tool_configs": {
                "shell": {"blocked_commands": "unsafe"},
                "filesystem": {"workspace_root": str(data / "private-workspace")},
                "web_search": {"api_key": "PRIVATE_SENTINEL"},
                "gmail": {"selected_operations": ["search_gmail"]},
            },
            "global": {"compression_mode": "deep"},
        },
    )
    (data / "private-workspace").mkdir()
    _write(data / "user_config.json", {"identity": {"name": "Ada"}})
    _write(data / "app_config.json", {"window_mode": "native"})
    _write(
        data / "dream_config.json",
        {"enabled": False, "window_start": 2, "window_end": 6},
    )
    _write(
        data / "update_config.json",
        {"channel": "beta", "last_check": "2026-01-02T03:04:05Z"},
    )

    from row_bot import api_keys, tasks
    from row_bot.application import settings_snapshot
    from row_bot.runtime import admissions

    monkeypatch.setattr(api_keys, "DATA_DIR", data)
    monkeypatch.setattr(api_keys, "KEYS_PATH", data / "api_keys.json")
    monkeypatch.setattr(tasks, "_DB_PATH", tmp_path / "tasks.db")
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    monkeypatch.setattr(
        settings_snapshot,
        "_registered_tools",
        lambda: {
            name: {
                "id": name,
                "label": name.replace("_", " ").title(),
                "enabled": enabled,
            }
            for name, enabled in {
                "shell": True,
                "tracker": False,
                "gmail": True,
                "calendar": False,
                "x": False,
                "web_search": True,
                "calculator": True,
            }.items()
        },
    )
    monkeypatch.setattr(
        settings_snapshot,
        "_document_vector_status",
        lambda _root, _config: {
            "state": "current",
            "detail": "Synthetic saved document vectors are current.",
        },
    )
    monkeypatch.setattr(
        settings_snapshot,
        "_local_embedding_status",
        lambda _config: {
            "state": "cached",
            "detail": "Synthetic model is available in the local cache.",
        },
    )
    secret_state: dict[str, str] = {}

    def credential(name: str) -> dict[str, object]:
        return {
            "configured": name in secret_state,
            "source": "session" if name in secret_state else "none",
            "fingerprint": "masked" if name in secret_state else "",
        }

    monkeypatch.setattr(settings_snapshot, "_credential_status", credential)
    monkeypatch.setattr(
        settings_snapshot,
        "_plugins",
        lambda validate: {
            "availability": "available",
            "total": 1,
            "installed": 1,
            "enabled": 1,
            "items": [
                {
                    "plugin_id": "sample-plugin",
                    "name": "Sample Plugin",
                    "version": "1.0.0",
                    "enabled": True,
                    "health": "passed",
                }
            ],
        },
    )
    monkeypatch.setattr(
        api_keys, "set_key", lambda name, value: secret_state.__setitem__(name, value)
    )
    monkeypatch.setattr(
        api_keys, "remove_key", lambda name: secret_state.pop(name, None)
    )

    admissions.instance_identity()
    service = _isolated_service()
    security = ClientSecurity(instance_id=service.instance_id)
    selected_workspace = data / "selected-workspace"
    selected_workspace.mkdir()
    from row_bot.application.folder_selections import FolderSelections

    app = create_client_platform_app(
        service,
        security=security,
        choices=lambda: {"models": [], "capabilities": []},
        folder_selections=FolderSelections(picker=lambda: selected_workspace), session_authenticator=person_window)
    with TestClient(
        app, base_url="http://localhost", client=("127.0.0.1", 12345)
    ) as client:
        _, headers = bootstrap(client)
        yield client, headers, data, secret_state


def _review(client: TestClient, headers: dict[str, str], request: dict) -> dict:
    response = client.post(BASE + "/review", headers=headers, json=request)
    assert response.status_code == 200, response.text
    return response.json()


def _execute(
    client: TestClient,
    headers: dict[str, str],
    request: dict,
    review: dict,
    command_id: str | None = None,
):
    identity = command_id or str(uuid4())
    return client.post(
        BASE + "/commands",
        headers={**headers, "Idempotency-Key": identity},
        json={
            "command_id": identity,
            "client_session_id": headers["X-Client-Session"],
            "type": "settings.update",
            "payload": {
                **request,
                "action_digest": review["action_digest"],
                "review_id": review["review_id"],
            },
        },
    )


def test_snapshot_reports_the_wiki_vault_tidy_once_it_ran(api):
    client, headers, data, _ = api
    snapshot = SettingsSnapshot.model_validate(client.get(BASE, headers=headers).json())
    assert snapshot.wiki.tidy is None
    folder = "raw/.row-bot-retired/hashed-names-2026-09-30"
    _write(
        data / "saved-vault" / "wiki" / ".row-bot-ownership.json",
        {
            "version": 1,
            "files": {},
            "naming": 2,
            "tidy": {
                "date": "2026-09-30",
                "folder": folder,
                "tidied": 2,
                "adopted": 1,
                "moved": [
                    {"from": f"wiki/person/entity-{n}.md", "to": f"{folder}/person/entity-{n}.md"}
                    for n in "ab"
                ],
                "review": [{"relative": "wiki/person/Erin.md", "reason": "edited"}],
            },
        },
    )
    tidy = SettingsSnapshot.model_validate(client.get(BASE, headers=headers).json()).wiki.tidy
    assert (tidy.date, tidy.tidied, tidy.moved, tidy.folder) == ("2026-09-30", 2, 2, folder)
    assert tidy.review == ["wiki/person/Erin.md"]


_opened: list[str] | None = None


def _note_opened(event: str, args: tuple) -> None:
    if _opened is not None and event == "open":
        _opened.append(str(args[0]))


def test_older_copies_with_the_persons_notes_are_a_read_of_their_own_and_settings_opens_none(api):
    global _opened
    client, headers, data, _ = api
    wiki = data / "saved-vault" / "wiki"
    _write(wiki / ".row-bot-ownership.json", {"version": 1, "files": {}, "naming": 2})
    article = '---\nid: "c"\ntype: person\nsubject: "Ada"\nsource: live\n---\n\n# Ada\n\nKeeps the records.\n'
    links = "\n\n## Connections\n\n- knows → [[Bob]]\n"
    recovery = wiki / ".row-bot-recovery"
    for name, text in {"plain": article + links, "notes": article + links + "\n## My notes\n\nCall first.\n"}.items():
        _write(recovery / f"{name}.json", {"original": "person/Ada.md", "expected_hash": "0" * 64,
                                           "retained": f"{name}.retained"})
        (recovery / f"{name}.retained").write_text(text, encoding="utf-8")

    # A vault can have thousands, so Settings neither opens them nor calls itself changed because of them.
    sys.addaudithook(_note_opened)
    _opened = []
    try:
        before = client.get(BASE, headers=headers).json()
        opened, _opened = _opened, None
        assert opened and not [name for name in opened if name.endswith((".retained", ".candidate"))]
        _opened = []
        older = WikiCopies.model_validate(client.get("/api/v1/settings/wiki/copies", headers=headers).json()).older
        assert [name for name in _opened if name.endswith("notes.retained")]
    finally:
        _opened = None
    (recovery / "notes.retained").unlink()
    assert client.get(BASE, headers=headers).json()["revision"] == before["revision"]

    assert (older.folder, older.count) == ("wiki/.row-bot-recovery", 1)
    assert [(copy.article, copy.file) for copy in older.items] == [("person/Ada.md", "notes.retained")]


def test_snapshot_is_closed_masked_and_does_not_write(api):
    client, headers, data, _ = api
    before = _tree(data)
    response = client.get(BASE, headers=headers)
    assert response.status_code == 200, response.text
    snapshot = SettingsSnapshot.model_validate(response.json())
    assert snapshot.voice.runtime.talk_model == "saved-talk"
    assert snapshot.buddy.placement == "desktop"
    assert snapshot.buddy.personality == "curious_scholar"
    assert (
        next(
            pack for pack in snapshot.buddy.packs if pack.pack_id == "hatch-synthetic"
        ).name
        == "Synthetic"
    )
    assert snapshot.voice.tts.voice == "af_bella"
    assert snapshot.system.shell.blocked_patterns == "unsafe"
    assert snapshot.system.workspace.label == "private-workspace"
    assert str(data / "private-workspace") not in response.text
    assert snapshot.knowledge.entities == 3
    assert snapshot.knowledge.relations == 1
    assert snapshot.knowledge.connected_components == 2
    assert snapshot.knowledge.largest_component == 2
    assert snapshot.knowledge.isolated_entities == 1
    assert snapshot.knowledge.status_counts.active == 2
    assert snapshot.knowledge.status_counts.archived == 1
    assert snapshot.wiki.articles == 1
    assert snapshot.wiki.conversations == 1
    assert snapshot.documents.embedding.dimension == 768
    assert snapshot.documents.indexed_documents == 2
    assert snapshot.documents.active_embedding == "Mixedbread Embed Large v1 (local)"
    assert snapshot.documents.document_vectors.state == "current"
    assert snapshot.documents.local_runtime.state == "cached"
    assert snapshot.documents.memory_index.state == "pending"
    assert snapshot.preferences.identity.name == "Ada"
    assert snapshot.plugins.items[0].name == "Sample Plugin"
    assert len(snapshot.utilities.items) == 10
    assert all(item.available for item in snapshot.utilities.items)
    assert [item.label for item in snapshot.utilities.items] == [
        "Tasks",
        "Timer",
        "URL Reader",
        "Calculator",
        "Weather",
        "Charts",
        "System Info",
        "Conversation Search",
        "Custom Tool Builder",
        "Developer",
    ]
    assert "PRIVATE_SENTINEL" not in response.text
    assert "PRIVATE_PATH_SENTINEL" not in response.text
    assert "PRIVATE_PACK_SENTINEL" not in response.text
    assert "PRIVATE_WIKI_SENTINEL" not in response.text
    assert _tree(data) == before


def test_snapshot_names_the_host_only_when_row_bot_knows_it(api, monkeypatch):
    client, headers, _data, _ = api

    def host():
        response = client.get(BASE, headers=headers)
        assert response.status_code == 200, response.text
        return SettingsSnapshot.model_validate(response.json()).system.hosted_by

    monkeypatch.delenv("ROW_BOT_HOSTED_BY", raising=False)
    assert host() is None
    monkeypatch.setenv("ROW_BOT_HOSTED_BY", "pikapods")
    hosted = host()
    assert hosted is not None and hosted.name == "PikaPods"
    assert hosted.manage_url == "https://www.pikapods.com/pods"
    monkeypatch.setenv("ROW_BOT_HOSTED_BY", "somewhere-else")
    assert host() is None


def _cgroup(folder: Path, *, limit: str, current: int, inactive_file: int = 0) -> Path:
    """A container's cgroup v2 memory files, as the kernel writes them."""
    folder.mkdir(exist_ok=True)
    (folder / "memory.max").write_text(limit, encoding="ascii")
    (folder / "memory.current").write_text(str(current), encoding="ascii")
    (folder / "memory.stat").write_text(f"anon 4096\ninactive_file {inactive_file}\n", encoding="ascii")
    return folder


def test_the_host_card_shows_the_hosts_confirmed_links_and_the_servers_memory(api, monkeypatch, tmp_path):
    """U5: the System snapshot carries what the Hosted by card shows, and only what is known."""
    from row_bot import hosting, server_memory

    client, headers, _data, _ = api
    gib, mib = 2**30, 2**20

    def system():
        response = client.get(BASE, headers=headers)
        assert response.status_code == 200, response.text
        return SettingsSnapshot.model_validate(response.json()).system

    # The desktop: no host and no memory limit, so no card and nothing read.
    monkeypatch.delenv("ROW_BOT_HOSTED_BY", raising=False)
    monkeypatch.setattr(server_memory, "CGROUP_ROOT", None)
    desktop = system()
    assert desktop.hosted_by is None and desktop.memory is None

    # A pod: every link PikaPods confirmed, and its working set of its 2 GB (the cache it can drop
    # isn't counted).
    monkeypatch.setenv("ROW_BOT_HOSTED_BY", "pikapods")
    cgroup = _cgroup(tmp_path / "cgroup", limit=str(2 * gib), current=900 * mib, inactive_file=300 * mib)
    monkeypatch.setattr(server_memory, "CGROUP_ROOT", cgroup)
    pod = system()
    assert pod.hosted_by is not None and pod.hosted_by.model_dump() == {
        "id": "pikapods",
        "name": "PikaPods",
        "home_url": "https://www.pikapods.com/",
        "support_url": "https://docs.pikapods.com/",
        "status_url": "https://docs.pikapods.com/faq/account#business-use-and-service-level",
        "manage_url": "https://www.pikapods.com/pods",
        "unit": "pod",
        "runs": "the server, billing and backups",
        "applies_updates": True,
        "updates_help": "They test each release first, so new versions usually arrive within a week.",
        "settings_url": None,
        "usage_url": None,
        "backups_note": "PikaPods can also keep its own backups of your server.",
        "spending_limit_step": None,
        "trial": None,
    }
    assert pod.memory is not None
    assert (pod.memory.limit_bytes, pod.memory.used_bytes) == (2 * gib, 600 * mib)

    # Railway (R1): its own pages and words. It runs no backups, and the owner installs new versions there.
    monkeypatch.setenv("ROW_BOT_HOSTED_BY", "railway")
    railway = system().hosted_by
    assert railway is not None and railway.model_dump() == {
        "id": "railway",
        "name": "Railway",
        "home_url": "https://railway.com/",
        "support_url": "https://station.railway.com/",
        "status_url": "https://status.railway.com/",
        "manage_url": "https://railway.com/dashboard",
        "unit": "service",
        "runs": "the server and billing",
        "applies_updates": False,
        "updates_help": "New versions install by themselves each night when automatic updates are on in Railway.",
        "settings_url": None,
        "usage_url": None,
        "backups_note": "Railway backs up your server only on its Pro plan. "
        "Download a backup from time to time to keep a copy somewhere else.",
        "spending_limit_step": "Set a spending limit in Railway",
        "trial": None,
    }
    monkeypatch.setenv("ROW_BOT_HOSTED_BY", "pikapods")

    # A host whose pages nobody confirmed: only its name and home, no link to guess.
    unconfirmed = dataclasses.replace(hosting.KNOWN_HOSTS["pikapods"], support_url=None, status_url=None,
                                      manage_url=None)
    with monkeypatch.context() as patch:
        patch.setattr(hosting, "KNOWN_HOSTS", {"pikapods": unconfirmed})
        bare = system().hosted_by
    assert bare is not None and (bare.support_url, bare.status_url, bare.manage_url) == (None, None, None)

    # A host Row-Bot doesn't know: no card, even on a server with a limit.
    monkeypatch.setenv("ROW_BOT_HOSTED_BY", "somewhere-else")
    assert system().hosted_by is None

    # No limit ("max"): the card has no memory row.
    monkeypatch.setenv("ROW_BOT_HOSTED_BY", "pikapods")
    _cgroup(cgroup, limit="max", current=900 * mib)
    unlimited = system()
    assert unlimited.hosted_by is not None and unlimited.memory is None


def test_memory_use_moving_on_a_server_does_not_make_a_save_stale(api, monkeypatch, tmp_path):
    # The working set changes all the time; it isn't a setting, so a change the person is making stays good.
    from row_bot import server_memory

    client, headers, data, _ = api
    cgroup = _cgroup(tmp_path / "cgroup", limit=str(2**31), current=2**29)
    monkeypatch.setattr(server_memory, "CGROUP_ROOT", cgroup)
    before = client.get(BASE, headers=headers).json()
    request = {"settings_revision": before["revision"], "page": "preferences", "field": "updates.channel",
               "value": "stable"}
    review = _review(client, headers, request)
    _cgroup(cgroup, limit=str(2**31), current=2**30)
    assert client.get(BASE, headers=headers).json()["system"]["memory"]["used_bytes"] == 2**30

    response = _execute(client, headers, request, review)

    assert response.status_code == 200, response.text
    assert json.loads((data / "update_config.json").read_text(encoding="utf-8"))["channel"] == "stable"


def test_start_from_defaults_works_while_row_bot_still_looks_around_after_a_start(api, monkeypatch):
    """The GitHub check ended, the trackers' store was made or a memory was saved after Settings was read, and the
    first press said "Settings changed after you opened them" (U81)."""
    from row_bot.application import settings_snapshot
    from row_bot.tools import registry

    client, headers, data, _ = api
    (data / "tracker" / "tracker.db").unlink(missing_ok=True)
    (data / "tracker").mkdir(exist_ok=True)
    (data / "tools_config.json").write_text('{"tools": {"mem', encoding="utf-8")
    monkeypatch.setattr(registry, "_config_unreadable", True, raising=False)
    monkeypatch.setattr(settings_snapshot, "_github_state", lambda: "configured_unchecked")
    before = client.get(BASE, headers=headers).json()
    assert before["tool_settings_unreadable"] is True

    monkeypatch.setattr(settings_snapshot, "_github_state", lambda: "connected")
    with sqlite3.connect(data / "tracker" / "tracker.db") as store:
        store.execute("CREATE TABLE trackers (id TEXT, name TEXT, type TEXT, unit TEXT, icon TEXT)")
        store.execute("CREATE TABLE entries (id TEXT, tracker_id TEXT, timestamp TEXT, value TEXT, notes TEXT)")
    with sqlite3.connect(data / "memory.db") as store:
        store.execute("DELETE FROM relations")
    after = client.get(BASE, headers=headers).json()

    assert after["accounts"]["github"]["authentication_state"] == "connected"
    assert after["tracker"]["availability"] == "available"
    assert after["knowledge"]["relations"] != before["knowledge"]["relations"]
    _review(client, headers, {"settings_revision": before["revision"], "page": "system",
                              "field": "tools.reset_unreadable", "value": True})


# Every part of the settings page that Row-Bot changes or finds out by itself. A new one belongs here and in
# settings_snapshot, or an ordinary switch is refused as stale whenever it moves (U81).
ROW_BOT_CHANGES_ITSELF = [
    # A document read or removed, its search files, the search model downloaded, the memory index brought up to date.
    "documents.indexed_documents", "documents.document_vectors", "documents.local_runtime", "documents.memory_index",
    # A memory saved from a chat.
    "knowledge.availability", "knowledge.entities", "knowledge.relations", "knowledge.entity_types",
    "knowledge.connected_components", "knowledge.largest_component", "knowledge.isolated_entities",
    "knowledge.status_counts",
    # Its article, and the vault's folder unplugged or back.
    "wiki.path_state", "wiki.articles", "wiki.conversations", "wiki.tidy",
    # An entry a chat logged.
    "tracker.availability", "tracker.items", "tracker.total_entries",
    # Checks that end after a start, background runs, and other devices.
    "accounts.github.authentication_state", "accounts.github.configured", "accounts.gmail.authentication_state",
    "accounts.x.authentication_state", "accounts.outlook_mail.authentication_state",
    "preferences.dream_cycle.last_run", "preferences.dream_cycle.last_summary",
    "preferences.updates.last_check", "preferences.updates.last_success",
    "learning.has_data", "plugins.availability", "plugins.total", "plugins.items",
    "system.mobile_access.active_devices", "system.mobile_access.active_sessions", "system.memory",
    "system.browser.runtime_state", "system.logging.directory_available", "system.workspace.exists",
    "system.computer_use.runtime_state", "system.computer_use.status_message", "system.computer_use.remediation",
    "system.computer_use.install_note", "system.computer_use.mac_permissions",
    "system.tunnel.runtime_state", "system.tunnel.active_count", "system.tunnel.last_error",
    "system.tunnel.main_app_url",
    # A voice download that ended, a language heard often, a Say to run phrase whose workflow went.
    "voice.local.whisper_installed", "voice.local.sensevoice_path_configured", "voice.tts.installed",
    "voice.language.notices", "voice.live_providers", "voice.say_to_run",
]


def _changed(sections: dict, path: str) -> dict:
    sections = copy.deepcopy(sections)
    *parents, name = path.split(".")
    target = sections
    for parent in parents:
        target = target[parent]
    target[name] = "another value" if target.get(name) is None else None
    return sections


def test_only_a_saved_setting_makes_the_page_stale(api, monkeypatch):
    from row_bot.application import settings_snapshot

    names = ("buddy", "voice", "system", "tracker", "knowledge", "wiki", "documents", "tools", "accounts",
             "utilities", "plugins", "preferences", "learning")
    now = settings_snapshot.read_settings_snapshot()
    sections = {name: now[name] for name in names}
    for name in names:
        monkeypatch.setattr(settings_snapshot, f"_{name}", lambda *_args, name=name: copy.deepcopy(shown[name]))

    def stale(path: str) -> bool:
        nonlocal shown
        shown = _changed(sections, path)
        return not settings_snapshot.same_revision(
            settings_snapshot.read_settings_snapshot()["revision"], now["revision"])

    shown = sections
    assert settings_snapshot.read_settings_snapshot()["revision"] == now["revision"]
    assert [path for path in ROW_BOT_CHANGES_ITSELF if stale(path)] == []
    # What the person saved, on this device or another, still does.
    saved = [f"{page}.{field}" for page, fields in settings_snapshot.SETTING_DEFAULTS.items() for field in fields]
    assert len(saved) > 40 and [path for path in saved if not stale(path)] == []


@pytest.mark.parametrize("happened", ["a document finished", "a new memory", "a tracker entry", "a Dream Cycle run"])
def test_a_switch_is_saved_after_something_finished_in_the_background(api, happened):
    client, headers, data, _ = api
    tracker = _seed_tracker(data)
    before = client.get(BASE, headers=headers).json()
    if happened == "a document finished":
        _write(data / "processed_files.json", ["synthetic-one.pdf", "synthetic-two.txt", "contract.pdf"])
    elif happened == "a new memory":
        with sqlite3.connect(data / "memory.db") as store:
            store.execute("INSERT INTO entities (id, entity_type, subject, created_at, updated_at)"
                          " VALUES ('d', 'fact', 'D', '2026-01-02', '2026-01-02')")
    elif happened == "a tracker entry":
        with sqlite3.connect(tracker) as store:
            store.execute("INSERT INTO entries VALUES ('entry-3', 'water', '2026-01-04T09:00:00', '1', NULL, 'x')")
    else:
        _write(data / "dream_journal.json", [{"timestamp": "2026-12-28T03:00:00", "summary": "Merged two."}])
    after = client.get(BASE, headers=headers).json()
    assert {name: after[name] for name in after if name != "revision"} != {
        name: before[name] for name in before if name != "revision"}
    # Deleting every tracker is still refused when it would take an entry the person never saw.
    delete = client.post(BASE + "/review", headers=headers, json={
        "settings_revision": before["revision"], "page": "tracker", "field": "delete_all", "value": True})
    assert delete.status_code == (409 if happened == "a tracker entry" else 200)
    request = {"settings_revision": before["revision"], "page": "learning", "field": "train_in_quiet_hours",
               "value": True}

    response = _execute(client, headers, request, _review(client, headers, request))

    assert response.status_code == 200, response.text
    assert response.json()["snapshot"]["learning"]["train_in_quiet_hours"] is True


def test_x_account_requires_saved_client_credentials_before_token_state(
    tmp_path, monkeypatch
):
    from row_bot.application import settings_snapshot

    _write(tmp_path / "x" / "token.json", {"access_token": "PRIVATE_SENTINEL"})
    credentials = {
        "X_CLIENT_ID": {
            "configured": False,
            "source": "none",
            "fingerprint": "",
        },
        "X_CLIENT_SECRET": {
            "configured": False,
            "source": "none",
            "fingerprint": "",
        },
        "GITHUB_TOKEN": {
            "configured": False,
            "source": "none",
            "fingerprint": "",
        },
    }
    monkeypatch.setattr(
        settings_snapshot, "_credential_status", lambda name: credentials[name]
    )

    result = settings_snapshot._accounts(tmp_path, {}, {}, {})

    assert result["x"]["configured"] is False
    assert result["x"]["authentication_state"] == "not_configured"


def test_account_snapshot_never_returns_google_credential_paths(tmp_path, monkeypatch):
    from row_bot.application import settings_snapshot

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "profile"))  # The person keeps the file elsewhere.
    private_path = tmp_path / "private" / "client-secret.json"
    private_path.parent.mkdir()
    private_path.write_text('{"installed": {"client_id": "fixture"}}', encoding="utf-8")
    credentials = {
        "GITHUB_TOKEN": {"configured": False, "source": "none", "fingerprint": ""},
        "X_CLIENT_ID": {"configured": False, "source": "none", "fingerprint": ""},
        "X_CLIENT_SECRET": {"configured": False, "source": "none", "fingerprint": ""},
    }
    monkeypatch.setattr(
        settings_snapshot, "_credential_status", lambda name: credentials[name]
    )

    result = settings_snapshot._accounts(
        tmp_path,
        {},
        {
            "gmail": {"credentials_path": str(private_path)},
            "calendar": {"credentials_path": str(private_path)},
        },
        {},
    )

    assert result["gmail"]["configured"] is True
    assert result["calendar"]["configured"] is True
    assert "credentials_path" not in result["gmail"]
    assert str(private_path) not in json.dumps(result)


def test_googles_other_products_have_switches_and_their_risky_actions_start_off(api):
    """G2: Drive, Docs, Sheets and Tasks come with Google's sign-in, each off until chosen; sharing, the bin and
    deleting are actions the person ticks themselves. Moving an event (gone in 5.6) is no longer offered."""
    import row_bot.tools.google_workspace_tool  # noqa: F401 -- registers them, as the app does at start
    from row_bot.tools import registry

    client, headers, data, _ = api
    _write(data / "tools_config.json",
           {"tool_configs": {"calendar": {"selected_operations": ["search_events", "move_calendar_event"]}}})
    before = client.get(BASE, headers=headers).json()
    accounts = before["accounts"]
    assert accounts["calendar"]["operations"] == ["search_events"]
    assert accounts["google_drive"]["operations"] == ["drive_search_files", "drive_read_file", "drive_create_file"]
    assert "tasks_delete" not in accounts["google_tasks"]["operations"]

    for field, value in (("google_drive.enabled", True),
                         ("google_drive.operations", ["drive_search_files", "drive_share_file"])):
        current = client.get(BASE, headers=headers).json()
        request = {"settings_revision": current["revision"], "page": "accounts", "field": field, "value": value}
        response = _execute(client, headers, request, _review(client, headers, request))
        assert response.status_code == 200, response.text
    after = response.json()["snapshot"]["accounts"]["google_drive"]
    assert (after["enabled"], after["operations"]) == (True, ["drive_search_files", "drive_share_file"])
    assert registry.get_tool("google_drive").get_config("selected_operations") == [
        "drive_search_files", "drive_share_file"]
    current = client.get(BASE, headers=headers).json()
    unknown = client.post(BASE + "/review", headers=headers, json={
        "settings_revision": current["revision"], "page": "accounts", "field": "calendar.operations",
        "value": ["move_calendar_event"]})
    assert unknown.status_code in {400, 409, 422}


def test_knowledge_component_analysis_fails_closed_above_bound(tmp_path, monkeypatch):
    from row_bot.application import settings_snapshot

    graph = sqlite3.connect(tmp_path / "memory.db")
    graph.execute("CREATE TABLE entities (id TEXT PRIMARY KEY, entity_type TEXT)")
    graph.execute("CREATE TABLE relations (source_id TEXT, target_id TEXT)")
    graph.executemany(
        "INSERT INTO entities VALUES (?, 'fact')",
        [(f"entity-{index}",) for index in range(6)],
    )
    graph.executemany(
        "INSERT INTO relations VALUES (?, ?)",
        [(f"entity-{index}", f"entity-{index + 1}") for index in range(5)],
    )
    graph.commit()
    graph.close()
    monkeypatch.setattr(settings_snapshot, "_MAX_GRAPH_COMPONENT_ENTITIES", 5)

    result = settings_snapshot._knowledge(tmp_path, {}, {})

    assert result == {
        "availability": "unavailable",
        "memory_available": False,
        "memory_enabled": None,
        "entities": 6,
        "relations": 5,
        "entity_types": [{"kind": "fact", "count": 6}],
        "connected_components": 0,
        "largest_component": 0,
        "isolated_entities": 0,
        "status_counts": {
            "active": 6,
            "needs_review": 0,
            "superseded": 0,
            "archived": 0,
        },
    }


def test_document_runtime_snapshot_is_passive_bounded_and_does_not_import_owners(
    tmp_path, monkeypatch
):
    from row_bot.application import settings_snapshot

    _write(tmp_path / "embedding_config.json", {"provider": "local"})
    _write(tmp_path / "processed_files.json", ["b.pdf", "a.txt", "a.txt"])
    _write(
        tmp_path / "document_index" / "manifest.json",
        {
            "version": 1,
            "documents": [{"document_id": "document", "generation": "one"}],
        },
    )
    _write(
        tmp_path
        / "document_index"
        / "documents"
        / "document"
        / "one"
        / "manifest.json",
        {
            "complete": True,
            "embedding": {
                "provider": "local",
                "model": "mixedbread-ai/mxbai-embed-large-v1",
                "dimension": 1024,
            },
        },
    )
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "model-cache"))
    monkeypatch.setitem(sys.modules, "row_bot.document_index", None)
    monkeypatch.setitem(sys.modules, "row_bot.embedding_providers", None)
    before = _tree(tmp_path)

    result = settings_snapshot._documents(tmp_path)

    assert result["indexed_documents"] == 2
    assert result["active_embedding"] == "Mixedbread Embed Large v1 (local)"
    assert result["document_vectors"]["state"] == "current"
    assert result["local_runtime"]["state"] == "missing"
    assert result["memory_index"]["state"] == "missing"
    assert _tree(tmp_path) == before

    monkeypatch.setattr(settings_snapshot, "_MAX_DOCUMENT_MARKERS", 1)
    assert settings_snapshot._documents(tmp_path)["indexed_documents"] is None


def test_searchable_documents_count_saved_records_not_only_the_old_marker_file(tmp_path):
    """B329: documents processed today live in the document records; the header read only the old marker file."""
    import sqlite3

    from row_bot.application import settings_snapshot

    _write(tmp_path / "processed_files.json", ["old.pdf", "report.pdf"])
    database = tmp_path / "document_ingestion" / "jobs.db"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE document_records (document_id TEXT, original_name TEXT)")
        connection.execute("CREATE TABLE document_removals (target TEXT, result TEXT)")
        connection.executemany("INSERT INTO document_records VALUES (?, ?)",
                               [("d1", "report.pdf"), ("d2", "minutes.pdf"), ("d3", "removed.pdf")])
        connection.execute("INSERT INTO document_removals VALUES ('d3', '{\"status\": \"complete\"}')")
    connection.close()
    before = _tree(tmp_path)

    # Two records still saved, plus the one old marker no record replaced.
    assert settings_snapshot._documents(tmp_path)["indexed_documents"] == 3
    assert _tree(tmp_path) == before


def test_review_save_receipt_and_retry_preserve_unrelated_values(api):
    client, headers, data, _ = api
    before = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": before["revision"],
        "page": "voice",
        "field": "runtime.captions_enabled",
        "value": True,
    }
    review = _review(client, headers, request)
    command_id = str(uuid4())
    response = _execute(client, headers, request, review, command_id)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["status"] == "completed"
    assert receipt["snapshot"]["voice"]["runtime"]["captions_enabled"] is True
    saved = json.loads((data / "voice_runtime_settings.json").read_text())
    assert saved["retained"] is True and saved["talk_model"] == "saved-talk"
    after = (data / "voice_runtime_settings.json").read_bytes()
    replay = _execute(client, headers, request, review, command_id)
    assert replay.status_code == 200 and replay.json() == receipt
    assert (data / "voice_runtime_settings.json").read_bytes() == after
    observed = client.get(BASE + "/commands/" + command_id, headers=headers)
    assert observed.status_code == 200 and observed.json() == receipt


def test_the_wake_word_is_off_until_turned_on_and_the_host_reads_the_saved_choice(api):
    from row_bot.voice.wake import wake_word_enabled

    client, headers, _, _ = api
    before = client.get(BASE, headers=headers).json()
    assert before["voice"]["runtime"]["wake_word"] is False and wake_word_enabled() is False
    request = {"settings_revision": before["revision"], "page": "voice",
               "field": "runtime.wake_word", "value": True}
    response = _execute(client, headers, request, _review(client, headers, request))
    assert response.status_code == 200, response.text
    assert response.json()["snapshot"]["voice"]["runtime"]["wake_word"] is True
    assert wake_word_enabled() is True


def test_secret_review_and_receipt_never_echo_plaintext(api):
    client, headers, _, secret_state = api
    before = client.get(BASE, headers=headers).json()
    secret = "synthetic-private-value"
    request = {
        "settings_revision": before["revision"],
        "page": "voice",
        "field": "openai_realtime_credential",
        "value": secret,
    }
    review_response = client.post(BASE + "/review", headers=headers, json=request)
    assert review_response.status_code == 200, review_response.text
    assert review_response.json()["secret"] is True
    assert secret not in review_response.text
    response = _execute(client, headers, request, review_response.json())
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    assert secret_state["OPENAI_API_KEY"] == secret
    assert secret not in response.text


def test_stale_or_unallowlisted_changes_are_rejected_without_writes(api):
    client, headers, data, _ = api
    before = client.get(BASE, headers=headers).json()
    unavailable = client.post(
        BASE + "/review",
        headers=headers,
        json={
            "settings_revision": before["revision"],
            "page": "tracker",
            "field": "delete_one",
            "value": True,
        },
    )
    assert unavailable.status_code == 409
    assert unavailable.json()["code"] == "settings_action_unavailable"
    request = {
        "settings_revision": before["revision"],
        "page": "preferences",
        "field": "window_mode",
        "value": "browser",
    }
    review = _review(client, headers, request)
    _write(data / "app_config.json", {"window_mode": "browser", "concurrent": True})
    retained = (data / "app_config.json").read_bytes()
    response = _execute(client, headers, request, review)
    assert response.status_code == 409
    assert response.json()["code"] == "settings_changed"
    assert (data / "app_config.json").read_bytes() == retained


def test_an_update_check_finishing_does_not_make_a_channel_switch_stale(api):
    # Settings › Updates checks by itself; its check time isn't a setting, so switching to Beta right
    # after a check still works.
    client, headers, data, _ = api
    _write(data / "update_config.json", {"channel": "stable", "last_check": "2026-10-29T23:10:00+00:00"})
    before = client.get(BASE, headers=headers).json()
    request = {"settings_revision": before["revision"], "page": "preferences", "field": "updates.channel",
               "value": "beta"}
    review = _review(client, headers, request)
    _write(data / "update_config.json", {"channel": "stable", "last_check": "2026-10-29T23:13:47+00:00",
                                         "last_success": "2026-10-29T23:13:47+00:00"})

    response = _execute(client, headers, request, review)

    assert response.status_code == 200, response.text
    assert json.loads((data / "update_config.json").read_text(encoding="utf-8"))["channel"] == "beta"


def _desktop_notices(monkeypatch) -> list[tuple[str, str]]:
    from row_bot import notifications

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(notifications, "_desktop_notify", lambda title, message: shown.append((title, message)))
    return shown


def test_desktop_notifications_switch_saves_and_turns_desktop_notices_off(api, monkeypatch):
    from row_bot import notifications

    client, headers, data, _ = api
    _write(data / "user_config.json", {"identity": {"name": "Synthetic"}})
    monkeypatch.delenv(notifications.DESKTOP_SWITCH, raising=False)
    shown = _desktop_notices(monkeypatch)
    before = client.get(BASE, headers=headers).json()
    assert before["preferences"]["desktop_notifications"] is True
    notifications.notify("Digest finished", "3 new items.")
    assert [title for title, _ in shown] == ["Digest finished"]

    request = {"settings_revision": before["revision"], "page": "preferences", "field": "desktop_notifications",
               "value": False}
    response = _execute(client, headers, request, _review(client, headers, request))

    assert response.status_code == 200, response.text
    assert response.json()["snapshot"]["preferences"]["desktop_notifications"] is False
    assert client.get(BASE, headers=headers).json()["preferences"]["desktop_notifications"] is False
    saved = json.loads((data / "user_config.json").read_text(encoding="utf-8"))
    assert saved == {"identity": {"name": "Synthetic"}, "desktop_notifications": False}
    notifications.notify("Digest finished", "3 new items.")
    notifications.desktop_alert("Meeting in 5 minutes", "Design review.")
    assert len(shown) == 1


def test_the_environment_still_turns_desktop_notices_off_with_the_switch_on(api, monkeypatch):
    from row_bot import notifications

    _client, _headers, data, _ = api
    _write(data / "user_config.json", {"desktop_notifications": True})
    shown = _desktop_notices(monkeypatch)
    monkeypatch.setenv(notifications.DESKTOP_SWITCH, "off")

    notifications.notify("Digest finished", "3 new items.")
    notifications.desktop_alert("Meeting in 5 minutes", "Design review.")

    assert shown == []


def test_tracker_delete_all_review_is_passive_and_describes_exact_scope(api):
    client, headers, data, _ = api
    _seed_tracker(data)
    snapshot = client.get(BASE, headers=headers).json()
    before = _tree(data)

    review = _review(
        client,
        headers,
        {
            "settings_revision": snapshot["revision"],
            "page": "tracker",
            "field": "delete_all",
            "value": True,
        },
    )

    assert review["value_summary"] == (
        "Delete all tracker data, including every tracker and entry. "
        "This cannot be undone."
    )
    assert review["secret"] is False
    assert _tree(data) == before


def test_workspace_folder_uses_ephemeral_local_owner_grant_without_path_input(api):
    client, headers, data, _ = api
    picked = client.post("/api/v1/resources/folder-selection", headers=headers)
    assert picked.status_code == 200, picked.text
    grant = picked.json()
    assert grant["status"] == "selected"
    assert "selected-workspace" in grant["name"]
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "system",
        "field": "workspace.folder_grant",
        "value": grant["grant_id"],
    }
    review = _review(client, headers, request)
    assert "selected local folder" in review["value_summary"]
    assert str(data) not in json.dumps(review)

    result = _execute(client, headers, request, review)

    assert result.status_code == 200, result.text
    body = result.json()
    assert body["status"] == "completed"
    assert body["snapshot"]["system"]["workspace"] == {
        "label": "selected-workspace",
        "configured": True,
        "exists": True,
        "in_use": "selected-workspace",
    }
    assert str(data / "selected-workspace") not in result.text
    saved = json.loads((data / "tools_config.json").read_text(encoding="utf-8"))
    assert saved["tool_configs"]["filesystem"]["workspace_root"] == str(
        data / "selected-workspace"
    )


@pytest.mark.parametrize(
    ("field", "summary"),
    [
        ("tts.install", "Download and install Kokoro speech output locally"),
        ("sensevoice.install", "Download and install SenseVoice Small locally"),
        (
            "tts.remove",
            "Delete Row-Bot's copy of the Kokoro read-aloud voices; you can download them again later",
        ),
        (
            "whisper.remove",
            "Delete Row-Bot's copies of the Whisper speech models; you can download one again later",
        ),
        (
            "sensevoice.remove",
            "Delete Row-Bot's copy of SenseVoice Small; you can download it again later",
        ),
    ],
)
def test_voice_actions_are_passive_during_review_and_execute_once(
    api, monkeypatch, field, summary
):
    from row_bot.application import settings_commands

    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    before = _tree(data)
    request = {
        "settings_revision": snapshot["revision"],
        "page": "voice",
        "field": field,
        "value": True,
    }
    review = _review(client, headers, request)
    assert review["value_summary"] == summary
    assert _tree(data) == before

    calls = []
    monkeypatch.setattr(settings_commands, "_run_voice_action", calls.append)
    command_id = str(uuid4())
    result = _execute(client, headers, request, review, command_id)

    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    assert calls == [field]
    assert (
        _execute(client, headers, request, review, command_id).json() == result.json()
    )
    assert calls == [field]
    assert (
        _execute(client, headers, request, review, command_id).json() == result.json()
    )
    assert calls == [field]


def test_a_failed_download_is_reported_as_failed_not_unconfirmed(api, monkeypatch):
    """A download that fails says so (B377), instead of "Row-Bot couldn't confirm that"."""
    from row_bot.application import settings_commands

    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "voice",
        "field": "whisper.install",
        "value": True,
    }
    review = _review(client, headers, request)

    def fail(_field):
        raise TimeoutError("source_timeout")

    monkeypatch.setattr(settings_commands, "_run_voice_action", fail)
    command_id = str(uuid4())
    result = _execute(client, headers, request, review, command_id)

    assert result.status_code == 200, result.text
    body = result.json()
    assert body["status"] == "rejected" and body["code"] == "settings_action_failed"
    assert body["action_result"]["message"] == "The speech model couldn't be downloaded."
    assert "try again" in body["action_result"]["remediation"]
    receipt = client.get(BASE + "/commands/" + command_id, headers=headers)
    assert receipt.status_code == 200 and receipt.json() == body


def test_a_search_model_download_that_stopped_says_why_and_that_download_again_carries_on(api, monkeypatch):
    """Not "couldn't be downloaded. Check your connection": the disk was full, and the files it has are kept."""
    import errno

    from row_bot import embedding_providers

    client, headers, _data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "documents",
        "field": "local_model.download",
        "value": True,
    }
    review = _review(client, headers, request)

    def full(*_args, **_kwargs):
        raise RuntimeError("snapshot_download failed") from OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(embedding_providers, "download_local_embedding_model", full)
    result = _execute(client, headers, request, review, str(uuid4()))

    assert result.status_code == 200, result.text
    body = result.json()
    assert body["status"] == "rejected" and body["code"] == "settings_action_failed"
    assert body["action_result"]["message"] == "The search model couldn't be downloaded: the disk is full."
    assert body["action_result"]["remediation"] == (
        "Free some space, then press Download again: what's already downloaded is kept.")


def test_settings_says_what_the_search_model_needs_beside_its_own_buttons(api, monkeypatch):
    """Home and a chat name the page with Download and Repair; on that page the row has them."""
    from row_bot.application import settings_snapshot
    from row_bot.data_paths import get_row_bot_data_dir

    client, headers = api[0], api[1]
    didnt_load = settings_snapshot._INDEX_FAILURE_WORDS["local_model_failed"]
    for detail, in_place in (
        (settings_snapshot.MODEL_GONE, " any more. Download it again. Memories are still saved"),
        (settings_snapshot.MODEL_NOT_YET, " yet. Download it. Memories are still saved"),
        (settings_snapshot.MODEL_PARTLY_DOWNLOADED, " downloaded. Download finishes it. Memories are still saved"),
        (didnt_load, " didn't load. Repair it, then Rebuild."),
    ):
        monkeypatch.setattr(settings_snapshot, "memory_index_status",
                            lambda _path, *, model=None, detail=detail: {"state": "missing", "detail": detail})
        shown = client.get(BASE, headers=headers).json()["documents"]["memory_index"]["detail"]
        assert in_place in shown and "Settings ›" not in shown
        elsewhere = settings_snapshot.memory_index_for(get_row_bot_data_dir())["detail"]
        assert f" in {settings_snapshot.SEARCH_MODEL_PLACE}" in elsewhere


def test_set_up_voice_reviews_what_it_downloads_and_runs_once(api, monkeypatch):
    """Set up voice (5.5.1): one reviewed action for what Talk, Dictate and spoken replies still need."""
    from row_bot.application import settings_commands
    from row_bot.voice import setup as voice_setup

    client, headers, data, _ = api
    monkeypatch.setattr(voice_setup, "missing", lambda: [
        voice_setup.Part("whisper", "Whisper small speech model", "about 486 MB", "Hugging Face", "Talk and Dictate")])
    snapshot = client.get(BASE, headers=headers).json()
    before = _tree(data)
    request = {"settings_revision": snapshot["revision"], "page": "voice", "field": "setup", "value": True}

    review = _review(client, headers, request)

    assert review["value_summary"] == ("Download Whisper small speech model (about 486 MB, from Hugging Face) "
                                       "for Talk and Dictate, on this computer")
    assert _tree(data) == before
    calls = []
    monkeypatch.setattr(settings_commands, "_run_voice_action", calls.append)
    command_id = str(uuid4())
    result = _execute(client, headers, request, review, command_id)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed" and calls == ["setup"]
    assert _execute(client, headers, request, review, command_id).json() == result.json()
    assert calls == ["setup"]


def test_set_up_voice_says_what_it_installed(api, monkeypatch):
    """Settings' Set up voice card shows the receipt's message as it is: what was installed, in words."""
    from row_bot.voice import setup as voice_setup

    client, headers, _data, _ = api
    monkeypatch.setattr(voice_setup, "missing", lambda: [
        voice_setup.Part("whisper", "Whisper small speech model", "about 486 MB", "Hugging Face", "Talk and Dictate"),
        voice_setup.Part("kokoro", "Kokoro voice", "about 337 MB", "GitHub", "spoken replies")])
    monkeypatch.setattr(voice_setup, "run", lambda: ["Whisper small speech model downloaded.",
                                                     "Kokoro voice downloaded."])
    snapshot = client.get(BASE, headers=headers).json()
    request = {"settings_revision": snapshot["revision"], "page": "voice", "field": "setup", "value": True}

    result = _execute(client, headers, request, _review(client, headers, request), str(uuid4()))

    assert result.status_code == 200, result.text
    assert result.json()["action_result"] == {
        "code": "installed", "message": "Whisper small speech model downloaded. Kokoro voice downloaded.",
        "remediation": ""}


def test_voice_test_is_no_longer_a_settings_action_on_the_host(api, monkeypatch):
    """Test voice plays in the browser (/settings/voice/speech-test) instead."""
    from row_bot.application import settings_commands

    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    calls = []
    monkeypatch.setattr(settings_commands, "_run_voice_action", calls.append)
    refused = client.post(BASE + "/review", headers=headers, json={
        "settings_revision": snapshot["revision"], "page": "voice", "field": "tts.test", "value": True})
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "settings_action_unavailable"
    assert not calls


@pytest.mark.parametrize(("field", "value"), [
    ("runtime.talk_auto_start", True),
    ("runtime.realtime_fallback_to_local", False),
    ("runtime.speech_output_voice", "af_bella"),
    ("tts.enabled", True),
    ("tts.auto_speak", False),
])
def test_removed_voice_settings_are_neither_shown_nor_saved(api, field, value):
    """Nothing read these: Talk never auto-started or fell back, Kokoro's voice is tts.voice, and Read aloud
    is a button on each reply, not a switch."""
    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    voice = snapshot["voice"]
    assert set(voice["runtime"]).isdisjoint({"talk_auto_start", "realtime_fallback_to_local", "speech_output_voice"})
    assert set(voice["tts"]) == {"installed", "voice", "speed", "language_voices"}
    assert field not in snapshot["defaults"]["voice"]
    before = _tree(data)
    refused = client.post(BASE + "/review", headers=headers, json={
        "settings_revision": snapshot["revision"], "page": "voice", "field": field, "value": value})
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "settings_action_unavailable"
    assert _tree(data) == before


@pytest.mark.parametrize(
    "field",
    [
        "browser.install",
        "computer_use.install",
        "computer_use.test",
        "computer_use.use_managed_runtime",
        "tunnel.check",
        "tunnel.start_main",
        "tunnel.stop_main",
        "logging.open",
    ],
)
def test_system_actions_are_reviewed_passive_and_execute_once(api, monkeypatch, field):
    from row_bot.application import settings_commands

    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    before = _tree(data)
    request = {
        "settings_revision": snapshot["revision"],
        "page": "system",
        "field": field,
        "value": True,
    }
    review = _review(client, headers, request)
    assert _tree(data) == before
    calls = []
    monkeypatch.setattr(settings_commands, "_run_system_action", calls.append)
    command_id = str(uuid4())

    result = _execute(client, headers, request, review, command_id)

    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    assert calls == [field]


def test_computer_use_install_note_and_check_are_explicit_and_recoverable(
    api, monkeypatch
):
    from row_bot.computer_use import readiness

    client, headers, data, _ = api
    calls = []

    def check():
        calls.append("check")
        return readiness.CuaReadiness(
            readiness.ReadinessCode.PERMISSION_MISSING,
            "Cua Driver diagnostics need attention.",
            remediation="Grant the required screen and control permissions, then check again.",
        )

    monkeypatch.setattr(readiness, "run_cua_diagnostics", check)
    snapshot = client.get(BASE, headers=headers).json()
    # No notice to accept (S12): one plain line next to Install says Cua's telemetry is off.
    assert "telemetry and update check off" in snapshot["system"]["computer_use"]["install_note"]
    assert "disclosure_acknowledged" not in snapshot["system"]["computer_use"]
    assert snapshot["system"]["computer_use"]["runtime_state"] == "disabled"
    # Left out, not null: a page left open by 5.5.1 refuses a field it doesn't know.
    assert "mac_permissions" not in snapshot["system"]["computer_use"]
    assert calls == []
    assert not (data / "computer_use_settings.json").exists()

    check = {
        "settings_revision": snapshot["revision"],
        "page": "system",
        "field": "computer_use.check",
        "value": True,
    }
    reviewed_check = _review(client, headers, check)
    assert calls == []
    command_id = str(uuid4())
    first = _execute(client, headers, check, reviewed_check, command_id)
    assert first.status_code == 200, first.text
    assert first.json()["action_result"]["code"] == "permission_missing"
    assert "Grant the required" in first.json()["action_result"]["remediation"]
    assert calls == ["check"]
    assert (
        _execute(client, headers, check, reviewed_check, command_id).json()
        == first.json()
    )
    assert calls == ["check"]


@pytest.mark.parametrize(("field", "tool"), [("computer_use.check", "run_cua_diagnostics"),
                                           ("computer_use.test", "test_local_computer_use")])
def test_a_failed_cua_check_says_so_and_logs_why_without_the_user_name(api, monkeypatch, caplog, field, tool):
    """Check setup failing said "Row-Bot couldn't confirm that" and logged nothing (R23): it now says it couldn't
    check Cua Driver, and one log line names the exception, the home folder shown as ~, with no traceback."""
    import logging
    from pathlib import Path

    from row_bot.computer_use import readiness

    client, headers, _data, _ = api
    home = Path.home()
    held = home / "AppData" / "Local" / "row-bot" / "cua-driver.exe"

    def fail():
        raise PermissionError(13, "Access is denied", str(held))

    monkeypatch.setattr(readiness, "run_cua_diagnostics", fail)
    monkeypatch.setattr(readiness, "test_local_computer_use", fail)
    snapshot = client.get(BASE, headers=headers).json()
    request = {"settings_revision": snapshot["revision"], "page": "system", "field": field, "value": True}
    review = _review(client, headers, request)
    caplog.set_level(logging.WARNING, logger="row_bot.application.settings_commands")

    body = _execute(client, headers, request, review, str(uuid4())).json()

    assert body["status"] == "rejected" and body["code"] == "settings_action_failed"
    assert body["action_result"]["message"] == "Row-Bot couldn't check Cua Driver."
    # A check on this computer: nothing about the connection.
    assert body["action_result"]["remediation"] == "Try again. Settings › System › Logs says why."
    [line] = [record for record in caplog.records if record.name == "row_bot.application.settings_commands"]
    shown = line.getMessage()
    assert shown.startswith(f"Settings action system.{field} failed: PermissionError: [Errno 13] Access is denied")
    assert "cua-driver.exe" in shown and str(home) not in shown and home.name not in shown
    assert line.exc_info is None


@pytest.mark.parametrize("field", ["vectors.rebuild", "memory_index.rebuild"])
def test_a_rebuild_refused_by_the_search_model_says_why_and_how_to_fix_it(api, monkeypatch, field):
    """T34: with a refused key, Rebuild said "Row-Bot couldn't confirm that" and left it at that."""
    from row_bot import documents, knowledge_graph
    from row_bot.embedding_providers import SearchModelError

    client, headers, _data, _ = api

    def refused(**_kwargs):
        raise SearchModelError("search_key_refused", "openai")

    monkeypatch.setattr(documents, "rebuild_vector_store_from_vault", refused)
    monkeypatch.setattr(knowledge_graph, "rebuild_index", refused)
    request = {"settings_revision": client.get(BASE, headers=headers).json()["revision"], "page": "documents",
               "field": field, "value": True}
    body = _execute(client, headers, request, _review(client, headers, request), str(uuid4())).json()
    assert body["status"] == "rejected"
    assert body["action_result"] == {"code": "failed", "message": "OpenAI refused the API key saved in Row-Bot.",
                                     "remediation": "Check it in Settings › Models, or save a new one."}


def test_a_rebuild_with_no_documents_says_so_and_is_no_fault(api, monkeypatch):
    from row_bot import documents

    client, headers, _data, _ = api
    monkeypatch.setattr(documents, "rebuild_vector_store_from_vault", lambda: 0)
    request = {"settings_revision": client.get(BASE, headers=headers).json()["revision"], "page": "documents",
               "field": "vectors.rebuild", "value": True}
    body = _execute(client, headers, request, _review(client, headers, request), str(uuid4())).json()
    assert body["status"] == "completed"
    assert body["action_result"]["message"] == "There are no documents to index."


def test_a_refused_rebuild_says_why_and_what_to_do(api, monkeypatch):
    from row_bot import documents

    client, headers, _data, _ = api

    def refused():
        raise documents.DocumentRebuildRefused(["Lease.pdf"])

    monkeypatch.setattr(documents, "rebuild_vector_store_from_vault", refused)
    request = {"settings_revision": client.get(BASE, headers=headers).json()["revision"], "page": "documents",
               "field": "vectors.rebuild", "value": True}
    body = _execute(client, headers, request, _review(client, headers, request), str(uuid4())).json()
    assert body["status"] == "rejected"
    assert body["action_result"] == {
        "code": "failed",
        "message": "Row-Bot has no readable copy of “Lease.pdf”, so search was left as it was.",
        "remediation": "Remove it in Knowledge › Documents, then rebuild. If you still have the file, add it again."}


def test_system_cua_override_is_reviewed_and_redacts_its_path(api, monkeypatch):
    from row_bot.computer_use import readiness

    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "system",
        "field": "computer_use.system_binary_verify",
        "value": str(data / "synthetic-cua-binary"),
    }
    before = _tree(data)
    review = _review(client, headers, request)
    assert request["value"] not in str(review)
    assert _tree(data) == before

    calls = []

    def fake_verify():
        calls.append("verify")
        return readiness.CuaReadiness(
            readiness.ReadinessCode.VERSION_MISMATCH,
            "System Cua is outside the reviewed version pin.",
            remediation="Use the reviewed version.",
        )

    monkeypatch.setattr(readiness, "verify_system_cua", fake_verify)
    command_id = str(uuid4())
    result = _execute(client, headers, request, review, command_id)
    assert result.status_code == 200, result.text
    assert result.json()["action_result"]["code"] == "version_mismatch"
    assert request["value"] not in result.text
    assert calls == ["verify"]
    assert (
        _execute(client, headers, request, review, command_id).json() == result.json()
    )
    assert calls == ["verify"]


def test_managed_cua_removal_is_explicit_and_deduplicated(api, monkeypatch):
    from row_bot.computer_use import readiness

    client, headers, data, _ = api
    calls = []
    monkeypatch.setattr(
        readiness, "uninstall_cua_runtime", lambda: calls.append("remove") or True
    )
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "system",
        "field": "computer_use.remove",
        "value": True,
    }
    before = _tree(data)
    review = _review(client, headers, request)
    assert "Remove" in review["value_summary"]
    assert calls == [] and _tree(data) == before
    command_id = str(uuid4())
    result = _execute(client, headers, request, review, command_id)
    assert result.status_code == 200, result.text
    assert result.json()["action_result"]["code"] == "removed"
    assert result.json()["snapshot"]["system"]["computer_use"]["enabled"] is False
    assert calls == ["remove"]
    assert (
        _execute(client, headers, request, review, command_id).json() == result.json()
    )
    assert calls == ["remove"]


def test_macos_privacy_actions_open_only_fixed_local_panes(monkeypatch):
    import platform
    import subprocess
    from row_bot.application.settings_commands import (
        SettingsCommandError,
        _run_system_action,
    )
    from row_bot.computer_use import mac_grants

    opened = []

    def _open(argv, **_kwargs):
        opened.append(argv[1])
        # A macOS whose pane link doesn't open: Privacy & Security itself opens instead.
        return subprocess.CompletedProcess(argv, 1 if argv[1].endswith("ScreenCapture") else 0)

    monkeypatch.setattr(subprocess, "run", _open)
    # Already asked once: asking again opens the permission's own pane.
    monkeypatch.setattr(mac_grants, "asked", lambda: mac_grants.GRANTS)
    monkeypatch.setattr(mac_grants, "_prompt_accessibility", lambda: None)
    monkeypatch.setattr(mac_grants, "_prompt_screen_recording", lambda: None)
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    with pytest.raises(SettingsCommandError, match="settings_action_unavailable"):
        _run_system_action("computer_use.ask_accessibility")
    assert opened == []
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    result = _run_system_action("computer_use.ask_accessibility")
    assert result["code"] == "opened"
    _run_system_action("computer_use.ask_screen_recording")
    assert opened == [
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
        "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
        "x-apple.systempreferences:com.apple.preference.security",
    ]
    # Neither opens: the action says it couldn't, nothing half-done.
    monkeypatch.setattr(subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 1))
    with pytest.raises(SettingsCommandError, match="settings_action_unavailable"):
        _run_system_action("computer_use.ask_screen_recording")


def test_reviewed_main_tunnel_persists_restart_choice_and_reports_webhook_url(
    api, monkeypatch
):
    from row_bot.tunnel import tunnel_manager

    client, headers, data, _ = api
    active: dict[int, str] = {}
    opened: list[int] = []
    closed: list[int] = []

    def start(port: int, *, label: str) -> str:
        assert label == "main_app"
        opened.append(port)
        active[port] = "https://synthetic.ngrok.example"
        return active[port]

    def stop(port: int) -> None:
        closed.append(port)
        active.pop(port, None)

    monkeypatch.setattr(tunnel_manager, "get_url", active.get)
    monkeypatch.setattr(tunnel_manager, "start_tunnel", start)
    monkeypatch.setattr(tunnel_manager, "stop_tunnel", stop)
    before = _tree(data)
    initial = client.get(BASE, headers=headers).json()
    assert initial["system"]["tunnel"]["main_app_enabled"] is False
    assert initial["system"]["tunnel"]["main_app_url"] is None
    assert _tree(data) == before

    request = {
        "settings_revision": initial["revision"],
        "page": "system",
        "field": "tunnel.start_main",
        "value": True,
    }
    review = _review(client, headers, request)
    assert _tree(data) == before
    identity = str(uuid4())
    response = _execute(client, headers, request, review, identity)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    tunnel = response.json()["snapshot"]["system"]["tunnel"]
    assert tunnel["main_app_enabled"] is True
    assert tunnel["main_app_url"] == "https://synthetic.ngrok.example"
    assert (
        json.loads((data / "channels_config.json").read_text())["tunnel"][
            "tunnel_main_app"
        ]
        is True
    )
    assert (
        _execute(client, headers, request, review, identity).json() == response.json()
    )
    assert len(opened) == 1

    request = {
        **request,
        "settings_revision": response.json()["snapshot"]["revision"],
        "field": "tunnel.stop_main",
    }
    review = _review(client, headers, request)
    response = _execute(client, headers, request, review)
    assert response.status_code == 200, response.text
    assert response.json()["snapshot"]["system"]["tunnel"]["main_app_enabled"] is False
    assert response.json()["snapshot"]["system"]["tunnel"]["main_app_url"] is None
    assert (
        json.loads((data / "channels_config.json").read_text())["tunnel"][
            "tunnel_main_app"
        ]
        is False
    )
    assert len(closed) == 1


def test_snapshot_reports_the_tunnel_failure_instead_of_not_checked(api, monkeypatch):
    from row_bot.tunnel import tunnel_manager

    client, headers, data, _ = api
    failure = "ngrok refused a new tunnel: your ngrok account already has as many agents running as it allows."
    monkeypatch.setattr(
        tunnel_manager,
        "runtime_state",
        lambda: {"runtime_state": "failed", "active_count": 0, "last_error": failure},
    )
    before = _tree(data)

    tunnel = client.get(BASE, headers=headers).json()["system"]["tunnel"]

    assert tunnel["runtime_state"] == "failed"
    assert tunnel["active_count"] == 0
    assert tunnel["last_error"] == failure
    assert _tree(data) == before


def test_failed_main_tunnel_start_does_not_save_restart_choice(api, monkeypatch):
    from row_bot.tunnel import tunnel_manager

    client, headers, data, _ = api
    monkeypatch.setattr(tunnel_manager, "get_url", lambda port: None)
    monkeypatch.setattr(
        tunnel_manager,
        "start_tunnel",
        lambda port, *, label: (_ for _ in ()).throw(RuntimeError("synthetic failure")),
    )
    before = _tree(data)
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "system",
        "field": "tunnel.start_main",
        "value": True,
    }
    review = _review(client, headers, request)
    result = _execute(client, headers, request, review)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "partial"
    assert _tree(data) == before


@pytest.mark.parametrize("already_active", [False, True])
def test_main_tunnel_save_failure_closes_only_newly_opened_tunnel(
    api, monkeypatch, already_active
):
    from row_bot.application import settings_commands
    from row_bot.app_port import get_app_port
    from row_bot.tunnel import tunnel_manager

    client, headers, data, _ = api
    active: dict[int, str] = {}
    if already_active:
        active[get_app_port()] = "https://synthetic.ngrok.example"
    closed: list[int] = []
    monkeypatch.setattr(tunnel_manager, "get_url", active.get)

    def start(port: int, *, label: str) -> str:
        active[port] = "https://synthetic.ngrok.example"
        return active[port]

    def stop(port: int) -> None:
        closed.append(port)
        active.pop(port, None)

    monkeypatch.setattr(tunnel_manager, "start_tunnel", start)
    monkeypatch.setattr(tunnel_manager, "stop_tunnel", stop)
    monkeypatch.setattr(
        settings_commands,
        "_write_json_setting",
        lambda *args: (_ for _ in ()).throw(OSError("synthetic save failure")),
    )
    before = _tree(data)
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "system",
        "field": "tunnel.start_main",
        "value": True,
    }
    review = _review(client, headers, request)
    command_id = str(uuid4())
    result = _execute(client, headers, request, review, command_id)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "partial"
    assert result.json()["code"] == "settings_save_unconfirmed"
    assert bool(closed) is not already_active
    assert bool(active) is already_active
    assert _tree(data) == before
    # Nothing runs it any more, so asking again is a final answer: its page stops waiting.
    receipt = client.get(BASE + "/commands/" + command_id, headers=headers)
    assert (receipt.status_code, receipt.json()["code"]) == (409, "operation_cut_short")


def _remote_system(tmp_path, monkeypatch):
    from row_bot.tunnel import tunnel_manager

    data = tmp_path / "remote-tunnel"
    data.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    _write(data / "channels_config.json", {"tunnel": {"tunnel_main_app": [True]}})
    monkeypatch.setattr(
        tunnel_manager, "get_url", lambda port: "https://synthetic.ngrok.example"
    )


def _remote_command(remote, headers, handshake, request):
    command_id = str(uuid4())
    return remote.post(
        BASE + "/commands",
        headers={**headers, "Idempotency-Key": command_id},
        json={
            "command_id": command_id,
            "client_session_id": handshake["client_session_id"],
            "type": "settings.update",
            "payload": {**request, "action_digest": "a" * 64, "review_id": "b" * 64},
        },
    )


@pytest.mark.parametrize(
    "field",
    ["tunnel.start_main", "computer_use.check"],
)
def test_every_signed_in_device_sees_the_public_link_and_reviews_system_actions(
    tmp_path, monkeypatch, field
):
    """One owner: a paired phone or a server session has the same Settings."""
    from tests.subsystem.client_protocol.test_protocol_security import client_app

    _remote_system(tmp_path, monkeypatch)
    local, _, _ = client_app()
    remote, _, active = client_app(remote=True)
    with local, remote:
        _, local_headers = bootstrap(local)
        _, remote_headers = bootstrap(remote)
        local_response = local.get(BASE, headers=local_headers)
        remote_response = remote.get(BASE, headers=remote_headers)
        assert local_response.status_code == remote_response.status_code == 200
        local_system = local_response.json()["system"]
        remote_system = remote_response.json()["system"]
        assert local_system["tunnel"] == remote_system["tunnel"]
        assert remote_system["tunnel"]["main_app_url"] == "https://synthetic.ngrok.example"
        assert remote_system["tunnel"]["main_app_enabled"] is True
        request = {
            "settings_revision": remote_response.json()["revision"],
            "page": "system",
            "field": field,
            "value": True,
        }
        review = remote.post(BASE + "/review", headers=remote_headers, json=request)
        assert review.status_code == 200, review.text
        assert review.json()["field"] == field
        active["value"] = False
        assert remote.post(BASE + "/review", headers=remote_headers, json=request).status_code == 401


@pytest.mark.parametrize(
    "field",
    ["computer_use.test", "computer_use.ask_accessibility", "computer_use.ask_screen_recording"],
)
def test_computer_use_screen_actions_stay_with_the_desktop_app_on_this_computer(
    tmp_path, monkeypatch, field
):
    """Testing opens Calculator, and the other two raise macOS's own prompts, on
    this computer's own screen: a capability of the desktop app here."""
    from tests.subsystem.client_protocol.test_protocol_security import client_app

    _remote_system(tmp_path, monkeypatch)
    local, _, _ = client_app()
    remote, _, _ = client_app(remote=True)
    with local, remote:
        _, local_headers = bootstrap(local)
        remote_handshake, remote_headers = bootstrap(remote)
        local_snapshot = local.get(BASE, headers=local_headers).json()
        remote_snapshot = remote.get(BASE, headers=remote_headers).json()
        assert local_snapshot["system"]["computer_use"]["screen_actions_available"] is True
        assert remote_snapshot["system"]["computer_use"]["screen_actions_available"] is False
        request = {
            "settings_revision": remote_snapshot["revision"],
            "page": "system",
            "field": field,
            "value": True,
        }
        review = remote.post(BASE + "/review", headers=remote_headers, json=request)
        assert review.status_code == 409 and review.json()["code"] == "desktop_only"
        command = _remote_command(remote, remote_headers, remote_handshake, request)
        assert command.status_code == 409 and command.json()["code"] == "desktop_only"


@pytest.mark.parametrize(
    "field",
    [
        "vectors.rebuild",
        "memory_index.rebuild",
        "local_model.retry",
        "local_model.download",
        "local_model.repair",
    ],
)
def test_document_maintenance_actions_are_reviewed_passive_and_execute_once(
    api, monkeypatch, field
):
    from row_bot.application import settings_commands

    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    before = _tree(data)
    request = {
        "settings_revision": snapshot["revision"],
        "page": "documents",
        "field": field,
        "value": True,
    }
    review = _review(client, headers, request)
    assert _tree(data) == before
    calls = []
    monkeypatch.setattr(
        settings_commands,
        "_run_documents_action",
        lambda action, root: calls.append((action, root)),
    )
    command_id = str(uuid4())

    result = _execute(client, headers, request, review, command_id)

    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    assert calls == [(field, data.absolute())]
    assert (
        _execute(client, headers, request, review, command_id).json() == result.json()
    )
    assert calls == [(field, data.absolute())]


def test_tracker_delete_all_is_atomic_and_replays_durable_receipt(api):
    client, headers, data, _ = api
    path = _seed_tracker(data)
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "tracker",
        "field": "delete_all",
        "value": True,
    }
    review = _review(client, headers, request)
    command_id = str(uuid4())

    response = _execute(client, headers, request, review, command_id)

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "completed"
    assert result["snapshot"]["tracker"]["items"] == []
    assert result["snapshot"]["tracker"]["total_entries"] == 0
    connection = sqlite3.connect(path)
    assert connection.execute("SELECT COUNT(*) FROM trackers").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
    connection.close()
    receipt = client.get(BASE + "/commands/" + command_id, headers=headers)
    assert receipt.status_code == 200 and receipt.json() == result
    assert _execute(client, headers, request, review, command_id).json() == result


def test_tracker_delete_all_rejects_stale_review_without_deleting(api):
    client, headers, data, _ = api
    path = _seed_tracker(data)
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "tracker",
        "field": "delete_all",
        "value": True,
    }
    review = _review(client, headers, request)
    connection = sqlite3.connect(path)
    connection.execute(
        "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?)",
        (
            "entry-concurrent",
            "water",
            "2026-01-04T09:00:00",
            "1",
            None,
            "2026-01-04",
        ),
    )
    connection.commit()
    connection.close()

    response = _execute(client, headers, request, review)

    assert response.status_code == 409
    assert response.json()["code"] == "settings_changed"
    connection = sqlite3.connect(path)
    assert connection.execute("SELECT COUNT(*) FROM trackers").fetchone()[0] == 2
    assert connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 3
    connection.close()


def test_tracker_delete_all_uncertain_outcome_is_not_replayed(api, monkeypatch):
    from row_bot.application import settings_commands

    client, headers, data, _ = api
    path = _seed_tracker(data)
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "tracker",
        "field": "delete_all",
        "value": True,
    }
    review = _review(client, headers, request)
    command_id = str(uuid4())
    original = settings_commands._clear_tracker_data
    calls = 0

    def lose_confirmation(root, settings_revision, *, validate):
        nonlocal calls
        calls += 1
        original(root, settings_revision, validate=validate)
        raise RuntimeError("synthetic transport loss after commit")

    monkeypatch.setattr(settings_commands, "_clear_tracker_data", lose_confirmation)

    result = _execute(client, headers, request, review, command_id).json()

    assert result == {
        "command_id": command_id,
        "status": "partial",
        "code": "settings_save_unconfirmed",
        "settings_revision": None,
        "snapshot": None,
    }
    assert calls == 1
    assert _execute(client, headers, request, review, command_id).json()["code"] == "operation_cut_short"
    assert calls == 1
    receipt = client.get(BASE + "/commands/" + command_id, headers=headers)
    assert (receipt.status_code, receipt.json()["code"]) == (409, "operation_cut_short")
    connection = sqlite3.connect(path)
    assert connection.execute("SELECT COUNT(*) FROM trackers").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
    connection.close()


@pytest.mark.parametrize(
    ("page", "field", "value", "saved_file", "saved_path"),
    [
        (
            "system",
            "shell.blocked_patterns",
            "blocked",
            "tools_config.json",
            ("tool_configs", "shell", "blocked_commands"),
        ),
        ("tracker", "enabled", True, "tools_config.json", ("tools", "tracker")),
        (
            "knowledge",
            "memory_enabled",
            False,
            "tools_config.json",
            ("tools", "memory"),
        ),
        (
            "documents",
            "embedding.auto_unload",
            True,
            "embedding_config.json",
            ("auto_unload",),
        ),
        (
            "tools",
            "external_loading_mode",
            "eager",
            "tools_config.json",
            ("global", "external_tool_loading_mode"),
        ),
        (
            "accounts",
            "x.engage_operations",
            ["x_like", "x_bookmark"],
            "tools_config.json",
            ("tool_configs", "x", "engage_operations"),
        ),
        (
            "utilities",
            "calculator.enabled",
            False,
            "tools_config.json",
            ("tools", "calculator"),
        ),
        (
            "utilities",
            "developer.enabled",
            True,
            "tools_config.json",
            ("tools", "developer"),
        ),
        (
            "preferences",
            "identity.personality",
            "Concise and curious",
            "user_config.json",
            ("identity", "personality"),
        ),
    ],
)
def test_each_snapshot_owned_page_has_a_reviewed_saved_mutation(
    api, page, field, value, saved_file, saved_path
):
    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": page,
        "field": field,
        "value": value,
    }
    review = _review(client, headers, request)
    response = _execute(client, headers, request, review)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    saved = json.loads((data / saved_file).read_text())
    for part in saved_path:
        saved = saved[part]
    assert saved == value


@pytest.mark.parametrize("page", ["models", "documents"])
def test_the_search_model_is_saved_from_models_or_documents(api, page):
    """A1: Settings › Models › Search model sends the search model's fields; an older client still sends
    them from Documents. Either way the one saved file changes, and the review names the page that asked."""
    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    request = {"settings_revision": snapshot["revision"], "page": page,
               "field": "embedding.local_model", "value": "nomic-v1.5"}
    review = _review(client, headers, request)
    assert review["page"] == page
    response = _execute(client, headers, request, review)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    assert json.loads((data / "embedding_config.json").read_text())["local_model"] == "nomic-v1.5"
    assert response.json()["snapshot"]["documents"]["embedding"]["local_model"] == "nomic-v1.5"
    # A review from one page doesn't carry out a change sent as the other's.
    other = "documents" if page == "models" else "models"
    latest = response.json()["snapshot"]["revision"]
    again = {**request, "settings_revision": latest, "value": "qwen3-0.6b"}
    moved = _execute(client, headers, {**again, "page": other}, _review(client, headers, again))
    assert moved.status_code in {403, 409, 422}, moved.text
    assert json.loads((data / "embedding_config.json").read_text())["local_model"] == "nomic-v1.5"


def test_models_sends_only_the_search_model_s_fields(api, monkeypatch):
    """The Models page is no back door to other pages' settings, and its actions run like Documents'."""
    from row_bot.application import settings_commands

    client, headers, data, _ = api
    revision = client.get(BASE, headers=headers).json()["revision"]
    for field, value in (("processing_model", ""), ("memory_enabled", False), ("shell.enabled", True)):
        refused = client.post(BASE + "/review", headers=headers, json={
            "settings_revision": revision, "page": "models", "field": field, "value": value})
        assert refused.status_code == 422, field
    calls = []
    monkeypatch.setattr(settings_commands, "_run_documents_action", lambda action, root: calls.append(action))
    request = {"settings_revision": revision, "page": "models", "field": "memory_index.rebuild", "value": True}
    result = _execute(client, headers, request, _review(client, headers, request))
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    assert calls == ["memory_index.rebuild"]


def test_removed_trim_search_results_setting_loads_and_is_ignored(api):
    """A saved "Trim search results" choice, or an older client sending one,
    still works; search results are never trimmed (WP G1)."""

    client, headers, data, _ = api
    path = data / "tools_config.json"
    assert json.loads(path.read_text())["global"] == {"compression_mode": "deep"}
    response = client.get(BASE, headers=headers)
    assert response.status_code == 200, response.text
    snapshot = response.json()
    SettingsSnapshot.model_validate(snapshot)
    assert set(snapshot["tools"]) == {"availability", "external_loading_mode", "items"}
    assert snapshot["defaults"]["tools"] == {"external_loading_mode": "auto"}
    before = path.read_bytes()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "tools",
        "field": "compression_mode",
        "value": "off",
    }
    review = _review(client, headers, request)
    assert review["value_summary"] == "This setting was removed; nothing changes"
    response = _execute(client, headers, request, review)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["status"] == "completed"
    assert receipt["settings_revision"] == snapshot["revision"]
    assert path.read_bytes() == before


def test_memory_switch_refreshes_the_existing_tool_registry(api, monkeypatch):
    from row_bot.tools import registry

    client, headers, _data, _service = api
    calls = []
    monkeypatch.setattr(registry, "reload_saved_config", lambda: calls.append(True))
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "knowledge",
        "field": "memory_enabled",
        "value": False,
    }
    response = _execute(client, headers, request, _review(client, headers, request))
    assert response.status_code == 200 and response.json()["status"] == "completed"
    assert calls == [True]


def test_fresh_profile_reads_back_every_reported_default(tmp_path, monkeypatch):
    """The defaults a client resets to are exactly what a new profile reads."""

    from row_bot.application.settings_snapshot import (
        SETTING_DEFAULTS,
        read_settings_snapshot,
    )

    data = tmp_path / "fresh"
    data.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    snapshot = read_settings_snapshot()
    assert snapshot["defaults"] == SETTING_DEFAULTS
    SettingsSnapshot.model_validate(snapshot)
    for page, fields in SETTING_DEFAULTS.items():
        for field, default in fields.items():
            value = snapshot[page]
            for part in field.split("."):
                value = value[part]
            assert value == default, f"{page}.{field}"
    # Defaults are not saved state, so they never move the revision.
    from row_bot.application import settings_snapshot as module

    monkeypatch.setitem(module.SETTING_DEFAULTS, "tools", {})
    assert read_settings_snapshot()["revision"] == snapshot["revision"]


def test_documents_pick_their_own_model_and_can_go_back_to_the_conversations(api):
    """U45: document processing uses the model chosen in the queue, not the last conversation's."""
    from row_bot.application.settings_snapshot import read_document_processing_model

    client, headers, data, _ = api
    before = client.get(BASE, headers=headers).json()
    assert before["documents"]["processing_model"] == ""
    assert before["defaults"]["documents"]["processing_model"] == ""
    request = {"settings_revision": before["revision"], "page": "documents",
               "field": "processing_model", "value": "model:ollama:qwen3.8:27b"}
    response = _execute(client, headers, request, _review(client, headers, request))
    assert response.status_code == 200, response.text
    assert response.json()["snapshot"]["documents"]["processing_model"] == "model:ollama:qwen3.8:27b"
    assert json.loads((data / "document_processing.json").read_text()) == {"model": "model:ollama:qwen3.8:27b"}
    assert read_document_processing_model() == "model:ollama:qwen3.8:27b"
    current = response.json()["snapshot"]["revision"]
    back = {"settings_revision": current, "page": "documents", "field": "processing_model", "value": ""}
    response = _execute(client, headers, back, _review(client, headers, back))
    assert response.status_code == 200, response.text
    assert response.json()["snapshot"]["documents"]["processing_model"] == ""
    assert read_document_processing_model() is None
    latest = response.json()["snapshot"]["revision"]
    for bad in ("gpt-4o", "model:", "model:x", 7):
        refused = client.post(BASE + "/review", headers=headers, json={
            "settings_revision": latest, "page": "documents", "field": "processing_model", "value": bad})
        assert refused.status_code == 422, bad


def test_the_x_callback_shown_in_settings_is_the_one_x_calls():
    """Parity row 45: the X connect sheet shows the callback address to
    register in the developer portal, with Copy; it must be the tool's own."""
    from row_bot.application import settings_snapshot
    from row_bot.tools import x_tool

    assert settings_snapshot.X_OAUTH_CALLBACK_URL == x_tool._OAUTH_REDIRECT_URI


def test_one_tracker_is_deleted_with_its_entries_after_its_own_review(api):
    client, headers, data, _ = api
    path = _seed_tracker(data)
    snapshot = client.get(BASE, headers=headers).json()
    request = {
        "settings_revision": snapshot["revision"],
        "page": "tracker",
        "field": "delete_tracker",
        "value": "water",
    }
    before = _tree(data)
    review = _review(client, headers, request)
    assert review["value_summary"] == (
        "Delete the tracker “Water” and its 1 entry. This cannot be undone."
    )
    assert _tree(data) == before
    command_id = str(uuid4())

    response = _execute(client, headers, request, review, command_id)

    assert response.status_code == 200, response.text
    result = response.json()
    assert [item["tracker_id"] for item in result["snapshot"]["tracker"]["items"]] == ["sleep"]
    connection = sqlite3.connect(path)
    assert connection.execute("SELECT id FROM trackers").fetchall() == [("sleep",)]
    assert connection.execute("SELECT id FROM entries").fetchall() == [("entry-2",)]
    connection.close()
    assert _execute(client, headers, request, review, command_id).json() == result


def test_one_tracker_deletion_refuses_unknown_or_changed_trackers(api):
    client, headers, data, _ = api
    path = _seed_tracker(data)
    snapshot = client.get(BASE, headers=headers).json()
    unknown = client.post(BASE + "/review", headers=headers, json={
        "settings_revision": snapshot["revision"], "page": "tracker",
        "field": "delete_tracker", "value": "missing"})
    assert unknown.status_code == 409 and unknown.json()["code"] == "settings_changed"
    request = {
        "settings_revision": snapshot["revision"],
        "page": "tracker",
        "field": "delete_tracker",
        "value": "water",
    }
    review = _review(client, headers, request)
    connection = sqlite3.connect(path)
    connection.execute(
        "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?)",
        ("entry-concurrent", "water", "2026-01-04T09:00:00", "1", None, "2026-01-04"),
    )
    connection.commit()
    connection.close()

    response = _execute(client, headers, request, review)

    assert response.status_code == 409
    assert response.json()["code"] == "settings_changed"
    connection = sqlite3.connect(path)
    assert connection.execute("SELECT COUNT(*) FROM trackers").fetchone()[0] == 2
    assert connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 3
    connection.close()


TRACKER_ENTRIES = "/api/v1/settings/tracker/{}/entries"


def test_one_tracker_opens_to_its_newest_entries_bounded_and_read_only(api):
    client, headers, data, _ = api
    path = _seed_tracker(data)
    connection = sqlite3.connect(path)
    connection.executemany(
        "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?)",
        [
            (f"more-{day}", "water", f"2026-03-{day:02d}T08:00:00", str(day),
             "after the run" if day == 28 else None, "2026-03-01")
            for day in range(1, 29)
        ]
        + [
            (f"older-{hour}", "water", f"2026-01-01T{hour:02d}:00:00", "2", "x" * 5000,
             "2026-01-01")
            for hour in range(24)
        ],
    )
    connection.commit()
    connection.close()
    before = _tree(data)

    response = client.get(TRACKER_ENTRIES.format("water"), headers=headers)

    assert response.status_code == 200, response.text
    page = TrackerEntryPage.model_validate(response.json())
    assert page.tracker_id == "water"
    assert page.total == 53
    assert len(page.items) == 50
    assert [item.at for item in page.items[:3]] == [
        "2026-03-28T08:00:00", "2026-03-27T08:00:00", "2026-03-26T08:00:00"
    ]
    assert page.items[0].value == "28" and page.items[0].note == "after the run"
    assert page.items[1].note is None
    # Newest first, so the oldest of the 53 are the ones left out.
    assert page.items[28].at == "2026-01-02T09:00:00"
    assert page.items[-1].at == "2026-01-01T03:00:00"
    assert all(len(item.note or "") <= 1024 for item in page.items)
    # Only this tracker's entries, and nothing that names a local path.
    assert "2026-01-03T09:00:00" not in response.text
    assert "tracker.db" not in response.text and str(data) not in response.text
    assert _tree(data) == before


def test_tracker_entries_read_from_a_data_folder_whose_name_has_url_characters(tmp_path, monkeypatch):
    """A profile folder such as "A#1" or "50%" is a path, not a URL: the read-only open escapes it."""
    from row_bot.application.settings_snapshot import read_tracker_entries

    data = tmp_path / "Sam #1 50%"
    _seed_tracker(data)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    assert [item["at"] for item in read_tracker_entries("water")["items"]] == ["2026-01-02T09:00:00"]


def test_tracker_entries_refuse_unknown_trackers_without_reading_others(api):
    client, headers, data, _ = api
    missing_store = client.get(TRACKER_ENTRIES.format("water"), headers=headers)
    assert missing_store.status_code == 404
    assert missing_store.json()["code"] == "not_found"
    assert not (data / "tracker").exists()

    _seed_tracker(data)
    for tracker_id in ("missing", "water' OR '1'='1", "w" * 129):
        response = client.get(TRACKER_ENTRIES.format(tracker_id), headers=headers)
        assert response.status_code == 404, tracker_id
        assert response.json()["code"] == "not_found"
    known = client.get(TRACKER_ENTRIES.format("water"), headers=headers).json()
    assert [item["at"] for item in known["items"]] == ["2026-01-02T09:00:00"]
    assert client.get(TRACKER_ENTRIES.format("water")).status_code == 401

# What Railway gives every service (A2).
RAILWAY_IDS = {
    "RAILWAY_PROJECT_ID": "0f6e3c1a-5b2d-4c8e-9a71-2d4b6f8e1c30",
    "RAILWAY_SERVICE_ID": "7a1c9e42-3f5b-4d6a-8e20-b1c3d5e7f901",
    "RAILWAY_ENVIRONMENT_ID": "c2e4a6b8-1d3f-4a5c-9e7b-0f2d4c6e8a10",
}
SERVICE = (
    "https://railway.com/project/0f6e3c1a-5b2d-4c8e-9a71-2d4b6f8e1c30"
    "/service/7a1c9e42-3f5b-4d6a-8e20-b1c3d5e7f901"
)
ENVIRONMENT = "?environmentId=c2e4a6b8-1d3f-4a5c-9e7b-0f2d4c6e8a10"
TRIAL = {
    "note": "Railway's trial gives Row-Bot 1 GB: chats, memory and schedules work. "
    "Browser tasks and local speech-to-text need Railway's Hobby plan.",
    "upgrade_url": "https://railway.com/workspace/plans",
}


def test_on_railway_the_card_links_the_services_own_pages_and_a_trial_says_what_works(
    api, monkeypatch, tmp_path
):
    """A2, A4: with the IDs Railway gives the service, its own pages; on a 1 GB server, the trial's words."""
    from row_bot import server_memory

    client, headers, _data, _ = api

    def host():
        response = client.get(BASE, headers=headers)
        assert response.status_code == 200, response.text
        return SettingsSnapshot.model_validate(response.json()).system.hosted_by

    monkeypatch.setenv("ROW_BOT_HOSTED_BY", "railway")
    for name, value in RAILWAY_IDS.items():
        monkeypatch.setenv(name, value)
    cgroup = _cgroup(tmp_path / "cgroup", limit="8000000000", current=1_100_000_000)
    monkeypatch.setattr(server_memory, "CGROUP_ROOT", cgroup)

    railway = host()
    assert railway is not None
    assert (railway.manage_url, railway.settings_url, railway.usage_url) == (
        SERVICE + ENVIRONMENT,
        SERVICE + "/settings" + ENVIRONMENT,
        "https://railway.com/workspace/usage",
    )
    assert railway.trial is None

    # Railway's trial: 1 GB, as the kernel keeps it (in whole pages).
    _cgroup(cgroup, limit="999997440", current=300_000_000)
    on_trial = host()
    assert on_trial is not None and on_trial.trial is not None
    assert on_trial.trial.model_dump() == TRIAL

    # Without the IDs, the entry's own page; PikaPods has no trial.
    for name in RAILWAY_IDS:
        monkeypatch.delenv(name)
    bare = host()
    assert bare is not None and bare.manage_url == "https://railway.com/dashboard"
    assert (bare.settings_url, bare.usage_url) == (None, None)
    monkeypatch.setenv("ROW_BOT_HOSTED_BY", "pikapods")
    pod = host()
    assert pod is not None and pod.trial is None


def _only_when_memory_may_have_been_off(path) -> None:
    """After a reset every tool is at its default. Whether memory was off is lost with the old file, so what was said
    until then is kept as said while it was off."""
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert not saved["tools"] and not saved["tool_configs"]
    ((start, end),) = saved["global"].pop("memory_off_periods")
    assert start is None and end and not saved["global"]


def test_an_unreadable_tool_settings_file_is_reported_and_reset_keeps_it_aside(api):
    client, headers, data, _ = api
    path = data / "tools_config.json"
    path.write_bytes(b'{"tools": {"shell": fal')
    snapshot = client.get(BASE, headers=headers).json()
    assert snapshot["tool_settings_unreadable"] is True
    request = {
        "settings_revision": snapshot["revision"],
        "page": "system",
        "field": "tools.reset_unreadable",
        "value": True,
    }
    review = _review(client, headers, request)
    assert path.read_bytes() == b'{"tools": {"shell": fal'

    result = _execute(client, headers, request, review)

    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    kept = list(data.glob("tools_config.unreadable-*.json"))
    assert [item.read_bytes() for item in kept] == [b'{"tools": {"shell": fal']
    assert kept[0].name in result.json()["action_result"]["message"]
    _only_when_memory_may_have_been_off(path)
    assert client.get(BASE, headers=headers).json()["tool_settings_unreadable"] is False


def test_resetting_tool_settings_leaves_a_readable_file_alone(api):
    client, headers, data, _ = api
    path = data / "tools_config.json"
    before = path.read_bytes()
    snapshot = client.get(BASE, headers=headers).json()
    assert snapshot["tool_settings_unreadable"] is False
    request = {
        "settings_revision": snapshot["revision"],
        "page": "system",
        "field": "tools.reset_unreadable",
        "value": True,
    }

    result = _execute(client, headers, request, _review(client, headers, request))

    assert result.status_code == 200, result.text
    assert path.read_bytes() == before
    assert not list(data.glob("tools_config.unreadable-*.json"))


def _filesystem_registry(monkeypatch, data: Path):
    """The running registry with only the file tool, loading tools_config.json as it reads now."""
    from types import SimpleNamespace

    from row_bot.tools import registry

    monkeypatch.setattr(registry, "_tools", {})
    monkeypatch.setattr(registry, "_enabled", {})
    monkeypatch.setattr(registry, "_tool_configs", {})
    monkeypatch.setattr(registry, "_stand_in_configs", set())
    monkeypatch.setattr(registry, "_global_config", {})
    monkeypatch.setattr(registry, "_active_config_path", data / "tools_config.json")
    monkeypatch.setattr(registry, "_invalidate_agent_cache", lambda: None)
    registry.register(SimpleNamespace(name="filesystem", enabled_by_default=True,
                                      config_schema={"workspace_root": {"type": "folder", "default": ""}}))
    return registry


def _reset_tool_settings(client, headers, snapshot):
    request = {"settings_revision": snapshot["revision"], "page": "system",
               "field": "tools.reset_unreadable", "value": True}
    result = _execute(client, headers, request, _review(client, headers, request))
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    return result.json()["action_result"]


def test_resetting_unreadable_tool_settings_keeps_the_workspace_folder_the_app_loaded(api, monkeypatch):
    client, headers, data, _ = api
    path = data / "tools_config.json"
    workspace = data / "private-workspace"
    registry = _filesystem_registry(monkeypatch, data)  # Loaded while the file still read.
    path.write_bytes(b'{"tools": {"shell": fal')

    snapshot = client.get(BASE, headers=headers).json()
    assert snapshot["tool_settings_reset_workspace"] == {"kept": True, "folder": "private-workspace"}
    result = _reset_tool_settings(client, headers, snapshot)

    assert "The workspace folder is still private-workspace." in result["message"]
    assert result["remediation"] == ""
    assert json.loads(path.read_text(encoding="utf-8"))["tool_configs"] == {
        "filesystem": {"workspace_root": str(workspace)}}
    assert registry.get_tool_config("filesystem", "workspace_root") == str(workspace)
    assert [item.read_bytes() for item in data.glob("tools_config.unreadable-*.json")] == [
        b'{"tools": {"shell": fal']
    after = client.get(BASE, headers=headers).json()
    assert after["tool_settings_unreadable"] is False
    assert after["tool_settings_reset_workspace"] is None
    assert after["system"]["workspace"]["label"] == "private-workspace"


def test_resetting_tool_settings_unreadable_since_start_says_the_workspace_is_the_default(api, monkeypatch, tmp_path):
    client, headers, data, _ = api
    path = data / "tools_config.json"
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path / "home" / "Documents" / "Row-Bot"))
    # The part that still parses names a folder; nothing reads it as configuration.
    elsewhere = json.dumps(str(data / "private-workspace"))
    unreadable = f'{{"tool_configs": {{"filesystem": {{"workspace_root": {elsewhere}}}}}, "tools": {{"shell": fal'
    path.write_text(unreadable, encoding="utf-8")
    registry = _filesystem_registry(monkeypatch, data)  # Started with it unreadable.

    snapshot = client.get(BASE, headers=headers).json()
    assert snapshot["tool_settings_reset_workspace"] == {"kept": False, "folder": "Documents › Row-Bot"}
    result = _reset_tool_settings(client, headers, snapshot)

    assert "The workspace folder is now Documents › Row-Bot." in result["message"]
    assert result["remediation"] == "Choose yours again in Settings › System › Workspace."
    _only_when_memory_may_have_been_off(path)
    assert registry.get_tool_config("filesystem", "workspace_root") == ""
    assert [item.read_text(encoding="utf-8") for item in data.glob("tools_config.unreadable-*.json")] == [unreadable]


def _set_voice(client, headers, field: str, value):
    snapshot = client.get(BASE, headers=headers).json()
    request = {"settings_revision": snapshot["revision"], "page": "voice", "field": field, "value": value}
    response = _execute(client, headers, request, _review(client, headers, request))
    assert response.status_code == 200 and response.json()["status"] == "completed", response.text
    return client.get(BASE, headers=headers).json()["voice"]


def test_the_voice_language_and_a_voice_per_language_are_saved_and_read_back(api):
    """V8: Settings › Voice › Language for Talk, Dictate and voice notes, and the voice for each other language."""
    client, headers, data, _ = api
    voice = client.get(BASE, headers=headers).json()["voice"]
    assert voice["runtime"]["speech_language"] == "auto"
    assert voice["language"]["options"][0] == {"value": "auto", "label": "Detect automatically"}
    assert {"value": "ar", "label": "Arabic"} in voice["language"]["options"]
    assert voice["language"]["spoken"] == ["en", "es", "fr", "hi", "it", "pt"]
    voice = _set_voice(client, headers, "runtime.speech_language", "fr")
    assert voice["runtime"]["speech_language"] == "fr"
    assert json.loads((data / "voice_runtime_settings.json").read_text("utf-8"))["speech_language"] == "fr"
    voice = _set_voice(client, headers, "tts.language_voices.es", "em_alex")
    assert voice["tts"]["language_voices"] == {"es": "em_alex", "fr": "ff_siwis", "hi": "hf_alpha",
                                               "it": "if_sara", "pt": "pf_dora"}
    saved = json.loads((data / "tts_settings.json").read_text("utf-8"))
    assert saved["language_voices"] == {"es": "em_alex"} and saved["voice"] == "af_bella"
    snapshot = client.get(BASE, headers=headers).json()
    before = _tree(data)
    for field, value in (("runtime.speech_language", "xx"), ("tts.language_voices.es", "ff_siwis"),
                         ("tts.language_voices.de", "ff_siwis")):
        refused = client.post(BASE + "/review", headers=headers, json={
            "settings_revision": snapshot["revision"], "page": "voice", "field": field, "value": value})
        assert refused.status_code == 422 and refused.json()["code"] == "invalid_settings_command", field
    assert _tree(data) == before


def test_an_english_only_talk_model_says_so_for_another_language_and_offers_whisper(api):
    """No silent switch: Settings names the engine, what it understands and the engines that would."""
    from row_bot.voice import languages

    client, headers, data, _ = api
    _write(data / "voice_runtime_settings.json", {"talk_model": "local-moonshine-base-en", "speech_language": "fr"})
    voice = client.get(BASE, headers=headers).json()["voice"]
    assert voice["language"]["notices"] == [{
        "use": "talk", "engine": "Moonshine Base", "understands": ["English"], "language": "fr",
        "language_label": "French", "heard": False, "alternatives": ["Whisper"],
        "switch_field": "runtime.talk_model", "switch_value": "local-whisper",
    }]
    assert voice["runtime"]["talk_model"] == "local-moonshine-base-en"
    voice = _set_voice(client, headers, "runtime.talk_model", "local-whisper")
    assert voice["language"]["notices"] == []
    # Detect automatically: the notice appears once another language is heard often.
    _write(data / "voice_runtime_settings.json", {"talk_model": "local-nemotron-streaming-en"})
    languages.forget_heard()
    try:
        before = client.get(BASE, headers=headers).json()
        assert before["voice"]["language"]["notices"] == []
        for _ in range(languages.HEARD_OFTEN):
            languages.note_heard("de")
        after = client.get(BASE, headers=headers).json()
        notice, = after["voice"]["language"]["notices"]
        assert (notice["engine"], notice["language_label"], notice["heard"]) == (
            "Nemotron Speech Streaming", "German", True)
        # What was heard is not a setting: a change being made elsewhere stays current.
        assert after["revision"] == before["revision"]
    finally:
        languages.forget_heard()


def test_a_workspace_folder_that_is_not_here_is_kept_until_the_person_keeps_the_one_in_use(api, monkeypatch, tmp_path):
    client, headers, data, _ = api
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path / "Documents" / "Row-Bot"))
    path = data / "tools_config.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["tool_configs"]["filesystem"]["workspace_root"] = "/Users/previousowner/Work"
    path.write_text(json.dumps(document), encoding="utf-8")

    snapshot = client.get(BASE, headers=headers).json()

    assert snapshot["system"]["workspace"] == {
        "label": "Work", "configured": True, "exists": False, "in_use": "Documents › Row-Bot"}
    assert json.loads(path.read_text(encoding="utf-8")) == document  # Looking changes nothing.
    request = {"settings_revision": snapshot["revision"], "page": "system",
               "field": "workspace.use_default", "value": True}
    result = _execute(client, headers, request, _review(client, headers, request))
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    after = client.get(BASE, headers=headers).json()["system"]["workspace"]
    assert after["configured"] is False and after["exists"] is True and after["in_use"] == "Documents › Row-Bot"
