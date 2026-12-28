from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.helpers.starred_models import starred_profile


def _fresh_status_modules(tmp_path, reload_for_data_dir):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    _tasks, *modules = reload_for_data_dir(
        data_dir,
        "row_bot.tasks",
        "row_bot.threads",
        "row_bot.agent_profiles",
        "row_bot.agent_runs",
        "row_bot.goals",
        "row_bot.agent",
        "row_bot.tools.row_bot_status_tool",
    )
    return tuple(modules)


@pytest.mark.slow
def test_row_bot_status_reports_agents_profiles_and_goals(tmp_path, reload_for_data_dir):
    threads, profiles, agent_runs, goals, agent, status_tool = _fresh_status_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Status thread")
    threads._set_thread_agent_profile(thread_id, "quality_reviewer")
    profiles.save_agent_profile(
        slug="disabled_release_reviewer",
        display_name="Disabled Release Reviewer",
        description="Review releases when enabled.",
        instructions="Review release risks.",
        tool_policy_json={"capability": "read_only"},
        context_policy_json={"default_context_mode": "focused"},
        workspace_policy_json={"workspace_mode_default": "read_only"},
        enabled=False,
    )
    agent_runs.create_agent_run(
        run_id="status-run-1",
        kind="subagent",
        status="running",
        status_message="Working through a delegated task",
        parent_thread_id=thread_id,
        thread_id="child-thread",
        profile_id="quality_reviewer",
        display_name="Status child",
        max_turns=3,
        turns_used=1,
    )
    assert agent_runs.acquire_agent_write_lock(
        "thread:status",
        "status-run-1",
        thread_id="child-thread",
        workspace_path=str(tmp_path),
    )
    goal = goals.start_goal(thread_id, "ship status coverage")
    goals.update_goal_progress(
        goal_id=goal["id"],
        progress="Seeded the status checks",
        evidence=["tests/test_row_bot_status_agents.py"],
        next_step="Run focused pytest",
    )
    goals.pause_goal(thread_id, reason="Waiting on status smoke")
    agent._set_active_runtime_context(
        thread_id=thread_id,
        enabled_tool_names=[],
        tool_allowlist=[
            "conversation_search",
            "documents",
            "filesystem",
            "memory",
            "row_bot_status",
            "system_info",
            "url_reader",
        ],
        agent_profile_id="review",
    )

    agents = status_tool._row_bot_status("agents")
    assert "**Agents**" in agents
    assert "Current runs:" in agents
    assert "Recent runs:" not in agents
    assert "Status child" in agents
    assert "subagent/running" in agents
    assert "thread:status" in agents
    assert "3 active per parent" in agents
    assert "Dispatcher: 0 active, 0 queued" in agents

    agent_profiles = status_tool._row_bot_status("agent_profiles")
    assert "**Agent Profiles**" in agent_profiles
    assert "Active thread profile: Review" in agent_profiles
    assert "builtin " in agent_profiles
    assert "user_created 1" in agent_profiles
    assert "enabled /" in agent_profiles
    assert "total" in agent_profiles
    assert "Profiles list no tools" in agent_profiles
    assert "Active thread profile: Review (review, enabled, read_only)" in agent_profiles
    assert "selected tools" not in agent_profiles

    goal_status = status_tool._row_bot_status("goals")
    assert "**Keep going**" in goal_status
    assert "Current goals:" in goal_status
    assert "Recent goals:" not in goal_status
    assert "ship status coverage" in goal_status
    assert "paused" in goal_status
    assert "Seeded the status checks" in goal_status


