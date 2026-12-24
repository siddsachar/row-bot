"""The signed catalog pack: only an intact pack signed by a key the app ships is read, and the last good one is kept."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from row_bot.integrations import apps, catalogs, index, pack
from row_bot.mcp_client import marketplace, registry_signals, registry_snapshot
import scripts.catalog_pack as release
from tests.helpers.catalog_pack import (catalog_readers, public, refuse, throwaway_key, use_package, write_parts,
                                        write_signed)
from tests.helpers.registry import search_catalog

pytestmark = pytest.mark.platform


@pytest.fixture
def key():
    return throwaway_key()


@pytest.fixture
def package(monkeypatch, tmp_path, key) -> Path:
    """A package folder with a signed catalog, whose one app is called "First"."""
    folder = use_package(monkeypatch, tmp_path, key)
    write_parts(folder, app="First")
    write_signed(key, version="2026.12.10")
    return folder


def app_name(found: pack.Pack) -> str:
    return json.loads(found.locate("apps.json").read_text(encoding="utf-8"))["apps"][0]["name"]


def edit(path: Path, change) -> None:
    value = json.loads(path.read_text(encoding="utf-8"))
    change(value)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_a_signed_pack_is_read_and_kept(package):
    found = pack.resolve()
    assert (found.state, found.version, app_name(found)) == ("signed", "2026.12.10", "First")
    assert pack.keep(found) is True
    (kept,) = pack.store().iterdir()
    assert pack.verify(kept / pack.MANIFEST, kept.joinpath) == found.manifest
    before = {path.name: path.stat().st_mtime_ns for path in kept.iterdir()}
    assert pack.keep(found) is True  # Kept once: a later start writes nothing.
    assert {path.name: path.stat().st_mtime_ns for path in kept.iterdir()} == before


def _change_a_part(package, key):
    edit(pack.shipped("apps.json"), lambda value: value["apps"][0].update(name="Forged"))


def _same_size_change(package, key):
    path = pack.shipped("registry_snapshot.jsonl.xz")
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(data)


def _truncate_a_part(package, key):
    path = pack.shipped("registry_signals.json.xz")
    path.write_bytes(path.read_bytes()[:-5])


def _remove_a_part(package, key):
    pack.shipped("recommended_servers.json").unlink()


def _remove_the_manifest(package, key):
    pack.shipped_manifest().unlink()


def _garbage_manifest(package, key):
    pack.shipped_manifest().write_bytes(b"\x00\xff not json")


def _drop_the_signature(package, key):
    edit(pack.shipped_manifest(), lambda value: value.pop("signature"))


def _edit_the_manifest(package, key):
    edit(pack.shipped_manifest(), lambda value: value["manifest"].update(version="2027.01.01"))


def _list_the_forged_part(package, key):
    """A forger who fixes the digests too still lacks the key."""
    _change_a_part(package, key)
    manifest = release.build_manifest(pack.shipped, version="2026.12.11", release="9.8.7", captured_at=1.0)
    edit(pack.shipped_manifest(), lambda value: value.update(manifest=manifest))


def _sign_with_another_key(package, key):
    _change_a_part(package, key)
    write_signed(throwaway_key(), version="2026.12.11")


def _borrow_the_key_id(package, key):
    """Another key's signature under the trusted key's name."""
    _sign_with_another_key(package, key)
    edit(pack.shipped_manifest(), lambda value: value.update(key=next(iter(public(key)))))


def _leave_a_part_out_of_the_list(package, key):
    manifest = release.build_manifest(pack.shipped, version="2026.12.11", release="9.8.7", captured_at=1.0)
    del manifest["parts"]["skills.json"]
    pack.shipped_manifest().write_text(json.dumps(release.sign_manifest(manifest, key)), encoding="utf-8")


def _another_schema(package, key):
    manifest = release.build_manifest(pack.shipped, version="2026.12.11", release="9.8.7", captured_at=1.0)
    manifest["parts"]["apps.json"]["schema"] += 1
    pack.shipped_manifest().write_text(json.dumps(release.sign_manifest(manifest, key)), encoding="utf-8")


BAD = {
    "pack_part_changed": (_change_a_part, _same_size_change, _truncate_a_part),
    "pack_part_missing": (_remove_a_part,),
    "pack_unsigned": (_remove_the_manifest, _drop_the_signature),
    "invalid_pack_manifest": (_garbage_manifest,),
    "pack_signature_invalid": (_edit_the_manifest, _list_the_forged_part, _sign_with_another_key, _borrow_the_key_id),
    "pack_for_another_version": (_leave_a_part_out_of_the_list, _another_schema),
}
CASES = [pytest.param(reason, damage, id=damage.__name__.strip("_")) for reason, cases in BAD.items() for damage in cases]


@pytest.mark.parametrize(("reason", "damage"), CASES)
def test_a_bad_pack_is_refused_and_the_last_good_one_is_used(package, key, reason, damage):
    pack.keep(pack.resolve())
    damage(package, key)
    found = pack.resolve()
    assert (found.state, found.reason, found.version, app_name(found)) == ("last_good", reason, "2026.12.10", "First")
    assert pack.keep(found) is False  # Only a signed, shipped pack becomes the last good one.
    assert len(list(pack.store().iterdir())) == 1


@pytest.mark.parametrize(("reason", "damage"), CASES)
def test_without_a_good_copy_a_bad_pack_reads_as_nothing(package, key, reason, damage):
    damage(package, key)
    found = pack.resolve()
    assert (found.state, found.reason) == ("refused", reason)
    assert not any(found.locate(name).exists() for name in pack.PARTS)


def test_a_kept_copy_is_checked_too_and_a_development_marker_never_counts_there(package, key):
    pack.keep(pack.resolve())
    (kept,) = pack.store().iterdir()
    _change_a_part(package, key)
    (kept / pack.MANIFEST).write_text('{"development": true}', encoding="utf-8")
    assert pack.resolve().state == "refused"


def test_a_new_release_replaces_the_kept_pack_only_once_its_copy_is_whole(package, key, monkeypatch):
    from row_bot.integrations import safe
    pack.keep(pack.resolve())
    write_parts(package, app="Second")
    write_signed(key, version="2026.12.20")
    second = pack.resolve()
    write, written = safe.write_atomic, []

    def full_disk(path, data, **options):
        if len(written) == 3:
            raise OSError("disk full")
        written.append(path)
        write(path, data, **options)
    monkeypatch.setattr(safe, "write_atomic", full_disk)
    with pytest.raises(OSError, match="disk full"):
        pack.keep(second)
    pack.shipped("apps.json").write_text("{}", encoding="utf-8")
    assert app_name(pack.resolve()) == "First"  # The one before it still serves.

    monkeypatch.setattr(safe, "write_atomic", write)
    write_parts(package, app="Second")
    assert pack.keep(pack.resolve()) is True
    assert len(list(pack.store().iterdir())) == 1
    pack.shipped("apps.json").write_text("{}", encoding="utf-8")
    assert app_name(pack.resolve()) == "Second"


def test_the_newest_kept_pack_wins(package, key, tmp_path):
    for version, name in (("2026.12.09.2", "Older"), ("2026.12.10.10", "Newest"), ("2026.12.10.9", "Middle")):
        write_parts(package, app=name)
        write_signed(key, version=version)
        pack.keep(pack.resolve(), folder=tmp_path / version)
        for kept in (tmp_path / version).glob("pack-*"):
            pack.store().mkdir(parents=True, exist_ok=True)
            kept.rename(pack.store() / kept.name)
    pack.shipped_manifest().unlink()
    assert app_name(pack.resolve()) == "Newest"


def test_a_part_behind_a_link_is_refused(package, tmp_path):
    path = pack.shipped("apps.json")
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_bytes(path.read_bytes())
    path.unlink()
    try:
        os.symlink(elsewhere, path)
    except OSError:
        pytest.skip("this account may not make links")
    assert pack.resolve().state == "refused"


@pytest.fixture
def refused(monkeypatch, tmp_path):
    """The app as it runs when its catalog was refused and none is kept."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    refuse(monkeypatch, tmp_path)
    yield
    for reader in catalog_readers():
        reader.cache_clear()


