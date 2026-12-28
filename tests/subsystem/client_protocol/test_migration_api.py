"""Explicit migration scans stay local, read only and redacted."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from row_bot.application import client_migration
from row_bot.migration.fixtures import create_realistic_hermes_home
from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def test_migration_scan_is_read_only_redacted_and_scoped_to_disposable_paths(tmp_path):
    source = create_realistic_hermes_home(tmp_path / "source")
    target = tmp_path / "target"
    before = {str(path.relative_to(source)): path.read_bytes() for path in source.rglob("*") if path.is_file()}
    preview = client_migration.scan_migration(
        owner_id="local", provider="hermes", source=str(source), target=str(target),
    )
    assert preview["source_found"] is True
    assert preview["summary"]["total"] == len(preview["items"])
    assert preview["summary"]["selected"] > 0
    assert any(item["category"] == "api_keys" and not item["selected"] for item in preview["items"])
    assert not target.exists()
    assert before == {str(path.relative_to(source)): path.read_bytes() for path in source.rglob("*") if path.is_file()}
    encoded = json.dumps(preview)
    assert "sk-hermes-three-month-user" not in encoded
    assert "linear-secret-token" not in encoded


def test_migration_scan_rejects_overlap_and_missing_source(tmp_path):
    source = create_realistic_hermes_home(tmp_path / "source")
    with pytest.raises(Exception, match="invalid_migration_selection"):
        client_migration.scan_migration(
            owner_id="local", provider="hermes", source=str(source), target=str(source / "target"),
        )
    with pytest.raises(Exception, match="invalid_migration_selection"):
        client_migration.scan_migration(
            owner_id="local", provider="hermes", source=str(tmp_path / "missing"), target=str(tmp_path / "target"),
        )


@pytest.mark.slow
def test_migration_scan_api_reads_the_source_only_when_asked_from_any_device(tmp_path, monkeypatch):
    source = create_realistic_hermes_home(tmp_path / "source")
    target = tmp_path / "target"
    calls = []
    original = client_migration.scan_migration

    def observed(**kwargs):
        calls.append(kwargs["provider"])
        return original(**kwargs)

    monkeypatch.setattr(client_migration, "scan_migration", observed)
    remote, _, active = client_app(remote=True)
    body = {"provider": "hermes", "source": str(source), "target": str(target), "include_secrets": False}
    with remote:
        _, remote_headers = bootstrap(remote)
        assert calls == []
        result = remote.post("/api/v1/system/migration/scan", headers=remote_headers, json=body)
        active["value"] = False
        assert remote.post("/api/v1/system/migration/scan", headers=remote_headers, json=body).status_code == 401
    assert result.status_code == 200, result.text
    assert result.json()["summary"]["selected"] > 0
    assert calls == ["hermes"]
    assert not target.exists()


def test_migration_apply_exact_selection_receipt_and_duplicate(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
    source = create_realistic_hermes_home(tmp_path / "source")
    target = tmp_path / "target"
    preview = client_migration.scan_migration(owner_id="owner-a", provider="hermes", source=str(source), target=str(target))
    item = next(item for item in preview["items"] if item["category"] == "identity" and item["status"] == "planned")
    chosen = [item["id"]]
    review = client_migration.review_migration_apply(
        owner_id="owner-a", plan_id=preview["plan_id"], revision=preview["revision"],
        selected_ids=chosen, overwrite=False,
    )
    assert review["selected"] == 1
    assert review["backup_required"] is True
    command_id = str(uuid4())
    args = dict(owner_id="owner-a", command_id=command_id, plan_id=preview["plan_id"],
                revision=preview["revision"], review_digest=review["review_digest"],
                selected_ids=chosen, overwrite=False, confirmed=True)
    receipt = client_migration.apply_selected_migration(**args)
    assert receipt["status"] == "completed"
    assert receipt["summary"]["migrated"] == 1
    assert receipt["command_id"] == command_id
    assert client_migration.apply_selected_migration(**args) == receipt
    assert len(list(target.glob("migration-reports/*"))) == 1
    assert not (target / "migration-reports" / "sessions").exists()
    encoded = json.dumps(receipt)
    assert str(source) not in encoded
    assert str(target) not in encoded
    with pytest.raises(Exception, match="migration_command_conflict"):
        client_migration.apply_selected_migration(**{**args, "selected_ids": []})


def test_migration_apply_rejects_stale_denied_and_unconfirmed(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
    source = create_realistic_hermes_home(tmp_path / "source")
    target = tmp_path / "target"
    preview = client_migration.scan_migration(owner_id="owner-b", provider="hermes", source=str(source), target=str(target))
    chosen = [next(item["id"] for item in preview["items"] if item["category"] == "identity" and item["status"] == "planned")]
    params = dict(owner_id="owner-b", plan_id=preview["plan_id"], revision=preview["revision"],
                  selected_ids=chosen, overwrite=False)
    with pytest.raises(Exception, match="migration_plan_missing"):
        client_migration.review_migration_apply(**{**params, "owner_id": "other-owner"})
    review = client_migration.review_migration_apply(**params)
    command = dict(**params, command_id=str(uuid4()), review_digest=review["review_digest"], confirmed=False)
    with pytest.raises(Exception, match="migration_confirmation_required"):
        client_migration.apply_selected_migration(**command)
    assert not target.exists()
    (source / "SOUL.md").write_text("changed after preview", encoding="utf-8")
    with pytest.raises(Exception, match="migration_changed"):
        client_migration.apply_selected_migration(**{**command, "confirmed": True})
    assert not target.exists()


def test_migration_api_review_apply_and_recover_from_another_device(tmp_path, monkeypatch):
    """One owner: a paired phone or a server session imports as this computer does."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
    source = create_realistic_hermes_home(tmp_path / "source")
    target = tmp_path / "target"
    local, _, _ = client_app()
    remote, _, active = client_app(remote=True)
    with local, remote:
        _, local_headers = bootstrap(local)
        _, headers = bootstrap(remote)
        scan = remote.post("/api/v1/system/migration/scan", headers=headers, json={
            "provider": "hermes", "source": str(source), "target": str(target),
        })
        assert scan.status_code == 200, scan.text
        preview = scan.json()
        chosen = [next(item["id"] for item in preview["items"] if item["category"] == "identity" and item["status"] == "planned")]
        request = {"plan_id": preview["plan_id"], "revision": preview["revision"],
                   "selected_ids": chosen, "overwrite": False}
        review = remote.post("/api/v1/system/migration/review", headers=headers, json=request)
        assert review.status_code == 200, review.text
        command_id = str(uuid4())
        body = {**request, "command_id": command_id,
                "review_digest": review.json()["review_digest"], "confirmed": True}
        assert not target.exists()
        assert remote.post("/api/v1/system/migration/apply", headers=headers, json=body).status_code == 409
        executed = remote.post("/api/v1/system/migration/apply", headers={**headers, "idempotency-key": command_id}, json=body)
        assert executed.status_code == 200, executed.text
        receipt = executed.json()
        assert receipt["summary"]["migrated"] == 1
        repeat = remote.post("/api/v1/system/migration/apply", headers={**headers, "idempotency-key": command_id}, json=body)
        assert repeat.json() == receipt
        recovered = remote.get(f"/api/v1/system/migration/apply/{command_id}", headers=headers)
        assert recovered.json() == receipt
        # The owner's other devices read the same receipt.
        assert local.get(f"/api/v1/system/migration/apply/{command_id}", headers=local_headers).json() == receipt
        active["value"] = False
        assert remote.get(f"/api/v1/system/migration/apply/{command_id}", headers=headers).status_code == 401


