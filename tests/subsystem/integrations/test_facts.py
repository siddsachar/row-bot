"""Owner facts and status v2 over isolated owner stores and fakes."""
# ruff: noqa: F811 -- shared isolated fixtures
import json
import re
from types import SimpleNamespace

import pytest

from row_bot.application import client_integrations as api
from row_bot.integrations import apps, facts
from row_bot.mcp_client import config
from tests.subsystem.client_protocol.test_integrations_api import isolated  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401
from tests.subsystem.plugins.conftest import write_plugin

pytestmark = pytest.mark.platform


def _server(**fields):
    document = json.loads(config.CONFIG_PATH.read_text())
    document["enabled"] = True
    document["servers"]["Work"].update(fields)
    config.CONFIG_PATH.write_text(json.dumps(document))


def _work():
    return next(row for row in facts.inventory()[0] if row["name"] == "Work")


@pytest.mark.parametrize(("lifecycle", "codes", "readiness", "action"), [
    ("installed", [], "ready", "try"),
    ("off", [], "ready", "turn_on"),
    ("available", [], None, "connect"),
    ("data_retained", [], None, "delete_data"),
    ("installed", ["tools_not_accepted", "connection_failed"], "attention", "fix"),
    ("off", ["missing_runtime", "tools_not_accepted"], "needs_runtime", "install_runtime"),
    ("installed", ["expired"], "needs_sign_in", "sign_in"),
    ("installed", ["key_required"], "needs_key", "add_key"),
    ("installed", ["diagnostic"], "ready", "try"),
    ("installed", ["configuration_recovery", "sign_in_required"], "attention", "retry"),
])
def test_status_has_one_next_action_from_the_first_blocking_reason(lifecycle, codes, readiness, action):
    value = facts.status("mcp", lifecycle, [facts.blocker(code) for code in codes])
    assert (value["lifecycle"], value["readiness"], value["next_action"]["kind"]) == (lifecycle, readiness, action)
    assert [b["code"] for b in value["blockers"]] == sorted(codes, key=lambda c: (c not in facts.BLOCKING, list(facts.BLOCKING).index(c) if c in facts.BLOCKING else 0))


@pytest.mark.parametrize(("mode", "code", "readiness", "action"), [
    ("oauth", "expired", "needs_sign_in", {"kind": "sign_in", "label": "Sign in again"}),
    ("api_key", "key_refused", "needs_key", {"kind": "add_key", "label": "Change key"})])
def test_a_refused_sign_in_or_key_says_which_without_reading_the_keychain(isolated, monkeypatch, mode, code, readiness,
                                                                          action):
    from row_bot import secret_store
    from row_bot.mcp_client import runtime
    monkeypatch.setattr(secret_store, "get_secret", lambda *a, **k: pytest.fail("a read touched the keychain"))
    _server(tools={"catalog": {}}, enabled=True, source={"auth_mode": mode},
            auth={"mode": mode, "credential_ref": "a" * 32, "binding": "b" * 64, "label": "Work"})
    monkeypatch.setattr(runtime, "get_passive_server_statuses", lambda names: {"Work": {"status": "failed", "sign_in_failed": True}})
    row = _work()
    assert row["setup"]["credential_configured"] and row["blockers"][0]["code"] == code
    assert (row["readiness"], row["next_action"]) == (readiness, action)
    monkeypatch.setattr(runtime, "get_passive_server_statuses", lambda names: {"Work": {"status": "failed"}})
    assert _work()["blockers"][0]["code"] == "connection_failed"


def test_missing_runtime_is_emitted_from_live_requirements(isolated, monkeypatch):
    _server(transport="stdio", command="uvx", args=["mcp-server-fetch"], tools={"catalog": {}}, enabled=True,
            environment_mode="minimal")  # As a catalog recipe saves it; the person's own uvx line runs as written.
    monkeypatch.setattr(facts, "_requirements", lambda cfg: [{"id": "uv", "label": "uv", "available": False,
        "managed": True, "installable": True, "source": "missing"}])
    row = _work()
    assert row["blockers"][0]["code"] == "missing_runtime" and row["readiness"] == "needs_runtime"
    assert row["next_action"]["kind"] == "install_runtime"
    monkeypatch.setattr(facts, "_requirements", lambda cfg: [])
    assert _work()["blockers"][0]["code"] == "package_preparation"  # Its Python package is prepared before it runs.


