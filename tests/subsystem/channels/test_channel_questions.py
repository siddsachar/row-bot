"""Row-Bot's questions in chat apps (N4).

Telegram, Slack and Discord show a button per option (toggles plus Done when
several may be picked, S19); WhatsApp and SMS number the options and read the
reply.
Replying with words is the person's own answer, "skip" skips, and several
questions are asked one at a time. The turn goes on with the answer for the
question alone; an approval waiting in the same chat is never answered by it.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from row_bot import questions
from row_bot.channels import approval as helpers

pytestmark = pytest.mark.subsystem

_BETA = {"header": "Beta timing", "question": "When should the beta go out?",
         "options": [{"label": "Beta.1 now (Recommended)", "description": "Ship today."},
                     {"label": "After the fixes", "description": "About two days."}]}
_PAGES = {"header": "Pages", "question": "Which pages go in?", "multi_select": True,
          "options": [{"label": "Plans"}, {"label": "Ledger"}, {"label": "Docs"}]}


def _asked(*items: dict) -> dict:
    return {**questions.card(questions.normalize(list(items))), "__interrupt_id": "q-1"}


# ── Numbered replies (Discord, Slack, WhatsApp, SMS) ─────────────────────────


def test_a_question_reads_as_numbered_options_with_how_to_answer() -> None:
    text = helpers.interrupt_prompt([_asked(_BETA)], "Reply YES or NO.")

    assert text.splitlines() == [
        "❓ Row-Bot has a question: Beta timing",
        "When should the beta go out?",
        "1. Beta.1 now (recommended): Ship today.",
        "2. After the fixes: About two days.",
        "",
        "Reply with a number, or write your own answer. Reply skip to skip.",
    ]
    assert "YES or NO" not in text


@pytest.mark.parametrize(("reply", "expected"), [
    ("2", {"choices": [1], "other": ""}),
    (" 1 ", {"choices": [0], "other": ""}),
    ("only plans for now", {"choices": [], "other": "only plans for now"}),
])
def test_a_reply_answers_with_the_option_number_or_the_persons_own_words(reply, expected) -> None:
    pending = {"data": [_asked(_BETA)]}

    state, value = helpers.question_reply(pending, reply)

    assert state == "answered"
    assert value == questions.answer(_asked(_BETA), [expected])
    assert helpers.question_resume(pending["data"], value) == {"q-1": value}


@pytest.mark.parametrize("reply", ["3", "1 2", "0"])
def test_a_number_that_isnt_an_option_asks_again(reply) -> None:
    state, hint = helpers.question_reply({"data": [_asked(_BETA)]}, reply)

    assert state == "again"
    assert hint.startswith("Reply with one number from 1 to 2")


def test_skip_skips_the_whole_card() -> None:
    assert helpers.question_reply({"data": [_asked(_BETA, _PAGES)]}, "Skip") == ("skipped", questions.skipped())
    assert helpers.answered_text([_asked(_BETA)], questions.skipped()).startswith("Skipped.")


def test_several_questions_are_asked_one_at_a_time() -> None:
    pending = {"data": [_asked(_BETA, _PAGES)]}

    state, prompt = helpers.question_reply(pending, "1")
    assert state == "next"
    assert prompt.splitlines()[0] == "❓ Row-Bot has a question (2 of 2): Pages"
    assert "Reply with one or more numbers, like 1 3" in prompt

    state, value = helpers.question_reply(pending, "1 3")
    assert state == "answered"
    assert helpers.answered_text(pending["data"], value) == "You chose: Beta timing: Beta.1 now; Pages: Plans, Docs"


def test_a_resolved_request_reads_in_words_on_other_chats() -> None:
    assert [helpers.resolution_words(status) for status in ("approved", "denied", "answered", "skipped")] == [
        "✅ Approved", "❌ Denied", "✅ Answered", "⏭️ Skipped"]


# ── Discord ──────────────────────────────────────────────────────────────────

discord = pytest.importorskip("discord")
PERSON = 4242


@pytest.fixture
def discord_bot(tmp_path, reload_for_data_dir, monkeypatch):
    reload_for_data_dir(tmp_path / "data", "row_bot.tasks", "row_bot.threads")
    from row_bot.channels import discord_channel
    from row_bot.channels.streaming import ChannelDeliveryResult

    delivered = ChannelDeliveryResult(delivered=True, streamed=True, finalized=True, fallback_sent=False,
                                      transport="discord:edit", final_text="answer")
    resumed: list[dict] = []
    asked = {"data": [_asked(_BETA)]}

    async def streamed_turn(channel, text: str, config: dict):
        return "", asked["data"], [], [], delivered

    async def resumed_turn(channel, config, approved, *, interrupt_ids=None, resume_values=None):
        resumed.append(resume_values)
        return "Going with that.", None, [], [], delivered

    from row_bot.channels import base

    monkeypatch.setattr(base, "_channel_activity", {})  # this chat's messages stay this test's own
    monkeypatch.setattr(discord_channel, "_is_authorised", lambda user_id: user_id == PERSON)
    monkeypatch.setattr(discord_channel, "_stream_agent_turn_to_discord", streamed_turn)
    monkeypatch.setattr(discord_channel, "_stream_agent_resume_to_discord", resumed_turn)
    for name in ("_pending_interrupts", "_interrupt_by_message", "_interrupt_by_channel",
                 "_pending_task_approvals", "_task_approval_by_channel"):
        monkeypatch.setattr(discord_channel, name, {})

    class Channel:
        id = 501
        type = discord.ChannelType.private

        def __init__(self) -> None:
            self.sent: list[tuple[Any, dict]] = []
            self.edits: list[tuple[int, dict]] = []

        async def send(self, content: Any = None, **kwargs: Any):
            self.sent.append((content, kwargs))
            return SimpleNamespace(id=len(self.sent) + 9000)

        def get_partial_message(self, message_id: int):
            async def edit(**kwargs: Any) -> None:
                self.edits.append((message_id, kwargs))

            return SimpleNamespace(id=message_id, edit=edit)

        async def trigger_typing(self) -> None:
            return None

    channel = Channel()

    def say(text: str) -> None:
        message = SimpleNamespace(channel=channel, content=text, mentions=[], attachments=[],
                                  author=SimpleNamespace(id=PERSON, bot=False))

        async def noop(*_args: Any, **_kwargs: Any) -> None:
            return None

        message.add_reaction = message.remove_reaction = noop
        asyncio.run(discord_channel._on_discord_message(SimpleNamespace(user=SimpleNamespace(id=777)), message))

    def tap(label: str, *, user: int = PERSON) -> None:
        view = next((kwargs["view"] for _id, kwargs in reversed(channel.edits) if kwargs.get("view")), None)
        card_id = channel.edits[-1][0] if channel.edits else len(channel.sent) + 9000
        view = view or channel.sent[-1][1]["view"]
        value = next(item.custom_id for item in view.children if item.label == label).removeprefix("rowbot_q:")
        asyncio.run(discord_channel._handle_discord_question_button(channel, SimpleNamespace(id=card_id), value,
                                                                    user_id=user))

    return SimpleNamespace(module=discord_channel, channel=channel, say=say, tap=tap, resumed=resumed)


def _buttons(view) -> list[str]:
    return [item.label for item in view.children]


def test_discord_shows_a_button_per_option_and_the_turn_goes_on_with_the_tap(discord_bot) -> None:
    discord_bot.say("plan the beta")
    question, kwargs = discord_bot.channel.sent[-1]
    assert "**Row-Bot has a question** · Beta timing" in question
    assert _buttons(kwargs["view"]) == ["Beta.1 now (recommended)", "After the fixes", "Skip"]

    discord_bot.tap("After the fixes")

    assert discord_bot.resumed == [{"q-1": questions.answer(_asked(_BETA), [{"choices": [1], "other": ""}])}]
    assert discord_bot.channel.edits[-1][1] == {"content": "You chose: After the fixes", "view": None}


def test_discord_question_buttons_answer_only_for_the_paired_person(discord_bot) -> None:
    discord_bot.say("plan the beta")
    discord_bot.tap("After the fixes", user=1)

    assert discord_bot.channel.edits == [] and discord_bot.resumed == []


def test_discord_a_reply_is_the_persons_own_answer_and_closes_the_card(discord_bot) -> None:
    discord_bot.say("plan the beta")
    discord_bot.say("after Friday's demo")

    own = questions.answer(_asked(_BETA), [{"choices": [], "other": "after Friday's demo"}])
    assert discord_bot.resumed == [{"q-1": own}]
    assert discord_bot.channel.edits[-1][1] == {"content": helpers.answered_text(_asked(_BETA), own), "view": None}


def test_discord_answers_a_workflows_question_with_its_buttons(discord_bot, monkeypatch) -> None:
    from row_bot import tasks

    answered: list[tuple] = []
    monkeypatch.setattr(tasks, "respond_to_approval",
                        lambda token, approved, **kwargs: answered.append((token, approved, kwargs["answer"])) or True)
    entry = {"resume_token": "token-1", "task_name": "Daily plan", "dm_channel_id": discord_bot.channel.id,
             "data": _asked(_PAGES)}
    progress = helpers.start_question(entry)
    discord_bot.module._pending_task_approvals[77] = entry
    discord_bot.module._task_approval_by_channel[discord_bot.channel.id] = 77

    async def card():
        return discord_bot.module._make_discord_question_view(entry["data"], progress)

    discord_bot.channel.edits.append((77, {"view": asyncio.run(card())}))
    discord_bot.tap("☐ Docs")
    view = discord_bot.channel.edits[-1][1]["view"]
    assert _buttons(view)[:3] == ["☐ Plans", "☐ Ledger", "☑ Docs"]
    assert [item.label for item in view.children if item.style is discord.ButtonStyle.primary] == ["Done"]
    discord_bot.tap("Done")

    assert answered == [("token-1", True, questions.answer(_asked(_PAGES), [{"choices": [2], "other": ""}]))]
    assert discord_bot.channel.edits[-1][1] == {"content": "You chose: Docs", "view": None}
    assert discord_bot.resumed == []


# ── Slack ────────────────────────────────────────────────────────────────────


@pytest.fixture
def slack_chat(tmp_path, reload_for_data_dir, monkeypatch):
    reload_for_data_dir(tmp_path / "data", "row_bot.tasks", "row_bot.threads")
    from row_bot.channels import slack
    from row_bot.channels.streaming import ChannelDeliveryResult

    delivered = ChannelDeliveryResult(delivered=True, streamed=True, finalized=True, fallback_sent=False,
                                      transport="slack:edit", final_text="answer")
    chat = SimpleNamespace(module=slack, resumed=[], said=[], posts=[], updates=[], statuses=[],
                           asked=[_asked(_BETA, _PAGES)], refuse_status=False)

    async def streamed_turn(_client, channel_id, text, config, *, thread_ts=None):
        return "", chat.asked, [], [], delivered

    async def resumed_turn(_client, channel_id, config, approved, *, interrupt_ids=None, resume_values=None,
                           thread_ts=None):
        chat.resumed.append(resume_values)
        return "Going with that.", None, [], [], delivered

    class Client:
        async def chat_postMessage(self, **kwargs: Any) -> dict:
            chat.posts.append(kwargs)
            return {"channel": kwargs["channel"], "ts": "9.1"}

        async def chat_update(self, **kwargs: Any) -> dict:
            chat.updates.append(kwargs)
            return {"ok": True}

        async def assistant_threads_setStatus(self, **kwargs: Any) -> dict:
            if chat.refuse_status:
                raise RuntimeError("method_not_supported_for_channel_type")
            chat.statuses.append(kwargs)
            return {"ok": True}

        async def reactions_add(self, **_kwargs: Any) -> None:
            return None

        async def reactions_remove(self, **_kwargs: Any) -> None:
            return None

    async def say(text: str, **_kwargs: Any) -> None:
        chat.said.append(text)

    async def no_buttons(*_args: Any, **_kwargs: Any) -> None:
        return None

    from row_bot.channels import base

    monkeypatch.setattr(base, "_channel_activity", {})  # this chat's messages stay this test's own
    monkeypatch.setattr(slack, "_bot_user_id", "UBOT")
    monkeypatch.setattr(slack, "_is_authorised", lambda user_id: user_id == "UPERSON")
    monkeypatch.setattr(slack, "_stream_agent_turn_to_slack", streamed_turn)
    monkeypatch.setattr(slack, "_stream_agent_resume_to_slack", resumed_turn)
    monkeypatch.setattr(slack, "_send_slack_surface_buttons", no_buttons)
    monkeypatch.setattr(slack, "_thread_status_refused", False)
    for name in ("_pending_interrupts", "_interrupt_by_message", "_interrupt_by_channel",
                 "_pending_task_approvals", "_approval_by_channel"):
        monkeypatch.setattr(slack, name, {})

    def message(text: str, ts: str) -> None:
        event = {"user": "UPERSON", "channel": "D1", "channel_type": "im", "text": text, "ts": ts}
        asyncio.run(slack._route_message_event(event, say, Client()))

    def mention(text: str, ts: str, thread_ts: str) -> None:
        event = {"user": "UPERSON", "channel": "C1", "channel_type": "channel", "text": f"<@UBOT> {text}", "ts": ts,
                 "thread_ts": thread_ts}
        asyncio.run(slack._handle_mention(event, say, Client()))

    def tap(label: str, *, user: str = "UPERSON") -> None:
        card = chat.updates[-1] if chat.updates and chat.updates[-1]["blocks"] else chat.posts[-1]
        value = next(button["value"] for button in card["blocks"][1]["elements"] if button["text"]["text"] == label)
        body = {"user": {"id": user}, "channel": {"id": "D1"}, "message": {"ts": "9.1"},
                "actions": [{"action_id": "rowbot_q_0", "value": value}]}
        asyncio.run(slack._handle_question_button(body, Client()))

    chat.message, chat.mention, chat.tap = message, mention, tap
    return chat


def _labels(card: dict) -> list[str]:
    return [button["text"]["text"] for button in card["blocks"][1]["elements"]]


def test_slack_shows_a_button_per_option_and_the_turn_goes_on_with_the_taps(slack_chat) -> None:
    slack_chat.message("plan the beta", "100.1")
    card = slack_chat.posts[-1]
    assert _labels(card) == ["Beta.1 now (recommended)", "After the fixes", "Skip"]
    assert "Row-Bot has a question* (1 of 2)" in card["blocks"][0]["text"]["text"]

    slack_chat.tap("Beta.1 now (recommended)")
    assert _labels(slack_chat.updates[-1]) == ["☐ Plans", "☐ Ledger", "☐ Docs", "Done", "Skip"]
    styles = [button.get("style") for button in slack_chat.updates[-1]["blocks"][1]["elements"]]
    assert styles == [None, None, None, "primary", None]  # Done stands out from the options.
    slack_chat.tap("Done")  # Nothing picked yet: nothing happens.
    slack_chat.tap("☐ Ledger")
    slack_chat.tap("☐ Docs")
    assert _labels(slack_chat.updates[-1])[:3] == ["☐ Plans", "☑ Ledger", "☑ Docs"]
    slack_chat.tap("Done")

    expected = questions.answer(_asked(_BETA, _PAGES), [{"choices": [0], "other": ""}, {"choices": [1, 2], "other": ""}])
    assert slack_chat.resumed == [{"q-1": expected}]
    closed = [update for update in slack_chat.updates if update["blocks"] == []]
    assert closed[0]["text"].startswith("You chose: ")


def test_slack_a_reply_answers_the_card_in_place_and_skip_skips_it(slack_chat) -> None:
    slack_chat.message("plan the beta", "100.1")
    slack_chat.message("after Friday's demo", "100.2")  # The person's own words answer the first question.
    assert _labels(slack_chat.updates[-1])[-2:] == ["Done", "Skip"] and slack_chat.said == []

    slack_chat.message("skip", "100.3")

    assert slack_chat.resumed == [{"q-1": questions.skipped()}]
    assert slack_chat.updates[-1] == {"channel": "D1", "ts": "9.1", "blocks": [],
                                      "text": "Skipped. Row-Bot goes on with its recommendation."}


def test_slack_question_buttons_answer_only_for_the_paired_person(slack_chat) -> None:
    slack_chat.message("plan the beta", "100.1")
    slack_chat.tap("After the fixes", user="USOMEONE")

    assert slack_chat.updates == [] and slack_chat.resumed == []


def test_slack_answers_a_workflows_question_with_its_buttons(slack_chat, monkeypatch) -> None:
    from row_bot import tasks

    answered: list[tuple] = []
    monkeypatch.setattr(tasks, "respond_to_approval",
                        lambda token, approved, **kwargs: answered.append((token, approved, kwargs["answer"])) or True)
    entry = {"resume_token": "token-1", "task_name": "Daily plan", "dm_channel_id": "D1", "lookup_key": "D1",
             "data": _asked(_BETA)}
    progress = helpers.start_question(entry)
    slack_chat.module._pending_task_approvals["9.1"] = entry
    slack_chat.module._approval_by_channel["D1"] = "9.1"
    slack_chat.posts.append({"blocks": slack_chat.module._slack_question_blocks(entry["data"], progress)})

    slack_chat.tap("After the fixes")

    assert answered == [("token-1", True, questions.answer(_asked(_BETA), [{"choices": [1], "other": ""}]))]
    assert slack_chat.updates[-1]["text"] == "You chose: After the fixes" and slack_chat.resumed == []


def test_slack_shows_its_working_status_in_a_channel_thread_and_clears_it(slack_chat) -> None:
    slack_chat.asked = None
    slack_chat.mention("what's new?", "200.2", "200.1")

    assert slack_chat.statuses == [{"channel_id": "C1", "thread_ts": "200.1", "status": "is working…"},
                                   {"channel_id": "C1", "thread_ts": "200.1", "status": ""}]


def test_slack_shows_no_working_status_in_a_dm_or_once_slack_refuses_it(slack_chat) -> None:
    slack_chat.asked = None
    slack_chat.message("what's new?", "100.1")
    assert slack_chat.statuses == []  # A DM's reply isn't in a thread: the 👀 shows Row-Bot is working.

    slack_chat.refuse_status = True
    slack_chat.mention("what's new?", "200.2", "200.1")
    slack_chat.refuse_status = False
    slack_chat.mention("and now?", "200.3", "200.1")

    assert slack_chat.statuses == []


# ── Telegram ─────────────────────────────────────────────────────────────────


def test_telegram_shows_a_button_per_option_and_toggles_plus_done_for_several() -> None:
    from row_bot.channels import telegram

    pending = {"data": [_asked(_BETA, _PAGES)]}
    text, keyboard = telegram._start_question(pending)
    token = pending["question_progress"]["token"]

    assert "<b>Row-Bot has a question</b> (1 of 2) · Beta timing" in text
    assert [[(button.text, button.callback_data) for button in row] for row in keyboard.inline_keyboard] == [
        [("Beta.1 now (recommended)", f"q:{token}:0:0")],
        [("After the fixes", f"q:{token}:0:1")],
        [("Skip", f"q:{token}:0:s")],
    ]
    pending["question_progress"].update(step=1, picked=[2])
    rows = telegram._question_keyboard(questions.question_item(pending["data"]), pending["question_progress"])
    assert [[button.text for button in row] for row in rows.inline_keyboard] == [
        ["☐ Plans"], ["☐ Ledger"], ["☑ Docs"], ["Done", "Skip"]]


class _Query:
    def __init__(self, data: str, message_id: int) -> None:
        self.data = data
        self.message = SimpleNamespace(message_id=message_id, message_thread_id=None)
        self.edits: list[str] = []
        self.markups: list[Any] = []

    async def answer(self) -> None:
        return None

    async def edit_message_text(self, text: str, **_kwargs: Any) -> None:
        self.edits.append(text)

    async def edit_message_reply_markup(self, reply_markup: Any = None) -> None:
        self.markups.append(reply_markup)


def _tap(telegram, query: _Query) -> None:
    async def send(*_args: Any, **_kwargs: Any) -> None:
        return None

    update = SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(id=55, send_message=send),
                             effective_user=SimpleNamespace(id=1))
    asyncio.run(telegram._handle_callback(update, SimpleNamespace(chat_data={})))


@pytest.fixture
def telegram_chat(monkeypatch):
    from row_bot.channels import telegram

    continued: list[tuple] = []

    async def continue_after(update, context, chat_id, pending, approved, message, *, resume_values=None):
        continued.append((approved, resume_values))

    monkeypatch.setattr(telegram, "_is_authorised", lambda update: True)
    monkeypatch.setattr(telegram, "_continue_after_interrupt", continue_after)
    monkeypatch.setattr(telegram, "_pending_interrupts", {})
    monkeypatch.setattr(telegram, "_pending_task_approvals", {})
    return telegram, continued


def test_telegram_buttons_answer_each_question_and_the_turn_goes_on(telegram_chat) -> None:
    telegram, continued = telegram_chat
    pending = {"data": [_asked(_BETA, _PAGES)], "config": {}}
    telegram._start_question(pending)
    telegram._pending_interrupts[55] = pending
    token = pending["question_progress"]["token"]

    _tap(telegram, _Query(f"q:{token}:0:1", 10))      # After the fixes
    _tap(telegram, _Query(f"q:{token}:0:0", 10))      # a stale tap on the first question's buttons
    _tap(telegram, _Query(f"q:{token}:1:0", 10))      # toggle Plans
    _tap(telegram, _Query(f"q:{token}:1:2", 10))      # toggle Docs
    _tap(telegram, _Query(f"q:{token}:1:0", 10))      # Plans off again
    done = _Query(f"q:{token}:1:d", 10)
    _tap(telegram, done)

    expected = questions.answer(_asked(_BETA, _PAGES), [{"choices": [1], "other": ""}, {"choices": [2], "other": ""}])
    assert continued == [(True, {"q-1": expected})]
    assert done.edits == ["You chose: Beta timing: After the fixes; Pages: Docs"]
    assert 55 not in telegram._pending_interrupts


def test_telegram_approve_and_deny_never_answer_a_question(telegram_chat) -> None:
    telegram, continued = telegram_chat
    pending = {"data": [_asked(_BETA)], "config": {}}
    telegram._start_question(pending)
    telegram._pending_interrupts[55] = pending

    _tap(telegram, _Query("interrupt_approve", 10))

    assert continued == []
    assert telegram._pending_interrupts[55] is pending


def test_telegram_skips_a_workflows_question_from_its_buttons(telegram_chat, monkeypatch) -> None:
    from row_bot import tasks

    telegram, _continued = telegram_chat
    responses: list[tuple] = []
    monkeypatch.setattr(tasks, "respond_to_approval",
                        lambda token, approved, **kwargs: responses.append((token, approved, kwargs["answer"])) or True)
    pending = {"resume_token": "token-1", "task_name": "Daily plan", "data": _asked(_BETA)}
    telegram._start_question(pending)
    telegram._pending_task_approvals[20] = pending

    _tap(telegram, _Query(f"q:{pending['question_progress']['token']}:0:s", 20))

    assert responses == [("token-1", False, questions.skipped())]
    assert 20 not in telegram._pending_task_approvals
