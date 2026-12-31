"""Reconcile new memories with what is already saved, before anything is written.

Every new fact (from a chat, the save_memory tool or an import) is compared with the few saved memories it
is closest to, and one model call decides, per fact:

* ``add``: nothing saved covers it; it is saved as its own memory under a short, specific subject;
* ``update``: it adds to one saved memory and both stay true; that memory is rewritten, bounded;
* ``supersede``: it changes or contradicts one saved memory; the new one is saved and the old one is kept
  as history (``superseded``), so recall shows the current fact and "what did I use to…" still finds the old;
* ``skip``: a saved memory already says it.

This replaces appending ``old. new`` to a record that matched by name, which grew one person record past
30,000 characters and left contrary preferences side by side (memory audit, Nov 2026). Facts with nothing
close are added without a model call; a fact a saved memory with its name already contains is skipped, and
one that repeats such a memory and adds to it replaces its text, both without one.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from row_bot.google_content import is_google_source, merged_source
from row_bot.log_redaction import memory_logger
from row_bot.memory_statements import added, corrects, leaves_out, replaces

logger = memory_logger(__name__)

RECONCILE_CANDIDATES = 4  # Saved memories a new fact is compared with.
RECONCILE_BATCH = 8  # New facts decided in one model call.
MEMORY_TEXT_CHARS = 600  # A rewritten memory, and what of a saved one the model is shown.
USER_PROFILE_CHARS = 1_500  # The User record holds who the person is; other facts get their own memory.
# A saved memory is a candidate when its meaning stands this far above the fact's mean similarity to every
# memory (the same calibration as recall, so it holds for any embedding model).
CANDIDATE_CALIBRATED_MIN = 0.25
_ACTIONS = frozenset({"add", "update", "supersede", "skip"})
_USER_SUBJECTS = frozenset({"user", "me", "the user", "myself"})


class ReconcileUnavailable(RuntimeError):
    """The model gave no usable answer: nothing was written, so the caller can try again later."""


@dataclass
class NewMemory:
    category: str
    subject: str
    content: str
    aliases: str = ""
    tags: str = ""
    source: str = "extraction"
    properties: dict = field(default_factory=dict)


@dataclass
class Outcome:
    action: str  # add | update | supersede | skip
    memory: NewMemory
    entity_id: str  # The memory that now holds the fact.
    previous: dict | None = None  # The saved memory it updated, replaced or matched.
    text: str = ""  # What the memory now says.


def _norm(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def _words(text: str) -> str:
    """For comparing texts: lower case, single spaces, no closing punctuation."""
    return _norm(text).rstrip(" .!?;,")


def _is_document(source: str) -> bool:
    return str(source or "").startswith("document:")


def is_user_subject(subject: str) -> bool:
    return _norm(subject) in _USER_SUBJECTS


def _is_person(entity: dict) -> bool:
    """Whether a saved memory is the person's own record, also once they gave it their name."""
    import row_bot.knowledge_graph as kg

    return kg.is_the_person(entity)


def _about_the_person(memory: NewMemory) -> None:
    """A fact under "me", or under a name the person's record has, is about them: it goes into that record, never
    into a second one. Unless another memory has that name (a friend with the same one), and never a document's."""
    if _is_document(memory.source) or _is_lesson(memory.category):
        return
    if not is_user_subject(memory.subject):
        import row_bot.knowledge_graph as kg

        user = kg.find_by_subject(None, "User")
        names = [_norm(name) for name in (user["subject"], *(user.get("aliases") or "").split(","))] if user else []
        if user is None or _norm(memory.subject) not in names or kg.find_by_subject(
                None, memory.subject, lambda entity: entity["id"] != user["id"]) is not None:
            return
    memory.subject = "User"


def _is_lesson(category: str) -> bool:
    """A self_knowledge memory: Learning's lessons point at these, and only Learning changes one."""
    return _norm(category) == "self_knowledge"


def _comparable(memory: NewMemory) -> Callable[[dict], bool]:
    """Whether a saved memory may be compared with a new fact, as ``candidates_for`` says."""
    from row_bot import project_memory

    doc = _is_document(memory.source)
    scopes = project_memory.Scopes()
    project_id = project_memory.memory_project({"properties": memory.properties})

    def comparable(entity: dict) -> bool:
        if _is_document(entity.get("source", "")) != doc:
            return False
        if entity.get("entity_type") == "self_knowledge":
            # Any such memory may be a Learning lesson, tested in its exact text: never rewritten or
            # replaced here (the Dream Cycle's merge hands a lesson over; this does not).
            return False
        props = kg_props(entity)
        if str(props.get("status") or "active") in {"superseded", "archived"}:
            return False
        if scopes.left_out(entity, project_id):
            return False
        return not _is_person(entity) or (
            is_user_subject(memory.subject) and len(entity.get("description") or "") < USER_PROFILE_CHARS)

    return comparable


