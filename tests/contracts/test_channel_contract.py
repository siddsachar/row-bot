from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from row_bot.channels.streaming import ChannelDeliveryResult
from tests.fixtures.channels import FakeChannel, approval_payload


pytestmark = pytest.mark.contract


def test_fake_channel_lifecycle_and_message_contract() -> None:
    channel = FakeChannel()

    assert channel.is_configured() is True
    assert channel.is_running() is False
    assert asyncio.run(channel.start()) is True
    assert channel.is_running() is True

    channel.send_message("target", "hello")
    channel.send_photo("target", "image.png", "caption")
    channel.send_document("target", "file.txt", None)

    assert channel.messages[0].text == "hello"
    assert channel.photos == [("target", "image.png", "caption")]
    assert channel.documents == [("target", "file.txt", None)]

    asyncio.run(channel.stop())
    assert channel.is_running() is False


def test_fake_channel_approval_contract_records_resolution() -> None:
    channel = FakeChannel(name="approval-fake")
    asyncio.run(channel.start())

    ref = channel.send_approval_request(
        "target",
        {"tool": "dangerous_tool"},
        {"task_name": "Contract", "resume_token": "resume-1", "message": "Approve?"},
    )
    channel.update_approval_message(ref or "", "approved", source="web")

    assert ref == "approval-fake-approval-1"
    assert channel.approvals[0]["config"]["resume_token"] == "resume-1"
    assert channel.approval_updates == [("approval-fake-approval-1", "approved", "web")]
    assert approval_payload("resume-1", True) == {"resume_token": "resume-1", "approved": True, "source": "fake"}


def test_generic_new_moves_a_chat_only_through_its_adapters_hook() -> None:
    from row_bot.channels import commands

    moved: list[str] = []

    refused = commands.dispatch("Fake Channel", "/new")
    started = commands.dispatch("Fake Channel", "/new", new_conversation=lambda: moved.append("chat"))
    custom = commands.dispatch("Fake Channel", "/new", new_conversation=lambda: "Reply in this thread.")

    assert refused == "Fake Channel can't start a new conversation from here."
    assert started == commands.NEW_CONVERSATION_STARTED
    assert custom == "Reply in this thread."
    assert moved == ["chat"]
    assert "`/new`" in commands.cmd_help("Fake Channel")
    assert "`/keepgoing`" in commands.cmd_help("Fake Channel")


def test_every_channel_has_project_for_the_chat_it_came_from() -> None:
    """``/project`` (5.6 P7) is listed in /help and works only on the chat a command came from."""
    from row_bot.channels import commands

    assert "`/project`" in commands.cmd_help("Fake Channel")
    assert commands.is_thread_scoped_command("/project Writing")
    assert commands.dispatch("Fake Channel", "/project none") == (
        "Fake Channel could not identify the current conversation thread.")


def test_channel_base_thread_id_contract() -> None:
    channel = FakeChannel(name="slack")

    assert channel.make_thread_id("abc123") == "slack_abc123"
    assert channel.get_default_target() == "fake-user"
    assert channel.config_fields[0].key == "fake_target"


class _SlackClient:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def chat_update(self, **_kwargs) -> dict:
        self.calls.append("update")
        return {"ok": True}

    async def chat_postMessage(self, **_kwargs) -> dict:
        self.calls.append("post")
        return {"ok": True}


class _DiscordMessage:
    id = 77

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def edit(self, **_kwargs) -> None:
        self.calls.append("edit")


class _DiscordChannel:
    id = 42

    async def send(self, *_args, **_kwargs) -> None:
        return None


