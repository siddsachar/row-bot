"""Recordings: Row-Bot's own browser, or the screen through Computer use (F2, decision D2).

Each recording belongs to the conversation that started it. Starting one goes through the
approval gate (the tools ask); stopping one never needs approval. A recording stops when it's
asked to, when its conversation is deleted and when Row-Bot quits; a screen recording also at its
time limit and before its video outgrows what a chat can hold. A browser recording carries on in
parts, each a file a chat can hold, and the video tool joins them (V8). The finished video (H.264
MP4) is saved to the conversation's files as a working file (``present`` shows it to the person);
the capture's own files go then, and only then: a video that couldn't be saved stays where it was
recorded, through a restart too, and the chat, the model and ``row-bot run`` say where
(``kept_videos``). It goes once ``save_again`` saves it, the person deletes it, or its chat is deleted.

A recording Row-Bot started in a turn (``started_by`` "agent") lasts no longer than that turn: when
the turn ends without stopping it (its answer, an error, a Stop, a cut-off), the agent's seam
(``end_turn``) stops it and its video is saved. A turn that pauses for the person or for its agents
goes on in the same generation, and so does its recording. Row-Bot's browser recordings also stop at
``MAX_MINUTES`` and after ``IDLE_MINUTES`` in which the page didn't change: nobody may be watching.

The backends do the capturing: ``browser.recording`` records the conversation's page in the
managed browser, ``computer_use.recording`` records the main display through Cua Driver. A
backend is a handle with ``request_stop(reason)``; it calls back once with the finished file
(or nothing) when capture has ended. A small record per recording is kept on disk with the
conversation, so the chat can still show the result after a restart.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Literal, Protocol

from row_bot import disk_space, file_replace
from row_bot.data_paths import display_path

logger = logging.getLogger(__name__)

RECORDING_ID = re.compile(r"rec-[0-9a-f]{8}")
Kind = Literal["browser", "screen"]
Status = Literal["recording", "saving", "saved", "failed"]
StoppedBy = Literal["", "you", "agent", "limit", "size", "disk", "conversation", "quit", "closed", "error",
                    "turn_ended", "idle"]
_STOPPED_BY = frozenset({"you", "agent", "limit", "size", "disk", "conversation", "quit", "closed", "error",
                         "turn_ended", "idle"})
# Who started it: Row-Bot in a turn, or the person.
StartedBy = Literal["agent", "person"]
# Why a recording has no video, as the client words it.
Problem = Literal["", "not_saved", "too_large", "nothing_recorded", "deleted"]

KINDS = ("browser", "screen")
# A screen recording's time limit; also the longest a browser recording Row-Bot started runs.
DEFAULT_MINUTES = 5
MAX_MINUTES = 60
# A browser recording Row-Bot started stops after this long with no change on its page.
IDLE_MINUTES = 10
# A chat holds files up to MAX_ATTACHMENT_BYTES: a screen recording stops, and a browser recording starts a new
# part, before a video reaches this.
SIZE_LIMIT = 190 * 1024 * 1024
# Finished recordings listed per conversation (their videos stay in its files).
KEEP_PER_CONVERSATION = 100
# Left free on the disk after a kept video is saved to its chat by hand.
SAVE_MARGIN = 100 * 1000 * 1000
_FOLDER = "recordings"
_LISTENERS: list[Callable[[], None]] = []


class RecordingError(RuntimeError):
    """A recording could not start; the message says why in plain words."""


class Capture(Protocol):
    def request_stop(self, reason: str) -> None: ...


# Marked moments: what happens next while a recording runs.
BEATS = ("live", "work", "cut")
# What Row-Bot did while recording, for a video's camera to follow: clicks, typing, scrolls, pages or apps opened.
ACTIONS = ("click", "type", "scroll", "open")
MAX_ACTIONS = 500


class Log:
    """What a capture logs while it records, kept with its recording (``finished``): beats marked on its clock, and
    what was done. A capture has ``_lock``, ``beats``, ``actions`` and ``_now()`` (seconds into it)."""

    _lock: Any
    beats: list[tuple[float, str, str, str]]
    actions: list[list[Any]]

    def _now(self) -> float:
        raise NotImplementedError

    def _activity(self) -> None:
        """Something was done while it records (a capture that stops when nothing happens keeps when)."""

    def beat(self, kind: str, note: str = "", line: str = "") -> float:
        """Mark this moment, with what happens next and the words said over it; its seconds into the recording."""
        if kind not in BEATS:
            raise ValueError(f"A beat is {', '.join(BEATS)}.")
        at = round(self._now(), 2)
        with self._lock:
            self.beats.append((at, kind, str(note or "")[:120], str(line or "")[:300]))
        self._activity()
        return at

    def act(self, kind: str, box: tuple[float, float, float, float] | None = None, note: str = "") -> None:
        """Something is being done now, on this box of the picture (x, y, width, height, each 0–1 across it; no
        size: a point; no box: the whole picture)."""
        if kind not in ACTIONS:
            raise ValueError(f"An action is {', '.join(ACTIONS)}.")
        x, y, width, height = box or (0.0, 0.0, 1.0, 1.0)
        x, y = min(1.0, max(0.0, float(x))), min(1.0, max(0.0, float(y)))
        width, height = min(1.0 - x, max(0.0, float(width))), min(1.0 - y, max(0.0, float(height)))
        now = round(self._now(), 2)
        with self._lock:
            self.actions.append([now, now, kind, round(x, 4), round(y, 4), round(width, 4), round(height, 4),
                                 str(note or "")[:80]])
            del self.actions[:-MAX_ACTIONS]
        self._activity()

    def act_done(self) -> None:
        """The last action has finished (typing ends after its last key)."""
        with self._lock:
            if self.actions:
                self.actions[-1][1] = round(self._now(), 2)


@dataclass
class Recording:
    recording_id: str
    conversation_id: str
    kind: Kind
    started_at: float
    max_seconds: int
    status: Status = "recording"
    stopped_by: StoppedBy = ""
    ended_at: float | None = None
    duration_seconds: float = 0.0
    media_ref: str = ""
    # A long browser recording's later parts, in order, after its first (``media_ref``).
    later_parts: list[str] = field(default_factory=list)
    mime_type: str = ""
    # Every part together.
    size_bytes: int = 0
    problem: Problem = ""
    # Marked moments: [seconds into the recording, live | work | cut, a note, the line said over it] (5.3.1 B4).
    beats: list[list[Any]] = field(default_factory=list)
    # Where the pointer went: [seconds, x, y], x and y 0–1 across the page; a square cut follows it.
    trail: list[list[float]] = field(default_factory=list)
    # What Row-Bot did: [from, until, click | type | scroll | open, x, y, width, height, a note], the box 0–1 across
    # the page; a video's camera follows it.
    actions: list[list[Any]] = field(default_factory=list)
    # Row-Bot in a turn (it ends with that turn), or the person.
    started_by: StartedBy = "agent"
    # The turn that started it: its generation id ("" when the person started it, or the turn had none).
    turn: str = ""
    capture: Any = None
    done: threading.Event = field(default_factory=threading.Event)

    @property
    def active(self) -> bool:
        return self.status in {"recording", "saving"}

    def elapsed(self) -> float:
        if self.ended_at is not None:
            return self.duration_seconds
        return max(0.0, time.time() - self.started_at)


_LOCK = threading.RLock()
_RECORDS: dict[str, Recording] = {}
# The recordings found cut short when this data folder's were read, until ``sweep_leftovers`` settles them.
_CUT_SHORT: set[str] = set()
# The recordings the turn's run going on here started (``run``): a run with no turn id ends exactly these.
_RUN: contextvars.ContextVar[set[str] | None] = contextvars.ContextVar("row_bot_recordings_run", default=None)
_LOADED_ROOT: Path | None = None


def recordings_root() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir() / _FOLDER


def _conversation_folder(conversation_id: str) -> Path:
    from row_bot.tool_outputs import thread_folder_name

    return recordings_root() / thread_folder_name(conversation_id)


def working_path(record: Recording) -> Path:
    """Where the backend writes while it records: a file (browser) or a folder (screen)."""

    folder = _conversation_folder(record.conversation_id)
    return folder / (f"{record.recording_id}.mp4" if record.kind == "browser" else record.recording_id)


def _working_files(record: Recording) -> list[Path]:
    """What the backend wrote: a browser recording's parts in order, or a screen recording's folder."""

    path = working_path(record)
    if record.kind != "browser":
        return [path]
    later = sorted((int(number), part) for part in path.parent.glob(f"{record.recording_id}-*.mp4")
                   if (number := part.stem.rpartition("-")[2]).isdigit())
    return [path, *(part for _number, part in later)]


def _videos(record: Recording) -> list[Path]:
    """The videos among its working files that hold something, in order."""

    videos = _working_files(record) if record.kind == "browser" else sorted(working_path(record).glob("*.mp4"))
    try:
        return [video for video in videos if video.is_file() and video.stat().st_size]
    except OSError:
        return []


def _keep_only_videos(record: Recording) -> None:
    """Of a recording that wasn't saved, only its videos stay: Cua's pictures of each step go, and empty files."""

    videos = _videos(record)
    for path in _working_files(record):
        if path in videos:
            continue
        if videos and path.is_dir():
            try:
                children = list(path.iterdir())
            except OSError:  # Removed just now, with its chat.
                continue
            for child in children:
                if child not in videos:
                    _remove(child)
        else:
            _remove(path)


def _size(videos: list[Path]) -> int:
    try:
        return sum(video.stat().st_size for video in videos)
    except OSError:  # Deleted by hand just now.
        return 0


def kept_videos(record: Recording) -> list[Path]:
    """The videos of a recording that couldn't be saved to its chat (5.6). They stay where they were recorded,
    a restart included, until they are saved (``save_again``), the person deletes them or their chat goes. A saved
    video the person deleted from the chat (``deleted``) is never one: Undo brings that back."""

    return _videos(record) if record.status == "failed" and record.problem != "deleted" else []


def _record_path(record: Recording) -> Path:
    return _conversation_folder(record.conversation_id) / f"{record.recording_id}.json"


def _iso(value: float | None) -> str | None:
    return None if value is None else datetime.fromtimestamp(value, tz=timezone.utc).isoformat()


# 5.5 refuses to list a chat's recordings when one says a word it doesn't know. Its record keeps the nearest word 5.5
# has, and this version's own beside it.
_NEW_WORDS = "words_5_6"
_IN_5_5 = {"turn_ended": "agent", "idle": "agent", "deleted": "not_saved"}


def _data(record: Recording) -> dict[str, Any]:
    new_words = {key: word for key, word in (("stopped_by", record.stopped_by), ("problem", record.problem))
                 if word in _IN_5_5}
    return {
        "recording_id": record.recording_id, "conversation_id": record.conversation_id, "kind": record.kind,
        "started_at": record.started_at, "max_seconds": record.max_seconds, "status": record.status,
        "stopped_by": _IN_5_5.get(record.stopped_by, record.stopped_by),
        "ended_at": record.ended_at, "duration_seconds": record.duration_seconds,
        "media_ref": record.media_ref, "later_parts": record.later_parts, "mime_type": record.mime_type,
        "size_bytes": record.size_bytes, "problem": _IN_5_5.get(record.problem, record.problem),
        "beats": record.beats, "trail": record.trail, "actions": record.actions,
        "started_by": record.started_by, "turn": record.turn, **({_NEW_WORDS: new_words} if new_words else {}),
    }


def _save(record: Recording) -> None:
    path = _record_path(record)
    partial = path.with_name(f"{path.name}.{os.getpid()}.part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial.write_text(json.dumps(_data(record)), encoding="utf-8", newline="\n")
        file_replace.replace(partial, path)
    except OSError:
        logger.warning("Could not save a recording's record", exc_info=True)
        _remove(partial)  # On a full disk, not even this is left behind.


def _remove(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink()
    except OSError:
        logger.debug("Could not remove a recording's working files", exc_info=True)


def _load(path: Path) -> Recording | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not RECORDING_ID.fullmatch(str(data.get("recording_id") or "")) or data.get("kind") not in KINDS:
            return None
        words = {**data, **(data.get(_NEW_WORDS) or {})}
        return Recording(
            recording_id=data["recording_id"], conversation_id=str(data["conversation_id"]), kind=data["kind"],
            started_at=float(data["started_at"]), max_seconds=int(data["max_seconds"]),
            status=data.get("status") or "failed", stopped_by=words.get("stopped_by") or "",
            ended_at=data.get("ended_at"), duration_seconds=float(data.get("duration_seconds") or 0),
            media_ref=str(data.get("media_ref") or ""),
            later_parts=[str(ref) for ref in data.get("later_parts") or []],
            mime_type=str(data.get("mime_type") or ""),
            size_bytes=int(data.get("size_bytes") or 0), problem=words.get("problem") or "",
            beats=[[float(at), str(kind), str(note), str(line[0]) if line else ""]
                   for at, kind, note, *line in data.get("beats") or [] if kind in {"live", "work", "cut"}][:200],
            trail=[[float(at), float(x), float(y)] for at, x, y in data.get("trail") or []][:2_000],
            actions=[[float(start), float(until), str(kind), float(x), float(y), float(w), float(h), str(note)[:80]]
                     for start, until, kind, x, y, w, h, note in data.get("actions") or []
                     if kind in {"click", "type", "scroll", "open"}][:500],
            # Before 5.6 only Row-Bot started recordings.
            started_by="person" if data.get("started_by") == "person" else "agent",
            turn=str(data.get("turn") or ""),
        )
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def _ensure_loaded() -> None:
    """Read this data folder's recordings once; one a crash cut short is marked, and what it recorded is kept."""

    global _LOADED_ROOT
    root = recordings_root()
    with _LOCK:
        if _LOADED_ROOT == root:
            return
        _RECORDS.clear()
        _CUT_SHORT.clear()
        _LOADED_ROOT = root
        if not root.is_dir():
            return
        for path in sorted(root.glob("*/rec-*.json")):
            record = _load(path)
            if record is None:
                continue
            if record.active:
                # Row-Bot closed while it recorded, or before its video was saved: the person's own work, so
                # it is kept, though a video cut short may not play.
                record.status, record.problem = "failed", "not_saved"
                record.stopped_by = record.stopped_by or "quit"
                record.ended_at = record.ended_at or _last_written(record)
                record.duration_seconds = record.duration_seconds or max(0.0, record.ended_at - record.started_at)
                _keep_only_videos(record)
                _CUT_SHORT.add(record.recording_id)  # Its record is written by ``sweep_leftovers``, once settled.
            record.done.set()
            _RECORDS[record.recording_id] = record


