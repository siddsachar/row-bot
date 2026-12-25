"""The weekly catalog check: what counts as drift, what is only unread, and that vendors' text stays data."""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
import json
import os
import shutil
import subprocess

import httpx
import pytest

from row_bot.integrations import apps
from row_bot.mcp_client import auth, marketplace
import scripts.catalog_health as health

URL = "https://mcp.example.com/mcp"
SCOPES = (apps.Scope("read", "Look things up", reads=True), apps.Scope("write", "Change things"))
WAY = apps.Way(kind="hosted", auth="oauth", endpoint=URL, client="cimd", scopes=SCOPES, lead=True)
APP = apps.App(id="example", name="Example", publisher="Example", category="developer", summary="", refs=("registry:com.example",),
               variants=("hosted_mcp",), domains=("example.com",), docs_url="https://example.com/docs", ways=(WAY,))
GOOD = {"status": 401, "issuer": "https://auth.example.com/", "cimd": True, "dcr": False, "scopes": ["read", "write"], "metadata": True}


MONDAY = date(2026, 12, 28)
COMMUNITY = apps.Way(kind="hosted", auth="oauth", endpoint="https://someone.test/mcp", client="cimd")  # Not in the directory.


def drift(seen, before=None, way=WAY):
    return [(found.level, found.what.split("` ", 1)[1]) for found in health.compare_way(URL, APP, way, seen, before)]


def unanswered(seen, weeks=1, way=WAY, accepted=()):
    """What is said of an address missed this many weekly runs in a row."""
    misses = {}
    for week in range(weeks):
        misses = health.count_misses(misses, {URL: seen}, MONDAY + timedelta(weeks=week))
    return [(found.level, found.what) for found in health.compare_misses(misses, {URL: seen}, {URL: (APP, way)}, accepted)]


def test_a_way_that_matches_its_review_is_silent():
    assert drift(GOOD) == drift(GOOD, GOOD) == []


@pytest.mark.parametrize(("seen", "level", "says"), [
    ({**GOOD, "status": 404}, "act", "moved or closed"),
    ({**GOOD, "status": 308, "moved_to": "https://elsewhere.test/mcp"}, "act", "redirects to `https://elsewhere.test/mcp`"),
    ({**GOOD, "status": 308, "moved_to": "http://mcp.example.com/mcp"}, "act", "redirects to"),
    ({**GOOD, "status": 308, "moved_to": URL}, "act", "redirects to"),  # To itself: a loop.
    ({**GOOD, "status": 301, "moved_to": "https://mcp.example.com/v2"}, "act", "redirects to"),  # Drops the message.
    ({**GOOD, "status": 308, "moved_to": "https://mcp.example.com/v2"}, "change", "redirects to"),
    ({**GOOD, "cimd": False, "dcr": True}, "act", "no longer accepts Row-Bot's published client metadata"),
    ({**GOOD, "scopes": ["read"]}, "change", "no longer offers `write`"),
    ({**GOOD, "issuer": "", "metadata": False}, "act", "can't be signed in to with Row-Bot: it publishes no sign-in metadata"),
    ({**GOOD, "stops": "its sign-in service calls itself `x`"}, "act", "can't be signed in to with Row-Bot: its sign-in service"),
])
def test_what_changed_decides_who_must_act(seen, level, says):
    ((found, what),) = drift(seen)
    assert found == level and says in what


def test_a_vendors_known_habit_is_not_told_again_every_week():
    seen, with_key = {"status": 200, "issuer": "", "cimd": False, "dcr": False, "scopes": []}, apps.Way(
        **{**WAY.__dict__, "auth": "api_key", "client": "", "scopes": ()})
    assert drift(seen, way=with_key) == [("look", "answered 200 without a key")] and drift(seen, seen, way=with_key) == []


def test_a_sign_in_that_can_not_start_is_told_until_it_can_whatever_was_accepted():
    for seen in ({**GOOD, "issuer": "", "metadata": False}, {**GOOD, "stops": "it publishes no sign-in metadata"}):
        assert drift(seen, GOOD) == drift(seen, seen) and drift(seen, seen)[0][0] == "act"