def test_row_bot_status_reports_plugin_tools_and_stale_plugins(tmp_path, monkeypatch, reload_for_data_dir):
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)

    from row_bot.plugins import loader as plugin_loader
    from row_bot.plugins import registry as plugin_registry
    from row_bot.plugins import state as plugin_state

    manifest = SimpleNamespace(
        id="rss-reader",
        name="RSS Reader",
        version="1.0.0",
    )
    monkeypatch.setattr(plugin_registry, "get_loaded_manifests", lambda: [manifest])
    monkeypatch.setattr(plugin_state, "is_plugin_enabled", lambda plugin_id: plugin_id == "rss-reader")
    monkeypatch.setattr(
        plugin_registry,
        "get_enabled_plugin_tool_records",
        lambda: [{
            "runtime_name": "rss_fetch_feed",
            "plugin_id": "rss-reader",
            "plugin_name": "RSS Reader",
            "label": "Fetch Feed",
            "description": "Read RSS feeds",
            "destructive": False,
        }],
    )
    stale = plugin_loader.LoadResult(
        plugin_id="old-thoth",
        success=True,
        stale=True,
        stale_path=str(tmp_path / "data" / "stale_plugins" / "old-thoth"),
    )
    monkeypatch.setattr(
        plugin_loader,
        "get_load_summary",
        lambda: {"total": 2, "loaded": 1, "failed": 0, "stale": 1, "results": [stale]},
    )

    plugins = status_tool._row_bot_status("plugins")
    tools = status_tool._row_bot_status("tools")

    assert "**Plugins**" in plugins
    assert "RSS Reader (rss-reader) v1.0.0: enabled" in plugins
    assert "RSS Reader: Fetch Feed (rss_fetch_feed)" in plugins
    assert "old-thoth" in plugins
    assert "Plugin tools:" in tools
    assert "rss_fetch_feed" in tools


@pytest.mark.slow
def test_row_bot_status_agents_goals_empty_state_and_overview(tmp_path, reload_for_data_dir):
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)

    agents = status_tool._row_bot_status("agents")
    assert "No durable Agent Runs recorded." in agents
    assert "3 active per parent" in agents

    goals = status_tool._row_bot_status("goals")
    assert "No Goal Mode records yet." in goals

    # The overview stays short (G8) and points to each area instead of repeating it.
    overview = status_tool._row_bot_status("overview")
    assert overview.startswith("**Row-Bot v")
    assert "**Agents**" not in overview and "agents, goals" in overview


def test_row_bot_status_tools_names_the_profile_and_the_turns_runtime_list(tmp_path, reload_for_data_dir):
    threads, _profiles, _agent_runs, _goals, agent, status_tool = _fresh_status_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Browser status thread")
    threads._set_thread_agent_profile(thread_id, "web_ui_checker")
    agent._set_active_runtime_context(
        thread_id=thread_id,
        enabled_tool_names=[],
        tool_allowlist=["browser", "filesystem", "row_bot_status", "system_info", "vision"],
        agent_profile_id="ui_check",
    )

    tools = status_tool._row_bot_status("tools")

    assert "**Tools**" in tools
    assert "Global catalog:" in tools
    assert "**Effective Thread Tool Scope**" in tools
    assert "Active profile: UI Check" in tools
    assert "Profiles list no tools" in tools
    assert "Runtime allow-list for this turn:" in tools
    assert "skill_search and skill_load" not in tools
    for tool_id in ("browser", "filesystem", "row_bot_status", "system_info", "vision"):
        assert f"({tool_id})" in tools


@pytest.mark.parametrize("runtime_surface", ["agent_child", "agent_child_resume"])
def test_row_bot_status_tools_explains_separate_bounded_child_skill_bridges(
    tmp_path,
    reload_for_data_dir,
    runtime_surface,
):
    threads, _profiles, _agent_runs, _goals, agent, status_tool = _fresh_status_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Restricted child status")
    threads._set_thread_agent_profile(thread_id, "web_ui_checker")
    agent._set_active_runtime_context(
        thread_id=thread_id,
        enabled_tool_names=[],
        tool_allowlist=["browser", "row_bot_status"],
        agent_profile_id="ui_check",
        runtime_surface=runtime_surface,
    )

    tools = status_tool._row_bot_status("tools")

    assert "Runtime allow-list for this turn:" in tools
    assert "skill_search and skill_load" in tools
    assert "separate from the tools" in tools
    assert "cannot add tools" in tools
    assert "profile, approval, or workspace boundaries" in tools


