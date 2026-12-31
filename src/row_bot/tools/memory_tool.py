"""Memory tool — save, search, list, update, delete, link, and explore memories.

Exposes multiple LangChain sub-tools so the agent can manage a persistent
personal knowledge graph across conversations.  Categories: person, preference,
fact, event, place, project, organisation, concept, skill, media.

v3.6+: Two new sub-tools — ``link_memories`` (create relations between
entities) and ``explore_connections`` (traverse the knowledge graph).
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, BeforeValidator, Field

from row_bot.tool_outputs import bounded, compact_json
from row_bot.tools.base import BaseTool
from row_bot.tools import registry
import row_bot.memory as memory_db
import row_bot.knowledge_graph as kg
import row_bot.memory_evolution as memory_evo
from row_bot import memory_origins, memory_switch, project_memory
from row_bot.prompts import from_an_example


# ── Pydantic schemas for structured input ────────────────────────────────────

# What each category is for, and when to save, link or update, is in the system prompt's MEMORY
# GUIDELINES; the schemas carry only the closed set of categories.
MemoryCategory = Literal[tuple(sorted(kg.VALID_CATEGORIES))]  # type: ignore[valid-type]
# A model may send null for a value it leaves out. The schema it reads stays as it is.
_Tags = Annotated[str, BeforeValidator(lambda value: "" if value is None else value)]
_Hops = Annotated[int, BeforeValidator(lambda value: 1 if value is None else value)]
_LIST_MEMORIES_CHARS = 40_000  # Beyond this the list is saved, and read on with read_tool_output.


class _SaveMemoryInput(BaseModel):
    category: MemoryCategory  # type: ignore[valid-type]
    subject: str = Field(description="Short name, e.g. 'Mom', 'Python 3.13'.")
    content: str = Field(description="e.g. 'Mom's birthday is <date>'.")
    tags: _Tags = Field(default="", description="Comma-separated.")


class _SearchMemoryInput(BaseModel):
    query: str
    category: MemoryCategory | None = Field(default=None, description="Only this category.")  # type: ignore[valid-type]


class _ListMemoriesInput(BaseModel):
    category: MemoryCategory | None = Field(  # type: ignore[valid-type]
        default=None,
        description="Only this category. Omit to list all.",
    )


class _UpdateMemoryInput(BaseModel):
    # A field left out keeps its value (the tool description says so).
    memory_id: str = Field(description="From recall, search_memory or list_memories.")
    content: str = Field(description="All its new text.")
    subject: str | None = None
    entity_type: MemoryCategory | None = None  # type: ignore[valid-type]
    aliases: str | None = Field(default=None, description="Comma-separated.")
    tags: str | None = Field(default=None, description="Comma-separated.")


class _DeleteMemoryInput(BaseModel):
    memory_id: str = Field(description="From recall or search_memory.")


class _LinkMemoriesInput(BaseModel):
    source_id: str = Field(description="Source entity: its subject name (preferred, e.g. 'Bob') or ID.")
    target_id: str = Field(description="Target entity: its subject name (e.g. 'User') or ID.")
    relation_type: str = Field(description="snake_case relation, e.g. 'father_of', 'lives_in', 'works_on'.")


class _ExploreConnectionsInput(BaseModel):
    entity_id: str = Field(description="Entity to explore: its subject name (preferred, e.g. 'User') or ID.")
    hops: _Hops = Field(default=1, description="How far to go: 1 for direct links, up to 3.")


# ── Contradiction detection ──────────────────────────────────────────────────

_CONTRADICTION_PROMPT = """\
You are checking whether two pieces of information about "{subject}" contradict each other.

Existing: {old_content}
New: {new_content}

Do these contain contradictory facts (e.g. different dates, numbers, names, \
or mutually exclusive statements about the same attribute)?

