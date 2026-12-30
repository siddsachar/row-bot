"""Pending user inputs in the existing checkpoint owner; content-free admissions.

The private checkpoint namespace stages unsent Humans only. Dispatch transfers
the same identity into the canonical conversation as a turn of its own. A
message sent while a turn runs is read by that turn at its next step instead
(``waiting_for`` and ``take``, 5.3.1), as the person's own words; only one the turn never reached
is sent as the next turn.
"""
from __future__ import annotations

import base64
import copy
import json
import logging
import os
import uuid
from dataclasses import asdict, dataclass
from pathlib import PurePath
from typing import Any, Literal
from collections.abc import Sequence

from row_bot.runtime import admissions

logger = logging.getLogger(__name__)
_NAMESPACE = "client_queue"
_MAX_PENDING = 256
_MAX_BYTES = 4 * 1024 * 1024
_MAX_TEXT = 64 * 1024
_PAGE_BYTES = 240 * 1024  # Leave room for the typed response envelope.


@dataclass(frozen=True)
class QueueChange:
    folder: str
    part: Literal["folder", "leads_to", "repository", "runs", "network", "image", "environment", "trusted", "level"]
    before: str  # "" for a place: it couldn't be found then.
    now: str  # "" for a place: another one that would read the same.


@dataclass(frozen=True)
class QueueStopped:
    """Why a waiting message can't go as it was written (U113)."""
    reason: Literal["another", "deleted", "missing", "unknown", "untrusted", "changed"]
    kind: Literal["workspace", "artifact"]
    changes: tuple[QueueChange, ...] = ()
    # What the person sends for by pressing Send now on it, exactly as listed here. "": it can't be sent.
    shown: str = ""


@dataclass(frozen=True)
class ClientQueueItem:
    id: str
    submission_id: str
    generation_id: str
    text: str
    revision: str
    # "steered": the running turn read it at a step (5.3.1); listed until that turn ends.
    state: Literal["queued", "dispatching", "consumed", "cancelled", "paused", "steered"]
    editable: bool
    removable: bool
    attachments: tuple[dict[str, Any], ...] = ()  # The files sent with it.
    stopped: QueueStopped | None = None


@dataclass(frozen=True)
class ClientQueueView:
    conversation_id: str
    generation_id: str
    items: tuple[ClientQueueItem, ...]
    next_cursor: str | None = None
    has_more: bool = False


def _staged(conversation_id: str) -> tuple[Any, dict]:
    from row_bot import threads
    saved = threads.checkpointer.get_tuple({"configurable": {
        "thread_id": conversation_id, "checkpoint_ns": _NAMESPACE}})
    values = copy.deepcopy(saved.checkpoint.get("channel_values", {})) if saved else {}
    return saved, values


def _save(conversation_id: str, saved: Any, values: dict) -> str:
    from langgraph.checkpoint.base import empty_checkpoint
    from row_bot import threads
    if threads._thread_write_blocked(conversation_id):
        raise admissions.AdmissionError("conversation_deleting")
    measured = {**values, "messages": [message.model_dump(mode="json") for message in values.get("messages", [])]}
    if len(json.dumps(measured, ensure_ascii=False).encode()) > _MAX_BYTES:
        raise admissions.AdmissionError("queue_capacity")
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = values
    versions = dict(saved.checkpoint.get("channel_versions", {})) if saved else {}
    for key in values:
        versions[key] = threads.checkpointer.get_next_version(versions.get(key), None)
    checkpoint["channel_versions"] = versions
    config = saved.config if saved else {"configurable": {"thread_id": conversation_id, "checkpoint_ns": _NAMESPACE}}
    written = threads.checkpointer.put(config, checkpoint, {"source": "update", "step": -1}, versions)
    if str(written["configurable"].get("checkpoint_id")) != str(checkpoint["id"]):
        raise admissions.AdmissionError("checkpoint_unavailable")
    return str(checkpoint["id"])


