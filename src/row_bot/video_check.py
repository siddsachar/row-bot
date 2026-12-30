"""The finished check (C8): what Row-Bot reads in every video it makes before it says the video is done.

Any video: a film of AI shots, a vlog, a montage, a tutorial or a short. The check is cheap next to the render:

- **One read of the finished video** by ffmpeg (shrunk first, so it's quick) measures its loudness (EBU R128:
  integrated LUFS and true peak), black, frozen and, under a voice, quiet stretches, sudden jumps in the picture,
  and how much it changes from each frame to the next.
- **What the render knows**, with nothing decoded: how much larger than its footage each scene is shown (soft), the
  words laid over each moment against what was being done in a recording, and words in a tall or square video's
  safe area.
- **One frame of footage per scene**: faces under words (when OpenCV is installed), and AI shots meant to show one
  character or style drifting apart (a colour histogram each).
- **One look** at the review sheet by the person's own vision model, with a fixed list of what to look for.
- **One look at it moving** (``motion_look``): up to three 2-second stretches around what the read flagged (a jump, a
  freeze) or a scene of moving footage starts, 8 frames each in one line (never rows: a new row looked like a jump
  back), taken through ``video_watch``'s frame cache, looked at once by the same vision model.
- **Skips, measured** (``skips``): one step between two frames far larger than those around it, away from the cuts and
  outside the words laid over it. Only then does the vision model see those two frames next to each other and say
  what it is; a jump it names anywhere else isn't kept.
- **Speech in step with the picture**: each voiced line's words, as heard for its captions, against its scene's start.
  No model call.

The check never sends the video anywhere else. A closer check of motion and sound, on a route that may cost money,
happens only when the person asks for one: the model watches the finished video with ``watch_video`` (``closer``,
decision D11).

Each finding is one line with its scene and time and what to do. Lines starting "Check" (the heuristics, and what the
vision model saw) are worth a look: they don't stop a video being ready. Everything else does, until it's fixed or the person says it's fine.
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from statistics import median
from textwrap import shorten
from typing import Any

from row_bot.video_editing import (
    SAFE_AREAS, InputVideo, Look, Plan, SceneCut, Step, TextBox, VideoInfo, clock, fit_to_lines, input_arguments,
    shape_of,
)

logger = logging.getLogger(__name__)

# Shown more than this many times larger than its footage was made, a picture is worth a look (a camera's zoom on a
# recording, a wide clip in a tall export); more than BLURRED, it's plainly soft (480p at 1080p, 720p zoomed in).
SOFT, BLURRED = 1.5, 2.0
# Loudness (LUFS, integrated) a video plays well at, and the true peak (dBTP) it stays under so it never clips.
LOUDEST, QUIETEST, PEAK = -9.0, -23.0, -1.0
# A gap this long in a narrated video, or a picture held this long, is a pause a viewer notices; a narrated video's
# picture may hold while the voice speaks over it (a viewer reads along).
QUIET_GAP_SECONDS = 6.0
LONG_STILL_SECONDS = 10.0
NARRATED_STILL_SECONDS = 20.0
# A sudden jump in the picture this large (ffmpeg's scene score, 0-100) inside a scene, away from its cuts.
JUMP_SCORE = 12.0
# A skip: one step between two frames that stands out from the steps around it (within SKIP_AROUND seconds): SKIP_TIMES
# as far above their middle as the second largest is, SKIP_MORE times that one, and at least SKIP_STEP (ffmpeg's mean
# luma difference, 0-100: a small ball leaping a third of the frame is 0.56, the same ball rolling 0.04). So frames
# missing from a pan are found (5.2 where the pan steps by 3.2 to 3.4), and a shaking camera isn't. This many are
# looked at, each no nearer a cut than CUT_ROOM seconds.
SKIP_TIMES, SKIP_MORE, SKIP_AROUND, SKIP_STEP, MAX_SKIPS, CUT_ROOM = 4.0, 1.25, 0.5, 0.15, 3, 0.3
# Words covering this share of what's being done, or of a face, for this long, hide it.
COVERED, COVERED_SECONDS = 0.25, 0.3
# Two shots of one character or style whose colours match less than this have drifted apart.
SAME_LOOK = 0.45
# Lines kept from the vision model's look.
MAX_LOOKS = 6
# Watching it move: this many stretches at most, each this long at this rate (8 frames, one sheet each), and the lines
# kept from that look.
MOTION_STRETCHES, MOTION_SECONDS, MOTION_FPS, MAX_MOTION_LOOKS = 3, 2.0, 4.0, 3
# Its frames are planned as watch_video plans them for the Vision model (8 frames of 768 pixels), so a later watch of
# the same stretch at the same rate takes them from the cache.
MOTION_WINDOW = 32_768
# A voiced line heard starting this long after its scene's picture is out of step with it.
LATE_LINE_SECONDS = 0.5
WORDS = {"caption": "caption", "title": "scene's title", "badge": "badge", "card": "card's words", "logo": "logo"}


@dataclass(frozen=True)
class Footage:
    """What the check knows of a scene's footage beyond its cut: what was done while it was recorded (its
    recording's action log) and the character or style it shows (shared with other scenes)."""

    actions: tuple[tuple[Any, ...], ...] = ()
    look: str = ""


@dataclass(frozen=True)
class Finding:
    line: str
    # False: a heuristic worth a look; it doesn't stop the video being ready.
    fix: bool = True


@dataclass(frozen=True)
class Checks:
    passed: bool
    lines: list[str]


# ── One read of the finished video ──────────────────────────────────────────


def measure_arguments(path: Path | str, *, has_audio: bool, narrated: bool = False,
                      seek: tuple[float, float] | None = None) -> list[str]:
    """One ffmpeg read of a finished video: its picture shrunk for black, frozen and jumping stretches, and its
    sound for loudness and true peak (and, narrated, quiet stretches). *seek*: only (from, seconds) of it."""
    args = ["-hide_banner", "-nostdin", *input_arguments(path, seek),
            "-vf", "scale=480:-2:flags=fast_bilinear,blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.003:d=3,"
                   "scdet=threshold=10,metadata=mode=print:key=lavfi.scd.mafd:file=-"]
    if has_audio:
        quiet = f",silencedetect=n=-40dB:d={QUIET_GAP_SECONDS:g}" if narrated else ""
        args += ["-af", f"ebur128=peak=true:framelog=verbose{quiet}"]
    return args + ["-f", "null", "-"]


@dataclass(frozen=True)
class Measures:
    """What the read found: loudness and true peak (None: nothing to hear), and the stretches."""

    loudness: float | None
    peak: float | None
    black: list[tuple[float, float]] = field(default_factory=list)
    frozen: list[tuple[float, float]] = field(default_factory=list)
    quiet: list[tuple[float, float]] = field(default_factory=list)
    jumps: list[tuple[float, float]] = field(default_factory=list)
    # (when a frame shows, how much it differs from the one before it), for every frame.
    steps: list[tuple[float, float]] = field(default_factory=list)


