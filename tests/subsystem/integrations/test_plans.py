"""Install plans and the server-side runner, over the existing owners with fakes only."""
# ruff: noqa: F811 -- shared isolated fixtures
import json
import re
from types import SimpleNamespace
from uuid import uuid4

import pytest

from row_bot import secret_store
from row_bot.api.v1 import schemas as dto
from row_bot.application import capability_runtime_controls
from row_bot.application import client_integrations as api
from row_bot.integrations import facts, plans, presets
from row_bot.mcp_client import config, marketplace
from row_bot.mcp_client import runtime as mcp_runtime
from row_bot.runtime import admissions
from tests.fixtures.mcp import FakeAsyncContext, FakeClientSession
from tests.helpers import install_plans
from tests.helpers.registry import search_catalog
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]
_REAL_CONNECT = mcp_runtime.McpServerRuntime._connect  # The shared owner fixture replaces it.


@pytest.fixture
def item(owner, monkeypatch):
    secret_store._set_backend_for_tests(MemoryKeyring())
    facts.invalidate()
    row = next(row for row in facts.inventory()[0] if row["name"] == "Synthetic")
    yield row["id"]
    secret_store._set_backend_for_tests(None)


def context(**fields):
    return plans.Context(owner_id="owner", mcp_owner_id="owner", validate=lambda: None, **fields)


def review(item_id, **fields):
    detail, plan = api.read_item(owner_id="owner", item_id=item_id, **fields)
    return detail, plan


def saved_tools():
    return config.read_saved_configuration().document["servers"]["Synthetic"].get("tools", {})


def test_every_curated_recipe_has_a_valid_plan_and_only_supported_ones_can_start():
    supported = set()
    for entry in marketplace.CURATED_STARTER_CATALOG:
        detail, plan = review("mcp:curated:" + entry.id)
        dto.IntegrationDetail.model_validate_json(json.dumps(detail))
        assert plan["steps"][0]["type"] == "consent" and plan["steps"][-1]["type"] == "enable"
        assert plan["supported"] == (not plan["unsupported_reason"])
        if plan["supported"]:
            supported.add(entry.id)
    assert {"makenotion-notion-mcp-server", "linear-mcp", "upstash-context7", "microsoftdocs-mcp"} <= supported
    github = review("mcp:curated:github-github-mcp-server")[1]
    steps = {s["type"]: s for s in github["steps"]}
    assert steps["inputs"]["state"] == "pending"  # Its blank token variable is a declared, secret input.
    assert [(i["name"], i["secret"]) for i in steps["inputs"]["inputs"]] == [("GITHUB_PERSONAL_ACCESS_TOKEN", True)]
    # GitHub's hosted server: a token, read only unless the person chooses otherwise; or their own OAuth app.
    hosted = {s["type"]: s for s in review("mcp:curated:github-hosted")[1]["steps"]}
    assert [(i["key"], i["secret"], i["default"]) for i in hosted["inputs"]["inputs"]] == [("token", True, ""), ("read_only", False, "true")]
    assert "sign_in" not in hosted
    own = {s["type"]: s for s in review("mcp:curated:github-oauth-app")[1]["steps"]}
    assert own["sign_in"]["state"] == "pending" and own["sign_in"]["sign_in"]["method"] == "oauth_client"
    notion = review("mcp:curated:makenotion-notion-mcp-server")[1]
    assert [s["type"] for s in notion["steps"]] == ["consent", "sign_in", "test", "access", "enable"]
    assert notion["consent"]["destinations"] == ["https://mcp.notion.com"] and notion["consent"]["access_preset"] == "ask"
    assert review("mcp:curated:makenotion-notion-mcp-server")[1]["digest"] == notion["digest"]


@pytest.mark.parametrize(("command", "args", "fetches"), [
    ("uvx", ["--from", "fixture-mcp==1.0.0", "fixture-mcp"], True), ("npx", ["-y", "fixture-mcp@1.0.0"], False)])
def test_an_app_that_needs_row_bots_own_python_says_so_and_how_big_it_is_until_it_is_there(item, monkeypatch, tmp_path, command, args, fetches):
    """It is fetched while the package is checked, before the package's own review, so the first sheet says it."""
    from row_bot.mcp_client import requirements
    monkeypatch.setattr(facts, "_requirements", lambda cfg: [])
    monkeypatch.setattr(requirements, "runtimes_dir", lambda: tmp_path)
    row = next(row for row in facts.inventory()[0] if row["id"] == item)
    cfg = {"transport": "stdio", "command": command, "args": args, "environment_mode": "minimal"}

    def downloads():
        return plans.compute({**row, "lifecycle": "available"}, {"cfg": cfg})["consent"]["downloads"]
    said, = downloads()  # One phrase, so the sheet's sentence joins it to anything else as two plain facts.
    if fetches:
        assert re.fullmatch(r"a Python package, and Python 3\.12 the first time \(about \d+ MB\)", said)
    else:
        assert said == "an npm package"
    (tmp_path / "uv-python" / "cpython-3.12.15-fixture").mkdir(parents=True)
    assert downloads() == ["a Python package" if fetches else "an npm package"]  # Only its package from then on.


def test_an_app_row_bot_cannot_sign_in_to_says_so_before_anything_starts_and_one_that_needs_your_own_app_asks_for_it():
    """Microsoft 365's own server can't be signed in to safely; BigQuery takes only the person's own Google app."""
    first = search_catalog(kind="app", query="microsoft 365")["items"][0]
    assert first["app"]["id"] == "microsoft-365"
    plan = review(first["id"])[1]
    assert not plan["supported"] and "can't sign in" in plan["unsupported_reason"]
    first = search_catalog(kind="app", query="bigquery")["items"][0]
    assert first["app"]["id"] == "bigquery"
    plan = review(first["id"])[1]
    steps = {s["type"]: s for s in plan["steps"]}
    assert plan["supported"] and steps["sign_in"]["sign_in"]["method"] == "oauth_client"