def _on_hold(entity: dict) -> bool:
    from row_bot.memory_evolution import on_hold

    return on_hold(entity)


def candidates_for(memory: NewMemory) -> list[dict]:
    """The saved memories a new fact is compared with: the one with its name, then the closest in meaning.

    A document's facts are compared only with other documents' and a chat's only with the person's own, so
    a document never rewrites or knocks out something the person said. ``self_knowledge`` memories (Learning
    lessons among them) are never candidates. The person's own record is a
    candidate only while it is short, and only for a fact about the person. A fact learned in one project is
    never compared with another project's memories (P5).
    """
    import row_bot.knowledge_graph as kg

    found: dict[str, dict] = {}
    comparable = _comparable(memory)
    # Each lookup is told what can be compared, so nothing else (another project's memories, an older version)
    # takes the place of a memory that can.
    if named := kg.find_by_subject(None, memory.subject, comparable):
        found[named["id"]] = named
    try:
        stats: dict = {}
        hits = kg.semantic_search(f"{memory.subject}: {memory.content}", top_k=RECONCILE_CANDIDATES + 1,
                                  threshold=0.0, stats=stats, accept=comparable,
                                  calibrated_min=CANDIDATE_CALIBRATED_MIN)
    except Exception:
        logger.debug("Reconcile candidates: matching by meaning is unavailable", exc_info=True)
        hits = []
        stats = {}
    mean = stats.get("mean")
    for hit in hits:
        score = float(hit.get("score") or 0)
        if mean is not None and mean < 1.0:
            if (score - mean) / (1.0 - mean) < CANDIDATE_CALIBRATED_MIN:
                continue
        elif score < 0.8:
            continue
        found.setdefault(hit["id"], hit)
    return list(found.values())[:RECONCILE_CANDIDATES]


def kg_props(entity: dict) -> dict:
    raw = entity.get("properties") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except (TypeError, ValueError):
            raw = {}
    return raw if isinstance(raw, dict) else {}


def _answer():
    from row_bot.providers.background import json_object, structured_answer

    decision = json_object({
        "fact": {"type": "integer"},
        "action": {"type": "string", "enum": sorted(_ACTIONS)},
        "memory_id": {"type": "string", "description": "The saved memory updated, replaced or matched; empty for add."},
        "subject": {"type": "string", "description": "For add: a short specific subject; otherwise empty."},
        "text": {"type": "string", "description": "For update: the memory rewritten; otherwise empty."},
    })
    return structured_answer("memory_reconcile", {"decisions": {"type": "array", "items": decision}})


def _shown(text: str) -> str:
    """What the model is shown of a saved memory; a longer one says it was shortened."""
    return text if len(text) <= MEMORY_TEXT_CHARS else text[:MEMORY_TEXT_CHARS].rstrip() + " … (shortened)"


def _prompt(batch: list[tuple[NewMemory, list[dict]]], today: date | None = None) -> str:
    from row_bot.prompts import MEMORY_RECONCILE_PROMPT

    items = []
    for number, (memory, candidates) in enumerate(batch, 1):
        items.append({
            "fact": number,
            "category": memory.category,
            "subject": memory.subject,
            "text": memory.content[:MEMORY_TEXT_CHARS],
            "saved": [{
                "memory_id": entity["id"],
                "category": entity.get("entity_type", ""),
                "subject": entity.get("subject", ""),
                "text": _shown(entity.get("description") or ""),
                "saved_on": str(entity.get("updated_at") or "")[:10],
            } for entity in candidates],
        })
    return MEMORY_RECONCILE_PROMPT.format(
        today=(today or date.today()).isoformat(),
        limit=MEMORY_TEXT_CHARS,
        items=json.dumps(items, ensure_ascii=False, indent=1),
    )