def _slack_button(monkeypatch, kind: str):
    """Slack with one pending approval of ``kind``: a press(user) coroutine, whether it is still pending,
    and what a press touched."""
    from row_bot.channels import slack

    for name in ("_pending_interrupts", "_interrupt_by_message", "_interrupt_by_channel",
                 "_pending_task_approvals", "_approval_by_channel"):
        monkeypatch.setattr(slack, name, {})
    monkeypatch.setattr(slack, "get_channel_secret", lambda _channel, key: "U_OWNER" if key == "SLACK_USER_ID" else "")
    monkeypatch.setattr(slack.ch_auth, "is_user_approved", lambda _channel, user: user == "U_PAIRED")
    client, resolved = _SlackClient(), []
    if kind == "task":
        slack._pending_task_approvals["approval-ts"] = {"resume_token": "resume-1", "task_name": "Send report",
                                                        "dm_channel_id": "D1"}
        monkeypatch.setattr("row_bot.tasks.respond_to_approval",
                            lambda token, approved, **_kwargs: resolved.append((token, approved)) or True)
        action = slack._handle_approval_button
    else:
        slack._store_slack_interrupt(channel_id="D1", interrupt_data=[{"__interrupt_id": "i1", "tool": "shell"}],
                                     config={"configurable": {"thread_id": "t1"}}, thread_ts=None,
                                     message_ts="approval-ts")

        async def resume(_client, _channel, _config, approved, **_kwargs):
            resolved.append(("interrupt", approved))
            return "", None, [], [], ChannelDeliveryResult(delivered=True)

        monkeypatch.setattr(slack, "_stream_agent_resume_to_slack", resume)
        monkeypatch.setattr(slack.ch_runtime, "resolve_goal_approval_for_config", lambda *_args: None)
        monkeypatch.setattr(slack.ch_runtime, "thread_id_from_config", lambda _config: None)
        action = slack._handle_interrupt_button

    def press(user: str | None) -> None:
        body = {"channel": {"id": "D1"}, "message": {"ts": "approval-ts"}}
        if user is not None:
            body["user"] = {"id": user}
        asyncio.run(action(body, client, approved=True))

    def pending() -> bool:
        return bool(slack._pending_task_approvals or slack._pending_interrupts)

    return press, pending, resolved, client.calls


def _discord_button(monkeypatch, kind: str):
    from row_bot.channels import discord_channel

    for name in ("_pending_interrupts", "_interrupt_by_message", "_interrupt_by_channel",
                 "_pending_task_approvals", "_task_approval_by_channel"):
        monkeypatch.setattr(discord_channel, name, {})
    monkeypatch.setattr(discord_channel, "get_channel_secret",
                        lambda _channel, key: "1001" if key == "DISCORD_USER_ID" else "")
    monkeypatch.setattr(discord_channel.ch_auth, "is_user_approved", lambda _channel, user: user == "2002")
    channel, message, resolved = _DiscordChannel(), _DiscordMessage(), []
    if kind == "task":
        discord_channel._pending_task_approvals[77] = {"resume_token": "resume-1", "task_name": "Send report",
                                                       "dm_channel_id": 42}
        monkeypatch.setattr("row_bot.tasks.respond_to_approval",
                            lambda token, approved, **_kwargs: resolved.append((token, approved)) or True)
        action = discord_channel._handle_discord_task_approval_button
    else:
        discord_channel._store_discord_interrupt(channel_id=42, interrupt_data=[{"__interrupt_id": "i1"}],
                                                 config={"configurable": {"thread_id": "t1"}}, message_id=77)

        async def resume(_channel, _config, approved, **_kwargs):
            resolved.append(("interrupt", approved))
            return "", None, [], [], ChannelDeliveryResult(delivered=True)

        monkeypatch.setattr(discord_channel, "_stream_agent_resume_to_discord", resume)
        monkeypatch.setattr(discord_channel.ch_runtime, "resolve_goal_approval_for_config", lambda *_args: None)
        monkeypatch.setattr(discord_channel.ch_runtime, "thread_id_from_config", lambda _config: None)
        action = discord_channel._handle_discord_interrupt_button

    def press(user: str | None) -> None:
        asyncio.run(action(channel, message, approved=True, user_id=None if user is None else int(user)))

    def pending() -> bool:
        return bool(discord_channel._pending_task_approvals or discord_channel._pending_interrupts)

    return press, pending, resolved, message.calls


CHANNEL_BUTTONS = {
    # channel: (pending approval, owner, a DM-paired user, someone else in the channel)
    "slack": (_slack_button, "U_OWNER", "U_PAIRED", "U_STRANGER"),
    "discord": (_discord_button, "1001", "2002", "3003"),
}


