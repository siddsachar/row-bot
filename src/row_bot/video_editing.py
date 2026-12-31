"""Building ffmpeg commands for video edits (F3): trim, join, speed, text, zoom, crop, captions, frames;
voice, music and effects laid on the finished timeline, and the checks a video passes before it's done (5.3.1 B).

Everything here is pure: it reads what ffmpeg says about a video (``probe``) and turns the
agent's steps into one ffmpeg command and one filter graph, so a whole picture is one encode to
H.264. The steps apply in order; each step's times are seconds on the video as it is
after the steps before it. A video given sound (a voice, music, effects) is made in two parts (C6): its picture,
with the footage's own sound as it was cut (``PICTURE``), then its sound mixed on that timeline (``Plan.mix``,
``video_sound``) and laid beside the picture, copied as it is (``final_arguments``). Changing only the sound mixes
it again; the picture is used as it was made.

Text never goes into the filter graph. Badges, titles, speed labels and captions are drawn
with Pillow into small transparent pictures that ffmpeg lays over the video at the right
times, so no font or escaping rules of a particular ffmpeg build matter (the Linux builds have
no ``drawtext`` at all), and nothing the model writes can change the graph. Every input file is
opened through ffmpeg's ``file:`` protocol only, with the network protocols refused.
"""

from __future__ import annotations

import bisect
import io
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Literal

Op = Literal["trim", "cut", "tidy", "speed", "text", "zoom", "crop", "captions", "sound", "cover"]
OPS: tuple[str, ...] = ("trim", "cut", "tidy", "speed", "text", "zoom", "crop", "captions", "sound", "cover")
# Steps that change when things happen: what's said (C4) and the words laid moved with them.
RETIMING = frozenset({"trim", "cut", "speed"})
# sound: a voice line or music laid on the finished video, or the video's own sound turned up or down.
ROLES = ("voice", "music", "original")
MAX_SOUNDS = 40
MAX_VOLUME = 4.0
# Pictures in another colour space or range (a phone's full range, an old SD clip's BT.601) turned to the one made.
TO_HD_COLOUR = "out_color_matrix=bt709:out_range=tv"
# Every video made is marked as what it is, HD colour (BT.709) in TV range, so players show its colours as made.
COLOUR_TAGS = ("-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv")
POSITIONS = ("top-left", "top", "top-right", "center", "bottom-left", "bottom", "bottom-right")
STYLES = ("badge", "title", "caption")
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".gif"})

MAX_INPUTS = 10
MAX_STEPS = 24
MAX_CAPTIONS = 500
MAX_TEXT_CHARS = 200
MAX_CAPTION_CHARS = 300
MIN_SPEED, MAX_SPEED = 0.25, 16.0
MAX_FRAMES = 48
# Containers a person's video may be read as: never playlists or other demuxers that open more files.
INPUT_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,flv,gif,ogg,asf"
# A voice line or music: the same, plus plain audio files.
SOUND_FORMATS = INPUT_FORMATS + ",wav,mp3,flac,aac"
# What an edit reads besides the videos and sound files, however many pictures and lines it lays (the process
# runner takes 256 arguments): every picture on one sheet, and a project's voice lines laid into one track.
OVERLAYS = "overlays.png"
NARRATION = "narration.wav"
# A video given sound: its picture with the footage's own sound (the first part), its mixed sound, and the music
# made to fit its cut (``video_edits``).
PICTURE = "picture.mkv"
MIXED = "mix.wav"
SCORE = "score.wav"


class EditError(ValueError):
    """The edit can't be made as asked; the message says why in plain words."""


# ── What ffmpeg says about a video ──────────────────────────────────────────


@dataclass(frozen=True)
class VideoInfo:
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    # A picture (a photo, a screenshot, generated art): no length of its own, shown as long as its scene asks.
    still: bool = False


_DURATION = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")
_VIDEO = re.compile(r"Stream #\S+.*?: Video: (.*)")
_SIZE = re.compile(r"\b(\d{2,5})x(\d{2,5})\b")
_FPS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:fps|tbr)\b")
_ROTATION = re.compile(r"rotation of (-?\d+(?:\.\d+)?) degrees")


def parse_probe(text: str) -> VideoInfo:
    """Read ``ffmpeg -i file``'s description of a video: its length, picture size, frame rate and sound."""
    duration_match = _DURATION.search(text or "")
    video = _VIDEO.search(text or "")
    if not video:
        raise EditError("That file has no video in it.")
    size = _SIZE.search(video.group(1))
    if not size:
        raise EditError("Row-Bot couldn't read that video's picture size.")
    width, height = int(size.group(1)), int(size.group(2))
    rotation = _ROTATION.search(text or "")
    if rotation and round(abs(float(rotation.group(1)))) % 180 == 90:
        width, height = height, width  # ffmpeg turns it upright when it decodes it.
    fps_match = _FPS.search(video.group(1))
    fps = float(fps_match.group(1)) if fps_match else 30.0
    if not duration_match:
        raise EditError("Row-Bot couldn't tell how long that video is.")
    hours, minutes, seconds = duration_match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if duration <= 0:
        raise EditError("That video is empty.")
    has_audio = bool(re.search(r"Stream #\S+.*?: Audio: ", text or ""))
    return VideoInfo(duration=duration, width=width, height=height, fps=max(1.0, min(fps, 120.0)),
                     has_audio=has_audio)


def file_argument(path: Path | str) -> str:
    """An input or output file for ffmpeg, so a name can never be read as another protocol."""
    return f"file:{path}"


def input_arguments(path: Path | str, seek: tuple[float, float] | None = None) -> list[str]:
    """Open a person's video: local files only, as a video container (never a playlist). ``seek``: only (from,
    seconds) of it, found by seeking (``-ss`` before ``-i``, frame-accurate when re-encoding), so a long video is
    never read from its start."""
    window = ["-ss", _seconds_text(seek[0]), "-t", _seconds_text(seek[1])] if seek else []
    return [*window, "-protocol_whitelist", "file", "-format_whitelist", INPUT_FORMATS, "-i", file_argument(path)]


def concat_input_arguments(path: Path | str) -> list[str]:
    """Open a project's drawn scenes (``video_studio.prepare``): the list Row-Bot wrote of its scenes' clips, each a
    Matroska file it drew, read one after another as one video."""
    return ["-protocol_whitelist", "file", "-f", "concat", "-safe", "0", "-format_whitelist", "concat,matroska",
            "-i", file_argument(path)]


def join_arguments(listing: Path | str, output: str) -> list[str]:
    """One ffmpeg run that joins a long recording's parts (V8), each an MP4 Row-Bot wrote, in the order its list
    names them, into one video, copied as they are."""
    return ["-hide_banner", "-nostdin", "-y", "-protocol_whitelist", "file", "-f", "concat", "-safe", "0",
            "-format_whitelist", "concat,mov,mp4,m4a,3gp,3g2,mj2", "-i", file_argument(listing), "-c", "copy",
            "-progress", "pipe:1", "-nostats", file_argument(output)]


def sound_input_arguments(path: Path | str) -> list[str]:
    """Open a voice line or music file: local files only, as an audio or video container."""
    return ["-protocol_whitelist", "file", "-format_whitelist", SOUND_FORMATS, "-i", file_argument(path)]


def cover_input_arguments(item: "InputVideo", seconds: float, fps: float) -> list[str]:
    """Open one b-roll shot (C4), only as long as it shows: a clip from its start, or a picture (made upright as a
    PNG beforehand) repeated at the video's frame rate."""
    if item.info.still:
        return ["-f", "image2", "-loop", "1", "-framerate", _seconds_text(fps), "-t", _seconds_text(seconds),
                "-protocol_whitelist", "file", "-i", file_argument(item.path)]
    return input_arguments(item.path, (0.0, seconds))


# A clip's own speech cleaned (C4), with ffmpeg's own filters: rumble and hiss off, its steady noise taken down 12 dB,
# the room's tail between words lowered gently (a soft gate below -32 dBFS, never a cut), and its level evened out;
# the mix then brings it to the video's loudness. On a tone in steady noise it lifts the gap from 17 dB to about 27.
VOICE_CLEANUP = ("highpass=f=80,lowpass=f=12000,afftdn=nr=12:nf=-40,"
                 "agate=threshold=0.025:ratio=2:range=0.3:attack=5:release=200,"
                 "acompressor=threshold=0.1:ratio=3:attack=10:release=250:makeup=2")


def probe_command(path: Path | str) -> list[str]:
    return ["-hide_banner", "-nostdin", *input_arguments(path)]


# ── Steps ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Step:
    op: str
    start: float | None = None
    end: float | None = None
    factor: float | None = None
    label: bool = True
    text: str = ""
    position: str = ""
    style: str = ""
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None
    # sound: the file (as the agent named it), its role, its loudness and whether music ducks under voices.
    source: str = ""
    role: str = ""
    volume: float | None = None
    duck: bool = True
    # scenes (a video project's, 5.3.1 B3; never the agent's own step): the pieces, in order, and the shape
    # the video is reframed to ("16:9", "1:1", "9:16", "4:5"; "" keeps the first input's).
    scenes: list["SceneCut"] = field(default_factory=list)
    aspect: str = ""
    # scenes: the brand kit's look (cards, badges, captions, intro, outro, logo); text: a card's fill colour
    # and whether it's drawn without its box (a bold caption, or a title on a coloured card).
    look: "Look | None" = None
    fill: tuple[int, int, int, int] | None = None
    plain: bool = False
    # scenes: the video's own finish (its grade, grain, letterbox and transitions), with or without the brand kit.
    finish: "Finish | None" = None
    # scenes: one narration said over the whole video, its words in time on the video (C7), captioned instead of
    # each scene's line.
    words: tuple[tuple[float, float, str], ...] = ()
    # cut (C4): the parts taken out, seconds on the video as it is then (its start and end when the agent gave
    # them; the pauses and fillers a tidy found). sound with role original: the footage's speech cleaned.
    ranges: tuple[tuple[float, float], ...] = ()
    clean: bool = False


@dataclass(frozen=True)
class SceneCut:
    """One scene of a video project: a piece of an input, its speed, a zoom, a card, its line and voice."""

    # None: a title card, its card on the brand's colour for end - start seconds (no video needed).
    input: int | None
    start: float = 0.0
    end: float | None = None
    speed: float = 1.0
    zoom: tuple[float, float, float, float] | None = None
    card: str = ""
    line: str = ""
    voice: str = ""
    # Where the action is when there's no zoom (the recording's pointer, 0–1 across): a picture of another shape is
    # cropped to fill around it, so what's being used stays in frame.
    focus: tuple[float, float] | None = None
    # True: its whole picture inset on the brand colour; False: filling the frame; None: the brand kit's framing.
    fit: bool | None = None
    # How long its voice line lasts: the scene is made at least that long (``fit_to_lines``).
    voice_seconds: float = 0.0
    # Stretches of its recording (seconds on the input) where nothing was clicked, typed or scrolled.
    waits: tuple[tuple[float, float], ...] = ()
    # Its shot (``video_studio.SHOTS``: wide, medium, close, pan or push), or "" for the camera below.
    shot: str = ""
    # Its camera, from what was done while it was recorded (``video_studio.camera``): keys of (seconds from the
    # scene's start, middle x, middle y, zoom).
    camera: tuple[tuple[float, float, float, float], ...] = ()
    # What its recording logged being done in it (``recordings.Recording.actions``): the studio pass rings or
    # spotlights it (C9, ``video_screen.marks``).
    actions: tuple[tuple[Any, ...], ...] = ()
    # Its sound effects and ambience (``video_sound.EFFECTS``, or sound files by name), and its music cue: music
    # made to fit the cut changes section where the cue does.
    effects: tuple[str, ...] = ()
    cue: str = ""
    # Its colour matched to the video's other footage (C5): a clip, an AI shot or a picture takes part, never a
    # screen recording (``matched``); ``tone`` is the match the studio pass found, each channel's gain then offset.
    matched: bool = False
    tone: tuple[float, ...] = ()
    # Its caption's words in time (C7): (from, until, word), seconds from the scene's start on the video, as its voice
    # says its line, or as its own footage's speech says them; () shows its line by the share of its letters.
    words: tuple[tuple[float, float, str], ...] = ()
    # The parts of its footage it keeps, in order (C4: its pauses and fillers cut), seconds on its input; () all of
    # start to end. And its b-roll (C4): (a clip or picture by name, from, until), seconds from the scene's start on
    # the video, shown over its picture while its own sound goes on.
    keeps: tuple[tuple[float, float], ...] = ()
    covers: tuple[tuple[str, float, float], ...] = ()
    # Its title and captions sit at the top of the frame, off the live UI the studio pass found at its bottom (V15).
    high: bool = False


CARD_SECONDS = 3.0
BOOKEND_SECONDS = 2.0
# A scene's title over its picture: in a moment after the scene starts, for this long, sliding in and out.
TITLE_DELAY, TITLE_SECONDS, SLIDE_IN, SLIDE_OUT = 0.3, 3.5, 0.45, 0.35
# A caption shows one phrase of the line at a time, at most this many characters.
PHRASE_CHARACTERS = 64
# What makes a video a slide show: cards past this share of a video that has footage, or one card held this long.
CARD_SHARE, LONG_CARD_SECONDS = 0.25, 6.0
# A recorded stretch where nothing is done, this long on the video after the scene's line is said, is a wait a
# viewer sits through ("Thinking… 26s").
WAIT_SECONDS = 8.0
# A scene runs on this long after its voice line ends: a breath between lines, and never one over the next.
LINE_PAD = 0.6


def fit_to_lines(scenes: list[SceneCut], lengths: list[float]) -> list[tuple[SceneCut, float]]:
    """Each scene made long enough for its voice line and a breath after it, so no line runs into the next: a card
    grows; a fast-forward slows, never below normal speed; footage runs on into its recording where no other scene
    uses it; and what's still short holds its last frame. Each scene with the seconds of that hold."""
    fitted: list[tuple[SceneCut, float]] = []
    for index, scene in enumerate(scenes):
        needed = scene.voice_seconds + LINE_PAD if scene.voice and scene.voice_seconds > 0 else 0.0
        if scene.input is None:
            if needed and scene.end is not None and scene.end - scene.start < needed:
                scene = replace(scene, end=round(scene.start + needed, 3))
            fitted.append((scene, 0.0))
            continue
        if not needed or not 0 <= scene.input < len(lengths):  # (``scenes`` says what's wrong with a bad one.)
            fitted.append((scene, 0.0))
            continue
        length = lengths[scene.input]
        start = min(max(0.0, scene.start), length)
        end = length if scene.end is None else min(scene.end, length)
        if end - start < 0.05 or (end - start) / scene.speed >= needed:
            fitted.append((scene, 0.0))
            continue
        speed = max(1.0, math.floor((end - start) / needed * 10) / 10) if scene.speed > 1 else scene.speed
        if (end - start) / speed < needed:
            later = [other.start for number, other in enumerate(scenes)
                     if number != index and other.input == scene.input and other.start >= end - 0.01]
            end += max(0.0, min(min([length, *later]) - end, needed * speed - (end - start)))
        hold = max(0.0, needed - (end - start) / speed)
        fitted.append((replace(scene, start=start, end=round(end, 3), speed=speed), round(hold, 3)))
    return fitted