def _decide(batch: list[tuple[NewMemory, list[dict]]], *, invoke: Callable[[str], str] | None,
            purpose: str, today: date | None = None) -> dict[int, dict]:
    """The model's decision for each fact of *batch*, by its number (1-based). Raises when it can't answer."""
    from langchain_core.messages import HumanMessage
    from row_bot.providers.background import active_turn_ids, invoke_background, list_field

    prompt = _prompt(batch, today)
    try:
        if invoke is not None:
            raw = invoke(prompt) or ""
        else:
            thread_id, generation_id = active_turn_ids()
            raw = invoke_background(purpose, [HumanMessage(content=prompt)], answer=_answer(),
                                    thread_id=thread_id, generation_id=generation_id)
    except Exception as exc:
        raise ReconcileUnavailable(f"The model did not answer ({type(exc).__name__})") from exc
    decisions = list_field(raw, "decisions")
    if decisions is None:
        raise ReconcileUnavailable("The model's answer held no decisions")
    by_fact: dict[int, dict] = {}
    for decision in decisions:
        if isinstance(decision, dict):
            try:
                by_fact.setdefault(int(decision.get("fact")), decision)
            except (TypeError, ValueError):
                continue
    return by_fact


def _contained(memory: NewMemory, candidates: list[dict]) -> dict | None:
    """A saved memory with the fact's name that already says it, word for word."""
    content = _words(memory.content)
    for entity in candidates:
        if _norm(entity.get("subject")) == _norm(memory.subject) and content in _words(entity.get("description")):
            return entity
    return None


def _longer_than_shown(entity: dict) -> bool:
    return len(entity.get("description") or "") > MEMORY_TEXT_CHARS


# Near-duplicates (P2: memories 1.2-4x as many, and a near neighbour outranked the right one). One fact
# covers another when it says everything the other says: every word of the other (after common words
# and simple endings), numbers included, and the other has enough words to tell. Kept strict on purpose:
# two facts that each say something the other doesn't ("painted a horse", "painted a sunset") never
# cover each other, so distinct facts are never merged; only a fact that adds nothing, or one that
# says all the other does and more, is merged.
NEAR_DUPLICATE_MIN_WORDS = 3
_FACT_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "for", "from", "has", "have", "he", "her", "his",
    "in", "is", "it", "its", "of", "on", "or", "she", "that", "the", "their", "they", "this", "to", "was",
    "were", "with", "user", "users",
})


def fact_words(text: str) -> frozenset[str]:
    """The words a fact is compared by: lower case, without common words, simple endings stripped
    ("attends" and "attending" are one word); numbers kept whole."""
    words: set[str] = set()
    for word in re.findall(r"[a-z0-9]+", str(text or "").lower()):
        if word in _FACT_STOPWORDS:
            continue
        if not word.isdigit():
            for ending in ("ing", "ed", "s"):
                if len(word) > len(ending) + 2 and word.endswith(ending):
                    word = word[: -len(ending)]
                    break
        words.add(word)
    return frozenset(words)


def covers(fuller: str, other: str) -> bool:
    """Whether the fact *fuller* says what *other* says (the same fact, as specific or more)."""
    other_words = fact_words(other)
    return len(other_words) >= NEAR_DUPLICATE_MIN_WORDS and other_words <= fact_words(fuller)


def _same_entity(subject: str, other_subject: str) -> bool:
    """Two subjects of one thing: the same name, or names sharing a word ("Painting", "Melanie's painting")."""
    return _norm(subject) == _norm(other_subject) or bool(fact_words(subject) & fact_words(other_subject))


def _near_duplicate(memory: NewMemory, candidates: list[dict]) -> tuple[str, dict] | None:
    """("skip", saved) when a saved memory of the same kind and thing already says the fact, or ("update",
    saved) when the fact says all the saved one does and more; None otherwise. A saved memory longer than
    the model is shown is never rewritten here."""
    for entity in candidates:
        if (str(entity.get("entity_type") or "") != memory.category or _is_person(entity)
                or _is_lesson(memory.category) or _is_lesson(entity.get("entity_type", ""))):
            continue
        if not _same_entity(memory.subject, entity.get("subject", "")):
            continue
        saved = entity.get("description") or ""
        if covers(saved, memory.content):
            return "skip", entity
        if covers(memory.content, saved) and not _longer_than_shown(entity):
            return "update", entity
    return None


