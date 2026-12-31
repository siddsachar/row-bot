"""Projects (5.6 P1): made, edited, archived and deleted with Undo; chats moved in and out; the list filtered.

Real stores in an isolated data folder, through the client's HTTP API. The rollback contract at the end keeps
what a 5.5.x build (which the launcher may go back to by itself) reads working on a database with projects.
"""

# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tests.subsystem.client_protocol.test_protocol_application import _client, _command, service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


@pytest.fixture(autouse=True)
def _no_purge_timer(monkeypatch):
    """Undo's end is played by ``_after_undo``, not a timer left running past the test."""
    from row_bot import thread_cleanup

    monkeypatch.setattr(thread_cleanup, "_start_purge_timer", lambda _delay: None)


def _chats(*names: str) -> list[str]:
    from row_bot import threads

    return [threads.create_thread(name, seed_default_skills=False) for name in names]


def _listed(client, headers, **query) -> list[str]:
    page = client.get("/api/v1/conversations", headers=headers, params={"limit": 200, **query})
    assert page.status_code == 200, page.text
    return [item["id"] for item in page.json()["items"]]


def _project(client, headers, name: str, **fields) -> dict:
    made = client.post("/api/v1/projects", headers=headers, json={"name": name, **fields})
    assert made.status_code == 200, made.text
    return made.json()


def _move(client, headers, chats: list[str], project: str) -> int:
    moved = client.post("/api/v1/projects/moves", headers=headers,
                        json={"conversation_ids": chats, "project_id": project})
    assert moved.status_code == 200, moved.text
    return moved.json()["moved"]


def _after_undo() -> None:
    """Undo's window ends (as the purge timer would, 30 s on)."""
    from row_bot.thread_cleanup import finish_held_deletions

    finish_held_deletions(now=datetime.now(timezone.utc) + timedelta(minutes=5))


