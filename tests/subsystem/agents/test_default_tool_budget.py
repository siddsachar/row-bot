"""The tools a plain chat sends with every model call stay within a budget (B1).

Every bound tool's schema goes with every model call: a local model reads all of it before the first
word and a cloud call pays for it. These tests build Row-Bot's real tool assembly (``get_agent_graph``
over its own default tools, the browser and chart modules included, and its bundled skills) for a plain
chat: a 200K cloud model, Ask, no code folder, no apps. Nothing reaches a provider.

The tools offered on demand stay reachable: by name, or through tool_search and tool_invoke, with the
same approvals. Raising the budget is a deliberate change: edit ``BUDGET`` below, so a reviewer sees it.
"""
from __future__ import annotations

import contextvars
import importlib
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.helpers.snapshots import assert_matches_snapshot

pytestmark = pytest.mark.subsystem

# Provider-facing characters: about 9,500 tokens at four characters a token. The plan aimed at 32,000; the
# owner chose about 36,000 to keep the helper, page, wait, process and setup tools bound, with room for the
# next few tools: the plain chat was 35,920 when this was set (16 Nov 2026). Raised to 39,000 (4 Dec 2026, 5.4.1)
# to bind sandbox (1,848 characters, its detail in its help action): offered on demand, the model reached for one
# in 3 of 15 runs where the person wanted something tried or shown safely; bound, in 13 to 15 of 15. Raised to 40,000
# (18 Dec 2026, 5.5.2) for workspace_edit_file and the write tool's stop (about 830 characters): without a way to edit
# part of a file, a model rewrote a 2,003-line file with its first 25 lines (GitHub #1495). Raised to 40,424
# (22 Dec 2026, 5.6 W2), the smallest raise, for watch_video (764 characters), after trimming analyze_image's
# video wording and the documents and web search descriptions (40,754 -> 40,424): analyze_image saw a whole
# video as a few stills, so a brief moment was missed; watch_video looks at a chosen stretch at a chosen rate.
# Lowered to 36,147 (22 Dec 2026, 5.6, tools audit WP2) to lock the saving: ten follow-ups went on demand and are
# bound once their state exists (a helper's status and wait while it runs, a page's update and read, a process's
# check and stop, the waits' list and stop); a file's copy and move stay on demand. Lowered to 34,808 (22 Dec
# 2026, 5.6, WP8): Row-Bot's own tools are sent without defaults that only say "not given" ("", 0, false or
# [], where sending it is the same as leaving the field out), measured as sent (provider_tool). Raised to 34,950
# (22 Dec 2026, 5.6, tools audit WP3), +142: one web_search(query, source) is bound where duckduckgo was, and
# wikipedia, arxiv and youtube_search (on demand, 1,894 characters) are its sources.
# Lowered to 34,750 (22 Dec 2026, tools audit WP3b), -200: row_bot_status 'docs' replaced row_bot_docs; the agent's
# wiki_rebuild and wiki_stats are gone (Settings › Memory & documents, and the vault's numbers in 'memory').
# Lowered to 34,640 (22 Dec 2026, tools audit WP3c), -110: code_folder(action=create|use|clone) replaced
# create_code_folder and use_code_folder (bound) and clone_repository (on demand).
# Raised to 34,750 (23 Dec 2026, tools audit WP3d b), +110: read_url reads a YouTube link as its transcript (a
# language argument and one sentence) while YouTube is on, and youtube_transcript (on demand) is gone.
# Lowered to 34,621 (23 Dec 2026, tools audit WP3d a), -129: weather, row_bot_proposal and search_conversations with no
# query replaced six tools (on demand, so tool_search's catalog names four fewer).
# Raised to 34,626 (24 Dec 2026, 5.6), +5: tool_search's catalog names media_delete (deleting a chat's file, on
# demand).
# Raised to 34,867 (25 Dec 2026, 5.6 H4), +241, the smallest raise: documents takes a mode and a document, so a
# question about a whole document (every deadline, what it is about) no longer gets five passages of it.
# Then 34,910 (+43, 5.6 H5): documents says to cite a passage by its link. qwen3.8:27b linked the right page in 25 of
# 36 answers with that line and 6 of 28 without it.
BUDGET = 34_910
SNAPSHOT = Path(__file__).resolve().parents[2] / "snapshots" / "tools" / "plain_chat_tool_set.txt"
# The same chat with a code folder (23 Dec 2026, 5.6, tools audit WP7): its Git and sandbox steps are on demand,
# and developer_preview_patch and developer_git_status became developer_apply_patch's dry run and
# developer_workspace_info: 45,584 -> 41,056. Then 41,211 (+155) on top of WP3d: read_url's YouTube transcript
# (+139), and search_conversations listing with no query and tool_search's shorter catalog (+16).
# Then 41,450 (+239) for the documents tool's modes (H4), as above.
# Then 41,486 (+36) for that tool's citation line (H5), as above.
CODE_FOLDER_BUDGET = 41_486
CODE_FOLDER_SNAPSHOT = SNAPSHOT.with_name("code_folder_tool_set.txt")
OPTIONAL_DEFAULT_MODULES = ("row_bot.tools.developer_tool", "row_bot.tools.chart_tool", "row_bot.tools.browser_tool")
MODEL = "anthropic:claude-test"


