"""Designer session state and shared mutation tracking.

A chat always works on the saved design: every read here loads it again, so a change made in the panel, in
another chat or by a helper agent is there at once, and nothing a failed call left in memory is kept. What a
chat remembers is only what it has *seen* (``_Seen``): which pages it has read since someone else changed
them, and the page order it knows. That is what lets ``tool.py`` refuse to write old text over a page the
person changed, or to act on "page 3" when page 3 is another page by now.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field

from row_bot.designer import storage
from row_bot.designer.history import UndoStack, snapshot
from row_bot.designer.state import DesignerPage, DesignerProject

logger = logging.getLogger(__name__)


class DesignerProjectGone(RuntimeError):
    """The chat's design was deleted."""


@dataclass
class _Seen:
    """What one chat knows of its design; the change stamps are ``DesignerProject.page_changes``' "at"."""

    project_id: str = ""
    read: dict[str, str] = field(default_factory=dict)  # Pages whose text it has read.
    told: dict[str, str] = field(default_factory=dict)  # Pages it was told have changed.
    order: tuple[str, ...] | None = None


_seen_by_key: dict[str, _Seen] = {}
# Titles of pages a running tool call changed without having read someone else's change to them.
_changed_unread: ContextVar[list[str] | None] = ContextVar("designer_changed_unread", default=None)

_active_projects_by_key: dict[str, DesignerProject] = {}
_undo_stacks_by_key: dict[str, UndoStack] = {}
_ui_active_key: str | None = None


def _project_key(project: DesignerProject) -> str:
    """Return the lookup key for a designer project."""

    if project.thread_id:
        return project.thread_id
    return f"project:{project.id}"


def _running_chat() -> str | None:
    """The running chat's key, or None outside one."""

    from row_bot.conversation_resources import current_execution_context

    resources = current_execution_context()
    if resources is not None:
        return resources.conversation_id
    try:
        from row_bot.agent import get_current_thread_id

        return get_current_thread_id() or None
    except Exception:
        return None


def _running_chat_design(thread_id: str) -> str:
    """The id of the design a running chat works on, without loading it."""

    from row_bot.conversation_resources import current_execution_context

    resources = current_execution_context()
    if resources is not None:
        binding = resources.resolve("artifact")
        return binding.resource_id if binding is not None else ""
    cached = _active_projects_by_key.get(thread_id)
    if cached is not None:
        return str(cached.id)
    try:
        from row_bot.threads import _get_thread_project_id

        return _get_thread_project_id(thread_id) or ""
    except Exception:
        return ""


def _get_execution_key() -> str | None:
    """Return the current execution thread key when available."""

    from row_bot.conversation_resources import current_execution_context

    thread_id = _running_chat()
    if thread_id and current_execution_context() is not None:
        project_id = _running_chat_design(thread_id)
        if project_id:
            bind_project_to_thread(thread_id, project_id)
        else:
            # A captured empty binding set cannot fall back to a visible project
            # or a previously cached execution for this conversation.
            _active_projects_by_key.pop(thread_id, None)
        return thread_id

    if thread_id:
        project_id = _running_chat_design(thread_id)
        if project_id:
            # A background parent/child must resolve its own durable project.
            # Returning the thread key even when loading fails prevents a
            # fallback to an unrelated project currently visible in the UI.
            try:
                bind_project_to_thread(thread_id, project_id)
            except Exception:
                _active_projects_by_key.pop(thread_id, None)
                logger.warning(
                    "Could not restore Designer project %s for thread %s",
                    project_id,
                    thread_id,
                    exc_info=True,
                )
        # An Agent execution thread without a Designer binding must resolve to
        # no project. Falling back to the visible UI project would let normal
        # chat, channels, Goals, or workflows inspect/edit an unrelated design.
        return thread_id
    return None


def _clear_agent_cache() -> None:
    """Drop cached graphs after the visible designer binding changes."""

    try:
        from row_bot.agent import clear_agent_cache

        clear_agent_cache()
    except Exception:
        logger.debug("Failed to clear agent cache after designer session change", exc_info=True)


