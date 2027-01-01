"""Sign-in for any hosted server, against a fake authorization server: a 401 at test turns sign-in
on, and Row-Bot signs in with its published client metadata (CIMD), a registered client (DCR) or the
person's own OAuth app, whose secret stays in the keychain. Fakes only; nothing leaves this machine."""
# ruff: noqa: F811 -- shared isolated fixtures
import asyncio
import json
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest

from row_bot import secret_store
from row_bot.api.v1 import schemas as dto
from row_bot.application import client_integrations as api
from row_bot.application import client_mcp_auth
from row_bot.integrations import facts, plans
from row_bot.mcp_client import auth, config
from row_bot.mcp_client import runtime as mcp_runtime
from row_bot.runtime import admissions
from tests.helpers import install_plans
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]
MCP = "https://mcp.fake.example/mcp"
ISSUER = "https://auth.fake.example"
CALLBACK = "http://127.0.0.1:8080" + auth.CALLBACK_PATH
SECRET = "synthetic-client-secret-0123"


class FakeAuthorizationServer:
    """The MCP endpoint and its authorization service, behind one fake transport."""

    def __init__(self, *, signs_in=True, cimd=False, dcr=False, scopes=None, grants=None):
        self.signs_in, self.cimd, self.dcr, self.scopes = signs_in, cimd, dcr, scopes
        self.grants = grants  # What it says the person allowed; None says nothing (RFC 6749: as asked).
        self.seen: list[httpx.Request] = []
        self.issued = "synthetic-access-token"

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        url = str(request.url).split("?")[0]
        if url == MCP:
            if not self.signs_in or request.headers.get("authorization") == "Bearer " + self.issued:
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": 0, "result": {}})
            return httpx.Response(401, headers={"www-authenticate":
                'Bearer resource_metadata="https://mcp.fake.example/.well-known/oauth-protected-resource/mcp"'})
        if url == "https://mcp.fake.example/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(200, json={"resource": MCP, "authorization_servers": [ISSUER],
                                             **({"scopes_supported": self.scopes} if self.scopes else {})})
        if url == ISSUER + "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={"issuer": ISSUER, "authorization_endpoint": ISSUER + "/authorize",
                "token_endpoint": ISSUER + "/token", "response_types_supported": ["code"],
                "code_challenge_methods_supported": ["S256"],
                **({"client_id_metadata_document_supported": True} if self.cimd else {}),
                **({"registration_endpoint": ISSUER + "/register"} if self.dcr else {})})
        if url == ISSUER + "/register" and self.dcr:
            body = json.loads(request.content)
            return httpx.Response(201, json={**body, "client_id": "registered-client"})
        if url == ISSUER + "/token":
            return httpx.Response(200, json={"access_token": self.issued, "token_type": "Bearer", "expires_in": 3600,
                                             "refresh_token": "synthetic-refresh",
                                             **({"scope": self.grants} if self.grants is not None else {})})
        return httpx.Response(404)

    def form(self, path: str) -> dict:
        request = next(r for r in self.seen if str(r.url).startswith(ISSUER + path))
        return {key: values[0] for key, values in parse_qs(request.content.decode()).items()}


@pytest.fixture
def hosted(owner, monkeypatch):
    document = {"enabled": False, "servers": {"Notes": {"enabled": False, "transport": "streamable_http", "url": MCP,
                                                       "source": {"marketplace": "custom"}}}}
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    secret_store._set_backend_for_tests(MemoryKeyring())
    facts.invalidate()
    servers = {}

    def install(**fields):
        server = servers["fake"] = FakeAuthorizationServer(**fields)
        monkeypatch.setattr(auth, "PublicTransport", lambda: httpx.MockTransport(server.handle))
        return server
    yield install
    secret_store._set_backend_for_tests(None)


def context(redirect_uri=CALLBACK, owner_id="owner", **fields):
    return plans.Context(owner_id=owner_id, mcp_owner_id="owner", validate=lambda: None,
                         redirect_uri=redirect_uri, **fields)


def item_id(name="Notes"):
    return next(row for row in facts.inventory()[0] if row["name"] == name)["id"]


def asks(plan):
    """What the sign-in page the person is sent to asks for."""
    url = next(s for s in plan["steps"] if s["type"] == "sign_in")["sign_in"]["authorization_url"]
    return parse_qs(urlsplit(url).query)


def approve(plan):
    """The person allows access in their browser: the provider calls Row-Bot back with a code."""
    query = asks(plan)
    client_mcp_auth.accept_callback(state=query["state"][0], code="synthetic-code")
    return query


def signed_in(plan_id):
    for _ in range(200):
        plan = plans.read_plan(context(), plan_id)
        if plan["pause"] == "resume" or plan["state"] == "failed":
            return plan
        time.sleep(0.02)
    raise AssertionError("sign-in did not finish")


def until_access(plan_id):
    """Carry on to the access choice as the page does: a check still running after a few seconds is looked at again
    until it is done, then the plan is continued."""
    plan = plans.resume(context(), plan_id)
    for _ in range(600):
        if plan["pause"] == "access":
            return next(s for s in plan["steps"] if s["type"] == "access")["access"]
        assert plan["state"] == "running" or plan["pause"] == "resume", (
            f"the plan is {plan['state']} ({plan['pause']}: {plan['message']}) at its {plan['current_step']} step")
        if plan["pause"] == "resume":
            plan = plans.resume(context(), plan_id)
        else:
            time.sleep(0.05)
            plan = plans.read_plan(context(), plan_id)
    raise AssertionError(f"no access to choose: the plan is still at its {plan['current_step']} step")


def until_waiting(plan_id, kind="sign_in", ctx=None):
    for _ in range(200):
        plan = plans.read_plan(ctx or context(), plan_id)
        step = next(s for s in plan["steps"] if s["type"] == kind)
        if step["sign_in"]["authorization_url"]:
            return plan
        time.sleep(0.02)
    raise AssertionError(f"no authorization page: the plan is {plan['state']} ({plan['pause']}: {plan['message']}), "
                         f"its {kind} step {step['state']}")


def unfinished():
    """The sign-ins no end was recorded for."""
    return [row for row in admissions.read_unfinished_target_commands("settings:mcp")["items"]
            if row["type"] == "mcp.auth.start"]


def add_server(name, **fields):
    document = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
    document["servers"][name] = {**document["servers"]["Notes"], **fields}
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    facts.invalidate()


def connect(name):
    _, plan = api.read_item(owner_id="owner", item_id=item_id(name))
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(name), digest=plan["digest"])
    return plan_id


def finish(plan_id):
    paused = install_plans.go_on(context(), plan_id)
    assert paused["pause"] == "access", paused
    digest = next(s for s in paused["steps"] if s["type"] == "access")["access"]["tools_digest"]
    return install_plans.go_on(context(tools_digest=digest), plan_id)


def saved(name):
    return config.read_saved_configuration().document["servers"][name]


def test_an_app_can_be_added_while_another_waits_for_its_sign_in(hosted):
    """U46: for the five minutes one app's sign-in page could stay open, no other app could be connected, not even one
    that needs no sign-in."""
    hosted(dcr=True)
    waiting = connect("Notes")
    url = until_waiting(waiting)
    other = "mcp:curated:linear-mcp"
    _, second = api.read_item(owner_id="owner", item_id=other)
    added = str(uuid4())
    try:
        result = api.start_plan(context(), plan_id=added, item_id=other, digest=second["digest"])
        assert result["state"] != "failed" and "blocked_by" not in result, result["message"]
        assert "Linear" in json.dumps(config.read_saved_configuration().document["servers"])
        approve(url)  # The first sign-in still finishes, though the saved apps changed while it waited.
        assert signed_in(waiting)["pause"] == "resume"
        assert saved("Notes")["auth"]["mode"] == "oauth"
        assert "Linear" in json.dumps(config.read_saved_configuration().document["servers"])  # And keeps the other's.
    finally:
        plans.cancel(context(), added)
        plans.cancel(context(), waiting)


@pytest.mark.parametrize("order", [("Notes", "Docs"), ("Docs", "Notes")])
def test_two_apps_sign_in_at_once_and_each_keeps_its_own_account(hosted, order):
    hosted(dcr=True)
    add_server("Docs")
    setups = {name: connect(name) for name in ("Notes", "Docs")}
    try:
        for name in order:
            approve(until_waiting(setups[name]))
            assert signed_in(setups[name])["pause"] == "resume"
            done = finish(setups[name])
            assert done["state"] == "completed", done["message"]
    finally:
        for plan_id in setups.values():
            plans.cancel(context(), plan_id)
    refs = {name: saved(name)["auth"]["credential_ref"] for name in setups}
    assert refs["Notes"] != refs["Docs"]
    for name, ref in refs.items():
        assert auth.read_credentials(ref)["binding"] == auth.binding(name, saved(name))
    assert unfinished() == []


def test_an_app_reviewed_before_another_signed_in_still_connects(hosted):
    """The other app's sign-in finishing between Review and Connect isn't a change to this one."""
    hosted(dcr=True)
    add_server("Docs")
    first = connect("Notes")
    page = until_waiting(first)
    _, reviewed = api.read_item(owner_id="owner", item_id=item_id("Docs"))
    approve(page)
    signed_in(first)
    second = str(uuid4())
    try:
        result = api.start_plan(context(), plan_id=second, item_id=item_id("Docs"), digest=reviewed["digest"])
        assert result["state"] != "failed", result["message"]
        assert until_waiting(second)
    finally:
        plans.cancel(context(), second)
        plans.cancel(context(), first)