_NUMBER = r"(-?[0-9.]+|-inf|nan)"
_INTEGRATED = re.compile(r"Integrated loudness:\s*I:\s*" + _NUMBER + r" LUFS")
_TRUE_PEAK = re.compile(r"True peak:\s*Peak:\s*" + _NUMBER + r" dBFS")
_BLACK = re.compile(r"black_start:\s*([0-9.]+)\s+black_end:\s*([0-9.]+)")
_FROZEN = re.compile(r"freeze_start:\s*([0-9.]+)[\s\S]*?freeze_duration:\s*([0-9.]+)")
_SILENCE_START = re.compile(r"silence_start:\s*(-?[0-9.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*([0-9.]+)")
_STEP = re.compile(r"pts_time:\s*([0-9.]+)\s+lavfi\.scd\.mafd=([0-9.]+)")
_JUMP = re.compile(r"lavfi\.scd\.score:\s*([0-9.]+),\s*lavfi\.scd\.time:\s*([0-9.]+)")


def _level(text: str) -> float:
    return float("-inf") if text in {"-inf", "nan"} else float(text)


def read_measures(output: str, info: VideoInfo, *, narrated: bool = False, steps: str = "") -> Measures:
    """ffmpeg's words from ``measure_arguments`` as numbers and stretches; *steps*: what it printed for each frame."""
    integrated, peak = _INTEGRATED.search(output), _TRUE_PEAK.search(output)
    heard = info.has_audio and integrated is not None
    quiet: list[tuple[float, float]] = []
    if narrated and heard:
        starts = [max(0.0, float(a)) for a in _SILENCE_START.findall(output)]
        ends = [float(b) for b in _SILENCE_END.findall(output)] + [info.duration] * len(starts)
        quiet = [(a, b) for a, b in zip(starts, ends, strict=False) if b - a >= QUIET_GAP_SECONDS]
    return Measures(
        loudness=_level(integrated.group(1)) if heard else None,
        peak=_level(peak.group(1)) if heard and peak else None,
        black=[(float(a), float(b)) for a, b in _BLACK.findall(output)],
        frozen=[(float(a), float(d)) for a, d in _FROZEN.findall(output)],
        quiet=quiet,
        jumps=[(float(at), float(score)) for score, at in _JUMP.findall(output)],
        steps=[(float(at), float(size)) for at, size in _STEP.findall(steps)],
    )


# ── What the render knows ───────────────────────────────────────────────────


@dataclass(frozen=True)
class Render:
    """A made video as its render planned it; for a project, its scenes as they were asked for (before the studio
    pass drew them), their inputs, what the check knows of each one's footage, and the folder they're read from."""

    plan: Plan
    inputs: list[InputVideo] = field(default_factory=list)
    step: Step | None = None
    footage: list[Footage] = field(default_factory=list)
    folder: Path | None = None


@dataclass(frozen=True)
class _Shot:
    """One scene with footage, as it shows on the finished video."""

    number: int
    begin: float
    end: float
    cut: SceneCut
    source: InputVideo
    keys: tuple[tuple[float, float, float, float], ...]
    frame: Any
    footage: Footage

    def at(self, moment: float) -> float:
        """Seconds into its footage at this moment of the finished video."""
        return self.cut.start + (moment - self.begin) * self.cut.speed

    def on_video(self, seconds: float) -> float:
        return self.begin + (seconds - self.cut.start) / self.cut.speed

    def where(self, box: tuple[float, float, float, float], seconds: float) -> tuple[float, float, float, float]:
        """A box on its footage (x, y, width, height, 0-1 across) where it shows in the finished frame, in pixels."""
        from row_bot.video_studio import placement, view

        picture = (self.source.info.width, self.source.info.height)
        (left, top, right, bottom), (x0, y0, x1, y1) = placement(picture, self.frame,
                                                                 view(self.keys, seconds - self.cut.start))
        across, down = (x1 - x0) / (right - left), (y1 - y0) / (bottom - top)
        x, y, width, height = box
        return (x0 + (x * picture[0] - left) * across, y0 + (y * picture[1] - top) * down,
                width * picture[0] * across, height * picture[1] * down)


def _shots(render: Render) -> list[_Shot]:
    """A project's scenes with footage, each as the studio pass frames it (``video_studio.prepare``)."""
    from dataclasses import replace

    from row_bot.video_studio import CAPTION_ROOM, Frame, zoom_keys

    plan, step = render.plan, render.step
    if step is None or step.op != "scenes" or len(plan.marks) != len(step.scenes) + 1:
        return []
    look = step.look or Look()
    size = (plan.width, plan.height)
    fill = Frame(size, look.framing if shape_of(*size) == "16:9" else "full", look.colour,
                 captions=CAPTION_ROOM if step.style == "caption" else 0.0)
    fitted = [scene for scene, _hold in fit_to_lines(step.scenes, [item.info.duration for item in render.inputs])]
    shots = []
    for index, scene in enumerate(fitted):
        if scene.input is None or not 0 <= scene.input < len(render.inputs):
            continue
        source = render.inputs[scene.input]
        if scene.zoom:
            keys = zoom_keys(scene.zoom)
        elif look.camera == "follow" and scene.camera:
            keys = scene.camera
        elif scene.focus and abs(source.info.width / max(1, source.info.height) - size[0] / size[1]) > 0.01:
            keys = ((0.0, scene.focus[0], scene.focus[1], 1.0),)
        else:
            keys = ()
        frame = {True: replace(fill, framing="framed"), False: replace(fill, framing="full")}.get(scene.fit, fill)
        footage = render.footage[index] if index < len(render.footage) else Footage()
        shots.append(_Shot(index + 1, plan.marks[index], plan.marks[index + 1], scene, source, keys, frame, footage))
    return shots


def _where(number: int | None, begin: float, end: float | None = None) -> str:
    span = clock(begin) if end is None or end - begin < 0.5 else f"{clock(begin)}–{clock(end)}"
    return f"Scene {number}, {span}" if number else span


def _scene_at(plan: Plan, moment: float) -> int | None:
    marks = plan.marks
    return next((index + 1 for index in range(len(marks) - 1) if marks[index] <= moment < marks[index + 1]), None)


def _overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    """How much of box *a* box *b* covers, 0-1."""
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0.0, width) * max(0.0, height) / max(1e-6, a[2] * a[3])


def _text_box(text: TextBox) -> tuple[float, float, float, float]:
    return float(text.x), float(text.y), float(text.width), float(text.height)


def _shown(text: TextBox, plan: Plan, begin: float, end: float) -> float:
    """How long these words show between two moments."""
    return min(end, plan.duration if text.end is None else text.end) - max(begin, text.start)


def _sharpness(render: Render, shots: list[_Shot]) -> list[Finding]:
    """Scenes shown so much larger than their footage was made that they look soft."""
    from row_bot.video_studio import placement

    found: list[Finding] = []
    if render.step is not None and render.step.op == "scenes":
        for shot in shots:
            info = shot.source.info
            zooms = [key[3] for key in shot.keys] or [1.0]
            tightest = shot.keys[zooms.index(max(zooms))][1:] if shot.keys else (0.5, 0.5, 1.0)
            (left, _top, right, _bottom), (x0, _y0, x1, _y1) = placement((info.width, info.height), shot.frame,
                                                                       tightest)
            larger = (x1 - x0) / max(1e-6, right - left)
            if larger > SOFT:
                zoomed = max(zooms) > 1.01
                # Cropped to fill a frame of another shape, it may be sharp shown whole (fit).
                whole = min(shot.frame.size[0] / info.width, shot.frame.size[1] / info.height) <= SOFT
                fix = (", or zoom in less" if zoomed else ", or show its whole picture (fit)"
                       if whole and shot.frame.framing == "full" else "")
                found.append(_soft(_where(shot.number, shot.begin, shot.end),
                                   f"Its {info.width}×{info.height} footage is shown {larger:.1f}× larger"
                                   f"{f', zoomed in {max(zooms):.1f}×' if zoomed else ''}. Use a sharper or larger "
                                   f"copy{fix}.", larger))
        return found
    for begin, end, larger in render.plan.enlarged:
        if larger > SOFT:
            found.append(_soft(_where(None, begin, end), f"It's shown {larger:.1f}× larger than it was made. Use a "
                               "sharper or larger copy, or zoom in less.", larger))
    return found