def test_row_bot_status_tools_keeps_global_catalog_without_profile_allowlist(tmp_path, reload_for_data_dir):
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)

    tools = status_tool._row_bot_status("tools")

    assert "**Tools**" in tools
    assert "Global catalog:" in tools
    assert "**Effective Thread Tool Scope**" not in tools


@pytest.mark.slow
def test_row_bot_status_tools_reports_inherited_profile_scope(tmp_path, reload_for_data_dir):
    threads, _profiles, _agent_runs, _goals, agent, status_tool = _fresh_status_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Worker status thread")
    threads._set_thread_agent_profile(thread_id, "worker")
    agent._set_active_runtime_context(
        thread_id=thread_id,
        enabled_tool_names=[],
        agent_profile_id="worker",
    )

    tools = status_tool._row_bot_status("tools")
    agent_profiles = status_tool._row_bot_status("agent_profiles")

    assert "**Effective Thread Tool Scope**" in tools
    assert "Active profile: Worker" in tools
    assert "Profiles list no tools" in tools
    assert "Runtime allow-list" not in tools
    assert "Active thread profile: Worker" in agent_profiles


def test_row_bot_status_model_setting_uses_strict_canonical_refs(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"})
    *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    captured = {}

    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: None)
    monkeypatch.setattr("row_bot.models.set_model", lambda value: captured.setdefault("model", value))
    monkeypatch.setattr(agent, "clear_agent_cache", lambda: captured.setdefault("cache_cleared", True))

    result = status_tool._update_setting("model", "Fast OpenAI")

    assert result.splitlines()[0] == "Active model changed to: model:openai:gpt-4o-mini"
    assert captured["model"] == "model:openai:gpt-4o-mini"
    assert captured["cache_cleared"] is True


def test_row_bot_status_thread_model_setting_writes_thread_override(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"})
    threads, *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Thread model scope")
    captured = {}

    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="channel")
    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: None)
    monkeypatch.setattr("row_bot.models.set_model", lambda _value: pytest.fail("thread_model must not change global default"))
    monkeypatch.setattr(agent, "clear_agent_cache", lambda: captured.setdefault("cache_cleared", True))
    from row_bot.application.client_platform import client_platform_service

    published = []
    monkeypatch.setattr(client_platform_service.projection, "publish", lambda *args: published.append(args))

    try:
        result = status_tool._update_setting("thread_model", "Fast OpenAI")
    finally:
        agent._set_active_runtime_context()

    assert result.splitlines()[0] == "Thread model override changed to: model:openai:gpt-4o-mini"
    assert threads._get_thread_model_override(thread_id) == "model:openai:gpt-4o-mini"
    assert captured["cache_cleared"] is True
    # The chat's model menu moves on at once, as when the person picks it there.
    [(conversation, event, payload)] = published
    assert (conversation, event) == (thread_id, "resource.changed") and int(payload["revision"]) >= 1


def test_row_bot_status_thread_model_setting_stars_an_unstarred_model_for_this_chat(
        tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"}, stars=[])
    _provider_set_up(monkeypatch, "openai")
    threads, *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    from row_bot.providers.model_visibility import read_model_visibility

    thread_id = threads.create_thread("Unstarred model")
    asked = []
    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="channel")
    monkeypatch.setattr("row_bot.self_settings.approve", lambda change: asked.append(change))
    monkeypatch.setattr("row_bot.models.set_model", lambda _value: pytest.fail("thread_model must not change global default"))
    try:
        status_tool._update_setting("thread_model", "Fast OpenAI")
    finally:
        agent._set_active_runtime_context()

    assert threads._get_thread_model_override(thread_id) == "model:openai:gpt-4o-mini"
    assert "stars it too" in asked[0].description
    assert "model:openai:gpt-4o-mini" in read_model_visibility().favourites


