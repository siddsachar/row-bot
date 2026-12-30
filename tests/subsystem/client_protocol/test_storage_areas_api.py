"""Settings › Storage through the API (S1): each area's size, summed in the background, and Free up, which shows
what goes before it deletes Row-Bot's own leftovers by the clean-up rule."""

from __future__ import annotations

import os
import time
from pathlib import Path
from uuid import uuid4

import pytest

from row_bot import data_paths, storage_areas
from tests.subsystem.client_protocol.test_protocol_security import _native_proof, client_app

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

STORAGE = "/api/v1/storage"
DAY = 86400.0


@pytest.fixture
def folders(tmp_path, monkeypatch):
    data, workspace = tmp_path / "data", tmp_path / "workspace"
    data.mkdir()
    workspace.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(workspace))
    monkeypatch.delenv(data_paths.DOWNLOADS_DIR_ENV, raising=False)
    monkeypatch.setattr("row_bot.application.conversation_creation.configured_workspace_root", lambda: workspace)
    monkeypatch.setattr(storage_areas, "_start_sum", storage_areas._sum_all)  # The background sum, at once.
    monkeypatch.setattr(storage_areas, "_sizes", {})
    monkeypatch.setattr(storage_areas, "_summed_at", 0.0)
    monkeypatch.setattr(storage_areas, "_summing", False)
    monkeypatch.setattr("row_bot.activity_log.record", lambda call: None)
    return data, workspace


