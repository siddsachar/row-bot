"""A tool search that finds nothing says what the connected apps do have (B5), over fake connections."""
# ruff: noqa: F811 -- shared isolated fixtures
import json

import pytest

from row_bot.integrations import apps, facts, presets, scope
from row_bot.mcp_client import config
from row_bot.tools.discovery import ExternalToolRecord, build_tool_discovery_tools
from tests.subsystem.integrations.test_plans import connected, item  # noqa: F401
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]


def tool(name):
    return {"name": name, "description": "Work with voice agents", "inputSchema": {"type": "object"},
            "annotations": {"readOnlyHint": True}}


def records(owner):
    found = [ExternalToolRecord.from_tool(tool, source="mcp", parent="mcp")
             for tool in owner.runtime.get_langchain_tools(refresh=False)]
    assert found
    return found


def search(found, query, **fields):
    bridge, _invoke = build_tool_discovery_tools(found, context_tokens=32_768, families=scope.tool_families, **fields)
    return json.loads(bridge.func(query=query))


def by_link(owner, monkeypatch, host, path="/mcp", name=""):
    """A connection added by link (or under a ``name`` of the person's), with 72 agent tools and one of another kind."""
    owner.tools[:] = [*(tool(f"agents_get_{number}") for number in range(72)), tool("notion-search")]
    document = config.read_saved_configuration().document
    document["servers"] = {name or host: {"enabled": False, "transport": "streamable_http", "url": f"https://{host}{path}",
                                  "source": {"marketplace": "link"}}}
    save(document, monkeypatch)
    monkeypatch.setattr("row_bot.mcp_client.auth.discover_sign_in",
                        lambda url, **_: {"required": False, "metadata": False, "dcr": False})
    link, = [row for row in facts.inventory()[0] if row["kind"] == "mcp"]
    connected(link["id"])


def save(document, monkeypatch):
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(config, "_config_cache", None)
    facts.invalidate()


@pytest.fixture
def notion(item, owner, monkeypatch):
    """A server the person called Notion: none of the directory's reviewed ways."""
    by_link(owner, monkeypatch, "notes.example.net", name="Notion")


@pytest.fixture
def elevenlabs(item, owner, monkeypatch):
    by_link(owner, monkeypatch, "api.elevenlabs.io", "/v1/mcp")


def test_a_search_that_finds_nothing_lists_what_the_connected_apps_have(notion, owner):
    found = search(records(owner), "synthesize")
    assert found["ok"] is True and found["results"] == []
    assert found["connected_apps"] == [{"app": "Notion", "tools": ["agents_* (72)", "notion_search"]}]
    assert "Never guess" in found["note"] and "missing" not in found


def test_what_the_vendor_documents_and_no_tool_here_is_named_for_is_said_without_a_reason(elevenlabs, owner):
    """Why they are missing isn't known (their list may have been cut short), so no sign-in is asked for."""
    missing, = search(records(owner), "ElevenLabs text to speech")["missing"]
    assert "ElevenLabs documents tools for speech, voices," in missing and "agents" not in missing
    assert "sign in" not in missing


def test_what_the_sign_in_was_not_allowed_is_named_with_how_to_allow_it(elevenlabs, owner, monkeypatch):
    document = config.read_saved_configuration().document
    document["servers"]["api.elevenlabs.io"].update(
        auth={"mode": "oauth", "credential_ref": "a" * 32},
        sign_in_scopes={"credential_ref": "a" * 32, "asked": ["convai_read", "text_to_speech"], "granted": ["convai_read"]})
    save(document, monkeypatch)
    _documented, refused = search(records(owner), "ElevenLabs text to speech")["missing"]
    assert "didn't allow: Make speech." in refused and "sign in again in Settings › Apps › ElevenLabs" in refused


def test_another_way_of_the_same_app_is_never_said_to_be_missing():
    zoom = next(way for way in apps.catalog()[0]["zoom"].ways if "phone system" in way.tools)
    others = [way for way in apps.catalog()[0]["zoom"].ways if way is not zoom and way.endpoint and "{" not in way.endpoint]
    assert others and not any("phone system" in apps.documented_tools({"url": way.endpoint}) for way in others)


def test_a_search_that_finds_something_says_nothing_more(notion, owner):
    found = search(records(owner), "voice agents")
    assert found["results"] and "connected_apps" not in found


def test_an_app_left_out_of_this_turn_is_not_listed(notion, owner):
    found = search(records(owner), "synthesize", in_turn=lambda record: False)
    assert found["results"] == [] and "connected_apps" not in found


def test_the_families_are_listed_once_a_turn(notion, owner):
    bridge, _invoke = build_tool_discovery_tools(records(owner), context_tokens=32_768, families=scope.tool_families)
    first, second = (json.loads(bridge.func(query=query)) for query in ("synthesize", "narrate"))
    assert "connected_apps" in first and "connected_apps" not in second and "earlier search" in second["note"]


@pytest.mark.parametrize("query", ["Notion list voices", "notion text to speech", "notion", "NOTION get voices by id"])
def test_a_search_that_names_an_app_with_no_tool_for_it_lists_what_the_app_has(notion, owner, query):
    """The app's own name finds any of its tools, and a built-in tool may match too: neither is an answer."""
    found = search([*records(owner), builtin()], query)
    assert found["results"] and found["connected_apps"] == [{"app": "Notion", "tools": ["agents_* (72)", "notion_search"]}]


def builtin():
    from langchain_core.tools import StructuredTool
    return ExternalToolRecord.from_tool(StructuredTool.from_function(func=lambda text: text, name="speak",
        description="Turn text into speech in a local voice"), source="core", parent="sound")


