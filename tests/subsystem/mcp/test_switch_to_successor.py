"""Lifecycle on installed connections: a server its vendor replaced says so, and Switch sets up the new one with
its own consent, then removes the old one only once the new one is connected. Fake servers and directory only."""
# ruff: noqa: F811 -- shared isolated fixtures
import functools
import json
import sqlite3
import zlib
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest

from row_bot import secret_store
from row_bot.api.v1 import schemas as dto
from row_bot.application import client_integrations as api
from row_bot.application import client_mcp_auth, client_monitor
from row_bot.integrations import apps, facts, index, plans, presets, sources, upkeep
from row_bot.mcp_client import auth, config, marketplace
from row_bot.tools import conversation_setup_tool
from tests.helpers import install_plans
from tests.helpers.registry import use_directory, use_registry
from tests.subsystem.integrations.test_sign_in import CALLBACK, MCP, FakeAuthorizationServer, signed_in, until_waiting
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]

NEW = "mcp:curated:acme-hosted"
HOSTED = {"kind": "hosted", "auth": "none", "endpoint": "https://mcp.acme.example/mcp", "recipe": "acme-hosted", "lead": True,
          "reviewed": "2026-12-01"}
OLD = {"kind": "local", "auth": "none", "package": "npm:acme-mcp", "lifecycle": "deprecated", "since": "2026-10-01",
       "successor": "endpoint:mcp.acme.example", "note": "Acme says to use its hosted server.", "reviewed": "2026-12-01"}


def acme(*ways):
    return {"id": "acme", "name": "Acme", "publisher": "Acme", "category": "developer", "summary": "Acme for people.", "refs": [],
            "variants": ["hosted_mcp", "local_mcp"], "synonyms": [], "auth": "none", "ways": list(ways),
            "vendor": {"domains": ["acme.example"], "github_orgs": []}}


