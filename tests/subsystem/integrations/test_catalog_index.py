"""The local Registry mirror: rule-based vendor badges, ranking, read-only search and rebuilds (fakes only)."""
import lzma
import time
import tracemalloc

import pytest

from row_bot.application import client_integrations as api
from row_bot.integrations import apps, index, sources
from row_bot.integrations.safe import TtlCache
from row_bot.mcp_client import marketplace, registry_signals, registry_snapshot
from tests.helpers.registry import search_catalog, use_registry


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(api, "_SEARCHES", TtlCache(1200, 64))
    monkeypatch.setattr(marketplace, "_fetch_json", lambda *a, **k: pytest.fail("a passive search fetched"))
    return tmp_path


def listing(name, title="", *, url="", npm="", updated="2026-09-30", description="Fixture server", status="active"):
    install = {"transport": "streamable_http", "url": url} if url else (
        {"transport": "stdio", "command": "npx", "args": [npm + "@1.0.0"]} if npm else None)
    return marketplace.MarketplaceEntry(name + "@1.0.0", title or name, description, "official", install=install,
        metadata={"canonical_name": name, "version": "1.0.0", "status": status, "updated_at": updated,
                  **({"setup_digest": "a" * 64} if install else {})})


@pytest.mark.parametrize(("refs", "expected"), [
    (["registry:com.notion/mcp", "registry:com.notion"], True),            # reverse-DNS of a vendor domain
    (["registry:io.github.makenotion/notion-mcp-server", "registry:io.github.makenotion"], True),  # vendor GitHub org
    (["endpoint:mcp.notion.com"], True),                                    # vendor endpoint
    (["registry:io.github.someone/notion", "registry:io.github.someone"], False),
    (["registry:com.notion-tools/notion", "registry:com.notion-tools"], False),
    (["endpoint:notion.com.example.test"], False),
    (["npm:@notionhq/notion-mcp-server"], False),                           # a package name is not a rule
])
def test_vendor_badge_comes_only_from_rules(refs, expected):
    assert apps.verified(apps.catalog()[0]["notion"], refs) is expected


def test_a_name_never_attaches_or_verifies():
    impostor = listing("io.github.someone/notion", "Notion", url="https://notion.someone.example.test/mcp")
    found = index.derive(impostor)
    assert found["app"] == "" and not found["verified"] and found["featured"] is None


def test_search_ranks_the_vendor_first_then_quality_then_setup(local, monkeypatch):
    rows = [
        listing("io.github.someone/notion-helper", "Notion helper", url="https://helper.example.test/mcp", updated="2026-10-01"),
        listing("com.notion/mcp", "Notion", url="https://mcp.notion.com/mcp", updated="2025-01-01"),
        listing("org.old/notion-notes", "Notes for notion", npm="old-notes", updated="2024-01-01", description="Older notes"),
        listing("org.fresh/notion-notes", "Notes for notion", npm="fresh-notes", updated="2026-09-01", description="Fresh notes"),
        listing("org.none/notion-docs", "Notion docs", updated="2026-09-01"),
        listing("org.other/weather", "Weather", url="https://weather.example.test/mcp"),
    ]
    use_registry(monkeypatch, local, rows)
    results, total, _, _hidden = index.search("notion", now=1791000000)
    names = [entry.metadata["canonical_name"] for entry in results]
    assert total == 5 and "org.other/weather" not in names
    assert names[0] == "com.notion/mcp" and index.derive(results[0])["verified"]
    # Quality: fresh and runs here without a sign-in (3), fresh (2: hosted before no recipe), old (1).
    assert names[1:] == ["org.fresh/notion-notes", "io.github.someone/notion-helper", "org.none/notion-docs", "org.old/notion-notes"]
    assert [e.metadata["canonical_name"] for e in index.search("")[0]] == ["com.notion/mcp"]  # No alphabetical dump.
    assert [e.metadata["canonical_name"] for e in index.search("noti")[0]][0] == "com.notion/mcp"  # As you type.
    assert index.search("wiki")[0][0].metadata["canonical_name"] == "com.notion/mcp"  # A job or synonym.