@pytest.mark.parametrize("kind", ["task", "interrupt"])
@pytest.mark.parametrize("channel_name", sorted(CHANNEL_BUTTONS))
def test_an_approval_button_pressed_by_anyone_but_the_owner_changes_nothing(monkeypatch, channel_name, kind):
    """Anyone in a channel can press the bot's buttons; only the paired owner's press answers an approval."""
    setup, owner, _paired, stranger = CHANNEL_BUTTONS[channel_name]
    press, pending, resolved, touched = setup(monkeypatch, kind)

    press(stranger)
    press(None)

    assert pending() and resolved == [] and touched == []

    press(owner)

    assert not pending() and len(resolved) == 1


@pytest.mark.parametrize("channel_name", sorted(CHANNEL_BUTTONS))
def test_a_dm_paired_user_answers_like_the_configured_owner(monkeypatch, channel_name):
    setup, _owner, paired, _stranger = CHANNEL_BUTTONS[channel_name]
    press, pending, resolved, _touched = setup(monkeypatch, "task")

    press(paired)

    assert not pending() and resolved == [("resume-1", True)]


@pytest.mark.parametrize("module_name", ["telegram", "whatsapp"])
def test_voice_note_channels_offer_the_voice_reply_switch_on_by_default(module_name):
    """Telegram and WhatsApp answer a voice note with one (VD9) unless the person turns it off."""
    import importlib

    from row_bot.channels import voice_replies

    module = importlib.import_module(f"row_bot.channels.{module_name}")
    channel = next(value for value in vars(module).values() if getattr(value, "name", None) == module_name
                   and hasattr(value, "config_fields"))
    (field,) = [field for field in channel.config_fields if field.key == voice_replies.VOICE_REPLIES_KEY]

    assert channel.capabilities.voice_in is True
    assert (field.label, field.field_type, field.storage, field.default) == (
        "Reply to voice notes with a voice note", "toggle", "config", True,
    )
    assert "Kokoro" in field.help_text


# ── A payment's card waits for Row-Bot's own app (D3) ──────────────────────────
# Each chat app's approve or deny (a button, or a YES/NO reply where there are no buttons) on a workflow's held
# payment card is refused by the approvals store; the chat app then says where the card waits, and a card it can
# edit reads "Approve in the Row-Bot app", never "Approved" or "Denied". Each helper returns (replies, card edits).

_PAYMENT_CARD = {"__interrupt_id": "pay", "tool": "send_payment", "person_only": True, "app_only": True,
                 "binding": "send_payment:20", "args": {"amount": "20"}}


@pytest.fixture
def held_payment(tmp_path, monkeypatch, reload_for_data_dir):
    """A workflow's payment card held in a fresh approvals store; *answered* resolves it in the app first."""
    data = tmp_path / "data"
    data.mkdir()
    [tasks] = reload_for_data_dir(data, "row_bot.tasks")
    monkeypatch.setattr("row_bot.agent_runner.resume_agent_run", lambda *_args, **_kwargs: None)

    def hold(*, answered: bool = False) -> str:
        from row_bot.tools.approval_gate import APP_SOURCE

        token, _approval_id = tasks.create_approval_request(
            run_id="run-1", task_id="", step_id="agent_interrupt", message="Pay £20 to Pat?", agent_run_id="run-1",
            resume_kind="agent_run", source_label="Weekly shop",
            approval_payload_json={"kind": "agent_run", "interrupts": [_PAYMENT_CARD], "person_only": True,
                                   "binding": _PAYMENT_CARD["binding"]})
        if answered:
            assert tasks.respond_to_approval(token, True, source=APP_SOURCE) is True
        return token

    def status(token: str) -> str:
        conn = tasks._get_conn()
        try:
            return conn.execute("SELECT status FROM approval_requests WHERE resume_token = ?", (token,)).fetchone()[0]
        finally:
            conn.close()

    return hold, status


def _telegram_answers(monkeypatch, token: str, approved: bool) -> tuple[list[str], list[str]]:
    from types import SimpleNamespace

    from row_bot.channels import telegram

    sent: list[str] = []
    card: list[str] = []

    class _Query:
        data = f"{'task_approve' if approved else 'task_deny'}:{token[:8]}"
        message = SimpleNamespace(message_id=10, message_thread_id=None)

        async def answer(self) -> None:
            return None

        async def edit_message_text(self, text: str, **_kwargs) -> None:
            card.append(text)

    async def send_message(text: str, **_kwargs) -> None:
        sent.append(text)

    monkeypatch.setattr(telegram, "_is_authorised", lambda _update: True)
    monkeypatch.setattr(telegram, "_pending_task_approvals", {10: {"resume_token": token, "task_name": "Weekly shop"}})
    update = SimpleNamespace(callback_query=_Query(), effective_chat=SimpleNamespace(id=55, send_message=send_message),
                             effective_user=SimpleNamespace(id=1))
    asyncio.run(telegram._handle_callback(update, SimpleNamespace(chat_data={})))
    return sent, card