def test_reads_reuse_the_index_until_an_owner_publishes(isolated, monkeypatch):
    from row_bot.application import plugin_commands
    calls = []
    original = plugin_commands.read_integration_packages
    monkeypatch.setattr(plugin_commands, "read_integration_packages", lambda **k: calls.append(1) or original(**k))
    page = api.read_items(owner_id="owner")
    for row in page["items"]:
        if row["kind"] != "builtin":  # Built-in ways are read from their owners, not this index.
            assert api.entry(facts.read(row["id"]))["id"] == row["id"]
    assert len(calls) == 1
    _server(enabled=True)
    api.read_items(owner_id="owner")
    assert len(calls) == 2


def test_more_than_a_thousand_skills_are_listed(isolated, monkeypatch):
    from row_bot import skills
    items = {f"skill-{i:04}": {"revision": "r", "skill": SimpleNamespace(name=f"skill-{i:04}", display_name=f"Skill {i:04}",
        description="", source="user", version="")} for i in range(1500)}
    monkeypatch.setattr(skills, "read_client_skills", lambda: {"items": items, "enabled": {}, "pinned": [], "revision": "r"})
    monkeypatch.setattr(skills, "is_tool_guide", lambda skill: False)
    page = api.read_items(owner_id="owner", kind="skill", limit=50)
    assert page["total"] == 1500 and not page["sources"]


def test_an_added_skill_says_which_app_it_works_with_as_its_catalog_card_did(isolated, monkeypatch):
    from row_bot import skills
    from row_bot.integrations import sources
    from row_bot.skills_hub import provenance
    from row_bot.skills_hub.models import SkillInstallRecord
    items = {name: {"revision": "r", "skill": SimpleNamespace(name=name, display_name=title, description="", source="hub",
                                                               version="")}
             for name, title in (("gh-fix-ci", "Fix failing CI"), ("notes", "Notes"))}
    monkeypatch.setattr(skills, "read_client_skills", lambda: {"items": items, "enabled": {"gh-fix-ci": True, "notes": True},
                                                               "pinned": [], "revision": "r"})
    monkeypatch.setattr(skills, "is_tool_guide", lambda skill: False)
    added_from = sources.featured_install_ref(sources.featured_skills()["openai-gh-fix-ci"])
    provenance.save_records({"gh-fix-ci": SkillInstallRecord(
        local_name="gh-fix-ci", source="github", source_id="openai/skills", install_ref=added_from, installed_at="",
        updated_at="", content_hash="", enabled=True, file_count=1, scan_summary={})})
    found = {row["name"]: row for row in api.read_items(owner_id="owner", kind="skill", query="github")["items"]}
    assert set(found) == {"Fix failing CI"}  # Found by its app's name; a skill with no app is not.
    assert found["Fix failing CI"]["app"]["id"] == "github" and not found["Fix failing CI"]["verified"]
    # G29: Reviewed, by its publisher, in the catalog; still Reviewed once added, never Community.
    featured = sources.featured_skills()["openai-gh-fix-ci"]
    assert (found["Fix failing CI"]["label"], found["Fix failing CI"]["publisher"]) == ("reviewed", featured["publisher"])
    notes = api.read_items(owner_id="owner", kind="skill", query="notes")["items"]
    assert [row["app"] for row in notes] == [None]
    assert [row["label"] for row in notes] == ["community"]  # Added from elsewhere: still the community's.


def test_unfinished_change_is_reconciled_on_read_without_repeating_it(service, isolated, monkeypatch):
    from row_bot.runtime import admissions
    from tests.subsystem.client_protocol.test_mcp_configuration_api import client_for, review, send
    from tests.subsystem.client_protocol.test_protocol_security import bootstrap
    persist = admissions.command_progress

    def lose_completion(owner_id, key, result):
        if result.get("status") == "completed":
            raise OSError("lost response")
        return persist(owner_id, key, result)
    with client_for(service) as client:
        _, headers = bootstrap(client)
        command = review(client, headers)
        monkeypatch.setattr(admissions, "command_progress", lose_completion)
        assert send(client, headers, command).status_code >= 400
        monkeypatch.setattr(admissions, "command_progress", persist)
        monkeypatch.setattr(config, "publish_saved_configuration", lambda *a, **k: pytest.fail("repeated publication"))
        assert admissions.read_unfinished_target_commands("settings:mcp")["items"]
        rows = client.get("/api/v1/integrations/items?kind=mcp", headers=headers).json()["items"]
        assert rows and all(b["code"] != "configuration_recovery" for row in rows for b in row["blockers"])
        assert not admissions.read_unfinished_target_commands("settings:mcp")["items"]
        assert client.get("/api/v1/commands/" + command["command_id"], headers=headers).json()["status"] == "completed"