def test_a_sign_in_whose_own_app_changed_while_it_waited_saves_nothing(hosted):
    """Another app's change doesn't end a sign-in; one to where this app connects does."""
    server = hosted(dcr=True)
    plan_id = connect("Notes")
    query = asks(until_waiting(plan_id))
    document = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
    document["servers"]["Notes"]["url"] = "https://elsewhere.fake.example/mcp"
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    try:
        with pytest.raises(auth.McpAuthError, match="mcp_auth_configuration_changed"):
            client_mcp_auth.accept_callback(state=query["state"][0], code="synthetic-code")
        assert not saved("Notes").get("auth")
        assert not any(str(r.url).startswith(ISSUER + "/token") for r in server.seen)
    finally:
        plans.cancel(context(), plan_id)


def test_a_finished_sign_in_waits_for_another_apps_save_before_it_writes(hosted):
    """Only the waiting is free: two apps never write the saved settings at once."""
    hosted(dcr=True)
    plan_id = connect("Notes")
    page = until_waiting(plan_id)
    save = str(uuid4())
    admissions.claim_command("owner", save, {"command_id": save, "type": "mcp.configuration.save"}, "settings:mcp",
                             exclusive_target=True)
    try:
        approve(page)
        time.sleep(0.5)
        assert not saved("Notes").get("auth")
        admissions.complete_command("owner", save, {"command_id": save, "status": "completed"})
        assert signed_in(plan_id)["pause"] == "resume"
        assert saved("Notes")["auth"]["mode"] == "oauth"
    finally:
        plans.cancel(context(), plan_id)


def test_a_change_still_being_saved_names_the_app_it_belongs_to(hosted, monkeypatch):
    """Two apps never save at once: the second says which one it waits for, and the way to it."""
    hosted(dcr=True)
    saving, save, write = threading.Event(), threading.Event(), auth.write_credentials

    def held_open(*args, **fields):
        saving.set()
        assert save.wait(30)
        return write(*args, **fields)
    monkeypatch.setattr(auth, "write_credentials", held_open)
    waiting = connect("Notes")
    other = "mcp:curated:linear-mcp"
    try:
        # The sign-in takes the hold itself, on its own thread: taken from here, its record of the page the person
        # goes to, still being saved as that page shows, could undo it.
        approve(until_waiting(waiting))
        assert saving.wait(10)
        _, second = api.read_item(owner_id="owner", item_id=other)
        failed = api.start_plan(context(), plan_id=str(uuid4()), item_id=other, digest=second["digest"])
        assert failed["state"] == "failed"
        assert failed["message"] == "Notes is still being set up or signed in to. Finish or stop that, then try again."
        assert failed["blocked_by"] == {"item_id": item_id(), "name": "Notes"}
        dto.InstallPlan.model_validate_json(json.dumps(failed))
        assert "Linear" not in json.dumps(config.read_saved_configuration().document["servers"])  # Nothing saved.
        save.set()
        assert signed_in(waiting)["pause"] == "resume"  # The first one's own save went through.
    finally:
        save.set()
        plans.cancel(context(), waiting)


def test_an_app_added_from_the_directory_shows_its_waiting_sign_in_again(linear):
    """U46: leaving the sign-in and coming back to the app showed neither its link nor Stop, as the setup belonged to
    the directory's entry and the page to the app it had added."""
    save, _ = linear
    save(MCP)  # Linear isn't added yet.
    item = "mcp:curated:linear-mcp"
    _, plan = api.read_item(owner_id="owner", item_id=item)
    plan_id = str(uuid4())
    started = api.start_plan(context(), plan_id=plan_id, item_id=item, digest=plan["digest"])
    installed = started["installed_id"]
    assert installed and installed != item
    page = asks(until_waiting(plan_id))
    try:
        for shown_as in (installed, item):
            found = api.read_item(owner_id="owner", item_id=shown_as)[0]["plan"]
            assert found["plan_id"] == plan_id and found["pause"] == "sign_in", shown_as
            assert asks(found) == page  # The very sign-in page it waits on.
        theirs = api.read_item(owner_id="someone-else", item_id=installed)[0]["plan"]
        assert not theirs or theirs["plan_id"] is None  # Only whoever started it can carry it on.
    finally:
        plans.cancel(context(), plan_id)
    after = api.read_item(owner_id="owner", item_id=installed)[0]["plan"]
    assert not after or after["plan_id"] is None  # Stopped: nothing left to come back to.


def test_a_check_that_times_out_says_so(hosted, monkeypatch):
    """Live: the MCP Registry didn't answer while Atlassian's entry was checked before saving (it fails
    closed), and the setup said only "This step could not finish"."""
    hosted(dcr=True)
    from row_bot.application import capability_configuration_controls as configuration

    def unanswered(**_):
        raise httpx.ReadTimeout("The read operation timed out")
    monkeypatch.setattr(configuration, "execute_mcp_configuration_command", unanswered)
    other = "mcp:curated:linear-mcp"
    _, plan = api.read_item(owner_id="owner", item_id=other)
    failed = api.start_plan(context(), plan_id=str(uuid4()), item_id=other, digest=plan["digest"])
    assert failed["state"] == "failed" and "didn't answer in time" in failed["message"]


@pytest.mark.parametrize("started_by", ["owner", "owner:device:phone"])
def test_retry_ends_a_sign_in_a_restart_interrupted_so_other_apps_can_be_added(hosted, started_by):
    """Live: Row-Bot restarted while Stripe waited for its browser sign-in. The sign-in could never finish,
    Retry left it unfinished, and every other app's setup was refused until it was cancelled. B338: one a
    signed-in device started in 5.1, when each device's changes had their own owner, is the owner's too."""
    hosted(dcr=True)
    starter = context(owner_id=started_by)
    _, plan = api.read_item(owner_id=started_by, item_id=item_id())
    waiting = str(uuid4())
    api.start_plan(starter, plan_id=waiting, item_id=item_id(), digest=plan["digest"])
    until_waiting(waiting, ctx=starter)
    with client_mcp_auth._LOCK:
        flows = dict(client_mcp_auth._FLOWS)
        client_mcp_auth._FLOWS.clear()  # A restart: the browser step's flow is gone with the old process.
    try:
        assert unfinished()  # Its end was never recorded.
        api.settle_item(context(), item_id=item_id())  # The person presses Retry.
        assert not unfinished() and not config.configuration_recovery_required()
        assert not config.read_saved_configuration().document["servers"]["Notes"].get("auth")  # Nothing saved.
    finally:
        for flow in flows.values():  # The old process's browser wait ends with it.
            flow.state = "cancelled"
            flow.event.set()


RECOVERING = {"configuration_recovery", "change_unconfirmed", "change_in_progress"}


def waiting_flow(owner_id="owner"):
    """The sign-in this test waits on (earlier tests' finished ones stay listed until a new sign-in prunes them)."""
    with client_mcp_auth._LOCK:
        return next(f for f in client_mcp_auth._FLOWS.values() if f.owner_id == owner_id and f.state == "waiting")


def test_a_sign_in_left_past_its_time_stops_the_setup_and_connecting_again_signs_in_afresh(hosted):
    """B338: Sentry's sign-in was left unfinished (its window is 5 minutes). The app then stayed on "Finishing your
    last change…", and a fresh connect was refused as if another app were being signed in to."""
    hosted(dcr=True)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    first = str(uuid4())
    api.start_plan(context(), plan_id=first, item_id=item_id(), digest=plan["digest"])
    until_waiting(first)
    waiting_flow().created -= client_mcp_auth._TTL + 1  # Five minutes pass without the person finishing.
    found, fresh = api.read_item(owner_id="owner", item_id=item_id())  # They come back to the app's page.
    stopped = plans.read_plan(context(), first)
    assert stopped["state"] == "expired" and "wasn't finished in time" in stopped["message"]
    assert not {b["code"] for b in found["entry"]["blockers"]} & RECOVERING  # No stuck banner.
    assert found["entry"]["next_action"]["kind"] == "continue_setup" and fresh is not None  # Its setup is offered.
    assert not config.configuration_recovery_required()
    again = str(uuid4())
    api.start_plan(context(), plan_id=again, item_id=item_id(), digest=fresh["digest"])
    try:
        until_waiting(again)  # A new sign-in page opens.
    finally:
        plans.cancel(context(), again)


def test_a_sign_in_whose_wait_ran_out_reads_as_ended_while_its_end_is_still_being_recorded(hosted, monkeypatch):
    """B408 (macOS CI, the test above): the sign-in's own wait ran out just as the person came back. Its
    thread had marked it expired but not yet recorded that, and the app's page said "Finishing your last
    change"."""
    hosted(dcr=True)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    first = str(uuid4())
    api.start_plan(context(), plan_id=first, item_id=item_id(), digest=plan["digest"])
    until_waiting(first)
    flow = waiting_flow()
    recording, release = threading.Event(), threading.Event()
    complete = admissions.complete_command

    def slow(owner_id, key, result):
        if key == flow.command_id and threading.current_thread().name == "mcp-sign-in":
            recording.set()  # The sign-in's thread is about to record its end...
            release.wait(5)  # ...and is held there while the person reads the page.
        return complete(owner_id, key, result)
    monkeypatch.setattr(admissions, "complete_command", slow)
    flow.created -= client_mcp_auth._TTL + 1  # Five minutes pass without the person finishing...
    flow.event.set()  # ...and the sign-in's own wait ends then, with no answer from the browser.
    try:
        assert recording.wait(5) and flow.state == "expired"
        found, fresh = api.read_item(owner_id="owner", item_id=item_id())  # They come back to the app's page.
        assert not {b["code"] for b in found["entry"]["blockers"]} & RECOVERING
        assert found["entry"]["next_action"]["kind"] == "continue_setup" and fresh is not None
        assert not config.configuration_recovery_required()
    finally:
        release.set()
    for _ in range(200):
        if flow.finished:
            break
        time.sleep(0.02)
    assert flow.finished and flow.state == "expired"
    assert plans.read_plan(context(), first)["state"] == "expired"