If YES, reply with a single short sentence describing the conflict.
If NO (they are compatible or additive), reply with exactly: NO"""

_CONFLICT_FALLBACK = "The new information conflicts with what is already saved."


def _contradiction_answer():
    from row_bot.providers.background import structured_answer

    return structured_answer("contradiction_check", {
        "contradiction": {"type": "boolean",
                          "description": "True when the two pieces of information contradict each other."},
        "conflict": {"type": "string",
                     "description": "One short sentence describing the conflict, or an empty string."},
    })


def _contradiction_verdict(raw) -> str | None:
    """The conflict sentence, or None: from a schema reply, else from "NO" / a sentence."""
    from row_bot.providers.background import parse_json_object

    if isinstance(raw, list):
        raw = " ".join(
            b.get("text", "") if isinstance(b, dict) else str(b)
            for b in raw
        )
    raw = str(raw or "").strip()
    parsed = parse_json_object(raw)
    if parsed is not None and "contradiction" in parsed:
        flag = parsed.get("contradiction")
        if not (flag is True or str(flag).strip().lower() in {"true", "yes"}):
            return None
        return str(parsed.get("conflict") or "").strip() or _CONFLICT_FALLBACK
    if raw.upper().startswith("NO"):
        return None
    return raw


def _check_contradiction(old_content: str, new_content: str, subject: str, *, invoke=None, validate=None) -> str | None:
    """Return a conflict description if old and new content contradict, else None.

    Without ``invoke`` this is a background call (WP C1): the running turn's
    model (the default model outside a turn), the lowest reasoning effort and
    a short output cap.
    """
    try:
        if validate is not None:
            validate()
        from langchain_core.messages import HumanMessage

        prompt = _CONTRADICTION_PROMPT.format(
            subject=subject,
            old_content=old_content,
            new_content=new_content,
        )
        if invoke is not None:
            raw = invoke(prompt) or ""
        else:
            from row_bot.providers.background import active_turn_ids, invoke_background

            thread_id, generation_id = active_turn_ids()
            raw = invoke_background(
                "contradiction",
                [HumanMessage(content=prompt)],
                answer=_contradiction_answer(),
                thread_id=thread_id,
                generation_id=generation_id,
            )
        if validate is not None:
            validate()
        return _contradiction_verdict(raw)
    except Exception:
        if validate is not None or invoke is not None:
            raise
        # On failure, allow the merge to proceed (no false blocks)
        return None


# ── Incognito chats (N11) ────────────────────────────────────────────────────

_CARD_CHARS = 4096  # What an incognito chat's card shows (approval_projection): nothing past it is ever approved.
INCOGNITO_NOT_SAVED = "Not saved: this chat is incognito, and the person chose not to save this to memory."


def _incognito_hold(tool: str, arguments: dict, text: str) -> str | None:
    """In an incognito chat only the person saves to memory: a card with the exact text, under every level.

    The reviewer never approves it and Hands-off never skips it. None when the write may go on
    (the chat is not incognito, or the person chose Save); otherwise what the tool answers.
    """
    from row_bot.threads import incognito_state
    from row_bot.tool_outputs import current_thread_id

    thread_id = current_thread_id()
    if not thread_id or not incognito_state(thread_id).incognito:
        return None
    from row_bot.tools.approval_gate import (
        INCOGNITO_MEMORY_QUESTION,
        INCOGNITO_MEMORY_REASON,
        call_binding,
        person_approval,
        with_approval,
    )

    if len(text) > _CARD_CHARS:
        return (f"Not saved: this chat is incognito, and the text is longer than its card can show "
                f"({_CARD_CHARS:,} characters). The person can save it in Knowledge.")
    payload = {"tool": tool, "label": "Save to memory", "description": text, "args": arguments,
               "question": INCOGNITO_MEMORY_QUESTION, "memory_save": {"text": text}}
    approved, line = person_approval(payload, binding=call_binding(tool, arguments), reason=INCOGNITO_MEMORY_REASON)
    return None if approved else with_approval(line, INCOGNITO_NOT_SAVED)


# ── Payment chats (PAY2) ─────────────────────────────────────────────────────

PAYMENT_NOT_SAVED = ("Not saved: this names a payment from this chat (its shop or total), and Row-Bot saves those only "
                     "when the person asks in their own words. Don't save it in other words. If they asked you to keep "
                     "it, tell them it wasn't saved.")
# How far a chat's delegated agents are followed, up and down (as ``threads.mark_payment_asked`` walks up).
_CHAIN_HOPS = 8
_CHAIN_CHATS = 64
# The person's own words asking to keep something; a model's paraphrase never counts.
_ASKED_TO_REMEMBER = re.compile(
    r"\b(remember|memori[sz]e|save (?:it|this|that)|note (?:it|this|that)|make a note|keep (?:it|this|that) in mind|"
    r"don'?t forget|do not forget)\b", re.IGNORECASE)


def _payment_chats(chat_id: str) -> list[str]:
    """*chat_id* and every chat in its delegated-agent tree: the chats that started it, up to the person's own,
    and every helper agent started from those. A helper's payment is kept with the helper's chat."""

    from row_bot import agent_runs

    root, seen = chat_id, {chat_id}
    for _ in range(_CHAIN_HOPS):
        # A helper agent's chat has its run, which names the chat that started it; the person's own has none.
        parent = str((agent_runs.get_agent_run_for_thread(root) or {}).get("parent_thread_id") or "")
        if not parent or parent in seen:
            break
        root = parent
        seen.add(root)
    chats, level = [root], [root]
    for _ in range(_CHAIN_HOPS):
        level = [str(run.get("thread_id") or "") for tid in level
                 for run in agent_runs.list_agent_runs(parent_thread_id=tid, limit=_CHAIN_CHATS)]
        level = [tid for tid in dict.fromkeys(level) if tid and tid not in chats]
        if not level:
            break
        chats += level[:_CHAIN_CHATS - len(chats)]
        if len(chats) >= _CHAIN_CHATS:
            break
    return list(dict.fromkeys([chat_id, *chats]))


def _payment_terms(chat_id: str) -> list[str]:
    """The shops (host and the name the shop gives itself) and totals of the payments asked in *chat_id* or its
    delegated agents' chats, as a memory might name them."""

    from row_bot.payments import store
    from row_bot.threads import payment_asked

    terms: list[str] = []
    for chat in _payment_chats(chat_id):
        if not payment_asked(chat):
            continue
        for payment in store.in_chat(chat):
            host = payment.payee.host.lower()
            terms += [host, host.removeprefix("www."), payment.payee.name.strip().lower(), payment.total.words(),
                      f"{payment.total.amount}"]
    return [term for term in dict.fromkeys(terms) if len(term) >= 3]