def sweep_leftovers() -> int:
    """At start-up: recordings a crash cut short are marked; what they recorded is kept. One whose video had
    already reached its chat is saved. It runs after the deleted files' holds are resumed."""

    global _LOADED_ROOT
    with _LOCK:
        _LOADED_ROOT = None
        _ensure_loaded()
        cut_short = [_RECORDS[recording_id] for recording_id in _CUT_SHORT if recording_id in _RECORDS]
        _CUT_SHORT.clear()
    for record in cut_short:  # Not under the lock: a chat's files are read under their own.
        try:
            _settle(record)
        except Exception:  # Its video stays kept.
            logger.warning("Could not check whether a recording was saved", exc_info=True)
        _save(record)
    _remove_saved_leftovers()
    with _LOCK:
        return sum(1 for record in _RECORDS.values() if record.problem == "not_saved" and record.stopped_by == "quit")


def _last_written(record: Recording) -> float:
    """When a recording Row-Bot closed in the middle of last wrote to its video; when it started, with none."""
    try:
        return max([record.started_at, *(video.stat().st_mtime for video in _videos(record))])
    except OSError:
        return record.started_at


def _part_id(record: Recording, number: int) -> str:
    """The output one part of a recording is, among its chat's files."""
    return record.recording_id + (f"-{number}" if number > 1 else "")