def _soft(where: str, words: str, larger: float) -> Finding:
    """Past BLURRED a fix; from SOFT to BLURRED a line worth a look, which doesn't hold the video back."""
    if larger > BLURRED:
        return Finding(f"{where}: soft. {words}")
    return Finding(f"Check {where[0].lower()}{where[1:]}: a little soft. {words}", fix=False)


def _over_the_action(plan: Plan, shots: list[_Shot]) -> list[Finding]:
    """Words laid over what was being done in a recording (a button clicked, a field typed into)."""
    found: dict[tuple[int, str], Finding] = {}
    for shot in shots:
        for action in shot.footage.actions:
            if len(action) < 7 or str(action[2]) in {"open", "scroll"} or float(action[5]) * float(action[6]) > 0.5:
                continue
            begin, until = max(float(action[0]), shot.cut.start), float(action[1])
            if shot.cut.end is not None:
                until = min(until, shot.cut.end)
            if until <= begin:
                continue
            on, off = shot.on_video(begin), min(shot.end, shot.on_video(until))
            if off - on < 0.05:
                continue
            box = shot.where(tuple(float(value) for value in action[3:7]), (begin + until) / 2)
            for text in plan.texts:
                if text.kind == "card" or (shot.number, text.kind) in found:
                    continue
                if _shown(text, plan, on, off) >= min(COVERED_SECONDS, off - on) and \
                        _overlap(box, _text_box(text)) >= COVERED:
                    note = f" ({str(action[7])[:40]})" if len(action) > 7 and action[7] else ""
                    found[(shot.number, text.kind)] = Finding(
                        f"{_where(shot.number, max(on, text.start))}: the {WORDS[text.kind]} covers what's being "
                        f"done{note}. Frame the scene so it shows higher (its zoom), or move or shorten the words.")
    return list(found.values())


def _safe_area(plan: Plan) -> list[Finding]:
    """Words a phone app or a feed would cover on a tall or square video."""
    shape = shape_of(plan.width, plan.height)
    if shape not in SAFE_AREAS:
        return []
    left, top, right, bottom = SAFE_AREAS[shape]
    width, height = plan.width, plan.height
    found: dict[tuple[int | None, str], Finding] = {}
    for text in plan.texts:
        edges = [name for name, outside in (
            ("left", text.x < left * width - 1), ("top", text.y < top * height - 1),
            ("right", text.x + text.width > width * (1 - right) + 1),
            ("bottom", text.y + text.height > height * (1 - bottom) + 1)) if outside]
        number = _scene_at(plan, text.start)
        if edges and (number, text.kind) not in found:
            found[(number, text.kind)] = Finding(
                f"{_where(number, text.start)}: the {WORDS[text.kind]} reaches into the {shape} video's "
                f"{' and '.join(edges)} edge, where apps lay their own buttons and captions. Shorten it.")
    return list(found.values())


def _words_meet(plan: Plan) -> list[Finding]:
    """A title and a caption laid over each other: neither can be read."""
    found: dict[tuple[int | None, str], Finding] = {}
    captions = [text for text in plan.texts if text.kind == "caption"]
    for title in plan.texts:
        number = _scene_at(plan, title.start)
        if title.kind not in {"title", "card"} or (number, title.kind) in found:
            continue
        end = plan.duration if title.end is None else title.end
        for caption in captions:
            if _shown(caption, plan, title.start, end) > 0.05 and _overlap(_text_box(title), _text_box(caption)) > 0:
                found[(number, title.kind)] = Finding(
                    f"{_where(number, max(title.start, caption.start))}: the {WORDS[title.kind]} and the caption cover "
                    "each other. Shorten or move the title, or choose another caption style.")
                break
    return list(found.values())


def _strong(render: Render | None, measures: Measures) -> list[float]:
    """When the whole picture changes at once inside a scene, away from its cuts: a cut inside its clip, or a jump. A
    recording's pages change at once, so its scenes aren't read. *render*: None for a video with no scenes (none)."""
    if render is None:
        return []
    shots = [shot for shot in _shots(render) if not shot.footage.actions]
    return [moment for moment, score in measures.jumps
            if score >= JUMP_SCORE and not any(abs(moment - mark) < CUT_ROOM for mark in render.plan.marks)
            and any(shot.begin < moment < shot.end for shot in shots)]


def _sudden(render: Render, moment: float) -> Finding:
    """A sudden change nobody looked at: which of the two it is, isn't known."""
    return Finding(f"Check scene {_scene_at(render.plan, moment)}, {clock(moment)}: the whole picture changes at once "
                   "there: a cut inside the clip, or a jump. If it isn't wanted, start or end the scene away from it.",
                   fix=False)


def _key_frames(render: Render, shots: list[_Shot]) -> dict[int, tuple[float, Any]]:
    """One frame of each scene's footage, read from its video (seconds into it, the picture): where words first show
    over it, else its middle. Nothing when PyAV can't read them."""
    try:
        import av
    except ImportError:
        return {}
    from row_bot.video_editing import INPUT_FORMATS

    plan = render.plan
    wanted: dict[str, list[tuple[float, int]]] = {}
    for shot in shots:
        starts = [text.start for text in plan.texts if text.kind not in {"card", "logo"}
                  and shot.begin <= text.start < shot.end]
        moment = min(shot.end - 0.05, min(starts) + 1.0) if starts else (shot.begin + shot.end) / 2
        seconds = min(max(0.0, shot.at(moment)), max(0.0, shot.source.info.duration - 0.05))
        path = Path(shot.source.path)
        if not path.is_absolute() and render.folder is not None:
            path = render.folder / path
        wanted.setdefault(str(path), []).append((seconds, shot.number))
    frames: dict[int, tuple[float, Any]] = {}
    for path, moments in wanted.items():
        try:
            with av.open(path, options={"protocol_whitelist": "file", "format_whitelist": INPUT_FORMATS}) as reader:
                video = reader.streams.video[0]
                video.thread_type = "AUTO"
                if not video.time_base:
                    continue
                for seconds, number in sorted(moments):
                    reader.seek(int(seconds / video.time_base), stream=video, backward=True)
                    for decoded in reader.decode(video):
                        if decoded.time is None or decoded.time >= seconds - 0.05:
                            picture = decoded.to_image()
                            picture.thumbnail((640, 640))
                            frames[number] = (seconds, picture)
                            break
        except (av.FFmpegError, OSError, IndexError, ValueError):
            logger.info("A scene's footage couldn't be read for the check", exc_info=True)
    return frames