def _persons_own_words() -> str:
    """What the person wrote in the running turn ("" when the turn holds no message of theirs)."""

    from row_bot.agent import current_turn_messages
    from row_bot.approval_review import person_messages

    found = person_messages(current_turn_messages(), limit=1)
    return found[-1] if found else ""


def _payment_hold(*texts: str) -> str | None:
    """In a chat where a payment was asked about, from the ask on: a memory naming one of its payments (the shop
    or the total) is saved only when the person's own message in this turn asks to remember. None when the save
    may go on; otherwise what the tool answers. Every other chat, and a payment chat before its ask, are as ever."""

    from row_bot.threads import payment_asked
    from row_bot.tool_outputs import current_thread_id

    chat_id = current_thread_id()
    if not chat_id or not payment_asked(chat_id):
        return None
    text = " ".join(texts).lower()
    named = any(re.search(rf"(?<![\w.]){re.escape(term.lower())}(?![\w])", text) for term in _payment_terms(chat_id))
    if not named or _ASKED_TO_REMEMBER.search(_persons_own_words()):
        return None
    return PAYMENT_NOT_SAVED


# ── What a chat was shown of a memory ────────────────────────────────────────

# How recall writes an email or a phone number it leaves out (memory_policy.recalled_text).
_MASKED = re.compile(r"\[(?:email|phone)\]")
# How a refused update starts: the chat shows the person a quiet line for it (conversation_traces._REQUEST_TO_FIX).
NOT_CHANGED = "Memory not changed yet: "
_ONLY_AN_EXAMPLE = "that is an example from your instructions, not something the person said."


def _masks_added(text: str, saved: str) -> bool:
    """Whether *text* holds a stand-in for words left out that is neither saved so nor the person's own."""
    return len(_MASKED.findall(text)) > len(_MASKED.findall(saved)) and not _MASKED.search(_persons_own_words())


def _tool_result_says(result: str, memory_id: str, text: str) -> bool:
    """Whether a memory tool's result gives this memory's whole text: a search's or list's entry, or what a save,
    an update or a refused update says it holds now."""
    if f"ID: {memory_id}\n" in result and result.endswith(f"ontent: {text}"):
        return True
    try:
        entries, _end = json.JSONDecoder().raw_decode(result)
    except ValueError:
        return False  # Not a list, or one cut short.
    return isinstance(entries, list) and any(
        isinstance(entry, dict) and entry.get("id") == memory_id and entry.get("content", "") == text
        for entry in entries)


def _was_shown_whole(memory: dict) -> bool:
    """Whether this chat was shown all of what a memory says now, where the model still has it: in a recall since the
    last summary, or a tool's result in this turn. A recall line cut short, or with an email or a phone number left
    out, isn't all of it. Read from the chat itself, so it holds after a restart and never counts another chat."""
    from row_bot import agent
    from row_bot.turn_context import is_person_message, metadata_of

    messages = agent.current_turn_messages()
    _marker, summarized = agent._agent_summary_marker(list(messages)) if messages else ("", 0)  # noqa: SLF001
    turn = max((index for index, message in enumerate(messages) if is_person_message(message)), default=0)
    text = memory["content"]
    line = f"- [id={memory['id']}] [{memory['category']}] {memory['subject']}: {' '.join(text.split())}"
    for index, message in enumerate(messages[summarized:], summarized):
        content = getattr(message, "content", "")
        if not isinstance(content, str):
            continue
        if metadata_of(message) is not None:
            if any(said == line or said.startswith(f"{line} (connected via: ") for said in content.splitlines()):
                return True
        elif index > turn and getattr(message, "type", "") == "tool" and _tool_result_says(content, memory["id"], text):
            return True
    return False


def _not_changed(memory: dict, why: str) -> str:
    """The answer to an update that would have lost words: why, and the whole text, as a search shows it."""
    return (f"{NOT_CHANGED}{why} Call update_memory again with all of the text below and the correction made in it.\n"
            f"ID: {memory['id']}\nSubject: {memory['subject']}\nType: {memory['category']}\n"
            f"Content: {memory['content']}")


# ── Tool functions ───────────────────────────────────────────────────────────

def _chat_project() -> str | None:
    """The project of the chat this tool runs in, or ``""``; None when it can't be read."""
    from row_bot.tool_outputs import current_thread_id

    return project_memory.chat_project(current_thread_id() or "")


def _left_out_note(scopes: project_memory.Scopes, project_id: str | None) -> str:
    """What to add when memories were left out because where they belong couldn't be read, or ``""``."""
    if project_id is None or (project_id and scopes.unreadable):
        return ("\nNote: some memories were left out, because Row-Bot couldn't read which projects they belong to "
                "just now. One of them may answer this.")
    return ""


def _readable(scopes: project_memory.Scopes, project_id: str | None):
    """What this chat's searches and lists may take: a memory its project may recall (P5) that isn't held for the
    person's review."""
    return lambda memory: not memory_evo.on_hold(memory) and not scopes.left_out(memory, project_id)


