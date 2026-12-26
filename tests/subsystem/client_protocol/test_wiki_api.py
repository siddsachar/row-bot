"""Authenticated, path-free Wiki API over explicit local folder grants."""
from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from row_bot.api.v1.routes import create_client_platform_app
from row_bot.api.v1.security import ClientSecurity
from row_bot.application.folder_selections import FolderSelections
from tests.integration.wiki_vault.conftest import wiki_stack  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_application import _isolated_service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app
from tests.helpers.access import person_window

pytestmark = pytest.mark.subsystem


@pytest.fixture
def api(wiki_stack, monkeypatch):  # noqa: F811
    from row_bot import tasks
    from row_bot.runtime import admissions

    monkeypatch.setattr(tasks, "_DB_PATH", wiki_stack["data_dir"] / "tasks.db")
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    admissions.instance_identity()
    wiki_stack["wiki_vault"].set_enabled(True)
    clock = [100.0]
    service = _isolated_service()
    security = ClientSecurity(instance_id=service.instance_id, clock=lambda: clock[0])
    picked = [wiki_stack["vault"]]
    selections = FolderSelections(picker=lambda: picked[0], clock=lambda: clock[0])
    app = create_client_platform_app(service, security=security,
        choices=lambda: {"models": [], "capabilities": []}, folder_selections=selections, session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345)) as client:
        _, headers = bootstrap(client)
        yield wiki_stack, client, headers, clock, picked


