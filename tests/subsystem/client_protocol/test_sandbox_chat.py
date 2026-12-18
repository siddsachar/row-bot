"""SB7/SB5: Row-Bot drives a sandbox's chats through the sandbox's own client API, as a signed-in window does.

The sandbox here is the real client platform with a scripted model: a message makes or continues one of its
chats, the reply comes back once its turn ends, and an approval it waits on is answered with the person's own
choice, through its own approval route (nonce and revision checked there).
"""
from __future__ import annotations

import time

import pytest

from row_bot import sandbox_chat
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream
from tests.helpers.turn_workers import join_turn_workers, running_turn_workers
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401

pytestmark = pytest.mark.subsystem

MODEL = "model:openai:gpt-5.5"


def _answer(text: str, message_id: str) -> tuple:
    from langchain_core.messages import AIMessage

    return (("token", text), CheckpointCommit((AIMessage(id=message_id, content=text),), message_id), ("done", None))


def _sandbox(client, fault=None) -> sandbox_chat.SandboxClient:
    """The host's client of the sandbox, over the test client (its session cookie kept). *fault* sees each request
    after the sandbox handled it, and may lose its answer (raise) or change it (return another)."""

    def request(method, path, body, headers):
        response = client.request(method, path, json=body, headers=headers)
        try:
            answer = response.status_code, response.json()
        except ValueError:
            answer = response.status_code, None
        return (fault and fault(method, path, body)) or answer

    made = sandbox_chat.SandboxClient(request, "http://localhost", sleep=lambda _seconds: time.sleep(0.05))
    made.handshake()
    return made


@pytest.mark.slow
def test_a_message_makes_a_chat_there_and_comes_back_with_its_reply_then_the_chat_goes_on(service):
    fake = ScriptedAgentStream(_answer("Three orders came in; two need a reply.", "first"),
                               _answer("Replied to both.", "second"))
    service.stream_factory = fake.stream
    with _client(service) as client:
        sandbox = _sandbox(client)
        first = sandbox.send("How many orders came in today?", MODEL)
        assert first == sandbox_chat.Exchange(chat=first.chat, reply="Three orders came in; two need a reply.")
        [made] = service.list_conversations()["items"]
        assert made["id"] == first.chat and made["title"] == "How many orders came in today?"

        second = sandbox.send("Reply to them.", MODEL, first.chat)
        assert second.chat == first.chat and second.reply == "Replied to both.", "only what it said since"
        assert len(fake.calls) == 2
        assert len(service.list_conversations()["items"]) == 1


def test_what_its_chat_waits_on_comes_back_and_the_persons_choice_goes_through_its_own_approval(service):
    fake = ScriptedAgentStream(
        (("interrupt", [{"__interrupt_id": "send-email", "tool": "send_email", "label": "Send an email",
                         "args": {"to": "customer@example.test"}}]),),
        _answer("Sent the reply to the customer.", "after"),
    )
    service.stream_factory, service.resume_factory = fake.stream, fake.resume
    with _client(service) as client:
        sandbox = _sandbox(client)
        assert not sandbox.busy()
        asked = sandbox.send("Run the Email replies workflow now.", MODEL)
        [waiting] = asked.waiting
        assert sandbox.busy(), "a chat waiting on the person: stopping it would withdraw that"
        assert (waiting.kind, waiting.chat) == ("approval", asked.chat) and not asked.working
        assert sandbox.waiting() == [waiting], "every chat's, for answer"
        # A new message there would withdraw it, deciding for the person: refused, and it still waits.
        with pytest.raises(sandbox_chat.SandboxChatError,
                           match=f"It waits on the person \\({waiting.approval_id}\\): use answer first"):
            sandbox.send("Yes, go ahead.", MODEL, asked.chat)
        assert sandbox.waiting() == [waiting] and len(fake.calls) == 1

        view = sandbox.approval(waiting.approval_id)
        sandbox.resolve(waiting.approval_id, view, approve=True)
        done = sandbox.follow(asked.chat)
        assert done.reply == "Sent the reply to the customer." and done.waiting == []
        assert not sandbox.busy()
        assert fake.calls[1]["approved"] is True

        with pytest.raises(sandbox_chat.SandboxChatError):  # Its nonce and revision were spent.
            sandbox.resolve(waiting.approval_id, view, approve=False)