def _held_named(name: str) -> list[dict]:
    """The memories held for review that have this very name (or alias), among those this chat may recall. The person
    can still have one changed or deleted by saying its name; the model never reads it here."""
    wanted = kg._normalize_subject(str(name or ""))  # noqa: SLF001
    if not wanted:
        return []
    return [memory for memory in kg.held_for_review(accept=project_memory.Scopes().accept(_chat_project()))
            if wanted in {kg._normalize_subject(said)  # noqa: SLF001
                          for said in (memory["subject"], *(memory.get("aliases") or "").split(","))}]


_MORE_HELD = ("Nothing changed: more than one memory held for review has that name. The person can change or delete them "
              "in Knowledge › Review.")
_HELD_HERE = "That memory is held for the person's review, so this can't use it until they decide in Knowledge › Review."
_STAYS_HELD = "It stays held for review, so it isn't recalled until the person decides in Knowledge.\n"


def _saved_in_chat() -> str:
    """The chat this save runs in, or ``""``; never an incognito one, which no memory names."""
    from row_bot.threads import incognito_state
    from row_bot.tool_outputs import current_thread_id

    chat_id = current_thread_id() or ""
    return "" if not chat_id or incognito_state(chat_id).incognito else chat_id


def _save_memory(category: str, subject: str, content: str, tags: str = "") -> str:
    """Save a new memory, or update an existing one if a near-duplicate exists."""
    held = _incognito_hold("save_memory", {"category": category, "subject": subject, "content": content,
                                           "tags": tags}, f"{subject.strip()}: {content.strip()}")
    if held is not None:
        return held
    held = _payment_hold(subject, content, tags)
    if held is not None:
        return held
    if _masks_added(content, ""):
        return ("Error: nothing was saved. [phone] and [email] stand for words recall leaves out; search_memory "
                "gives them in full.")
    if from_an_example(f"{subject} {content}", _persons_own_words()):
        return f"Error: nothing was saved: {_ONLY_AN_EXAMPLE}"
    from row_bot.google_content import saved_memory_source

    # Google's when it is saved in a chat Google's data came into (A1): disconnecting Google deletes it.
    source = saved_memory_source(lambda: bool(_ASKED_TO_REMEMBER.search(_persons_own_words())))
    project_id = _chat_project()
    if project_id is None:
        return ("Error: nothing was saved. Row-Bot couldn't read which project this chat is in, so it couldn't tell "
                "which chats may recall this. Trying again in a moment may work.")
    try:
        manual_props = memory_evo.merge_properties(
            {},
            {"status": "active"},
            source=source,
            entity_type=category,
            actor="manual",
            source_context={"actor": "manual"},
            high_authority=True,
        )
        project_memory.tag(manual_props, project_id, subject)
        if chat_id := _saved_in_chat():
            # The chat it was saved in (5.6 F2): where it came from, and forgetting that chat forgets it.
            manual_props.setdefault("source_thread_id", chat_id)
        import row_bot.memory_reconcile as memory_reconcile

        memory = memory_reconcile.NewMemory(category, subject.strip(), content.strip(), tags=tags, source=source,
                                            properties=manual_props)
        try:
            outcome = memory_reconcile.reconcile([memory], actor="manual")[0]
        except memory_reconcile.ReconcileUnavailable:
            # Without an answer it is saved as its own memory: what the person asked to keep is kept.
            outcome = memory_reconcile.apply([("add", memory, None, memory.subject)], actor="manual")[0]
        result = memory_db.get_memory(outcome.entity_id) or {}
        previous = outcome.previous or {}
        if outcome.action != "skip":
            _said_before(outcome.entity_id, previous.get("description") or "" if outcome.action == "update" else "",
                         result.get("content") or outcome.text)
        heading = {
            "add": "Memory saved successfully.",
            "update": "Memory updated (merged with an existing one).",
            "supersede": (
                "Memory saved. It replaces an older memory, kept as history: "
                f"{previous.get('subject', '')}: {str(previous.get('description', ''))[:300]}"
            ),
            "skip": "Already saved: nothing changed.",
        }[outcome.action]
        if memory_evo.on_hold(kg.get_entity(outcome.entity_id)):
            # What it says besides these words, or is called, waits for the person's review: the name is this call's.
            return f"{heading}\n{_STAYS_HELD}ID: {outcome.entity_id}\nSubject: {subject.strip()}"
        return (
            f"{heading}\n"
            f"ID: {result.get('id', outcome.entity_id)}\n"
            f"Category: {result.get('category', category)}\n"
            f"Subject: {result.get('subject', subject)}\n"
            f"Content: {result.get('content', outcome.text)}"
        )
    except (RuntimeError, ValueError) as exc:
        return f"Error: {exc}"


