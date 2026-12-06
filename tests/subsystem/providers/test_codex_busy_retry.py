"""ChatGPT that's overloaded, or fails on its side, is asked again after a short wait, as the other providers are.

Only before any of the reply has reached the person: once text or a tool call is out, asking again would say it
twice, so the failure stands. A usage limit (429) is never asked again. HTTP is answered in process.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import HumanMessage

from row_bot.providers.transports import openai_compatible
from row_bot.providers.transports.codex_responses import ChatCodexResponses

pytestmark = pytest.mark.subsystem

OVERLOADED = {"type": "response.failed", "response": {"error": {
    "code": "server_is_overloaded",
    "message": "Our servers are currently overloaded. Please try again later."}}}
REASONING = {"type": "response.output_item.done", "output_index": 0, "item": {
    "type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "gAAAA-first-try"}}


def _sse(*events: dict) -> list[bytes]:
    lines: list[bytes] = []
    for event in events:
        lines += [f"event: {event['type']}".encode(), f"data: {json.dumps(event)}".encode(), b""]
    return lines


def _answer(text: str) -> list[bytes]:
    return _sse({"type": "response.created", "response": {"id": "resp"}},
                {"type": "response.output_text.delta", "delta": text},
                {"type": "response.completed", "response": {"id": "resp"}})


class _Client:
    """Answers each request in turn: SSE lines, or an HTTP status with ChatGPT's error."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls = 0

    def post(self, url: str, **kwargs: Any) -> Any:
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, int):
            payload = {"error": {"message": "Something went wrong on our side."}}
            return SimpleNamespace(status_code=answer, text=json.dumps(payload), json=lambda: payload,
                                   iter_lines=lambda: iter(()))
        return SimpleNamespace(status_code=200, text="", iter_lines=lambda: iter(answer))

    def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def signed_in(monkeypatch) -> list[float]:
    """A ChatGPT sign-in, and waits that are recorded rather than slept."""
    from row_bot.providers import codex

    credentials = SimpleNamespace(access_token="access", account_id="account", refresh_token="")
    monkeypatch.setattr(codex, "codex_runtime_credentials", lambda **kwargs: credentials)
    waits: list[float] = []
    monkeypatch.setattr(openai_compatible, "_wait_unless_cancelled",
                        lambda seconds, scope: waits.append(seconds) or True)
    return waits


def _model(client: _Client) -> ChatCodexResponses:
    return ChatCodexResponses(model_name="gpt-5.5", http_client=client)


def test_overloaded_mid_stream_before_any_reply_is_asked_again_and_answers_once(signed_in):
    # The stream had begun (created, a reasoning item) when ChatGPT said it was overloaded.
    client = _Client(_sse({"type": "response.created", "response": {"id": "r1"}}, REASONING, OVERLOADED),
                     _answer("The order ships Friday."))
    chunks = list(_model(client).stream([HumanMessage("When does order 1042 ship?")]))
    assert "".join(str(chunk.content) for chunk in chunks) == "The order ships Friday."
    assert client.calls == 2 and signed_in == [2.0]
    # The failed attempt's reasoning isn't replayed with the answer's.
    assert "gAAAA-first-try" not in json.dumps([chunk.additional_kwargs for chunk in chunks])


def test_a_server_error_is_asked_again_a_couple_of_times_then_the_failure_stands(signed_in):
    assert _model(_Client(503, _answer("Done."))).invoke([HumanMessage("Hi")]).content == "Done."
    client = _Client(502, 500, 503)
    with pytest.raises(RuntimeError, match="HTTP 503"):
        _model(client).invoke([HumanMessage("Hi")])
    assert client.calls == 3 and signed_in == [2.0, 2.0, 5.0]


def test_once_part_of_the_reply_is_out_the_failure_stands_rather_than_saying_it_twice(signed_in):
    client = _Client(_sse({"type": "response.output_text.delta", "delta": "The order "}, OVERLOADED),
                     _answer("never asked"))
    stream = _model(client).stream([HumanMessage("When does order 1042 ship?")])
    assert next(stream).content == "The order "
    with pytest.raises(RuntimeError, match="overloaded"):
        list(stream)
    assert client.calls == 1 and signed_in == []


def test_a_usage_limit_is_never_asked_again(signed_in):
    client = _Client(429, _answer("never asked"))
    with pytest.raises(RuntimeError, match="HTTP 429"):
        _model(client).invoke([HumanMessage("Hi")])
    assert client.calls == 1 and signed_in == []


def test_a_dropped_connection_before_any_reply_is_asked_again(signed_in):
    """T3 (Terminal-Bench, 5 Dec): a network blip ended runs that a wait would have carried through."""
    import httpx

    client = _Client(httpx.ConnectError("[Errno 101] Network is unreachable"), _answer("The order ships Friday."))
    assert _model(client).invoke([HumanMessage("When does order 1042 ship?")]).content == "The order ships Friday."
    assert client.calls == 2 and signed_in == [2.0]
