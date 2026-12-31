"""Undo and Redo on a memory Row-Bot saved in a chat (the Remembered chip, G1).

- ``read_saved_memory``: what a ``save_memory`` result says it did: the memory's id, its subject and whether
  the save added a new memory, updated one, replaced one or changed nothing. Only a new memory can be undone:
  undoing an update or a replacement would delete what the person had before.
- ``forget_saved_memory``: the person pressed Undo on the chip. The step must be a ``save_memory`` result in
  this conversation that added a memory; its id is read from that result, never from the client. The memory is
  deleted (its links and search entries with it) and a copy is held in this process for a few minutes, so Redo
  can put it back exactly: its project, source, links and recall stamps. Pressing Undo is the person's own
  action, so nothing is asked.
- ``restore_saved_memory``: Redo, from that copy. The copy is never written to disk: once the window ends, or
  Row-Bot restarts, a forgotten memory is gone.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass

from row_bot.application.client_platform import ClientPlatformError

SAVE_TOOL = "save_memory"
# How long Redo can bring a forgotten memory back.
HOLD_SECONDS = 10 * 60
_MAX_HELD = 64
_ID_LINE = re.compile(r"^ID: ([A-Za-z0-9_-]{1,128})$", re.MULTILINE)
_SUBJECT_LINE = re.compile(r"^Subject: (.{1,256})$", re.MULTILINE)
# The first line of a save_memory result says what it did (memory_tool._save_memory).
_ACTIONS = (
    ("Memory saved successfully.", "added"),
    ("Memory updated (merged with an existing one).", "updated"),
    ("Memory saved. It replaces an older memory", "replaced"),
    ("Already saved: nothing changed.", "unchanged"),
)


@dataclass(frozen=True)
class SavedMemory:
    memory_id: str
    subject: str
    action: str


def read_saved_memory(text: str) -> SavedMemory | None:
    """What a save_memory result did, or None when it saved nothing (incognito, a payment, an error)."""
    if not isinstance(text, str):
        return None
    first, _newline, rest = text.partition("\n")
    if first.startswith("Approval: "):
        first, _newline, rest = rest.partition("\n")
    action = next((name for heading, name in _ACTIONS if first.startswith(heading)), None)
    found = _ID_LINE.search(rest)
    if action is None or found is None:
        return None
    subject = _SUBJECT_LINE.search(rest)
    return SavedMemory(found.group(1), subject.group(1).strip() if subject else "", action)


def read_updated_memory(text: str) -> SavedMemory | None:
    """The memory an update_memory result rewrote, or None: nothing changed, or it is held for review and unnamed."""
    if not isinstance(text, str):
        return None
    first, _newline, rest = text.partition("\n")
    if first.startswith("Approval: "):
        first, _newline, rest = rest.partition("\n")
    found, subject = _ID_LINE.search(rest), _SUBJECT_LINE.search(rest)
    if first != "Memory updated successfully." or found is None or subject is None:
        return None
    return SavedMemory(found.group(1), subject.group(1).strip(), "updated")


@dataclass
class _Held:
    entity: dict
    relations: list[dict]
    recall: dict[str, str]
    until: float


_LOCK = threading.Lock()
_HELD: dict[tuple[str, str], _Held] = {}


def _sweep(now: float) -> None:
    for key in [key for key, held in _HELD.items() if held.until <= now]:
        del _HELD[key]
    while len(_HELD) > _MAX_HELD:
        del _HELD[min(_HELD, key=lambda key: _HELD[key].until)]


def _saved_in(conversation_id: str, message_id: str) -> SavedMemory:
    """The save a result message of this conversation's save_memory step made; not_found for anything else."""
    from row_bot.runtime.checkpoint_reader import open_checkpoint, tool_that_ran

    with open_checkpoint(conversation_id) as reader:
        if reader is None:
            raise ClientPlatformError("not_found")
        records = [record for _position, record in reader.records()]
        result = next((record for record in records
                       if record["message_id"] == message_id and record["role"] == "tool"), None)
        if result is None or not result.get("tool_call_id"):
            raise ClientPlatformError("not_found")
        call = next((item for record in records for item in record.get("tool_calls") or []
                     if item.get("id") == result["tool_call_id"]), None)
        # Only a memory Row-Bot's own save step saved: never an id copied into another message.
        if tool_that_ran(call) != SAVE_TOOL:
            raise ClientPlatformError("not_found")
        text = "".join(reader.public_text_chunks(result))
    saved = read_saved_memory(text)
    if saved is None:
        raise ClientPlatformError("not_found")
    return saved


