"""Quality signals shipped beside the Registry snapshot: how release preparation reads them (fake GitHub
and Registry answers), how the app loads them, and how they rank, all without a network call at search."""
from datetime import date, datetime, timedelta
import importlib.util
import json
import lzma
from pathlib import Path
import socket
import time

import pytest

from row_bot.application import client_integrations as api
from row_bot.integrations import index
from row_bot.integrations.safe import TtlCache
from row_bot.mcp_client import marketplace, registry_signals
from tests.helpers.registry import search_catalog, use_registry

Repository = registry_signals.Repository
NOW = int(time.time())


def _builder():
    path = Path(__file__).resolve().parents[3] / "scripts" / "build_catalog_signals.py"
    spec = importlib.util.spec_from_file_location("build_catalog_signals", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(api, "_SEARCHES", TtlCache(1200, 64))
    monkeypatch.setattr(marketplace, "_fetch_json", lambda *a, **k: pytest.fail("a passive search fetched"))
    return tmp_path


def listing(name, title, *, repo, days=10, description="A daily digest of the subreddits you follow, summarised for "
                                                          "busy readers who skim the news each morning."):
    install = {"transport": "stdio", "command": "npx", "args": ["-y", name.rpartition("/")[2] + "@1.0.0"]}
    return marketplace.MarketplaceEntry(f"{name}@1.0.0", title, description, "official", install=install, url=repo,
        metadata={"canonical_name": name, "version": "1.0.0", "status": "active", "setup_digest": "a" * 64,
                  "updated_at": (date.today() - timedelta(days=days)).isoformat()})


def test_release_preparation_reads_each_repository_once_in_batches():
    builder = _builder()
    asked = []

    def post(text):
        asked.append(text)
        return {"data": {"rateLimit": {"remaining": 4000, "resetAt": "2026-11-05T00:00:00Z"},
                         "r0": {"stargazerCount": 881, "pushedAt": "2026-11-02T02:45:42Z", "isArchived": False,
                                "parent": None, "licenseInfo": {"spdxId": "MIT"}},
                         "r1": None,  # Gone or private: left out.
                         "r2": {"stargazerCount": 3, "pushedAt": "2025-01-01T00:00:00Z", "isArchived": True,
                                "parent": {"nameWithOwner": "Karanb192/Reddit-MCP-Buddy"}, "licenseInfo": {"spdxId": "NOASSERTION"}}}}
    entries = [marketplace.MarketplaceEntry("a@1", "a", "", "official", url=url) for url in (
        "https://github.com/karanb192/reddit-mcp-buddy", "https://github.com/gone/x.git", "https://github.com/fan/buddy/tree/main/src",
        "https://gitlab.com/elsewhere/tool", "https://github.com/karanb192/reddit-mcp-buddy/")]
    names = builder.github_repositories(entries)
    assert names == ["github.com/fan/buddy", "github.com/gone/x", "github.com/karanb192/reddit-mcp-buddy"]
    found = builder.read_repositories(["github.com/karanb192/reddit-mcp-buddy", "github.com/gone/x", "github.com/fan/buddy"],
                                      post, sleep=lambda s: None)
    assert len(asked) == 1 and 'owner: "karanb192", name: "reddit-mcp-buddy"' in asked[0]
    assert found == {
        "github.com/karanb192/reddit-mcp-buddy": Repository(881, _at("2026-11-02T02:45:42Z"), False, "", "MIT"),
        "github.com/fan/buddy": Repository(3, _at("2025-01-01T00:00:00Z"), True, "github.com/karanb192/reddit-mcp-buddy", ""),
    }


def test_release_preparation_counts_every_published_version_of_each_record():
    builder = _builder()
    pages = [
        {"servers": [_version("io.github.a/one", "2025-09-17T15:39:49Z"), _version("io.github.a/one", "2026-07-29T11:04:09Z"),
                     _version("io.github.b/unlisted", "2026-01-01T00:00:00Z")], "metadata": {"nextCursor": "c1"}},
        {"servers": [_version("io.github.a/one", "2025-09-20T10:45:00Z"), _version("io.github.a/one", "2026-10-01T00:00:00Z", "deleted"),
                     _version("io.github.c/two", "2026-11-01T00:00:00Z")], "metadata": {}},
    ]
    urls = []
    records = builder.read_records({"io.github.a/one", "io.github.c/two"}, lambda url: urls.append(url) or pages[len(urls) - 1],
                                   sleep=lambda s: None)
    assert records == {"io.github.a/one": (_at("2025-09-17T15:39:49Z"), 3), "io.github.c/two": (_at("2026-11-01T00:00:00Z"), 1)}
    assert "cursor=c1" in urls[1] and "version=" not in urls[0]  # Every version, not only the latest.


def _at(stamp):
    return int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp())


