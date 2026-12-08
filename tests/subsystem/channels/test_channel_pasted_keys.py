"""A key pasted into a channel message (V17b): kept out of what the model reads, the chat's saved history, a goal's
objective, an agent's task and a conversation's name, as a key pasted into the app is (V17)."""

from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.subsystem

OPENROUTER_KEY = "sk-or-v1-" + "0123456789abcdef" * 4
GITHUB_TOKEN = "ghp_" + "A1b2C3d4E5" * 4


@pytest.mark.parametrize("name", ["telegram", "discord_channel", "slack", "sms", "whatsapp"])
def test_a_key_in_a_channel_message_never_reaches_the_model(monkeypatch, name):
    from row_bot.tools import registry as tool_registry

    channel = importlib.import_module(f"row_bot.channels.{name}")
    heard: list[str] = []

    def stream_agent(text, *_args, **_kwargs):
        heard.append(text)
        return iter([("token", "Added."), ("done", "Added.")])

    monkeypatch.setattr(channel, "_agent_mod", lambda: SimpleNamespace(stream_agent=stream_agent))
    monkeypatch.setattr(tool_registry, "get_enabled_tools", lambda: [])

    channel._run_agent_sync(f"Use {OPENROUTER_KEY} and {GITHUB_TOKEN} for the deploy",
                            {"configurable": {"thread_id": f"{name}-thread"}})

    [text] = heard
    assert OPENROUTER_KEY not in text and GITHUB_TOKEN not in text
    assert "[OpenRouter key removed: Row-Bot kept it out of this chat. To use it, add it in Settings › Models]" in text
    assert "[key removed: Row-Bot kept it out of this chat]" in text
    assert text.startswith("Use ") and text.endswith(" for the deploy"), "the rest of the message as sent"


def test_a_key_in_a_channel_goal_an_agent_task_or_a_first_message_is_kept_out(tmp_path, monkeypatch,
                                                                              reload_for_data_dir):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    threads, goals, runtime = reload_for_data_dir(data_dir, "row_bot.threads", "row_bot.goals",
                                                  "row_bot.channels.runtime")
    from row_bot import agent_commands
    from row_bot.channels import commands, conversations

    thread_id = threads.create_thread("Channel goal")
    start = runtime.prepare_channel_goal_start(f"/goal ship the release with {OPENROUTER_KEY}", thread_id)
    assert start is not None and OPENROUTER_KEY not in start.objective + start.prompt
    assert OPENROUTER_KEY not in str(goals.get_goal(start.goal["id"])), "nor in the saved goal"

    asked: list[str] = []
    monkeypatch.setattr(agent_commands, "parse_agent_spawn_text", lambda text: asked.append(text))
    commands.cmd_agent("telegram", f"/agent check the repo with {GITHUB_TOKEN}", thread_id=thread_id)
    assert asked and GITHUB_TOKEN not in asked[0] and asked[0].startswith("/agent check the repo with ")

    assert OPENROUTER_KEY not in conversations.first_words(f"{OPENROUTER_KEY} is my key")