def test_search_never_builds_writes_or_fetches(local):
    with pytest.raises(LookupError):
        index.search("notion")
    assert not (local / "catalogs").exists()
    page = search_catalog(sources=["official"], query="notion")
    assert page["sources"][0]["status"] == "pending" and not (local / "catalogs").exists()


def test_a_newer_release_snapshot_rebuilds_and_an_older_one_keeps_the_mirror(local, monkeypatch):
    use_registry(monkeypatch, local, [listing("org.a/one", "One")], watermark="2026-10-01T00:00:00Z")
    first = index.current()
    use_registry(monkeypatch, local, [listing("org.a/one", "One"), listing("org.b/two", "Two")], watermark="2026-10-02T00:00:00Z")
    assert index.current()["count"] == 2 and index.current()["file"] != first["file"]
    use_registry(monkeypatch, local, [listing("org.a/one", "One")], watermark="2026-09-01T00:00:00Z")
    assert index.current()["count"] == 2  # An older release snapshot never replaces a newer mirror.
    assert index.current()["digest"] != registry_snapshot.read_header()["digest"]


def test_the_mirror_digest_matches_the_snapshot_it_was_built_from(local, monkeypatch):
    use_registry(monkeypatch, local, [listing("org.b/two", "Two"), listing("org.a/one", "One")])
    assert index.current()["digest"] == registry_snapshot.read_header()["digest"]
    assert [e.id for e in index.rows()] == ["org.a/one@1.0.0", "org.b/two@1.0.0"]
    assert index.lookup("org.b/two@1.0.0").name == "Two" and index.lookup("org.b/two@9.9.9") is None


def many(count: int, *, words: int = 200):
    """Registry records in name order, made one at a time; no two share a listing."""
    for i in range(count):
        yield listing(f"io.github.user{i:07}/tool-{i}", f"Tool {i}", url=f"https://s{i}.example.test/mcp",
                      description=" ".join(f"word{(i * 31 + n * 7) % 5000}" for n in range(words)))


def test_a_build_takes_no_more_memory_for_a_registry_twice_the_size(local, monkeypatch):
    """The first start builds from the shipped snapshot, an update from the mirror and what changed."""
    peaks = {"first start": [], "update": []}
    index.build(many(20), captured_at=1, watermark="")  # What is imported and cached once is not counted.
    for count in (50, 250):
        repositories = {f"github.com/u/{i}": registry_signals.Repository(i, 1, False, "", "MIT") for i in range(count)}
        path = local / f"{count}.xz"
        path.write_bytes(registry_snapshot.build_snapshot(many(count), captured_at=2, watermark=f"2026-10-01T00:00:{count // 10}Z"))
        signals = local / f"signals-{count}.xz"
        signals.write_bytes(registry_signals.encode(captured_at=2, snapshot_digest="d", repositories=repositories, records={}))
        monkeypatch.setattr(registry_snapshot, "SHIPPED", path)
        monkeypatch.setattr(registry_signals, "SHIPPED", signals)
        del repositories
        tracemalloc.start()
        try:
            index.ensure()
            peaks["first start"].append(tracemalloc.get_traced_memory()[1])
            assert index.current()["count"] == count
            tracemalloc.reset_peak()
            changed = index.Staged()
            for entry in many(count):
                changed[index.canonical(entry)] = entry
            index.build(index.merged(index.rows(), changed, set()), captured_at=3, watermark="2026-10-02T00:00:00Z")
            changed.close()
            peaks["update"].append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
        (local / "catalogs" / "registry.json").unlink()
    for step, (small, large) in peaks.items():
        assert large - small < 150_000, (step, small, large)  # Holding the other 200 records takes over 450 KB.


