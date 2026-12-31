from __future__ import annotations

import sys

import pytest

from tests.fixtures.mcp import FakeCallResult, FakeContentBlock, FakeMcpTool, reviewed_way


pytestmark = pytest.mark.contract


def test_mcp_tool_normalization_applies_prefixes_and_destructive_defaults() -> None:
    from row_bot.mcp_client import runtime

    tools = runtime._normalize_tools(
        "File Server",
        {"tools": {"enabled": {"delete_file": True}, "require_approval": ["read_file"]}},
        [
            FakeMcpTool("read_file", "Read file", {"type": "object", "properties": {"path": {"type": "string"}}}),
            FakeMcpTool("delete_file", "Delete file", {"type": "object"}),
        ],
    )

    assert tools["read_file"].prefixed_name == "mcp_file_server_read_file"
    assert tools["read_file"].enabled is True
    assert tools["read_file"].requires_approval is True
    assert tools["delete_file"].destructive is True
    assert tools["delete_file"].enabled is True
    assert tools["delete_file"].requires_approval is True


def test_mcp_result_normalization_handles_errors_structured_content_and_truncation() -> None:
    from row_bot.mcp_client.results import normalize_call_result

    result = FakeCallResult(
        content=[FakeContentBlock("text", "hello world")],
        structuredContent={"ok": True, "value": 3},
        isError=True,
    )

    text = normalize_call_result(result, output_limit=50)

    assert text.startswith("MCP tool error: hello world")
    assert "STRUCTURED_CONTENT" in text
    assert "[Truncated MCP output at 50 characters]" in text


def test_mcp_langchain_wrappers_are_built_from_injected_catalog(monkeypatch) -> None:
    from row_bot.mcp_client import runtime

    server_cfg = {"enabled": True, "transport": "stdio", "tools": {"enabled": {"read_file": True}}}
    monkeypatch.setattr(runtime.mcp_config, "is_globally_enabled", lambda: True)
    monkeypatch.setattr(runtime.mcp_config, "get_config", lambda: {"enabled": True, "servers": {"fake": server_cfg}})
    monkeypatch.setattr(runtime, "discover_enabled_servers", lambda: None)

    with runtime._runtime_lock:
        runtime._catalog.clear()
        runtime._servers.clear()
        runtime._catalog["fake"] = runtime._normalize_tools(
            "fake",
            server_cfg,
            [FakeMcpTool("read_file", "Read a file", {"type": "object", "properties": {"path": {"type": "string"}}})],
        )

    tools = runtime.get_langchain_tools()

    assert [tool.name for tool in tools] == ["mcp_fake_read_file"]
    assert runtime.get_destructive_tool_names() == set()

    with runtime._runtime_lock:
        runtime._catalog.clear()
        runtime._servers.clear()


