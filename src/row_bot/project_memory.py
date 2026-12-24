"""Projects and memory (5.6 P5): a focus boundary on recall, not a secret.

A memory learned in a project's chat carries the project (``properties.chat_project_id``), set once when the
memory is first saved. A project's chats recall their own memories and general memory, never another project's,
and rank their own a little higher; every other chat recalls everything, as before. The person's own record is
always general memory. Updating or replacing a memory keeps the scope it had, so a general memory never drops out
of other chats because one project's chat said something about it. Deleting a project makes its memories general.
"""

from __future__ import annotations

import json
from typing import Any

from row_bot.log_redaction import memory_logger

logger = memory_logger(__name__)

KEY = "chat_project_id"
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


def memory_project(entity: dict[str, Any]) -> str:
    """The project a memory was learned in, or ``""`` for general memory."""
    return str(_props(entity).get(KEY) or "")


def left_out(entity: dict[str, Any], project_id: str) -> bool:
    """Whether a chat in *project_id* leaves this memory out: it was learned in another project."""
    scope = memory_project(entity)
    return bool(project_id and scope and scope != project_id)


def own(entity: dict[str, Any], project_id: str) -> bool:
    """Whether this memory was learned in *project_id*."""
    return bool(project_id) and memory_project(entity) == project_id


def same_scope(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Whether two memories share a scope: the same project, or both general."""
    return memory_project(first) == memory_project(second)


def tag(properties: dict[str, Any], project_id: str, subject: str) -> dict[str, Any]:
    """A new memory's properties carrying its project; the person's own record stays general."""
    if project_id and " ".join(str(subject or "").lower().split()) not in _USER_SUBJECTS:
        properties[KEY] = project_id
    return properties


def keep_scope(properties: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    """*properties* for a change to *target*, with the scope *target* already had."""
    scope = memory_project(target)
    if scope:
        properties[KEY] = scope
    else:
        properties.pop(KEY, None)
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