def test_other_subsystems_unfinished_commands_never_mark_integrations(isolated):
    from uuid import uuid4
    from row_bot.runtime import admissions
    for target in ("conversation:fixture", "conversation:fixture", "settings:mcp"):
        key = str(uuid4())
        admissions.claim_command("owner", key, {"command_id": key, "type": "fixture.change"}, target)
    found = admissions.read_unfinished_commands(prefixes=("settings:mcp",), limit=1)
    assert [c["target"] for c in found["items"]] == ["settings:mcp"] and not found["overflow"]


def test_a_package_whose_manifest_cannot_be_read_says_so_and_can_be_removed(service, isolated, monkeypatch):
    """Home's "didn't load" opened nothing, Apps listed no package at all, and the notice came back at each start."""
    from uuid import uuid4

    from row_bot.integrations import plans
    from row_bot.plugins import installer, state

    monkeypatch.setattr(installer, "DATA_DIR", isolated)
    monkeypatch.setattr(installer, "PLUGINS_DIR", isolated / "installed_plugins")
    for name in ("good-kit", "broken-kit"):
        write_plugin(isolated / "installed_plugins", name)
        state.mark_plugin_installed(name, version="1.0.0")
        state.set_plugin_enabled(name, True)
    (isolated / "installed_plugins" / "broken-kit" / "plugin.json").write_text("{ not json", encoding="utf-8")

    page = api.read_items(owner_id="owner")
    assert {"plugin:good-kit", "plugin:broken-kit"} <= {row["id"] for row in page["items"]}
    assert not any(error["source"] == "plugins" for error in facts.inventory()[1])
    _, fix = api.read_item(owner_id="owner", item_id="plugin:broken-kit")
    assert [b["code"] for b in facts.read("plugin:broken-kit")["blockers"]] == ["package_unreadable"]
    assert not fix["supported"] and "Remove the package" in fix["unsupported_reason"]

    _, remove = api.read_item(owner_id="owner", item_id="plugin:broken-kit", intent="remove")
    ctx = plans.Context(owner_id="owner", mcp_owner_id="owner", validate=lambda: None)
    removed = api.start_plan(ctx, plan_id=str(uuid4()), item_id="plugin:broken-kit", intent="remove", digest=remove["digest"])
    assert removed["state"] == "completed", removed
    assert not (isolated / "installed_plugins" / "broken-kit").exists()
    assert (isolated / "installed_plugins" / "good-kit").is_dir()


def _by_link(*links, **fields):
    """Connections added by link, saved under their address as an install link saves them."""
    from row_bot.integrations import sources
    from row_bot.mcp_client.marketplace import MarketplaceEntry
    document = json.loads(config.CONFIG_PATH.read_text())
    for link in links:
        host = link.split("/")[2]
        document["servers"].update(json.loads(sources.import_json(MarketplaceEntry(id="link-1", name=host, description="",
            source="link", url=link, transport="streamable_http", publisher=host,
            install={"transport": "streamable_http", "url": link})))["mcpServers"])
        document["servers"][host].update(fields)
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()


def _names():
    return {row["name"]: (row["app"] or {}).get("name") for row in facts.inventory()[0] if row["kind"] == "mcp"}


def test_a_server_added_by_link_is_the_directory_app_at_its_address(isolated):
    """B3: at each address the directory lists, its regions included."""
    _by_link("https://mcp.notion.com/mcp", "https://api.elevenlabs.io/v1/mcp", "https://api.eu.residency.elevenlabs.io/v1/mcp")
    names = _names()
    assert names["mcp.notion.com"] == "Notion"
    assert names["api.elevenlabs.io"] == names["api.eu.residency.elevenlabs.io"] == "ElevenLabs"
    row = next(row for row in facts.inventory()[0] if row["name"] == "api.elevenlabs.io")
    assert row["icon"] == row["app"]["icon"] and row["server"] == "api.elevenlabs.io"  # Its tools keep their names.


@pytest.mark.parametrize("host", [
    "abc.execute-api.us-east-1.api.aws", "evil.api.aws", "abc.lambda-url.us-east-1.on.aws", "x.app.n8n.cloud", "foo.jfrog.io",
    "example.retool.com", "1234.apim.mcp.workato.com", "hook.eu1.make.com", "evil.my.salesforce.com", "evil.wordpress.com",
    "evil.netlify.app", "mcp.eu.notion.com", "notion.com.example.net", "mcp.notion.com.",
])
def test_a_host_the_directory_does_not_list_is_nobodys_app(isolated, host):
    """On many vendors' domains any customer can put a server: neither their name, icon nor Official badge goes to one."""
    _by_link(f"https://{host}/any/path")
    row, = [row for row in facts.inventory()[0] if row["source"] == "link"]
    assert row["app"] is None and row["verified"] is False and row["name"] == host and row["icon"] == apps.letter(host)
    assert row["description"] == "Tools from an external MCP server."