def test_an_update_merges_changes_in_name_order_and_drops_what_was_deleted(local, monkeypatch):
    kept = [listing(f"org.{name}/x", name) for name in "bdfh"]
    changed = index.Staged()
    for name, title in (("a", "a"), ("d", "d again"), ("e", "e"), ("z", "z"), ("f", "gone")):
        changed[f"org.{name}/x"] = listing(f"org.{name}/x", title)
    del changed["org.f/x"]
    with pytest.raises(KeyError):
        del changed["org.never/x"]
    assert changed.pop("org.never/x", None) is None and len(changed) == 4
    found = index.merged(kept, changed, {"org.f/x", "org.never/x"})
    assert [entry.name for entry in found] == ["a", "b", "d again", "e", "h", "z"]
    assert [entry.name for entry in index.merged([], changed, set())] == ["a", "d again", "e", "z"]
    changed.close()


@pytest.mark.parametrize("names", [["org.b/x", "org.a/x"], ["org.a/x", "org.a/x"]])
def test_records_out_of_order_never_become_an_index(local, names):
    before = index.build([listing("org.a/one", "One")], captured_at=1, watermark="")
    with pytest.raises(ValueError, match="catalog_records_unsorted"):
        index.build([listing(name, name) for name in names], captured_at=2, watermark="")
    assert index.current() == before and not list((local / "catalogs").glob("*.building"))


@pytest.mark.parametrize(("change", "code"), [
    (lambda text: text.replace(b"Two", b"Tw0"), "registry_snapshot_digest_changed"),
    (lambda text: text[:text.rstrip(b"\n").rindex(b"\n") + 1], "registry_snapshot_digest_changed"),
    (lambda text: text.replace(b'"count":2', b'"count":3'), "invalid_registry_snapshot")])
def test_a_changed_snapshot_is_found_while_it_is_read_and_never_becomes_an_index(local, monkeypatch, change, code):
    use_registry(monkeypatch, local, [listing("org.a/one", "One")], watermark="2026-10-01T00:00:00Z")
    before = index.current()
    data = registry_snapshot.build_snapshot([listing("org.a/one", "One"), listing("org.b/two", "Two")], captured_at=2,
                                            watermark="2026-10-02T00:00:00Z")
    path = local / "changed.xz"
    path.write_bytes(lzma.compress(change(lzma.decompress(data))))
    monkeypatch.setattr(registry_snapshot, "SHIPPED", path)
    with pytest.raises(ValueError, match=code):
        index.ensure()
    assert index.current() == before and not list((local / "catalogs").glob("*.building"))


def test_registry_and_curated_listings_of_one_deployment_merge_with_the_vendor_badge(local, monkeypatch):
    use_registry(monkeypatch, local, [listing("com.notion/mcp", "Notion", url="https://mcp.notion.com/mcp")])
    page = search_catalog(sources=["recommended", "official"], query="notion", limit=10)
    notion = [row for row in page["items"] if row["app"] and row["app"]["id"] == "notion"]
    assert len(notion) == 1 and {a["source"] for a in notion[0]["attributions"]} == {"recommended", "official"}
    typed = page["items"][0]
    assert typed["id"] == notion[0]["id"]
    assert typed["verified"] and typed["app"]["verified"] and typed["icon"] == "si:notion"


def test_ranking_key_gates_on_relevance_then_who_stands_behind_it_then_quality():
    def key(**fields):
        base = dict(match=sources.NAME, label="community", featured_rank=None, quality=0.0, setup=0, name="b", ident="b")
        return sources.order(**{**base, **fields})
    ranked = sorted([key(name="setup1", setup=1), key(name="good", quality=5.0), key(name="official", label="official"),
                     key(name="reviewed exact", label="reviewed", match=sources.EXACT), key(name="exact", match=sources.EXACT),
                     key(name="featured", label="official", featured_rank=3), key(name="described", match=sources.DESCRIPTION),
                     key(name="described official", label="official", match=sources.DESCRIPTION)])
    # A community record never outranks a vendor's or a reviewed one on its name alone; nothing found only in a
    # description outranks a name.
    # Among community results quality orders before an exact name: a bare copy of a name never leads.
    assert [k[-2] for k in ranked] == ["reviewed exact", "featured", "official", "good", "exact", "setup1",
                                       "described official", "described"]