def _version(name, published, status="active"):
    return {"server": {"name": name}, "_meta": {"io.modelcontextprotocol.registry/official": {"status": status, "publishedAt": published}}}


def test_the_app_reads_the_shipped_file_and_ranks_without_it_when_it_is_missing_or_damaged(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    path = tmp_path / "registry_signals.json.xz"
    monkeypatch.setattr(registry_signals, "SHIPPED", path)
    registry_signals.prepare()
    assert registry_signals.repository("github.com/a/b") is None and registry_signals.digest() == ""
    path.write_bytes(registry_signals.encode(captured_at=1.0, snapshot_digest="d", records={"io.github.a/b": (5, 2)},
        repositories={"github.com/a/b": Repository(10, 20, False, "", "MIT"),
                      "github.com/c/fork": Repository(1, 2, False, "github.com/a/b", ""),
                      "github.com/d/fork": Repository(1, 2, False, "github.com/not/listed", "")}))
    assert registry_signals.repository("github.com/a/b") is None  # Start-up copies them before the index is built.
    registry_signals.prepare()
    assert registry_signals.repository("github.com/a/b") == Repository(10, 20, False, "", "MIT")
    assert registry_signals.repository("github.com/c/fork").fork and not registry_signals.repository("github.com/d/fork").fork
    assert registry_signals.record("io.github.a/b") == (5, 2) and registry_signals.record("other") == (0, 0)
    assert registry_signals.digest()
    header = json.dumps({"schema_version": 2, "captured_at": 1, "snapshot_digest": "d", "repositories": 1, "records": 1})
    row = '["github.com/a/b",10,20,0,"","MIT"]'
    for number, text in enumerate(('{"schema_version": 99}', header, header + "\n" + row, f'{header}\n{row}\n["r",1]\n',
                                   f'{header}\n{row}\n["r",1,1]\n["more",1,1]\n', header + "\n{}\n{}\n")):
        damaged = tmp_path / f"damaged-{number}.json.xz"
        damaged.write_bytes(lzma.compress(text.encode()))
        monkeypatch.setattr(registry_signals, "SHIPPED", damaged)
        registry_signals.prepare()
        assert registry_signals.repository("github.com/a/b") is None, text
    assert not list((tmp_path / "data").rglob("*.building"))


@pytest.mark.parametrize("harm", [lambda path: path.unlink(), lambda path: path.write_bytes(b"torn" * 400)])
def test_start_up_makes_a_lost_or_damaged_copy_again_without_building_the_index(local, monkeypatch, harm):
    use_registry(monkeypatch, local, [listing("io.github.digest/subreddit-digest", "Subreddit digest",
                                              repo="https://github.com/digest/subreddit-digest")],
                 repositories={"github.com/digest/subreddit-digest": Repository(120, NOW, False, "", "MIT")})
    before = index.current()
    copy, = (local / "catalogs").glob("signals-*")
    harm(copy)
    assert search_catalog(kind="app", query="digest")["items"][0]["name"] == "Subreddit digest"  # Search still answers.
    index._READY.clear()  # As at the next start.
    index.ensure()
    assert index.current() == before
    assert search_catalog(kind="app", query="digest")["items"][0]["signals"]["stars"] == 120


def test_a_new_release_replaces_the_prepared_signals(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    for stars in (1, 22):
        path = tmp_path / f"signals-of-release-{stars}.json.xz"
        path.write_bytes(registry_signals.encode(captured_at=1.0, snapshot_digest="d", records={},
                                                 repositories={"github.com/a/b": Repository(stars, 2, False, "", "")}))
        monkeypatch.setattr(registry_signals, "SHIPPED", path)
        registry_signals.prepare()
        assert registry_signals.repository("github.com/a/b").stars == stars
        assert len(list((tmp_path / "data" / "catalogs").glob("signals-*"))) == 1


def test_stars_let_a_well_kept_community_server_lead_and_the_index_follows_the_shipped_signals(local, monkeypatch):
    rows = [listing("io.github.digest/subreddit-digest", "Subreddit digest", repo="https://github.com/digest/subreddit-digest"),
            listing("io.github.other/news-digest", "News digest", repo="https://github.com/other/news-digest")]
    use_registry(monkeypatch, local, rows)
    plain = search_catalog(kind="app", query="digest")
    assert plain["best_match_id"] is None
    first = index.current()["file"]
    use_registry(monkeypatch, local, rows, repositories={
        "github.com/digest/subreddit-digest": Repository(120, NOW - 86400, False, "", "MIT"),
        "github.com/other/news-digest": Repository(150, NOW - 86400, True, "", "MIT")})  # More stars, but archived.
    assert index.current()["file"] != first  # Other signals: the index is ranked again.
    page = search_catalog(kind="app", query="digest")
    leader = page["items"][0]
    assert leader["name"] == "Subreddit digest" and page["best_match_id"] == leader["id"]
    assert leader["signals"]["stars"] == 120 and leader["signals"]["last_activity_at"] == NOW - 86400


def test_a_fork_with_fewer_stars_folds_into_its_parent_and_a_popular_one_stays_with_a_penalty(local, monkeypatch):
    use_registry(monkeypatch, local, [
        listing("io.github.maker/tracker", "Tracker", repo="https://github.com/maker/tracker"),
        listing("io.github.fan/tracker-fork", "Tracker fork", repo="https://github.com/fan/tracker"),
        listing("io.github.star/tracker-plus", "Tracker plus", repo="https://github.com/star/tracker"),
    ], repositories={"github.com/maker/tracker": Repository(300, NOW, False, "", "MIT"),
                     "github.com/fan/tracker": Repository(2, NOW, False, "github.com/maker/tracker", "MIT"),
                     "github.com/star/tracker": Repository(900, NOW, False, "github.com/maker/tracker", "MIT")})
    page = search_catalog(kind="app", query="tracker")
    listed = [row for row in page["items"] if row["source"] == "official"]  # Known apps can be trackers too.
    assert [(row["name"], row["forks"]) for row in listed] == [("Tracker", 1), ("Tracker plus", 0)]
    assert len(listed[0]["attributions"]) == 2


def test_searching_with_signals_never_opens_a_socket(local, monkeypatch):
    use_registry(monkeypatch, local, [listing("io.github.digest/subreddit-digest", "Subreddit digest",
                                              repo="https://github.com/digest/subreddit-digest")],
                 repositories={"github.com/digest/subreddit-digest": Repository(120, NOW, False, "", "MIT")},
                 records={"io.github.digest/subreddit-digest": (NOW - 400 * 86400, 7)})

    def refused(*args, **kwargs):
        raise AssertionError("a search opened a socket")
    monkeypatch.setattr(socket, "socket", refused)
    monkeypatch.setattr(socket, "create_connection", refused)
    page = search_catalog(kind="app", query="digest")
    assert page["items"][0]["signals"]["stars"] == 120


def _kept_up(local, monkeypatch):
    """Three copies of one kind of server: kept up, archived (with far more stars) and deprecated."""
    now = NOW - 86400
    live = listing("io.github.fan/larkfeed-live", "Larkfeed live", repo="https://github.com/fan/larkfeed-live")
    archived = listing("io.github.old/larkfeed-old", "Larkfeed old", repo="https://github.com/old/larkfeed-old",
                       description="An old way to read any larkfeed from an assistant, which many people starred before.")
    gone = listing("io.github.gone/larkfeed-gone", "Larkfeed gone", repo="https://github.com/gone/larkfeed-gone",
                   description="A withdrawn way to read larkfeeds that its own publisher tells you not to use any more.")
    gone.metadata["status"] = "deprecated"
    use_registry(monkeypatch, local, [live, archived, gone], repositories={
        "github.com/fan/larkfeed-live": Repository(4, now, False, "", "MIT"),
        "github.com/old/larkfeed-old": Repository(90000, now, True, "", "MIT"),
        "github.com/gone/larkfeed-gone": Repository(9000, now, False, "", "MIT")})


def test_archived_and_deprecated_servers_are_labelled_and_never_lead(local, monkeypatch):
    _kept_up(local, monkeypatch)
    page = search_catalog(kind="app", query="larkfeed")
    found = {row["name"]: (row["upkeep"] or {}).get("state") for row in page["items"]}
    assert found == {"Larkfeed live": None, "Larkfeed old": "archived", "Larkfeed gone": "deprecated"}
    assert page["items"][0]["name"] == "Larkfeed live"  # 90,000 stars don't put an archived server first.
    old = search_catalog(kind="app", query="larkfeed old")
    assert [row["name"] for row in old["items"]] == ["Larkfeed old"] and not old["best_match_id"]


def test_an_archived_server_is_added_only_as_install_anyway(local, monkeypatch):
    _kept_up(local, monkeypatch)
    detail, plan = api.read_item(owner_id="owner", item_id="mcp:official:io.github.old/larkfeed-old@1.0.0")
    assert detail["entry"]["next_action"] == {"kind": "connect", "label": "Install anyway"}
    assert plan["consent"]["warning"] == "Its source repository is archived, so it gets no more updates."
    live, fine = api.read_item(owner_id="owner", item_id="mcp:official:io.github.fan/larkfeed-live@1.0.0")
    assert live["entry"]["next_action"]["label"] == "Connect" and not fine["consent"].get("warning")


def test_archived_and_deprecated_servers_are_never_suggested(local, monkeypatch):
    from row_bot.integrations import scope
    _kept_up(local, monkeypatch)
    assert scope.suggestions("Larkfeed old") == [] and scope.suggestions("Larkfeed gone") == []


def test_a_reviewed_way_decides_for_itself_and_an_ended_one_never_leads_its_app(local, monkeypatch):
    """Webflow's hosted server is alive although its repository is archived; PagerDuty's old local one is not."""
    from tests.helpers.registry import use_directory
    from tests.subsystem.mcp.test_switch_to_successor import HOSTED, OLD, acme
    from row_bot.integrations import apps, scope
    hosted = marketplace.MarketplaceEntry("example.acme/mcp@1.0.0", "Acme", "Acme's hosted server.", "official",
        install={"transport": "streamable_http", "url": HOSTED["endpoint"]}, url="https://github.com/acme/mcp",
        metadata={"canonical_name": "example.acme/mcp", "version": "1.0.0", "status": "active", "setup_digest": "a" * 64})
    package = marketplace.MarketplaceEntry("example.acme/local@1.0.0", "Acme local", "Acme's old local server.", "official",
        install={"transport": "stdio", "command": "npx", "args": ["-y", "acme-mcp@1.0.0"]}, url="https://github.com/acme/mcp",
        metadata={"canonical_name": "example.acme/local", "version": "1.0.0", "status": "active", "setup_digest": "b" * 64})
    record = {**acme({**HOSTED, "recipe": ""}, OLD), "refs": ["registry:example.acme"]}
    use_directory(monkeypatch, local, record)
    use_registry(monkeypatch, local, [hosted, package], repositories={"github.com/acme/mcp": Repository(50, NOW, True, "", "MIT")})
    ways = api.app_ways(apps.catalog()[0]["acme"])
    assert [(way["name"], (way["upkeep"] or {}).get("state")) for way in ways] == [("Acme", None), ("Acme local", "deprecated")]
    assert [card["item_id"] for card in scope.suggestions("Acme")] == ["mcp:official:example.acme/mcp@1.0.0"]
    # With only its ended way listed, nothing is suggested, recommended or best.
    use_registry(monkeypatch, local, [package])
    assert scope.suggestions("Acme") == [] and not api.app_ways(apps.catalog()[0]["acme"])[0]["recommended"]


def test_a_closed_hosted_server_comes_after_the_live_local_one(local, monkeypatch):
    """Hosted ways come first, unless the hosted one shut down."""
    from tests.helpers.registry import use_directory
    from tests.subsystem.mcp.test_switch_to_successor import HOSTED, OLD, acme
    from row_bot.integrations import apps
    closed = {**HOSTED, "recipe": "", "lead": False, "lifecycle": "archived", "note": "Shut down.", "successor": "npm:acme-mcp"}
    use_directory(monkeypatch, local, {**acme(closed, {**OLD, "lifecycle": "active", "successor": ""}), "refs": ["registry:example.acme"]})
    installs = {"mcp": {"transport": "streamable_http", "url": HOSTED["endpoint"]},
                "local": {"transport": "stdio", "command": "npx", "args": ["-y", "acme-mcp@1.0.0"]}}
    use_registry(monkeypatch, local, [marketplace.MarketplaceEntry(f"example.acme/{name}@1.0.0", f"Acme {name}", "Acme's server.",
        "official", install=install, metadata={"canonical_name": f"example.acme/{name}", "version": "1.0.0", "status": "active",
                                               "setup_digest": "a" * 64}) for name, install in installs.items()])
    ways = api.app_ways(apps.catalog()[0]["acme"])
    assert [(way["name"], way["recommended"]) for way in ways] == [("Acme local", True), ("Acme mcp", False)]


def test_moved_is_a_new_name_for_the_same_kind_of_server_and_early_access_is_not_an_ending(local, monkeypatch):
    from tests.helpers.registry import use_directory
    from tests.subsystem.mcp.test_switch_to_successor import HOSTED, OLD, acme
    from row_bot.integrations import apps, upkeep
    renamed = {**OLD, "successor": "npm:@acme/mcp"}
    use_directory(monkeypatch, local, acme(HOSTED, renamed, {**OLD, "package": "npm:@acme/mcp", "lifecycle": "early_access",
                                                             "successor": "", "note": "Ask Acme for access."}))
    app = apps.catalog()[0]["acme"]
    states = [upkeep.of_way(app, way) for way in app.ways]
    assert [state and state["state"] for state in states] == [None, "moved", "early_access"]
    assert [upkeep.ended({"upkeep": state}) for state in states] == [False, True, False]


def test_someone_elses_old_server_ended_and_did_not_move_to_the_vendors(local, monkeypatch):
    from tests.helpers.registry import use_directory
    from tests.subsystem.mcp.test_switch_to_successor import HOSTED, OLD, acme
    from row_bot.integrations import apps, upkeep
    theirs = {**OLD, "lifecycle": "archived", "successor": "npm:@acme/mcp", "made_by": "Someone else"}
    use_directory(monkeypatch, local, acme(HOSTED, theirs, {**OLD, "package": "npm:@acme/mcp", "lifecycle": "active", "successor": ""}))
    app = apps.catalog()[0]["acme"]
    assert upkeep.of_way(app, app.ways[1])["state"] == "archived"
    assert upkeep.successor(app, app.ways[1]) is app.ways[2]  # Switch still leads to the vendor's own.


def test_a_no_fixes_mark_belongs_to_an_ended_way_only(local, monkeypatch):
    from tests.helpers.registry import use_directory
    from tests.subsystem.mcp.test_switch_to_successor import HOSTED, acme
    from row_bot.integrations import apps
    use_directory(monkeypatch, local, acme({**HOSTED, "no_fixes": True}))
    with pytest.raises(ValueError, match="invalid_app_catalog"):
        apps.catalog()