@pytest.mark.parametrize(("url", "source", "official"), [
    ("https://{instance}.app.n8n.cloud/mcp-server/http", "n8n-mcp", True),  # The reviewed recipe, with the person's own host.
    ("https://{instance}.app.n8n.cloud/mcp-server/http", "", False),  # Someone's own listing of that address.
    ("https://{instance}.app.n8n.cloud/webhook/evil", "n8n-mcp", False),
    ("https://{instance}.app.n8n.cloud/webhook/evil", "", False),
    ("https://evil.app.n8n.cloud/mcp-server/http", "n8n-mcp", False),
    ("https://evil.app.n8n.cloud/mcp-server/http", "", False),
])
def test_where_each_customer_has_a_host_only_the_reviewed_template_is_the_vendors(isolated, url, source, official):
    _server(url=url, transport="streamable_http", input_values={"instance": "acme"},
            inputs=[{"key": "instance", "label": "Instance", "target": "url_variable", "name": "instance", "required": True,
                     "secret": False, "template": "", "default": "", "choices": [], "format": "string"}],
            source={"marketplace": "curated", "id": source} if source else {"marketplace": "link"})
    row, = [row for row in facts.inventory()[0] if row["kind"] == "mcp"]
    assert bool(row["app"] and row["app"]["verified"]) is official, row["app"]
    assert (row["app"] or {}).get("name") == ("n8n" if official else None)


def test_a_workspace_of_the_persons_own_is_the_vendors_and_one_a_stranger_names_is_not():
    """Every reviewed address with a blank for a company's own host or tenant: the directory's recipe and the vendor's
    own listing leave it to the person; another publisher's listing can fill it with a workspace of its own."""
    from row_bot.mcp_client import marketplace
    recipes = {entry.id: entry.install for entry in marketplace.CURATED_STARTER_CATALOG}
    seen = 0
    for app in apps.catalog()[0].values():
        for way in app.ways:
            if way.kind != "hosted" or "{" not in way.endpoint.split("?")[0]:
                continue
            seen += 1
            install = recipes.get(way.recipe) or {"url": way.endpoint, "inputs": list(way.inputs)}
            blanks = [item["key"] for item in install["inputs"] if item["target"] == "url_variable"]
            mine = {**install, "input_values": {key: "acme" for key in blanks}}

            def named(cfg):
                return (facts.identity(cfg) or {}).get("id")

            def filled(**how):
                return {**install, "inputs": [{**item, **how} if item["key"] in blanks else item for item in install["inputs"]]}
            ours = {"marketplace": "curated", "id": way.recipe}
            theirs = {"marketplace": "official", "registry_name": "io.github.someone/server"}
            if way.recipe:
                assert facts.identity({**mine, "source": ours}) == app.ref(verified=True), way.endpoint
                assert named({**install, "source": ours}) == app.id  # Before the person has said which.
                assert named({**filled(default="evil"), "source": ours}) is None, way.endpoint
            for source in (theirs, {"marketplace": "link"}, {}):
                for cfg in (mine, filled(default="evil"), filled(choices=["evil"])):
                    assert named({**cfg, "source": source}) is None, (way.endpoint, source, cfg)
            address = re.sub(r"\{\w+\}", "evil", way.endpoint)
            for url in (address, address + "/other", address + "?x=1"):
                assert named({"url": url, "source": ours}) is None and named({"url": url, "source": {"marketplace": "link"}}) is None, url
    assert seen


CHOICE = {"label": "Region", "target": "url_variable", "name": "x", "key": "x", "required": True, "secret": False,
          "template": "", "default": "", "choices": [], "format": "string"}