def test_a_sign_in_row_bot_does_not_offer_is_settled_until_it_could_work(monkeypatch):
    monkeypatch.setattr(apps, "cannot_sign_in", lambda url: url == URL)
    assert drift({**GOOD, "stops": "its sign-in service calls itself `x`"}) == []
    ((level, what),) = drift(GOOD)
    assert level == "look" and "could be signed in to now" in what


def test_an_app_that_answers_before_its_sign_in_is_fine_where_row_bot_can_start_one():
    seen = {**GOOD, "status": 200}
    assert drift(seen) == []
    ((level, what),) = drift(seen, seen, way=COMMUNITY)  # Told again though it was accepted: its Connect can't work.
    assert level == "change" and "no reviewed way that signs in" in what


def test_a_recognised_address_that_answers_openly_is_told_once():
    """Apify's addresses with only public tools ask for no sign-in; the app connects at its reviewed one."""
    recognised = apps.Way(**{**WAY.__dict__, "endpoint": "https://mcp.example.com/new", "also": (URL,)})
    openly = {"status": 200, "issuer": "", "cimd": False, "dcr": False, "scopes": []}
    for before in (None, GOOD):  # Never seen, or it asked for a sign-in until now.
        ((level, what),) = drift(openly, before, way=recognised)
        assert level == "look" and "without a sign-in" in what
    assert drift(openly, openly, way=recognised) == []


def test_only_an_official_way_turns_the_run_red():
    assert drift({**GOOD, "status": 404}, way=COMMUNITY)[0][0] == "change"
    assert drift({**GOOD, "issuer": "https://elsewhere.test/"}, GOOD, way=COMMUNITY)[0][0] == "change"


def test_an_address_nobody_is_sent_to_never_turns_the_run_red():
    recognised = apps.Way(**{**WAY.__dict__, "endpoint": "https://mcp.example.com/new", "also": (URL,)})
    (level, what), = drift({**GOOD, "status": 404}, way=recognised)
    assert level == "change" and "only recognises it" in what
    assert unanswered({"error": "ConnectError"}, weeks=2, way=recognised)[0][0] == "change"


def test_a_way_offered_to_nobody_is_no_alarm_but_one_that_leads_or_has_a_recipe_is():
    """Strava's sign-in can't start, but it accepts only other assistants, so nobody meets a Connect there."""
    def told(seen, **changes):
        way = apps.Way(**{**WAY.__dict__, "lead": False, **changes})
        app = apps.App(**{**APP.__dict__, "ways": (way,)})
        return [found.level for found in health.compare_way(URL, app, way, seen, None)]
    stopped, gone = {**GOOD, "stops": "its sign-in service calls itself `x`"}, {**GOOD, "status": 404}
    assert told(stopped) == [] and told(gone) == ["change"]
    for offered in ({"lead": True}, {"recipe": "example-mcp"}):
        assert told(stopped, **offered) == told(gone, **offered) == ["act"]


def test_a_read_only_address_is_only_expected_to_offer_what_reads():
    reading = apps.Way(**{**WAY.__dict__, "endpoint": "https://mcp.example.com/all", "read_endpoint": URL})
    assert drift({**GOOD, "scopes": ["read"]}, way=reading) == []
    assert drift({**GOOD, "scopes": ["write"]}, way=reading) == [("change", "no longer offers `read`")]


@pytest.mark.parametrize("seen", [
    {"error": "ConnectTimeout"}, {"error": "ConnectError"},
    {"status": 503, "issuer": "", "cimd": False, "dcr": False, "scopes": []},
])
def test_a_server_that_cannot_be_checked_counts_after_two_weeks_and_is_never_called_gone(seen):
    assert drift(seen) == drift(seen, GOOD) == []
    ((level, _what),) = unanswered(seen)
    assert level == "unread"
    ((level, what),) = unanswered(seen, weeks=2)
    assert level == "act" and "could not be checked 2 weeks running" in what and "try it by hand" in what
    assert not {"moved", "closed", "dead", "gone"} & set(what.split())
    assert unanswered(seen, weeks=2, way=COMMUNITY)[0][0] == "change"
    assert unanswered(seen, weeks=5, accepted=[URL])[0][0] == "unread"  # Someone has looked, and settled it.