def _slack_answers(monkeypatch, token: str, approved: bool) -> tuple[list[str], list[str]]:
    from row_bot.channels import slack

    sent: list[str] = []
    card: list[str] = []

    class _Client:
        async def chat_update(self, **kwargs) -> dict:
            card.append(kwargs["text"])
            return {"ok": True}

        async def chat_postMessage(self, **kwargs) -> dict:
            sent.append(kwargs["text"])
            return {"ok": True}

    monkeypatch.setattr(slack, "_is_authorised", lambda user: user == "U_OWNER")
    monkeypatch.setattr(slack, "_pending_task_approvals",
                        {"approval-ts": {"resume_token": token, "task_name": "Weekly shop", "dm_channel_id": "D1"}})
    monkeypatch.setattr(slack, "_approval_by_channel", {})
    body = {"channel": {"id": "D1"}, "message": {"ts": "approval-ts"}, "user": {"id": "U_OWNER"}}
    asyncio.run(slack._handle_approval_button(body, _Client(), approved=approved))
    return sent, card


def _discord_answers(monkeypatch, token: str, approved: bool) -> tuple[list[str], list[str]]:
    from row_bot.channels import discord_channel

    sent: list[str] = []
    card: list[str] = []

    class _Channel:
        id = 42

        async def send(self, text: str, **_kwargs) -> None:
            sent.append(text)

    class _Message:
        id = 77

        async def edit(self, *, content: str, **_kwargs) -> None:
            card.append(content)

    monkeypatch.setattr(discord_channel, "_pressed_by_owner", lambda user: user == 1001)
    monkeypatch.setattr(discord_channel, "_pending_task_approvals",
                        {77: {"resume_token": token, "task_name": "Weekly shop", "dm_channel_id": 42}})
    monkeypatch.setattr(discord_channel, "_task_approval_by_channel", {})
    asyncio.run(discord_channel._handle_discord_task_approval_button(_Channel(), _Message(),
                                                                     approved=approved, user_id=1001))
    return sent, card


def _whatsapp_answers(monkeypatch, token: str, approved: bool) -> tuple[list[str], list[str]]:
    from row_bot.channels import whatsapp

    sent: list[str] = []
    chat = "chat@s.whatsapp.net"
    monkeypatch.setattr(whatsapp, "_send_message_sync", lambda _chat, text, **_kwargs: sent.append(text))
    monkeypatch.setattr(whatsapp, "_pending_task_approvals", {chat: {"resume_token": token, "task_name": "Weekly shop"}})
    whatsapp._run_text_turn(chat, "yes" if approved else "no", None)
    return sent, []


def _sms_answers(monkeypatch, token: str, approved: bool) -> tuple[list[str], list[str]]:
    from types import SimpleNamespace

    from row_bot.channels import sms

    sent: list[str] = []
    phone = "+15551234567"

    class _Request:
        headers = {"content-length": "0"}
        client = SimpleNamespace(host="127.0.0.1")
        url = "https://example.invalid/sms"

        async def form(self) -> dict:
            return {"From": phone, "Body": "YES" if approved else "NO", "MessageSid": f"sid-{approved}"}

    async def signed(_request, _client_ip):
        return None

    monkeypatch.setattr(sms, "_running", True)
    monkeypatch.setattr(sms, "_refuse_unsigned", signed)
    monkeypatch.setattr(sms, "_is_authorised", lambda number: number == phone)
    monkeypatch.setattr(sms, "_send_reply", lambda _number, text: sent.append(text))
    monkeypatch.setattr(sms, "_rate_limits", {})
    monkeypatch.setattr(sms, "_seen_sids", {})
    monkeypatch.setattr(sms, "_pending_interrupts", {})
    monkeypatch.setattr(sms, "_pending_task_approvals", {phone: {"resume_token": token, "task_name": "Weekly shop"}})
    asyncio.run(sms._handle_inbound_sms(_Request()))
    return sent, []