def test_row_bot_status_thread_model_default_clears_override(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"})
    threads, *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Thread model clear")
    threads._set_thread_model_override(thread_id, "model:openai:gpt-4o-mini")
    captured = {}

    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="normal_chat")
    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: None)
    monkeypatch.setattr(agent, "clear_agent_cache", lambda: captured.setdefault("cache_cleared", True))

    try:
        result = status_tool._update_setting("thread_model", "default")
    finally:
        agent._set_active_runtime_context()

    assert result.startswith("Thread model override cleared; using global default:")
    assert threads._get_thread_model_override(thread_id) == ""
    assert captured["cache_cleared"] is True


def test_row_bot_status_default_model_setting_changes_global_default(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"})
    *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    captured = {}

    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: None)
    monkeypatch.setattr("row_bot.models.set_model", lambda value: captured.setdefault("model", value))
    monkeypatch.setattr(agent, "clear_agent_cache", lambda: captured.setdefault("cache_cleared", True))

    result = status_tool._update_setting("default_model", "Fast OpenAI")

    assert result.splitlines()[0] == "Global default model changed to: model:openai:gpt-4o-mini"
    assert captured["model"] == "model:openai:gpt-4o-mini"
    assert captured["cache_cleared"] is True


def test_row_bot_status_legacy_model_refuses_threaded_ambiguity(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"})
    threads, *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Ambiguous model scope")

    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="channel")
    monkeypatch.setattr("row_bot.models.set_model", lambda _value: pytest.fail("ambiguous model must not change global default"))

    try:
        result = status_tool._update_setting("model", "Fast OpenAI")
    finally:
        agent._set_active_runtime_context()

    assert "Model scope is ambiguous" in result
    assert threads._get_thread_model_override(thread_id) == ""


def test_row_bot_status_model_lists_pinned_brain_choices(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"})
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)

    result = status_tool._row_bot_status("model")

    assert "Pinned Brain Model Choices" in result
    assert "For natural Brain model requests" in result
    assert "Fast OpenAI - OpenAI API" in result
    assert "Canonical ref: model:openai:gpt-4o-mini" in result
    assert "provider_id: openai" in result
    assert "model_id: gpt-4o-mini" in result


def test_row_bot_status_model_lists_all_pinned_brain_choices_but_overview_stays_compact(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {f"model:openai:model-{index}": f"Model {index}" for index in range(10)})
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)

    full = status_tool._row_bot_status("model")
    compact = status_tool._query_model(compact_pinned=True)

    assert "Model 9 - OpenAI API" in full
    assert "Plus" not in full
    assert "Plus" in compact


def test_row_bot_status_model_setting_blocks_child_runtime_self_switch_before_approval(tmp_path, monkeypatch, reload_for_data_dir):
    *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)

    def fail_approval(*_args, **_kwargs):
        raise AssertionError("child model switch should not request approval")

    monkeypatch.setattr("row_bot.self_settings.approve", fail_approval)
    agent._set_active_runtime_context(runtime_surface="agent_child")
    try:
        result = status_tool._update_setting("model", "model:openai:gpt-5.5")
    finally:
        agent._set_active_runtime_context()

    assert "Child Agents cannot switch their own runtime model" in result
    assert "delegate_work(model=...)" in result


def _provider_set_up(monkeypatch, *providers: str) -> None:
    monkeypatch.setattr("row_bot.providers.readiness.provider_status",
                        lambda provider_id, **_kwargs: {"configured": provider_id in providers})