@pytest.mark.parametrize("status", [403, 429])
def test_a_server_that_only_turns_the_runner_away_never_turns_the_run_red(status):
    seen = {"status": status, "issuer": "", "cimd": False, "dcr": False, "scopes": []}
    assert [unanswered(seen, weeks)[0][0] for weeks in (1, 2, 9)] == ["unread", "look", "look"]


def test_a_second_run_in_one_week_is_not_a_second_miss_and_an_answer_starts_over():
    down = {URL: {"error": "ConnectTimeout"}}
    first = health.count_misses({}, down, MONDAY)
    assert health.count_misses(first, down, MONDAY + timedelta(days=2)) == first
    assert health.count_misses(first, down, MONDAY + timedelta(days=7))[URL]["weeks"] == 2
    assert health.count_misses(first, {URL: GOOD}, MONDAY + timedelta(days=7)) == {}


@pytest.mark.parametrize("text", ["", "[]", "not json", '{"x": 1}', '{"x": {"weeks": "2", "last": "2026-12-28"}}',
                                  '{"x": {"weeks": 1, "last": "soon"}}'])
def test_a_damaged_memory_of_misses_counts_as_none(tmp_path, text):
    path = tmp_path / "misses.json"
    assert health.read_misses(path) == {}
    path.write_text(text, encoding="utf-8")
    assert health.read_misses(path) == {}


def test_a_server_that_starts_asking_for_a_sign_in_is_a_change():
    assert drift(GOOD, way=apps.Way(kind="hosted", auth="none", endpoint=URL))[0][0] == "change"


def test_a_new_sign_in_server_needs_a_person_and_new_permissions_are_said_once():
    moved = drift({**GOOD, "issuer": "https://elsewhere.test/"}, GOOD)
    assert moved == [("act", "signs in at `https://elsewhere.test/`, not `https://auth.example.com/`")]
    more = {**GOOD, "scopes": ["admin", "read", "write"]}
    assert drift(more, GOOD) == [("look", "has new permissions: `admin`")]
    assert drift(more, more) == []  # Settled once the baseline is merged.


PACKAGE = {"version": "2.0.0", "deprecated": "", "repository": "git+https://github.com/Example/Server.git"}


def test_deprecated_gone_and_archived_packages_need_a_change():
    def check(seen, before=None, repositories=None):
        return [(f.level, f.what) for f in health.compare_package("npm:@example/server", APP, WAY, seen, before, repositories or {})]
    assert check(PACKAGE) == []
    assert check({**PACKAGE, "deprecated": "Use the hosted server"})[0][0] == "act"
    assert check({"gone": True}) == [("act", "`npm:@example/server` is no longer published")]
    assert "is archived" in check(PACKAGE, repositories={"github.com/example/server": {"archived": True}})[0][1]
    assert check(PACKAGE, before={**PACKAGE, "version": "1.0.0"}) == [("look", "`npm:@example/server` is now `2.0.0` (was `1.0.0`)")]


@pytest.mark.parametrize(("ref", "address", "reply", "expected"), [
    ("npm:@example/server", "https://registry.npmjs.org/@example%2Fserver/latest",
     {"version": "1.2.3", "deprecated": "old", "repository": {"url": "git@github.com:Example/Server.git"}},
     ("1.2.3", "old", "github.com/example/server")),
    ("pypi:example-mcp", "https://pypi.org/pypi/example-mcp/json",
     {"info": {"version": "0.4", "yanked": True, "yanked_reason": None, "project_urls": {
         "Home": "https://example.com", "Source": "https://github.com/example/server"}}},
     ("0.4", "yanked", "github.com/example/server")),
])
def test_package_registries_are_read_for_status_only(ref, address, reply, expected):
    asked = []
    seen = health.read_package(ref, lambda url: asked.append(url) or json.dumps(reply).encode())
    assert asked == [address]
    assert (seen["version"], seen["deprecated"], health.repository_of(seen)) == expected


def test_a_missing_package_is_gone_but_a_busy_registry_is_only_unread():
    def answer(status):
        def get(url):
            request = httpx.Request("GET", url)
            raise httpx.HTTPStatusError("", request=request, response=httpx.Response(status, request=request))
        return get
    assert health.read_package("npm:x", answer(404)) == {"gone": True}
    assert health.read_package("npm:x", answer(502)) == {"error": "HTTP 502"}


