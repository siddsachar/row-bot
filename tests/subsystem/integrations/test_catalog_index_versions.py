"""Going back to 5.5 and forward again: each version finds an app list it can read, and none updated by hand is lost.

5.5 keeps ``registry.json`` (schema 4) and ``registry-*.sqlite3``, with records that say their id, publisher and
transport in full; 5.6 leaves those out, and 5.5 can't read a record without them.
"""
from __future__ import annotations

import json
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path

import pytest

from row_bot.integrations import index, registry_rules
from row_bot.mcp_client import marketplace
from tests.helpers.registry import use_registry

SHAPES = Path(__file__).with_name("index_shapes.json")
OURS, NEWER, NEWEST = "2026-10-01T00:00:00Z", "2026-11-01T00:00:00Z", "2026-12-01T00:00:00Z"


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(marketplace, "_fetch_json", lambda *a, **k: pytest.fail("the list contacted a source"))
    return tmp_path


def listing(name: str, **metadata) -> marketplace.MarketplaceEntry:
    return marketplace.MarketplaceEntry(
        f"{name}@1.0.0", name.title(), "Fixture server", "official", publisher=name.rpartition("/")[0],
        transport="streamable_http",
        install={"transport": "streamable_http", "url": f"https://{name.rpartition('/')[2]}.example.test/mcp"},
        metadata={"canonical_name": name, "version": "1.0.0", "status": "active", "updated_at": "2026-09-30",
                  "setup_digest": "a" * 64, **metadata})


def in_the_old_files(local: Path, names: list[str], *, watermark: str, updated_at: float = 0, readable: bool = True) -> dict[str, bytes]:
    """5.5's own list (or, not ``readable``, a 5.6 release candidate's in 5.5's files), and its files as they are."""
    folder = local / "catalogs"
    value = index.build([listing(name) for name in names], captured_at=5, watermark=watermark, updated_at=updated_at)
    made, name = folder / value["file"], "registry-" + "0123456789abcdef" + ".sqlite3"
    if readable:
        with closing(sqlite3.connect(made)) as db, db:
            for key, row in db.execute("SELECT name, row FROM entries").fetchall():
                full = {"id": f"{key}@1.0.0", "publisher": key.rpartition("/")[0], "transport": "streamable_http",
                        **json.loads(zlib.decompress(row))}
                full["metadata"]["status"] = "active"
                db.execute("UPDATE entries SET row = ? WHERE name = ?", (zlib.compress(json.dumps(full).encode()), key))
    made.replace(folder / name)
    index.pointer_file().unlink()
    index._READY.clear()
    (folder / "registry.json").write_text(json.dumps({**value, "schema": 4, "file": name}), encoding="utf-8")
    return old_files(local)


def old_files(local: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted((local / "catalogs").glob("registry*"))}


def names() -> list[str]:
    return [entry.metadata["canonical_name"] for entry in index.rows()]


def test_the_list_of_5_5_stays_as_it_is_while_5_6_makes_and_updates_its_own(local, monkeypatch):
    before = in_the_old_files(local, ["org.a/old"], watermark="2026-09-01T00:00:00Z")
    use_registry(monkeypatch, local, [listing("org.a/one"), listing("org.b/two")], watermark=OURS)
    assert names() == ["org.a/one", "org.b/two"]
    for day in range(2, 5):  # Each update clears away this version's own older lists.
        index.build([listing("org.c/three")], captured_at=6, watermark=f"2026-10-0{day}T00:00:00Z", updated_at=7)
    assert names() == ["org.c/three"] and old_files(local) == before and len(before) == 2


def test_a_newer_list_updated_by_hand_in_5_5_is_taken_over_each_time_and_stays_there_too(local, monkeypatch):
    before = in_the_old_files(local, ["org.a/hand", "org.b/made"], watermark=NEWER, updated_at=99)
    use_registry(monkeypatch, local, [listing("org.a/shipped")], watermark=OURS)
    assert names() == ["org.a/hand", "org.b/made"] and index.search("made")[1] == 1
    assert {key: index.current()[key] for key in ("watermark", "updated_at", "captured_at")} == {
        "watermark": NEWER, "updated_at": 99, "captured_at": 5}  # Still the person's update, with its own date.
    assert old_files(local) == before
    mine = index.current()["file"]
    index._READY.clear()
    assert index.ensure()["file"] == mine  # The next start here makes nothing again.

    in_the_old_files(local, ["org.c/later"], watermark=NEWEST, updated_at=100)  # Back in 5.5, updated once more.
    assert index.ensure()["updated_at"] == 100 and names() == ["org.c/later"]


@pytest.mark.parametrize("mine", ["the release's", "updated here"])
def test_an_older_list_of_5_5_never_takes_the_place_of_a_newer_one(local, monkeypatch, mine):
    before = in_the_old_files(local, ["org.a/hand"], watermark=NEWER, updated_at=99)
    use_registry(monkeypatch, local, [listing("org.a/shipped")], watermark=OURS if mine == "updated here" else NEWEST)
    if mine == "updated here":
        index.build([listing("org.a/shipped")], captured_at=6, watermark=NEWEST, updated_at=101)
    assert index.ensure()["watermark"] == NEWEST and names() == ["org.a/shipped"] and old_files(local) == before


