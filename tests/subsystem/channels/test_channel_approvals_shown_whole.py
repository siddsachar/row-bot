"""A chat app offers Approve only under a request the person got whole there."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from row_bot import approval_messages as said
from row_bot.channels import approval as helpers
from tests.fixtures.tasks import fresh_tasks_module

pytestmark = pytest.mark.subsystem

BODY = "\n".join(f"{line}. Water the *tomatoes* in bed {line}, then _close_ the tap." for line in range(1, 120))


def _asked(command: str, **more: Any) -> list[dict[str, Any]]:
    return [{"__interrupt_id": "i1", "tool": "run_command", "description": f"Run shell command: {command}",
             "args": {"command": command}, **more}]


# ── What a request says ─────────────────────────────────────────────────────


def test_an_apps_long_text_is_said_in_full_where_its_card_shortened_it() -> None:
    args = {"to": "sam@example.com", "body": BODY, "importance": None}
    card = said.approval_fields(args)
    assert "characters in all" in card

    words = helpers.asked_words([{"tool": "mcp_mail_send", "description": card, "args": args}])

    assert words.whole and BODY in words.text and "characters in all" not in words.text
    assert "sam@example.com" in words.text and "Importance" not in words.text


def test_settings_the_description_doesnt_name_are_listed_and_secrets_stay_hidden() -> None:
    words = helpers.asked_words([{
        "tool": "media_delete", "description": "Delete file: notes.txt",
        "args": {"path": "notes.txt", "folder": "notes", "permanently": True, "api_key": "sk-very-secret", "reason": ""},
        "folder": r"C:\Users\someone\Garden", "risk_class": "high"}])

    assert words.whole
    assert [line for kind, line in words.lines if kind == "said"] == [
        "Delete file: notes.txt", "Folder: notes", "Permanently: yes", "API key: hidden (14 characters)",
        "Runs in Garden", "High risk"]


@pytest.mark.parametrize("item,whole", [
    # A value the tool's own card cut, and nothing else holds the rest.
    ({"tool": "start_process", "description": "Start in the background: serve with MODE=" + "x" * 40 + "…. Folder: Garden",
      "args": {"command": "serve", "folder": "Garden", "env": ["MODE"]}}, False),
    ({"tool": "x", "description": "Text (cut here: 90,000 characters in all)"}, False),
    ({"tool": "x", "description": "Send it\nAlso sent: notes, place"}, False),
    # The person's own dots, in what is sent, aren't a cut.
    ({"tool": "x", "description": "Commit changes in Garden: wip...", "args": {"message": "wip..."}}, True),
    ({"tool": "x", "description": "Delete the draft"}, True),
])
def test_a_request_row_bot_had_to_cut_isnt_whole(item, whole) -> None:
    assert helpers.asked_words([item]).whole is whole


def test_a_helpers_request_is_said_in_full_not_as_its_short_notice() -> None:
    command = "python water.py " + " ".join(f"--bed={bed}" for bed in range(200)) + " --token=abc123"
    payload = said.normalize_interrupts(_asked(command, approval_reason="The beds are dry."), source_label="Gardener")
    assert "--bed=199" not in said.compact_message(payload)

    words = said.helper_words(payload)

    assert words.whole and "--bed=199" in words.text and "Reason: The beds are dry." in words.text
    assert "abc123" not in words.text


# ── How it goes out ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("size", [len, lambda text: len(text.encode("utf-16-le")) // 2])
def test_a_long_text_is_split_without_losing_a_character(size) -> None:
    text = "🍅 " * 900 + BODY + "x" * 700
    pieces = helpers.split_whole(text, 500, size)

    assert "".join(pieces) == text and all(size(piece) <= 500 for piece in pieces)


def test_a_text_that_needs_too_many_messages_shows_its_start_and_no_approve() -> None:
    text = "word " * 2_000
    assert len(helpers.approval_messages(text, True, limit=1_500).before) == 6

    for messages, way in (
        (helpers.approval_messages(text, True, limit=1_500, most=helpers.MOST_SMS), helpers.ASK_IN_APP),
        (helpers.approval_messages(text, True, limit=1_500, most=3, in_app=True), helpers.READ_IN_APP),
        (helpers.approval_messages("short", False, limit=1_500, in_app=True), helpers.READ_IN_APP),
    ):
        assert not messages.approve and messages.before == ()
        assert messages.last.endswith(way) and len(messages.last) <= 1_500


SHORT = {"code": "31"}
LONGER = {"code": "47", "needs_code": True}
CUT = {"code": "62", "approve": False, "refusal": "Read it in Row-Bot to approve."}


@pytest.mark.parametrize("reply,waiting,busy,decision,answers", [
    ("yes", [SHORT], False, True, [0]),
    ("no", [LONGER], False, False, [0]),
    ("no", [CUT], False, False, [0]),
    # A plain no is always safe: all that wait are denied.
    ("No.", [LONGER, SHORT, CUT], False, False, [0, 1, 2]),
    ("no 31", [LONGER, SHORT], False, False, [1]),
    *((reply, [SHORT, LONGER], False, True, [1])
      for reply in ("yes 47", "YES47", "47 yes", "47yes", " Yes 47. ", "yes, 47")),
    # A bare yes to a request of several messages, or with another one waiting, may mean something else.
    ("yes", [LONGER], False, None, []),
    ("yes", [SHORT, LONGER], False, None, []),
    ("yes", [SHORT], True, None, []),
    ("no", [SHORT], True, None, []),
    ("yes", [CUT], False, None, []),
    ("yes 62", [CUT, SHORT], False, None, []),
    # Another request's code, or more than an answer.
    ("yes 48", [LONGER], False, None, []),
    ("yes 48", [SHORT], False, None, []),
    ("no 48", [SHORT, LONGER], False, None, []),
    *((reply, [entry], False, None, [])
      for entry in (SHORT, LONGER) for reply in (
          "yes, but change the date", "yes 47 people are coming", "yes 477", "47 yes 47", "no idea", "ok then 47",
          "47", "what is it?")),
])
def test_a_reply_answers_only_the_request_it_is_for(reply, waiting, busy, decision, answers) -> None:
    decided, entries, words = helpers.answer_in_words(reply, waiting, busy=busy)

    assert (decided, [waiting.index(entry) for entry in entries]) == (decision, answers)
    assert bool(words) is not bool(answers)


def test_a_wrong_code_and_one_with_nothing_waiting_say_that_it_no_longer_waits() -> None:
    gone = "No request with the code 48 waits here any more."

    assert helpers.answer_in_words("yes 48", [SHORT])[2] == f"{gone} Reply YES or NO."
    assert [helpers.old_code(text) for text in ("yes 48", "48 yes", "NO48")] == [gone] * 3
    assert not any(map(helpers.old_code, ("yes", "48", "yes, 48 people came", "yes 48 tomatoes")))


def test_codes_are_never_given_twice_in_a_row_and_never_run_out() -> None:
    whole = helpers.approval_messages("Water?", True, limit=500)
    codes = [helpers.answerable(whole, [])["code"] for _ in range(400)]

    assert all(len(set(codes[at:at + 40])) == 40 for at in range(0, 360))
    many = [{"code": str(code)} for code in range(10, 99)]
    assert helpers.answerable(whole, many)["code"] == "99"


# ── Each chat app ───────────────────────────────────────────────────────────


class _App:
    """One chat app with a fake wire: ``sent`` is each message that got out as ``(id, words, buttons or hint)``."""

    def __init__(self, fail: Callable[[int], bool]) -> None:
        self.sent: list[tuple[Any, str, set[str]]] = []
        self.tries, self.fail = 0, fail

    def out(self, text: str, answers: set[str]) -> int:
        self.tries += 1
        if self.fail(self.tries):
            raise RuntimeError("refused")
        self.sent.append((1000 + self.tries, text, answers))
        return 1000 + self.tries


def _hints(text: str) -> set[str]:
    last = text.replace("`", "").splitlines()[-1]
    return {word for word, sign in (("approve", "YES"), ("deny", "NO")) if last.startswith("Reply") and sign in last}


def _telegram(app: _App, monkeypatch) -> Any:
    from row_bot.channels import telegram as module

    monkeypatch.setattr(module, "_pending_interrupts", {})

    async def send_message(text: str, reply_markup: Any = None, **_kwargs: Any) -> Any:
        buttons = {button.callback_data.removeprefix("interrupt_") for row in reply_markup.inline_keyboard
                   for button in row} if reply_markup else set()
        plain = text.replace("<b>", "").replace("</b>", "").replace("&lt;", "<").replace("&gt;", ">")
        return SimpleNamespace(message_id=app.out(plain.replace("&amp;", "&"), buttons))

    chat = SimpleNamespace(id=7, send_message=send_message)
    return (lambda asked: asyncio.run(module._send_interrupt_approval_card(chat, 7, asked, {})),
            lambda: module._pending_interrupts[7])


def _slack(app: _App, monkeypatch) -> Any:
    from row_bot.channels import slack as module

    for name in ("_pending_interrupts", "_interrupt_by_message", "_interrupt_by_channel", "_pending_task_approvals",
                 "_approval_by_channel"):
        monkeypatch.setattr(module, name, {})

    async def post(blocks: Any = (), **_kwargs: Any) -> dict:
        assert all(block["text"]["type"] == "plain_text" and len(block["text"]["text"]) <= 3_000
                   for block in blocks if block["type"] == "section")
        buttons = {element["action_id"].removeprefix("interrupt_") for block in blocks if block["type"] == "actions"
                   for element in block["elements"]}
        return {"ts": str(app.out("".join(block["text"]["text"] for block in blocks if block["type"] == "section"),
                                  buttons))}

    client = SimpleNamespace(chat_postMessage=post)
    return (lambda asked: asyncio.run(module._send_slack_interrupt_approval_card(
        client, None, channel_id="D1", interrupt_data=asked, config={})), lambda: module._pending_interrupts["D1"])


def _discord(app: _App, monkeypatch) -> Any:
    pytest.importorskip("discord")
    from row_bot.channels import discord_channel as module

    for name in ("_pending_interrupts", "_interrupt_by_message", "_interrupt_by_channel", "_pending_task_approvals",
                 "_task_approval_by_channel"):
        monkeypatch.setattr(module, name, {})

    async def send(text: str, view: Any = None) -> Any:
        assert len(text) <= 2_000
        buttons = {item.custom_id.removeprefix("rowbot_interrupt_") for item in view.children} if view else set()
        import re

        return SimpleNamespace(id=app.out(re.sub(r"\\(.)", r"\1", text), buttons))

    channel = SimpleNamespace(id=7, send=send)
    return (lambda asked: asyncio.run(module._send_discord_interrupt_approval_card(channel, asked, {})),
            lambda: module._pending_interrupts["7"])


def _whatsapp(app: _App, monkeypatch) -> Any:
    from row_bot.channels import whatsapp as module

    monkeypatch.setattr(module, "_pending_interrupts", {})
    monkeypatch.setattr(module, "_pending_task_approvals", {})

    def bridge(_method: str, params: dict) -> dict:
        assert len(params["text"]) <= 3_900
        text = params["text"].removeprefix("```").removesuffix("```")
        return {"ok": True, "msgKey": {"id": app.out(text, _hints(text))}}

    monkeypatch.setattr(module, "_send_and_wait", bridge)
    return lambda asked: module._ask("me", asked, {}), lambda: module._pending_interrupts["me"]


def _sms(app: _App, monkeypatch) -> Any:
    from row_bot.channels import sms as module

    monkeypatch.setattr(module, "_pending_interrupts", {})
    monkeypatch.setattr(module, "_pending_task_approvals", {})
    monkeypatch.setattr(module, "_running", True)
    monkeypatch.setattr(module, "_get_twilio_number", lambda: "+100")

    def create(body: str, **_kwargs: Any) -> None:
        assert len(body) <= 1_600
        app.out(body, _hints(body))

    monkeypatch.setattr(module, "_client", SimpleNamespace(messages=SimpleNamespace(create=create)))
    return lambda asked: module._ask("+1", asked, {}), lambda: module._pending_interrupts["+1"]


APPS = {"telegram": _telegram, "slack": _slack, "discord": _discord, "whatsapp": _whatsapp, "sms": _sms}
# Characters that need two or more messages everywhere, and all of them.
LONG = {"sms": 3_500}


def _long(name: str) -> str:
    return (BODY * 2)[:LONG.get(name, 9_000)]


@pytest.fixture(params=sorted(APPS))
def chat_app(request, monkeypatch):
    def start(fail: Callable[[int], bool] = lambda _number: False):
        app = _App(fail)
        ask, waiting = APPS[request.param](app, monkeypatch)
        return app, ask, waiting

    return SimpleNamespace(name=request.param, start=start)


def test_a_short_request_is_one_message_with_both_answers(chat_app) -> None:
    app, ask, waiting = chat_app.start()

    ask(_asked("del **old**/*.txt"))

    [(_id, text, answers)] = app.sent
    assert "Run shell command: del **old**/*.txt" in text  # As it is: no sign lost to the app's own formatting.
    assert answers == {"approve", "deny"} and waiting()["approve"] is True


def test_a_long_request_goes_out_whole_and_only_its_last_message_answers(chat_app) -> None:
    app, ask, waiting = chat_app.start()
    command = _long(chat_app.name)

    ask(_asked(command))

    assert 1 < len(app.sent) <= (helpers.MOST_SMS if chat_app.name == "sms" else helpers.MOST_MESSAGES)
    joined = " ".join(" ".join(text.split("\n", 1)[1] for _id, text, _answers in app.sent).split())
    assert " ".join(command.split())[-200:] in joined
    assert all(f"{line}. Water the *tomatoes*" in joined for line in (1, 20, 40))
    assert [answers for _id, _text, answers in app.sent[:-1]] == [set()] * (len(app.sent) - 1)
    assert app.sent[-1][2] == {"approve", "deny"}
    assert waiting()["approve"] is True and waiting()["needs_code" if chat_app.name != "telegram" else "approve"]


def test_a_request_too_long_for_the_chat_has_only_deny(chat_app) -> None:
    app, ask, waiting = chat_app.start()

    ask(_asked("x" * 60_000))

    [(_id, text, answers)] = app.sent
    assert helpers.ASK_IN_APP in text and answers == {"deny"} and waiting()["approve"] is False


@pytest.mark.parametrize("lost", [1, 2])
def test_no_approve_follows_a_message_that_didnt_go_out(chat_app, lost) -> None:
    app, ask, waiting = chat_app.start(lambda number: number == lost)

    ask(_asked(_long(chat_app.name)))

    assert all("approve" not in answers for _id, _text, answers in app.sent)
    assert app.sent[-1][2] == {"deny"} and helpers.NOT_ALL_SENT in app.sent[-1][1]
    assert waiting()["approve"] is False


def test_a_request_of_which_nothing_got_out_still_waits_with_only_no(chat_app) -> None:
    app, ask, waiting = chat_app.start(lambda _number: True)

    ask(_asked("del old.txt"))

    assert app.sent == [] and waiting()["approve"] is False


# ── A button answers its own card ───────────────────────────────────────────


def test_an_older_cards_button_never_answers_the_request_waiting_now(chat_app, monkeypatch) -> None:
    if chat_app.name not in {"slack", "discord", "telegram"}:
        pytest.skip("answered in words")
    app, ask, waiting = chat_app.start()
    ask(_asked("del old.txt"))
    older = app.sent[-1][0]
    ask(_asked("del new.txt"))
    now, touched = waiting(), []

    async def note(*_args: Any, **_kwargs: Any) -> None:
        touched.append("told")

    async def resumed(*_args: Any, **_kwargs: Any) -> None:
        touched.append("resumed")

    if chat_app.name == "slack":
        from row_bot.channels import slack

        monkeypatch.setattr(slack, "_clicked_by_owner", lambda _body: True)
        monkeypatch.setattr(slack, "_resume_slack_interrupt", resumed)
        asyncio.run(slack._handle_interrupt_button({"channel": {"id": "D1"}, "message": {"ts": str(older)}},
                                                   SimpleNamespace(chat_update=note), approved=True))
    elif chat_app.name == "discord":
        from row_bot.channels import discord_channel

        monkeypatch.setattr(discord_channel, "_pressed_by_owner", lambda _user: True)
        monkeypatch.setattr(discord_channel, "_resume_discord_interrupt", resumed)
        asyncio.run(discord_channel._handle_discord_interrupt_button(
            SimpleNamespace(id=7), SimpleNamespace(id=older, edit=note), approved=True, user_id=1))
    else:
        from row_bot.channels import telegram

        monkeypatch.setattr(telegram, "_is_authorised", lambda _update: True)
        monkeypatch.setattr(telegram, "_continue_after_interrupt", resumed)
        query = SimpleNamespace(data="interrupt_approve", answer=note, edit_message_text=note,
                                message=SimpleNamespace(message_id=older))
        asyncio.run(telegram._handle_callback(SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(
            id=7, send_message=note)), None))

    assert "resumed" not in touched and waiting() is now


# ── A helper's request, pushed by Row-Bot ───────────────────────────────────


def test_a_yes_from_a_chat_app_never_approves_a_request_it_couldnt_show(tmp_path, monkeypatch,
                                                                         reload_for_data_dir) -> None:
    from row_bot.tools.approval_gate import APP_SOURCE

    tasks = fresh_tasks_module(tmp_path, reload_for_data_dir)
    resumed: list[bool] = []
    monkeypatch.setattr("row_bot.agent_runner.resume_agent_run",
                        lambda *_args, approved, **_kwargs: resumed.append(approved))

    def request(description: str) -> str:
        return tasks.create_approval_request(
            "run-1", "", "agent_interrupt", "Approve?", agent_run_id="run-1", resume_kind="agent_run",
            approval_payload_json={"title": "Helper needs approval.", "interrupts": [
                {"tool": "x", "description": description}]})[0]

    token = request("Send this… (9,000 characters in all)")
    assert tasks.respond_to_approval(token, True, source="telegram") is False
    assert tasks.approval_status(token) == "pending" and resumed == []
    assert tasks.respond_to_approval(token, True, source=APP_SOURCE) is True

    very_long = request("x" * (helpers.PLUGIN_CHARS + 1))
    assert tasks.respond_to_approval(very_long, True, source="a-plugins-chat") is False
    assert tasks.respond_to_approval(very_long, False, source="a-plugins-chat") is True
    assert resumed == [True, False]


def test_a_helpers_request_waits_in_the_app_when_the_chat_cant_show_it(monkeypatch) -> None:
    from row_bot.channels import sms

    app = _App(lambda _number: False)
    _sms(app, monkeypatch)
    ref = sms._sms_channel.send_approval_request("+1", {}, {"task_name": "Gardener", "resume_token": "t",
                                                            "message": "x" * 9_000, "whole": True})

    [(_id, text, answers)] = app.sent
    assert ref.startswith("+1") and helpers.READ_IN_APP in text and answers == {"deny"}
    assert sms._pending_task_approvals["+1"]["approve"] is False


def test_a_yes_for_one_of_two_waiting_requests_says_which(monkeypatch) -> None:
    from row_bot.channels import sms

    app = _App(lambda _number: False)
    ask, waiting = _sms(app, monkeypatch)
    sms._sms_channel.send_approval_request("+1", {}, {"task_name": "Gardener", "resume_token": "t", "message": "Water?"})
    assert app.sent[-1][1].endswith("Reply YES or NO.")

    ask(_asked("del new.txt"))

    assert app.sent[-1][1].endswith(f"Reply YES {waiting()['code']} or NO {waiting()['code']}.")
    both = [sms._pending_task_approvals["+1"], waiting()]
    decision, entries, words = helpers.answer_in_words("yes", both)
    assert decision is None and entries == [] and "Gardener: Reply YES" in words
    [chosen] = helpers.answer_in_words(f"yes {waiting()['code']}", both)[1]
    assert chosen is waiting()


# ── A reply, from the message to the answer ─────────────────────────────────


class _Replies:
    """A chat app where helpers' requests wait, whose person answers in words: what Row-Bot ``said`` and took."""

    def __init__(self, name: str, monkeypatch) -> None:
        self.answered: list[tuple[str, bool]] = []
        self.said: list[str] = []
        self.turns: list[str] = []
        self.taken = True
        self.name, self.patch, self.last = name, monkeypatch.setattr, 2_000
        self.patch("row_bot.tasks.respond_to_approval",
                   lambda token, approved, **_kwargs: self.answered.append((token, approved)) or self.taken)
        self.patch("row_bot.channels.base._channel_activity", {})
        APPS[name](_App(lambda _number: False), monkeypatch)
        getattr(self, f"_{name}")()

    def helper(self, token: str) -> str:
        return self.channel.send_approval_request(self.place, {}, {
            "task_name": f"Helper {token}", "resume_token": token, "message": f"Water bed {token}?", "whole": True})

    def _one(self, text: str) -> int:
        self.said.append(text)
        self.last += 1
        return self.last

    def _sms(self) -> None:
        from row_bot.channels import sms

        self.channel, self.place, self.store = sms._sms_channel, "+1", sms._pending_task_approvals
        self.patch(sms, "_client", SimpleNamespace(messages=SimpleNamespace(
            create=lambda body, **_kwargs: self._one(body))))
        self.patch(sms, "_refuse_unsigned", _nothing)
        self.patch(sms, "_is_authorised", lambda _phone: True)
        self.patch(sms, "_run_agent_sync", lambda text, _config: self.turns.append(text) or ("", None))

        def reply(text: str) -> None:
            sms._rate_limits.clear()
            sms._seen_sids.clear()

            async def form() -> dict[str, str]:
                return {"From": "+1", "Body": text}

            asyncio.run(sms._handle_inbound_sms(SimpleNamespace(
                headers={"content-length": "0"}, client=SimpleNamespace(host="127.0.0.1"), url="https://x.invalid/sms",
                form=form)))

        self.reply = reply

    def _whatsapp(self) -> None:
        from row_bot.channels import whatsapp

        self.channel, self.place, self.store = whatsapp._whatsapp_channel, "me", whatsapp._pending_task_approvals
        self.patch(whatsapp, "_running", True)
        self.patch(whatsapp, "_send_and_wait",
                   lambda _method, params: {"ok": True, "msgKey": {"id": self._one(params["text"])}})
        self.reply = lambda text: whatsapp._run_text_turn("me", text, None)

    def _slack(self) -> None:
        from row_bot.channels import slack

        self.channel, self.place, self.store = slack._slack_channel, "U1", slack._pending_task_approvals
        self.patch(slack, "_running", True)
        self.patch(slack, "_is_authorised", lambda _user: True)
        self.patch(slack, "_send_and_capture_channel",
                   lambda _target, text, **_kwargs: ("D1", str(self._one(text))))
        self.patch(slack, "_update_message_blocks", lambda _channel, _ts, text: self._one(text))

        async def say(text: str = "", **_kwargs: Any) -> None:
            self._one(text)

        self.reply = lambda text: asyncio.run(slack._handle_dm(
            {"user": "U1", "channel": "D1", "channel_type": "im", "text": text, "ts": "1.0"}, say, None))

    def _discord(self) -> None:
        from row_bot.channels import discord_channel

        self.channel, self.place = discord_channel._discord_channel, "1"
        self.store = discord_channel._pending_task_approvals

        async def send(text: str, **_kwargs: Any) -> Any:
            return SimpleNamespace(id=self._one(text))

        dm = SimpleNamespace(id=7, send=send)

        async def resolve(_target: int) -> Any:
            return dm

        def schedule(coroutine: Any) -> Any:
            result = asyncio.run(coroutine)
            return SimpleNamespace(result=lambda timeout=None: result)

        self.patch(discord_channel, "_running", True)
        self.patch(discord_channel, "_client", SimpleNamespace(user=SimpleNamespace(id=99)))
        self.patch(discord_channel, "_resolve_send_channel", resolve)
        self.patch(discord_channel, "_schedule_coro", schedule)
        self.patch(discord_channel, "_is_authorised", lambda _user: True)
        self.patch(discord_channel, "_channel_kind", lambda _channel: "dm")
        self.reply = lambda text: asyncio.run(discord_channel._on_discord_message(
            SimpleNamespace(user=SimpleNamespace(id=99)),
            SimpleNamespace(author=SimpleNamespace(id=1, bot=False), channel=dm, content=text, attachments=[],
                            mentions=[], reference=None, id=5)))


