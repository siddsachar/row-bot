"""Bounded public reads of the existing SQLite MessagePack checkpoint blob.

The checkpoint remains the only transcript store. This reader skips unrelated
values by encoded length and never instantiates persisted Python objects.
"""
from __future__ import annotations

from array import array
import codecs
import hashlib
import json
import re
import struct
import threading
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from collections.abc import Iterator, Sequence
from typing import Any

from row_bot.turn_context import FINAL_CHECK_KEY, MAX_FIRST_ANSWER_BYTES

_PUBLIC_REFERENCE = re.compile(r"^[A-Za-z0-9:_-]{1,256}$")
# Inputs the server started, shown as a short note instead of the person's
# bubble: a follow-up step, a delegated agent's task and its parent's messages.
# "linked": a message from another conversation (5.3.1 C). "keep_going": the person's own message that started
# Keep going, their words shown and the prompt around them left to the model.
PUBLIC_NOTES = frozenset({"continuation", "agent_task", "agent_guidance", "page", "surface", "linked", "keep_going"})
# A workflow run's line shows at most this many messages left for it, each cut to this many characters.
MAX_HELD_SHOWN = 10
# A turn's recalled memories listed under its reply (G2): saved memories' ids, at most this many.
MAX_TURN_MEMORIES = 64
_MEMORY_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
HELD_TEXT_CHARS = 4_000


@dataclass(frozen=True)
class _Starts:
    """Where each message of a read save starts, from its messages' first byte, and the end of the last one;
    with a digest of those bytes. A later save whose messages begin with the same bytes holds the same
    messages in the same places, so its last ones are found without walking the ones before them."""
    starts: Sequence[int]  # an array of 8-byte offsets: a 10,000-message chat keeps 80 KB
    digest: bytes


# The newest save read of each recent chat. An entry never decides what a read shows: it is used only when the
# save's bytes match it exactly, so a save rewritten, compacted, restored or changed in any way walks again.
_STARTS: OrderedDict[str, _Starts] = OrderedDict()
_STARTS_LOCK = threading.Lock()
_STARTS_CHATS = 64
_DIGEST_CHUNK = 1 << 20


def _digest_start():
    return hashlib.blake2b(digest_size=16)


@dataclass(frozen=True)
class Node:
    kind: str
    body: int
    size: int
    code: int = 0