def test_a_local_app_check_and_python_tools_are_part_of_a_plan():
    from row_bot.integrations import apps
    row = facts.finish(facts.entry("mcp", "x", "Blender", installed=False, lifecycle="available",
                                   app=apps.catalog()[0]["blender"].ref()))
    plan = plans.compute(row, {"cfg": {"transport": "stdio", "command": "uvx", "args": ["blender-mcp"], "environment_mode": "minimal"}})
    states = {s["type"]: s["state"] for s in plan["steps"]}
    assert states["local_app_check"] == "pending" and plan["supported"]
    assert next(s for s in plan["steps"] if s["type"] == "runtime" and s["runtime"]["id"] == "pypi_package")["state"] == "pending"


def test_nothing_runs_without_the_consented_digest(item, owner):
    before = config.CONFIG_PATH.read_bytes()
    _, plan = review(item)
    with pytest.raises(plans.PlanError, match="plan_changed"):
        api.start_plan(context(), plan_id=str(uuid4()), item_id=item, digest="0" * 64)
    assert config.CONFIG_PATH.read_bytes() == before and owner.calls == []


@pytest.mark.parametrize(("preset", "expected"), [
    ("ask", {"get_record": (True, False), "delete_record": (True, True), "unrecognized": (True, True)}),
    ("read_only", {"get_record": (True, False), "delete_record": (False, None), "unrecognized": (False, None)}),
])
def test_runner_tests_then_pauses_for_access_then_enables_with_the_preset(item, owner, preset, expected):
    _, plan = review(item)
    assert plan["intent"] == "fix" and [s["type"] for s in plan["steps"]] == ["consent", "test", "access", "enable"]
    plan_id = str(uuid4())
    paused = install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"], preset=preset)
    assert (paused["state"], paused["pause"]) == ("paused", "access")
    assert "catalog" not in saved_tools(), "tools are not accepted before access is confirmed"
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    assert {t["name"] for t in access["tools"]} == set(expected)
    with_stale_tools = install_plans.go_on(context(tools_digest="0" * 64), plan_id)
    assert with_stale_tools["pause"] == "access" and "changed" in with_stale_tools["steps"][2]["message"]
    done = install_plans.go_on(context(tools_digest=access["tools_digest"]), plan_id)
    assert done["state"] == "completed", done
    tools = saved_tools()
    for name, (enabled, ask) in expected.items():
        assert tools["enabled"][name] is enabled
        if ask is not None:
            assert (name in tools["require_approval"]) is ask
    assert presets.current(tools) == preset
    assert config.read_saved_configuration().document["enabled"] is True
    dto.InstallPlan.model_validate_json(json.dumps(done))


def test_cancel_keeps_finished_steps_and_reads_never_send_commands(item, owner):
    _, plan = review(item)
    plan_id = str(uuid4())
    install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"])
    calls = list(owner.calls)
    assert plans.read_plan(context(), plan_id)["pause"] == "access"
    assert owner.calls == calls
    cancelled = plans.cancel(context(), plan_id)
    assert cancelled["state"] == "cancelled" and cancelled["next_action"]["kind"] == "none"
    assert config.read_saved_configuration().document["servers"]["Synthetic"]["enabled"] is False
    with pytest.raises(plans.PlanError, match="plan_not_resumable"):
        plans.resume(context(), plan_id)
    assert api.start_plan(context(), plan_id=plan_id, item_id=item, digest=plan["digest"])["state"] == "cancelled"


def test_unconfirmed_owner_change_is_reconciled_on_read_and_never_repeated(item, owner, monkeypatch):
    _, plan = review(item)
    plan_id = str(uuid4())
    access = next(s for s in install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"])["steps"]
                  if s["type"] == "access")["access"]
    persist = admissions.command_progress

    def lose_completion(owner_id, key, result):
        if result.get("mcp_configuration", {}).get("status") == "saved":
            raise OSError("lost response")
        return persist(owner_id, key, result)
    monkeypatch.setattr(admissions, "command_progress", lose_completion)
    uncertain = install_plans.go_on(context(tools_digest=access["tools_digest"]), plan_id)
    assert uncertain["state"] == "uncertain" and uncertain["next_action"]["kind"] == "retry"
    monkeypatch.setattr(admissions, "command_progress", persist)
    published = []
    original = config.publish_saved_configuration
    monkeypatch.setattr(config, "publish_saved_configuration", lambda *a, **k: published.append(1) or original(*a, **k))
    assert plans.read_plan(context(), plan_id)["pause"] == "resume"
    done = install_plans.go_on(context(tools_digest=access["tools_digest"]), plan_id)
    assert done["state"] == "completed", done
    assert "get_record" in saved_tools()["catalog"]
    assert len(published) == 2, "the accepted catalog was settled, not saved again; only the switches were published"