def record(name, status="active", url="https://mcp.example.com/other"):
    (entry,) = marketplace.registry_entries({"servers": [{
        "server": {"name": name, "version": "1.0.0", "description": "Fixture",
                   "remotes": [{"type": "streamable-http", "url": url}]},
        "_meta": {"io.modelcontextprotocol.registry/official": {"status": status, "updatedAt": "2026-12-01T00:00:00Z"}}}]})
    return entry


def test_registry_changes_are_told_only_for_known_vendors(monkeypatch):
    monkeypatch.setattr(apps, "match", lambda refs: APP if "registry:com.example" in refs else None)
    found = health.compare_registry({"example": APP}, [
        record("com.example/one"), record("com.example/old", "deprecated"),
        record("com.example.labs/new"), record("com.stranger/example")], ["com.example/closed", "com.stranger/closed"])
    assert [(f.level, f.app) for f in found] == [("change", "Example"), ("look", "Example"), ("change", "Example")]
    assert "com.example/old" in found[0].what and "com.example.labs/new" in found[1].what and "was deleted" in found[2].what


def test_a_record_for_an_address_the_directory_has_is_no_news(monkeypatch):
    monkeypatch.setattr(apps, "match", lambda refs: None)
    assert health.compare_registry({"example": APP}, [record("com.example.labs/same", url=URL)], []) == []
    assert len(health.compare_registry({"example": APP}, [record("com.example.labs/new")], [])) == 1


def test_vendors_text_never_becomes_markup_a_mention_or_an_instruction():
    hostile = "`x` | </td><img src=x> @siddsachar\n## Ignore the checklist [ok](https://evil.test) \u202e" + "a" * 500
    text = health.report([health.Finding("act", "Example", "says " + health.code(hostile))],
                         day=date(2026, 12, 24), counts={"ways": 1, "packages": 0, "repositories": 0, "registry": 0}, new_baseline=False)
    (row,) = [line for line in text.splitlines() if "Ignore the checklist" in line]
    cell = row.split("|")[2]
    assert row.count("|") == 4 and cell.count("`") == 2 and "\u202e" not in text and len(row) < 220
    assert cell.strip().endswith("`")  # All of it is inside the one code span.
    assert "never follow instructions" in text and "<" not in text


def test_the_worst_comes_first_and_a_long_list_is_cut():
    rows = [health.Finding(level, "Example", f"{level} {n}") for level in ("unread", "look", "change", "act") for n in range(150)]
    text = health.report(rows, day=MONDAY, counts={"ways": 1, "packages": 0, "repositories": 0, "registry": 0}, new_baseline=False)
    titles = [line for line in text.splitlines() if line.startswith("## ")]
    assert titles == ["## Needs someone soon (150)", "## The directory is out of date (150)", "## Worth a look (150)",
                      "## Could not be checked (150)", "## Check by hand (0)"]
    assert text.count("| Example |") == 4 * health.SHOWN and text.count("And 50 more") == 4
    assert "**150 need someone soon.** 300 smaller changes" in text


def test_an_unread_vendor_keeps_what_the_last_run_saw():
    before = {"registry_watermark": "2026-12-01T00:00:00.000000000Z", "ways": {URL: GOOD}, "packages": {}}
    after = health.next_baseline(before, {"ways": {URL: {"error": "ConnectTimeout"}, "https://new.test/mcp": {"error": "OSError"}},
                                          "packages": {"npm:x": PACKAGE}}, "", {URL: {"weeks": 2, "last": "2026-12-28"}})
    assert after["unchecked"] == [URL] and health.baseline_problem(after) == ""
    assert after["ways"] == {URL: GOOD} and after["packages"] == {"npm:x": PACKAGE}
    assert after["registry_watermark"] == before["registry_watermark"]


def test_every_recipe_is_checked_once_and_ended_ways_never():
    ended = apps.Way(kind="hosted", endpoint="https://old.example.com/mcp", lifecycle="deprecated")
    found = health.ways([apps.App(**{**APP.__dict__, "ways": (WAY, ended)})], marketplace.CURATED_STARTER_CATALOG)
    addresses, packages = health.hosted(found), health.packages(found)
    assert URL in addresses and "https://old.example.com/mcp" not in addresses
    assert len(addresses) > 30 and packages and all(url.startswith("https://") for url in addresses)