def _without_batch_duplicates(memories: list[NewMemory]) -> list[NewMemory]:
    """The batch's facts, a fact another of the same kind and thing in the batch covers left out
    (the fuller one is kept; of two that say the same, the first)."""
    kept: list[NewMemory] = []
    for memory in memories:
        if is_user_subject(memory.subject) or _is_lesson(memory.category):
            kept.append(memory)
            continue
        twin = next((other for other in kept if other.category == memory.category and not is_user_subject(other.subject)
                     and not _is_lesson(other.category)
                     and _same_entity(other.subject, memory.subject)
                     and (covers(other.content, memory.content) or covers(memory.content, other.content))), None)
        if twin is None:
            kept.append(memory)
        elif covers(memory.content, twin.content) and not covers(twin.content, memory.content):
            kept[kept.index(twin)] = memory  # this one says more
    return kept


def _fuller(memory: NewMemory, candidates: list[dict]) -> dict | None:
    """A saved memory with the fact's name whose whole text the fact repeats and adds to."""
    content = _words(memory.content)
    for entity in candidates:
        saved = _words(entity.get("description"))
        if _norm(entity.get("subject")) == _norm(memory.subject) and saved and saved in content:
            return entity
    return None


def plan(memories: list[NewMemory], *, invoke: Callable[[str], str] | None = None,
         purpose: str = "memory_reconcile", today: date | None = None) -> list[tuple[str, NewMemory, dict | None, str]]:
    """What to do with each new fact, without writing: (action, fact, saved memory, text or subject).

    For ``add`` the last item is the subject to save under; for ``update`` the rewritten text. A reply that
    names a memory that was not offered, or an action it can't do, adds the fact as its own memory: nothing
    the person said is dropped. Raises ``ReconcileUnavailable`` when the model gives no usable reply, before
    anything is written, so the caller can try again later. *today* is the date the facts were said
    (a conversation's own date, for extraction); today's when not given.
    """
    planned: list[tuple[str, NewMemory, dict | None, str]] = []
    pending: list[tuple[NewMemory, list[dict]]] = []
    for memory in memories:
        _about_the_person(memory)
    for memory in _without_batch_duplicates(memories):
        if _is_lesson(memory.category):
            # A self_knowledge memory (Learning's lessons point at them) is never merged into another, so it is
            # added as it is; only Learning changes one. Nothing is merged into one either (candidates_for).
            planned.append(("add", memory, None, memory.subject.strip()))
            continue
        candidates = candidates_for(memory)
        same = _contained(memory, candidates)
        fuller = _fuller(memory, candidates)
        near = None if same is not None or fuller is not None else _near_duplicate(memory, candidates)
        if same is not None:
            planned.append(("skip", memory, same, ""))
        elif fuller is not None:
            planned.append(("update", memory, fuller, memory.content))
        elif near is not None:
            # Very close to a saved memory of the same thing: merged into it, not added beside it.
            action, target = near
            planned.append((action, memory, target, memory.content if action == "update" else ""))
        elif not candidates and not is_user_subject(memory.subject):
            planned.append(("add", memory, None, memory.subject.strip()))
        else:
            # What waits for the person's review is compared here, by its words, and never shown to a model.
            candidates = [entity for entity in candidates if not _on_hold(entity)]
            if candidates or is_user_subject(memory.subject):
                pending.append((memory, candidates))
            else:
                planned.append(("add", memory, None, memory.subject.strip()))
    for start in range(0, len(pending), RECONCILE_BATCH):
        batch = pending[start:start + RECONCILE_BATCH]
        decisions = _decide(batch, invoke=invoke, purpose=purpose, today=today)
        for number, (memory, candidates) in enumerate(batch, 1):
            decision = decisions.get(number) or {}
            action = str(decision.get("action") or "").strip().lower()
            offered = {entity["id"]: entity for entity in candidates}
            target = offered.get(str(decision.get("memory_id") or "").strip())
            text = " ".join(str(decision.get("text") or "").split())
            if action in {"update", "supersede"} and target is not None and _longer_than_shown(target):
                # The model saw only the start of this memory: rewriting it would cut the rest, and replacing
                # it would hide all of it (a long record, such as a log a workflow keeps). Kept as it is.
                planned.append(("add", memory, None, _add_subject(memory, str(decision.get("subject") or ""))))
            elif target is not None and (
                    action == "update" and (text or _is_person(target))
                    and not corrects(target.get("description") or "", text)
                    or action == "supersede" and (
                        _is_person(target) or not replaces(target.get("description") or "", memory.content))):
                # It says something else too, which the rewrite or the new fact doesn't: it keeps all of it, and says
                # the new fact after it (U90). The person's own record is never replaced.
                planned.append(_kept_with(memory, target, changes=action == "supersede"))
            elif action == "update" and target is not None and text:
                planned.append(("update", memory, target, text[:MEMORY_TEXT_CHARS * 2]))
            elif action == "supersede" and target is not None:
                planned.append(("supersede", memory, target, _add_subject(memory, str(decision.get("subject") or ""))))
            elif action == "skip" and target is not None and not leaves_out(
                    memory.content, target.get("description") or ""):
                planned.append(("skip", memory, target, ""))
            elif is_user_subject(memory.subject) and (user := next(filter(_is_person, candidates), None)) is not None:
                planned.append(_kept_with(memory, user, changes=False))
            else:
                planned.append(("add", memory, None, _add_subject(memory, str(decision.get("subject") or ""))))
    return planned


