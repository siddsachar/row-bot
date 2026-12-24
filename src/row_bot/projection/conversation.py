"""Serialized immutable public snapshots and independently replayable events."""

from __future__ import annotations

import copy
import json
import threading
import uuid
import logging
from array import array
from collections.abc import Callable
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from row_bot.application.live_updates import publish as _publish_live

# What a conversation's own events change in the app-wide lists (B407): it
# started, waits on the person or settled, so the sidebar and Home show it.
_LISTED_CHANGES = {
    "generation.state": ("conversations",),
    "approval.required": ("conversations", "approvals"),
}

# A streamed delta's payload, exactly: only these deltas share one journal entry with the row's deltas before them.
_DELTA_KEYS = frozenset({"pass_id", "segment_id", "row_id", "render_revision", "public_text_delta"})


def public_message(message: Any) -> dict | None:
    from row_bot.turn_context import is_hidden_message

    kind = str(getattr(message, "type", ""))
    if kind not in {"human", "ai", "tool"} or is_hidden_message(message):
        return None  # Row-Bot's note to the model is never a transcript row
    message_id = str(getattr(message, "id", "") or "")
    if not message_id:
        return None  # Legacy IDs require an explicit compare-write migration.
    content = getattr(message, "content", "")
    blocks = []
    if isinstance(content, str):
        blocks = [{"type": "text", "text": content}]
    elif isinstance(content, list):
        blocks = [{"type": "text", "text": str(b.get("text", ""))}
                  for b in content if isinstance(b, dict) and b.get("type") == "text"]
    role = {"human": "user", "ai": "assistant", "tool": "tool"}[kind]
    row_id = f"user:submission:{message_id}" if kind == "human" else f"{role}:checkpoint:{message_id}"
    return {"id": row_id, "message_id": message_id,
            "role": role, "blocks": blocks,
            "tool_call_ids": [str(t.get("id", "")) for t in getattr(message, "tool_calls", ())],
            "tool_call_id": str(getattr(message, "tool_call_id", "") or "")}


def message_read(message: Any) -> dict:
    """The row of a message the running turn has just read, before it is saved: what the chat shows of it (its
    public words, its files, the chat it came from), as ``BlobReader.public_row`` shows it once saved."""
    from row_bot.runtime.checkpoint_reader import attachment_blocks

    extra = message.additional_kwargs
    ui = extra.get("row_bot_ui") or {}
    row = {**public_message(message), "mid_turn": True}
    if "platform_public_content" in extra:
        row["blocks"] = [{"type": "text", "text": extra["platform_public_content"]}]
    row["blocks"] = [*row["blocks"], *attachment_blocks(row["message_id"], extra.get("platform_attachments") or [])]
    if extra.get("platform_note"):
        row["note"] = extra["platform_note"]
    return {**row, **{key: ui[key] for key in ("linked_from", "kept_out") if ui.get(key)}}


def _row_text(row: dict) -> str | None:
    """A row's plain text, for matching a live row to its saved answer (None when it can't be compared).
    A saved row's blocks are rendered (markdown, with ids); a live row's are plain text."""
    blocks = row.get("blocks") or []
    if row.get("content_status") == "lazy" or any(block.get("type") not in {"text", "markdown"} for block in blocks):
        return None
    return "".join(str(block.get("text") or "") for block in blocks) or None


def without_saved_steps(rows: list[dict]) -> list[dict]:
    """A running turn's live rows stream its steps' text, and a read mid-turn also brings in the steps saved
    so far: the live rows keep only the text after them, so a chat opened mid-run shows each step once (U12).
    A live row holds one model step's words, or every step's in turn: the saved steps are matched in order
    across the live rows, so a step saved with its own live row still streaming shows once (5.3.3). A step
    with no live row left (its turn paused for an approval, or is ending) is passed over."""
    steps = [text.strip() for row in _turn_rows(rows)
             if row.get("role") == "assistant" and not str(row["id"]).startswith("assistant:live:")
             and (text := _row_text(row))]
    if not steps:
        return rows
    shown = []
    matched = 0
    for row in rows:
        text = _row_text(row) if str(row["id"]).startswith("assistant:live:") else None
        rest = text or ""
        while rest.strip() and (found := next((index for index in range(matched, len(steps))
                                               if rest.lstrip().startswith(steps[index])), None)) is not None:
            rest = rest.lstrip()[len(steps[found]):]
            matched = found + 1
        if text is None or rest == text:
            shown.append(row)
        elif rest.strip():
            shown.append({**row, "blocks": [{"type": "text", "text": rest.lstrip()}]})
    return shown