@pytest.mark.parametrize(("watermark", "expected"), [(NEWER, ["org.a/candidate"]), ("2026-09-01T00:00:00Z", ["org.a/shipped"])])
def test_what_a_release_candidate_left_where_5_5_cannot_read_it_is_taken_over_or_dropped_and_cleared(
        local, monkeypatch, watermark, expected):
    in_the_old_files(local, ["org.a/candidate"], watermark=watermark, updated_at=99, readable=False)
    use_registry(monkeypatch, local, [listing("org.a/shipped")], watermark=OURS)
    assert names() == expected and old_files(local) == {}  # So 5.5 makes its own again.


@pytest.mark.parametrize("damage", ["file", "pointer", "record"])
def test_a_damaged_list_of_5_5_is_left_to_5_5(local, monkeypatch, damage):
    in_the_old_files(local, ["org.a/hand"], watermark=NEWER, updated_at=99)
    folder = local / "catalogs"
    made = folder / "registry-0123456789abcdef.sqlite3"
    if damage == "file":
        made.write_bytes(b"SQLite format 3\x00" + b"\x00" * 64)
    elif damage == "pointer":
        (folder / "registry.json").write_text(json.dumps({"schema": 4, "file": made.name, "watermark": 3}), encoding="utf-8")
    else:
        with closing(sqlite3.connect(made)) as db, db:
            db.execute("UPDATE entries SET row = ?", (zlib.compress(b'{"id": "org.a/hand@1.0.0", "surprise": 1}'),))
    before = old_files(local)
    use_registry(monkeypatch, local, [listing("org.a/shipped")], watermark=OURS)
    assert names() == ["org.a/shipped"] and old_files(local) == before


def shape(value: object, path: str = "") -> set[str]:
    """Where a stored value has what: ``install.inputs[].name: str``."""
    if isinstance(value, dict):
        return set().union(*(shape(item, f"{path}.{key}" if path else key) for key, item in value.items()))
    if isinstance(value, list):
        return set().union(*(shape(item, path + "[]") for item in value))
    return {f"{path}: {type(value).__name__}"}


def stored_shape(folder: Path) -> dict[str, list[str]]:
    """What another version would find in the folder: the pointer, the tables and the records, read as plain files."""
    (pointer,) = (json.loads(path.read_text(encoding="utf-8")) for path in folder.glob("*.json"))
    with closing(sqlite3.connect(folder / pointer["file"])) as db:
        tables = [f"{table}.{column[1]}: {column[2]}" for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                  for column in db.execute(f'PRAGMA table_info("{table}")').fetchall()]
        records = [json.loads(zlib.decompress(row)) for (row,) in db.execute("SELECT row FROM entries")]
    return {"pointer": sorted(shape(pointer)), "tables": sorted(tables), "records": sorted(set().union(*map(shape, records)))}


def envelope(name: str, server: dict, status: str = "active") -> dict:
    return {"server": {"name": name, "version": "1.0.0", "title": name.title(), "description": "Fixture server", **server},
            "_meta": {"io.modelcontextprotocol.registry/official": {
                "status": status, "updatedAt": "2026-10-01T00:00:00Z", "publishedAt": "2026-09-01T00:00:00Z"}}}


REGISTRY = {"servers": [  # What the Registry says of a server Row-Bot connects to, runs, or can only show.
    envelope("org.a/hosted", {
        "websiteUrl": "https://a.example.test", "repository": {"url": "https://github.com/a/hosted", "source": "github"},
        "icons": [{"src": "https://a.example.test/logo.png", "mimeType": "image/png"}],
        "remotes": [{"type": "streamable-http", "url": "https://{tenant}.a.example.test/mcp",
                     "variables": {"tenant": {"description": "Your workspace", "isRequired": True}},
                     "headers": [{"name": "Authorization", "value": "Bearer {api_key}", "variables": {
                                     "api_key": {"isSecret": True, "isRequired": True, "description": "Your key"}}},
                                 {"name": "X-Region", "choices": ["eu", "us"], "default": "eu"}]}]}),
    envelope("org.b/package", {"packages": [{
        "registryType": "npm", "identifier": "fixture-notes", "version": "1.2.3", "transport": {"type": "stdio"},
        "environmentVariables": [{"name": "NOTES_TOKEN", "isSecret": True, "isRequired": True}],
        "packageArguments": [{"type": "named", "name": "--workspace", "valueHint": "workspace"},
                             {"type": "positional", "value": "serve"}]}]}),
    envelope("org.c/ended", {"remotes": [{"type": "sse", "url": "https://c.example.test/sse"}]}, status="deprecated"),
    envelope("org.d/listed", {}),
]}


def test_another_stored_shape_has_another_number(local):
    """A Row-Bot takes the app list whose number it knows for one it can read. Has this failed? Then an earlier
    version can't be trusted to read today's list: give ``index.SCHEMA`` the next number, keep the earlier list as
    5.5's is kept, and add the new shape to ``index_shapes.json``. Never change one recorded for a released number."""
    entries = as_kept(marketplace.registry_entries(REGISTRY))
    index.build(entries, captured_at=1.5, watermark=OURS, etag="v1", updated_at=2.5)
    recorded = json.loads(SHAPES.read_text(encoding="utf-8"))
    folder = local / "catalogs"
    (number,) = {str(json.loads(path.read_text(encoding="utf-8"))["schema"]) for path in folder.glob("*.json")}
    assert number in recorded, "record the shape of the new number"
    assert stored_shape(folder) == recorded[number]
    assert [key for key, known in recorded.items() if known == recorded[number]] == [number]


def as_kept(entries: list[marketplace.MarketplaceEntry]) -> list[marketplace.MarketplaceEntry]:
    """In name order, the first also found by the title of a copy left out for it."""
    first, *others = sorted(entries, key=index.canonical)
    return [registry_rules.with_titles(first, ["Another title"]), *others]
