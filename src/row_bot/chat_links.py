"""A link to a chat, in one short form: ``[Kitchen plans](/conversations/3f2a9c01b7de)``.

The tools that name a chat give this link in their result, so Row-Bot can hand it to the person as it is. The app
shows it as the chat's current name and opens the chat; it does nothing else. What the link's own words say is
never trusted there (a web page or a document could have written them), and an address that isn't exactly one
chat's is only its words. Where nothing can open it (a chat app, an email, an export), the name stands alone. The
same goes there for a link to a Home tab, such as the page of a document an answer cites.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable, Mapping
from contextlib import closing
from typing import Literal, TypedDict

# One chat's id: never a path, a query or a fragment. frontend/src/features/shell/chat-links.tsx reads the same.
CHAT_ID = r"[A-Za-z0-9][A-Za-z0-9:_-]{0,127}"
MAX_LOOKUPS = 20
_NAME_CHARS = 120
_ID = re.compile(CHAT_ID)
_ADDRESS = re.compile(rf"(?:/app-v2)?/conversations/({CHAT_ID})")
_LINK = re.compile(r"\[([^\]\n]{1,300})\]\((?:/app-v2)?/conversations/([^\s)]*)\)")
# ``[Lease.pdf, p. 3](/?tab=knowledge&view=documents&doc=…&page=3)``; a model leaves the first slash out at times.
_HOME = re.compile(r"\[([^\]\n]{1,300})\]\((?:/app-v2)?/?\?tab=[^\s)]*\)")


class LinkedChat(TypedDict):
    id: str
    state: Literal["present", "deleted", "unknown"]
    name: str


def is_chat_id(value: str) -> bool:
    return _ID.fullmatch(value) is not None


def link(conversation_id: str, name: str) -> str:
    """The chat as a link ready to paste; its name in quotes when its id can't stand in one."""
    words = " ".join(str(name or "").replace("[", "(").replace("]", ")").split())[:_NAME_CHARS] or "Untitled chat"
    return f"[{words}](/conversations/{conversation_id})" if is_chat_id(conversation_id) else f'"{words}"'


def linked_id(text: str) -> str:
    """The chat a pasted link or its address names; "" when *text* is neither."""
    given = str(text or "").strip()
    whole = _LINK.fullmatch(given)
    if whole:
        return whole[2] if is_chat_id(whole[2]) else ""
    address = _ADDRESS.fullmatch(given)
    return address[1] if address else ""


def as_words(text: str, names: Mapping[str, str] | None = None) -> str:
    """*text* with each chat link as its name (the one in *names* by id, else the link's own words) and each link
    to a Home tab, a cited document's too, as its words."""
    return _HOME.sub(r"\1", _LINK.sub(lambda found: (names or {}).get(found[2]) or found[1], text))


def linked_ids(text: str) -> list[str]:
    """The chats *text* links to, each once."""
    return list(dict.fromkeys(found[2] for found in _LINK.finditer(text) if is_chat_id(found[2])))


def look_up(conversation_ids: Iterable[str], *, viewer: str) -> list[LinkedChat]:
    """What the chat *viewer* may know of each chat it links to.

    ``present`` with its current name, or ``deleted``. Everything else is one answer, ``unknown``, so nothing tells
    them apart: an id that is no chat here, a chat that is Row-Bot's own work, and an incognito chat (unless one of
    the two started the other, as when chats read each other).
    """
    from row_bot import threads
    from row_bot.linked_conversations import is_private_to
    from row_bot.runtime import admissions

    asked = [item for item in dict.fromkeys(conversation_ids) if is_chat_id(item)][:MAX_LOOKUPS]
    if not asked:
        return []
    threads._ensure_thread_db()
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        rows = {str(row[0]): row[1:] for row in conn.execute(
            "SELECT thread_id, COALESCE(name, ''), COALESCE(deleted_at, ''), COALESCE(thread_type, '') "
            f"FROM thread_meta WHERE thread_id IN ({', '.join('?' * len(asked))})", asked)}
    found: list[LinkedChat] = []
    for item in asked:
        name, deleted_at, thread_type = rows.get(item, ("", "", ""))
        if item in rows and (thread_type in ("agent_child", "proactive") or is_private_to(viewer, item)):
            found.append({"id": item, "state": "unknown", "name": ""})
        elif deleted_at or admissions.deletion_state(item) != "active":
            found.append({"id": item, "state": "deleted", "name": ""})
        elif item in rows:
            found.append({"id": item, "state": "present", "name": str(name).strip()[:256] or "Untitled chat"})
        else:
            found.append({"id": item, "state": "unknown", "name": ""})
    return found


def with_names(text: str, *, viewer: str) -> str:
    """:func:`as_words` with each chat's name now, for a copy that leaves the app (an export)."""
    ids = linked_ids(text)
    if not ids:
        return as_words(text)
    names: dict[str, str] = {}
    for start in range(0, len(ids), MAX_LOOKUPS):
        names |= {chat["id"]: chat["name"] for chat in look_up(ids[start:start + MAX_LOOKUPS], viewer=viewer)
                  if chat["state"] == "present"}
    return as_words(text, names)
