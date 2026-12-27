"""Incognito through the client API (N11): New incognito chat, the chat's switch, and the flag on its view."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, _command, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


def _view(client, headers, conversation: str) -> dict:
    items = client.get("/api/v1/conversations", headers=headers).json()["items"]
    return next(row for row in items if row["id"] == conversation)


def test_a_new_incognito_chat_and_its_switch_off_and_on(service):
    from row_bot import threads

    with _client(service) as client:
        _, headers = bootstrap(client)
        everyday = _command(client, headers, "conversation.create", {"title": "Everyday"}).json()["conversation_id"]
        created = _command(client, headers, "conversation.create", {"title": "Private", "incognito": True})
        assert created.status_code == 200, created.text
        private = created.json()["conversation_id"]

        assert _view(client, headers, everyday)["incognito"] is False
        view = _view(client, headers, private)
        assert view["incognito"] is True

        off = _command(client, headers, "conversation.incognito", {"incognito": False}, target=private,
                       revision=view["revision"])
        assert off.status_code == 200, off.text
        view = _view(client, headers, private)
        assert view["incognito"] is False and view["revision"] == off.json()["revision"]
        assert threads.incognito_state(private).boundary is not None

        on = _command(client, headers, "conversation.incognito", {"incognito": True}, target=private,
                      revision=view["revision"])
        assert on.status_code == 200, on.text
        assert _view(client, headers, private)["incognito"] is True


def test_turning_incognito_off_waits_for_the_reply_under_way(service, monkeypatch):
    from row_bot import threads

    with _client(service) as client:
        _, headers = bootstrap(client)
        private = _command(client, headers, "conversation.create",
                           {"title": "Private", "incognito": True}).json()["conversation_id"]
        revision = _view(client, headers, private)["revision"]

        with monkeypatch.context() as replying:
            replying.setattr(service.registry, "active", lambda conversation_id: (object(),))
            refused = _command(client, headers, "conversation.incognito", {"incognito": False}, target=private,
                               revision=revision)

        assert refused.status_code == 409 and refused.json()["code"] == "generation_active"
        assert threads.incognito_state(private).incognito is True


def _real_save_card(thread: str) -> dict:
    """The card the real save_memory tool asks in *thread*, as a turn's tool call asks it."""
    from typing import TypedDict

    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph
    from row_bot.tools import memory_tool

    class State(TypedDict):
        result: str

    builder = StateGraph(State)
    builder.add_node("save", lambda _state: {"result": memory_tool._save_memory(
        "preference", "Coffee", "I take it black, no sugar.")})
    builder.add_edge(START, "save")
    builder.add_edge("save", END)
    [asked] = builder.compile(checkpointer=InMemorySaver()).invoke(
        {"result": ""}, {"configurable": {"thread_id": thread}})["__interrupt__"]
    return dict(asked.value)


def test_the_save_card_reaches_the_app_with_its_question_and_exact_text(service):
    from uuid import uuid4

    answers: list[bool] = []

    def stream(_text, _enabled, config, *, stop_event=None):
        yield "interrupt", [{"__interrupt_id": "save-card",
                             **_real_save_card(str(config["configurable"]["thread_id"]))}]

    def resume(_enabled, _config, approved, *, interrupt_ids=None, stop_event=None):
        answers.append(approved)
        yield "done", "Saved."

    service.stream_factory, service.resume_factory = stream, resume
    with _client(service) as client:
        _, headers = bootstrap(client)
        private = _command(client, headers, "conversation.create",
                           {"title": "Private", "incognito": True}).json()["conversation_id"]
        submitted = _command(client, headers, "conversation.submit", {
            "submission_id": str(uuid4()), "text": "Remember how I take my coffee",
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}},
            target=private, revision=_view(client, headers, private)["revision"])
        assert submitted.status_code == 202, submitted.text
        handle = service.registry.get(submitted.json()["execution_id"])
        assert handle.producer_done.wait(5)

        view = client.get(f"/api/v1/approvals/{handle.approval_id}", headers=headers)

        assert view.status_code == 200, view.text
        card = view.json()
        assert card["question"] == "Save to memory? This chat is incognito."
        assert card["memory_text"] == "Coffee: I take it black, no sugar."
        assert card["repeatable"] is False and not card.get("reviewer_reason")
        resolved = client.post(f"/api/v1/approvals/{handle.approval_id}/commands",
                               headers={**headers, "Idempotency-Key": str(uuid4())}, json={
                                   "command_id": str(uuid4()), "client_session_id": headers["X-Client-Session"],
                                   "type": "approval.resolve", "expected_revision": card["revision"],
                                   "payload": {"decision": "approve", "nonce": card["nonce"]}})
        assert resolved.status_code == 202, resolved.text
        assert service.registry.get(resolved.json()["execution_id"]).producer_done.wait(5)
    assert answers == [True]


