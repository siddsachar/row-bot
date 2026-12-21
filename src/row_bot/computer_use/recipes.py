"""Recipes for chores every app shares (5.6 S5): ``save_as``, ``open_file`` and ``close``.

A recipe is a few of computer use's own actions in a row, each checked as a call of its own: the same
``policy.classify``, approval and secret-field gates, the same check that the person isn't using the computer
between steps. As in a batch (S3), only its first step may ask the person; a later step that would ask, or fail,
ends the recipe, and the result says exactly how far it got. A recipe never answers a "replace the file?" or
"save changes?" prompt: that comes back to the model, which asks the person. A path in Row-Bot's private data
folder is refused, as the shell refuses it.

The Save As and Open windows are Windows' own common dialogs, found by their File name box. On a Mac (shapes
recorded with Cua 0.64.4 on macOS 15, 21 Dec) the Save sheet names a file, not a path: the folder goes into its
Go to Folder sheet (Cmd+Shift+G), the name into Save As; the Open panel takes the whole path in Go to Folder.
"""

from __future__ import annotations

import platform
from collections.abc import Callable
from pathlib import Path
from typing import Any

from row_bot.computer_use import policy
from row_bot.computer_use.service import ComputerError

RECIPES = ("save_as", "open_file", "close", "upload_files")
# The most files upload_files puts on a page in one go.
MOST_UPLOADS = 20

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


def run(service: Any, act: Act, recipe: str, path: str = "", element: int | None = None) -> tuple[str, Any]:
    """Carry out *recipe* in the window Row-Bot works in: what each step did, and the window at the end.
    *element*: for upload_files, the id of the page's upload control."""

    steps = _Steps(service, act)
    try:
        if recipe == "upload_files":
            return _upload(steps, _uploads(path), element)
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
    """The recipe's file: a full path, outside Row-Bot's private data folder, and one that's there for open_file
    and upload_files."""

    from row_bot.data_paths import is_private_data_path

    text = str(path or "").strip().strip('"')
    target = Path(text)
    if not text or not target.is_absolute() or "\n" in text:
        raise ComputerError(f"{recipe} needs the file's full path.", code="input",
                            fix='For example path="/Users/name/Documents/notes.txt".' if _mac()
                            else r'For example path="C:\Users\Name\Documents\notes.txt".')
    if is_private_data_path(target):
        raise ComputerError("That's in Row-Bot's private data folder (conversations, settings, keys), which computer "
                            "use never saves into or opens.", code="not_allowed",
                            fix="Use a folder of the person's, such as Documents.")
    if recipe in {"open_file", "upload_files"} and not target.is_file():
        raise ComputerError(f"There's no file at {target}.", code="input", fix="Check the path, then try again.")
    return target


def _uploads(paths: str) -> list[Path]:
    """upload_files' files, one full path a line: each there, none in Row-Bot's private data, all in one folder."""

    files = [_file(line, "upload_files") for line in str(paths or "").splitlines() if line.strip()]
    if not files:
        raise ComputerError("upload_files needs the files' full paths, one a line.", code="input",
                            fix="Put them in path, one a line.")
    if len(files) > MOST_UPLOADS:
        raise ComputerError(f"upload_files takes up to {MOST_UPLOADS} files at a time.", code="input",
                            fix="Upload them in groups.")
    if len({file.parent for file in files}) > 1:
        raise ComputerError("upload_files takes files from one folder at a time.", code="input",
                            fix="Upload each folder's files in a call of its own.")
    if _mac() and len(files) > 1:
        raise ComputerError("On a Mac, upload_files takes one file at a time.", code="input",
                            fix="Upload each file in a call of its own.")
    return files


def _name_box(shot: Any) -> Any:
    """The File name box of a Save As or Open window in *shot* (a Mac Save sheet's Save As box), or None."""

    return next((element for element in getattr(shot, "elements", ()) or ()
                 if policy.role_of(element.role) in {"edit", "combobox", "textfield"}
                 and element.label.casefold().startswith(("file name", "save as"))), None)


def _go_to_box(shot: Any) -> Any:
    """A Mac Go to Folder sheet's path box (the text field after its "GoToWindow" sheet; its label is the last
    folder typed there once there was one), or None."""

    elements = list(getattr(shot, "elements", ()) or ())
    for number, element in enumerate(elements):
        if policy.role_of(element.role) == "sheet" and element.label == "GoToWindow":
            return next((field for field in elements[number + 1:] if policy.role_of(field.role) == "textfield"),
                        None)
    return None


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