def _chars(tool) -> int:
    """A tool's size as the provider is sent it."""
    from row_bot.providers.tool_schema import provider_tool

    return len(json.dumps(provider_tool(tool), ensure_ascii=False, sort_keys=True))


class PlainChat:
    """One conversation on a 200K cloud model over Row-Bot's default tools, under an approval level."""

    def __init__(self, agent, monkeypatch, enabled: list[str]) -> None:
        self.agent = agent
        self.enabled = enabled
        self.approval = "approve"
        self.allowlist: tuple[str, ...] | None = None
        self.app_scope: dict | None = None  # this chat's apps switched off, as integrations.scope gives it
        self.thread_id = f"plain-chat-{uuid.uuid4().hex[:8]}"
        self.asked: list[str] = []
        readiness = SimpleNamespace(provider_id="anthropic", runtime_model="claude-test", capability_source="test",
                                    confidence="high", transport="anthropic")
        monkeypatch.setattr(agent, "get_context_size", lambda *args, **kwargs: 200_000)
        monkeypatch.setattr(agent, "get_current_model", lambda: MODEL)
        monkeypatch.setattr(agent, "is_cloud_model", lambda model: True)
        monkeypatch.setattr(agent, "get_cloud_provider", lambda model: "anthropic")
        monkeypatch.setattr(agent, "_ensure_agent_mode_ready", lambda model_name: readiness)
        monkeypatch.setattr(agent, "_get_llm_for_reasoning_plan", lambda *args, **kwargs: object())
        monkeypatch.setattr(agent, "create_react_agent", lambda **kwargs: SimpleNamespace(**kwargs))
        monkeypatch.setattr(agent, "_has_code_folder", lambda: False)
        # Row-Bot's own tools only: no plugin, channel or app tools another test may have left registered.
        monkeypatch.setattr("row_bot.plugins.registry.get_langchain_tools",
                            lambda allow_names=None, refresh_mcp=True: [])
        monkeypatch.setattr("row_bot.plugins.registry.get_destructive_names", lambda allow_names=None: set())
        monkeypatch.setattr("row_bot.channels.registry.running_channels", lambda: [])
        monkeypatch.setattr("row_bot.mcp_client.runtime.get_langchain_tools",
                            lambda allow_names=None, refresh=True: [])
        # The approval card: recorded and answered yes, as the person would.
        monkeypatch.setattr(agent, "interrupt", lambda payload: self.asked.append(payload["tool"]) or True)

    def run(self, work):
        """*work(graph, on_demand)* inside this chat's turn, on its own context."""
        def turn():
            self.agent._set_active_runtime_context(
                thread_id=self.thread_id, runtime_surface="normal_chat", requested_runtime_mode="agent",
                selected_runtime_mode="agent", approval_mode=self.approval, generation_id=f"{self.thread_id}-turn",
                model_override=MODEL, enabled_tool_names=tuple(self.enabled), tool_allowlist=self.allowlist,
                app_scope=self.app_scope,
            )
            graph = self.agent.get_agent_graph(list(self.enabled), tool_allowlist=self.allowlist)
            return work(graph, dict(self.agent._current_on_demand_tools_var.get()))
        return contextvars.copy_context().run(turn)

    def graph(self):
        return self.run(lambda graph, on_demand: (graph.tools.tools_by_name, on_demand))


