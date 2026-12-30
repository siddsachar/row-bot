"""What an earlier copy of a memory says and the memory doesn't say any more (5.6).

Versions before 5.6 could put one new fact in the place of all a memory said, the person's own record above all. The
copies of memory.db that were made before a review or the first Dream Cycle (``memory_backups``) can still have the
rest. For one memory, :func:`find` gives the sentences such a copy has and the memory lacks; the person picks the ones
to put back, and :func:`add` puts them after what it says now. Nothing is ever replaced, and nothing happens by itself.

Left out: what another memory says now, what a deleted memory said (:func:`deleted`), and every sentence that went by
a change made since, from this memory or another (:func:`changed`): 5.6 loses none by itself, so somebody wanted that
one gone. What went before that can't be told from a loss, so the page says it may include things the person removed.

``earlier_memory_texts.json`` in the data folder has the sentences of the copies that went since, as hashes, and the
memories whose line the person doesn't want to see, and what a chat's update changed unasked (``unasked_changes``).
Copies are read, never written, and only from this computer.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import re
import sqlite3
import threading
import time
from typing import Any

from row_bot import kept_copies, memory_backups, memory_origins
from row_bot.log_redaction import memory_logger

logger = memory_logger(__name__)

STATE = "earlier_memory_texts.json"
MOST = 100  # Sentences shown for one memory.
_TEXT_CHARS = 4000  # A longer sentence isn't offered: it could only be shown cut.
UNDO_SECONDS = 10 * 60
_LOCK = threading.RLock()
# Texts were joined with ".." before 5.6 ("...gmail.com..User's name"): a sentence's end too, unlike "...".
_GLUED = re.compile(r"(?<!\.)\.\.(?!\.)\s*")
_END = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass(frozen=True)
class Sentence:
    sentence_id: str
    text: str


@dataclass(frozen=True)
class Earlier:
    written_at: str  # When the newest of the earlier texts was written.
    sentences: tuple[Sentence, ...]


@dataclass
class _Added:
    before: dict
    after: str
    ids: frozenset[str]
    until: float


_ADDED: dict[str, _Added] = {}


def _sentences(text: str) -> list[str]:
    return [" ".join(part.split()) for part in _END.split(_GLUED.sub(". ", str(text or ""))) if part.strip()]


def _words(text: str) -> frozenset[str]:
    from row_bot.memory_reconcile import fact_words

    # Those words are a-z only; a text in another script is compared by its words as they are.
    others = () if text.isascii() else re.findall(r"\w+", text.casefold())
    return fact_words(text) | {word for word in others if not word.isascii()}


def _id(sentence: str) -> str:
    return hashlib.sha256(" ".join(re.findall(r"\w+", sentence.casefold())).encode("utf-8")).hexdigest()[:32]


def _in_copies(query: str, values: tuple) -> Iterator[tuple]:
    """The rows every copy has for *query*, the newest copy first. One that can't be read is passed over."""
    for path in memory_backups.copies():
        try:
            # Immutable: reading a copy never writes a file beside it.
            with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro&immutable=1", uri=True)) as copy:
                yield from copy.execute(query, values).fetchall()
        except sqlite3.Error as error:
            logger.info("A copy of memory.db couldn't be read for earlier texts (%s)", type(error).__name__)


def _earlier(entity_id: str) -> list[tuple[str, str]]:
    """Each earlier text of a memory and when it was written, the newest first."""
    rows = {(str(text or ""), str(at or "")) for text, at in _in_copies(
        "SELECT description, updated_at FROM entities WHERE id=?", (entity_id,))}
    return sorted(rows, key=lambda row: row[1], reverse=True)


def _missing(earlier: list[tuple[str, str]], now_says: str) -> dict[str, tuple[str, str]]:
    """By id, the sentences the text now doesn't say, with when they were written. One that is there in other words
    isn't missing: most of its words are there."""
    there = _words(now_says)
    found: dict[str, tuple[str, str]] = {}
    for text, written_at in earlier:
        for sentence in _sentences(text):
            words = _words(sentence)
            if words and len(sentence) <= _TEXT_CHARS and 2 * len(words - there) >= len(words):
                found.setdefault(_id(sentence), (sentence, written_at))
    return found


# What went since, and what the person doesn't want to see --------------------------------------------------------

def _state() -> dict[str, Any]:
    try:
        value = kept_copies.read(kept_copies.folder(STATE)) or {}
    except FileNotFoundError:
        value = {}
    from row_bot.unasked_changes import record

    dropped, hidden, gone = value.get("dropped"), value.get("hidden"), value.get("gone")
    updates = value.get("updates") if isinstance(value.get("updates"), dict) else {}
    return {"dropped": {key: list(ids) for key, ids in dropped.items() if isinstance(ids, list)}
            if isinstance(dropped, dict) else {}, "hidden": list(hidden) if isinstance(hidden, list) else [],
            "gone": list(gone) if isinstance(gone, list) else [],
            "updates": {key: read for key, saved in updates.items() if (read := record(saved)) is not None}}