def test_a_sign_in_whose_own_wait_runs_out_ends_as_expired_not_failed(hosted):
    """B338, the usual timing: nobody looks before the 5 minutes are up, so the sign-in's own wait runs out
    first. It ended as "failed" ("Sign-in failed"), not "wasn't finished in time". The same race made the
    test above fail on a slow runner when its clock moved before the wait began (macOS CI, 15 Oct)."""
    hosted(dcr=True)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    first = str(uuid4())
    api.start_plan(context(), plan_id=first, item_id=item_id(), digest=plan["digest"])
    until_waiting(first)
    flow = waiting_flow()
    flow.created -= client_mcp_auth._TTL + 1  # Five minutes pass without the person finishing...
    flow.event.set()  # ...and the sign-in's own wait ends then, with no answer from the browser.
    for _ in range(200):
        if flow.finished:
            break
        time.sleep(0.02)
    assert flow.finished and flow.state == "expired"
    stopped = plans.read_plan(context(), first)
    assert stopped["state"] == "expired" and "wasn't finished in time" in stopped["message"]
    found, fresh = api.read_item(owner_id="owner", item_id=item_id())
    assert not {b["code"] for b in found["entry"]["blockers"]} & RECOVERING
    assert found["entry"]["next_action"]["kind"] == "continue_setup" and fresh is not None
    assert not config.configuration_recovery_required()


@pytest.fixture
def closing(hosted, monkeypatch):
    """A sign-in that worked, held at the moment before its record closes: ``(plan_id, flow, release)``."""
    hosted(dcr=True)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"])
    waiting = until_waiting(plan_id)
    flow = waiting_flow()
    recording, release = threading.Event(), threading.Event()
    complete = admissions.complete_command

    def slow(owner_id, key, result):
        if key == flow.command_id and threading.current_thread().name == "mcp-sign-in":
            recording.set()
            release.wait(20)
        return complete(owner_id, key, result)
    monkeypatch.setattr(admissions, "complete_command", slow)
    approve(waiting)
    try:
        assert recording.wait(5) and flow.state == "signed_in"
        yield plan_id, flow, release
    finally:
        release.set()
        for _ in range(200):
            if flow.finished:
                break
            time.sleep(0.02)


def test_setup_goes_on_only_once_the_sign_ins_record_is_closed(closing):
    """macOS CI: the page saw "signed in" a moment before the sign-in's record closed and carried on. The connection
    test was refused as if another app were being signed in to, right after a good sign-in."""
    plan_id, _, release = closing
    for plan in (plans.read_plan(context(), plan_id), plans.resume(context(), plan_id)):  # Looking, or pressing on.
        step = next(s for s in plan["steps"] if s["type"] == "sign_in")
        assert (plan["state"], plan["pause"]) == ("paused", "sign_in") and step["sign_in"]["received"]
    release.set()
    assert signed_in(plan_id)["pause"] == "resume"
    assert until_access(plan_id)["tools_digest"]


def test_a_sign_ins_record_that_never_closes_ends_the_setup_and_trying_again_works(closing):
    plan_id, flow, _ = closing
    flow.signed_in_at -= client_mcp_auth._CLOSING + 1
    stopped = plans.read_plan(context(), plan_id)
    assert stopped["state"] == "expired" and "wasn't finished in time" in stopped["message"]
    assert not config.configuration_recovery_required()  # Nothing holds up the next try.
    _, fresh = api.read_item(owner_id="owner", item_id=item_id())
    again = str(uuid4())
    started = api.start_plan(context(), plan_id=again, item_id=item_id(), digest=fresh["digest"])
    assert started["state"] in {"running", "paused"}, started["message"]
    plans.cancel(context(), again)


def test_stop_works_while_a_sign_ins_record_is_closing(closing):
    plan_id, flow, release = closing
    assert plans.cancel(context(), plan_id)["state"] == "cancelled"
    release.set()
    for _ in range(200):
        if flow.finished:
            break
        time.sleep(0.02)
    assert not config.configuration_recovery_required()
    assert plans.read_plan(context(), plan_id)["state"] == "cancelled"


def test_a_sign_in_that_worked_but_could_not_record_it_still_lets_the_setup_go_on(hosted, monkeypatch):
    hosted(dcr=True)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"])
    waiting = until_waiting(plan_id)
    flow = waiting_flow()
    complete = admissions.complete_command

    def lost(owner_id, key, result):
        if key == flow.command_id:
            raise OSError("lost completion")
        return complete(owner_id, key, result)
    with monkeypatch.context() as fault:
        fault.setattr(admissions, "complete_command", lost)
        approve(waiting)
        for _ in range(200):
            if flow.finished:
                break
            time.sleep(0.02)
    assert flow.finished and config.configuration_recovery_required()
    assert signed_in(plan_id)["pause"] == "resume"
    assert until_access(plan_id)["tools_digest"]


def test_an_old_sign_in_that_stayed_behind_when_signing_in_again_is_gone_after_the_next_start(hosted, monkeypatch):
    """Row-Bot stopped, or the keychain refused, right after the new sign-in was saved and before the old one was deleted."""
    from row_bot.application import left_sign_ins
    from row_bot.mcp_client import secret_migration
    from row_bot.plugins import state
    monkeypatch.setattr(state, "_environment_state_document", lambda: {})
    hosted(dcr=True)

    def sign_in(intent=""):
        _, plan = api.read_item(owner_id="owner", item_id=item_id(), intent=intent)
        plan_id = str(uuid4())
        api.start_plan(context(), plan_id=plan_id, item_id=item_id(), intent=intent, digest=plan["digest"])
        approve(until_waiting(plan_id))
        signed_in(plan_id)
        plans.cancel(context(), plan_id)
        return config.read_saved_configuration().document["servers"]["Notes"]["auth"]["credential_ref"]

    def refused(*_args):
        raise secret_store.SecretStoreError("secure_storage_delete_failed")
    old = sign_in()
    with monkeypatch.context() as fault:
        fault.setattr(auth, "delete_bound_credentials", refused)
        new = sign_in("sign_in")
    assert old != new and auth.read_credentials(old)["tokens"]
    secret_migration.migrate()  # The next start: it first lets go of the settings each save replaced.
    assert left_sign_ins.clear_replaced() == 1
    with pytest.raises(auth.McpAuthError, match="mcp_sign_in_required"):
        auth.read_credentials(old)
    assert auth.read_credentials(new)["tokens"]


def test_retry_ends_a_sign_in_whose_end_could_not_be_saved(hosted, monkeypatch):
    """B338: a sign-in that ended while its end couldn't be recorded stayed unfinished, and Retry never ended it
    while Row-Bot kept running."""
    hosted(dcr=True)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    waiting = str(uuid4())
    api.start_plan(context(), plan_id=waiting, item_id=item_id(), digest=plan["digest"])
    until_waiting(waiting)
    flow = waiting_flow()
    complete = admissions.complete_command

    def lost(owner_id, key, result):
        if key == flow.command_id:
            raise OSError("lost completion")
        return complete(owner_id, key, result)
    with monkeypatch.context() as fault:
        fault.setattr(admissions, "complete_command", lost)
        client_mcp_auth.accept_callback(state=flow.oauth_state, error="access_denied")  # Declined in the browser.
        for _ in range(200):
            if flow.finished:
                break
            time.sleep(0.02)
    assert flow.finished and unfinished()
    found = api.settle_item(context(), item_id=item_id())  # The person presses Retry.
    assert not unfinished() and not config.configuration_recovery_required()
    assert not {b["code"] for b in found["entry"]["blockers"]} & RECOVERING
    assert not config.read_saved_configuration().document["servers"]["Notes"].get("auth")  # Nothing saved.


@pytest.mark.parametrize("whose", ["its own", "another app's"])
def test_removing_an_app_ends_its_own_unfinished_sign_in_but_not_another_apps(hosted, whose):
    """B338: Remove was refused with "Another app is still being set up or signed in to" while the only sign-in
    left unfinished was the app's own (one a 5.1 device started, its setup out of this device's sight)."""
    server = hosted(dcr=True)
    document = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
    document["servers"]["Docs"] = dict(document["servers"]["Notes"])
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    facts.invalidate()
    phone = context(owner_id="owner:device:phone")
    signing = item_id("Notes" if whose == "its own" else "Docs")
    _, plan = api.read_item(owner_id=phone.owner_id, item_id=signing)
    waiting = str(uuid4())
    api.start_plan(phone, plan_id=waiting, item_id=signing, digest=plan["digest"])
    until_waiting(waiting, ctx=phone)
    flow = waiting_flow(phone.owner_id)
    _, remove = api.read_item(owner_id="owner", item_id=item_id(), intent="remove")
    try:
        result = api.start_plan(context(), plan_id=str(uuid4()), item_id=item_id(), intent="remove",
                                digest=remove["digest"])
        servers = config.read_saved_configuration().document["servers"]
        if whose == "its own":
            assert result["state"] == "completed" and "Notes" not in servers
            assert admissions.read_command_receipt(flow.owner_id, flow.command_id)["state"] == "cancelled"
            assert not config.configuration_recovery_required()
            assert not any(str(r.url).startswith(ISSUER + "/token") for r in server.seen)  # Nothing was signed in.
        else:  # Another app's sign-in goes on waiting, and no longer holds this one up (U46).
            assert result["state"] == "completed" and "Notes" not in servers
            assert "Docs" in servers and flow.state == "waiting"
    finally:
        plans.cancel(phone, waiting)


