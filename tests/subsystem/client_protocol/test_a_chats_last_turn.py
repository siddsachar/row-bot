"""How each chat's last turn ended, for a project's board (5.6)."""

from __future__ import annotations

from uuid import uuid4

import pytest

from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream
from tests.subsystem.client_protocol.test_protocol_application import _client, _command, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


def test_a_new_chat_says_that_it_holds_a_message_that_isnt_sent(service):  # noqa: F811
    from row_bot import threads

    with _client(service) as client:
        _, headers = bootstrap(client)
        kept, empty = (_command(client, headers, "conversation.create", {"title": "New conversation"}).json()[
            "conversation_id"] for _ in range(2))

        def unsent() -> set[str]:
            page = client.get("/api/v1/conversations", headers=headers).json()
            return {row["id"] for row in page["items"] if row.get("unsent")}

        threads.save_thread_draft(kept, "When do the beans go in?")
        threads.save_thread_draft(empty, "  ")
        assert unsent() == {kept}
        threads.delete_thread_draft(kept)
        assert unsent() == set()


def test_a_list_of_chats_says_which_were_stopped_or_didnt_finish(service):  # noqa: F811
    from langchain_core.messages import AIMessage

    def stream(text, tools, config, *, stop_event=None):
        if text == "Break":
            raise RuntimeError("the model went away")
        if text == "Wait":
            assert stop_event.wait(10)
            return
        saved = AIMessage(id=f"answer-{uuid4()}", content="Done.")
        yield from ScriptedAgentStream((("token", "Done."), CheckpointCommit((saved,), saved.id), ("done", None))).stream(
            text, tools, config, stop_event=stop_event)

    service.stream_factory = stream
    with _client(service) as client:
        _, headers = bootstrap(client)

        def ask(chat: str, text: str):
            sent = _command(client, headers, "conversation.submit", {
                "submission_id": str(uuid4()), "text": text,
                "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}}, target=chat)
            assert sent.status_code == 202, sent.text
            return service.registry.get(sent.json()["execution_id"])

        chats = {name: _command(client, headers, "conversation.create", {"title": name}).json()["conversation_id"]
                 for name in ("Fine", "Broke", "Stopped", "New")}
        assert ask(chats["Fine"], "Hello").producer_done.wait(10)
        assert ask(chats["Broke"], "Break").producer_done.wait(10)
        waits = ask(chats["Stopped"], "Wait")
        service.registry.stop(chats["Stopped"])
        assert waits.producer_done.wait(10)

        def last_turns() -> dict:
            page = client.get("/api/v1/conversations", headers=headers).json()
            found = {row["id"]: row.get("last_turn") for row in page["items"]}
            return {name: found[chat] for name, chat in chats.items()}

        assert last_turns() == {"Fine": None, "Broke": "failed", "Stopped": "stopped", "New": None}

        # The next turn that ends as it should is the one that counts.
        assert ask(chats["Broke"], "Hello").producer_done.wait(10)
        assert last_turns()["Broke"] is None
