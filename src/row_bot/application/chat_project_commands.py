"""Projects' commands that reach past the store: deleting one with its chats, and Undo (5.6 P1).

The store (``row_bot.chat_projects``) keeps the project and its chats' links. Deleting the chats too goes through
the same path as deleting a chat with Undo: its admission closes, its work stops, and it is held until Undo ends.
A chat whose work could not be stopped is kept and counted as blocked; it leaves the project with everything else
when Undo ends.
"""

from __future__ import annotations

from typing import Any

from row_bot import chat_projects


def delete_project(service: Any, project_id: str, *, delete_chats: bool) -> dict[str, Any]:
    """Delete a project with Undo on offer; its chats move out of it, or are deleted with it."""
    from row_bot.runtime import admissions
    from row_bot.thread_cleanup import hold_thread_deletion

    chats = chat_projects.hold_deletion(project_id)
    if not delete_chats:
        return {"project_id": project_id, "deleted_chats": 0, "blocked_chats": 0}
    stopped: list[str] = []
    blocked: list[str] = []
    for conversation_id in chats:
        admissions.close_admission(conversation_id)
        service.registry.stop(conversation_id, reason="delete")
        if service.registry.active(conversation_id):
            admissions.reopen_admission(conversation_id)
            blocked.append(conversation_id)
        else:
            stopped.append(conversation_id)
    if stopped:
        hold_thread_deletion(*stopped)
    return {"project_id": project_id, "deleted_chats": len(stopped), "blocked_chats": len(blocked)}


def restore_project(project_id: str) -> dict[str, Any]:
    """Undo a project's deletion, and bring back the chats deleted with it."""
    from row_bot.thread_cleanup import restore_held_thread

    restored = sum(1 for conversation_id in chat_projects.restore_held(project_id)
                   if restore_held_thread(conversation_id))
    return {"project_id": project_id, "restored_chats": restored}