def test_row_bot_status_model_setting_stars_an_unstarred_catalog_model_on_the_persons_ok(
        tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"}, stars=[])
    _provider_set_up(monkeypatch, "openai")
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    from row_bot.providers.model_visibility import read_model_visibility

    asked, captured = [], {}
    monkeypatch.setattr("row_bot.self_settings.approve", lambda change: asked.append(change))
    monkeypatch.setattr("row_bot.models.set_model", lambda value: captured.setdefault("model", value))

    result = status_tool._update_setting("model", "Fast OpenAI")

    assert "changed to: model:openai:gpt-4o-mini" in result
    assert captured == {"model": "model:openai:gpt-4o-mini"}
    assert "isn't starred yet, so Row-Bot stars it too" in asked[0].description
    assert "It costs money: OpenAI API bills each message to your key." in asked[0].description
    assert "model:openai:gpt-4o-mini" in read_model_visibility().favourites


@pytest.mark.parametrize(("ref", "words"), [
    ("model:openai:gpt-4o-mini", "It costs money: OpenAI API bills each message to your key."),
    ("model:openrouter:openai/gpt-4o-mini", "It costs money: each message uses your OpenRouter credits."),
    ("model:codex:gpt-5.5", "It counts against your ChatGPT / Codex plan."),
    ("model:ollama:qwen3:14b", None),
])
def test_a_model_change_card_says_how_the_model_is_paid_for(tmp_path, monkeypatch, reload_for_data_dir, ref, words):
    """A model with a price says it costs money on its card (5.5.1); a model on this computer says nothing."""
    starred_profile(tmp_path / "models", monkeypatch, {ref: "Chosen"})
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    asked = []
    monkeypatch.setattr("row_bot.self_settings.approve", lambda change: asked.append(change) or "Not now.")

    status_tool._update_setting("default_model", "Chosen")

    description = asked[0].description
    if words is None:
        assert "money" not in description and "plan" not in description and "credits" not in description
    else:
        assert description.endswith(words)


def test_row_bot_status_model_setting_declined_leaves_the_model_unstarred(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"}, stars=[])
    _provider_set_up(monkeypatch, "openai")
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    from row_bot.providers.model_visibility import read_model_visibility
    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: "Model change cancelled.")

    result = status_tool._update_setting("model", "model:openai:gpt-4o-mini")

    assert "cancelled" in result
    assert "model:openai:gpt-4o-mini" not in read_model_visibility().favourites


def test_row_bot_status_model_setting_refuses_a_model_no_catalog_lists(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"}, stars=[])
    _provider_set_up(monkeypatch, "openai")
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    captured = {}

    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: None)
    monkeypatch.setattr("row_bot.models.set_model", lambda value: captured.setdefault("model", value))

    result = status_tool._update_setting("model", "model:openai:not-in-the-catalog")

    assert "not pinned for Brain" in result
    assert captured == {}


def test_row_bot_status_model_setting_refuses_an_unstarred_model_whose_provider_is_disconnected(
        tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "Fast OpenAI"}, stars=[])
    _provider_set_up(monkeypatch)  # The catalog outlived the key.
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    from row_bot.providers.model_visibility import read_model_visibility

    asked = []
    monkeypatch.setattr("row_bot.self_settings.approve", lambda change: asked.append(change))

    result = status_tool._update_setting("model", "model:openai:gpt-4o-mini")

    assert "isn't connected" in result
    assert asked == []
    assert "model:openai:gpt-4o-mini" not in read_model_visibility().favourites


def test_row_bot_status_model_setting_rejects_ambiguous_model(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {
        "model:openai:shared-model": "Shared Model", "model:anthropic:shared-model": "Shared Model"})
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    captured = {}

    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: None)
    monkeypatch.setattr("row_bot.models.set_model", lambda value: captured.setdefault("model", value))

    result = status_tool._update_setting("model", "Shared Model")

    assert "Ambiguous model selection" in result
    assert captured == {}