class BlobReader:
    MAX_NODES = 2_000_000
    # Every value takes at least a byte, so one pass over a checkpoint visits at most its size in values: a
    # long chat can be scanned a few times over (finding a message walks each one about twice), while a
    # read still can't run on without end.
    NODES_PER_BYTE = 8

    def __init__(self, blob: Any, revision: str, chat: str = "") -> None:
        self.blob = blob
        self.revision = revision
        self.chat = chat
        # A map read here named one key twice: never what Row-Bot writes. fields() takes the first value, so
        # this save's message starts are neither used nor kept (records() walks from the first message).
        self.duplicate_keys = False
        self._nodes = 0
        blob.seek(0, 2)
        self._budget = max(self.MAX_NODES, self.NODES_PER_BYTE * blob.tell())
        blob.seek(0)
        # Learning (preview, L3b): the memories that are lessons in use, and whether the turn being read
        # recalled one ("Used a lesson" under its reply). One path check while there is none.
        self._lessons: frozenset[str] | None = None
        self._recalled_lesson = False
        # The memories the turn being read recalled (its turn context's ids), for "Used N memories" under its
        # reply (G2); ``turn_memories`` keeps them by that reply's message id.
        self._recalled_memories: list[str] = []
        # Whether the turn recalled one that can't be listed, and whether an earlier turn recalled any: its
        # memories may still be in view, so a reply's list isn't all it had.
        self._recalled_unlisted = False
        self._recalled_earlier = False
        self.turn_memories: dict[str, tuple[str, ...]] = {}

    def _read(self, size: int) -> bytes:
        value = self.blob.read(size)
        if len(value) != size:
            raise ValueError("checkpoint_format_invalid")
        return value

    def node(self, position: int) -> Node:
        self._nodes += 1
        if self._nodes > self._budget:
            raise ValueError("checkpoint_read_limit")
        self.blob.seek(position)
        tag = self._read(1)[0]
        if tag <= 0x7f or tag >= 0xe0 or tag in {0xc0, 0xc2, 0xc3}:
            return Node("scalar", position, 1)
        if 0xa0 <= tag <= 0xbf:
            return Node("str", self.blob.tell(), tag & 31)
        if 0x90 <= tag <= 0x9f:
            return Node("array", self.blob.tell(), tag & 15)
        if 0x80 <= tag <= 0x8f:
            return Node("map", self.blob.tell(), tag & 15)
        sizes = {0xc4: ("bin", 1), 0xc5: ("bin", 2), 0xc6: ("bin", 4),
                 0xd9: ("str", 1), 0xda: ("str", 2), 0xdb: ("str", 4),
                 0xdc: ("array", 2), 0xdd: ("array", 4), 0xde: ("map", 2), 0xdf: ("map", 4),
                 0xc7: ("ext", 1), 0xc8: ("ext", 2), 0xc9: ("ext", 4)}
        if tag in sizes:
            kind, width = sizes[tag]
            size = int.from_bytes(self._read(width), "big")
            code = self._read(1)[0] if kind == "ext" else 0
            return Node(kind, self.blob.tell(), size, code)
        if 0xd4 <= tag <= 0xd8:
            code = self._read(1)[0]
            return Node("ext", self.blob.tell(), 1 << (tag - 0xd4), code)
        widths = {0xca: 4, 0xcb: 8, 0xcc: 1, 0xcd: 2, 0xce: 4, 0xcf: 8,
                  0xd0: 1, 0xd1: 2, 0xd2: 4, 0xd3: 8}
        if tag in widths:
            return Node("scalar", position, 1 + widths[tag])
        raise ValueError("checkpoint_format_invalid")

    def end(self, position: int, depth: int = 0) -> int:
        if depth > 64:
            raise ValueError("checkpoint_format_invalid")
        node = self.node(position)
        if node.kind not in {"map", "array"}:
            return node.body + node.size
        position = node.body
        for _ in range(node.size * (2 if node.kind == "map" else 1)):
            position = self.end(position, depth + 1)
        return position

    def text(self, position: int, maximum: int = 1024) -> str:
        node = self.node(position)
        if node.kind != "str" or node.size > maximum:
            return ""
        self.blob.seek(node.body)
        return self._read(node.size).decode("utf-8")

    def fields(self, position: int, wanted: set[str]) -> dict[str, int]:
        node = self.node(position)
        if node.kind != "map":
            return {}
        found = {}
        seen: set[str] = set()
        position = node.body
        for _ in range(node.size):
            key = self.text(position)
            if key in seen:
                self.duplicate_keys = True
            seen.add(key)
            position = self.end(position)
            if key in wanted:
                found.setdefault(key, position)
                # Every wanted key found: the rest is never walked (a chat's messages, when the save's
                # map has them before other keys, are not walked just to step past them).
                if len(found) == len(wanted):
                    break
            position = self.end(position)
        return found

    def _public_scalar(self, position: int, maximum: int) -> Any:
        """Decode one bounded primitive without materializing persisted objects."""

        self.blob.seek(position)
        tag = self._read(1)[0]
        if tag <= 0x7F:
            return tag
        if tag >= 0xE0:
            return tag - 256
        if tag == 0xC0:
            return None
        if tag == 0xC2:
            return False
        if tag == 0xC3:
            return True
        if tag in {0xCA, 0xCB}:
            width = 4 if tag == 0xCA else 8
            return struct.unpack(">f" if width == 4 else ">d", self._read(width))[0]
        unsigned = {0xCC: 1, 0xCD: 2, 0xCE: 4, 0xCF: 8}
        signed = {0xD0: 1, 0xD1: 2, 0xD2: 4, 0xD3: 8}
        if tag in unsigned:
            return int.from_bytes(self._read(unsigned[tag]), "big")
        if tag in signed:
            return int.from_bytes(self._read(signed[tag]), "big", signed=True)
        node = self.node(position)
        if node.kind == "str" and node.size <= maximum:
            self.blob.seek(node.body)
            return self._read(node.size).decode("utf-8")
        return ...

    def safe_tool_args(self, position: int) -> dict[str, Any]:
        """Read only reviewed primitive tool arguments from one encoded map, and whether a command scripts a Mac app
        (never the command)."""

        from row_bot.application.conversation_traces import SAFE_TOOL_CALL_ARG_KEYS, scripts_mac_app

        node = self.node(position)
        if node.kind != "map" or node.size > 64:
            return {}
        safe: dict[str, Any] = {}
        current = node.body
        for _ in range(node.size):
            key = self.text(current, 128)
            current = self.end(current)
            value_position = current
            value_node = self.node(value_position)
            if key in SAFE_TOOL_CALL_ARG_KEYS:
                if value_node.kind == "array" and value_node.size <= 8:
                    values: list[Any] = []
                    child = value_node.body
                    for _ in range(value_node.size):
                        value = self._public_scalar(child, 120)
                        if value is not ...:
                            values.append(value)
                        child = self.end(child)
                    safe[key] = values
                else:
                    value = self._public_scalar(value_position, 180)
                    if value is not ...:
                        safe[key] = value
            elif key == "command" and value_node.kind == "str":
                self.blob.seek(value_node.body)
                if scripts_mac_app(self._read(min(value_node.size, 1024)).decode("utf-8", errors="ignore")):
                    safe["scripts_app"] = True
            current = self.end(value_position)
        return safe

    def media_prompt(self, position: int) -> str:
        """Read only what names one media tool's output from its encoded arguments, bounded: its ``title`` when it
        gave one (F8), else its ``prompt`` (5.3.3)."""

        node = self.node(position)
        if node.kind != "map" or node.size > 64:
            return ""
        found: dict[str, str] = {}
        current = node.body
        for _ in range(node.size):
            key = self.text(current, 128)
            current = self.end(current)
            value = self.node(current)
            if key in {"title", "prompt"} and value.kind == "str":
                self.blob.seek(value.body)
                # Reads stay within one 1 KiB step, as every bounded read here does.
                found[key] = self._read(min(value.size, 1024)).decode("utf-8", errors="ignore")
            current = self.end(current)
        title = found.get("title", "")
        return title if title.strip() else found.get("prompt", "")

    def safe_attachments(self, position: int) -> list[dict[str, Any]]:
        """Decode only the closed public metadata written at input admission."""

        from row_bot.application.attachments import MAX_ATTACHMENT_BYTES, PUBLIC_MIME_TYPES

        node = self.node(position)
        if node.kind != "array" or node.size > 32:
            return []
        attachments: list[dict[str, Any]] = []
        current = node.body
        for _ in range(node.size):
            fields = self.fields(
                current,
                {"attachment_ref", "name", "mime_type", "size_bytes", "revision"},
            )
            reference = self.text(fields.get("attachment_ref", -1), 256) if "attachment_ref" in fields else ""
            name = self.text(fields.get("name", -1), 240) if "name" in fields else ""
            mime_type = self.text(fields.get("mime_type", -1), 128) if "mime_type" in fields else ""
            revision = self.text(fields.get("revision", -1), 20) if "revision" in fields else ""
            size = self._public_scalar(fields["size_bytes"], 0) if "size_bytes" in fields else None
            if (
                _PUBLIC_REFERENCE.fullmatch(reference)
                and name
                and len(name.encode("utf-8")) <= 240
                and mime_type in PUBLIC_MIME_TYPES
                and isinstance(size, int)
                and not isinstance(size, bool)
                and 1 <= size <= MAX_ATTACHMENT_BYTES
                and revision.isdigit()
                and (revision == "0" or not revision.startswith("0"))
            ):
                attachments.append(
                    {
                        "attachment_ref": reference,
                        "name": name,
                        "mime_type": mime_type,
                        "size_bytes": size,
                        "revision": revision,
                    }
                )
            current = self.end(current)
        return attachments

    def held_messages(self, position: int) -> list[dict[str, str]]:
        """A workflow run's line: the messages other conversations left for it, as written at admission."""
        node = self.node(position)
        if node.kind != "array" or node.size > MAX_HELD_SHOWN:
            return []
        held: list[dict[str, str]] = []
        current = node.body
        for _ in range(node.size):
            fields = self.fields(current, {"id", "title", "text"})
            found = {key: self.text(fields[key], 4 * HELD_TEXT_CHARS if key == "text" else 160)
                     for key in ("id", "title", "text") if key in fields}
            if (re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", found.get("id", "")) and found.get("title")
                    and found.get("text")):
                held.append({"id": found["id"], "title": found["title"], "text": found["text"]})
            current = self.end(current)
        return held

    def kept_out(self, position: int) -> list[dict[str, str]]:
        """What V17 kept out of the person's message, as written at admission: each key's provider and name."""
        from row_bot.pasted_keys import MAX_KEPT_OUT

        node = self.node(position)
        if node.kind != "array" or node.size > MAX_KEPT_OUT:
            return []
        kept: list[dict[str, str]] = []
        current = node.body
        for _ in range(node.size):
            fields = self.fields(current, {"provider_id", "name"})
            found = {key: self.text(fields[key], 80) for key in ("provider_id", "name") if key in fields}
            if re.fullmatch(r"[a-z0-9_]{0,80}", found.get("provider_id", "")):
                kept.append({"provider_id": found.get("provider_id", ""), "name": found.get("name", "")})
            current = self.end(current)
        return kept

    def safe_platform_media(self, position: int) -> tuple[list[dict[str, Any]], str]:
        """Decode only opaque generated-media references and public error codes."""

        from row_bot.application.attachments import PUBLIC_MIME_TYPES

        node = self.node(position)
        if node.kind != "array" or node.size > 8:
            return [], ""
        media: list[dict[str, Any]] = []
        error = ""
        current = node.body
        for _ in range(node.size):
            fields = self.fields(current, {"type", "payload"})
            kind = self.text(fields["type"], 32) if "type" in fields else ""
            payload = (self.fields(fields["payload"], {"media_ref", "mime_type", "code", "role", "name", "prompt"})
                       if "payload" in fields else {})
            if kind == "media.available":
                reference = self.text(payload["media_ref"], 256) if "media_ref" in payload else ""
                mime_type = self.text(payload["mime_type"], 128) if "mime_type" in payload else ""
                # What the file is to the person (finals first), and a presented final's name and caption.
                role = self.text(payload["role"], 16) if "role" in payload else ""
                name = self.text(payload["name"], 1024) if "name" in payload else ""
                prompt = self.text(payload["prompt"], 4096) if "prompt" in payload else ""
                if _PUBLIC_REFERENCE.fullmatch(reference) and mime_type in PUBLIC_MIME_TYPES:
                    media.append(
                        {
                            "type": kind,
                            "payload": {"media_ref": reference, "mime_type": mime_type,
                                        **({"role": role} if role in {"final", "draft", "working"} else {}),
                                        **({"name": name} if name else {}),
                                        **({"prompt": prompt} if prompt else {})},
                        }
                    )
            elif kind == "media.error":
                code = self.text(payload["code"], 80) if "code" in payload else ""
                if code in {"payload_too_large", "media_unavailable"}:
                    error = code
            current = self.end(current)
        return media, error

    def records(self, *, start: int = 0) -> Iterator[tuple[int, dict]]:
        root = self.fields(0, {"channel_values"})
        channel = self.fields(root["channel_values"], {"messages"}) if "channel_values" in root else {}
        if "messages" not in channel:
            return
        messages = self.node(channel["messages"])
        if messages.kind != "array":
            raise ValueError("checkpoint_format_invalid")
        first = max(0, messages.size + start) if start < 0 else start
        self._recalled_earlier = first > 0  # What came before this read is unknown.
        remembering = bool(self.chat) and not self.duplicate_keys
        known, digest = self._known_starts(messages) if first and remembering else ((0,), None)
        resume = min(first, len(known) - 1)
        starts = list(known[:resume + 1])
        position = messages.body + starts[-1]
        for index in range(resume, messages.size):
            end = self.end(position)
            starts.append(end - messages.body)
            if index >= first:
                record = self.message(position)
                if record:
                    if record["role"] == "user":
                        self._recalled_lesson = False
                        self._end_recall()
                    elif (record["role"] == "assistant" and not record["tool_call_ids"]
                          and not record["tool_ids_lazy"] and not record["note"]):
                        if self._recalled_lesson:
                            record["used_lesson"] = True
                            self._recalled_lesson = False
                        if self._recalled_memories:
                            record["used_memories"] = len(self._recalled_memories)
                            record["used_memories_all"] = not (self._recalled_earlier or self._recalled_unlisted)
                            if record["message_id"]:
                                self.turn_memories[record["message_id"]] = tuple(self._recalled_memories)
                        self._end_recall()
                    yield index, record
            position = end
        if remembering and not self.duplicate_keys:
            self._keep_starts(messages, starts, known, digest)

    def _known_starts(self, messages: Node) -> tuple[Sequence[int], Any]:
        """The message starts this chat's last read save holds, when this save's messages begin with exactly
        its bytes (with the digest of them, to go on from); else only the first message's."""
        with _STARTS_LOCK:
            kept = _STARTS.get(self.chat)
        if kept is None or len(kept.starts) - 1 > messages.size:
            return (0,), None
        digest, remaining = _digest_start(), kept.starts[-1]
        self.blob.seek(messages.body)
        while remaining:
            chunk = self.blob.read(min(remaining, _DIGEST_CHUNK))
            if not chunk:
                return (0,), None
            digest.update(chunk)
            remaining -= len(chunk)
        if digest.digest() != kept.digest:
            return (0,), None
        return kept.starts, digest

    def _keep_starts(self, messages: Node, starts: list[int], known: Sequence[int], digest: Any) -> None:
        """Remember where every message of this save starts (read to its end), for the chat's next read."""
        if len(starts) != messages.size + 1:
            return
        if digest is None or len(known) > len(starts):
            digest, known = _digest_start(), (0,)
        position, remaining = known[-1], starts[-1] - known[-1]
        self.blob.seek(messages.body + position)
        while remaining:
            chunk = self.blob.read(min(remaining, _DIGEST_CHUNK))
            if not chunk:
                return
            digest.update(chunk)
            remaining -= len(chunk)
        with _STARTS_LOCK:
            _STARTS[self.chat] = _Starts(array("q", starts), digest.digest())
            _STARTS.move_to_end(self.chat)
            while len(_STARTS) > _STARTS_CHATS:
                _STARTS.popitem(last=False)

    def lesson_memories(self) -> frozenset[str]:
        if self._lessons is None:
            try:
                from row_bot import learning

                self._lessons = frozenset(learning.lesson_memory_ids())
            except Exception:  # noqa: BLE001 - no line rather than no transcript
                self._lessons = frozenset()
        return self._lessons

    def _end_recall(self) -> None:
        """The turn's recall is done: later replies may still have it in view."""
        if self._recalled_memories or self._recalled_unlisted:
            self._recalled_earlier = True
        self._recalled_memories = []
        self._recalled_unlisted = False

    def _note_turn_context(self, position: int) -> None:
        """A turn context's recalled memories: the turn's reply lists them (G2), and does any of them hold a
        lesson in use?"""

        context = self.fields(position, {"memory_ids"})
        if "memory_ids" not in context:
            return
        ids = self.node(context["memory_ids"])
        if ids.kind != "array":
            return
        lessons = self.lesson_memories()
        current = ids.body
        self._recalled_unlisted = self._recalled_unlisted or ids.size > MAX_TURN_MEMORIES
        for _ in range(min(ids.size, MAX_TURN_MEMORIES)):
            memory_id = self.text(current, 128)
            if memory_id in lessons:
                self._recalled_lesson = True
            # A memory without an id is keyed by a digest of its words: nothing to open, so not listed.
            if not _MEMORY_ID.fullmatch(memory_id):
                self._recalled_unlisted = True
            elif memory_id not in self._recalled_memories:
                self._recalled_memories.append(memory_id)
            current = self.end(current)

    def message(self, position: int) -> dict | None:
        node = self.node(position)
        if node.kind != "ext" or node.code not in {4, 5}:
            return None
        envelope = self.node(node.body)
        if envelope.kind != "array" or envelope.size < 3:
            return None
        module = self.text(envelope.body)
        class_position = self.end(envelope.body)
        name = self.text(class_position)
        roles = {"HumanMessage": "user", "AIMessage": "assistant", "ToolMessage": "tool"}
        if not module.startswith("langchain_core.messages.") or name not in roles:
            return None
        fields = self.fields(
            self.end(class_position),
            {"id", "content", "tool_calls", "tool_call_id", "additional_kwargs", "artifact", "response_metadata"},
        )
        identity = self.text(fields["id"]) if "id" in fields else ""
        if not identity:
            raise ValueError("checkpoint_identity_migration_required")
        tool_ids = []
        tool_calls = []
        tool_ids_lazy = False
        tool_id_bytes = 0
        if "tool_calls" in fields:
            from row_bot.application.conversation_traces import MEDIA_PROMPT_TOOLS

            calls = self.node(fields["tool_calls"])
            current = calls.body
            if calls.kind == "array":
                for _ in range(calls.size):
                    call = self.fields(current, {"id", "name", "args"})
                    if "id" in call:
                        identity_text = self.text(call["id"])
                        tool_ids.append(identity_text)
                        tool_name = self.text(call["name"])[:180] if "name" in call else "tool"
                        tool_calls.append({
                            "id": identity_text,
                            "name": tool_name,
                            "args": self.safe_tool_args(call["args"]) if "args" in call else {},
                            **({"media_prompt": self.media_prompt(call["args"])}
                               if "args" in call and tool_name in MEDIA_PROMPT_TOOLS else {}),
                        })
                        tool_id_bytes += len(identity_text.encode())
                        if len(tool_ids) > 128 or tool_id_bytes > 8192:
                            tool_ids, tool_calls, tool_ids_lazy = [], [], True
                            break
                    current = self.end(current)
        content_position = fields.get("content")
        public_text: str | None = None
        attachments: list[dict[str, Any]] = []
        media: list[dict[str, Any]] = []
        media_error = ""
        note = ""
        mid_turn = False
        linked_from: dict[str, str] | None = None
        from_editor: dict[str, str] | None = None
        held: list[dict[str, str]] = []
        kept_out: list[dict[str, str]] = []
        approval_id = refused = first_answer = ""
        chart_position, chart_label = None, ""
        if name == "ToolMessage" and "artifact" in fields:
            chart_position, chart_label = self.chart_artifact(fields["artifact"])
        if "additional_kwargs" in fields:
            metadata = self.fields(
                fields["additional_kwargs"],
                {
                    "platform_public_content",
                    "platform_attachments",
                    "platform_media",
                    "platform_media_error",
                    "platform_refused",
                    "platform_note",
                    "row_bot_ui",
                    "row_bot_turn_context",
                    "mid_turn",
                    FINAL_CHECK_KEY,
                },
            )
            if name == "HumanMessage" and "row_bot_turn_context" in metadata:
                # Row-Bot's per-turn context for the model (row_bot.turn_context): never a row
                # of the transcript, its exports or its search.
                self._note_turn_context(metadata["row_bot_turn_context"])
                return None
            if name == "HumanMessage":
                stored_position = content_position
                mid_turn = "mid_turn" in metadata and self._public_scalar(metadata["mid_turn"], 0) is True
                public_position = metadata.get("platform_public_content")
                if public_position is not None and self.node(public_position).kind == "str":
                    content_position = public_position
                if "platform_note" in metadata:
                    candidate = self.text(metadata["platform_note"], 32)
                    if candidate in PUBLIC_NOTES:
                        note = candidate
                if note == "continuation" or (not note and public_position is None):
                    earlier = self._earlier_keep_going(stored_position, content_position, note)
                    if earlier is not None:
                        note, public_text = earlier
                if "platform_attachments" in metadata:
                    attachments = self.safe_attachments(metadata["platform_attachments"])
                if "row_bot_ui" in metadata:
                    ui = self.fields(metadata["row_bot_ui"], {"learning_fallback", "backup_model", "linked_from",
                                                               "held", "kept_out", "from_editor"})
                    if "kept_out" in ui and not note:
                        kept_out = self.kept_out(ui["kept_out"])
                    if "held" in ui and note == "continuation":
                        held = self.held_messages(ui["held"])
                    if "linked_from" in ui and note == "linked":
                        origin = self.fields(ui["linked_from"], {"id", "title", "kind"})
                        found = {key: self.text(origin[key], 160) for key in ("id", "title", "kind") if key in origin}
                        if re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", found.get("id", "")) and found.get("title"):
                            linked_from = {"id": found["id"], "title": found["title"],
                                           "kind": "reply" if found.get("kind") == "reply" else "message"}
                    if "from_editor" in ui and not note:
                        # Typed in an editor (E4): the row says which one.
                        origin = self.fields(ui["from_editor"], {"id", "name"})
                        found = {key: self.text(origin[key], 64) for key in ("id", "name") if key in origin}
                        if re.fullmatch(r"[a-z][a-z0-9-]{0,31}", found.get("id", "")) and found.get("name"):
                            from_editor = {"id": found["id"], "name": found["name"]}
                    if "learning_fallback" in ui:
                        # Learning (preview): the main model finished a stuck personal model's turn. The
                        # row is the note's public sentence; the handover's own text (written for the
                        # model) never shows.
                        sentence = self.fields(ui["learning_fallback"], {"text"})
                        if "text" in sentence and self.node(sentence["text"]).kind == "str":
                            note, content_position = "personal_model_fallback", sentence["text"]
                    if "backup_model" in ui:
                        # The backup model took over this turn (#140): the row is the note's sentence,
                        # never the hand-over written for the model.
                        sentence = self.fields(ui["backup_model"], {"text"})
                        if "text" in sentence and self.node(sentence["text"]).kind == "str":
                            note, content_position = "backup_model", sentence["text"]
            elif name == "AIMessage" and "platform_public_content" in metadata:
                # A reply its provider's filter stopped: the chat keeps the words, no model is sent them again.
                if self.node(metadata["platform_public_content"]).kind == "str":
                    content_position = metadata["platform_public_content"]
            elif name == "AIMessage" and "row_bot_ui" in metadata:
                # A delegated agent's approval notice in its parent (B162):
                # the row names the approval, so React answers it in place.
                ui = self.fields(metadata["row_bot_ui"], {"approval_request_id", "watch_note", "hidden"})
                if "hidden" in ui and self._public_scalar(ui["hidden"], 0) is True:
                    return None  # The hand-over that wakes a chat for its agent, written for the model.
                if "approval_request_id" in ui:
                    candidate = self.text(ui["approval_request_id"], 128)
                    if re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", candidate):
                        approval_id = candidate
                if "watch_note" in ui and self.node(ui["watch_note"]).kind == "str" \
                        and self.text(ui["watch_note"], 16) == "ended":
                    # A watch that ran out (B4): Row-Bot's own quiet line, written without a model turn.
                    note = "watch"
            elif name == "ToolMessage":
                if "platform_media" in metadata:
                    media, media_error = self.safe_platform_media(metadata["platform_media"])
                if not media_error and "platform_media_error" in metadata:
                    candidate = self.text(metadata["platform_media_error"], 80)
                    if candidate in {"payload_too_large", "media_unavailable"}:
                        media_error = candidate
                if "platform_refused" in metadata:
                    refused = self.text(metadata["platform_refused"], 32)
            if name == "AIMessage" and FINAL_CHECK_KEY in metadata and self.node(metadata[FINAL_CHECK_KEY]).kind == "str":
                first_answer = self.text(metadata[FINAL_CHECK_KEY], MAX_FIRST_ANSWER_BYTES)
        cut_short = name == "AIMessage" and "response_metadata" in fields and self.cut_short(fields["response_metadata"])
        # Only the personal model's answer says so: never a step that calls a tool (a stuck run's).
        answered_by = ("personal_model" if name == "AIMessage" and not note and not tool_ids and not tool_ids_lazy
                       and "response_metadata" in fields and self.personal_model(fields["response_metadata"]) else "")
        return {"message_id": identity, "role": roles[name], "content_position": content_position,
                "public_text": public_text,
                "tool_call_ids": tool_ids, "tool_calls": tool_calls,
                "tool_calls_position": None if note else fields.get("tool_calls"), "tool_ids_lazy": tool_ids_lazy,
                "tool_call_id": self.text(fields["tool_call_id"]) if "tool_call_id" in fields else "",
                "attachments": attachments, "media": media, "media_error": media_error, "refused": refused, "note": note,
                "mid_turn": mid_turn,
                "linked_from": linked_from, "from_editor": from_editor, "held": held, "kept_out": kept_out,
                "approval_id": approval_id, "chart_position": chart_position, "chart_label": chart_label,
                "cut_short": cut_short, "answered_by": answered_by, "first_answer": first_answer}

    def _starts(self, position: int | None, text: str) -> bool:
        """Whether the string stored at *position* starts with *text*, reading no more of it than that."""
        if position is None:
            return False
        node, start = self.node(position), text.encode("utf-8")
        if node.kind != "str" or node.size < len(start):
            return False
        self.blob.seek(node.body)
        return self._read(len(start)) == start

    def _earlier_keep_going(self, stored: int | None, shown: int | None, note: str) -> tuple[str, str] | None:
        """(note, words) of a message Keep going saved before 5.6, when a chat kept only the prompt written for
        the model: the person's message for the first one, and the name its steps' notes have now."""
        if self._starts(stored, "[Goal mode started]\n"):
            from row_bot.goals import words_in_first_prompt

            words = words_in_first_prompt(self.text(stored, maximum=256 * 1024))
            if words:
                return "keep_going", words
        elif not note and (self._starts(stored, "[Goal continuation]\nObjective: ")
                           or self._starts(stored, "[Goal check failed]\nObjective: ")):
            return "continuation", "Keep going"  # A chat app's, saved as if the person had written it.
        if note == "continuation" and self._starts(shown, "Goal · turn "):
            return note, "Keep going" + self.text(shown)[len("Goal"):]
        return None

    def personal_model(self, position: int) -> bool:
        """Whether a reply came from a Learning personal-model version (its model's reserved name),
        for the chat's quiet "Answered by your personal model" line (L2c2). Never the untouched
        starting model Learning compares against."""
        keys = self.fields(position, {"model", "model_name"})
        for key in ("model", "model_name"):
            if key in keys:
                value = self.text(keys[key], 256).lower()
                if re.search(r"row-bot-personal-v\d+", value):
                    return True
        return False

    def cut_short(self, position: int) -> bool:
        """Whether a reply's provider metadata says the output token limit ended it (F17). Not when it cut off a tool
        call: the words before one are whole, and the turn went on or said why it ended."""
        from row_bot.providers.stop_reason import CUT_CALL_KEY, stop_reason, stopped_at_output_limit

        keys = self.fields(position, {"stop_reason", "done_reason", "finish_reason", "status", "incomplete_details",
                                      CUT_CALL_KEY})
        if CUT_CALL_KEY in keys:
            return False
        metadata: dict[str, Any] = {key: self.text(keys[key], 64)
                                    for key in keys.keys() - {"incomplete_details"}}
        if "incomplete_details" in keys:
            details = self.fields(keys["incomplete_details"], {"reason"})
            metadata["incomplete_details"] = {"reason": self.text(details["reason"], 64)} if details else {}
        return stopped_at_output_limit(stop_reason(metadata))

    def chart_artifact(self, position: int) -> tuple[int | None, str]:
        """Where a tool result's chart figure is, and its label, when its artifact holds one (WP D2).

        The figure is read only when a row is projected, within that row's bound.
        """
        from row_bot.rendered_results import CHART_ARTIFACT_KEY, LABEL_CHARS

        holder = self.fields(position, {CHART_ARTIFACT_KEY})
        if CHART_ARTIFACT_KEY not in holder:
            return None, ""
        chart = self.fields(holder[CHART_ARTIFACT_KEY], {"figure", "label"})
        if "figure" not in chart or self.node(chart["figure"]).kind != "str":
            return None, ""
        label = self.text(chart["label"], 4 * LABEL_CHARS)[:LABEL_CHARS] if "label" in chart else ""
        return chart["figure"], label

    def _chart_text(self, record: dict, room: int) -> str:
        """A chart kept in a result's artifact, as the chart text the transcript projection reads.

        Empty when the result has none or it doesn't fit in *room* bytes of the row, as a chart
        too large for its row never showed.
        """
        position = record.get("chart_position")
        if position is None or room <= 0:
            return ""
        from row_bot.application.transcript_blocks import MAX_CHART_JSON_CHARS
        from row_bot.rendered_results import CHART_MARKER

        figure = self.text(position, min(room, MAX_CHART_JSON_CHARS))
        if not figure:
            return ""
        label = record.get("chart_label") or ""
        text = f"{CHART_MARKER}{figure}\n\n{label}" if label else f"{CHART_MARKER}{figure}"
        return text if len(json.dumps(text, ensure_ascii=False).encode("utf-8")) + 32 <= room else ""

    def _json_string(self, position: int) -> Iterator[bytes]:
        node = self.node(position)
        if node.kind != "str":
            yield b'""'
            return
        yield b'"'
        decoder = codecs.getincrementaldecoder("utf-8")()
        offset, remaining = node.body, node.size
        while remaining:
            size = min(512, remaining)
            self.blob.seek(offset)
            text = decoder.decode(self._read(size), final=size == remaining)
            yield json.dumps(text, ensure_ascii=False)[1:-1].encode("utf-8")
            offset += size
            remaining -= size
        yield b'"'

    def content_chunks(self, record: dict) -> Iterator[bytes]:
        position = record.get("content_position")
        if record.get("public_text") is not None:
            yield json.dumps([{"type": "text", "text": record["public_text"]}], ensure_ascii=False).encode("utf-8")
            return
        yield b"["
        if position is not None:
            content = self.node(position)
            def positions() -> Iterator[int]:
                if content.kind == "str":
                    yield position
                elif content.kind == "array":
                    current = content.body
                    for _ in range(content.size):
                        fields = self.fields(current, {"type", "text"})
                        if "type" in fields and self.text(fields["type"]) == "text" and "text" in fields:
                            yield fields["text"]
                        current = self.end(current)
            for index, text_position in enumerate(positions()):
                if index:
                    yield b","
                yield b'{"type":"text","text":'
                yield from self._json_string(text_position)
                yield b"}"
        yield b"]"

    def public_text_chunks(self, record: dict) -> Iterator[str]:
        """Yield only public text, never JSON structure or nontext metadata."""
        if record.get("public_text") is not None:
            yield record["public_text"] + "\n"
            return
        position = record.get("content_position")
        if position is None:
            return
        content = self.node(position)
        def positions() -> Iterator[int]:
            if content.kind == "str":
                yield position
            elif content.kind == "array":
                current = content.body
                for _ in range(content.size):
                    fields = self.fields(current, {"type", "text"})
                    if "type" in fields and self.text(fields["type"]) == "text" and "text" in fields:
                        yield fields["text"]
                    current = self.end(current)
        for text_position in positions():
            node = self.node(text_position)
            if node.kind != "str":
                continue
            decoder = codecs.getincrementaldecoder("utf-8")()
            offset, remaining = node.body, node.size
            while remaining:
                size = min(512, remaining)
                self.blob.seek(offset)
                yield decoder.decode(self._read(size), final=size == remaining)
                offset += size
                remaining -= size
            yield "\n"

    def text_only(self, record: dict) -> bool:
        """Whether public text blocks represent the complete native content."""
        if record.get("public_text") is not None:
            return True
        position = record.get("content_position")
        if position is None:
            return False
        content = self.node(position)
        if content.kind == "str":
            return True
        if content.kind != "array":
            return False
        current = content.body
        for _ in range(content.size):
            block = self.node(current)
            if block.kind != "map" or block.size != 2:
                return False
            fields = self.fields(current, {"type", "text"})
            if (set(fields) != {"type", "text"} or self.text(fields["type"]) != "text"
                    or self.node(fields["text"]).kind != "str"):
                return False
            current = self.end(current)
        return True

    def tool_ids_chunks(self, record: dict) -> Iterator[bytes]:
        yield b"["
        position = record.get("tool_calls_position")
        emitted = False
        if position is not None:
            calls = self.node(position)
            current = calls.body
            if calls.kind == "array":
                for _ in range(calls.size):
                    fields = self.fields(current, {"id"})
                    if "id" in fields:
                        if emitted:
                            yield b","
                        yield from self._json_string(fields["id"])
                        emitted = True
                    current = self.end(current)
        yield b"]"

    def public_row(self, record: dict, maximum: int = 128 * 1024) -> dict:
        role, identity = record["role"], record["message_id"]
        row = {"id": f"user:submission:{identity}" if role == "user" else f"{role}:checkpoint:{identity}",
               "message_id": identity, "role": role, "tool_call_ids": record["tool_call_ids"],
               "tool_call_id": record["tool_call_id"], "blocks": []}
        if record["tool_ids_lazy"]:
            row["tool_calls_ref"] = identity + ":tool_calls"
        attachments = attachment_blocks(identity, record.get("attachments") or [])
        if record.get("media"):
            row["media"] = record["media"]
        if record.get("media_error"):
            row["media_error"] = record["media_error"]
        if record.get("refused"):
            row["refused"] = record["refused"]
        if record.get("note"):
            row["note"] = record["note"]
        if record.get("mid_turn"):
            row["mid_turn"] = True
        if record.get("linked_from"):
            row["linked_from"] = record["linked_from"]
        if record.get("from_editor"):
            row["from_editor"] = record["from_editor"]
        if record.get("held"):
            row["held"] = record["held"]
        if record.get("kept_out"):
            row["kept_out"] = record["kept_out"]
        if record.get("approval_id"):
            row["approval_id"] = record["approval_id"]
        if record.get("cut_short"):
            row["cut_short"] = True
        if record.get("first_answer"):
            row["first_answer"] = record["first_answer"]
        if record.get("answered_by"):
            row["answered_by"] = record["answered_by"]
        if record.get("used_lesson"):
            row["used_lesson"] = True
        if record.get("used_memories"):
            row["used_memories"] = record["used_memories"]
            if record.get("used_memories_all"):
                row["used_memories_all"] = True
        content = bytearray()
        for chunk in self.content_chunks(record):
            if len(content) + len(chunk) > maximum:
                return {
                    **row,
                    "blocks": attachments,
                    "content_status": "lazy",
                    "content_ref": identity,
                }
            content.extend(chunk)
        chart = self._chart_text(record, maximum - len(content))
        row["blocks"] = [*([{"type": "text", "text": chart}] if chart else []), *json.loads(content), *attachments]
        return row


