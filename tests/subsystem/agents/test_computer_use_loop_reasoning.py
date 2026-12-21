"""A faster step in a computer-use loop (5.6 S6).

A model call right after a computer result runs at the model's lowest reasoning; the turn's first call, a call
after any other tool and the calls a turn goes on with keep the person's own setting. Only on a provider whose
prompt cache survives the change: on Ollama the request differs in `think` and its sampling preset alone, so the
prompt it renders, and caches, is the same. Claude and OpenAI drop their cached conversation on an effort change.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from tests.subsystem.agents.test_computer_use_open_items import LIST, _agent, _call


def _run(agent, request: str, replies: list, tool: str = "computer") -> tuple[list, list[str]]:
    """The real agent graph and model call (Row-Bot's hooks), the person's model and the loop model sharing one
    script of replies; returns the stored messages and which model made each call."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_core.tools import StructuredTool
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.prebuilt import create_react_agent

    from row_bot.agent_budget import RowBotAgentState

    script, made_by = list(replies), []

    class Scripted(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            made_by.append(self.responses[0].content)
            return ChatResult(generations=[ChatGeneration(message=script.pop(0))])

    def act(action: str, app: str = "", text: str = "") -> str:
        return f"Done: {action}."

    fake = StructuredTool.from_function(func=act, name=tool, description="Use an app.")
    model = agent._AgentModelCall(Scripted(responses=[AIMessage(content="person")]), [fake],
                                  loop_model=Scripted(responses=[AIMessage(content="loop")]))
    graph = create_react_agent(model=model, tools=[fake], state_schema=RowBotAgentState,
                               pre_model_hook=agent._pre_model_trim, post_model_hook=agent._post_model_hook,
                               checkpointer=InMemorySaver(), version="v2")
    agent._set_active_runtime_context(thread_id="loop-reasoning", runtime_surface="normal_chat",
                                      requested_runtime_mode="agent", selected_runtime_mode="agent",
                                      enabled_tool_names=[])
    config = {"configurable": {"thread_id": "loop-reasoning"}, "recursion_limit": 60}
    graph.invoke({"messages": [HumanMessage(content=request, id="h1")],
                  "execution_budget": agent.new_execution_budget("loop-reasoning")}, config)
    return graph.get_state(config).values["messages"], made_by


def test_calls_right_after_a_computer_result_use_the_loop_model(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    stored, made_by = _run(agent, "Type hello in Notepad.", [
        _call(0, action="screenshot"), _call(1, action="type", text="hello"), AIMessage(content="Typed hello.")])

    assert made_by == ["person", "loop", "loop"], "the planning call keeps the person's setting"
    assert stored[-1].content == "Typed hello."  # The low-effort final reply is the turn's reply (D6, (a)).


def test_a_call_after_any_other_tool_keeps_the_persons_setting(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    _stored, made_by = _run(agent, "Look it up.", [_call(0, tool="search", action="find"), AIMessage(content="Found it.")],
                            tool="search")

    assert made_by == ["person", "person"]


def test_the_open_items_note_still_follows_a_low_effort_final_reply(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    stored, made_by = _run(agent, LIST, [
        _call(0, action="open_app", app="Paint"), AIMessage(content="Paint is open."),
        _call(1, action="type", text="circle"), AIMessage(content="Drew the circle, saved it and closed Paint.")])

    assert made_by == ["person", "loop", "person", "loop"], "the call the note starts keeps the person's setting"
    low_effort_reply = next(message for message in stored if message.content == "Paint is open.")
    assert low_effort_reply.additional_kwargs[agent.OPEN_ITEMS_KEY] == [
        "Draw a circle", "Save it as circle.png", "Close Paint"]
    assert stored[-1].content == "Drew the circle, saved it and closed Paint."


@pytest.mark.parametrize("provider", ["anthropic", "openai", "codex", "google", "xai", "openrouter"])
def test_providers_that_lose_their_cache_never_switch(tmp_path, monkeypatch, reload_for_data_dir, provider):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    monkeypatch.setattr(agent, "_get_llm_for_reasoning_plan", lambda *args, **kwargs: pytest.fail("built a model"))

    assert agent._computer_loop_model(f"{provider}:model", provider, f"{provider}:model", None, {"computer"},
                                      use_override=False) is None


def test_no_loop_model_without_the_computer_tool(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)

    assert agent._computer_loop_model("ollama:qwen3.8:27b", "ollama", "ollama:qwen3.8:27b", None, {"search"},
                                      use_override=False) is None


def test_on_ollama_the_loop_request_keeps_the_cached_prompt(tmp_path, monkeypatch, reload_for_data_dir):
    """The prompt Ollama renders and caches comes from the model, the messages and the tools, and a change of the
    context size reloads the model: only `think` and its sampling preset may differ in the loop's request."""
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    from langchain_core.utils.function_calling import convert_to_openai_tool

    from row_bot import models
    from row_bot.providers import runtime
    from row_bot.providers.reasoning import ReasoningRequestPlan, canonical_reasoning_model_ref

    monkeypatch.setattr(models, "get_context_size", lambda *args, **kwargs: 32768)
    built: list = []
    monkeypatch.setattr(agent, "_get_llm_for_reasoning_plan", lambda label, plan, **kwargs: built.append(plan) or
                        runtime.create_chat_model("qwen3.8:27b", "ollama", reasoning_plan=plan))
    ref = canonical_reasoning_model_ref("ollama", "qwen3.8:27b")
    person = runtime.create_chat_model("qwen3.8:27b", "ollama", reasoning_plan=ReasoningRequestPlan(ref))
    loop = agent._computer_loop_model("ollama:qwen3.8:27b", "ollama", ref, ReasoningRequestPlan(ref), {"computer"},
                                      use_override=False)

    assert loop is not None and built[0].is_background
    tools = [convert_to_openai_tool({"name": "computer", "description": "Use an app.",
                                     "parameters": {"type": "object", "properties": {"action": {"type": "string"}}}})]
    messages = [SystemMessage(content="Rules."), HumanMessage(content="Type hello."),
                AIMessage(content="", tool_calls=[{"id": "c0", "name": "computer", "args": {"action": "screenshot"}}]),
                ToolMessage(content="Notepad is in front.", tool_call_id="c0", name="computer")]
    # The loop model asks at the lowest reasoning first (`primary`), and once more at the default if refused.
    sent, sent_in_loop = person._chat_params(messages, tools=tools), loop.primary._chat_params(messages, tools=tools)

    assert sent_in_loop.pop("think") is False
    sent.pop("think", None)
    options, options_in_loop = sent.pop("options"), sent_in_loop.pop("options")
    assert sent_in_loop == sent
    assert options_in_loop["num_ctx"] == options["num_ctx"] and options_in_loop["num_predict"] == options["num_predict"]
    assert set(options_in_loop) == set(options)  # Each mode's own sampling preset, nothing more.