def test_an_unstarred_model_two_providers_list_is_refused_naming_both_and_its_full_ref_switches(
        tmp_path, monkeypatch, reload_for_data_dir):
    """Two catalogs list the same unstarred model: its bare name names both refs (not "pin it first"),
    and the full ref switches and stars it, as any model the person names does (5.5.1 S1)."""
    starred_profile(tmp_path / "models", monkeypatch, {
        "model:codex:gpt-6.2-astra": "GPT-6.2 Astra", "model:opencode:gpt-6.2-astra": "GPT-6.2 Astra"}, stars=[])
    _provider_set_up(monkeypatch, "codex", "opencode")
    *_modules, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    from row_bot.providers.model_visibility import read_model_visibility

    asked, captured = [], {}
    monkeypatch.setattr("row_bot.self_settings.approve", lambda change: asked.append(change))
    monkeypatch.setattr("row_bot.models.set_model", lambda value: captured.setdefault("model", value))

    refused = status_tool._update_setting("model", "gpt-6.2-astra")

    assert "model:codex:gpt-6.2-astra" in refused and "model:opencode:gpt-6.2-astra" in refused
    assert "not pinned" not in refused
    assert refused.endswith("Ask the person which they mean, then use its full ref.")
    assert asked == [] and captured == {}

    changed = status_tool._update_setting("model", "model:codex:gpt-6.2-astra")

    assert "changed to: model:codex:gpt-6.2-astra" in changed
    assert captured == {"model": "model:codex:gpt-6.2-astra"}
    assert "model:codex:gpt-6.2-astra" in read_model_visibility().favourites
    assert "model:opencode:gpt-6.2-astra" not in read_model_visibility().favourites


def _chat_at(tmp_path, reload_for_data_dir, level):
    threads, *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Approval level")
    threads._set_thread_approval_mode(thread_id, level)
    return threads, agent, status_tool, thread_id


def test_row_bot_makes_a_chat_stricter_on_the_persons_ok_and_its_controls_move_on(
        tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot.application.client_platform import client_platform_service

    threads, agent, status_tool, thread_id = _chat_at(tmp_path, reload_for_data_dir, "auto")
    asked, published = [], []
    monkeypatch.setattr("row_bot.self_settings.approve", lambda change: asked.append(change))
    monkeypatch.setattr(client_platform_service.projection, "publish",
                        lambda *args: published.append(args))
    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="chat")
    try:
        result = status_tool._update_setting("chat_approval_level", "Ask")
    finally:
        agent._set_active_runtime_context()

    assert result.startswith("This chat's approval level is now Ask")
    assert asked[0].description == "This chat's approval level: Auto → Ask"
    from row_bot.self_settings import approval_payload

    card = approval_payload(asked[0])["change"]
    assert (card["before"], card["after"]) == ("Auto", "Ask")  # The card says what it is now, not only what it becomes.
    assert "Undo:" not in result  # Loosening it again is the person's own, in the chat's level menu.
    assert threads._get_thread_approval_mode(thread_id) == "approve"
    assert [(conversation, event) for conversation, event, _payload in published] == [
        (thread_id, "resource.changed")]


@pytest.mark.parametrize(("level", "value"), [("approve", "Auto"), ("approve", "Hands-off"), ("block", "Ask")])
def test_row_bot_never_loosens_a_chats_approval_level(tmp_path, monkeypatch, reload_for_data_dir, level, value):
    threads, agent, status_tool, thread_id = _chat_at(tmp_path, reload_for_data_dir, level)
    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: pytest.fail("a looser level was asked"))
    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="chat")
    try:
        result = status_tool._update_setting("chat_approval_level", value)
    finally:
        agent._set_active_runtime_context()

    assert "the person" in result
    assert threads._get_thread_approval_mode(thread_id) == level


def test_a_looser_level_is_never_saved_even_past_the_check(tmp_path, reload_for_data_dir):
    threads, _agent, _status_tool, thread_id = _chat_at(tmp_path, reload_for_data_dir, "approve")

    with pytest.raises(ValueError):
        threads.tighten_thread_approval_mode(thread_id, "full")

    assert threads._get_thread_approval_mode(thread_id) == "approve"