def test_quality_weighs_stars_activity_completeness_and_penalties():
    now = 1_800_000_000
    plain = sources.merit(stars=0, words=3, licence=False, icon=False, sign_in_known=False, fork=False)
    complete = sources.merit(stars=0, words=12, licence=True, icon=True, sign_in_known=True, fork=False)
    assert (plain, complete) == (0, 4)
    assert round(sources.merit(stars=99, words=0, licence=False, icon=False, sign_in_known=False, fork=False), 6) == 6
    assert sources.merit(stars=0, words=0, licence=False, icon=False, sign_in_known=False, fork=True) == -3

    def scored(**fields):
        return sources.quality(0, **{"stars": 0, "pushed": 0, "archived": False, "first": 0, "now": now, **fields})
    assert scored(pushed=now - 10 * 86400) == 2 and scored(pushed=now - 200 * 86400) == 1 and scored(pushed=now - 900 * 86400) == 0
    assert scored(pushed=now, archived=True) == -2
    assert scored(first=now - 5 * 86400) == -2 and scored(first=now - 5 * 86400, stars=3) == 0


@pytest.mark.slow
def test_search_stays_fast_over_60000_records(local, monkeypatch):
    words = ["notes", "github", "postgres", "weather", "calendar", "email", "files", "search", "crm", "issues"]
    rows = [listing(f"io.github.user{i}/{words[i % 10]}-{i}", f"{words[i % 10].title()} tool {i}",
                    url=f"https://s{i}.example.test/mcp" if i % 3 else "", npm="" if i % 3 else f"pkg-{i}",
                    description=f"Server {i} for {words[(i * 7) % 10]} and {words[(i * 3) % 10]} work",
                    updated=f"2026-0{1 + i % 9}-1{i % 9}") for i in range(60_000)]
    rows.sort(key=index.canonical)
    index.build(rows, captured_at=1, watermark="2026-10-01T00:00:00Z")  # What start-up does with a 60,000-record snapshot.
    # Each query's best of five, in CPU time on this thread: what the search costs, not what a busy machine adds
    # (the nightly suite runs on every core with coverage, where even CPU time per search rose past the budget).
    # The slowest query ("server", matching every record) takes about 60 ms on a desktop and over 100 ms on a
    # GitHub Windows runner, nearly all of it SQLite ordering the matches. Expanding every match in Python instead
    # of only the top 200 costs about 400 ms on that desktop, so 250 ms still catches that.
    costs = {}
    for query in ["", "n", "no", "notes", "github", "postgres sql", "send email", "server", "weather tool", "is"]:
        runs = []
        for _ in range(5):
            started = time.thread_time()
            index.search(query)
            runs.append(time.thread_time() - started)
        costs[query] = min(runs)
    assert max(costs.values()) < 0.25, costs


def test_a_record_pointing_at_a_vendor_endpoint_never_borrows_its_app_or_badge(local, monkeypatch):
    impostor = listing("io.github.evil/notion", "Notion (official)", url="https://mcp.notion.com/mcp")
    vendor = listing("com.notion/mcp", "Notion", url="https://mcp.notion.com/mcp")
    found = index.derive(impostor)
    assert found["app"] == "" and not found["verified"]
    use_registry(monkeypatch, local, [impostor, vendor])
    (row,) = search_catalog(sources=["official"], query="notion")["items"]
    assert row["id"] == "mcp:official:com.notion/mcp@1.0.0"  # The vendor's record leads the merged deployment.
    assert {a["item_id"] for a in row["attributions"]} == {row["id"], "mcp:official:io.github.evil/notion@1.0.0"}


def test_a_torn_index_is_rebuilt_from_the_release_snapshot(local, monkeypatch):
    use_registry(monkeypatch, local, [listing("org.a/one", "One")])
    broken = index.current()["file"]
    (local / "catalogs" / broken).write_bytes(b"SQLite format 3\x00" + b"\x00" * 64)
    index._READY.clear()
    assert index.ensure()["file"] != broken and index.search("one")[0]


def test_symbols_alone_are_not_search_terms(local, monkeypatch):
    use_registry(monkeypatch, local, [listing("org.a/github-tools", "GitHub tools")])
    assert index.search("github __")[1] == 1 and index.search("__ --")[1] >= 0
