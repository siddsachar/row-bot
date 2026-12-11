"""A key pasted into a message sent from the client (V17, R9): kept out of the chat, and shown as a quiet chip.

The client's real path: the draft is saved (PUT …/draft), then the message is sent (POST …/commands). Admission saves
the person's message with the ``kept_out`` marker the chip and the line under it are built from; the agent graph then
re-adds that message by its id, with the metadata ``threads.admitted_human_metadata`` hands it, so the marker must be
in what it hands over or the saved message loses it and the chat shows the raw note.
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage

from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream
from tests.subsystem.client_protocol.test_protocol_application import _client, _command, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

OPENAI_KEY = "sk-proj-" + "Zx9_" * 10
GITHUB_TOKEN = "ghp_" + "FakeToken0" * 4


@pytest.fixture
def drafts(tmp_path, monkeypatch):
    from row_bot import threads

    folder = tmp_path / "thread-ui"
    folder.mkdir()
    monkeypatch.setattr(threads, "_THREAD_UI_DIR", folder)


def test_a_key_in_a_message_sent_from_its_draft_keeps_its_chip_through_the_agent_graph(service, drafts):  # noqa: F811
    from row_bot import threads
    from row_bot.agent import _new_agent_graph_input

    read: list[str] = []
    readded: list = []
    fake = ScriptedAgentStream((CheckpointCommit((AIMessage(content="Noted.", id="answer"),), "answer"),
                                ("done", "Noted.")))

    def stream(given, enabled, config, *args, **kwargs):
        # The message the real graph writes back over the admitted one, built by the agent's own input step.
        read.append(given)
        readded.append(_new_agent_graph_input(given, config)[1]["messages"][0])
        return fake.stream(given, enabled, config, *args, **kwargs)

    service.stream_factory = stream
    text = f"Here is my key {OPENAI_KEY} and a token {GITHUB_TOKEN}"
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = threads.create_thread("Keys", seed_default_skills=False)
        draft = client.get(f"/api/v1/conversations/{conversation}/draft", headers=headers).json()
        saved = client.put(f"/api/v1/conversations/{conversation}/draft", headers=headers,
                           json={"expected_revision": draft["revision"], "text": text, "attachment_refs": []})
        assert saved.status_code == 200, saved.text
        sent = _command(client, headers, "conversation.submit", {
            "submission_id": str(uuid4()), "text": text, "attachment_refs": [],
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}},
            target=conversation, revision=service.get_conversation(conversation)["revision"])
        assert sent.status_code == 202, sent.text
        assert service.registry.get(sent.json()["execution_id"]).producer_done.wait(5)

    # The model never reads either key, and the chat's row never holds one.
    assert read and OPENAI_KEY not in str(read) and GITHUB_TOKEN not in str(read)
    [row] = [row for row in service.snapshot(conversation)["rows"] if row["role"] == "user"]
    assert OPENAI_KEY not in str(row) and GITHUB_TOKEN not in str(row)
    # The message the graph re-adds keeps the marker the chip and the line under the message are built from.
    [human] = readded
    marker = (human.additional_kwargs.get("row_bot_ui") or {}).get("kept_out")
    assert [item["provider_id"] for item in marker or []] == ["openai", ""]
    assert OPENAI_KEY not in str(human) and GITHUB_TOKEN not in str(human)
