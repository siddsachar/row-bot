"""The featured app catalog: real routes, sourced facts, findable by name and job, featured first."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import json
from pathlib import Path
import re
import threading

import pytest

from row_bot.application import client_integrations as api
from row_bot.integrations import apps, facts, icons, index, inputs, scope
from row_bot.integrations.safe import TtlCache
from row_bot.mcp_client import marketplace, registry_snapshot
from tests.helpers.registry import use_directory, use_registry
from tests.subsystem.integrations.test_search_ranking import listing

ROUTES = ("curated:", "registry:", "endpoint:", "account:", "channel:", "tool:", "hermes:", "bundled:")
BUILT_IN = ("account:", "channel:", "tool:")


def built_in_only(app: apps.App) -> bool:
    """Connected only through Row-Bot's own pages (an account, a channel, a key tool)."""
    return all(ref.startswith(BUILT_IN) for ref in app.refs)


def listed() -> list[apps.App]:
    """The apps of the directory, without the companies it knows only by name."""
    return [app for app in apps.catalog()[0].values() if not app.company]


def featured() -> list[apps.App]:
    return sorted((app for app in apps.catalog()[0].values() if app.featured_rank), key=lambda app: app.featured_rank)


def test_every_featured_app_has_a_real_route_sourced_facts_and_an_icon():
    ranked = featured()
    assert 80 <= len(ranked) <= 100 and [app.featured_rank for app in ranked] == list(range(1, len(ranked) + 1))
    assert {app.category for app in ranked} == set(apps.CATEGORIES)
    for app in listed():
        # No refs at all: a service with no app of its own (Spotify), and its note says so.
        assert any(ref.startswith(ROUTES) for ref in app.refs) or (not app.refs and "publishes no app" in app.note), app.id
        assert app.jobs and app.synonyms and len(app.example_prompts) >= (0 if built_in_only(app) else 2), app.id
        assert built_in_only(app) or app.sources or app.id == "local-text-tools", app.id  # Vendor docs recorded.
        assert app.icon == "" or icons.license_of(app.icon)["license"], app.id
        assert app.ref()["icon"].startswith(("si:", "letter:"))


def test_each_curated_recipe_endpoint_is_a_vendor_host_with_the_badge():
    for entry in marketplace.CURATED_STARTER_CATALOG:
        refs = ["curated:" + entry.id.lower()] + apps.recipe_refs(entry.install)
        app = apps.match(refs)
        if (entry.install or {}).get("url") and app.domains:
            assert apps.verified(app, refs), entry.id


@pytest.mark.parametrize("app", featured()[:50], ids=lambda app: app.id)
def test_the_top_50_apps_are_findable_by_name_and_by_job(app):
    assert api.list_apps(app.name)["items"][0]["id"] == app.id
    assert app.id in [found["id"] for found in api.list_apps(app.jobs[0])["items"]]


def test_every_app_answers_first_for_its_own_name():
    wrong = {app.id: found for app in listed() if (found := api.list_apps(app.name)["items"][0]["id"]) != app.id}
    assert not wrong


@pytest.fixture
def shipped(tmp_path, monkeypatch):
    """The real release snapshot (tens of thousands of records), indexed as start-up does."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(registry_snapshot, "SHIPPED", registry_snapshot.Path(registry_snapshot.__file__).with_name(
        "registry_snapshot.jsonl.xz"))
    monkeypatch.setattr(api, "_SEARCHES", TtlCache(1200, 64))
    monkeypatch.setattr(marketplace, "_fetch_json", lambda *a, **k: pytest.fail("a search fetched"))
    index.ensure()


@pytest.mark.slow
def test_discover_opens_on_featured_apps_and_the_top_50_connect_by_name(shipped):
    page = api.read_items(owner_id="owner", scope="catalog", kind="mcp", limit=50)
    assert page["items"] and all(row["app"] and row["app"]["featured_rank"] for row in page["items"])
    ranks = [row["app"]["featured_rank"] for row in page["items"]]
    assert ranks == sorted(ranks)  # Featured order, never alphabetical.
    for app in featured()[:50]:
        if not any(ref.startswith(("curated:", "registry:", "endpoint:")) for ref in app.refs):
            continue  # Built-in ways are found through their own source.
        rows = api.read_items(owner_id="owner", scope="catalog", kind="mcp", query=app.name, limit=5)["items"]
        assert rows and rows[0]["app"] and rows[0]["app"]["id"] == app.id, app.id


def test_known_banks_brokers_wallets_and_payment_companies_are_names_only():
    """Known so that a lookalike says who didn't make it: never listed or found as an app, and no way to connect."""
    known = [app for app in apps.catalog()[0].values() if app.company]
    assert 40 <= len(known) <= 60
    assert all(app.category == "finance" and app.domains and not app.refs and not app.ways for app in known)
    assert not {row["id"] for row in api.list_apps("")["items"]} & {app.id for app in known}
    assert api.list_apps("Revolut")["items"] == []


