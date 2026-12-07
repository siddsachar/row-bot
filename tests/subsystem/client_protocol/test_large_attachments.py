"""A file above the old 25 MB cap attaches and reads back like any other (U16)."""
from __future__ import annotations

import hashlib
from uuid import uuid4

import pytest

from tests.subsystem.client_protocol.test_attachment_thumbnails import _conversation
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

OLD_CAP = 25 * 1024 * 1024


def test_a_file_over_25_mb_attaches_and_reports_its_metadata(service):
    from row_bot.application.attachments import register_attachment

    data = b"order_id,region\n" + b"1,North\n" * ((OLD_CAP + 1024) // 8)
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        # The desktop picker saves the chosen file, then the window reads its metadata.
        reference = register_attachment(conversation, "sales.csv", data)["attachment_ref"]
        metadata = client.get(f"/api/v1/attachments/{reference}/metadata", headers=headers)
        # A browser sends the same file through an upload session.
        started = client.post("/api/v1/uploads/sessions", headers=headers, json={
            "conversation_id": conversation, "name": "sales.csv", "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "batch_id": str(uuid4())})
    assert metadata.status_code == 200, metadata.text
    assert metadata.json()["size_bytes"] == len(data) > OLD_CAP
    assert started.status_code == 200, started.text
    assert started.json()["size_bytes"] == len(data)


def test_a_file_row_bot_wrote_as_text_is_served_as_text_and_nothing_else_is(service):
    """X5: a sandbox's outbox file opens as text in the app; only Row-Bot's own word makes a file text, only
    for UTF-8 text, and never as a type a browser would run."""
    from row_bot.application.attachments import register_attachment

    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)

        def served(data: bytes, **kwargs: str) -> str:
            reference = register_attachment(conversation, "note.md", data, **kwargs)["attachment_ref"]
            response = client.get(f"/api/v1/attachments/{reference}", headers=headers)
            assert response.status_code == 200, response.text
            assert response.headers["content-disposition"].startswith("attachment;")
            return response.headers["content-type"].split(";")[0]

        assert served("# Orders\n\nTwo replies.\n".encode(), text_type="text/markdown") == "text/markdown"
        assert served(b"# Orders\n", mime_type="text/markdown") == "application/octet-stream"
        assert served(b"\x80\x81 not utf-8", text_type="text/markdown") == "application/octet-stream"
        assert served(b"text\x00with a nul", text_type="text/plain") == "application/octet-stream"
        assert served(b"<script>alert(1)</script>", text_type="text/html") == "application/octet-stream"