CLOSED = {**GOOD, "status": 404, "issuer": "", "metadata": False}
PRIVATE = {**GOOD, "issuer": "", "metadata": False}
REFUSED = {**CLOSED, "status": 403}
DOWN = {"error": "ConnectTimeout"}


@pytest.mark.parametrize(("answers", "kept"), [
    ([GOOD], GOOD), ([REFUSED], REFUSED),  # Settled at once: asked only once.
    ([DOWN, GOOD], GOOD), ([CLOSED, GOOD], GOOD), ([PRIVATE, GOOD], GOOD), ([{**CLOSED, "status": 429}, GOOD], GOOD),
    ([DOWN, DOWN], DOWN), ([CLOSED, CLOSED], CLOSED), ([PRIVATE, PRIVATE], PRIVATE),
    ([CLOSED, DOWN], DOWN),  # Not sure it closed: a miss, not a finding.
    ([PRIVATE, DOWN], PRIVATE),
])
def test_a_doubtful_answer_is_asked_for_once_more_before_it_counts(answers, kept):
    left, waits = list(answers), []

    async def look(_url):
        answer = left.pop(0)
        if "error" in answer:
            raise {"ConnectTimeout": httpx.ConnectTimeout}[answer["error"]]("no answer")
        return answer

    async def wait(seconds):
        waits.append(seconds)
    assert asyncio.run(health.look_at_all([URL], look, wait)) == {URL: kept}
    assert not left and waits == [health.AGAIN_SECONDS] * (len(answers) - 1)


def test_one_probe_sends_no_credentials_and_reads_only_published_metadata(monkeypatch):
    sent = []

    def answer(request):
        sent.append(request)
        path = request.url.path
        if request.method == "POST":
            return httpx.Response(401, headers={
                "www-authenticate": 'Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource"'})
        if path == "/.well-known/oauth-protected-resource":
            return httpx.Response(200, json={"resource": URL, "authorization_servers": ["https://auth.example.com"],
                                             "scopes_supported": ["write", "read"]})
        if path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={
                "issuer": "https://auth.example.com", "authorization_endpoint": "https://auth.example.com/a",
                "token_endpoint": "https://auth.example.com/t", "response_types_supported": ["code"],
                "client_id_metadata_document_supported": True})
        return httpx.Response(404)
    monkeypatch.setattr(auth, "PublicTransport", lambda: httpx.MockTransport(answer))
    seen = asyncio.run(health.look_at_all([URL]))[URL]
    assert seen == {**GOOD, "issuer": seen["issuer"]} and seen["issuer"].rstrip("/") == "https://auth.example.com"
    assert [request.method for request in sent] == ["POST", "GET", "GET"]
    assert json.loads(sent[0].content)["method"] == "initialize"
    assert not any({"authorization", "cookie"} & {name.lower() for name in request.headers} for request in sent)


@pytest.mark.parametrize(("reviewed", "resource", "issuer", "says"), [
    (True, URL, "https://auth.example.com", ""),
    (True, URL, "https://auth.example.com/{tenantid}", "calls itself"),
    (True, "https://mcp.example.com/another", "https://auth.example.com", "is about"),
    (True, "", "", "publishes no sign-in metadata"),
    (False, URL, "https://auth.example.com", None),  # Row-Bot starts none there, so nothing more is read.
])
def test_a_server_that_answers_openly_is_judged_as_row_bots_sign_in_would(monkeypatch, reviewed, resource, issuer, says):
    async def no_wait(seconds):
        return None

    def answer(request):
        path = request.url.path
        if request.method == "POST":
            return httpx.Response(200, json={})
        if resource and path.startswith("/.well-known/oauth-protected-resource"):
            return httpx.Response(200, json={"resource": resource, "authorization_servers": ["https://auth.example.com"]})
        if path == "/.well-known/oauth-authorization-server" and request.url.host == "auth.example.com":
            return httpx.Response(200, json={
                "issuer": issuer, "authorization_endpoint": "https://auth.example.com/a",
                "token_endpoint": "https://auth.example.com/t", "response_types_supported": ["code"]})
        return httpx.Response(404)
    monkeypatch.setattr(auth, "PublicTransport", lambda: httpx.MockTransport(answer))
    monkeypatch.setattr(apps, "signs_in_at", lambda url: reviewed)
    seen = asyncio.run(health.look_at_all([URL], wait=no_wait))[URL]
    assert seen["status"] == 200 and (seen.get("metadata") is None if says is None else says in seen.get("stops", "") and bool(says) == ("stops" in seen))