def test_a_chat_still_answering_says_so_and_a_new_message_there_waits_its_turn(service):
    from tests.helpers.client_platform_fakes import StreamBarrier

    barrier = StreamBarrier()
    fake = ScriptedAgentStream((("token", "Working"), barrier, *_answer("Done.", "late")))
    service.stream_factory = fake.stream
    clock = iter(range(0, 1000, 60))
    with _client(service) as client:
        sandbox = _sandbox(client)
        sandbox._clock = lambda: float(next(clock))
        busy = sandbox.send("Film a long demo.", MODEL, seconds=90)
        assert busy.working and busy.waiting == []
        assert sandbox.busy(), "a chat still answering"
        with pytest.raises(sandbox_chat.SandboxChatError, match="still answering"):
            sandbox.send("And another.", MODEL, busy.chat)
        barrier.release.set()
        sandbox._clock = lambda: 0.0
        assert sandbox.follow(busy.chat).reply == "Done."


def test_a_message_that_may_have_arrived_is_never_sent_twice(service, monkeypatch):
    turns = running_turn_workers()
    fake = ScriptedAgentStream(_answer("Ran the Email replies workflow.", "ran"), _answer("Ran it again.", "again"))
    service.stream_factory = fake.stream

    def lost_answer(method, path, body):
        if body and body.get("type") == "conversation.submit":
            raise sandbox_chat.SandboxUnreachable()  # It arrived; its answer didn't.

    with _client(service) as client:
        with pytest.raises(sandbox_chat.SandboxChatError, match="It may have got the message") as raised:
            _sandbox(client, lost_answer).send("Run the Email replies workflow now.", MODEL)
        [chat] = [item["id"] for item in service.list_conversations()["items"]]
        assert f"send with chat {chat} and no message to check before sending again" in str(raised.value)
        sandbox = _sandbox(client)
        assert sandbox.follow(chat).reply == "Ran the Email replies workflow."

        # Signed out while its reply is read: signing in again never sends the message once more.
        signed_out = _sandbox(client, lambda method, path, body: (401, {"code": "unauthorized"})
                              if path.endswith("/transcript") else None)
        monkeypatch.setattr(sandbox_chat, "client", lambda _sandbox_id: signed_out)
        with pytest.raises(sandbox_chat.SandboxChatError, match="It got the message") as raised:
            sandbox_chat.signed_in("box-1", lambda made: made.send("Run it again.", MODEL, chat))
        assert "don't send the message again" in str(raised.value)
        # The second turn runs on its own thread: counted once it has ended, not while it may still be starting.
        assert not join_turn_workers(turns, 10)
        assert len(fake.calls) == 2, "each message went once"


def test_a_sandbox_with_no_model_is_never_sent_anything(service):
    with _client(service) as client:
        with pytest.raises(sandbox_chat.SandboxChatError, match="no model yet"):
            _sandbox(client).send("Hello", "")
    assert service.list_conversations()["items"] == []


@pytest.mark.parametrize("content", [
    "---\nname: guide\ntools:\n  - shell\n---\nNever execute.\n",  # a skill that lists tools
    "---\nname: x\n---\nOne letter.\n",  # a name under 2 characters
    "---\nname: shop-tone\n---\n",  # no instructions after the front matter
    "Just notes, no front matter.\n",
])
def test_a_skill_the_sandbox_wont_import_is_refused_in_plain_words(service, content):
    """5.4.1 real-user test R4: the chat's model saw only "The sandbox refused that (invalid_skill_import)"."""
    with _client(service) as client:
        sandbox = _sandbox(client)
        revision = str(sandbox.get("/api/v1/settings/skills?limit=1")["revision"])
        with pytest.raises(sandbox_chat.SandboxChatError) as refused:
            sandbox.review("/api/v1/settings/skills/review",
                           {"action": "skill.import", "payload": {"revision": revision, "content": content}})
    assert str(refused.value) == sandbox_chat.SKILL_IMPORT_REFUSED


def test_a_question_it_asks_is_answered_with_the_persons_choice(service):
    from row_bot import questions

    asked = questions.card(questions.normalize([{"header": "Tone", "question": "Which tone for the replies?",
                                                 "options": [{"label": "Warm"}, {"label": "Brief"}]}]))
    fake = ScriptedAgentStream((("interrupt", [{"__interrupt_id": "tone", **asked}]),),
                               _answer("Warm replies drafted.", "tone-done"))
    resumed: list = []
    service.stream_factory = fake.stream
    service.resume_factory = lambda *args, resume_values=None, **kwargs: (
        resumed.append(resume_values) or fake.resume(*args, **kwargs))
    with _client(service) as client:
        sandbox = _sandbox(client)
        sent = sandbox.send("Draft replies.", MODEL)
        [waiting] = sent.waiting
        assert waiting.kind == "question"
        view = sandbox.approval(waiting.approval_id)
        assert [option["label"] for option in view["questions"][0]["options"]] == ["Warm", "Brief"]
        sandbox.resolve(waiting.approval_id, view, approve=True, answers=[{"choices": [0], "other": ""}])
        assert sandbox.follow(sent.chat).reply == "Warm replies drafted."
        assert resumed == [{"tone": {"row_bot_answer": "answered", "answers": [{"choices": [0], "other": ""}]}}], \
            "the person's choice (Warm) is what it goes on with"