def test_migration_interruption_keeps_durable_original_command(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
    source = create_realistic_hermes_home(tmp_path / "source")
    target = tmp_path / "target"
    preview = client_migration.scan_migration(owner_id="local", provider="hermes", source=str(source), target=str(target))
    chosen = [next(item["id"] for item in preview["items"] if item["category"] == "identity" and item["status"] == "planned")]
    request = dict(owner_id="local", plan_id=preview["plan_id"], revision=preview["revision"],
                   selected_ids=chosen, overwrite=False)
    review = client_migration.review_migration_apply(**request)
    command_id = str(uuid4())
    command = dict(**request, command_id=command_id, review_digest=review["review_digest"], confirmed=True)
    calls = []

    def interrupted(*_args, **_kwargs):
        calls.append("attempt")
        raise RuntimeError("synthetic interruption")

    monkeypatch.setattr(client_migration, "apply_migration_plan", interrupted)
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        client_migration.apply_selected_migration(**command)
    receipt = client_migration.read_migration_receipt(command_id=command_id)
    assert receipt["status"] == "interrupted"
    assert client_migration.apply_selected_migration(**command) == receipt
    assert calls == ["attempt"]
    assert not target.exists()


def test_migration_conflict_requires_explicit_overwrite_and_preserves_restore_copy(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
    source = create_realistic_hermes_home(tmp_path / "source")
    target = tmp_path / "target"
    target.mkdir()
    original = json.dumps({"identity": {"personality": "Existing persona."}})
    (target / "user_config.json").write_text(original, encoding="utf-8")
    preview = client_migration.scan_migration(owner_id="local", provider="hermes", source=str(source), target=str(target))
    conflict = next(item for item in preview["items"] if item["id"] == "identity:personality")
    assert conflict["status"] == "conflict"
    assert conflict["target"] == "Settings › Preferences › Personality"
    params = dict(owner_id="local", plan_id=preview["plan_id"], revision=preview["revision"], selected_ids=[conflict["id"]])
    with pytest.raises(Exception, match="invalid_migration_selection"):
        client_migration.review_migration_apply(**params, overwrite=False)
    review = client_migration.review_migration_apply(**params, overwrite=True)
    assert review["conflicts"] == 1
    receipt = client_migration.apply_selected_migration(
        **params, overwrite=True, command_id=str(uuid4()),
        review_digest=review["review_digest"], confirmed=True,
    )
    assert receipt["status"] == "completed"
    saved = json.loads((target / "user_config.json").read_text(encoding="utf-8"))
    assert saved["identity"]["personality"] == "Calm, direct, remembers commitments, prefers concise plans."
    backups = list((target / "migration-backups").glob("*/user_config.json"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == original
    shutil.copy2(backups[0], target / "user_config.json")
    assert (target / "user_config.json").read_text(encoding="utf-8") == original


def test_migration_finds_the_old_app_in_its_usual_folder(tmp_path, monkeypatch):
    """Parity row 53: the source is detected; only a home-relative place is shown."""
    from row_bot.migration.fixtures import create_realistic_openclaw_home

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert client_migration.detect_sources()["sources"] == [
        {"provider": "hermes", "label": "Hermes Agent", "found": False, "place": None},
        {"provider": "openclaw", "label": "OpenClaw", "found": False, "place": None},
    ]
    with pytest.raises(Exception, match="migration_source_not_found"):
        client_migration.scan_migration(owner_id="local", provider="hermes", source="",
                                        target=str(tmp_path / "target"))
    create_realistic_openclaw_home(home / ".clawdbot")
    (home / ".hermes").mkdir()  # an empty folder is not Hermes
    found = client_migration.detect_sources()["sources"]
    assert found == [
        {"provider": "hermes", "label": "Hermes Agent", "found": False, "place": None},
        {"provider": "openclaw", "label": "OpenClaw", "found": True, "place": "~/.clawdbot"},
    ]
    assert str(tmp_path) not in json.dumps(found)
    preview = client_migration.scan_migration(owner_id="local", provider="openclaw", source="",
                                              target=str(tmp_path / "target"))
    assert preview["source_found"] is True and preview["summary"]["total"] > 0
    assert not (tmp_path / "target").exists()


def test_migration_sources_name_the_usual_folders_on_the_computer_row_bot_runs_on(tmp_path, monkeypatch):
    """Any signed-in device reads them: the folders are on the computer Row-Bot runs on."""
    home = tmp_path / "home"
    create_realistic_hermes_home(home / ".hermes")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    local, _, _ = client_app()
    remote, _, _ = client_app(remote=True)
    with local, remote:
        _, headers = bootstrap(local)
        _, remote_headers = bootstrap(remote)
        elsewhere = remote.get("/api/v1/system/migration/sources", headers=remote_headers)
        result = local.get("/api/v1/system/migration/sources", headers=headers)
    assert result.status_code == elsewhere.status_code == 200, result.text
    assert result.json() == elsewhere.json()
    assert result.json()["sources"][0] == {"provider": "hermes", "label": "Hermes Agent",
                                           "found": True, "place": "~/.hermes"}


@pytest.mark.platform
def test_a_long_hermes_home_is_found_and_named_by_its_variable(tmp_path, monkeypatch):
    """W7: a HERMES_HOME deep under the home folder is detected; its path never reaches the page."""
    home = tmp_path / "home"
    deep = home / "Documents" / "assistants" / "hermes-agent-profiles" / "work-laptop-profile-2026" / "hermes"
    create_realistic_hermes_home(deep)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("HERMES_HOME", str(deep))
    local, _, _ = client_app()
    with local:
        _, headers = bootstrap(local)
        result = local.get("/api/v1/system/migration/sources", headers=headers)
    assert result.status_code == 200, result.text
    variable = "%HERMES_HOME%" if os.name == "nt" else "$HERMES_HOME"
    assert result.json()["sources"][0] == {"provider": "hermes", "label": "Hermes Agent",
                                           "found": True, "place": variable}
    assert "hermes-agent-profiles" not in result.text


def test_browse_picks_the_folder_once_and_a_rescan_reuses_that_preview(tmp_path, monkeypatch):
    """Parity row 53: Browse when the old app isn't in its usual folder; no path reaches the page."""
    from tests.subsystem.client_protocol.test_protocol_security import _native_proof

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "empty-home"))
    source = create_realistic_hermes_home(tmp_path / "elsewhere" / "hermes-copy")
    target = tmp_path / "target"
    local, _, _ = client_app()
    with local:
        proof, headers = _native_proof(local)
        picked = local.post("/api/v1/native/selections/complete", headers={"Origin": "http://localhost"},
                            json={**proof, "selection_kind": "folder", "intent_id": str(uuid4()),
                                  "intent": "migration_source", "conversation_id": None,
                                  "destination": "migration", "path": str(source)})
        assert picked.status_code == 200, picked.text
        assert str(source) not in picked.text
        grant = picked.json()["reference"]
        body = {"provider": "hermes", "target": str(target), "include_secrets": False}
        first = local.post("/api/v1/system/migration/scan", headers=headers, json={**body, "source_grant": grant})
        assert first.status_code == 200, first.text
        assert first.json()["source_found"] is True
        assert str(source) not in first.text
        # The grant is spent; a rescan with other choices names the preview instead.
        spent = local.post("/api/v1/system/migration/scan", headers=headers, json={**body, "source_grant": grant})
        assert spent.status_code == 409
        again = local.post("/api/v1/system/migration/scan", headers=headers,
                           json={**body, "include_secrets": True, "same_source_as": first.json()["plan_id"]})
        assert again.status_code == 200, again.text
        assert any(item["category"] == "api_keys" and item["selected"] for item in again.json()["items"])
        # Another app's pick kind or intent is refused.
        wrong = local.post("/api/v1/native/selections/complete", headers={"Origin": "http://localhost"},
                           json={**proof, "selection_kind": "file", "intent_id": str(uuid4()),
                                 "intent": "migration_source", "conversation_id": None,
                                 "destination": "migration", "path": str(source / "config.yaml")})
        assert wrong.status_code == 422
    assert not target.exists()


def test_a_rescan_cannot_borrow_another_owners_preview(tmp_path):
    source = create_realistic_hermes_home(tmp_path / "source")
    preview = client_migration.scan_migration(owner_id="owner-a", provider="hermes", source=str(source),
                                              target=str(tmp_path / "target"))
    with pytest.raises(Exception, match="migration_plan_missing"):
        client_migration.scan_migration(owner_id="owner-b", provider="hermes", source="",
                                        target=str(tmp_path / "target"), same_source_as=preview["plan_id"])


def test_a_key_the_person_already_has_is_kept_unless_they_choose_replace(tmp_path, monkeypatch):
    from row_bot import secret_store
    from row_bot.api_keys import get_key_for_data_dir, set_key_for_data_dir

    secret_store._set_backend_for_tests(secret_store.MemoryBackend())
    try:
        monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
        source = create_realistic_hermes_home(tmp_path / "source")
        target = tmp_path / "target"
        set_key_for_data_dir(target, "OPENAI_API_KEY", "sk-own-row-bot-key")
        preview = client_migration.scan_migration(owner_id="local", provider="hermes", source=str(source),
                                                  target=str(target), include_secrets=True)
        row = next(item for item in preview["items"] if item["id"] == "api_keys:openai_api_key")
        # What the person reads before anything happens: theirs stays, unless they replace it.
        assert row["status"] == "conflict" and row["selected"] is False
        assert "Row-Bot keeps yours" in row["reason"] and "kept as a backup" in row["reason"]
        params = dict(owner_id="local", plan_id=preview["plan_id"], revision=preview["revision"], selected_ids=[row["id"]])
        with pytest.raises(Exception, match="invalid_migration_selection"):
            client_migration.review_migration_apply(**params, overwrite=False)
        review = client_migration.review_migration_apply(**params, overwrite=True)
        assert review["conflicts"] == 1
        receipt = client_migration.apply_selected_migration(
            **params, overwrite=True, command_id=str(uuid4()), review_digest=review["review_digest"], confirmed=True,
        )
        assert receipt["status"] == "completed"
        assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-hermes-three-month-user"
        kept = [entry["kept_as"] for entry in json.loads(next(target.glob("migration-reports/*/backup_manifest.json"))
                                                         .read_text(encoding="utf-8"))["entries"] if "kept_as" in entry]
        assert len(kept) == 1
        assert get_key_for_data_dir(target, kept[0]) == "sk-own-row-bot-key"
        assert "sk-own-row-bot-key" not in json.dumps(receipt)
    finally:
        secret_store._set_backend_for_tests(None)


def _replace_a_saved_key(client, headers, source, target):
    """Import Hermes's OpenAI key over the person's own, choosing Replace; returns the receipt."""
    scan = client.post("/api/v1/system/migration/scan", headers=headers, json={
        "provider": "hermes", "source": str(source), "target": str(target), "include_secrets": True,
    })
    assert scan.status_code == 200, scan.text
    preview = scan.json()
    request = {"plan_id": preview["plan_id"], "revision": preview["revision"],
               "selected_ids": ["api_keys:openai_api_key"], "overwrite": True}
    review = client.post("/api/v1/system/migration/review", headers=headers, json=request)
    assert review.status_code == 200, review.text
    command_id = str(uuid4())
    applied = client.post("/api/v1/system/migration/apply", headers={**headers, "idempotency-key": command_id},
                          json={**request, "command_id": command_id, "review_digest": review.json()["review_digest"],
                                "confirmed": True})
    assert applied.status_code == 200, applied.text
    return applied.json()


def test_restore_my_old_key_puts_back_the_key_the_import_replaced_and_never_shows_it(
    tmp_path, monkeypatch, caplog,
):
    from row_bot import secret_store
    from row_bot.api_keys import get_key_for_data_dir, set_key_for_data_dir

    caplog.set_level("DEBUG")
    secret_store._set_backend_for_tests(secret_store.MemoryBackend())
    try:
        profile = tmp_path / "row-bot-profile"
        monkeypatch.setenv("ROW_BOT_DATA_DIR", str(profile))
        source = create_realistic_hermes_home(tmp_path / "source")
        target = tmp_path / "target"
        set_key_for_data_dir(target, "OPENAI_API_KEY", "sk-own-row-bot-key")
        client, _, _ = client_app()
        with client:
            _, headers = bootstrap(client)
            receipt = _replace_a_saved_key(client, headers, source, target)
            assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-hermes-three-month-user"
            assert receipt["replaced_keys"] == [
                {"id": "api_keys:openai_api_key", "name": "OPENAI_API_KEY", "restored": False, "available": True}
            ]
            command_id = receipt["command_id"]
            restored = client.post(f"/api/v1/system/migration/apply/{command_id}/restore-key", headers=headers,
                                   json={"item_id": "api_keys:openai_api_key"})
            assert restored.status_code == 200, restored.text
            assert restored.json()["replaced_keys"] == [
                {"id": "api_keys:openai_api_key", "name": "OPENAI_API_KEY", "restored": True, "available": True}
            ]
            # The row reads the same when the person comes back to Settings later.
            again = client.get(f"/api/v1/system/migration/apply/{command_id}", headers=headers)
            assert again.json()["replaced_keys"][0]["restored"] is True
            seen = [receipt, restored.json(), again.json()]
        assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-own-row-bot-key"
        # The backup stays in the key store, so nothing is lost if the restore was a mistake.
        kept = [entry["kept_as"] for entry in json.loads(next(target.glob("migration-reports/*/backup_manifest.json"))
                                                         .read_text(encoding="utf-8"))["entries"] if "kept_as" in entry]
        assert get_key_for_data_dir(target, kept[0]) == "sk-own-row-bot-key"
        # No value reached the client, a file or a log.
        written = "".join(path.read_text(encoding="utf-8", errors="replace")
                          for folder in (target, profile) for path in folder.rglob("*") if path.is_file())
        for value in ("sk-own-row-bot-key", "sk-hermes-three-month-user"):
            assert value not in json.dumps(seen)
            assert value not in written
            assert value not in caplog.text
        assert "Restore my old key in Settings › Data" in next(target.glob("migration-reports/*/summary.md")).read_text(
            encoding="utf-8")
    finally:
        secret_store._set_backend_for_tests(None)


def test_a_restore_the_key_store_did_not_keep_says_so_and_can_be_tried_again(tmp_path, monkeypatch):
    from row_bot import api_keys, secret_store
    from row_bot.api_keys import get_key_for_data_dir, set_key_for_data_dir

    secret_store._set_backend_for_tests(secret_store.MemoryBackend())
    try:
        monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
        source = create_realistic_hermes_home(tmp_path / "source")
        target = tmp_path / "target"
        set_key_for_data_dir(target, "OPENAI_API_KEY", "sk-own-row-bot-key")
        client, _, _ = client_app()
        with client:
            _, headers = bootstrap(client)
            command_id = _replace_a_saved_key(client, headers, source, target)["command_id"]
            url = f"/api/v1/system/migration/apply/{command_id}/restore-key"
            with monkeypatch.context() as broken:
                broken.setattr(api_keys, "set_key_for_data_dir", lambda *args, **kwargs: None)
                failed = client.post(url, headers=headers, json={"item_id": "api_keys:openai_api_key"})
            assert (failed.status_code, failed.json()["code"]) == (503, "migration_key_restore_failed")
            assert "sk-own-row-bot-key" not in failed.text
            still = client.get(f"/api/v1/system/migration/apply/{command_id}", headers=headers).json()
            assert still["replaced_keys"][0]["restored"] is False
            # Its backup is untouched, so trying again puts the old key back.
            again = client.post(url, headers=headers, json={"item_id": "api_keys:openai_api_key"})
            assert again.status_code == 200, again.text
        assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-own-row-bot-key"
    finally:
        secret_store._set_backend_for_tests(None)


def test_restore_my_old_key_acts_only_on_a_backup_this_import_wrote(tmp_path, monkeypatch):
    from row_bot import secret_store
    from row_bot.api_keys import get_key_for_data_dir, set_key_for_data_dir

    secret_store._set_backend_for_tests(secret_store.MemoryBackend())
    try:
        monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
        source = create_realistic_hermes_home(tmp_path / "source")
        target = tmp_path / "target"
        set_key_for_data_dir(target, "OPENAI_API_KEY", "sk-own-row-bot-key")
        set_key_for_data_dir(target, "ANTHROPIC_API_KEY", "sk-ant-own")
        # A key named like a backup, but not one this import wrote.
        set_key_for_data_dir(target, "OPENAI_API_KEY_BEFORE_IMPORT_x", "sk-planted")
        client, _, _ = client_app()
        with client:
            _, headers = bootstrap(client)
            command_id = _replace_a_saved_key(client, headers, source, target)["command_id"]
            url = f"/api/v1/system/migration/apply/{command_id}/restore-key"
            # The client names a row of this import, never a key or a backup.
            assert client.post(url, headers=headers, json={"item_id": "api_keys:anthropic_api_key"}).status_code == 422
            assert client.post(url, headers=headers, json={
                "item_id": "api_keys:openai_api_key", "kept_as": "ANTHROPIC_API_KEY_BEFORE_IMPORT_x",
            }).status_code == 422
            assert client.post(f"/api/v1/system/migration/apply/{uuid4()}/restore-key", headers=headers,
                               json={"item_id": "api_keys:openai_api_key"}).status_code == 404
            # A backup name that isn't in the import's report manifest is refused.
            journal = tmp_path / "row-bot-profile" / "migration-commands" / f"{command_id}.json"
            entry = json.loads(journal.read_text(encoding="utf-8"))
            entry["backups"]["api_keys:openai_api_key"] = "OPENAI_API_KEY_BEFORE_IMPORT_x"
            journal.write_text(json.dumps(entry), encoding="utf-8")
            client_migration._RECEIPTS.clear()
            refused = client.post(url, headers=headers, json={"item_id": "api_keys:openai_api_key"})
            assert refused.status_code == 422, refused.text
            assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-hermes-three-month-user"
        assert get_key_for_data_dir(target, "ANTHROPIC_API_KEY") == "sk-ant-own"
    finally:
        secret_store._set_backend_for_tests(None)


@pytest.fixture
def replaced_key(tmp_path, monkeypatch):
    """The person's own key, replaced by an import; its restore address and the folder it went to."""
    from row_bot import secret_store
    from row_bot.api_keys import set_key_for_data_dir

    store = secret_store.MemoryBackend()
    secret_store._set_backend_for_tests(store)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
    target = tmp_path / "target"
    set_key_for_data_dir(target, "OPENAI_API_KEY", "sk-own-row-bot-key")
    source = create_realistic_hermes_home(tmp_path / "source")
    client, _, _ = client_app()
    with client:
        _, headers = bootstrap(client)
        command_id = _replace_a_saved_key(client, headers, source, target)["command_id"]
        yield client, f"/api/v1/system/migration/apply/{command_id}", target
    secret_store._set_backend_for_tests(None)


ROW = {"item_id": "api_keys:openai_api_key"}


@pytest.mark.parametrize("restarted", [False, True])
def test_restore_my_old_key_works_after_a_reload_in_any_window_and_after_a_restart(replaced_key, restarted):
    from row_bot.api_keys import get_key_for_data_dir

    client, address, target = replaced_key
    if restarted:
        client_migration._RECEIPTS.clear()
        client_migration._PLANS.clear()
        client, _, _ = client_app()
    with client:
        _, headers = bootstrap(client)  # a reload, or another window: a new session
        shown = client.get(address, headers=headers).json()["replaced_keys"][0]
        assert (shown["restored"], shown["available"]) == (False, True)
        restored = client.post(f"{address}/restore-key", headers=headers, json=ROW)
        assert restored.status_code == 200, restored.text
        assert "sk-own-row-bot-key" not in restored.text
        _, headers = bootstrap(client)
        assert client.get(address, headers=headers).json()["replaced_keys"][0]["restored"] is True
    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-own-row-bot-key"


def test_a_backup_that_is_gone_takes_its_restore_button_with_it(replaced_key):
    from row_bot import secret_store
    from row_bot.api_keys import get_key_for_data_dir

    client, address, target = replaced_key
    manifest = json.loads(next(target.glob("migration-reports/*/backup_manifest.json")).read_text(encoding="utf-8"))
    kept_as = next(entry["kept_as"] for entry in manifest["entries"] if "kept_as" in entry)
    secret_store.delete_secret(kept_as, service=secret_store.service_name_for(target))

    _, headers = bootstrap(client)
    assert client.get(address, headers=headers).json()["replaced_keys"][0]["available"] is False
    refused = client.post(f"{address}/restore-key", headers=headers, json=ROW)
    assert refused.json()["code"] == "migration_key_backup_missing"
    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-hermes-three-month-user"


def test_a_key_store_that_cannot_be_read_just_now_does_not_say_the_backup_is_gone(replaced_key, monkeypatch):
    from row_bot import secret_store

    client, address, _target = replaced_key

    def locked(*_args, **_kwargs):
        raise secret_store.SecretStoreError("locked")

    _, headers = bootstrap(client)
    with monkeypatch.context() as patch:
        patch.setattr(secret_store, "get_secret", locked)
        assert client.get(address, headers=headers).json()["replaced_keys"][0]["available"] is True
        failed = client.post(f"{address}/restore-key", headers=headers, json=ROW)
        assert failed.json()["code"] == "migration_key_restore_failed"
    assert client.post(f"{address}/restore-key", headers=headers, json=ROW).status_code == 200


def test_a_deleted_import_report_does_not_take_the_old_key_with_it(replaced_key):
    from row_bot.api_keys import get_key_for_data_dir

    client, address, target = replaced_key
    shutil.rmtree(target / "migration-reports")

    _, headers = bootstrap(client)
    assert client.get(address, headers=headers).json()["replaced_keys"][0]["available"] is True
    assert client.post(f"{address}/restore-key", headers=headers, json=ROW).status_code == 200
    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-own-row-bot-key"


@pytest.fixture
def replaced_provider_key(tmp_path, monkeypatch, replaced_key):
    """As ``replaced_key``, but the import went into this Row-Bot itself."""
    from row_bot.data_paths import get_row_bot_data_dir

    client, address, target = replaced_key
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(target))
    assert get_row_bot_data_dir(create=False) == target
    return client, address, target


def test_an_old_key_is_found_where_its_provider_keeps_its_key_and_can_be_put_back(replaced_provider_key):
    from row_bot.api_keys import get_key_for_data_dir

    client, _address, target = replaced_provider_key
    _, headers = bootstrap(client)
    everywhere = client.get("/api/v1/system/migration/sources", headers=headers).json()["kept_keys"]
    openai = client.get("/api/v1/settings/providers/openai/credential", headers=headers).json()["kept_keys"]
    assert openai == everywhere and [(key["name"], key["in_use"]) for key in openai] == [("OPENAI_API_KEY", False)]
    assert openai[0]["kept_at"]
    other = client.get("/api/v1/settings/providers/anthropic/credential", headers=headers).json()
    assert other["kept_keys"] == []

    back = client.post("/api/v1/system/migration/kept-keys", headers=headers,
                       json={"kept_as": openai[0]["kept_as"], "operation": "restore"})
    assert back.status_code == 200, back.text
    assert back.json()["kept_keys"] == [{**openai[0], "in_use": True}]
    assert "sk-own-row-bot-key" not in back.text
    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-own-row-bot-key"


def test_an_old_key_put_back_takes_the_place_of_one_saved_in_settings_since(replaced_provider_key, monkeypatch):
    from row_bot.migration import apply

    client, _address, _target = replaced_provider_key
    saved = []
    monkeypatch.setattr("row_bot.providers.auth_store.saved_in_settings", lambda provider_id: provider_id == "openai")
    monkeypatch.setattr("row_bot.providers.auth_store.get_provider_secret", lambda *_: "sk-saved-in-settings")
    monkeypatch.setattr("row_bot.providers.credential_controls.save_api_key", lambda *args: saved.append(args))
    key = apply.kept_keys(_target)[0]
    assert key["in_use"] is False
    client_migration.change_kept_key(kept_as=key["kept_as"], operation="restore")
    assert saved == [("openai", "sk-own-row-bot-key")]


def test_deleting_a_backup_takes_only_the_backup(replaced_provider_key, monkeypatch):
    from row_bot import secret_store
    from row_bot.api_keys import get_key_for_data_dir

    client, address, target = replaced_provider_key
    url = "/api/v1/system/migration/kept-keys"
    _, headers = bootstrap(client)
    kept = client.get("/api/v1/system/migration/sources", headers=headers).json()["kept_keys"][0]["kept_as"]

    def refuse(*_args, **_kwargs):
        raise secret_store.SecretStoreError("locked")

    with monkeypatch.context() as patch:  # a store that refuses: the backup stays, and stays listed
        patch.setattr(secret_store, "delete_secret", refuse)
        failed = client.post(url, headers=headers, json={"kept_as": kept, "operation": "delete"})
        assert failed.json()["code"] == "migration_key_delete_failed"
    assert client.post(url, headers=headers, json={"kept_as": kept, "operation": "delete"}).json() == {"kept_keys": []}
    assert get_key_for_data_dir(target, kept) == ""
    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-hermes-three-month-user"
    assert client.get(address, headers=headers).json()["replaced_keys"][0]["available"] is False


@pytest.mark.parametrize("operation", ["restore", "delete"])
def test_only_a_backup_an_import_kept_can_be_named(replaced_provider_key, operation):
    from row_bot.api_keys import get_key_for_data_dir

    client, _address, target = replaced_provider_key
    _, headers = bootstrap(client)
    for name in ("OPENAI_API_KEY", "OPENAI_API_KEY_BEFORE_IMPORT_never"):
        refused = client.post("/api/v1/system/migration/kept-keys", headers=headers,
                              json={"kept_as": name, "operation": operation})
        assert refused.json()["code"] == "migration_key_backup_missing"
    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-hermes-three-month-user"


def _apply_one(tmp_path, pick, owner_id="window-1"):
    """What applying the picked rows of Hermes's import into this Row-Bot takes, for one window."""
    preview = client_migration.scan_migration(
        owner_id=owner_id, provider="hermes", source=str(create_realistic_hermes_home(tmp_path / "source")))
    request = dict(owner_id=owner_id, plan_id=preview["plan_id"], revision=preview["revision"], overwrite=False,
                   selected_ids=[item["id"] for item in preview["items"] if pick(item)])
    review = client_migration.review_migration_apply(**request)
    return dict(**request, command_id=str(uuid4()), review_digest=review["review_digest"], confirmed=True)


def test_an_import_still_running_is_not_called_interrupted_after_a_reload(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
    command = _apply_one(tmp_path, lambda item: item["category"] == "identity" and item["status"] == "planned")
    apply, read = client_migration.apply_migration_plan, []

    def while_it_runs(*args, **kwargs):
        with pytest.raises(Exception, match="migration_apply_busy"):
            read.append(client_migration.read_migration_receipt(command_id=command["command_id"]))
        return apply(*args, **kwargs)

    monkeypatch.setattr(client_migration, "apply_migration_plan", while_it_runs)
    receipt = client_migration.apply_selected_migration(**command)
    assert read == []
    assert client_migration.read_migration_receipt(command_id=command["command_id"]) == receipt


def test_review_memories_goes_once_the_memories_no_longer_wait(tmp_path, monkeypatch):
    from row_bot.application import memory_import

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
    command = _apply_one(tmp_path, lambda item: item["category"] == "memories" and item["status"] == "planned")
    receipt = client_migration.apply_selected_migration(**command)
    batch = receipt["memory_review"]["batch_id"]
    client_migration._RECEIPTS.clear()
    memory_import.close_batches()  # Row-Bot restarts: they still wait
    assert client_migration.read_migration_receipt(command_id=command["command_id"])["memory_review"]["batch_id"] == batch

    memory_import.discard("window-2", batch)
    assert client_migration.read_migration_receipt(command_id=command["command_id"])["memory_review"] is None


def test_an_archive_row_ticked_in_the_import_lands_in_its_report(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-profile"))
    source = create_realistic_hermes_home(tmp_path / "source")
    target = tmp_path / "target"
    preview = client_migration.scan_migration(owner_id="local", provider="hermes", source=str(source), target=str(target))
    rows = {item["id"]: item for item in preview["items"] if item["status"] == "archive_only"}
    # Offered unticked, saying what ticking does and where the copy goes.
    assert rows["archive:logs"]["selected"] is False
    assert "Tick this to copy it into the import's report" in rows["archive:logs"]["reason"]
    assert rows["archive:logs"]["target"] == "The import's report (migration-reports)"
    params = dict(owner_id="local", plan_id=preview["plan_id"], revision=preview["revision"],
                  selected_ids=["archive:logs"], overwrite=False)
    review = client_migration.review_migration_apply(**params)
    receipt = client_migration.apply_selected_migration(
        **params, command_id=str(uuid4()), review_digest=review["review_digest"], confirmed=True,
    )
    assert receipt["status"] == "completed" and receipt["summary"]["migrated"] == 1
    report = target / receipt["report"]
    assert (report / "archive" / "logs" / "hermes.log").read_text(encoding="utf-8").startswith("2026-04-21")
    assert not (report / "archive" / "sessions").exists()
    assert not (report / "archive" / "auth.json").exists()