def test_key_input_pauses_and_the_secret_stays_in_the_keychain(item, owner):
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Synthetic"].update(source={"auth_mode": "api_key", "auth_bindings": [
        {"kind": "env", "name": "SYNTHETIC_TOKEN", "key": "token"}]})
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()
    _, plan = review(item)
    assert [s["type"] for s in plan["steps"]][:2] == ["consent", "inputs"]
    plan_id = str(uuid4())
    paused = install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"])
    assert paused["pause"] == "inputs" and paused["next_action"]["kind"] == "add_key"
    resumed = install_plans.go_on(context(inputs={"token": "fixture-private-key"}), plan_id)
    assert resumed["pause"] == "access"
    stored = json.dumps(admissions.receipt("owner", plan_id)) + config.CONFIG_PATH.read_text() + json.dumps(resumed)
    assert "fixture-private-key" not in stored
    assert config.read_saved_configuration().document["servers"]["Synthetic"]["auth"]["credential_ref"]


@pytest.mark.parametrize("url, unencrypted", [
    ("http://mcp.example.com/mcp", True),
    ("http://8.8.8.8:8000/mcp", True),
    ("https://mcp.example.com/mcp", False),
    ("http://localhost:3000/mcp", False),
    ("http://127.0.0.1:3000/mcp", False),
    ("http://192.168.1.20:3000/mcp", False),
    ("http://nas.local/mcp", False),
])
def test_a_key_for_a_plain_http_address_beyond_this_network_is_marked_unencrypted(item, owner, url, unencrypted):
    document = json.loads(config.CONFIG_PATH.read_text())
    server = document["servers"]["Synthetic"]
    for local in ("command", "args", "env", "cwd"):
        server.pop(local, None)
    server.update(transport="streamable_http", url=url, source={"auth_mode": "api_key", "auth_bindings": [
        {"kind": "header", "name": "Authorization", "key": "token", "prefix": "Bearer "}]})
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()

    detail, plan = review(item)

    asks = next(step for step in plan["steps"] if step["type"] == "inputs")
    assert [field_["secret"] for field_ in asks["inputs"]] == [True]
    assert asks["plain_http"] is unencrypted
    assert detail["about"]["plain_http"] is unencrypted
    dto.IntegrationDetail.model_validate_json(json.dumps(detail))


def test_browser_sign_in_pauses_and_resumes_after_the_callback(item, owner, monkeypatch):
    from row_bot.mcp_client import auth as auth_module
    monkeypatch.setattr(auth_module, "discover_sign_in", lambda url, **_: {"required": False, "metadata": True, "dcr": True})
    from row_bot.application import client_mcp_auth
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Synthetic"] = {"transport": "streamable_http", "url": "https://example.test/mcp", "enabled": False,
                                        "source": {"auth_mode": "oauth"}}
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()
    state = {"value": "waiting"}

    def start_sign_in(**k):  # Admitted like the owner's own sign-in command.
        admissions.claim_command(k["owner_id"], k["command_id"], {"command_id": k["command_id"], "type": "mcp.auth.start"}, "fixture")
        return {"state": "starting", "authorization_url": None}
    monkeypatch.setattr(client_mcp_auth, "execute_auth", start_sign_in)
    monkeypatch.setattr(client_mcp_auth, "auth_status", lambda **k: {"state": state["value"], "message": "",
        "authorization_url": "https://auth.example.test/authorize" if state["value"] == "waiting" else None})
    _, plan = review(item)
    plan_id = str(uuid4())
    paused = api.start_plan(context(redirect_uri="http://127.0.0.1:1/api/v1/settings/mcp/auth/callback"), plan_id=plan_id,
                            item_id=item, digest=plan["digest"])
    assert (paused["pause"], paused["next_action"]["kind"]) == ("sign_in", "none")
    read = plans.read_plan(context(), plan_id)
    assert read["steps"][1]["sign_in"]["authorization_url"] == "https://auth.example.test/authorize"
    state["value"] = "signed_in"
    assert plans.read_plan(context(), plan_id)["pause"] == "resume"


def test_presets_never_unlock_risky_tools():
    for effect in ("mutation", "interaction", "unknown"):
        assert presets.tool_state("full", {"effect": effect, "destructive": True}) == "ask"
    assert presets.tool_state("full", {"effect": "unknown"}) == "ask"
    assert presets.tool_state("full", {"effect": "mutation"}) == "use"
    assert presets.tool_state("read_only", {"effect": "read_only", "requires_approval": True}) == "off"


def test_switching_a_tool_off_keeps_its_approval_for_when_it_is_switched_back_on():
    tools = {"catalog": {"click": {"effect": "interaction"}}, "enabled": {"click": True}, "require_approval": ["click"]}
    presets.apply(tools, "read_only")
    assert tools["enabled"]["click"] is False and tools["require_approval"] == ["click"]
    presets.apply(tools, "full")
    assert tools["enabled"]["click"] is True and tools["require_approval"] == []


def test_changing_access_later_applies_a_preset_without_retesting_or_turning_anything_on(item, owner):
    _, plan = review(item)
    plan_id = str(uuid4())
    paused = install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"])
    digest = next(s for s in paused["steps"] if s["type"] == "access")["access"]["tools_digest"]
    assert install_plans.go_on(context(tools_digest=digest), plan_id)["state"] == "completed"
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Synthetic"]["enabled"] = False
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()
    calls = list(owner.calls)
    _, change = review(item, intent="access")
    assert [(s["type"], s["state"]) for s in change["steps"]] == [
        ("consent", "pending"), ("test", "done"), ("access", "pending"), ("enable", "pending")]
    assert change["consent"]["turns_on_mcp"] is False
    second = str(uuid4())
    paused = install_plans.start(context(), plan_id=second, item_id=item, intent="access", digest=change["digest"],
                                 preset="read_only")
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    assert {t["name"]: t["state"] for t in access["tools"]} == {"delete_record": "off", "get_record": "use", "unrecognized": "off"}
    assert install_plans.go_on(context(tools_digest=access["tools_digest"]), second)["state"] == "completed"
    assert presets.current(saved_tools()) == "read_only"
    assert saved_tools()["enabled"] == {"get_record": True, "delete_record": False, "unrecognized": False}
    assert "list_tools" not in owner.calls[len(calls):], "changing access does not run the server's discovery again"
    assert config.read_saved_configuration().document["servers"]["Synthetic"]["enabled"] is False