def _search_memory(query: str, category: str | None = None) -> str:
    """Search memories using hybrid retrieval (vectors + graph expansion + SQL LIKE)."""
    how: dict[str, object] = {}
    # In a project's chat, another project's memories stay out of the search (P5).
    project_id = _chat_project()
    scopes = project_memory.Scopes()
    cat = (category or "").lower().strip()
    # The category is chosen in the search too, so closer memories of other categories don't hide the one asked for.
    wanted = (lambda memory: memory.get("category", memory.get("entity_type", "")) == cat) if cat else None
    results = kg.retrieve_memory_candidates(query, top_k=10, threshold=0.3, diagnostics=how,
                                            accept=_readable(scopes, project_id), wanted=wanted)
    # Said only when one held for review would have been found too: this search again, among those alone.
    in_review = kg.held_for_review(cat, scopes.accept(project_id))
    held = ""
    if in_review:
        ids = {memory["id"] for memory in in_review}
        if kg.retrieve_memory_candidates(query, top_k=1, threshold=0.3, hops=0, accept=lambda m: m["id"] in ids):
            held = f"\n{memory_evo.HELD_LEFT_OUT}"
    unsearched = ""
    if how.get("semantic_status") == "fallback":
        # The search by meaning failed, which the person can fix (T34): "nothing found" would be wrong, and matches
        # by words looked like a search that works (A2). Facts only: the model takes "tell the person …" in a tool's
        # result for somebody else's instruction.
        from row_bot.memory_policy import recall_fallback_words

        unsearched = recall_fallback_words(how)
        # Only a memory this search covers (its category, this chat's project) can have been missed.
        if not results and any(_readable(scopes, project_id)(saved)
                               for saved in kg.iter_entities_snapshot(category or None)):
            return ("Error: Row-Bot couldn't search the saved memories by meaning, so one may exist that doesn't have "
                    f"these words. {unsearched}{held}")
    elif count := how.get("semantic_waiting"):
        held += ("\n1 new or changed memory isn't in the search by meaning yet, so it was looked for by its words "
                 "only. Row-Bot adds it by itself." if count == 1 else
                 f"\n{count} new or changed memories aren't in the search by meaning yet, so they were looked for by "
                 "their words only. Row-Bot adds them by itself.")
    if not results:
        return "No memories found matching that query." + held + _left_out_note(scopes, project_id)
    kg.touch_recalled([m["id"] for m in results if m.get("id")])
    entries = []
    for m in results:
        props = m.get("properties", "{}")
        if isinstance(props, str):
            try:
                props = json.loads(props or "{}")
            except (json.JSONDecodeError, TypeError):
                props = {}
        props = props if isinstance(props, dict) else {}
        score = m.get("score", "")
        status = props.get("status", "active")
        # Empty fields and the default status are left out (compact_json drops the empty ones).
        entry = {
            "id": m["id"],
            "category": m.get("category", m.get("entity_type", "")),
            "subject": m["subject"],
            "content": m.get("content", m.get("description", "")),
            "tags": m.get("tags", ""),
            "relevance": round(score, 3) if isinstance(score, float) else score,
            "source": m.get("source", ""),
            "status": "" if status == "active" else status,
            "confidence": props.get("confidence", ""),
            "tier": props.get("memory_tier", ""),
            "review_reason": props.get("review_reason", ""),
            "superseded_by": props.get("superseded_by", ""),
            "supersedes": props.get("supersedes", []),
            "updated": m.get("updated_at", "")[:16],
        }
        # Include relationship context when available (from graph expansion)
        if m.get("via") == "graph" and m.get("relations"):
            rel_strs = [f"{r['from']} → {r['type']} → {r['to']}"
                        for r in m["relations"]]
            entry["connected_via"] = "; ".join(rel_strs)
        entries.append(entry)
    found = compact_json(entries)
    if unsearched:
        found += f"\n\nFound by their words only, so others may be missing: {unsearched}"
    return found + held + _left_out_note(scopes, project_id)


def _list_memories(category: str | None = None) -> str:
    """List stored memories."""
    cat = category if category else None
    project_id = _chat_project()
    # As in a search: another project's memories stay out of a project's chat (P5).
    scopes = project_memory.Scopes()
    results = memory_db.list_memories(category=cat, accept=_readable(scopes, project_id))
    held = f"\n{memory_evo.HELD_LEFT_OUT}" if kg.held_for_review(cat, scopes.accept(project_id)) else ""
    if not results:
        return ("No memories to list." if held else "No memories stored yet." if not cat
                else f"No memories in category '{cat}'.") + held + _left_out_note(scopes, project_id)
    entries = []
    for m in results:
        entries.append({
            "id": m["id"],
            "category": m["category"],
            "subject": m["subject"],
            "content": m["content"],
            "tags": m["tags"],
            "updated": m["updated_at"][:16],
        })
    return bounded(compact_json(entries), tool_name="list_memories", max_chars=_LIST_MEMORIES_CHARS) + (
        held + _left_out_note(scopes, project_id))


