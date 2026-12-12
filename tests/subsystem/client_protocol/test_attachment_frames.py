"""A PDF preview's own frame address (Safari, 5.5.1).

A blob: frame inherits the client page's ``frame-ancestors 'none'`` and Safari then shows it
blank, so a PDF is framed from its own address. That address must let only Row-Bot's own
pages frame it, serve only a PDF, and only to the signed-in device that asked for it.
"""
from __future__ import annotations

import re
from uuid import uuid4

import pytest

from tests.subsystem.client_protocol.test_attachment_thumbnails import _conversation, _upload
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
FRAME = re.compile(r"/api/v1/attachment-frames/[0-9a-f]{32}")


def _frame(client, headers, reference: str):
    return client.post(f"/api/v1/attachments/{reference}/frame", headers=headers)


def test_a_pdf_is_framed_from_its_own_address_that_only_row_bots_pages_may_frame(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = _upload(client, headers, _conversation(client, headers), "report.pdf", PDF)

        made = _frame(client, headers, reference)
        assert made.status_code == 200, made.text
        address = made.json()["frame_url"]
        assert FRAME.fullmatch(address)

        # A frame sends no session headers: the address is the proof, and it may load again
        # (a PDF viewer asks again to save or print).
        for _ in range(2):
            shown = client.get(address)
            assert shown.status_code == 200, shown.text
            assert shown.content == PDF
            assert shown.headers["content-type"] == "application/pdf"
            assert shown.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'self'"
            assert shown.headers["content-disposition"] == "inline"
            assert shown.headers["x-content-type-options"] == "nosniff"
            assert shown.headers["cache-control"] == "no-store"
            assert shown.headers["cross-origin-resource-policy"] == "same-origin"


def test_only_a_conversations_pdf_gets_a_frame(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        # Named and typed as a PDF but HTML inside: never framed as a document.
        disguised = _upload(client, headers, conversation, "invoice.pdf", b"<html><script>parent</script></html>")
        text = _upload(client, headers, conversation, "notes.txt", b"plain words")
        for reference in (disguised, text):
            refused = _frame(client, headers, reference)
            assert refused.status_code == 422 and refused.json()["code"] == "media_type_conflict"
        missing = _frame(client, headers, f"{conversation}:{uuid4()}")
        assert missing.status_code == 404 and missing.json()["code"] == "resource_unavailable"


def test_a_frame_address_needs_the_session_to_make_and_works_only_while_fresh(service, monkeypatch):
    from row_bot.application import attachment_frames

    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = _upload(client, headers, _conversation(client, headers), "report.pdf", PDF)
        assert _frame(client, headers, reference).status_code == 200
        unsigned = client.post(f"/api/v1/attachments/{reference}/frame", headers={"Origin": "http://localhost"})
        assert unsigned.status_code in {401, 403}

        address = _frame(client, headers, reference).json()["frame_url"]
        assert client.get(f"/api/v1/attachment-frames/{'0' * 32}").status_code == 404
        assert client.get("/api/v1/attachment-frames/not-a-token").status_code == 404

        later = attachment_frames.time.monotonic() + attachment_frames.FRAME_SECONDS + 1
        monkeypatch.setattr(attachment_frames.time, "monotonic", lambda: later)
        assert client.get(address).status_code == 404


def test_another_device_cannot_load_a_frame_address(service):
    from fastapi.testclient import TestClient

    from row_bot.access.config import AccessConfig, DeploymentMode
    from row_bot.access.request_context import SessionIdentity
    from row_bot.api.v1.routes import create_client_platform_app

    who = {"identity": SessionIdentity("phone", "phone-session")}
    app = create_client_platform_app(
        service, access_config=AccessConfig(deployment_mode=DeploymentMode.SERVER),
        session_authenticator=lambda scope, provenance: who["identity"],
        choices=lambda: {"models": [], "capabilities": []})
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345)) as client:
        _, headers = bootstrap(client)
        reference = _upload(client, headers, _conversation(client, headers), "report.pdf", PDF)
        address = _frame(client, headers, reference).json()["frame_url"]
        assert client.get(address).status_code == 200

        who["identity"] = SessionIdentity("laptop", "laptop-session")
        assert client.get(address).status_code == 404
        who["identity"] = None
        assert client.get(address).status_code == 401
