"""Common inventory and MCP credential authority, using only isolated fakes."""
# ruff: noqa: F811 -- shared isolated fixtures
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from row_bot import secret_store
from row_bot.application import client_integrations, client_mcp_auth
from row_bot.mcp_client import config
from tests.helpers.registry import search_catalog
from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401
from tests.subsystem.client_protocol.test_mcp_configuration_api import client_for
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = pytest.mark.platform


@pytest.fixture
def isolated(tmp_path, monkeypatch, reload_for_data_dir):
    reload_for_data_dir(tmp_path, "row_bot.tasks", "row_bot.mcp_client.config", "row_bot.plugins.state", "row_bot.skills")
    secret_store._set_backend_for_tests(MemoryKeyring())
    monkeypatch.setattr(client_mcp_auth, "_FLOWS", {})
    config.CONFIG_PATH.write_text(json.dumps({"version": 1, "enabled": False, "servers": {"Work": {
        "transport": "streamable_http", "url": "https://example.test/mcp", "enabled": False}}}))
    yield tmp_path
    secret_store._set_backend_for_tests(None)


def test_recommendations_are_passive_and_packages_are_inspected_only_after_consent_for_one_owner(isolated, monkeypatch):
    from row_bot.application.client_plugin_lifecycle import review_plugin_lifecycle
    from row_bot.mcp_client import marketplace
    from row_bot.plugins import hermes_catalog
    monkeypatch.setattr(marketplace, "_fetch_json", lambda *a, **k: pytest.fail("passive fetch"))
    monkeypatch.setattr(hermes_catalog, "_public_bytes", lambda *a, **k: pytest.fail("passive fetch"))
    inspect = hermes_catalog.inspect_package
    monkeypatch.setattr(hermes_catalog, "inspect_package", lambda **k: pytest.fail("inspected before consent"))

    def files():  # SQLite may create its read-lock sidecars even for reads.
        return {p: p.read_bytes() for p in isolated.rglob("*") if p.is_file() and not p.name.endswith((".db-shm", ".db-wal"))}
    before = files()
    page = search_catalog("local")
    assert {row["name"] for row in page["items"]} >= {"Notion MCP", "Linear MCP"}
    assert not any(row["name"] == "Local text tools" for row in page["items"])
    page = search_catalog("local", sources=["examples"])
    bundle = next(row for row in page["items"] if row["name"] == "Local text tools")
    _, plan = client_integrations.read_item(owner_id="local", item_id=bundle["id"], revision=page["revision"])
    # Added, then its own check and turned on (G33).
    assert plan["intent"] == "add" and [s["type"] for s in plan["steps"]] == ["consent", "test", "enable", "test", "enable"]
    assert before == files(), "searching and reviewing neither inspect nor write"
    # After consent the plan's check inspects the package for its own owner; another owner cannot use that review.
    inspected = inspect(owner_id="local", reference="bundled:local-text-tools")
    assert len(inspected["skills"]) == 2 and len(inspected["servers"]) == 1
    assert inspected["diagnostics"] == []
    with pytest.raises(ValueError, match="preview_expired"):
        review_plugin_lifecycle("install", inspected["plugin_id"], validate=lambda: None, owner_id="other",
                                preview_id=inspected["preview_id"])
    assert review_plugin_lifecycle("install", inspected["plugin_id"], validate=lambda: None, owner_id="local",
                                   preview_id=inspected["preview_id"])["plugin_id"] == inspected["plugin_id"]


def test_an_apps_card_reads_its_details_while_background_reads_wait(service, isolated):
    """The app's card in a chat, and its re-reads while it connects, are views: never behind a busy chat's reads."""
    from fastapi.testclient import TestClient
    from row_bot.api.v1.routes import create_client_platform_app
    from row_bot.api.v1.security import ClientSecurity, ProtocolError
    from tests.helpers.access import person_window

    security = ClientSecurity("fixture-instance", clock=lambda: 10)
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []},
                                     session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        handshake, headers = bootstrap(client)
        items = client.get("/api/v1/integrations/items", headers=headers).json()["items"]
        work = next(row for row in items if row["name"] == "Work")
        current = security._sessions[handshake["client_session_id"]]
        with pytest.raises(ProtocolError, match="rate_limited"):
            for _ in range(1000):
                security.rate(current, "query")
        detail = client.get("/api/v1/integrations/detail", params={"item_id": work["id"]}, headers=headers)
        assert detail.status_code == 200, detail.text