def set_active_project(project: DesignerProject | None) -> None:
    """Called by the UI when entering or leaving the designer editor."""

    global _ui_active_key
    prev_key = _ui_active_key
    next_key = _project_key(project) if project is not None else None

    if project is not None:
        _active_projects_by_key[next_key] = project
        _undo_stacks_by_key.setdefault(next_key, UndoStack())
        _ui_active_key = next_key
    else:
        _ui_active_key = None

    if prev_key != _ui_active_key:
        _clear_agent_cache()


def bind_project_to_thread(thread_id: str, project_id: str) -> DesignerProject:
    """Bind the exact durable Designer project to an execution thread, as it is saved now."""

    thread_id = str(thread_id or "").strip()
    project_id = str(project_id or "").strip()
    if not thread_id or not project_id:
        raise ValueError("Designer thread and project ids are required.")
    project = storage.load_project(project_id)
    if project is None:
        _active_projects_by_key.pop(thread_id, None)
        raise DesignerProjectGone("This conversation's design is no longer there. It may have been deleted.")
    project._row_bot_page_order = _page_order(project)
    _active_projects_by_key[thread_id] = project
    _undo_stacks_by_key.setdefault(thread_id, UndoStack())
    return project


def _page_order(project: DesignerProject) -> tuple[str, ...]:
    return tuple(page.route_id for page in project.pages)


def _seen(project: DesignerProject) -> _Seen | None:
    """What the running chat has seen of *project*, or None outside a chat."""

    key = _running_chat()
    if key is None:
        return None
    seen = _seen_by_key.get(key)
    if seen is None or seen.project_id != project.id:
        seen = _seen_by_key[key] = _Seen(project_id=project.id)
    return seen


def unread_pages(project: DesignerProject) -> set[str]:
    """Ids of the pages someone else changed after this chat last read or wrote them."""

    seen = _seen(project)
    if seen is None:
        return set()
    key = _running_chat()
    return {
        page_id for page_id, change in project.page_changes.items()
        if change["by"] != key and seen.read.get(page_id) != change["at"]
    }


def changed_by_words(project: DesignerProject, page_id: str) -> str:
    """Who changed a page, as said to the model."""

    by = project.page_changes.get(page_id, {}).get("by")
    return "by hand" if by == storage.PERSON else "in another conversation"


def mark_page_read(project: DesignerProject, page: DesignerPage) -> None:
    """This chat has the page's whole text as it is now."""

    seen = _seen(project)
    if seen is not None and page.route_id in project.page_changes:
        seen.read[page.route_id] = project.page_changes[page.route_id]["at"]


def mark_pages_listed(project: DesignerProject) -> None:
    """This chat was given the page list as it is now, and which pages others changed."""

    seen = _seen(project)
    if seen is not None:
        seen.order = _page_order(project)
        seen.told = {key: change["at"] for key, change in project.page_changes.items()}


def page_moved(project: DesignerProject, index: int) -> bool:
    """Whether *index* (negative from the end) is another page than the one this chat knows there."""

    seen = _seen(project)
    if seen is None or seen.order is None:
        return False

    def at(order: tuple[str, ...]) -> str:
        return order[index] if -len(order) <= index < len(order) else ""

    return at(seen.order) != at(_page_order(project))


def pages_rearranged(project: DesignerProject) -> bool:
    """Whether pages were added, removed or moved since this chat last saw the list."""

    seen = _seen(project)
    return seen is not None and seen.order is not None and seen.order != _page_order(project)


@contextmanager
def changing_design() -> Iterator[list[str]]:
    """Hold the design's save lock, so nobody saves it between this call's reading and its writing.

    Never held while a model, the network or the person is waited for: the panel saves under the same lock.
    Yields what ``save_from_chat`` has to tell the chat: the pages it changed on top of a change by someone
    else that the chat has neither read nor been told about.
    """

    thread_id = _running_chat()
    project_id = _running_chat_design(thread_id) if thread_id else ""
    changed: list[str] = []
    token = _changed_unread.set(changed)
    try:
        with storage._project_save_lock(project_id) if project_id else nullcontext():
            yield changed
    finally:
        _changed_unread.reset(token)