@pytest.mark.parametrize(("mode", "client"), [("cimd", auth.CLIENT_METADATA_URL), ("dcr", "registered-client")])
def test_a_401_at_test_turns_sign_in_on_and_cimd_is_preferred_over_registration(hosted, mode, client):
    server = hosted(cimd=mode == "cimd", dcr=True)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in = next(s for s in plan["steps"] if s["type"] == "sign_in")
    assert sign_in["state"] == "skipped" and "Only if" in sign_in["message"]
    plan_id = str(uuid4())
    paused = api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"])
    assert paused["pause"] == "sign_in"
    step = next(s for s in until_waiting(plan_id)["steps"] if s["type"] == "sign_in")
    assert step["state"] == "waiting" and step["sign_in"]["method"] == "oauth_" + mode
    query = approve(until_waiting(plan_id))
    assert query["client_id"] == [client] and query["code_challenge_method"] == ["S256"]
    assert signed_in(plan_id)["pause"] == "resume"
    assert any(str(r.url).startswith(ISSUER + "/register") for r in server.seen) == (mode == "dcr")
    done = install_plans.go_on(context(), plan_id)
    assert done["pause"] == "access", done
    saved = config.read_saved_configuration().document["servers"]["Notes"]
    assert saved["auth"]["mode"] == "oauth" and "synthetic-access-token" not in config.CONFIG_PATH.read_text()
    assert auth.read_credentials(saved["auth"]["credential_ref"])["tokens"]["access_token"] == "synthetic-access-token"


@pytest.mark.parametrize(("dcr", "client"), [(True, "registered-client"), (False, auth.CLIENT_METADATA_URL)])
def test_on_another_port_a_server_registers_row_bot_or_takes_the_documents_loopback_entry(hosted, dcr, client):
    """8080 was taken: the published document lists only Row-Bot's own port exactly, so a server that registers
    clients records Row-Bot's exact address; one that only takes the document gets its portless loopback entry
    (RFC 8252), never a request for the person's own OAuth app."""
    server = hosted(cimd=True, dcr=dcr)
    elsewhere = "http://127.0.0.1:8766" + auth.CALLBACK_PATH
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    assert api.start_plan(context(elsewhere), plan_id=plan_id, item_id=item_id(), digest=plan["digest"])["pause"] == "sign_in"
    step = next(s for s in until_waiting(plan_id)["steps"] if s["type"] == "sign_in")
    assert step["sign_in"]["method"] == ("oauth_dcr" if dcr else "oauth_cimd")
    query = approve(until_waiting(plan_id))
    assert query["client_id"] == [client] and query["redirect_uri"] == [elsewhere]
    assert any(str(r.url).startswith(ISSUER + "/register") for r in server.seen) == dcr


def test_a_server_that_never_asks_keeps_sign_in_skipped(hosted):
    server = hosted(signs_in=False)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    done = install_plans.start(context(), plan_id=str(uuid4()), item_id=item_id(), digest=plan["digest"])
    assert done["pause"] == "access" and next(s for s in done["steps"] if s["type"] == "sign_in")["state"] == "skipped"
    assert [str(r.url) for r in server.seen] == [MCP]  # One unauthenticated look, nothing more.


def test_your_own_oauth_app_is_asked_for_when_nothing_else_works_and_its_secret_stays_in_the_keychain(hosted):
    server = hosted()  # Neither CIMD nor registration: like GitHub.
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    paused = api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"])
    step = next(s for s in paused["steps"] if s["type"] == "sign_in")
    assert paused["pause"] == "inputs" and step["sign_in"]["method"] == "oauth_client"
    assert paused["next_action"]["label"] == "Add your OAuth app"  # Not "Add key": it asks for an app, not a key.
    assert [(i["key"], i["secret"]) for i in step["inputs"]] == [("client_id", False), ("client_secret", True)]
    assert "http://127.0.0.1" + auth.CALLBACK_PATH in step["inputs"][0]["description"]
    waiting = plans.resume(context(inputs={"client_id": "my-own-app", "client_secret": SECRET}), plan_id)
    assert waiting["pause"] == "sign_in"
    assert approve(until_waiting(plan_id))["client_id"] == ["my-own-app"]
    signed_in(plan_id)
    assert server.form("/token")["client_secret"] == SECRET  # Sent only to the token endpoint.
    saved = config.read_saved_configuration().document["servers"]["Notes"]
    stored = auth.read_credentials(saved["auth"]["credential_ref"])
    assert stored["client"]["client_id"] == "my-own-app" and stored["client"]["client_secret"] == SECRET
    assert SECRET not in config.CONFIG_PATH.read_text()
    assert SECRET not in json.dumps([admissions.receipt("owner", plan_id), plans.read_plan(context(), plan_id)])


def test_a_sign_in_that_was_refused_says_who_refused_it_and_what_to_do(hosted, monkeypatch):
    """Found in the acceptance pass: "Sign-in failed; existing credentials were kept." said neither, whether the person
    had said no or had pasted the wrong client secret."""
    server = hosted()  # It needs the person's own OAuth app.

    def refuses(request):
        if str(request.url).startswith(ISSUER + "/token"):
            return httpx.Response(401, json={"error": "invalid_client", "error_description": "No client " + SECRET})
        return server.handle(request)

    def ended(**answer):
        _, plan = api.read_item(owner_id="owner", item_id=item_id())
        plan_id = str(uuid4())
        api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"])
        plans.resume(context(inputs={"client_id": "my-own-app", "client_secret": SECRET}), plan_id)
        client_mcp_auth.accept_callback(state=asks(until_waiting(plan_id))["state"][0], **answer)
        stopped = signed_in(plan_id)
        assert stopped["state"] == "failed" and SECRET not in json.dumps(stopped)
        return next(s for s in stopped["steps"] if s["type"] == "sign_in")["message"]
    assert "wasn't allowed" in ended(error="access_denied")
    monkeypatch.setattr(auth, "PublicTransport", lambda: httpx.MockTransport(refuses))
    assert "didn't accept that client ID and secret" in ended(code="synthetic-code")


def test_a_reviewed_recipe_asks_only_for_its_own_scopes(hosted):
    hosted(cimd=True, scopes=["repo", "read:user", "delete_repo", "admin:org"])  # Everything GitHub-like servers list.
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Notes"]["source"]["oauth_scope"] = "repo read:user"
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    facts.invalidate()
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"])
    assert approve(until_waiting(plan_id))["scope"] == ["repo read:user"]
    assert signed_in(plan_id)["pause"] == "resume"


def test_looking_things_up_asks_only_for_reads_and_allowing_changes_signs_in_once_more(hosted):
    """Live: Atlassian listed some 40 scopes and Row-Bot asked for every one, writes and deletes too, though
    the person only wanted to look things up. Now that choice, made before signing in, asks for the reads;
    changes stay off until they're allowed from its Access, which asks the service once more."""
    hosted(dcr=True, scopes=["read:jira", "write:jira", "search:jira", "delete:jira", "offline_access"])
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"], preset="read_only")
    assert approve(until_waiting(plan_id))["scope"] == ["read:jira search:jira offline_access"]
    assert signed_in(plan_id)["pause"] == "resume"
    paused = install_plans.go_on(context(), plan_id)
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    assert paused["pause"] == "access" and access["limited"] and "asked for read access only" in access["note"]
    refused = plans.resume(context(tools_digest=access["tools_digest"]), plan_id, preset="ask")
    assert refused["pause"] == "access"  # Its sign-in can't make changes: it waits for Read only.
    done = install_plans.go_on(context(tools_digest=access["tools_digest"]), plan_id, preset="read_only")
    assert done["state"] == "completed", done
    assert config.read_saved_configuration().document["servers"]["Notes"]["auth"]["read_only"] is True

    detail, change = api.read_item(owner_id="owner", item_id=item_id(), intent="access")
    assert detail["about"]["access"]["limited"]
    changing = str(uuid4())
    started = api.start_plan(context(tools_digest=detail["about"]["access"]["tools_digest"]), plan_id=changing,
                             item_id=item_id(), intent="access", digest=change["digest"], preset="ask")
    try:
        assert started["pause"] == "sign_in" and started["current_step"] == "allow_changes"
        step = next(s for s in until_waiting(changing, "allow_changes")["steps"] if s["type"] == "allow_changes")
        query = parse_qs(urlsplit(step["sign_in"]["authorization_url"]).query)
        assert query["scope"] == ["read:jira write:jira search:jira delete:jira offline_access"]  # Everything it lists.
        client_mcp_auth.accept_callback(state=query["state"][0], code="synthetic-code")
        assert signed_in(changing)["pause"] == "resume"
        allowed = install_plans.go_on(context(), changing)  # Checked again with the new sign-in, then reconnected.
        assert allowed["state"] == "completed", (allowed["pause"], allowed["message"], [(s["id"], s["state"], s["message"]) for s in allowed["steps"]])
    finally:
        plans.cancel(context(), changing)  # A sign-in left waiting would hold the test process for its 5 minutes.
    saved = config.read_saved_configuration().document["servers"]["Notes"]
    assert "read_only" not in saved["auth"] and api.read_item(owner_id="owner", item_id=item_id())[0]["about"]["access"]["preset"] == "ask"


