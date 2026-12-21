"""Recipes for chores every app shares (5.6 S5): ``save_as``, ``open_file`` and ``close``.

A recipe is a few of computer use's own actions in a row, each checked as a call of its own: the same
``policy.classify``, approval and secret-field gates, the same check that the person isn't using the computer
between steps. As in a batch (S3), only its first step may ask the person; a later step that would ask, or fail,
ends the recipe, and the result says exactly how far it got. A recipe never answers a "replace the file?" or
"save changes?" prompt: that comes back to the model, which asks the person. A path in Row-Bot's private data
folder is refused, as the shell refuses it.

The Save As and Open windows are Windows' own common dialogs, found by their File name box. On a Mac the Save
sheet names a file, not a path, so ``save_as`` and ``open_file`` say to do it step by step there.
"""

from __future__ import annotations

import platform
from collections.abc import Callable
from pathlib import Path
from typing import Any

from row_bot.computer_use.service import ComputerError

RECIPES = ("save_as", "open_file", "close")

Act = Callable[..., tuple[str, Any]]

# Words in a prompt that asks whether to replace a file that is there already (Windows' "Confirm Save As").
_REPLACE_WORDS = ("already exists", "replace it", "do you want to replace", "confirm save as")


class _Stopped(Exception):
    def __init__(self, text: str, shot: Any) -> None:
        super().__init__(text)
        self.text, self.shot = text, shot


class _Steps:
    """A recipe's steps so far: each one's own result, and the window after the latest."""

    def __init__(self, service: Any, act: Act) -> None:
        self.service, self.act = service, act
        self.lines: list[str] = []
        self.shot = service.latest()

    def do(self, action: str, **arguments: Any) -> Any:
        number = len(self.lines) + 1
        if number > 1:
            paused, fresh, still = self.service.settle(refresh=True)
            if still or fresh is not None or paused > 0:
                self.stop(f"Step {number} wasn't done: the person used the computer, so the recipe stopped there. "
                          "This is the window now: take your next step from it.",
                          fresh if fresh is not None else self.service.latest())
        try:
            with self.service.asking(number == 1):  # A card replays the call: only before any input.
                done, self.shot = self.act(action, **arguments)
        except ComputerError as error:
            if number == 1:
                raise
            self.stop(f"Step {number} wasn't done: {error.message} Nothing after it was done."
                      if error.code == "needs_ok" else f"Step {number}: {error.text()} Nothing after it was done.",
                      self.service.latest())
        self.lines.append(f"Step {number}: {done}")
        return self.shot

    def stop(self, why: str, shot: Any = None) -> None:
        raise _Stopped("\n".join([*self.lines, why]), shot if shot is not None else self.shot)

    def end(self, outcome: str) -> tuple[str, Any]:
        return "\n".join([*self.lines, outcome]), self.shot


def run(service: Any, act: Act, recipe: str, path: str = "") -> tuple[str, Any]:
    """Carry out *recipe* in the window Row-Bot works in: what each step did, and the window at the end."""

    steps = _Steps(service, act)
    try:
        if recipe == "save_as":
            return _save_as(steps, _file(path, recipe))
        if recipe == "open_file":
            return _open_file(steps, _file(path, recipe))
        if recipe == "close":
            return _close(steps)
    except _Stopped as stopped:
        return stopped.text, stopped.shot
    raise ComputerError(f'"{recipe}" isn\'t a recipe.', code="input", fix=f"Use one of: {', '.join(RECIPES)}.")


def _mac() -> bool:
    return platform.system() == "Darwin"