@pytest.fixture
def old(owner, tmp_path, monkeypatch):
    """Acme's old local server, set up and on, in a directory that says its hosted one replaces it."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    secret_store._set_backend_for_tests(MemoryKeyring())
    use_directory(monkeypatch, tmp_path, acme(HOSTED, OLD))
    entry = marketplace.MarketplaceEntry("acme-hosted", "Acme", "Acme's own hosted server.", "curated", publisher="Acme",
        transport="streamable_http", install={"transport": "streamable_http", "url": HOSTED["endpoint"]}, metadata={"auth_mode": "none"})
    monkeypatch.setattr(marketplace, "CURATED_STARTER_CATALOG", [entry])
    monkeypatch.setattr(sources.SOURCES["recommended"], "entries", lambda: [entry])
    config.CONFIG_PATH.write_text(json.dumps({"enabled": True, "servers": {"Acme": {
        "enabled": True, "transport": "stdio", "command": "npx", "args": ["-y", "acme-mcp@1.0.0"]}}}), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()
    yield next(row for row in facts.inventory()[0] if row["name"] == "Acme")["id"]
    secret_store._set_backend_for_tests(None)
    facts.invalidate()


def context(**fields):
    return plans.Context(owner_id="owner", mcp_owner_id="owner", validate=lambda: None, **fields)


def read(item, **fields):
    detail, plan = api.read_item(owner_id="owner", item_id=item, **fields)
    dto.IntegrationDetail.model_validate_json(json.dumps(detail))
    return detail, plan


def servers():
    return config.read_saved_configuration().document["servers"]


def switched(item):
    """Switch, agreed to, as far as choosing what the new one can do; then all of it."""
    plan_id = str(uuid4())
    paused = install_plans.start(context(), plan_id=plan_id, item_id=item, intent="switch", digest=read(item, intent="switch")[1]["digest"])
    assert paused["pause"] == "access", paused
    assert set(servers()) == {"Acme", "Acme 2"} and servers()["Acme"]["enabled"] is True  # Untouched until the new one works.
    digest = next(s for s in paused["steps"] if s["type"] == "access")["access"]["tools_digest"]
    return install_plans.go_on(context(tools_digest=digest), plan_id)


def test_an_old_connections_page_says_so_and_names_what_replaces_it(old):
    detail, _ = read(old)
    assert detail["entry"]["upkeep"] == {"state": "deprecated", "note": "Acme says to use its hosted server.",
                                         "since": "2026-10-01", "no_fixes": False}
    assert detail["about"]["successor"] == {"id": NEW, "name": "Acme", "method": "hosted", "installed": False, "ready": False}


def test_an_old_app_says_so_whichever_copy_of_the_directory_is_read(old, monkeypatch):
    """An answer kept from one copy of the directory is the same app in another."""
    record = {"id": "mcp:official:acme-old", "canonical_identity": "mcp:npm:acme-mcp@1.0.0", "app": {"id": "acme"}, "archived": False}
    page, listed = read(old)[0], upkeep.listed(record)
    monkeypatch.setattr(apps, "catalog", functools.cache(apps.catalog.__wrapped__))
    assert upkeep.listed(record) == listed and listed["state"] == "deprecated"
    assert read(old)[0]["about"]["successor"] == page["about"]["successor"] and page["about"]["successor"]["id"] == NEW


def test_switch_asks_first_then_removes_the_old_one_once_the_new_one_is_connected(old, owner):
    before = config.CONFIG_PATH.read_bytes()
    _, plan = read(old, intent="switch")
    assert plan["consent"]["replaces"] == "Acme" and plan["consent"]["destinations"] == ["https://mcp.acme.example"]
    assert plan["steps"][-1]["title"] == "Remove the old Acme"
    with pytest.raises(plans.PlanError, match="plan_changed"):
        api.start_plan(context(), plan_id=str(uuid4()), item_id=old, intent="switch", digest="0" * 64)
    assert config.CONFIG_PATH.read_bytes() == before and owner.calls == []
    done = switched(old)
    assert done["state"] == "completed" and done["message"] == "Switched. The old connection is removed.", done
    assert set(servers()) == {"Acme 2"} and servers()["Acme 2"]["url"] == HOSTED["endpoint"]
    detail, _ = read(done["installed_id"])
    assert detail["entry"]["upkeep"] is None and detail["entry"]["readiness"] == "ready"


def test_the_old_ones_downloaded_package_goes_with_it(old, owner, tmp_path):
    folder = tmp_path / "mcp_packages" / ("a" * 12)
    folder.mkdir(parents=True)
    saved = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
    saved["servers"]["Acme"]["managed_launch"] = {"id": folder.name}
    config.CONFIG_PATH.write_text(json.dumps(saved), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()
    assert folder.is_dir() and switched(old)["state"] == "completed"
    assert set(servers()) == {"Acme 2"} and not folder.exists()


def test_the_old_one_stays_when_the_new_one_does_not_connect(old, owner, monkeypatch):
    real = owner.runtime.McpServerRuntime._connect
    tested = []

    async def connect(server):
        if tested:
            raise OSError("synthetic: the server went away")
        tested.append(server)
        await real(server)
    monkeypatch.setattr(owner.runtime.McpServerRuntime, "_connect", connect)
    done = switched(old)
    assert done["state"] in {"failed", "uncertain"}, done
    assert servers()["Acme"]["enabled"] is True and servers()["Acme"]["args"] == ["-y", "acme-mcp@1.0.0"]


def test_the_old_one_stays_when_the_new_one_drops_before_the_last_step(old, monkeypatch):
    from dataclasses import replace

    from row_bot.application import capability_runtime_controls as runtime_controls
    read_state = runtime_controls.read_mcp_runtime_state

    def dropped(*args, **kwargs):
        state = read_state(*args, **kwargs)
        return replace(state, state="failed") if state.state == "connected" else state
    monkeypatch.setattr(runtime_controls, "read_mcp_runtime_state", dropped)
    done = switched(old)
    assert done["state"] == "failed" and "the old one is still here" in done["message"], done
    assert set(servers()) == {"Acme", "Acme 2"}


def offered(old, state):
    """The old connection as a person set it: which tools it accepted, and what each may do."""
    document = config.read_saved_configuration().document
    effects = {"get_record": "read_only", "delete_record": "mutation"}
    tools = {"catalog": {name: {"effect": effect} for name, effect in effects.items()}, "accepted_names": list(effects)}
    for name, effect in effects.items():
        presets.set_state(tools, name, "use" if effect == "read_only" else state, tools["catalog"][name])
    document["servers"]["Acme"]["tools"] = tools
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()


@pytest.mark.parametrize("state, starts", [("off", "read_only"), ("ask", "ask"), ("use", "ask")])
def test_the_new_one_starts_from_what_the_old_one_may_do(old, state, starts):
    """Someone who allowed changes doesn't lose that unnoticed, and someone who didn't is given nothing more. A new
    server never starts making changes without asking, whatever the old one was trusted with."""
    offered(old, state)
    _, plan = read(old, intent="switch")
    assert plan["consent"]["access_preset"] == starts
    paused = install_plans.start(context(), plan_id=str(uuid4()), item_id=old, intent="switch", digest=plan["digest"])
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    assert paused["pause"] == "access" and access["preset"] == starts
    assert next(t for t in access["tools"] if t["name"] == "delete_record")["state"] == {"read_only": "off"}.get(starts, "ask")


def test_changing_the_old_ones_access_after_the_sheet_opened_asks_again(old):
    offered(old, "ask")
    _, plan = read(old, intent="switch")
    offered(old, "off")
    with pytest.raises(plans.PlanError, match="plan_changed"):
        api.start_plan(context(), plan_id=str(uuid4()), item_id=old, intent="switch", digest=plan["digest"])


@pytest.mark.parametrize("tools", [[], [{"name": "delete_record", "description": "Delete synthetic data", "inputSchema": {}}]])
def test_the_old_one_stays_when_the_new_one_brings_no_tools_to_use(old, owner, tools):
    """It connects, but there is nothing to work with: no tools at all, or none on for someone who only looks things up."""
    offered(old, "off")
    kept = servers()["Acme"]
    owner.tools[:] = tools
    plan_id = str(uuid4())
    done = install_plans.start(context(), plan_id=plan_id, item_id=old, intent="switch", digest=read(old, intent="switch")[1]["digest"])
    if done["pause"] == "access":
        digest = next(s for s in done["steps"] if s["type"] == "access")["access"]["tools_digest"]
        done = install_plans.go_on(context(tools_digest=digest), plan_id)
    assert done["state"] == "failed", done
    assert servers()["Acme"] == kept and kept["enabled"] is True
    assert read(old)[0]["entry"]["lifecycle"] == "installed"


def test_the_old_one_stays_when_row_bot_closes_halfway_and_the_switch_can_be_finished_or_stopped(old, owner):
    kept = servers()["Acme"]
    for finish in (False, True):
        plan_id = str(uuid4())
        paused = install_plans.start(context(), plan_id=plan_id, item_id=old, intent="switch",
                                     digest=read(old, intent="switch")[1]["digest"])
        assert paused["pause"] == "access"
        with plans._LOCK:  # Row-Bot closes: what it held in memory is gone, what it saved is not.
            plans._RUNNING.clear(), plans._PLAN_LOCKS.clear(), plans._LOGS.clear()
        owner.runtime.shutdown()
        facts.invalidate()
        assert servers()["Acme"] == kept  # Nothing was removed while nobody was looking.
        found = plans.read_plan(context(), plan_id)
        assert found["state"] == "paused" and servers()["Acme"] == kept
        if not finish:
            assert plans.cancel(context(), plan_id)["state"] == "cancelled" and servers()["Acme"] == kept
            after = read(old)[0]["about"]["successor"]
            assert after["installed"] is True and after["ready"] is False  # The page doesn't say to remove the old one.
            document = config.read_saved_configuration().document
            del document["servers"]["Acme 2"]
            config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
            config._config_cache = None
            facts.invalidate()
            continue
        digest = next(s for s in found["steps"] if s["type"] == "access")["access"]["tools_digest"]
        done = install_plans.go_on(context(tools_digest=digest), plan_id)
        assert done["state"] == "completed" and set(servers()) == {"Acme 2"}, done


@pytest.mark.platform
@pytest.mark.parametrize("ends", ["cancelled", "refused", "restart"])
def test_the_old_one_stays_when_the_new_ones_sign_in_does_not_finish(old, owner, tmp_path, monkeypatch, ends):
    server = FakeAuthorizationServer(dcr=True)
    monkeypatch.setattr(auth, "PublicTransport", lambda: httpx.MockTransport(server.handle))
    use_directory(monkeypatch, tmp_path, {**acme({**HOSTED, "auth": "oauth", "endpoint": MCP}, {**OLD, "successor": "endpoint:mcp.fake.example"}),
                                          "vendor": {"domains": ["fake.example"], "github_orgs": []}})
    entry = marketplace.MarketplaceEntry("acme-hosted", "Acme", "Acme's own hosted server.", "curated", publisher="Acme",
        transport="streamable_http", install={"transport": "streamable_http", "url": MCP}, metadata={"auth_mode": "oauth"})
    monkeypatch.setattr(marketplace, "CURATED_STARTER_CATALOG", [entry])
    monkeypatch.setattr(sources.SOURCES["recommended"], "entries", lambda: [entry])
    facts.invalidate()
    kept, plan_id = servers()["Acme"], str(uuid4())
    here = context(redirect_uri=CALLBACK)
    _, plan = read(old, intent="switch")
    assert plan["consent"]["access_preset"] == "read_only"  # The old one was never finished: as any new sign-in.
    api.start_plan(here, plan_id=plan_id, item_id=old, intent="switch", digest=plan["digest"])
    waiting = until_waiting(plan_id, ctx=here)
    if ends == "refused":  # The person presses Deny on Acme's page.
        url = next(s for s in waiting["steps"] if s["type"] == "sign_in")["sign_in"]["authorization_url"]
        client_mcp_auth.accept_callback(state=parse_qs(urlsplit(url).query)["state"][0], error="access_denied")
        ended = signed_in(plan_id)
        assert ended["state"] == "failed", ended
    elif ends == "cancelled":
        assert plans.cancel(here, plan_id)["state"] == "cancelled"
    else:
        with client_mcp_auth._LOCK:
            flows = dict(client_mcp_auth._FLOWS)
            client_mcp_auth._FLOWS.clear()  # The browser step's flow is gone with the old process.
        for flow in flows.values():
            flow.state = "cancelled"
            flow.event.set()
        assert plans.read_plan(here, plan_id)["state"] != "completed"
    assert servers()["Acme"] == kept and kept["enabled"] is True
    after = read(old)[0]["about"]["successor"]
    assert after["ready"] is False and servers()["Acme"] == kept


def test_once_the_new_one_is_set_up_the_old_page_opens_it_instead_of_adding_it_again(old):
    document = config.read_saved_configuration().document
    document["servers"]["Hosted"] = {"enabled": True, "transport": "streamable_http", "url": HOSTED["endpoint"],
                                     "source": {"marketplace": "curated", "id": "acme-hosted"}}
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()
    after = read(old)[0]["about"]["successor"]
    assert after["installed"] is True and after["id"] != NEW
    with pytest.raises(api.ClientPlatformError, match="plan_unsupported"):
        read(old, intent="switch")
    # The live one is not old: nothing to switch to.
    assert read(after["id"])[0]["about"]["successor"] is None


@pytest.mark.parametrize(("command", "package", "unsafe"), [
    ("npx", "@stripe/mcp", True), ("uvx", "pagerduty-mcp", True), ("npx", "@chargebee/mcp", True),
    ("uvx", "braze-mcp-server", True), ("npx", "@dynatrace-oss/dynatrace-mcp-server", True),
    ("npx", "@notionhq/notion-mcp-server", False)])  # Old too, but nothing says its updates stopped for good.
def test_the_directory_marks_old_servers_whose_vendors_ended_their_updates(command, package, unsafe):
    """Each vendor says so on its own page: Stripe by name, the others that no update of any kind will come."""
    state = upkeep.saved({"transport": "stdio", "command": command, "args": ["-y", package] if command == "npx" else [package]})
    assert state["state"] in upkeep.ENDED and state["no_fixes"] is unsafe and state["note"]


@pytest.mark.parametrize("no_fixes", [True, False])
def test_home_needs_you_only_when_an_old_server_gets_no_security_fixes(old, tmp_path, monkeypatch, no_fixes):
    """A replaced server that works stays on its own page, unless its vendor stopped its security fixes."""
    use_directory(monkeypatch, tmp_path, acme(HOSTED, {**OLD, "no_fixes": no_fixes}))
    facts.invalidate()
    row = facts.read(old)
    row.update(readiness="ready", blockers=[])
    monkeypatch.setattr(facts, "inventory", lambda *a, **k: ([row], []))
    found = client_monitor._app_problems()
    assert [(p["title"], p["detail"]) for p in found] == (
        [("Acme gets no more security fixes", "Acme says to use its hosted server.")] if no_fixes else [])
    assert all("fix=1" not in json.dumps(p) for p in found)  # Its page, never a fix started by itself.


@pytest.mark.parametrize("state", ["never finished", "off"])
def test_home_leaves_an_old_server_that_isnt_in_use_alone(old, tmp_path, monkeypatch, state):
    """Nothing of it runs, so its missing security fixes need nobody; its card and its page still say so."""
    use_directory(monkeypatch, tmp_path, acme(HOSTED, {**OLD, "no_fixes": True}))
    if state == "off":
        document = config.read_saved_configuration().document
        document["servers"]["Acme"]["enabled"] = False
        config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
        config._config_cache = None
    facts.invalidate()
    row = facts.read(old)
    assert row["upkeep"]["no_fixes"] is True and row["lifecycle"] == ("off" if state == "off" else "installed")
    assert client_monitor._app_problems() == []


def _rows_say(value):
    def harm(path):
        db = sqlite3.connect(path)
        db.execute("UPDATE entries SET row = ?", (value,))
        db.commit()
        db.close()
    return harm


@pytest.mark.parametrize("harm", [
    lambda path: path.write_bytes(b"not a database" * 400), lambda path: path.write_bytes(b""), _rows_say(b"torn"),
    _rows_say(zlib.compress(b"{")), _rows_say(zlib.compress(b"[]")), _rows_say(zlib.compress(b"{}"))],
    ids=["garbage", "empty", "torn record", "bad json", "a list", "nothing in it"])
def test_a_damaged_app_list_never_hides_the_persons_own_connections(owner, tmp_path, monkeypatch, harm):
    """What the list says about a server is lost until start-up makes it again; the connection itself is not."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    name, address = "io.github.someone/notes", "https://notes.example/mcp"
    use_registry(monkeypatch, tmp_path, [marketplace.MarketplaceEntry(f"{name}@1.0.0", "Notes", "Keeps notes.", "official",
        transport="streamable_http", install={"transport": "streamable_http", "url": address},
        metadata={"canonical_name": name, "version": "1.0.0", "status": "deprecated"})])
    config.CONFIG_PATH.write_text(json.dumps({"enabled": True, "servers": {"Notes": {
        "enabled": True, "transport": "streamable_http", "url": address,
        "source": {"marketplace": "official", "id": f"{name}@1.0.0", "registry_name": name}}}}), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()
    mine = lambda: next(row for row in facts.inventory()[0] if row["kind"] == "mcp")  # noqa: E731
    before = mine()
    assert before["upkeep"]["state"] == "deprecated"
    harm(index.folder() / index.current()["file"])
    facts.invalidate()
    rows, errors = facts.inventory()
    after = next(row for row in rows if row["kind"] == "mcp")
    assert errors == [] and after == {**before, "upkeep": None}
    assert read(after["id"])[0]["entry"]["name"] == "Notes"
    assert client_monitor._app_problems() == []
    assert after["id"] in ask_for("Notes")["apps"]


def ask_for(need="Acme"):
    return json.loads(conversation_setup_tool.suggest_apps(need))


def test_a_chat_offers_what_replaces_an_old_server_that_was_never_usable(old):
    answer = ask_for()
    assert answer["apps"] == [old]
    assert "offers Switch" in answer["next"] and "deprecated" in answer["next"] and "Continue setup" not in answer["next"]


@pytest.mark.parametrize("no_fixes", [True, False])
@pytest.mark.parametrize("state", ["never usable", "nothing replaces it", "working"])
def test_a_chat_knows_whether_an_added_server_still_gets_security_fixes(old, monkeypatch, tmp_path, state, no_fixes):
    """Asked about the old Stripe server, qwen searched the web for 69 s: what ships with Row-Bot already says it."""
    way = {**OLD, "no_fixes": no_fixes}
    if state == "nothing replaces it":
        way.pop("successor")
    use_directory(monkeypatch, tmp_path, acme(way) if state == "nothing replaces it" else acme(HOSTED, way))
    if state == "working":
        monkeypatch.setattr(facts, "mcp_blockers", lambda *a, **k: [])
    facts.invalidate()
    answer = ask_for("security fixes for Acme")
    assert ("gets no more security fixes" in answer["next"]) is no_fixes
    assert answer["kind"] == ("apps_added" if state == "working" else "connect_apps")


def test_a_chat_offers_to_finish_an_old_server_that_nothing_replaces(old, monkeypatch, tmp_path):
    use_directory(monkeypatch, tmp_path, acme({key: value for key, value in OLD.items() if key != "successor"}))
    facts.invalidate()
    answer = ask_for()
    assert "offers Continue setup" in answer["next"] and "Switch" not in answer["next"]


def test_a_chat_shows_the_new_server_when_both_are_added(old):
    document = config.read_saved_configuration().document
    document["servers"]["Acme new"] = {"enabled": True, "transport": "streamable_http", "url": HOSTED["endpoint"],
                                       "source": {"marketplace": "curated", "id": "acme-hosted"}}
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()
    new = next(row["id"] for row in facts.inventory()[0] if row["kind"] == "mcp" and row["id"] != old)
    answer = ask_for()
    assert answer["apps"] == [new] and "Switch" not in answer["next"]