def _name(subject: str) -> str:
    return f"'{subject[:200]}'" if subject else "the memory"


def _start(subject: str) -> str:
    """The memory's name at the start of a sentence."""
    name = _name(subject)
    return name[:1].upper() + name[1:]


def _project_gone(entity: dict) -> bool:
    """Whether the memory was learned in a project that has been deleted since."""
    from row_bot import chat_projects, project_memory

    project_id = project_memory.memory_project(entity)
    if not project_id:
        return False
    try:
        return chat_projects.get_project(project_id) is None
    except Exception:  # an unreadable projects store must not bring a memory back into a missing project
        return True


def forget_saved_memory(conversation_id: str, message_id: str, revision: str) -> dict[str, str]:
    """Undo one memory a save step added, as the chip showed it (*revision*); {status, message, subject}."""
    import row_bot.knowledge_graph as kg
    from row_bot.knowledge_views import read_saved_entity_detail

    saved = _saved_in(conversation_id, message_id)
    if saved.action != "added":
        return {"status": "unavailable", "subject": saved.subject[:256],
                "message": "This save changed a memory you already had, so Undo would remove more than it saved. "
                           "Edit the memory instead."}
    key = (conversation_id, message_id)
    with _LOCK:
        _sweep(time.monotonic())
        entity = kg.get_entity(saved.memory_id)
        if entity is None:
            return {"status": "gone", "subject": saved.subject[:256],
                    "message": f"{_start(saved.subject)} isn't saved any more."[:512]}
        subject = str(entity.get("subject") or saved.subject)[:256]
        if kg.is_the_person(entity) and entity["updated_at"] != entity["created_at"]:
            # The person's own record holds what other chats said too (saves before 5.6 say "saved" of it as well).
            return {"status": "unavailable", "subject": subject,
                    "message": "This was added to what Row-Bot knows about you, so Undo would remove more than it "
                               "saved. Edit the memory instead."}
        if read_saved_entity_detail(saved.memory_id).revision != revision:
            # Edited since (here or elsewhere): never forget words the person hasn't seen on the chip.
            return {"status": "changed", "subject": subject,
                    "message": f"{_start(subject)} changed since. Check it, then Undo again."[:512]}
        # Each link once (a link to itself is listed both ways), every column kept for restore_entities.
        relations = {relation["id"]: dict(relation)
                     for relation in kg.get_relations(saved.memory_id, direction="both")}
        held = _Held(dict(entity), list(relations.values()), kg.recall_stamps([saved.memory_id]),
                     time.monotonic() + HOLD_SECONDS)
        if not kg.delete_entity(saved.memory_id):
            return {"status": "gone", "subject": subject, "message": f"{_start(subject)} isn't saved any more."[:512]}
        _HELD[key] = held
        _sweep(time.monotonic())
    return {"status": "forgotten", "subject": subject, "message": f"Forgot {_name(subject)}."[:512]}


def restore_saved_memory(conversation_id: str, message_id: str) -> dict[str, str]:
    """Redo: put back the memory Undo forgot, exactly as it was; {status, message, subject}."""
    import row_bot.knowledge_graph as kg

    saved = _saved_in(conversation_id, message_id)
    key = (conversation_id, message_id)
    with _LOCK:
        _sweep(time.monotonic())
        held = _HELD.pop(key, None)
        if held is None:
            return {"status": "unavailable", "subject": saved.subject[:256],
                    "message": f"{_start(saved.subject)} can't be brought back now."[:512]}
        subject = str(held.entity.get("subject") or saved.subject)[:256]
        if _project_gone(held.entity):
            # Deleting a project makes its memories general; putting this one back in it would leave a memory
            # scoped to a project that no longer exists.
            return {"status": "unavailable", "subject": subject,
                    "message": f"{_start(subject)} can't be brought back: its project was deleted since."[:512]}
        if kg.get_entity(held.entity["id"]) is not None:
            return {"status": "unavailable", "subject": subject,
                    "message": f"{_start(subject)} is already saved again, so nothing was brought back."[:512]}
        kg.restore_entities([held.entity], held.relations, recall=held.recall)
    return {"status": "restored", "subject": subject,
            "message": f"'{subject[:200]}' is back." if subject else "The memory is back."}
