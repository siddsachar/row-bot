"""What a chat's update of a memory changed or left out though the person said nothing of it (U92).

A new job in London also moved the person's home there: the model rewrites a memory whole, and may change more than it
was told. Row-Bot itself says so, at that step of the chat and on the memory in Knowledge, and the person's press puts
the old words back in the place of the new ones, or after everything the memory says. Nothing happens by itself, and
no model reads any of it.

Kept in ``earlier_memory_texts.json`` for 30 days, for the last such update of a memory only, and shown while the
memory still says so. The words go at once with a deleted memory, with what a forgotten chat or document taught
Row-Bot, and once the memory says something else there. An incognito chat keeps nothing.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import time
from typing import Any

from row_bot import earlier_texts, kept_copies
from row_bot.log_redaction import memory_logger
from row_bot.memory_origins import AS_SAID
from row_bot.memory_statements import Change, put_back, unasked

logger = memory_logger(__name__)

MOST = 20  # Changes kept of one update.
_CHARS = 2000  # A longer text isn't offered: it could only be shown cut.
_LOCK = earlier_texts._LOCK  # noqa: SLF001 -- one file, so one lock.


@dataclass
class _Put:
    before: dict
    after: str
    record: dict
    until: float


_PUT: dict[tuple[str, str], _Put] = {}
# What a memory said before the running reply first wrote it, by its id: that reply, those words, and the reply's own.
_BEFORE: dict[str, tuple[object, str, str]] = {}
_BEFORE_MOST = 50  # Replies end without a word here: the oldest goes.


def _id(change: Change) -> str:
    return hashlib.sha256(f"{change.said}\n{change.now}".encode("utf-8")).hexdigest()[:32]


def _changes(record: dict) -> list[Change]:
    return [Change(said, now) for said, now in record["changes"]]


@contextmanager
def _records() -> Iterator[dict[str, dict]]:
    """Every memory's record by its id, saved again if it was changed. Nothing is made where there is none."""
    with _LOCK:
        state = earlier_texts._state()  # noqa: SLF001
        records = {key: {**record, "changes": list(record["changes"])} for key, record in state["updates"].items()}
        yield records
        records = {key: record for key, record in records.items() if record["changes"]}
        if records != state["updates"]:
            earlier_texts._save({**state, "updates": records})  # noqa: SLF001


def _names(entity: dict) -> str:
    return f"{entity['subject']} {entity.get('aliases') or ''}"


def _still(entity: dict, change: Change) -> bool:
    """Whether the memory lacks what it said, and says the new words where there are any."""
    text = entity["description"] or ""
    return bool(unasked(change.said, text, names=_names(entity))) and put_back(text, change) is not None


def before_reply(entity_id: str, reply: object, said: str, now: str) -> str:
    """What a memory said before this *reply* first wrote it; the reply just wrote *now* over *said*. A reply may write
    twice, and what it added itself the memory never lacked (U127)."""
    with _LOCK:
        held = _BEFORE.pop(entity_id, None)
        if held and held[0] == reply and held[2] == said:  # Nobody else wrote in between.
            said = held[1]
        _BEFORE[entity_id] = (reply, said, now)
        while len(_BEFORE) > _BEFORE_MOST:
            del _BEFORE[next(iter(_BEFORE))]
        return said


def note(before: dict, after: dict, asked: str, *, conversation_id: str, call_id: str) -> None:
    """A chat rewrote a memory; *asked* is what the person wrote in that turn. Never raises."""
    try:
        text = after["description"] or ""
        found = [change for change in unasked(before["description"] or "", text, asked, _names(after))
                 if len(change.said) <= _CHARS and len(change.now) <= _CHARS and _still(after, change)]
        if not found:
            return
        with _records() as records:
            records[after["id"]] = {"at": kept_copies.now(), "conversation_id": conversation_id, "call_id": call_id,
                                    "changes": [[change.said, change.now] for change in found[:MOST]]}
    except Exception as error:
        logger.warning("What an update changed unasked couldn't be noted (%s)", type(error).__name__)