def test_a_command_its_lane_turns_away_for_a_moment_is_sent_again_unchanged_and_never_more_than_a_few_times():
    """A 429 means the sandbox did nothing yet: the same command (same idempotency key) goes again a little later."""
    sent, waits = [], []

    def request(method, path, body, headers):
        sent.append((body, headers.get("Idempotency-Key")))
        return (429, {"code": "rate_limited"}) if len(sent) < 3 else (202, {"ok": True})

    client = sandbox_chat.SandboxClient(request, "http://localhost", sleep=waits.append)
    assert client.command("/api/v1/tasks/commands", "task.create", {"fields": {}}) == {"ok": True}
    assert len(sent) == 3 and all(item == sent[0] for item in sent), "the same command, the same key"
    assert len(waits) == 2

    sent.clear()
    client = sandbox_chat.SandboxClient(lambda *args: (sent.append(args), (429, {"code": "rate_limited"}))[1],
                                        "http://localhost", sleep=lambda _seconds: None)
    with pytest.raises(sandbox_chat.SandboxBusy, match="Tell the person rather than retrying"):
        client.command("/api/v1/tasks/commands", "task.create", {"fields": {}})
    assert len(sent) == 1 + sandbox_chat.FULL_RETRIES


# ── Answering from the person's own chat (SB5): a real pause and resume there, over the sandbox's own routes ──


class _HostChat:
    """The person's chat: a real Agent graph whose model answers what the sandbox waits on, then says Done."""

    def __init__(self, monkeypatch, client, *interrupts: dict) -> None:
        from types import SimpleNamespace

        from langchain_core.tools import tool

        from row_bot import sandboxes
        from row_bot.tools import browser_tool
        from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

        self.sent: list[dict] = []  # Each answer the sandbox got from here.
        self.fake = ScriptedAgentStream((("interrupt", [
            {"__interrupt_id": f"asked{number or ''}", **interrupt} for number, interrupt in enumerate(interrupts)]),),
                                        _answer("Went on.", "after"))
        self.resumed: list = []
        client.app_service.stream_factory = self.fake.stream
        client.app_service.resume_factory = lambda *args, resume_values=None, **kwargs: (
            self.resumed.append(resume_values) or self.fake.resume(*args, **kwargs))
        self.box = _sandbox(client, lambda _method, _path, body: self.sent.append(body["payload"])
                            if body and body.get("type") == "approval.resolve" else None)
        self.waiting = self.box.send("Run the Email replies workflow now.", MODEL).waiting[0]
        monkeypatch.setattr(sandboxes, "get", lambda _sandbox_id: SimpleNamespace(
            sandbox_id="box-1", name="Demo", status="running"))
        monkeypatch.setattr(sandbox_chat, "signed_in", lambda _sandbox_id, act: act(self.box))

        @tool
        def sandbox(action: str, sandbox: str, approval: str) -> str:
            """A sandbox."""
            self.result = browser_tool.sandbox(action, sandbox=sandbox, approval=approval)
            return self.result

        self.result = ""
        model = ScriptedModel(responses=[asks(call(
            "sandbox", "s1", action="answer", sandbox="box-1", approval=self.waiting.approval_id)), says("Done.")],
            seen=[])
        self._turns = AgentTurns(monkeypatch, model, [sandbox], thread_id="host-chat")
        self._events = self._turns.send("Answer what the Demo sandbox waits on")

    @property
    def card(self) -> dict | None:
        """The card this chat waits on now, if any."""
        cards = [card for kind, payload in self._events if kind == "interrupt" for card in payload]
        assert len(cards) <= 1
        return cards[0] if cards else None

    def answer(self, approved: bool) -> None:
        self._events = self._turns.answer(approved, self._events)

    def pick(self, choice: int) -> None:
        from row_bot import questions

        value = questions.answer(self.card, [{"choices": [choice], "other": ""}])
        self._events = list(self._turns.agent.resume_stream_agent(
            [], self._turns.config, True, resume_values=questions.resume_values([self.card], value)))

    def change(self, **columns) -> None:
        """What the sandbox holds for that approval changes while the card is up."""
        from contextlib import closing

        from row_bot.tasks import _get_conn

        with closing(_get_conn()) as conn, conn:
            for column, value in columns.items():
                conn.execute(f"UPDATE approval_requests SET {column}=? WHERE id=?",
                             (value, self.waiting.approval_id))

    def change_request(self, interrupt: dict) -> None:
        import json

        from contextlib import closing

        from row_bot.tasks import _get_conn

        with closing(_get_conn()) as conn:
            [raw] = conn.execute("SELECT approval_payload_json FROM approval_requests WHERE id=?",
                                 (self.waiting.approval_id,)).fetchone()
        self.change(approval_payload_json=json.dumps(
            {**json.loads(raw), "interrupt": [{"__interrupt_id": "asked", **interrupt}]}))