CHAT_APP_ANSWERS = {
    # channel: its approve/deny on a workflow's held card, and whether it shows the card with buttons it edits
    "telegram": (_telegram_answers, True),
    "slack": (_slack_answers, True),
    "discord": (_discord_answers, True),
    "whatsapp": (_whatsapp_answers, False),
    "sms": (_sms_answers, False),
}


@pytest.mark.parametrize("approved", [True, False])
@pytest.mark.parametrize("channel_name", sorted(CHAT_APP_ANSWERS))
def test_a_chat_apps_answer_to_a_payment_card_is_told_the_card_waits_in_the_app(
        monkeypatch, held_payment, channel_name, approved):
    hold, status = held_payment
    answers, buttons = CHAT_APP_ANSWERS[channel_name]
    token = hold()

    sent, card = answers(monkeypatch, token, approved)

    assert sent == ["Payments are approved only in the Row-Bot app. Open Row-Bot to approve or decline this one."]
    # The card is edited only after the store refused the answer, and never reads as answered.
    assert card == (["Approve in the Row-Bot app"] if buttons else [])
    assert status(token) == "pending"


@pytest.mark.parametrize("channel_name", sorted(CHAT_APP_ANSWERS))
def test_a_payment_card_already_answered_in_the_app_says_so(monkeypatch, held_payment, channel_name):
    hold, status = held_payment
    answers, _buttons = CHAT_APP_ANSWERS[channel_name]
    token = hold(answered=True)

    sent, _card = answers(monkeypatch, token, True)

    assert sent == ["Already answered in Row-Bot: approved."]
    assert status(token) == "approved"


# ── A workflow's card says how it ended only once the store answered (L2) ─────────────────────────────────────
# Telegram, Slack and Discord edit the card they showed. A press the store takes reads as the answer; a press it
# refuses (answered elsewhere first, or out of time) reads how the request really ended, never the press.

_ORDINARY_CARD = {"__interrupt_id": "send", "tool": "send_email", "args": {"to": "pat@example.test"}}
CARD_CHANNELS = {name: answers for name, (answers, buttons) in CHAT_APP_ANSWERS.items() if buttons}


def _card(channel_name: str, words: str) -> str:
    return f"{words} {'-' if channel_name == 'discord' else '—'} Weekly shop"


@pytest.fixture
def held_card(held_payment):
    """A workflow's ordinary approval card in the same fresh store: *settle* answers it elsewhere first, or lets
    it run out of time."""
    from row_bot import tasks

    _hold, status = held_payment

    def hold(*, settle: str = "") -> str:
        token, approval_id = tasks.create_approval_request(
            run_id="run-2", task_id="", step_id="agent_interrupt", message="Send the weekly shop list?",
            timeout_minutes=5 if settle == "timed_out" else 0, agent_run_id="run-2", resume_kind="agent_run",
            source_label="Weekly shop", approval_payload_json={"kind": "agent_run", "interrupts": [_ORDINARY_CARD]})
        if settle == "approved":
            assert tasks.respond_to_approval(token, True, source="web") is True
        elif settle == "timed_out":
            conn = tasks._get_conn()
            conn.execute("UPDATE approval_requests SET timeout_at = '2000-01-01T00:00:00' WHERE id = ?",
                         (approval_id,))
            conn.commit()
            conn.close()
        return token

    return hold, status


@pytest.mark.parametrize("approved", [True, False])
@pytest.mark.parametrize("channel_name", sorted(CARD_CHANNELS))
def test_a_card_the_store_takes_reads_as_the_answer(monkeypatch, held_card, channel_name, approved):
    hold, status = held_card
    token = hold()

    sent, card = CARD_CHANNELS[channel_name](monkeypatch, token, approved)

    assert sent == []
    assert card == [_card(channel_name, "✅ Approved" if approved else "❌ Denied")]
    assert status(token) == ("approved" if approved else "denied")


_ENDED = [("approved", "✅ Approved", "Already answered in Row-Bot: approved."),
          ("timed_out", "⌛ No answer in time", "⌛ No answer in time, so it wasn't run.")]