@pytest.fixture
def drafts_of(service, tmp_path, monkeypatch):
    """Two signed-in devices and a chat, with draft files under *tmp_path*."""
    from row_bot import threads
    from row_bot.application import conversation_drafts

    folder = tmp_path / "thread-ui"
    monkeypatch.setattr(threads, "_THREAD_UI_DIR", folder)
    monkeypatch.setattr(conversation_drafts, "_GIVEN", {})
    monkeypatch.setattr(conversation_drafts, "_TAKEN", {})
    with _client(service) as client:
        _, laptop = bootstrap(client)
        _, phone = bootstrap(client)

        class Chat:
            id = _command(client, laptop, "conversation.create", {"title": "Chat"}).json()["conversation_id"]
            devices = (laptop, phone)
            url = f"/api/v1/conversations/{id}/draft"

            def files(self) -> list:
                return list(folder.glob("*")) if folder.exists() else []

            def read(self, device) -> dict:
                return client.get(self.url, headers=device).json()

            def save(self, device, text: str):
                return client.put(self.url, headers=device, json={
                    "expected_revision": self.read(device)["revision"], "text": text, "attachment_refs": []})

            def turn(self, incognito: bool) -> None:
                revision = _view(client, laptop, self.id)["revision"]
                assert _command(client, laptop, "conversation.incognito", {"incognito": incognito}, target=self.id,
                                revision=revision).status_code == 200

            def left_by_55(self, text: str) -> None:
                """An incognito chat with unsent text, as Row-Bot 5.3 to 5.5 saved it."""
                self.turn(True)
                folder.mkdir(exist_ok=True)
                threads._thread_ui_draft_path(self.id).write_text(json.dumps(
                    {"thread_id": self.id, "text": text, "source": "unified_client",
                     "updated_at": "2026-10-01T09:00:00", "attachments": []}), encoding="utf-8")

            def ask(self, device, claim: str, kept: str = "") -> dict:
                answer = client.post(f"{self.url}/handover", headers=device, json={"claim": claim, "kept": kept})
                assert answer.status_code == 200, answer.text
                return answer.json()

            def shown(self, device) -> list[str]:
                """The text of every read a device has."""
                opened = client.get(f"/api/v1/conversations/{self.id}/open", headers=device).json()
                return [self.read(device)["text"], opened["draft"]["text"]]

        yield Chat()


def test_row_bot_never_saves_the_unsent_text_of_an_incognito_chat(drafts_of):
    """It stays in the window it was written in: nothing on disk, nothing for another device."""
    from row_bot import threads

    chat, (laptop, phone) = drafts_of, drafts_of.devices
    # An everyday chat's goes on to the person's other devices.
    assert chat.save(laptop, "For the meeting").status_code == 200
    assert chat.read(phone)["text"] == "For the meeting" and chat.read(phone)["waiting"] is False
    assert chat.save(phone, "").status_code == 200

    chat.turn(True)
    for device in chat.devices:
        refused = chat.save(device, "Private")
        assert refused.status_code == 409 and refused.json()["code"] == "draft_incognito"
    threads.save_thread_draft(chat.id, "Private")
    assert chat.files() == []
    assert chat.shown(laptop) == chat.shown(phone) == ["", ""]

    chat.turn(False)
    assert chat.shown(phone) == ["", ""]
    assert chat.save(laptop, "For everyone").status_code == 200
    assert chat.shown(phone) == ["For everyone"] * 2