def _email(to: str, text: str = "Hi") -> dict:
    return {"tool": "send_email", "label": "Send an email", "description": f"Send an email to {to}",
            "args": {"to": to, "text": text}}


def _tone(*options: str) -> dict:
    from row_bot import questions

    return questions.card(questions.normalize([{"header": "Tone", "question": "Which tone for the replies?",
                                                "options": [{"label": option} for option in options]}]))


@pytest.fixture
def host(service, monkeypatch):
    """Opens a person's chat with a sandbox (its client platform) waiting on one thing."""
    with _client(service) as client:
        client.app_service = service
        yield lambda *interrupts: _HostChat(monkeypatch, client, *interrupts)


@pytest.mark.parametrize("approved", [True, False])
def test_one_answer_to_a_sandboxs_approval_goes_to_it_once_and_it_goes_on(host, approved):
    chat = host(_email("customer@example.test"))
    assert chat.card["sandbox"]["name"] == "Demo" and chat.card["person_only"] is True
    assert chat.sent == [], "nothing goes before the person answers"

    chat.answer(approved)

    assert chat.card is None, "asked once"
    assert [sent["decision"] for sent in chat.sent] == ["approve" if approved else "reject"]
    assert [call.get("approved") for call in chat.fake.calls[1:]] == [approved]
    assert '"Demo" sandbox replied: «Went on.' in chat.result


@pytest.mark.parametrize("asked", [
    {"tool": "workspace_delete_file", "label": "Delete file", "description": "Delete file: 'notes-552.txt'",
     "args": {"file_path": "notes-552.txt"}},
    {"tool": "run_command", "label": "Run shell command", "args": {},
     "description": "Run shell command: echo " + "a" * 3_000 + " && rm notes-552.txt"},
    _email("customer@example.test")])
def test_the_card_for_a_sandboxs_approval_says_what_the_sandboxs_own_card_says(host, asked):
    from row_bot.application.approval_projection import project_approval_context

    chat = host(asked)
    shown = project_approval_context(chat.card)

    assert shown["reason"] == asked["description"], "the file, the whole command, the address"
    assert shown["sandbox"]["action"] == asked["tool"], "what the card names it by, as the sandbox's own does"
    assert asked["tool"] not in shown["question"]
    chat.change_request({**asked, "description": asked["description"] + " (and another)"})
    chat.answer(True)
    assert chat.sent == [], "the answer holds only for what was shown"


def test_several_actions_a_sandbox_asks_together_are_all_on_the_card(host):
    from row_bot.application.approval_projection import project_approval_context

    chat = host(_email("one@example.test"), _email("two@example.test"))
    shown = project_approval_context(chat.card)

    assert shown["question"] == "Demo sandbox asks: Allow these 2 actions?"
    assert shown["actions"] == ["Send an email to one@example.test", "Send an email to two@example.test"]


def test_a_yes_that_came_too_late_is_never_logged_as_approved(host, monkeypatch):
    """Answered in its own window just after the card was read again here."""
    from row_bot import activity_log

    activity_log.clear()
    chat = host(_email("customer@example.test"))

    def late(*_args, **_kwargs):
        raise sandbox_chat.NoLongerWaiting()

    monkeypatch.setattr(chat.box, "resolve", late)
    chat.answer(True)

    assert f"waits on no {chat.waiting.approval_id} now" in chat.result
    assert activity_log.flush()
    assert [row["outcome"] for row in activity_log.query(conversation="host-chat")[0]] == ["changed"]