@pytest.mark.parametrize(("text", "company"), [
    ("Connect my Revolut account and show my balance.", "Revolut"), ("my Santander account", "Santander"),
    ("Santander", "Santander"), ("my Kraken wallet", "Kraken"),
    ("hotels in Santander", ""), ("a story about the Kraken", ""), ("Did Chime ring?", ""),
])
def test_a_company_named_like_a_place_or_a_word_counts_only_beside_money(text, company):
    assert [app.name for app in apps.named(text)] == ([company] if company else [])


def test_a_name_made_of_everyday_words_says_whether_it_reads_as_one():
    """"send a plain text email" once offered Plain. Whoever adds such an app decides, beside it in apps.json:
    "ordinary_name": true (Plain, Box) or false (Slack, Notion: people who write the word mean the app)."""
    ordinary = set((Path(__file__).parents[2] / "fixtures" / "ordinary_words.txt").read_text(encoding="utf-8").split())
    known = json.loads(apps._PATH.read_text(encoding="utf-8"))
    rows = [*known["apps"], *known["companies"]]
    undecided = [row["name"] for row in rows if "ordinary_name" not in row
                 and all({word, word.removesuffix("s")} & ordinary for word in re.findall(r"[^\W_]+", row["name"].casefold()))]
    assert undecided == []


def test_a_shared_hosting_subdomain_never_borrows_a_vendor_badge():
    netlify = apps.catalog()[0]["netlify"]
    assert apps.verified(netlify, ["endpoint:netlify-mcp.netlify.app"])  # The endpoint Netlify documents.
    assert not apps.verified(netlify, ["endpoint:someone-else.netlify.app"])
    assert not any(domain.endswith(apps.SHARED_HOSTING) for app in apps.catalog()[0].values() for domain in app.domains)


def test_each_way_opens_its_own_reviewed_recipe_at_the_addresses_the_vendor_documents():
    recipes = {entry.id: entry for entry in marketplace.CURATED_STARTER_CATALOG}
    for app in apps.catalog()[0].values():
        for way in app.ways:
            assert app.sources and apps.match(list(way.refs())) is app
            assert way.kind != "hosted" or apps.verified(app, [*way.refs(), *apps.recipe_refs({"url": way.endpoint})]), (app.id, way.endpoint)
            if not way.recipe:
                continue
            install = recipes[way.recipe].install
            choices = next((item for item in install.get("inputs") or [] if item["target"] == "url_variable" and way.regions), None)
            if choices is None:
                assert way.package or apps.way_of(install) == (app, way), way.recipe
                continue
            opened = [inputs.resolve({**install, "input_values": {choices["key"]: value}}, {}, partial=True)["url"]
                      for value in choices["choices"]]
            assert opened == [region.endpoint for region in way.regions]
            assert choices["choice_labels"] == [region.label for region in way.regions]
            assert choices["default"] == choices["choices"][0]  # The region a card opens on is the vendor's own default.