def _kept_with(memory: NewMemory, target: dict, *, changes: bool) -> tuple[str, NewMemory, dict | None, str]:
    """The plan for a fact that goes into a memory which keeps what it says; nothing when it says the fact already."""
    said = target.get("description") or ""
    text = added(said, memory.content, f"{target.get('subject') or ''} {target.get('aliases') or ''}", changes=changes)
    if text == said:
        return "skip", memory, target, ""
    if _is_person(target) and memory.content.strip() in text and said.strip() in text:
        # Only added to: the person's record takes a fact in with its names, source and chats (save_entity).
        return "add", memory, None, _add_subject(memory, "")
    return "update", memory, target, text


def _add_subject(memory: NewMemory, suggested: str) -> str:
    """The subject a new memory is saved under: never the person's own record once that is full."""
    subject = " ".join((suggested or "").split())[:80] or memory.subject.strip()
    if is_user_subject(subject):
        import row_bot.knowledge_graph as kg

        subject = "User"
        user = kg.find_by_subject(None, "User")
        if user is not None and len(user.get("description") or "") >= USER_PROFILE_CHARS:
            words = memory.content.split()
            subject = " ".join(words[:6]).rstrip(".,;:") or "About the person"
    return subject


def _beside(memory: NewMemory, entity: dict | None) -> tuple[str, str] | None:
    """What to do with a fact once the memory it was to go into has changed, from the texts alone: ("skip", "") when
    it now says the fact, ("update", text) when the fact says all of it and more, None to save the fact on its own."""
    if entity is None or not _comparable(memory)(entity):
        return None
    if _contained(memory, [entity]) is not None:
        return "skip", ""
    if _fuller(memory, [entity]) is not None:
        return "update", memory.content
    near = _near_duplicate(memory, [entity])
    return None if near is None else (near[0], memory.content if near[0] == "update" else "")


def _add(memory: NewMemory, subject: str, strict: dict) -> tuple[dict, dict | None]:
    """Save a fact as its own memory, or into the person's own record, which keeps all it said: (the memory that
    holds it, that record as it was before)."""
    import row_bot.knowledge_graph as kg
    import row_bot.memory as memory_db

    person = kg.find_by_subject(None, "User") if _norm(subject) == "user" else None
    saved = memory_db.save_memory(memory.category, subject, memory.content, memory.tags,
                                  source=memory.source, properties=memory.properties, **strict)
    if memory.aliases:
        memory_db.update_memory(saved["id"], saved["content"], expected_updated_at=saved["updated_at"],
                                aliases=merged_aliases(saved.get("aliases") or "", memory.aliases), **strict)
    return saved, person if person is not None and person["id"] == saved["id"] else None


def _added(memory: NewMemory, saved: dict, person: dict | None) -> Outcome:
    """What an add really did: a fact that went into the person's record changed a memory they already had, so an
    Undo never takes it for one it can delete."""
    if person is None:
        return Outcome("add", memory, saved["id"], None, memory.content)
    return Outcome("skip" if saved["content"] == person["description"] else "update", memory, saved["id"], person,
                   saved["content"])


def _supersede(target: dict, saved_id: str, actor: str, strict: dict) -> bool:
    """Mark *target* replaced by the newer memory, unless it was edited or deleted since it was compared."""
    import row_bot.knowledge_graph as kg
    import row_bot.memory_evolution as memory_evo

    now, saved = kg.get_entity(target["id"]), kg.get_entity(saved_id)
    if now is None or saved is None or now["updated_at"] != target.get("updated_at"):
        return False
    old, _new = memory_evo.mark_superseded(
        target["id"], saved_id, reason="A newer statement replaces it", expected_entities=(now, saved),
        # A save in a chat is Row-Bot's to journal: the person replaced nothing by hand.
        actor="chat" if actor == "manual" else actor, **strict)
    return old is not None