def _update_memory(
    memory_id: str,
    content: str,
    subject: str | None = None,
    entity_type: str | None = None,
    aliases: str | None = None,
    tags: str | None = None,
) -> str:
    """Replace a memory's text with *content*, and only text this chat was shown whole: a recall line can be a part
    of it, and the person may have edited it since. Otherwise nothing changes, and the answer gives the whole text.

    One held for review is never shown, so what a chat says of it is added to it, and the person sees both there."""
    not_found = f"Memory '{memory_id}' not found. Use search_memory or list_memories to find the correct ID."
    if memory_db.get_memory(memory_id) is None and (held_ones := _held_named(memory_id)):
        if len(held_ones) > 1:
            return _MORE_HELD
        memory_id = held_ones[0]["id"]
    asked, said = False, content
    for _attempt in range(3):
        existing = memory_db.get_memory(memory_id)
        if existing is None:
            return not_found
        project_id = _chat_project()
        if project_memory.Scopes().left_out(existing, project_id):
            # As in a search: another project's memory isn't this chat's to read or change (P5).
            return not_found if project_id is not None else (
                f"{not_found} Row-Bot couldn't read which project this chat is in just now.")
        whole = _was_shown_whole(existing)
        unread = memory_evo.on_hold(existing) and not whole
        if from_an_example(f"{subject or ''} {said} {aliases or ''}", _persons_own_words() + (
                "" if unread else f" {existing['content']} {existing.get('aliases') or ''}")):
            # Never the memory's own text here: a chat may name one it wasn't shown.
            return f"Error: nothing was changed: {_ONLY_AN_EXAMPLE}"
        if unread:
            if _masks_added(said, ""):
                return "Error: nothing was changed. [phone] and [email] stand for words recall leaves out."
            content = existing["content"] if said.strip().lower() in existing["content"].lower() else kg.joined_text(
                existing["content"], said.strip())
        elif _masks_added(content, existing["content"]):
            return _not_changed(existing, "[phone] and [email] stand for words that were left out of what recall "
                                          "showed, and would have replaced them.")
        if not whole and not unread:
            return _not_changed(existing, "this chat hasn't been shown all of what it says now, and the update would "
                                          "have replaced all of it.")
        if not asked:
            held = _incognito_hold(
                "update_memory",
                {"memory_id": memory_id, "content": content, "subject": subject, "entity_type": entity_type,
                 "aliases": aliases, "tags": tags},
                f"{(subject or existing['subject']).strip()}: {content.strip()}\n\n"
                f"Replaces: {existing['subject']}: {existing['content']}",
            )
            if held is not None:
                return held
            asked = True
            continue  # Read again: the person may have taken a while to answer.
        if kg.is_the_person(existing):
            import row_bot.memory_reconcile as memory_reconcile

            # A name for the person is one of their record's names: it never renames it, nor drops another name.
            named = "" if subject is None or memory_reconcile.is_user_subject(subject) else subject
            aliases = memory_reconcile.merged_aliases(existing.get("aliases") or "", f"{named},{aliases or ''}")
            subject = None
        props = memory_evo.changed_in_chat_properties(existing, entity_type=entity_type, unread=unread)
        result = memory_db.update_memory(memory_id, content, subject=subject, category=entity_type, aliases=aliases,
                                         tags=tags, properties=props, expected_updated_at=existing["updated_at"],
                                         origin=memory_origins.chat(_saved_in_chat()))
        if result is not None:
            break
    else:
        return f"{NOT_CHANGED}it kept changing while this was saved. Try again."
    old_status = memory_evo.normalize_status(memory_evo.get_properties(existing).get("status"))
    memory_evo.append_journal("changed_in_chat", entity_id=memory_id, actor="chat", reason="memory_tool_update",
                              source=result.get("source", "live"), old_status=old_status, new_status=props["status"])
    if not unread:
        _note_unasked(memory_id, existing["content"])
    if unread:
        return (f"Memory updated successfully.\n{_STAYS_HELD}This was added to what it said, which isn't shown here "
                f"until then.\nID: {result['id']}")
    waits = {"archived": "It stays archived, so it isn't recalled until the person restores it in Knowledge.\n",
             "needs_review": _STAYS_HELD}
    return (
        f"Memory updated successfully.\n{waits.get(props['status'], '')}"
        f"ID: {result['id']}\n"
        f"Subject: {result['subject']}\n"
        f"Type: {result.get('category', result.get('entity_type', ''))}\n"
        f"New content: {result['content']}"
    )


def _said_before(memory_id: str, said: str, now: str) -> str:
    """What the memory said before this reply first wrote it. An incognito chat keeps nothing."""
    from row_bot import unasked_changes
    from row_bot.agent import current_turn_messages
    from row_bot.approval_review import is_persons_own

    chat_id = _saved_in_chat()
    asked = next((message for message in reversed(current_turn_messages()) if is_persons_own(message)), None)
    if not chat_id or asked is None:
        return said
    return unasked_changes.before_reply(memory_id, (chat_id, asked.id or str(asked.content)), said, now)


def _note_unasked(memory_id: str, said: str) -> None:
    """What this update changed or left out though the person said nothing of it, for the chat's own line about it
    (U92). The model isn't told, and an incognito chat keeps nothing."""
    from row_bot import unasked_changes
    from row_bot.agent_budget import current_tool_call_id

    asked, chat_id, saved = _persons_own_words(), _saved_in_chat(), kg.get_entity(memory_id)
    if asked.strip() and chat_id and saved is not None:
        said = _said_before(memory_id, said, saved["description"])
        unasked_changes.note({"description": said}, saved, asked, conversation_id=chat_id,
                             call_id=current_tool_call_id())