# A scene cut on the beat lasts at least this long: never a flash.
SHORTEST_ON_BEAT = 0.5


def on_the_beat(scenes: list[SceneCut], lengths: list[float], stills: list[bool], beats: list[float], *,
                offset: float = 0.0, overlap: float = 0.0) -> list[SceneCut]:
    """A montage's cuts on the music's beat (C6): each scene ends on the beat nearest where it would end, never
    shorter than its line and a breath (or ``SHORTEST_ON_BEAT``), and footage never past its video's end. A card or
    a picture takes any length; *offset* is where the first scene starts on the video (after an intro). With
    crossfades (*overlap*, C5) each scene runs on that much more, so the next starts fading in on the beat."""
    from bisect import bisect_left

    if not beats:
        return list(scenes)
    at, cut = offset, []
    for scene in scenes:
        footage = scene.input is not None and 0 <= scene.input < len(lengths) and not stills[scene.input]
        speed = scene.speed or 1.0
        if footage:
            length = lengths[scene.input]
            start = min(max(0.0, scene.start), length)
            natural = ((length if scene.end is None else min(scene.end, length)) - start) / speed
            longest = (length - start) / speed
        else:
            start = scene.start
            natural = (scene.end - scene.start) if scene.end is not None else (
                scene.voice_seconds + LINE_PAD if scene.voice_seconds else 3.5)
            longest = float("inf")
        needed = scene.voice_seconds + LINE_PAD if scene.voice and scene.voice_seconds > 0 else 0.0
        shortest = max(SHORTEST_ON_BEAT, needed)
        first = bisect_left(beats, at + shortest - 1e-6)
        fits = [beat for beat in beats[max(0, first):] if beat <= at + longest - overlap + 1e-6]
        if natural < 0.05 or not fits:
            cut.append(scene)
            at += max(natural - overlap, 0.0)
            continue
        ends = min(fits, key=lambda beat: (abs(beat - (at + natural - overlap)), beat))
        seconds = ends - at + overlap
        cut.append(replace(scene, start=round(start, 3), end=round(start + seconds * (speed if footage else 1.0), 3)))
        at = ends
    return cut


@dataclass(frozen=True)
class Look:
    """The brand kit as the renderer uses it (5.3.1 B3)."""

    colour: tuple[int, int, int] = (31, 41, 55)
    # How lines show under their scenes: "box" (a dark box), "clean" (a soft shadow), "bold" (large, outlined),
    # "title" (centred) or "word" (a short's few big words, the one being said lit, C7).
    captions: str = "box"
    logo: bytes | None = None
    logo_corner: str = "top-left"
    intro: str = ""
    outro: str = ""
    # How footage sits in a 16:9 video: "full" (filling the frame, the default) or "framed" (inset on the backdrop,
    # rounded, shadowed); and whether the camera follows what was done ("follow": zooms in and rings it), stays wide
    # and spotlights it ("spotlight", C9) or stays still ("still").
    framing: str = "full"
    camera: str = "follow"
    # The typeface of every word (``FONTS``) and how titles, lower thirds and the end card look (``TITLE_STYLES``).
    font: str = "sans"
    titles: str = "studio"


# A video's grade (C5), each a few of ffmpeg's own colour filters on the footage (never the cards): warm, the
# teal and orange of film, more colour, or none.
GRADES = ("natural", "warm", "cinematic", "vivid", "bw")
TRANSITIONS = ("cut", "crossfade")
# A crossfade between two scenes lasts this long (the next starts this much before the last ends), at most a third
# of the shorter one.
CROSSFADE = 0.5
LETTERBOX = 2.39


@dataclass(frozen=True)
class Finish:
    """A video's finish (C5): its grade, film grain, a 2.39 letterbox (wide videos) and how its scenes change."""

    grade: str = "natural"
    grain: bool = False
    letterbox: bool = False
    transition: str = "cut"


# Rec. 709's share of each channel in what the eye sees as light: a picture's saturation turns around it.
_LUMA = (0.2126, 0.7152, 0.0722)
# Each grade: (split toning for colorbalance, saturation, a contrast curve for curves' master).
_GRADE_FILTERS: dict[str, tuple[str, float, str]] = {
    "natural": ("", 1.0, ""),
    "warm": ("rs=0.03:bs=-0.04:rm=0.06:gm=0.01:bm=-0.06:rh=0.05:bh=-0.05", 1.06, ""),
    "cinematic": ("rs=-0.08:gs=0.01:bs=0.08:rh=0.06:gh=0.01:bh=-0.05", 0.9,
                  "0/0.02 0.25/0.21 0.5/0.5 0.75/0.8 1/0.97"),
    "vivid": ("", 1.3, "0/0 0.25/0.22 0.75/0.79 1/1"),
    "bw": ("", 0.0, "0/0 0.25/0.2 0.75/0.82 1/1"),
}


def _saturation(amount: float) -> str:
    """colorchannelmixer's matrix that turns a picture's saturation by *amount* (0 grey, 1 as it is)."""
    rows = []
    for out, prefix in enumerate("rgb"):
        rows += [f"{prefix}{channel}={weight * (1 - amount) + (amount if index == out else 0):.4f}"
                 for index, (channel, weight) in enumerate(zip("rgb", _LUMA))]
    return ":".join(rows)


def look_filters(grade: str, tone: tuple[float, ...] = ()) -> str:
    """The filters that match a scene's colour (``tone``: each channel's gain, then its offset in 0-255) and grade
    it, in RGB from the video's BT.709 and back; "" when they'd change nothing."""
    toning, saturation, curve = _GRADE_FILTERS.get(grade, _GRADE_FILTERS["natural"])
    chain: list[str] = []
    if tone:
        gains, offsets = tone[:3], tone[3:6]
        chain.append("lutrgb=" + ":".join(f"{channel}='clip(val*{gain:.4f}{offset:+.2f},0,255)'"
                                           for channel, gain, offset in zip("rgb", gains, offsets)))
    if toning:
        chain.append(f"colorbalance={toning}")
    if saturation != 1.0:
        chain.append(f"colorchannelmixer={_saturation(saturation)}")
    if curve:
        chain.append(f"curves=all='{curve}'")
    if not chain:
        return ""
    return ",".join(["scale=in_color_matrix=bt709:in_range=tv", "format=gbrp", *chain,
                     f"scale={TO_HD_COLOUR}", "format=yuv420p"])


# Film grain: moving noise in the light, not the colour, gently.
GRAIN = "noise=c0s=7:c0f=t"


def letterbox_filters(width: int, height: int) -> str:
    """Black bars above and below a wide picture so what shows is 2.39 to 1; "" for one that isn't wide."""
    if width / max(1, height) < 1.2:
        return ""
    bar = _even((height - width / LETTERBOX) / 2) if height > width / LETTERBOX + 4 else 0
    if not bar:
        return ""
    return (f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,"
            f"drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")


ASPECTS = {"16:9": 16 / 9, "1:1": 1.0, "9:16": 9 / 16, "4:5": 4 / 5}
# Room kept clear of text at each edge of a tall or square video (left, top, right, bottom; fractions of the
# frame): a phone app lays its own buttons, name and caption over a short (9:16), and a feed rounds or crops a square
# or a portrait post (4:5, C10).
SAFE_AREAS = {"9:16": (0.06, 0.10, 0.06, 0.20), "1:1": (0.04, 0.04, 0.04, 0.04), "4:5": (0.05, 0.05, 0.05, 0.08)}
# A video of title cards only has no picture to take its size from.
CARD_SIZES = {"16:9": (1920, 1080), "1:1": (1080, 1080), "9:16": (1080, 1920), "4:5": (1080, 1350)}


def _number(value: Any, name: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise EditError(f"{name} must be a number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EditError(f"{name} must be a number.") from None
    if not math.isfinite(number):
        raise EditError(f"{name} must be a number.")
    return number


def _clean_text(value: Any, limit: int) -> str:
    text = "".join(character if character == "\n" or ord(character) >= 32 else " " for character in str(value or ""))
    text = "\n".join(" ".join(line.split()) for line in text.strip().splitlines())
    return text[:limit]


def parse_steps(raw: Iterable[Any] | None) -> list[Step]:
    """The agent's steps, checked: each names a known operation with sensible values."""
    steps: list[Step] = []
    for index, item in enumerate(list(raw or []), start=1):
        if hasattr(item, "model_dump"):
            item = item.model_dump()
        if not isinstance(item, dict):
            raise EditError(f"Step {index} isn't an operation.")
        op = str(item.get("op") or "").strip().casefold()
        if op not in OPS:
            raise EditError(f"Step {index}: {op or 'nothing'} isn't an operation; use one of {', '.join(OPS)}.")
        start = _number(item.get("start"), f"Step {index}'s start")
        end = _number(item.get("end"), f"Step {index}'s end")
        if start is not None and start < 0:
            raise EditError(f"Step {index}: start can't be before 0 seconds.")
        if start is not None and end is not None and end <= start:
            raise EditError(f"Step {index}: end must be after start.")
        factor = _number(item.get("factor"), f"Step {index}'s factor")
        given = item.get("region")
        if given is not None and (not isinstance(given, (list, tuple)) or len(given) != 4):
            raise EditError(f"Step {index}: region is [x, y, width, height], as fractions of the picture (0 to 1).")
        values = dict(zip(("x", "y", "width", "height"), given)) if given is not None else item
        region = {name: _number(values.get(name), f"Step {index}'s {name}") for name in ("x", "y", "width", "height")}
        position = str(item.get("position") or "").strip().casefold()
        style = str(item.get("style") or "").strip().casefold()
        if position and position not in POSITIONS:
            raise EditError(f"Step {index}: position must be one of {', '.join(POSITIONS)}.")
        if style and style not in STYLES:
            raise EditError(f"Step {index}: style must be one of {', '.join(STYLES)}.")
        text = _clean_text(item.get("text"), 200_000 if op == "captions" else MAX_TEXT_CHARS)
        if op == "speed":
            if factor is None or not MIN_SPEED <= factor <= MAX_SPEED or factor == 1:
                raise EditError(f"Step {index}: speed needs a factor from {MIN_SPEED:g} to {MAX_SPEED:g} "
                                "(2 is twice as fast, 0.5 half speed).")
        if op == "text" and not text:
            raise EditError(f"Step {index}: text needs the words to show.")
        if op == "captions" and not text:
            raise EditError(f"Step {index}: captions need the captions as SRT text.")
        if op in {"zoom", "crop"}:
            if any(region[name] is None for name in ("x", "y", "width", "height")):
                raise EditError(f"Step {index}: {op} needs a region: [x, y, width, height], as fractions of the "
                                "picture (0 to 1).")
            x, y, width, height = (region["x"], region["y"], region["width"], region["height"])
            if not (0 <= x < 1 and 0 <= y < 1 and 0 < width <= 1 and 0 < height <= 1):  # type: ignore[operator]
                raise EditError(f"Step {index}: a region's x, y, width and height are fractions of the picture, "
                                "from 0 to 1.")
            if op == "crop" and (start is not None or end is not None):
                raise EditError(f"Step {index}: crop applies to the whole video; use zoom for part of it.")
        if op == "cut" and not text and (start is None or end is None):
            raise EditError(f"Step {index}: cut needs the part to take out: its start and end, or its words (text).")
        label = item.get("label")
        sound: dict[str, Any] = {}
        if op == "cover":
            source = _clean_text(item.get("source"), 300)
            if not source:
                raise EditError(f"Step {index}: cover needs its source: a clip or picture by name.")
            if not text and (start is None or end is None):
                raise EditError(f"Step {index}: cover needs when: its start and end, or the words it shows over "
                                "(text).")
            sound = {"source": source}
        if op == "sound":
            role = str(item.get("role") or "voice").strip().casefold()
            if role not in ROLES:
                raise EditError(f"Step {index}: a sound's role is voice, music or original (the video's own sound).")
            source = _clean_text(item.get("source"), 300)
            if role != "original" and not source:
                raise EditError(f"Step {index}: sound needs its source: a voice or music file by name.")
            volume = _number(item.get("volume"), f"Step {index}'s volume")
            if volume is not None and not 0 <= volume <= MAX_VOLUME:
                raise EditError(f"Step {index}: volume is from 0 (silent) to {MAX_VOLUME:g} (1 keeps it as it is).")
            duck = item.get("duck")
            clean = bool(item.get("clean"))
            if clean and role != "original":
                raise EditError(f"Step {index}: clean is for the video's own sound (role original).")
            sound = {"source": source if role != "original" else "", "role": role, "volume": volume,
                     "duck": True if duck is None else bool(duck), "clean": clean}
        steps.append(Step(op=op, start=start, end=end, factor=factor, label=True if label is None else bool(label),
                          text=text, position=position, style=style, **region, **sound))
    if len([step for step in steps if step.op != "sound"]) > MAX_STEPS:
        raise EditError(f"At most {MAX_STEPS} steps fit in one edit.")
    if len([step for step in steps if step.op == "cover"]) > MAX_COVERS:
        raise EditError(f"At most {MAX_COVERS} b-roll shots fit in one edit.")
    if len([step for step in steps if step.op == "sound"]) > MAX_SOUNDS:
        raise EditError(f"At most {MAX_SOUNDS} sounds fit in one edit: join voice lines into fewer files.")
    return steps


def sound_sources(steps: list[Step]) -> list[str]:
    """The sound files an edit lays, each once, in the order the steps name them."""
    from row_bot.video_sound import EFFECTS

    names = [step.source for step in steps if step.op == "sound" and step.source]
    for step in steps:
        for scene in step.scenes if step.op == "scenes" else []:
            names += [scene.voice] if scene.voice else []
            names += [name for name in scene.effects if name not in EFFECTS]
    return list(dict.fromkeys(names))


def speed_words(factor: float) -> str:
    """``2×``, ``0.5×``, ``1.5×``: a speed as the label on the video shows it."""
    return f"{factor:g}×"


def describe(steps: list[Step], inputs: int = 1) -> str:
    """What an edit does, in a few plain words: "Joined 3 videos, trimmed, sped up 2× and captioned"."""
    words: list[str] = []
    if inputs > 1:
        words.append(f"joined {inputs} videos")
    for step in steps:
        word = {
            "trim": "trimmed",
            "cut": "cut a part out",
            "tidy": "cut the pauses and fillers",
            "cover": "added b-roll",
            "speed": f"sped up {speed_words(step.factor or 1)}" if (step.factor or 1) > 1
            else f"slowed to {speed_words(step.factor or 1)}",
            "text": "added a badge" if (step.style or "badge") == "badge" else "added a title"
            if step.style == "title" else "added a caption",
            "zoom": "zoomed in",
            "crop": "cropped",
            "captions": "captioned",
            "sound": {"voice": "added a voice", "music": "added music"}.get(
                step.role, "cleaned the voice" if step.clean else "set the sound level"),
            "scenes": f"cut {len(step.scenes)} scene{'s' if len(step.scenes) != 1 else ''}",
        }[step.op]
        if word not in words:
            words.append(word)
    if not words:
        return "Converted to MP4"
    text = words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
    return text[0].upper() + text[1:]


# ── Captions (SRT) ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


_CUE_TIME = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})")
_TAGS = re.compile(r"<[^>]{0,40}>|\{\\[^}]{0,40}\}")


