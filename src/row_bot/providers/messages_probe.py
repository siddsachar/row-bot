"""An endpoint check spoken as Anthropic Messages.

The check of a custom endpoint is written once, as Chat Completions requests and answers (``custom``). For an endpoint
whose API format is Anthropic these turn each request into a Messages one, and its answer or stream back.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from typing import Any


def messages_request(body: dict[str, Any]) -> dict[str, Any]:
    request: dict[str, Any] = {
        "model": body["model"], "max_tokens": body["max_tokens"], "stream": body["stream"],
        "messages": [_message(message) for message in body["messages"]],
    }
    if tools := body.get("tools"):
        request["tools"] = [{"name": tool["function"]["name"], "description": tool["function"]["description"],
                             "input_schema": tool["function"]["parameters"]} for tool in tools]
        if "tool_choice" in body:
            request["tool_choice"] = {"type": body["tool_choice"]}
    return request


def _message(message: dict[str, Any]) -> dict[str, Any]:
    if message["role"] == "tool":
        return {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": message["tool_call_id"], "content": message["content"]}]}
    if calls := message.get("tool_calls"):
        return {"role": "assistant", "content": [
            {"type": "tool_use", "id": call["id"], "name": call["function"]["name"],
             "input": json.loads(call["function"]["arguments"] or "{}")} for call in calls]}
    if isinstance(message["content"], str):
        return {"role": message["role"], "content": message["content"]}
    return {"role": message["role"], "content": [_part(part) for part in message["content"]]}


def _part(part: dict[str, Any]) -> dict[str, Any]:
    if part["type"] != "image_url":
        return part
    kind, data = part["image_url"]["url"].removeprefix("data:").split(";base64,", 1)
    return {"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}}


def chat_answer(payload: Any) -> dict[str, Any]:
    """A Messages answer as the Chat Completions one the check reads."""
    blocks = payload.get("content") if isinstance(payload, dict) else None
    blocks = [block for block in blocks if isinstance(block, dict)] if isinstance(blocks, list) else []
    message: dict[str, Any] = {
        "content": "".join(str(block.get("text") or "") for block in blocks if block.get("type") == "text"),
        "tool_calls": [{"id": block.get("id"), "type": "function",
                        "function": {"name": block.get("name"), "arguments": json.dumps(block.get("input") or {})}}
                       for block in blocks if block.get("type") == "tool_use"],
    }
    return {"choices": [{"message": message}]}


def chat_stream(lines: Iterable[Any]) -> Iterator[str]:
    """A Messages stream's events as Chat Completions chunks; the events that carry no words or tool call are left out."""
    for line in lines:
        text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line or "")
        if not text.startswith("data:"):
            continue
        try:
            event = json.loads(text[5:])
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and (delta := _delta(event)):
            yield f"data: {json.dumps({'choices': [{'delta': delta}]})}"


def _delta(event: dict[str, Any]) -> dict[str, Any]:
    block, delta = event.get("content_block"), event.get("delta")
    if event.get("type") == "content_block_start" and isinstance(block, dict) and block.get("type") == "tool_use":
        return {"tool_calls": [{"index": event.get("index"), "id": block.get("id"), "type": "function",
                                "function": {"name": block.get("name")}}]}
    if event.get("type") != "content_block_delta" or not isinstance(delta, dict):
        return {}
    if delta.get("type") == "input_json_delta":
        return {"tool_calls": [{"index": event.get("index"), "function": {"arguments": delta.get("partial_json") or ""}}]}
    return {"content": delta.get("text") or "", "reasoning_content": delta.get("thinking") or ""}