def _settle_delete(arguments: dict) -> dict:
    """The call with the ID of the one memory held for review that it names, so that its card shows the person which
    one goes and the approval's record goes with it."""
    given = str(arguments.get("memory_id") or "")
    if memory_db.get_memory(given) is None and len(held_ones := _held_named(given)) == 1:
        return {**arguments, "memory_id": held_ones[0]["id"]}
    return arguments


def _delete_refusal(arguments: dict) -> str:
    """Why a delete can't run, said before anyone is asked: a card for an ID that is no memory has nothing to name,
    so nobody could judge it. Empty when it names a memory."""
    given = str(arguments.get("memory_id") or "")
    if memory_db.get_memory(given) is not None:
        return ""
    if _held_named(given):
        return _MORE_HELD
    if kg.is_relation(given):
        return (f"Nothing was deleted: '{given}' is the ID of a link between two memories, not of a memory. No tool "
                "removes a link; the person can, with Edit memory on either memory in Knowledge.")
    return (f"Nothing was deleted: no memory has the ID '{given}'. Use search_memory or list_memories to find the "
            "correct ID.")


def _delete_memory(memory_id: str) -> str:
    """Delete a memory by ID, or one held for review by its name."""
    memory_id = _settle_delete({"memory_id": memory_id})["memory_id"]
    if memory_db.delete_memory(memory_id):
        from row_bot.memory_traces import STAYS_IN_CHAT

        return f"Memory '{memory_id}' deleted. {STAYS_IN_CHAT}"
    return _delete_refusal({"memory_id": memory_id}) or f"Memory '{memory_id}' not found."


_delete_memory.row_bot_settles = _settle_delete  # type: ignore[attr-defined]
_delete_memory.row_bot_refuses_first = _delete_refusal  # type: ignore[attr-defined]


def _resolve_entity(name_or_id: str) -> dict | None:
    """Resolve an entity by subject name (preferred) or hex ID, among those this chat may recall (P5) that aren't
    held for review."""
    recallable = _readable(project_memory.Scopes(), _chat_project())

    # Try by name first (most common path for the agent)
    entity = kg.find_by_subject(entity_type=None, subject=name_or_id, accept=recallable)
    if entity:
        return entity
    # Fall back to direct ID lookup
    entity = kg.get_entity(name_or_id)
    if entity and recallable(entity):
        return entity
    return None


def _not_resolved(name_or_id: str, what: str) -> str:
    """Why an entity can't be used: held for review, or not found."""
    if _held_named(name_or_id) or memory_evo.on_hold(kg.get_entity(name_or_id)):
        return _HELD_HERE
    return f"{what} '{name_or_id}' not found. Use search_memory or list_memories to find the correct name or ID."


# Names for the person themselves. Linking to one links to the canonical "User" entity, made the first
# time it is needed, as document and chat extraction make it (M15).
_USER_NAMES = frozenset({"user", "the user", "me", "myself"})


def _resolve_end(name_or_id: str) -> dict | None:
    """One end of a link: an entity by name or ID, or the person's own entity for "User" or "me"."""
    entity = _resolve_entity(name_or_id)
    if entity is None and kg._normalize_subject(str(name_or_id)) in _USER_NAMES:  # noqa: SLF001
        entity = kg.get_entity(kg._ensure_user_entity())  # noqa: SLF001
    return entity


def _link_memories(source_id: str, target_id: str, relation_type: str) -> str:
    """Create a relationship between two memories in the knowledge graph."""
    import time

    held = _incognito_hold("link_memories", {"source_id": source_id, "target_id": target_id,
                                             "relation_type": relation_type},
                           f"{source_id} {relation_type.replace('_', ' ')} {target_id}")
    if held is not None:
        return held
    try:
        # Resolve by name or ID
        source_entity = _resolve_end(source_id)
        target_entity = _resolve_end(target_id)
        if not source_entity:
            # Retry once after a short delay — the entity may have been
            # created by a parallel tool call in the same batch.
            time.sleep(0.5)
            source_entity = _resolve_end(source_id)
        if not source_entity:
            return f"Error: {_not_resolved(source_id, 'source entity')}"
        if not target_entity:
            # Retry once after a short delay — the entity may have been
            # created by a parallel tool call in the same batch.
            time.sleep(0.5)
            target_entity = _resolve_end(target_id)
        if not target_entity:
            return f"Error: {_not_resolved(target_id, 'target entity')}"

        rel = kg.add_relation(source_entity['id'], target_entity['id'], relation_type)
        if rel:
            return (
                f"Relationship created successfully.\n"
                f"{source_entity['subject']} --[{rel['relation_type']}]--> {target_entity['subject']}\n"
                f"Relation ID: {rel['id']}"
            )
        return "Error: could not create relationship (entities may not exist)."
    except Exception as exc:
        return f"Error creating relationship: {exc}"