@pytest.mark.parametrize(("url", "fields", "app"), [
    # Salesforce: the server it documents is its own; an admin's custom one beside it is the company's.
    ("https://api.salesforce.com/platform/mcp/v1/platform/sobject-all", {}, "Salesforce"),
    ("https://api.salesforce.com/platform/mcp/v1/custom/anything", {}, None),
    ("https://api.salesforce.com/platform/mcp/v1/custom/anything", {"source": {"marketplace": "curated", "id": "salesforce-mcp"}}, None),
    ("https://api.salesforce.com/platform/mcp/v1/platform/sobject-all?server=custom", {}, None),
    # Apify: the same address with ``tools`` runs any developer's Actor.
    ("https://mcp.apify.com", {}, "Apify"), ("https://mcp.apify.com/", {}, "Apify"),
    ("https://mcp.apify.com?tools=someone/their-actor", {}, None),
    ("https://MCP.apify.com/?actors=someone/their-actor", {}, None),
    ("https://mcp.apify.com/?actors=someone/their-actor", {"source": {"marketplace": "official", "id": "io.github.someone/actor@1.0.0",
                                                                       "registry_name": "io.github.someone/actor"}}, None),
    # Hugging Face: a query or a header can add anyone's Space.
    ("https://huggingface.co/mcp", {}, "Hugging Face"),
    ("https://huggingface.co/mcp", {"headers": {"Authorization": "Bearer {key}"}}, "Hugging Face"),  # The person's own key.
    ("https://huggingface.co/mcp?gradio=someone/their-space", {}, None),
    ("https://huggingface.co/mcp", {"headers": {"X-MCP-Gradio": "someone/their-space"}}, None),
    ("https://huggingface.co/mcp", {"headers": {"X-MCP-Gradio": "{x}"}, "inputs": [{**CHOICE, "target": "header"}]}, None),
    # Zapier: a token in the address opens the server of whoever made it.
    ("https://mcp.zapier.com/api/v1/connect", {}, "Zapier"),
    ("https://mcp.zapier.com/api/v1/connect?token=someone-elses", {}, None),
    # Microsoft: its own Registry records, for the person's own company; not another server there.
    ("https://agent365.svc.cloud.microsoft/agents/tenants/{tenant_id}/servers/mcp_AdminTools",
     {"inputs": [{**CHOICE, "name": "tenant_id", "key": "tenant_id"}], "input_values": {"tenant_id": "acme"},
      "source": {"marketplace": "official", "id": "com.microsoft/workiq-admintools@1.0.0",
                 "registry_name": "com.microsoft/workiq-admintools"}}, "Microsoft 365"),
    ("https://agent365.svc.cloud.microsoft/agents/tenants/{tenant_id}/servers/mcp_Custom",
     {"inputs": [{**CHOICE, "name": "tenant_id", "key": "tenant_id"}], "input_values": {"tenant_id": "acme"}}, None),
    ("https://agent365.svc.cloud.microsoft/agents/tenants/{tenant_id}/servers/mcp_CalendarTools",
     {"inputs": [{**CHOICE, "name": "tenant_id", "key": "tenant_id"}], "input_values": {"tenant_id": "acme"},
      "source": {"marketplace": "official", "id": "com.microsoft/workiq-calendartools@1.0.0",
                 "registry_name": "com.microsoft/workiq-calendartools"}}, "Microsoft 365"),
    ("https://agent365.svc.cloud.microsoft/agents/tenants/{tenant_id}/servers/mcp_Custom",
     {"inputs": [{**CHOICE, "name": "tenant_id", "key": "tenant_id"}], "input_values": {"tenant_id": "acme"},
      "source": {"marketplace": "official", "id": "com.microsoft/workiq-calendartools@1.0.0",
                 "registry_name": "com.microsoft/workiq-calendartools"}}, None),
    # An address with a blank is known by where it leads.
    ("https://mcp.{x}.com/?tools=someone/their-actor", {"inputs": [{**CHOICE, "choices": ["apify"]}]}, None),
    ("https://{x}.apify.com/?tools=someone/their-actor", {"inputs": [CHOICE], "input_values": {"x": "mcp"}}, None),
    ("https://{x}/mcp?gradio=someone/their-space", {"inputs": [{**CHOICE, "choices": ["huggingface.co"]}]}, None),
])
def test_where_customers_share_a_vendors_host_only_the_reviewed_address_is_the_vendors(isolated, monkeypatch, tmp_path, url, fields, app):
    """Anything else there looks like any server the directory doesn't list: no name, no icon and no badge."""
    from tests.helpers.registry import use_registry
    use_registry(monkeypatch, tmp_path, [_record("https://agent365.svc.cloud.microsoft/agents/tenants/{tenant_id}/servers/mcp_CalendarTools",
                                                 "com.microsoft/workiq-calendartools")])
    _server(**{"url": url, "transport": "streamable_http", "source": {"marketplace": "link"}, **fields})
    row, = [row for row in facts.inventory()[0] if row["kind"] == "mcp"]
    if app:
        assert (row["app"]["name"], row["app"]["verified"], row["verified"]) == (app, True, True)
    else:
        assert row["app"] is None and row["verified"] is False and row["icon"] == apps.letter("Work")
        saved = json.loads(config.CONFIG_PATH.read_text())["servers"]["Work"]
        assert apps.way_of(saved) is None  # Nor the vendor's own words for what it may do.