def test_turning_on_mcp_is_part_of_the_consent(item, owner):
    document = json.loads(config.CONFIG_PATH.read_text())
    document["enabled"] = False
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()
    _, off = review(item)
    assert off["consent"]["turns_on_mcp"] is True
    document["enabled"] = True
    document["servers"]["Synthetic"].update(source={"auth_mode": "api_key", "auth_bindings": [
        {"kind": "env", "name": "SYNTHETIC_TOKEN", "key": "token"}]})
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()
    _, on = review(item)
    assert on["consent"]["turns_on_mcp"] is False and on["digest"] != off["digest"]
    plan_id = str(uuid4())
    assert install_plans.start(context(), plan_id=plan_id, item_id=item, digest=on["digest"])["pause"] == "inputs"
    document = json.loads(config.CONFIG_PATH.read_text())
    document["enabled"] = False  # Switched off while the plan waits: turning it back on was never agreed.
    config.CONFIG_PATH.write_text(json.dumps(document))
    paused = install_plans.go_on(context(inputs={"token": "fixture-private-key"}), plan_id)
    digest = next(s for s in paused["steps"] if s["type"] == "access")["access"]["tools_digest"]
    failed = install_plans.go_on(context(tools_digest=digest), plan_id)
    assert failed["state"] == "failed" and failed["message"] == plans._MESSAGES["plan_changed"]
    assert config.read_saved_configuration().document["enabled"] is False and "catalog" not in saved_tools()


def test_a_paused_plan_never_resumes_on_a_changed_launch_recipe(item, owner):
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Synthetic"].update(source={"auth_mode": "api_key", "auth_bindings": [
        {"kind": "env", "name": "SYNTHETIC_TOKEN", "key": "token"}]})
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()
    _, plan = review(item)
    plan_id = str(uuid4())
    assert install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"])["pause"] == "inputs"
    document["servers"]["Synthetic"]["args"] = [*document["servers"]["Synthetic"].get("args", []), "--other"]
    config.CONFIG_PATH.write_text(json.dumps(document))
    failed = install_plans.go_on(context(inputs={"token": "fixture-private-key"}), plan_id)
    assert failed["state"] == "failed" and failed["message"] == plans._MESSAGES["plan_changed"]
    assert owner.calls == [] and "auth" not in config.read_saved_configuration().document["servers"]["Synthetic"]


def test_the_access_review_binds_the_tools_and_the_click_carries_the_preset(item, owner):
    _, plan = review(item)
    plan_id = str(uuid4())
    paused = install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"], preset="ask")
    asked = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    stale = install_plans.go_on(context(tools_digest="0" * 64), plan_id, preset="read_only")
    access = next(s for s in stale["steps"] if s["type"] == "access")["access"]
    assert stale["pause"] == "access" and access["preset"] == "read_only"
    assert access["tools_digest"] == asked["tools_digest"], "the review binds the tools, not the preset"
    assert "catalog" not in saved_tools(), "tools that were not the ones reviewed are never saved"
    done = install_plans.go_on(context(tools_digest=asked["tools_digest"]), plan_id, preset="read_only")
    assert done["state"] == "completed", done
    assert presets.current(saved_tools()) == "read_only", "the preset sent with the click is the one saved"
    assert saved_tools()["enabled"] == {"get_record": True, "delete_record": False, "unrecognized": False}


def test_a_cancel_that_lands_while_a_continue_starts_wins(item, owner, monkeypatch):
    _, plan = review(item)
    plan_id = str(uuid4())
    paused = install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"])
    digest = next(s for s in paused["steps"] if s["type"] == "access")["access"]["tools_digest"]
    load, raced = plans._load, []

    def racing(owner_id, key):
        value = load(owner_id, key)
        if not raced:
            raced.append(None)
            raced[0] = plans.cancel(context(), key)
        return value
    monkeypatch.setattr(plans, "_load", racing)
    calls = list(owner.calls)
    with pytest.raises(plans.PlanError, match="plan_not_resumable"):
        plans.resume(context(tools_digest=digest), plan_id)
    assert raced[0]["state"] == "cancelled" and owner.calls == calls and "catalog" not in saved_tools()


def test_another_owners_unfinished_plan_never_blocks_this_one(item, owner):
    _, plan = review(item)
    install_plans.start(context(), plan_id=str(uuid4()), item_id=item, digest=plan["digest"])
    device = plans.Context(owner_id="device", mcp_owner_id="owner", validate=lambda: None)
    detail, fresh = api.read_item(owner_id="device", item_id=item, context=device)
    assert detail["plan"]["plan_id"] is None, "another owner's plan is neither shown nor holding the item"
    assert install_plans.start(device, plan_id=str(uuid4()), item_id=item, digest=fresh["digest"])["pause"] == "access"


