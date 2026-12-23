"""Watching a video (5.6 W1): frames over a stretch at a chosen rate, taken on this computer, and what's said then.

The core of ``watch_video``; no tool code here. A plan turns the stretch and rate the model asked for into frame
times and a size that fit the chat model's window, lowering the rate (and saying so) when they don't. Frames are
taken by one ffmpeg read of the stretch and kept in ``<data folder>/video-watch``, so watching the same moments
again decodes nothing; the folder is trimmed to ``CACHE_BYTES``, least recently used first. What's said is heard
by the local speech model in 60-second chunks (``sound.heard``), so a stretch costs only the chunks it touches,
once.
"""

from __future__ import annotations

import hashlib
import math
import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Frames and contact sheets one call may show, by the chat model's window (tokens): (window up to, frames, sheets).
# A 768-pixel frame is about 400 tokens, a 1,568-pixel frame or a 12-tile sheet about 1,600.
WINDOW_CAPS: tuple[tuple[int | None, int, int], ...] = ((48_000, 8, 2), (200_000, 16, 4), (None, 32, 6))
SHEET_TILES = 12
# Sheets only for a close watch: below this rate, fewer separate frames say more.
SHEET_MIN_FPS = 0.5
# Frame widths: fewer frames come out larger, so one frame of one moment reads small text.
ONE_FRAME_WIDTH = 1568
FEW_FRAMES_WIDTH = 1280
FEW_FRAMES = 4
FRAME_WIDTH = 768
SHEET_WIDTH = 1568
CACHE_BYTES = 300 * 1024 * 1024
CHUNK_SECONDS = 60.0
FRAMES_SECONDS = 120
# A new line of the transcript after a pause this long, or after a sentence ends.
LINE_PAUSE_SECONDS = 1.0

NOT_TRANSCRIBED = ("The speech wasn't transcribed: the Whisper speech model isn't on this computer (Settings › "
                   "Voice).")
NOTHING_SAID = "Nothing is said in this stretch."
SOUNDS_NOT_HEARD = "Row-Bot's frames hear speech only: music, tones and other sounds may be there but aren't heard."


class WatchError(ValueError):
    """The stretch or the video can't be watched; the message says why in plain words."""


@dataclass(frozen=True)
class Plan:
    """What one watch shows: the frame times (seconds in the video), their width, and as sheets or not."""

    start: float
    end: float
    times: tuple[float, ...]
    width: int
    sheets: int  # 0: separate frames; else this many contact sheets of up to SHEET_TILES frames.
    fps: float  # The rate sent.
    asked_fps: float  # The rate asked for (0: as many as fit).

    @property
    def lowered(self) -> str:
        """``asked 4 fps; sent 1.5 fps`` when the asked rate didn't fit, else ``""``."""
        if self.asked_fps <= 0 or self.fps >= self.asked_fps - 1e-9:
            return ""
        return f"asked {_rate(self.asked_fps)} fps; sent {_rate(self.fps)} fps"


def caps(window: int) -> tuple[int, int]:
    """(frames, sheets) one call may show to a chat model with this window (tokens)."""
    for limit, frames, sheets in WINDOW_CAPS:
        if limit is None or window <= limit:
            return frames, sheets
    return WINDOW_CAPS[-1][1], WINDOW_CAPS[-1][2]


def plan(duration: float, start: float, end: float, fps: float, window: int) -> Plan:
    """The frames for watching *start* to *end* (seconds; end 0: to the end) at *fps* (0: as many as fit)."""
    if duration <= 0:
        raise WatchError("That video has no length Row-Bot can read.")
    start = min(max(0.0, float(start or 0)), duration)
    end = duration if not end or end <= 0 or end > duration else float(end)
    if end <= start:
        raise WatchError(f"The stretch ends before it starts ({_clock(start)} to {_clock(end)}). The video is "
                         f"{_clock(duration)} long.")
    span = end - start
    frames, sheets = caps(window)
    asked = max(0.0, float(fps or 0))
    wanted = max(1, math.ceil(span * asked - 1e-9)) if asked else frames
    if wanted <= frames:
        count, tiles = wanted, False
    elif asked >= SHEET_MIN_FPS and sheets:
        count, tiles = min(wanted, sheets * SHEET_TILES), True
    else:
        count, tiles = frames, False
    times = tuple(round(start + (index + 0.5) * span / count, 3) for index in range(count))
    if tiles:
        width, sheet_count = FRAME_WIDTH, math.ceil(count / SHEET_TILES)
    else:
        width, sheet_count = (ONE_FRAME_WIDTH if count == 1 else FEW_FRAMES_WIDTH if count <= FEW_FRAMES
                              else FRAME_WIDTH), 0
    sent = asked if count == wanted and asked else count / span
    return Plan(start, end, times, width, sheet_count, sent, asked)


# ── Frames, cached ───────────────────────────────────────────────────────────


def video_key(media: Any) -> str:
    """What names a video's frames in the cache: a chat file's reference (it names one version), else its path, size
    and when it last changed, so an edited file is decoded again."""
    if getattr(media, "ref", ""):
        return f"ref:{media.ref}"
    path = Path(media.path)
    try:
        info = path.stat()
    except OSError:
        raise WatchError(f"{getattr(media, 'label', path.name)} can't be read.") from None
    return f"path:{path.resolve()}|{info.st_size}|{info.st_mtime_ns}"


def cache_folder() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir() / "video-watch"


