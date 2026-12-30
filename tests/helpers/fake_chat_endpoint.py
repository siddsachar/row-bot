"""An OpenAI Chat Completions endpoint on loopback that answers from a script, for headless runs.

    with fake_chat_endpoint([calls(("run_command", {"command": "ls"})), text("Done.")]) as endpoint:
        ...  # --base-url endpoint.url --model fake-model
        endpoint.requests  # every chat request's JSON body, in order

Each request that carries tools (an agent's model round) takes the next reply of the script (the last one
repeats); a request without tools (a title, the stop check after a turn) gets ``side_reply``. Replies are
streamed when the request asks for a stream, a tool call's arguments in two pieces. A reply's ``reasoning`` comes
as ``reasoning_content`` (DeepSeek's form), or with ``details`` as ``reasoning`` and ``reasoning_details``
(OpenRouter's). Its ``finish`` is the finish reason it gives, "length" for a reply cut at its limit. A request carrying a field in ``refuse`` (at its top or in a message) gets HTTP 400 naming it and
is kept in ``refused``. ``GET /models`` lists the one model. Nothing leaves the machine.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODEL = "fake-model"


@dataclass(frozen=True)
class ScriptedReply:
    text: str = ""
    tool_calls: tuple[tuple[str, dict[str, Any]], ...] = ()
    usage: tuple[int, int] = (100, 10)
    reasoning: str = ""
    details: bool = False
    finish: str = ""


def text(words: str) -> ScriptedReply:
    return ScriptedReply(text=words)


def calls(*tool_calls: tuple[str, dict[str, Any]]) -> ScriptedReply:
    return ScriptedReply(tool_calls=tuple(tool_calls))


@dataclass
class FakeChatEndpoint:
    script: list[ScriptedReply]
    url: str = ""
    side_reply: str = "NO"
    requests: list[dict[str, Any]] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)
    refuse: tuple[str, ...] = ()
    refused: list[dict[str, Any]] = field(default_factory=list)

    def refused_field(self, body: dict[str, Any]) -> str:
        messages = [item for item in body.get("messages") or [] if isinstance(item, dict)]
        return next((name for name in self.refuse if name in body or any(name in item for item in messages)), "")

    def agent_requests(self) -> list[dict[str, Any]]:
        """The requests that carried the agent's tools (its rounds, not titles or checks)."""
        return [body for body in self.requests if body.get("tools")]

    def reply_to(self, body: dict[str, Any]) -> ScriptedReply:
        if not body.get("tools"):
            return text(self.side_reply)
        return self.script[min(len(self.agent_requests()) - 1, len(self.script) - 1)]


def _details(reply: ScriptedReply) -> list[dict[str, Any]]:
    return [{"type": "reasoning.text", "text": reply.reasoning, "format": "fake-v1", "index": 0}]


def _reasoning(reply: ScriptedReply) -> dict[str, Any]:
    if not reply.reasoning:
        return {}
    if reply.details:
        return {"reasoning": reply.reasoning, "reasoning_details": _details(reply)}
    return {"reasoning_content": reply.reasoning}


def _message(reply: ScriptedReply) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": reply.text or None, **_reasoning(reply)}
    if reply.tool_calls:
        message["tool_calls"] = [
            {"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
             "function": {"name": name, "arguments": json.dumps(args)}}
            for name, args in reply.tool_calls
        ]
    return message


def _finish(reply: ScriptedReply) -> str:
    return reply.finish or ("tool_calls" if reply.tool_calls else "stop")


def _usage(reply: ScriptedReply) -> dict[str, int]:
    prompt, completion = reply.usage
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}


def _handler(endpoint: FakeChatEndpoint) -> type[BaseHTTPRequestHandler]:
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return

        def _send(self, payload: object, status: int = 200) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            self._send({"object": "list", "data": [{"id": MODEL, "object": "model"}]})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            with lock:
                refused = endpoint.refused_field(body)
                if refused:
                    endpoint.refused.append(body)
            if refused:
                self._send({"error": {"message": f"Unrecognized request argument supplied: {refused}"}}, 400)
                return
            with lock:
                endpoint.requests.append(body)
                endpoint.headers.append({key.lower(): value for key, value in self.headers.items()})
                reply = endpoint.reply_to(body)
            message = _message(reply)
            if not body.get("stream"):
                self._send({"id": "chatcmpl-fake", "object": "chat.completion", "model": MODEL,
                            "choices": [{"index": 0, "message": message,
                                         "finish_reason": _finish(reply)}],
                            "usage": _usage(reply)})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            deltas: list[dict[str, Any]] = []
            if reply.reasoning:  # In two parts; a detail's type and format come with its first.
                half = len(reply.reasoning) // 2
                first, second = reply.reasoning[:half], reply.reasoning[half:]
                if reply.details:
                    deltas += [{"reasoning": first, "reasoning_details": [{**_details(reply)[0], "text": first}]},
                               {"reasoning": second, "reasoning_details": [{"index": 0, "text": second}]}]
                else:
                    deltas += [{"reasoning_content": first}, {"reasoning_content": second}]
            deltas.append({"role": "assistant", "content": reply.text or ""})
            for index, call in enumerate(message.get("tool_calls") or []):
                arguments = call["function"]["arguments"]
                half = len(arguments) // 2
                deltas.append({"tool_calls": [{"index": index, "id": call["id"], "type": "function",
                                               "function": {"name": call["function"]["name"],
                                                            "arguments": arguments[:half]}}]})
                deltas.append({"tool_calls": [{"index": index, "function": {"arguments": arguments[half:]}}]})
            chunks = [
                *({"id": "chatcmpl-fake", "object": "chat.completion.chunk", "model": MODEL,
                   "choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in deltas),
                {"id": "chatcmpl-fake", "object": "chat.completion.chunk", "model": MODEL,
                 "choices": [{"index": 0, "delta": {}, "finish_reason": _finish(reply)}]},
                {"id": "chatcmpl-fake", "object": "chat.completion.chunk", "model": MODEL, "choices": [],
                 "usage": _usage(reply)},
            ]
            for chunk in chunks:
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            self.close_connection = True

    return Handler


@contextmanager
def fake_chat_endpoint(script: Sequence[ScriptedReply]) -> Iterator[FakeChatEndpoint]:
    if not script:
        raise ValueError("a script needs at least one reply")
    endpoint = FakeChatEndpoint(script=list(script))
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(endpoint))
    server.daemon_threads = True
    endpoint.url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield endpoint
    finally:
        server.shutdown()
        server.server_close()


__all__ = ["MODEL", "FakeChatEndpoint", "ScriptedReply", "calls", "fake_chat_endpoint", "text"]