@pytest.fixture
def linear(hosted, monkeypatch):
    """Linear's two real addresses, answered by the fake service: everything, and looking things up only."""
    server = hosted(dcr=True)
    used = []  # Where the signed-in account was used.

    def handle(request):
        if request.url.host != "mcp.linear.app":
            return server.handle(request)
        if "oauth-protected-resource" in request.url.path:
            return httpx.Response(200, json={"resource": "https://mcp.linear.app", "authorization_servers": [ISSUER],
                                             "scopes_supported": ["read"]})
        if request.url.path in ("/mcp", "/mcp/readonly"):
            if request.headers.get("authorization") == "Bearer " + server.issued:
                used.append(str(request.url))
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": 0, "result": {}})
            return httpx.Response(401, headers={"www-authenticate":
                'Bearer resource_metadata="https://mcp.linear.app/.well-known/oauth-protected-resource"'})
        return httpx.Response(404)
    monkeypatch.setattr(auth, "PublicTransport", lambda: httpx.MockTransport(handle))

    def save(url="https://mcp.linear.app/mcp"):
        document = json.loads(config.CONFIG_PATH.read_text())
        document["servers"]["Notes"]["url"] = url
        config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
        facts.invalidate()
    save()
    return save, used


def notes():
    return config.read_saved_configuration().document["servers"]["Notes"]


def test_looking_things_up_uses_the_apps_read_only_address_until_changes_are_allowed(linear):
    _, used = linear
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    first = str(uuid4())
    api.start_plan(context(), plan_id=first, item_id=item_id(), digest=plan["digest"], preset="read_only")
    approve(until_waiting(first))
    assert notes()["url"] == "https://mcp.linear.app/mcp"  # Moves only with a finished sign-in.
    assert signed_in(first)["pause"] == "resume"
    saved = notes()
    assert set(used) == {"https://mcp.linear.app/mcp/readonly"}
    assert saved["url"] == "https://mcp.linear.app/mcp/readonly" and saved["auth"]["read_only"] is True
    paused = install_plans.go_on(context(), first)
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    assert access["limited"]
    done = install_plans.go_on(context(tools_digest=access["tools_digest"]), first, preset="read_only")
    assert done["state"] == "completed", done

    def allow():
        detail, change = api.read_item(owner_id="owner", item_id=item_id(), intent="access")
        changing = str(uuid4())
        api.start_plan(context(tools_digest=detail["about"]["access"]["tools_digest"]), plan_id=changing, item_id=item_id(),
                       intent="access", digest=change["digest"], preset="ask")
        return changing, next(s for s in until_waiting(changing, "allow_changes")["steps"] if s["type"] == "allow_changes")
    stopped, _ = allow()
    plans.cancel(context(), stopped)  # Changing one's mind keeps the read-only sign-in as it was.
    assert (notes()["url"], notes()["auth"]) == (saved["url"], saved["auth"])

    changing, step = allow()
    try:
        state = parse_qs(urlsplit(step["sign_in"]["authorization_url"]).query)["state"][0]
        client_mcp_auth.accept_callback(state=state, code="synthetic-code")
        assert signed_in(changing)["pause"] == "resume"
        allowed = install_plans.go_on(context(), changing)
        assert allowed["state"] == "completed", (allowed["pause"], allowed["message"])
    finally:
        plans.cancel(context(), changing)
    assert notes()["url"] == "https://mcp.linear.app/mcp" and "read_only" not in notes()["auth"]


def test_a_ticked_use_of_credits_signs_in_at_the_full_address(linear, monkeypatch):
    """An app's read-only address can't use credits: what the person ticked would never work there."""
    from types import SimpleNamespace

    from row_bot.integrations import apps
    _, used = linear
    way = apps.Way(kind="hosted", endpoint="https://mcp.linear.app/mcp", read_endpoint="https://mcp.linear.app/mcp/readonly",
                   scopes=(apps.Scope("read", "See your work", reads=True), apps.Scope("make_video", "Make videos", spends=True)))
    monkeypatch.setattr(apps, "way_of", lambda cfg: (SimpleNamespace(name="Linear"), way))
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="read_only", spends=["make_video"])
    assert set(used) == {"https://mcp.linear.app/mcp"} == {notes()["url"]}


def test_a_read_only_address_the_person_typed_is_never_widened(linear):
    save, used = linear
    save("https://mcp.linear.app/mcp/readonly")
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"], preset="ask")
    approve(until_waiting(plan_id))
    assert signed_in(plan_id)["pause"] == "resume"
    assert set(used) == {"https://mcp.linear.app/mcp/readonly"} == {notes()["url"]}


def sign_in_and_allow(plan_id, **start):
    """Run a plan through its browser sign-in and the choice of access, to its end."""
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), **start)
    query = approve(until_waiting(plan_id))
    signed_in(plan_id)
    done = install_plans.go_on(context(), plan_id)
    if done["pause"] == "access":
        access = next(s for s in done["steps"] if s["type"] == "access")["access"]
        done = install_plans.go_on(context(tools_digest=access["tools_digest"]), plan_id)
    assert done["state"] == "completed", done
    return query, done


def shown():
    return api.read_item(owner_id="owner", item_id=item_id())[0]["about"]["permissions"]


def test_a_sign_in_the_person_allowed_in_part_says_what_is_missing_and_signing_in_again_allows_it(hosted, monkeypatch):
    """Live (ElevenLabs): connected, with no speech, and nothing said whether it was ever allowed. The names asked for
    and granted are kept with the connection (never a token), and the page's Sign in again asks once more."""
    from row_bot.integrations import apps
    way = apps.Way(kind="hosted", scopes=(apps.Scope("text_to_speech", "Make speech", spends=True),))
    monkeypatch.setattr(apps, "way_of", lambda cfg: (None, way) if cfg.get("url") == MCP else None)
    server = hosted(dcr=True, scopes=["agents", "text_to_speech", "offline_access"], grants="agents")
    assert shown() is None  # Not signed in yet.
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="ask")
    assert shown() == {"allowed": [{"name": "agents", "label": "Agents"}],
                       "not_allowed": [{"name": "text_to_speech", "label": "Make speech"}], "needed": True}
    text = config.CONFIG_PATH.read_text(encoding="utf-8")
    assert "text_to_speech" in text and "synthetic-access-token" not in text and "synthetic-refresh" not in text

    first = config.read_saved_configuration().document["servers"]["Notes"]
    _, again = api.read_item(owner_id="owner", item_id=item_id(), intent="sign_in")
    server.grants = "agents,text_to_speech"  # Allowed this time; some services separate names with commas.
    query, done = sign_in_and_allow(str(uuid4()), digest=again["digest"], intent="sign_in")
    assert query["scope"] == ["agents text_to_speech offline_access"] and done["message"] == "Signed in again."
    assert [p["label"] for p in shown()["allowed"]] == ["Agents", "Make speech"] and not shown()["not_allowed"]
    saved = config.read_saved_configuration().document["servers"]["Notes"]
    assert saved["tools"] == first["tools"] and saved["enabled"] is True  # What was accepted stays, and it stays on.


def voice_lab():
    """An app of the directory under a made-up name."""
    from dataclasses import replace

    from row_bot.integrations import apps
    return replace(apps.catalog()[0]["notion"], name="Voice Lab")


def test_looking_things_up_leaves_out_using_credits_unless_it_is_ticked(hosted, owner, monkeypatch):
    """What each permission does comes from the reviewed way: the sheet lists them, a read-only sign-in asks for the
    reads, and one that uses credits only when the person ticked it. Its tool then asks first."""
    from row_bot.integrations import apps
    scopes = tuple(apps.Scope(name, label, reads=name == "voices", spends=name == "text_to_speech")
                   for name, label in (("voices", "See your voices"), ("agents", "Change your agents"),
                                       ("text_to_speech", "Make speech")))
    monkeypatch.setattr(apps, "way_of", lambda cfg: (voice_lab(), apps.Way(kind="hosted", scopes=scopes))
                        if cfg.get("url") == MCP else None)
    hosted(dcr=True, scopes=[scope.name for scope in scopes])
    owner.tools.append({"name": "text_to_speech", "description": "Text to audio", "inputSchema": {}})
    owner.tools.append({"name": "update_agent", "description": "Change an agent", "inputSchema": {}})
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    assert [(p["label"], p["kind"]) for p in plan["consent"]["permissions"]] == [
        ("See your voices", "reads"), ("Change your agents", "changes"), ("Make speech", "spends")]
    assert plan["consent"]["makes"] is False  # The read-only choice stays the default unless the way says otherwise.
    with pytest.raises(plans.PlanError, match="plan_changed"):  # Only what the sheet offers to tick can be ticked.
        api.start_plan(context(), plan_id=str(uuid4()), item_id=item_id(), digest=plan["digest"], preset="read_only",
                       spends=["agents"])
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"], preset="read_only")
    try:  # Not approved: an approval can finish before the cancel, and then the next plan has no sign-in to do.
        assert asks(until_waiting(plan_id))["scope"] == ["voices"]
    finally:
        plans.cancel(context(), plan_id)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())  # Stopped before signing in: still theirs to choose.
    assert "Make speech" in [p["label"] for p in plan["consent"]["permissions"]] and "signed_in" not in plan["consent"]
    query, _ = sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="read_only", spends=["text_to_speech"])
    assert query["scope"] == ["voices text_to_speech"]
    access = api.read_item(owner_id="owner", item_id=item_id())[0]["about"]["access"]
    assert access["limited"] and "asked for what you ticked only. It can't change your agents yet." in access["note"]
    assert {t["name"]: t["state"] for t in access["tools"] if t["effect"] != "read_only"} == {
        "text_to_speech": "ask", "update_agent": "off", "delete_record": "off", "unrecognized": "off"}
    _, again = api.read_item(owner_id="owner", item_id=item_id(), intent="sign_in")
    query, _ = sign_in_and_allow(str(uuid4()), digest=again["digest"], intent="sign_in")
    after = api.read_item(owner_id="owner", item_id=item_id())[0]["about"]["access"]
    assert [t["state"] for t in after["tools"]] == [t["state"] for t in access["tools"]]
    assert query["scope"] == ["voices text_to_speech"]  # Signing in again keeps what was ticked, and asks for no more.


