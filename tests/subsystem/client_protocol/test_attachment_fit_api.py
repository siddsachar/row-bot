"""The composer's tiles say how much of a long draft file the chat's model would see (H1)."""
from __future__ import annotations

import pytest

from tests.subsystem.client_protocol.test_attachment_thumbnails import _conversation, _upload
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


def _fit(client, headers, conversation, references, model_ref="ollama:qwen3.8:27b"):
    return client.post(f"/api/v1/conversations/{conversation}/attachments/fit", headers=headers,
                       json={"attachment_refs": references, "model_ref": model_ref})


def test_a_long_draft_file_is_reported_cut_and_a_short_one_whole(service, monkeypatch):
    from tests.fixtures.office_files import docx_bytes

    budgets = []
    monkeypatch.setattr("row_bot.file_context.file_budget", lambda model=None: budgets.append(model) or 6_000)
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        long = _upload(client, headers, conversation, "terms.txt",
                       "".join(f"Clause {number}: standard terms.\n" for number in range(1, 2_001)).encode())
        short = _upload(client, headers, conversation, "note.txt", b"one\ntwo\n")
        memo = _upload(client, headers, conversation, "memo.docx", docx_bytes(["Short memo."]))

        response = _fit(client, headers, conversation, [long, short, memo])

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["conversation_id"] == conversation and body["model_ref"] == "ollama:qwen3.8:27b"
        [cut] = body["cuts"]
        assert cut["attachment_ref"] == long and cut["unit"] == "line" and cut["total"] == 2_000
        assert 10 < cut["shown"] < 2_000 and cut["partial"] is False
        assert budgets == ["ollama:qwen3.8:27b"], "the chat's model sets the budget; nothing else ran"

        # Kept: the same files and model aren't read again.
        assert _fit(client, headers, conversation, [long, short, memo]).json() == body
        assert budgets == ["ollama:qwen3.8:27b"]
        assert _fit(client, headers, conversation, [short]).json()["cuts"] == []


def test_another_chats_file_is_never_read(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        first = _conversation(client, headers)
        second = _conversation(client, headers)
        theirs = _upload(client, headers, second, "private.txt", b"private words\n")

        response = _fit(client, headers, first, [theirs])

        assert response.status_code == 404, response.text
        assert "private" not in response.text