@lru_cache(maxsize=1)
def _face_finder() -> Any:
    """OpenCV's frontal face finder when OpenCV is installed (the media extras), else None."""
    try:
        import cv2
    except Exception:  # OpenCV can raise OSError for missing native libraries.
        return None
    # On the CPU: a graphics driver's OpenCL, once started from a background thread, can crash the app as it quits.
    cv2.ocl.setUseOpenCL(False)
    finder = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"))
    return None if finder.empty() else finder


def faces(picture: Any) -> list[tuple[float, float, float, float]]:
    """The faces in a picture (x, y, width, height, 0-1 across); none without OpenCV."""
    finder = _face_finder()
    if finder is None:
        return []
    import cv2
    import numpy

    grey = numpy.asarray(picture.convert("L"))
    side = max(24, grey.shape[0] // 12)
    try:
        found = finder.detectMultiScale(grey, scaleFactor=1.1, minNeighbors=6, minSize=(side, side))
    except cv2.error:
        logger.info("Faces couldn't be looked for in a scene's frame", exc_info=True)
        return []
    return [(x / grey.shape[1], y / grey.shape[0], w / grey.shape[1], h / grey.shape[0]) for x, y, w, h in found]


def _over_faces(plan: Plan, shots: list[_Shot], frames: dict[int, tuple[float, Any]]) -> list[Finding]:
    """Words over a face, in footage that isn't a recording (a recording says what was done instead)."""
    found: list[Finding] = []
    for shot in shots:
        if shot.footage.actions or shot.number not in frames:
            continue
        seconds, picture = frames[shot.number]
        moment = shot.on_video(seconds)
        boxes = [shot.where(face, seconds) for face in faces(picture)]
        for text in plan.texts:
            if text.kind == "card" or not text.start <= moment <= (plan.duration if text.end is None else text.end):
                continue
            if any(_overlap(box, _text_box(text)) >= COVERED for box in boxes):
                found.append(Finding(f"{_where(shot.number, moment)}: the {WORDS[text.kind]} covers a face. Frame the "
                                     "scene so the face shows higher (its zoom), or move or shorten the words."))
                break
    return found


def _colours(picture: Any) -> Any:
    import numpy

    hsv = numpy.asarray(picture.convert("RGB").resize((64, 36)).convert("HSV")).reshape(-1, 3)
    counts, _edges = numpy.histogramdd(hsv, bins=(8, 3, 3), range=((0, 256), (0, 256), (0, 256)))
    return counts.ravel() / max(1, hsv.shape[0])


def _continuity(shots: list[_Shot], frames: dict[int, tuple[float, Any]]) -> list[Finding]:
    """Scenes meant to show one character or style (their footage shares it) whose colours drifted apart."""
    found: list[Finding] = []
    first: dict[str, tuple[int, Any]] = {}
    for shot in shots:
        if not shot.footage.look or shot.number not in frames:
            continue
        colours = _colours(frames[shot.number][1])
        if shot.footage.look not in first:
            first[shot.footage.look] = (shot.number, colours)
            continue
        number, earlier = first[shot.footage.look]
        if float(sum(min(a, b) for a, b in zip(earlier, colours, strict=True))) < SAME_LOOK:
            found.append(Finding(f"Check scene {shot.number}, {clock(shot.begin)}: it may not look like scene {number} "
                                 f"any more ({shot.footage.look}): its colours have drifted. If the character or style "
                                 "changed, make that shot again from the same references.", fix=False))
    return found[:3]


def _speech_timing(render: Render) -> list[Finding]:
    """Voiced lines heard starting well after their scene's picture (silence at the start of a voice): the words
    heard for the captions (``SceneCut.words``, seconds from the scene's start) against the scene's start. A line
    whose words weren't heard isn't read."""
    plan, step = render.plan, render.step
    if step is None or step.op != "scenes" or len(plan.marks) != len(step.scenes) + 1:
        return []
    found: list[Finding] = []
    for number, (scene, begin) in enumerate(zip(step.scenes, plan.marks), start=1):
        if not (scene.line and scene.voice and scene.words):
            continue
        late = min(start for start, _end, _word in scene.words)
        if late > LATE_LINE_SECONDS:
            found.append(Finding(f"Check scene {number}, {clock(begin)}: its line starts {late:.1f} s after the "
                                 "scene's picture. If that pause isn't meant, trim the silence at the start of its "
                                 "voice.", fix=False))
    return found[:3]


def findings(render: Render, measures: Measures) -> list[Finding]:
    """What the render and one frame per scene show that a good video doesn't."""
    plan = render.plan
    shots = _shots(render)
    found = _sharpness(render, shots) + _over_the_action(plan, shots) + _safe_area(plan) + _words_meet(plan)
    frames = _key_frames(render, shots) if shots else {}
    return (found + _over_faces(plan, shots, frames) + _continuity(shots, frames) + _speech_timing(render))


# ── One look by the person's vision model ───────────────────────────────────

RUBRIC = (
    "Look at it as a viewer would, and check only these:\n"
    "1. Is every word readable, and inside the frame?\n"
    "2. Does each zoom or highlight land on something worth seeing?\n"
    "3. Is anything important cut off at an edge?\n"
    "4. Does each scene's picture fit what's said over it?\n"
    "5. Any visible AI artefacts: warped hands or faces, melting objects, garbled text?\n"
    "6. Do any words (a caption, a title) cover a face, a character or the scene's main subject?\n"
    "Reply with one line for each clear problem a viewer would notice, starting with the label under its frame, "
    "for example \"scene 3 · 0:12: the caption runs off the right edge\". At most 6 lines. If there's none, reply "
    "OK. Don't describe what's fine."
)
_LABELLED = re.compile(r"(scene\s+\d+|\d+:\d{2})", re.IGNORECASE)
_PICTURE_NUMBER = re.compile(r"^(?:(?:tile|image|sheet|frame|picture)\s*)?#?\d+\s*[·:,–-]?\s*(?=scene\s+\d|\d+:\d{2})",
                             re.IGNORECASE)


def look(sheet: bytes, lines: list[str] | None = None) -> list[Finding]:
    """One look at a made video's review sheet by the person's own vision model, with a fixed list of what to look
    for: each clear problem it sees, or why it couldn't look."""
    from row_bot.vision_runtime import get_vision_service

    service = get_vision_service()
    problem = service.cannot_see()
    if problem:
        return [Finding(f"Look: not done. {problem}", fix=False)]
    said = "\n".join(f"scene {number}: {line[:160]}" for number, line in enumerate(lines or [], start=1) if line)
    question = ("This is the review sheet of a finished video: frames of it in reading order, each labelled under "
                "it with its scene and time." + (f"\nWhat each scene says:\n{said}" if said else "") + "\n\n" + RUBRIC)
    try:
        answer = str(service.analyze(sheet, question) or "").strip()
    except Exception as error:  # A provider's own failure: the rest of the check still stands.
        logger.info("The vision model couldn't look at a review sheet", exc_info=True)
        answer = f"Vision analysis failed: {type(error).__name__}"
    if answer.startswith("Vision analysis failed") or not answer:
        return [Finding(f"Look: the vision model couldn't look at the review sheet ({answer[:160] or 'no answer'}). "
                        "Tell the person the frames weren't looked at, so they can open the review sheet and check by "
                        "eye.", fix=False)]
    seen = _labelled(answer)
    if seen:
        return seen[:MAX_LOOKS]
    if answer.upper().rstrip(".!").startswith("OK"):
        return [Finding("Look: the vision model saw nothing wrong on the review sheet.", fix=False)]
    return [Finding(f"Check the review sheet: the vision model answered \"{' '.join(answer.split())[:200]}\".",
                    fix=False)]


def _labelled(answer: str) -> list[Finding]:
    """The lines of a vision model's answer that start with a frame's label (its scene or time), as "Check" lines: a
    fresh look each make can see something new, so it's worth a look, never a reason to hold the video back."""
    seen = []
    for raw in answer.splitlines():
        text = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", raw).strip().strip("*")
        text = _PICTURE_NUMBER.sub("", text)  # "tile 2 · 0:03.3: …", as qwen wrote it (23 Dec): the time is the label.
        if _LABELLED.match(text):
            seen.append(Finding(f"Check {text[0].lower()}{text[1:200]}", fix=False))
    return seen


# ── One look at it moving ───────────────────────────────────────────────────


@dataclass(frozen=True)
class Stretch:
    """A short stretch of the finished video worth watching move: seconds on it, its scene (None: a video with no
    scenes), and what flagged it."""

    start: float
    end: float
    scene: int | None
    why: str

    @property
    def label(self) -> str:
        span = f"{clock(self.start)}–{clock(self.end)}"
        return f"scene {self.scene} · {span}, {self.why}" if self.scene else f"{span}, {self.why}"


MOTION_RUBRIC = (
    "Check only how it moves:\n"
    "1. Does the picture stutter?\n"
    "2. Does it freeze where something should move?\n"
    "3. Does anything warp or melt as it moves: hands, faces, objects?\n"
    "4. Are any words on screen too briefly to read?\n"
    "Jumps and cuts are measured from every frame already: leave them out.\n"
    "Reply with one line for each clear problem a viewer would notice, starting with the caption of the tile where it "
    "shows, for example \"{example}: the hand stutters\". At most 3 lines. If there's none, reply OK. Don't "
    "describe what's fine."
)


# A line of the look at the stretches that claims a jump: those are measured (``skips``), never guessed from frames a
# quarter of a second apart.
_JUMPS = re.compile(r"\b(jump|skip|teleport|leap)(s|ed|ing|ping|ped)?\b|\bsnap(s|ped|ping)? back\b", re.IGNORECASE)

SKIP_QUESTION = (
    "These are two frames of one video, one right after the other: image 1, then image 2. Compare them. What happened "
    "between them? Start your answer with one of these words:\n"
    "JUMP: the same shot goes on, but something in it is suddenly in another place, as if frames were missing\n"
    "CUT: the video changes to another shot or another picture, or to another view of the same place: much closer, "
    "from another side, turned or mirrored\n"
    "WORDS: only words or a graphic laid over the picture came, went or changed\n"
    "FINE: anything else a viewer would expect, such as a flash or a light going on\n"
    "After JUMP, say in at most 12 words what jumps and from where to where, without naming the images."
)
MOVING_QUESTION = (
    "These are four frames of one video, one right after the other: images 1 to 4. The picture moves all the time. "
    "Compare how far it moves from image 2 to image 3 with how far it moves from 1 to 2 and from 3 to 4. Start your "
    "answer with one of these words:\n"
    "JUMP: the same shot goes on, but from 2 to 3 it moves much further than in the other steps, as if frames were "
    "missing\n"
    "CUT: from 2 to 3 the video changes to another shot or another picture, or to another view of the same place, such "
    "as everything suddenly much larger while 1 and 2 are the same size and 3 and 4 are the same size\n"
    "WORDS: only words or a graphic laid over the picture came, went or changed\n"
    "FINE: it moves about as far in each step, or anything else a viewer would expect, such as a flash\n"
    "After JUMP, say in at most 12 words what jumps and from where to where, without naming the images."
)


def skips(render: Render | None, measures: Measures, most: int | None = MAX_SKIPS) -> list[tuple[float, float]]:
    """Where the finished video may skip: (the frame before, the frame after), in seconds, the largest first. A step
    that stands out from all but one of those around it (``SKIP_TIMES``), so even motion, a start, a stop and a held
    frame aren't any. *render*: its cuts and the scenes that move are known; None for a video Row-Bot didn't make.
    *most*: how many at most (None: all)."""
    from bisect import bisect_left, bisect_right

    steps = measures.steps
    times = [at for at, _size in steps]
    marks = render.plan.marks if render is not None else []
    moving = [shot for shot in _shots(render) if not shot.source.info.still and not shot.footage.actions] \
        if render is not None else []
    found: list[tuple[float, float, float]] = []
    for index in range(1, len(steps)):
        moment, size = steps[index]
        if size < SKIP_STEP or any(abs(moment - mark) < CUT_ROOM for mark in marks):
            continue
        if render is not None and not any(shot.begin < moment < shot.end for shot in moving):
            continue
        low, high = bisect_left(times, moment - SKIP_AROUND), bisect_right(times, moment + SKIP_AROUND)
        around = sorted((steps[near][1] for near in range(max(1, low), high) if near != index), reverse=True)
        if len(around) < 4:
            continue
        middle = median(around)
        if size >= SKIP_MORE * around[1] and size - middle >= SKIP_TIMES * (around[1] - middle):
            found.append((size, times[index - 1], moment))
    return [(before, after) for _size, before, after in sorted(found, reverse=True)[:most]]


def _looks(render: Render | None, measures: Measures) -> list[tuple[float, float]]:
    """The (frame before, frame after) pairs worth comparing, the largest steps first, ``MAX_SKIPS`` at most: the
    skips, and where the whole picture changes at once (``_strong``), also in footage too busy for one step to stand
    out from those around it."""
    sizes = dict(measures.steps)
    times = [at for at, _size in measures.steps]
    pairs = {after: before for before, after in skips(render, measures)}
    for moment in _strong(render, measures):
        index = min(range(len(times)), key=lambda near: abs(times[near] - moment), default=0)
        if index and abs(times[index] - moment) < 0.05:
            pairs.setdefault(times[index], times[index - 1])
    return [(pairs[after], after) for after in sorted(pairs, key=lambda after: sizes[after], reverse=True)[:MAX_SKIPS]]


def _compared(measures: Measures, before: float, after: float) -> tuple[list[float], str]:
    """The moments whose frames are compared for a sudden step, and what's asked: the two it is between, or, where the
    picture moves all the time (a pan), those and the one on each side, which show how far it moves otherwise. Where the
    whole picture changes at once, the two say it best: most often it's a cut."""
    if any(score >= JUMP_SCORE and abs(moment - after) < 0.05 for moment, score in measures.jumps):
        return [before, after], SKIP_QUESTION
    times = [at for at, _size in measures.steps]
    around = [size for at, size in measures.steps if abs(at - after) <= SKIP_AROUND and at != after]
    index = times.index(after)
    if median(around or [0.0]) < SKIP_STEP or index < 2 or index + 1 >= len(times):
        return [before, after], SKIP_QUESTION
    return times[index - 2:index + 2], MOVING_QUESTION


def _only_words(plan: Plan, before: bytes, after: bytes, moment: float) -> bool:
    """Whether two neighbouring frames differ only where words are laid over them around *moment* (a caption's next
    phrase, a title coming up)."""
    import io

    import numpy as np
    from PIL import Image

    with Image.open(io.BytesIO(before)) as first, Image.open(io.BytesIO(after)) as second:
        size = first.size
        change = np.abs(np.asarray(first.convert("L"), dtype=np.int16)
                        - np.asarray(second.convert("L").resize(size), dtype=np.int16)).astype(np.float32)
    whole = float(change.mean())
    across, down = size[0] / plan.width, size[1] / plan.height
    for text in plan.texts:
        if text.start - 0.1 <= moment and (text.end is None or moment <= text.end + 0.1):
            change[max(0, int(text.y * down) - 4):int((text.y + text.height) * down) + 5,
                   max(0, int(text.x * across) - 4):int((text.x + text.width) * across) + 5] = 0
    return float(change.mean()) < max(SKIP_STEP * 2.55, whole / 2)


def skip_looks(ffmpeg: Any, path: Path, render: Render | None, measures: Measures, *, key: str = "",
               folder: Path | None = None) -> list[Finding]:
    """Each sudden step (``_looks``) the person's vision model calls a jump, seeing its two frames next to each other,
    with the time it was measured at. A cut inside a clip is no jump. When it couldn't say, a change of the whole
    picture (``_strong``) is still named."""
    from row_bot import video_watch
    from row_bot.vision_runtime import get_vision_service

    strong = _strong(render, measures)
    found: list[Finding] = []
    for before, after in _looks(render, measures):
        # The first picture at or after each time: just before a frame's own time is that frame.
        moments, question = _compared(measures, before, after)
        times = [max(0.0, round(moment - 0.004, 3)) for moment in moments]
        labels = ["the frame before", "the next frame"] if len(moments) == 2 else [str(n) for n in range(1, 5)]
        answer = ""
        try:
            pictures = [data for _at, data in video_watch.timed_frames(ffmpeg, str(path), key, times,
                                                                       video_watch.FEW_FRAMES_WIDTH, folder=folder)]
            if len(pictures) == len(moments):
                middle = len(pictures) // 2
                if render is not None and _only_words(render.plan, pictures[middle - 1], pictures[middle], after):
                    continue
                answer = str(get_vision_service().analyze_many(list(zip(pictures, labels, strict=True)), question)
                             or "").strip()
        except Exception:  # The frames or the provider: the rest of the check still stands.
            logger.info("Two frames of a finished video couldn't be compared", exc_info=True)
        said = re.match(r"\W*(JUMP|CUT|WORDS|FINE)\b\W*(.*)", answer, re.IGNORECASE | re.DOTALL)
        if said is not None and said.group(1).upper() == "JUMP":
            what = shorten(said.group(2), 160, placeholder="…").rstrip(" .")
            found.append(Finding(f"Check {_at(render, after)}: the picture jumps from one frame to the next (measured)"
                                 f"{': ' + what if what else ''}.{_same_in_file(ffmpeg, render, after, dict(measures.steps)[after])}", fix=False))
        elif said is None and render is not None and any(abs(after - moment) < 0.1 for moment in strong):
            found.append(_sudden(render, after))
    return found


def _file_of(shot: _Shot) -> str:
    return Path(shot.source.label or shot.source.path).name


def _same_in_file(ffmpeg: Any, render: Render | None, moment: float, size: float) -> str:
    """Whether the clip a scene shows skips at this moment too (by *size* in this video), read from the clip itself: which of the two, the
    person's file or this video, it comes from."""
    shot = next((item for item in _shots(render) if item.begin <= moment < item.end), None) if render else None
    if shot is None:
        return ""
    seconds, name = shot.at(moment), _file_of(shot)
    path = Path(shot.source.path)
    if not path.is_absolute() and render is not None and render.folder is not None:
        path = render.folder / path
    begin = max(0.0, seconds - 1.0)
    try:
        done = subprocess.run(  # noqa: S603 - the resolved ffmpeg, arguments built here
            ffmpeg.command(*measure_arguments(path, has_audio=False, seek=(begin + (shot.source.seek or (0.0,))[0],
                                                                           2.0))),
            cwd=render.folder if render is not None else None, capture_output=True, text=True, timeout=120, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), encoding="utf-8", errors="replace")
        own = read_measures("", shot.source.info, steps=done.stdout or "")
    except (AttributeError, OSError, subprocess.SubprocessError):
        logger.info("A scene's own clip couldn't be read", exc_info=True)
        own = Measures(loudness=None, peak=None)
    near = [size for at, size in own.steps if abs(begin + at - seconds) < 0.1]
    if any(abs(begin + after - seconds) < 0.1 for _before, after in skips(None, own)):
        return f" {name} itself jumps there too, at {clock(seconds)}."
    if near and max(near) < size / 2:
        return f" {name} itself doesn't jump there: it comes from this video."
    return _unseen(shot)