def test_the_text_55_left_goes_to_one_window_once(drafts_of):
    chat, (laptop, phone) = drafts_of, drafts_of.devices
    chat.left_by_55("Private")
    # No read gives it out, to anyone; it only says that something waits.
    assert chat.shown(laptop) == chat.shown(phone) == ["", ""]
    assert chat.read(phone)["waiting"] is True
    first, second = str(uuid4()), str(uuid4())

    given = chat.ask(phone, first)
    assert (given["status"], given["text"]) == ("yours", "Private")
    turned_away = chat.ask(laptop, second)
    assert (turned_away["status"], turned_away["text"]) == ("elsewhere", "")
    assert chat.ask(laptop, second, given["revision"])["status"] == "elsewhere"
    assert chat.files(), "kept until the window has it"

    assert chat.ask(phone, first, given["revision"])["status"] == "taken"
    assert chat.files() == []
    assert chat.ask(phone, first, given["revision"])["status"] == "taken", "its answer was lost: said again"
    assert chat.ask(laptop, second)["status"] == "none"
    assert chat.ask(laptop, second, given["revision"])["status"] == "elsewhere"
    assert chat.read(laptop)["waiting"] is False


def test_a_window_that_fails_half_way_loses_nothing(drafts_of, monkeypatch):
    from row_bot import threads
    from row_bot.application import conversation_drafts

    chat, (laptop, phone) = drafts_of, drafts_of.devices
    chat.left_by_55("Private")
    clock = [100.0]
    monkeypatch.setattr(conversation_drafts.time, "monotonic", lambda: clock[0])
    gone, next_one = str(uuid4()), str(uuid4())
    given = chat.ask(phone, gone)
    clock[0] += conversation_drafts.HAND_OVER_SECONDS + 1
    assert chat.ask(laptop, next_one)["text"] == "Private"
    # The first one comes back too late: the text is the other window's.
    assert chat.ask(phone, gone, given["revision"])["status"] == "elsewhere"

    # Row-Bot couldn't delete its copy: the window doesn't show it yet, and it is there to try again.
    with monkeypatch.context() as busy:
        busy.setattr(threads, "delete_thread_draft", lambda thread_id: None)
        with pytest.raises(AssertionError, match="draft_save_failed"):
            chat.ask(laptop, next_one, given["revision"])
    assert chat.files()
    # Row-Bot restarted meanwhile: the window that holds the text still gets it.
    conversation_drafts._GIVEN.clear()
    assert chat.ask(laptop, next_one, given["revision"])["status"] == "taken"
    assert chat.files() == []


def test_a_chat_turned_incognito_keeps_its_saved_text_until_a_window_has_it(drafts_of):
    from row_bot import threads

    chat, (laptop, phone) = drafts_of, drafts_of.devices
    assert chat.save(laptop, "Written before").status_code == 200
    chat.turn(True)
    assert chat.shown(laptop) == chat.shown(phone) == ["", ""] and chat.read(laptop)["waiting"] is True
    # Turned off again before any window had it: it still goes to one, never to every device.
    chat.turn(False)
    assert chat.shown(phone) == ["", ""] and chat.read(phone)["waiting"] is True
    assert chat.save(phone, "Something else").status_code == 409
    threads.save_thread_draft(chat.id, "Something else")
    claim = str(uuid4())
    given = chat.ask(laptop, claim)
    assert given["text"] == "Written before"
    assert chat.ask(laptop, claim, given["revision"])["status"] == "taken"
    assert chat.save(phone, "For everyone").status_code == 200
    assert chat.shown(laptop) == ["For everyone"] * 2


def test_what_nobody_opens_goes_after_30_days(drafts_of):
    from row_bot import threads
    from row_bot.thread_cleanup import hold_incognito_drafts

    chat, (laptop, _phone) = drafts_of, drafts_of.devices
    chat.left_by_55("Private")
    assert hold_incognito_drafts() == 1  # The first start of 5.6 begins the days, however old the text is.
    now = datetime.now()
    assert threads.hold_draft_for_window(chat.id, now=now + timedelta(days=29)) is True, "begun once only"
    assert chat.ask(laptop, str(uuid4()))["text"] == "Private"
    assert threads.hold_draft_for_window(chat.id, now=now + timedelta(days=31)) is False
    assert chat.files() == [] and hold_incognito_drafts() == 0
    assert chat.read(laptop)["waiting"] is False
