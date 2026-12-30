"""Shared tool-result protocol markers for provider transports."""

from __future__ import annotations

import json
from typing import Any


VALIDATION_RETRY_MARKER = "ROW_BOT_TOOL_VALIDATION_RETRY_REQUIRED"
# In a reply's ``additional_kwargs``: {tool call id: what is wrong with its arguments}, for a call the model finished
# but wrote as something other than a JSON object (often a quote it didn't escape). It never runs on what a parser can
# rescue of it; the model is told and writes it again.
UNREADABLE_CALLS_KEY = "row_bot_unreadable_calls"


def unclosed(text: str) -> tuple[bool, str]:
    """Where a JSON text ends: whether inside a string, and the brackets still open there, as their closers."""
    in_text = escaped = False
    closers: list[str] = []
    for char in text:
        if in_text:
            in_text = escaped or char != '"'
            escaped = char == "\\" and not escaped
        elif char == '"':
            in_text = True
        elif char in "{[":
            closers.append("}" if char == "{" else "]")
        elif char in "}]" and closers:
            closers.pop()
    return in_text, "".join(reversed(closers))


def read_arguments(text: Any) -> tuple[dict[str, Any], str]:
    """A tool call's arguments, and what is wrong with them when they can't be read ("" when they can). Some models
    leave out a call's last brackets; nothing else is guessed."""
    if not isinstance(text, str):
        return (text if isinstance(text, dict) else {}), ""
    if not text.strip():
        return {}, ""
    try:
        value = json.loads(text, strict=False)
    except json.JSONDecodeError as exc:
        in_text, closers = unclosed(text)
        if in_text or not closers:
            return {}, str(exc)
        try:
            value = json.loads(text + closers, strict=False)
        except json.JSONDecodeError:
            return {}, str(exc)
    if value is None:
        return {}, ""
    return (value, "") if isinstance(value, dict) else ({}, "not a JSON object")


def unreadable_call_result(tool_name: str, fault: str) -> str:
    return format_validation_retry_result(
        tool_name=tool_name, fields=[],
        detail=f"nothing ran, its arguments can't be read as JSON ({fault}); escape quotes inside a text")


def format_validation_retry_result(
    *,
    tool_name: str,
    detail: str,
    fields: list[str],
) -> str:
    marker = f"<!--{VALIDATION_RETRY_MARKER}-->"
    return (
        f"{marker}\n"
        f"Invalid tool call for {tool_name}: {detail}. "
        "Retry the same tool with valid JSON arguments inferred from the user request; "
        "ask only if the missing value is genuinely unknown."
    )


def tool_result_requires_validation_retry(content: Any) -> bool:
    text = str(content or "").lstrip()
    return text.startswith(f"<!--{VALIDATION_RETRY_MARKER}-->")