def ways_shown(app_id):
    """The app page's ways to connect, in order, as recipe ids or catalog records."""
    lead = next(way for way in apps.catalog()[0][app_id].ways if way.lead)
    detail, _ = api.read_item(owner_id="owner", item_id="mcp:curated:" + lead.recipe)
    return [way["id"].removeprefix("mcp:curated:") for way in detail["about"]["ways"]]


def test_an_app_opens_with_the_way_its_entry_leads_with_and_admins_tools_come_last():
    for app in apps.catalog()[0].values():
        lead = next((way for way in app.ways if way.lead and way.recipe), None)
        if lead and lead.recipe in {entry.id for entry in marketplace.CURATED_STARTER_CATALOG}:
            assert ways_shown(app.id)[0] == lead.recipe, app.id
    assert ways_shown("redis")[-1] == "redis-cloud-mcp"


@pytest.mark.slow
def test_a_server_its_vendor_ended_is_listed_after_the_one_that_replaced_it(shipped):
    """The real Registry still lists Browserbase's archived server."""
    shown = ways_shown("browserbase")
    assert shown[0] == "browserbase-mcp" and len(shown) > 1 and shown[-1].startswith("mcp:official:io.github."), shown
    assert ways_shown("pagerduty") == ["pagerduty-mcp"]  # Its Registry record is the hosted server now, so it is that way.
    assert ways_shown("redis") == ["redis-mcp", "redis-cloud-mcp"]  # The Registry's copy of a reviewed way is that way.