def link_folder(link: Path, target: Path) -> None:
    if sys.platform == "win32":  # a symlink needs a privilege; a junction doesn't
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def grant(api) -> str:
    _stack, client, headers, _clock, _picked = api
    response = client.post("/api/v1/resources/folder-selection", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["grant_id"]


def review(api, folder_grant: str, action: str, payload: dict) -> dict:
    _stack, client, headers, _clock, _picked = api
    response = client.post("/api/v1/settings/wiki/review", headers=headers,
        json={"action": action, "folder_grant": folder_grant, "payload": payload})
    assert response.status_code == 200, response.text
    return response.json()


def command(api, folder_grant: str, action: str, payload: dict, reviewed: dict,
            *, identity: str | None = None):
    _stack, client, headers, _clock, _picked = api
    identity = identity or str(uuid4())
    return client.post("/api/v1/settings/wiki/commands",
        headers={**headers, "Idempotency-Key": identity}, json={
            "command_id": identity,
            "client_session_id": headers["X-Client-Session"],
            "type": action,
            "expected_revision": "0",
            "payload": {**payload, "review_id": reviewed["review_id"],
                        "folder_grant": folder_grant},
        })


def saved_status(api) -> dict:
    """What Settings reads as it opens: no folder is chosen in this window."""
    stack, client, headers, _clock, _picked = api
    response = client.get("/api/v1/settings/wiki", headers=headers)
    assert response.status_code == 200, response.text
    assert str(stack["vault"]) not in response.text
    return response.json()


def test_on_this_computer_the_saved_vault_is_checked_without_choosing_it_again(api):
    stack, client, headers, _clock, _picked = api
    kept, edited = (stack["kg"].save_entity("person", name, "A saved description long enough for an article.")
                    for name in ("Kept as written", "Edited in the vault"))
    stack["wiki_vault"].export_entities_projection([kept, edited])
    before = saved_status(api)
    assert (before["availability"], before["enabled"], before["articles"], before["edited"]) == ("available", True, 2, 0)
    article = next(path for path in (stack["vault"] / "wiki").rglob("*.md") if "Edited" in path.name)
    text = article.read_text(encoding="utf-8")
    article.write_text(text.replace("long enough", "changed by the person, and long enough"), encoding="utf-8")
    after = saved_status(api)
    assert (after["articles"], after["edited"]) == (2, 1)
    # Only the counts: nothing here can be opened, written or synced with.
    assert after["scope_id"] is None
    assert article.read_text(encoding="utf-8") != text


def article_counts(api) -> tuple[int, int, int]:
    """The three places that say how many: Settings' row, its status line, and Row-Bot's checks and answers."""
    from row_bot.application.settings_snapshot import _wiki

    stack = api[0]
    return (_wiki(stack["data_dir"])["articles"], saved_status(api)["articles"],
            stack["wiki_vault"].get_vault_stats()["articles"])


def test_every_place_counts_the_articles_row_bot_wrote_and_nothing_else(api):
    stack, client, headers, _clock, _picked = api
    folder = stack["vault"] / "wiki"
    long = "A saved description long enough for an article of its own in the vault."
    stack["wiki_vault"].export_entities_projection([
        *(stack["kg"].save_entity("person", name, long) for name in ("Kept as written", "Edited here", "Taken away")),
        stack["kg"].save_entity("place", "Short", "Too short.")])
    assert {path.name for path in folder.rglob("*.md")} >= {"_index.md", "Edited here.md"}  # Row-Bot's own lists.
    assert article_counts(api) == (3, 3, 3)
    # A person's own notes stay theirs: Row-Bot never wrote, changes or syncs them.
    (folder / "person" / "My own note.md").write_text("# Mine", encoding="utf-8")
    (folder / "Recipes").mkdir()
    (folder / "Recipes" / "Soup.md").write_text("# Soup", encoding="utf-8")
    assert article_counts(api) == (3, 3, 3)
    edited = folder / "person" / "Edited here.md"
    edited.write_text(edited.read_text(encoding="utf-8").replace("long enough", "changed, and long enough"), encoding="utf-8")
    (folder / "person" / "Taken away.md").unlink()
    assert article_counts(api) == (2, 2, 2)
    status = saved_status(api)
    assert (status["edited"], status["conflicts"]) == (1, 1)  # The one taken away waits for a review.
    # Going through them still lists every file, whoever wrote it.
    listed = client.get("/api/v1/settings/wiki/articles", headers=headers, params={"folder_grant": grant(api)}).json()
    assert listed["total"] == len(list(folder.rglob("*.md"))) + 1
    assert {"My own note", "Soup", "_index", "Taken away"} <= {item["title"] for item in listed["items"]}


def test_a_vault_from_before_row_bot_kept_a_record_counts_its_files_without_the_lists(api):
    stack = api[0]
    folder = stack["vault"] / "wiki"
    stack["wiki_vault"].export_entity(stack["kg"].save_entity("person", "Older", "Long enough for an article of its own."))
    (folder / ".row-bot-ownership.json").unlink()
    (folder / "person" / "_index.md").write_text("# People", encoding="utf-8")
    assert article_counts(api) == (1, 1, 1)
    # A record that can't be read never stops the page.
    (folder / ".row-bot-ownership.json").write_text("{", encoding="utf-8")
    snapshot, status, stats = article_counts(api)
    assert (snapshot, status, stats) == (1, None, 1)


def test_reading_or_writing_the_vault_from_settings_still_needs_the_folder_chosen(api):
    stack, client, headers, _clock, _picked = api
    stack["kg"].save_entity("person", "Never written", "A saved description long enough for an article.")
    status = saved_status(api)
    assert client.get("/api/v1/settings/wiki/articles", headers=headers).status_code == 422
    for made_up in ("configured-vault", "saved-vault", str(stack["vault"])):
        assert client.get("/api/v1/settings/wiki/articles", headers=headers,
                          params={"folder_grant": made_up}).status_code in {403, 409}
        for action, payload in (("wiki.rebuild", {}), ("wiki.configure", {"enabled": False})):
            refused = client.post("/api/v1/settings/wiki/review", headers=headers, json={
                "action": action, "folder_grant": made_up, "payload": {"revision": status["revision"], **payload}})
            assert refused.status_code in {403, 409}, refused.text
    assert saved_status(api)["enabled"] is True


@pytest.mark.parametrize("what", ["gone", "a file", "a link", "a linked parent", "on the network", "swapped while read"])
def test_a_saved_vault_that_isnt_the_plain_folder_it_was_is_not_read(api, tmp_path, monkeypatch, what):
    stack, _client, _headers, _clock, _picked = api
    from row_bot.application import wiki_commands

    wiki, vault = stack["wiki_vault"], stack["vault"]
    wiki.export_entities_projection([stack["kg"].save_entity("person", "Private article", "Long enough to be written.")])
    assert saved_status(api)["articles"] == 1
    moved = tmp_path / "moved"
    saved_as = lambda path: wiki._save_config({**wiki._load_config(), "vault_path": path})  # noqa: E731
    if what == "on the network":
        saved_as("//somewhere/else/vault")
        monkeypatch.setattr(wiki_commands, "directory_identity", lambda *_a, **_k: pytest.fail("Asked a network folder"))
    elif what == "swapped while read":
        read = wiki_commands._inventory

        def swap(scope):
            rows = read(scope)
            vault.rename(moved)
            vault.mkdir()
            return rows

        monkeypatch.setattr(wiki_commands, "_inventory", swap)
    elif what == "a linked parent":
        real = tmp_path / "real"
        real.mkdir()
        vault.rename(real / "vault")
        link_folder(tmp_path / "linked", real)
        saved_as(str(tmp_path / "linked" / "vault"))
    else:
        vault.rename(moved)
        if what == "a file":
            vault.write_text("not a folder", encoding="utf-8")
        elif what == "a link":
            link_folder(vault, moved)
    status = saved_status(api)
    assert (status["availability"], status["articles"], status["edited"]) == ("unavailable", None, None)
    assert status["enabled"] is True  # the switch still says what is saved


def test_a_vault_that_is_off_is_not_read(api, monkeypatch):
    stack, _client, _headers, _clock, _picked = api
    from row_bot.application import wiki_commands

    stack["wiki_vault"].set_enabled(False)
    monkeypatch.setattr(wiki_commands, "_inventory", lambda _scope: pytest.fail("Read a vault that is off"))
    status = saved_status(api)
    assert (status["enabled"], status["articles"]) == (False, None)


def test_another_device_is_told_nothing_about_the_vault_folder(wiki_stack, monkeypatch):  # noqa: F811
    from row_bot.application import wiki_commands

    wiki_stack["wiki_vault"].set_enabled(True)
    monkeypatch.setattr(wiki_commands, "_inventory", lambda _scope: pytest.fail("Read the vault for another device"))
    client, _service, _active = client_app(remote=True)
    with client:
        _handshake, headers = bootstrap(client)
        response = client.get("/api/v1/settings/wiki", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["availability"] == "scope_required"
    assert response.json()["articles"] is None and response.json()["scope_id"] is None


def test_a_folder_chosen_in_the_window_can_be_acted_on(api):
    stack, client, headers, _clock, _picked = api
    selected = grant(api)
    scoped = client.get("/api/v1/settings/wiki", headers=headers,
        params={"folder_grant": selected})
    assert scoped.status_code == 200, scoped.text
    assert scoped.json()["availability"] == "available"
    assert scoped.json()["scope_id"] and str(stack["vault"]) not in scoped.text


def test_local_owner_can_open_only_the_configured_folder_through_typed_result(api, monkeypatch):
    _stack, client, headers, _clock, _picked = api
    from row_bot.application import wiki_commands

    calls = []
    monkeypatch.setattr(
        wiki_commands,
        "open_configured_wiki_folder",
        lambda *, validate: (validate(), calls.append(True), {"status": "opened"})[-1],
    )
    response = client.post("/api/v1/settings/wiki/open-folder", headers=headers)
    assert response.status_code == 200 and response.json() == {"status": "opened"}
    assert calls == [True]


def test_a_vault_picked_in_the_desktop_window_is_claimed_once_as_a_folder_grant(tmp_path):
    """The desktop server runs apart from its window, so Browse picks there (B280)."""
    from tests.subsystem.client_protocol.test_protocol_security import _native_proof

    vault = tmp_path / "Private Vault"
    vault.mkdir()
    local, _service, _active = client_app()
    remote, _remote_service, _remote_active = client_app(remote=True)
    with local, remote:
        _handshake, remote_headers = bootstrap(remote)
        denied = remote.post("/api/v1/resources/folder-selection/claim", headers=remote_headers,
                             json={"reference": "x" * 43})
        assert denied.status_code == 403
        proof, headers = _native_proof(local)

        def pick(intent: str, destination: str) -> str:
            picked = local.post("/api/v1/native/selections/complete", headers={"Origin": "http://localhost"},
                                json={**proof, "selection_kind": "folder", "intent_id": str(uuid4()),
                                      "intent": intent, "conversation_id": None,
                                      "destination": destination, "path": str(vault)})
            assert picked.status_code == 200, picked.text
            return picked.json()["reference"]

        reference = pick("settings_folder", "settings")
        claimed = local.post("/api/v1/resources/folder-selection/claim", headers=headers,
                             json={"reference": reference})
        assert claimed.status_code == 200, claimed.text
        assert claimed.json()["status"] == "selected" and claimed.json()["name"] == "Private Vault"
        assert str(vault) not in claimed.text
        again = local.post("/api/v1/resources/folder-selection/claim", headers=headers,
                           json={"reference": reference})
        assert again.status_code == 409
        # A pick made for something else is never a setting's folder.
        other = local.post("/api/v1/resources/folder-selection/claim", headers=headers,
                           json={"reference": pick("migration_source", "migration")})
        assert other.status_code != 200


def test_opening_the_vault_folder_is_the_desktop_apps_on_this_computer():
    """The file manager opens on this computer's screen: another device gets a
    capability error, not an authority refusal."""
    client, _service, _active = client_app(remote=True)
    with client:
        _handshake, headers = bootstrap(client)
        response = client.post("/api/v1/settings/wiki/open-folder", headers=headers)
    assert response.status_code == 409
    assert response.json()["code"] == "desktop_only"


def test_articles_open_without_import_or_path_disclosure(api, monkeypatch):
    stack, client, headers, _clock, _picked = api
    entity = stack["kg"].save_entity(
        "person", "Reviewed API article", "The saved database version is long enough for an article."
    )
    stack["wiki_vault"].export_entities_projection([entity])
    selected = grant(api)
    page = client.get("/api/v1/settings/wiki/articles", headers=headers,
        params={"folder_grant": selected})
    assert page.status_code == 200, page.text
    matching = [item for item in page.json()["items"] if item["entity_id"] == entity["id"]]
    assert matching, page.text
    item = matching[0]
    monkeypatch.setattr(stack["wiki_vault"], "sync_article",
        lambda *_a, **_k: pytest.fail("Passive open imported content"))
    opened = client.get(f"/api/v1/settings/wiki/articles/{item['article_id']}",
        headers=headers, params={"folder_grant": selected})
    assert opened.status_code == 200, opened.text
    assert opened.json()["entity_id"] == entity["id"]
    assert str(stack["vault"]) not in page.text + opened.text


@pytest.mark.slow
def test_a_vault_of_many_articles_reads_within_its_bound_when_memory_reads_are_slow(api, monkeypatch):
    """A 660-article vault took ~4 s with one memory read per article, past the 2 s bound (B280)."""
    import types
    from row_bot import knowledge_views
    from row_bot.application import wiki_commands

    stack, client, headers, _clock, _picked = api
    entities = [stack["kg"].save_entity("concept", f"Many articles {index}", "A saved memory long enough.")
                for index in range(22)]
    stack["wiki_vault"].export_entities_projection(entities)
    now = [0.0]
    monkeypatch.setattr(wiki_commands, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    read = knowledge_views._read

    def slow_read(*args, **kwargs):
        now[0] += 0.1  # each memory read costs a tenth of a second
        return read(*args, **kwargs)

    monkeypatch.setattr(knowledge_views, "_read", slow_read)
    status = client.get("/api/v1/settings/wiki", headers=headers, params={"folder_grant": grant(api)})
    assert status.status_code == 200, status.text
    assert status.json()["availability"] == "available"
    assert status.json()["articles"] >= 22


def test_reviewed_rebuild_replays_original_receipt_without_republication(api, monkeypatch):
    stack, client, headers, _clock, _picked = api
    stack["kg"].save_entity("person", "Rebuild API article", "Saved database version")
    selected = grant(api)
    status = client.get("/api/v1/settings/wiki", headers=headers,
        params={"folder_grant": selected}).json()
    payload = {"revision": status["revision"]}
    reviewed = review(api, selected, "wiki.rebuild", payload)
    identity = str(uuid4())
    first = command(api, selected, "wiki.rebuild", payload, reviewed, identity=identity)
    assert first.status_code == 200 and first.json()["status"] == "completed", first.text
    monkeypatch.setattr(stack["wiki_vault"], "rebuild_vault",
        lambda **_k: pytest.fail("Original command replayed the rebuild"))
    duplicate = command(api, selected, "wiki.rebuild", payload, reviewed, identity=identity)
    receipt = client.get(f"/api/v1/settings/wiki/commands/{identity}", headers=headers,
        params={"folder_grant": selected})
    assert duplicate.status_code == receipt.status_code == 200
    assert duplicate.json() == receipt.json() == first.json()
    assert str(stack["vault"]) not in receipt.text


def test_expired_folder_grant_blocks_effect_before_admission(api):
    _stack, client, headers, clock, _picked = api
    selected = grant(api)
    status = client.get("/api/v1/settings/wiki", headers=headers,
        params={"folder_grant": selected}).json()
    payload = {"revision": status["revision"], "enabled": False}
    reviewed = review(api, selected, "wiki.configure", payload)
    clock[0] += 301
    response = command(api, selected, "wiki.configure", payload, reviewed)
    assert response.status_code in {403, 409}, response.text
    assert response.json()["code"] in {"capability_revoked", "approval_expired"}


def test_newly_selected_vault_can_be_configured_without_being_read_first(api, tmp_path):
    stack, client, headers, _clock, picked = api
    fresh = tmp_path / "fresh-vault"
    fresh.mkdir()
    # The picker changes explicitly; merely opening status never reconfigures it.
    picked[0] = fresh
    response = client.post("/api/v1/resources/folder-selection", headers=headers)
    assert response.status_code == 200, response.text
    selected = response.json()["grant_id"]
    status = client.get("/api/v1/settings/wiki", headers=headers,
        params={"folder_grant": selected})
    assert status.status_code == 200 and status.json()["availability"] == "available"
    assert Path(stack["wiki_vault"]._load_config()["vault_path"]) != fresh