def tool_that_ran(call: dict[str, Any] | None) -> str:
    """The tool a stored call ran: a tool found with tool_search is called through tool_invoke, which names it."""
    name, args = (call or {}).get("name"), (call or {}).get("args")
    if name == "tool_invoke" and isinstance(args, dict):
        name = args.get("name")
    return name if isinstance(name, str) else ""


def attachment_blocks(message_id: str, attachments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The file chips of a message, each with the same id however often it is read."""
    return [{
        "id": "attachment:" + hashlib.sha256(
            f"{message_id}\0{index}\0{item['attachment_ref']}\0{item['revision']}".encode()).hexdigest()[:24],
        "type": "attachment", **item,
    } for index, item in enumerate(attachments)]


@contextmanager
def open_checkpoint(conversation_id: str, revision: str = "") -> Iterator[BlobReader | None]:
    from row_bot import threads
    saver = threads.checkpointer
    with saver.cursor(transaction=False) as cursor:
        query = "SELECT rowid,checkpoint_id,type FROM checkpoints WHERE thread_id=? AND checkpoint_ns=''"
        params = [conversation_id]
        if revision:
            query += " AND checkpoint_id=?"
            params.append(revision)
        row = cursor.execute(query + " ORDER BY checkpoint_id DESC LIMIT 1", params).fetchone()
        if not row:
            yield None
            return
        if row[2] != "msgpack":
            raise ValueError("checkpoint_format_unsupported")
        with saver.conn.blobopen("checkpoints", "checkpoint", int(row[0]), readonly=True) as blob:
            yield BlobReader(blob, str(row[1]), conversation_id)