def _unseen(shot: _Shot) -> str:
    """What was seen in a scene is said of this video, not of the file it shows; and when this video moves in on the
    file, that this crops it."""
    cut = shot.cut
    closer_in = (cut.zoom or cut.shot not in ("", "wide") or (shot.source.info.still and not cut.shot)
                 or any(key[3] > 1.0 for key in shot.keys))
    return (f" (This video moves in on {_file_of(shot)}, which crops its edges; the file itself wasn't looked at.)"
            if closer_in else f" (Seen in this video; {_file_of(shot)} itself wasn't looked at.)")


def credited(render: Render, seen: list[Finding]) -> list[Finding]:
    """What the vision model saw in a scene, each line saying that the file the scene shows wasn't looked at."""
    shots = {shot.number: shot for shot in _shots(render)}
    found = []
    for item in seen:
        scene = re.match(r"Check scene\s+(\d+)", item.line)
        shot = shots.get(int(scene.group(1))) if scene else None
        found.append(Finding(item.line.rstrip() + _unseen(shot), fix=item.fix) if shot is not None else item)
    return found


def _at(render: Render | None, moment: float) -> str:
    """A moment as a stretch's tiles name it: its scene, when it has scenes, and its time."""
    number = _scene_at(render.plan, moment) if render is not None else None
    return f"scene {number} · {clock(moment)}" if number else clock(moment)