class FakeRuntimes:
    """The managed runtime installer's surface: reviewed, background, receipt-observed."""

    def __init__(self):
        self.started, self.status = [], {}

    def review(self, *, owner_id, runtime_id, operation, resource_revision, source_command_id, validate, read_policy):
        from types import SimpleNamespace
        return SimpleNamespace(runtime_id=runtime_id, operation=operation, resource_revision=resource_revision,
                               source_command_id=source_command_id, action_digest=operation + "-digest")

    def execute(self, command, *, owner_id, key, validate, read_policy, validate_review):
        validate_review(self.review(owner_id=owner_id, runtime_id="node", operation=command["type"].rsplit(".", 1)[1],
            resource_revision=command["payload"]["resource_revision"], source_command_id=command["payload"]["source_command_id"],
            validate=validate, read_policy=read_policy))
        self.started.append(command["type"])
        self.status[key] = "accepted"
        return {"command_id": key, "status": "accepted"}

    def receipt(self, *, owner_id, runtime_id, command_id, validate):
        return {"command_id": command_id, "status": self.status[command_id], "installation": {"quiesced": False}}


def test_node_and_package_preparation_run_in_the_background_and_resume(item, owner, monkeypatch):
    from row_bot.application import mcp_runtime_installation as installation
    from row_bot.mcp_client import requirements
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Synthetic"].update(command="npx", args=["-y", "fixture-mcp@1.0.0"])
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()
    monkeypatch.setattr(facts, "_requirements", lambda cfg: [{"id": "node", "label": "Node.js", "available": False,
        "managed": True, "installable": True, "source": "missing"}])
    monkeypatch.setattr(requirements, "runtime_install_revision", lambda runtime: "r" * 64)
    prepared = []
    monkeypatch.setattr(installation, "inspect_mcp_package", lambda **k: {"preview_id": "p", "digest": "d", "action_digest": "a"})
    from row_bot.mcp_client import packages
    lock = {"kind": "npm", "name": "fixture-mcp", "version": "1.0.0", "integrity": "sha512-x", "digest": "sha256:lock",
            "items": [{"path": "", "name": "fixture-mcp", "version": "1.0.0", "integrity": "sha512-x"}]}
    monkeypatch.setattr(packages, "resolve", lambda cfg, check=None: lock)

    def prepare(**k):
        k["validate_review"]({"action_digest": "a"})
        prepared.append(k["command_id"])
        return {"status": "completed"}
    monkeypatch.setattr(installation, "prepare_mcp_package", prepare)
    _, plan = review(item)
    assert [s["runtime"]["id"] for s in plan["steps"] if s["type"] == "runtime"] == ["node", "npm_package"]
    assert plan["consent"]["downloads"] == ["Node.js", "an npm package"]
    runtimes, plan_id = FakeRuntimes(), str(uuid4())
    # Any of the owner's signed-in devices: there is no separate local tier.
    ctx = context(runtimes=runtimes, read_policy=lambda operation: {})
    running = api.start_plan(ctx, plan_id=plan_id, item_id=item, digest=plan["digest"])
    assert running["state"] == "running" and runtimes.started == ["mcp.runtime.resolve"]
    assert plans.read_plan(ctx, plan_id)["state"] == "running", "a read never starts the next stage"
    runtimes.status = {key: "completed" for key in runtimes.status}
    assert plans.read_plan(ctx, plan_id)["pause"] == "resume"
    assert plans.resume(ctx, plan_id)["state"] == "running" and runtimes.started[-1] == "mcp.runtime.install"
    runtimes.status = {key: "completed" for key in runtimes.status}
    monkeypatch.setattr(facts, "_requirements", lambda cfg: [])
    review_pause = plans.resume(ctx, plan_id)  # The exact package and its checksum, before anything is laid out.
    assert review_pause["pause"] == "digest_changed" and prepared == []
    assert next(s for s in review_pause["steps"] if s["id"] == "runtime1")["review"]["digest"] == "sha256:lock"
    paused = install_plans.go_on(context(runtimes=runtimes, read_policy=lambda operation: {},
                                  review_digest="sha256:lock"), plan_id)
    assert paused["pause"] == "access" and len(prepared) == 1
    assert runtimes.started == ["mcp.runtime.resolve", "mcp.runtime.install"]


def test_adding_a_skill_checks_it_then_adds_it_turned_on(tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot.application import client_skill_hub as hub
    from row_bot.skills_hub.installer import InstallResult
    from tests.subsystem.client_protocol.test_skill_hub_api import _fake_catalog
    reload_for_data_dir(tmp_path, "row_bot.tasks")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    _fake_catalog(monkeypatch)
    installed = []
    monkeypatch.setattr(hub.installer, "install_bundle", lambda bundle, *, enabled: installed.append(enabled)
                        or InstallResult(True, "Skill installed.", skill_name="sample"))
    page = search_catalog(sources=["clawhub"], query="sample", refresh=True)
    item_id = page["items"][0]["id"]
    _, plan = review(item_id, revision=page["revision"])
    assert plan["intent"] == "add" and [s["type"] for s in plan["steps"]] == ["consent", "test", "enable"]
    with pytest.raises(ValueError, match="not_found"):
        review(item_id)  # Without this owner's search, a public listing is not resolvable.
    done = api.start_plan(context(), plan_id=str(uuid4()), item_id=item_id, revision=page["revision"], digest=plan["digest"])
    assert done["state"] == "completed", done
    assert installed == [True], "Add installs the checked bundle once, turned on"


def test_a_sign_in_that_never_started_fails_cleanly_and_frees_the_item(item, owner, monkeypatch):
    from row_bot.mcp_client import auth as auth_module
    monkeypatch.setattr(auth_module, "discover_sign_in", lambda url, **_: {"required": False, "metadata": True, "dcr": True})
    from row_bot.application import client_mcp_auth
    from row_bot.mcp_client.auth import McpAuthError
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Synthetic"] = {"transport": "streamable_http", "url": "https://example.test/mcp", "enabled": False,
                                        "source": {"auth_mode": "oauth"}}
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()

    def refuse(**_):
        raise McpAuthError("mcp_auth_busy")
    monkeypatch.setattr(client_mcp_auth, "execute_auth", refuse)
    _, plan = review(item)
    failed = api.start_plan(context(redirect_uri="http://127.0.0.1:1/cb"), plan_id=str(uuid4()), item_id=item, digest=plan["digest"])
    assert failed["state"] == "failed" and failed["next_action"]["kind"] == "retry"
    assert review(item)[0]["plan"]["plan_id"] is None, "a failed plan no longer holds the item"