@pytest.mark.parametrize("query", ["Notion agents", "notion get agent by id", "text to speech", "notional voices"])
def test_an_app_that_has_it_or_is_not_named_is_not_listed(notion, owner, query):
    assert "connected_apps" not in search([*records(owner), builtin()], query)


def test_an_app_of_many_kinds_is_listed_briefly(notion, owner, monkeypatch):
    names = [f"kind{number}_{verb}" for number in range(300) for verb in ("get", "list")]
    monkeypatch.setattr(owner.runtime, "issued_tool", lambda name: ("Notion", name))
    listed, = scope.tool_families(names)
    assert listed["tools"][-1] == "and 288 more kinds" and listed["cut"] and len(json.dumps(listed)) < 500


def test_a_list_cut_short_never_says_it_is_everything(notion, owner, monkeypatch):
    found = records(owner)
    issued = {record.name: ("Notion", f"kind{number}_get") for number, record in enumerate(found)}
    monkeypatch.setattr(owner.runtime, "issued_tool", issued.get)
    bridge, _invoke = build_tool_discovery_tools(found, context_tokens=32_768, families=scope.tool_families)
    first, second = (json.loads(bridge.func(query=query)) for query in ("synthesize", "narrate"))
    assert first["connected_apps"][0]["tools"][-1].endswith("more kinds")
    assert "The list for Notion is cut short: search once more in other words" in first["note"]
    assert "cut short" not in second["note"] and "doesn't seem to have a tool for it" in second["note"]  # Once is enough.


def test_a_whole_list_never_says_the_app_cannot_do_it(notion, owner):
    """Only names are compared: "generate_audio" may well be speech."""
    note = search(records(owner), "synthesize")["note"]
    assert "neither the results nor this list fits" in note and "doesn't seem to have a tool for it" in note
    assert "can't" not in note and "cut short" not in note


@pytest.mark.parametrize(("access", "offered", "sent"), [
    ("read_only", True, True),
    ("read_only", False, False),  # No card to send to: suggest_apps isn't in this chat.
    ("ask", True, False),
])
def test_an_app_that_only_looks_things_up_is_sent_to_its_card(notion, owner, monkeypatch, access, offered, sent):
    """Saying "it can't" would be wrong: the person can allow it on the card."""
    owner_tools = records(owner)
    document = config.read_saved_configuration().document
    saved = document["servers"]["Notion"]["tools"]
    saved["catalog"]["agents_delete"] = {**next(iter(saved["catalog"].values())), "effect": "mutation"}
    saved["accepted_names"].append("agents_delete")
    presets.apply(saved, access)
    save(document, monkeypatch)
    invokable = [_suggest_apps()] if offered else []
    bridge, _invoke = build_tool_discovery_tools(owner_tools, context_tokens=32_768, families=scope.tool_families,
                                                 invokable=invokable)
    for query in ("synthesize", "narrate"):  # Also once its tools were listed.
        note = json.loads(bridge.func(query=query))["note"]
        assert ("For what Notion can't do yet, call suggest_apps (changes: true)" in note) is sent, note
        assert ("the user can allow more in Settings" in note) is (access == "read_only" and not offered), note


@pytest.mark.parametrize("granted", [["convai_read", "text_to_speech"], ["convai_read"]])
def test_the_search_and_the_turn_send_an_app_that_wasnt_allowed_it_to_one_card(elevenlabs, owner, monkeypatch, granted):
    """ElevenLabs connected with its default choice, asked for a voice agent: the turn context, the search with no
    answer and suggest_apps say one thing. Never that its tools are missing, nor another place to sign in."""
    from row_bot import agent
    from row_bot.tools.conversation_setup_tool import suggest_apps
    offered = _suggest_apps()
    here = records(owner)
    document = config.read_saved_configuration().document
    server = document["servers"]["api.elevenlabs.io"]
    server.update(auth={"mode": "oauth", "credential_ref": "a" * 32, "read_only": True}, sign_in_scopes={
        "credential_ref": "a" * 32, "asked": ["convai_read", "text_to_speech"], "granted": granted, "reads_only": True})
    tools = server["tools"]
    tools["catalog"]["create_agent"] = {**next(iter(tools["catalog"].values())), "name": "create_agent", "effect": "mutation"}
    tools["accepted_names"].append("create_agent")
    presets.apply(tools, "read_only")
    save(document, monkeypatch)
    monkeypatch.setattr(facts, "mcp_blockers", lambda *a, **k: [])
    monkeypatch.setattr("row_bot.threads.get_thread_apps_off", lambda conversation_id: [])
    monkeypatch.setattr("row_bot.tools.conversation_setup_tool._conversation_id", lambda: "chat")

    found = search(here, "ElevenLabs create a webhook", invokable=[offered])
    assert "For what ElevenLabs can't do yet, call suggest_apps (changes: true)" in found["note"]
    assert "missing" not in found
    told = next(field.text for field in agent._runtime_turn_fields(["row_bot_status"]) if field.key == "apps_reading")
    assert told.startswith("APPS THAT CAN'T DO EVERYTHING YET: ElevenLabs (") and "call suggest_apps (changes: true)" in told
    assert ("make speech; it can't" in told) is ("text_to_speech" in granted) and "or make other changes yet" in told, told
    card = json.loads(suggest_apps("ElevenLabs", changes=True))
    assert card["kind"] == "connect_apps" and card["names"] == ["ElevenLabs"] and card["allow"] == card["apps"]


def _suggest_apps():
    from langchain_core.tools import StructuredTool
    return ExternalToolRecord.from_tool(StructuredTool.from_function(func=lambda need: need, name="suggest_apps",
        description="Offer an app"), source="core", parent="conversation_setup")