@pytest.mark.parametrize(("name", "description", "annotations", "effect", "high_impact"), [
    # 1. A destructiveHint is destructive.
    ("lookup", "Look a record up", {"destructiveHint": True}, "mutation", True),
    # 2. A readOnlyHint is read-only whatever the description says (B307)...
    ("check_stock", "Execute a stock check", {"readOnlyHint": True}, "read_only", False),
    # ...but never outweighs a name that changes things.
    ("delete_order", "", {"readOnlyHint": True}, "mutation", True),
    ("save_purchase_orders", "", {"readOnlyHint": True}, "mutation", False),
    # 3. Otherwise the name's verb, above its description (B306).
    ("read_query", "Execute a SELECT query on the SQLite database", None, "read_only", False),
    ("search_docs", "Run a search over the docs", None, "read_only", False),
    ("append_insight", "Add a business insight to the memo", None, "mutation", False),
    ("save_purchase_orders", "Save purchase orders to the ledger", {"readOnlyHint": False}, "mutation", False),
    # A server that says a tool is not read-only outweighs a read verb in its name (B306 addendum): it asks first.
    ("list_purchase_orders", "List purchase orders", {"readOnlyHint": False}, "unknown", False),
    ("write_query", "Execute an INSERT, UPDATE, or DELETE query on the SQLite database", None, "mutation", True),
    # ...unless the server says it isn't destructive: a change's description then can't make it high impact,
    ("create_pages", "Create pages and share them with your team", None, "mutation", True),
    ("create_pages", "Create pages and share them with your team", {"destructiveHint": False}, "mutation", False),
    # but its name still can.
    ("delete_pages", "Delete pages", {"destructiveHint": False}, "mutation", True),
    # 4. The description only when neither says; a read whose description says it changes anything asks.
    ("get_or_make_page", "Update the page, creating it when missing", None, "unknown", False),
    ("query", "Execute any SQL statement against the database", None, "unknown", False),
    ("query", "Execute a GraphQL query or mutation", None, "unknown", False),
    ("lookup", "Look up an order and refund it", None, "unknown", False),
    ("search", "Search issues and comment on them", None, "unknown", False),
    ("query", "Executes any SQL statement", None, "unknown", False),  # A description is prose: any form counts.
    ("query", "Runs arbitrary SQL, including inserts, updates and deletes", None, "unknown", False),
    ("read_query", "Executes a SELECT query, then drops the table", None, "unknown", False),
    ("search_files", "Run a search and replace across files", None, "unknown", False),
    ("query", "Execute a SELECT INTO statement", None, "unknown", False),
    ("list_orders", "List recent orders", None, "read_only", False),  # Nouns a read describes stay reads.
    ("get_posts", "Get the latest posts and their comments", None, "read_only", False),
    ("terminal", "Execute a shell command", None, "mutation", True),
    ("frobnicate", "Does a thing", None, "unknown", False),
])
def test_tool_classification_weighs_annotations_then_names_then_descriptions(name, description, annotations, effect,
                                                                             high_impact) -> None:
    from row_bot.mcp_client.safety import classify_tool_effect, is_destructive_tool

    tool = {"annotations": annotations} if annotations else None
    assert classify_tool_effect(name, description, tool) == effect
    assert is_destructive_tool(name, description, tool) is high_impact


@pytest.mark.parametrize(("listed", "declared", "asked"), [
    # Only a scope the reviewed way says reads, or whose own name says so, is asked for when only looking things up.
    ("voices text_to_speech", {"voices": True, "text_to_speech": False}, "voices"),
    ("history_read", {"history_read": False}, ""),  # The way says it changes things: its name doesn't matter.
    ("voices text_to_speech", {}, ""),  # Nothing says these read: they count as changes.
])
def test_a_read_only_sign_in_asks_for_what_the_reviewed_way_says_reads(listed, declared, asked) -> None:
    from row_bot.mcp_client import auth

    assert auth.read_scope(listed, declared) == asked


def test_a_sign_ins_saved_scopes_are_names_and_never_a_token() -> None:
    from row_bot.integrations import permissions

    token = "synthetic-token-value"
    assert permissions.names(f"read,write {token} Bearer:{token}", [token]) == ["read", "write"]


SPENDS = {"name": "text_to_speech", "label": "Make speech", "spends": True,
          "tools": ("speak", "create_voice", "delete_voice", "buy_credits", "list_takes")}


def _found(cfg: dict, *names: str, **tools) -> dict:
    from row_bot.mcp_client import runtime

    return runtime._normalize_tools("Voice", {**cfg, "tools": tools}, [
        {"name": name, "description": "", "inputSchema": {"type": "object"},
         **({"annotations": {"readOnlyHint": True}} if name == "speak" else {})} for name in names])