# When the words go ------------------------------------------------------------------------------------------------

def changed(entity: dict) -> None:
    """A memory's text was changed: what it doesn't lack any more, or answers in another way by now, goes. Never raises."""
    try:
        with _records() as records:
            record = records.get(entity["id"])
            if record:
                record["changes"] = [[change.said, change.now] for change in _changes(record) if _still(entity, change)]
    except Exception as error:
        logger.warning("What an update changed unasked couldn't be looked at again (%s)", type(error).__name__)


def deleted(entities: Iterable[Any], *, everything: bool = False) -> None:
    """These memories were deleted: their words go, also where another memory's record says the same. Never raises."""
    try:
        rows = [dict(entity) for entity in entities]
        with _LOCK:
            for key in [key for key in _PUT if everything or any(key[0] == row["id"] for row in rows)]:
                del _PUT[key]
            _BEFORE.clear()
        with _records() as records:
            if everything:
                records.clear()
            for row in rows if records or _PUT else ():
                records.pop(row["id"], None)
                said = f"{row.get('subject') or ''}. {row.get('description') or ''}"
                for record in (*records.values(), *(held.record for held in _PUT.values())):
                    record["changes"] = [[change.said, change.now] for change in _changes(record)
                                         if unasked(change.said, said)]
    except Exception as error:
        logger.warning("What an update of a deleted memory changed couldn't be removed (%s)", type(error).__name__)


def _goes_with(entity: dict | None, record: dict, names: Iterable[str]) -> bool:
    """Whether what an update changed in a memory goes when these sources are forgotten."""
    from row_bot import knowledge_graph as kg

    if entity is None or kg.is_the_person(entity):
        return True
    where = f"{record['conversation_id']} {entity['source']} {entity['properties']}"
    return any(name and name in where for name in names)


def on_offer(read: Callable[[str], dict | None], source_id: str) -> dict[str, bool]:
    """By id, the memories whose Put it back goes once this chat or document is forgotten, for the question asked
    first; True where it was that chat that changed them. *read* gives a memory by its id."""
    found: dict[str, bool] = {}
    for key, held in earlier_texts._state()["updates"].items():  # noqa: SLF001
        entity = read(key)
        shown = _shown(entity)
        if shown and shown[1] and _goes_with(entity, held, (source_id,)):
            found[key] = held["conversation_id"] == source_id
    return found


def source_gone(*names: str) -> None:
    """What Row-Bot learned from this chat, document or account was forgotten (*names*: its ids). A memory more is in
    stays, but not what an update changed in it: nothing says whose words those were. Never raises."""
    from row_bot import knowledge_graph as kg

    def goes(key: str, record: dict) -> bool:
        return _goes_with(kg.get_entity(key), record, names)

    try:
        with _records() as records:
            for key in [key for key, record in records.items() if goes(key, record)]:
                del records[key]
            for pressed in [pressed for pressed, held in _PUT.items() if goes(pressed[0], held.record)]:
                del _PUT[pressed]
            _BEFORE.clear()
    except Exception as error:
        logger.warning("What an update changed in a forgotten chat couldn't be removed (%s)", type(error).__name__)


def is_over(record: dict) -> bool:
    return not 0 <= kept_copies.now() - record["at"] <= kept_copies.KEEP_SECONDS


# The person's side ------------------------------------------------------------------------------------------------

def _shown(entity: dict | None) -> tuple[dict, list[Change]] | None:
    from row_bot.memory_evolution import get_properties, normalize_status

    # One held for review is looked at first, and its words stay out of the chat.
    if entity is None or normalize_status(get_properties(entity).get("status")) != "active":
        return None
    record = earlier_texts._state()["updates"].get(entity["id"])  # noqa: SLF001
    if record is None or is_over(record):
        return None
    return record, [change for change in _changes(record) if _still(entity, change)]


def read_view(entity_id: str) -> dict[str, Any]:
    from row_bot import knowledge_graph as kg

    record, changes = _shown(kg.get_entity(entity_id)) or ({"conversation_id": "", "call_id": ""}, [])
    return {"schema_version": 1, "entity_id": entity_id,
            "conversation_id": record["conversation_id"], "call_id": record["call_id"],
            "changes": [{"change_id": _id(change), "said": change.said, "now": change.now} for change in changes]}