def test_inventory_http_auth_and_read_have_no_effects(service, isolated, monkeypatch):
    from row_bot.plugins import loader
    monkeypatch.setattr(loader, "load_plugins", lambda *a, **k: pytest.fail("inventory executed plugin"))
    before = {p: p.read_bytes() for p in isolated.rglob("*") if p.is_file()}
    with client_for(service) as client:
        assert client.get("/api/v1/integrations/items").status_code == 401
        _, headers = bootstrap(client)
        response = client.get("/api/v1/integrations/items", headers=headers)
        assert response.status_code == 200, response.text
        work = next(row for row in response.json()["items"] if row["name"] == "Work")
        assert client.get("/api/v1/integrations/detail", params={"item_id": work["id"]}).status_code == 401
        detail = client.get("/api/v1/integrations/detail", params={"item_id": work["id"]}, headers=headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["entry"]["id"] == work["id"] and detail.json()["plan"]["consent_token"] == ""
    # Bootstrap may create security state; integration reads never rewrite config.
    assert config.CONFIG_PATH.read_bytes() == before[config.CONFIG_PATH]


@pytest.mark.parametrize(("enabled", "global_enabled", "catalog", "runtime_status", "lifecycle", "readiness", "action"), [
    (False, False, None, None, "off", "needs_setup", "continue_setup"),
    (True, True, None, "connected", "installed", "needs_setup", "continue_setup"),
    (True, False, {}, "connected", "off", "ready", "turn_on"),
    (False, True, {}, "connected", "off", "ready", "turn_on"),
    (True, True, {}, "connected", "installed", "ready", "try"),
    (True, True, {}, "failed", "installed", "attention", "fix"),
    (False, True, {}, "failed", "off", "ready", "turn_on"),  # Turned off after it couldn't connect: off, not broken.
    (True, False, {}, "failed", "off", "ready", "turn_on"),
    (False, True, {}, "error", "off", "ready", "turn_on"),
    (False, True, None, "failed", "off", "attention", "fix"),  # Its setup never finished.
    (False, True, {}, "cleanup_incomplete", "off", "attention", "retry"),  # Something of it may still run.
    (True, True, {}, "disconnected", "installed", "needs_setup", "continue_setup"),
])
def test_mcp_inventory_readiness_requires_accepted_tools_and_active_policy(
        isolated, monkeypatch, enabled, global_enabled, catalog, runtime_status, lifecycle, readiness, action):
    from row_bot.mcp_client import runtime
    document = json.loads(config.CONFIG_PATH.read_text())
    document["enabled"] = global_enabled
    document["servers"]["Work"].update(enabled=enabled, tools={} if catalog is None else {"catalog": catalog})
    config.CONFIG_PATH.write_text(json.dumps(document))
    monkeypatch.setattr(runtime, "get_passive_server_statuses", lambda names: {"Work": {"status": runtime_status}})
    row = next(row for row in client_integrations.read_items(owner_id="local")["items"] if row["name"] == "Work")
    assert (row["lifecycle"], row["readiness"], row["next_action"]["kind"]) == (lifecycle, readiness, action)
    blocking = [b for b in row["blockers"] if b["severity"] == "blocking"]
    assert bool(blocking) == (readiness != "ready") and all(b["message"] for b in blocking)


def test_sign_in_callback_never_echoes_its_code(service, isolated):
    with client_for(service) as client:
        callback = client.get("/api/v1/settings/mcp/auth/callback?state=wrong&code=fixture-secret-code")
        assert callback.status_code == 400 and "fixture-secret-code" not in callback.text
        assert callback.headers["referrer-policy"] == "no-referrer"


def test_reviewed_package_uses_same_owner_across_http_plan_install_and_recovery(service, isolated, monkeypatch, reload_for_data_dir):
    from row_bot.integrations import plans
    from row_bot.plugins import loader
    from row_bot.runtime import admissions
    reload_for_data_dir(isolated, "row_bot.plugins.installer")
    # Turning it on loads it: here the load is said to work, without running the package.
    monkeypatch.setattr(loader, "refresh_plugin_runtime",
                        lambda *a, plugin_id=None, **k: [SimpleNamespace(plugin_id=plugin_id, success=True)])
    monkeypatch.setattr(plans, "_spawn", lambda work: work())  # The background run finishes before the response.
    with client_for(service) as client:
        _, headers = bootstrap(client)
        page = client.post("/api/v1/integrations/items/search", headers=headers, json={"sources": ["examples"]}).json()
        bundle = next(row for row in page["items"] if row["name"] == "Local text tools")
        review = client.post("/api/v1/integrations/plans/review", headers=headers,
                             json={"item_id": bundle["id"], "revision": page["revision"]})
        assert review.status_code == 200, review.text
        plan_id = str(uuid4())
        body = {"plan_id": plan_id, "item_id": bundle["id"], "revision": page["revision"], "digest": review.json()["digest"],
                "consent_token": review.json()["consent_token"]}
        # The package is inspected and installed by one owner: the install consumes that owner's own review.
        response = client.post("/api/v1/integrations/plans", headers={**headers, "Idempotency-Key": plan_id}, json=body)
        assert response.status_code == 200, response.text
        # What the package runs and may do is shown before anything is added; continuing agrees to exactly that.
        review = next(s for s in response.json()["steps"] if s["type"] == "test")["review"]
        assert response.json()["pause"] == "digest_changed" and "Asks to run programs on this computer." in review["lines"]
        response = client.post(f"/api/v1/integrations/plans/{plan_id}/continue", headers=headers,
                               json={"review_digest": review["digest"]})
        assert response.status_code == 200 and response.json()["state"] == "completed", response.text
        # Added, checked and turned on in the one plan (G33).
        assert [s["state"] for s in response.json()["steps"]] == ["done"] * 5
        assert next(s for s in response.json()["steps"] if s["type"] == "test")["message"] == "Found 2 skills and 1 connection."
        _, new_headers = bootstrap(client)
        receipt = "/api/v1/integrations/plans/" + plan_id
        assert client.get(receipt).status_code in {401, 403}
        settled = client.get(receipt, headers=new_headers)
        assert settled.status_code == 200 and settled.json()["state"] == "completed"
        installed = client.get("/api/v1/integrations/items", params={"kind": "plugin"}, headers=new_headers).json()["items"]
        package = next(row for row in installed if row["kind"] == "plugin")
        assert package["compatibility"] == "supported" and package["installed"]
        plugin_id = package["id"].removeprefix("plugin:")
        assert not admissions.read_unfinished_target_commands("settings:plugin:lifecycle:" + plugin_id)["items"]


@pytest.mark.parametrize(("address", "where"), [
    ("127.0.0.1", "on this computer"),  # The person's own window on the desktop.
    ("192.168.1.40", "on the computer Row-Bot runs on"),  # A phone reaching that desktop Row-Bot.
])
def test_a_package_review_says_where_row_bot_runs_from_the_browser_s_side(service, isolated, monkeypatch,
                                                                           reload_for_data_dir, address, where):
    """U7: what a package runs and may do is worded for the device reading the plan."""
    from fastapi.testclient import TestClient
    from row_bot.access.config import AccessConfig, DeploymentMode
    from row_bot.access.request_context import SessionIdentity
    from row_bot.api.v1.routes import create_client_platform_app
    from row_bot.integrations import plans
    from row_bot.plugins import loader
    reload_for_data_dir(isolated, "row_bot.plugins.installer")
    monkeypatch.delenv("ROW_BOT_HOSTED_BY", raising=False)
    monkeypatch.setattr(loader, "refresh_plugin_runtime", lambda *a, **k: None)
    monkeypatch.setattr(plans, "_spawn", lambda work: work())
    app = create_client_platform_app(service, access_config=AccessConfig(deployment_mode=DeploymentMode.DESKTOP),
                                     choices=lambda: {"models": [], "capabilities": []},
                                     session_authenticator=lambda scope, provenance: SessionIdentity("device", "session"))
    with TestClient(app, base_url="http://localhost", client=(address, 12345)) as client:
        _, headers = bootstrap(client)
        page = client.post("/api/v1/integrations/items/search", headers=headers, json={"sources": ["examples"]}).json()
        bundle = next(row for row in page["items"] if row["name"] == "Local text tools")
        review = client.post("/api/v1/integrations/plans/review", headers=headers,
                             json={"item_id": bundle["id"], "revision": page["revision"]})
        assert review.status_code == 200, review.text
        plan_id = str(uuid4())
        body = {"plan_id": plan_id, "item_id": bundle["id"], "revision": page["revision"], "digest": review.json()["digest"],
                "consent_token": review.json()["consent_token"]}
        response = client.post("/api/v1/integrations/plans", headers={**headers, "Idempotency-Key": plan_id}, json=body)
        assert response.status_code == 200, response.text
        lines = next(s for s in response.json()["steps"] if s["type"] == "test")["review"]["lines"]
        assert f"Asks to run programs {where}." in lines
        assert any(line.startswith("Runs ") and line.endswith(f" {where}.") for line in lines)
        if where != "on this computer":
            assert not any("this computer" in line for line in lines)


def test_mcp_publication_recovery_needs_a_session_and_does_not_resave(service, isolated, monkeypatch):
    from row_bot.runtime import admissions
    from tests.subsystem.client_protocol.test_mcp_configuration_api import review, send
    persist = admissions.command_progress
    def lose_completion(owner_id, key, result):
        if result.get("status") == "completed":
            raise OSError("lost response")
        return persist(owner_id, key, result)
    with client_for(service) as client:
        _, headers = bootstrap(client)
        command = review(client, headers)
        monkeypatch.setattr(admissions, "command_progress", lose_completion)
        failed = send(client, headers, command)
        assert failed.status_code >= 400, failed.text
        monkeypatch.setattr(admissions, "command_progress", persist)
        monkeypatch.setattr(config, "publish_saved_configuration", lambda *a, **k: pytest.fail("repeated publication"))
        url = "/api/v1/integrations/items?kind=mcp"
        assert client.get(url).status_code in {401, 403}
        assert admissions.read_unfinished_target_commands("settings:mcp")["items"], "a refused read settles nothing"
        result = client.get(url, headers=headers)
        assert result.status_code == 200, result.text
        assert all(b["code"] != "configuration_recovery" for row in result.json()["items"] for b in row["blockers"])
        assert not admissions.read_unfinished_target_commands("settings:mcp")["items"]
        receipt = client.get("/api/v1/commands/" + command["command_id"], headers=headers)
        assert receipt.json()["status"] == "completed"
        assert "private-value" not in result.text + receipt.text


@pytest.mark.parametrize("query", ["", "writing", "https://example.test/SKILL.md"])
def test_skill_discovery_passive_reads_do_not_fetch_or_create_cache(isolated, monkeypatch, query):
    from row_bot.skills_hub import source_registry
    monkeypatch.setattr(source_registry, "_in_background", lambda *a, **k: pytest.fail("passive source execution"))
    before = {p: p.read_bytes() for p in isolated.rglob("*") if p.is_file()}
    page = search_catalog("fixture", sources=["clawhub"], query=query)
    assert not page["items"]
    assert before == {p: p.read_bytes() for p in isolated.rglob("*") if p.is_file()}


@pytest.mark.parametrize("stale", [False, True])
def test_skill_discovery_reuses_saved_results_and_preserves_preview_authority(isolated, monkeypatch, stale):
    from row_bot.application import client_skill_hub as hub
    from row_bot.integrations import plans
    from row_bot.skills_hub import clawhub_source, source_registry
    from row_bot.skills_hub.installer import InstallResult
    from row_bot.skills_hub.models import SkillHubEntry
    from tests.subsystem.skills.test_skills_hub_sources import _bundle

    class Source:
        id = "clawhub"
        supports_browse = supports_search = True
        calls = 0

        def search(self, query, *, limit):
            self.calls += 1
            return [SkillHubEntry(id="clawhub:example/writing", name="Writing", description="Writing notes",
                source="clawhub", source_id="clawhub", install_ref="clawhub:example/writing")]

        def inspect(self, entry):
            return _bundle("writing", source="clawhub", install_ref=entry.install_ref)

    source = Source()
    monkeypatch.setattr(source_registry, "_DEFAULT_REGISTRY", source_registry.SkillSourceRegistry([source]))
    live = search_catalog("fixture", sources=["clawhub"], query="writing", refresh=True)
    assert len(live["items"]) == 1 and source.calls == 1
    # Re-create the registry, as after process restart, and forbid every fetch.
    monkeypatch.setattr(source_registry, "_DEFAULT_REGISTRY", source_registry.SkillSourceRegistry([source]))
    monkeypatch.setattr(source, "search", lambda *a, **k: pytest.fail("cached search fetched"))
    if stale:
        now = source_registry.time.time()
        monkeypatch.setattr(source_registry.time, "time", lambda: now + source_registry.BROWSE_CACHE_TTL_SECONDS + 1)
    saved = search_catalog("fixture", sources=["clawhub"], query="writing")
    assert saved["items"] == live["items"]
    assert saved["sources"][0]["status"] == ("stale" if stale else "cached")
    item_id = saved["items"][0]["id"]
    with pytest.raises(ValueError, match="not_found"):
        client_integrations.read_item(owner_id="other", item_id=item_id, revision=saved["revision"])
    _, plan = client_integrations.read_item(owner_id="fixture", item_id=item_id, revision=saved["revision"])
    with pytest.raises(ValueError, match="not_found"):
        client_integrations.start_plan(plans.Context("other", "other", lambda: None), plan_id=str(uuid4()), item_id=item_id,
                                       revision=saved["revision"], digest=plan["digest"])
    installed, rechecked = [], []
    monkeypatch.setattr(clawhub_source, "revalidate_bundle", rechecked.append)  # Moderation has its own test.
    monkeypatch.setattr(hub.installer, "install_bundle", lambda bundle, *, enabled: installed.append(bundle.root_name)
                        or InstallResult(True, "Skill installed.", skill_name=bundle.root_name))
    done = client_integrations.start_plan(plans.Context("fixture", "fixture", lambda: None), plan_id=str(uuid4()),
                                          item_id=item_id, revision=saved["revision"], digest=plan["digest"])
    assert done["state"] == "completed", (done["message"], done["steps"])
    assert installed == ["writing"], "the saved result's own skill was checked and added after consent"
    assert [bundle.install_ref for bundle in rechecked] == ["clawhub:example/writing"]


def test_another_device_adds_a_package_file_and_a_signed_out_one_cannot(monkeypatch):
    """One owner: a paired phone or a server session adds a .zip, .skill or .mcpb
    file too; it is kept privately and only read, as from this computer."""
    from row_bot.application import client_integrations as owner
    from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app

    received = []
    page = {"schema_version": 1, "revision": "d" * 64, "items": [], "total": 0, "next_cursor": None, "sources": []}
    monkeypatch.setattr(owner, "upload_file", lambda **kwargs: received.append(
        (kwargs["owner_id"], kwargs["filename"], kwargs["data"])) or page)
    client, _service, active = client_app(remote=True)
    with client:
        _, headers = bootstrap(client)
        upload = {**headers, "content-type": "application/octet-stream", "x-file-name": "notes.skill"}
        added = client.post("/api/v1/integrations/uploads", headers=upload, content=b"fixture")
        active["value"] = False
        signed_out = client.post("/api/v1/integrations/uploads", headers=upload, content=b"fixture")
    assert added.status_code == 200, added.text
    # Every device is the owner's one principal for Apps & Skills.
    assert received == [("fixture-instance", "notes.skill", b"fixture")]
    assert signed_out.status_code == 401


@pytest.mark.parametrize("remote", [False, True])
def test_a_pasted_sign_in_address_needs_a_session_and_says_which_device_sent_it(monkeypatch, remote):
    """F27: the address another device's browser ended on is sent back by a signed-in session only; the plan
    learns whether the desktop app here or another device sent it, and a refusal keeps its plain code."""
    from row_bot.integrations import plans
    from row_bot.mcp_client.auth import McpAuthError
    from tests.subsystem.client_protocol.test_protocol_security import client_app

    seen = []

    def finish(ctx, plan_id, address):
        seen.append((ctx.remote, plan_id, address))
        raise McpAuthError("mcp_auth_address_other" if "other" in address else "mcp_auth_address_invalid")
    monkeypatch.setattr(plans, "finish_sign_in", finish)
    client, _service, active = client_app(remote=remote)
    plan_id = str(uuid4())
    with client:
        _, headers = bootstrap(client)
        other = client.post(f"/api/v1/integrations/plans/{plan_id}/sign-in", headers=headers,
                            json={"address": "http://127.0.0.1/api/v1/settings/mcp/auth/callback?state=other"})
        invalid = client.post(f"/api/v1/integrations/plans/{plan_id}/sign-in", headers=headers, json={"address": "nope"})
        empty = client.post(f"/api/v1/integrations/plans/{plan_id}/sign-in", headers=headers, json={"address": ""})
        if remote:
            active["value"] = False
            signed_out = client.post(f"/api/v1/integrations/plans/{plan_id}/sign-in", headers=headers,
                                     json={"address": "http://127.0.0.1/"})
            assert signed_out.status_code == 401
    assert (other.status_code, other.json()["code"]) == (409, "mcp_auth_address_other")
    assert (invalid.status_code, invalid.json()["code"]) == (422, "mcp_auth_address_invalid")
    assert empty.status_code == 422 and len(seen) == 2  # An empty address never reaches the plan.
    assert {flag for flag, _, _ in seen} == {remote} and all(item == plan_id for _, item, _ in seen)
    assert "state=other" not in other.text  # The address is never echoed back.