@pytest.mark.parametrize(("choice", "allowed", "limited"), [
    ({"preset": "read_only"}, ["See your voices"], True),
    ({"preset": "read_only", "spends": ["text_to_speech"]}, ["See your voices", "Make speech"], True),
    ({"preset": "ask"}, ["See your voices", "Change your agents", "Make speech"], False)])
def test_continuing_after_the_sign_in_shows_what_was_allowed_and_offers_nothing_to_tick(
        hosted, owner, monkeypatch, choice, allowed, limited):
    """Signed in, then stopped: what to allow was chosen then, and a tick now would change nothing."""
    from row_bot.integrations import apps
    scopes = (apps.Scope("voices", "See your voices", reads=True), apps.Scope("agents", "Change your agents"),
              apps.Scope("text_to_speech", "Make speech", spends=True))
    monkeypatch.setattr(apps, "way_of", lambda cfg: (voice_lab(), apps.Way(kind="hosted", scopes=scopes))
                        if cfg.get("url") == MCP else None)
    hosted(dcr=True, scopes=[scope.name for scope in scopes])
    owner.tools.append({"name": "text_to_speech", "description": "Text to audio", "inputSchema": {}})
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"], **choice)
    approve(until_waiting(plan_id))
    signed_in(plan_id)
    plans.cancel(context(), plan_id)

    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    assert plan["consent"]["permissions"] == [] and plan["consent"]["makes"] is False
    assert [p["label"] for p in plan["consent"]["signed_in"]["allowed"]] == allowed
    assert plan["consent"]["signed_in"]["limited"] is limited
    with pytest.raises(plans.PlanError, match="plan_changed"):  # Refused, never taken and then ignored.
        api.start_plan(context(), plan_id=str(uuid4()), item_id=item_id(), digest=plan["digest"], preset="read_only",
                       spends=["text_to_speech"])
    going = install_plans.start(context(), plan_id=str(uuid4()), item_id=item_id(), digest=plan["digest"])
    assert going["pause"] == "access"  # No second sign-in: on to what it can do.
    access = next(s["access"] for s in going["steps"] if s["type"] == "access")
    assert {t["name"]: t["state"] for t in access["tools"]}["text_to_speech"] == ("ask" if "Make speech" in allowed else "off")
    # Allowing what the sheet shows finishes it: a sign-in to look things up never asks for a choice that isn't there.
    done = install_plans.go_on(context(tools_digest=access["tools_digest"]), going["plan_id"], preset=access["preset"])
    assert done["state"] == "completed", [(s["type"], s["state"], s["message"]) for s in done["steps"]]


@pytest.mark.parametrize(("listed", "granted", "state"), [
    (["voices", "text_to_speech"], None, "ask"),  # It lists nothing that makes changes: nothing was left out.
    (["voices", "agents", "text_to_speech"], "voices agents text_to_speech", "ask"),  # It gave more than was asked for.
    ([], None, "ask"),  # It names no permissions at all.
    (["voices", "agents", "text_to_speech"], "voices agents", "off")])  # Ticked, and not allowed by the service.
def test_a_ticked_use_of_credits_works_however_the_service_answers(hosted, owner, monkeypatch, listed, granted, state):
    """What the person ticked is what they get, or the page says it isn't allowed; everything else stays off."""
    from row_bot.integrations import apps
    scopes = (apps.Scope("voices", "See your voices", reads=True), apps.Scope("agents", "Change your agents"),
              apps.Scope("text_to_speech", "Make speech", spends=True), apps.Scope("make_video", "Make videos", spends=True))
    monkeypatch.setattr(apps, "way_of", lambda cfg: (voice_lab(), apps.Way(kind="hosted", scopes=scopes))
                        if cfg.get("url") == MCP else None)
    hosted(dcr=True, **({"scopes": listed} if listed else {}), **({"grants": granted} if granted else {}))
    owner.tools.extend({"name": name, "description": "Text to media", "inputSchema": {}} for name in ("text_to_speech", "make_video"))
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="read_only", spends=["text_to_speech"])
    access = api.read_item(owner_id="owner", item_id=item_id())[0]["about"]["access"]
    assert {t["name"]: t["state"] for t in access["tools"] if t["effect"] != "read_only"} == {
        "text_to_speech": state, "make_video": "off", "delete_record": "off", "unrecognized": "off"}
    assert state == "off" or "read access only" not in access["note"]  # It was allowed more than that.


def test_connecting_elevenlabs_unchanged_makes_things_and_never_changes_the_account(hosted, owner, monkeypatch):
    """The sheet opens with every use of credits ticked: the sign-in asks for those and the reads, for nothing that
    changes the account, and what they need is on and asks. ElevenLabs' docs name no tools, so also one only its
    name says is about them."""
    from row_bot.integrations import apps
    app = apps.catalog()[0]["elevenlabs"]
    way = app.ways[0]
    monkeypatch.setattr(apps, "way_of", lambda cfg: (app, way) if cfg.get("url") == MCP else None)
    hosted(dcr=True, scopes=[scope.name for scope in way.scopes])
    owner.tools.extend({"name": name, "description": "", "inputSchema": {}} for name in (
        "text_to_speech", "create_speech", "compose_music", "generate_image", "create_agent", "create_webhook",
        "invite_workspace_member", "delete_voice"))
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    ticked = [p["name"] for p in plan["consent"]["permissions"] if p["kind"] == "spends"]
    assert plan["consent"]["makes"] and ticked == ["text_to_speech", "voice_generation", "image_video_generation", "flows"]
    query, _ = sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="read_only", spends=ticked)
    assert set(query["scope"][0].split()) == {scope.name for scope in way.scopes if scope.reads or scope.spends}
    access = api.read_item(owner_id="owner", item_id=item_id())[0]["about"]["access"]
    states = {t["name"]: t["state"] for t in access["tools"]}
    assert {states[name] for name in ("text_to_speech", "create_speech", "compose_music", "generate_image")} == {"ask"}
    assert {states[name] for name in ("create_agent", "create_webhook", "invite_workspace_member", "delete_voice")} == {"off"}
    found = mcp_runtime._normalize_tools("Notes", notes(), owner.tools)
    # Only one the way names, and that does nothing else, stops asking after the first yes in a chat.
    assert [name for name, info in found.items() if info.enabled and info.once] == ["text_to_speech"]
    assert access["limited"] and access["note"].startswith("ElevenLabs was asked for what you ticked only. It can't make, change")


def test_signing_in_again_works_when_a_read_only_app_has_a_tool_switched_off(hosted):
    """A sign-in made to look things up, with access set tool by tool: signing in again keeps both, and finishes."""
    hosted(dcr=True, scopes=["read:jira", "write:jira"])
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="read_only", overrides={"get_record": "off"})
    before = config.read_saved_configuration().document["servers"]["Notes"]["tools"]
    _, again = api.read_item(owner_id="owner", item_id=item_id(), intent="sign_in")
    query, _ = sign_in_and_allow(str(uuid4()), digest=again["digest"], intent="sign_in")
    assert query["scope"] == ["read:jira"]
    assert config.read_saved_configuration().document["servers"]["Notes"]["tools"] == before


def tools():
    return config.read_saved_configuration().document["servers"]["Notes"]["tools"]


def sign_in_again():
    _, again = api.read_item(owner_id="owner", item_id=item_id(), intent="sign_in")
    return sign_in_and_allow(str(uuid4()), digest=again["digest"], intent="sign_in")[0]["scope"]


def missing():
    found = shown()
    return [p["name"] for p in found["not_allowed"]], found["needed"]


@pytest.mark.parametrize(("name", "grants", "said"), [
    ("Notes", None, ["Notes was asked for read access only.", "Allowing more asks Notes for your OK once more."]),
    ("The research team's shared notes and files archive", "read:jira",
     ["The research team's shared notes and fi… allowed read access only.",
      "Allowing more asks the app for your OK once more."])])
def test_access_says_both_that_a_sign_in_only_reads_and_that_the_app_offers_more_tools(hosted, owner, name, grants, said):
    hosted(dcr=True, scopes=["read:jira", "write:jira"], **({"grants": grants} if grants else {}))
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"][name] = document["servers"].pop("Notes")
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    facts.invalidate()
    owner.tools[:] = [{"name": f"get_{n}", "description": "Read records", "inputSchema": {}} for n in range(1100)]
    _, plan = api.read_item(owner_id="owner", item_id=item_id(name))
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(name), digest=plan["digest"],
                   preset="ask" if grants else "read_only")
    approve(until_waiting(plan_id))
    signed_in(plan_id)
    note = until_access(plan_id)["note"]
    assert "offers more tools than Row-Bot can use: it has the first 1000, and this list shows 256." in note
    assert all(sentence in note for sentence in said) and len(note) <= 256, note