def _turn_rows(rows: list[dict]) -> list[dict]:
    """The rows after the person's message that began the turn: one read while it worked did not."""
    begins = max((index for index, row in enumerate(rows)
                  if row.get("role") == "user" and not row.get("mid_turn")), default=-1)
    return rows[begins + 1:]


@dataclass
class _Conversation:
    revision: int = 0
    rows: list[dict] = field(default_factory=list)
    checkpoint_revision: str = ""
    generation: dict | None = None
    live_rows: dict[str, dict] = field(default_factory=dict)
    # Live rows dropped to stay within the content bound while their turn still runs: reads recreate these
    # from their live text (``ClientPlatformService.snapshot``), and only these.
    evicted_live: set[str] = field(default_factory=set)
    # A saved answer's live row, while this projection holds both: saved row id → the live row id it replaced
    # (the first, when two live segments bound one message). Readers key the saved row by it, so the answer's
    # place in the chat is kept as it settles. Only in memory: a saved row read in afresh has none.
    live_keys: dict[str, str] = field(default_factory=dict)
    # Each live row's saved rows when it began, which can't be what it is saved as (None: they weren't read in).
    live_known: dict[str, frozenset[str] | None] = field(default_factory=dict)
    # The journal: (event, bytes, journal sequence, cuts). A run of one live row's streamed deltas shares one
    # entry: its event is the first delta, carrying the run's whole text, and *cuts* says where each delta's text
    # ends (delta k has revision first + k). Replay gives each delta back as its own event, exactly as published.
    events: deque = field(default_factory=deque)
    event_bytes: int = 0
    # The JSON size of rows and live rows together (``_content_size``), kept as rows change.
    content_bytes: int = 0


