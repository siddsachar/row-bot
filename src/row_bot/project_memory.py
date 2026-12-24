"""Projects and memory (5.6 P5): a focus boundary on recall, not a secret.

A memory learned in a project's chat carries the project (``properties.chat_project_id``), set once when the
memory is first saved. A project's chats recall their own memories and general memory, never another project's,
and rank their own a little higher; every other chat recalls everything, as before. The person's own record is
always general memory. Updating or replacing a memory keeps the scope it had, so a general memory never drops out
of other chats because one project's chat said something about it. Deleting a project makes its memories general.

A memory taken from a document belongs to every project the document is in now. That is read from the document's
links (``chat_project_documents``), never copied onto the memory: adding a document to a project, moving it, taking
it out or deleting the project moves its memories too, the ones saved long before included. So once its document is
in a project, a memory is never merged with one from anywhere else: the other's facts would move with it. The one
thing kept on the memory is the person's own choice to make it general (``properties.chat_project_general``).

When the links can't be read, nobody can tell where a document's memories belong: they are left out of projects'
chats, merged with nothing and not exported, never taken for general memory. The same goes for a chat whose project
can't be read: it is not a chat outside projects.
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

KEY = "chat_project_id"
# Set on a document's memory the person moved to general memory: its document's projects no longer hold it.
GENERAL_KEY = "chat_project_general"
_DOCUMENT_SOURCE = "document:"
# How much higher a project's own memory ranks in its chats: enough to win a near tie ("the client" is this
# project's client), never enough to lift a weak match over the threshold.
OWN_PROJECT_BOOST = 0.05
_USER_SUBJECTS = frozenset({"user", "me", "the user", "myself"})


def chat_project(conversation_id: str) -> str | None:
    """The project a chat is in, or ``""`` (also while its project waits for Undo to end); None when that can't be
    read now. None is never "no project": such a chat recalls general memory only, and nothing is saved from it."""
    if not conversation_id:
        return ""
    try:
        from row_bot.chat_projects import project_of

        return project_of(conversation_id)
    except Exception:
        logger.warning("Could not read a chat's project; only general memory is recalled in it", exc_info=True)
        return None


def _props(entity: dict[str, Any]) -> dict[str, Any]:
    props = entity.get("properties") or {}
    if isinstance(props, str):
        try:
            props = json.loads(props)
        except (json.JSONDecodeError, TypeError):
            return {}
    return props if isinstance(props, dict) else {}


def _is_person(subject: Any) -> bool:
    return " ".join(str(subject or "").lower().split()) in _USER_SUBJECTS


def memory_project(entity: dict[str, Any]) -> str:
    """The project whose chat a memory was learned in, or ``""``. ``Scopes.of`` also counts a document's."""
    return str(_props(entity).get(KEY) or "")


