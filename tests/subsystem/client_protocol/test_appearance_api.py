"""The person's appearance is kept by the server (SB2): a new address (a sandbox's port after a restart) or another
browser shows the same look, and a new sandbox starts with it."""

from __future__ import annotations

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = [pytest.mark.subsystem]

_LOOK = {"version": 1, "appearance": "dark", "accent": "violet", "density": "comfortable",
         "reduce_transparency": False}


def test_the_appearance_saved_here_comes_with_every_new_sign_in(service, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    with _client(service) as client:
        handshake, headers = bootstrap(client)
        assert handshake["appearance"] is None, "nothing chosen here yet"

        saved = client.put("/api/v1/appearance", headers=headers, json=_LOOK)
        assert saved.status_code == 200, saved.text
        assert saved.json() == _LOOK

        again, _ = bootstrap(client)
        assert again["appearance"] == _LOOK
    # Another browser, signing in on its own, gets the same look.
    with _client(service) as other:
        elsewhere, _ = bootstrap(other)
        assert elsewhere["appearance"] == _LOOK


@pytest.mark.parametrize("change", [{"accent": "pink"}, {"version": 2}, {"density": None}])
def test_only_an_appearance_row_bot_knows_is_kept(service, tmp_path, monkeypatch, change):  # noqa: F811
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    with _client(service) as client:
        _, headers = bootstrap(client)
        refused = client.put("/api/v1/appearance", headers=headers, json={**_LOOK, **change})
        assert refused.status_code == 422, refused.text
        assert bootstrap(client)[0]["appearance"] is None