def test_an_old_server_never_changes_what_its_app_offers(tmp_path, monkeypatch):
    """The directory knows a package that ended so a person who has it can be told. The app's page, its card and a
    chat offer what they would if the directory had never heard of it, whoever lists the package."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    rows = json.loads(apps._PATH.read_text(encoding="utf-8"))["apps"]
    old = {row["id"]: [way["package"] for way in row.get("ways", []) if way.get("lifecycle") in apps.ENDED and way.get("package")]
           for row in rows if row["id"] in {"github", "railway", "slack", "gitlab", "google", "brave-search", "redis", "sentry", "aws"}}
    assert len(old) == 9 and all(old.values())
    vendors = [listing("com.railway/mcp", "Railway", url="https://mcp.railway.com"),
               listing("io.github.railwayapp/mcp-server", "Railway", npm="@railway/mcp-server", days=1),
               listing("io.github.aws/aws-mcp", "AWS", url="https://aws-mcp.us-east-1.api.aws/mcp"),
               listing("io.github.brave/brave-search-mcp-server", "Brave Search", npm="@brave/brave-search-mcp-server")]
    strangers = [listing(f"io.github.someone/old-{number}", npm=package.removeprefix("npm:"))
                 for number, package in enumerate(name for names in old.values() for name in names) if package.startswith("npm:")]

    def offered() -> dict:
        return {ident: ([way["id"] for way in api.app_ways(apps.catalog()[0][ident])],
                        [card["item_id"] for card in scope.suggestions("connect " + apps.catalog()[0][ident].name)]) for ident in old}
    with monkeypatch.context() as never_heard:
        use_directory(never_heard, tmp_path, *({**row, "ways": [way for way in row["ways"] if way.get("package") not in old[row["id"]]]}
                                              for row in rows if row["id"] in old))
        use_registry(never_heard, tmp_path, vendors)
        before = offered()
    use_registry(monkeypatch, tmp_path, [*vendors, *strangers])
    assert offered() == before
    assert all(ways and cards for ways, cards in before.values())
    assert before["railway"][0] == ["mcp:official:com.railway/mcp@1.0.0", "mcp:official:io.github.railwayapp/mcp-server@1.0.0"]
    assert before["railway"][1] == before["railway"][0][:1]


def test_an_old_server_someone_else_made_is_never_shown_as_its_vendors():
    """The MCP project wrote example servers for GitHub, Sentry and others: the directory knows them, and says so."""
    seen = set()
    for app in apps.catalog()[0].values():
        for way in app.ways:
            if way.lifecycle not in apps.ENDED or not way.package:
                continue
            kind, _, name = way.package.partition(":")
            runs = {"transport": "stdio", **({"command": "npx", "args": ["-y", name]} if kind == "npm" else {"command": "uvx", "args": [name]})}
            # The catalog record a connection says it was added from is only its word.
            for source in ({}, {"marketplace": "official", "registry_name": f"io.github.{(app.github_orgs or ('someone',))[0]}/server"}):
                known = facts.identity({**runs, "source": source})
                assert known is None or known["id"] == app.id and known["verified"] is not bool(way.made_by), (app.id, source)
            assert facts.identity(runs), app.id
            if way.made_by:
                assert f"Made by the {way.made_by}" in way.note and "not by" in way.note and way.no_fixes, app.id
                seen.add(app.id)
            assert bool(way.made_by) or not name.startswith("@modelcontextprotocol/"), app.id
    assert seen == {"github", "slack", "gitlab", "google", "brave-search", "redis", "sentry", "aws"}


def test_a_recipe_written_from_a_way_says_what_it_can_do_and_asks_only_for_what_it_needs():
    recipes = {entry.id: entry for entry in marketplace.CURATED_STARTER_CATALOG}
    ways = [(app, way) for app in apps.catalog()[0].values() for way in app.ways]
    ended = {way.recipe for _, way in ways if way.lifecycle in apps.ENDED and way.recipe}
    assert not ended & set(recipes)  # A server its vendor ended is never offered.
    for app, way in ways:
        entry = recipes.get(way.recipe)
        if entry is None or (entry.metadata or {}).get("evidence") != f"Vendor documentation reviewed {way.reviewed}; live account untested.":
            continue
        assert entry.publisher == app.publisher and entry.last_reviewed == way.reviewed and entry.url.startswith("https://")
        assert (entry.action_scope == "read_only") == (way.effect == "reads"), entry.id
        assert (entry.risk_level == "high") == (way.effect == "money"), entry.id
        asked = [item for item in entry.install.get("inputs") or [] if item["secret"] and item["required"]]
        assert bool(asked) == (way.auth == "api_key"), entry.id


def test_elevenlabs_is_known_by_any_of_its_addresses_and_says_what_its_permissions_do():
    app = apps.catalog()[0]["elevenlabs"]
    hosted, local = app.ways
    for region in hosted.regions:
        cfg = {"transport": "streamable_http", "url": region.endpoint + "/"}
        assert apps.match(apps.recipe_refs(cfg)) is app and apps.way_of(cfg) == (app, hosted)
    assert [region.label for region in hosted.regions] == ["US / global", "EU", "India", "Singapore"]
    # The address in ElevenLabs' own Registry record is the same way, and never a fifth region to choose.
    assert apps.way_of({"transport": "streamable_http", "url": "https://api.us.elevenlabs.io/v1/mcp"}) == (app, hosted)
    assert hosted.makes and not any(way.makes for other in apps.catalog()[0].values() for way in other.ways if other is not app)
    assert {scope.name for scope in hosted.scopes if scope.spends} == {
        "text_to_speech", "voice_generation", "image_video_generation", "flows"}
    assert [scope.name for scope in hosted.scopes if scope.changes] == ["flows"]
    assert {scope.name for scope in hosted.scopes if scope.reads} == {
        "convai_read", "speech_history_read", "pronunciation_dictionaries_read", "ads_read", "user_read", "workspace_members_read"}
    # The server ElevenLabs archived is known, leads to the hosted one, and is never the way a card opens.
    assert apps.way_of({"command": "uvx", "args": ["elevenlabs-mcp"]}) == (app, local)
    assert (local.lifecycle, local.lead, local.successor in hosted.refs()) == ("archived", False, True)
    # Another path or another host is not a reviewed way, and a look-alike host is not the app.
    for url in ("https://api.elevenlabs.io/v2/other", "http://api.elevenlabs.io/v1/mcp", "https://api.elevenlabs.io:8443/v1/mcp",
                "https://someone@api.elevenlabs.io/v1/mcp", "https://elsewhere.example.test/v1/mcp"):
        assert apps.way_of({"url": url, "source": {"marketplace": "curated", "id": "elevenlabs-mcp"}}) is None, url
    assert apps.match(apps.recipe_refs({"url": "https://api.elevenlabs.io.example.test/v1/mcp"})) is None
    assert apps.verified(app, apps.registry_refs("io.elevenlabs/mcp"))
    assert not apps.verified(app, apps.registry_refs("com.example/elevenlabs"))


def test_a_host_customers_share_has_a_reviewed_address_of_its_own(tmp_path, monkeypatch):
    """Without one, nothing there would be the vendor's any more, its own recipe included."""
    row = {"id": "example", "name": "Example", "publisher": "Example", "category": "data", "summary": "An example.",
           "refs": ["endpoint:mcp.example.test"], "variants": ["hosted_mcp"]}

    def load(**listed):
        path = tmp_path / "apps.json"
        path.write_text(json.dumps({"schema_version": 2, "apps": [{**row, **listed}]}), encoding="utf-8")
        monkeypatch.setattr(apps, "_PATH", path)
        return apps.catalog.__wrapped__()[0]["example"]
    assert load(shared_hosts=["mcp.example.test"], ways=[HOSTED]).shared_hosts == ("mcp.example.test",)
    for listed in ({"shared_hosts": ["mcp.example.test"]}, {"shared_hosts": ["mcp.example.test"], "ways": [LOCAL]},
                   {"shared_hosts": ["other.example.test"], "ways": [HOSTED]}):
        with pytest.raises((ValueError, TypeError)):
            load(**listed)