def _explore_connections(entity_id: str, hops: int = 1) -> str:
    """Explore the knowledge graph around an entity."""
    try:
        entity = _resolve_entity(entity_id)
        if not entity:
            return _not_resolved(entity_id, "Entity")

        resolved_id = entity['id']
        hops = max(1, min(hops, 3))  # cap at 3 to prevent huge traversals
        neighbors = kg.get_neighbors(resolved_id, hops=hops)
        relations = kg.get_relations(resolved_id)
        # As in a search: another project's memories stay out of a project's chat (P5), and those held for review.
        project_id, scopes = _chat_project(), project_memory.Scopes()
        held = any(memory_evo.on_hold(n) and not scopes.left_out(n, project_id) for n in neighbors)
        hidden = {n["id"] for n in neighbors if not _readable(scopes, project_id)(n)}
        neighbors = [n for n in neighbors if n["id"] not in hidden]
        relations = [rel for rel in relations if rel["peer_id"] not in hidden]

        parts = [f"**{entity.get('subject', '?')}** ({entity.get('entity_type', '?')})"]

        if relations:
            parts.append(f"\nRelationships ({len(relations)}):")
            for rel in relations:
                arrow = "-->" if rel["direction"] == "outgoing" else "<--"
                parts.append(
                    f"  {arrow} [{rel['relation_type']}] {rel['peer_subject']} "
                    f"(id: {rel['peer_id']})"
                )

        if neighbors:
            if len(neighbors) > len(relations):
                parts.append(f"\nNearby entities within {hops} hop(s): {len(neighbors)}")
                for n in neighbors[:15]:  # cap display
                    hop = n.get("hop", "?")
                    parts.append(
                        f"  [{hop} hop] {n.get('subject', '?')} ({n.get('entity_type', '?')}) "
                        f"(id: {n['id']})"
                    )
                if len(neighbors) > 15:
                    parts.append(f"  ... and {len(neighbors) - 15} more")

        if not relations and not neighbors:
            parts.append("\nNo connections found. Use link_memories to create relationships.")
        if held:
            parts.append(f"\n{memory_evo.HELD_LEFT_OUT}")

        # Include Mermaid diagram for visual context
        mermaid = kg.to_mermaid(resolved_id, hops=hops, max_nodes=15, leave_out=hidden)
        if mermaid and mermaid.count("\n") > 1:
            parts.append(f"\n```mermaid\n{mermaid}\n```")
            parts.append("\nInclude the mermaid diagram above verbatim in your response so the user can see the visual graph.")

        return "\n".join(parts)
    except Exception as exc:
        return f"Error exploring connections: {exc}"


# ── Tool class ───────────────────────────────────────────────────────────────

class MemoryTool(BaseTool):

    @property
    def name(self) -> str:
        return "memory"

    @property
    def display_name(self) -> str:
        return "🧠 Memory"

    @property
    def description(self) -> str:
        return (
            "Save and recall long-term memories about people, preferences, "
            "facts, events, places, and projects. Connect memories with "
            "relationships to build a personal knowledge graph. Use this to "
            "remember personal details the user shares across conversations "
            "and explore how they relate to each other."
        )

    @property
    def enabled_by_default(self) -> bool:
        return True

    @property
    def required_api_keys(self) -> dict[str, str]:
        return {}

    @property
    def destructive_tool_names(self) -> set[str]:
        return {"delete_memory"}

    def as_langchain_tools(self) -> list:
        # When to save, link, update or explore is in the system prompt's MEMORY GUIDELINES.
        # Asked each time: a turn that began while memory was on still holds them. Forgetting works either way.
        return memory_switch.asked_each_time([
            StructuredTool.from_function(
                func=_save_memory,
                name="save_memory",
                description="Save a long-term memory about the person or their world.",
                args_schema=_SaveMemoryInput,
            ),
            StructuredTool.from_function(
                func=_search_memory,
                name="search_memory",
                description="Search memories for a deeper or more focused look than each turn's recall.",
                args_schema=_SearchMemoryInput,
            ),
            StructuredTool.from_function(
                func=_list_memories,
                name="list_memories",
                description="List stored memories, e.g. for 'what do you remember?'.",
                args_schema=_ListMemoriesInput,
            ),
            StructuredTool.from_function(
                func=_update_memory,
                name="update_memory",
                description="Correct or extend a memory by its ID; fields left out stay as they are.",
                args_schema=_UpdateMemoryInput,
            ),
            StructuredTool.from_function(
                func=_delete_memory,
                name="delete_memory",
                description="Delete a memory by its ID, when the person asks to forget something.",
                args_schema=_DeleteMemoryInput,
            ),
            StructuredTool.from_function(
                func=_link_memories,
                name="link_memories",
                description="Link two memories with a relation in the knowledge graph.",
                args_schema=_LinkMemoriesInput,
            ),
            StructuredTool.from_function(
                func=_explore_connections,
                name="explore_connections",
                description=(
                    "Show how a memory connects to others: its relations, nearby entities and a Mermaid "
                    "graph."
                ),
                args_schema=_ExploreConnectionsInput,
            ),
        ], except_for=frozenset({"delete_memory"}))

    def execute(self, query: str) -> str:
        return "Use save_memory, search_memory, list_memories, update_memory, delete_memory, link_memories, or explore_connections instead."


registry.register(MemoryTool())