async def _nothing(*_args: Any, **_kwargs: Any) -> None:
    return None


@pytest.fixture(params=["discord", "slack", "sms", "whatsapp"])
def replies(request, monkeypatch) -> _Replies:
    if request.param == "discord":
        pytest.importorskip("discord")
    return _Replies(request.param, monkeypatch)


def test_one_short_request_is_answered_by_a_plain_yes_and_never_shows_a_code(replies) -> None:
    replies.helper("one")
    assert not any(character.isdigit() for character in replies.said[-1])

    replies.reply("yes, but change the date")
    assert replies.answered == [] and replies.turns == []
    replies.reply("yes")

    assert replies.answered == [("one", True)] and not replies.store


def test_with_two_waiting_a_yes_needs_its_code_and_the_code_counts_once(replies) -> None:
    replies.helper("one")
    replies.helper("two")
    codes = {entry["resume_token"]: entry["code"] for entry in _waiting(replies)}

    replies.reply("yes")
    assert replies.answered == []
    assert f"Helper one: Reply YES {codes['one']}" in replies.said[-1]
    assert f"Helper two: Reply YES {codes['two']}" in replies.said[-1]

    replies.reply(f"{codes['one']} yes")
    assert replies.answered == [("one", True)]
    replies.reply(f"yes {codes['one']}")
    assert replies.answered == [("one", True)] and f"code {codes['one']} waits here any more" in replies.said[-1]

    replies.reply(f"YES{codes['two']}")
    replies.reply(f"yes {codes['two']}")
    assert replies.answered == [("one", True), ("two", True)] and replies.turns == []
    assert f"code {codes['two']} waits here any more" in replies.said[-1]


