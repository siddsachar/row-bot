"""What Row-Bot leaves out of its copy of the MCP Registry, in a release and in a person's own update (fakes only)."""
import pytest

from row_bot.integrations import apps, catalogs, icons, index
from row_bot.mcp_client import marketplace, registry_signals, registry_snapshot
import scripts.trim_catalog as release
from tests.helpers.registry import search_catalog, use_registry


def envelope(name, title="", *, url="", npm="", version="1.0.0", status="active", updated="2026-12-20T00:00:00Z"):
    server = {"name": name, "version": version, "title": title or name, "description": "Fixture server"}
    if url:
        server["remotes"] = [{"type": "streamable-http", "url": url}]
    if npm:
        server["packages"] = [{"registryType": "npm", "identifier": npm, "version": version, "transport": {"type": "stdio"}}]
    return {"server": server, "_meta": {"io.modelcontextprotocol.registry/official": {"status": status, "updatedAt": updated}}}


def record(name, title="", **fields):
    entry, = marketplace.registry_entries({"servers": [envelope(name, title, **fields)]})
    return entry


HUB = "https://hub.example.test/mcp"
RECORDS = [
    record("org.maker/weather", "Weather", url=HUB),
    record("org.maker/tides", "Tide tables", url="https://HUB.example.test/mcp/"),  # The same address, written another way.
    record("org.maker/old-weather", "Weather", url=HUB),
    record("org.maker/elsewhere", "Elsewhere", url=HUB + "/other"),
    record("org.other/weather", "Weather mirror", url=HUB),  # Another publisher: never judged a copy.
    record("org.tool/new", "Tool", npm="tool-mcp", version="2.0.0"),
    record("org.tool/first", "Tool one", npm="tool-mcp", version="1.0.0"),
    record("org.gone/nothing", "Nothing"),
    record("org.gone/ended", "Ended", url="https://ended.example.test/mcp", status="deprecated"),
    record("com.notion/ended", "Notion, ended", url="https://mcp.notion.com/old", status="deprecated"),  # In the app directory.
]
FIRST = {"org.maker/weather": (10, 1), "org.maker/tides": (30, 1), "org.maker/old-weather": (20, 1),
         "org.tool/new": (50, 1), "org.tool/first": (5, 1)}


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(icons, "_download", lambda url: pytest.fail("an icon was fetched"))
    monkeypatch.setattr(marketplace, "_fetch_json", lambda *a, **k: pytest.fail("the network was used"))
    monkeypatch.setattr(registry_snapshot.time, "sleep", lambda seconds: None)
    return tmp_path


def trimmed(local, monkeypatch):
    """The fixture records as a release ships them, indexed as at a first start."""
    use_registry(monkeypatch, local, RECORDS, records=FIRST)
    left_out = release.trim(registry_snapshot.SHIPPED, registry_signals.SHIPPED)
    for file in (local / "catalogs").iterdir():
        file.unlink()
    index._READY.clear()
    index.ensure()
    return left_out


def kept():
    return {entry.metadata["canonical_name"]: entry.metadata.get("also", []) for entry in index.rows()}


KEPT = {"com.notion/ended": [], "org.maker/elsewhere": [], "org.maker/weather": ["Tide tables"], "org.other/weather": [],
        "org.tool/first": ["Tool"]}


def test_a_release_leaves_out_what_cannot_be_set_up_and_a_publishers_repeats(local, monkeypatch):
    assert trimmed(local, monkeypatch) == {"nothing_to_set_up": 2, "same_address": 3}
    assert kept() == KEPT  # Each address keeps the first one published.
    header = registry_snapshot.read_header()
    assert header["left_out"] == {"nothing_to_set_up": 2, "same_address": 3}
    assert registry_signals.read_header()["snapshot_digest"] == header["digest"]
    assert set(registry_signals.read_all(registry_signals.SHIPPED)[1]) == {"org.maker/weather", "org.tool/first"}