@pytest.fixture
def plain_chat(tmp_path, monkeypatch, reload_for_data_dir):
    agent, _activation, skills = reload_for_data_dir(
        tmp_path / "data", "row_bot.agent", "row_bot.skills_activation", "row_bot.skills")
    import row_bot.tools as tool_package
    from row_bot.tools import registry

    for name in OPTIONAL_DEFAULT_MODULES:
        importlib.import_module(name)
    registry.set_tool_config("filesystem", "workspace_root", str(tmp_path / "workspace"))
    skills.load_skills()
    # Row-Bot's own default tools, as a new installation enables them (accounts not connected).
    modules = set(tool_package._CORE_TOOL_MODULES) | set(OPTIONAL_DEFAULT_MODULES)
    enabled = [owner.name for owner in registry.get_all_tools()
               if owner.enabled_by_default and type(owner).__module__ in modules]
    agent.clear_agent_cache()
    yield PlainChat(agent, monkeypatch, enabled)
    agent.clear_agent_cache()


def _on_record(bound: dict, on_demand: dict, snapshot: Path) -> int:
    """Record a chat's bound tools with their sizes, and what it offers on demand; return the bound total."""
    sizes = {name: _chars(tool) for name, tool in sorted(bound.items())}
    total = sum(sizes.values())
    lines = [f"{name}: {chars}" for name, chars in sizes.items()]
    lines.append(f"TOTAL ({len(sizes)} tools): {total}")
    lines.append(f"ON DEMAND ({len(on_demand)} tools): {', '.join(sorted(on_demand))}")
    assert_matches_snapshot(snapshot, "\n".join(lines) + "\n")
    return total


def test_a_plain_chats_tool_set_is_on_record_and_within_the_budget(plain_chat):
    total = _on_record(*plain_chat.graph(), SNAPSHOT)

    assert total <= BUDGET, f"The plain-chat tool block is {total} characters, over its {BUDGET} budget."


def test_a_code_folder_chats_tool_set_is_on_record_and_within_its_budget(plain_chat, monkeypatch):
    monkeypatch.setattr(plain_chat.agent, "_has_code_folder", lambda: True)
    total = _on_record(*plain_chat.graph(), CODE_FOLDER_SNAPSHOT)

    assert total <= CODE_FOLDER_BUDGET, f"A code folder's tool block is {total} characters, over {CODE_FOLDER_BUDGET}."


def test_every_tool_offered_on_demand_is_named_once_in_tool_searchs_catalog(plain_chat):
    bound, on_demand = plain_chat.graph()
    catalog = bound["tool_search"].description.split("\nRow-Bot's tools, by group:\n", 1)[1]
    named = [name.strip() for line in catalog.splitlines() for name in line.split(": ", 1)[-1].split(",")]

    assert sorted(named) == sorted(on_demand)
    assert not set(on_demand) & set(bound)
    assert plain_chat.graph()[0]["tool_search"].description == bound["tool_search"].description  # turn to turn


def test_a_tool_offered_on_demand_runs_when_called_by_its_own_name(plain_chat):
    """F11: a deferred tool (speak, in the sound group) is reached by its name without tool_invoke."""
    seen: list[str] = []

    def call_by_name(graph, on_demand):
        assert "speak" in on_demand and "speak" not in graph.tools.tools_by_name
        request = SimpleNamespace(
            tool=None,
            tool_call={"name": "speak", "args": {"text": "Hello"}, "id": "call-1"},
            override=lambda **change: SimpleNamespace(tool=change["tool"], tool_call=request.tool_call),
        )
        plain_chat.agent._wrap_platform_tool_call(request, lambda req: seen.append(req.tool.name) or "ran")

    plain_chat.run(call_by_name)

    assert seen == ["speak"]


def test_the_prompt_says_row_bot_acts_on_itself_only_where_it_can(plain_chat, monkeypatch):
    """qwen3.8:27b answered "Back up Row-Bot before I update" by looking for Row-Bot's data folder in the shell,
    never searching for the tool that does it. A read-only Agent Profile sees that tool and is refused it."""
    agent = plain_chat.agent

    def guidance() -> str:
        return plain_chat.run(lambda graph, on_demand: agent._agent_runtime_guidance(agent._current_tool_group_names()))

    said = guidance()
    assert "ROW-BOT ITSELF" in said and "a backup" in said and "row_bot_update_setting (tool_search finds it)" in said
    assert guidance() == said  # turn to turn

    snapshot = agent._dispatch_profile_snapshot
    monkeypatch.setattr(agent, "_dispatch_profile_snapshot", lambda: {"tool_policy_json": {"capability": "read_only"}})
    assert "ROW-BOT ITSELF" not in guidance()
    monkeypatch.setattr(agent, "_dispatch_profile_snapshot", snapshot)
    plain_chat.allowlist = ("sound", "task")
    assert "ROW-BOT ITSELF" not in guidance()
    plain_chat.allowlist = None
    plain_chat.enabled = [name for name in plain_chat.enabled if name != "row_bot_status"]
    assert "ROW-BOT ITSELF" not in guidance()