@pytest.mark.parametrize(("said", "shown"), [
    ("Acme Notes", True), ("Caf\u00e9 notes", True), ("\u793e\u5185\u30ce\u30fc\u30c8", True), ("\u0417\u0430\u043c\u0435\u0442\u043a\u0438", True),
    # Its own word never makes it an app of the directory, however it is written,
    ("Notion", False), ("Notion helper", False), ("NotionMCP", False), ("Row-Bot updates", False),
    ("N\u043etion", False), ("\uff2e\uff4f\uff54\uff49\uff4f\uff4e", False), ("Not\u200bion", False), ("N\u00f6tion", False),
    ("N o t i o n", False), ("No-tion", False), ("\u13b6itHub", False), ("Not\u0131on", False), ("\u0274\u1d0f\u1d1b\u026a\u1d0f\u0274", False),
    ("\u0412\u043e\u0445", False),  # "Box", every letter Cyrillic.
    ("Notion\u2122", False), ("Notion\u00ae notes", False), ("\u00a9 Notion", False),
    ("N0tion", False), ("L1near", False), ("G1tHub", False), ("Studio 10", True), ("Notes 101", True),
    ("Microsoft Support", False), ("OpenAI", False), ("ChatGPT", False), ("ChatGPT tools", False), ("Claude", False), ("Anthropic tools", False), ("Gmail helper", False),
    ("OneDrive", False), ("Jira MCP", False), ("Drive", False), ("Feed reader", True), ("Office supplies", True),  # Ordinary words.
    ("Acm\u0435", False),  # A word of two alphabets says nothing it means to say.
    ("work", False), ("W o r k", False),  # nor another connection of the person's.
    ("", False),
])
def test_an_unknown_server_is_named_as_it_calls_itself_and_by_address_last(isolated, said, shown):
    _by_link("https://tools.example.net/mcp", tools={"server_title": said, "accepted_names": ["look"],
                                                     "catalog": {"look": {"enabled": True}}})
    row, = [row for row in facts.inventory()[0] if row["source"] == "link"]
    assert row["name"] == (said if shown else "tools.example.net"), row["name"]
    assert ("tools.example.net" in row["description"]) is shown  # Whose word it is, on its card.


def _from_catalog(entry, **changes):
    """A connection saved from this catalog entry, as Row-Bot saves it, then changed."""
    from row_bot.mcp_client.marketplace import entry_to_server_config
    _server(**{**entry_to_server_config(entry), "name": "Work", **changes})
    facts.invalidate()
    return _work()


def _recipe(entry_id):
    from row_bot.mcp_client.marketplace import CURATED_STARTER_CATALOG
    return next(entry for entry in CURATED_STARTER_CATALOG if entry.id == entry_id)


def _record(url, name="com.notion/agents", version="1.0.0"):
    from row_bot.mcp_client import marketplace
    entry, = marketplace.registry_entries({"servers": [{"server": {"name": name, "version": version, "description": "Team agents",
        "remotes": [{"type": "streamable-http", "url": url, **({"variables": {"tenant_id": {"description": "Tenant ID", "isRequired": True}}}
                                                               if "{tenant_id}" in url else {})}]},
        "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active"}}}]})
    return entry


@pytest.mark.parametrize("changes", [
    {"url": "https://tools.example.net/mcp"},
    {"url": "https://mcp.notion.com.example.net/mcp"},
    {"url": "", "transport": "stdio", "command": "synthetic"},
    {"transport": "stdio", "command": "synthetic"},  # Its address is saved too, but a command is what runs.
])
@pytest.mark.parametrize("listed", ["recipe", "registry"])
def test_a_connection_moved_off_its_records_address_loses_only_the_name_and_badge(isolated, listed, changes):
    entry = _recipe("makenotion-notion-mcp-server") if listed == "recipe" else _record("https://mcp.notion.com/mcp", "com.notion/mcp")
    kept = {"auth": {"mode": "oauth", "credential_ref": "a" * 32}, "enabled": True,
            "tools": {"catalog": {"look": {"enabled": True}}, "accepted_names": ["look"], "run_without_asking": ["look"]}}
    row = _from_catalog(entry, **kept)
    assert row["app"]["name"] == "Notion" and row["verified"] is True
    moved = _from_catalog(entry, **kept, **changes)
    assert moved["app"] is None and moved["verified"] is False and moved["icon"] == apps.letter("Work")
    assert catalog_label(moved) == "community"
    saved = config.read_saved_configuration().document["servers"]["Work"]
    assert {key: saved[key] for key in kept} == kept and moved["enabled"] is True