HOSTED = {"kind": "hosted", "auth": "oauth", "endpoint": "https://mcp.example.test/mcp", "reviewed": "2026-12-24"}
LOCAL = {"kind": "local", "auth": "api_key", "package": "npm:@example/mcp", "reviewed": "2026-12-24"}


@pytest.mark.parametrize("ways", [
    [{**HOSTED, "lead": True, "lifecycle": "deprecated", "note": "Gone."}],  # A lead way always works.
    [{**HOSTED, "lead": True, "audience": "admin"}],
    [{**HOSTED, "lead": True}, {**LOCAL, "lead": True}],
    [{**LOCAL, "lifecycle": "archived"}],  # An ended way says what to use instead.
    [HOSTED, {**LOCAL, "lifecycle": "archived", "successor": "endpoint:other.example.test"}],
    [{**LOCAL, "lifecycle": "archived", "successor": "npm:@example/mcp"}],  # Never itself.
    [{**LOCAL, "made_by": "Someone"}],  # Only an ended way may be someone else's, and nothing sets it up.
    [{**LOCAL, "lifecycle": "archived", "note": "Gone.", "made_by": "Someone", "recipe": "example-mcp"}],
    [{**HOSTED, "endpoint": "http://mcp.example.test/mcp"}],
    [{**HOSTED, "regions": [{"label": "EU", "endpoint": "https://eu.example.test/mcp"}]}],  # The default comes first.
    [{**HOSTED, "scopes": [{"name": "make", "label": "Make", "reads": True, "spends": True}]}],
    [{**HOSTED, "scopes": [{"name": "make", "label": "Make", "changes": True}]}],
    [{**HOSTED, "scopes": [{"name": "make", "label": ""}]}],
    [{**HOSTED, "read_endpoint": "https://mcp.example.test/mcp?readonly=true"}],  # The full address would pass for it.
    [{**HOSTED, "client": "anyone"}],
    [{**HOSTED, "reviewed": "last week"}],
    [{**HOSTED, "surprise": True}],
])
def test_a_way_that_does_not_hold_together_is_refused(tmp_path, monkeypatch, ways):
    row = {"id": "example", "name": "Example", "publisher": "Example", "category": "data", "summary": "An example.",
           "refs": ["registry:test.example"], "variants": ["hosted_mcp"]}

    def load(listed):
        path = tmp_path / "apps.json"
        path.write_text(json.dumps({"schema_version": 2, "apps": [{**row, "ways": listed}]}), encoding="utf-8")
        monkeypatch.setattr(apps, "_PATH", path)
        return apps.catalog.__wrapped__()
    known, refs = load([{**HOSTED, "lead": True}, {**LOCAL, "lifecycle": "archived", "successor": "endpoint:mcp.example.test"}])
    assert known["example"].ways[0].lead and refs["endpoint:mcp.example.test"] == refs["npm:@example/mcp"] == "example"
    with pytest.raises((ValueError, TypeError)):
        load(ways)