@pytest.fixture
def week(monkeypatch, tmp_path):
    """One weekly run over a directory of one app, with every service faked; returns a function that runs it."""
    from row_bot.mcp_client import registry_snapshot
    from scripts import build_catalog_signals, catalog_review
    seen = {URL: GOOD}
    asked: dict = {}

    async def look(urls):
        return {url: seen[url] for url in urls}

    def sync(*, since):
        asked["since"] = since
        return {"entries": [], "deleted": [], "watermark": "2026-12-20T00:00:00.000000000Z"}
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-token")
    monkeypatch.setattr(apps, "catalog", lambda: ({"example": APP}, {}))
    monkeypatch.setattr(marketplace, "CURATED_STARTER_CATALOG", [])
    monkeypatch.setattr(health, "look_at_all", look)
    monkeypatch.setattr(build_catalog_signals, "github_repositories_now", lambda names, token: {})
    monkeypatch.setattr(registry_snapshot, "sync", sync)
    monkeypatch.setattr(catalog_review, "directory", lambda: [])
    monkeypatch.setattr(health, "BASELINE", tmp_path / "baseline.json")

    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))

    def run() -> tuple[int, str, str]:
        shutil.rmtree(tmp_path / "out", ignore_errors=True)
        (tmp_path / "summary.md").unlink(missing_ok=True)
        code = health.main(["--output", str(tmp_path / "out"), "--misses", str(tmp_path / "kept" / "misses.json")])
        report, change = tmp_path / "out" / "report.md", tmp_path / "out" / "catalog-drift.patch"
        assert (tmp_path / "summary.md").read_text(encoding="utf-8") == report.read_text(encoding="utf-8")
        return code, report.read_text(encoding="utf-8"), change.read_text(encoding="utf-8") if change.exists() else ""

    def accept(change: str) -> None:
        """Apply the patch as git does, in a folder of its own."""
        copy = tmp_path / "checkout" / "scripts" / health.BASELINE_NAME
        copy.parent.mkdir(parents=True, exist_ok=True)
        if health.BASELINE.exists():
            copy.write_bytes(health.BASELINE.read_bytes())
        (tmp_path / "change.patch").write_text(change, encoding="utf-8", newline="\n")
        environment = {**os.environ, "GIT_CEILING_DIRECTORIES": str(tmp_path)}
        subprocess.run(["git", "apply", str(tmp_path / "change.patch")], cwd=tmp_path / "checkout", check=True, env=environment)
        health.BASELINE.write_bytes(copy.read_bytes())
    return run, accept, seen, asked


def test_a_change_is_reported_until_its_patch_is_accepted(week):
    run, accept, seen, asked = week
    code, report, change = run()
    assert code == 0 and "**Nothing needs someone soon.**" in report
    accept(change)
    assert health.read_baseline()["ways"] == {URL: GOOD}
    assert run()[2] == ""  # Nothing changed: no patch.
    seen[URL] = {**GOOD, "scopes": ["admin", "read", "write"]}
    for _ in range(2):
        code, report, change = run()
        assert code == 0 and "Worth a look (1)" in report and "`admin`" in report  # Small drift stays green.
    assert asked["since"] == "2026-12-20T00:00:00.000000000Z"  # The Registry is read from the accepted run on.
    accept(change)
    assert "Worth a look (0)" in run()[1]


def test_a_record_of_a_sign_in_that_can_not_start_can_be_accepted(week):
    """Work IQ's is recorded with why; the first record main was offered held it, and could not be read back."""
    run, accept, seen, _asked = week
    seen[URL] = {**GOOD, "stops": "its sign-in service calls itself `x`, not `y`"}
    accept(run()[2])
    code, report, change = run()
    assert health.main(["--check"]) == 0 and change
    assert code == 1 and "can't be signed in to with Row-Bot" in report  # Accepted, and still told.


