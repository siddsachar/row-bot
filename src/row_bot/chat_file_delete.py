"""Deleting one of a chat's files, with ten minutes to undo it (5.6).

One delete takes what one tile in the chat's Files shows: every version of an output, or every part of a long
recording (joined by the recording's own record). The files move into a hold of their own in the chat's folder
(``media/<chat>/held/<hold>/``), all of them or none, and are deleted when its ten minutes are over; Undo moves
them back as they were. Until then they count as storage, and deleting the chat takes them with it at once.

A hold can never end early. It is over once this run of Row-Bot has itself seen it for ten minutes, or once the
calendar clock and the computer's running clock both say ten minutes passed: either alone can be wrong (a changed
date; a data folder now on another computer). A hold whose record can't be read is kept.

The hold's record says what is happening before it happens: ``moving`` (cut short, everything goes back),
``held``, or ``ending`` (cut short, the delete is finished). After Undo the record alone stays, as ``undone``, until
the same files are deleted again: the step that deleted them, and Row-Bot, can tell they are back.

Nothing still in use is deleted (``in_use``): the refusal names what uses it, never where the file is.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from row_bot import file_replace

logger = logging.getLogger(__name__)

UNDO_SECONDS = 600.0
HELD = "held"
HOLD_ID = re.compile(r"del-[0-9a-f]{12}")
_RECORD = "hold.json"
_RETRY_SECONDS = 60.0  # A file held open by another program: tried again after this long.
_OPEN_ELSEWHERE = "It’s open somewhere. Close it and try again."
_GONE = "It’s already gone for good: the 10 minutes to undo it are over."
State = Literal["moving", "held", "ending", "undone"]


class DeleteError(ValueError):
    """A file that isn't deleted, or can't be brought back; the message says why in plain words."""


@dataclass(frozen=True)
class Item:
    """What one delete takes."""

    conversation_id: str
    title: str
    kind: str
    # A long recording's parts; else 1. How many versions the output has; else 1.
    parts: int
    versions: int
    size_bytes: int
    files: tuple[dict[str, Any], ...]  # Each file: ``ref``, ``name``, ``output_id``.
    recording_id: str = ""

    @property
    def refs(self) -> frozenset[str]:
        return frozenset(file["ref"] for file in self.files)


@dataclass
class Hold:
    """Deleted files that Undo can still bring back, as their record keeps them."""

    hold_id: str
    conversation_id: str
    state: State
    title: str
    kind: str
    parts: int
    versions: int
    size_bytes: int
    files: list[dict[str, Any]]
    recording_id: str
    deleted_at: float  # The calendar clock's.
    clock: float  # The computer's running clock's.


# When this run of Row-Bot first saw each hold, on its own clock.
_SEEN: dict[str, float] = {}
_TIMER_LOCK = threading.Lock()
_TIMER: threading.Timer | None = None


def _lock() -> Any:
    from row_bot.application import attachments

    return attachments._LOCK  # Files are listed, added and read under it.


def _media() -> Path:
    from row_bot import threads

    return Path(threads._MEDIA_DIR)


def size_words(size: int) -> str:
    """As the chat's Files say it: "4.3 GB", "12.0 MB", "3 KB"."""
    if size >= 1 << 30:
        return f"{size / (1 << 30):.1f} GB"
    return f"{size / (1 << 20):.1f} MB" if size >= 1 << 20 else f"{max(1, -(-size // 1024))} KB"


def amount_words(item: Item | Hold) -> str:
    """"22 parts, 4.3 GB"; "3 versions, 12.0 MB"; "4.1 MB"."""
    count = (f"{item.parts} parts, " if item.parts > 1 else f"{item.versions} versions, " if item.versions > 1 else "")
    return count + size_words(item.size_bytes)


def _title(output: dict[str, Any]) -> str:
    """The output as its tile names it (the client's ``outputTitle``)."""
    name = str(output["name"])
    if output["role"] == "upload":
        return str(output["file_name"])
    if re.search(r"\s", name) or name != name.lower():
        return name
    words = re.sub(r"-+", " ", name).strip()
    return words[:1].upper() + words[1:]


