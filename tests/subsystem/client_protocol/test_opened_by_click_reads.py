"""What a person's click opens in place (a cited guide, the rest of a reply, a memory, a file, a
workflow's runs…) is a view read: it never waits behind background reads, and the view lane's own
budget still caps a burst of clicks."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

import importlib.util
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from row_bot.api.v1.routes import create_client_platform_app
from row_bot.api.v1.security import ClientSecurity, ProtocolError
from tests.helpers.access import person_window
from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

ROOT = Path(__file__).resolve().parents[3]


def _generator():
    spec = importlib.util.spec_from_file_location("client_contract_generator",
                                                  ROOT / "scripts/generate_client_platform_contracts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _use_up(security: ClientSecurity, current, lane: str) -> None:
    with pytest.raises(ProtocolError, match="rate_limited"):
        for _ in range(1000):
            security.rate(current, lane)


def _required_queries(app) -> dict[str, list[str]]:
    paths = app.openapi()["paths"]
    return {path: [param["name"] for param in operations["get"].get("parameters", [])
                   if param["in"] == "query" and param.get("required")]
            for path, operations in paths.items() if "get" in operations}


def _fill(path: str) -> str:
    return re.sub(r"\{[a-z_]+\}", "missing-1", path)


def test_the_client_reads_every_click_opened_route_as_a_view():
    generator = _generator()
    view = re.compile(generator.opened_by_click_pattern()[1:-1].replace("\\/", "/"))
    gets = {path for method, path, _, _ in generator.OPERATIONS if method == "get"}

    assert set(generator.OPENED_BY_CLICK) <= gets
    assert {path for path in gets if view.match(_fill(path))} == set(generator.OPENED_BY_CLICK)
    assert all(view.match(_fill(path) + "?cursor=c1") for path in generator.OPENED_BY_CLICK)


def test_every_click_opened_route_answers_while_background_reads_wait(service):
    """Each route is still answered with the query budget used up, and is refused once its own
    view budget is: the click is never behind background reads, and clicks can't flood."""
    paths = _generator().OPENED_BY_CLICK
    security = ClientSecurity("fixture-instance", clock=lambda: 10)
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []},
                                     session_authenticator=person_window)
    required = _required_queries(app)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234),
                    raise_server_exceptions=False) as client:
        handshake, headers = bootstrap(client)
        current = security._sessions[handshake["client_session_id"]]
        _use_up(security, current, "query")
        answered, refused = {}, {}
        for path in paths:
            params = dict.fromkeys(required["/api/v1" + path], "1")
            current.buckets.pop("view", None)
            answered[path] = client.get("/api/v1" + _fill(path), params=params, headers=headers).status_code
            _use_up(security, current, "view")
            refused[path] = client.get("/api/v1" + _fill(path), params=params, headers=headers).status_code

    assert {path: status for path, status in answered.items() if status == 429} == {}
    assert {path: status for path, status in refused.items() if status != 429} == {}