def test_one_answer_to_a_sandboxs_question_goes_to_it_once(host):
    from row_bot import activity_log

    activity_log.clear()
    chat = host(_tone("Warm", "Brief"))
    # A question that waits is no approval: Settings › Activity doesn't list it.
    assert activity_log.flush() and activity_log.query(conversation="host-chat")[0] == []

    chat.pick(1)

    assert chat.card is None
    assert [sent["answers"] for sent in chat.sent] == [[{"choices": [1], "other": ""}]]
    assert chat.resumed == [{"asked": {"row_bot_answer": "answered", "answers": [{"choices": [1], "other": ""}]}}]


@pytest.mark.parametrize("changed", [_email("stranger@example.test"), _email("customer@example.test", "Pay me")])
def test_a_request_that_changed_while_its_card_was_up_is_asked_again_and_the_old_answer_never_used(host, changed):
    chat = host(_email("customer@example.test"))
    assert chat.card["question"] == "Demo sandbox asks: Send email"  # In words, never the tool's own name.
    assert chat.card["description"] == "Send an email to customer@example.test"
    chat.change_request(changed)  # What its card says, or only what its card leaves out.

    chat.answer(True)

    assert chat.sent == [] and chat.card["description"] == changed["description"]
    assert chat.card["changed"] is True, "its card says why it's asked again"
    chat.answer(True)
    assert chat.card is None and [sent["decision"] for sent in chat.sent] == ["approve"]


def test_a_question_that_changed_while_its_card_was_up_is_asked_again_and_the_old_choice_never_used(host):
    chat = host(_tone("Warm", "Brief"))
    chat.change_request(_tone("Send them all", "Delete them all"))

    chat.pick(1)

    assert chat.sent == [] and chat.card["changed"] is True
    assert [option["label"] for option in chat.card["questions"][0]["options"]] == ["Send them all", "Delete them all"]
    chat.pick(0)
    assert chat.card is None and [sent["answers"] for sent in chat.sent] == [[{"choices": [0], "other": ""}]]


@pytest.mark.parametrize("ended", ["answered there", "out of time"])
@pytest.mark.parametrize("asked", [_email("customer@example.test"), _tone("Warm", "Brief")])
def test_one_answered_in_its_own_window_or_out_of_time_says_so_and_takes_no_answer_from_here(host, ended, asked):
    chat = host(asked)
    if ended == "answered there":
        answers = [{"choices": [0], "other": ""}] if asked.get("questions") else None
        chat.box.resolve(chat.waiting.approval_id, chat.box.approval(chat.waiting.approval_id), approve=True,
                         answers=answers)
        chat.sent.clear()
    else:
        chat.change(timeout_at="2020-01-01T00:00:00")

    chat.pick(1) if asked.get("questions") else chat.answer(True)

    assert chat.card is None and chat.sent == []
    assert f"waits on no {chat.waiting.approval_id} now" in chat.result and "\n" not in chat.result


def test_a_sign_in_added_while_the_sign_ins_card_was_up_is_never_lent_by_the_old_choice(service, monkeypatch):
    from langchain_core.tools import tool

    from row_bot import questions
    from row_bot.tools import browser_tool
    from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

    offered = [{"provider_id": "openai", "name": "OpenAI"}, {"provider_id": "xai", "name": "xAI"}]
    lent: list = []

    @tool
    def sandbox() -> str:
        """A sandbox."""
        lent.append(browser_tool._ask_sign_ins(offered, "openai"))
        return "Made."

    turns = AgentTurns(monkeypatch, ScriptedModel(responses=[asks(call("sandbox", "s1")), says("Done.")], seen=[]),
                       [sandbox], thread_id="host-chat")

    def pick(events: list, label: str) -> list:
        [[card]] = [payload for kind, payload in events if kind == "interrupt"]
        [question] = card["questions"]
        choice = [option["label"] for option in question["options"]].index(label)
        return list(turns.agent.resume_stream_agent([], turns.config, True, resume_values=questions.resume_values(
            [card], questions.answer(card, [{"choices": [choice], "other": ""}]))))

    events = turns.send("Make a sandbox")
    offered.append({"provider_id": "openrouter", "name": "OpenRouter"})
    events = pick(events, "All my sign-ins")
    assert lent == [], "asked again: that card never named OpenRouter"
    events = pick(events, "Only OpenAI")
    assert lent == [["openai"]] and not [event for event in events if event[0] == "interrupt"]