# ── What a delete takes, and what stops it ──────────────────────────────────


def item(ref: str, conversation_id: str) -> Item:
    """What deleting this file of this chat takes; ``DeleteError`` when the chat has no such file."""
    from row_bot import media_library, recordings

    if not conversation_id or not media_library.REF.fullmatch(ref) or ref.rpartition(":")[0] != conversation_id:
        raise DeleteError("There’s no such file in this chat.")
    try:
        output, files = media_library.whole(ref)
    except Exception as exc:  # A chat being deleted, or its files unreadable now.
        logger.debug("A file to delete wasn't found (%s)", type(exc).__name__)
        raise DeleteError("There’s no such file in this chat any more.") from None
    record = recordings.of_file(ref)
    parts = 1 + len(output["later_parts"])
    return Item(conversation_id=conversation_id, title=_title(output), kind=output["kind"], parts=parts,
                versions=1 if parts > 1 else len(files), size_bytes=sum(file["size"] for file in files),
                files=tuple({"ref": file["ref"], "name": file["name"], "output_id": file["output_id"]}
                            for file in files),
                recording_id=record.recording_id if record is not None else "")


def _being_recorded(found: Item) -> str:
    from row_bot import recordings

    active = {record.recording_id for record in recordings.list_recordings(found.conversation_id) if record.active}
    return ("It’s still being saved. Try again in a moment."
            if any(file["output_id"][:12] in active for file in found.files) else "")


def _being_edited(found: Item) -> str:
    from row_bot import video_edits

    return ("A video is being made from it. Try again when that’s done."
            if any(edit.reads & found.refs for edit in video_edits.active_edits()) else "")


def _in_a_video(found: Item) -> str:
    from row_bot import video_projects

    title = video_projects.using(found.conversation_id, found.refs)
    return f"The video “{title}” uses it." if title else ""


def _is_the_logo(found: Item) -> str:
    from row_bot import video_brand

    return ("It’s your brand kit’s logo. Choose another logo first."
            if video_brand.load().logo in found.refs else "")


def _is_a_look(found: Item) -> str:
    from row_bot import media_library

    look = next((look for file in found.files if (look := media_library.look_of(file["ref"]))), "")
    kind, _, name = look.partition(": ")
    return f"It’s a picture of your saved {kind} “{name}”. Take that tag off it in Library › Media first." if look else ""


def _in_a_post(found: Item) -> str:
    from row_bot.tools import x_posting

    return ("A post waiting to go out on X uses it."
            if any(str(entry.get("path") or "") in found.refs for _post, _index, entry in x_posting._waiting_files())
            else "")


def _in_a_message(found: Item) -> str:
    from row_bot import threads
    from row_bot.application import client_queue

    draft = (threads.load_thread_draft(found.conversation_id) or threads.waiting_draft(found.conversation_id)
             or {}).get("attachments") or []
    if any(isinstance(file, dict) and file.get("attachment_ref") in found.refs for file in draft):
        return "It’s attached to the message you’re writing. Take it off that message first."
    if client_queue.waiting_files(found.conversation_id) & found.refs:
        return "It’s attached to a message waiting to be sent."
    return ""


_CHECKS: tuple[Callable[[Item], str], ...] = (_being_recorded, _being_edited, _in_a_video, _is_the_logo, _is_a_look,
                                              _in_a_post, _in_a_message)


def in_use(found: Item) -> str:
    """Why these files can't be deleted now: what uses them, in a sentence. "" when nothing does; a use that can't
    be checked counts as one."""
    for check in _CHECKS:
        try:
            why = check(found)
        except Exception as exc:
            logger.warning("What uses a chat's file couldn't be checked (%s: %s)", check.__name__, type(exc).__name__)
            return "Row-Bot couldn’t check whether something uses it. Try again."
        if why:
            return why
    return ""


# ── A hold's record ─────────────────────────────────────────────────────────


def _as(hold: Hold, state: State) -> Hold:
    hold.state = state
    return hold


def _write(folder: Path, hold: Hold) -> None:
    partial = folder / f"{_RECORD}.part"
    partial.write_text(json.dumps(asdict(hold)), encoding="utf-8", newline="\n")
    file_replace.replace(partial, folder / _RECORD)