def test_searching_again_for_a_found_tool_says_to_call_it_and_a_search_loop_ends_the_turn(plain_chat):
    """A qwen3.8:27b run searched for row_bot_docs 118 times, saying each time it would call it. The search
    says how to call what it found; searching again says so plainly; a fifth identical search ends the turn."""
    from row_bot import agent_budget
    from row_bot.agent_budget import AgentNoProgress, ExecutionBudget, activate_execution_budget, pre_model_budget_hook

    def turn_state():
        return {"messages": [], "execution_budget": ExecutionBudget(
            max_iterations=20, logical_turn_id="turn", budget_id=f"budget-{uuid.uuid4().hex}").to_state()}

    def search_in_a_loop(graph, on_demand):
        search = graph.tools.tools_by_name["tool_search"]
        state = turn_state()
        before = agent_budget._ACTIVE_BUDGET_ID.set("")  # Both turns end with the test: neither is left active.
        try:
            activate_execution_budget(state["execution_budget"])
            replies = [json.loads(search.invoke({"query": "speak", "limit": 1})) for _ in range(5)]
            with pytest.raises(AgentNoProgress):
                pre_model_budget_hook(state)
            activate_execution_budget(turn_state()["execution_budget"])  # the next turn starts afresh
            return replies, json.loads(search.invoke({"query": "speak", "limit": 1}))
        finally:
            agent_budget._ACTIVE_BUDGET_ID.reset(before)

    replies, next_turn = plain_chat.run(search_in_a_loop)

    first, again = replies[0], replies[1]
    assert first["results"][0]["name"] == "speak" and "input_schema" in first["results"][0]
    assert 'tool_invoke(name="speak", arguments={...})' in first["next"]
    assert again["results"] == first["results"], "its schema once more: the first may be shortened by now"
    assert "don't search again" in again["next"] and 'tool_invoke(name="speak"' in again["next"]
    assert [reply.get("error_code") for reply in replies[3:]] == ["repeated_action_blocked", "no_progress"]
    assert "input_schema" in next_turn["results"][0]


@pytest.mark.parametrize("low_latency", ["0", "1"])
def test_a_destructive_tool_found_by_search_asks_on_the_same_card(plain_chat, monkeypatch, low_latency):
    """Security: deferring a tool never removes its approval. task_delete, found with tool_search and run
    through tool_invoke, asks the person exactly as it did when it was bound."""
    monkeypatch.setenv("ROW_BOT_LOW_LATENCY", low_latency)

    def search_and_invoke(graph, on_demand):
        bound = graph.tools.tools_by_name
        found = json.loads(bound["tool_search"].invoke({"query": "delete a task", "limit": 5}))["results"]
        assert "task_delete" in [result["name"] for result in found]
        return bound["tool_invoke"].invoke({"name": "task_delete", "arguments": {"task_id": "missing"}})

    result = plain_chat.run(search_and_invoke)

    assert plain_chat.asked == ["task_delete"]  # the card came before the tool ran
    assert "not found" in str(result)


def test_tool_invoke_runs_a_bound_tool_through_its_own_gates(plain_chat):
    """A K2 qwen run lost calls to tool_invoke naming a tool it already had: it runs that tool, the same wrapped
    tool as a direct call, so a gated one still asks first."""
    def invoke_bound(graph, on_demand):
        bound = graph.tools.tools_by_name
        assert {"calculate", "delete_memory"} <= set(bound) and not {"calculate", "delete_memory"} & set(on_demand)
        invoke = bound["tool_invoke"]
        from row_bot import memory

        saved = memory.save_memory("fact", "Blue teapot", "The blue teapot holds nine cups.")
        return (invoke.invoke({"name": "calculate", "arguments": {"expression": "6 * 7"}}),
                invoke.invoke({"name": "delete_memory", "arguments": {"memory_id": saved["id"]}}))

    worked, deleted = plain_chat.run(invoke_bound)

    assert "42" in str(worked)
    assert plain_chat.asked == ["delete_memory"]  # the card came before the tool ran
    assert "unknown_tool" not in str(deleted)


