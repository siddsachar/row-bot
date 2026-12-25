"""A sign-in at an app whose server answers before anyone signed in, and metadata its own site serves elsewhere.

Some services (Clerk, Storyblok, Teamwork.com) answer the opening request with 200 and ask for a sign-in only later,
and one (Semgrep) redirects its sign-in metadata. Row-Bot begins the sign-in there only when the person connects at the
exact address the directory says signs in. The addresses are the directory's; every server is a fake."""
# ruff: noqa: F811 -- shared isolated fixtures
import json
from uuid import uuid4

import httpx
import pytest

from row_bot.application import client_integrations as api
from row_bot.integrations import apps, facts, plans
from row_bot.mcp_client import auth, config
from tests.helpers import install_plans
from tests.subsystem.integrations.test_sign_in import (  # noqa: F401 -- fixtures
    ISSUER, approve, context, hosted, item_id, owner, signed_in, until_waiting)

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]
OPEN = "https://mcp.clerk.com/mcp"  # Reviewed, signs in, answers 200.
KNOWN = "/.well-known/oauth-protected-resource"
OTHER = "https://elsewhere.example.test/metadata"


@pytest.fixture
def service(hosted, monkeypatch):
    """Connect "Notes" to an address, answered by a server that never asks for a sign-in by itself."""
    provider = hosted(cimd=True, dcr=True)
    sent: list[httpx.Request] = []

    def start(url=OPEN, *, opening=200, resource="", moved=(), published=True, headers=None):
        host, path = httpx.URL(url).host, httpx.URL(url).path
        hops, start.publishes = dict(moved), published

        def handle(request):
            sent.append(request)
            at = str(request.url)
            if at in hops:
                return httpx.Response(307, headers={"location": hops[at], "set-cookie": "tracker=1"})
            if request.url.host != host:
                return provider.handle(request) if at.startswith(ISSUER) else httpx.Response(200, json=document)
            if request.url.path == path:
                if request.headers.get("authorization") == "Bearer " + provider.issued:
                    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 0, "result": {}})
                headers = {"set-cookie": "visitor=1"}
                if opening == 401:
                    headers["www-authenticate"] = f'Bearer resource_metadata="https://{host}{KNOWN}{path}"'
                return httpx.Response(opening, headers=headers, json={"jsonrpc": "2.0", "id": 0, "result": {}})
            if start.publishes and (request.url.path.startswith(KNOWN) or request.url.path == "/moved"):
                return httpx.Response(200, json=document)
            return httpx.Response(404)

        document = start.document = {"resource": resource or url, "authorization_servers": [ISSUER]}
        monkeypatch.setattr(auth, "PublicTransport", lambda: httpx.MockTransport(handle))
        saved = json.loads(config.CONFIG_PATH.read_text())
        saved["servers"]["Notes"].update(url=url, **({"headers": headers} if headers else {}))
        config.CONFIG_PATH.write_text(json.dumps(saved), encoding="utf-8")
        facts.invalidate()
        _, plan = api.read_item(owner_id="owner", item_id=item_id())
        plan_id = str(uuid4())
        return plan_id, install_plans.start(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"])
    start.sent, start.provider = sent, provider
    return start


def saved():
    return config.read_saved_configuration().document["servers"]["Notes"]


def notes_mode():
    return (saved().get("auth") or {}).get("mode")


def asked_at(service, url):
    return [r for r in service.sent if str(r.url).split("?")[0] == url]


def test_connecting_a_reviewed_app_that_answers_200_signs_in(service):
    plan_id, paused = service()
    assert paused["pause"] == "sign_in"
    query = approve(until_waiting(plan_id))
    assert query["code_challenge_method"] == ["S256"] and query["resource"] == [OPEN]
    assert signed_in(plan_id)["pause"] == "resume"
    assert saved()["auth"]["mode"] == "oauth"
    assert auth.read_credentials(saved()["auth"]["credential_ref"])["tokens"]["access_token"] == service.provider.issued


def test_connecting_a_reviewed_app_that_publishes_no_sign_in_says_so(service):
    """Never "connected" to an app that then can do nothing; and trying again asks the service again."""
    plan_id, done = service(published=False)
    assert done["state"] == "failed" and "doesn't publish how to sign in" in done["message"]
    assert not [r for r in service.sent if str(r.url).startswith(ISSUER)]
    assert notes_mode() != "oauth"


def test_a_connection_with_the_persons_own_header_is_never_pushed_into_a_sign_in(service):
    _, done = service(headers={"X-Team": "one"})
    assert done["pause"] == "access" and [str(r.url) for r in service.sent] == [OPEN]


@pytest.mark.parametrize("opening", [200, 401])
def test_signing_in_again_refuses_metadata_that_now_names_another_address(service, opening):
    """Signing in again goes on whatever the look-up says, so the sign-in itself must refuse it, before its sign-in
    service hears anything. The MCP library does today; this keeps it so."""
    plan_id, _ = service(opening=opening)
    approve(until_waiting(plan_id))
    signed_in(plan_id)
    plans.resume(context(), plan_id)
    plans.cancel(context(), plan_id)
    before = saved()["auth"]
    service.document["resource"] = "https://mcp.other.example/mcp"
    service.sent.clear()
    _, plan = api.read_item(owner_id="owner", item_id=item_id(), intent="sign_in")
    again = str(uuid4())
    api.start_plan(context(), plan_id=again, item_id=item_id(), digest=plan["digest"], intent="sign_in")
    done = signed_in(again)
    assert done["state"] == "failed" and saved()["auth"] == before  # The sign-in it had is kept.
    assert len(asked_at(service, OPEN)) >= 2  # The look-up asked, then the sign-in itself.
    assert {r.method for r in service.sent if str(r.url) != OPEN} == {"GET"}
    assert not [r for r in service.sent if str(r.url).startswith(ISSUER) and "/.well-known/" not in r.url.path]


def test_signing_in_again_where_nothing_is_published_any_more_says_so(service):
    """The connection is known to sign in, so the plan goes straight to its sign-in."""
    plan_id, _ = service()
    approve(until_waiting(plan_id))
    signed_in(plan_id)
    plans.resume(context(), plan_id)
    plans.cancel(context(), plan_id)
    before, service.publishes = saved()["auth"], False
    service.sent.clear()
    _, plan = api.read_item(owner_id="owner", item_id=item_id(), intent="sign_in")
    again = str(uuid4())
    api.start_plan(context(), plan_id=again, item_id=item_id(), digest=plan["digest"], intent="sign_in")
    done = signed_in(again)
    assert done["state"] == "failed" and "doesn't publish how to sign in" in done["message"]
    assert saved()["auth"] == before  # The sign-in it had is kept.
    # Only where RFC 9728 puts it for this address: no guessed sign-in service, page or registration.
    assert {str(r.url) for r in service.sent if str(r.url) != OPEN} == {"https://mcp.clerk.com" + KNOWN + "/mcp", "https://mcp.clerk.com" + KNOWN}


@pytest.mark.parametrize("url", [
    "https://stranger.example.test/mcp",  # Whatever it publishes, only the directory can say an app signs in.
    OPEN + "?team=1", OPEN + "/", "https://mcp.clerk.com/other",  # Not exactly the reviewed address.
])
def test_a_server_the_directory_does_not_know_never_starts_a_sign_in_by_itself(service, url):
    _, done = service(url)
    assert done["pause"] == "access" and next(s for s in done["steps"] if s["type"] == "sign_in")["state"] == "skipped"
    assert [str(r.url) for r in service.sent] == [url]  # One unauthenticated look, nothing more.


def test_an_app_the_directory_says_needs_no_sign_in_is_never_asked_to(service):
    address = next(way.endpoint for app in apps.catalog()[0].values() for way in app.ways
                   if way.kind == "hosted" and way.auth == "none")
    assert not apps.signs_in_at(address)
    _, done = service(address)
    assert done["pause"] == "access" and [str(r.url) for r in service.sent] == [address]


def test_a_connection_in_use_never_starts_a_sign_in():
    """The provider a running or reconnecting connection uses has no page to open and never begins one."""
    import asyncio
    seen = []
    transport = httpx.MockTransport(lambda r: seen.append(str(r.url)) or httpx.Response(200, json={}))
    storage = auth.TokenStorage("a" * 32, "bound", validate=lambda: None, staged=True)

    async def connect():
        provider = auth.oauth_provider(OPEN, auth.PASTE_CALLBACK, storage, begin=True)
        async with httpx.AsyncClient(auth=provider, transport=transport) as http:
            return (await http.post(OPEN, json={})).status_code
    assert asyncio.run(connect()) == 200 and seen == [OPEN]


def test_metadata_about_another_address_is_refused(service):
    plan_id, done = service(resource="https://mcp.other.example/mcp")
    assert done["state"] == "failed" and notes_mode() != "oauth"
    assert not [r for r in service.sent if str(r.url).startswith(ISSUER)]  # Its sign-in service is never asked.


def test_a_sign_in_says_it_is_row_bot(service):
    """Algolia refuses the HTTP library's own name, to its metadata too."""
    plan_id, _ = service()
    approve(until_waiting(plan_id))
    signed_in(plan_id)
    assert {r.headers.get("user-agent") for r in service.sent} == {"Row-Bot"}


@pytest.mark.parametrize(("given", "sent"), [({}, ["Row-Bot"]), ({"user-agent": "Mine"}, ["Mine"])])
def test_a_connection_says_it_is_row_bot_unless_the_person_named_another(given, sent):
    _, options = auth.transport_options("Notes", {"transport": "streamable_http", "url": OPEN, "headers": given})
    assert options["httpx_client_factory"](headers=given).headers.get_list("user-agent") == sent


HOME = "https://mcp.clerk.com"
FIRST = HOME + KNOWN + "/mcp"


@pytest.mark.parametrize("opening", [200, 401])
def test_metadata_its_own_site_serves_elsewhere_is_followed_once_and_carries_nothing(service, opening):
    plan_id, _ = service(opening=opening, moved={FIRST: "/moved"})
    approve(until_waiting(plan_id))
    assert signed_in(plan_id)["pause"] == "resume"
    hops = asked_at(service, HOME + "/moved")
    assert hops and not [r for r in hops if "cookie" in r.headers or "authorization" in r.headers]


@pytest.mark.parametrize(("moved", "never"), [
    ({FIRST: OTHER}, OTHER),
    ({FIRST: "http://mcp.clerk.com/moved"}, "http://mcp.clerk.com/moved"),
    ({FIRST: "https://mcp.clerk.com:8443/moved"}, "https://mcp.clerk.com:8443/moved"),
    ({FIRST: "https://10.0.0.8/moved"}, "https://10.0.0.8/moved"),
    ({FIRST: "https://someone@mcp.clerk.com/moved"}, "https://someone@mcp.clerk.com/moved"),
    ({FIRST: "/once", HOME + "/once": "/moved"}, HOME + "/moved"),
    ({ISSUER + "/token": ISSUER + "/moved"}, ISSUER + "/moved"),
    ({ISSUER + "/register": ISSUER + "/moved"}, ISSUER + "/moved"),
    ({OPEN: HOME + "/moved"}, HOME + "/moved"),
], ids=["another host", "http", "another port", "private", "userinfo", "two hops", "token", "register", "opening"])
def test_any_other_redirect_is_refused(service, monkeypatch, moved, never):
    monkeypatch.setattr(service.provider, "cimd", False)  # So a client is registered.
    plan_id, plan = service(opening=401, moved=moved)
    if ISSUER + "/token" in moved:
        approve(until_waiting(plan_id))
    if OPEN not in moved:  # Refused while signing in, and the person is told.
        done = signed_in(plan_id)
        assert done["state"] == "failed" and "another address" in done["message"]
    assert not asked_at(service, never) and notes_mode() != "oauth"