def test_a_project_is_made_edited_archived_and_listed_by_last_use(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        writing = _project(client, headers, "  Writing  ", colour="violet", description="Essays and posts",
                           instructions="Answer in British English.\n\nKeep it short.",
                           defaults={"approval_mode": "approve", "model_ref": "qwen3.8:27b"})
        assert (writing["name"], writing["colour"], writing["chat_count"]) == ("Writing", "violet", 0)
        assert writing["instructions"] == "Answer in British English.\n\nKeep it short."
        assert writing["defaults"] == {"model_ref": "qwen3.8:27b", "approval_mode": "approve"}
        garden = _project(client, headers, "Garden")
        [chat] = _chats("Roses")
        assert _move(client, headers, [chat], writing["id"]) == 1
        listed = client.get("/api/v1/projects", headers=headers).json()["items"]
        # A chat moved in counts as using the project: it comes first.
        assert [(item["name"], item["chat_count"]) for item in listed] == [("Writing", 1), ("Garden", 0)]

        renamed = client.post(f"/api/v1/projects/{garden['id']}", headers=headers,
                              json={"expected_revision": garden["revision"], "name": "Allotment"})
        assert renamed.status_code == 200 and renamed.json()["name"] == "Allotment"
        # Another window still holding the old revision is refused, never silently overwritten.
        stale = client.post(f"/api/v1/projects/{garden['id']}", headers=headers,
                            json={"expected_revision": garden["revision"], "description": "Veg"})
        assert stale.status_code == 409 and stale.json()["code"] == "project_revision_conflict"
        for refused in ({"name": ""}, {"colour": "plaid"}, {"instructions": "x" * 8001}):
            answer = client.post(f"/api/v1/projects/{garden['id']}", headers=headers,
                                 json={"expected_revision": renamed.json()["revision"], **refused})
            assert answer.status_code == 422, refused

        archived = client.post(f"/api/v1/projects/{writing['id']}", headers=headers,
                               json={"expected_revision": writing["revision"], "archived": True})
        assert archived.status_code == 200 and archived.json()["archived"]
        assert [item["name"] for item in client.get("/api/v1/projects", headers=headers).json()["items"]] == [
            "Allotment"]
        assert {item["name"] for item in client.get("/api/v1/projects", headers=headers,
                                                    params={"archived": "true"}).json()["items"]} == {
            "Allotment", "Writing"}
        # An archived project keeps its chats and still marks them, but takes no new ones.
        assert client.get(f"/api/v1/conversations/{chat}", headers=headers).json()["project_id"] == writing["id"]
        [other] = _chats("Tulips")
        refused = client.post("/api/v1/projects/moves", headers=headers,
                              json={"conversation_ids": [other], "project_id": writing["id"]})
        assert refused.status_code == 409 and refused.json()["code"] == "project_archived"


def test_chats_move_in_and_out_and_the_list_shows_one_project_or_none(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        essay, notes, roses = _chats("Essay", "Notes", "Roses")
        writing = _project(client, headers, "Writing")
        first = client.get("/api/v1/conversations", headers=headers, params={"limit": 1}).json()

        assert _move(client, headers, [essay, notes, "no-such-chat"], writing["id"]) == 2
        # Moving a chat where it already is changes nothing.
        assert _move(client, headers, [essay], writing["id"]) == 0
        assert set(_listed(client, headers, project=writing["id"])) == {essay, notes}
        assert _listed(client, headers, project="none") == [roses]
        assert set(_listed(client, headers)) == {essay, notes, roses}
        view = client.get(f"/api/v1/conversations/{essay}", headers=headers).json()
        assert view["project_id"] == writing["id"] and view["revision"] == "1"
        # The list a page was read from changed: its next page starts afresh rather than skip or repeat.
        stale = client.get("/api/v1/conversations", headers=headers,
                           params={"limit": 1, "cursor": first["next_cursor"]})
        assert stale.status_code == 410 and stale.json()["code"] == "cursor_expired"

        assert _move(client, headers, [notes], "") == 1
        assert _listed(client, headers, project=writing["id"]) == [essay]
        assert client.get(f"/api/v1/conversations/{notes}", headers=headers).json()["project_id"] is None
        missing = client.post("/api/v1/projects/moves", headers=headers,
                              json={"conversation_ids": [roses], "project_id": "no-such-project"})
        assert missing.status_code == 404

        # A move says where each chat was, one there already included, so Undo puts it back in that project.
        garden = _project(client, headers, "Garden")
        answer = client.post("/api/v1/projects/moves", headers=headers, json={
            "conversation_ids": [essay, notes, roses, "no-such-chat"], "project_id": garden["id"]})
        assert answer.json() == {"moved": 3, "was": {essay: writing["id"], notes: "", roses: ""}}
        again = client.post("/api/v1/projects/moves", headers=headers, json={
            "conversation_ids": [essay], "project_id": garden["id"]})
        assert again.json() == {"moved": 0, "was": {essay: garden["id"]}}


@pytest.mark.parametrize("change", ["pin", "rename", "move"])
def test_the_list_says_when_a_chat_changed_so_its_next_command_goes_through(service, change):
    """A window that has the chat open reads its new revision from the list; one that hasn't yet is refused (U21)."""
    with _client(service) as client:
        _, headers = bootstrap(client)
        [chat] = _chats("Roses")

        def listed() -> str:
            items = client.get("/api/v1/conversations", headers=headers, params={"limit": 200}).json()["items"]
            return next(item["revision"] for item in items if item["id"] == chat)

        before = listed()
        if change == "move":
            assert _move(client, headers, [chat], _project(client, headers, "Garden")["id"]) == 1
        else:
            done = _command(client, headers, f"conversation.{change}",
                            {"pinned": True} if change == "pin" else {"title": "Tulips"}, target=chat, revision=before)
            assert done.status_code == 200 and done.json()["revision"] == listed()
        assert int(listed()) > int(before)

        late = _command(client, headers, "conversation.rename", {"title": "Over it"}, target=chat, revision=before)
        assert late.status_code == 409 and late.json()["code"] == "revision_conflict"
        assert client.get(f"/api/v1/conversations/{chat}", headers=headers).json()["title"] != "Over it"
        after = _command(client, headers, "conversation.rename", {"title": "Seen"}, target=chat, revision=listed())
        assert after.status_code == 200, after.text


def test_five_hundred_chats_move_in_one_request(service):
    from row_bot import threads

    threads._ensure_thread_db()
    chats = [f"bulk-{index:03d}" for index in range(500)]
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        conn.executemany("INSERT INTO thread_meta (thread_id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                         [(chat, chat, "2026-12-01T10:00:00", f"2026-12-01T10:{index // 60:02d}:{index % 60:02d}")
                          for index, chat in enumerate(chats)])
    with _client(service) as client:
        _, headers = bootstrap(client)
        writing = _project(client, headers, "Writing")
        assert _move(client, headers, chats, writing["id"]) == 500
        assert len(_listed(client, headers, project=writing["id"])) == 200
        assert client.get("/api/v1/projects", headers=headers).json()["items"][0]["chat_count"] == 500
        too_many = client.post("/api/v1/projects/moves", headers=headers,
                               json={"conversation_ids": [f"x{n}" for n in range(1001)], "project_id": ""})
        assert too_many.status_code == 422


def test_a_page_filtered_by_project_takes_the_same_reads_for_200_chats_as_for_20(service, monkeypatch):
    from row_bot import chat_projects, threads

    threads._ensure_thread_db()
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        conn.executemany("INSERT INTO thread_meta (thread_id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                         [(f"chat-{index:03d}", f"Chat {index}", "2026-12-01", f"2026-12-01T{index:04d}")
                          for index in range(260)])
    writing = chat_projects.create_project("Writing")
    chat_projects.move_conversations([f"chat-{index:03d}" for index in range(0, 260, 2)], writing["id"])
    monkeypatch.setattr(threads, "get_latest_checkpoint_messages",
                        lambda *_args, **_kwargs: pytest.fail("The list read a checkpoint"))
    opened = []
    connect = sqlite3.connect

    def counted(*args, **kwargs):
        opened.append(args[0] if args else kwargs.get("database"))
        return connect(*args, **kwargs)

    service.list_conversations(limit=20, project=writing["id"])  # The first read sets up what it reads.
    monkeypatch.setattr(sqlite3, "connect", counted)
    small = service.list_conversations(limit=20, project=writing["id"])
    reads_for_small = len(opened)
    opened.clear()
    large = service.list_conversations(limit=200, project=writing["id"])

    assert len(small["items"]) == 20 and len(large["items"]) == 130 and not large["has_more"]
    assert len(opened) == reads_for_small, "Each chat on the page opened its own reads"
    assert {item["project_id"] for item in large["items"]} == {writing["id"]}


def test_deleting_a_project_keeps_its_chats_and_undo_brings_it_back(service):
    from row_bot import chat_projects, threads

    with _client(service) as client:
        _, headers = bootstrap(client)
        essay, notes = _chats("Essay", "Notes")
        writing = _project(client, headers, "Writing")
        _move(client, headers, [essay, notes], writing["id"])

        deleted = client.post(f"/api/v1/projects/{writing['id']}/delete", headers=headers, json={})
        assert deleted.status_code == 200
        assert deleted.json() == {"project_id": writing["id"], "deleted_chats": 0, "blocked_chats": 0}
        # Gone from every list at once; its chats stay, showing no project.
        assert client.get("/api/v1/projects", headers=headers).json()["items"] == []
        assert set(_listed(client, headers)) == {essay, notes}
        assert _listed(client, headers, project=writing["id"]) == []
        assert set(_listed(client, headers, project="none")) == {essay, notes}
        assert client.get(f"/api/v1/conversations/{essay}", headers=headers).json()["project_id"] is None

        restored = client.post(f"/api/v1/projects/{writing['id']}/restore", headers=headers)
        assert restored.status_code == 200 and restored.json()["restored_chats"] == 0
        assert set(_listed(client, headers, project=writing["id"])) == {essay, notes}

        client.post(f"/api/v1/projects/{writing['id']}/delete", headers=headers, json={"delete_chats": False})
        _after_undo()
        late = client.post(f"/api/v1/projects/{writing['id']}/restore", headers=headers)
        assert late.status_code == 409 and late.json()["code"] == "restore_expired"
        assert set(_listed(client, headers)) == {essay, notes}
    assert chat_projects.memberships() == {}
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM chat_projects").fetchone()[0] == 0
        assert {row[0] for row in conn.execute("SELECT chat_project_id FROM thread_meta")} == {""}


def test_deleting_a_project_with_its_chats_holds_them_for_undo_too(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        essay, notes, earlier, roses = _chats("Essay", "Notes", "Earlier", "Roses")
        writing = _project(client, headers, "Writing")
        _move(client, headers, [essay, notes, earlier], writing["id"])
        # Deleted alone before the project was: Undo of the project doesn't bring it back.
        assert _command(client, headers, "conversation.delete", {"undo": True}, target=earlier,
                        revision="1").status_code == 200

        deleted = client.post(f"/api/v1/projects/{writing['id']}/delete", headers=headers,
                              json={"delete_chats": True})
        assert deleted.json() == {"project_id": writing["id"], "deleted_chats": 2, "blocked_chats": 0}
        assert _listed(client, headers) == [roses]

        restored = client.post(f"/api/v1/projects/{writing['id']}/restore", headers=headers)
        assert restored.json() == {"project_id": writing["id"], "restored_chats": 2}
        assert set(_listed(client, headers, project=writing["id"])) == {essay, notes}
        assert set(_listed(client, headers)) == {essay, notes, roses}

        client.post(f"/api/v1/projects/{writing['id']}/delete", headers=headers, json={"delete_chats": True})
        _after_undo()
        assert _listed(client, headers) == [roses]
        assert client.get(f"/api/v1/conversations/{essay}", headers=headers).status_code == 404


@pytest.mark.parametrize("stops", [True, False], ids=["it stops", "it does not"])
def test_a_project_is_deleted_with_a_chat_still_answering_once_that_stopped_or_not_at_all(service, monkeypatch, stops):
    from row_bot import threads
    from row_bot.application import conversation_deletion
    from row_bot.application.client_queue import read_queue
    from row_bot.runtime import executions
    from tests.helpers.client_platform_fakes import ScriptedAgentStream, StreamBarrier, fixture_id

    monkeypatch.setattr(executions, "generation_registry", service.registry)  # As in the app: there is one.
    if not stops:
        monkeypatch.setattr(conversation_deletion, "STOP_SECONDS", 0.3)
    with _client(service) as client:
        _, headers = bootstrap(client)
        essay, notes = _chats("Essay", "Notes")
        writing = _project(client, headers, "Writing")
        _move(client, headers, [essay, notes], writing["id"])
        barrier = StreamBarrier(release_on_cancel=stops)
        service.stream_factory = ScriptedAgentStream((("token", "So far"), barrier)).stream
        revision = client.get(f"/api/v1/conversations/{essay}", headers=headers).json()["revision"]
        sent = _command(client, headers, "conversation.submit", {
            "submission_id": fixture_id("essay"), "text": "Write it", "attachment_refs": [],
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}, target=essay, revision=revision)
        assert sent.status_code == 202, sent.text
        handle = service.registry.get(sent.json()["execution_id"])
        try:
            assert barrier.entered.wait(10)
            revision = client.get(f"/api/v1/conversations/{essay}", headers=headers).json()["revision"]
            waiting = _command(client, headers, "conversation.steer", {
                "steering_id": fixture_id("more"), "text": "And a title"}, target=essay, revision=revision)
            assert waiting.status_code in {200, 202}, waiting.text
            deleted = client.post(f"/api/v1/projects/{writing['id']}/delete", headers=headers,
                                  json={"delete_chats": True}).json()
            if stops:
                assert deleted == {"project_id": writing["id"], "deleted_chats": 2, "blocked_chats": 0}
                assert _listed(client, headers) == []
                restored = client.post(f"/api/v1/projects/{writing['id']}/restore", headers=headers)
                assert restored.json() == {"project_id": writing["id"], "restored_chats": 2}
            else:
                assert deleted == {"project_id": writing["id"], "deleted_chats": 0, "blocked_chats": 1}
        finally:
            barrier.release.set()
            assert handle.producer_done.wait(10)
        # Undone, or never deleted: the project, both chats, what was said and what waited are all there.
        assert [item["id"] for item in client.get("/api/v1/projects", headers=headers).json()["items"]] == [writing["id"]]
        assert set(_listed(client, headers, project=writing["id"])) == {essay, notes}
        words = [str(message.content) for message in threads.get_latest_checkpoint_messages(essay)]
        assert words[0] == "Write it" and words[1].startswith("So far")
        assert [(item.text, item.state) for item in read_queue(service, essay, waiting=True).items] == [
            ("And a title", "paused")]


def test_a_new_chat_a_fork_and_a_helper_chat_start_in_their_project(service):
    from row_bot import threads

    with _client(service) as client:
        _, headers = bootstrap(client)
        writing = _project(client, headers, "Writing")
        created = _command(client, headers, "conversation.create", {"title": "Draft", "project_id": writing["id"]})
        assert created.status_code == 200, created.text
        chat = created.json()["conversation_id"]
        assert client.get(f"/api/v1/conversations/{chat}", headers=headers).json()["project_id"] == writing["id"]
        missing = _command(client, headers, "conversation.create", {"title": "Lost", "project_id": "nowhere"})
        assert missing.status_code == 404

        assert threads.append_checkpoint_messages(chat, [HumanMessage(id="h1", content="Hello"),
                                                         AIMessage(id="a1", content="Hi")])
        fork = threads.fork_conversation(chat, at_message_id="a1", include_message=True).conversation_id
        assert client.get(f"/api/v1/conversations/{fork}", headers=headers).json()["project_id"] == writing["id"]
    # Replacing a chat's row (as a channel or a workflow does) never takes it out of its project.
    threads.create_thread("Draft, renamed", thread_id=chat)
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        assert conn.execute("SELECT chat_project_id FROM thread_meta WHERE thread_id=?", (chat,)).fetchone()[0] \
            == writing["id"]


def test_a_new_chat_in_a_project_starts_with_its_defaults(service, tmp_path, monkeypatch):
    """5.6 P3: model, agent, approval level and code folder; an agent the person picks wins, a default that
    no longer works is left out, and Hands-off starts as Auto (it is turned on in each chat)."""
    from row_bot import agent_profiles, conversation_resources, threads
    from row_bot.developer import storage

    monkeypatch.setattr(storage, "DEVELOPER_DIR", tmp_path / "developer")
    monkeypatch.setattr(storage, "WORKSPACES_PATH", tmp_path / "developer" / "workspaces.json")
    (tmp_path / "essays").mkdir()
    folder = storage.add_or_update_local_workspace(str(tmp_path / "essays"))
    research, other = [profile for profile in agent_profiles.list_agent_profiles() if profile.get("enabled", True)][:2]

    def started(client, headers, project: str, **payload) -> dict:
        created = _command(client, headers, "conversation.create", {"title": "Draft", "project_id": project, **payload})
        assert created.status_code == 200, created.text
        chat = created.json()["conversation_id"]
        with closing(sqlite3.connect(threads.DB_PATH)) as conn:
            row = conn.execute("SELECT model_override, approval_mode, agent_profile_id FROM thread_meta "
                               "WHERE thread_id=?", (chat,)).fetchone()
        folders = [item.resource_id for item in conversation_resources.list_bindings(chat).bindings
                   if item.kind == "workspace"]
        return {"model": row[0], "approval": row[1], "profile": row[2], "folders": folders,
                "revision": created.json()["revision"],
                "open_revision": client.get(f"/api/v1/conversations/{chat}", headers=headers).json()["revision"]}

    with _client(service) as client:
        _, headers = bootstrap(client)
        writing = _project(client, headers, "Writing", defaults={
            "model_ref": "model:ollama:qwen3.8:27b", "approval_mode": "approve",
            "agent_profile_id": research["id"], "workspace_id": folder.id})
        chat = started(client, headers, writing["id"])
        assert chat["model"] == "model:ollama:qwen3.8:27b" and chat["approval"] == "approve"
        assert chat["profile"] == research["id"] and chat["folders"] == [folder.id]
        assert chat["revision"] == chat["open_revision"]  # the composer's next save isn't refused

        assert started(client, headers, writing["id"], agent_profile_id=other["id"])["profile"] == other["id"]
        plain = started(client, headers, "")
        assert plain["model"] == "" and plain["profile"] == "" and plain["folders"] == []

        hands_off = _project(client, headers, "Chores", defaults={
            "agent_profile_id": "gone-profile", "workspace_id": "gone-folder"})
        # Hands-off stored by a build before the write refused it.
        with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
            conn.execute("UPDATE chat_projects SET defaults_json = json_set(defaults_json, '$.approval_mode', "
                         "'full') WHERE id = ?", (hands_off["id"],))
        chat = started(client, headers, hands_off["id"])
        assert chat["approval"] == "auto" and chat["profile"] == "" and chat["folders"] == []


def test_a_chats_own_settings_become_the_projects_defaults(service, tmp_path, monkeypatch):
    """5.6 P3: "Use this chat's settings for new chats" from a chat, and the next new chat starts with them."""
    from row_bot import agent_profiles, conversation_resources, threads
    from row_bot.developer import storage

    monkeypatch.setattr(storage, "DEVELOPER_DIR", tmp_path / "developer")
    monkeypatch.setattr(storage, "WORKSPACES_PATH", tmp_path / "developer" / "workspaces.json")
    (tmp_path / "site").mkdir()
    folder = storage.add_or_update_local_workspace(str(tmp_path / "site"))
    profile = next(item for item in agent_profiles.list_agent_profiles() if item.get("enabled", True))
    source = threads.create_thread("Tuned", seed_default_skills=False, approval_mode="approve",
                                   model_override="model:ollama:qwen3.8:27b", agent_profile_id=profile["id"],
                                   agent_profile_slug=profile["slug"])
    conversation_resources.bind(source, "workspace", folder.id, role="primary", expected_revision="0")

    with _client(service) as client:
        _, headers = bootstrap(client)
        writing = _project(client, headers, "Writing")
        updated = client.post(f"/api/v1/projects/{writing['id']}", headers=headers, json={
            "expected_revision": writing["revision"], "defaults_from_conversation": source})
        assert updated.status_code == 200, updated.text
        assert updated.json()["defaults"] == {"provider_id": "ollama", "model_ref": "model:ollama:qwen3.8:27b",
                                              "agent_profile_id": profile["id"], "approval_mode": "approve",
                                              "workspace_id": folder.id}
        # The page names the agent and folder as the person knows them.
        assert updated.json()["default_names"] == {"agent": profile["display_name"], "folder": folder.name}

        created = _command(client, headers, "conversation.create", {"title": "Next", "project_id": writing["id"]})
        chat = created.json()["conversation_id"]
        assert threads._get_thread_model_override(chat) == "model:ollama:qwen3.8:27b"
        assert [item.resource_id for item in conversation_resources.list_bindings(chat).bindings] == [folder.id]

        missing = client.post(f"/api/v1/projects/{writing['id']}", headers=headers, json={
            "expected_revision": updated.json()["revision"], "defaults_from_conversation": "no-such-chat"})
        assert missing.status_code == 404


def test_settings_chosen_in_the_projects_card_are_checked_as_a_chats_own_choice_is(service, tmp_path, monkeypatch):
    """5.6 P10: the card sets model, agent, approval level and code folder. An agent that is off, a folder that
    isn't there or a model that isn't one is refused and nothing changes; Hands-off becomes Auto; the provider
    comes from the model; a default that has since gone doesn't stop another changing."""
    from row_bot import agent_profiles, threads
    from row_bot.developer import storage

    monkeypatch.setattr(storage, "DEVELOPER_DIR", tmp_path / "developer")
    monkeypatch.setattr(storage, "WORKSPACES_PATH", tmp_path / "developer" / "workspaces.json")
    (tmp_path / "essays").mkdir()
    folder = storage.add_or_update_local_workspace(str(tmp_path / "essays"))
    profile = next(item for item in agent_profiles.list_agent_profiles() if item.get("enabled", True))

    def chose(client, headers, project: dict, defaults: dict):
        return client.post(f"/api/v1/projects/{project['id']}", headers=headers,
                           json={"expected_revision": project["revision"], "defaults": defaults})

    with _client(service) as client:
        _, headers = bootstrap(client)
        writing = _project(client, headers, "Writing")
        saved = chose(client, headers, writing, {
            "provider_id": "someone-else", "model_ref": "model:ollama:qwen3.8:27b",
            "agent_profile_id": profile["id"], "approval_mode": "approve", "workspace_id": folder.id})
        assert saved.status_code == 200, saved.text
        writing = saved.json()
        assert writing["defaults"] == {"provider_id": "ollama", "model_ref": "model:ollama:qwen3.8:27b",
                                       "agent_profile_id": profile["id"], "approval_mode": "approve",
                                       "workspace_id": folder.id}
        # Hands-off is refused with its reason, when a project is made too: no caller thinks it was kept.
        made = client.post("/api/v1/projects", headers=headers, json={"name": "Chores",
                                                                       "defaults": {"approval_mode": "full"}})
        assert (made.status_code, made.json()["code"]) == (422, "project_default_hands_off")

        for refused, status, code in (
            ({"approval_mode": "full"}, 422, "project_default_hands_off"),
            ({"agent_profile_id": "no-such-agent"}, 409, "profile_unavailable"),
            ({"workspace_id": "no-such-folder"}, 404, "resource_unavailable"),
            ({"model_ref": "qwen3.8:27b"}, 422, "invalid_command"),
        ):
            answer = chose(client, headers, writing, {**writing["defaults"], **refused})
            assert (answer.status_code, answer.json()["code"]) == (status, code), answer.text
        [listed] = client.get("/api/v1/projects", headers=headers).json()["items"]
        assert (listed["defaults"], listed["revision"]) == (writing["defaults"], writing["revision"])

        # The folder goes away: changing the model alone still saves, and the folder is kept as it was.
        monkeypatch.setattr(storage, "get_workspace", lambda _id: None)
        moved = chose(client, headers, writing, {**writing["defaults"], "model_ref": "model:anthropic:claude-opus-5-5"})
        assert moved.status_code == 200, moved.text
        assert moved.json()["defaults"]["provider_id"] == "anthropic"
        assert moved.json()["defaults"]["workspace_id"] == folder.id

        created = _command(client, headers, "conversation.create", {"title": "Next", "project_id": writing["id"]})
        chat = created.json()["conversation_id"]
        assert threads._get_thread_model_override(chat) == "model:anthropic:claude-opus-5-5"
        assert threads._get_thread_approval_mode_raw(chat) == "approve"


# What 5.5.x reads, copied from the v5.5.1 tag (src/row_bot/conversation_resources.py and
# application/client_platform.py). A 5.5.x build refuses a binding outside these, and then lists no chat at all.
_KINDS_5_5 = {"workspace", "artifact"}
_ROLES_5_5 = {"context", "primary", "reference", "output"}
_BOUND_5_5 = ("EXISTS(SELECT 1 FROM json_each(CASE WHEN json_valid(resource_bindings_json) "
              "THEN resource_bindings_json ELSE '[]' END) WHERE json_extract(value,'$.kind')='{}')")
_CODE_THREAD_5_5 = "(COALESCE(thread_type,'')='code' OR COALESCE(developer_workspace_id,'')<>'')"
_DESIGN_5_5 = f"(COALESCE(project_id,'')<>'' OR {_BOUND_5_5.format('artifact')})"
_CODE_5_5 = (f"((COALESCE(project_id,'')='' AND {_CODE_THREAD_5_5}) OR {_BOUND_5_5.format('workspace')} "
             "OR (COALESCE(resource_bindings_json,'')='' AND (COALESCE(developer_workspace_id,'')<>'' "
             "OR COALESCE(project_workspace_id,'')<>'')))")
_WORKFLOW_5_5 = (f"(COALESCE(project_id,'')='' AND NOT {_CODE_THREAD_5_5} "
                 "AND thread_id IN (SELECT value FROM json_each(:workflows)))")
_GROUPS_5_5 = {"all": "1=1", "pinned": "COALESCE(pinned_at,'')<>''", "artifact": _DESIGN_5_5,
               "workspace": _CODE_5_5, "workflow": _WORKFLOW_5_5,
               "chat": f"NOT {_DESIGN_5_5} AND NOT {_CODE_5_5} AND NOT {_WORKFLOW_5_5}"}
_LIST_5_5 = ("SELECT thread_id,CASE WHEN COALESCE(pinned_at,'')<>'' THEN 1 ELSE 0 END AS pinned,"
             "COALESCE(updated_at,'') AS recent FROM thread_meta "
             "WHERE COALESCE(deleted_at,'')='' AND COALESCE(thread_type,'')<>'proactive' AND ({}) "
             "ORDER BY pinned DESC,recent DESC,thread_id DESC LIMIT :limit")
_SEARCH_5_5 = ("SELECT thread_id,name FROM thread_meta WHERE COALESCE(thread_type,'')<>'proactive' "
               "ORDER BY CASE WHEN COALESCE(pinned_at,'')<>'' THEN 1 ELSE 0 END DESC,"
               "COALESCE(updated_at,'') DESC,thread_id DESC")


def test_a_5_5_build_still_lists_searches_and_opens_every_chat_of_a_database_with_projects(service):
    from row_bot import chat_projects, threads

    plain, design, code, kept, deleted = _chats("Plain", "Design", "Code", "Kept", "Deleted")
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        for chat, kind, role in ((design, "artifact", "reference"), (code, "workspace", "primary")):
            conn.execute("UPDATE thread_meta SET resource_bindings_json=? WHERE thread_id=?", (json.dumps([
                {"binding_id": f"binding-{kind}", "kind": kind, "resource_id": f"{kind}-1", "role": role,
                 "revision": "1"}]), chat))
    writing = chat_projects.create_project("Writing", instructions="Short answers.",
                                           defaults={"workspace_id": "workspace-1", "approval_mode": "auto"})
    garden = chat_projects.create_project("Garden")
    chat_projects.move_conversations([plain, design, code], writing["id"])
    chat_projects.move_conversations([kept, deleted], garden["id"])
    chat_projects.update_project(garden["id"], expected_revision=garden["revision"], archived=True)
    with _client(service) as client:
        _, headers = bootstrap(client)
        assert _command(client, headers, "conversation.create",
                        {"title": "New", "project_id": writing["id"]}).status_code == 200
    chat_projects.hold_deletion(garden["id"])

    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        everyone = {row["thread_id"] for row in conn.execute("SELECT thread_id FROM thread_meta")}
        for group, condition in _GROUPS_5_5.items():
            conn.execute(_LIST_5_5.format(condition), {"limit": 201, "workflows": "[]"}).fetchall()
        assert {row[0] for row in conn.execute(_LIST_5_5.format("1=1"), {"limit": 201, "workflows": "[]"})} \
            == everyone
        assert {row[0] for row in conn.execute(_SEARCH_5_5)} == everyone
        # Opening a chat reads its whole row by name; every binding stays one 5.5.x knows.
        for row in conn.execute("SELECT * FROM thread_meta"):
            for binding in json.loads(row["resource_bindings_json"] or "[]"):
                assert binding["kind"] in _KINDS_5_5 and binding["role"] in _ROLES_5_5, binding
    assert len(everyone) == 6


def test_run_from_one_chat_makes_the_projects_coordinator_once(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        writing = _project(client, headers, "Writing", defaults={"approval_mode": "approve"})
        made = _command(client, headers, "conversation.create", {"project_id": writing["id"], "coordinator": True})
        assert made.status_code == 200, made.text
        coordinator = made.json()["conversation_id"]
        opened = client.get(f"/api/v1/conversations/{coordinator}", headers=headers).json()
        assert (opened["title"], opened["project_id"]) == ("Writing coordinator", writing["id"])
        # Its first message names a plain chat, but the coordinator keeps its role's name.
        from row_bot.application.conversation_naming import name_first_message
        name_first_message(coordinator, "Coordinate this: a short essay on tides in three sections")
        opened = client.get(f"/api/v1/conversations/{coordinator}", headers=headers).json()
        assert opened["title"] == "Writing coordinator"
        listed = client.get("/api/v1/projects", headers=headers).json()["items"]
        assert [item["coordinator_id"] for item in listed] == [coordinator]

        again = _command(client, headers, "conversation.create", {"project_id": writing["id"], "coordinator": True})
        assert again.json()["conversation_id"] == coordinator, "pressed again, it opens the one it has"
        alone = _command(client, headers, "conversation.create", {"coordinator": True})
        assert alone.status_code == 422, "a coordinator is a project's"

        _move(client, headers, [coordinator], "")
        assert client.get("/api/v1/projects", headers=headers).json()["items"][0]["coordinator_id"] is None


def test_a_profile_from_an_earlier_5_6_build_gains_the_coordinator_column(service):
    from row_bot import chat_projects, threads

    writing = chat_projects.create_project("Writing")
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        conn.execute("ALTER TABLE chat_projects DROP COLUMN coordinator_id")
    threads._initialised_dbs.discard(str(threads.DB_PATH))
    threads._ensure_thread_db()
    assert chat_projects.get_project(writing["id"])["coordinator_id"] is None