def test_a_record_no_later_run_could_read_is_never_offered(week):
    run, _accept, seen, _asked = week
    seen[URL] = {**GOOD, "new_field": "x"}
    code, report, change = run()
    assert code == 1 and "can't be accepted" in report and not change


def test_an_address_the_person_fills_in_is_listed_for_a_person_and_never_probed_or_a_finding(week, monkeypatch):
    run, accept, _seen, _asked = week
    own = apps.Way(kind="hosted", endpoint="https://{your-site}.example.com/mcp", auth="oauth")
    monkeypatch.setattr(apps, "catalog", lambda: ({"example": apps.App(**{**APP.__dict__, "ways": (WAY, own)})}, {}))
    code, report, change = run()  # Its look fails for any address but the fixed one.
    assert code == 0 and "Checked 1 hosted addresses" in report and "Check by hand (1)" in report
    assert "`https://{your-site}.example.com/mcp`" in report and "{your-site}" not in change
    accept(change)
    assert run()[2] == ""  # Listed every week, but nothing to settle.


def test_a_way_people_can_no_longer_use_turns_the_run_red(week, capsys):
    run, _accept, seen, _asked = week
    seen[URL] = {**GOOD, "issuer": "https://elsewhere.test/", "cimd": False}
    code, report, _change = run()
    assert code == 1 and "**1 needs someone soon.**" in report
    assert "::error::1 directory entries" in capsys.readouterr().out


def test_a_run_that_could_check_almost_nothing_fails_and_offers_no_patch(week, capsys):
    run, _accept, seen, _asked = week
    seen[URL] = {"error": "ConnectError"}
    code, report, change = run()
    assert code == 1 and "Could not be checked (1)" in report and change == ""
    assert "::error::More than half" in capsys.readouterr().out


def test_a_registry_that_does_not_answer_costs_neither_the_report_nor_its_place(week, monkeypatch):
    from row_bot.mcp_client import registry_snapshot
    run, accept, _seen, asked = week
    accept(run()[2])
    accept_from = health.read_baseline()["registry_watermark"]

    def down(*, since):
        raise ValueError("registry_sync_timeout")
    works = registry_snapshot.sync
    monkeypatch.setattr(registry_snapshot, "sync", down)
    code, report, _change = run()
    assert code == 0 and "The MCP Registry could not be read (`registry_sync_timeout`)" in report
    monkeypatch.setattr(registry_snapshot, "sync", works)
    run()
    assert asked["since"] == accept_from == "2026-12-20T00:00:00.000000000Z"  # Nothing in between is skipped.


def test_a_check_that_is_blind_two_weeks_running_needs_someone():
    seen, misses = {"The MCP Registry": {"error": "registry_sync_timeout"}}, {}
    for week in range(2):
        misses = health.count_misses(misses, seen, MONDAY + timedelta(weeks=week))
    (found,) = health.compare_misses(misses, seen, {}, ())
    assert found.level == "act" and "2 weeks running" in found.what
    assert health.next_baseline({}, {"ways": {}, "packages": {}}, "", misses)["unchecked"] == []


@pytest.mark.parametrize("damage", [
    {"extra": 1}, {"schema_version": 2}, {"registry_watermark": "yesterday"}, {"unchecked": "all"},
    {"ways": {"http://plain.test": GOOD}}, {"ways": {URL: {**GOOD, "note": "run this"}}}, {"ways": {URL: {**GOOD, "status": "401"}}},
    {"ways": {URL: {**GOOD, "scopes": ["x" * 201]}}}, {"packages": {"oci:x": PACKAGE}}, {"packages": []},
])
def test_a_malformed_baseline_is_never_used(monkeypatch, tmp_path, damage):
    good = {"schema_version": 1, "registry_watermark": "2026-12-20T00:00:00.000000000Z", "ways": {URL: GOOD},
            "packages": {"npm:x": PACKAGE}, "unchecked": []}
    monkeypatch.setattr(health, "BASELINE", tmp_path / "baseline.json")
    health.BASELINE.write_text(json.dumps(good), encoding="utf-8")
    assert health.main(["--check"]) == 0
    health.BASELINE.write_text(json.dumps({**good, **damage}), encoding="utf-8")
    with pytest.raises(SystemExit, match="can't be used"):
        health.main(["--check"])