def _settle(record: Recording) -> None:
    """A recording Row-Bot closed on while its video went into its chat: saved when the chat has every part, byte
    for byte; else the parts that got there are taken back, and it is kept whole."""
    from row_bot.application.attachments import output_versions

    videos = _videos(record)
    copies: list[dict[str, Any]] = []
    for number, video in enumerate(videos, start=1):
        digest = hashlib.sha256(video.read_bytes()).hexdigest()
        copy = next((file for file in output_versions(record.conversation_id, _part_id(record, number))
                     if file["mime_type"] == "video/mp4" and file["sha256"] == digest), None)
        if copy is not None:
            copies.append(copy)
    while not videos and (there := output_versions(record.conversation_id, _part_id(record, len(copies) + 1))):
        copies.append(there[0])  # Its own files had gone already: only its record wasn't written.
    refs = [str(copy["attachment_ref"]) for copy in copies]
    if not refs or len(refs) < len(videos):
        _take_back(refs)
        return
    with _LOCK:
        record.media_ref, record.later_parts = refs[0], refs[1:]
        record.mime_type, record.size_bytes = "video/mp4", sum(int(copy["size_bytes"]) for copy in copies)
        record.status, record.problem = "saved", ""


def _remove_saved_leftovers() -> None:
    """Working files of recordings whose video is safe in their chat, or was deleted from it: a stop, or another
    program holding one open, left them behind."""

    for path in recordings_root().glob("*/rec-*"):
        record = _RECORDS.get(path.name[:12])
        if (record is not None and path != _record_path(record) and path.parent == _conversation_folder(record.conversation_id)
                and (record.status == "saved" or record.problem == "deleted")):
            _remove(path)