def test_a_refused_catalog_names_no_way_and_raises_nowhere(request):
    """What asks which reviewed way a connection or a catalog row is gets no answer, as for any app it doesn't know."""
    ways = [(app, way) for app in apps.catalog()[0].values() for way in app.ways]
    app, hosted = next(pair for pair in ways if pair[1].endpoint)
    package = next(way.package for _, way in ways if way.package)
    name = package.partition(":")[2]
    connections = ({"url": hosted.endpoint}, {"command": "uvx" if package.startswith("pypi:") else "npx", "args": [name]},
                   {"source": {"marketplace": "curated", "id": "github-hosted"}}, {}, None)
    rows = (("mcp:official:any", "mcp:endpoint:http:" + hosted.endpoint.removeprefix("https://")),
            ("mcp:official:any", f"mcp:{package}@1.2.3"), ("mcp:curated:github-hosted", ""), ("", ""))
    assert apps.way_of(connections[0]) == (app, hosted) and apps.way_of(connections[1])[1].package == package
    assert apps.way_at(*rows[0]) == hosted and apps.way_at(*rows[1]).package == package
    request.getfixturevalue("refused")
    assert [apps.way_of(cfg) for cfg in connections] == [None] * 5
    assert [apps.way_at(*row) for row in rows] == [None] * 4