def save_from_chat(project: DesignerProject) -> None:
    """Save a change one of the running chat's tools made."""

    seen = _seen(project)
    if seen is None:
        storage.save_project(project)
        return
    unread = unread_pages(project)
    before = {key: change["at"] for key, change in project.page_changes.items()}
    loaded = getattr(project, "_row_bot_page_order", None)
    storage.save_project(project, by=_running_chat() or storage.PERSON, unread=unread)
    order = _page_order(project)
    # It knows the order it just made, unless someone had rearranged the pages without its knowing.
    if seen.order is None or loaded is None or seen.order == loaded:
        seen.order = order
    project._row_bot_page_order = order
    changed = _changed_unread.get()
    for index, page in enumerate(project.pages):
        at = project.page_changes.get(page.route_id, {}).get("at", "")
        if page.route_id not in unread or at == before.get(page.route_id):
            continue
        if changed is not None and seen.told.get(page.route_id) != before.get(page.route_id):
            changed.append(f'{index} "{page.title}" ({changed_by_words(project, page.route_id)})')
        seen.told[page.route_id] = at


def clear_thread_session(thread_id: str) -> None:
    """Drop cached Designer and undo state owned by one conversation."""

    global _ui_active_key
    clean = str(thread_id or "").strip()
    if not clean:
        return
    _active_projects_by_key.pop(clean, None)
    _undo_stacks_by_key.pop(clean, None)
    _seen_by_key.pop(clean, None)
    if _ui_active_key == clean:
        _ui_active_key = None
        _clear_agent_cache()


def clear_project_session(project_id: str) -> None:
    """Drop every cached binding and undo stack for a deleted project."""

    global _ui_active_key
    clean = str(project_id or "").strip()
    if not clean:
        return
    keys = {
        key
        for key, project in _active_projects_by_key.items()
        if str(getattr(project, "id", "") or "") == clean
    }
    keys.add(f"project:{clean}")
    for key in keys:
        _active_projects_by_key.pop(key, None)
        _undo_stacks_by_key.pop(key, None)
        _seen_by_key.pop(key, None)
    if _ui_active_key in keys:
        _ui_active_key = None
        _clear_agent_cache()


def get_ui_active_project() -> DesignerProject | None:
    """Return the project currently bound to the visible designer UI."""

    if _ui_active_key is None:
        return None
    project = _active_projects_by_key.get(_ui_active_key)
    if project is None:
        return None
    newest = storage.load_project(project.id)
    if newest is not None:
        project = _active_projects_by_key[_ui_active_key] = newest
    return project


def get_active_project() -> DesignerProject | None:
    """Return the current context's design as it is saved now."""

    execution_key = _get_execution_key()
    if execution_key is not None:
        return _active_projects_by_key.get(execution_key)
    return get_ui_active_project()


def get_undo_stack() -> UndoStack | None:
    """Return the undo stack for the current project context, if any."""

    execution_key = _get_execution_key()
    if execution_key is not None:
        return _undo_stacks_by_key.get(execution_key)
    if _ui_active_key is None:
        return None
    return _undo_stacks_by_key.get(_ui_active_key)


def prepare_project_mutation(project: DesignerProject, label: str = "",
                              *, author: str = "user") -> None:
    """Capture undo state and save a persistent snapshot before a mutation.

    ``author`` should be ``"agent"`` when the mutation originates from a
    designer-agent tool call; it defaults to ``"user"`` for UI actions.
    """

    stack = _undo_stacks_by_key.setdefault(_project_key(project), UndoStack())
    stack.push(project)
    try:
        snapshot(project, label=label, author=author)
    except Exception:
        logger.debug("Failed to save snapshot before mutation", exc_info=True)