def test_looking_things_up_asks_every_app_for_enough_to_read_and_the_sheet_says_the_same(monkeypatch):
    """Salesforce's only permission marked as reading was staying signed in: looking things up asked for that alone.
    For every app in the directory, what the sheet calls reading and what the sign-in asks for agree."""
    from row_bot.integrations import permissions
    from row_bot.mcp_client.auth import read_scope
    signing_in, unsplit = {"openid", "profile", "email", "offline_access", "refresh_token"}, set()
    for app in apps.catalog()[0].values():
        for way in app.ways:
            if not way.scopes:
                continue
            monkeypatch.setattr(apps, "way_of", lambda cfg, found=(app, way): found)
            kinds = {item["name"]: item["kind"] for item in permissions.offered({})}
            assert not [name for name, kind in kinds.items() if kind == "reads" and name.lower() in signing_in], app.id
            asked = set(read_scope(" ".join(kinds), permissions.reads({})).split()) or set(kinds)  # "" asks for all.
            if "reads" in kinds.values():
                assert {name for name in asked if kinds[name] == "reads"}, app.id
                assert not {name for name in asked if kinds[name] in {"changes", "spends"}}, app.id
            else:
                assert asked == set(kinds), app.id  # Nothing that only reads: asked for whole, never for signing in alone.
                unsplit.add(app.id)
    assert {"salesforce", "gitlab"} <= unsplit and "paypal" not in unsplit


def test_a_thousand_tools_never_search_the_whole_directory_a_thousand_times(monkeypatch):
    """An app's reviewed way is asked about for each of its tools, on the thread every connected app shares."""
    from row_bot.mcp_client import runtime
    app, way = next((app, way) for app in apps.catalog()[0].values() for way in app.ways
                    if way.kind == "hosted" and any(scope.spends for scope in way.scopes) and "{" not in way.endpoint)
    cfg = {"transport": "streamable_http", "url": way.endpoint}
    assert apps.way_of(cfg) == (app, way)
    read, place = [], apps._place
    monkeypatch.setattr(apps, "_place", lambda url: read.append(url) or place(url))
    tools = [{"name": f"create_thing_{n}", "description": "Create a thing", "inputSchema": {}} for n in range(1000)]
    assert len(runtime._normalize_tools(app.name, cfg, tools)) == 1000
    assert len(read) < 100 * len(tools)  # Each lookup reads its own way's addresses, not every app's.


def test_two_threads_that_come_first_together_read_the_directory_once(tmp_path, monkeypatch):
    """Nightly 51697482651: each kept a copy of its own, the names from one and the apps from the other, and no card
    could be offered for a named app until Row-Bot restarted."""
    use_directory(monkeypatch, tmp_path)
    meet, reads, shipped = threading.Barrier(2), [], apps._PATH

    class Slow:
        """The file, with the first reader waiting for the second one, which a single read never lets in."""
        def exists(self):
            return True

        def read_text(self, **options):
            reads.append(threading.get_ident())
            with contextlib.suppress(threading.BrokenBarrierError):
                meet.wait(timeout=0.3)
            return shipped.read_text(**options)

    monkeypatch.setattr(apps, "_PATH", Slow())
    with ThreadPoolExecutor(2) as pool:
        directory, index = pool.submit(apps.catalog), pool.submit(apps._name_index)
        known, by_name = directory.result(timeout=20)[0], index.result(timeout=20)[1]
    assert len(reads) == 1
    assert known["notion"] is by_name["notion"] is apps.catalog()[0]["notion"]
