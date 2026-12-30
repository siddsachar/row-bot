"""Where each part of a memory came from, so that forgetting one source never deletes what another said (U122).

``properties.learned_from`` lists every source whose words a memory holds: ``chat:<id>``, ``document:<id>``, or
:data:`ELSEWHERE` for anything else (the person's own edit, an import, an incognito chat, the Dream Cycle). Only ids,
never words. A memory a chat or a document taught has the list from its first save; any other gets one when a source
adds to it. ``knowledge_graph`` keeps it with every change of a memory's text, so a writer that says nothing counts as
ELSEWHERE.

Forgetting a chat or a document takes the memories whose only source it is, and names the others it is in
(``knowledge_views.source_selection``). A memory saved before the list existed is known by its old label alone, which
a merge used to move from one source to the next: once it was changed after its first save, it counts as ELSEWHERE too.

The old labels (``source_thread_id`` and the like) say where a memory was *first* learned: :func:`without_labels`
takes them out of what a later source brings.
"""
from __future__ import annotations

from collections.abc import Iterable
import json
from typing import Any

KEY = "learned_from"
ELSEWHERE = "elsewhere"
#: For an Undo: the memory's properties already say where its text came from.
AS_SAID = ""
#: Sources named on one memory. A memory with more has ELSEWHERE for the oldest, so it still never goes with one.
MOST = 500
_LABELS = ("source_thread_id", "source_thread_name", "source_message_index", "source_context", KEY)


def chat(conversation_id: str) -> str:
    """A chat as a source; one that isn't to be named (an incognito one, ``""``) is ELSEWHERE."""
    return f"chat:{conversation_id}" if conversation_id else ELSEWHERE


def _props(entity: dict[str, Any]) -> dict[str, Any]:
    props = entity.get("properties") or {}
    if isinstance(props, str):
        try:
            props = json.loads(props)
        except ValueError:
            return {}
    return props if isinstance(props, dict) else {}


def _listed(props: dict[str, Any]) -> list[str]:
    listed = props.get(KEY)
    return [str(origin) for origin in listed if origin] if isinstance(listed, list) else []


def of_new(source: str, properties: dict[str, Any] | None) -> str:
    """The one source of a memory about to be saved."""
    if str(source or "").startswith("document:"):
        return str(source)
    learned_in = (properties or {}).get("source_thread_id")
    return chat(learned_in if isinstance(learned_in, str) else "")


def of(entity: dict[str, Any]) -> list[str]:
    """Every source of a saved memory, as far as it says so."""
    props = _props(entity)
    if listed := _listed(props):
        return listed
    if entity.get("created_at") != entity.get("updated_at"):
        return [ELSEWHERE]  # Changed since its first save, by nobody knows whom.
    return [of_new(str(entity.get("source") or ""), props)]


def _joined(origins: Iterable[str]) -> list[str]:
    origins = list(dict.fromkeys(origins))
    if len(origins) > MOST:
        named = [origin for origin in origins if origin != ELSEWHERE]
        origins = [ELSEWHERE, *named[1 - MOST:]]
    return origins


def first(source: str, properties: dict[str, Any] | None) -> dict[str, Any]:
    """The properties a new memory is saved with."""
    properties = dict(properties or {})
    origin = of_new(source, properties)
    if origin != ELSEWHERE and not _listed(properties):
        properties[KEY] = [origin]
    return properties


def same_text(before: dict[str, Any], properties: dict[str, Any]) -> dict[str, Any]:
    """*properties* for a memory whose text stays as it is: with its list, or the one its label gives it while nothing
    has changed it yet (after this write it no longer could)."""
    if _listed(properties):
        return properties
    origins = of(before)
    return properties if origins == [ELSEWHERE] else {**properties, KEY: origins}


def after(before: dict[str, Any], properties: dict[str, Any] | None, *, text_changed: bool,
          origin: str | Iterable[str] | None) -> dict[str, Any] | None:
    """The properties of a changed memory (*properties* are the caller's, None when it leaves them), or None when
    nothing about its sources changes. *origin* is the source of the change, or several; None when the writer doesn't
    say, AS_SAID for an Undo."""
    if origin == AS_SAID:
        return None
    if origin is None and not text_changed:
        held = _props(before) if properties is None else properties
        kept = same_text(before, held)
        return None if kept == held else kept
    new = [ELSEWHERE] if origin is None else [origin] if isinstance(origin, str) else list(origin)
    kept = _props(before) if properties is None else properties
    listed = _listed(kept)
    joined = _joined([*(listed or of(before)), *new])
    # A memory no chat or document is in needs no list: that it was changed says ELSEWHERE already.
    return None if joined == (listed or [ELSEWHERE]) else {**kept, KEY: joined}


def without_labels(properties: dict[str, Any] | None) -> dict[str, Any]:
    """What a later source brings to a memory that is there already: everything but where *it* was learned."""
    return {key: value for key, value in (properties or {}).items() if key not in _LABELS}