def test_tool_invoke_of_a_name_that_does_not_exist_says_so_and_names_the_nearest(plain_chat):
    def invoke_unknown(graph, on_demand):
        invoke = graph.tools.tools_by_name["tool_invoke"]
        return [json.loads(invoke.invoke({"name": name, "arguments": {}})) for name in ("shell_exec", "frobnicate")]

    near, unknown = plain_chat.run(invoke_unknown)

    assert near["error"] == {"code": "unknown_tool", "message": near["error"]["message"]}
    assert near["error"]["message"].startswith("There is no tool named shell_exec, and nothing ran. Did you mean "
                                               "run_command(")
    assert unknown["error"]["message"] == ("There is no tool named frobnicate, and nothing ran. Use one of your "
                                           "tools, or tool_search to find one.")
    assert plain_chat.asked == []


@pytest.mark.parametrize("low_latency", ["0", "1"])
def test_under_block_a_destructive_tool_offered_on_demand_is_refused(plain_chat, monkeypatch, low_latency):
    monkeypatch.setenv("ROW_BOT_LOW_LATENCY", low_latency)
    plain_chat.approval = "block"

    def search_and_invoke(graph, on_demand):
        bound = graph.tools.tools_by_name
        assert "task_delete" not in on_demand and "task_delete" not in bound
        found = json.loads(bound["tool_search"].invoke({"query": "delete a task", "limit": 5}))["results"]
        assert "task_delete" not in [result["name"] for result in found]
        return json.loads(bound["tool_invoke"].invoke({"name": "task_delete", "arguments": {"task_id": "x"}}))

    refused = plain_chat.run(search_and_invoke)

    assert refused["ok"] is False and refused["error"]["code"] == "unknown_tool"
    assert plain_chat.asked == []


@pytest.mark.parametrize("low_latency", ["0", "1"])
def test_a_profile_with_its_own_tool_list_binds_exactly_that_list(plain_chat, monkeypatch, low_latency):
    monkeypatch.setenv("ROW_BOT_LOW_LATENCY", low_latency)
    plain_chat.allowlist = ("sound", "task")
    bound, on_demand = plain_chat.graph()

    assert {"speak", "make_music", "transcribe", "task_create", "task_delete", "task_run_now"} <= set(bound)
    assert not on_demand


def test_low_latency_reduces_eager_schemas_without_losing_authorized_tools(plain_chat, monkeypatch):
    monkeypatch.delenv("ROW_BOT_LOW_LATENCY", raising=False)
    ordinary, ordinary_deferred = plain_chat.graph()
    ordinary_size = sum(_chars(tool) for tool in ordinary.values())

    monkeypatch.setenv("ROW_BOT_LOW_LATENCY", "1")
    eager, deferred = plain_chat.graph()

    assert {"search_conversations", "search_memory", "save_memory", "ask_person", "run_command"} <= set(eager)
    assert set(eager) | set(deferred) == set(ordinary) | set(ordinary_deferred)
    assert not set(eager) & set(deferred)
    assert "delegate_work" in deferred and "page_update" in deferred
    assert sum(_chars(tool) for tool in eager.values()) < ordinary_size * 0.8

    # The graph cache separates modes and returns the original schema set when disabled.
    monkeypatch.delenv("ROW_BOT_LOW_LATENCY", raising=False)
    restored, restored_deferred = plain_chat.graph()
    assert set(restored) == set(ordinary)
    assert set(restored_deferred) == set(ordinary_deferred)


@pytest.mark.parametrize("low_latency", ["0", "1"])
def test_compact_schemas_do_not_restore_a_disabled_tool_group(plain_chat, monkeypatch, low_latency):
    monkeypatch.setenv("ROW_BOT_LOW_LATENCY", low_latency)
    plain_chat.enabled = [name for name in plain_chat.enabled if name != "memory"]

    bound, deferred = plain_chat.graph()

    assert not {"search_memory", "save_memory"} & (set(bound) | set(deferred))


@pytest.mark.parametrize("window", [16_384, 32_768])
def test_compact_schemas_preserve_small_context_restrictions(plain_chat, monkeypatch, window):
    monkeypatch.setattr(plain_chat.agent, "get_context_size", lambda *args, **kwargs: window)
    monkeypatch.delenv("ROW_BOT_LOW_LATENCY", raising=False)
    ordinary, ordinary_deferred = plain_chat.graph()
    monkeypatch.setenv("ROW_BOT_LOW_LATENCY", "1")

    bound, deferred = plain_chat.graph()

    assert set(bound) | set(deferred) == set(ordinary) | set(ordinary_deferred)
    assert {"search_memory", "save_memory", "run_command"} <= set(bound)
    assert {"task_create", "read_url", "calculate"} <= set(deferred)