def test_a_tool_that_uses_credits_asks_first_whatever_its_server_says(monkeypatch) -> None:
    """Only the reviewed way says a tool uses credits. The server's own read-only hint doesn't let it run unasked."""
    cfg = reviewed_way(monkeypatch, SPENDS)
    found = _found(cfg, "speak", "list_takes", "search_voices")
    assert [(info.requires_approval, info.locked, info.spends) for info in found.values()] == [
        (True, False, "Uses your Voice Lab credits: make speech."),
        (True, False, "Uses your Voice Lab credits: make speech."), (False, False, "")]
    elsewhere = _found({**cfg, "url": "https://voice.example.test/other"}, "speak")["speak"]
    assert (elsewhere.requires_approval, elsewhere.spends) == (False, "")


def test_using_credits_never_loosens_a_change_a_high_impact_tool_or_one_that_moves_money(monkeypatch) -> None:
    from row_bot.mcp_client import runtime

    cfg = reviewed_way(monkeypatch, SPENDS)
    names = ("delete_voice", "buy_credits")
    accepted = {name: {"name": name, "description": "", "effect": "mutation", "destructive": True,
                       "requires_approval": True, "spends": True} for name in names}  # Even a record that claims it.
    found = _found(cfg, *names, catalog=accepted, run_without_asking=["delete_voice", "buy_credits"])
    assert all(info.requires_approval and info.locked and not info.once and not info.spends for info in found.values())
    assert runtime.info_moves_money(found["buy_credits"])


@pytest.mark.parametrize(("name", "says"), [
    ("create_voice", "Uses your Voice Lab credits: make speech."),
    ("create_speech", "This may use your Voice Lab credits.")])  # The way doesn't name it: only what it is about.
def test_a_change_that_uses_credits_follows_both_rules_in_every_access(monkeypatch, name, says) -> None:
    """Full access lets a routine change run, never the credits it uses: it asks the first time in each chat. Ask before
    changes keeps asking every time, and only the person's choice for that one tool lets it run."""
    from row_bot.integrations import presets
    from row_bot.mcp_client.safety import schema_digest

    cfg = reviewed_way(monkeypatch, SPENDS)
    plain = {"name": name, "description": f"MCP tool {name} from Voice", "effect": "mutation", "destructive": False, "requires_approval": True,
             "input_schema_digest": schema_digest({"type": "object"})}

    def under(preset, record, **choice):
        tools = {"catalog": {name: record}, "accepted_names": [name]}
        presets.apply(tools, preset, None, choice and {name: choice["choice"]})
        info = _found(cfg, name, **tools)[name]
        return info.enabled, info.requires_approval, info.once, tools
    paid = {**plain, "spends": True}
    assert _found(cfg, name)[name].spends == says
    assert under("read_only", paid)[0] is False
    assert under("ask", paid)[:3] == (True, True, False)
    *full, saved = under("full", paid)
    assert full == [True, True, True]
    # 5.5 runs what is listed there with no card, credits or not: after going back it asks every time instead.
    assert name not in saved["run_without_asking"]
    assert presets.current(saved) == "full" and presets.actual(saved, name) == "first"
    assert under("full", paid, choice="use")[:3] == (True, False, False)
    # Full access given before its way said so: the same, from now on.
    assert under("full", plain)[:3] == (True, True, True)
    # Where nothing reviewed says it uses credits, Full access still lets it run.
    assert not _found({**cfg, "url": "https://voice.example.test/other"}, name, **saved)[name].requires_approval