def _read(folder: Path) -> Hold | None:
    """A hold as its record says it, checked; None when it can't be read (it is kept)."""
    try:
        data = json.loads((folder / _RECORD).read_text(encoding="utf-8"))
        hold = Hold(hold_id=str(data["hold_id"]), conversation_id=str(data["conversation_id"]), state=data["state"],
                    title=str(data["title"]), kind=str(data["kind"]), parts=int(data["parts"]),
                    versions=int(data["versions"]), size_bytes=int(data["size_bytes"]),
                    files=[{key: str(file[key]) for key in ("ref", "name", "output_id")} for file in data["files"]],
                    recording_id=str(data["recording_id"]), deleted_at=float(data["deleted_at"]),
                    clock=float(data["clock"]))
    except (OSError, ValueError, TypeError, KeyError):
        return None
    from row_bot.media_library import REF

    good = (hold.hold_id == folder.name and hold.conversation_id == folder.parent.parent.name
            and hold.state in ("moving", "held", "ending", "undone") and hold.files
            and all(REF.fullmatch(file["ref"]) and file["ref"].rpartition(":")[0] == hold.conversation_id
                    for file in hold.files))
    return hold if good else None


def _folders(conversation_id: str = "") -> Iterator[Path]:
    """The holds' folders: one chat's, or every chat's."""
    root = _media()
    try:
        chats = [root / conversation_id] if conversation_id else list(root.iterdir())
    except OSError:
        return
    for chat in chats:
        try:
            yield from [path for path in (chat / HELD).iterdir() if HOLD_ID.fullmatch(path.name)]
        except OSError:  # Most chats have none.
            continue


def _all(conversation_id: str = "") -> list[tuple[Path, Hold]]:
    return [(folder, hold) for folder in _folders(conversation_id) if (hold := _read(folder)) is not None]


def seconds_left(folder: Path, hold: Hold) -> float:
    """How long Undo still works, at least; 0 or less once the hold is over (see the module's words)."""
    running = time.monotonic()
    seen = running - _SEEN.setdefault(str(folder), running)
    # Fewer seconds than at the delete: the computer was started again, so at least as long as it has run passed.
    since = running - hold.clock if running >= hold.clock else running
    return UNDO_SECONDS - max(seen, min(since, time.time() - hold.deleted_at))


def held_names(conversation_id: str) -> list[dict[str, str]]:
    """The held files' names in one chat, each with its output: a new file doesn't take one."""
    return [file for _folder, hold in _all(conversation_id) if hold.state != "undone" for file in hold.files]


def view(folder: Path, hold: Hold) -> dict[str, Any]:
    return {"hold_id": hold.hold_id, "conversation_id": hold.conversation_id, "title": hold.title, "kind": hold.kind,
            "parts": hold.parts, "versions": hold.versions, "size_bytes": hold.size_bytes,
            "seconds_left": max(0, min(int(UNDO_SECONDS), int(seconds_left(folder, hold))))}


def held(conversation_id: str) -> list[dict[str, Any]]:
    """What was deleted in one chat and can still come back, the newest first."""
    holds = sorted(((folder, hold) for folder, hold in _all(conversation_id) if hold.state == "held"),
                   key=lambda pair: -pair[1].deleted_at)
    return [view(folder, hold) for folder, hold in holds]


def find(hold_id: str) -> dict[str, Any] | None:
    """Something deleted, in any chat, that can still come back; None once it can't."""
    if not HOLD_ID.fullmatch(hold_id):
        return None
    return next((view(folder, hold) for folder in _folders() if folder.name == hold_id
                 and (hold := _read(folder)) is not None and hold.state == "held"), None)


def undone(hold_id: str) -> bool:
    """Whether something deleted was brought back with Undo, and is still in its chat."""
    if not HOLD_ID.fullmatch(hold_id):
        return False
    return any(folder.name == hold_id and (hold := _read(folder)) is not None and hold.state == "undone"
               and (folder.parent.parent / _names(hold.files[0]["ref"])[0]).is_file() for folder in _folders())


