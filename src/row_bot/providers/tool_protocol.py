"""Shared tool-result protocol markers for provider transports."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections.abc import Collection
from typing import Any


VALIDATION_RETRY_MARKER = "ROW_BOT_TOOL_VALIDATION_RETRY_REQUIRED"
# In a reply's ``additional_kwargs``: {tool call id: what is wrong with its arguments}, for a call the model finished
# but wrote as something other than a JSON object (often a quote it didn't escape). It never runs on what a parser can
# rescue of it; the model is told and writes it again.
UNREADABLE_CALLS_KEY = "row_bot_unreadable_calls"


# Row-Bot's own mark on a tool call it read out of a reply's text.
TEXT_CALL_PREFIX = "text_call_"
# Kimi's ids name the tool and count its calls, and its servers read the name back from them.
_KIMI_CALL_ID = re.compile(r"(functions\..+:)\d+")
# Mistral's models, wherever they are served, take only ids of nine letters or digits.
_MISTRAL_MODEL = re.compile(r"(?:mi|mini|magi|code|dev|pix|vox)stral|mixtral", re.IGNORECASE)


def new_call_id(like: str = "", taken: Collection[str] = ()) -> str:
    """A tool call id no other call has, in the shape of *like* where that shape says something. Nine letters or
    digits otherwise: every provider takes those."""
    kimi = _KIMI_CALL_ID.fullmatch(like)
    while True:
        if kimi:
            call_id = f"{kimi.group(1)}{secrets.randbelow(10 ** 9)}"
        else:
            call_id = (TEXT_CALL_PREFIX if like.startswith(TEXT_CALL_PREFIX) else "") + secrets.token_hex(5)[:9]
        if call_id not in taken:
            return call_id


def accepted_call_id(call_id: str, *, provider_id: str = "", model_id: str = "", anthropic: bool = False) -> str:
    """The id to send for a saved call: itself, or a short one when the model's API is known to refuse it (a chat
    begun with another provider). The same id always gives the same one, so a call and its result stay together.
    Other servers get any id as it is: some gateways keep data of their own in a long one."""
    if _MISTRAL_MODEL.search(model_id):
        accepted = re.fullmatch(r"[A-Za-z0-9]{9}", call_id)
    elif anthropic:
        accepted = re.fullmatch(r"[A-Za-z0-9_-]{1,64}", call_id)
    else:
        accepted = len(call_id) <= 40 or provider_id not in {"openai", "codex", "chatgpt_siwc"}
    return call_id if accepted else hashlib.sha256(call_id.encode("utf-8")).hexdigest()[:9]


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