def _save(state: dict[str, Any]) -> None:
    kept_copies.write(kept_copies.folder(STATE), {"schema_version": 1, **state})


@lru_cache(maxsize=1)
def _all_sentences(_copies: tuple) -> dict[str, frozenset[str]]:
    """The words of every sentence the copies have, by id. Kept, since copies never change and deletes come in runs."""
    texts = {str(text or "") for (text,) in _in_copies("SELECT DISTINCT description FROM entities", ())}
    said = {_id(sentence): _words(sentence) for text in texts for sentence in _sentences(text)}
    return {key: words for key, words in said.items() if words}


def _went(texts: Iterable[str]) -> None:
    """What *texts* said is gone: no memory is offered a sentence that says only that."""
    copies = tuple((path.name, path.stat().st_mtime_ns, path.stat().st_size) for path in memory_backups.copies())
    texts = [_words(text) for text in texts]
    if not copies or not texts:
        return
    went = {key for key, words in _all_sentences(copies).items() if any(words <= said for said in texts)}
    if went:
        with _LOCK:
            state = _state()
            if not went <= set(state["gone"]):
                _save({**state, "gone": sorted({*state["gone"], *went})})


def deleted(entities: Iterable[Any]) -> None:
    """These memories were deleted. A copy may be older than one of them, so what it said is noted now. Never raises."""
    try:
        _went([f"{entity['subject']} {entity['description']}" for entity in entities])
    except Exception as error:
        logger.warning("What deleted memories said couldn't be noted (%s)", type(error).__name__)


def changed(entity_id: str, said: str, now_says: str) -> None:
    """A memory's text was changed: what an earlier copy says and this took away is never offered again. Never raises."""
    if said == now_says:
        return
    try:
        if not memory_backups.copies():
            return
        earlier = _earlier(entity_id)
        went = _missing(earlier, now_says).keys() - _missing(earlier, said).keys()
        if went:
            with _LOCK:
                state = _state()
                state["dropped"][entity_id] = sorted({*state["dropped"].get(entity_id, []), *went})
                _save(state)
        _went([sentence for sentence, _at in _missing([(said, "")], now_says).values()])
    except Exception as error:
        logger.warning("What was taken out of a memory couldn't be noted (%s)", type(error).__name__)


def forget(gone: Callable[[str], bool]) -> None:
    """Drop what is noted of memories that are gone, of dropped sentences once no copy has them, and of an update
    after 30 days."""
    from row_bot.unasked_changes import is_over

    with _LOCK:
        state = _state()
        copies = memory_backups.copies()
        kept = {"dropped": {key: ids for key, ids in state["dropped"].items() if copies and not gone(key)},
                "hidden": [key for key in state["hidden"] if not gone(key)], "gone": state["gone"] if copies else [],
                "updates": {key: record for key, record in state["updates"].items()
                            if not gone(key) and not is_over(record)}}
        if kept != state:
            _save(kept)


# The person's side ------------------------------------------------------------------------------------------------

def _elsewhere(entity: dict) -> list[frozenset[str]]:
    """The words of each text a sentence isn't offered for: every sentence of the other memories saved now (its own
    project's and the general ones), and the memories that were deleted since, in the copies or held for an Undo."""
    from row_bot import knowledge_graph as kg, memory_traces, project_memory

    place = project_memory.memory_project(entity)
    texts, saved = [], set()
    for other in kg.iter_entities_snapshot():
        saved.add(str(other["id"]))
        if other["id"] != entity["id"] and project_memory.memory_project(other) in (None, "", place):
            texts += [f"{other['subject']} {sentence}" for sentence in _sentences(other["description"])]
    texts += [str(held.get("description") or "") for key, held in memory_traces.held().items() if key not in saved]
    merged = memory_traces.merged_into()
    for identifier, subject, text in _in_copies("SELECT id, subject, description FROM entities", ()):
        if memory_traces.is_gone(identifier, saved, merged):
            texts.append(f"{subject} {text}")
    return [_words(text) for text in texts]


def _found(entity: dict | None) -> dict[str, tuple[str, str]]:
    from row_bot.memory_evolution import get_properties, normalize_status

    # One held for review is looked at first: adding to it would mark it as reviewed.
    if entity is None or normalize_status(get_properties(entity).get("status")) != "active":
        return {}
    earlier = _earlier(entity["id"])
    if not earlier:
        return {}
    missing = _missing(earlier, f"{entity['subject']} {entity['aliases']} {entity['description']}")
    state = _state()
    for sentence_id in (*state["dropped"].get(entity["id"], []), *state["gone"]):
        missing.pop(sentence_id, None)
    if missing:
        says = {key: _words(text) for key, (text, _at) in missing.items()}
        for words in _elsewhere(entity):
            for key in [key for key, needed in says.items() if needed <= words]:
                del says[key], missing[key]
    return missing


