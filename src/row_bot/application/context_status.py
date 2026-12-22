"""Bounded display of the existing owner's last saved context measurement.

This view is never request authority. Exact semantic freshness would require
reconstructing history; a saved measurement is deliberately not called current.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
import json
import logging
import math
import sqlite3
from typing import Any, Literal, NotRequired, TypedDict

logger = logging.getLogger(__name__)


class ConversationTokenUsage(TypedDict):
    """What this conversation's model calls used, from the local usage ledger."""

    calls: int
    input_tokens: int
    output_tokens: int
    cache_read_percent: int | None
    cost_usd: float | None
    # Share of the newest turn request's input read from the provider's cache.
    last_cache_read_percent: int | None


class ContextBreakdown(TypedDict):
    """What fills the context after the last settled reply, in estimated tokens; counts only."""

    instructions: int
    tools: int
    skills: int
    memory: int
    conversation: int
    tool_count: int
    # The chat project's block (5.6 Projects P3); absent from snapshots saved before it.
    project: NotRequired[int]


class ContextUsageView(TypedDict):
    conversation_id: str
    state: Literal["unknown", "saved", "live", "stale"]
    freshness: Literal["unknown", "current", "stale"]
    status: Literal["ready", "compacting", "failed", "unavailable"]
    estimated_input_tokens: int | None
    usable_input_tokens: int | None
    compact_at_tokens: int | None
    native_window_tokens: int | None
    effective_limit_tokens: int | None
    last_confirmed_input_tokens: int | None
    model_ref: str | None
    scope: Literal["agent", "chat_only", "unknown"]
    capacity_state: str
    # Present once the conversation has a recorded model call.
    conversation_usage: NotRequired[ConversationTokenUsage]
    # Present on a settled measurement (a saved snapshot or the event after a reply).
    breakdown: NotRequired[ContextBreakdown]
    # True when a summary of older messages is prepared ahead (B6); absent otherwise.
    summary_ready: NotRequired[bool]


_MAX_SNAPSHOT_BYTES = 16 * 1024
_MAX_TOKENS = 2_147_483_647
_MAX_USAGE_TOKENS = 9_007_199_254_740_991
_COUNTS = (
    "estimated_input_tokens",
    "usable_input_tokens",
    "compact_at_tokens",
    "native_window_tokens",
    "effective_limit_tokens",
    "last_confirmed_input_tokens",
)
_BREAKDOWN_KEYS = ("instructions", "tools", "skills", "memory", "conversation", "tool_count")


def _breakdown(value: Any) -> ContextBreakdown | None:
    """A bounded breakdown of counts, or ``None`` when anything in it is malformed."""
    if not isinstance(value, Mapping):
        return None
    counts = {key: value.get(key) for key in _BREAKDOWN_KEYS}
    if "project" in value:
        counts["project"] = value.get("project")
    if any(type(count) is not int or not 0 <= count <= _MAX_TOKENS for count in counts.values()):
        return None
    return counts  # type: ignore[return-value]


def _with_breakdown(view: ContextUsageView, source: Mapping[str, Any]) -> ContextUsageView:
    breakdown = _breakdown(source.get("breakdown"))
    if breakdown is not None:
        view["breakdown"] = breakdown
    if source.get("summary_ready") is True and view["state"] in {"saved", "live"}:
        view["summary_ready"] = True
    return view


def _unknown(conversation_id: str) -> ContextUsageView:
    return {"conversation_id": conversation_id, "state": "unknown", "freshness": "unknown",
            "status": "unavailable", "estimated_input_tokens": None,
            "usable_input_tokens": None, "compact_at_tokens": None,
            "native_window_tokens": None, "effective_limit_tokens": None,
            "last_confirmed_input_tokens": None, "model_ref": None,
            "scope": "unknown", "capacity_state": "unavailable"}


def _conversation_usage(conversation_id: str) -> ConversationTokenUsage | None:
    """Bounded ledger totals for the meter; counts only, never content."""
    try:
        from row_bot.providers.usage_ledger import conversation_usage

        totals = conversation_usage(conversation_id)
    except Exception:
        logger.debug("Conversation usage unavailable", exc_info=True)
        return None
    if not totals:
        return None
    counts = [totals.get(key) for key in ("calls", "input_tokens", "output_tokens")]
    if any(type(value) is not int or not 0 <= value <= _MAX_USAGE_TOKENS for value in counts):
        return None
    percent = totals.get("cache_read_percent")
    if percent is not None and (type(percent) is not int or not 0 <= percent <= 100):
        percent = None
    last_percent = totals.get("last_cache_read_percent")
    if last_percent is not None and (type(last_percent) is not int or not 0 <= last_percent <= 100):
        last_percent = None
    cost = totals.get("cost")
    if cost is not None and (not isinstance(cost, float) or not math.isfinite(cost) or cost < 0):
        cost = None
    return {"calls": counts[0], "input_tokens": counts[1], "output_tokens": counts[2],
            "cache_read_percent": percent, "cost_usd": cost, "last_cache_read_percent": last_percent}


def _with_conversation_usage(view: ContextUsageView) -> ContextUsageView:
    usage = _conversation_usage(view["conversation_id"])
    if usage is not None:
        view["conversation_usage"] = usage
    return view


def project_live_usage(
    conversation_id: str, payload: Any, event_type: str
) -> ContextUsageView:
    """Project one transient context event without private fingerprints."""
    view = _project_live_usage(conversation_id, payload, event_type)
    return view if view["state"] == "unknown" else _with_conversation_usage(view)