def add_listener(callback: Callable[[], None]) -> Callable[[], None]:
    """Called when a recording starts or ends (Buddy follows them)."""

    _LISTENERS.append(callback)
    return lambda: _LISTENERS.remove(callback) if callback in _LISTENERS else None


def _changed() -> None:
    for callback in list(_LISTENERS):
        try:
            callback()
        except Exception:
            logger.debug("A recording listener failed", exc_info=True)


# ── Starting and stopping ───────────────────────────────────────────────────


def minutes(value: object) -> int:
    """A screen recording's time limit asked for, kept within its maximum (5 minutes by default)."""

    try:
        chosen = int(value) if value not in (None, "", 0) else DEFAULT_MINUTES
    except (TypeError, ValueError):
        chosen = DEFAULT_MINUTES
    return max(1, min(chosen, MAX_MINUTES))


def current_turn() -> str:
    """The turn running here: its generation id, or "" outside one."""
    try:
        from row_bot.agent import get_active_runtime_context

        return str(get_active_runtime_context().get("generation_id") or "")
    except Exception:
        return ""


def idle_seconds(record: Recording) -> int:
    """How long a recording's page may stay unchanged before it stops (0: no idle stop)."""
    return IDLE_MINUTES * 60 if record.started_by == "agent" and record.kind == "browser" else 0