@pytest.mark.parametrize(("settle", "words", "reply"), _ENDED)
@pytest.mark.parametrize("channel_name", sorted(CHAT_APP_ANSWERS))
def test_a_refused_answer_says_how_the_request_really_ended_on_its_card_and_in_its_reply(
        monkeypatch, held_card, channel_name, settle, words, reply):
    """The card and the reply below it agree (F1), in the same words in every chat app."""
    hold, status = held_card
    answers, buttons = CHAT_APP_ANSWERS[channel_name]
    token = hold(settle=settle)

    sent, card = answers(monkeypatch, token, False)  # Deny, after it ended elsewhere.

    assert card == ([_card(channel_name, words)] if buttons else [])  # Never "Denied": that press wasn't taken.
    assert sent == [reply]
    assert status(token) == settle


@pytest.mark.parametrize("channel_name", sorted(CARD_CHANNELS))
def test_a_card_row_bot_no_longer_has_says_it_is_no_longer_pending(monkeypatch, held_card, channel_name):
    sent, card = CARD_CHANNELS[channel_name](monkeypatch, "f" * 32, True)

    assert card == [_card(channel_name, "This approval is no longer pending.")]
    assert sent == ["This approval is no longer pending."]


# ── Every picture and clip a chat-app turn made goes with its reply, once each, in order (R17) ────────────────
# The agent is a fake that makes them as the image and video tools do outside a client turn's caches; nothing is
# sent anywhere: each adapter's turn returns what its reply attaches.

_PICTURES = [b"\x89PNG\r\n\x1a\nfirst", b"\x89PNG\r\n\x1a\nsecond"]


@pytest.fixture
def chat_app_chat(tmp_path, reload_for_data_dir):
    (threads,) = reload_for_data_dir(tmp_path / "data", "row_bot.threads")
    return threads.create_thread("Pictures on a chat app", seed_default_skills=False)


def _making(thread_id: str, made: list[tuple[str, object]]):
    """A fake agent whose turn makes *made* (("image", bytes) or ("video", path)), in that order."""
    import base64
    from types import SimpleNamespace

    from row_bot import agent
    from row_bot.tools import image_gen_tool, video_gen_tool

    def stream_agent(_text, _enabled, _config):
        token = agent._current_thread_id_var.set(thread_id)
        try:
            for kind, value in made:
                if kind == "image":
                    image_gen_tool._set_pending_image(base64.b64encode(value).decode())
                    yield "tool_done", {"name": "Image", "raw_name": "generate_image"}
                else:
                    video_gen_tool._set_pending_video({"path": value})
                    yield "tool_done", {"name": "Video", "raw_name": "generate_video"}
            yield "token", "Here you go."
        finally:
            agent._current_thread_id_var.reset(token)

    return SimpleNamespace(stream_agent=stream_agent)


@pytest.mark.parametrize("channel_name", ["telegram", "slack", "discord", "whatsapp"])
def test_two_pictures_and_a_clip_from_one_chat_app_turn_all_go_once_in_order(
        monkeypatch, chat_app_chat, channel_name):
    import importlib

    adapter = importlib.import_module(
        f"row_bot.channels.{'discord_channel' if channel_name == 'discord' else channel_name}")
    config = {"configurable": {"thread_id": chat_app_chat}}

    made = [("image", _PICTURES[0]), ("video", "clip-one.mp4"), ("image", _PICTURES[1])]
    monkeypatch.setattr(adapter, "_agent_mod", lambda: _making(chat_app_chat, made))
    _answer, interrupt, images, videos = adapter._run_agent_sync("two pictures and a clip", config)

    assert interrupt is None
    assert (images, videos) == (_PICTURES, ["clip-one.mp4"])

    monkeypatch.setattr(adapter, "_agent_mod", lambda: _making(chat_app_chat, []))
    _answer, _interrupt, images, videos = adapter._run_agent_sync("and now nothing", config)
    assert (images, videos) == ([], [])  # Sent once: the next turn attaches nothing of them.