def test_a_plain_no_denies_every_request_that_waits_and_names_each(replies) -> None:
    replies.helper("one")
    replies.helper("two")
    before = len(replies.said)

    replies.reply("no")

    assert sorted(replies.answered) == [("one", False), ("two", False)] and not replies.store
    told = "\n".join(replies.said[before:])
    assert "Denied — Helper one" in told and "Denied — Helper two" in told


def test_a_request_answered_elsewhere_no_longer_waits_and_leaves_the_other_one(replies, monkeypatch) -> None:
    first = replies.helper("one")
    replies.helper("two")
    codes = {entry["resume_token"]: entry["code"] for entry in _waiting(replies)}

    replies.channel.update_approval_message(first, "approved", source="web")
    replies.reply(f"yes {codes['one']}")

    assert replies.answered == [] and f"code {codes['one']} waits here any more" in replies.said[-1]
    replies.reply(f"yes {codes['two']}")
    assert replies.answered == [("two", True)]


def _waiting(replies: _Replies) -> list[dict]:
    if replies.name in {"sms", "whatsapp"}:
        return helpers.all_waiting(replies.store, replies.place)
    return list(replies.store.values())


def test_an_answer_while_a_request_goes_out_says_to_read_it_first() -> None:
    during: list[bool] = []
    store: dict[str, dict] = {}
    helpers.ask_in_words("sms", "+1", {}, said.ApprovalText((("lead", BODY[:3_000]),)), store=store, stores=[store],
                         lock=threading.Lock(), limit=1_600,
                         send=lambda _text: during.append(helpers.said_while_sending("yes", "sms", "+1")))

    assert during == [True, True] and not helpers.said_while_sending("yes", "sms", "+1")


