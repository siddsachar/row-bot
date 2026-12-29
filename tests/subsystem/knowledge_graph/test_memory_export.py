"""Export memories (5.6 F3): a local .zip of Markdown with front matter, memories.json and a report."""
from __future__ import annotations

from datetime import datetime
import io
import json
import os
import sqlite3
import zipfile

import pytest
import yaml

from row_bot.application import memory_export as export
from tests.fixtures.knowledge_graph import fresh_knowledge_graph

MADE = datetime(2026, 12, 24, 9, 30)


@pytest.fixture
def kg(tmp_path, monkeypatch, reload_for_data_dir):
    return fresh_knowledge_graph(tmp_path, monkeypatch, reload_for_data_dir)


def build(**options):
    result = export.build_memory_export(now=lambda: MADE, **options)
    return result, zipfile.ZipFile(io.BytesIO(result.data))


def front_matter(text: str) -> tuple[dict, str]:
    assert text.startswith("---\n")
    head, _, body = text[4:].partition("\n---\n")
    return yaml.safe_load(head), body


def insert(kg, rows) -> None:
    with sqlite3.connect(kg.DB_PATH) as conn:
        conn.executemany("INSERT INTO entities VALUES(?,?,?,?,?,?,?,?,?,?)", rows)


def test_every_field_round_trips_through_markdown_and_json(kg):
    person = kg.save_entity("person", "Sam", "My sister.", source="live")
    fact = kg.save_entity(
        "preference", "Vegetarian", "Eats no meat, but fish is fine.", aliases="veggie, no meat",
        tags="food,diet", source="extraction",
        properties={"chat_project_id": "proj-7", "source_thread_id": "chat-1",
                    "source_thread_name": "Trip planning", "status": "needs_review",
                    "source_context": {"kind": "thread", "thread_id": "chat-1"}})
    kg.add_relation(person["id"], fact["id"], "prefers")

    result, archive = build()

    assert result.exported == 2 and result.left_out == 0
    assert result.file_name == "row-bot-memories-2026-12-24.zip"
    data = json.loads(archive.read("memories.json"))
    saved = {item["id"]: item for item in data["memories"]}
    item = saved[fact["id"]]
    assert item | {"links": None} == {
        "id": fact["id"], "type": "preference", "subject": "Vegetarian",
        "content": "Eats no meat, but fish is fine.", "status": "needs_review", "project_ids": ["proj-7"],
        "source": {"kind": "chat", "detail": "Trip planning"}, "created_at": fact["created_at"],
        "updated_at": fact["updated_at"], "aliases": ["veggie", "no meat"], "tags": ["food", "diet"],
        "links": None, "link_count": 1,
    }
    assert item["links"] == [{"relation": "prefers", "direction": "incoming", "id": person["id"], "subject": "Sam"}]

    meta, body = front_matter(archive.read(export.file_name_for(item)).decode())
    assert meta == {
        "id": fact["id"], "type": "preference", "status": "needs_review", "subject": "Vegetarian",
        "projects": ["proj-7"], "source": "chat", "source_detail": "Trip planning", "created": fact["created_at"],
        "updated": fact["updated_at"], "aliases": ["veggie", "no meat"], "tags": ["food", "diet"],
        "links": [{"relation": "prefers", "direction": "incoming", "subject": "Sam"}],
    }
    assert body == "\n# Vegetarian\n\nEats no meat, but fish is fine.\n"
    report = archive.read("export-report.md").decode()
    assert "**2** memories" in report and "Nothing was left out." in report


def test_front_matter_holds_any_subject_and_text(kg):
    subject = 'Say "hi": ---\nstatus: archived # not a field \\ end'
    content = "---\nid: forged\n---\nA line with: a colon"
    saved = kg.save_entity("fact", subject, content, aliases="a: b, ---", source="live")

    _, archive = build()

    names = [name for name in archive.namelist() if name.startswith("memories/")]
    assert names == [export.file_name_for({"id": saved["id"], "subject": subject})]
    assert all(part not in names[0] for part in ("..", "\\", ":", "\n"))
    meta, body = front_matter(archive.read(names[0]).decode())
    assert meta["id"] == saved["id"] and meta["subject"] == subject and meta["status"] == "active"
    assert meta["aliases"] == ["a: b", "---"]
    assert body.endswith(content + "\n")


def test_five_thousand_memories_export_whole_and_the_size_bound_names_what_is_left_out(kg, monkeypatch):
    insert(kg, [(f"memory-{i:05}", "fact", f"Memory {i}", f"Text of memory {i}.", "", "", "{}", "live",
                 f"2026-01-01T00:00:{i % 60:02}.{i:06}", "2026-01-02") for i in range(5000)])

    result, archive = build()

    assert result.exported == 5000 and result.left_out == 0
    assert len(json.loads(archive.read("memories.json"))["memories"]) == 5000
    assert sum(name.startswith("memories/") for name in archive.namelist()) == 5000

    monkeypatch.setattr(export, "MAX_EXPORT_BYTES", 100 * 8300)
    result, archive = build()

    assert result.exported == 100 and result.left_out == 4900
    assert sum(name.startswith("memories/") for name in archive.namelist()) == 100
    report = archive.read("export-report.md").decode()
    assert "4900 memories were left out" in report and "the export reached its size limit" in report
    assert "and 4700 more." in report