def test_trimming_again_changes_nothing(local, monkeypatch):
    trimmed(local, monkeypatch)
    before = [path.read_bytes() for path in (registry_snapshot.SHIPPED, registry_signals.SHIPPED)]
    assert release.trim(registry_snapshot.SHIPPED, registry_signals.SHIPPED) == {"nothing_to_set_up": 2, "same_address": 3}
    assert [path.read_bytes() for path in (registry_snapshot.SHIPPED, registry_signals.SHIPPED)] == before


def test_signals_of_another_snapshot_are_not_trimmed(local, monkeypatch):
    use_registry(monkeypatch, local, RECORDS[:2], records=FIRST)
    use_registry(monkeypatch, local, RECORDS)
    before = registry_snapshot.SHIPPED.read_bytes()
    with pytest.raises(SystemExit, match="another Registry snapshot"):
        release.trim(registry_snapshot.SHIPPED, registry_signals.SHIPPED)
    assert registry_snapshot.SHIPPED.read_bytes() == before


def test_the_record_that_stays_is_found_by_the_name_of_one_left_out(local, monkeypatch):
    trimmed(local, monkeypatch)
    page = search_catalog(sources=["official"], query="tide tables")
    assert [(row["name"], row["match"]) for row in page["items"]] == [("Weather", "name")]


def test_a_vendors_own_record_stays_even_under_a_name_the_directory_does_not_list(monkeypatch):
    from row_bot.integrations import registry_rules
    app = apps.App(id="example", name="Example", publisher="Example", category="developer", summary="",
                   refs=("registry:com.example/known",), variants=("hosted_mcp",), domains=("example.com",))
    monkeypatch.setattr(apps, "catalog", lambda: ({"example": app}, {"registry:com.example/known": "example"}))
    assert registry_rules.in_directory(record("com.example/unlisted"))
    assert not registry_rules.in_directory(record("com.example-tools/unlisted"))


def update(monkeypatch, *envelopes):
    import json
    monkeypatch.setattr(registry_snapshot, "_get", lambda url, headers, meta: json.dumps(
        {"servers": list(envelopes), "metadata": {}}).encode())
    state = catalogs.update("official", wait=True)
    assert state["state"] == "done", state
    return kept()


def test_an_update_does_not_bring_back_what_a_release_left_out(local, monkeypatch):
    trimmed(local, monkeypatch)
    assert update(monkeypatch, envelope("org.maker/tides", "Tide tables", url=HUB, version="1.1.0"),
                  envelope("org.maker/old-weather", "Old weather", url=HUB, version="1.1.0"),
                  envelope("org.gone/nothing", "Still nothing")) == {**KEPT, "org.maker/weather": ["Old weather", "Tide tables"]}


def test_an_update_of_the_record_that_stayed_keeps_the_others_titles_while_its_address_is_the_same(local, monkeypatch):
    trimmed(local, monkeypatch)
    assert update(monkeypatch, envelope("org.maker/weather", "Weather two", url=HUB, version="2.0.0")) == KEPT
    assert index.lookup("org.maker/weather@2.0.0").name == "Weather two"
    moved = update(monkeypatch, envelope("org.maker/weather", "Weather three", url="https://new.example.test/mcp"))
    assert moved["org.maker/weather"] == []


def test_an_update_drops_a_record_that_ended_or_became_a_repeat_and_adds_a_new_one_once(local, monkeypatch):
    trimmed(local, monkeypatch)
    after = update(monkeypatch, envelope("org.other/weather", "Weather mirror", status="deprecated"),
                   envelope("org.maker/elsewhere", "Elsewhere", url=HUB),
                   envelope("org.new/b", "B", url="https://new.example.test/mcp", updated="2026-12-22T00:00:00Z"),
                   envelope("org.new/a", "A", url="https://new.example.test/mcp", updated="2026-12-23T00:00:00Z"))
    assert after == {"com.notion/ended": [], "org.maker/weather": ["Elsewhere", "Tide tables"], "org.new/b": ["A"],
                     "org.tool/first": ["Tool"]}