def brought_back(conversation_id: str) -> frozenset[str]:
    """The files of one chat that were deleted and then brought back with Undo."""
    return frozenset(file["ref"] for _folder, hold in _all(conversation_id) if hold.state == "undone"
                     for file in hold.files)


# ── Delete and Undo ─────────────────────────────────────────────────────────


def _names(ref: str) -> tuple[str, str]:
    attachment_id = ref.rpartition(":")[2]
    return f"attachment_{attachment_id}.bin", f"attachment_{attachment_id}.json"


def delete(ref: str, conversation_id: str) -> dict[str, Any]:
    """Delete one item of a chat: its files are held for ten minutes, then gone. All of them or none."""
    from row_bot.application import attachments
    from row_bot import recordings

    with _lock():
        found = item(ref, conversation_id)
        if why := in_use(found):
            raise DeleteError(why)
        chat = _media() / conversation_id
        hold = Hold(hold_id=f"del-{uuid.uuid4().hex[:12]}", conversation_id=conversation_id, state="moving",
                    title=found.title, kind=found.kind, parts=found.parts, versions=found.versions,
                    size_bytes=found.size_bytes, files=[dict(file) for file in found.files],
                    recording_id=found.recording_id, deleted_at=time.time(), clock=time.monotonic())
        folder = chat / HELD / hold.hold_id
        try:
            attachments.keep_names(conversation_id)
            attachments._safe_path(_media(), folder)
            folder.mkdir(parents=True)
            _write(folder, hold)
        except (OSError, attachments.AttachmentError):
            logger.warning("A chat's file couldn't be set aside for deleting", exc_info=True)
            _drop(folder)
            raise DeleteError(_OPEN_ELSEWHERE) from None
        _SEEN[str(folder)] = hold.clock
        try:
            for file in hold.files:
                for name in _names(file["ref"]):
                    file_replace.rename(attachments._safe_path(_media(), chat / name), folder / name)
            if hold.recording_id:
                recordings.set_deleted(hold.recording_id, True)
            _write(folder, _as(hold, "held"))
        except Exception as exc:
            logger.info("A chat's file couldn't be moved to delete it (%s); it is put back", type(exc).__name__)
            _put_back(folder, hold)
            raise DeleteError(_OPEN_ELSEWHERE) from None
        for other, earlier in _all(conversation_id):  # An earlier delete's Undo no longer holds.
            if earlier.state == "undone" and found.refs & {file["ref"] for file in earlier.files}:
                _drop(other)
        for file in hold.files:  # Its small pictures and copies, made again if it comes back.
            attachments._forget(attachments._managed_root(_media()),
                                attachments._managed_root(_media()) / conversation_id, file["ref"].rpartition(":")[2])
        _schedule()
        return view(folder, hold)


def _put_back(folder: Path, hold: Hold, *, keep: bool = False) -> bool:
    """Move a hold's files back into the chat and forget the hold (its record stays with *keep*); whether all are
    back. One that can't move yet stays held as ``moving``, and is tried again."""
    from row_bot import recordings

    chat = folder.parent.parent
    try:
        if hold.state != "moving":
            _write(folder, _as(hold, "moving"))
        for file in hold.files:
            for name in _names(file["ref"]):
                if (folder / name).exists():
                    file_replace.rename(folder / name, chat / name)
    except OSError:
        logger.warning("A deleted file couldn't be put back yet; trying again soon")
        _schedule(_RETRY_SECONDS)
        return False
    if hold.recording_id:
        recordings.set_deleted(hold.recording_id, False)
    if keep:
        try:
            _write(folder, _as(hold, "undone"))
            return True
        except OSError:  # They are back all the same; only the mark is missing.
            logger.info("An Undo couldn't be noted")
    _drop(folder)
    return True


def _drop(folder: Path) -> None:
    """Remove a hold's record and folder once its files are out, and the chat's folder of holds with its last one.
    A folder that still has anything else in it stays, record and all."""
    try:
        if any(not path.name.startswith(_RECORD) for path in folder.iterdir()):
            logger.warning("A deleted file's hold still has something in it; it stays")
            return
        for name in (f"{_RECORD}.part", _RECORD):
            (folder / name).unlink(missing_ok=True)
        folder.rmdir()
        folder.parent.rmdir()
    except OSError:  # Other holds are there, or a file is open: start-up looks again.
        pass
    _SEEN.pop(str(folder), None)


