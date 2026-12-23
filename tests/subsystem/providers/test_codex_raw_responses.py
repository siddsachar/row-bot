"""A raw Responses request on the ChatGPT sign-in (5.6 W8, for watch_video's Astra loop): the caller's tools and items
go as given and every finished item comes back, of any type; the plan's rules hold whatever the caller sent; a
refusal carries its HTTP status. HTTP is answered in process."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from row_bot.providers import codex
from row_bot.providers.transports.codex_responses import CodexRequestError, responses_output

pytestmark = pytest.mark.subsystem

READ = {"type": "video_read_call", "id": "vrc_1", "call_id": "c1", "execution": "client", "start_seconds": 0,
        "end_seconds": 2, "modalities": ["frames", "audio"]}
REASONING = {"type": "reasoning", "id": "rs_1", "encrypted_content": "sealed"}


class _Client:
    def __init__(self, answer) -> None:
        self.answer, self.bodies = answer, []

    def post(self, url, **kwargs):
        self.bodies.append(json.loads(json.dumps(kwargs["json"])))
        if isinstance(self.answer, int):
            payload = {"error": {"message": "Unsupported tool type: video_read"}}
            return SimpleNamespace(status_code=self.answer, text=json.dumps(payload), json=lambda: payload,
                                   iter_lines=lambda: iter(()))
        return SimpleNamespace(status_code=200, text="", iter_lines=lambda: iter(self.answer))

    def close(self) -> None:
        pass


def _sse(*events: dict) -> list[bytes]:
    lines: list[bytes] = []
    for event in events:
        lines += [f"event: {event['type']}".encode(), f"data: {json.dumps(event)}".encode(), b""]
    return lines


@pytest.fixture(autouse=True)
def signed_in(monkeypatch):
    monkeypatch.setattr(codex, "codex_runtime_credentials",
                        lambda **_k: codex.CodexTokenSet(access_token="synthetic", account_id="account"))


def test_the_callers_items_go_and_come_back_whole_with_the_plans_rules_kept():
    client = _Client(_sse({"type": "response.created", "response": {"id": "r"}},
                          {"type": "response.output_item.done", "output_index": 0, "item": REASONING},
                          {"type": "response.output_item.done", "output_index": 1, "item": READ},
                          {"type": "response.completed", "response": {"id": "r", "usage": {"input_tokens": 7}}}))
    sent = {"model": "gpt-6.3-astra", "store": True, "stream": False, "instructions": "Watch.",
            "tools": [{"type": "video_read", "execution": "client"}],
            "input": [{"type": "video_read_call_output", "call_id": "c0", "execution": "client", "output": "ok"}]}

    got = responses_output(sent, session="watch-1", http_client=client)

    [body] = client.bodies
    assert (body["store"], body["stream"]) == (False, True)
    assert body["tools"] == sent["tools"] and body["input"] == sent["input"]
    assert got == {"output": [REASONING, READ], "usage": {"input_tokens": 7}}


def test_a_refusal_carries_its_status():
    with pytest.raises(CodexRequestError) as refused:
        responses_output({"model": "gpt-6.3-astra", "input": []}, http_client=_Client(400))

    assert refused.value.status_code == 400 and "Unsupported tool type: video_read" in str(refused.value)