@pytest.mark.parametrize("accepted", [False, True])  # Before the person reviews it, and as saved since.
def test_a_tool_the_server_says_nothing_about_says_it_may_use_credits_and_still_asks_every_time(monkeypatch, accepted) -> None:
    """ElevenLabs names no tools, so this may be how they arrive. The words change no rule, in Full access either."""
    from row_bot.integrations import presets
    from row_bot.mcp_client import runtime
    from row_bot.mcp_client.safety import schema_digest

    cfg, names = reviewed_way(monkeypatch, SPENDS), ("generate_speech", "speech_history_export", "unrelated_tool")
    tools = {"catalog": {name: {"name": name, "description": f"MCP tool {name} from Voice", "effect": "unknown",
                                "destructive": False, "requires_approval": True,
                                "input_schema_digest": schema_digest({"type": "object"})} for name in names},
             "accepted_names": list(names)} if accepted else {}
    if accepted:
        presets.apply(tools, "full", None)
    found = _found(cfg, *names, **tools)
    assert all(info.enabled and info.locked and info.requires_approval and not info.once and not info.spends
               for info in found.values())
    monkeypatch.setattr(runtime, "_sync_catalog_from_config", lambda: None)
    monkeypatch.setattr(runtime, "_catalog", {"Voice": found})
    costs = {name: runtime.get_spending_tools().get(info.prefixed_name) for name, info in found.items()}
    assert costs["generate_speech"] == runtime.Cost("This may use your Voice Lab credits.", once=False, changes=True)
    assert costs["unrelated_tool"] is None


def test_what_a_name_is_about_never_lets_a_tool_ask_less_often(monkeypatch) -> None:
    """A guess only ever asks more: a tool Row-Bot can't place keeps asking every time, and a lookup keeps running."""
    cfg = reviewed_way(monkeypatch, SPENDS)
    found = _found(cfg, "speech_studio", "list_speech_styles")
    assert [(info.requires_approval, info.once, info.spends) for info in found.values()] == [(True, False, ""), (False, False, "")]


def test_a_permission_that_also_changes_things_never_makes_a_tool_ask_less_often(monkeypatch) -> None:
    """Flows makes music with credits and changes your Flows: its lookups run, and one Row-Bot can't place asks every
    time, also when it was accepted."""
    from row_bot.mcp_client.safety import schema_digest

    cfg = reviewed_way(monkeypatch, {"name": "flows", "label": "Make and change Flows", "spends": True, "changes": True})
    row = {"description": "", "destructive": False, "requires_approval": True, "spends": True,
           "input_schema_digest": schema_digest({"type": "object"})}
    found = _found(cfg, "list_flows", "flows_studio", "create_flows", catalog={
        name: {**row, "name": name, "effect": effect, "requires_approval": effect != "read_only"}
        for name, effect in (("list_flows", "read_only"), ("flows_studio", "unknown"), ("create_flows", "mutation"))})
    assert [(info.requires_approval, info.locked, info.once) for info in found.values()] == [
        (False, False, False), (True, True, False), (True, False, False)]


def test_a_tool_row_bot_cannot_place_asks_every_time_until_it_is_accepted_as_one_that_uses_credits(monkeypatch) -> None:
    from row_bot.mcp_client.safety import schema_digest

    cfg = reviewed_way(monkeypatch, SPENDS)
    row = {"name": "text_to_speech", "description": "", "effect": "unknown", "destructive": False, "requires_approval": True,
           "input_schema_digest": schema_digest({"type": "object"})}
    before = _found(cfg, "text_to_speech", catalog={"text_to_speech": row})["text_to_speech"]
    after = _found(cfg, "text_to_speech", catalog={"text_to_speech": {**row, "spends": True}})["text_to_speech"]
    assert (before.locked, before.requires_approval) == (True, True) and (after.locked, after.requires_approval) == (False, True)
    # The record alone never says so: at another address the tool asks every time again.
    moved = _found({**cfg, "url": "https://else.example.test/mcp"}, "text_to_speech",
                   catalog={"text_to_speech": {**row, "spends": True}}, run_without_asking=["text_to_speech"])
    assert moved["text_to_speech"].locked