class Scopes:
    """Which projects memories belong to, for one job: the documents' links are read once, when first needed."""

    def __init__(self) -> None:
        self._documents: dict[str, frozenset[str]] | None = None
        self.unreadable = False  # Whether the links could not be read, once something asked for them.

    def of(self, entity: dict[str, Any]) -> frozenset[str] | None:
        """The projects a memory belongs to; empty for general memory, None when that can't be told now."""
        props = _props(entity)
        learned_in = str(props.get(KEY) or "")
        projects = frozenset({learned_in} if learned_in else ())
        source = str(entity.get("source") or "")
        if not source.startswith(_DOCUMENT_SOURCE) or props.get(GENERAL_KEY) or _is_person(entity.get("subject")):
            return projects
        if self._documents is None and not self.unreadable:
            from row_bot.chat_projects import document_projects

            try:
                self._documents = document_projects()
            except Exception:
                self.unreadable = True
                logger.warning("Could not read which projects documents are in", exc_info=True)
        if self._documents is None:
            return None
        return projects | self._documents.get(source.removeprefix(_DOCUMENT_SOURCE), frozenset())

    def left_out(self, entity: dict[str, Any], project_id: str | None) -> bool:
        """Whether a chat in *project_id* leaves this memory out: it belongs only to other projects, or may.
        ``""`` is a chat outside projects, which leaves out nothing; None one whose project can't be read."""
        if project_id == "":
            return False
        projects = self.of(entity)
        return projects is None or (bool(projects) and project_id not in projects)

    def drop_links_left_out(self, memories: list[dict], candidates: list[dict], project_id: str | None) -> None:
        """Take from recalled *memories* the links that name a memory a chat in *project_id* leaves out.
        *candidates* are all the memories found; a link to one that isn't among them goes too."""
        if project_id == "":
            return
        seen = {entity["id"] for entity in candidates if not self.left_out(entity, project_id)}
        for memory in memories:
            if memory.get("relations"):
                memory["relations"] = [link for link in memory["relations"] if link.get("peer_id") in seen]

    def own(self, entity: dict[str, Any], project_id: str | None) -> bool:
        """Whether this memory belongs to *project_id*."""
        return bool(project_id) and project_id in (self.of(entity) or ())

    def may_merge(self, first: dict[str, Any], second: dict[str, Any]) -> bool:
        """Whether two memories may become one: both from chats (or the person) in the same project, or in none; or
        both from one document, or from documents in no project. Never a document's with a chat's."""
        documents = [str(entity.get("source") or "") for entity in (first, second)]
        documents = [source if source.startswith(_DOCUMENT_SOURCE) else "" for source in documents]
        projects = self.of(first)
        if projects != self.of(second) or bool(documents[0]) != bool(documents[1]):
            return False
        if bool(_props(first).get(GENERAL_KEY)) != bool(_props(second).get(GENERAL_KEY)):
            return False
        return documents[0] == documents[1] or projects == frozenset()

    def may_fill(self, entity: dict[str, Any], chat_project_id: str) -> bool:
        """Whether what a chat in *chat_project_id* says may be written into this memory: a project's chats only
        into what that project's chats taught, other chats only into general memory. Never into the memory of a
        document in a project, which moves with the document."""
        if str(entity.get("source") or "").startswith(_DOCUMENT_SOURCE) and chat_project_id:
            return False
        return self.of(entity) == frozenset({chat_project_id} if chat_project_id else ())

    def may_link(self, first: dict[str, Any], second: dict[str, Any], chat_project_id: str) -> bool:
        """Whether a link a chat in *chat_project_id* shows may join two memories: never two projects', and what a
        project's chat says only on a memory its chats taught, so that the link stays in the project."""
        scopes = self.of(first), self.of(second)
        if None in scopes or (all(scopes) and not scopes[0] & scopes[1]):
            return False
        if not chat_project_id:
            return True
        return not any(self.left_out(entity, chat_project_id) for entity in (first, second)) and any(
            memory_project(entity) == chat_project_id
            and not str(entity.get("source") or "").startswith(_DOCUMENT_SOURCE) for entity in (first, second))

    def seen_wherever(self, entity: dict[str, Any], other: dict[str, Any]) -> bool:
        """Whether every chat that recalls *entity* may recall *other* too, so *entity*'s text may name it."""
        projects, others = self.of(entity), self.of(other)
        return projects is not None and others is not None and (not others or bool(projects) and projects <= others)


def tag(properties: dict[str, Any], project_id: str, subject: str) -> dict[str, Any]:
    """A new memory's properties carrying its project; the person's own record stays general."""
    if project_id and not _is_person(subject):
        properties[KEY] = project_id
    return properties


def make_general(properties: dict[str, Any], source: str) -> dict[str, Any]:
    """*properties* for a memory the person moves to general memory, whichever projects its document is in."""
    properties.pop(KEY, None)
    if str(source or "").startswith(_DOCUMENT_SOURCE):
        properties[GENERAL_KEY] = True
    return properties


def keep_scope(properties: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    """*properties* for a change to *target*, with the scope *target* already had."""
    kept = _props(target)
    for key in (KEY, GENERAL_KEY):
        if kept.get(key):
            properties[key] = kept[key]
        else:
            properties.pop(key, None)
    return properties


def release(project_ids: list[str]) -> int:
    """Make the memories learned in these (deleted) projects general memory; returns how many changed."""
    if not project_ids:
        return 0
    import row_bot.knowledge_graph as kg

    changed = 0
    for entity in kg.entities_with_property(KEY, project_ids):
        props = _props(entity)
        props.pop(KEY, None)
        if kg.update_entity(entity["id"], entity.get("description") or "", properties=props) is not None:
            changed += 1
    return changed