class ConversationProjection:
    MAX_EVENTS = 1024
    MAX_HISTORY_BYTES = 1024 * 1024
    MAX_EVENT_BYTES = 64 * 1024
    MAX_CONTENT_BYTES = 2 * 1024 * 1024
    MAX_GLOBAL_HISTORY_BYTES = 16 * 1024 * 1024
    MAX_GLOBAL_CONTENT_BYTES = 64 * 1024 * 1024

    def __init__(self, server_epoch: str) -> None:
        self.server_epoch = server_epoch
        self._lock = threading.RLock()
        self._states: dict[str, _Conversation] = {}
        self._listeners: dict[str, dict[str, Callable[[str, str], None]]] = {}
        self._pending_notifications: list[tuple[str, str]] = []
        # A streamed delta's event id follows from its conversation and revision, so a run of deltas
        # kept in one journal entry replays with the ids it was published with.
        self._delta_ids = uuid.uuid4()

    @staticmethod
    def _content_size(rows: list[dict], live_rows: dict[str, dict]) -> int:
        if not rows and not live_rows:
            return 0
        return len(json.dumps([*rows, *live_rows.values()], ensure_ascii=False).encode("utf-8"))

    @staticmethod
    def _row_bytes(row: dict) -> int:
        """One row's share of ``_content_size``: its JSON and the separator after it."""
        return len(json.dumps(row, ensure_ascii=False).encode("utf-8")) + 2

    def _delta_id(self, conversation_id: str, revision: str) -> str:
        return str(uuid.uuid5(self._delta_ids, f"{conversation_id}:{revision}"))

    def _coalesce_locked(self, state: _Conversation, event: dict) -> bool:
        """Add a streamed delta to the journal entry of the same row's delta just before it."""
        if not state.events:
            return False
        last, size, sequence, cuts = state.events[-1]
        payload, previous = event["payload"], last["payload"]
        if cuts is None or any(payload[key] != previous[key] for key in ("pass_id", "segment_id", "row_id")):
            return False
        if int(last["projection_revision"]) + len(cuts) != int(event["projection_revision"]):
            return False
        text = payload["public_text_delta"]
        added = len(json.dumps(text, ensure_ascii=False).encode("utf-8")) - 2 + cuts.itemsize
        if size + added > self.MAX_EVENT_BYTES:
            return False
        previous["public_text_delta"] += text
        cuts.append(len(previous["public_text_delta"]))
        state.events[-1] = (last, size + added, sequence, cuts)
        state.event_bytes += added
        return True

    def _replay(self, entry: tuple, after: int) -> list[dict]:
        """A journal entry's events after revision *after*, each a copy, as it was published."""
        event, _, _, cuts = entry
        if cuts is None:
            return [copy.deepcopy(event)] if int(event["projection_revision"]) > after else []
        first, text = int(event["projection_revision"]), event["payload"]["public_text_delta"]
        events = []
        for index in range(max(0, after + 1 - first), len(cuts)):
            revision = str(first + index)
            events.append({**event, "event_id": self._delta_id(event["conversation_id"], revision),
                           "projection_revision": revision,
                           "source_sequence_start": revision, "source_sequence_end": revision,
                           "payload": {**event["payload"], "render_revision": revision,
                                       "public_text_delta": text[cuts[index - 1] if index else 0:cuts[index]]}})
        return events

    def revision(self, conversation_id: str) -> int:
        """The conversation's projection revision, without copying its rows."""
        with self._lock:
            state = self._states.get(conversation_id)
            return state.revision if state is not None else 0

    def _trim_global(self, current_id: str) -> None:
        history_size = sum(state.event_bytes for state in self._states.values())
        while history_size > self.MAX_GLOBAL_HISTORY_BYTES:
            candidates = [state for state in self._states.values() if state.events]
            if not candidates:
                break
            oldest = min(candidates, key=lambda state: state.events[0][2])
            size = oldest.events.popleft()[1]
            oldest.event_bytes -= size
            history_size -= size
        content_size = sum(state.content_bytes for state in self._states.values())
        for conversation_id, state in self._states.items():
            if content_size <= self.MAX_GLOBAL_CONTENT_BYTES:
                break
            if conversation_id == current_id or state.live_rows or (
                    state.generation and not state.generation.get("quiesced")):
                continue
            content_size -= state.content_bytes
            state.rows = []
            state.live_keys.clear()
            state.content_bytes = 0
            state.checkpoint_revision = ""  # Rehydrate from durable storage on the next query.
        changed = set()
        if content_size > self.MAX_GLOBAL_CONTENT_BYTES:
            for conversation_id, state in self._states.items():
                if content_size <= self.MAX_GLOBAL_CONTENT_BYTES:
                    break
                before = state.content_bytes
                state.rows = []
                state.live_keys.clear()
                state.checkpoint_revision = ""
                for row_id, row in state.live_rows.items():
                    row.update({"blocks": [], "content_status": "lazy",
                                "content_ref": row.get("message_id") or row_id.removeprefix("assistant:")})
                state.content_bytes = self._content_size(state.rows, state.live_rows)
                content_size -= before - state.content_bytes
                if before != state.content_bytes:
                    changed.add(conversation_id)
        # References are also materialized content. At saturation they can be
        # recreated on demand from the live content owner; the producer remains
        # registered and its complete text remains in that owner's spool.
        if content_size > self.MAX_GLOBAL_CONTENT_BYTES:
            for conversation_id, state in self._states.items():
                if content_size <= self.MAX_GLOBAL_CONTENT_BYTES:
                    break
                if not state.content_bytes:
                    continue
                content_size -= state.content_bytes
                state.rows.clear()
                state.live_keys.clear()
                # A message of the person's comes back from the saved chat.
                state.evicted_live.update(row_id for row_id, row in state.live_rows.items() if row["role"] == "assistant")
                state.live_rows.clear()
                state.live_known.clear()
                state.content_bytes = 0
                state.checkpoint_revision = ""
                changed.add(conversation_id)
        # All content is within bounds before journaling resets, so reentrant
        # publication cannot recurse while eviction is partially applied.
        for conversation_id in changed:
            event = self.publish(conversation_id, "projection.reset", {"reason": "content_evicted"}, _notify_observers=False)
            self._pending_notifications.append((conversation_id, event["projection_revision"]))

    def subscribe(self, conversation_id: str, callback: Callable[[str, str], None]) -> Callable[[], None]:
        token = str(uuid.uuid4())
        with self._lock:
            self._listeners.setdefault(conversation_id, {})[token] = callback
        def unsubscribe() -> None:
            with self._lock:
                self._listeners.get(conversation_id, {}).pop(token, None)
        return unsubscribe

    def _notify(self, conversation_id: str, revision: str) -> None:
        with self._lock:
            notifications = [(conversation_id, revision), *self._pending_notifications]
            self._pending_notifications.clear()
            callbacks = [(target, value, tuple(self._listeners.get(target, {}).values())) for target, value in notifications]
        for target, value, listeners in callbacks:
            for callback in listeners:
                try:
                    callback(target, value)
                except Exception:
                    logging.getLogger(__name__).debug("Projection observer unavailable", exc_info=True)

    def publish(self, conversation_id: str, event_type: str, payload: dict, *, _notify_observers: bool = True) -> dict:
        with self._lock:
            state = self._states.setdefault(conversation_id, _Conversation())
            next_live = state.live_rows
            next_rows = state.rows
            next_size = state.content_bytes
            if event_type == "transcript.delta":
                row_id = str(payload["row_id"])
                # Only the edited row is copied (a failed publication changes nothing), and only its size is
                # counted again: a token never serialises the whole transcript.
                previous = state.live_rows.get(row_id)
                previous_size = self._row_bytes(previous) if previous is not None else 0
                live = copy.deepcopy(previous) if previous is not None else {
                    "id": row_id, "role": "assistant", "blocks": [{"type": "text", "text": ""}]}
                if live.get("content_status") != "lazy":
                    current = live["blocks"][0]["text"]
                    live["blocks"][0]["text"] = current + str(payload["public_text_delta"])
                live["render_revision"] = str(state.revision + 1)
                next_live = {**state.live_rows, row_id: live}
                next_size = state.content_bytes - previous_size + self._row_bytes(live)
                active_size = sum(s.content_bytes for key, s in self._states.items()
                                  if key != conversation_id and (s.live_rows or (s.generation and not s.generation.get("quiesced"))))
                budget = min(self.MAX_CONTENT_BYTES, max(2, self.MAX_GLOBAL_CONTENT_BYTES - active_size))
                if next_size > budget:
                    live.update({"blocks": [], "content_status": "lazy",
                                 "content_ref": f"live:{payload['pass_id']}:{payload['segment_id']}"})
                    next_rows = list(state.rows)
                    while next_rows and self._content_size(next_rows, next_live) > budget:
                        next_rows.pop(0)
                    next_size = self._content_size(next_rows, next_live)
                elif _row_text(live) in self._saved_answers_locked(state):
                    # The answer was read in before it streamed: its live row would be a twin from the
                    # start, and a client applying the delta would show it twice until it re-read. It is
                    # retired instead, and the settle sends clients to re-read.
                    next_live.pop(row_id)
                    next_size = state.content_bytes - previous_size
                    event_type, payload = "transcript.settled", {"row_id": row_id, "adoption": "no_adoption"}
            # A failed publication cannot allocate a source sequence or revision.
            if len(json.dumps(payload, ensure_ascii=False).encode()) > self.MAX_EVENT_BYTES - 2048:
                raise ValueError("projection_event_limit")
            state.revision += 1
            revision = str(state.revision)
            streamed = (event_type == "transcript.delta" and payload.keys() == _DELTA_KEYS
                        and payload["render_revision"] == revision and isinstance(payload["public_text_delta"], str))
            event = {"event_id": self._delta_id(conversation_id, revision) if streamed else str(uuid.uuid4()),
                     "type": event_type,
                     "conversation_id": conversation_id, "server_epoch": self.server_epoch,
                     "projection_revision": revision, "payload": copy.deepcopy(payload)}
            event.update({"protocol_version": "1.0", "source": "runtime", "source_epoch": self.server_epoch,
                          "source_stream_id": conversation_id,
                          "source_sequence_start": revision, "source_sequence_end": revision})
            if event_type == "generation.state":
                state.generation = copy.deepcopy(payload)
            if next_live is not state.live_rows:  # a delta, or its twin retired in its place
                for begun in next_live.keys() - state.live_rows.keys():
                    state.live_known[begun] = (frozenset(row["id"] for row in state.rows)
                                               if state.checkpoint_revision else None)
                state.rows = next_rows
                state.live_rows = next_live
                state.content_bytes = next_size
            self._journal_sequence = getattr(self, "_journal_sequence", 0) + 1
            # A streamed delta joins the entry of its row's delta just before it, so the journal keeps one
            # entry per run of a row's text instead of one event per token.
            if not (streamed and self._coalesce_locked(state, event)):
                encoded = len(json.dumps(event, ensure_ascii=False).encode("utf-8"))
                cuts = array("q", [len(payload["public_text_delta"])]) if streamed else None
                state.events.append((event, encoded, self._journal_sequence, cuts))
                state.event_bytes += encoded
            while len(state.events) > self.MAX_EVENTS or state.event_bytes > self.MAX_HISTORY_BYTES:
                state.event_bytes -= state.events.popleft()[1]
            self._trim_global(conversation_id)
            result = copy.deepcopy(event)
        if event_type in _LISTED_CHANGES:
            _publish_live(*_LISTED_CHANGES[event_type])
        if _notify_observers:
            self._notify(conversation_id, result["projection_revision"])
        return result

    def install_checkpoint(self, conversation_id: str, checkpoint_revision: str,
                           messages: list) -> None:
        rows = [row for msg in messages[-100:] if (row := public_message(msg)) is not None]
        self.install_rows(conversation_id, checkpoint_revision, rows)

    def install_rows(self, conversation_id: str, checkpoint_revision: str, rows: list[dict], *,
                     settle: tuple[str, bool] | None = None, settled_as: str = "", replace: bool = False,
                     saved: set[str] | frozenset[str] = frozenset()) -> None:
        """Install a bounded result from the durable checkpoint reader.

        With *settle* (a live row, and whether its saved message adopted it), that live row is retired in
        the same step: no read ever sees a saved answer and its live row together (a reply shown twice).
        *settled_as* is the saved row that replaces it, keyed by it from then on (``live_keys``).
        *replace* installs the rows though the checkpoint is the one already installed. *saved* are live
        messages of the person's the checkpoint holds (``live_messages``): they live on as saved ones.
        """
        size = 0
        bounded = []
        for row in reversed(rows):
            encoded_size = len(json.dumps(row, ensure_ascii=False).encode())
            if encoded_size > self.MAX_CONTENT_BYTES // 2:
                row = {**row, "blocks": [], "content_status": "lazy", "content_ref": row["message_id"]}
                encoded_size = len(json.dumps(row).encode())
            if size + encoded_size > self.MAX_CONTENT_BYTES:
                break
            bounded.append(row)
            size += encoded_size
        events: list[dict] = []
        with self._lock:
            state = self._states.setdefault(conversation_id, _Conversation())
            if replace or state.checkpoint_revision != checkpoint_revision:
                active_size = sum(s.content_bytes for key, s in self._states.items()
                                  if key != conversation_id and (s.live_rows or (s.generation and not s.generation.get("quiesced"))))
                budget = min(self.MAX_CONTENT_BYTES, max(2, self.MAX_GLOBAL_CONTENT_BYTES - active_size))
                retiring = {settle[0]} if settle is not None else set()
                remaining = {key: row for key, row in state.live_rows.items() if key not in retiring}
                while bounded and self._content_size(list(reversed(bounded)), remaining) > budget:
                    bounded.pop()
                state.rows = list(reversed(bounded))
                present = {row["id"] for row in state.rows}
                state.live_keys = {saved_id: live_id for saved_id, live_id in state.live_keys.items()
                                   if saved_id in present}
                for row_id in saved:
                    state.live_rows.pop(row_id, None)
                state.content_bytes = self._content_size(state.rows, state.live_rows)
                state.checkpoint_revision = checkpoint_revision
                events.append(self.publish(conversation_id, "transcript.checkpoint",
                                           {"checkpoint_revision": checkpoint_revision}, _notify_observers=False))
            if settle is not None:
                event = self._settle_live_locked(state, conversation_id, *settle, settled_as)
                if event is not None:
                    events.append(event)
            self._key_saved_steps_locked(state)  # after the binding just made, which is certain
            if events:
                events.extend(self._retire_saved_twins_locked(state, conversation_id))
        if events:
            self._notify(conversation_id, events[-1]["projection_revision"])

    def snapshot(self, conversation_id: str) -> dict:
        with self._lock:
            state = self._states.setdefault(conversation_id, _Conversation())
            self._key_saved_steps_locked(state)
            rows = [{**row, "live_row_id": state.live_keys[row["id"]]} if row["id"] in state.live_keys else row
                    for row in state.rows]
            return copy.deepcopy({"conversation_id": conversation_id, "server_epoch": self.server_epoch,
                                  "projection_revision": str(state.revision), "cursor": str(state.revision),
                                  "checkpoint_revision": state.checkpoint_revision,
                                  "rows": [*rows, *state.live_rows.values()], "generation": state.generation})

    def add_message(self, conversation_id: str, row: dict) -> None:
        """Show a message of the person's that the running turn has just read, at this point of the turn.

        It is live (not saved yet) until a checkpoint that holds it is installed."""
        with self._lock:
            state = self._states.setdefault(conversation_id, _Conversation())
            if not any(known["id"] == row["id"] for known in state.rows):
                state.live_rows = {**state.live_rows, row["id"]: {**row, "render_revision": str(state.revision + 1)}}
                state.content_bytes = self._content_size(state.rows, state.live_rows)
            event = self.publish(conversation_id, "transcript.checkpoint",
                                 {"checkpoint_revision": state.checkpoint_revision}, _notify_observers=False)
        self._notify(conversation_id, event["projection_revision"])

    def holds_tool_call(self, conversation_id: str, call_id: str) -> bool:
        """Whether a saved row here made the tool call *call_id* (its step's place in the chat)."""
        with self._lock:
            state = self._states.get(conversation_id)
            return bool(state) and any(call_id in (row.get("tool_call_ids") or ()) for row in state.rows)

    def live_messages(self, conversation_id: str) -> set[str]:
        """The rows of the person's messages that are live (``add_message``)."""
        with self._lock:
            state = self._states.get(conversation_id)
            return {row_id for row_id, row in state.live_rows.items() if row["role"] == "user"} if state else set()

    def evicted_live_rows(self, conversation_id: str) -> set[str]:
        """The live rows dropped to stay within the content bound that a read should recreate."""
        with self._lock:
            state = self._states.get(conversation_id)
            return set(state.evicted_live) if state else set()

    def settle_live(self, conversation_id: str, row_id: str, *, adopted: bool, settled_as: str = "") -> None:
        with self._lock:
            state = self._states.setdefault(conversation_id, _Conversation())
            event = self._settle_live_locked(state, conversation_id, row_id, adopted, settled_as)
        if event is not None:
            self._notify(conversation_id, event["projection_revision"])

    @staticmethod
    def _saved_answers_locked(state: _Conversation) -> dict[str, str]:
        """Each plain answer the turn at work has saved: its text → its row (the first, for a text said twice)."""
        saved: dict[str, str] = {}
        for row in _turn_rows(state.rows):
            if row.get("role") == "assistant" and not row.get("tool_call_ids") and not row.get("tool_calls_ref"):
                text = _row_text(row)
                if text is not None:
                    saved.setdefault(text, row["id"])
        return saved

    def _retire_saved_twins_locked(self, state: _Conversation, conversation_id: str) -> list[dict]:
        """A live row whose exact answer is already saved in this turn is that answer, saved a moment before
        Row-Bot binds the two: it goes now, so no read shows it twice."""
        if not state.live_rows:
            return []
        saved = self._saved_answers_locked(state)
        events = []
        for row_id, live in list(state.live_rows.items()):
            if live["role"] != "assistant" or _row_text(live) not in saved:
                continue
            # Matched by text only, never adopted as exact (a saved answer may carry more than its text).
            event = self._settle_live_locked(state, conversation_id, row_id, False, saved[_row_text(live)])
            if event is not None:
                events.append(event)
        return events

    @staticmethod
    def _key_saved_steps_locked(state: _Conversation) -> None:
        """A step saved while its turn works takes its live row's key (``live_keys``) at once: that live row is
        left out of every read from then on (``without_saved_steps``), and the step's words were drawn anew. The
        two are bound only as the turn ends, and never when it is stopped or fails, so they are matched by their
        whole words, and only when no other step can be meant: one step of this turn, saved since the live row
        began, and one live row, say exactly this."""
        live: dict[str, list[str]] = {}
        for row_id, row in state.live_rows.items():
            if row["role"] == "assistant" and (text := (_row_text(row) or "").strip()):
                live.setdefault(text, []).append(row_id)
        keyed = set(state.live_keys.values())
        if not any(row_id not in keyed for row_ids in live.values() for row_id in row_ids):
            return
        saved: dict[str, list[str]] = {}
        for row in _turn_rows(state.rows):
            if row.get("role") == "assistant" and (text := (_row_text(row) or "").strip()) in live:
                saved.setdefault(text, []).append(row["id"])
        for text, step_ids in saved.items():
            open_rows = [row_id for row_id in live[text] if row_id not in keyed]
            known = state.live_known.get(open_rows[0]) if len(open_rows) == 1 else None
            since = [step_id for step_id in step_ids if known is not None and step_id not in known
                     and step_id not in state.live_keys]
            if len(since) == 1:
                state.live_keys[since[0]] = open_rows[0]

    def _settle_live_locked(self, state: _Conversation, conversation_id: str, row_id: str,
                            adopted: bool, settled_as: str = "") -> dict | None:
        state.evicted_live.discard(row_id)
        state.live_known.pop(row_id, None)
        if state.live_rows.pop(row_id, None) is None:
            return None
        # The saved row takes the live row's key: the first live row to settle as it keeps it, and a live row
        # keys one saved row at most.
        if (settled_as and settled_as not in state.live_keys and row_id not in state.live_keys.values()
                and any(row["id"] == settled_as for row in state.rows)):
            state.live_keys[settled_as] = row_id
        state.content_bytes = self._content_size(state.rows, state.live_rows)
        return self.publish(conversation_id, "transcript.settled", {"row_id": row_id,
                            "adoption": "exact" if adopted else "no_adoption"}, _notify_observers=False)

    def events_since(self, conversation_id: str, cursor: str | None = None) -> dict:
        with self._lock:
            state = self._states.setdefault(conversation_id, _Conversation())
            try:
                after = int(cursor) if cursor is not None else state.revision
            except (TypeError, ValueError):
                after = -1
            first = int(state.events[0][0]["projection_revision"]) if state.events else state.revision + 1
            reset = after < first - 1 or after > state.revision
            return {"events": [] if reset else [event for entry in state.events for event in self._replay(entry, after)],
                    "snapshot_required": reset, "cursor": str(state.revision),
                    "server_epoch": self.server_epoch}


from row_bot.runtime.executions import generation_registry

conversation_projection = ConversationProjection(generation_registry.server_epoch)