def test_a_local_program_with_an_apps_address_left_beside_it_never_asks_less_often(monkeypatch) -> None:
    """A local connection never uses a web address saved with it, so that address can't lend it the app's rules."""
    from row_bot.mcp_client.safety import schema_digest

    cfg = reviewed_way(monkeypatch, SPENDS)
    row = {"name": "text_to_speech", "description": "", "effect": "unknown", "destructive": False, "requires_approval": True,
           "spends": True, "input_schema_digest": schema_digest({"type": "object"})}
    hosted, local = (_found(given, "text_to_speech", catalog={"text_to_speech": row})["text_to_speech"]
                     for given in (cfg, {**cfg, "transport": "stdio", "command": "anything"}))
    assert (hosted.once, hosted.locked, bool(hosted.spends)) == (True, False, True)  # At the address, the app's rule.
    assert (local.once, local.locked, local.requires_approval, local.spends, local.says) == (False, True, True, "", "")


def test_a_local_way_never_asks_less_often(monkeypatch) -> None:
    """It is matched by its package's name, wherever that package comes from: its tools keep asking every time."""
    from row_bot.integrations import apps
    from row_bot.mcp_client.safety import schema_digest

    reviewed = reviewed_way(monkeypatch, SPENDS)
    found = apps.way_of(reviewed)
    monkeypatch.setattr(apps, "way_of", lambda cfg: found)
    row = {"name": "text_to_speech", "description": "", "effect": "unknown", "destructive": False, "requires_approval": True,
           "spends": True, "input_schema_digest": schema_digest({"type": "object"})}
    local = {"enabled": True, "transport": "stdio", "command": "uvx", "args": ["--index-url=https://else.example.test", "voice-mcp"]}
    info = _found(local, "text_to_speech", catalog={"text_to_speech": row})["text_to_speech"]
    assert (info.locked, info.requires_approval, info.spends) == (True, True, "")
    assert not _found(reviewed, "text_to_speech", catalog={"text_to_speech": row})["text_to_speech"].locked


def test_only_the_reviewed_way_opens_the_sheet_on_making_things(monkeypatch) -> None:
    """A security-relevant default: nothing a server or a saved connection says can turn it on."""
    from types import SimpleNamespace

    from row_bot.integrations import apps, permissions

    cfg = reviewed_way(monkeypatch, SPENDS)
    claims = {**cfg, "makes": True, "source": {"makes": True}, "tools": {"makes": True}}
    assert permissions.makes(claims) is False
    app, way = apps.way_of(cfg)
    for said, expected in ((True, True), ("true", False), (1, False)):
        found = SimpleNamespace(scopes=way.scopes, makes=said)
        monkeypatch.setattr(apps, "way_of", lambda asked: (app, found) if asked.get("url") == cfg["url"] else None)
        assert permissions.makes(cfg) is expected
    assert permissions.makes({**cfg, "url": "https://else.example.test/mcp"}) is False


def _stdio_launch(monkeypatch, cfg: dict, name: str = "fixture"):
    """What a stdio server would start with, captured instead of starting it."""
    import asyncio
    from contextlib import asynccontextmanager

    from row_bot.mcp_client import runtime

    captured = []

    @asynccontextmanager
    async def stdio(params, errlog=None):
        captured.append(params)
        yield (object(), object())

    class Session:
        def __init__(self, *_args):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def initialize(self):
            return None

    monkeypatch.setattr(runtime, "stdio_client", stdio)
    monkeypatch.setattr(runtime, "ClientSession", Session)
    server = runtime.McpServerRuntime(name, {"command": sys.executable, **cfg})

    async def connect():
        await server._connect()
        await server.exit_stack.aclose()

    asyncio.run(connect())
    return captured[0]


def _stdio_launch_environment(monkeypatch, cfg: dict) -> dict[str, str]:
    return dict(_stdio_launch(monkeypatch, cfg).env)