def test_a_refused_catalog_says_so_and_never_breaks_the_app(refused):
    with pytest.raises(ValueError, match="catalog_snapshot_unavailable"):
        catalogs.start()  # Start-up logs it and carries on, as for any missing snapshot.
    page = search_catalog(query="github", sources=["recommended", "official"])
    assert page["total"] == 0
    assert {row["source"]: row["status"] for row in page["sources"]} == {"recommended": "unavailable", "official": "unavailable"}
    assert all("couldn't check the app catalog" in row["message"] and "Update or reinstall Row-Bot" in row["message"]
               for row in page["sources"])
    (skills,) = search_catalog(query="", kind="skill", sources=["featured_skills"])["sources"]
    assert (skills["status"], skills["message"]) == ("unavailable", page["sources"][0]["message"])


def test_a_refused_catalog_keeps_the_registry_mirror_already_built(monkeypatch, tmp_path, refused):
    entries = marketplace.registry_entries({"servers": [{
        "server": {"name": "org.example/one", "version": "1.0.0", "title": "One", "description": "Fixture",
                   "remotes": [{"type": "streamable-http", "url": "https://mcp.example.org/mcp"}]},
        "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "updatedAt": "2026-12-01T00:00:00Z"}}}]})
    index.build(entries, captured_at=1.0, watermark="2026-12-01T00:00:00Z")
    catalogs.start()
    assert [entry.id for entry in index.rows()] == ["org.example/one@1.0.0"]


def test_start_up_keeps_the_signed_catalog(package, monkeypatch):
    found = pack.resolve()
    monkeypatch.setattr(pack, "current", lambda: found)
    monkeypatch.setattr(index, "ensure", lambda: {})
    catalogs.start()
    assert [path.name[:5] for path in pack.store().iterdir()] == ["pack-"]


def test_this_checkouts_catalog_is_signed_or_marked_and_every_part_can_be_signed():
    """Between releases the catalog files change freely under the development marker. If this fails after an edit,
    run ``python scripts/catalog_pack.py develop``; if a part's schema changed, change ``pack.PARTS`` with it."""
    assert pack.resolve().state in {"development", "signed"}
    manifest = release.build_manifest(pack.shipped, version="2026.12.24", release="9.8.7", captured_at=1.0)
    assert set(manifest["parts"]) == set(pack.PARTS)
    assert pack.PARTS["registry_snapshot.jsonl.xz"][1] == registry_snapshot.SCHEMA
    assert pack.PARTS["registry_signals.json.xz"][1] == registry_signals.SCHEMA