def start(
    conversation_id: str,
    kind: Kind,
    *,
    max_minutes: int | None,
    begin: Callable[[Recording, Path], Capture],
    started_by: StartedBy = "agent",
    turn: str | None = None,
) -> Recording:
    """Start one, with a time limit or none (``max_minutes`` None); *begin* starts the backend and returns its
    capture (or raises RecordingError).

    One Row-Bot starts belongs to its turn (``turn``, by default the one running here) and has a time limit
    whatever was asked: ``MAX_MINUTES`` at most."""

    conversation = str(conversation_id or "").strip()
    if not conversation:
        raise RecordingError("Recordings belong to a conversation.")
    _ensure_loaded()
    # Room for one full video and its copy in the chat: a recording that can't be saved isn't started.
    if missing := disk_space.shortfall(recordings_root(), 2 * SIZE_LIMIT, margin=0):
        raise RecordingError(f"There isn't room on the disk to record. {missing.words()} {disk_space.TELL_THE_PERSON}")
    with _LOCK:
        for record in _RECORDS.values():
            if record.status != "recording":
                continue
            if record.kind == kind and record.conversation_id == conversation:
                what = "Row-Bot's browser" if kind == "browser" else "the screen"
                raise RecordingError(f"{what.capitalize()} is already being recorded in this chat ({record.recording_id}).")
            if kind == "screen" and record.kind == "screen":
                raise RecordingError("The screen is already being recorded in another chat; stop that recording first.")
        record = Recording(
            recording_id=f"rec-{uuid.uuid4().hex[:8]}",
            conversation_id=conversation,
            kind=kind,
            started_at=time.time(),
            max_seconds=(0 if max_minutes is None and started_by == "person"
                         else minutes(MAX_MINUTES if max_minutes is None else max_minutes) * 60),
            started_by="person" if started_by == "person" else "agent",
            turn="" if started_by == "person" else str(current_turn() if turn is None else turn),
        )
        _RECORDS[record.recording_id] = record
    path = working_path(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        record.capture = begin(record, path)
    except BaseException:
        with _LOCK:
            _RECORDS.pop(record.recording_id, None)
        _remove(path)
        raise
    run = _RUN.get()
    if run is not None and record.started_by == "agent":
        run.add(record.recording_id)
    _save(record)
    _forget_old(conversation)
    _changed()
    logger.info("Recording started (%s)", kind)
    return record


def finished(record: Recording, reason: str, video: Path | None) -> None:
    """The backend's call when capture has ended: save the video to the conversation's files."""

    with _LOCK:
        if record.status != "recording":
            return  # Already being saved (a second end, from a stop that failed and its capture).
        record.status = "saving"
        record.beats = [list(beat) for beat in getattr(record.capture, "beats", None) or []][:200]
        record.trail = [list(point) for point in getattr(record.capture, "trail", None) or []][-2_000:]
        record.actions = [list(action) for action in getattr(record.capture, "actions", None) or []][-500:]
        videos = [video, *(Path(part) for part in (getattr(record.capture, "parts", None) or [])[1:])] if video else []
        record.stopped_by = record.stopped_by or _stopped_by(reason)
        record.ended_at = time.time()
        record.duration_seconds = max(0.0, record.ended_at - record.started_at)
    _save(record)  # Closed before its video is saved, it still says how it ended.
    problem: Problem = "not_saved"
    try:
        if not videos or not videos[0].is_file() or videos[0].stat().st_size == 0:
            problem = "not_saved" if reason == "error" or _videos(record) else "nothing_recorded"
        else:
            problem = _save_videos(record, videos)
    except OSError:
        logger.warning("Could not save a finished recording", exc_info=True)
    finally:
        _ended(record, problem)


def _ended(record: Recording, problem: Problem) -> None:
    """A save is over. The recorded files go only once the chat has the video, when there is no video in them,
    or with a chat that was deleted meanwhile."""

    gone = bool(problem) and _chat_deleted(record.conversation_id)
    with _LOCK:
        record.problem = problem
        record.status = "failed" if problem else "saved"
        record.capture = None
        if gone:
            _RECORDS.pop(record.recording_id, None)
    if gone:
        _remove(_record_path(record))
    else:
        _save(record)  # Before its files go: cut short here, nothing is lost or saved twice (``_settle``).
    if not problem or gone:
        for path in _working_files(record):
            _remove(path)
    else:
        _keep_only_videos(record)
    record.done.set()
    _changed()
    logger.info("Recording ended (%s, %s)", record.kind, record.status)


def _chat_deleted(conversation_id: str) -> bool:
    """Whether its chat's deletion is past undoing; one that can't be read now isn't known to be. A deletion still
    going on removes the chat's folder itself."""
    from row_bot.runtime.admissions import deletion_state

    try:
        return deletion_state(conversation_id) == "physical_delete_ready"
    except Exception:
        logger.debug("Could not check a recording's chat", exc_info=True)
        return False


def _save_videos(record: Recording, videos: list[Path]) -> Problem:
    """Save every part to the chat's files, or none of them: "" only once they are all there."""

    refs: list[str] = []
    size = 0
    problem: Problem = "not_saved"
    try:
        for number, video in enumerate(videos, start=1):
            size += video.stat().st_size
            problem, ref = _save_part(record, video, number)
            if problem:
                break
            refs.append(ref)
    except Exception:  # A full disk, a locked chat database: the video stays where it was recorded.
        logger.warning("Could not save a recording's video to its chat", exc_info=True)
        problem = "not_saved"
    if problem:
        _take_back(refs)
        return problem
    record.media_ref, record.later_parts = refs[0], refs[1:]
    record.mime_type, record.size_bytes = "video/mp4", size
    return ""


def _take_back(refs: list[str]) -> None:
    """Remove the parts already in the chat when a later one couldn't be saved: they are all kept together."""
    from row_bot.application.attachments import remove_attachment

    for ref in refs:
        try:
            remove_attachment(ref)
        except Exception:
            logger.debug("Could not take back a part of a recording", exc_info=True)


class SaveAgainError(RuntimeError):
    """A kept video can't be saved now: ``code`` is ``not_kept``, ``no_room``, ``too_large``, ``cut_short`` or
    ``not_saved``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def save_again(recording_id: str) -> Recording | None:
    """The person's Try saving again on a recording whose video was kept: save it to its chat now. Never by itself:
    on a full disk another copy would only make it fuller, so the room is checked first."""
    record = get(recording_id)
    if record is None:
        return None
    with _LOCK:
        if record.status == "saved":
            return record
        videos = kept_videos(record)
        if not videos:
            raise SaveAgainError("not_kept")
        problem, why = record.problem or "not_saved", ""
        record.status = "saving"
        record.done.clear()
    try:
        if problem == "too_large":
            why = "too_large"
        elif disk_space.shortfall(videos[0], _size(videos), margin=SAVE_MARGIN):
            why = "no_room"
        elif not all(_plays(video) for video in videos):
            why = "cut_short"
        else:
            _save(record)  # Closed before it is done, start-up settles it.
            problem = _save_videos(record, videos)
            why = problem
    except OSError:
        logger.warning("Could not save a kept recording", exc_info=True)
        why = "not_saved"
    finally:
        _ended(record, problem)
    if why:
        raise SaveAgainError(why)
    return record


def _plays(video: Path) -> bool:
    """Whether a video has its end written: one Row-Bot closed in the middle of has pictures nothing can show."""
    try:
        import av
    except ImportError:
        return True
    try:
        with av.open(str(video), metadata_errors="ignore") as container:
            return bool(container.streams.video) and next(container.decode(video=0), None) is not None
    except av.error.FFmpegError:
        return False


def _save_part(record: Recording, video: Path, number: int) -> tuple[Problem, str]:
    """Save one part of a recording's video to the conversation's files: a problem, or its reference."""
    from row_bot.application.attachments import MAX_ATTACHMENT_BYTES, AttachmentError, register_attachment

    if video.stat().st_size > MAX_ATTACHMENT_BYTES:
        return "too_large", ""
    name = "generated-recording" if record.kind == "browser" else "generated-screen-recording"
    try:
        saved = register_attachment(record.conversation_id, f"{name}{f'-part-{number}' if number > 1 else ''}.mp4",
                                    video.read_bytes(), role="working",
                                    output_id=_part_id(record, number))
    except AttachmentError:
        return "not_saved", ""  # The conversation is gone or can't take files now.
    if saved.get("mime_type") != "video/mp4":
        _take_back([str(saved["attachment_ref"])])
        return "not_saved", ""
    return "", str(saved["attachment_ref"])


def _stopped_by(reason: str) -> StoppedBy:
    return reason if reason in _STOPPED_BY else "error"  # type: ignore[return-value]


def stop(recording_id: str, *, by: StoppedBy) -> Recording | None:
    """Ask a recording to stop; its video is saved shortly after (``wait``)."""

    record = get(recording_id)
    if record is None:
        return None
    with _LOCK:
        if record.status != "recording":
            return record
        record.stopped_by = record.stopped_by or by  # Already stopping: what stopped it stays said.
        capture = record.capture
    if capture is not None:
        try:
            capture.request_stop(by)
        except Exception:
            logger.warning("A recording did not stop cleanly", exc_info=True)
            finished(record, "error", None)
    return record


def wait(record: Recording, timeout: float | None) -> bool:
    """Wait until the recording's video is saved (or it failed); True when it has."""

    return record.done.wait(timeout)


def stop_conversation(conversation_id: str, *, by: StoppedBy = "conversation", timeout: float = 15.0) -> int:
    records = [record for record in list_recordings(conversation_id) if record.status == "recording"]
    for record in records:
        stop(record.recording_id, by=by)
    deadline = time.monotonic() + timeout
    for record in records:
        wait(record, max(0.0, deadline - time.monotonic()))
    return len(records)


@contextmanager
def run(started: set[str]) -> Iterator[None]:
    """While a turn's run works, the recordings its steps start are kept in ``started``, for its ``end_turn``.
    Then the run around it, or beside it on this thread, is followed again."""
    before = _RUN.get()
    _RUN.set(started)
    try:
        yield
    finally:
        _RUN.set(before)


def end_turn(conversation_id: str, turn: str, started: set[str] | frozenset[str] = frozenset()) -> int:
    """A turn's run has ended: the recordings Row-Bot started in its turn and didn't stop, stop now
    (``turn_ended``) and their videos are saved shortly after. A turn is known by its id; a run with none ends
    only the recordings it started itself (``started``, from ``run``), never another in the chat. One the
    person started carries on. How many stopped."""

    conversation, turn = str(conversation_id or ""), str(turn or "")
    with _LOCK:
        records = [record for record in _RECORDS.values() if record.status == "recording"
                   and record.started_by == "agent" and record.conversation_id == conversation
                   and ((turn and record.turn == turn) or record.recording_id in started)]
    for record in records:
        stop(record.recording_id, by="turn_ended")
    if records:
        logger.info("Stopped %d recording(s) when their turn ended", len(records))
    return len(records)


def stop_running(*, by: StoppedBy = "quit") -> list[Recording]:
    """Ask every recording to stop; those whose videos aren't saved yet, one being saved already included."""

    with _LOCK:
        records = [record for record in _RECORDS.values() if record.status in {"recording", "saving"}]
    for record in records:
        stop(record.recording_id, by=by)
    return records


def stop_all(*, by: StoppedBy = "quit", timeout: float = 15.0) -> int:
    """Stop every recording and wait (bounded) for their videos to be saved."""

    records = stop_running(by=by)
    deadline = time.monotonic() + timeout
    for record in records:
        wait(record, max(0.0, deadline - time.monotonic()))
    return len(records)


# ── Reading ─────────────────────────────────────────────────────────────────


def get(recording_id: str) -> Recording | None:
    if not RECORDING_ID.fullmatch(str(recording_id or "")):
        return None
    _ensure_loaded()
    with _LOCK:
        return _RECORDS.get(recording_id)


def list_recordings(conversation_id: str | None = None) -> list[Recording]:
    """Recordings now running first, then finished ones, newest first."""

    _ensure_loaded()
    with _LOCK:
        records = [record for record in _RECORDS.values()
                   if conversation_id is None or record.conversation_id == conversation_id]
    return sorted(records, key=lambda record: (not record.active, -record.started_at))


def active_recordings() -> list[Recording]:
    with _LOCK:
        return [record for record in _RECORDS.values() if record.status == "recording"]


def active_for(conversation_id: str, kind: Kind) -> Recording | None:
    _ensure_loaded()
    with _LOCK:
        return next((record for record in _RECORDS.values() if record.status == "recording"
                     and record.conversation_id == conversation_id and record.kind == kind), None)


def latest_for(conversation_id: str, kind: Kind) -> Recording | None:
    return next((record for record in list_recordings(conversation_id) if record.kind == kind), None)


def in_parts() -> dict[str, tuple[tuple[str, ...], ...]]:
    """Each conversation's recordings saved in several files: the references of its parts, in order. What joins
    them is the recording's own record, never the files' names."""

    _ensure_loaded()
    found: dict[str, tuple[tuple[str, ...], ...]] = {}
    with _LOCK:
        for record in _RECORDS.values():
            if record.status == "saved" and record.media_ref and record.later_parts:
                found[record.conversation_id] = (*found.get(record.conversation_id, ()),
                                                 (record.media_ref, *record.later_parts))
    return found


def of_file(ref: str) -> Recording | None:
    """The saved recording one of whose files this is."""

    return next((record for record in list_recordings(ref.rpartition(":")[0]) if record.status == "saved"
                 and ref and ref in (record.media_ref, *record.later_parts)), None)


def set_deleted(recording_id: str, deleted: bool) -> None:
    """The person deleted this recording's video, or undid it: its record keeps the files' references until they
    are gone for good (``forget_video``)."""

    record = get(recording_id)
    if record is None or not record.media_ref:
        return
    with _LOCK:
        record.status, record.problem = ("failed", "deleted") if deleted else ("saved", "")
    _save(record)
    _changed()


def forget_video(recording_id: str) -> None:
    """A deleted recording's files are gone: its record stays, for its card, without them."""

    record = get(recording_id)
    if record is None or record.problem != "deleted":
        return
    with _LOCK:
        record.media_ref, record.later_parts, record.size_bytes = "", [], 0
    _save(record)


def _forget_old(conversation_id: str) -> None:
    finished_records = [record for record in list_recordings(conversation_id) if not record.active]
    for record in finished_records[KEEP_PER_CONVERSATION:]:
        if kept_videos(record):
            continue  # Its card is how the person finds it.
        with _LOCK:
            _RECORDS.pop(record.recording_id, None)
        _remove(_record_path(record))


def delete_conversation(conversation_id: str) -> int:
    """Forget a deleted conversation's recordings and remove their records, with any video that couldn't be saved
    to it (its files go with it)."""

    _ensure_loaded()
    with _LOCK:
        for recording_id in [key for key, record in _RECORDS.items() if record.conversation_id == conversation_id]:
            _RECORDS.pop(recording_id, None)
    folder = _conversation_folder(conversation_id)
    if not folder.exists():
        return 0
    _remove(folder)
    return 1


def sweep_orphaned(conversation_ids: Iterable[str], *, older_than: float) -> int:
    """Remove the recordings of conversations that no longer exist (a video open elsewhere can outlast its chat's
    deletion). A folder changed after *older_than* stays: its conversation may be one still being created."""
    from row_bot.thread_cleanup import resolve_managed_path
    from row_bot.tool_outputs import thread_folder_name

    root = recordings_root()
    if not root.is_dir():
        return 0
    owners = {thread_folder_name(conversation_id) for conversation_id in conversation_ids}
    removed = 0
    for folder in list(root.iterdir()):
        if folder.name in owners:
            continue
        try:
            if folder.stat().st_mtime > older_than:
                continue
            path = resolve_managed_path(root, folder)
        except (OSError, ValueError):
            logger.warning("Could not check an orphaned recording folder", exc_info=True)
            continue
        _remove(path)
        removed += not path.exists()
    return removed


def view(record: Recording) -> dict[str, Any]:
    """The client's view of one recording."""

    kept = kept_videos(record)
    return {
        "recording_id": record.recording_id,
        "conversation_id": record.conversation_id,
        "kind": record.kind,
        "status": record.status,
        "started_at": _iso(record.started_at),
        "ended_at": _iso(record.ended_at),
        "seconds": round(record.elapsed(), 1),
        "max_seconds": record.max_seconds,
        "stopped_by": record.stopped_by,
        "media_ref": record.media_ref or None,
        "later_parts": record.later_parts,
        "mime_type": record.mime_type or None,
        "size_bytes": record.size_bytes or None,
        **({"media_ref": None, "later_parts": [], "size_bytes": None} if record.problem == "deleted" else {}),
        "problem": record.problem,
        "kept_in": display_path(kept[0].parent) if kept else "",
        "kept_bytes": _size(kept),
    }


def kept_words(record: Recording) -> str:
    """Where a video that couldn't be saved is: "kept on this computer: ~/…/rec-….mp4", or ""."""

    kept = kept_videos(record)
    if not kept:
        return ""
    return "kept on this computer: " + ", ".join(display_path(video) for video in kept)


def clock_words(seconds: float) -> str:
    """0:42, 4:05, 1:02:10."""

    total = max(0, int(round(seconds)))
    hours, rest = divmod(total, 3600)
    mins, secs = divmod(rest, 60)
    return f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins}:{secs:02d}"