def apply(planned: list[tuple[str, NewMemory, dict | None, str]], *, actor: str = "extraction",
          validate: Callable[[], None] | None = None, stop: Callable[[], bool] | None = None) -> list[Outcome]:
    """Write what ``plan`` decided. A replaced memory is kept, marked superseded by the new one. Once *stop*
    says so, nothing more is written.

    A memory that changed since it was compared (the model may have taken minutes, and the person can edit it
    meanwhile) is never overwritten: the fact is compared with what it says now, or saved on its own."""
    import row_bot.knowledge_graph as kg
    import row_bot.memory as memory_db
    import row_bot.memory_evolution as memory_evo
    from row_bot import memory_origins, project_memory

    strict = {"validate": validate} if validate is not None else {}
    outcomes: list[Outcome] = []
    for action, memory, target, value in planned:
        if stop is not None and stop():
            break
        if validate is not None:
            validate()
        if action == "supersede" and target is not None:
            # The newer statement takes the replaced memory's scope: a general fact stays general (P5).
            memory.properties = project_memory.keep_scope(dict(memory.properties or {}), target)
        if action in {"add", "supersede"}:
            saved, person = _add(memory, value or memory.subject, strict)
            replaced = action == "supersede" and target is not None and _supersede(target, saved["id"], actor, strict)
            outcomes.append(Outcome("supersede", memory, saved["id"], target, memory.content) if replaced
                            else _added(memory, saved, person))
            continue
        assert target is not None
        done: Outcome | None = None
        for _attempt in range(3):
            aliases = merged_aliases(target.get("aliases") or "", memory.aliases)
            # Where the memory was first learned stays as it is: this fact's own source is only added to its list.
            told_by = memory_evo.json_props(kg_props(target).get("source_context") or {}).get("actor")
            properties = memory_evo.merge_properties(
                target.get("properties", {}), memory_origins.without_labels(memory.properties),
                source=target.get("source", ""), entity_type=target.get("entity_type", ""),
                actor=None if told_by else actor, high_authority=actor == "manual",
            )
            project_memory.keep_scope(properties, target)
            if _on_hold(target):  # Saying it again, or more of it, is not the review it waits for.
                properties.update({key: kept for key, kept in memory_evo.get_properties(target).items()
                                   if key in ("status", "review_reason", "review_candidate")})
            text = value if action == "update" else (target.get("description") or "")
            # A memory known only from Google that the person (or another source) now states too is theirs from now
            # on: disconnecting Google no longer deletes it (A1).
            # Known from another Google account too: it goes when every account it came from is removed (EC-G4).
            held = str(target.get("source") or "")
            owned = (({"source": memory.source} if not is_google_source(memory.source)
                      else {"source": merged_source(held, memory.source)}
                      if merged_source(held, memory.source) != held else {})
                     if is_google_source(held) else {})
            if memory_db.update_memory(target["id"], text, properties=properties,
                                       expected_updated_at=str(target.get("updated_at") or ""),
                                       origin=memory_origins.of_new(memory.source, memory.properties),
                                       **({"aliases": aliases} if aliases != (target.get("aliases") or "") else {}),
                                       **owned, **strict) is not None:
                done = Outcome(action, memory, target["id"], target, text)
                break
            target = kg.get_entity(target["id"])
            again = _beside(memory, target)
            if again is None:
                break
            action, value = again
        if done is None:
            done = _added(memory, *_add(memory, _add_subject(memory, ""), strict))
        outcomes.append(done)
    return outcomes


def merged_aliases(old: str, new: str) -> str:
    names = [name.strip() for name in old.split(",") if name.strip()]
    seen = {name.lower() for name in names}
    for name in (part.strip() for part in new.split(",")):
        if name and name.lower() not in seen:
            names.append(name)
            seen.add(name.lower())
    return ", ".join(names)


def reconcile(memories: list[NewMemory], *, actor: str = "extraction", invoke: Callable[[str], str] | None = None,
              purpose: str = "memory_reconcile", validate: Callable[[], None] | None = None,
              today: date | None = None, stop: Callable[[], bool] | None = None) -> list[Outcome]:
    """Decide and write: ``plan`` then ``apply``."""
    return apply(plan(memories, invoke=invoke, purpose=purpose, today=today), actor=actor, validate=validate,
                 stop=stop)