def _seconds(hours: str | None, minutes: str, seconds: str, millis: str) -> float:
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + int(millis.ljust(3, "0")) / 1000


def parse_srt(text: str) -> list[Cue]:
    """Captions from SRT (WebVTT-style times read too); styling tags are dropped."""
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()):
        lines = [line for line in block.split("\n") if line.strip()]
        for index, line in enumerate(lines):
            match = _CUE_TIME.search(line)
            if not match:
                continue
            groups = match.groups()
            start, end = _seconds(*groups[:4]), _seconds(*groups[4:])
            words = _clean_text(_TAGS.sub("", "\n".join(lines[index + 1:])), MAX_CAPTION_CHARS)
            if end > start and words:
                cues.append(Cue(start=start, end=end, text=words))
            break
    if not cues:
        raise EditError("No captions were found: write them as SRT, for example\n"
                        "1\n00:00:01,000 --> 00:00:04,000\nHello")
    if len(cues) > MAX_CAPTIONS:
        raise EditError(f"At most {MAX_CAPTIONS} captions fit in one edit.")
    return sorted(cues, key=lambda cue: cue.start)


# ── Drawing text ────────────────────────────────────────────────────────────

_FONTS = (
    "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)
_FONT_CACHE: dict[tuple[str, int], Any] = {}
# The brand kit's typefaces (C5): the system's bold sans, else one of the fonts Row-Bot ships (``static/fonts``), the
# same on every computer: a geometric sans, a serif for films, a tall condensed one for shorts and thumbnails.
FONTS: dict[str, str] = {"sans": "", "modern": "montserrat/montserrat-700.woff2",
                         "serif": "playfair-display/playfair-display-700.woff2", "display": "anton/anton-400.woff2"}
# How titles, lower thirds and the end card look: a card on the brand's colour (studio), white words over the picture
# and title cards on black (minimal), or large words on solid colour (bold).
TITLE_STYLES = ("studio", "minimal", "bold")


def font(size: int, family: str = "sans") -> Any:
    """A bold font of this size in one of the brand kit's typefaces (``FONTS``): the system's sans, else Pillow's
    own."""
    from PIL import ImageFont

    size = max(8, int(size))
    family = family if family in FONTS else "sans"
    if (family, size) not in _FONT_CACHE:
        chosen = None
        if FONTS[family]:
            from row_bot.runtime_paths import static_dir

            try:
                chosen = ImageFont.truetype(str(static_dir() / "fonts" / FONTS[family]), size)
            except OSError:
                chosen = None
            try:  # A variable font (one file, every weight) starts at its lightest: drawn bold.
                if chosen is not None:
                    chosen.set_variation_by_axes([700])
            except (OSError, ValueError):
                pass
        for candidate in () if chosen else _FONTS:
            try:
                if Path(candidate).is_file():
                    chosen = ImageFont.truetype(candidate, size)
                    break
            except OSError:
                continue
        _FONT_CACHE[family, size] = chosen or ImageFont.load_default(size=size)
    return _FONT_CACHE[family, size]


def _wrap(draw: Any, text: str, typeface: Any, max_width: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split(" "):
            trial = f"{current} {word}".strip()
            if not current or draw.textlength(trial, font=typeface) <= max_width:
                current = trial
            else:
                lines.append(current)
                current = word
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1].rstrip(" .,;:")
        while " " in last and draw.textlength(last + "…", font=typeface) > max_width:
            last = last.rsplit(" ", 1)[0].rstrip(" .,;:")  # Its "…" fits on the line too.
        lines[-1] = last + "…"
    return [line for line in lines if line]


@dataclass(frozen=True)
class Overlay:
    """A transparent picture laid over the video, where and when."""

    png: bytes
    width: int
    height: int
    x: int
    y: int
    start: float | None = None
    end: float | None = None
    # The soft shadow around a picture's visible part, in pixels on each side (a lower third's).
    inset: int = 0


_STYLE_SIZES = {"badge": 0.05, "title": 0.08}
# A caption's letters (C7), by its style: a share of the frame's height, as subtitles are sized (49 px at 1080p,
# 86 px on a phone's 1920), and never wider than a share of its width, so a phrase still fits across a tall frame.
CAPTION_SIZES = {"box": (0.045, 0.075), "clean": (0.045, 0.075), "bold": (0.05, 0.083), "title": (0.07, 0.1)}
# A caption wraps onto at most this many lines.
CAPTION_LINES = 2


def caption_size(style: str, frame_width: int, frame_height: int) -> int:
    """How tall a caption's letters are in this caption style (``CAPTION_SIZES``), in pixels."""
    height, width = CAPTION_SIZES.get(style, CAPTION_SIZES["box"])
    return max(12, round(min(frame_height * height, frame_width * width)))


def _letter_size(style: str, plain: bool, frame_width: int, frame_height: int) -> int:
    if style == "caption":
        return caption_size("bold" if plain else "box", frame_width, frame_height)
    # Sized as on a 16:9 picture of this width, so a square or tall cut fits the same words on a line.
    reference = min(frame_height, frame_width * 9 / 16)
    return max(12, round(reference * _STYLE_SIZES[style]))


def phrase_limit(captions: str, frame_width: int, frame_height: int, family: str = "sans") -> int:
    """The characters of a phrase that fit on one line in a caption look, measured in the typeface this computer
    draws with (they differ in width): fewer, the larger its letters."""
    from PIL import Image, ImageDraw

    size = caption_size(captions, frame_width, frame_height)
    sample = "Row-Bot opens the shop's orders and drafts a note to each customer."
    each = ImageDraw.Draw(Image.new("RGBA", (1, 1))).textlength(sample, font=font(size, family)) / len(sample)
    # Within its box's room (``render_text``), a tenth to spare: a phrase of wide letters still fits.
    return max(16, min(PHRASE_CHARACTERS, int((frame_width * 0.86 - 1.4 * size) * 0.9 / each)))


def render_text(text: str, style: str, frame_width: int, frame_height: int, *,
                fill: tuple[int, int, int, int] | None = None, plain: bool = False,
                shadow: bool = False, family: str = "sans", scale: float = 1.0,
                size: int | None = None) -> tuple[bytes, int, int]:
    """Draw text as a picture: a rounded dark badge, a large title, or a caption box; in a brand's colour
    (``fill``), or ``plain``: no box, the letters outlined so they read on any picture, or with a soft
    ``shadow`` instead (a title card's own backdrop); in a typeface of ``FONTS``, *scale* times its style's size
    (or *size* pixels). A caption wraps onto at most ``CAPTION_LINES``."""
    from PIL import Image, ImageDraw, ImageFilter

    style = style or "badge"
    size = size or max(12, round(_letter_size(style, plain, frame_width, frame_height) * scale))
    typeface = font(size, family)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    pad_x, pad_y = round(size * 0.7), round(size * 0.42)
    max_width = int(frame_width * (0.86 if style != "badge" else 0.6))
    if style == "caption":  # The whole box within 86% of the width: inside a tall frame's safe area.
        max_width -= 2 * pad_x
    most = {"badge": 2, "caption": CAPTION_LINES}.get(style, 3)
    lines = _wrap(probe, text, typeface, max_width, most) or [" "]
    line_height = round(size * 1.22)
    text_width = max(math.ceil(probe.textlength(line, font=typeface)) for line in lines)
    width = min(frame_width, text_width + 2 * pad_x)
    height = min(frame_height, line_height * len(lines) + 2 * pad_y)
    picture = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    radius = height // 2 if style == "badge" and len(lines) == 1 else round(size * 0.45)
    if not plain:
        box = fill or ((17, 24, 39, 214) if style != "caption" else (0, 0, 0, 178))
        draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=box)
    outline = max(2, round(size * 0.08)) if plain and not shadow else 0
    places = []
    for index, line in enumerate(lines):
        line_width = probe.textlength(line, font=typeface)
        places.append(((width - line_width) / 2, pad_y + index * line_height + (line_height - size) / 2 - size * 0.1))
    if shadow:
        soft = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        shade = ImageDraw.Draw(soft)
        for line, (left, top) in zip(lines, places, strict=True):
            shade.text((left, top + size * 0.06), line, font=typeface, fill=(0, 0, 0, 150))
        picture.alpha_composite(soft.filter(ImageFilter.GaussianBlur(max(2, size * 0.1))))
    for line, (left, top) in zip(lines, places, strict=True):
        draw.text((left, top), line, font=typeface, fill=(255, 255, 255, 255), stroke_width=outline,
                  stroke_fill=(0, 0, 0, 230))
    output = io.BytesIO()
    picture.save(output, format="PNG", optimize=True)
    return output.getvalue(), width, height


def card_backdrop(colour: tuple[int, int, int], width: int, height: int) -> bytes:
    """A title card's backdrop: its colour lit softly from the top left, darker towards the edges, so a card
    reads as a designed slide rather than a flat fill."""
    from PIL import Image

    small_width, small_height = 64, 36
    picture = Image.new("RGB", (small_width, small_height))
    pixels = picture.load()
    for y in range(small_height):
        for x in range(small_width):
            across = 0.55 * x / (small_width - 1) + 0.45 * y / (small_height - 1)
            edge = math.hypot(x / (small_width - 1) - 0.5, y / (small_height - 1) - 0.5) / math.hypot(0.5, 0.5)
            light = 1.18 - 0.36 * across - 0.14 * edge * edge
            pixels[x, y] = tuple(max(0, min(255, round(value * light + 10 * (1 - across)))) for value in colour)
    output = io.BytesIO()
    picture.resize((width, height), Image.Resampling.BICUBIC).save(output, format="PNG", optimize=True)
    return output.getvalue()