def motion_stretches(render: Render | None, measures: Measures, duration: float) -> list[Stretch]:
    """Up to ``MOTION_STRETCHES`` stretches of ``MOTION_SECONDS`` worth watching move, in this order: around each
    jump in the picture (inside a scene and away from its cuts), around where the picture freezes, then the start of
    each scene of moving footage. A recording's pages change at once and may rest, and a picture or a card doesn't
    move, so their scenes aren't watched. *render*: None for a video Row-Bot didn't make (no scenes)."""
    shots = _shots(render) if render is not None else []
    marks = render.plan.marks if render is not None else []
    moving = [shot for shot in shots if not shot.source.info.still and not shot.footage.actions]

    def inside(moment: float) -> int | None | bool:
        """The moving scene at this moment; None for a video with no scenes; False when it's in no moving scene."""
        if render is None:
            return None
        shot = next((item for item in moving if item.begin < moment < item.end), None)
        return shot.number if shot is not None else False

    half = MOTION_SECONDS / 2
    flagged: list[tuple[float, int | None | bool, str]] = []
    for moment, score in measures.jumps:
        if score >= JUMP_SCORE and not any(abs(moment - mark) < CUT_ROOM for mark in marks):
            flagged.append((moment - half, inside(moment), "around a sudden change"))
    for moment, _length in measures.frozen:
        flagged.append((moment - half, inside(moment), "where the picture freezes"))
    flagged += [(shot.begin, shot.number, "as the scene starts") for shot in moving]
    chosen: list[Stretch] = []
    for begin, scene, why in flagged:
        if scene is False:
            continue
        begin = min(max(0.0, begin), max(0.0, duration - MOTION_SECONDS))
        end = min(duration, begin + MOTION_SECONDS)
        if end - begin < 0.5 or any(begin < item.end and item.start < end for item in chosen):
            continue
        chosen.append(Stretch(round(begin, 3), round(end, 3), scene, why))
        if len(chosen) == MOTION_STRETCHES:
            break
    return chosen