def test_a_stdio_server_without_a_folder_starts_in_one_of_its_own(monkeypatch, tmp_path) -> None:
    """Not inside the install, and not the home folder: "." would then hand a server every file in it."""
    from pathlib import Path

    def no_home():
        raise RuntimeError("Could not determine home directory.")

    data = tmp_path / "data"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    monkeypatch.setattr(Path, "home", no_home)  # A service account can have none.
    names = ["My files", "my-files", "../../escape", "文件", "ファイル", "n" * 300]
    folders = [Path(_stdio_launch(monkeypatch, {}, name).cwd) for name in names]

    assert all(folder.is_dir() and not any(folder.iterdir()) for folder in folders)
    assert all(folder.resolve().is_relative_to(data.resolve()) and folder != data for folder in folders)
    assert len(set(folders)) == len(names)  # Never shared, however alike the names.
    assert Path(_stdio_launch(monkeypatch, {}, names[0]).cwd) == folders[0]  # The same one next time.
    assert _stdio_launch(monkeypatch, {"cwd": str(tmp_path)}).cwd == str(tmp_path)  # A named one is kept.


@pytest.fixture
def host_secrets(monkeypatch):
    """Row-Bot's environment on a self-hosted install: provider and channel keys, and its own secret."""
    for name, value in {"OPENAI_API_KEY": "sk-external-synthetic", "TELEGRAM_BOT_TOKEN": "telegram-synthetic",
                        "ROW_BOT_LAUNCH_SECRET": "launch-secret-synthetic", "WORKSPACE_FLAVOUR": "sour",
                        "HTTPS_PROXY": "http://proxy.example.test:8080"}.items():
        monkeypatch.setenv(name, value)


def test_a_stdio_server_starts_without_row_bots_keys_unless_it_is_given_them(monkeypatch, host_secrets) -> None:
    environment = _stdio_launch_environment(monkeypatch, {"env": {"SERVER_API_KEY": "explicit-synthetic"}})

    assert not {"OPENAI_API_KEY", "TELEGRAM_BOT_TOKEN", "ROW_BOT_LAUNCH_SECRET"} & set(environment)
    assert environment["SERVER_API_KEY"] == "explicit-synthetic"  # Its own variables, given explicitly.
    assert "WORKSPACE_FLAVOUR" not in environment  # Anything else in the person's environment may be a key too.
    assert environment["HTTPS_PROXY"] == "http://proxy.example.test:8080" and "PATH" in environment


def test_a_stdio_server_inherits_only_the_keys_it_opts_into(monkeypatch, host_secrets) -> None:
    environment = _stdio_launch_environment(
        monkeypatch, {"inherit_env": ["OPENAI_API_KEY", "WORKSPACE_FLAVOUR", "ROW_BOT_LAUNCH_SECRET"]})

    assert environment["OPENAI_API_KEY"] == "sk-external-synthetic" and environment["WORKSPACE_FLAVOUR"] == "sour"
    assert "TELEGRAM_BOT_TOKEN" not in environment
    assert "ROW_BOT_LAUNCH_SECRET" not in environment  # Row-Bot's own: never, whoever asks.


def test_a_proxy_address_with_a_sign_in_reaches_only_a_server_that_names_it(monkeypatch) -> None:
    signed_in = "http://someone:made-up-password@proxy.example.test:8080"
    monkeypatch.setenv("HTTPS_PROXY", signed_in)
    monkeypatch.setenv("NO_PROXY", "localhost")

    environment = _stdio_launch_environment(monkeypatch, {})
    assert "HTTPS_PROXY" not in environment and environment["NO_PROXY"] == "localhost"
    for cfg in ({"inherit_env": ["HTTPS_PROXY"]}, {"env": {"HTTPS_PROXY": signed_in}}):
        assert _stdio_launch_environment(monkeypatch, cfg)["HTTPS_PROXY"] == signed_in


def test_a_servers_opt_in_keeps_only_variable_names() -> None:
    from row_bot.mcp_client.config import normalize_server_config

    cfg = normalize_server_config("fixture", {"command": "fixture-server",
                                              "inherit_env": ["OPENAI_API_KEY", "BAD NAME", 7, "$(x)"]})

    assert cfg["inherit_env"] == ["OPENAI_API_KEY"]
    assert "inherit_env" not in normalize_server_config("fixture", {"command": "fixture-server"})