def freeze_context(config: dict, bindings: tuple, targets: list | None, places: dict[str, dict] | None = None) -> dict:
    """``places``: where the bindings were found to write already, not to look a second time."""
    from row_bot.conversation_resources import describe, write_place
    return {
        "configurable": {key: copy.deepcopy(config.get("configurable", {}).get(key)) for key in (
            "model_override", "approval_mode", "approval_turn", "level_limit", "agent_profile_id", "runtime_mode", "runtime_surface",
            "agent_profile_snapshot", "agent_profile_frozen", "tool_allowlist", "reasoning_snapshot",
            "app_scope", "voice_mode", "voice_still") if key in config.get("configurable", {})},
        "bindings": [asdict(binding) for binding in bindings],
        "resource_revisions": {binding.binding_id: describe(binding).resource_revision for binding in bindings},
        "write_places": {binding.binding_id: places[binding.binding_id] if places and binding.binding_id in places
                         else write_place(binding) for binding in bindings},
        "write_targets": copy.deepcopy(targets),
    }


_REASONS = ("another", "deleted", "missing", "unknown", "untrusted", "changed")  # The one that weighs most first.
STOPPED_CODES = {"another": "resource_binding_revoked", "deleted": "resource_unavailable",
                 "unknown": "resource_revision_conflict"}


def held_back(conversation_id: str, context: dict, *, waited: bool = True) -> tuple[QueueStopped | None, dict]:
    """Why a message written with ``context`` can't go now, and where its attachments write now.

    A design or code folder whose content moved on, by Row-Bot's own turn or by the person, is the one they mean:
    its tools read it as it is. One that is gone or another one, or that writes somewhere else or with other
    permissions, holds the message back. One that can't be found right now is never the same after a wait.
    """
    from row_bot.conversation_resources import ResourceBinding, describe, list_bindings, same_place, write_place
    here = list_bindings(conversation_id).bindings
    places: dict[str, dict] = {}
    found: list[tuple[str, str]] = []
    changes: list[QueueChange] = []
    for binding in (ResourceBinding(**value) for value in context["bindings"]):
        if binding not in here:
            found.append(("another", binding.kind))
            continue
        now = describe(binding)
        if not now.available:
            found.append(("deleted", binding.kind))
            continue
        place = places[binding.binding_id] = write_place(binding)
        if not place:
            continue
        if place["leads_to"] is None and waited:
            found.append(("missing", binding.kind))
        elif "write_places" not in context:  # Kept by a Row-Bot that knew only the version.
            if now.resource_revision != context["resource_revisions"].get(binding.binding_id):
                found.append(("unknown", binding.kind))
        elif not same_place(before := context["write_places"].get(binding.binding_id) or {}, place, waited=waited):
            found.append(("changed" if place["trusted"] else "untrusted", binding.kind))
            changes += _changes(now.title, before, place)
    if not found:
        return None, places
    reason, kind = min(found, key=lambda item: _REASONS.index(item[0]))
    shown = admissions.keyed_digest({"places": places}, read_only=True) if reason == "changed" else ""
    return QueueStopped(reason, kind, tuple(changes), shown), places


def _changes(folder: str, before: dict, now: dict) -> list[QueueChange]:
    """What differs, as the person reads it. Every part that differs is told, or the message wouldn't stop for it."""
    told: list[QueueChange] = []

    def tell(part: Any, was: Any, is_now: Any) -> None:
        told.append(QueueChange(folder, part, str(was)[:512], str(is_now)[:512]))

    plain = all(os.path.normcase(str(place.get("leads_to"))) == os.path.normcase(os.path.abspath(str(place.get("path"))))
                for place in (before, now))
    if before.get("path") != now["path"]:
        tell("folder", *_two_places(before.get("path"), now["path"]))
    if before.get("leads_to") != now["leads_to"] and not (told and plain):
        tell("leads_to", *_two_places(before.get("leads_to"), now["leads_to"]))
    for part, key in (("repository", "repo_url"), ("runs", "execution_mode"), ("network", "sandbox_network"),
                      ("image", "sandbox_image"), ("environment", "sandbox_env_allowlist"), ("trusted", "trusted"),
                      ("level", "approval_mode")):
        if before.get(key) != now[key]:
            was, is_now = before.get(key), now[key]
            if key == "sandbox_env_allowlist":
                was, is_now = ", ".join(was or ()), ", ".join(is_now)
            elif key == "trusted":
                was, is_now = "yes" if was else "no", "yes" if is_now else "no"
            tell(part, was or "", is_now)
    return told