def test_an_app_that_answers_slowly_still_reaches_its_access(hosted, owner, monkeypatch):
    """A check that outlasts one look goes on by itself: the plan says it is running, never that it failed."""
    from row_bot.application import capability_runtime_controls as lifecycle
    from row_bot.mcp_client import runtime
    hosted(dcr=True, scopes=["read:jira", "write:jira"])
    answer, listed, sent = threading.Event(), runtime._list_pages, lifecycle.execute_mcp_runtime_command

    async def slowly(*args):
        while not answer.is_set():
            await asyncio.sleep(0.01)
        return await listed(*args)
    monkeypatch.setattr(runtime, "_list_pages", slowly)
    monkeypatch.setattr(lifecycle, "execute_mcp_runtime_command",
                        lambda **given: sent(**{**given, "observe_seconds": 0.05}))  # One look, without its five seconds.
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"], preset="read_only")
    approve(until_waiting(plan_id))
    signed_in(plan_id)
    try:
        waiting = plans.resume(context(), plan_id)
        assert (waiting["state"], waiting["pause"], waiting["current_step"], waiting["message"]) == ("running", None, "test", "")
        assert plans.read_plan(context(), plan_id)["state"] == "running"
        again = plans.resume(context(), plan_id)  # Continued early, from a second tab: the check isn't stopped by it.
        assert (again["state"], again["message"]) == ("running", "")
    finally:
        answer.set()
    monkeypatch.setattr(lifecycle, "execute_mcp_runtime_command", sent)
    assert len(until_access(plan_id)["tools"]) == 3 and owner.calls.count("connect") == 1  # Checked once, not again.


def test_signing_in_again_asks_for_changes_that_were_asked_for_and_not_allowed(hosted):
    """Changes asked for, and only the reads allowed: the sign-in only reads, but it wasn't asked for reads only. The
    button that offers to allow more has to ask for more."""
    server = hosted(dcr=True, scopes=["read:jira", "write:jira"], grants="read:jira")
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"], preset="ask")
    assert approve(until_waiting(plan_id))["scope"] == ["read:jira write:jira"]
    signed_in(plan_id)
    access = next(s for s in install_plans.go_on(context(), plan_id)["steps"] if s["type"] == "access")["access"]
    refused = plans.resume(context(tools_digest=access["tools_digest"]), plan_id)
    assert "allowed read access only. Choose Read only for now." in next(s for s in refused["steps"] if s["type"] == "access")["message"]
    assert install_plans.go_on(context(tools_digest=access["tools_digest"]), plan_id, preset="read_only")["state"] == "completed"
    assert missing() == (["write:jira"], False)  # It only looks things up now, so nothing it needs is missing.
    accepted = tools()
    assert sign_in_again() == ["read:jira write:jira"]
    assert missing() == (["write:jira"], False) and tools() == accepted  # Allowed in part again: it still says so.
    server.grants = "read:jira write:jira"
    assert sign_in_again() == ["read:jira write:jira"]
    assert missing() == ([], False) and tools() == accepted  # The tools stay as chosen: it still changes nothing.


@pytest.mark.parametrize(("before", "now"), [("read_only", "ask"), ("read_only", "read_only"), ("ask", "ask"), ("ask", "read_only")])
def test_signing_in_after_the_sign_in_ended_starts_from_the_last_choice_and_follows_the_new_one(hosted, before, now):
    """Found in the acceptance pass: choosing to allow changes there asked for the reads alone again, and then the
    review of what the app can do came back each time Allow was pressed."""
    from row_bot.mcp_client import runtime
    hosted(dcr=True, scopes=["read:jira", "write:jira"])
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    assert plan["consent"].get("signed_before") is None  # Never signed in: nothing to start from.
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset=before)
    runtime._update_status("Notes", status="failed", last_error="mcp_sign_in_required")
    facts.invalidate()
    _, again = api.read_item(owner_id="owner", item_id=item_id())
    assert again["intent"] == "fix"
    assert again["consent"]["signed_before"] == {"reads_only": before == "read_only", "spends": []}
    query, done = sign_in_and_allow(str(uuid4()), digest=again["digest"], preset=now)
    assert query["scope"] == ["read:jira" if now == "read_only" else "read:jira write:jira"]
    assert done["state"] == "completed"


@pytest.mark.parametrize("ended", [False, True])  # Sign in again on its page; Fix after its sign-in ended.
@pytest.mark.parametrize(("preset", "overrides", "scope"), [
    ("full", None, "read:jira write:jira"), ("ask", None, "read:jira write:jira"),
    ("ask", {"get_record": "off"}, "read:jira write:jira"), ("read_only", None, "read:jira")])
def test_signing_in_again_keeps_the_access_it_had_and_asks_for_as_much(hosted, ended, preset, overrides, scope):
    from row_bot.mcp_client import runtime
    hosted(dcr=True, scopes=["read:jira", "write:jira"])
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    assert "keeps" not in next(s for s in plan["steps"] if s["type"] == "access")["access"]
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset=preset, overrides=overrides)
    before = tools()
    if ended:
        runtime._update_status("Notes", status="failed", last_error="mcp_sign_in_required")
        facts.invalidate()

    _, again = api.read_item(owner_id="owner", item_id=item_id(), intent="fix" if ended else "sign_in")
    says = next(s for s in again["steps"] if s["type"] == "access")["access"]["keeps"]
    query, _ = sign_in_and_allow(str(uuid4()), digest=again["digest"], intent=again["intent"])

    assert says.startswith("Keeps the access you gave it: ")
    assert query["scope"] == [scope] and tools() == before


def test_signing_in_again_asks_for_as_much_when_the_access_was_set_to_read_only_since(hosted):
    server = hosted(dcr=True, scopes=["read:jira", "write:jira", "admin:jira"], grants="read:jira write:jira")
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="ask")
    assert missing() == (["admin:jira"], True)  # What it may do needs it.
    detail, change = api.read_item(owner_id="owner", item_id=item_id(), intent="access")
    done = install_plans.start(context(tools_digest=detail["about"]["access"]["tools_digest"]), plan_id=str(uuid4()),
                               item_id=item_id(), intent="access", digest=change["digest"], preset="read_only")
    assert done["state"] == "completed", done
    accepted = tools()
    assert sign_in_again() == ["read:jira write:jira admin:jira"]
    assert missing() == (["admin:jira"], False) and tools() == accepted
    server.grants = None  # Everything asked for.
    assert sign_in_again() == ["read:jira write:jira admin:jira"]
    assert missing() == ([], False) and tools() == accepted


def test_a_read_only_app_that_was_refused_a_read_still_needs_it(hosted):
    hosted(dcr=True, scopes=["read:jira", "search:jira", "write:jira"], grants="read:jira")
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="read_only")
    assert missing() == (["search:jira"], True)
    assert sign_in_again() == ["read:jira search:jira"]  # Asked for reads only, so it still is.


def test_a_token_a_service_puts_among_its_scopes_is_never_saved(hosted):
    server = hosted(dcr=True, scopes=["agents"])
    server.grants = f"agents {server.issued}"
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="ask")
    assert [p["name"] for p in shown()["allowed"]] == ["agents"]
    assert server.issued not in config.CONFIG_PATH.read_text(encoding="utf-8")


def test_scopes_kept_for_another_sign_in_are_not_shown(hosted):
    """An older Row-Bot keeps the record without reading it: after it signs in again, the names are another sign-in's."""
    hosted(dcr=True, scopes=["agents"])
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="ask")
    document = config.read_saved_configuration().document
    document["servers"]["Notes"]["sign_in_scopes"]["credential_ref"] = "0" * 32
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    facts.invalidate()
    assert shown() is None


def test_signing_in_again_is_offered_only_for_an_app_that_is_signed_in(hosted):
    hosted(dcr=True)
    assert api.read_item(owner_id="owner", item_id=item_id(), intent="sign_in")[1] is None


def test_a_choice_to_make_changes_asks_for_everything_and_a_read_only_setting_follows_the_choice(hosted):
    hosted(dcr=True, scopes=["read:jira", "write:jira"])
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"], preset="ask")
    assert asks(until_waiting(plan_id))["scope"] == ["read:jira write:jira"]
    plans.cancel(context(), plan_id)
    _, supabase = api.read_item(owner_id="owner", item_id="mcp:curated:supabase-mcp")  # Its own Read only setting.
    assert next(f for s in supabase["steps"] if s["type"] == "inputs" for f in s["inputs"] if f["key"] == "read_only")["default"] == "true"
    paused = api.start_plan(context(), plan_id=str(uuid4()), item_id="mcp:curated:supabase-mcp",
                            digest=supabase["digest"], preset="ask")
    fields = next(s for s in paused["steps"] if s["type"] == "inputs")["inputs"]
    assert paused["pause"] == "inputs" and next(f for f in fields if f["key"] == "read_only")["default"] == "false"
    plans.cancel(context(), paused["plan_id"])


def test_setting_up_again_from_the_catalog_carries_on_with_the_app_it_already_added(hosted):
    """Live: Atlassian's sign-in expired after its connection was saved; Try again planned from the catalog
    entry again and stopped with "This step could not finish" (the name was taken by the first attempt)."""
    hosted(dcr=True)
    item = "mcp:curated:supabase-mcp"
    _, plan = api.read_item(owner_id="owner", item_id=item)
    first = api.start_plan(context(), plan_id=str(uuid4()), item_id=item, digest=plan["digest"], preset="read_only")
    assert first["pause"] == "inputs" and first["installed_id"]  # Saved when agreed to, then stopped.
    plans.cancel(context(), first["plan_id"])
    detail, again = api.read_item(owner_id="owner", item_id=item)
    assert detail["entry"]["id"] == first["installed_id"] and again["intent"] != "connect"
    second = api.start_plan(context(), plan_id=str(uuid4()), item_id=item, digest=again["digest"], preset="read_only")
    try:
        assert second["pause"] == "inputs", second["message"]
        assert sorted(config.read_saved_configuration().document["servers"]) == ["Notes", "Supabase MCP"]  # Added once.
    finally:
        plans.cancel(context(), second["plan_id"])