def lower_third(text: str, colour: tuple[int, int, int], frame_width: int, frame_height: int, *,
                style: str = "studio", family: str = "sans", high: bool = False) -> Overlay:
    """A scene's title over its picture, in the lower left, as the brand kit's title style has it (``TITLE_STYLES``):
    white words on a card of the brand's colour lit from the left, with a light edge (studio); white words with a
    soft shadow over a short rule of its colour (minimal); or larger words on its solid colour (bold)."""
    from PIL import Image, ImageDraw, ImageFilter

    # Sized by the frame's shorter side: as large on a tall phone video as on a wide one, and wider there.
    size = max(12, round(min(frame_width, frame_height) * 0.045 * {"bold": 1.2, "minimal": 1.15}.get(style, 1.0)))
    typeface = font(size, family)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lines = _wrap(probe, text, typeface, int(frame_width * (0.42 if frame_width > frame_height else 0.8)), 2) or [" "]
    pad_x, pad_y, line_height = round(size * 0.9), round(size * 0.6), round(size * 1.25)
    edge = max(3, round(size * 0.16)) if style == "studio" else 0
    width = edge + 2 * pad_x + max(math.ceil(probe.textlength(line, font=typeface)) for line in lines)
    height = line_height * len(lines) + 2 * pad_y
    blur = round(size * 0.5)
    picture = Image.new("RGBA", (width + 2 * blur, height + 2 * blur), (0, 0, 0, 0))
    radius = round(size * 0.35) if style == "studio" else round(size * 0.12)
    if style == "minimal":  # The words' own soft shadow, and the brand's colour as a short rule under them.
        soft = Image.new("RGBA", picture.size, (0, 0, 0, 0))
        shade = ImageDraw.Draw(soft)
        for index, line in enumerate(lines):
            shade.text((blur + pad_x, blur + pad_y + index * line_height + (line_height - size) / 2),
                       line, font=typeface, fill=(0, 0, 0, 170))
        picture.alpha_composite(soft.filter(ImageFilter.GaussianBlur(max(2, size * 0.12))))
        rule = max(3, round(size * 0.12))
        ImageDraw.Draw(picture).rectangle((blur + pad_x, blur + height - rule, blur + pad_x + round(size * 2.4),
                                           blur + height), fill=(*colour, 255))
    else:
        shadow = Image.new("L", picture.size, 0)
        ImageDraw.Draw(shadow).rounded_rectangle((blur, blur + blur // 3, blur + width, blur + blur // 3 + height),
                                                 radius=radius, fill=110)
        picture.putalpha(shadow.filter(ImageFilter.GaussianBlur(blur / 2)))
        if style == "bold":
            card = Image.new("RGBA", (width, height), (*colour, 255))
        else:
            light = tuple(min(255, round(value * 1.25 + 24)) for value in colour)
            across = Image.linear_gradient("L").rotate(90).resize((width, height))
            card = Image.composite(Image.new("RGBA", (width, height), (*colour, 240)),
                                   Image.new("RGBA", (width, height), (*light, 240)), across)
            ImageDraw.Draw(card).rectangle((0, 0, edge - 1, height), fill=(255, 255, 255, 235))
        shape = Image.new("L", (width, height), 0)
        ImageDraw.Draw(shape).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
        picture.paste(card, (blur, blur), shape)
    draw = ImageDraw.Draw(picture)
    for index, line in enumerate(lines):
        draw.text((blur + edge + pad_x, blur + pad_y + index * line_height + (line_height - size) / 2 - size * 0.1),
                  line, font=typeface, fill=(255, 255, 255, 255))
    output = io.BytesIO()
    picture.save(output, format="PNG", optimize=True)
    x, y = place("top-left" if high else "lower-left", width, height, frame_width, frame_height)
    return Overlay(output.getvalue(), picture.width, picture.height, max(0, x - blur), max(0, y - blur),
                   inset=blur)


def phrases(line: str, limit: int = PHRASE_CHARACTERS) -> list[str]:
    """A line in the phrases a caption shows one at a time: split where it pauses (a full stop, a comma), and
    between words where a phrase would still be too long."""
    parts = [part.strip() for part in re.split(r"(?<=[.!?;:,])\s+", " ".join(str(line or "").split())) if part.strip()]
    shown: list[str] = []
    for part in parts:
        words = part.split(" ")
        current = ""
        for word in words:
            trial = f"{current} {word}".strip()
            if current and len(trial) > limit:
                shown.append(current)
                current = word
            else:
                current = trial
        if current:
            if shown and len(shown[-1]) + len(current) + 1 <= limit // 2 and not shown[-1].endswith((".", "!", "?")):
                shown[-1] = f"{shown[-1]} {current}"
            else:
                shown.append(current)
    # A caption ends at a pause, not on its comma or semicolon ("Search for your mountain;", U27).
    return [phrase.rstrip(",;:") or phrase for phrase in shown]


# ── Words in time (C7) ──────────────────────────────────────────────────────

Word = tuple[float, float, str]
# A short's big captions: at most this many words on screen at once, and this many letters.
WORDS_AT_ONCE, WORD_PAGE_CHARACTERS = 3, 18
# A caption stays this long after its last word is said, unless the next one starts first.
CAPTION_HOLD = 0.4
# The word being said, in a short's big captions.
ACTIVE_WORD = (255, 214, 10)


def _token(word: str) -> str:
    return "".join(character for character in word.casefold() if character.isalnum())


def estimated_words(line: str, seconds: float) -> tuple[Word, ...]:
    """A line's words spread over the seconds it's said in, each by its letters: when no speech model is here to
    hear them."""
    words = str(line or "").split()
    if not words or seconds <= 0:
        return ()
    weights = [len(word) + 1 for word in words]
    at, timed = 0.0, []
    for word, weight in zip(words, weights):
        length = seconds * weight / sum(weights)
        timed.append((round(at, 3), round(at + length, 3), word))
        at += length
    return tuple(timed)


def aligned_words(line: str, heard: list[Word]) -> tuple[Word, ...]:
    """A written line's words at the times speech-to-text heard them said: each written word that matches a heard
    one takes its time, and the rest share the time between their neighbours (the voice said "Kwen" for "Qwen", or
    "eight thousand" for "8,000"). The caption keeps the written words."""
    from difflib import SequenceMatcher

    written = str(line or "").split()
    if not written or not heard:
        return ()
    times: list[tuple[float, float] | None] = [None] * len(written)
    matcher = SequenceMatcher(a=[_token(word) for word in written], b=[_token(word) for _from, _until, word in heard],
                              autojunk=False)
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            times[block.a + offset] = heard[block.b + offset][:2]
    index = 0
    while index < len(written):
        if times[index] is not None:
            index += 1
            continue
        stop = index
        while stop < len(written) and times[stop] is None:
            stop += 1
        begin = times[index - 1][1] if index else heard[0][0]  # type: ignore[index]
        until = max(begin, times[stop][0] if stop < len(written) else heard[-1][1])  # type: ignore[index]
        weights = [len(word) + 1 for word in written[index:stop]]
        at = begin
        for number, weight in zip(range(index, stop), weights):
            times[number] = (at, at + (until - begin) * weight / sum(weights))
            at = times[number][1]  # type: ignore[index]
        index = stop
    return tuple((round(start, 3), round(end, 3), word)
                 for (start, end), word in zip(times, written))  # type: ignore[misc]


def caption_pages(words: tuple[Word, ...] | list[Word], limit: int, *, big: bool = False
                  ) -> list[tuple[float, float, list[str], int | None]]:
    """What a caption shows when, from its words in time: (from, until, its words, the one being said). A phrase of
    at most *limit* letters, ending at a pause, from its first word until a moment after its last (or the next
    phrase); ``big`` (a short's active-word captions): a few words at a time, one entry per word as it's said."""
    most = WORD_PAGE_CHARACTERS if big else limit
    pages: list[list[Word]] = []
    for word in words:
        page = pages[-1] if pages else None
        longer = " ".join(item[2] for item in page or []) + " " + word[2]
        if page is None or len(longer.strip()) > most or (big and len(page) >= WORDS_AT_ONCE) or (
                page[-1][2].endswith((".", "!", "?", ";", ":", ",")) and (big or len(page) >= 3)):
            pages.append([word])
        else:
            page.append(word)
    shown: list[tuple[float, float, list[str], int | None]] = []
    for index, page in enumerate(pages):
        until = page[-1][1] + CAPTION_HOLD
        if index + 1 < len(pages):
            until = max(page[-1][1], min(until, pages[index + 1][0][0]))
        texts = [item[2] for item in page]
        if not big:
            shown.append((page[0][0], until, texts, None))
            continue
        for number, word in enumerate(page):
            ends = page[number + 1][0] if number + 1 < len(page) else until
            shown.append((word[0], max(ends, word[0] + 0.05), texts, number))
    return shown


def render_words(words: list[str], active: int | None, frame_width: int, frame_height: int, *,
                 family: str = "sans") -> tuple[bytes, int, int]:
    """A short's big caption (C7): a few words, large and outlined, the one being said in yellow."""
    from PIL import Image, ImageDraw

    # Big as a short's are: a tenth of a phone's width, never past a tenth of the height of a wide video.
    size = max(14, round(min(frame_width * 0.11, frame_height * 0.09)))
    typeface = font(size, family)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    while size > 14 and probe.textlength(" ".join(words), font=typeface) > frame_width * 0.86:
        size = round(size * 0.9)
        typeface = font(size, family)
    gap = probe.textlength(" ", font=typeface)
    widths = [probe.textlength(word, font=typeface) for word in words]
    outline = max(3, round(size * 0.1))
    pad = outline * 2
    width = min(frame_width, math.ceil(sum(widths) + gap * (len(words) - 1)) + 2 * pad)
    height = round(size * 1.3) + 2 * pad
    picture = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    x = float(pad)
    for index, (word, measured) in enumerate(zip(words, widths)):
        draw.text((x, pad + size * 0.05), word, font=typeface, stroke_width=outline, stroke_fill=(0, 0, 0, 235),
                  fill=(*ACTIVE_WORD, 255) if index == active else (255, 255, 255, 255))
        x += measured + gap
    output = io.BytesIO()
    picture.save(output, format="PNG", optimize=True)
    return output.getvalue(), width, height


# ── What's said, and the best moments (C4) ──────────────────────────────────

# The sounds people make between words, cut with the pauses (``pauses_and_fillers``).
FILLERS = frozenset({"um", "umm", "uh", "uhh", "uhm", "erm", "er", "ah", "hmm", "mm", "mhm"})
# A stretch between words longer than this is a pause; this much of it is kept after the word before and before the
# next, so a cut never clips a word and speech keeps its breath. Anything shorter than a cut's least isn't cut.
PAUSE, AFTER_WORD, BEFORE_WORD = 0.6, 0.15, 0.1
SHORTEST_CUT = 0.05
# A b-roll shot shows at least this long, and an edit lays at most this many.
SHORTEST_COVER, MAX_COVERS = 1.5, 12
# "from these words … to these": one stretch of what's said.
_THROUGH = re.compile(r"\s*(?:…|\.\.\.)\s*")


def _tokens(text: str) -> list[str]:
    return [token for token in (_token(word) for word in str(text or "").split()) if token]


def _found(heard: list[str], wanted: list[str]) -> list[tuple[int, int]]:
    """Where *wanted* is said among the *heard* words, as (first word, last word): exactly, else the stretches of
    about as many words whose letters are closest to it, when most of them match (speech-to-text writes "it's" as
    "it is", "gonna" for "going to")."""
    size = len(wanted)
    exact = [(index, index + size - 1) for index in range(len(heard) - size + 1) if heard[index:index + size] == wanted]
    if exact or not heard:
        return exact
    from difflib import SequenceMatcher

    letters = " ".join(wanted)
    best: dict[int, tuple[float, int]] = {}
    for index in range(len(heard)):
        for count in range(max(1, size - 1), size + 2):
            if index + count <= len(heard):
                score = SequenceMatcher(a=letters, b=" ".join(heard[index:index + count]), autojunk=False).ratio()
                best[index] = max(best.get(index, (0.0, 0)), (score, index + count - 1))
    top = max(score for score, _last in best.values())
    if top < 0.8:
        return []
    return [(index, last) for index, (score, last) in best.items() if score == top]


def said(words: list[Word] | tuple[Word, ...], text: str, start: float | None = None,
         end: float | None = None) -> tuple[float, float]:
    """Where *text* is said in these words: from its first word's start to its last word's end. "a … b" is from
    where a is said to where b is said after it. Looked for between *start* and *end* when given; refused when it
    isn't heard there, or is said more than once."""
    pool = [word for word in words if (start is None or word[0] >= start - 0.05)
            and (end is None or word[1] <= end + 0.05)]
    kept = [(word, token) for word in pool if (token := _token(word[2]))]
    heard = [token for _word, token in kept]
    parts = [_tokens(part) for part in _THROUGH.split(str(text or ""))]
    parts = [part for part in parts if part]
    if not parts:
        raise EditError("Give the words as they're said.")
    shown = f"“{' '.join(str(text).split())[:80]}”"
    first = _found(heard, parts[0])
    if not first:
        raise EditError(f"{shown} isn't heard there. Quote the words as they're said (edit_video action moments "
                        "lists them).")
    if len(first) > 1:
        times = ", ".join(clock(kept[index][0][0]) for index, _last in first[:4])
        raise EditError(f"{shown} is said {len(first)} times ({times}): give more of its words, or a start and end "
                        "to look between.")
    begin, until = first[0]
    if len(parts) > 1:
        after = _found(heard[until + 1:], parts[-1])
        if not after:
            raise EditError(f"{shown}: its last words aren't heard after its first.")
        until += 1 + after[0][1]
    return kept[begin][0][0], max(kept[begin][0][0] + 0.05, kept[until][0][1])


def merged(ranges: Iterable[tuple[float, float]], length: float = float("inf")) -> list[tuple[float, float]]:
    """Stretches of time in order, overlapping ones joined, within 0 to *length*; none shorter than a cut's least."""
    joined: list[tuple[float, float]] = []
    for start, end in sorted((max(0.0, start), min(length, end)) for start, end in ranges):
        if joined and start <= joined[-1][1] + 1e-6:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return [(round(start, 3), round(end, 3)) for start, end in joined if end - start >= SHORTEST_CUT]


def pauses_and_fillers(words: list[Word] | tuple[Word, ...], length: float | None) -> list[tuple[float, float]]:
    """What a tidy cuts from speech (Descript-style), seconds on its video (``length`` long; None: as long as it
    goes on): each filler ("um", "uh") said, and each pause between words longer than ``PAUSE`` down to a breath,
    before the first word and after the last too."""
    limit = float("inf") if length is None else length
    spoken = [word for word in words if _token(word[2]) and _token(word[2]) not in FILLERS]
    cuts = [(word[0], word[1]) for word in words if _token(word[2]) in FILLERS]
    if spoken:
        if spoken[0][0] > PAUSE:
            cuts.append((0.0, spoken[0][0] - BEFORE_WORD))
        cuts += [(before[1] + AFTER_WORD, after[0] - BEFORE_WORD) for before, after in zip(spoken, spoken[1:])
                 if after[0] - before[1] > PAUSE]
        if limit - spoken[-1][1] > PAUSE:
            cuts.append((spoken[-1][1] + AFTER_WORD, limit))
    return merged(cuts, limit)


def kept_parts(cuts: list[tuple[float, float]], start: float, end: float) -> list[tuple[float, float]]:
    """What's left of start to end once these stretches are cut out."""
    parts, at = [], start
    for begin, until in merged(cuts, end):
        if begin > at:
            parts.append((at, begin))
        at = max(at, until)
    if end > at:
        parts.append((at, end))
    return [(round(begin, 3), round(until, 3)) for begin, until in parts if until - begin >= SHORTEST_CUT]


def on_kept(moment: float, parts: tuple[tuple[float, float], ...] | list[tuple[float, float]]) -> float | None:
    """Where a moment of footage shows once only these parts of it are kept, seconds from the first part's start;
    None when it was cut."""
    at = 0.0
    for begin, until in parts:
        if begin - 1e-6 <= moment <= until + 1e-6:
            return round(at + max(0.0, moment - begin), 3)
        at += until - begin
    return None


def _retimed(words: list[Word], step: Step, length: float) -> tuple[list[Word], float]:
    """The words as a trim, cut or speed step moves them, and the video's new length: a word that was cut goes."""
    if step.op == "trim":
        start = min(max(0.0, step.start or 0.0), length)
        end = length if step.end is None else min(step.end, length)
        parts = [(start, end)]
    elif step.op == "cut":
        parts = kept_parts(list(step.ranges or ((step.start or 0.0, step.end or 0.0),)), 0.0, length)
    else:
        start = min(max(0.0, step.start or 0.0), length)
        end = length if step.end is None else min(step.end, length)
        factor = float(step.factor or 1)

        def faster(moment: float) -> float:
            return moment if moment <= start else (start + (min(moment, end) - start) / factor
                                                   + max(0.0, moment - end))

        return ([(round(faster(begin), 3), round(faster(until), 3), word) for begin, until, word in words],
                faster(length))
    return kept_words(words, parts), sum(until - begin for begin, until in parts)


def kept_words(words: list[Word] | tuple[Word, ...], parts: tuple[tuple[float, float], ...] | list[tuple[float, float]]
               ) -> list[Word]:
    """Words where they're said once only these parts are kept (``on_kept``); a word that was cut goes."""
    moved = []
    for begin, until, word in words:
        middle = on_kept((begin + until) / 2, parts)
        if middle is not None:
            half = (until - begin) / 2
            moved.append((round(max(0.0, middle - half), 3), round(middle + half, 3), word))
    return moved


def needs_words(steps: list[Step]) -> bool:
    """Whether an edit's steps name what's said (a tidy, or a trim, cut or cover by its words): it's heard first."""
    return any(step.op == "tidy" or (step.op in ("trim", "cut", "cover") and step.text) for step in steps)


def heard_steps(steps: list[Step], words: list[Word], length: float) -> list[Step]:
    """The steps that name what's said at the times it's said on the video as it is by then (C4): a trim or cut by
    its words at theirs, a cover over them (at least ``SHORTEST_COVER``), a tidy as the cut of its pauses and fillers
    (none when it has nothing to cut); the rest as they are. *words* are the inputs' speech joined, *length* their
    length."""
    timed: list[Step] = []
    for number, step in enumerate(steps, start=1):
        try:
            if step.op == "tidy":
                if not words:
                    raise EditError("no speech was heard in it, so there are no pauses to cut.")
                ranges = tuple(pauses_and_fillers(words, length))
                if not ranges:
                    continue
                step = replace(step, op="cut", ranges=ranges)
            elif step.op in ("trim", "cut", "cover") and step.text:
                if not words:
                    raise EditError("no speech was heard in it.")
                start, end = said(words, step.text, step.start, step.end)
                step = replace(step, text="", start=start, end=max(end, start + SHORTEST_COVER)
                               if step.op == "cover" else end, ranges=((start, end),) if step.op == "cut" else ())
        except EditError as error:
            raise EditError(f"Step {number} ({step.op}): {error}") from None
        timed.append(step)
        if step.op in RETIMING:
            words, length = _retimed(words, step, length)
    return timed


# Best moments: a picture this different from the one before is a new shot (ffmpeg's scene score, 0 to 1).
SHOT_CHANGE = 0.3
CUTS = "cuts.txt"
# A moment lasts at least this long (a shot at least a second), at most this long; a clip has at most MAX_FRAMES.
MOMENT_SECONDS = (2.0, 30.0)
# The words a moment quotes, at most this many characters (up to MAX_FRAMES moments are listed): enough to find "the
# part where she opens the box" by, never a clip's whole speech.
MOMENT_WORDS = 120
# A gap this long between words, or a sentence's end, is where a moment of speech may end.
MOMENT_GAP = 0.7


def shots_arguments(source: str) -> list[str]:
    """One ffmpeg run that reads a video once, small, and writes where each new shot starts (``CUTS``)."""
    return ["-hide_banner", "-nostdin", "-y", *input_arguments(source), "-map", "0:v:0", "-an", "-vf",
            f"scale=192:-2,select='gt(scene,{SHOT_CHANGE})',metadata=mode=print:file={CUTS}",
            "-progress", "pipe:1", "-nostats", "-f", "null", "-"]


def read_shots(text: str) -> list[float]:
    """Where each new shot starts, from what ``shots_arguments`` wrote."""
    return sorted({round(float(found), 3) for found in re.findall(r"pts_time:(-?\d+(?:\.\d+)?)", text or "")})


def moments(shots: list[float], words: list[Word] | tuple[Word, ...], length: float) -> list[tuple[float, float, str]]:
    """A clip's moments (C4's best moments): its shots, and within a shot its stretches of speech, ending where a
    sentence ends or the speaker pauses, each from ``MOMENT_SECONDS`` long, at most ``MAX_FRAMES`` (the shortest
    neighbours joined); each with the words said in it. The agent finds "the funny bits" by their words and "where
    she opens the box" by their frames."""
    shortest, longest = MOMENT_SECONDS
    cuts = {at for at in shots if 1.0 <= at <= length - 1.0}
    breaks = {round((before[1] + after[0]) / 2, 3) for before, after in zip(words, words[1:])
              if after[0] - before[1] >= MOMENT_GAP or before[2].endswith((".", "!", "?"))}
    edges = [0.0]
    for at in sorted(cuts | breaks):
        if length - at < 1.0:
            continue
        if at - edges[-1] >= (1.0 if at in cuts else shortest):
            edges.append(at)
        elif at in cuts and len(edges) > 1 and edges[-1] not in cuts:
            edges[-1] = at  # A new shot just after a pause is where that moment ends.
    edges.append(length)
    spans: list[list[float]] = []
    for begin, until in zip(edges, edges[1:]):  # A long stretch with nowhere to end is split evenly.
        pieces = max(1, math.ceil((until - begin) / longest))
        spans += [[begin + (until - begin) * index / pieces, begin + (until - begin) * (index + 1) / pieces]
                  for index in range(pieces)]
    while len(spans) > MAX_FRAMES:
        index = min(range(len(spans) - 1), key=lambda each: spans[each + 1][1] - spans[each][0])
        spans[index:index + 2] = [[spans[index][0], spans[index + 1][1]]]
    found = []
    for begin, until in spans:
        text = " ".join(word for start, end, word in words if begin <= (start + end) / 2 < until)
        found.append((round(begin, 2), round(until, 2), moment_words(text)))
    return found


def moment_words(text: str) -> str:
    """What a moment quotes of its speech: at most ``MOMENT_WORDS`` characters, cut at a word and ending with an
    ellipsis when there's more."""
    text = " ".join(str(text or "").split())
    if len(text) <= MOMENT_WORDS:
        return text
    kept = text[:MOMENT_WORDS - 1]
    return (kept.rsplit(" ", 1)[0] if " " in kept else kept).rstrip(" ,;:") + "…"


def shape_of(width: int, height: int) -> str:
    """The shape a picture of this size is ("16:9", "1:1", "9:16" or "4:5"), or "" when it's none of them."""
    ratio = width / max(1, height)
    return next((name for name, value in ASPECTS.items() if abs(ratio / value - 1) < 0.03), "")


def margins(frame_width: int, frame_height: int) -> tuple[int, int, int, int]:
    """How far in from each edge text is laid (left, top, right, bottom): a little in on any video, and clear of
    a tall or square video's safe area (``SAFE_AREAS``)."""
    margin = round(frame_height * 0.045)
    safe = SAFE_AREAS.get(shape_of(frame_width, frame_height))
    if not safe:
        return margin, margin, margin, margin
    pad = round(min(frame_width, frame_height) * 0.015)
    left, top, right, bottom = (max(margin, math.ceil(share * size) + pad) for share, size in
                                zip(safe, (frame_width, frame_height, frame_width, frame_height), strict=True))
    return left, top, right, bottom


def place(position: str, width: int, height: int, frame_width: int, frame_height: int) -> tuple[int, int]:
    """Where a picture of this size goes for a position preset, in from the edges (``margins``); ``lower`` is the
    lower third, above where captions sit."""
    left, top, right, bottom = margins(frame_width, frame_height)
    vertical, _, horizontal = (position or "top-right").partition("-")
    if position in {"top", "bottom", "center"}:
        vertical, horizontal = position, "center"
    x = {"left": left, "right": frame_width - width - right}.get(horizontal, (frame_width - width) // 2)
    y = {"top": top, "bottom": frame_height - height - bottom,
         "lower": round(frame_height * 0.68) - height // 2}.get(vertical, (frame_height - height) // 2)
    return max(0, x), max(0, y)


def _meet(a: Overlay, b: Overlay) -> bool:
    """Whether two pictures' visible parts cover each other anywhere."""
    return (a.x + a.inset < b.x + b.width - b.inset and b.x + b.inset < a.x + a.width - a.inset
            and a.y + a.inset < b.y + b.height - b.inset and b.y + b.inset < a.y + a.height - a.inset)


def clear_of(title: Overlay, captions: list[Overlay], frame_width: int, frame_height: int,
             logo: Overlay | None = None) -> tuple[Overlay, bool]:
    """A title where it is, unless a caption would cover it: then just above the captions, which keep their place
    (clear of what the apps lay at a tall video's bottom), or just below them when they're at the top of the frame;
    never on the logo or past the margins. And whether it has such a place: without one it's as high as it may go."""
    if not any(_meet(title, words) for words in captions):
        return title, True
    gap = round(min(frame_width, frame_height) * 0.02)
    _left, top, _right, bottom = margins(frame_width, frame_height)
    height = title.height - 2 * title.inset
    above = min(words.y + words.inset for words in captions) - gap - height
    below = max(words.y + words.height - words.inset for words in captions) + gap
    for y in (above, below, *([max(below, logo.y + logo.height + gap)] if logo else [])):
        moved = replace(title, y=y - title.inset)
        if top <= y <= frame_height - bottom - height and not (logo and _meet(moved, logo)):
            return moved, True
    return replace(title, y=max(top, above) - title.inset), False


def text_overlay(step: Step, frame_width: int, frame_height: int, family: str = "sans") -> Overlay:
    style = step.style or "badge"
    png, width, height = render_text(step.text, style, frame_width, frame_height, fill=step.fill, plain=step.plain,
                                     family=family)
    default = {"badge": "top-right", "title": "center", "caption": "bottom"}[style]
    x, y = place(step.position or default, width, height, frame_width, frame_height)
    return Overlay(png, width, height, x, y, step.start, step.end)


def logo_overlay(png: bytes, corner: str, frame_width: int, frame_height: int) -> Overlay:
    """A brand's logo, a tenth of the picture's height, in its corner for the whole video."""
    from PIL import Image

    picture = Image.open(io.BytesIO(png)).convert("RGBA")
    height = max(16, round(frame_height * 0.1))
    width = max(16, round(picture.width * height / max(1, picture.height)))
    if width > frame_width // 3:
        width, height = frame_width // 3, max(16, round(picture.height * (frame_width // 3) / max(1, picture.width)))
    output = io.BytesIO()
    picture.resize((width, height), Image.LANCZOS).save(output, format="PNG", optimize=True)
    x, y = place(corner, width, height, frame_width, frame_height)
    return Overlay(output.getvalue(), width, height, x, y, None, None)


def end_logo(png: bytes, words: Overlay, frame_width: int, frame_height: int) -> Overlay:
    """The end card's logo (C5): larger than in its corner, centred above the card's words."""
    from PIL import Image

    picture = Image.open(io.BytesIO(png)).convert("RGBA")
    height = max(16, round(frame_height * 0.18))
    width = max(16, round(picture.width * height / max(1, picture.height)))
    if width > frame_width // 2:
        width, height = frame_width // 2, max(16, round(picture.height * (frame_width // 2) / max(1, picture.width)))
    output = io.BytesIO()
    picture.resize((width, height), Image.LANCZOS).save(output, format="PNG", optimize=True)
    y = max(0, words.y - height - round(frame_height * 0.03))
    return Overlay(output.getvalue(), width, height, (frame_width - width) // 2, y)


# ── The plan ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class InputVideo:
    """A video to edit: the file ffmpeg reads (relative to the working folder, or absolute) and what it holds."""

    path: str
    info: VideoInfo
    label: str = ""
    # Only (from, seconds) of the file is read (``input_arguments``); ``info.duration`` is then that window's.
    seek: tuple[float, float] | None = None
    # Which file it is, as it is now (a chat file's reference, else its path, size and change time): a scene drawn
    # from it before is drawn again only when this changes.
    identity: str = ""
    # A list of clips read one after another (``concat_input_arguments``): a project's drawn scenes.
    concat: bool = False


def _slide_show(scenes: list[SceneCut], marks: list[float]) -> list[str]:
    """What makes a video with footage a slide show: too much of it title cards, or one card held long."""
    if all(scene.input is None for scene in scenes) or len(marks) < len(scenes) + 1:
        return []
    found: list[str] = []
    cards = [(marks[index], marks[index + 1] - marks[index]) for index, scene in enumerate(scenes)
             if scene.input is None]
    total = marks[len(scenes)] - marks[0]
    share = sum(length for _at, length in cards) / max(total, 0.1)
    if share > CARD_SHARE:
        found.append(f"Cards: {share:.0%} of the video is title cards. Show what's done instead, with each title "
                     "over it (a scene's card).")
    found += [f"Card at {clock(at)} stays {length:.0f} s: a still card that long loses people. Say less over it, "
              "or put its line over a recorded scene." for at, length in cards if length > LONG_CARD_SECONDS]
    return found[:4]


def _waiting(scenes: list[SceneCut], marks: list[float]) -> list[str]:
    """Where a recorded scene shows a wait: nothing done for ``WAIT_SECONDS`` on the video after its line is said
    (a spinner, "Thinking…", a page loading). The still check misses these: a timer or spinner moves."""
    found: list[str] = []
    for index, scene in enumerate(scenes[:len(marks) - 1]):
        speed = scene.speed or 1.0
        said = scene.start + scene.voice_seconds * speed
        for begin, end in scene.waits:
            begin = max(begin, said, scene.start)
            if scene.end is not None:
                end = min(end, scene.end)
            if (end - begin) / speed >= WAIT_SECONDS:
                at = marks[index] + (begin - scene.start) / speed
                found.append(f"Waiting: {clock(at)}–{clock(at + (end - begin) / speed)} shows nothing being done. "
                             "Speed that part up or cut it.")
    return found[:4]


@dataclass(frozen=True)
class TextBox:
    """Words laid over a video, where they show (pixels of the finished frame) and when; ``end`` None: to the end.
    ``kind``: caption, title (a scene's lower third), badge, card (a title card's or bookend's words) or logo."""

    x: int
    y: int
    width: int
    height: int
    start: float
    end: float | None
    kind: str


@dataclass
class Plan:
    """One ffmpeg run: its arguments (after the program), its filter graph and the pictures it lays over."""

    args: list[str]
    graph: str
    # Each picture it lays, in order; ``overlay_sheet`` has them all, and is the picture ffmpeg reads (OVERLAYS).
    overlays: list[bytes]
    duration: float
    width: int
    height: int
    has_audio: bool
    summary: str
    outputs: list[str] = field(default_factory=list)
    # A project's scenes: where each starts on the finished video, then where it ends.
    marks: list[float] = field(default_factory=list)
    # A voice is laid over it: a long quiet stretch is then a gap in the narration.
    narrated: bool = False
    # What a project's scenes do that a good video doesn't (too many title cards, one held too long).
    review: list[str] = field(default_factory=list)
    overlay_sheet: bytes = b""
    # A project's voice lines: where each starts on the finished video, and its file; laid into NARRATION first.
    voices: list[tuple[float, str]] = field(default_factory=list)
    # The words it lays over the picture (the finished check reads where they fall), and the stretches it shows
    # larger than their video was made (from, until, how many times larger): a zoom, a smaller clip joined in.
    texts: list[TextBox] = field(default_factory=list)
    enlarged: list[tuple[float, float, float]] = field(default_factory=list)
    # Its sound, mixed after the picture is made (``args`` then write ``PICTURE``); None: the picture's run makes
    # the whole video. Where music made to fit changes section (a new music cue), and the built-in effects to make:
    # (the file the mix reads, the effect, where it starts, how long its scene lasts).
    mix: Any = None
    sections: list[float] = field(default_factory=list)
    effects: list[tuple[str, str, float, float]] = field(default_factory=list)
    # What's said in it, word by word in time on the finished video (C10's subtitles): each voiced line's words, as
    # its captions time them, or one narration's.
    spoken: list[Word] = field(default_factory=list)
    # Made with no sound at all, as asked.
    muted: bool = False


def overlay_sheet(pictures: list[bytes]) -> tuple[bytes, list[tuple[int, int, int, int]]]:
    """Pictures side by side in rows on one transparent sheet, and where each is (x, y, width, height)."""
    from PIL import Image

    images = [Image.open(io.BytesIO(png)).convert("RGBA") for png in pictures]
    width = max(image.width for image in images)
    boxes: list[tuple[int, int, int, int]] = []
    x = y = row = 0
    for image in images:
        if x and x + image.width > width:
            x, y, row = 0, y + row, 0
        boxes.append((x, y, image.width, image.height))
        # Even places with a gap: no picture's edge bleeds into the next one cut out beside it.
        x += (image.width + 3) // 2 * 2
        row = max(row, (image.height + 3) // 2 * 2)
    sheet = Image.new("RGBA", (width, y + row), (0, 0, 0, 0))
    for image, (left, top, _width, _height) in zip(images, boxes):
        sheet.paste(image, (left, top))
    output = io.BytesIO()
    sheet.save(output, format="PNG", compress_level=1)
    return output.getvalue(), boxes


def _even(value: float) -> int:
    return max(2, int(value) // 2 * 2)


def _seconds_text(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".") or "0"


def _atempo(factor: float) -> str:
    """atempo takes 0.5–2 per filter: chain them for larger changes."""
    parts: list[str] = []
    remaining = factor
    while remaining > 2.0 + 1e-9:
        parts.append("atempo=2")
        remaining /= 2.0
    while remaining < 0.5 - 1e-9:
        parts.append("atempo=0.5")
        remaining /= 0.5
    if abs(remaining - 1.0) > 1e-9:
        parts.append(f"atempo={remaining:.6g}")
    return ",".join(parts) or "anull"


class _Builder:
    def __init__(self, inputs: list[InputVideo], size: tuple[int, int] = CARD_SIZES["16:9"],
                 covers: dict[str, InputVideo] | None = None) -> None:
        # B-roll by name (C4), and each shot of it laid: (its clip or picture, how long), read as ffmpeg's inputs
        # after the videos edited.
        self.covers = covers or {}
        self.cover_shots: list[tuple[InputVideo, float]] = []
        self.first_cover = len(inputs)
        self.lines: list[str] = []
        self.count = 0
        # Each picture laid, and the stream it's cut into from the sheet of them all.
        self.overlays: list[tuple[bytes, str]] = []
        first = inputs[0].info if inputs else None
        self.width, self.height = (_even(first.width), _even(first.height)) if first else size
        self.fps = round(first.fps, 3) if first else 30.0
        self.has_audio = any(item.info.has_audio for item in inputs)
        self.duration = sum(item.info.duration for item in inputs)
        self.video = ""
        self.audio: str | None = None
        self.lengths = [item.info.duration for item in inputs]
        # Voice lines a project's scenes lay: (when on the finished video, the file).
        self.voice_cues: list[tuple[float, str]] = []
        self.marks: list[float] = []
        self.narrated = False
        self.review: list[str] = []
        self.texts: list[TextBox] = []
        self.enlarged: list[tuple[float, float, float]] = []
        # A project's scenes' effects: (when on the finished video, how long its scene lasts, the effect).
        self.effect_cues: list[tuple[float, float, str]] = []
        self.sections: list[float] = []
        self.effects: list[tuple[str, str, float, float]] = []
        self.spoken: list[Word] = []
        self.mixed: Any = None

    def label(self, kind: str) -> str:
        self.count += 1
        return f"[{kind}{self.count}]"

    def add(self, line: str) -> None:
        self.lines.append(line)

    # Inputs ------------------------------------------------------------

    def start(self, inputs: list[InputVideo]) -> None:
        w, h, fps = self.width, self.height, _seconds_text(self.fps)
        if not inputs:  # Title cards only: the scenes make every picture.
            return
        if len(inputs) == 1:
            info = inputs[0].info
            video = self.label("v")
            crop = f"crop={w}:{h}:0:0," if (info.width, info.height) != (w, h) else ""
            self.add(f"[0:v]{crop}scale={TO_HD_COLOUR},setsar=1,format=yuv420p{video}")
            self.video = video
            if info.has_audio:
                audio = self.label("a")
                self.add(f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo{audio}")
                self.audio = audio
            return
        pieces: list[str] = []
        at = 0.0
        for index, item in enumerate(inputs):
            larger = max(self.width / max(1, item.info.width), self.height / max(1, item.info.height))
            if larger > 1.01:
                self.enlarged.append((at, at + item.info.duration, larger))
            at += item.info.duration
            video = self.label("v")
            # Each fills the first one's frame, cropped around its middle: one film, no black bars.
            self.add(f"[{index}:v]scale={w}:{h}:force_original_aspect_ratio=increase:{TO_HD_COLOUR},crop={w}:{h},"
                     f"setsar=1,fps={fps},format=yuv420p{video}")
            pieces.append(video)
            if self.has_audio:
                audio = self.label("a")
                if item.info.has_audio:
                    self.add(f"[{index}:a]aformat=sample_rates=48000:channel_layouts=stereo{audio}")
                else:  # Silence as long as the picture, so the sound stays in step.
                    self.add(f"anullsrc=channel_layout=stereo:sample_rate=48000,"
                             f"atrim=duration={_seconds_text(item.info.duration)}{audio}")
                pieces.append(audio)
        video = self.label("v")
        audio = self.label("a") if self.has_audio else None
        self.add(f"{''.join(pieces)}concat=n={len(inputs)}:v=1:a={1 if self.has_audio else 0}{video}{audio or ''}")
        self.video, self.audio = video, audio

    # Pieces of the timeline --------------------------------------------

    def _pieces(self, cuts: list[tuple[float, float]], *, audio: bool) -> tuple[list[str], list[str]]:
        """Split the video (and the sound) into these time ranges, each starting at 0."""
        count = len(cuts)
        videos = [self.label("v") for _ in cuts]
        if count == 1:
            videos = [self.video]
        else:
            self.add(f"{self.video}split={count}{''.join(videos)}")
        trimmed: list[str] = []
        for (start, end), source in zip(cuts, videos):
            out = self.label("v")
            self.add(f"{source}trim=start={_seconds_text(start)}:end={_seconds_text(end)},"
                     f"setpts=PTS-STARTPTS{out}")
            trimmed.append(out)
        sounds: list[str] = []
        if audio and self.audio:
            sources = [self.label("a") for _ in cuts] if count > 1 else [self.audio]
            if count > 1:
                self.add(f"{self.audio}asplit={count}{''.join(sources)}")
            for (start, end), source in zip(cuts, sources):
                out = self.label("a")
                self.add(f"{source}atrim=start={_seconds_text(start)}:end={_seconds_text(end)},"
                         f"asetpts=PTS-STARTPTS{out}")
                sounds.append(out)
        return trimmed, sounds

    def _join(self, videos: list[str], sounds: list[str]) -> None:
        if len(videos) == 1:
            self.video = videos[0]
            if sounds:
                self.audio = sounds[0]
            return
        video = self.label("v")
        if sounds:
            audio = self.label("a")
            pairs = "".join(v + a for v, a in zip(videos, sounds))
            self.add(f"{pairs}concat=n={len(videos)}:v=1:a=1{video}{audio}")
            self.video, self.audio = video, audio
        else:
            self.add(f"{''.join(videos)}concat=n={len(videos)}:v=1:a=0{video}")
            self.video = video

    def _window(self, step: Step) -> tuple[float, float]:
        start = min(max(0.0, step.start or 0.0), self.duration)
        end = self.duration if step.end is None else min(step.end, self.duration)
        if end - start < 0.05:
            raise EditError(f"{step.op.capitalize()}: the times {_seconds_text(start)}–{_seconds_text(end)} s are "
                            f"outside the video, which is {_seconds_text(self.duration)} s long at that point.")
        return start, end

    @staticmethod
    def _cuts(start: float, end: float, duration: float) -> tuple[list[tuple[float, float]], int]:
        """The before / during / after ranges; the index of "during"."""
        cuts: list[tuple[float, float]] = []
        if start > 0.01:
            cuts.append((0.0, start))
        middle = len(cuts)
        cuts.append((start, end))
        if duration - end > 0.01:
            cuts.append((end, duration))
        return cuts, middle

    # Steps -------------------------------------------------------------

    def trim(self, step: Step) -> None:
        start, end = self._window(step)
        videos, sounds = self._pieces([(start, end)], audio=True)
        self._join(videos, sounds)
        self.duration = end - start

    def cut(self, step: Step) -> None:
        """Take parts out (C4): its start to end, or every pause and filler a tidy found. The rest is picked in one
        pass, however many parts (never split into a piece each, which holds every frame until its piece is
        joined): the pictures keep their times less what was cut before them, the sound runs on unbroken."""
        ranges = step.ranges or ((step.start or 0.0, step.end if step.end is not None else self.duration),)
        parts = kept_parts(list(ranges), 0.0, self.duration)
        if sum(until - begin for begin, until in parts) < 0.1:
            raise EditError("Cut: nothing would be left of the video.")
        if parts == [(0.0, round(self.duration, 3))]:
            return
        # From each part's start up to (not at) its end: a frame on the line between two parts shows once.
        chosen = "+".join(f"gte(t,{_seconds_text(begin)})*lt(t,{_seconds_text(until)})" for begin, until in parts)
        shift = _seconds_text(parts[0][0]) + "".join(
            f"+gte(T,{_seconds_text(begin)})*{_seconds_text(begin - before)}"
            for (_start, before), (begin, _until) in zip(parts, parts[1:]))
        video = self.label("v")
        self.add(f"{self.video}select='{chosen}',setpts='PTS-({shift})/TB'{video}")
        self.video = video
        if self.audio:  # In small blocks, so each cut lands within 5 ms.
            audio = self.label("a")
            self.add(f"{self.audio}asetnsamples=n=240,aselect='{chosen}',asetpts=N/SR/TB{audio}")
            self.audio = audio
        self.duration = sum(until - begin for begin, until in parts)

    def tidy(self, step: Step) -> None:
        raise EditError("Tidy needs what's said heard first (``heard_steps``).")

    def cover(self, step: Step) -> None:
        start, end = self._window(step)
        self._cover(step.source, start, end)

    def _cover(self, name: str, start: float, end: float, grade: str = "") -> None:
        """B-roll (C4): a clip from its start, or a picture, filling the frame over start to end, while the video's
        own sound goes on; a clip shorter than that shows the video again after it."""
        item = self.covers.get(name)
        if item is None:
            raise EditError(f"{name} isn't a clip or picture Row-Bot found for b-roll.")
        seconds = min(end, self.duration) - start
        if seconds < 0.1:
            return
        index = self.first_cover + len(self.cover_shots)
        self.cover_shots.append((item, seconds))
        larger = max(self.width / max(1, item.info.width), self.height / max(1, item.info.height))
        if larger > 1.01:
            self.enlarged.append((start, start + seconds, larger))
        w, h = self.width, self.height
        graded = look_filters(grade)
        shot = self.label("v")
        self.add(f"[{index}:v]setpts=PTS-STARTPTS+{_seconds_text(start)}/TB,"
                 f"scale={w}:{h}:force_original_aspect_ratio=increase:{TO_HD_COLOUR},crop={w}:{h},setsar=1,"
                 f"format=yuv420p{',' + graded if graded else ''}{shot}")
        out = self.label("v")
        self.add(f"{self.video}{shot}overlay=x=0:y=0:eof_action=pass:"
                 f"enable='between(t,{_seconds_text(start)},{_seconds_text(start + seconds)})'{out}")
        self.video = out

    def overlay_input(self, picture: Overlay) -> str:
        label = self.label("v")
        self.overlays.append((picture.png, label))
        return label

    def lay(self, video: str, picture: Overlay, *, start: float | None = None, end: float | None = None,
            slide: bool = False, kind: str = "", shown: tuple[float, float | None] | None = None) -> str:
        """Lay a picture over a video stream (between start and end when given; ``slide``: easing in from the
        left edge and back out); the new stream. Words (``kind``) are noted where and when they show on the
        finished video: ``shown`` when that isn't start to end of this stream (a piece of it)."""
        if kind:
            inset = picture.inset
            begin, until = shown if shown is not None else (max(0.0, start or 0.0), end)
            self.texts.append(TextBox(picture.x + inset, picture.y + inset, picture.width - 2 * inset,
                                      picture.height - 2 * inset, begin, until, kind))
        source = self.overlay_input(picture)
        out = self.label("v")
        enable = ""
        x = str(picture.x)
        if start is not None or end is not None:
            begin = _seconds_text(max(0.0, start or 0.0))
            finish = _seconds_text(end) if end is not None else "1e9"
            enable = f":enable='between(t,{begin},{finish})'"
            if slide and end is not None:
                shown = (f"min(1-pow(1-min(1,max(0,(t-{begin})/{SLIDE_IN})),3),"
                         f"1-pow(1-min(1,max(0,({finish}-t)/{SLIDE_OUT})),3))")
                x = f"'{picture.x}-(1-{shown})*(w+{picture.x})'"
        self.add(f"{video}{source}overlay=x={x}:y={picture.y}:eof_action=repeat{enable}{out}")
        return out

    def speed(self, step: Step) -> None:
        factor = float(step.factor or 1)
        start, end = self._window(step)
        cuts, middle = self._cuts(start, end, self.duration)
        videos, sounds = self._pieces(cuts, audio=True)
        fast = self.label("v")
        self.add(f"{videos[middle]}setpts=PTS/{factor:.6g}{fast}")
        videos[middle] = fast
        if sounds:
            tempo = self.label("a")
            self.add(f"{sounds[middle]}{_atempo(factor)}{tempo}")
            sounds[middle] = tempo
        if step.label:
            label = Step(op="text", text=speed_words(factor), position=step.position or "top-right", style="badge")
            videos[middle] = self.lay(videos[middle], text_overlay(label, self.width, self.height), kind="badge",
                                      shown=(start, start + (end - start) / factor))
        self._join(videos, sounds)
        self.duration = self.duration - (end - start) + (end - start) / factor

    def text(self, step: Step) -> None:
        picture = text_overlay(step, self.width, self.height)
        if step.start is not None and step.start >= self.duration:
            raise EditError(f"Text: it starts at {_seconds_text(step.start)} s, after the video ends "
                            f"({_seconds_text(self.duration)} s at that point).")
        self.video = self.lay(self.video, picture, start=step.start, end=step.end, kind=step.style or "badge")

    def captions(self, step: Step) -> None:
        cues = [cue for cue in parse_srt(step.text) if cue.start < self.duration]
        if not cues:
            raise EditError("None of the captions start before the video ends.")
        limit = phrase_limit("box", self.width, self.height)
        for cue in cues:
            # A cue too long for its line shows phrase by phrase, each for its share of the cue's time, as a
            # project's lines do; it was cut short with "…" (D16).
            parts = phrases(cue.text, limit) if len(cue.text) > limit else [cue.text]
            end, at = min(cue.end, self.duration), cue.start
            for part in parts:
                until = end if part is parts[-1] else at + (end - cue.start) * len(part) / sum(map(len, parts))
                caption = Step(op="text", text=part, position=step.position or "bottom", style="caption")
                self.video = self.lay(self.video, text_overlay(caption, self.width, self.height), start=at,
                                      end=until, kind="caption")
                at = until

    def _region(self, step: Step, *, keep_shape: bool) -> tuple[int, int, int, int]:
        """The region in pixels; a zoom keeps the picture's shape (so nothing is stretched)."""
        w, h = self.width, self.height
        x, y = float(step.x or 0), float(step.y or 0)
        width, height = float(step.width or 1), float(step.height or 1)
        width, height = min(width, 1 - x), min(height, 1 - y)
        if keep_shape:
            centre_x, centre_y = (x + width / 2) * w, (y + height / 2) * h
            scale = max(width, height)
            region_w, region_h = w * scale, h * scale
            left = min(max(0.0, centre_x - region_w / 2), w - region_w)
            top = min(max(0.0, centre_y - region_h / 2), h - region_h)
            cw, ch = _even(region_w), _even(region_h)
            return cw, ch, int(left), int(top)
        return _even(width * w), _even(height * h), int(x * w), int(y * h)

    def zoom(self, step: Step) -> None:
        cw, ch, cx, cy = self._region(step, keep_shape=True)
        if (cw, ch) == (self.width, self.height):
            return
        start, end = self._window(step)
        cuts, middle = self._cuts(start, end, self.duration)
        videos, _ = self._pieces(cuts, audio=False)
        self.enlarged.append((start, end, self.width / cw))
        out = self.label("v")
        self.add(f"{videos[middle]}crop={cw}:{ch}:{cx}:{cy},scale={self.width}:{self.height}:flags=lanczos,"
                 f"setsar=1{out}")
        videos[middle] = out
        self._join(videos, [])

    def crop(self, step: Step) -> None:
        cw, ch, cx, cy = self._region(step, keep_shape=False)
        out = self.label("v")
        self.add(f"{self.video}crop={cw}:{ch}:{cx}:{cy},setsar=1{out}")
        self.video = out
        self.width, self.height = cw, ch

    def sound(self, step: Step) -> None:
        """Laid on the finished timeline once every picture step is done (``mix``)."""

    def scenes(self, step: Step) -> None:
        """A video project's scenes in order: each piece cut from its input, at its speed, with its zoom,
        its card for the first seconds and its line as a caption (``style="caption"``); its voice line
        is laid at the scene's start on the finished video, and the scene lasts until it ends (``fit_to_lines``)."""
        if not step.scenes:
            raise EditError("A video needs at least one scene.")
        fitted = fit_to_lines(step.scenes, self.lengths)
        step = replace(step, scenes=[scene for scene, _hold in fitted])
        holds = [hold for _scene, hold in fitted if _scene.input is not None]
        offsets = [sum(self.lengths[:index]) for index in range(len(self.lengths))]
        cuts: list[tuple[float, float]] = []
        lengths: list[float] = []
        for number, scene in enumerate(step.scenes, 1):
            if scene.input is None:
                if scene.end is None or scene.end - scene.start < 0.1:
                    raise EditError(f"Scene {number}: a title card needs how many seconds it lasts.")
                lengths.append(scene.end - scene.start)
                continue
            if not 0 <= scene.input < len(self.lengths):
                raise EditError(f"Scene {number}: its video isn't one of the inputs.")
            length = self.lengths[scene.input]
            start = min(max(0.0, scene.start), length)
            end = length if scene.end is None else min(scene.end, length)
            if end - start < 0.05:
                raise EditError(f"Scene {number}: {_seconds_text(start)}–{_seconds_text(end)} s is outside its "
                                f"video, which is {_seconds_text(length)} s long.")
            cuts.append((offsets[scene.input] + start, offsets[scene.input] + end))
            lengths.append((end - start) / scene.speed + holds[len(cuts) - 1])
        look = step.look or Look()
        finish = step.finish or Finish()
        videos, sounds = self._pieces(cuts, audio=True) if cuts else ([], [])
        footage = [scene for scene in step.scenes if scene.input is not None]
        for index, (scene, hold) in enumerate(zip(footage, holds)):
            graded = look_filters(finish.grade, scene.tone)
            if graded:  # Matched to the other footage, then graded (C5); the cards keep the brand's colour.
                video = self.label("v")
                self.add(f"{videos[index]}{graded}{video}")
                videos[index] = video
            if abs(scene.speed - 1) > 1e-3:  # Its own piece at its speed (a card keeps its length).
                fast = self.label("v")
                self.add(f"{videos[index]}setpts=PTS/{scene.speed:.6g}{fast}")
                videos[index] = fast
                if sounds:
                    tempo = self.label("a")
                    self.add(f"{sounds[index]}{_atempo(scene.speed)}{tempo}")
                    sounds[index] = tempo
            if hold:  # Its last frame held, in silence, until its line ends.
                video = self.label("v")
                self.add(f"{videos[index]}tpad=stop_mode=clone:stop_duration={_seconds_text(hold)}{video}")
                videos[index] = video
                if sounds:
                    sound = self.label("a")
                    self.add(f"{sounds[index]}apad=pad_dur={_seconds_text(hold)}{sound}")
                    sounds[index] = sound
        pieces = iter(zip(videos, sounds or [None] * len(videos)))
        joined = [self._blank(look.colour, length, look.titles) if scene.input is None else next(pieces)
                  for scene, length in zip(step.scenes, lengths)]
        overlap = min(CROSSFADE, min(lengths) / 3) if finish.transition == "crossfade" and len(lengths) > 1 else 0.0
        if overlap:
            self._dissolve(joined, lengths, overlap)
        else:
            self._join([video for video, _ in joined], [sound for _, sound in joined if sound])
        self.duration = sum(lengths) - overlap * (len(lengths) - 1)
        # Where each scene starts: with crossfades, as it starts fading in.
        self.marks = [round(sum(lengths[:index]) - overlap * index, 3) for index in range(len(lengths))]
        self.marks.append(round(self.duration, 3))
        for index, scene in enumerate(step.scenes):
            if scene.zoom:
                x, y, width, height = scene.zoom
                self.zoom(Step(op="zoom", start=self.marks[index], end=self.marks[index + 1], x=x, y=y,
                               width=width, height=height))
        if look.intro or look.outro:
            self._bookends(look)
        for index, scene in enumerate(step.scenes):  # Its b-roll over its picture, graded as the footage is (C4).
            for name, begin, until in scene.covers:
                self._cover(name, self.marks[index] + begin, min(self.marks[index + 1], self.marks[index] + until),
                            finish.grade)
        finishing = ",".join(part for part in (GRAIN if finish.grain else "",
                                               letterbox_filters(self.width, self.height) if finish.letterbox
                                               else "") if part)
        if finishing:  # Grain over the whole picture, then the bars, clean, under every word.
            video = self.label("v")
            self.add(f"{self.video}{finishing}{video}")
            self.video = video
        # A sped-up scene carries no "2.5×" badge: in a finished demo it reads as a leftover label (U26). A speed
        # step still shows one when asked.
        logo = logo_overlay(look.logo, look.logo_corner, self.width, self.height) if look.logo else None
        captions = self._scene_captions(step, look)
        for index, scene in enumerate(step.scenes):
            begin, end = self.marks[index], self.marks[index + 1]
            if scene.input is None and scene.card:  # The whole scene, on its own backdrop (no box).
                words = self._clear_card(scene.card, look, self._meanwhile(captions, begin, end), logo)
                self.video = self.lay(self.video, words, start=begin, end=end, kind="card")
            elif scene.card:  # Over a picture, a lower third: the middle is where the action is.
                # A scene too short for it to slide in, rest and slide out shows it still, for the whole scene,
                # rather than half in at its end (G40).
                settles = end - begin >= TITLE_DELAY + SLIDE_IN + SLIDE_OUT + 1.0
                shown = ((begin + min(TITLE_DELAY, (end - begin) / 4), min(end, begin + TITLE_DELAY + TITLE_SECONDS))
                         if settles else (begin, end))
                title = lower_third(scene.card, look.colour, self.width, self.height, style=look.titles,
                                    family=look.font, high=scene.high)
                title, _clear = clear_of(title, self._meanwhile(captions, *shown), self.width, self.height, logo)
                self.video = self.lay(self.video, title, start=shown[0], end=shown[1], slide=settles, kind="title")
            said = min(end, begin + scene.voice_seconds) if scene.voice_seconds else end
            heard = scene.words or (estimated_words(scene.line, said - begin) if scene.voice else ())
            self.spoken += [(begin + start, min(end, begin + until), word) for start, until, word in heard
                            if begin + start < end]
            for words in captions[index]:
                self.video = self.lay(self.video, words, start=words.start, end=words.end, kind="caption")
            if scene.voice:
                self.voice_cues.append((begin, scene.voice))
            self.effect_cues += [(begin, end - begin, name) for name in scene.effects]
            cue = scene.cue.strip().casefold()
            if index and cue and cue != step.scenes[index - 1].cue.strip().casefold():
                self.sections.append(begin)
        if step.words:  # One narration over the whole video, with any clip's own speech.
            self.spoken = sorted(self.spoken + [word for word in step.words if word[0] < self.duration])
        for words in captions[-1]:
            self.video = self.lay(self.video, words, start=words.start, end=words.end, kind="caption")
        self.review += _slide_show(step.scenes, self.marks) + _waiting(step.scenes, self.marks)
        ending = self.duration - BOOKEND_SECONDS
        for text, start, last in ((look.intro, 0.0, False), (look.outro, ending, True)):
            if text:
                # The end card's logo needs its room above the words (``end_logo``).
                words = self._clear_card(text, look, self._meanwhile(captions, start, start + BOOKEND_SECONDS),
                                         None if last else logo, room=bool(look.logo) and last)
                self.video = self.lay(self.video, words, start=start, end=start + BOOKEND_SECONDS, kind="card")
                if look.logo and last:  # The end card: the logo above its words.
                    self.video = self.lay(self.video, end_logo(look.logo, words, self.width, self.height),
                                          start=start, end=start + BOOKEND_SECONDS, kind="logo")
        if logo:  # In its corner, but not over the end card, which shows it already.
            self.video = self.lay(self.video, logo, end=ending if look.outro else None, kind="logo")

    def _scene_captions(self, step: Step, look: Look) -> list[list[Overlay]]:
        """Every caption of a project's scenes, each where and when it shows: a list for each scene, then one for
        the narration over the whole video."""
        groups: list[list[Overlay]] = [[] for _scene in step.scenes] + [[]]
        if step.style != "caption":
            return groups
        if step.words:  # One narration over the whole video: its words as it says them.
            groups[-1] = self._word_captions([word for word in step.words if word[0] < self.duration], look,
                                             self.duration, step.scenes)
            return groups
        for index, scene in enumerate(step.scenes):
            begin, end = self.marks[index], self.marks[index + 1]
            said = min(end, begin + scene.voice_seconds) if scene.voice_seconds else end
            timed = scene.words or (estimated_words(scene.line, said - begin) if look.captions == "word" else ())
            if timed:  # Word by word as its voice says them, or as its own footage's speech does (C7).
                groups[index] = self._word_captions(
                    [(begin + start, min(end, begin + until), word) for start, until, word in timed
                     if begin + start < end], look, end, step.scenes)
            elif scene.line:  # One phrase at a time, each for its share of the line's time: never a paragraph.
                parts = phrases(scene.line, phrase_limit(look.captions, self.width, self.height, look.font))
                at = begin
                for part in parts:
                    until = at + (said - begin) * len(part) / max(1, sum(len(each) for each in parts))
                    groups[index].append(replace(self._caption([part], None, look, scene.high), start=at,
                                                 end=until if part != parts[-1] else max(until, said)))
                    at = until
        return groups

    @staticmethod
    def _meanwhile(captions: list[list[Overlay]], start: float, end: float) -> list[Overlay]:
        """The captions that show at some moment between *start* and *end*."""
        return [words for group in captions for words in group
                if (words.start or 0.0) < end and (words.end is None or words.end > start)]

    def _caption(self, words: list[str], active: int | None, look: Look, high: bool = False) -> Overlay:
        """A caption in the brand kit's style (``CAPTION_STYLES``): white words in a dark box (box), white with a soft
        shadow (clean), larger and outlined (bold), centred and large (title), or a short's few big words, the one
        being said in yellow (word), in the lower third of the picture."""
        text = " ".join(words)
        if look.captions == "word":
            png, width, height = render_words(words, active, self.width, self.height, family=look.font)
            position = "bottom" if self.width > self.height * 1.2 else "lower"
        else:  # Sized by the frame's height (``caption_size``), on at most two lines.
            png, width, height = render_text(text, "caption", self.width, self.height, family=look.font,
                                             plain=look.captions in ("bold", "clean", "title"),
                                             shadow=look.captions == "clean",
                                             size=caption_size(look.captions, self.width, self.height))
            position = "center" if look.captions == "title" else "bottom"
        if high and position != "center":  # Off the live UI at the bottom of its scene's picture (V15).
            position = "top"
        x, y = place(position, width, height, self.width, self.height)
        return Overlay(png, width, height, x, y)

    def _word_captions(self, words: list[Word], look: Look, end: float, scenes: list[SceneCut]) -> list[Overlay]:
        """Captions from words in time on the video (C7): a phrase at a time, or a short's big words one by one."""
        limit = phrase_limit(look.captions, self.width, self.height, look.font)
        found = []
        for start, until, shown, active in caption_pages(words, limit, big=look.captions == "word"):
            index = bisect.bisect_right(self.marks, start) - 1
            high = 0 <= index < len(scenes) and scenes[index].high
            found.append(replace(self._caption(shown, active, look, high), start=start, end=min(until, end)))
        return found

    def _card_words(self, text: str, look: Look, smaller: float = 1.0) -> Overlay:
        """A title card's words, centred, as the title style has them (``TITLE_STYLES``): with a soft shadow on the
        brand's lit colour (studio), a little smaller on black (minimal), larger on its solid colour (bold)."""
        scale = {"minimal": 0.85, "bold": 1.25}.get(look.titles, 1.0) * smaller
        png, width, height = render_text(text, "title", self.width, self.height, plain=True,
                                         shadow=look.titles != "minimal", family=look.font, scale=scale)
        x, y = place("center", width, height, self.width, self.height)
        return Overlay(png, width, height, x, y)

    def _clear_card(self, text: str, look: Look, meanwhile: list[Overlay], logo: Overlay | None, *,
                    room: bool = False) -> Overlay:
        """A title card's words clear of the captions shown meanwhile (``clear_of``), smaller only where long ones
        have no clear place; ``room``: with the end card's logo above them."""
        words = usual = self._card_words(text, look)
        for smaller in (1.0, 0.85, 0.7, 0.55):
            words, clear = clear_of(self._card_words(text, look, smaller), meanwhile, self.width, self.height, logo)
            if clear and (not room or words == usual or words.y >= self.height * 0.21):
                break
        return words

    def _dissolve(self, pieces: list[tuple[str, str | None]], lengths: list[float], overlap: float) -> None:
        """The scenes one after another, each fading into the next over *overlap* seconds (C5's crossfades): the next
        starts that much before the last ends, its sound too."""
        fps = _seconds_text(self.fps)
        timed = []
        for video, _sound in pieces:  # One frame rate and clock for xfade, a card's and a clip's alike.
            label = self.label("v")
            self.add(f"{video}fps={fps}{label}")
            timed.append(label)
        video, at = timed[0], lengths[0]
        for label, length in zip(timed[1:], lengths[1:]):
            out = self.label("v")
            self.add(f"{video}{label}xfade=transition=fade:duration={_seconds_text(overlap)}:"
                     f"offset={_seconds_text(at - overlap)}{out}")
            video, at = out, at + length - overlap
        self.video = video
        sounds = [sound for _video, sound in pieces if sound]
        if sounds and len(sounds) == len(pieces):
            audio = sounds[0]
            for sound in sounds[1:]:
                out = self.label("a")
                self.add(f"{audio}{sound}acrossfade=d={_seconds_text(overlap)}{out}")
                audio = out
            self.audio = audio

    def _blank(self, colour: tuple[int, int, int], length: float, titles: str = "studio") -> tuple[str, str | None]:
        """A title card's picture, *length* seconds long, with silence when the video has sound: the brand's colour
        lit softly (studio), black (minimal) or the colour flat (bold)."""
        seconds = _seconds_text(length)
        flat = self.label("v")
        shown = (12, 12, 14) if titles == "minimal" else colour
        self.add(f"color=c=0x{shown[0]:02x}{shown[1]:02x}{shown[2]:02x}:s={self.width}x{self.height}:"
                 f"r={_seconds_text(self.fps)}:d={seconds},setsar=1{flat}")
        lit = flat if titles in ("minimal", "bold") else self.lay(
            flat, Overlay(card_backdrop(colour, self.width, self.height), self.width, self.height, 0, 0))
        video = self.label("v")
        self.add(f"{lit}format=yuv420p{video}")
        if not self.audio:
            return video, None
        sound = self.label("a")
        self.add(f"anullsrc=channel_layout=stereo:sample_rate=48000,atrim=duration={seconds}{sound}")
        return video, sound

    def _bookends(self, look: Look) -> None:
        """The intro and outro: cards of the brand's colour before the first scene and after the last."""

        def card() -> tuple[str, str | None]:
            return self._blank(look.colour, BOOKEND_SECONDS, look.titles)

        pieces = ([card()] if look.intro else []) + [(self.video, self.audio)] + ([card()] if look.outro else [])
        self._join([video for video, _ in pieces], [sound for _, sound in pieces if sound])
        shift = BOOKEND_SECONDS if look.intro else 0.0
        self.marks = [round(mark + shift, 3) for mark in self.marks]
        self.duration += BOOKEND_SECONDS * (bool(look.intro) + bool(look.outro))

    def mix(self, steps: list[Step], sounds: dict[str, str], loudness: float) -> None:
        """The video's sound once its picture is made (``video_sound.Mix``): voice lines at their times (a
        project's lines as one track, NARRATION), music and ambience under them, dipping while anyone speaks,
        effects as their scenes start, and the footage's own sound (in ``PICTURE``), brought to one loudness."""
        from row_bot.video_sound import AMBIENCE, AMBIENCE_VOLUME, EFFECT_VOLUME, EFFECTS, LEAD, Mix, Track

        laid = [step for step in steps if step.op == "sound"]
        if not laid and not self.voice_cues and not self.effect_cues:
            return
        tracks: list[Track] = []
        ducked = False
        original = 1.0
        for step in laid:
            if step.role == "original":
                original = 1.0 if step.volume is None else step.volume
                continue
            start = step.start or 0.0
            if start >= self.duration:
                raise EditError(f"A sound starts at {_seconds_text(start)} s, after the video ends "
                                f"({_seconds_text(self.duration)} s).")
            volume = step.volume if step.volume is not None else (1.0 if step.role == "voice" else 0.3)
            tracks.append(Track(sounds[step.source], at=start, volume=volume, bus=step.role))
            ducked = ducked or (step.role == "music" and step.duck)
        if self.voice_cues:
            tracks.append(Track(NARRATION))
        self.effects = []
        for number, (at, seconds, name) in enumerate(self.effect_cues, start=1):
            if name in EFFECTS:
                path = f"effect-{number}.wav"
                self.effects.append((path, name, at, seconds))
                begin = max(0.0, at - LEAD.get(name, 0.0))
            else:  # A sound file: as its scene starts.
                path, begin = sounds[name], at
            ambience = name in AMBIENCE
            tracks.append(Track(path, at=begin, volume=AMBIENCE_VOLUME if ambience else EFFECT_VOLUME,
                                bus="bed" if ambience else "effects"))
            ducked = ducked or ambience
        if self.audio:
            tracks.append(Track(PICTURE, volume=original, bus="original"))
        self.mixed = Mix(tracks=tuple(tracks), seconds=self.duration, duck=ducked, loudness=loudness)
        self.has_audio = True
        self.narrated = self.narrated or any(track.bus == "voice" for track in tracks)


def encoder_arguments(encoder: str) -> list[str]:
    if encoder == "libx264":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    return ["-c:v", encoder, "-b:v", "8M"]


def build_plan(
    inputs: list[InputVideo],
    steps: list[Step],
    output: str,
    *,
    graph_file: str = "graph.txt",
    graph_option: str = "-/filter_complex",
    encoder: str = "libx264",
    sounds: dict[str, str] | None = None,
    loudness: float | None = None,
    covers: dict[str, InputVideo] | None = None,
    mute: bool = False,
) -> Plan:
    """One ffmpeg run that makes the whole edit's picture: arguments, filter graph and overlay pictures; and, for a
    video given sound, its mix (``Plan.mix``, at *loudness* LUFS, -14 by default), the run then writing
    ``PICTURE``. *covers*: the b-roll its steps and scenes name (C4), by name. *mute*: made with no sound at all.

    The overlay sheet, the graph file and the output are relative to the working folder ffmpeg runs in.
    """
    from row_bot.video_sound import LOUDNESS

    # A project of title cards only needs no video: its scenes make every picture.
    cards_only = bool(steps) and steps[0].op == "scenes" and all(cut.input is None for cut in steps[0].scenes)
    if not inputs and not cards_only:
        raise EditError("Give at least one video to edit.")
    if len(inputs) > MAX_INPUTS:
        raise EditError(f"At most {MAX_INPUTS} videos can be joined in one edit.")
    sounds = sounds or {}
    missing = [name for name in sound_sources(steps) if name not in sounds]
    if missing:
        raise EditError(f"{missing[0]} isn't a sound file Row-Bot found.")
    summary = describe(steps, len(inputs))
    if len(inputs) == 1 and steps and steps[0].op == "trim" and inputs[0].seek is None:
        # One video trimmed first: only its trim is read, found by seeking (an hour's video for its 10 s).
        info = inputs[0].info
        start = min(max(0.0, steps[0].start or 0.0), info.duration)
        end = info.duration if steps[0].end is None else min(steps[0].end, info.duration)
        if end - start >= 0.05:
            inputs = [replace(inputs[0], info=replace(info, duration=end - start), seek=(start, end - start))]
            steps = steps[1:]
    size = CARD_SIZES.get(steps[0].aspect, CARD_SIZES["16:9"]) if cards_only else CARD_SIZES["16:9"]
    builder = _Builder(inputs, size=size, covers=covers)
    builder.start(inputs)
    for index, step in enumerate(steps):
        if index and step.op in RETIMING | {"zoom", "crop"}:
            # Words and enlargements noted so far have moved: the finished check reads the ones laid after.
            builder.texts, builder.enlarged = [], []
        getattr(builder, step.op)(step)
    if builder.audio and any(step.op == "sound" and step.clean for step in steps):
        audio = builder.label("a")  # The footage's own speech cleaned (C4), then brought to one loudness in the mix.
        builder.add(f"{builder.audio}{VOICE_CLEANUP}{audio}")
        builder.audio = audio
    own = [step.volume for step in steps if step.op == "sound" and step.role == "original"]
    if own and own[-1] == 0 and not builder.voice_cues and not builder.effect_cues \
            and all(step.role == "original" for step in steps if step.op == "sound"):
        mute = True  # Its sound taken out and nothing put in: no empty track is left.
    if mute:  # Its footage's own sound goes nowhere, and nothing is laid: the file has no sound at all.
        if builder.audio:
            builder.add(f"{builder.audio}anullsink")
        builder.audio, builder.has_audio = None, False
    else:
        builder.mix(steps, sounds, LOUDNESS if loudness is None else loudness)
    mixed = builder.mixed
    if mixed is not None:
        output = PICTURE
    video = builder.label("v")
    # One steady frame rate (sped-up parts would otherwise carry several times as many frames).
    builder.add(f"{builder.video}fps={_seconds_text(min(builder.fps, 60.0))},format=yuv420p{video}")
    builder.video = video
    args = ["-hide_banner", "-nostdin", "-y"]
    for item in inputs:
        args += concat_input_arguments(item.path) if item.concat else input_arguments(item.path, item.seek)
    for item, seconds in builder.cover_shots:
        args += cover_input_arguments(item, seconds, builder.fps)
    sheet = b""
    if builder.overlays:
        sheet, boxes = overlay_sheet([png for png, _label in builder.overlays])
        index = len(inputs) + len(builder.cover_shots)
        pieces = [builder.label("v") for _box in boxes]
        builder.lines[:0] = [f"[{index}:v]format=rgba,split={len(pieces)}{''.join(pieces)}"] + [
            f"{piece}crop={width}:{height}:{x}:{y}{label}"
            for piece, (x, y, width, height), (_png, label) in zip(pieces, boxes, builder.overlays)]
        args += ["-protocol_whitelist", "file", "-i", file_argument(OVERLAYS)]
    args += [graph_option, graph_file, "-map", builder.video]
    if builder.audio:
        args += ["-map", builder.audio]
    args += encoder_arguments(encoder) + ["-pix_fmt", "yuv420p", *COLOUR_TAGS]
    if mixed is not None:  # The picture, and the footage's own sound as cut, unchanged for the mix.
        args += ["-c:a", "pcm_s16le"] if builder.audio else ["-an"]
    else:
        args += ["-movflags", "+faststart"] + (["-c:a", "aac", "-b:a", "160k"] if builder.audio else ["-an"])
    args += ["-progress", "pipe:1", "-nostats", file_argument(output)]
    return Plan(args=args, graph=";\n".join(builder.lines), overlays=[png for png, _label in builder.overlays],
                duration=builder.duration, width=builder.width, height=builder.height,
                has_audio=bool(builder.audio) or mixed is not None, summary=summary, outputs=[output],
                marks=builder.marks, narrated=builder.narrated, review=builder.review, overlay_sheet=sheet,
                voices=[(moment, sounds[name]) for moment, name in builder.voice_cues], texts=builder.texts,
                enlarged=builder.enlarged, mix=mixed, sections=builder.sections, effects=builder.effects,
                spoken=builder.spoken, muted=mute)


def final_arguments(picture: str, mixed: str, output: str) -> list[str]:
    """One ffmpeg run that lays a video's mixed sound beside its picture, which is copied as it was made: the
    second part of a video given sound (``build_plan``)."""
    return ["-hide_banner", "-nostdin", "-y", *input_arguments(picture), *sound_input_arguments(mixed),
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", file_argument(output)]


def gif_arguments(source: str, output: str, *, width: int = 480, fps: int = 12) -> list[str]:
    """One ffmpeg run that makes a looping GIF of a finished video, with its own palette (clear colours)."""
    graph = (f"[0:v]fps={fps},scale={width}:-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];"
             "[b][p]paletteuse=dither=bayer:bayer_scale=4")
    return ["-hide_banner", "-nostdin", "-y", *input_arguments(source), "-filter_complex", graph, "-loop", "0",
            "-progress", "pipe:1", "-nostats", file_argument(output)]


def graph_option_for(version: str) -> str:
    """ffmpeg 7 reads a filter graph from a file with ``-/filter_complex``; older ones with ``-filter_complex_script``."""
    match = re.match(r"n?(\d+)\.", str(version or ""))
    return "-/filter_complex" if match and int(match.group(1)) >= 7 else "-filter_complex_script"


# ── Frames ──────────────────────────────────────────────────────────────────


def frame_times(duration: float, count: int, times: Iterable[float] | None = None) -> list[float]:
    """When to take each frame: the times asked for (within the video), else evenly spread."""
    if times:
        chosen = sorted({round(min(max(0.0, float(value)), max(0.0, duration - 0.05)), 3) for value in times})
        return chosen[:MAX_FRAMES]
    count = max(1, min(int(count or 1), MAX_FRAMES))
    return [round((index + 0.5) * duration / count, 3) for index in range(count)]


def frames_arguments(source: str, times: list[float], names: list[str], *, max_width: int = 0) -> list[str]:
    """One ffmpeg run that saves a still picture at each time (each time opens the video at that point)."""
    args = ["-hide_banner", "-nostdin", "-y"]
    for moment in times:
        args += ["-ss", _seconds_text(moment), *input_arguments(source)]
    for index, name in enumerate(names):
        args += ["-map", f"{index}:v:0", "-frames:v", "1"]
        if max_width:
            args += ["-vf", f"scale='min({max_width},iw)':-2"]
        args += ["-q:v", "3" if name.endswith(".jpg") else "1", file_argument(name)]
    return args


def stills_arguments(source: str, times: list[float], pattern: str, *, max_width: int = 0) -> list[str]:
    """One ffmpeg run that reads the video once and saves the first picture at or after each time, numbered
    (``review-%02d.jpg``): a short command however many pictures (one input per time would pass the process
    runner's limit on arguments)."""
    # The first picture read has no previous one (prev_t NAN): a time of 0 picks it too.
    chosen = "+".join(f"gte(t,{_seconds_text(moment)})*(isnan(prev_t)+lt(prev_t,{_seconds_text(moment)}))"
                      for moment in times)
    scale = f",scale='min({max_width},iw)':-2" if max_width else ""
    return ["-hide_banner", "-nostdin", "-y", *input_arguments(source), "-vf", f"select='{chosen}'{scale}",
            "-fps_mode", "vfr", "-q:v", "3", file_argument(pattern)]


def range_stills_arguments(source: str, times: list[float], pattern: str, *, max_width: int = 0,
                           crop: tuple[int, int, int, int] | None = None) -> list[str]:
    """One ffmpeg run that reads only the stretch from the first time to the last (found by seeking) and saves the
    first picture at or after each time, numbered in time order (``frame-%03d.jpg``): ``watch_video``'s frames.
    *crop*: (x, y, width, height) of the source picture, in its pixels, taken before scaling."""
    times = sorted(times)
    first = max(0.0, times[0])
    # After the seek the stretch's own times start at 0; the first picture read has no previous one (prev_t NAN).
    chosen = "+".join(f"gte(t,{_seconds_text(moment - first)})*(isnan(prev_t)+lt(prev_t,{_seconds_text(moment - first)}))"
                      for moment in times)
    cut = f",crop={crop[2]}:{crop[3]}:{crop[0]}:{crop[1]}" if crop else ""
    scale = f",scale='min({max_width},iw)':-2" if max_width else ""
    return ["-hide_banner", "-nostdin", "-y", *input_arguments(source, (first, times[-1] - first + 1.0)),
            "-vf", f"select='{chosen}'{cut}{scale}", "-fps_mode", "vfr", "-q:v", "3", file_argument(pattern)]


def sound_arguments(source: str, start: float, seconds: float, output: str) -> list[str]:
    """One ffmpeg run that saves *seconds* of the video's sound from *start* as 16 kHz mono WAV (32 KB a second)."""
    return ["-hide_banner", "-nostdin", "-y", *input_arguments(source, (max(0.0, start), seconds)), "-vn",
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", file_argument(output)]


def watch_clip_arguments(source: str, start: float, seconds: float, output: str, *, encoder: str,
                         sound: bool) -> list[str]:
    """One ffmpeg run that cuts *seconds* from *start* into a small MP4 (at most 720 high, H.264 and AAC) for a model
    that watches it: only the stretch asked about leaves the computer."""
    picture = (["-c:v", "libx264", "-preset", "veryfast", "-crf", "28"] if encoder == "libx264"
               else ["-c:v", encoder, "-b:v", "2M"])
    audio = ["-map", "0:a:0", "-c:a", "aac", "-b:a", "96k"] if sound else ["-an"]
    return ["-hide_banner", "-nostdin", "-y", *input_arguments(source, (max(0.0, start), seconds)),
            "-map", "0:v:0", *audio, "-vf", "scale=-2:'min(720,ih)'", "-pix_fmt", "yuv420p", *picture,
            "-movflags", "+faststart", file_argument(output)]


# ── Progress ────────────────────────────────────────────────────────────────

_PROGRESS = re.compile(r"out_time_(?:us|ms)=(\d+)")


def progress_seconds(output: str) -> float | None:
    """How far an encode has got, from the last ``-progress`` report in its output."""
    found = _PROGRESS.findall(output or "")
    return int(found[-1]) / 1_000_000 if found else None


def clock(seconds: float) -> str:
    """``0:42``, ``1:02:10``; a moment between whole seconds keeps its tenth (``0:01.5``)."""
    value = max(0.0, float(seconds))
    whole = round(value)
    if abs(value - whole) >= 0.05:
        minutes, rest = divmod(value, 60)
        hours, minutes = divmod(int(minutes), 60)
        return f"{hours}:{minutes:02d}:{rest:04.1f}" if hours else f"{minutes}:{rest:04.1f}"
    minutes, rest = divmod(int(whole), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{rest:02d}" if hours else f"{minutes}:{rest:02d}"