def _two_places(before: Any, now: Any) -> tuple[str, str]:
    """Two places as short as still tells them apart: a page never gets a whole path it doesn't need."""
    def short(value: Any, depth: int) -> str:
        path = PurePath(str(value))
        parts = path.parts[1:] if path.anchor else path.parts
        return str(path) if len(parts) <= depth else os.sep.join([path.anchor.rstrip(os.sep) + os.sep + "…",
                                                                  *parts[-depth:]])

    if before is None:
        return "", short(now, 1)
    for depth in range(1, 5):
        if short(before, depth) != short(now, depth):
            return short(before, depth), short(now, depth)
    return short(before, 1), ""


def remember_context(conversation_id: str, generation_id: str, config: dict, frozen: dict | None = None) -> None:
    from row_bot import threads
    from row_bot.conversation_resources import list_bindings
    frozen = frozen if frozen is not None else freeze_context(config, list_bindings(conversation_id).bindings, None)
    with threads.checkpoint_mutation(conversation_id):
        saved, values = _staged(conversation_id)
        values["accepted_context"] = {**copy.deepcopy(frozen), "generation_id": generation_id}
        _save(conversation_id, saved, values)


def found_place(conversation_id: str, generation_id: str, binding_id: str, place: dict) -> None:
    """The running turn's folder was found only now: what is written behind it from here on waits on that place."""
    from row_bot import threads
    with threads.checkpoint_mutation(conversation_id):
        saved, values = _staged(conversation_id)
        context = values.get("accepted_context") or {}
        if context.get("generation_id") != generation_id:
            return
        values["accepted_context"] = {**context, "write_places": {**(context.get("write_places") or {}), binding_id: place}}
        _save(conversation_id, saved, values)


def _publish(conversation_id: str, generation_id: str, ids: list[str], service: Any = None) -> None:
    from row_bot.projection.conversation import conversation_projection
    projection = service.projection if service is not None else conversation_projection
    for offset in range(0, len(ids), 256):
        try:
            projection.publish(conversation_id, "queue.changed", {
                "generation_id": generation_id, "submission_ids": ids[offset:offset + 256]})
        except Exception:
            logger.debug("Queue observer unavailable; durable queue remains readable", exc_info=True)


