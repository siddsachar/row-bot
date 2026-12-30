import asyncio


def test_stream_graph_preserves_text_on_tool_call_chunks():
    from row_bot.agent import _stream_graph

    class AIMessageChunk:
        def __init__(self, content="", *, tool_calls=None, tool_call_chunks=None):
            self.content = content
            self.response_metadata = {}
            self.additional_kwargs = {}
            self.tool_calls = tool_calls or []
            self.tool_call_chunks = tool_call_chunks or []

    class FakeToolCallMessage:
        type = "ai"
        content = ""
        tool_calls = [{"id": "call_search", "name": "web_search", "args": {"query": "test"}}]

    class FakeToolMessage:
        type = "tool"
        name = "web_search"
        content = "result"

    class FakeState:
        next = None
        tasks = []
        values = {"messages": []}

    class FakeAgent:
        def stream(self, input_data, config, stream_mode):
            yield ("messages", (AIMessageChunk("I'll"), {"langgraph_node": "agent"}))
            yield (
                "messages",
                (
                    AIMessageChunk(
                        " check that now.",
                        tool_call_chunks=[{"name": "web_search", "args": "{}"}],
                    ),
                    {"langgraph_node": "agent"},
                ),
            )
            yield ("updates", {"agent": {"messages": [FakeToolCallMessage()]}})
            yield ("updates", {"tools": {"messages": [FakeToolMessage()]}})
            yield ("messages", (AIMessageChunk(" The result is ready."), {"langgraph_node": "agent"}))
            yield ("updates", {})

        def get_state(self, config):
            return FakeState()

    events = list(_stream_graph(FakeAgent(), {}, {"configurable": {"thread_id": "test-channel-stream"}}))
    token_text = "".join(payload for event_type, payload in events if event_type == "token")
    done_text = [payload for event_type, payload in events if event_type == "done"][-1]
    tool_payload = [payload for event_type, payload in events if event_type == "tool_call"][0]

    assert "I'll check that now." in token_text
    assert "I'll check that now." in done_text
    assert "The result is ready." in done_text
    assert "Web Search" in str(tool_payload)
    assert tool_payload.get("raw_name") == "web_search"
    assert tool_payload.get("id") == "call_search"


def test_channel_final_answer_prefers_model_text_over_tool_reports():
    from row_bot.channels.agent_output import assemble_agent_answer

    answer = assemble_agent_answer("Here is the answer.", ["Using Search...", "Search done"])

    assert answer == "Here is the answer."


def test_channel_final_answer_falls_back_to_tool_reports_without_model_text():
    from row_bot.channels.agent_output import assemble_agent_answer

    answer = assemble_agent_answer("  ", ["Using Search...", "Search done"])

    assert answer == "Using Search...\nSearch done"


def test_telegram_setting_audit_appends_to_model_answer():
    from row_bot.channels.telegram import _assemble_telegram_agent_answer

    answer = _assemble_telegram_agent_answer(
        "Done.",
        ["Using Row-Bot Status...", "Row-Bot Status done"],
        ["Thread model override changed to: model:anthropic:claude-fable-5"],
    )

    assert answer == (
        "Done.\n\n"
        "Thread model override changed to: model:anthropic:claude-fable-5"
    )


def test_telegram_setting_audit_replaces_generic_tool_reports_without_model_text():
    from row_bot.channels.telegram import _assemble_telegram_agent_answer

    answer = _assemble_telegram_agent_answer(
        "",
        ["Using Row-Bot Status...", "Row-Bot Status done"],
        ["Global default model changed to: model:codex:gpt-5.5"],
    )

    assert answer == "Global default model changed to: model:codex:gpt-5.5"


def test_telegram_setting_audit_can_surface_legacy_scope_refusal():
    from row_bot.channels.telegram import _setting_tool_audit_line

    line = _setting_tool_audit_line({
        "raw_name": "row_bot_update_setting",
        "content": "Model scope is ambiguous in this conversation, so I did not change anything.",
    })

    assert line.startswith("Model scope is ambiguous")


def test_telegram_send_html_splits_plain_text_fallback():
    from telegram.error import BadRequest
    from row_bot.channels.telegram import MAX_TG_MESSAGE_LEN, _send_html

    class FakeTarget:
        def __init__(self):
            self.sent = []

        async def reply_text(self, text, **kwargs):
            if kwargs.get("parse_mode") == "HTML":
                raise BadRequest("Can't parse entities: unclosed tag")
            self.sent.append((text, kwargs))

    async def run_case():
        target = FakeTarget()
        await _send_html(target, "<b>" + ("x" * (MAX_TG_MESSAGE_LEN * 2 + 37)) + "</b>")
        return target.sent

    sent = asyncio.run(run_case())

    assert len(sent) >= 3
    assert all(len(text) <= MAX_TG_MESSAGE_LEN for text, _kwargs in sent)
    assert all("parse_mode" not in kwargs for _text, kwargs in sent)


_AROUND_A_TOOL = [
    ("token", "Here is the collar you like."),
    ("tool_call", "Browser"),
    ("tool_done", {"name": "Browser", "raw_name": "browser_navigate"}),
    ("token", "I found the Charlie II."),
]


def test_sms_words_either_side_of_a_tool_stay_apart(monkeypatch):
    from types import SimpleNamespace

    from row_bot.channels import sms

    monkeypatch.setattr(sms, "_agent_mod", lambda: SimpleNamespace(stream_agent=lambda *_args, **_kwargs: iter(_AROUND_A_TOOL)))

    answer, _interrupt, _notices = sms._run_agent_sync("Find the jacket", {"configurable": {"thread_id": "sms-chat"}})

    assert "you like.\n\nI found the Charlie II." in answer


def test_a_plugin_channels_plain_reply_keeps_words_either_side_of_a_tool_apart():
    from row_bot.plugins.api import ChannelOutboundCallbacks
    from row_bot.plugins.channel_runtime import _consume_stream_events

    turn = asyncio.run(_consume_stream_events(
        lambda: iter(_AROUND_A_TOOL), ChannelOutboundCallbacks(send_text=lambda _text: None),
        use_stream=False, deliver_final=False))

    assert turn.answer == "Here is the collar you like.\n\nI found the Charlie II."