def test_a_refresh_that_fails_asks_to_sign_in_again(hosted):
    from row_bot.mcp_client import runtime
    document = json.loads(config.CONFIG_PATH.read_text())
    ref = uuid4().hex
    document["servers"]["Notes"]["auth"] = {"mode": "oauth", "credential_ref": ref,
        "binding": auth.binding("Notes", document["servers"]["Notes"]), "callback_uri": CALLBACK, "label": "Notes"}
    document["servers"]["Notes"]["enabled"] = True
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    runtime._update_status("Notes", status="failed",
                           last_error="unhandled errors | OAuthFlowError: No redirect handler provided for authorization code grant")
    facts.invalidate()
    row = facts.read(item_id())
    assert row["readiness"] == "needs_sign_in" and row["next_action"]["label"] == "Sign in again"


def test_the_published_client_metadata_names_itself_and_only_this_computer():
    path = Path(__file__).parents[3] / "docs-site" / "static" / "oauth" / "client-metadata.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["client_id"] == auth.CLIENT_METADATA_URL == "https://row-bot.ai/oauth/client-metadata.json"
    assert urlsplit(document["client_id"]).path.endswith(path.relative_to(path.parents[1]).as_posix())
    assert document["token_endpoint_auth_method"] == "none" and document["application_type"] == "native"
    # Row-Bot treats as listed exactly the addresses the document lists; another port has only its loopback entry.
    assert {auth.document_redirect(uri) for uri in document["redirect_uris"]} == {"listed"}
    assert auth.document_redirect("http://127.0.0.1:8766" + auth.CALLBACK_PATH) == "loopback"
    assert auth.document_redirect("http://localhost:8080" + auth.CALLBACK_PATH) == ""
    assert not {"client_secret", "client_secret_expires_at", "jwks", "jwks_uri"} & set(document)
    for uri in document["redirect_uris"]:
        parts = urlsplit(uri)
        assert parts.scheme == "http" and parts.hostname == "127.0.0.1" and parts.path == auth.CALLBACK_PATH


def test_discovery_reads_no_more_than_its_cap(monkeypatch):
    """An endless answer, to the first look or to a metadata read, is never read past 64 KB."""
    pulled, reads = [], []

    async def endless():
        while True:
            pulled.append(1)
            yield b" " * 4096

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(401 if signs_in else 200, content=endless(), headers={"www-authenticate":
                'Bearer resource_metadata="https://mcp.fake.example/.well-known/oauth-protected-resource/mcp"'})
        if "oauth-protected-resource" in str(request.url):
            reads.append(1)
            return httpx.Response(200, content=endless())
        return httpx.Response(404)

    monkeypatch.setattr(auth, "PublicTransport", lambda: httpx.MockTransport(handle))
    signs_in = False
    assert auth.discover_sign_in(MCP) == {"required": False} and len(pulled) <= 1
    signs_in = True
    pulled.clear()
    assert auth.discover_sign_in(MCP) == {"required": True, "issuer": "", "cimd": False, "dcr": False}
    assert reads and len(pulled) <= len(reads) * (65536 // 4096 + 1)  # Each candidate address stopped at the cap.


def test_discovery_asks_for_and_reads_only_uncompressed_metadata(monkeypatch):
    """A compressed reply could grow far past the cap once unpacked, so discovery never unpacks one."""
    import gzip
    import json as _json
    asked = []
    document = gzip.compress(_json.dumps({"resource": MCP, "authorization_servers": ["https://auth.fake.example"]}).encode())

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(401, headers={"www-authenticate":
                'Bearer resource_metadata="https://mcp.fake.example/.well-known/oauth-protected-resource/mcp"'})
        asked.append((str(request.url), request.headers.get("accept-encoding")))
        if "oauth-protected-resource" in str(request.url):
            return httpx.Response(200, content=document, headers={"content-encoding": "gzip"})
        return httpx.Response(404)

    monkeypatch.setattr(auth, "PublicTransport", lambda: httpx.MockTransport(handle))
    assert auth.discover_sign_in(MCP) == {"required": True, "issuer": "", "cimd": False, "dcr": False}
    assert asked and all(encoding == "identity" for _, encoding in asked)
    assert not any("oauth-authorization-server" in url for url, _ in asked)  # The packed document was never read.


def test_one_apps_waiting_or_interrupted_sign_in_never_marks_a_connected_one(hosted, owner):
    """Every connection's settings share one file, so one app's sign-in put "needs attention" on Home for each
    connected app, by the wrong name."""
    from row_bot.application import client_monitor
    hosted(dcr=True)

    def connect(name):
        _, plan = api.read_item(owner_id="owner", item_id=item_id(name))
        plan_id = str(uuid4())
        api.start_plan(context(), plan_id=plan_id, item_id=item_id(name), digest=plan["digest"])
        return plan_id

    def codes(name):
        return {b["code"] for row in facts.inventory()[0] if row["name"] == name for b in row["blockers"]}
    first = connect("Notes")
    approve(until_waiting(first))
    signed_in(first)
    paused = install_plans.go_on(context(), first)
    digest = next(s for s in paused["steps"] if s["type"] == "access")["access"]["tools_digest"]
    assert install_plans.go_on(context(tools_digest=digest), first)["state"] == "completed"
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Other"] = {**document["servers"]["Notes"], "enabled": False, "auth": {}, "tools": {}}
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()
    second = connect("Other")
    until_waiting(second)
    flow = waiting_flow()
    try:
        assert not codes("Notes") & RECOVERING and client_monitor._app_problems() == []
        assert "change_in_progress" in codes("Other")  # Its own page says it is under way.
        flow.finished = True  # Read as if its thread ended without recording how (B338).
        assert not codes("Notes") & RECOVERING and client_monitor._app_problems() == []
        assert "configuration_recovery" in codes("Other")  # Genuinely unconfirmed: that one still says so.
    finally:
        flow.state = "cancelled"
        flow.event.set()


def test_a_connected_apps_interrupted_sign_in_ends_by_itself(hosted, owner):
    """Signing in again was cut short, but the app still works with the sign-in it had: nothing is left to retry."""
    from row_bot.application import client_monitor
    hosted(dcr=True)
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item_id(), digest=plan["digest"])
    approve(until_waiting(plan_id))
    signed_in(plan_id)
    paused = install_plans.go_on(context(), plan_id)
    digest = next(s for s in paused["steps"] if s["type"] == "access")["access"]["tools_digest"]
    assert install_plans.go_on(context(tools_digest=digest), plan_id)["state"] == "completed"
    server_id = item_id().removeprefix("mcp:")
    command_id = str(uuid4())
    admissions.claim_command("owner", command_id, {"command_id": command_id, "type": "mcp.auth.start"}, "settings:mcp",
        initial_result={"command_id": command_id, "server_id": server_id, "state": "starting",
                        "_mcp_auth": {"target": None, "server_id": server_id, "credential_ref": "a" * 32}})
    assert client_monitor._app_problems() == []
    assert not config.configuration_recovery_required()  # And no other change waits on it.


@pytest.mark.parametrize("typed", [False, True])
def test_signing_in_again_stays_at_the_read_only_address(linear, typed):
    """Signing in again changes no access, so it never moves a connection that only looks things up to the address
    that can make changes, whether Row-Bot chose the read-only one or the person typed it."""
    save, used = linear
    if typed:
        save("https://mcp.linear.app/mcp/readonly")
    _, plan = api.read_item(owner_id="owner", item_id=item_id())
    sign_in_and_allow(str(uuid4()), digest=plan["digest"], preset="read_only")
    accepted = tools()
    sign_in_again()
    assert notes()["url"] == "https://mcp.linear.app/mcp/readonly" and notes()["auth"]["read_only"] is True
    assert set(used) == {notes()["url"]} and tools() == accepted


def test_elevenlabs_opens_on_making_things_and_says_what_each_choice_allows(hosted):
    """Its main job is making speech: a read-only sign-in couldn't do it, and nothing on the sheet said so."""
    hosted(cimd=True)
    _, plan = api.read_item(owner_id="owner", item_id="mcp:curated:elevenlabs-mcp")
    asks = {p["label"]: p["kind"] for p in plan["consent"]["permissions"]}
    assert plan["consent"]["makes"] is True
    assert asks["Make speech"] == "spends" and asks["See the speech you made"] == "reads"
    assert asks["Make, change and delete voice agents"] == "changes"
    _, other = api.read_item(owner_id="owner", item_id="mcp:curated:linear-mcp")
    assert other["consent"]["makes"] is False


@pytest.mark.parametrize("address", ["https://api.elevenlabs.io/v1/mcp", "https://api.us.elevenlabs.io/v1/mcp"])
def test_the_permission_lines_use_the_reviewed_description(hosted, address):
    """The catalog's own words for ElevenLabs, not words made from the scope's name ("Convai write")."""
    document = config.read_saved_configuration().document
    server = document["servers"]["Notes"]
    server["url"] = address
    server["auth"] = {"mode": "oauth", "credential_ref": "mcp-oauth:" + str(uuid4()), "binding": auth.binding("Notes", server),
                      "callback_uri": CALLBACK, "label": "Notes"}
    server["sign_in_scopes"] = {"credential_ref": server["auth"]["credential_ref"], "asked":
        ["convai_read", "convai_write", "text_to_speech"], "granted": ["convai_read"]}
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()
    assert [p["label"] for p in shown()["allowed"]] == ["See your voice agents and their conversations"]
    assert [p["label"] for p in shown()["not_allowed"]] == ["Make, change and delete voice agents", "Make speech"]
