"""The page paces its own requests a little below each of the server's rate limits, so a person never meets
a 429. That holds only while both sides count a request in the same lane, so the server is asked here."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

from collections import defaultdict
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
SOME_ID = "11111111-1111-4111-8111-111111111111"
# What a click opens (a chat's outputs, the rest of a reply, a memory, Settings) and what a screen reads beside
# itself as it shows: a chat's documents and kept forgets, and Home's Knowledge row.
OPENED = ("/outputs", "/conversations/{conversation_id}/text/{message_id}", "/knowledge/entities/{entity_id}",
          "/settings/snapshot", "/conversations/{conversation_id}/documents", "/knowledge/forget-copies",
          "/knowledge/at-a-glance")


@pytest.fixture(scope="module")
def generator():
    spec = importlib.util.spec_from_file_location("client_contract_generator",
                                                  ROOT / "scripts/generate_client_platform_contracts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fill(path: str) -> str:
    return re.sub(r"\{[a-z_]+\}", SOME_ID, path)


def _required_queries(operation: dict) -> dict[str, str]:
    return {param["name"]: "1" for param in operation.get("parameters", [])
            if param["in"] == "query" and param.get("required")}


def test_the_page_paces_every_read_in_the_lane_the_server_counts(service, generator, monkeypatch):
    security = ClientSecurity("fixture-instance", clock=lambda: 10)
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []},
                                     session_authenticator=person_window)
    counted: list[str] = []

    def refuse(_session, lane: str) -> None:
        # Refused where it is counted, so no route does anything.
        counted.append(lane)
        raise ProtocolError("rate_limited", 429)

    routes: dict[str, set[str]] = defaultdict(set)
    lanes: dict[tuple[str, str], set[str]] = defaultdict(set)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234),
                    raise_server_exceptions=False) as client:
        _, headers = bootstrap(client)
        monkeypatch.setattr(security, "rate", refuse)
        for path, operations in app.openapi()["paths"].items():
            for method in {"get", "post"} & set(operations):
                route = path.removeprefix("/api/v1")
                routes[method].add(route)
                counted.clear()
                client.request(method, _fill(path), params=_required_queries(operations[method]), headers=headers,
                               json={} if method == "post" else None)
                if counted:
                    lanes[method, counted[0]].add(route)

    def paced(method: str, listed: tuple[str, ...]) -> set[str]:
        pattern = re.compile(generator.paths_pattern(listed)[1:-1].replace("\\/", "/"))
        assert all(pattern.match(_fill(path) + "?cursor=c1") for path in listed)
        return {path for path in routes[method] if pattern.match(_fill(path))}

    assert paced("get", generator.VIEW_READS) == lanes["get", "view"]
    assert paced("post", generator.VIEW_POSTS) == lanes["post", "view"]
    # The page signs in without waiting, and takes that read off its own budget.
    assert paced("post", generator.QUERY_POSTS) == lanes["post", "query"] - {"/handshake"}


def test_what_a_person_looks_at_answers_while_background_reads_wait(service):
    """A view still answers with the query budget used up, and is refused once its own budget is: a click is
    never behind background reads, and clicks can't flood."""
    security = ClientSecurity("fixture-instance", clock=lambda: 10)
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []},
                                     session_authenticator=person_window)
    spec = app.openapi()["paths"]

    def use_up(lane: str) -> None:
        with pytest.raises(ProtocolError, match="rate_limited"):
            for _ in range(1000):
                security.rate(current, lane)

    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234),
                    raise_server_exceptions=False) as client:
        handshake, headers = bootstrap(client)
        current = security._sessions[handshake["client_session_id"]]
        use_up("query")
        answered, refused = {}, {}
        for path in OPENED:
            params = _required_queries(spec["/api/v1" + path]["get"])
            current.buckets.pop("view", None)
            answered[path] = client.get("/api/v1" + _fill(path), params=params, headers=headers).status_code
            use_up("view")
            refused[path] = client.get("/api/v1" + _fill(path), params=params, headers=headers).status_code

    assert {path: status for path, status in answered.items() if status == 429} == {}
    assert {path: status for path, status in refused.items() if status != 429} == {}