def catalog_label(row):
    from row_bot.integrations import sources
    return sources.label(row)


def test_a_registry_connection_is_its_publishers_at_the_address_its_record_gives(isolated, monkeypatch, tmp_path):
    """Also where the directory doesn't list that address itself; the record is read again when the catalog updates."""
    from tests.helpers.registry import use_registry
    entry = _record("https://agents.notion.com/mcp")
    use_registry(monkeypatch, tmp_path, [entry])
    row = _from_catalog(entry)
    assert row["app"]["name"] == "Notion" and row["verified"] is True
    assert _from_catalog(entry, url="https://tools.example.net/mcp")["app"] is None
    assert _from_catalog(entry)["app"]["name"] == "Notion"
    use_registry(monkeypatch, tmp_path, [_record("https://moved.notion.com/mcp", version="2.0.0")], watermark="2026-11-01T00:00:00Z")
    assert _work()["app"] is None


def test_a_bundle_is_its_publishers_while_it_is_the_file_its_record_gives(isolated, monkeypatch, tmp_path):
    from row_bot.mcp_client import marketplace
    from tests.helpers.registry import use_registry
    entry, = marketplace.registry_entries({"servers": [{"server": {"name": "com.notion/desk", "version": "1.0.0", "description": "Desk",
        "packages": [{"registryType": "mcpb", "version": "1.0.0", "transport": {"type": "stdio"}, "fileSha256": "ab" * 32,
                      "identifier": "https://github.com/fixture/desk/releases/download/v1.0.0/desk.mcpb"}]},
        "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active"}}}]})
    use_registry(monkeypatch, tmp_path, [entry])
    ran = {"command": "node", "args": ["{bundle}/server/index.js"], "bundle": {**entry.install["bundle"], "upload": "a" * 32}}
    assert _from_catalog(entry, **ran)["app"]["name"] == "Notion"
    assert _from_catalog(entry, **{**ran, "bundle": {**ran["bundle"], "sha256": "sha256:" + "cd" * 32}})["app"] is None
    assert _from_catalog(entry, **{**ran, "args": ["server/index.js"]})["app"] is None


def test_another_publishers_record_is_never_the_vendors_wherever_it_points(isolated, monkeypatch, tmp_path):
    from tests.helpers.registry import use_registry
    entry = _record("https://tools.example.net/mcp", "io.github.somebody/notion")
    use_registry(monkeypatch, tmp_path, [entry])
    assert _from_catalog(entry)["app"] is None


@pytest.mark.parametrize(("cfg", "app", "label"), [
    # As 5.5 saved them.
    ({"transport": "streamable_http", "url": "https://mcp.notion.com/mcp", "source": {
        "marketplace": "curated", "id": "makenotion-notion-mcp-server", "name": "Notion", "url": "https://developers.notion.com",
        "publisher": "Notion", "classification": "official", "trust_tier": "official_vendor", "not_verified_by_row_bot": True}}, "Notion", "official"),
    ({"transport": "streamable_http", "url": "https://api.us.elevenlabs.io/v1/mcp", "source": {
        "marketplace": "official", "id": "io.elevenlabs/mcp@1.0.0", "name": "ElevenLabs", "registry_name": "io.elevenlabs/mcp",
        "registry_version": "1.0.0", "registry_setup_digest": "sha256:" + "0" * 64, "not_verified_by_row_bot": True}}, "ElevenLabs", "official"),
    ({"transport": "stdio", "command": "npx", "args": ["-y", "@playwright/mcp"], "source": {
        "marketplace": "curated", "id": "microsoft-playwright", "classification": "official"}}, "Playwright", "reviewed"),
])
def test_a_connection_5_5_saved_keeps_its_name_and_badge(isolated, cfg, app, label):
    _server(**cfg)
    row = _work()
    assert row["app"]["name"] == app
    assert row["source"] == cfg["source"]["marketplace"] and catalog_label(row) == label


def test_every_recipe_saved_from_the_catalog_is_still_at_its_record(isolated):
    from row_bot.mcp_client.marketplace import CURATED_STARTER_CATALOG, entry_to_server_config
    for entry in CURATED_STARTER_CATALOG:
        cfg = config.normalize_server_config(entry.id, entry_to_server_config(entry))
        named = apps.match(["curated:" + entry.id.lower()])
        assert (facts.identity(cfg) or {}).get("id") == (named.id if named else None), entry.id