def put(entity_id: str, change_id: str, *, validate: Callable[[], None] | None = None) -> str:
    """Put one of them back as the person pressed; "put_back", "gone" or "changed"."""
    from row_bot import knowledge_graph as kg, memory_evolution as evolution

    with _LOCK:
        entity = kg.get_entity(entity_id)
        if entity is None:
            return "gone"
        record, changes = _shown(entity) or ({}, [])
        change = next((change for change in changes if _id(change) == change_id), None)
        text = put_back(entity["description"] or "", change) if change else None
        if text is None:
            return "changed"
        properties = evolution.user_modified_properties(
            entity, source_context={"surface": "knowledge_client", "action": "put_back"})
        saved = kg.update_entity(entity_id, text, properties=properties, expected_entity=entity, validate=validate,
                                 origin=AS_SAID)  # Its own earlier words.
        if saved is None:
            return "changed"
        now = time.monotonic()
        for key in [key for key, held in _PUT.items() if held.until <= now]:
            del _PUT[key]
        _PUT[entity_id, change_id] = _Put(entity, saved["description"], record, now + earlier_texts.UNDO_SECONDS)
        evolution.append_journal("user_modified", entity_id=entity_id, actor="manual", reason="put_back",
                                 source=entity.get("source", ""), new_status="active")
    return "put_back"


def undo(entity_id: str, change_id: str, *, validate: Callable[[], None] | None = None) -> str:
    """Take it out again, for ten minutes; what was added to the memory since stays. "undone", "gone" or "changed"."""
    from row_bot import knowledge_graph as kg, memory_evolution as evolution

    with _LOCK:
        entity = kg.get_entity(entity_id)
        if entity is None:
            return "gone"
        held = _PUT.get((entity_id, change_id))
        if held is None or held.until <= time.monotonic():
            return "changed"
        text = evolution.text_undone(entity["description"], held.after, held.before["description"])
        if text is None:
            return "changed"
        same = entity["description"] == held.after
        saved = kg.update_entity(entity_id, text, expected_entity=entity, validate=validate, origin=AS_SAID,
                                 properties=evolution.get_properties(held.before) if same else None)
        if saved is None:
            return "changed"
        del _PUT[entity_id, change_id]
        with _records() as records:
            now = records.get(entity_id, held.record)
            if (now["conversation_id"], now["call_id"], now["at"]) == tuple(
                    held.record[key] for key in ("conversation_id", "call_id", "at")):  # No later update since.
                records[entity_id] = {**held.record, "changes": [
                    [change.said, change.now] for change in _changes(held.record) if _still(saved, change)]}
        evolution.append_journal("user_modified", entity_id=entity_id, actor="manual", reason="put_back_undone",
                                 source=entity.get("source", ""))
    return "undone"


def act(entity_id: str, action: str, change_id: str, *, validate: Callable[[], None]) -> dict[str, str]:
    validate()
    status = (put if action == "put_back" else undo)(entity_id, change_id, validate=validate)
    return {"status": status, "message": {
        "put_back": "Put back.", "undone": "Undone.", "gone": "That memory isn't saved any more.",
        "changed": "This memory changed just now, so nothing was put back." if action == "put_back"
        else "This can't be undone any more. Edit the memory instead."}[status]}


def record(value: Any) -> dict | None:
    """A record as the file has it, or None when it isn't one."""
    if not isinstance(value, dict) or not isinstance(value.get("changes"), list) or isinstance(
            value.get("at"), bool) or not isinstance(value.get("at"), (int, float)):
        return None
    changes = [list(pair) for pair in value["changes"]
               if isinstance(pair, list) and len(pair) == 2 and all(isinstance(text, str) for text in pair)]
    ids = {key: str(value.get(key) or "") for key in ("conversation_id", "call_id")}
    return {"at": value["at"], **ids, "changes": changes}
