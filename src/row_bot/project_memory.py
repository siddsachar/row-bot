"""Projects and memory (5.6 P5): a focus boundary on recall, not a secret.

A memory learned in a project's chat carries the project (``properties.chat_project_id``), set once when the
memory is first saved. A project's chats recall their own memories and general memory, never another project's,
and rank their own a little higher; every other chat recalls everything, as before. The person's own record is
always general memory. Updating or replacing a memory keeps the scope it had, so a general memory never drops out
of other chats because one project's chat said something about it. Deleting a project makes its memories general.

A memory taken from a document belongs to every project the document is in now. That is read from the document's
links (``chat_project_documents``), never copied onto the memory: adding a document to a project, moving it, taking
it out or deleting the project moves its memories too, the ones saved long before included. The one thing kept on
the memory is the person's own choice to make it general (``properties.chat_project_general``).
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


def chat_project(conversation_id: str) -> str:
    """The project a chat is in, or ``""`` (also while its project waits for Undo to end)."""
    if not conversation_id:
        return ""
    try:
        from row_bot.chat_projects import project_of

        return project_of(conversation_id)
    except Exception:
        logger.debug("Could not read a chat's project; recalling as outside projects", exc_info=True)
        return ""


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

    def of(self, entity: dict[str, Any]) -> frozenset[str]:
        """The projects a memory belongs to; empty for general memory."""
        props = _props(entity)
        learned_in = str(props.get(KEY) or "")
        projects = frozenset({learned_in} if learned_in else ())
        source = str(entity.get("source") or "")
        if not source.startswith(_DOCUMENT_SOURCE) or props.get(GENERAL_KEY) or _is_person(entity.get("subject")):
            return projects
        if self._documents is None:
            self._documents = _document_projects()
        return projects | self._documents.get(source.removeprefix(_DOCUMENT_SOURCE), frozenset())

    def left_out(self, entity: dict[str, Any], project_id: str) -> bool:
        """Whether a chat in *project_id* leaves this memory out: it belongs only to other projects."""
        projects = self.of(entity) if project_id else frozenset()
        return bool(projects) and project_id not in projects

    def own(self, entity: dict[str, Any], project_id: str) -> bool:
        """Whether this memory belongs to *project_id*."""
        return bool(project_id) and project_id in self.of(entity)

    def same(self, first: dict[str, Any], second: dict[str, Any]) -> bool:
        """Whether two memories share a scope: the same projects, or both general."""
        return self.of(first) == self.of(second)


def _document_projects() -> dict[str, frozenset[str]]:
    try:
        from row_bot.chat_projects import document_projects

        return document_projects()
    except Exception:
        logger.warning("Could not read the projects' documents; their memories count as general", exc_info=True)
        return {}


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