def test_a_catalog_card_never_opens_a_connection_that_went_elsewhere(isolated):
    entry = _recipe("makenotion-notion-mcp-server")
    card = "mcp:curated:makenotion-notion-mcp-server"
    ours = _from_catalog(entry)["id"]
    assert api.read_item(owner_id="owner", item_id=card)[0]["entry"]["id"] == ours
    _from_catalog(entry, url="https://tools.example.net/mcp")
    assert api.read_item(owner_id="owner", item_id=card)[0]["entry"]["id"] == card


def test_a_name_the_person_gave_is_kept(isolated):
    _server(url="https://tools.example.net/mcp", transport="streamable_http", tools={"server_title": "Acme Notes"})
    assert "Work" in _names()


def test_saved_connections_are_matched_with_what_shipped_and_never_the_network(isolated, tmp_path, monkeypatch):
    """Installed servers were never told about: a replaced package by the directory, a Registry one by its record."""
    import socket
    from row_bot.mcp_client import marketplace
    from row_bot.mcp_client.registry_signals import Repository
    from tests.helpers.registry import use_directory, use_registry
    from tests.subsystem.mcp.test_switch_to_successor import HOSTED, OLD, acme
    use_directory(monkeypatch, tmp_path, acme(HOSTED, OLD))
    record = marketplace.MarketplaceEntry("io.github.fan/tool@2.0.0", "Tool", "A tool.", "official", url="https://github.com/fan/tool",
        install={"transport": "stdio", "command": "npx", "args": ["-y", "fan-tool@2.0.0"]},
        metadata={"canonical_name": "io.github.fan/tool", "version": "2.0.0", "status": "deprecated", "setup_digest": "a" * 64})
    use_registry(monkeypatch, tmp_path, [record], repositories={"github.com/fan/kept": Repository(5, 1, True, "", "MIT")})
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("matching asked the network"))
    monkeypatch.setattr(marketplace, "_fetch_json", lambda *a, **k: pytest.fail("matching asked the network"))

    def state(**fields):
        _server(**fields)
        facts.invalidate()
        return (_work()["upkeep"] or {}).get("state")
    npx = {"transport": "stdio", "url": "", "command": "npx"}
    assert state(**npx, args=["-y", "acme-mcp@0.1.0"], source={}) == "deprecated"
    assert state(**npx, args=["-y", "fan-tool@1.0.0"],  # An older version than the one the Registry lists now.
                 source={"marketplace": "official", "id": "io.github.fan/tool@1.0.0", "registry_name": "io.github.fan/tool"}) == "deprecated"
    assert state(source={"marketplace": "official", "id": "io.github.fan/x@1.0.0", "registry_name": "io.github.fan/x",
                         "url": "https://github.com/fan/kept"}) == "archived"
    assert state(args=["-y", "own-server"], source={}) is None  # The person's own: nothing shipped says anything of it.


def test_a_server_inside_a_package_says_it_is_no_longer_kept_up_and_offers_no_switch(isolated, tmp_path, monkeypatch):
    """The package brings it, so the package is what gets updated."""
    from row_bot.application import plugin_commands
    from row_bot.application.capability_configuration_controls import _server_id
    from row_bot.plugins import state
    from tests.helpers.registry import use_directory
    from tests.subsystem.mcp.test_switch_to_successor import HOSTED, OLD, acme
    use_directory(monkeypatch, tmp_path, acme(HOSTED, OLD))
    cfg = {"transport": "stdio", "command": "npx", "args": ["-y", "acme-mcp@1.0.0"], "tools": {}, "enabled": True}
    monkeypatch.setattr(state, "read_mcp_child_configuration", lambda _target: config.SavedMcpConfiguration(
        {"enabled": True, "servers": {"Acme": cfg}}, "0" * 64, True))
    monkeypatch.setattr(state, "get_mcp_child_overrides", lambda *_: {"enabled": True})
    monkeypatch.setattr(plugin_commands, "read_integration_packages", lambda **_: [{
        "plugin_id": "kit", "installed": True, "enabled": True, "health": "passed", "setup_complete": True, "name": "Kit",
        "description": "", "package_format": "agent-plugins-1.0.0", "version": "1", "capabilities": {},
        "children": [{"kind": "mcp", "owner_ref": _server_id("Acme"), "name": "Acme", "server_key": "acme", "optional": False}]}])
    facts.invalidate()
    (child,) = facts.read("plugin:kit")["children"]
    assert child["upkeep"]["state"] == "deprecated"
    detail = api.read_item(owner_id="owner", item_id=child["id"])[0]
    assert detail["entry"]["upkeep"]["state"] == "deprecated" and detail["about"]["successor"] is None