def _project_live_usage(
    conversation_id: str, payload: Any, event_type: str
) -> ContextUsageView:

    unknown = _unknown(conversation_id)
    if not isinstance(payload, Mapping):
        return unknown
    counts: dict[str, int | None] = {}
    for key in _COUNTS:
        value = payload.get(key)
        if value is not None and (type(value) is not int or not 0 <= value <= _MAX_TOKENS):
            return unknown
        counts[key] = value
    model_ref = payload.get("model_ref")
    if not isinstance(model_ref, str) or not model_ref or len(model_ref) > 256:
        return unknown
    scope = payload.get("mode")
    if scope not in {"agent", "chat_only"}:
        scope = "unknown"
    status = {
        "compaction_started": "compacting",
        "compaction_failed": "failed",
    }.get(event_type, "ready")
    if str(payload.get("status") or "") == "unavailable":
        status = "unavailable"
    capacity_state = str(payload.get("capacity_state") or "unavailable")[:64]
    return _with_breakdown({
        "conversation_id": conversation_id,
        "state": "live",
        "freshness": "current",
        "status": status,
        "model_ref": model_ref,
        "scope": scope,
        "capacity_state": capacity_state,
        **counts,
    }, payload)


def read_usage(service: Any, conversation_id: str, controls: Mapping[str, Any]) -> ContextUsageView:
    """Read bounded saved metadata and conservatively flag known stale identity.

    A `saved` result describes the last settled measurement, not a fresh count
    of the current composer or tool configuration. No content or fingerprints
    leave this projection, and no provider/capacity discovery is performed.
    """
    _assert_readable(conversation_id)
    try:
        view = _read_saved(service, conversation_id, controls)
        if view["state"] != "unknown":
            view = _with_conversation_usage(view)
    finally:
        _assert_readable(conversation_id)
    return view


def _assert_readable(conversation_id: str) -> None:
    from row_bot import threads
    from row_bot.runtime import admissions
    from row_bot.application.client_platform import ClientPlatformError
    if admissions.deletion_state(conversation_id) != "active":
        raise ClientPlatformError("conversation_deleting")
    threads._ensure_thread_db()
    # service._metadata loads every metadata field, including the potentially
    # malformed context blob. Existence and lifecycle checks need no content.
    with closing(sqlite3.connect(threads.DB_PATH)) as connection:
        if not connection.execute("SELECT 1 FROM thread_meta WHERE thread_id=?", (conversation_id,)).fetchone():
            raise ClientPlatformError("not_found")


def _read_saved(service: Any, conversation_id: str, controls: Mapping[str, Any]) -> ContextUsageView:
    from row_bot import threads
    from row_bot.application.client_platform import ClientPlatformError

    threads._ensure_thread_db()
    with closing(sqlite3.connect(threads.DB_PATH)) as connection:
        row = connection.execute(
            "SELECT CASE WHEN length(CAST(context_usage_json AS BLOB)) <= ? "
            "THEN context_usage_json ELSE '' END FROM thread_meta WHERE thread_id=?",
            (_MAX_SNAPSHOT_BYTES, conversation_id),
        ).fetchone()
    if row is None:
        raise ClientPlatformError("not_found")
    unknown = _unknown(conversation_id)
    if not row[0]:
        return unknown
    try:
        usage = json.loads(row[0])
    except (ValueError, TypeError, RecursionError):
        return unknown
    if (not isinstance(usage, dict) or type(usage.get("schema_version")) is not int
            or usage["schema_version"] != threads.CONTEXT_USAGE_SCHEMA_VERSION
            or usage.get("snapshot_kind") != "settled"
            or not isinstance(usage.get("mode"), str)
            or usage.get("mode") not in {"agent", "chat_only"}):
        return unknown
    digest = usage.get("checkpoint_message_digest")
    if not isinstance(digest, str) or len(digest) != 64:
        return unknown
    model_ref = usage.get("model_ref")
    if (not isinstance(model_ref, str) or not model_ref or len(model_ref) > 256
            or any(ord(character) < 32 for character in model_ref)):
        return unknown
    counts = {key: usage.get(key) for key in _COUNTS}
    if counts["estimated_input_tokens"] is None or any(
            value is not None and (type(value) is not int or not 0 <= value <= _MAX_TOKENS)
            for value in counts.values()):
        return unknown
    selected = controls.get("model_selection") or {}
    expected_model = selected.get("model_ref") if isinstance(selected, Mapping) else None
    saved_revision = usage.get("checkpoint_revision")
    if saved_revision is not None and (not isinstance(saved_revision, str) or len(saved_revision) > 256):
        return unknown
    # The existing helper uses a checkpoint-ID-only SQLite query when cursor
    # exists. Never fall back to its get_tuple path on another saver backend.
    latest_revision = ""
    if callable(getattr(threads.checkpointer, "cursor", None)):
        try:
            latest_revision = threads.get_latest_checkpoint_revision(conversation_id)
        except (sqlite3.Error, OSError, ValueError):
            latest_revision = ""
    stale = (not latest_revision or saved_revision != latest_revision
             or model_ref != expected_model or usage["mode"] != controls.get("runtime_mode")
             or bool(service.registry.active(conversation_id)))
    status = str(usage.get("status") or "ready")
    if status not in {"ready", "compacting", "failed", "unavailable"}:
        status = "unavailable"
    capacity_state = str(usage.get("capacity_state") or "unavailable")
    if len(capacity_state) > 64 or any(ord(character) < 32 for character in capacity_state):
        return unknown
    return _with_breakdown({"conversation_id": conversation_id, "state": "stale" if stale else "saved",
                            "freshness": "stale" if stale else "current", "status": status,
                            "model_ref": model_ref, "scope": usage["mode"],
                            "capacity_state": capacity_state, **counts}, usage)