def find(entity_id: str) -> Earlier | None:
    """What an earlier copy says more, or None: nothing, or the person doesn't want to be told of it."""
    from row_bot import knowledge_graph as kg

    if entity_id in _state()["hidden"]:
        return None
    missing = _found(kg.get_entity(entity_id))
    if not missing:
        return None
    return Earlier(max(at for _text, at in missing.values()),
                   tuple(Sentence(key, text) for key, (text, _at) in list(missing.items())[:MOST]))


def hide(entity_id: str, *, hidden: bool = True) -> None:
    with _LOCK:
        state = _state()
        others = [key for key in state["hidden"] if key != entity_id]
        _save({**state, "hidden": [*others, entity_id] if hidden else others})


def add(entity_id: str, sentence_ids: list[str], *, validate: Callable[[], None] | None = None) -> str:
    """Put the picked sentences after what the memory says now; "added", "gone" or "changed"."""
    from row_bot import knowledge_graph as kg, memory_evolution as evolution

    with _LOCK:
        entity = kg.get_entity(entity_id)
        if entity is None:
            return "gone"
        offered = _found(entity)
        if not sentence_ids or any(key not in offered for key in sentence_ids):
            return "changed"
        more = [offered[key][0] for key in offered if key in sentence_ids]  # In the order they were in.
        text = entity["description"] or ""
        for sentence in more:
            text = kg.joined_text(text, sentence)
        properties = evolution.user_modified_properties(
            entity, source_context={"surface": "knowledge_client", "action": "add_back"})
        saved = kg.update_entity(entity_id, text, properties=properties, expected_entity=entity, validate=validate)
        if saved is None:
            return "changed"
        now = time.monotonic()
        for key in [key for key, held in _ADDED.items() if held.until <= now]:
            del _ADDED[key]
        _ADDED[entity_id] = _Added(entity, saved["description"], frozenset(sentence_ids), now + UNDO_SECONDS)
        evolution.append_journal("user_modified", entity_id=entity_id, actor="manual", reason="added_back",
                                 source=entity.get("source", ""), new_status="active")
    return "added"


def undo(entity_id: str, *, validate: Callable[[], None] | None = None) -> str:
    """Take them out again, for ten minutes; what was added to the memory since stays. "undone", "gone" or "changed"."""
    from row_bot import knowledge_graph as kg, memory_evolution as evolution

    with _LOCK:
        entity = kg.get_entity(entity_id)
        if entity is None:
            return "gone"
        held = _ADDED.get(entity_id)
        if held is None or held.until <= time.monotonic():
            return "changed"
        text = evolution.text_undone(entity["description"], held.after, held.before["description"])
        if text is None:
            return "changed"
        same = entity["description"] == held.after
        if kg.update_entity(entity_id, text, properties=evolution.get_properties(held.before) if same else None,
                            expected_entity=entity, validate=validate, origin=memory_origins.AS_SAID) is None:
            return "changed"
        del _ADDED[entity_id]
        # They can be picked again: taking them out was the Undo, not a wish to be rid of them.
        state = _state()
        state["dropped"][entity_id] = [key for key in state["dropped"].get(entity_id, []) if key not in held.ids]
        state["gone"] = [key for key in state["gone"] if key not in held.ids]
        _save(state)
        evolution.append_journal("user_modified", entity_id=entity_id, actor="manual", reason="add_back_undone",
                                 source=entity.get("source", ""))
    return "undone"


# What the page is sent ---------------------------------------------------------------------------------------------

_CHANGED = "This memory changed just now, so nothing was added. Look again."


def read_view(entity_id: str) -> dict[str, Any]:
    earlier = find(entity_id)
    return {"schema_version": 1, "entity_id": entity_id, "written_at": earlier.written_at if earlier else "",
            "sentences": [{"sentence_id": item.sentence_id, "text": item.text}
                          for item in earlier.sentences] if earlier else []}


def act(entity_id: str, action: str, sentence_ids: list[str], *, validate: Callable[[], None]) -> dict[str, str]:
    from row_bot import knowledge_graph as kg

    validate()
    if action in {"hide", "show"}:
        if kg.get_entity(entity_id) is None:
            return {"status": "gone", "message": "That memory isn't saved any more."}
        hide(entity_id, hidden=action == "hide")
        return {"status": "hidden" if action == "hide" else "shown", "message": "Row-Bot won't show this again for this "
                "memory." if action == "hide" else "Row-Bot shows it again."}
    status = add(entity_id, sentence_ids, validate=validate) if action == "add" else undo(entity_id, validate=validate)
    return {"status": status, "message": {
        "added": "Added back.", "undone": "Taken out again.", "gone": "That memory isn't saved any more.",
        "changed": _CHANGED if action == "add" else "This can't be undone any more. Edit the memory instead."}[status]}