def _text(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 16000 or len(value.encode()) > _MAX_TEXT:
        raise admissions.AdmissionError("invalid_queue_text")
    return value


def _kept_out_ids(message: Any) -> tuple[str, ...]:
    """What V17 already removed from a queued message: its providers' ids (and the sign-in code's mark)."""
    items = (message.additional_kwargs.get("row_bot_ui") or {}).get("kept_out") or []
    return tuple(str(item.get("provider_id") or "") for item in items if isinstance(item, dict))


def _files(message: Any) -> list[dict[str, Any]]:
    """The files sent with a queued message, as the chat shows them."""
    return list(message.additional_kwargs.get("platform_attachments") or [])


def waiting_files(conversation_id: str) -> set[str]:
    """The files sent with this chat's messages that still wait their turn."""
    from row_bot.runtime import admissions
    with admissions.transaction() as conn:
        waiting = {row["submission_id"] for row in conn.execute(
            "SELECT submission_id FROM generation_passes WHERE conversation_id=? AND state='queued'",
            (conversation_id,))}
    if not waiting:
        return set()
    messages = _staged(conversation_id)[1].get("messages", [])
    return {str(item["attachment_ref"]) for message in messages if str(message.id) in waiting
            for item in _files(message)}


def enqueue(service: Any, conversation_id: str, submission_id: str, text: str, *, command_id: str = "",
            files: Sequence[dict[str, Any]] = ()) -> dict:
    from langchain_core.messages import HumanMessage
    from row_bot import threads
    from row_bot.pasted_keys import kept_out, scrub
    cleaned = scrub(_text(text))  # V17: a key or sign-in code never waits in the queue either
    text = cleaned.text
    if not submission_id or len(submission_id) > 128:
        raise admissions.AdmissionError("invalid_submission_id")
    active = next((handle for handle in service.registry.active(conversation_id)
                   if handle.domain == "conversation"), None)
    if active is None or active.cancel_scope.is_cancelled():
        raise admissions.AdmissionError("generation_not_steerable")
    with threads.checkpoint_mutation(conversation_id):
        saved, values = _staged(conversation_id)
        context = values.get("accepted_context") or {}
        if context.get("generation_id") != active.generation_id:
            raise admissions.AdmissionError("generation_not_steerable")
        messages = list(values.get("messages", []))
        with admissions.transaction() as conn:
            lifecycle = conn.execute("SELECT state,next_sequence FROM conversation_lifecycle WHERE conversation_id=?", (conversation_id,)).fetchone()
            if not lifecycle or lifecycle["state"] != "active":
                raise admissions.AdmissionError("conversation_deleting")
            if conn.execute("SELECT 1 FROM generation_passes WHERE submission_id=?", (submission_id,)).fetchone():
                raise admissions.AdmissionError("idempotency_mismatch")
            count = conn.execute("SELECT COUNT(*) FROM generation_passes WHERE conversation_id=? AND queue_state IN ('preparing','queued','paused','dispatching')", (conversation_id,)).fetchone()[0]
            if count >= _MAX_PENDING:
                raise admissions.AdmissionError("queue_capacity")
            sequence = int(lifecycle["next_sequence"]) + 1
            pass_id, generation_id = str(uuid.uuid4()), str(uuid.uuid4())
            conn.execute("UPDATE conversation_lifecycle SET next_sequence=? WHERE conversation_id=?", (sequence, conversation_id))
            conn.execute("INSERT INTO generation_passes(pass_id,conversation_id,submission_id,generation_id,admission_sequence,state,command_id,queue_state,queue_source_generation_id,queue_epoch) VALUES(?,?,?,?,?,'queue_preparing',?,'preparing',?,?)",
                         (pass_id, conversation_id, submission_id, generation_id, sequence, command_id, active.generation_id, service.server_epoch))
        messages.append(HumanMessage(content=text, id=submission_id, additional_kwargs={
            "client_queue": {"revision": 0, "context": context},
            **({"platform_attachments": [dict(item) for item in files]} if files else {}),
            **({"row_bot_ui": {"kept_out": kept_out(cleaned.removed)}} if cleaned.removed else {})}))
        try:
            revision = _save(conversation_id, saved, {**values, "messages": messages})
            with admissions.transaction() as conn:
                changed = conn.execute("UPDATE generation_passes SET state='queued',queue_state='queued',queue_checkpoint_revision=? WHERE pass_id=? AND state='queue_preparing' AND EXISTS(SELECT 1 FROM conversation_lifecycle WHERE conversation_id=? AND state='active')", (revision, pass_id, conversation_id)).rowcount
                if changed != 1:
                    raise admissions.AdmissionError("conversation_deleting")
        except Exception:
            with admissions.transaction() as conn:
                conn.execute("UPDATE generation_passes SET state='cancelled',queue_state='cancelled' WHERE pass_id=? AND state='queue_preparing'", (pass_id,))
            raise
    _publish(conversation_id, active.generation_id, [submission_id], service)
    return {"conversation_id": conversation_id, "submission_id": submission_id,
            "generation_id": generation_id, "pass_id": pass_id, "status": "accepted"}


def _row(conversation_id: str, submission_id: str) -> dict:
    with admissions.transaction() as conn:
        row = conn.execute("SELECT * FROM generation_passes WHERE conversation_id=? AND submission_id=? AND queue_state!=''", (conversation_id, submission_id)).fetchone()
    if row is None:
        raise admissions.AdmissionError("not_found")
    return dict(row)


def _editable(row: dict) -> bool:
    return row["state"] == "queued" and row["queue_state"] in {"queued", "paused"}


def change(service: Any, conversation_id: str, submission_id: str, expected_revision: str, *, text: str | None = None, remove: bool = False) -> dict:
    from row_bot import threads
    with threads.checkpoint_mutation(conversation_id):
        row = _row(conversation_id, submission_id)
        if str(row["queue_revision"]) != str(expected_revision) or not _editable(row):
            raise admissions.AdmissionError("queue_revision_conflict", str(row["queue_revision"]))
        if admissions.deletion_state(conversation_id) != "active":
            raise admissions.AdmissionError("conversation_deleting")
        saved, values = _staged(conversation_id)
        messages = list(values.get("messages", []))
        match = next((message for message in messages if message.id == submission_id), None)
        if match is None:
            raise admissions.AdmissionError("queue_content_unavailable")
        if int(match.additional_kwargs["client_queue"]["revision"]) > int(row["queue_revision"]):
            raise admissions.AdmissionError("queue_revision_conflict", str(match.additional_kwargs["client_queue"]["revision"]))
        next_revision = int(row["queue_revision"]) + 1
        if remove:
            messages = [message for message in messages if message.id != submission_id]
        else:
            from row_bot.pasted_keys import kept_out, scrub
            cleaned = scrub(_text(text))
            removed = (*_kept_out_ids(match), *cleaned.removed)
            replacement = match.model_copy(update={"content": cleaned.text, "additional_kwargs": {
                "client_queue": {**match.additional_kwargs["client_queue"], "revision": next_revision},
                **({"platform_attachments": _files(match)} if _files(match) else {}),
                **({"row_bot_ui": {"kept_out": kept_out(removed)}} if removed else {})}})
            messages = [replacement if message.id == submission_id else message for message in messages]
        checkpoint_revision = _save(conversation_id, saved, {**values, "messages": messages})
        with admissions.transaction() as conn:
            changed = conn.execute("UPDATE generation_passes SET queue_revision=?,queue_checkpoint_revision=?,queue_state=?,state=? WHERE pass_id=? AND queue_revision=? AND state='queued'",
                (next_revision, checkpoint_revision, "cancelled" if remove else row["queue_state"], "cancelled" if remove else "queued", row["pass_id"], int(expected_revision))).rowcount
            if changed != 1:
                raise admissions.AdmissionError("queue_revision_conflict")
    _publish(conversation_id, row["queue_source_generation_id"], [submission_id], service)
    return {"conversation_id": conversation_id, "submission_id": submission_id,
            "revision": str(next_revision), "status": "completed"}


def read_queue(service: Any, conversation_id: str, *, generation_id: str = "", cursor: str | None = None, limit: int = 100,
               waiting: bool = False) -> ClientQueueView:
    """Read queued inputs in admission order.

    ``waiting`` lists only inputs that have not been sent or discarded yet, so
    one page (at most ``_MAX_PENDING``) always holds all of them; without it the
    full history pages through consumed and cancelled inputs as well.
    """
    service._metadata(conversation_id)
    if type(limit) is not int or not 1 <= limit <= 256:
        raise admissions.AdmissionError("invalid_queue_page")
    after = 0
    if cursor:
        try:
            if len(cursor) > 2048:
                raise ValueError
            thread, after = json.loads(base64.urlsafe_b64decode(cursor))
            if thread != conversation_id or type(after) is not int or after < 0:
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise admissions.AdmissionError("invalid_queue_cursor") from exc
    with admissions.reading() as conn:
        states = "queue_state IN ('preparing','queued','paused','dispatching')" if waiting else "queue_state!=''"
        rows = [dict(row) for row in conn.execute(
            f"SELECT * FROM generation_passes WHERE conversation_id=? AND {states} AND admission_sequence>? "
            "ORDER BY admission_sequence LIMIT ?",
            (conversation_id, after, limit + 1))]
    _, values = _staged(conversation_id)
    messages = {str(message.id): str(message.content) for message in values.get("messages", [])}
    contexts = {str(message.id): (message.additional_kwargs.get("client_queue") or {}).get("context")
                for message in values.get("messages", [])}
    files = {str(message.id): _files(message) for message in values.get("messages", [])}
    missing = {row["submission_id"] for row in rows[:limit] if row["submission_id"] not in messages and row["queue_state"] != "cancelled"}
    if missing:
        from row_bot.runtime.checkpoint_reader import open_checkpoint
        with open_checkpoint(conversation_id) as reader:
            if reader:
                for _, record in reader.records():
                    if record["message_id"] in missing:
                        position = record.get("content_position")
                        if position is not None and reader.node(position).kind == "str":
                            messages[record["message_id"]] = reader.text(position, maximum=_MAX_TEXT)
    items = []
    page_bytes = 0
    for row in rows[:limit]:
        state = row["queue_state"]
        if state == "preparing" or (state == "queued" and row["queue_epoch"] != service.server_epoch):
            state = "paused"
        can_edit = _editable(row)
        item = ClientQueueItem(row["submission_id"], row["submission_id"], row["generation_id"],
            messages.get(row["submission_id"], ""), str(row["queue_revision"]), state, can_edit, can_edit,
            tuple(files.get(row["submission_id"], ())),
            _why_stopped(conversation_id, contexts.get(row["submission_id"])) if can_edit and state == "paused" else None)
        size = len(json.dumps(asdict(item), ensure_ascii=True).encode()) + 1
        if items and page_bytes + size > _PAGE_BYTES:
            break
        items.append(item)
        page_bytes += size
    has_more = len(rows) > len(items)
    next_cursor = base64.urlsafe_b64encode(json.dumps([conversation_id, rows[len(items) - 1]["admission_sequence"]]).encode()).decode() if has_more else None
    return ClientQueueView(conversation_id, generation_id, tuple(items), next_cursor, has_more)


def _why_stopped(conversation_id: str, context: dict | None) -> QueueStopped | None:
    try:
        return held_back(conversation_id, context)[0] if context else None
    except Exception:
        # The message stays listed; Send now compares again before anything runs.
        logger.warning("Whether a waiting message of %s can still go is unknown", conversation_id, exc_info=True)
        return None


def pause_pending(service: Any, conversation_id: str) -> None:
    from row_bot import threads
    with threads.checkpoint_mutation(conversation_id), admissions.transaction() as conn:
        rows = list(conn.execute("SELECT submission_id,queue_source_generation_id FROM generation_passes WHERE conversation_id=? AND queue_state IN ('queued','dispatching')", (conversation_id,)))
        conn.execute("UPDATE generation_passes SET queue_state='paused',queue_revision=queue_revision+1 WHERE conversation_id=? AND queue_state IN ('queued','dispatching')", (conversation_id,))
    if rows:
        _publish(conversation_id, str(rows[0]["queue_source_generation_id"]), [str(row["submission_id"]) for row in rows], service)


def _put_back(row: dict) -> None:
    """A message whose turn never began waits again, to send, edit or discard, when the chat was read and
    doesn't hold it. A chat that can't be read decides nothing: the next start looks again. The caller holds
    the conversation's checkpoint lock."""
    from row_bot import threads
    try:
        saved = threads.checkpointer.get_tuple({"configurable": {"thread_id": row["conversation_id"], "checkpoint_ns": ""}})
    except Exception:
        logger.warning("Whether a waiting message reached %s could not be read", row["conversation_id"], exc_info=True)
        return
    messages = saved.checkpoint.get("channel_values", {}).get("messages", []) if saved else []
    if any(str(getattr(message, "id", "")) == row["submission_id"] for message in messages):
        return
    with admissions.transaction() as conn:
        conn.execute("UPDATE generation_passes SET state='queued' WHERE pass_id=? AND state='admitting'", (row["pass_id"],))


def dispatch(service: Any, conversation_id: str, *, submission_id: str = "", expected_revision: str | None = None, automatic: bool = False, shown: str = "") -> dict | None:
    """Send the first waiting message. ``shown``: the person pressed Send now on it, seeing that what it may write to
    changed (``QueueStopped.shown``); it goes for exactly that, never by itself (``automatic``)."""
    from row_bot import threads
    if service.registry.active(conversation_id):
        if automatic:
            return None
        raise admissions.AdmissionError("generation_active")
    with threads.checkpoint_mutation(conversation_id):
        with admissions.transaction() as conn:
            row = conn.execute("SELECT * FROM generation_passes WHERE conversation_id=? AND state IN ('queued','queue_preparing') ORDER BY admission_sequence LIMIT 1", (conversation_id,)).fetchone()
        if row is None:
            if automatic:
                return None
            raise admissions.AdmissionError("queue_requires_resume")
        row = dict(row)
        if automatic and (row["queue_epoch"] != service.server_epoch or row["queue_state"] != "queued"):
            return None
        if not automatic and (row["submission_id"] != submission_id or str(row["queue_revision"]) != str(expected_revision) or not _editable(row)):
            raise admissions.AdmissionError("queue_revision_conflict", str(row["queue_revision"]))
        _, values = _staged(conversation_id)
        message = next((item for item in values.get("messages", []) if item.id == row["submission_id"]), None)
        if message is None:
            raise admissions.AdmissionError("queue_content_unavailable")
        context = copy.deepcopy(message.additional_kwargs["client_queue"]["context"])
        with admissions.transaction() as conn:
            if conn.execute("SELECT 1 FROM approval_requests WHERE source_thread_id=? AND resume_kind='conversation' AND status='pending'", (conversation_id,)).fetchone():
                raise admissions.AdmissionError("approval_required")
            conn.execute("UPDATE generation_passes SET queue_state='dispatching',queue_revision=queue_revision+1,queue_epoch=? WHERE pass_id=? AND state='queued' AND queue_revision=?", (service.server_epoch, row["pass_id"], row["queue_revision"]))
        try:
            result = service._start(conversation_id, {"submission_id": row["submission_id"], "text": str(message.content),
                                                      "attachment_refs": [item["attachment_ref"] for item in _files(message)]},
                                    resume=False, command_id=row["command_id"], queue_record=row, frozen_context=context,
                                    kept_out=_kept_out_ids(message), accepted="" if automatic else shown)
        except Exception:
            _put_back(row)
            pause_pending(service, conversation_id)
            raise
    _publish(conversation_id, row["queue_source_generation_id"], [row["submission_id"]], service)
    return result


def waiting_for(handle: Any) -> list[tuple[str, int, Any]]:
    """What the person sent while this turn runs, oldest first, for it to read at its next step (5.3.1).

    As Claude Code does: a message typed while Row-Bot works is the person's own words in this turn, not a
    turn of its own after it. Only a conversation's own turns read them; a message for a delegated agent goes
    to it as before. Nothing is taken here: ``take`` does that once the request is prepared.
    """
    from langchain_core.messages import HumanMessage
    from row_bot.application.attachment_context import with_files
    from row_bot.application.attachments import AttachmentError
    if getattr(handle, "domain", "") != "conversation":
        return []
    with admissions.transaction() as conn:
        rows = [dict(row) for row in conn.execute(
            "SELECT pass_id,submission_id,queue_revision FROM generation_passes WHERE conversation_id=? AND "
            "state='queued' AND queue_state='queued' AND queue_source_generation_id=? AND queue_epoch=? "
            "ORDER BY admission_sequence", (handle.conversation_id, handle.generation_id, handle.server_epoch))]
    if not rows:
        return []
    _, values = _staged(handle.conversation_id)
    staged = {str(message.id): message for message in values.get("messages", [])}
    read = []
    for row in rows:
        if (message := staged.get(row["submission_id"])) is None:
            continue
        # Marked as arrived mid-turn: Learning reads it as the next message for the steps before it.
        extra = {"mid_turn": True, **{key: value for key, value in message.additional_kwargs.items()
                                      if key in ("row_bot_ui", "platform_attachments")}}
        if files := _files(message):
            extra["platform_public_content"] = message.content  # The model reads the files' words after it.
        try:
            content = with_files(message.content, [item["attachment_ref"] for item in files], handle.model_ref or None)
        except (AttachmentError, OSError):
            # The work goes on; the message keeps waiting, with those after it, for the person to see.
            logger.warning("The files sent to %s could not be read", handle.conversation_id, exc_info=True)
            break
        read.append((row["pass_id"], int(row["queue_revision"]),
                     HumanMessage(content=content, id=row["submission_id"], additional_kwargs=extra)))
    return read


def take(handle: Any, waiting: list[tuple[str, int, Any]]) -> list:
    """The messages of ``waiting`` this turn has now read, each taken once: its pass ends unsent, and one the
    person edited or discarded meanwhile is left as it is (an edit is read at the next step). The turn shows
    them in the chat as it goes on (``messages_read``)."""
    from row_bot import threads
    if not waiting:
        return []
    conversation_id = handle.conversation_id
    with threads.checkpoint_mutation(conversation_id):
        with admissions.transaction() as conn:
            taken = [message for pass_id, revision, message in waiting if conn.execute(
                "UPDATE generation_passes SET state='cancelled',queue_state='steered',queue_revision=queue_revision+1 "
                "WHERE pass_id=? AND queue_revision=? AND state='queued' AND queue_state='queued'",
                (pass_id, revision)).rowcount == 1]
        if not taken:
            return []
        ids = {str(message.id) for message in taken}
        handle.read_messages = [*handle.read_messages, *taken]
        saved, values = _staged(conversation_id)
        values["messages"] = [message for message in values.get("messages", []) if message.id not in ids]
        _save(conversation_id, saved, values)
    return taken


def acknowledge_consumed(handle: Any, message_ids: Sequence[str] | None = None) -> None:
    """Called by the real prepared model boundary, never by parent completion."""
    from row_bot import threads
    with threads.checkpoint_mutation(handle.conversation_id):
        with admissions.transaction() as conn:
            if message_ids is None:
                rows = list(conn.execute("SELECT pass_id,submission_id,queue_source_generation_id FROM generation_passes WHERE pass_id=? AND state='started' AND queue_state='dispatching'", (handle.pass_id,)))
            else:
                identities = set(str(value) for value in message_ids if value)
                rows = [row for row in conn.execute("SELECT pass_id,submission_id,queue_source_generation_id FROM generation_passes WHERE conversation_id=? AND state IN ('admitted','started','terminal','interrupted') AND queue_state IN ('dispatching','paused') ORDER BY admission_sequence", (handle.conversation_id,)) if row["submission_id"] in identities]
            if not rows:
                return
            conn.executemany("UPDATE generation_passes SET queue_state='consumed',queue_revision=queue_revision+1 WHERE pass_id=? AND queue_state IN ('dispatching','paused')", [(row["pass_id"],) for row in rows])
        consumed_ids = [str(row["submission_id"]) for row in rows]
        try:
            saved, values = _staged(handle.conversation_id)
            values["messages"] = [message for message in values.get("messages", []) if message.id not in consumed_ids]
            _save(handle.conversation_id, saved, values)
        except Exception:
            logger.debug("Consumed input staging cleanup deferred", exc_info=True)
    _publish(handle.conversation_id, rows[0]["queue_source_generation_id"], consumed_ids)


def recover_queue(epoch: str) -> None:
    """Expose retained inputs after process loss without dispatching any work.

    A message the turn already read (steered) is in the conversation: it never waits again. Earlier, recovery
    marked one paused, and it stayed listed as "Continues when you resume" for good, with nothing to resume;
    one left like that is put back as read.

    A message whose turn was reserved but never reached the chat was read by nobody (#2132): it waits, paused,
    until the person sends, edits or discards it.
    """
    with admissions.transaction() as conn:
        conn.execute("UPDATE generation_passes SET queue_state='steered',queue_revision=queue_revision+1 "
                     "WHERE state='cancelled' AND queue_state='paused' AND terminal_status=''")
        rows = [dict(row) for row in conn.execute("SELECT * FROM generation_passes WHERE queue_state!='' AND queue_epoch!=? AND queue_state NOT IN ('consumed','cancelled','steered')", (epoch,))]
    for row in rows:
        if row["state"] == "started" and admissions._owner_alive(row):
            continue
        from row_bot import threads
        with threads.checkpoint_mutation(row["conversation_id"]):
            _, values = _staged(row["conversation_id"])
            message = next((item for item in values.get("messages", []) if item.id == row["submission_id"]), None)
            # ``admissions.recover`` found its turn reserved and the chat without it: nothing ever read it.
            unsent = row["state"] == "cancelled" and row["terminal_status"] == "cancelled"
            state = "queued" if message is not None and (unsent or row["state"] == "queue_preparing") else row["state"]
            queue_state = "paused" if message is not None or state != "queue_preparing" else "cancelled"
            if message is None and (unsent or state == "queued"):
                queue_state = "cancelled"
            if queue_state == "cancelled":
                state = "cancelled"
            revision = max(int(row["queue_revision"]), int(message.additional_kwargs["client_queue"]["revision"]) if message is not None else 0) + 1
            with admissions.transaction() as conn:
                conn.execute("UPDATE generation_passes SET state=?,queue_state=?,queue_revision=?,queue_epoch=?,terminal_status=? WHERE pass_id=? AND queue_state NOT IN ('consumed','cancelled','steered')", (state, queue_state, revision, epoch, "" if unsent else row["terminal_status"], row["pass_id"]))
                if row["command_id"] and message is not None:
                    result = {"command_id": row["command_id"], "conversation_id": row["conversation_id"],
                              "submission_id": row["submission_id"], "generation_id": row["generation_id"],
                              "pass_id": row["pass_id"], "status": "accepted"}
                    conn.execute("UPDATE client_commands SET status='completed',result_json=? WHERE command_id=? AND target=? AND status='admitting'",
                                 (json.dumps(result), row["command_id"], row["conversation_id"]))