def beat_words(kind: str, at: float, line: str) -> str:
    """The result of marking a beat: when, what the video does with it, and how long its line takes to say."""
    from row_bot.sound import speaking_seconds

    said = speaking_seconds(line)
    return (f"Marked {kind} at {clock_words(at)}"
            + {"live": ": shown as it happens.", "work": ": sped up in the video.",
               "cut": ": left out of the video."}[kind]
            + (f" Its line takes about {said:.0f} s to say: stay on this step about that long." if kind == "live"
               and said >= 1 else ""))


def size_words(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{max(1, round(size / 1024))} KB"


def _why_stopped(record: Recording) -> str:
    """Why it stopped by itself, when the model can't know: "stopped when its turn ended. ", or ""."""
    return {
        "disk": "stopped early because the disk was full. ",
        "turn_ended": "stopped when the turn that started it ended. ",
        "limit": f"stopped at its {record.max_seconds // 60}-minute limit. " if record.max_seconds >= 60 else "",
        "idle": f"stopped after {IDLE_MINUTES} minutes with no change on the page. ",
    }.get(record.stopped_by, "")


def summary(record: Recording) -> str:
    """The tool result's first line: ``Recording rec-…: …`` (the chat's card follows it by that id)."""

    what = "Row-Bot's browser" if record.kind == "browser" else "the screen"
    if record.status == "recording":
        limit = record.max_seconds // 60
        if record.started_by == "agent":
            # It ends with this turn (5.6): the model is told, so it stops it itself when the steps are done.
            until = (f"until it's stopped, this turn ends, {limit} minutes pass or the page doesn't change for "
                     f"{IDLE_MINUTES} minutes. Stop it when the steps are done." if idle_seconds(record)
                     else f"until it's stopped, this turn ends or {limit} minutes pass.")
        else:
            until = (f"(stops by itself after {limit} minutes)." if record.max_seconds
                     else "until it's stopped. Stop it when the steps are done.")
        return f"Recording {record.recording_id}: recording {what} in this chat {until}"
    if record.status == "saving":
        return f"Recording {record.recording_id}: stopped; the video of {what} is being saved."
    if record.status == "saved":
        beats = "; ".join(f"{clock_words(at)} {kind}{f' ({note})' if note else ''}"
                          for at, kind, note, *_line in record.beats)
        from row_bot.media_sources import identity_of

        # Its output first (W4): history masking keeps a result's first line.
        named = identity_of(record.media_ref)
        early = _why_stopped(record)
        parts = [identity_of(ref) or ref for ref in record.later_parts]
        return (f"Recording {record.recording_id}: "
                + (f"{named}\n{early.capitalize()}Saved" if named else f"{early}{'Saved' if early else 'saved'}")
                + f" {clock_words(record.duration_seconds)} of {what} ("
                + (f"in {len(record.later_parts) + 1} parts, " if record.later_parts else "")
                + f"{size_words(record.size_bytes)}) to this chat's files: present shows it to the person."
                + ("".join(f" Part {number}: {part}." for number, part in enumerate(parts, start=2))
                   + f" The video tool joins the parts into one video (inputs: {record.recording_id})."
                   if parts else "")
                + (f" Beats: {beats}. The video tool makes scenes from them (recording={record.recording_id})."
                   if beats else f" The video tool makes a scene of each burst of what was done "
                   f"(recording={record.recording_id})." if record.actions else ""))
    if record.problem == "deleted":
        return f"Recording {record.recording_id}: its video was deleted."
    reason = {
        "too_large": "the video was too large to save to the chat",
        "nothing_recorded": "nothing was recorded",
    }.get(record.problem, "the video couldn't be saved")
    early = _why_stopped(record)
    kept = kept_words(record)
    where = (f" It is {kept}. Tell the person where it is"
             + (" (the chat's card opens its folder)." if record.problem == "too_large"
                else "; the 'Try saving again' button on the chat's card saves it to this chat.") if kept else "")
    if early:
        return f"Recording {record.recording_id}: {early[:-2]}, and {reason}.{where}"
    return f"Recording {record.recording_id}: stopped, but {reason}.{where}"
