"""Why a model stopped, read the same way from every provider's response shape (F17)."""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from row_bot.providers.tool_protocol import unclosed

# Stop reasons that mean the reply hit the output token limit.
OUTPUT_LIMIT_STOP_REASONS = frozenset({
    "length",  # Chat Completions, OpenAI-compatible routes, Ollama
    "max_tokens",  # Anthropic; Gemini's MAX_TOKENS
    "max_output_tokens",  # Responses APIs (OpenAI, Codex, xAI)
    "model_context_window_exceeded",  # Anthropic: the conversation left no more room for the reply
})


def _reason_text(value: Any) -> str:
    # Gemini reports an enum's name; an SDK object may still arrive with its .name.
    name = getattr(value, "name", None)
    if isinstance(name, str):
        value = name
    return value.strip().lower() if isinstance(value, str) else ""


def stop_reason(response_metadata: Mapping[str, Any] | None) -> str:
    """The stop reason one response (or final chunk) reports, lower-cased, or "".

    - Anthropic: ``stop_reason`` ("end_turn", "max_tokens", "tool_use").
    - Ollama: ``done_reason`` ("stop", "length").
    - Chat Completions and OpenAI-compatible routes: ``finish_reason``
      ("stop", "length", "tool_calls"); Gemini also uses ``finish_reason``,
      with enum names ("STOP", "MAX_TOKENS").
    - Responses APIs (OpenAI, Codex, xAI) give no stop reason: ``status`` is
      "incomplete" and ``incomplete_details.reason`` says why
      ("max_output_tokens", "content_filter").
    """
    if not isinstance(response_metadata, Mapping):
        return ""
    for key in ("stop_reason", "done_reason", "finish_reason"):
        reason = _reason_text(response_metadata.get(key))
        if reason:
            return reason
    if _reason_text(response_metadata.get("status")) == "incomplete":
        details = response_metadata.get("incomplete_details")
        reason = _reason_text(details.get("reason")) if isinstance(details, Mapping) else ""
        return reason or "incomplete"
    return ""


def stopped_at_output_limit(reason: str | None) -> bool:
    """Whether a stop reason (as ``stop_reason`` returns it) means the output limit cut the reply."""
    return (reason or "") in OUTPUT_LIMIT_STOP_REASONS


# Stop reasons that mean the provider's filter ended the reply: OpenAI's, Claude's, then Gemini's.
_FILTER_STOP_REASONS = frozenset({"content_filter", "refusal", "safety", "recitation", "blocklist", "prohibited_content",
                                  "spii", "image_safety"})
# And those that mean something else went wrong: a router's own, then Gemini's.
_ERROR_STOP_REASONS = frozenset({"error", "other", "language"})
# Gemini's for a tool call it could not write or read. With nothing else in the reply, the turn goes on once by itself.
MALFORMED_CALL_STOP_REASONS = frozenset({"malformed_function_call", "unexpected_tool_call"})


# What a turn's end is called when the provider's own rules ended it (the ``provider_refusal`` event's code).
WITHDRAWN = "reply_withdrawn"  # Claude's: the words go, and the turn goes to no model again.
FILTERED = "reply_filtered"  # Any other provider's filter: the words shown stay, and go to no model again.


class ReplyBrokenOff(RuntimeError):
    """A provider ended its reply before it was whole. Its words are the person's; ``code`` says whose rules did it
    (``WITHDRAWN``, ``FILTERED``), or is "" for an error."""

    def __init__(self, said: str, code: str = "") -> None:
        super().__init__(said)
        self.code = code


def _withdrawn(details: Any) -> ReplyBrokenOff:
    said = "Claude stopped this reply under its usage rules and took it back. "
    why = details.get("explanation") if isinstance(details, Mapping) else None
    if isinstance(why, str) and why.strip():
        why = " ".join(why.split())
        why = why if len(why) <= 160 else why[:159].rstrip() + "…"
        said += f"Its reason: {why}{'' if why[-1] in '.!?…' else '.'} "
    return ReplyBrokenOff(said + "You can put it differently, or choose another model. "
                          "Your next messages here go to the model without this question.", WITHDRAWN)


def broken_off(reason: str, name: str, *, model: str = "", details: Any = None) -> ReplyBrokenOff | None:
    """Why a reply that stopped for *reason* before it was whole failed, in the person's words; None when it was whole
    (or reached its limit, which has its own words). *details*: Claude's ``stop_details``.

    Anthropic asks that a refused reply is taken off the screen and its turn out of the history, or later requests keep
    being refused ("Streaming refusals"). A router can call the same refusal a content filter, so *model* tells."""
    reason = str(reason or "").strip().lower()
    if reason in _FILTER_STOP_REASONS or reason.startswith("content_filter"):
        if reason == "refusal" or "claude" in str(model or "").lower():
            return _withdrawn(details)
        return ReplyBrokenOff(f"{name} stopped this reply: its content filter cut it off. Ask another way, or try "
                              "another model.", FILTERED)
    if reason in _ERROR_STOP_REASONS or reason in MALFORMED_CALL_STOP_REASONS:
        return ReplyBrokenOff(f"{name} stopped this reply with an error and gave no reason. Try again.")
    return None


class ReplyCutOff(ConnectionError):
    """A stream ended without the event its API always ends on. Its words are those of a lost connection."""

    def __init__(self) -> None:
        super().__init__("The reply stopped early: peer closed connection without sending complete message body")


def cut_in_a_call(name: str) -> str:
    return f"{name} cut the reply off in the middle of a tool call, so nothing ran. Try again."


def is_cut_call(arguments: Any, stop_reason: str) -> bool:
    """Whether a tool call's arguments stop in the middle, in a reply that didn't finish by its own word. (In one that
    did, the model wrote them wrongly: ``tool_protocol.read_arguments``.)"""
    reason = stop_reason.strip().lower()
    if not isinstance(arguments, str) or not (reason in {"", "incomplete"} or stopped_at_output_limit(reason)):
        return False
    if not arguments.strip():  # A call without arguments; or, at the limit, one whose arguments never came.
        return stopped_at_output_limit(reason)
    try:
        json.loads(arguments, strict=False)
        return False
    except json.JSONDecodeError:
        return any(unclosed(arguments))


# In a reply's metadata: it reached its output limit in the middle of a tool call, which was left out.
CUT_CALL_KEY = "row_bot_cut_call"

# The ``row_bot_note`` of the note a request ends on after a reply that held only thinking when it reached its limit:
# a transport that sends a reasoning effort sends a lower one with that request.
THINKING_LIMIT_NOTE_KIND = "thinking_limit"
THINKING_LIMIT_MESSAGE = ("The model used its whole reply limit on thinking, so it never got to an answer. Choose less "
                          "thinking for it, or a higher reply limit if its provider allows one, then try again.")


def is_thinking_limit(text: str) -> bool:
    """Whether an error's text is ``THINKING_LIMIT_MESSAGE``, also shortened."""
    return THINKING_LIMIT_MESSAGE[:60] in str(text or "")


class ThinkingLimitError(RuntimeError):
    """The model's next try also reached its reply limit while still thinking. Its words are the person's."""

    def __init__(self) -> None:
        super().__init__(THINKING_LIMIT_MESSAGE)