def _mac_dialog(steps: _Steps, menu: str, keys: str) -> None:
    """A Mac app's Save or Open window from its File menu, or by its shortcut when the menu has no such item."""

    try:
        steps.do("menu", menu=menu)
    except ComputerError as error:
        if error.code != "input":
            raise
        steps.do("key", keys=keys)


def _go_to(steps: _Steps, place: Path, what: str) -> None:
    """A Mac Save or Open window at *place* (a folder, or a file to select) through its Go to Folder sheet."""

    steps.do("key", keys="cmd+shift+g")
    box = _go_to_box(steps.shot)
    if box is None:
        steps.stop(f"No Go to Folder sheet opened in the {what} window, so nothing was typed. Take a screenshot to "
                   "see it.")
    steps.do("type", id=box.index, text=str(place))
    steps.do("key", keys="enter")


def _save_as(steps: _Steps, target: Path) -> tuple[str, Any]:
    if _mac():
        if _name_box(steps.shot) is None:
            _mac_dialog(steps, "File > Save As...", "cmd+shift+s")
        if _name_box(steps.shot) is None:
            steps.stop("No Save window opened, so nothing was done in it. Open it from the app's File menu, then "
                       "call this again.")
        _go_to(steps, target.parent, "Save")
        box = _name_box(steps.shot)
        if box is None:
            steps.stop("The Save window closed after its folder was set, so the file may not be saved: see what it "
                       "says.")
        steps.do("type", id=box.index, text=target.name)
    else:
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
    if _mac():
        _mac_dialog(steps, "File > Open...", "cmd+o")
        _go_to(steps, target, "Open")  # It shows the file's folder with the file selected.
        steps.do("key", keys="enter")
        if _go_to_box(steps.shot) is not None or _title(steps.shot) == "Open":
            steps.stop("The Open window is still open, so the file may not have opened: see what it says.")
    else:
        box = _dialog(steps, ("ctrl+o",), "Open")
        steps.do("type", id=box.index, text=str(target))
        steps.do("key", keys="enter")
        if _name_box(steps.shot) is not None:
            steps.stop("The Open window is still open, so the file may not have opened: see what it says.")
    title = getattr(getattr(steps.shot, "window", None), "title", "") or "the window"
    return steps.end(f"Opened {target.name}: this is \"{title}\" now.")


def _upload(steps: _Steps, files: list[Path], element: int | None) -> tuple[str, Any]:
    """Put *files* on a web page: ask first (they leave this computer), click the page's upload control, then
    choose them in the Open window it opens."""

    if element is None:
        raise ComputerError("upload_files needs the id of the page's upload button.", code="input",
                            fix="Take a screenshot, or use find, and give its id.")
    names = ", ".join(file.name for file in files)
    with steps.service.asking(True):  # Before any input: a card replays the call.
        steps.service.confirm_upload(files)
    steps.do("click", id=element)
    if _mac():
        _go_to(steps, files[0], "Open")
        steps.do("key", keys="enter")
        if _go_to_box(steps.shot) is not None or _title(steps.shot) == "Open":
            steps.stop("The Open window is still open, so the file may not be chosen: see what it says.")
    else:
        box = _name_box(steps.shot)
        if box is None:
            steps.stop("No Open window opened after clicking it, so no file was chosen. Take a screenshot: the page "
                       "may want a different button, or show its own file picker.")
        if len(files) == 1:
            steps.do("type", id=box.index, text=str(files[0]))
        else:  # The folder first; then its files' names, quoted, in one go.
            steps.do("type", id=box.index, text=str(files[0].parent))
            steps.do("key", keys="enter")
            box = _name_box(steps.shot)
            if box is None:
                steps.stop("The Open window closed after its folder was set, so no file was chosen.")
            steps.do("type", id=box.index, text=" ".join(f'"{file.name}"' for file in files))
        steps.do("key", keys="enter")
        if _name_box(steps.shot) is not None:
            steps.stop("The Open window is still open, so the files may not be chosen: see what it says.")
    count = f"{len(files)} files" if len(files) > 1 else "1 file"
    return steps.end(f"Chose {count} for the page: {names}. Check the page lists them before going on.")


def _title(shot: Any) -> str:
    return getattr(getattr(shot, "window", None), "title", "") or ""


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