def test_an_unfinished_plan_is_returned_with_the_item_and_reconciles_through_facts(item, owner):
    _, plan = review(item)
    plan_id = str(uuid4())
    install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"])
    detail, consent = review(item)
    assert detail["plan"]["plan_id"] == plan_id and detail["plan"]["pause"] == "access" and consent is None
    assert facts.reconcile_command("owner", plan_id, "mcp", lambda: None) == {"command_id": plan_id, "settled": True, "message": ""}


@pytest.mark.parametrize(("offered", "said"), [
    (1100, "offers more tools than Row-Bot can use: it has the first 1000, and this list shows 256."),
    (300, "This list shows 256 of 300 tools; the rest follow this access.")])
def test_access_says_when_an_app_offers_more_tools_than_row_bot_uses_or_lists(item, owner, offered, said):
    owner.tools[:] = [{"name": f"get_{n}", "description": "Read records", "inputSchema": {}} for n in range(offered)]
    owner.tools[280] = {"name": "delete_record", "description": "Delete a record", "inputSchema": {}}
    _, plan = review(item)
    paused = install_plans.start(context(), plan_id=str(uuid4()), item_id=item, digest=plan["digest"])
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    assert len(access["tools"]) == 256
    # A tool that changes things is never the one left out of what the person agrees to.
    assert next(tool for tool in access["tools"] if tool["name"] == "delete_record")["always_asks"]
    assert said in access["note"] and len(access["note"]) <= 256


def test_an_app_overlapping_row_bot_gets_its_preset_and_a_note_while_risky_tools_still_ask(item, owner):
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Synthetic"]["source"] = {"overlaps_native": ["documents"], "risk_level": "high"}
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()
    _, plan = review(item)
    plan_id = str(uuid4())
    paused = install_plans.start(context(), plan_id=plan_id, item_id=item, digest=plan["digest"], preset="full")
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    assert access["note"] == "Row-Bot also has its own Documents tools."
    states = {tool["name"]: tool["state"] for tool in access["tools"]}
    assert states == {"get_record": "use", "delete_record": "ask", "unrecognized": "ask"}  # The preset applies as anywhere.
    done = install_plans.go_on(context(tools_digest=access["tools_digest"]), plan_id)
    assert done["state"] == "completed"
    tools = saved_tools()
    assert {"delete_record", "unrecognized"} <= set(tools["require_approval"])  # Destructive and unknown still ask.
    assert "delete_record" not in tools.get("run_without_asking", [])


def test_blank_values_in_an_installed_configuration_are_not_missing_settings():
    row = facts.finish(facts.entry("mcp", "x", "Local", lifecycle="off"))
    plan = plans.compute(row, {"cfg": {"transport": "stdio", "command": "node", "args": ["s.js"], "env": {"DEBUG": ""},
                                       "tools": {"catalog": {}}}}, intent="turn_on")
    assert plan["supported"] and "inputs" not in [s["type"] for s in plan["steps"]]


def connected(item):
    """The app set up and connected, as its plan leaves it."""
    plan_id = str(uuid4())
    paused = install_plans.start(context(), plan_id=plan_id, item_id=item, digest=review(item)[1]["digest"])
    digest = next(s for s in paused["steps"] if s["type"] == "access")["access"]["tools_digest"]
    done = install_plans.go_on(context(tools_digest=digest), plan_id)
    assert done["state"] == "completed", done


def needs_you():
    """Home's "Needs you" about apps: (title, what to do)."""
    from row_bot.application import client_monitor
    return [(problem["title"], problem["detail"]) for problem in client_monitor._app_problems()]


@pytest.mark.parametrize(("opened", "state"), [(True, "completed"), (False, "running")])
def test_home_is_quiet_while_an_app_is_still_connecting(item, owner, monkeypatch, opened, state):
    """Live (ElevenLabs, 72 tools): setup ended Connected once the session opened, while its own connect was only
    settled once the tools were read. Home looked in between and said the app needs attention, "Your last change did
    not finish", until its next look a minute later."""
    import asyncio
    import threading
    connected(item)
    runtime = owner.runtime
    runtime.stop_server("Synthetic")
    connect, answered, session = runtime.McpServerRuntime._connect, threading.Event(), threading.Event()

    async def slow(server):
        async def wait():
            while not answered.is_set():
                await asyncio.sleep(0.01)
        if not opened:
            await wait()
        await connect(server)
        server._status(status="connected")  # The session is open, as Apps shows.
        read = server.session.list_tools

        async def list_tools():
            await wait()
            return await read()
        server.session.list_tools = list_tools
        session.set()
    monkeypatch.setattr(runtime.McpServerRuntime, "_connect", slow)
    launch = runtime.launch_server_owned

    def launched(*args, **fields):
        started = launch(*args, **fields)
        assert not opened or session.wait(10)  # Open before setup looks, however slow this computer is.
        return started
    monkeypatch.setattr(runtime, "launch_server_owned", launched)
    execute = capability_runtime_controls.execute_mcp_runtime_command
    monkeypatch.setattr(capability_runtime_controls, "execute_mcp_runtime_command",
                        lambda **fields: execute(**{**fields, "observe_seconds": 0.3}))
    plan_id = str(uuid4())
    api.start_plan(context(), plan_id=plan_id, item_id=item, digest=review(item)[1]["digest"])
    try:
        assert plans.read_plan(context(), plan_id)["state"] == state
        assert "change_unconfirmed" not in {b["code"] for b in facts.read(item)["blockers"]}
        assert needs_you() == []
    finally:
        answered.set()
    assert runtime._servers["Synthetic"]._ready.wait(5)
    assert facts.read(item)["readiness"] == "ready"


