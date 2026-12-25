from __future__ import annotations

import json
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage


def _fresh_agent(tmp_path, reload_for_data_dir):
    (agent,) = reload_for_data_dir(tmp_path / "data", "row_bot.agent")
    return agent


def _message_text(message) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                parts.append(str(block.get("text") or block.get("thinking") or block.get("data") or ""))
            else:
                parts.append(str(block))
        return "\n".join(parts)
    return str(content)


def _has_cache_control(message) -> bool:
    content = getattr(message, "content", "")
    return isinstance(content, list) and any(
        isinstance(block, dict) and "cache_control" in block
        for block in content
    )


def _marked_messages(messages) -> list[tuple[str, str]]:
    return [
        (getattr(message, "type", ""), _message_text(message))
        for message in messages
        if _has_cache_control(message)
    ]


def _combined_text(messages) -> str:
    return "\n".join(_message_text(message) for message in messages)


def test_plugin_skill_prompt_is_not_injected_wholesale(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _fresh_agent(tmp_path, reload_for_data_dir)

    captured_allowlists: list[tuple[str, ...] | None] = []

    def fake_plugin_skills_prompt(*, allow_names=None) -> str:
        captured_allowlists.append(
            None if allow_names is None else tuple(str(name) for name in allow_names)
        )
        allowed = set(allow_names or []) if allow_names is not None else None
        if allowed is None or "rss_reader" in allowed:
            return "RSS_PLUGIN_SKILL_SENTINEL"
        return ""

    monkeypatch.setattr(agent, "get_context_size", lambda: 200_000)
    monkeypatch.setattr(agent, "get_current_model", lambda: "model:openai:gpt-4o")
    monkeypatch.setattr(agent, "is_cloud_model", lambda model: True)
    monkeypatch.setattr(agent, "get_cloud_provider", lambda model: "openai")
    monkeypatch.setattr(agent, "is_background_workflow", lambda: False)
    monkeypatch.setattr("row_bot.self_knowledge.build_static_self_knowledge_block", lambda: "")
    monkeypatch.setattr("row_bot.self_knowledge.build_dynamic_self_knowledge_block", lambda: "")
    monkeypatch.setattr("row_bot.skills.get_skills_prompt", lambda *args, **kwargs: "")
    monkeypatch.setattr("row_bot.plugins.registry.get_skills_prompt", fake_plugin_skills_prompt)

    agent._set_active_runtime_context(
        thread_id="plugin-skill-selected",
        enabled_tool_names=("filesystem", "rss_reader"),
        tool_allowlist=["filesystem"],
    )
    selected_without_plugin = agent._pre_model_trim({
        "execution_budget": agent.new_execution_budget("plugin-without"),
        "messages": [
            SystemMessage(content="ROOT_STABLE_SENTINEL"),
            HumanMessage(content="Use tools."),
        ]
    })["llm_input_messages"]

    agent._set_active_runtime_context(
        thread_id="plugin-skill-selected",
        enabled_tool_names=("filesystem", "rss_reader"),
        tool_allowlist=["rss_reader"],
    )
    selected_with_plugin = agent._pre_model_trim({
        "execution_budget": agent.new_execution_budget("plugin-with"),
        "messages": [
            SystemMessage(content="ROOT_STABLE_SENTINEL"),
            HumanMessage(content="Use tools."),
        ]
    })["llm_input_messages"]

    agent._set_active_runtime_context(
        thread_id="plugin-skill-inherited",
        enabled_tool_names=("filesystem", "rss_reader"),
    )
    inherited = agent._pre_model_trim({
        "execution_budget": agent.new_execution_budget("plugin-inherited"),
        "messages": [
            SystemMessage(content="ROOT_STABLE_SENTINEL"),
            HumanMessage(content="Use tools."),
        ]
    })["llm_input_messages"]

    assert captured_allowlists == []
    assert "RSS_PLUGIN_SKILL_SENTINEL" not in _combined_text(selected_without_plugin)
    assert "RSS_PLUGIN_SKILL_SENTINEL" not in _combined_text(selected_with_plugin)
    assert "RSS_PLUGIN_SKILL_SENTINEL" not in _combined_text(inherited)


def test_tool_guides_follow_effective_authorization_not_global_parent_names(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _fresh_agent(tmp_path, reload_for_data_dir)

    def fake_guides(active_tool_names=None, *, loadable=True) -> str:
        active = set(active_tool_names or ())
        return "\n".join(
            sentinel
            for parent, sentinel in (
                ("filesystem", "FILESYSTEM_GUIDE_SENTINEL"),
                ("mcp", "MCP_GUIDE_SENTINEL"),
            )
            if parent in active
        )

    monkeypatch.setattr(agent, "get_context_size", lambda: 200_000)
    monkeypatch.setattr(agent, "get_current_model", lambda: "model:openai:gpt-4o")
    monkeypatch.setattr(agent, "is_cloud_model", lambda model: True)
    monkeypatch.setattr(agent, "get_cloud_provider", lambda model: "openai")
    monkeypatch.setattr(agent, "is_background_workflow", lambda: False)
    monkeypatch.setattr("row_bot.self_knowledge.build_static_self_knowledge_block", lambda: "")
    monkeypatch.setattr("row_bot.self_knowledge.build_dynamic_self_knowledge_block", lambda: "")
    monkeypatch.setattr("row_bot.skills.get_tool_guides_prompt", fake_guides)

    def rendered_for(effective_parents: tuple[str, ...], budget_id: str):
        agent._set_active_runtime_context(
            thread_id=budget_id,
            enabled_tool_names=("filesystem", "mcp"),
        )
        agent._current_effective_tool_parent_names_var.set(effective_parents)
        agent._current_authorized_skill_records_var.set(())
        return agent._pre_model_trim({
            "execution_budget": agent.new_execution_budget(budget_id),
            "messages": [SystemMessage(content="ROOT"), HumanMessage(content="Use tools.")],
        })["llm_input_messages"]

    filesystem_only = _combined_text(rendered_for(("filesystem",), "guide-filesystem"))
    mcp_only = _combined_text(rendered_for(("mcp",), "guide-mcp"))

    assert "FILESYSTEM_GUIDE_SENTINEL" in filesystem_only
    assert "MCP_GUIDE_SENTINEL" not in filesystem_only
    assert "MCP_GUIDE_SENTINEL" in mcp_only
    assert "FILESYSTEM_GUIDE_SENTINEL" not in mcp_only


def test_deferred_skill_prompt_failure_is_closed_without_dropping_core_guides(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _fresh_agent(tmp_path, reload_for_data_dir)

    monkeypatch.setattr(agent, "get_context_size", lambda: 200_000)
    monkeypatch.setattr(agent, "get_current_model", lambda: "model:openai:gpt-4o")
    monkeypatch.setattr(agent, "is_cloud_model", lambda model: True)
    monkeypatch.setattr(agent, "get_cloud_provider", lambda model: "openai")
    monkeypatch.setattr(agent, "is_background_workflow", lambda: False)
    monkeypatch.setattr("row_bot.self_knowledge.build_static_self_knowledge_block", lambda: "")
    monkeypatch.setattr("row_bot.self_knowledge.build_dynamic_self_knowledge_block", lambda: "")
    monkeypatch.setattr(
        "row_bot.skills.get_tool_guides_prompt",
        lambda active_tool_names=None, *, loadable=True: "CORE_GUIDE_SENTINEL",
    )
    monkeypatch.setattr(
        "row_bot.skill_discovery.render_active_skills_prompt",
        lambda _records: (_ for _ in ()).throw(RuntimeError("render failed")),
    )
    monkeypatch.setattr(
        "row_bot.plugins.registry.get_skills_prompt",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("broad fallback used")),
    )
    agent._set_active_runtime_context(thread_id="skill-fail-closed", enabled_tool_names=("filesystem",))
    agent._current_effective_tool_parent_names_var.set(("filesystem",))
    agent._current_authorized_skill_records_var.set(())

    rendered = agent._pre_model_trim({
        "execution_budget": agent.new_execution_budget("skill-fail-closed"),
        "messages": [SystemMessage(content="ROOT"), HumanMessage(content="Use tools.")],
    })["llm_input_messages"]
    combined = _combined_text(rendered)

    assert "CORE_GUIDE_SENTINEL" in combined
    assert "## Skills" not in combined


def test_anthropic_breakpoints_cover_the_stable_system_prompt_and_the_conversation_tail(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _fresh_agent(tmp_path, reload_for_data_dir)

    decision = SimpleNamespace(
        allowed=True,
        reason="selected",
        candidates_seen=1,
        selected=[{
            "id": "mem_dynamic",
            "entity_type": "fact",
            "subject": "Dynamic Memory",
            "description": "DYNAMIC_RECALL_SENTINEL",
            "score": 0.9,
        }],
        trace={},
    )

    monkeypatch.setattr(agent, "get_context_size", lambda: 200_000)
    monkeypatch.setattr(agent, "get_current_model", lambda: "model:anthropic:claude-sonnet-4-5")
    monkeypatch.setattr(agent, "is_cloud_model", lambda model: True)
    monkeypatch.setattr(agent, "get_cloud_provider", lambda model: "anthropic")
    monkeypatch.setattr(agent, "is_background_workflow", lambda: False)
    from row_bot.turn_context import ContextField
    monkeypatch.setattr(agent, "_runtime_turn_fields",
                        lambda tool_names: [ContextField("approval", "RUNTIME_DYNAMIC_SENTINEL")])
    monkeypatch.setattr("row_bot.prompts.get_platform_context", lambda: "PLATFORM_STABLE_SENTINEL")
    monkeypatch.setattr("row_bot.self_knowledge.build_static_self_knowledge_block", lambda: "SELF_STATIC_SENTINEL")
    monkeypatch.setattr("row_bot.self_knowledge.build_dynamic_self_knowledge_block", lambda: "DYNAMIC_STATE_SENTINEL")
    monkeypatch.setattr("row_bot.skills.get_skills_prompt", lambda *args, **kwargs: "")
    monkeypatch.setattr("row_bot.plugins.registry.get_skills_prompt", lambda *args, **kwargs: "")
    monkeypatch.setattr("row_bot.memory_policy.build_auto_recall", lambda *args, **kwargs: decision)
    monkeypatch.setattr("row_bot.memory_policy.touch_selected_memories", lambda recall_decision: None)
    monkeypatch.setattr("row_bot.memory_policy.record_recall_trace", lambda recall_decision, **kwargs: None)

    agent._set_active_runtime_context(thread_id="cache-stability", enabled_tool_names=())
    agent.set_active_model_override("model:anthropic:claude-sonnet-4-5")
    try:
        result = agent._pre_model_trim({
            "execution_budget": agent.new_execution_budget("cache-stability"),
            "messages": [
                SystemMessage(content="ROOT_STABLE_SENTINEL"),
                HumanMessage(content="first turn"),
                AIMessage(content="first answer"),
                HumanMessage(content="second turn"),
            ]
        })["llm_input_messages"]
    finally:
        agent.set_active_model_override("")

    marked = _marked_messages(result)
    # The turn's date says its UTC offset and the time in UTC: a workflow that searches by date in UTC
    # never stops to ask approval for a shell command to find it (found live with the GitHub digest).
    import re
    assert re.search(r"Current date and time: .+, UTC[+-]\d\d:\d\d \(\d{4}-\d\d-\d\d \d\d:\d\d UTC\)\.",
                     _combined_text(result))

    # The explicit breakpoint sits on stable system context, never in the conversation.
    assert [message_type for message_type, _text in marked] == ["system"]
    assert any(
        any(stable_sentinel in text for stable_sentinel in (
            "ROOT_STABLE_SENTINEL",
            "PLATFORM_STABLE_SENTINEL",
            "SELF_STATIC_SENTINEL",
        ))
        for _message_type, text in marked
    )
    for dynamic_sentinel in (
        "Current date and time:",
        "RUNTIME_DYNAMIC_SENTINEL",
        "DYNAMIC_STATE_SENTINEL",
        "DYNAMIC_RECALL_SENTINEL",
        "first turn",
        "second turn",
    ):
        assert all(dynamic_sentinel not in text for _message_type, text in marked)

    # The conversation tail (the turn's message, with its turn context) is cached too: the request
    # asks the transport for it, and the direct API gets top-level automatic caching with the same
    # one-hour lifetime as the system breakpoint (a desktop conversation).
    from row_bot.prompt_cache import CONVERSATION_CACHE_KEY
    from row_bot.providers.transports.anthropic_cancellable import CancellableChatAnthropic

    assert result[-1].additional_kwargs[CONVERSATION_CACHE_KEY] == {"ttl": "1h"}
    body = CancellableChatAnthropic(
        model="claude-sonnet-4-5", api_key="test-key", prompt_cache=True,
    )._get_request_payload(result)
    one_hour = {"type": "ephemeral", "ttl": "1h"}
    assert body["cache_control"] == one_hour
    assert [block["cache_control"] for block in body["system"] if "cache_control" in block] == [one_hour]
    assert "DYNAMIC_RECALL_SENTINEL" in json.dumps(body["messages"])
    assert "cache_control" not in json.dumps(body["messages"])


def test_the_apps_a_message_asks_for_are_told_after_the_cached_prefix_and_only_then(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _fresh_agent(tmp_path, reload_for_data_dir)
    monkeypatch.setattr("row_bot.skills.get_skills_prompt", lambda *args, **kwargs: "")
    monkeypatch.setattr("row_bot.plugins.registry.get_skills_prompt", lambda *args, **kwargs: "")
    monkeypatch.setattr("row_bot.memory_policy.build_auto_recall", lambda *args, **kwargs: None)
    agent._set_active_runtime_context(thread_id="asked", enabled_tool_names=("conversation_setup", "row_bot_status"),
                                      runtime_surface="remote_client")
    agent._current_effective_tool_parent_names_var.set(("conversation_setup", "row_bot_status"))

    def request(message):
        rendered = agent._pre_model_trim({
            "execution_budget": agent.new_execution_budget("asked"),
            "messages": [SystemMessage(content="ROOT"), HumanMessage(content=message)]})["llm_input_messages"]
        system = "\n".join(_message_text(item) for item in rendered if item.type == "system")
        return system, "\n".join(_message_text(item) for item in rendered if item.type != "system")

    plain, asked = request("Good morning"), request("Find my poster designs in Canva")
    line = "APPS THIS MESSAGE ASKS FOR, NOT CONNECTED"
    assert plain[0] == asked[0] and line not in asked[0]  # The cached part is the same whatever is asked.
    assert line not in plain[1] and f"{line}: Canva. " in asked[1]


def test_chat_only_prompt_uses_stable_chat_contract_without_agent_runtime_context(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _fresh_agent(tmp_path, reload_for_data_dir)

    monkeypatch.setattr("row_bot.threads.get_latest_checkpoint_messages", lambda thread_id: [])
    monkeypatch.setattr(agent, "_agent_runtime_guidance", lambda tool_names: "RUNTIME_DYNAMIC_SENTINEL")
    monkeypatch.setattr("row_bot.self_knowledge.build_static_self_knowledge_block", lambda: "SELF_STATIC_SENTINEL")
    monkeypatch.setattr("row_bot.self_knowledge.build_dynamic_self_knowledge_block", lambda: "DYNAMIC_STATE_SENTINEL")

    messages = agent._build_chat_only_messages("chat-stability", "hello", context_window=4096)
    system_text = "\n".join(_message_text(message) for message in messages if message.type == "system")

    assert "Do not answer an imagined or unrelated task" in system_text
    assert "tools are not available here" in system_text
    assert "RUNTIME_DYNAMIC_SENTINEL" not in system_text
    assert "DYNAMIC_STATE_SENTINEL" not in system_text