def test_an_export_scoped_to_a_project_holds_no_other_projects_memories(kg):
    ours = kg.save_entity("project", "Launch plan", "Ship in March.", source="extraction",
                          properties={"chat_project_id": "proj-a"})
    theirs = kg.save_entity("fact", "Other client secret", "Budget is 40k.", source="extraction",
                            properties={"chat_project_id": "proj-b"})
    general = kg.save_entity("person", "Sam", "My sister.", source="live")
    kg.add_relation(ours["id"], theirs["id"], "mentions")
    kg.add_relation(ours["id"], general["id"], "owned_by")
    insert(kg, [("broken-one", "fact", "Broken", "x", "", "", "{not json", "live", "c", "u")])

    result, archive = build(scope="proj-a")

    everything = b"".join(archive.read(name) for name in archive.namelist()).decode()
    assert result.exported == 1 and [item["id"] for item in json.loads(archive.read("memories.json"))["memories"]] == [ours["id"]]
    assert "Other client secret" not in everything and theirs["id"] not in everything
    assert "Sam" not in everything and "broken-one" not in everything
    assert json.loads(archive.read("memories.json"))["memories"][0]["link_count"] == 0
    report = archive.read("export-report.md").decode()
    assert "Only the memories learned in one project: `proj-a`." in report
    assert "1 memory couldn't be read" in report and "**1** memory, one" in report

    result, archive = build(scope="general")
    assert [item["id"] for item in json.loads(archive.read("memories.json"))["memories"]] == [general["id"]]

    result, _ = build()
    assert result.exported == 3 and result.left_out == 1


def test_an_export_of_a_project_names_it(kg, tmp_path, reload_for_data_dir):
    """The report said the project's id, which nobody knows it by (U83)."""
    from row_bot import chat_projects

    reload_for_data_dir(tmp_path / "row-bot-data", "row_bot.threads")
    project = chat_projects.create_project("Garden & `beds`")
    _, archive = build(scope=project["id"])
    report = archive.read("export-report.md").decode()

    assert "Only the memories learned in one project: Garden & `beds`." in report and project["id"] not in report


@pytest.mark.parametrize("scope", ["../x", "proj a", "x" * 129, None])
def test_a_scope_that_is_not_knowledges_is_refused(kg, scope):
    with pytest.raises(export.MemoryExportError) as refused:
        export.build_memory_export(scope=scope)
    assert refused.value.code == "invalid_command"


def test_an_unreadable_memory_is_left_out_and_named(kg):
    kg.save_entity("fact", "Fine memory", "Readable.", source="live")
    insert(kg, [("broken-one", "fact", "Broken", "x", "", "", "{not json", "live", "c", "u")])

    result, archive = build()

    assert result.exported == 1 and result.left_out == 1
    assert "`broken-one`: it couldn't be read" in archive.read("export-report.md").decode()


def test_no_memory_store_gives_an_empty_export_and_creates_nothing(tmp_path, monkeypatch):
    target = tmp_path / "empty"
    target.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(target))

    result, archive = build()

    assert result.exported == 0 and json.loads(archive.read("memories.json"))["memories"] == []
    assert list(target.iterdir()) == []


def test_only_the_data_folders_memory_store_is_opened_and_nothing_is_written(kg, monkeypatch, tmp_path):
    kg.save_entity("fact", "Private note", "Kept here.", source="document:job-1",
                   properties={"source_context": {"kind": "document", "display_name": "C:\\Users\\me\\taxes.pdf"}})
    data = tmp_path / "row-bot-data"

    def files():
        # SQLite may add its -wal/-shm coordination files to a read-only open; they hold no data of the export's.
        return {path: path.read_bytes() for path in data.rglob("*")
                if path.is_file() and not path.name.endswith(("-wal", "-shm"))}

    before = files()
    opened = []
    connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda target, *a, **k: opened.append(str(target)) or connect(target, *a, **k))

    _, archive = build()

    assert len(opened) == 1 and "mode=ro" in opened[0] and opened[0].endswith("/memory.db?mode=ro")
    assert files() == before
    item = json.loads(archive.read("memories.json"))["memories"][0]
    assert item["source"] == {"kind": "document", "detail": "taxes.pdf"}
    assert "Users" not in archive.read("memories.json").decode()


def test_a_memory_store_linked_out_of_the_data_folder_is_refused(tmp_path, monkeypatch):
    data, outside = tmp_path / "data", tmp_path / "outside"
    data.mkdir()
    outside.mkdir()
    sqlite3.connect(outside / "memory.db").close()
    try:
        os.symlink(outside / "memory.db", data / "memory.db")
    except (OSError, NotImplementedError):
        pytest.skip("This computer can't make a link without more rights")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))

    with pytest.raises(export.MemoryExportError) as refused:
        export.build_memory_export()
    assert refused.value.code == "knowledge_unavailable"