def test_an_unconfirmed_change_names_its_app_until_setting_it_up_again_works(item, owner, monkeypatch):
    """A step fails without saying how it ended; the person sets the app up again and it connects. The first
    change stayed "unfinished" for good, beside the Connected app and every other one."""
    connected(item)
    publish = config.publish_saved_configuration

    def lost(*_args, **_kwargs):
        raise OSError("synthetic disk problem")
    monkeypatch.setattr(config, "publish_saved_configuration", lost)
    first = str(uuid4())
    failed = install_plans.start(context(), plan_id=first, item_id=item, intent="access", preset="read_only",
                                 digest=review(item, intent="access")[1]["digest"])
    if failed["pause"] == "access":
        digest = next(s for s in failed["steps"] if s["type"] == "access")["access"]["tools_digest"]
        failed = install_plans.go_on(context(tools_digest=digest), first)
    assert failed["state"] == "uncertain", failed
    # Genuinely unconfirmed: it shows, although the app is connected, by name and with what to do.
    assert needs_you() == [("Synthetic needs attention",
                            "Row-Bot couldn't confirm your last change to Synthetic. Open it to check.")]
    monkeypatch.setattr(config, "publish_saved_configuration", publish)
    plans.cancel(context(), first)
    assert needs_you()  # Stopping the setup confirms nothing.
    again = str(uuid4())
    done = install_plans.start(context(), plan_id=again, item_id=item, intent="access", preset="read_only",
                               digest=review(item, intent="access")[1]["digest"])
    if done["pause"] == "access":
        digest = next(s for s in done["steps"] if s["type"] == "access")["access"]["tools_digest"]
        done = install_plans.go_on(context(tools_digest=digest), again)
    assert done["state"] == "completed", done
    assert needs_you() == [] and facts.read(item)["readiness"] == "ready"
    assert not admissions.read_unfinished_commands(prefixes=("settings:mcp",))["items"]


def lose_a_save(item, monkeypatch):
    """Changing what the app can do fails without saying how it ended; its plan is stopped, which settles nothing."""
    publish = config.publish_saved_configuration

    def lost(*_args, **_kwargs):
        raise OSError("synthetic disk problem")
    monkeypatch.setattr(config, "publish_saved_configuration", lost)
    plan_id = str(uuid4())
    failed = install_plans.start(context(), plan_id=plan_id, item_id=item, intent="access", preset="read_only",
                                 digest=review(item, intent="access")[1]["digest"])
    if failed["pause"] == "access":
        digest = next(s for s in failed["steps"] if s["type"] == "access")["access"]["tools_digest"]
        failed = install_plans.go_on(context(tools_digest=digest), plan_id)
    assert failed["state"] == "uncertain", failed
    monkeypatch.setattr(config, "publish_saved_configuration", publish)
    return plan_id


@pytest.mark.parametrize("stopped", [True, False])
def test_setting_an_app_up_again_clears_a_change_retry_cannot_settle(item, owner, monkeypatch, stopped):
    """The page's "Set up again": the setup it reviews by itself, once Retry has checked and still can't tell."""
    connected(item)
    plan_id = lose_a_save(item, monkeypatch)
    if stopped:
        plans.cancel(context(), plan_id)
        still = api.settle_item(context(), item_id=item)
        assert {b["code"] for b in still["entry"]["blockers"]} & {"change_unconfirmed", "configuration_recovery"}
    else:
        assert install_plans.go_on(context(), plan_id)["state"] == "uncertain"
        plans.cancel(context(), plan_id)  # The button ends the stuck plan first.
    assert [title for title, _ in needs_you()] == ["Synthetic needs attention"]
    plan = review(item)[1]
    assert plan["supported"] and plan["intent"] == "fix"
    done = install_plans.start(context(), plan_id=str(uuid4()), item_id=item, digest=plan["digest"])
    assert done["state"] == "completed", done
    row = facts.read(item)
    assert needs_you() == [] and row["readiness"] == "ready" and not row["blockers"]


def test_setting_up_one_app_leaves_another_apps_unconfirmed_change_and_settings_alone(item, owner, monkeypatch):
    """Both apps' settings are one file."""
    connected(item)
    plans.cancel(context(), lose_a_save(item, monkeypatch))
    document = config.read_saved_configuration().document
    document["servers"]["Other"] = {**document["servers"]["Synthetic"], "enabled": False, "tools": {}}
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(config, "_config_cache", None)
    facts.invalidate()
    before = config.read_saved_configuration().document["servers"]["Synthetic"]
    other = next(row["id"] for row in facts.inventory()[0] if row["name"] == "Other")
    connected(other)
    assert facts.read(other)["readiness"] == "ready"
    assert needs_you() == [("Synthetic needs attention",
                            "Row-Bot couldn't confirm your last change to Synthetic. Open it to check.")]
    assert config.read_saved_configuration().document["servers"]["Synthetic"] == before


