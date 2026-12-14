"""A screen's pictures (a storyboard's frames, a chat's thumbnails, a product's photos) are read in their own lane,
on the server as in the client: many come at once as a page opens, and they never use up the view lane a card's
read needs (a storyboard's frames left its panel's own read refused, 13 Dec)."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from row_bot.api.v1.routes import create_client_platform_app
from row_bot.api.v1.security import ClientSecurity, ProtocolError
from tests.helpers.access import person_window
from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

MEDIA = (
    "/video-projects/vid-00000001/scenes/s1/frame",
    "/conversations/missing-1/products/prod-0000000001/images/1",
    "/conversations/missing-1/artifacts/missing-1/assets/missing-1/thumbnail",
    "/buddy/packs/missing-1/media/missing-1?revision=1",
    "/conversations/missing-1/buddy/packs/missing-1/media/missing-1?revision=1",
    "/attachments/missing-1",
    "/attachments/missing-1/thumbnail",
    "/attachments/missing-1/webm",
)


def _use_up(security: ClientSecurity, current, lane: str) -> None:
    with pytest.raises(ProtocolError, match="rate_limited"):
        for _ in range(2000):
            security.rate(current, lane)


def test_a_screens_pictures_answer_while_the_view_lane_is_used_up_and_have_a_bound_of_their_own(service):
    security = ClientSecurity("fixture-instance", clock=lambda: 10)
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []},
                                     session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234),
                    raise_server_exceptions=False) as client:
        handshake, headers = bootstrap(client)
        current = security._sessions[handshake["client_session_id"]]
        _use_up(security, current, "view")
        _use_up(security, current, "query")
        answered = {path: client.get("/api/v1" + path, headers=headers).status_code for path in MEDIA}
        assert {path: status for path, status in answered.items() if status == 429} == {}
        _use_up(security, current, "media")
        refused = {path: client.get("/api/v1" + path, headers=headers).status_code for path in MEDIA}

    assert {path: status for path, status in refused.items() if status != 429} == {}