def motion_sheets(ffmpeg: Any, path: Path, stretches: list[Stretch], duration: float, *, key: str = "",
                  folder: Path | None = None) -> list[tuple[bytes, str]]:
    """Each stretch's frames at ``MOTION_FPS`` on one contact sheet, labelled with the stretch, in one line: under
    each other, or side by side for a tall video. The frames come
    through ``video_watch``'s cache, so a stretch watched before (by an earlier check, or by ``watch_video`` at the
    same rate) decodes nothing. *key*: the video's cache key (a chat file's reference), else its path names it. A
    stretch whose frames couldn't be taken is left out."""
    from row_bot import video_watch
    from row_bot.contact_sheet import SheetError, make_sheet

    sheets: list[tuple[bytes, str]] = []
    key = key or _frames_key(path, folder)
    if not key:
        return sheets
    for stretch in stretches:
        watch = video_watch.plan(duration, stretch.start, stretch.end, MOTION_FPS, MOTION_WINDOW)
        prefix = f"scene {stretch.scene} · " if stretch.scene else ""
        try:
            taken = video_watch.frames(ffmpeg, str(path), key, watch, label="", folder=folder)
            sheet, _tiles = make_sheet([(data, prefix + caption.rsplit(" at ", 1)[-1]) for data, caption in taken],
                                       line=True)
        except (video_watch.WatchError, SheetError, OSError):
            logger.info("A stretch of a finished video couldn't be watched", exc_info=True)
            continue
        sheets.append((sheet, stretch.label))
    return sheets


def _frames_key(path: Path, folder: Path | None) -> str:
    """What names a finished video's frames in ``video_watch``'s cache, by its path; "" when it can't be read."""
    from types import SimpleNamespace

    from row_bot import video_watch

    try:
        return video_watch.video_key(SimpleNamespace(ref="", path=Path(folder or ".") / path, label=path.name))
    except video_watch.WatchError:
        logger.info("A finished video couldn't be read to watch it move", exc_info=True)
        return ""


def motion(ffmpeg: Any, path: Path, render: Render | None, measures: Measures, duration: float, *, key: str = "",
           folder: Path | None = None) -> list[Finding]:
    """The check's look at the finished video moving: its measured steps (``skip_looks``), then its stretches
    (``motion_stretches``), their sheets and one look. When the person's vision model can't see (the review sheet's
    look says why), only where the whole picture changes at once."""
    from row_bot.vision_runtime import get_vision_service

    if get_vision_service().cannot_see():
        return [_sudden(render, moment) for moment in _strong(render, measures)[:MAX_SKIPS]] if render else []
    key = key or _frames_key(path, folder)
    jumps = skip_looks(ffmpeg, path, render, measures, key=key, folder=folder) if key else []
    stretches = motion_stretches(render, measures, duration)
    seen = motion_look(motion_sheets(ffmpeg, path, stretches, duration, key=key, folder=folder)) if stretches else []
    if jumps:  # "Nothing moved badly" isn't so then.
        seen = [item for item in seen if not item.line.startswith("Motion: watched")]
    return jumps + (credited(render, seen) if render is not None else seen)


def motion_look(sheets: list[tuple[bytes, str]]) -> list[Finding]:
    """One look at the stretches' sheets (``motion_sheets``) by the person's own vision model, with a fixed list of
    what moves badly: each clear problem it sees, or that it saw none."""
    from row_bot.vision_runtime import get_vision_service

    if not sheets:
        return []
    service = get_vision_service()
    question = (f"Each image shows a {MOTION_SECONDS:g}-second stretch of a finished video at {MOTION_FPS:g} frames a "
                "second: its frames in one line, in the order they play, numbered from 1, each captioned with its "
                "time.\n\n"
                + MOTION_RUBRIC.format(example="scene 2 · 0:04.5" if sheets[0][1].startswith("scene") else "0:04.5"))
    try:
        answer = str(service.analyze_many(sheets, question) or "").strip()
    except Exception as error:  # A provider's own failure: the rest of the check still stands.
        logger.info("The vision model couldn't watch a finished video move", exc_info=True)
        answer = f"Vision analysis failed: {type(error).__name__}"
    if answer.startswith("Vision analysis failed") or not answer:
        return [Finding(f"Motion: the vision model couldn't watch it move ({answer[:160] or 'no answer'}).",
                        fix=False)]
    named = _labelled(answer)
    seen = [item for item in named if not _JUMPS.search(item.line)]
    if seen:
        return seen[:MAX_MOTION_LOOKS]
    spans = [label.split(",", 1)[0] for _sheet, label in sheets]
    if named or answer.upper().rstrip(".!").startswith("OK"):
        return [Finding(f"Motion: watched {', '.join(spans)} at {MOTION_FPS:g} frames a second; nothing moved "
                        "badly.", fix=False)]
    return [Finding(f"Check the motion: the vision model answered \"{' '.join(answer.split())[:200]}\".", fix=False)]


def closer(name: str) -> str:
    """The check result's one short line on checking *name* (a chat file or edit-…) more closely, only when the person
    asks (D11): the model watches it with watch_video, on whichever route the person turned on (one that hears the sound
    may cost money). The check run on every make never does. And whose fault it is (U103): *name*'s own, which may be a
    file of the person's, never a clip's that wasn't measured: frames looked at can be misread."""
    return (f"For a closer look at motion and sound if asked: watch_video {name}. These checks are about {name} "
            "itself. Don't tell the person that a clip it was made from has a fault unless a line above says that clip "
            "itself has it, or this check, run on that clip, finds it there: what isn't in the clip came from "
            "making this video.")


# ── The lines ───────────────────────────────────────────────────────────────


# A mix brought to a loudness may land this far under it (its peaks held) and still be as asked.
TARGET_SLACK = 2.0


def _sound(info: VideoInfo, measures: Measures, target: float | None = None,
           silent: bool | None = None) -> Finding | None:
    """The sound line: None when it's fine. *target*: the loudness the brand kit had this video's mix aim at, so a
    quiet kit (broadcast, -24) is never called too quiet. *silent*: whether it was asked for without sound; None: a
    video that can't say."""
    loudness, peak = measures.loudness, measures.peak
    if silent and (loudness is None or loudness <= -70):
        return Finding("Sound: none, as asked.", fix=False)
    if loudness is None:
        return Finding("Sound: none. Add a voice or music if this video should have sound"
                       + (", or choose No sound if it shouldn't." if silent is not None else "."))
    quietest = QUIETEST if target is None else min(QUIETEST, target - TARGET_SLACK)
    if loudness < quietest:
        level = "silent" if loudness == float("-inf") or loudness <= -70 else f"{loudness:.1f} LUFS"
        aim = (", -14 suits most videos" if target is None
               else f"; this video's mix aims at {target:g}, the brand kit's loudness")
        return Finding(f"Sound: too quiet ({level}; keep it between {quietest:g} and {LOUDEST:g} LUFS{aim}). "
                       "Turn the voice or music up.")
    if loudness > LOUDEST:
        return Finding(f"Sound: too loud ({loudness:.1f} LUFS; keep it between {QUIETEST:g} and {LOUDEST:g} LUFS). "
                       "Turn it down.")
    if peak is not None and peak > PEAK:
        return Finding(f"Sound: its peaks reach {peak:.1f} dBTP, enough to crackle on phones (keep them under "
                       f"{PEAK:g}). Turn it down a little.")
    return None


