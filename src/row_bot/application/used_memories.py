"""The memories a reply's turn recalled: "Recalled N memories this turn" in its details (G2).

A turn's recalled memories are the ids its turn context lists (``row_bot.turn_context``), which the chat's
checkpoint keeps with the turn; the checkpoint reader hands them to the turn's reply. This read lists them for
one reply, each named as it is saved now (a memory deleted since says so), and reads nothing else: no recall
log, no provider, no index. An incognito chat lists them too: they come from that chat's own record, and
its recalls never reach the shared recall log (``memory_policy.record_recall_trace``).
"""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Any

from row_bot.application.client_platform import ClientPlatformError
from row_bot.memory_evolution import HELD_BY_PERSON

# Hold for review puts the memory in Knowledge's Review with this reason. Auto-recall skips it in every chat until the
# person decides there. Undo puts back the properties it had, held in this process only, for as long as the
# toast's Undo can matter: never written to disk, gone on restart.
HOLD_REASON = HELD_BY_PERSON
HOLD_SECONDS = 600
_MAX_HELD = 64


@dataclass(frozen=True)
class _Held:
    properties: dict
    expires: float


_LOCK = threading.Lock()
_HELD: dict[tuple[str, str, str], _Held] = {}


def _reply_memories(conversation_id: str, message_id: str) -> tuple[str, ...]:
    """The memories this reply of this conversation used; not_found unless it is one of its replies."""
    from row_bot.runtime.checkpoint_reader import open_checkpoint

    with open_checkpoint(conversation_id) as reader:
        if reader is None:
            raise ClientPlatformError("not_found")
        found = any(record["message_id"] == message_id and record["role"] == "assistant"
                    for _position, record in reader.records())
        ids = reader.turn_memories.get(message_id, ())
    if not found:
        raise ClientPlatformError("not_found")
    return ids


def read_used_memories(conversation_id: str, message_id: str) -> dict[str, Any]:
    """The memories Row-Bot recalled for one reply of this conversation, in the order it recalled them."""
    from row_bot.knowledge_views import read_saved_entity_detail

    ids = _reply_memories(conversation_id, message_id)
    items = []
    for memory_id in ids:
        detail = read_saved_entity_detail(memory_id)
        if detail.availability == "unavailable":
            # The memory store can't be read now: never word that as the memories being deleted.
            raise ClientPlatformError("knowledge_unavailable")
        if detail.availability == "available":
            items.append({"memory_id": memory_id, "subject": detail.subject[:256],
                          "entity_type": detail.entity_type[:64], "status": detail.status, "saved": True})
        else:
            items.append({"memory_id": memory_id, "subject": "", "entity_type": "", "status": "", "saved": False})
    return {"schema_version": 1, "message_id": message_id, "items": items}


def _sweep(now: float) -> None:
    for key in [key for key, held in _HELD.items() if held.expires <= now]:
        del _HELD[key]
    while len(_HELD) > _MAX_HELD:
        del _HELD[min(_HELD, key=lambda key: _HELD[key].expires)]


def _named(entity: dict) -> tuple[str, str]:
    subject = str(entity.get("subject") or "")[:256]
    return subject, (f"'{subject[:200]}'" if subject else "The memory")


def _result(status: str, subject: str, message: str) -> dict[str, str]:
    return {"status": status, "subject": subject, "message": message[:512]}


def hold_for_review(conversation_id: str, message_id: str, memory_id: str) -> dict[str, str]:
    """Hold for review on a memory this reply used: it waits in Review with the reason; {status, subject, message}."""
    import row_bot.knowledge_graph as kg
    from row_bot import memory_evolution as evolution

    if memory_id not in _reply_memories(conversation_id, message_id):
        raise ClientPlatformError("not_found")
    with _LOCK:
        _sweep(time.monotonic())
        entity = kg.get_entity(memory_id)
        if entity is None:
            return _result("gone", "", "That memory isn't saved any more.")
        subject, name = _named(entity)
        before = evolution.get_properties(entity)
        if evolution.normalize_status(before.get("status")) == "needs_review":
            return _result("already", subject, f"{name} is already waiting in Knowledge's Review.")
        updated = evolution.set_status(memory_id, "needs_review", reason=HOLD_REASON, actor="manual",
                                       expected_entity=entity)
        if updated is None:
            return _result("unavailable", subject, f"{name} changed just now. Try again.")
        _HELD[(conversation_id, message_id, memory_id)] = _Held(dict(before), time.monotonic() + HOLD_SECONDS)
        _sweep(time.monotonic())
    return _result("held", subject, f"{name} won't be recalled until you review it.")


def undo_hold_for_review(conversation_id: str, message_id: str, memory_id: str) -> dict[str, str]:
    """Undo Hold for review: the memory's properties as they were, unless it changed since; {status, ...}."""
    import row_bot.knowledge_graph as kg
    from row_bot import memory_evolution as evolution

    if memory_id not in _reply_memories(conversation_id, message_id):
        raise ClientPlatformError("not_found")
    with _LOCK:
        _sweep(time.monotonic())
        held = _HELD.pop((conversation_id, message_id, memory_id), None)
        entity = kg.get_entity(memory_id)
        if entity is None:
            return _result("gone", "", "That memory isn't saved any more.")
        subject, name = _named(entity)
        now = evolution.get_properties(entity)
        if (held is None or evolution.normalize_status(now.get("status")) != "needs_review"
                or now.get("review_reason") != HOLD_REASON):
            return _result("unavailable", subject, f"{name} can't be put back now. Open it to change it.")
        restored = kg.update_entity(memory_id, entity.get("description") or "", properties=held.properties,
                                    expected_entity=entity)
        if restored is None:
            return _result("unavailable", subject, f"{name} changed just now. Open it to change it.")
        evolution.append_journal("set_status", entity_id=memory_id, actor="manual", reason="Hold for review undone",
                                 source=entity.get("source", ""), old_status="needs_review",
                                 new_status=evolution.normalize_status(held.properties.get("status")))
    return _result("restored", subject, f"{name} is back as it was.")
