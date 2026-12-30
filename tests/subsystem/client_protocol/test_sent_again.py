"""A command whose answer was lost, sent again under its id: it still happened once (U37).

The client sends the same command again after a dropped line, under a new session when the page signed in again.
"""

# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.

from __future__ import annotations

from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tests.subsystem.client_protocol.test_protocol_application import _client, _command, service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

MODEL = {"provider_id": "fixture", "model_ref": "fixture::model"}


def _again(client, sessions, kind: str, payload: dict, **options):
    """The answers to one command sent from the first session and, its answer lost, from the second."""
    identity = str(uuid4())
    return [_command(client, headers, kind, payload, key=identity, command_id=identity, **options)
            for headers in sessions]


def _view(client, headers, conversation: str) -> dict:
    return client.get(f"/api/v1/conversations/{conversation}", headers=headers).json()


def test_a_new_chat_and_its_message_sent_again_are_one_chat_and_one_message(service):
    from row_bot import threads

    asked: list[str] = []

    def stream(text, _enabled, _config, *, stop_event=None):
        asked.append(text)
        yield "done", "Sow in March."

    service.stream_factory = stream
    with _client(service) as client:
        sessions = [bootstrap(client)[1] for _ in range(2)]

        made, again = _again(client, sessions, "conversation.create", {})

        assert again.status_code == 200 and again.json() == made.json()
        chat = made.json()["conversation_id"]
        assert [row[0] for row in threads._list_threads()] == [chat]

        message = {"submission_id": str(uuid4()), "text": "Plan a garden", "model_selection": MODEL}
        sent, resent = _again(client, sessions, "conversation.submit", message, target=chat,
                              revision=_view(client, sessions[0], chat)["revision"])

        assert sent.status_code == 202, sent.text
        assert resent.is_success and resent.json()["execution_id"] == sent.json()["execution_id"]
        assert service.registry.get(sent.json()["execution_id"]).producer_done.wait(5)
        assert asked == ["Plan a garden"]


def test_a_fork_asked_again_is_the_same_fork(service):
    from row_bot import threads

    with _client(service) as client:
        sessions = [bootstrap(client)[1] for _ in range(2)]
        source = _command(client, sessions[0], "conversation.create", {"title": "Trip"}).json()["conversation_id"]
        threads.append_checkpoint_messages(
            source, [HumanMessage(id="h1", content="Plan a trip"), AIMessage(id="a1", content="Where to?")])

        made, again = _again(client, sessions, "conversation.fork", {"at_message_id": "a1", "mode": "fork"},
                             target=source, revision=_view(client, sessions[0], source)["revision"])

        assert made.status_code == 200, made.text
        assert again.json() == made.json()
        assert len(threads._list_threads()) == 2


def test_a_project_made_again_under_its_pages_id_is_one_project(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        wanted = {"name": "Garden", "icon": "leaf", "project_id": str(uuid4())}

        made, again = [client.post("/api/v1/projects", headers=headers, json=wanted) for _ in range(2)]

        assert made.status_code == again.status_code == 200, again.text
        assert made.json()["id"] == again.json()["id"] == wanted["project_id"]
        assert len(client.get("/api/v1/projects", headers=headers).json()["items"]) == 1
        # Without one, two presses are two projects, as before.
        others = {client.post("/api/v1/projects", headers=headers, json={"name": "Garden"}).json()["id"]
                  for _ in range(2)}
        assert len(others) == 2