# ── Plugins ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("command,whole", [("del old.txt", True), ("x" * 60_000, False)], ids=["short", "too-long"])
def test_row_bot_itself_refuses_a_plugins_yes_to_a_request_not_shown_whole(monkeypatch, command, whole) -> None:
    from row_bot import threads
    from row_bot.plugins import channel_runtime as runtime
    from row_bot.plugins.api import ChannelOutboundCallbacks

    asked, told, texts, resumed = _asked(command), [], [], []
    callbacks = ChannelOutboundCallbacks(send_text=texts.append,
                                         send_approval_request=lambda _data, config: told.append(config) or "ref")
    asyncio.run(runtime._send_approval_request(callbacks, asked, {"configurable": {}}))
    assert told[0]["approval"]["whole"] is whole

    async def turn(*_args: Any, resume_approved: bool, **_kwargs: Any) -> Any:
        resumed.append(resume_approved)
        return SimpleNamespace(generated_files=[], interrupt_data=None, answer="", delivery_uncertain=False)

    from row_bot.channels import runtime as channel_runtime

    monkeypatch.setattr(threads, "waiting_interrupts", lambda _thread: asked)
    monkeypatch.setattr(channel_runtime, "resolve_goal_approval_for_config", lambda *_args: None)
    monkeypatch.setattr(runtime, "_runtime_config", lambda **_kwargs: {})
    monkeypatch.setattr(runtime, "_collect_agent_turn", turn)

    def answer(approved: bool, ident: str = "i1") -> Any:
        return asyncio.run(runtime.handle_plugin_channel_approval(
            plugin_id="p", channel_name="teams", thread_id="t1", approved=approved, callbacks=callbacks,
            interrupt_ids=[ident]))

    if not whole:
        answer(True, "an-older-one")
        assert resumed == [] and texts.pop() == helpers.ASK_IN_APP
    result = answer(True)
    assert resumed == ([True] if whole else []) and result.interrupted is not whole
    assert texts == ([] if whole else [helpers.ASK_IN_APP])
    answer(False)
    assert resumed[-1] is False