def frames(ffmpeg: Any, source: str, key: str, watch: Plan, *, label: str,
           folder: Path | None = None) -> list[tuple[bytes, str]]:
    """Each planned frame as (JPEG, ``label at 0:12.5``), from the cache, the rest taken in one ffmpeg read of the
    stretch. *source*: the video's path (as ffmpeg is given it, relative to *folder* when that is set)."""
    taken = timed_frames(ffmpeg, source, key, watch.times, watch.width, folder=folder)
    if not taken:
        raise WatchError(f"No frames could be taken from {label}.")
    return [(picture, f"{label} at {_clock(moment, tenths=True)}") for moment, picture in taken]


def timed_frames(ffmpeg: Any, source: str, key: str, times: tuple[float, ...] | list[float], width: int, *,
                 folder: Path | None = None, crop: tuple[int, int, int, int] | None = None
                 ) -> list[tuple[float, bytes]]:
    """(time, JPEG) for each of *times* that could be taken, in order: from the cache, the rest in one ffmpeg read.
    *crop*: (x, y, width, height) of the source picture, in its pixels (a native route's closer look)."""
    root = cache_folder()
    shelf = root / _digest(key)
    shelf.mkdir(parents=True, exist_ok=True)
    cut = "-c{}x{}+{}+{}".format(crop[2], crop[3], crop[0], crop[1]) if crop else ""
    named = [(moment, shelf / f"{round(moment * 1000)}-{width}{cut}.jpg") for moment in times]
    missing = [moment for moment, path in named if not path.is_file()]
    if missing:
        _take(ffmpeg, source, missing, width, shelf, folder, crop, cut)
        trim(root)
    taken: list[tuple[float, bytes]] = []
    for moment, path in named:
        try:
            taken.append((moment, path.read_bytes()))
            os.utime(path)  # Used now: trimmed last.
        except OSError:
            continue
    return taken


def _take(ffmpeg: Any, source: str, times: list[float], width: int, shelf: Path, folder: Path | None,
          crop: tuple[int, int, int, int] | None = None, cut: str = "") -> None:
    """The frames at *times*, taken by one ffmpeg read, saved on *shelf* by time, width and crop."""
    from row_bot.video_editing import range_stills_arguments

    work = shelf / f"taking-{uuid.uuid4().hex[:8]}"
    work.mkdir()
    try:
        _run(ffmpeg, range_stills_arguments(source, times, str(work / "frame-%03d.jpg"), max_width=width, crop=crop),
             folder or shelf)
        for index, moment in enumerate(times, start=1):  # Numbered in time order; a missing one is at the end.
            made = work / f"frame-{index:03d}.jpg"
            if made.is_file():
                made.replace(shelf / f"{round(moment * 1000)}-{width}{cut}.jpg")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _run(ffmpeg: Any, args: list[str], folder: Path, timeout: int = FRAMES_SECONDS) -> None:
    try:
        subprocess.run(  # noqa: S603 - the resolved ffmpeg, arguments built by video_editing
            ffmpeg.command(*args), cwd=folder, capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise WatchError("Taking the frames took too long.") from None
    except OSError:
        raise WatchError("ffmpeg couldn't be started on this computer.") from None


def trim(root: Path, limit: int = CACHE_BYTES) -> None:
    """Keep the cache under *limit* bytes: the frames used longest ago go first."""
    kept = []
    for path in root.glob("*/*.jpg"):
        try:
            info = path.stat()
        except OSError:
            continue
        kept.append((info.st_mtime, info.st_size, path))
    total = sum(size for _when, size, _path in kept)
    for _when, size, path in sorted(kept):
        if total <= limit:
            break
        try:
            path.unlink()
            total -= size
        except OSError:
            continue


# ── What's said ──────────────────────────────────────────────────────────────


def transcript(key: str, source: tuple[Path | None, bytes, str], start: float, end: float,
               duration: float) -> tuple[list[str], str]:
    """(lines, note): what's said from *start* to *end*, each line with its time (``[0:12.4] Now press it.``),
    heard in 60-second chunks kept on a shelf, so a stretch heard before costs nothing. The note says when nothing
    could be heard, and why. *source*: the video's path, or its bytes and suffix."""
    from row_bot import sound

    if not sound.can_transcribe():
        return [], NOT_TRANSCRIBED
    shelf = cache_folder() / "heard"
    words: list[tuple[float, float, str]] = []
    for chunk in range(int(start // CHUNK_SECONDS), math.ceil(end / CHUNK_SECONDS)):
        begin = chunk * CHUNK_SECONDS
        heard = sound.heard(shelf, f"{key}#{chunk}", source, begin, min(begin + CHUNK_SECONDS, duration))
        words += [word for word in heard or [] if start <= word[0] < end]
    lines = _lines(words)
    return lines, "" if lines else NOTHING_SAID


def _lines(words: list[tuple[float, float, str]]) -> list[str]:
    lines: list[tuple[float, list[str]]] = []
    last_end, ended = None, True
    for begin, until, word in sorted(words):
        if ended or last_end is None or begin - last_end > LINE_PAUSE_SECONDS:
            lines.append((begin, []))
        lines[-1][1].append(word.strip())
        last_end, ended = until, word.rstrip().endswith((".", "?", "!"))
    return [f"[{_clock(begin, tenths=True)}] {' '.join(part for part in said if part)}" for begin, said in lines]


# ── Words ────────────────────────────────────────────────────────────────────


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _rate(fps: float) -> str:
    return f"{fps:.2f}".rstrip("0").rstrip(".")


def _clock(seconds: float, *, tenths: bool = False) -> str:
    """``0:12``, ``1:02:03``; with *tenths*, ``0:12.5``."""
    whole = int(seconds)
    hours, minutes, secs = whole // 3600, whole % 3600 // 60, whole % 60
    text = f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"
    if tenths:
        text += f".{int((seconds - whole) * 10 + 1e-6)}"
    return text