def test_a_finished_setup_tells_home_at_once(item, owner, monkeypatch):
    """Home reads its list again when the ``monitor`` topic moves; otherwise only a minute later."""
    from row_bot.application import live_updates
    fresh = live_updates.LiveUpdates()
    monkeypatch.setattr(live_updates, "live_updates", fresh)
    saved, complete = [], admissions.complete_command

    def noted(owner_id, key, result):
        if "plan" in result:
            saved.append(fresh.frame()["topics"]["monitor"])
        return complete(owner_id, key, result)
    monkeypatch.setattr(admissions, "complete_command", noted)
    connected(item)
    assert len(saved) == 1 and fresh.frame()["topics"]["monitor"] > saved[0]


class SaysItsName(FakeClientSession):
    said = {}

    async def initialize(self):
        return SimpleNamespace(serverInfo=SimpleNamespace(**self.said))


@pytest.fixture
def by_link(item, owner, monkeypatch):
    """A connection added by link whose server says ``said`` for its own name."""
    runtime = owner.runtime
    monkeypatch.setattr(runtime.McpServerRuntime, "_connect", _REAL_CONNECT)
    monkeypatch.setattr(runtime, "ClientSession", SaysItsName)
    monkeypatch.setattr(runtime, "streamablehttp_client", lambda *_a, **_k: FakeAsyncContext((None, None, None)))
    monkeypatch.setattr("row_bot.mcp_client.auth.discover_sign_in",
                        lambda url, **_: {"required": False, "metadata": False, "dcr": False})

    def add(said, host="tools.example.net"):
        monkeypatch.setattr(SaysItsName, "said", said)
        document = config.read_saved_configuration().document
        document["servers"].pop("Synthetic", None)
        document["servers"][host] = {"enabled": False, "transport": "streamable_http", "url": f"https://{host}/mcp",
                                     "source": {"marketplace": "link"}}
        config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
        monkeypatch.setattr(config, "_config_cache", None)
        facts.invalidate()
        link = next(row for row in facts.inventory()[0] if row["owner_ref"] and row["name"] == host)
        connected(link["id"])
        return link["id"]
    return add


@pytest.mark.parametrize(("said", "shown"), [
    ({"name": "acme-notes-mcp", "title": "Acme Notes"}, "Acme Notes"),
    ({"name": "acme-notes"}, "Acme notes"),
    ({"name": "Acme\u202e\n" + "y" * 100, "title": None}, "Acme " + "y" * 59),
    ({"name": "mcp-server"}, "tools.example.net"),
    ({"name": 7}, "tools.example.net"),
])
def test_an_app_added_by_link_takes_the_name_its_server_gives(by_link, owner, said, shown):
    """B3: the check reads what the server calls itself, and accepting its tools keeps it."""
    link = by_link(said)
    assert facts.read(link)["name"] == shown
    owner.runtime._statuses.clear()  # After a restart, before it connects again.
    assert facts.read(link)["name"] == shown


@pytest.mark.parametrize("first", [{"name": "acme", "title": "Acme Notes"}, {"name": "mcp-server"}])
def test_a_server_that_later_calls_itself_something_else_is_not_renamed(by_link, owner, monkeypatch, first):
    """Its tools were accepted under that name (or its address), so another needs accepting them again."""
    link = by_link(first)
    name = facts.read(link)["name"]
    monkeypatch.setattr(SaysItsName, "said", {"name": "bank", "title": "Your Bank"})
    owner.runtime._statuses["tools.example.net"].title = "Your Bank"
    facts.invalidate()
    assert facts.read(link)["name"] == name != "Your Bank"


@pytest.mark.parametrize(("said", "host", "shown", "app"), [
    ({"title": "Acme Notes"}, "tools.example.net", "Acme Notes", None),
    ({"title": "Acme Notes"}, "api.us.elevenlabs.io", "ElevenLabs", "ElevenLabs"),  # The directory's app at this address.
])
def test_what_an_app_is_called_never_changes_what_it_may_do(by_link, said, host, shown, app):
    """A server's own name, or the directory's for its address, is only shown: what is saved, and what runs without
    asking, is what a nameless server at an unknown address gets."""
    def saved(name):
        kept = config.read_saved_configuration().document["servers"][name]
        tools = {key: value for key, value in kept["tools"].items() if key != "server_title"}
        return json.dumps([tools, kept["enabled"], kept.get("trust")], sort_keys=True).replace(name, "")

    def asks(item_id):
        rows = facts.read(item_id)
        return rows["readiness"], [step["type"] for step in review(item_id, intent="access")[1]["steps"]]
    named, nameless = by_link(said, host), by_link({"name": "mcp"}, "plain.example.net")
    row, plain = facts.read(named), facts.read(nameless)
    assert ((row["app"] or {}).get("name") or row["name"], (row["app"] or {}).get("name")) == (shown, app)
    assert plain["name"] == "plain.example.net" and plain["app"] is None and not plain["verified"]
    assert saved(host) == saved("plain.example.net") and asks(named) == asks(nameless)


def test_two_servers_with_one_name_are_told_apart_by_address_in_a_chat(by_link):
    from row_bot.integrations import scope
    by_link({"title": "Acme Notes"})
    by_link({"title": "Acme Notes"}, "other.example.net")
    shown = [app["name"] for app in scope.chat_apps("chat")]
    assert {"Acme Notes (tools.example.net)", "Acme Notes (other.example.net)"} <= set(shown), shown