def _file(path: str, recipe: str) -> Path:
    """The recipe's file: a full path, outside Row-Bot's private data folder, and for open_file one that's there."""

    from row_bot.data_paths import is_private_data_path

    if _mac():
        raise ComputerError(f"{recipe} works with Windows' Save As and Open windows so far.", code="input",
                            fix="On a Mac, use the app's sheet step by step: Cmd+Shift+G there takes a folder.")
    text = str(path or "").strip().strip('"')
    target = Path(text)
    if not text or not target.is_absolute() or "\n" in text:
        raise ComputerError(f"{recipe} needs the file's full path.", code="input",
                            fix=r'For example path="C:\Users\Name\Documents\notes.txt".')
    if is_private_data_path(target):
        raise ComputerError("That's in Row-Bot's private data folder (conversations, settings, keys), which computer "
                            "use never saves into or opens.", code="not_allowed",
                            fix="Use a folder of the person's, such as Documents.")
    if recipe == "open_file" and not target.is_file():
        raise ComputerError(f"There's no file at {target}.", code="input", fix="Check the path, then try again.")
    return target


def _name_box(shot: Any) -> Any:
    """The File name box of a Save As or Open window in *shot*, or None."""

    return next((element for element in getattr(shot, "elements", ()) or ()
                 if element.role in {"Edit", "ComboBox"} and element.label.casefold().startswith("file name")), None)


def _asks_to_replace(shot: Any) -> bool:
    words = " ".join([getattr(getattr(shot, "window", None), "title", "") or "",
                      *(f"{element.label} {element.value}" for element in getattr(shot, "elements", ()) or ())])
    return any(word in words.casefold() for word in _REPLACE_WORDS)


def _dialog(steps: _Steps, keys: tuple[str, ...], what: str) -> Any:
    """The Save As or Open window: the one in front already, else opened with the app's own shortcut."""

    if _name_box(steps.shot) is not None:
        return _name_box(steps.shot)
    for chord in keys:
        steps.do("key", keys=chord)
        if _name_box(steps.shot) is not None:
            return _name_box(steps.shot)
    steps.stop(f"No {what} window opened, so nothing was done in it. Open it from the app's File menu, then call "
               "this again.")
    return None


def _save_as(steps: _Steps, target: Path) -> tuple[str, Any]:
    box = _dialog(steps, ("ctrl+shift+s", "f12"), "Save As")
    steps.do("type", id=box.index, text=str(target))
    steps.do("key", keys="enter")
    if _asks_to_replace(steps.shot):
        steps.stop(f"A prompt asks whether to replace {target.name}, which is there already. The recipe never "
                   "answers it: ask the person, then click their answer.")
    if _name_box(steps.shot) is not None:
        steps.stop("The Save As window is still open, so the file may not be saved: see what it says.")
    if not target.is_file():
        steps.do("wait", seconds=1)  # A large file takes the app a moment to write.
    if not target.is_file():
        steps.stop(f"The Save As window closed, but there's no file at {target} yet: take a screenshot to see "
                   "what happened.")
    return steps.end(f"Saved as {target}.")


def _open_file(steps: _Steps, target: Path) -> tuple[str, Any]:
    box = _dialog(steps, ("ctrl+o",), "Open")
    steps.do("type", id=box.index, text=str(target))
    steps.do("key", keys="enter")
    if _name_box(steps.shot) is not None:
        steps.stop("The Open window is still open, so the file may not have opened: see what it says.")
    title = getattr(getattr(steps.shot, "window", None), "title", "") or "the window"
    return steps.end(f"Opened {target.name}: this is \"{title}\" now.")


def _close(steps: _Steps) -> tuple[str, Any]:
    before = getattr(steps.shot, "window", None)
    if before is None:
        raise ComputerError("There's no window to close yet.", code="input",
                            fix="Take a screenshot of the app's window first.")
    steps.do("key", keys="cmd+w" if _mac() else "alt+f4")
    now = getattr(steps.shot, "window", None)
    if not _closed(steps.service, before):
        asks = f' ("{now.title}")' if now is not None and now.window_id != before.window_id else ""
        steps.stop(f"\"{before.title}\" didn't close: it may ask what to do with unsaved changes{asks}. The recipe "
                   "never answers that: ask the person, then click their answer.")
    return steps.end(f'Closed "{before.title}".')


def _closed(service: Any, window: Any) -> bool:
    """Whether *window* is gone from the open windows."""

    try:
        return all(item.window_id != window.window_id for item in service.windows())
    except ComputerError:
        return False
