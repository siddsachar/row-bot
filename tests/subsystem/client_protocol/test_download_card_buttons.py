"""A one-time download's card names its button by what it does (Download or Install), read by its id as Home
and a phone read it; a card that says nothing of the kind keeps Approve and Deny."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

from uuid import uuid4

import pytest

from tests.subsystem.client_protocol.test_protocol_application import (  # noqa: F401
    ScriptedAgentStream,
    _client,
    _command,
    service,
)
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = [pytest.mark.subsystem, pytest.mark.slow]


def _card(service, **extra):
    fake = ScriptedAgentStream((("interrupt", [{
        "__interrupt_id": "download-interrupt", "tool": "edit_video", "label": "Download ffmpeg",
        "question": "To edit videos, Row-Bot needs a one-time 30 MB video tool download.",
        "description": "Row-Bot will download imageio-ffmpeg from PyPI. This happens once.",
        "risk_class": "medium", "args": {"download": "imageio-ffmpeg (30 MB)", "from": "pypi.org"}, **extra,
    }]),))
    service.stream_factory, service.resume_factory = fake.stream, fake.resume
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _command(client, headers, "conversation.create", {"title": "Trim"}).json()["conversation_id"]
        submitted = _command(client, headers, "conversation.submit", {
            "submission_id": str(uuid4()), "text": "Trim the clip",
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}}, target=conversation)
        handle = service.registry.get(submitted.json()["execution_id"])
        assert handle.producer_done.wait(5)
        view = client.get(f"/api/v1/approvals/{handle.approval_id}", headers=headers)
    assert view.status_code == 200, view.text
    return view.json()


def test_a_downloads_card_reaches_the_client_with_its_buttons_verb(service):
    view = _card(service, approve_verb="Download")

    assert view["approve_verb"] == "Download"
    assert view["question"] == "To edit videos, Row-Bot needs a one-time 30 MB video tool download."


@pytest.mark.parametrize("extra", [{}, {"approve_verb": "Wipe the disk"}])
def test_a_card_without_a_known_verb_keeps_approve_and_deny(service, extra):
    assert _card(service, **extra).get("approve_verb", "") == ""