def test_row_bot_sets_this_chats_thinking_for_its_model_and_can_put_it_back(
        tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot.application.client_platform import client_platform_service
    from row_bot.providers import reasoning
    from row_bot.self_settings import parse_undo, undo

    threads, *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Thinking")
    threads._set_thread_model_override(thread_id, "model:openai:gpt-5.5")
    caps = reasoning.ReasoningCapabilities(supported_efforts=("low", "medium", "high"), can_disable=True,
                                           source="test", revision="1")
    monkeypatch.setattr(reasoning, "resolve_reasoning_capabilities_for_ref", lambda _ref: caps)
    asked, published = [], []
    monkeypatch.setattr("row_bot.self_settings.approve", asked.append)
    monkeypatch.setattr(client_platform_service.projection, "publish", lambda *args: published.append(args))
    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="chat")
    try:
        result = status_tool._update_setting("chat_thinking", "high")
        saved = threads.get_thread_reasoning_selection(thread_id, "model:openai:gpt-5.5")
        back = parse_undo(result)
        status, _words = undo(back["setting"], back["value"], back["now"])
    finally:
        agent._set_active_runtime_context()

    assert asked[0].title == "Change this chat's thinking"
    assert result.splitlines()[0].startswith("This chat thinks at High")
    assert saved == {"kind": "effort", "effort": "high"}
    assert status == "undone"
    assert threads.get_thread_reasoning_selection(thread_id, "model:openai:gpt-5.5") in ({}, None, "")
    assert [event for _conversation, event, _payload in published] == ["resource.changed", "resource.changed"]


def test_a_model_without_a_thinking_choice_is_said_before_anyone_is_asked(tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot.providers import reasoning

    threads, *_modules, agent, status_tool = _fresh_status_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("No thinking")
    monkeypatch.setattr(reasoning, "resolve_reasoning_capabilities_for_ref", lambda _ref: None)
    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: pytest.fail("nothing to ask"))
    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="chat")
    try:
        result = status_tool._update_setting("chat_thinking", "high")
    finally:
        agent._set_active_runtime_context()

    assert "has no thinking choice" in result


@pytest.mark.parametrize(("phrase", "level", "words"), [
    ("Ask", "approve", "Ask"),
    ("ask first", "approve", "Ask"),
    ("Ask me first", "approve", "Ask"),
    ("ask me before anything", "approve", "Ask"),
    ("check with me first", "approve", "Ask"),
    ("Block", "block", "Block"),
    ("don't change anything", "block", "Block"),
    ("change nothing", "block", "Block"),
    ("read only", "block", "Block"),
])
def test_how_people_say_a_stricter_level_lands_on_the_level_the_picker_names(
        tmp_path, monkeypatch, reload_for_data_dir, phrase, level, words):
    """'Ask first' is Ask, never Block; Block is for 'don't let it change anything'."""
    threads, agent, status_tool, thread_id = _chat_at(tmp_path, reload_for_data_dir, "auto")
    from row_bot.application.client_platform import client_platform_service

    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: None)
    monkeypatch.setattr(client_platform_service.projection, "publish", lambda *_args: None)
    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="chat")
    try:
        result = status_tool._update_setting("chat_approval_level", phrase)
    finally:
        agent._set_active_runtime_context()

    assert threads._get_thread_approval_mode(thread_id) == level
    assert result.startswith(f"This chat's approval level is now {words} (")
    does = {"approve": "asks before anything that makes changes", "block": "nothing that makes changes runs or asks"}
    assert does[level] in result
    assert "code folder" not in result


@pytest.mark.parametrize(("phrase", "said"), [("ask me before anything", True), ("read only", False)])
def test_a_stricter_level_in_a_code_folder_chat_says_that_edits_there_do_not_ask(
        tmp_path, monkeypatch, reload_for_data_dir, phrase, said):
    threads, agent, status_tool, thread_id = _chat_at(tmp_path, reload_for_data_dir, "auto")
    from row_bot.application.client_platform import client_platform_service

    monkeypatch.setattr("row_bot.developer.tool_context.infer_workspace_id_from_thread", lambda _thread: "folder")
    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: None)
    monkeypatch.setattr(client_platform_service.projection, "publish", lambda *_args: None)
    agent._set_active_runtime_context(thread_id=thread_id, runtime_surface="chat")
    try:
        result = status_tool._update_setting("chat_approval_level", phrase)
    finally:
        agent._set_active_runtime_context()

    assert ("except edits to files in this chat's code folder" in result) is said