def _black_inside(measures: Measures, duration: float) -> list[tuple[float, float]]:
    """The black stretches, without a fade at the very start or end: that isn't a problem."""
    return [(a, b) for a, b in measures.black if not (a <= 1.0 and b - a <= 1.5)
            and not (b >= duration - 1.0 and b - a <= 1.5)]


# What watch_video measures beside its frames: at most this many seconds of the video, for at most this long.
WATCHED_SECONDS, WATCHED_TIMEOUT = 180.0, 20
# What was measured lately, by the video's key and the stretch, so a closer look doesn't read it again ("": it couldn't).
_MEASURED: dict[tuple[str, float, float], str] = {}


def watched(ffmpeg: Any, path: Path | str, folder: Path, key: str, info: VideoInfo, start: float, end: float) -> str:
    """What the check measures, for a video being watched (``watch_video``): its sudden changes, black and still
    stretches and its loudness, as facts with their times, since frames apart in time show none of them surely. ffmpeg
    alone, no model: a sudden change may be a cut, a flash or a jump, so whoever watches says which. The whole video,
    or, when it's long, the stretch watched; "" when that is long too or can't be measured."""
    from row_bot import video_edits
    from row_bot.video_editing import EditError

    seek = None
    if info.duration > WATCHED_SECONDS:
        start = max(0.0, start - SKIP_AROUND)
        end = min(info.duration, (end if end > 0 else info.duration) + SKIP_AROUND)
        if not 0 < end - start <= WATCHED_SECONDS:
            return ""
        seek = (start, end - start)
    asked = (key, *(seek or (0.0, 0.0)))
    if asked not in _MEASURED:
        try:
            _info, measures = video_edits.measure_file(ffmpeg, path, folder, info=info, seek=seek,
                                                       timeout=WATCHED_TIMEOUT)
            said = _measured(info, measures, seek) if measures.steps else ""
        except (EditError, OSError, ValueError, subprocess.SubprocessError):
            logger.info("A watched video couldn't be measured", exc_info=True)
            said = ""
        while len(_MEASURED) >= 64:
            _MEASURED.pop(next(iter(_MEASURED)))
        _MEASURED[asked] = said
    return _MEASURED[asked]


def _measured(info: VideoInfo, measures: Measures, seek: tuple[float, float] | None) -> str:
    """The measured facts as one line. *seek*: the stretch they're of (its times start at 0 there), None: all of it."""
    begin = seek[0] if seek else 0.0
    changes = [after for _before, after in skips(None, measures, None)]  # The largest first.
    changes += [at for at, score in measures.jumps
                if score >= JUMP_SCORE and all(abs(at - other) > 0.05 for other in changes)]
    facts = []
    if changes:
        at = ", ".join(clock(begin + moment) for moment in sorted(changes[:MAX_SKIPS]))
        facts.append(f"at {at} the picture changes suddenly between two frames that follow each other"
                     if len(changes) <= MAX_SKIPS else "the picture changes suddenly between two frames that follow "
                     f"each other {len(changes)} times, the largest at {at}")
    black = _black_inside(measures, info.duration) if seek is None else measures.black
    if black:
        facts.append("black " + ", ".join(f"{clock(begin + a)}–{clock(begin + b)}" for a, b in black[:5]))
    held = [(a, d) for a, d in measures.frozen if d >= LONG_STILL_SECONDS]
    if held:
        facts.append("nothing moves " + ", ".join(f"{clock(begin + a)} for {d:.0f} s" for a, d in held[:5]))
    sound = _sound(info, measures) if seek is None and measures.loudness is not None else None
    if sound is not None:
        facts.append(sound.line[0].lower() + sound.line[1:].rstrip("."))
    if not changes:
        facts.append("no sudden change measured between frames that follow each other")
    where = f" from {clock(begin)} to {clock(begin + seek[1])}" if seek else " of the file"
    line = f"Measured on every frame{where}, not only those shown here: " + "; ".join(facts) + "."
    if not changes:
        return line + " A small one, or one in a shaking shot, can be missed."
    closer = (f"from {clock(begin + changes[0] - 0.3)} to {clock(begin + changes[0] + 0.3)}" if len(changes) == 1 else
              "the 0.3 seconds on each side of it")
    return (f"{line} That's a cut, a new page, a flash, or something jumping as if frames were missing: watch {closer} "
            "at 10 fps, then say which.")


def checks(info: VideoInfo, measures: Measures, found: list[Finding], *, narrated: bool = False,
           review: list[str] | None = None, target: float | None = None,
           silent: bool | None = None) -> Checks:
    """The check's lines: what needs fixing (with scenes and times), what passed, then what's worth a look. A video
    passes when nothing needs fixing. *target*: the brand kit's loudness its mix aimed at (C6), when it had one. *silent*:
    whether it was asked for without sound (None: a video that can't say)."""
    lines = [f"Length {clock(info.duration)}, {info.width}×{info.height}."]
    sound = _sound(info, measures, target, silent)
    fixes = [sound] if sound is not None else []
    inside = _black_inside(measures, info.duration)
    if inside:
        fixes.append(Finding("Black: " + ", ".join(f"{clock(a)}–{clock(b)}" for a, b in inside[:5])
                             + ". Cut it, or put a picture there."))
    fixes += list(found) + [Finding(line) for line in review or []]
    if narrated and measures.quiet:
        fixes.append(Finding("Quiet: " + ", ".join(f"{clock(a)}–{clock(b)}" for a, b in measures.quiet[:5])
                             + " with no voice. Give those parts a line, or cut them shorter."))
    limit = NARRATED_STILL_SECONDS if narrated and info.has_audio else LONG_STILL_SECONDS
    held = [(a, d) for a, d in measures.frozen if d >= limit]
    if held:
        fixes.append(Finding("Still: " + ", ".join(f"{clock(a)} for {d:.0f} s" for a, d in held[:5])
                             + ": too long to watch. Cut those parts shorter or speed them up."))
    lines += [item.line for item in fixes if item.fix]
    if sound is None:
        lines.append(f"Sound: {measures.loudness:.1f} LUFS, peaks {measures.peak:.1f} dBTP." if measures.peak is not None
                     and measures.peak != float("-inf") else f"Sound: {measures.loudness:.1f} LUFS.")
    if not inside:
        lines.append("Black: none.")
    shorter = [(a, d) for a, d in measures.frozen if d < limit]
    if not held:
        lines.append("Still: " + (", ".join(f"{clock(a)} for {d:.0f} s" for a, d in shorter[:5])
                                  + " (fine if nothing should move there)." if shorter else "none."))
    lines += [item.line for item in fixes if not item.fix]
    passed = not any(item.fix for item in fixes)
    lines.append("Result: passed." if passed else "Result: needs attention before it's done.")
    return Checks(passed, lines)