@pytest.fixture
def plugin_channel(monkeypatch):
    """A plugin channel's runtime with its clock stopped, so everything it saves is saved at the same instant."""
    import time
    from types import SimpleNamespace

    from row_bot.plugins import channel_runtime

    now = time.time()
    monkeypatch.setattr(channel_runtime, "time", SimpleNamespace(time=lambda: now))
    return channel_runtime


def _plugin_turn_files(channel_runtime, thread_id: str) -> list[str]:
    return channel_runtime._capture_generated_files({"configurable": {"thread_id": thread_id}},
                                                    used_vision=False, used_image_gen=True, used_video_gen=True)


def _make(thread_id: str, *made: tuple[str, object]) -> None:
    list(_making(thread_id, list(made)).stream_agent("", [], {}))


def test_a_plugin_channel_attaches_every_picture_and_clip_in_order(chat_app_chat, plugin_channel):
    _make(chat_app_chat, *(("image", picture) for picture in _PICTURES), ("video", "clip-one.mp4"))

    files = _plugin_turn_files(plugin_channel, chat_app_chat)

    assert [Path(path).read_bytes() for path in files[:2]] == _PICTURES and files[2:] == ["clip-one.mp4"]
    assert all(path.endswith("_generated-image.png") for path in files[:2])  # The app it goes to may show the name.


def test_two_chats_on_plugin_channels_at_the_same_instant_each_get_their_own_picture(chat_app_chat, plugin_channel):
    from row_bot import threads

    other = threads.create_thread("Another person's chat", seed_default_skills=False)
    _make(chat_app_chat, ("image", _PICTURES[0]))
    _make(other, ("image", _PICTURES[1]))

    [mine], [theirs] = (_plugin_turn_files(plugin_channel, chat) for chat in (chat_app_chat, other))

    assert (Path(mine).read_bytes(), Path(theirs).read_bytes()) == tuple(_PICTURES)


def test_a_picture_a_plugin_channel_cant_save_doesnt_keep_the_others_back(monkeypatch, chat_app_chat, plugin_channel):
    save = plugin_channel._save_channel_output

    def full_disk_for_the_first(data, filename):
        if data == _PICTURES[0]:
            raise OSError("No space left on device")
        return save(data, filename)

    monkeypatch.setattr(plugin_channel, "_save_channel_output", full_disk_for_the_first)
    _make(chat_app_chat, *(("image", picture) for picture in _PICTURES), ("video", "clip-one.mp4"))

    picture, clip = _plugin_turn_files(plugin_channel, chat_app_chat)

    assert (Path(picture).read_bytes(), clip) == (_PICTURES[1], "clip-one.mp4")


@pytest.mark.parametrize("channel_name", ["telegram", "slack", "discord", "whatsapp"])
def test_a_chat_app_reply_sends_the_newest_ten_pictures_and_says_how_many_were_left_out(
        monkeypatch, chat_app_chat, channel_name):
    import importlib
    import queue

    adapter = importlib.import_module(
        f"row_bot.channels.{'discord_channel' if channel_name == 'discord' else channel_name}")
    pictures = [b"\x89PNG\r\n\x1a\n%d" % index for index in range(12)]
    monkeypatch.setattr(adapter, "_agent_mod",
                        lambda: _making(chat_app_chat, [("image", picture) for picture in pictures]))
    streamed: queue.Queue = queue.Queue()

    answer, _interrupt, images, _videos = adapter._run_agent_sync(
        "twelve", {"configurable": {"thread_id": chat_app_chat}}, event_queue=streamed)

    left_out = ("2 more pictures were made but not sent (a chat-app reply carries 10 of each at most). "
                "Ask and I'll send the rest.")
    assert images == pictures[-10:]
    assert answer.rstrip().endswith(left_out)
    tokens = []
    while (event := streamed.get_nowait()) is not None:
        if event[0] == "token":
            tokens.append(event[1])
    assert tokens[-1].strip() == left_out  # A streamed reply ends with it too.


def test_a_reply_within_the_limit_says_nothing_more(monkeypatch, chat_app_chat):
    from row_bot.channels import telegram

    monkeypatch.setattr(telegram, "_agent_mod", lambda: _making(chat_app_chat, [("image", _PICTURES[0])]))
    answer, _interrupt, _images, _videos = telegram._run_agent_sync("one", {"configurable": {"thread_id": chat_app_chat}})

    assert "not sent" not in answer
