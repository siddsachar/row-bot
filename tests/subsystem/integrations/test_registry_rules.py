"""What Row-Bot leaves out of its copy of the MCP Registry, in a release and in a person's own update (fakes only)."""
import pytest

from row_bot.integrations import apps, catalogs, icons, index
from row_bot.mcp_client import marketplace, registry_signals, registry_snapshot
import scripts.trim_catalog as release
from tests.helpers.registry import search_catalog, use_registry


def envelope(name, title="", *, url="", npm="", version="1.0.0", status="active", updated="2026-12-20T00:00:00Z",
             headers=(), env=(), kind="streamable-http", variables=None):
    server = {"name": name, "version": version, "title": title or name, "description": "Fixture server"}
    if url:
        server["remotes"] = [{"type": kind, "url": url, **({"headers": list(headers)} if headers else {}),
                              **({"variables": variables} if variables else {})}]
    if npm:
        server["packages"] = [{"registryType": "npm", "identifier": npm, "version": version, "transport": {"type": "stdio"},
                                **({"environmentVariables": list(env)} if env else {})}]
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


KEPT = {"com.notion/ended": [], "org.gone/ended": [], "org.maker/elsewhere": [], "org.maker/weather": ["Tide tables"], "org.other/weather": [],
        "org.tool/first": ["Tool"]}


def test_a_release_leaves_out_what_cannot_be_set_up_and_a_publishers_repeats(local, monkeypatch):
    assert trimmed(local, monkeypatch) == {"nothing_to_set_up": 1, "same_address": 3}
    assert kept() == KEPT  # Each address keeps the first one published.
    header = registry_snapshot.read_header()
    assert header["left_out"] == {"nothing_to_set_up": 1, "same_address": 3}
    assert registry_signals.read_header()["snapshot_digest"] == header["digest"]
    assert set(registry_signals.read_all(registry_signals.SHIPPED)[1]) == {"org.maker/weather", "org.tool/first"}


KEY = {"name": "X-Api-Key", "description": "Your key", "isRequired": True, "isSecret": True}


@pytest.mark.parametrize(("one", "other", "same"), [
    ({"url": HUB, "headers": [{"name": "X-Api-Host", "value": "zillow.example.test"}]},
     {"url": HUB, "headers": [{"name": "X-Api-Host", "value": "instagram.example.test"}]}, False),
    ({"url": HUB, "headers": [KEY]}, {"url": HUB}, False),  # Without the key, there is no way in.
    ({"url": HUB, "headers": [KEY]}, {"url": HUB, "headers": [{**KEY, "isRequired": False}]}, False),
    ({"url": HUB}, {"url": HUB, "kind": "sse"}, False),
    ({"npm": "tool-mcp", "env": [{"name": "MODE", "value": "jobs"}]},
     {"npm": "tool-mcp", "env": [{"name": "MODE", "value": "video"}]}, False),
    ({"npm": "tool-mcp", "env": [{"name": "MODE", "default": "jobs"}]},
     {"npm": "tool-mcp", "env": [{"name": "MODE", "default": "video"}]}, False),
    ({"url": HUB, "headers": [KEY]}, {"url": HUB, "headers": [{**KEY, "name": "x-api-key", "description": "The key we sent you"}]}, True),
    # The person fills in part of the address: only the question says which server that is.
    ({"url": "https://{slug}.hub.example.test/mcp", "variables": {"slug": {"description": "Your Analytics server's slug"}}},
     {"url": "https://{slug}.hub.example.test/mcp", "variables": {"slug": {"description": "Your Tag Manager server's slug"}}}, False),
    ({"url": "https://{slug}.hub.example.test/mcp", "variables": {"slug": {"description": "Your server's slug"}}},
     {"url": "https://{slug}.hub.example.test/mcp", "variables": {"slug": {"description": "Your server's slug"}}}, True),
    ({"npm": "tool-mcp", "version": "1.0.0", "env": [KEY]}, {"npm": "tool-mcp", "version": "2.0.0", "env": [KEY]}, True),
])
def test_only_records_that_connect_exactly_alike_are_repeats(local, monkeypatch, one, other, same):
    if "npm" in one:
        one, other = ({**fields, "env": [{**item, "name": item["name"].upper().replace("-", "_")} for item in fields["env"]]}
                      for fields in (one, other))
    use_registry(monkeypatch, local, [record("org.maker/a", "A", **one), record("org.maker/b", "B", **other)],
                 records={"org.maker/a": (10, 1), "org.maker/b": (20, 1)})
    assert release.trim(registry_snapshot.SHIPPED, registry_signals.SHIPPED)["same_address"] == int(same)


def test_a_record_its_publisher_ended_stays_and_never_replaces_the_live_one(local, monkeypatch):
    """The old name was published first: by age alone it would have been the one kept, and nobody could add the live one."""
    old, new = record("org.maker/old", "Old", url=HUB, status="deprecated"), record("org.maker/new", "New", url=HUB)
    use_registry(monkeypatch, local, [old, new], records={"org.maker/old": (10, 1), "org.maker/new": (20, 1)})
    assert release.trim(registry_snapshot.SHIPPED, registry_signals.SHIPPED) == {"nothing_to_set_up": 0, "same_address": 0}


def test_trimming_again_changes_nothing(local, monkeypatch):
    trimmed(local, monkeypatch)
    before = [path.read_bytes() for path in (registry_snapshot.SHIPPED, registry_signals.SHIPPED)]
    assert release.trim(registry_snapshot.SHIPPED, registry_signals.SHIPPED) == {"nothing_to_set_up": 1, "same_address": 3}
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
    assert after == {"com.notion/ended": [], "org.gone/ended": [], "org.maker/weather": ["Elsewhere", "Tide tables"], "org.new/b": ["A"],
                     "org.tool/first": ["Tool"]}