def undo(hold_id: str, conversation_id: str) -> dict[str, Any]:
    """Bring a deleted item back exactly as it was, while its hold lasts."""
    from row_bot.application import attachments

    if not HOLD_ID.fullmatch(hold_id):
        raise DeleteError(_GONE)
    with _lock():
        try:
            attachments._conversation(conversation_id)
        except attachments.AttachmentError:  # Its chat is deleted, or being deleted.
            raise DeleteError("Its chat is being deleted.") from None
        folder = _media() / conversation_id / HELD / hold_id
        hold = _read(folder)
        if hold is None or hold.state != "held":
            raise DeleteError(_GONE)
        found = view(folder, hold)
        if not _put_back(folder, hold, keep=True):
            raise DeleteError(_OPEN_ELSEWHERE)
        return {**found, "seconds_left": 0}


# ── When a hold ends ────────────────────────────────────────────────────────


def _end(folder: Path, hold: Hold) -> bool:
    """Delete a hold's files for good; whether they are gone. What pointed to them is told first; each step can be
    done again, so an end cut short is finished by the next one."""
    from row_bot import media_library, recordings, storage_areas, video_projects

    refs = frozenset(file["ref"] for file in hold.files)
    if hold.recording_id:
        recordings.forget_video(hold.recording_id)
    video_projects.videos_deleted(hold.conversation_id, refs)
    media_library.forget_tags(refs)
    try:
        for file in hold.files:
            for name in _names(file["ref"]):
                (folder / name).unlink(missing_ok=True)
    except OSError:
        logger.warning("A deleted file couldn't be removed yet; trying again soon")
        return False
    _drop(folder)
    storage_areas.forget_sizes()
    return True


def finish_due() -> None:
    """End every hold whose time is over, and finish what was cut short; then wait for the next."""
    waits: list[float] = []
    for folder, _hold in [pair for pair in _all() if pair[1].state != "undone"]:
        try:
            with _lock():
                hold = _read(folder)
                if hold is None or hold.state == "undone":  # Undone, or its chat deleted, meanwhile.
                    continue
                if hold.state == "moving":
                    if not _put_back(folder, hold):
                        waits.append(_RETRY_SECONDS)
                    continue
                left = seconds_left(folder, hold)
                if hold.state == "held" and left > 0:
                    waits.append(left)
                    continue
                _write(folder, _as(hold, "ending"))
            if not _end(folder, hold):
                waits.append(_RETRY_SECONDS)
        except Exception:
            logger.warning("A deleted file's hold couldn't be finished; trying again soon", exc_info=True)
            waits.append(_RETRY_SECONDS)
    if waits:
        _schedule(min(waits))


def _schedule(delay: float = UNDO_SECONDS) -> None:
    """Look again once *delay* is over, or sooner when an earlier look is already waiting."""
    global _TIMER
    with _TIMER_LOCK:
        due = time.monotonic() + max(0.0, delay) + 0.5
        if _TIMER is not None and _TIMER.is_alive() and getattr(_TIMER, "due", 0.0) <= due:
            return
        if _TIMER is not None:
            _TIMER.cancel()
        timer = threading.Timer(max(0.0, delay) + 0.5, _look)
        timer.name, timer.daemon = "row-bot-held-files", True
        timer.due = due  # type: ignore[attr-defined]
        _TIMER = timer
        timer.start()


def _look() -> None:
    global _TIMER
    with _TIMER_LOCK:
        _TIMER = None  # This one has run: the next look is a new timer.
    finish_due()


def resume() -> int:
    """At start-up: put back or finish what a stop cut short, and give each hold the rest of its time (a hold is
    never ended early: one whose record can't be read is kept). How many holds there are."""
    folders = list(_folders())
    unread = sum(1 for folder in folders if _read(folder) is None)
    if unread:
        logger.warning("%d deleted file(s) kept for Undo can't be read; they stay as they are", unread)
    if len(folders) > unread:
        finish_due()
    return len(folders)