def _file(path: Path, size: int, *, days_old: float = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if days_old:
        stamp = time.time() - days_old * DAY
        os.utime(path, (stamp, stamp))
    return path


def _link(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def test_each_area_has_its_size_summed_in_the_background_and_nothing_counted_twice(folders, tmp_path):
    data, workspace = folders
    _file(data / "media" / "chat" / "photo.jpg", 100)
    _file(workspace / "notes.txt", 50)
    _file(workspace / "Backups" / "Row-Bot backup 2026-01-01 1200.zip", 30)
    _file(data / "memory.db.pre-review", 7)
    _file(data / "local_models" / "qwen.gguf", 4096)
    _file(data / "runtimes" / "learning" / "engine.bin", 200)
    _file(data / "learning.db", 20)
    _file(data / "mcp_packages" / "0123456789ab" / "main.js", 60)
    _file(data / "mcp_packages" / ".npm-cache" / "_cacache" / "index", 40)
    _file(data / "installed_plugins" / "kit" / "plugin.json", 5)
    _file(data / "crashes" / "crash.txt", 10)
    _link(data / "media" / "elsewhere", _file(tmp_path / "big" / "movie.mp4", 9999).parent)
    client, _service, _active = client_app()
    with client:
        _proof, headers = _native_proof(client)
        first = client.get(STORAGE, headers=headers)
        assert first.status_code == 200, first.text
        assert first.json()["summing"] is True and all(area["size_bytes"] is None for area in first.json()["areas"])

        sizes = {area["area_id"]: area["size_bytes"] for area in client.get(STORAGE, headers=headers).json()["areas"]}
        databases = sum(path.stat().st_size for path in data.iterdir()
                        if path.name.startswith(("threads.db", "memory.db")) and ".pre-" not in path.name)

    # The chats and memory the app keeps count as chats; the backup and the copy before a change, as backups.
    assert sizes == {"chats": 150 + databases, "models": 4096, "apps": 105, "learning": 220, "sandboxes": 0, "videos": 0, "backups": 37,
                     "logs": 10, "documents": 0, "duplicates": 0}


def test_opening_the_page_again_soon_after_sums_what_was_added(folders):
    """U102: 6 MB more showed only after a restart."""
    data = folders[0]
    storage_areas._sum_all()
    before = {item["area_id"]: item["size_bytes"] for item in storage_areas.view()["areas"]}["logs"]
    _file(data / "logs" / "more.log", 600)

    assert storage_areas.view(now=time.time() + 60)["summing"] is True
    after = {item["area_id"]: item["size_bytes"] for item in storage_areas.view()["areas"]}["logs"]
    assert after == before + 600


def test_free_up_shows_what_goes_then_deletes_only_that(folders):
    _data, workspace = folders
    backups = [_file(workspace / "Backups" / f"Row-Bot backup 2026-0{index + 1}-01 1200.zip", 10, days_old=age)
               for index, age in enumerate((31, 32, 33, 34, 35))]
    mine = _file(workspace / "Backups" / "my photos.zip", 10, days_old=400)
    client, _service, _active = client_app()
    with client:
        _proof, headers = _native_proof(client)
        plan = client.get(f"{STORAGE}/areas/backups/free-up", headers=headers)
        assert plan.status_code == 200, plan.text
        assert plan.json() == {"area_id": "backups", "goes": [{"words": "2 backups", "size_bytes": 20}],
                               "size_bytes": 20}
        assert all(path.exists() for path in backups), "showing what goes deletes nothing"

        done = client.post(f"{STORAGE}/areas/backups/free-up", headers={**headers, "Idempotency-Key": str(uuid4())})
        assert done.status_code == 200, done.text
        assert done.json()["goes"] == [{"words": "2 backups", "size_bytes": 20}]

        assert client.get(f"{STORAGE}/areas/chats/free-up", headers=headers).status_code == 404
        assert client.get(f"{STORAGE}/areas/nowhere/free-up", headers=headers).status_code == 404
    assert [path.exists() for path in backups] == [True, True, True, False, False] and mine.exists()


def test_an_area_shows_its_smaller_size_at_once_after_a_free_up(folders, monkeypatch):
    """The page asks again as soon as Free up finishes: the area's size has dropped by what went, without waiting
    for the background sum."""
    data, _workspace = folders
    for index, age in enumerate((40, 45, 50, 55, 60)):
        _file(data / "crashes" / f"crash-{index}.txt", 1000, days_old=age)
    client, _service, _active = client_app()
    with client:
        _proof, headers = _native_proof(client)
        client.get(STORAGE, headers=headers)  # The first sum, at once (the fixture).
        before = {area["area_id"]: area["size_bytes"] for area in client.get(STORAGE, headers=headers).json()["areas"]}
        monkeypatch.setattr(storage_areas, "_start_sum", lambda: None)  # The next sum hasn't finished.
        done = client.post(f"{STORAGE}/areas/logs/free-up", headers={**headers, "Idempotency-Key": str(uuid4())})
        assert done.json()["size_bytes"] == 2000
        after = client.get(STORAGE, headers=headers).json()
    assert after["summing"] is True
    sizes = {area["area_id"]: area["size_bytes"] for area in after["areas"]}
    assert sizes["logs"] == before["logs"] - 2000


def test_duplicate_received_files_go_only_when_asked_and_only_the_inbox_copy(folders):
    """S2's one-time tidy: an inbox copy byte for byte the same as a file in Received Files goes when the person frees
    it up, never in the daily pass; the workspace's copy, and an inbox file that differs, stay."""
    from row_bot import storage_cleanup

    data, workspace = folders
    kept = workspace / "Received Files" / "report.pdf"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"%PDF same")
    twin = data / "inbox" / "1700000000_0123456789abcdef0123456789abcdef_report.pdf"
    twin.parent.mkdir()
    twin.write_bytes(b"%PDF same")
    other = data / "inbox" / "1700000001_0123456789abcdef0123456789abcdee_other.pdf"
    other.write_bytes(b"%PDF diff")  # Same size, other bytes.
    storage_cleanup.clean_up(now=time.time() + 400 * DAY)
    assert twin.exists(), "the daily pass never takes them"

    client, _service, _active = client_app()
    with client:
        _proof, headers = _native_proof(client)
        client.get(STORAGE, headers=headers)
        sizes = {area["area_id"]: area["size_bytes"] for area in client.get(STORAGE, headers=headers).json()["areas"]}
        assert sizes["duplicates"] == 9
        plan = client.get(f"{STORAGE}/areas/duplicates/free-up", headers=headers).json()
        assert plan["goes"] == [{"words": "1 duplicate received file", "size_bytes": 9}]
        done = client.post(f"{STORAGE}/areas/duplicates/free-up", headers={**headers, "Idempotency-Key": str(uuid4())})
        assert done.status_code == 200, done.text
    assert not twin.exists()
    assert kept.read_bytes() == b"%PDF same" and other.exists()


def test_open_folder_opens_only_the_areas_own_folder_in_the_file_manager(folders, monkeypatch):
    _data, workspace = folders
    opened: list[Path] = []
    monkeypatch.setattr("row_bot.application.wiki_commands._open_directory", lambda path: opened.append(path) or True)
    client, _service, _active = client_app()
    with client:
        _proof, headers = _native_proof(client)
        result = client.post(f"{STORAGE}/areas/chats/open", headers={**headers, "Idempotency-Key": str(uuid4())})
        assert result.status_code == 200, result.text
        assert result.json() == {"status": "opened"}
        missing = client.post(f"{STORAGE}/areas/videos/open", headers={**headers, "Idempotency-Key": str(uuid4())})
        assert missing.json() == {"status": "not_found"}
    assert opened == [workspace]


def test_an_earlier_index_with_a_last_text_goes_only_when_the_page_says_so(folders):
    from row_bot import removed_copies
    from row_bot.document_jobs import DocumentJobService

    data, _workspace = folders
    DocumentJobService(data)
    index = data / "vector_store.legacy-backup-20260101T101010"
    for folder in (index, data / "document_index"):
        folder.mkdir(exist_ok=True)
    (index / "index.pkl").write_bytes(b"unreadable")
    (data / "document_index" / "manifest.json").write_text('{"version": 1, "documents": []}', encoding="utf-8")
    removed_copies.sweep()
    client, _service, _active = client_app()
    with client:
        _proof, headers = _native_proof(client)

        def delete_removed(body):
            answer = client.post(f"{STORAGE}/areas/documents/removed/delete", json=body,
                                 headers={**headers, "Idempotency-Key": str(uuid4())})
            assert answer.status_code == 200, answer.text
            return answer.json()

        for body, outcome in (({"copy_id": None}, "gone"), ({"copy_id": index.name}, "last_text")):
            stays = delete_removed(body)
            assert stays["outcome"] == outcome and index.is_dir()
            assert [(item["last_text"], item["deleted_on"]) for item in stays["removed"]] == [(True, "")]
        assert delete_removed({"copy_id": index.name, "last_text": True})["outcome"] == "deleted"
        assert not index.exists()


def test_document_processing_copies_are_set_aside_then_put_back_or_deleted(folders):
    """R11: Free up sets the copies aside for 30 days and lists them; each can be put back, and Delete now
    deletes what is held. What is kept of a removed document is listed with its own date, and deleted by itself."""
    from tests.subsystem.data.test_document_copies import _folder, _job, _removal

    from row_bot import removed_copies

    from row_bot.document_jobs import DocumentJobService

    data, _workspace = folders
    service = DocumentJobService(data)
    finished = _folder(service.root / "work" / _job(service, "completed", record=True), 300)
    recovery = service.root / "retired" / _removal(service, uuid4().hex, "complete", name="Lease.pdf")
    recovery.mkdir(parents=True)
    (recovery / "Lease-0123456789.pdf").write_bytes(b"x" * 50)
    removed_copies.keep(recovery.name)
    client, _service, _active = client_app()
    with client:
        _proof, headers = _native_proof(client)
        client.get(STORAGE, headers=headers)
        sizes = {area["area_id"]: area["size_bytes"] for area in client.get(STORAGE, headers=headers).json()["areas"]}
        assert sizes["documents"] == 350
        plan = client.get(f"{STORAGE}/areas/documents/free-up", headers=headers).json()
        assert plan["sets_aside"] is True and plan["held"] == []
        assert [(item["kind"], item["words"], item["size_bytes"]) for item in plan["goes"]] == [
            ("finished", "1 processing copy of a finished document", 300)]
        assert [(item["copy_id"], item["words"], item["size_bytes"]) for item in plan["removed"]] == [
            (recovery.name, "Lease.pdf", 50)]
        assert plan["removed_bytes"] == 50 and plan["removed"][0]["deleted_on"] == plan["deleted_on"]
        assert plan["removed_before_update"] is False

        mutation = {**headers, "Idempotency-Key": str(uuid4())}
        done = client.post(f"{STORAGE}/areas/documents/free-up", headers=mutation)
        assert done.status_code == 200, done.text
        assert [item["kind"] for item in done.json()["goes"]] == ["finished"]
        assert not finished.exists() and recovery.is_dir()
        (held,) = done.json()["held"]
        assert held["size_bytes"] == 300 and held["deleted_on"] == done.json()["deleted_on"]

        back = client.post(f"{STORAGE}/areas/documents/held/put-back", json={"hold_id": held["hold_id"]},
                           headers={**headers, "Idempotency-Key": str(uuid4())})
        assert back.status_code == 200, back.text
        assert back.json()["outcome"] == "restored" and back.json()["held"] == [] and finished.is_dir()

        client.post(f"{STORAGE}/areas/documents/free-up", headers={**headers, "Idempotency-Key": str(uuid4())})
        deleted = client.post(f"{STORAGE}/areas/documents/held/delete",
                              headers={**headers, "Idempotency-Key": str(uuid4())})
        assert deleted.json()["outcome"] == "deleted" and deleted.json()["held"] == []
        assert not finished.exists() and recovery.is_dir()

        def delete_removed(body, area="documents"):
            return client.post(f"{STORAGE}/areas/{area}/removed/delete", json=body,
                               headers={**headers, "Idempotency-Key": str(uuid4())})

        assert delete_removed({"copy_id": "../../x"}).status_code == 422
        assert delete_removed({"copy_id": recovery.name}, "logs").status_code == 404
        gone = delete_removed({"copy_id": recovery.name})
        assert gone.status_code == 200, gone.text
        assert gone.json()["outcome"] == "deleted" and gone.json()["removed"] == [] and not recovery.exists()
        assert delete_removed({"copy_id": None}).json()["outcome"] == "gone"

        refused = client.post(f"{STORAGE}/areas/logs/held/delete", headers={**headers, "Idempotency-Key": str(uuid4())})
        assert refused.status_code == 404
        bad = client.post(f"{STORAGE}/areas/documents/held/put-back", json={"hold_id": "../../x"},
                          headers={**headers, "Idempotency-Key": str(uuid4())})
        assert bad.status_code == 422


def test_only_names_row_bot_gives_a_kept_copy_can_be_asked_for():
    from pydantic import ValidationError

    from row_bot.api.v1.schemas import StorageRemovedRequest

    for name in ("a1" * 16, "jobs.corrupt-20260301T101010", "jobs.corrupt-20260301T101010-0a1b2c3d"):
        assert StorageRemovedRequest(copy_id=name).copy_id == name
    for name in ("jobs", "jobs.db", "jobs.corrupt-1", "jobs.corrupt-20260301T101010.db",
                 "jobs.corrupt-20260301T101010/../jobs"):
        with pytest.raises(ValidationError):
            StorageRemovedRequest(copy_id=name)
