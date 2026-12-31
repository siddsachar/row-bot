"""Video projects (5.3.1 B3): a video as scenes, versioned, shared by the Video panel and Row-Bot.

A project is its scenes in order. Each scene's footage is a piece of a video from its start to its
end (a recording, a video edit, a clip in the chat's files, the workspace or anywhere on this
computer, an AI shot) or a picture held with a slow push in (a photo, a screenshot, generated
art), with its speed, a zoom on a region, a card laid over its first seconds, and its line: the
words said over it, voiced in the person's chosen voice (or a voice file made with ``speak``) and, with captions on,
shown under it. Music (``make_music``, the person's own file, or music made to fit the cut: as long as the video,
its sections changing where the music cue does) plays under the whole video and dips while anyone speaks; a
montage's cuts can land on its beat. A scene's line may be a character's (``speaker``), said in that character's
voice (``Version.cast``, kept with the character in Library › Media), and a scene may carry effects and ambience
(``video_sound``) (C6).

A version is made in one shape (16:9, 1:1, 9:16 or 4:5; by default its first video's), and the same
version can be exported in the other shapes, each scene reframed on its zoom, or as a GIF. A made version's
publish kit (C10, ``video_publish``) is made for the platforms the person names. Every
scene fills the frame: a video of another shape is cropped around where the action is, never shown
with bars. A scene's ``fit`` (or the brand kit's framed look) sets its picture inset instead.

A new video of several scenes starts as a storyboard (C1): a logline, then each scene's footage type
(a clip, a picture, an AI shot, a card or a screen recording), what it shows, its frame, length, line and
music cue, with nothing made. A scene can be planned before its footage exists (an AI shot still to make);
the person approves, changes or comments on each scene, and making it renders the storyboard. Making a
version draws again only the scenes whose inputs changed: each scene's drawn footage is kept, keyed by a
hash of what it was drawn from (``video_studio.prepare``), and an unchanged scene is reused.

Every change is a new version, by the person or by Row-Bot with a note of what changed. Going
back is a new version too, so nothing is lost; approving a scene marks it on its version and makes
none. Making a version's video voices each line whose voice is missing or says other words, then
renders the whole version as one video edit that also gives it the finished check (``video_check``)
for the review card. The video is saved to the conversation's files like any edit.

Footage is used where it is: a workspace file, or a file elsewhere on this computer once the
person allows reading it by the approval level, is read in place when the video is made, never
copied into the chat, however large or long. The person is asked when such a file joins the
video; the project remembers that exact file and who allowed it (``Project.outside``), for this
project only, and any other file elsewhere asks again. Footage moved or deleted later is named by its scene.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import threading
import time
import uuid
import wave
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any, Literal

from row_bot import file_replace

logger = logging.getLogger(__name__)

PROJECT_ID = re.compile(r"vid-[0-9a-f]{8}")
SCENE_ID = re.compile(r"s[0-9a-f]{6}")
By = Literal["you", "row-bot"]
MAX_SCENES = 200
# Different videos and pictures one video uses (each is read in place, one at a time, into one clip).
MAX_SOURCES = 100
MAX_VERSIONS = 50
# A project keeps the videos of its newest made versions (S4); an older version's video can be made again.
KEPT_VIDEOS = 3
NOT_KEPT = ("Its video isn't kept (a project keeps the videos of its 3 newest made versions); it can be made again "
            "if the person wants to watch it.")
DELETED = "Its video was deleted; it can be made again if the person wants to watch it."
MAX_TITLE = 80
MAX_CARD = 120
MAX_LINE = 300
MAX_NOTE = 200
MAX_SHOWS = 200
MAX_CUE = 80
MAX_LOGLINE = 160
MAX_SPEAKER = 40
MAX_EFFECTS = 4
# B-roll a whole video lays over its scenes (C4): as many as one edit takes.
MAX_COVERS = 12
# Music made to fit a version's cut, instead of a music file.
FIT = "fit"
# A scene's footage: the person's own clip, a picture, an AI shot, a title card or a screen recording.
FOOTAGE = ("clip", "picture", "ai", "card", "screen")
FOOTAGE_WORDS = {"clip": "clip", "picture": "picture", "ai": "AI shot", "card": "title card",
                 "screen": "screen recording"}
SPEEDS = (0.25, 4.0)
SHAPES = ("16:9", "1:1", "9:16", "4:5")
# The kinds of video (G1): each a few defaults for its look (C5) and its words (C7), which a version's own choices
# override. A vertical short is 9:16 with big word captions on unless the video says otherwise, and ends without the
# brand kit's end card; a new film, YouTube video, vlog, explainer or demo opens with its title (its first scene's
# card, there to change); a YouTube video or an explainer lists its chapters. A vlog's clips have their pauses and
# fillers cut and their voice cleaned (C4).
RECIPES: dict[str, dict[str, Any]] = {
    "film": {"grade": "cinematic", "grain": True, "letterbox": True, "opening": True},
    "youtube": {"opening": True, "chapters": True},
    "vlog": {"opening": True, "caption_style": "clean", "tidy": True, "clean_voice": True},
    "montage": {"grade": "vivid", "transitions": "crossfade"},
    "explainer": {"opening": True, "chapters": True},
    "demo": {"opening": True},
    "short": {"grade": "vivid", "aspect": "9:16", "captions": True, "caption_style": "word", "end_card": False},
}
EXPORTS = SHAPES + ("gif",)
_FOLDER = "video-projects"
_LOCK = threading.RLock()
# How long a Stop, a deleted chat and quitting wait for the one line being said: what it cost is kept.
LINE_SECONDS = 5.0
StoppedBy = Literal["you", "newer", "conversation", "quit"]
# Exports asked for whose edit isn't saved with the version yet: (project, version number, shape).
_EXPORTS_STARTING: set[tuple[str, int, str]] = set()


class ProjectError(ValueError):
    """The change can't be made as asked; the message says why in plain words."""

    def __init__(self, message: str, *, stale: bool = False) -> None:
        super().__init__(message)
        self.stale = stale


@dataclass
class Scene:
    scene_id: str
    source: str
    start: float = 0.0
    end: float | None = None
    speed: float = 1.0
    zoom: list[float] | None = None
    # Its shot (V15, ``video_studio.SHOTS``), or "" for the camera that follows what was done.
    shot: str = ""
    card: str = ""
    line: str = ""
    # The voice file said over it (a file in the chat's files) and the words that file says.
    voice: str = ""
    voiced: str = ""
    # Who said it: the voice and speed Row-Bot voiced it in ("af_heart@1", or a cloud voice's, ``sound.CloudVoice``),
    # or "given" for a file made for it.
    voiced_as: str = ""
    # True: its whole picture inset on the brand colour; False: it fills the frame, cropped around the action; None:
    # the brand kit's framing (full by default).
    fit: bool | None = None
    # The storyboard (C1): its footage type (``FOOTAGE``), what it shows, a still for its card (a picture; empty:
    # a frame of its footage), its music cue, and whether the person approved it as it is.
    footage: str = ""
    shows: str = ""
    frame: str = ""
    cue: str = ""
    approved: bool = False
    # Its sound (C6): who says its line (a character, in its own voice; "" the narrator), and its effects and
    # ambience (``video_sound.EFFECTS``, or sound files in the chat by name).
    speaker: str = ""
    effects: list[str] = field(default_factory=list)
    # Its b-roll (C4): clips or pictures shown over its picture while its own sound goes on, each {"source", and
    # "start" and "end" (seconds from the scene's start) or "words" (while those words of it are said)}.
    cover: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Version:
    number: int
    at: float
    by: str
    note: str
    scenes: list[Scene]
    music: str = ""
    music_volume: float = 0.3
    # One voice file said over the whole video from its start (speak a script); its scenes' lines then
    # aren't said one by one.
    narration: str = ""
    captions: bool = False
    voice_lines: bool = True
    # Asked for with no sound at all: made without any, not even its clips' own. Its lines, voices, music and effects
    # stay with it, to be heard again once this is off.
    silent: bool = False
    # Its shape ("" keeps its first video's) and its other shapes or GIF, each an edit: shape -> edit id.
    aspect: str = ""
    exports: dict[str, str] = field(default_factory=dict)
    # Why an export in a shape didn't come out (shape -> words): it used to fail and say nothing (R5).
    export_problems: dict[str, str] = field(default_factory=dict)
    # The same for the person, in the Video panel: plain words, never a path or a program's own text.
    export_reasons: dict[str, str] = field(default_factory=dict)
    # Use the brand kit (its colour, captions, logo, intro and outro).
    brand: bool = True
    # This video's own voice and speed for its lines ("" and 0: the brand kit's).
    voice: str = ""
    voice_speed: float = 0.0
    # Making its video: "" (not yet), "voicing", "rendering" (edit_id follows the edit), "failed" or "stopped"
    # (before its edit started).
    status: str = ""
    edit_id: str = ""
    problem: str = ""
    # The Row-Bot process making it (``_run``) until its edit starts: one that ended is making nothing.
    run: str = ""
    # The storyboard's one line: what the video is.
    logline: str = ""
    # Its sound (C6): the voice each character speaks in (name -> voice), the mood of music made to fit its cut
    # (``music`` "fit"; "" the brand kit's), and its cuts on the music's beat.
    cast: dict[str, str] = field(default_factory=dict)
    music_mood: str = ""
    on_beat: bool = False
    # Its look (C5): its kind (``RECIPES``, "" none), then its own grade, grain, letterbox and transitions ("" and
    # None: the recipe's, else natural, none, none and cuts).
    recipe: str = ""
    grade: str = ""
    grain: bool | None = None
    letterbox: bool | None = None
    transitions: str = ""
    # How its captions look (C7, ``video_brand.CAPTION_STYLES``): "" the recipe's, else the brand kit's.
    caption_style: str = ""
    # Its clips' own speech (C4): pauses and fillers cut, and the voice cleaned (None: the recipe's).
    tidy: bool | None = None
    clean_voice: bool | None = None
    # How its recordings show what was done (C9, ``video_brand.CAMERAS``): "" the brand kit's.
    camera: str = ""
    # Its publish kit (C10, ``video_publish.make``): made when the person names a platform; {} none.
    publish: dict[str, Any] = field(default_factory=dict)


@dataclass
class Project:
    project_id: str
    conversation_id: str
    title: str
    created_at: float
    versions: list[Version] = field(default_factory=list)
    # The files outside the workspace this project may read, each allowed when it joined: {"path": its full path,
    # "by": who allowed it, "person", "reviewer" (Auto), "hands_off", or the person's "rule" or "chat_grant"}.
    outside: list[dict[str, str]] = field(default_factory=list)
    # The newest version the chat has seen (its own, or one its tool showed it): it changes no scenes it hasn't seen.
    seen: int = 0

    @property
    def latest(self) -> Version:
        return self.versions[-1]

    def version(self, number: int | None) -> Version | None:
        if number is None:
            return self.latest
        return next((item for item in self.versions if item.number == number), None)


def projects_root() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir() / _FOLDER


def _path(conversation_id: str, project_id: str) -> Path:
    from row_bot.tool_outputs import thread_folder_name

    return projects_root() / thread_folder_name(conversation_id) / f"{project_id}.json"


def _save(project: Project) -> None:
    path = _path(project.conversation_id, project.project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.part")
    partial.write_text(json.dumps(asdict(project)), encoding="utf-8", newline="\n")
    file_replace.replace(partial, path)


def _scene_from(data: dict[str, Any]) -> Scene:
    zoom = data.get("zoom")
    return Scene(
        scene_id=str(data["scene_id"]), source=str(data["source"]), start=float(data.get("start") or 0),
        end=None if data.get("end") is None else float(data["end"]), speed=float(data.get("speed") or 1),
        zoom=[float(value) for value in zoom][:4] if zoom else None, shot=_shot(data.get("shot")),
        card=str(data.get("card") or ""),
        line=str(data.get("line") or ""), voice=str(data.get("voice") or ""), voiced=str(data.get("voiced") or ""),
        voiced_as=str(data.get("voiced_as") or ""), fit=None if data.get("fit") is None else bool(data["fit"]),
        footage=str(data.get("footage") or "") if data.get("footage") in FOOTAGE else "",
        shows=str(data.get("shows") or ""), frame=str(data.get("frame") or ""), cue=str(data.get("cue") or ""),
        approved=bool(data.get("approved")), speaker=str(data.get("speaker") or ""),
        effects=[str(item) for item in data.get("effects") or []][:MAX_EFFECTS],
        cover=[dict(item) for item in data.get("cover") or [] if isinstance(item, dict)][:MAX_COVERS],
    )


def _shot(value: Any) -> str:
    from row_bot.video_studio import SHOTS

    return str(value) if value in SHOTS else ""


def _load(path: Path) -> Project | None:
    from row_bot import video_publish

    try:
        # Read under the lock saves take: on Windows a file open for reading refuses the save's replace.
        with _LOCK:
            data = json.loads(path.read_text(encoding="utf-8"))
        if not PROJECT_ID.fullmatch(str(data.get("project_id") or "")):
            return None
        versions = []
        for item in data.get("versions") or []:
            scenes = [_scene_from(scene) for scene in item.get("scenes") or []]
            versions.append(Version(
                number=int(item["number"]), at=float(item["at"]), by=str(item.get("by") or "row-bot"),
                note=str(item.get("note") or ""), scenes=scenes, music=str(item.get("music") or ""),
                music_volume=float(item.get("music_volume", 0.3)), narration=str(item.get("narration") or ""),
                captions=bool(item.get("captions")),
                voice_lines=bool(item.get("voice_lines", True)), silent=bool(item.get("silent")),
                status=str(item.get("status") or ""),
                aspect=str(item.get("aspect") or ""), brand=bool(item.get("brand", True)),
                voice=str(item.get("voice") or ""), voice_speed=float(item.get("voice_speed") or 0),
                exports={str(key): str(value) for key, value in (item.get("exports") or {}).items()
                         if key in EXPORTS},
                export_problems={str(key): str(value)[:300]
                                 for key, value in (item.get("export_problems") or {}).items() if key in EXPORTS},
                export_reasons={str(key): str(value)[:300]
                                for key, value in (item.get("export_reasons") or {}).items() if key in EXPORTS},
                edit_id=str(item.get("edit_id") or ""), problem=str(item.get("problem") or ""),
                run=str(item.get("run") or ""),
                logline=str(item.get("logline") or ""),
                cast={str(key): str(value) for key, value in (item.get("cast") or {}).items()},
                music_mood=str(item.get("music_mood") or ""), on_beat=bool(item.get("on_beat")),
                publish=video_publish.kit_from(item.get("publish")), **_finish_fields(item),
            ))
        if not versions:
            return None
        for version in versions:  # Cut off by a crash or a power cut: nothing makes it any more.
            if version.status in ("voicing", "rendering") and not version.edit_id and not _alive(version.run):
                version.status, version.problem = "stopped", CLOSED
        return Project(project_id=data["project_id"], conversation_id=str(data["conversation_id"]),
                       title=str(data.get("title") or "Video"), created_at=float(data["created_at"]),
                       versions=versions, outside=[{"path": str(item["path"]), "by": str(item.get("by") or "")}
                                                  for item in data.get("outside") or [] if isinstance(item, dict)],
                       # Saved before this was kept: its own newest version.
                       seen=int(data.get("seen") or max((item.number for item in versions if item.by == "row-bot"),
                                                        default=0)))
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def get(project_id: str, conversation_id: str | None = None) -> Project | None:
    """A project by id (in that conversation when one is named)."""
    if not PROJECT_ID.fullmatch(str(project_id or "")):
        return None
    root = projects_root()
    with _LOCK:  # Looked for under the lock too: on Windows a file being replaced isn't there for a moment.
        if conversation_id is not None:
            candidates = [_path(conversation_id, project_id)]
        else:
            candidates = list(root.glob(f"*/{project_id}.json")) if root.is_dir() else []
        for path in candidates:
            if path.is_file():
                project = _load(path)
                if project is not None and (conversation_id is None or project.conversation_id == conversation_id):
                    return project
    return None


def list_projects(conversation_id: str) -> list[Project]:
    """A conversation's projects, the most recently changed first."""
    folder = _path(conversation_id, "x").parent
    with _LOCK:  # As get: a file being replaced would be left out.
        found = [project for path in folder.glob("vid-*.json") if (project := _load(path)) is not None] \
            if folder.is_dir() else []
    return sorted(found, key=lambda project: -project.latest.at)


def using(conversation_id: str, refs: frozenset[str]) -> str:
    """The title of a video that one of these files of the chat is part of (its footage, stills, covers, voice,
    narration or music, in any version kept), or "". Each is found as making the video finds it."""
    from row_bot.media_sources import SourceError, find

    found: dict[str, bool] = {}
    for project in list_projects(conversation_id):
        for version in project.versions:
            for name in dict.fromkeys([version.music, version.narration, *(
                    name for scene in version.scenes for name in (
                        scene.source, scene.frame, scene.voice, *scene.effects,
                        *(str(shot.get("source") or "") for shot in scene.cover)))]):
                if not name:
                    continue
                if name not in found:
                    try:
                        media = find(name, conversation_id, kinds=None, allowed=frozenset())
                    except (SourceError, OSError, ValueError):  # Not a file of the chat, or one gone already.
                        media = []
                    found[name] = any(ref in refs for item in media for ref in (item.ref, *item.later_parts))
                if found[name]:
                    return project.title
    return ""


def delete_conversation(conversation_id: str) -> int:
    """Forget a deleted conversation's projects (their videos are its files and go with it)."""
    import shutil

    from row_bot import cloud_narration

    folder = _path(conversation_id, "x").parent
    stop_conversation(conversation_id, timeout=0)
    with _LOCK, cloud_narration._LOCK:  # Never between another thread's look at the chat and its write.
        if not folder.is_dir():
            return 0
        shutil.rmtree(folder, ignore_errors=True)
    return 1


# ── Changing a project ──────────────────────────────────────────────────────


def _text(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _number(value: Any, name: str, number: int) -> float | None:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ProjectError(f"Scene {number}: {name} must be a number of seconds.") from None
    if result != result or result < 0:
        raise ProjectError(f"Scene {number}: {name} must be 0 or more.")
    return round(result, 3)


def _kinds(sources: dict[str, int], conversation_id: str, allowed: dict[str, str],
           approvals: list[str] | None = None) -> dict[str, str]:
    """Each source's kind ("video" or "image"), checked (source -> its first scene's number). Files outside the
    workspace that this project wasn't allowed to read yet are asked about by the approval level, all in one
    question; once allowed, those exact files join *allowed* (the project's own: path -> who allowed it), and the
    approval line joins *approvals* for the tool's result (the chat's step shows who approved)."""
    from row_bot.media_sources import SourceError, outside_path, resolve

    asking: list[Path] = []
    for value, number in sources.items():
        try:
            path = outside_path(value, conversation_id)
        except SourceError as error:
            raise ProjectError(f"Scene {number}: {error}") from None
        if path is not None and str(path) not in allowed and path not in asking:
            asking.append(path)
    if asking:
        from row_bot.tools.filesystem_tool import outside_workspace_refusal

        from row_bot.tools.approval_gate import decided_by

        refusal, line = outside_workspace_refusal("read_file", asking, tool="video")
        if refusal:
            raise ProjectError(refusal)
        allowed.update({str(path): decided_by() or "person" for path in asking})
        if line and approvals is not None:
            approvals.append(line)
    kinds: dict[str, str] = {}
    for value, number in sources.items():
        try:
            found = resolve(value, conversation_id, allowed=frozenset(Path(item) for item in allowed))
        except SourceError as error:
            raise ProjectError(f"Scene {number}: {error}") from None
        if len(found) != 1:
            raise ProjectError(f"Scene {number}: {value} is several pictures: name one of them.")
        kinds[value] = found[0].kind
    return kinds


def _clean_scenes(raw: list[Any], conversation_id: str, before: list[Scene], allowed: dict[str, str],
                  approvals: list[str] | None = None) -> list[Scene]:
    """The scenes as given, checked; a scene that keeps its id keeps its voice while its line is the same, and its
    approval while nothing in it changed. A storyboard field left out (``None``) keeps the scene's own. A file
    outside the workspace the person allows reading joins *allowed*."""
    if not raw:
        raise ProjectError("A video needs at least one scene.")
    if len(raw) > MAX_SCENES:
        raise ProjectError(f"At most {MAX_SCENES} scenes fit in one video: join some.")
    from row_bot.video_editing import CARD_SECONDS
    from row_bot.video_sound import effect_words

    named: dict[str, int] = {}
    for number, item in enumerate(raw, start=1):
        data = item if isinstance(item, dict) else dict(item)
        covering = [_text(shot.get("source"), 512) for shot in data.get("cover") or [] if isinstance(shot, dict)]
        for value in (_text(data.get("source"), 512), _text(data.get("frame"), 512), *covering):
            if value:
                named.setdefault(value, number)
    if len(named) > MAX_SOURCES:
        raise ProjectError(f"A video can use at most {MAX_SOURCES} different videos and pictures: join some first.")
    kinds = _kinds(named, conversation_id, allowed, approvals)
    known = {scene.scene_id: scene for scene in before}
    scenes: list[Scene] = []
    for number, item in enumerate(raw, start=1):
        data = item if isinstance(item, dict) else dict(item)
        scene_id = str(data.get("scene_id") or "")
        if not SCENE_ID.fullmatch(scene_id) or any(scene.scene_id == scene_id for scene in scenes):
            scene_id = f"s{uuid.uuid4().hex[:6]}"
        source = _text(data.get("source"), 512)
        card = _text(data.get("card"), MAX_CARD)
        old = known.get(scene_id)

        def kept(key: str, limit: int) -> str:
            return _text(data[key], limit) if data.get(key) is not None else getattr(old, key) if old else ""

        shows, cue, frame = kept("shows", MAX_SHOWS), kept("cue", MAX_CUE), kept("frame", 512)
        speaker = kept("speaker", MAX_SPEAKER)
        shot = kept("shot", 16)  # "" none: the camera follows what was done.
        if shot and _shot(shot) != shot:
            from row_bot.video_studio import SHOTS

            raise ProjectError(f"Scene {number}: its shot is one of {', '.join(SHOTS)}, or none.")
        # Effects left out keep the scene's own; a new scene's are those its music cue names ("rain, then thunder").
        effects = (_effects(data["effects"], number) if data.get("effects") is not None
                   else list(old.effects) if old else effect_words(cue))
        cover = (_covers(data["cover"], number) if data.get("cover") is not None
                 else [dict(shot) for shot in old.cover] if old else [])
        given = kept("footage", 16)
        if given and given not in FOOTAGE:
            raise ProjectError(f"Scene {number}: its footage is one of clip, picture, ai, card or screen.")
        if frame and kinds.get(frame, "image") != "image":
            raise ProjectError(f"Scene {number}: its frame is a picture, not {frame}.")
        picture = kinds.get(source) == "image"
        if source:
            footage = ("picture" if picture else given if given in ("clip", "ai", "screen")
                       else "screen" if source.startswith("rec-") else "clip")
        else:  # A title card, or footage still to make (planned on a storyboard).
            footage = given or "card"
        if not source and footage == "card" and not card:
            raise ProjectError(f"Scene {number}: name its footage (a video or picture: a recording rec-…, an edit "
                               "edit-…, a file in this chat, a workspace path or a full path), give it a card to "
                               "make it a title card, or plan it: its footage type and what it shows.")
        start = _number(data.get("start"), "start", number) or 0.0
        end = _number(data.get("end"), "end", number)
        line = _text(data.get("line"), MAX_LINE)
        if not source and footage != "card" and not (shows or line):
            raise ProjectError(f"Scene {number}: say what it shows, so its {FOOTAGE_WORDS[footage]} can be made.")
        if not source:  # A title card (its card on the brand's colour, end seconds long), or planned footage.
            start, end = 0.0, CARD_SECONDS if end is None and footage == "card" else end
        elif picture:  # A picture: held end seconds (by default its line's length), pushed in slowly.
            start = 0.0
        if end is not None and end - start < 0.1:
            raise ProjectError(f"Scene {number}: it ends before it starts.")
        speed = 1.0 if picture else float(data.get("speed") or 1)
        if not SPEEDS[0] <= speed <= SPEEDS[1]:
            raise ProjectError(f"Scene {number}: speed is {SPEEDS[0]:g} to {SPEEDS[1]:g} (2 = twice as fast).")
        zoom = data.get("zoom")
        if zoom:
            try:
                x, y, width, height = (min(1.0, max(0.0, float(value))) for value in zoom)
            except (TypeError, ValueError):
                raise ProjectError(f"Scene {number}: zoom is [x, y, width, height], each 0 to 1.") from None
            zoom = None if width >= 0.999 and height >= 0.999 else [x, y, max(width, 0.05), max(height, 0.05)]
        voice = _text(data.get("voice"), 200)
        if voice and (old is None or voice != old.voice):
            voiced, voiced_as = line, "given"  # A voice file made for this line with speak.
        elif old is not None and old.voice and old.voiced == line:
            voice, voiced, voiced_as = old.voice, old.voiced, old.voiced_as
        else:
            voice, voiced, voiced_as = "", "", ""
        # The Video panel doesn't send fit, so a scene it edits keeps its own; the video tool always sends it.
        fit = (None if data["fit"] is None else bool(data["fit"])) if "fit" in data else old.fit if old else None
        scene = Scene(scene_id=scene_id, source=source, start=start, end=end,
                      speed=round(speed, 3) if source else 1.0,
                      zoom=(zoom or None) if source else None, shot=shot if source else "", card=card, line=line,
                      voice=voice,
                      voiced=voiced, voiced_as=voiced_as, fit=fit if source else None, footage=footage,
                      shows=shows, frame=frame, cue=cue, speaker=speaker, effects=effects, cover=cover)
        scene.approved = old is not None and old.approved and _same(scene, old)
        scenes.append(scene)
    if sum(len(scene.cover) for scene in scenes) > MAX_COVERS:
        raise ProjectError(f"At most {MAX_COVERS} b-roll shots fit in one video.")
    return scenes


def _covers(given: Any, number: int) -> list[dict[str, Any]]:
    """A scene's b-roll as given, checked (C4): each a clip or picture, shown from start to end (seconds from the
    scene's start) or while its words are said."""
    shots: list[dict[str, Any]] = []
    for item in given or []:
        data = item if isinstance(item, dict) else dict(item)
        source, words = _text(data.get("source"), 512), _text(data.get("words"), MAX_LINE)
        start = _number(data.get("start"), "its b-roll's start", number)
        end = _number(data.get("end"), "its b-roll's end", number)
        if not source:
            raise ProjectError(f"Scene {number}: its b-roll needs its source, a clip or a picture.")
        if not words and (start is None or end is None or end - start < 0.1):
            raise ProjectError(f"Scene {number}: its b-roll needs when: start and end (seconds from the scene's "
                               "start), or the words it shows over.")
        shots.append({"source": source, "words": words} if words else {"source": source, "start": start, "end": end})
    return shots


def _effects(given: Any, number: int) -> list[str]:
    """A scene's effects as given, checked: built-in effects by name, or sound files in the chat."""
    from row_bot.video_sound import EFFECTS, SOUND_SUFFIXES

    found: list[str] = []
    for item in given or []:
        name = _text(item, 120)
        if name.casefold() in EFFECTS:
            name = name.casefold()
        elif not name.casefold().endswith(SOUND_SUFFIXES):
            raise ProjectError(f"Scene {number}: its effects are {', '.join(EFFECTS)}, or sound files in this chat "
                               f"by name ({name} is neither).")
        if name and name not in found:
            found.append(name)
    if len(found) > MAX_EFFECTS:
        raise ProjectError(f"Scene {number}: at most {MAX_EFFECTS} effects fit in one scene.")
    return found


# What a scene is: a change to any of these is a change to the scene (its approval goes, and the panel marks it).
CONTENT = ("source", "start", "end", "speed", "zoom", "shot", "card", "line", "fit", "footage", "shows", "frame", "cue",
           "speaker", "effects", "cover")


def _same(scene: Scene, other: Scene) -> bool:
    return all(getattr(scene, key) == getattr(other, key) for key in CONTENT)


def _grants(allowed: dict[str, str]) -> list[dict[str, str]]:
    return [{"path": path, "by": by} for path, by in sorted(allowed.items())]


def _aspect(value: Any) -> str:
    text = str(value or "").strip()
    if text and text not in SHAPES:
        raise ProjectError(f"A video's shape is {', '.join(SHAPES)}, or empty for its first video's.")
    return text


WORK_SPEED = 4.0


def scenes_from_beats(recording_id: str, conversation_id: str) -> list[dict[str, Any]]:
    """A recording's scenes from the beats marked while it recorded (5.3.1 B4): ``live`` stretches as they
    happened, ``work`` stretches sped up (with their badge), ``cut`` stretches left out; before the first
    beat counts as live. Each scene's title is its beat's note, and its line the beat's line. A recording with no
    beats marked has a scene for each burst of what was done in it (``video_screen.bursts``, C9)."""
    from row_bot import recordings

    record = recordings.get(recording_id)
    if record is None or record.conversation_id != conversation_id:
        raise ProjectError(f"{recording_id} isn't a recording in this chat.")
    if record.problem == "deleted":
        raise ProjectError(f"{recording_id}'s video was deleted.")
    if record.status != "saved":
        raise ProjectError(f"{recording_id} has no saved video yet.")
    marks = sorted((float(at), str(kind), str(note), str(line[0]) if line else "")
                   for at, kind, note, *line in record.beats)
    if not marks:  # None marked (a screen recording, say): a scene for each burst of what was done (C9).
        from row_bot import video_screen

        marks = video_screen.bursts(record.actions, record.duration_seconds)
    if not marks or marks[0][0] > 0.05:
        marks.insert(0, (0.0, "live", "", ""))
    scenes: list[dict[str, Any]] = []
    for index, (start, kind, note, line) in enumerate(marks):
        end = marks[index + 1][0] if index + 1 < len(marks) else None
        if kind == "cut" or (end is not None and end - start < 0.1):
            continue
        scenes.append({"source": recording_id, "start": round(start, 2), "end": None if end is None else round(end, 2),
                       "speed": WORK_SPEED if kind == "work" else 1.0, "card": note[:MAX_CARD],
                       "line": line[:MAX_LINE]})
    if not scenes:
        raise ProjectError(f"Every part of {recording_id} is marked cut: nothing is left to show.")
    return scenes


def _finish_fields(data: dict[str, Any]) -> dict[str, Any]:
    """A saved version's look (C5), each choice it still knows (a project saved before C5 has none)."""
    from row_bot.video_brand import CAMERAS, CAPTION_STYLES
    from row_bot.video_editing import GRADES, TRANSITIONS

    def either(key: str) -> bool | None:
        return None if data.get(key) is None else bool(data[key])

    def known(key: str, allowed: Any) -> str:
        return str(data.get(key) or "") if data.get(key) in allowed else ""

    return {"recipe": known("recipe", RECIPES), "grade": known("grade", GRADES), "grain": either("grain"),
            "letterbox": either("letterbox"), "transitions": known("transitions", TRANSITIONS),
            "caption_style": known("caption_style", CAPTION_STYLES), "tidy": either("tidy"),
            "clean_voice": either("clean_voice"), "camera": known("camera", CAMERAS)}


def _choice(value: Any, allowed: tuple[str, ...] | dict[str, Any], name: str) -> str:
    text = str(value or "").strip().casefold()
    if text and text not in allowed:
        raise ProjectError(f"{name} is {', '.join(allowed)}, or empty.")
    return text


def _look(values: dict[str, Any]) -> dict[str, Any]:
    """A version's look as given (C5), checked; a choice left out (None) isn't among them."""
    from row_bot.video_brand import CAMERAS, CAPTION_STYLES
    from row_bot.video_editing import GRADES, TRANSITIONS

    checked: dict[str, Any] = {}
    for key, allowed, name in (("recipe", RECIPES, "The kind of video"), ("grade", GRADES, "The grade"),
                               ("transitions", TRANSITIONS, "Transitions"),
                               ("caption_style", CAPTION_STYLES, "The caption style"),
                               ("camera", CAMERAS, "The camera")):
        if values.get(key) is not None:
            checked[key] = _choice(values[key], allowed, name)
    for key in ("grain", "letterbox", "tidy", "clean_voice"):
        if values.get(key) is not None:
            checked[key] = bool(values[key])
    return checked


LOOK = ("recipe", "grade", "grain", "letterbox", "transitions", "caption_style", "tidy", "clean_voice", "camera")


def talk_of(version: Version) -> tuple[bool, bool]:
    """Whether a version's clips have their pauses and fillers cut, and their voice cleaned (C4): its own choice,
    else its recipe's."""
    kind = RECIPES.get(version.recipe, {})
    return (kind.get("tidy", False) if version.tidy is None else version.tidy,
            kind.get("clean_voice", False) if version.clean_voice is None else version.clean_voice)


def _talks(scene: Scene) -> bool:
    """A scene carried by its own clip's speech: a clip with no line said over it."""
    return bool(scene.source) and not scene.line and footage_of(scene) == "clip"


def hears(version: Version) -> bool:
    """Whether making a version needs the local speech model (C4): pauses cut from a clip's speech, or b-roll laid
    at its words."""
    return any(_talks(scene) and (talk_of(version)[0] or any(shot.get("words") for shot in scene.cover))
               for scene in version.scenes)


def caption_style_of(version: Version) -> str:
    """How a version's captions look (C7): its own style, else its recipe's, else the brand kit's (a dark box
    without it)."""
    from row_bot import video_brand

    return (version.caption_style or RECIPES.get(version.recipe, {}).get("caption_style")
            or (video_brand.load().captions if version.brand else "box"))


# YouTube reads chapters from a description only when there are at least three, the first at 0:00, each at least
# ten seconds long.
CHAPTER_SECONDS, FEWEST_CHAPTERS = 10.0, 3


def chapters(version: Version, title: str, marks: list[float], seconds: float) -> list[tuple[float, str]]:
    """A made video's chapters (C7): where each scene with a card starts, by its card, the first at 0:00 (the
    video's title when its first scene has no card); none that YouTube would refuse."""
    found = [(marks[index], scene.card) for index, scene in enumerate(version.scenes)
             if scene.card and index < len(marks)]
    if not found or found[0][0] > 0.05 + (marks[0] if marks else 0.0):
        found.insert(0, (0.0, title))
    found[0] = (0.0, found[0][1])
    kept: list[tuple[float, str]] = []
    for at, name in found:
        if not kept or at - kept[-1][0] >= CHAPTER_SECONDS:
            kept.append((float(int(at)), name))
    if kept and seconds - kept[-1][0] < CHAPTER_SECONDS:
        kept.pop()
    return kept if len(kept) >= FEWEST_CHAPTERS else []


def finish_of(version: Version) -> Any:
    """How a version's video is finished (``video_editing.Finish``): its own choices, else its recipe's."""
    from row_bot.video_editing import Finish

    kind = RECIPES.get(version.recipe, {})
    return Finish(grade=version.grade or kind.get("grade", "natural"),
                  grain=kind.get("grain", False) if version.grain is None else version.grain,
                  letterbox=kind.get("letterbox", False) if version.letterbox is None else version.letterbox,
                  transition=version.transitions or kind.get("transitions", "cut"))


_CHANGED = ("This video was changed since you last saw it (it's version {number} now), so nothing was changed. See it "
            "with action status, then make your change on the scenes as they are there.")


def _seen_scenes(project: Project) -> bool:
    """Whether the latest version's scenes are the ones the chat last saw."""
    known = project.version(project.seen)
    return known is not None and [scene.scene_id for scene in known.scenes] == [
        scene.scene_id for scene in project.latest.scenes] and all(map(_same, known.scenes, project.latest.scenes))


def show_chat(project: Project, number: int) -> None:
    """The chat was shown this version, so it may change its scenes."""
    with _LOCK:
        fresh = get(project.project_id, project.conversation_id)
        if fresh is not None and fresh.seen < number:
            fresh.seen = number
            _save(fresh)


def _add_version(project: Project, version: Version) -> Version:
    # The chat knows its own version, unless it was made on one it hasn't seen: other calls of the same step were
    # written before it could have.
    if version.by == "row-bot" and (not project.versions or project.seen == project.latest.number):
        project.seen = version.number
    project.versions.append(version)
    del project.versions[:-MAX_VERSIONS]
    _save(project)
    return version


def _music(value: Any) -> str:
    """A version's music: a music file by name, ``FIT`` (music made to fit its cut), or "" for none."""
    text = _text(value, 200)
    return FIT if text.casefold() == FIT else text


def _mood(value: Any) -> str:
    """The mood of a version's music made to fit, or "" for the brand kit's."""
    from row_bot import video_brand

    text = str(value or "").strip()
    if text and text not in video_brand.MOODS:
        raise ProjectError(f"The music's mood is {', '.join(video_brand.MOODS)}, or empty for the brand kit's.")
    return text


def _named(table: dict[str, str], name: str) -> str:
    return next((value for key, value in table.items() if key.casefold() == name.casefold()), "")


def _cast(scenes: list[Scene], given: dict[str, Any] | None, before: dict[str, str], narrator: str,
          kept: list[str] | None = None) -> dict[str, str]:
    """The voice each character speaks in (G4): the one given now (kept with the character in Library › Media, so
    its lines in every video use it; its name joins *kept*), else the one this video gave it, else its saved one, else
    one picked for it, unlike the narrator's (the version's own *narrator* voice, else the kit's or Settings') and
    every other character's. A voice per name, as written."""
    import hashlib

    from row_bot import media_library
    from row_bot.tts import VOICE_CATALOG

    chosen: dict[str, str] = {}
    for name, value in (given or {}).items():
        name, value = _text(name, MAX_SPEAKER), str(value or "").strip()
        if name and value:
            if value not in VOICE_CATALOG:
                raise ProjectError(f"There's no voice called {value} for {name}. Voices: "
                                   f"{', '.join(sorted(VOICE_CATALOG))}.")
            chosen[name] = value
    named: dict[str, str] = {}  # One voice per character, however its name is written: the first spelling.
    for name in [*(scene.speaker for scene in scenes if scene.speaker), *chosen]:
        named.setdefault(name.casefold(), name)
    speakers = list(named.values())
    if not speakers:
        return {}
    cast: dict[str, str] = {}
    for name in speakers:
        if found := _named(chosen, name):
            if media_library.keep_character_voice(name, found) and kept is not None:
                kept.append(name)
        else:
            found = _named(before, name) or media_library.character_voice(name)
        cast[name] = found if found in VOICE_CATALOG else ""
    voices = sorted(VOICE_CATALOG)
    picking = [name for name, found in cast.items() if not found]
    said = _speaking_voice(narrator) if picking else ""
    for name in picking:
        taken = {said, *cast.values()}
        first = int(hashlib.sha256(name.casefold().encode()).hexdigest()[:8], 16) % len(voices)
        cast[name] = next((voices[(first + step) % len(voices)] for step in range(len(voices))
                           if voices[(first + step) % len(voices)] not in taken), voices[first])
    return cast


def _speaking_voice(voice: str) -> str:
    """The voice that says a version's lines (its own, else the brand kit's, else the one chosen in Settings)."""
    from row_bot import tts, video_brand

    return voice or video_brand.load().voice or tts.TTSService().voice


def create(conversation_id: str, title: str, scenes: list[Any], *, music: str = "", music_volume: float = 0.3,
           narration: str = "", captions: bool | None = False, voice_lines: bool = True, aspect: str = "",
           brand: bool = True,
           by: By = "row-bot", note: str = "", voice: str = "", voice_speed: float | None = None,
           logline: str = "", approvals: list[str] | None = None, cast: dict[str, Any] | None = None,
           music_mood: str = "", on_beat: bool = False, kept: list[str] | None = None,
           look: dict[str, Any] | None = None, silent: bool = False) -> Project:
    """A new project with its first version; the approval lines of reading files outside the workspace join
    *approvals*, and the characters whose voice was kept with them in Library › Media join *kept*. *look*: its
    recipe, grade, grain, letterbox, transitions and caption style (C5, C7), each left out for the recipe's; its
    captions, None for the recipe's. *silent*: made with no sound at all, whatever else it's given."""
    conversation = str(conversation_id or "").strip()
    if not conversation:
        raise ProjectError("Video projects belong to a conversation.")
    with _LOCK:
        allowed: dict[str, str] = {}
        finish = _look(look or {})
        kind = RECIPES.get(finish.get("recipe", ""), {})
        aspect = aspect or kind.get("aspect", "")
        captions = kind.get("captions", False) if captions is None else captions
        if kind.get("opening") and scenes and _text(title, MAX_CARD):  # It opens with its title, there to change.
            first = scenes[0] if isinstance(scenes[0], dict) else dict(scenes[0])
            if not _text(first.get("card"), MAX_CARD):
                scenes = [{**first, "card": _text(title, MAX_CARD)}, *scenes[1:]]
        cleaned = _clean_scenes(scenes, conversation, [], allowed, approvals)
        chosen = _voice(voice)
        project = Project(project_id=f"vid-{uuid.uuid4().hex[:8]}", conversation_id=conversation,
                          title=_text(title, MAX_TITLE) or "Video", created_at=time.time(), outside=_grants(allowed))
        version = Version(number=1, at=time.time(), by=by, note=_text(note, MAX_NOTE) or "First version",
                          scenes=cleaned, music=_music(music),
                          music_volume=_volume(music_volume), narration=_text(narration, 200), captions=bool(captions),
                          voice_lines=bool(voice_lines), silent=bool(silent), aspect=_aspect(aspect), brand=bool(brand),
                          voice=chosen, voice_speed=_voice_speed(voice_speed),
                          logline=_text(logline, MAX_LOGLINE), music_mood=_mood(music_mood), on_beat=bool(on_beat),
                          cast=_cast(cleaned, cast, {}, chosen, kept), **finish)
        _add_version(project, version)
    logger.info("Video project created (%d scenes)", len(version.scenes))
    return project


def _voice(value: Any) -> str:
    from row_bot import video_brand

    try:
        return video_brand.narration_voice(value)
    except video_brand.BrandError as error:
        raise ProjectError(str(error)) from None


def _voice_speed(value: Any) -> float:
    """A video's own speed for its lines, or 0 for the brand kit's."""
    from row_bot import video_brand

    if value in (None, "", 0):
        return 0.0
    try:
        return video_brand.narration_speed(value)
    except video_brand.BrandError as error:
        raise ProjectError(str(error)) from None


def _volume(value: Any) -> float:
    try:
        return round(min(1.0, max(0.0, float(value))), 3)
    except (TypeError, ValueError):
        return 0.3


def change(project: Project, *, by: By, note: str = "", base: int | None = None, scenes: list[Any] | None = None,
           title: str | None = None, music: str | None = None, music_volume: float | None = None,
           narration: str | None = None, captions: bool | None = None, voice_lines: bool | None = None, aspect: str | None = None,
           brand: bool | None = None, voice: str | None = None, voice_speed: float | None = None,
           logline: str | None = None, approvals: list[str] | None = None, cast: dict[str, Any] | None = None,
           music_mood: str | None = None, on_beat: bool | None = None, kept: list[str] | None = None,
           look: dict[str, Any] | None = None, silent: bool | None = None) -> Version:
    """A new version with these changes; ``base`` is the version they were made on (refused when it isn't the
    latest, so two editors never overwrite each other). Row-Bot's scenes are refused when they were changed since the
    chat last saw them; anything else it changes lands on the latest version. Approval lines and kept voices join
    *approvals* and *kept*, as in ``create``; *look* changes the choices it names (C5). *silent* left out, giving the
    video music, a narration or its voice lines is asking to hear them."""
    finish = _look(look or {})
    if silent is None and (music or narration or voice_lines):
        silent = False
    with _LOCK:
        fresh = get(project.project_id, project.conversation_id)
        if fresh is None:
            raise ProjectError("This video project is no longer here.")
        latest = fresh.latest
        if base is not None and base != latest.number:
            raise ProjectError(f"The video changed meanwhile (now version {latest.number}): look again, then change "
                               "it.", stale=True)
        if by == "row-bot" and scenes is not None and not _seen_scenes(fresh):
            raise ProjectError(_CHANGED.format(number=latest.number), stale=True)
        if title is not None and _text(title, MAX_TITLE):
            fresh.title = _text(title, MAX_TITLE)
        allowed = {item["path"]: item["by"] for item in fresh.outside}
        version = Version(
            number=latest.number + 1, at=time.time(), by=by, note=_text(note, MAX_NOTE) or "Changed",
            scenes=(_clean_scenes(scenes, fresh.conversation_id, latest.scenes, allowed, approvals)
                    if scenes is not None
                    else [Scene(**asdict(scene)) for scene in latest.scenes]),
            music=latest.music if music is None else _music(music),
            music_volume=latest.music_volume if music_volume is None else _volume(music_volume),
            narration=latest.narration if narration is None else _text(narration, 200),
            captions=latest.captions if captions is None else bool(captions),
            voice_lines=latest.voice_lines if voice_lines is None else bool(voice_lines),
            silent=latest.silent if silent is None else bool(silent),
            aspect=latest.aspect if aspect is None else _aspect(aspect),
            brand=latest.brand if brand is None else bool(brand),
            voice=latest.voice if voice is None else _voice(voice),
            voice_speed=latest.voice_speed if voice_speed is None else _voice_speed(voice_speed),
            logline=latest.logline if logline is None else _text(logline, MAX_LOGLINE),
            music_mood=latest.music_mood if music_mood is None else _mood(music_mood),
            on_beat=latest.on_beat if on_beat is None else bool(on_beat),
            **{**{key: getattr(latest, key) for key in LOOK}, **finish},
        )
        version.cast = _cast(version.scenes, cast, latest.cast, version.voice, kept)
        fresh.outside = _grants(allowed)
        _add_version(fresh, version)
        project.title, project.versions, project.outside = fresh.title, fresh.versions, fresh.outside
    return version


def restore(project: Project, number: int, *, by: By) -> Version:
    """Back to an earlier version, as a new version (so going back can be undone too). Row-Bot goes back only from a
    version the chat has seen."""
    old = project.version(number)
    if old is None:
        raise ProjectError(f"Version {number} isn't kept any more.")
    with _LOCK:
        fresh = get(project.project_id, project.conversation_id) or project
        if by == "row-bot" and fresh.seen != fresh.latest.number:
            raise ProjectError(_CHANGED.format(number=fresh.latest.number), stale=True)
        version = Version(number=fresh.latest.number + 1, at=time.time(), by=by, note=f"Back to version {number}",
                          scenes=[Scene(**asdict(scene)) for scene in old.scenes], music=old.music,
                          music_volume=old.music_volume, narration=old.narration, captions=old.captions,
                          voice_lines=old.voice_lines, silent=old.silent,
                          aspect=old.aspect, exports=dict(old.exports), brand=old.brand, voice=old.voice,
                          voice_speed=old.voice_speed, logline=old.logline, cast=dict(old.cast),
                          music_mood=old.music_mood, on_beat=old.on_beat,
                          status="rendering" if old.edit_id else "", edit_id=old.edit_id,
                          **{key: getattr(old, key) for key in LOOK})
        _add_version(fresh, version)
        project.versions = fresh.versions
    return version


def changed_scenes(project: Project, version: Version) -> list[str]:
    """The scenes this version added or changed against the one before it (the panel highlights them)."""
    before = project.version(version.number - 1)
    if before is None:
        return []
    old = {scene.scene_id: scene for scene in before.scenes}
    return [scene.scene_id for scene in version.scenes
            if scene.scene_id not in old or not _same(scene, old[scene.scene_id])]


def storyboard(version: Version) -> bool:
    """A version not made, nor being made: a storyboard (C1). A new video of several scenes starts as one."""
    return not version.status and not version.edit_id


def approve(project: Project, scene_ids: list[str], approved: bool, *, base: int) -> Version:
    """The person approves scenes of the latest version as they are (or takes it back): marked on that version,
    which stays the same version (nothing in the video changed). Refused when it isn't the latest."""
    with _LOCK:
        fresh = get(project.project_id, project.conversation_id)
        if fresh is None:
            raise ProjectError("This video project is no longer here.")
        latest = fresh.latest
        if base != latest.number:
            raise ProjectError(f"The video changed meanwhile (now version {latest.number}): look again.", stale=True)
        chosen = set(scene_ids)
        if not chosen <= {scene.scene_id for scene in latest.scenes}:
            raise ProjectError("Those scenes aren't in this version.")
        for scene in latest.scenes:
            if scene.scene_id in chosen:
                scene.approved = bool(approved)
        _save(fresh)
        project.versions = fresh.versions
    return latest


def footage_of(scene: Scene) -> str:
    """A scene's footage type: its own, else (a project saved before storyboards) told from its source."""
    from row_bot.media_sources import IMAGE_SUFFIXES

    if scene.footage or not scene.source:
        return scene.footage or "card"
    return ("screen" if scene.source.startswith("rec-")
            else "picture" if Path(scene.source).suffix.casefold() in IMAGE_SUFFIXES else "clip")


def planned(version: Version) -> list[tuple[int, Scene]]:
    """The scenes whose footage is still to make (an AI shot, a picture, a clip or a recording planned on the
    storyboard): (scene number, scene)."""
    return [(number, scene) for number, scene in enumerate(version.scenes, start=1)
            if not scene.source and scene.footage not in ("", "card")]


def planned_words(missing: list[tuple[int, Scene]]) -> str:
    shown = ", ".join(f"scene {number} ({FOOTAGE_WORDS[scene.footage]}: {scene.shows or scene.line})"
                      for number, scene in missing[:5])
    more = f" and {len(missing) - 5} more" if len(missing) > 5 else ""
    return (f"No footage yet: {shown}{more}. Make it first (generate_video, generate_image, browser_record, or the "
            "person's own file), then change those scenes with its source.")


# ── Making the video ────────────────────────────────────────────────────────


def _update(project: Project, number: int, **changes: Any) -> None:
    with _LOCK:
        fresh = get(project.project_id, project.conversation_id)
        if fresh is None:
            return
        version = fresh.version(number)
        if version is None:
            return
        for name, value in changes.items():
            setattr(version, name, value)
        _save(fresh)


def _voiced(project: Project, number: int, scene: Scene) -> None:
    """Keep one scene's voice as soon as it is made: a line paid for is there whatever happens to the next."""
    with _LOCK:
        fresh = get(project.project_id, project.conversation_id)
        version = fresh.version(number) if fresh is not None else None
        kept = next((item for item in version.scenes if item.scene_id == scene.scene_id), None) if version else None
        if fresh is None or kept is None or kept.line != scene.line:
            return
        kept.voice, kept.voiced, kept.voiced_as = scene.voice, scene.voiced, scene.voiced_as
        _save(fresh)


def _set_export(project: Project, number: int, shape: str, *, edit_id: str = "", problem: str = "",
                reason: str = "") -> None:
    """One shape's export, its problem (and the *reason* the person reads), or neither; the other shapes' stay, also when two end at once."""
    with _LOCK:
        fresh = get(project.project_id, project.conversation_id)
        version = fresh.version(number) if fresh is not None else None
        if version is None:
            return
        exports = {key: value for key, value in version.exports.items() if key != shape}
        problems = {key: value for key, value in version.export_problems.items() if key != shape}
        reasons = {key: value for key, value in version.export_reasons.items() if key != shape}
        _update(project, number, exports={**exports, shape: edit_id} if edit_id else exports,
                export_problems={**problems, shape: problem} if problem else problems,
                export_reasons={**reasons, shape: reason} if reason else reasons)


def narrator(version: Version) -> tuple[str, float]:
    """The voice and speed a version's lines are said in: its own, else the brand kit's."""
    from row_bot import video_brand

    kit = video_brand.load()
    return version.voice or kit.voice, version.voice_speed or kit.voice_speed


def _said_as(voice: str, speed: float, cloud: Any = None) -> str:
    """Who a line is said by: *cloud* is the cloud voice chosen in Settings, which says what no voice is named for."""
    return cloud.said_as(speed) if cloud is not None and not voice else f"{voice or 'settings'}@{speed:g}"


def voice_of(version: Version, scene: Scene, narrated: tuple[str, float] | None = None) -> tuple[str, float]:
    """The voice and speed a scene's line is said in: its character's (``Version.cast``), else the narrator's
    (*narrated*, else ``narrator``)."""
    voice, speed = narrated or narrator(version)
    return (_named(version.cast, scene.speaker) or voice) if scene.speaker else voice, speed


def needs_voice(version: Version) -> list[Scene]:
    """The scenes whose line must be voiced: none yet, its words changed, or another voice or speed chosen (the
    narrator's, or its character's)."""
    from row_bot import sound

    if not _says_lines(version):
        return []
    narrated = narrator(version)
    cloud = sound.cloud_voice()
    return [scene for scene in version.scenes
            if scene.line and (not scene.voice or scene.voiced != scene.line
                               or scene.voiced_as not in ("given", _said_as(*voice_of(version, scene, narrated), cloud)))]


@dataclass(frozen=True)
class CloudLines:
    """The lines of a version that a cloud voice still has to say (5.6): what its card or dialog asks about."""

    voice: Any  # sound.CloudVoice
    lines: list[tuple[str, float]]
    characters: int
    # Its characters' lines keep their own voices, on this computer.
    others: bool


def cloud_lines(project: Project, version: Version) -> CloudLines | None:
    """What making *version* would send to the cloud voice chosen in Settings; None when no line of it goes there."""
    from row_bot import cloud_narration, sound

    voice = sound.cloud_voice()
    if voice is None:
        return None
    narrated = narrator(version)
    spoken = [(scene, *voice_of(version, scene, narrated)) for scene in needs_voice(version)]
    lines = [(scene.line, speed) for scene, named, speed in spoken if not named]
    if not lines:
        return None
    return CloudLines(voice, lines, cloud_narration.to_send(project.conversation_id, voice, lines),
                      any(scene.speaker and scene.speaker in version.cast for scene in version.scenes))


def voice_ask(project: Project, version: Version) -> CloudLines | None:
    """What the person must agree to before *version* is made in the Video panel; None when nothing: no line goes to a
    cloud voice, all are paid for, an earlier yes covers them, or it couldn't speak anyway (making it says why)."""
    from row_bot import cloud_narration, sound

    cloud = cloud_lines(project, version)
    if (cloud is None or not cloud.characters
            or cloud_narration.agreed(project.conversation_id, cloud.voice, cloud.characters)
            or sound.cloud_problem(cloud.voice, [text for text, _speed in cloud.lines])):
        return None
    return cloud


def _voice_ask_view(project: Project, version: Version) -> dict[str, Any] | None:
    from row_bot import cloud_narration

    asked = voice_ask(project, version)
    return None if asked is None else {
        "company": asked.voice.company, "voice": asked.voice.voice_name, "characters": asked.characters,
        "scenes": len(asked.lines), "covers": cloud_narration.covers(asked.characters), "others": asked.others}


def own_voice_lines(version: Version) -> bool:
    """Whether a line of *version* still to voice is said by one of Row-Bot's own voices, on this computer."""
    from row_bot import sound

    waiting = needs_voice(version)
    if sound.cloud_voice() is None:
        return bool(waiting)
    narrated = narrator(version)
    return any(voice_of(version, scene, narrated)[0] for scene in waiting)


def render_of(version: Version, shape: str = "") -> tuple[Any, bool]:
    """The edit making a version's video (or its export in *shape*), or None before it starts; and whether that's
    over: made, failed or stopped."""
    from row_bot import video_edits

    if shape:
        edit = video_edits.get(version.exports.get(shape, ""))
        return edit, shape in version.export_problems or (edit is not None and not edit.active)
    edit = video_edits.get(version.edit_id) if version.edit_id else None
    if edit is None:
        return None, version.status not in ("voicing", "rendering")
    return edit, not edit.active


# ── Making, until its edit starts, and stopping it ──────────────────────────


CLOSED = "Row-Bot closed before this was made."
_EXPORT_STOPPED = "It was stopped before it was made."


class _Stopped(Exception):
    """What was being made isn't wanted any more."""


@dataclass(eq=False)
class _Making:
    """A version (or its export in *shape*) from its make until its edit starts: while its lines are said."""

    project_id: str
    conversation_id: str
    number: int
    shape: str = ""
    cloud: Any = None  # The cloud voice its lines go to (sound.CloudVoice), None none.
    agreed: bool = False
    saying: bool = False  # Lines are still to say.
    by: str = ""  # Who stopped it (``StoppedBy``), "" nobody.
    done: threading.Event = field(default_factory=threading.Event)

    @property
    def key(self) -> tuple[str, int, str]:
        return self.project_id, self.number, self.shape


_MAKING: dict[tuple[str, int, str], _Making] = {}


@functools.cache
def _run() -> str:
    """This Row-Bot process, told from an earlier one that had its number."""
    import psutil

    return f"{os.getpid()}:{psutil.Process().create_time()}"


def _alive(run: str) -> bool:
    import psutil

    if run == _run():
        return True
    try:
        pid, _, birth = run.partition(":")
        return psutil.Process(int(pid)).create_time() == float(birth)
    except (ValueError, psutil.Error):
        return False


def _begin(making: _Making) -> _Making:
    with _LOCK:
        _MAKING[making.key] = making
    return making


def _over(making: _Making) -> None:
    with _LOCK:
        if _MAKING.get(making.key) is making:
            del _MAKING[making.key]
    making.done.set()
    if making.by == "conversation" and _chat_gone(making.conversation_id):
        delete_conversation(making.conversation_id)  # Whatever its last step still wrote.


def _chat_gone(conversation_id: str) -> bool:
    from row_bot.application.attachments import conversation_open

    return not conversation_open(conversation_id)


def _go_on(making: _Making) -> None:
    """Before each line, and before its edit: nothing more is said for a version nobody waits for any more."""
    with _LOCK:
        project = None if making.by else get(making.project_id, making.conversation_id)
        if project is None or project.version(making.number) is None:
            raise _Stopped


def _end(making: _Making, by: StoppedBy, instead: int = 0) -> None:
    """Say no more of its lines (under the lock). The one being said ends and is kept, since it's paid for; the
    version says at once that it was stopped, and what its thread still finds out changes nothing."""
    from row_bot import cloud_narration

    if making.by:
        return
    making.by = by
    project = get(making.project_id, making.conversation_id)
    if project is None or by == "conversation":
        return
    if making.shape:
        _set_export(project, making.number, making.shape, problem=_EXPORT_STOPPED, reason=_EXPORT_STOPPED)
        return
    _update(project, making.number, status="stopped", edit_id="",
            problem=CLOSED if by == "quit" else f"Stopped: version {instead} is being made instead." if instead else "")
    if by == "you" and making.cloud is not None:  # Stop takes their yes back: the rest is asked about again.
        cloud_narration.take_back(making.conversation_id, making.cloud)


def stop(project: Project, number: int | None = None, *, shape: str = "", by: StoppedBy = "you",
         wait: float = 0.0) -> Any:
    """Stop making a version, or its export in *shape*: its lines or its edit (which is returned). *wait*: seconds
    for the line being said to end, so what it cost is counted."""
    from row_bot import video_edits

    with _LOCK:
        project = get(project.project_id, project.conversation_id) or project
        version = project.version(number)
        if version is None:
            return None
        edit = render_of(version, shape)[0]
        making = _MAKING.get((project.project_id, version.number, shape)) if edit is None or not edit.active else None
        if making is not None:
            _end(making, by)
    if making is None:
        return video_edits.stop(edit.edit_id, by="you") if edit is not None and edit.active else None
    making.done.wait(wait)
    return None


def finishing(project: Project, number: int) -> bool:
    """A stopped version's last line is still being said."""
    with _LOCK:
        making = _MAKING.get((project.project_id, number, ""))
        return making is not None and bool(making.by)


def _stop_each(makings: list[_Making], timeout: float | None) -> int:
    deadline = time.monotonic() + (LINE_SECONDS if timeout is None else timeout)
    for making in makings:
        making.done.wait(max(0.0, deadline - time.monotonic()))
    return len(makings)


def stop_conversation(conversation_id: str, *, timeout: float | None = None) -> int:
    """A chat being deleted: none of its videos' lines is said after the one under way."""
    with _LOCK:
        makings = [making for making in _MAKING.values() if making.conversation_id == conversation_id]
        for making in makings:
            _end(making, "conversation")
    return _stop_each(makings, timeout)


def stop_all(*, timeout: float | None = None) -> int:
    """Row-Bot is closing: each video still being voiced stops, and says so when it's next opened."""
    with _LOCK:
        makings = list(_MAKING.values())
        for making in makings:
            _end(making, "quit")
    return _stop_each(makings, timeout)


def _says_lines(version: Version) -> bool:
    """Its scenes' lines are said one by one: voice lines on, no narration said over the whole video, and not made
    without sound."""
    return version.voice_lines and not version.narration and not version.silent


def _nothing_planned(version: Version) -> bool:
    """No voice, music or effects: whatever is heard is its clips' own sound, when they have any."""
    return not (_says_lines(version) and any(scene.line for scene in version.scenes)
                or version.narration or version.music or any(scene.effects for scene in version.scenes))


def export(project: Project, shape: str, number: int | None = None, *, download: bool = False) -> Version:
    """The same version in another shape, or as a GIF, in the background (a made version's export). One being made
    isn't made again."""
    project = get(project.project_id, project.conversation_id) or project
    version = project.version(number)
    if version is None:
        raise ProjectError("That version isn't kept any more.")
    if shape not in EXPORTS:
        raise ProjectError(f"Export as {', '.join(SHAPES)} or gif.")
    from row_bot import video_edits

    made = video_edits.get(version.edit_id) if version.edit_id else None
    if made is None or made.status != "saved":
        raise ProjectError("Make this version first: its exports come from it.")
    starting = (project.project_id, version.number, shape)
    with _LOCK:
        version = (get(project.project_id, project.conversation_id) or project).version(version.number) or version
        last = video_edits.get(version.exports.get(shape, ""))
        if starting in _EXPORTS_STARTING or (last is not None and last.active):
            return version
        _EXPORTS_STARTING.add(starting)
        _set_export(project, version.number, shape)  # Made again: the last one's gone.
    try:
        _start_export(project, version, made, shape, download)
    except ValueError as error:  # A GIF's video that can't be found: said like any other shape's problem.
        _EXPORTS_STARTING.discard(starting)
        _set_export(project, version.number, shape, problem=str(error)[:300], reason=GIF_REASON)
    except BaseException:
        _EXPORTS_STARTING.discard(starting)
        raise
    return project.version(version.number) or version


def _start_export(project: Project, version: Version, made: Any, shape: str, download: bool) -> None:
    from row_bot import video_edits

    starting = (project.project_id, version.number, shape)
    if shape == "gif":
        from row_bot.media_sources import resolve

        edit = video_edits.start(video_edits.Request(
            conversation_id=project.conversation_id, kind="video", sources=resolve(made.edit_id,
                                                                               project.conversation_id),
            output_name=_file_name(project.title, ".gif"), download=download, gif=True,
            role="draft", output_id=project.project_id, version=version.number))
        _set_export(project, version.number, shape, edit_id=edit.edit_id)
        _EXPORTS_STARTING.discard(starting)
    else:
        making = _begin(_Making(project.project_id, project.conversation_id, version.number, shape))

        def run() -> None:
            try:
                _make(project.project_id, project.conversation_id, version.number, download, shape, making=making)
            finally:
                _EXPORTS_STARTING.discard(starting)

        threading.Thread(target=run, daemon=True, name=f"row-bot-{project.project_id}-{shape}").start()


def make(project: Project, number: int | None = None, *, download: bool = False,
         cloud_agreed: bool = False) -> Version:
    """Make a version's video in the background: voice the lines that need it, then one edit with the checks.
    *cloud_agreed*: the person agreed to its lines going to the cloud voice they chose (``cloud_lines``). One being
    made already isn't made twice, and another version of it still saying its lines stops: this one replaces it."""
    version = project.version(number)
    if version is None:
        raise ProjectError("That version isn't kept any more.")
    missing = planned(version)
    if missing:
        raise ProjectError(planned_words(missing))
    saying, cloud = bool(needs_voice(version)), cloud_lines(project, version)
    with _LOCK:
        running = _MAKING.get((project.project_id, version.number, ""))
        if running is not None and not running.by and (running.agreed or not cloud_agreed):
            return (get(project.project_id, project.conversation_id) or project).version(version.number) or version
        for other in list(_MAKING.values()):
            if other.project_id == project.project_id and not other.shape and other.saying:
                _end(other, "newer", version.number)
        making = _begin(_Making(project.project_id, project.conversation_id, version.number,
                                cloud=cloud.voice if cloud is not None else None, agreed=cloud_agreed, saying=saying))
        _update(project, version.number, status="voicing" if saying else "rendering", edit_id="", problem="",
                run=_run())
    try:
        _free_old_videos(project, version.number)
        threading.Thread(target=_make, args=(project.project_id, project.conversation_id, version.number, download),
                         kwargs={"cloud_agreed": cloud_agreed, "making": making}, daemon=True,
                         name=f"row-bot-{project.project_id}").start()
    except BaseException:  # Nothing makes it, so it must not look as if something did.
        _record_failure(making, "Something went wrong while making the video.", EXPORT_REASON)
        _over(making)
        raise
    return project.version(version.number) or version


def _video(edit_id: str) -> str:
    """The file of a made video or export (its edit's), "" while it isn't made."""
    from row_bot import video_edits

    edit = video_edits.get(edit_id) if edit_id else None
    return edit.media_ref if edit is not None and edit.status == "saved" else ""


def _videos_of(version: Version) -> set[str]:
    """The files of a version's made video and its exports."""
    return {ref for ref in map(_video, (version.edit_id, *version.exports.values())) if ref}


def _free_old_videos(project: Project, making: int) -> None:
    """S4: a project keeps its newest ``KEPT_VIDEOS`` made videos, the one being made included.

    Its other draft videos are deleted (a version made again leaves its last cut behind). A version whose
    video went keeps its scenes and can be made again. Finals are the person's and are never deleted.
    """
    from row_bot import video_edits
    from row_bot.application import attachments

    project = get(project.project_id, project.conversation_id) or project
    others = [item for item in project.versions if item.number != making]
    edits = (video_edits.get(edit_id) for item in project.versions for edit_id in (item.edit_id, *item.exports.values())
             if edit_id)
    if (any(item.status == "voicing" or (item.status == "rendering" and not item.edit_id) for item in others)
            or any(edit is not None and edit.status not in {"saved", "failed", "stopped"} for edit in edits)):
        return  # Something else is being made: its file may not be counted yet. The next make tidies up.
    being_made = project.version(making)
    kept = _videos_of(being_made) if being_made is not None else set()
    for item in [item for item in reversed(others) if _videos_of(item)][:KEPT_VIDEOS - 1]:
        kept |= _videos_of(item)
    try:
        files = attachments.output_versions(project.conversation_id, project.project_id)
    except attachments.AttachmentError:  # No files in the chat yet.
        return
    removed = set()
    for item in files:
        ref = str(item["attachment_ref"])
        if item["role"] == "draft" and ref not in kept:
            try:
                if attachments.remove_attachment(ref):
                    removed.add(ref)
            except attachments.AttachmentError:
                logger.debug("An old video draft was already gone", exc_info=True)
    _let_go(project, others, removed, NOT_KEPT)


def videos_deleted(conversation_id: str, refs: frozenset[str]) -> None:
    """Files of this chat are gone for good: a version whose made video was one of them can be made again."""
    for project in list_projects(conversation_id):
        _let_go(project, project.versions, refs, DELETED)


def _let_go(project: Project, versions: list[Version], removed: set[str] | frozenset[str], why: str) -> None:
    """Each version whose video, or an export of it, was one of the *removed* files no longer has it."""
    for item in versions:
        if _video(item.edit_id) in removed:
            _update(project, item.number, status="", edit_id="", exports={}, export_problems={}, export_reasons={},
                    problem=why)
        elif any(_video(edit_id) in removed for edit_id in item.exports.values()):
            _update(project, item.number, exports={shape: edit_id for shape, edit_id in item.exports.items()
                                                   if _video(edit_id) not in removed})


def _file_name(title: str, suffix: str, tail: str = "") -> str:
    """The title, shortened so *tail* (a shape or a scene) always stays. A version is no part of it: the versions
    of a project's video share its name, so "Living Buddy v2" is never "Living Buddy v2 v1" (W4)."""
    from row_bot.tools.video_editing_tool import output_name

    return output_name(f"{title.strip()[:60]} {tail}".strip(), default="video", suffix=suffix)


def _brand_look() -> Any:
    """The brand kit as the renderer draws it."""
    from row_bot import video_brand
    from row_bot.video_editing import Look

    kit = video_brand.load()
    return Look(colour=video_brand.rgb(kit.colour), captions=kit.captions, logo=video_brand.logo_png(kit),
                logo_corner=kit.logo_corner, intro=kit.intro, outro=kit.outro, framing=kit.framing,
                camera=kit.camera, font=kit.font, titles=kit.titles)


def pointer_focus(source: str, start: float, end: float | None) -> tuple[float, float] | None:
    """Where a recording's pointer mostly was during a scene (the median of its moves), or None: no recording, or
    no moves then. A square or tall cut is centred there."""
    from statistics import median

    from row_bot import recordings

    record = recordings.get(source) if str(source).startswith("rec-") else None
    moves = [(x, y) for at, x, y in (record.trail if record else [])
             if at >= start and (end is None or at <= end)]
    if not moves:
        return None
    return (round(median(x for x, _y in moves), 4), round(median(y for _x, y in moves), 4))


def _voice_seconds(path: Path | None, data: bytes | None, suffix: str) -> float:
    """How long a voice file lasts; 0 when it isn't a WAV (a scene then keeps the length it was given)."""
    from row_bot.sound import wav_seconds

    if suffix.casefold() != ".wav":
        return 0.0
    try:
        return wav_seconds(data if data else path.read_bytes() if path else b"")
    except (OSError, EOFError, wave.Error):
        return 0.0


def scene_camera(source: str, start: float, end: float | None, speed: float) -> tuple[Any, ...]:
    """A scene's camera from what was done while its recording ran (``video_studio.camera``); none for a video
    that isn't a recording."""
    from row_bot import recordings, video_studio

    record = recordings.get(source) if str(source).startswith("rec-") else None
    if record is None or not record.actions:
        return ()
    return video_studio.camera(record.actions, start, record.duration_seconds if end is None else end, speed)


def scene_actions(source: str, start: float, end: float | None) -> tuple[tuple[Any, ...], ...]:
    """What a recording logged being done during a scene, and the page or app opened or scrolled just before it
    (C9: ringed or spotlit as the video shows it); none for a video that isn't a recording."""
    from row_bot import recordings

    record = recordings.get(source) if str(source).startswith("rec-") else None
    if record is None:
        return ()
    end = record.duration_seconds if end is None else end
    return tuple(tuple(action) for action in record.actions if float(action[1]) >= start - 2.0
                 and float(action[0]) <= end)


def scene_waits(source: str, start: float, end: float | None) -> tuple[tuple[float, float], ...]:
    """Where nothing was clicked, typed or scrolled in a recording scene, from what its recording logged; none
    for a video that isn't a recording (nothing says what was done)."""
    from row_bot import recordings

    record = recordings.get(source) if str(source).startswith("rec-") else None
    if record is None or not record.actions:
        return ()
    end = record.duration_seconds if end is None else end
    waits, quiet = [], start
    for begin, finish in sorted((float(action[0]), float(action[1])) for action in record.actions):
        if finish < start or begin > end:
            continue
        if begin > quiet:
            waits.append((quiet, begin))
        quiet = max(quiet, finish)
    if end > quiet:
        waits.append((quiet, end))
    return tuple(waits)


def footage(project: Project, version: Version) -> tuple[dict[str, Any], list[tuple[int, str]], list[tuple[int, str]]]:
    """Each source of a version's scenes as the edit reads it, in order (source -> media); the scenes whose source
    can't be found any more, moved, renamed or deleted since it joined the video; and those whose source is a file
    outside the workspace this project wasn't allowed to read: (scene number, source). Nothing is asked."""
    from row_bot.media_sources import SourceError, outside_path, resolve

    allowed = frozenset(Path(item["path"]) for item in project.outside)
    found: dict[str, Any] = {}  # source -> its media; None: not found; "": not allowed.
    missing: list[tuple[int, str]] = []
    refused: list[tuple[int, str]] = []
    for number, scene in enumerate(version.scenes, start=1):
        for source in [scene.source] * bool(scene.source) + [shot["source"] for shot in scene.cover]:
            if source not in found:
                try:
                    path = outside_path(source, project.conversation_id)
                    if path is not None and path not in allowed:
                        found[source] = ""
                    else:
                        media = resolve(source, project.conversation_id, allowed=allowed)
                        found[source] = media[0] if len(media) == 1 else None
                except (SourceError, OSError, ValueError):
                    found[source] = None
            if found[source] == "":
                refused.append((number, source))
            elif found[source] is None:
                missing.append((number, source))
    return {source: media for source, media in found.items() if media}, missing, refused


def _scenes_words(scenes: list[tuple[int, str]]) -> str:
    shown = ", ".join(f"scene {number} ({source})" for number, source in scenes[:5])
    return shown + (f" and {len(scenes) - 5} more" if len(scenes) > 5 else "")


def missing_words(missing: list[tuple[int, str]]) -> str:
    return (f"Footage missing: {_scenes_words(missing)}: moved, renamed or deleted since it joined the video. Ask "
            "the person to put it back, or give those scenes other footage.")


def refused_words(refused: list[tuple[int, str]]) -> str:
    return (f"Footage not allowed: {_scenes_words(refused)}: outside the workspace, and the person hasn't allowed "
            "this video to read it. To ask the person, change the video again with those scenes.")


EXPORT_REASON = "Something went wrong. Try again."
GIF_REASON = "The video it's made from can't be found. Make this version again first."
SOUND_REASON = "A voice, music or sound file in it can't be found or read any more."


def _footage_reason(missing: list[tuple[int, str]], refused: list[tuple[int, str]]) -> str:
    """``missing_words`` and ``refused_words`` for the person: a file by its name alone, never where it is."""
    def shown(scenes: list[tuple[int, str]]) -> str:
        names = [(number, PureWindowsPath(source)) for number, source in scenes[:5]]
        return ", ".join(f"scene {number}" + (f" ({name.name})" if name.suffix else "") for number, name in names) + (
            f" and {len(scenes) - 5} more" if len(scenes) > 5 else "")

    return " ".join(words for words in (
        missing and f"Footage can't be found: {shown(missing)}. Put it back and try again, or give it other footage.",
        refused and f"Row-Bot isn't allowed to read the footage of {shown(refused)}. Ask it in the chat to use that "
                    "file again.") if words)


def scene_footage(source: str, ref: str) -> Any:
    """What the finished check knows of a scene's footage beyond its cut (``video_check.Footage``): what its
    recording logged being done, and the character or style its file is tagged with in Library › Media."""
    from row_bot import media_library, recordings
    from row_bot.video_check import Footage

    record = recordings.get(source) if str(source).startswith("rec-") else None
    return Footage(actions=tuple(tuple(action) for action in record.actions) if record else (),
                   look=media_library.look_of(ref) if ref else "")


def _make(project_id: str, conversation_id: str, number: int, download: bool, shape: str = "",
          cloud_agreed: bool = False, making: _Making | None = None) -> None:
    """Voice what needs it, then make the version's video (or, with ``shape``, the same in that shape), until it's
    stopped (``_end``)."""
    making = making or _begin(_Making(project_id, conversation_id, number, shape))
    try:
        _make_until_stopped(making, download, cloud_agreed)
    except _Stopped:
        logger.info("Making a video project's video was stopped (%s)", making.by or "its version is gone")
    finally:
        _over(making)


def _make_until_stopped(making: _Making, download: bool, cloud_agreed: bool) -> None:
    from row_bot import cloud_narration, sound, video_brand, video_edits
    from row_bot.media_sources import SourceError
    from row_bot.tools.sound_tool import _save as save_sound
    from row_bot.tools.sound_tool import _source as sound_source
    from row_bot.video_check import Footage
    from dataclasses import replace

    from row_bot.video_editing import SCORE, Look, SceneCut, Step
    from row_bot.video_sound import EFFECTS

    project_id, number, shape = making.key
    conversation_id = making.conversation_id
    project = get(project_id, conversation_id)
    version = project.version(number) if project is not None else None
    if project is None or version is None:
        return
    muted = version.silent
    if muted:  # As if it had none of them, in this make only.
        version = replace(version, music="", narration="", on_beat=False, voice_lines=False, clean_voice=False,
                          scenes=[replace(scene, effects=[]) for scene in version.scenes])
    reason = ""
    try:
        narrated = narrator(version)
        cloud = sound.cloud_voice()  # One narrator for the whole film, also when Settings change meanwhile.
        # An export is the made version in another shape: it keeps that version's own voices.
        waiting = [scene for scene in needs_voice(version)
                   if not shape or not scene.voice or scene.voiced != scene.line]
        for scene in waiting:  # Each line in its speaker's voice, with the person's pronunciations.
            _go_on(making)
            voice, speed = voice_of(version, scene, narrated)
            named = _file_name(project.title, ".wav", scene.scene_id)
            if cloud is not None and not voice:
                kept, _speech = cloud_narration.say(conversation_id, named, scene.line, voice=cloud, speed=speed,
                                                    agreed_to=cloud_agreed, go_on=lambda: _go_on(making))
                scene.voice = str(kept["name"])
            else:
                scene.voice = save_sound(named, sound.speak(scene.line, voice=voice, speed=speed).wav, conversation_id)
            scene.voiced, scene.voiced_as = scene.line, _said_as(voice, speed, cloud)
            _voiced(project, number, scene)
        making.saying = False
        _go_on(making)
        lasts: dict[str, float] = {}
        sounds: dict[str, tuple[Any, bytes, str]] = {}
        for scene in version.scenes if _says_lines(version) else []:
            if not scene.voice:
                continue
            _label, path, data, suffix = sound_source(scene.voice, conversation_id)
            sounds[scene.voice] = (path, data or b"", suffix)
            lasts[scene.voice] = _voice_seconds(path, data, suffix)
        if _says_lines(version) and not shape:
            with _LOCK:
                _go_on(making)
                _update(project, number, status="rendering")
        found, missing, refused = footage(project, version)
        if missing or refused:
            reason = _footage_reason(missing, refused)
            raise SourceError(" ".join(words for words in (missing and missing_words(missing),
                                                           refused and refused_words(refused)) if words))
        used = {scene.source for scene in version.scenes if scene.source}
        sources = [source for source in found if source in used]
        media = [found[source] for source in sources]
        covers = {shot["source"]: found[shot["source"]] for scene in version.scenes for shot in scene.cover}
        tidy, clean = talk_of(version)
        keeps = _tidied(project, version, found) if tidy else {}
        cuts = [SceneCut(input=sources.index(scene.source) if scene.source else None, start=scene.start,
                         end=scene.end, speed=scene.speed,
                         zoom=tuple(scene.zoom) if scene.zoom else None, shot=scene.shot, card=scene.card,
                         line=scene.line,
                         voice=scene.voice if _says_lines(version) else "",
                         voice_seconds=lasts.get(scene.voice, 0.0) if _says_lines(version) else 0.0,
                         focus=None if scene.zoom or not scene.source
                         else pointer_focus(scene.source, scene.start, scene.end), fit=scene.fit,
                         camera=scene_camera(scene.source, scene.start, scene.end, scene.speed)
                         if scene.source and not scene.zoom else (),
                         actions=scene_actions(scene.source, scene.start, scene.end)
                         if scene.source and not scene.zoom else (),
                         waits=scene_waits(scene.source, scene.start, scene.end) if scene.source else (),
                         effects=tuple(scene.effects), cue=scene.cue,
                         matched=footage_of(scene) in ("clip", "ai", "picture"),
                         keeps=keeps.get(scene.scene_id, ()))
                for scene in version.scenes]
        fitted = version.music == FIT
        extra = [name for name in (version.narration, "" if fitted else version.music) if name]
        files = [name for cut in cuts for name in cut.effects if name not in EFFECTS]
        for name in [cut.voice for cut in cuts if cut.voice] + files + extra:
            if name not in sounds:
                _label, path, data, suffix = sound_source(name, conversation_id)
                sounds[name] = (path, data or b"", suffix)
        look = _brand_look() if version.brand else None
        if version.camera:  # This video's own way of showing what its recordings did (C9).
            look = replace(look or Look(), camera=version.camera)
        narrated: tuple[Any, ...] = ()
        heard: dict[str, tuple[Any, ...]] = {}
        if version.captions:  # Word by word, as they're said (C7), in the video's caption style.
            heard, narrated = caption_words(project, version, sounds, lasts, found, keeps)
            cuts = [replace(cut, words=heard.get(scene.scene_id, ())) for cut, scene in zip(cuts, version.scenes)]
            if look is not None or caption_style_of(version) != "box":
                look = replace(look or Look(), captions=caption_style_of(version))
        elif any(shot.get("words") for scene in version.scenes for shot in scene.cover):
            heard, _narration = caption_words(project, version, sounds, lasts, found, keeps, wanted={
                scene.scene_id for scene in version.scenes if any(shot.get("words") for shot in scene.cover)})
        cuts = [replace(cut, covers=_laid(scene, heard.get(scene.scene_id, ()), index))
                for index, (cut, scene) in enumerate(zip(cuts, version.scenes), start=1)]
        if look is not None and not RECIPES.get(version.recipe, {}).get("end_card", True):
            look = replace(look, outro="")
        steps = [Step(op="scenes", scenes=cuts, style="caption" if version.captions else "",
                      aspect=shape or version.aspect, look=look, finish=finish_of(version), words=narrated)]
        if version.narration:
            steps.append(Step(op="sound", source=version.narration, role="voice", start=0.0))
        if version.music:  # A music file, or music made to fit the cut (``SCORE``, made with the video).
            steps.append(Step(op="sound", source=SCORE if fitted else version.music, role="music",
                              volume=version.music_volume))
        if clean:  # The clips' own speech cleaned, then brought to the video's loudness (C4).
            steps.append(Step(op="sound", role="original", clean=True))
        _go_on(making)
        kit = video_brand.load()
        known = {value: scene_footage(value, item.ref or "") for value, item in zip(sources, media, strict=True)}
        edit = video_edits.start(video_edits.Request(
            conversation_id=conversation_id, kind="video", sources=media, steps=steps,
            output_name=_file_name(project.title, ".mp4", shape.replace(":", "x")),
            download=download, sounds=sounds, check=True, mute=muted,
            silent=not (version.voice_lines or version.narration or version.music
                        or any(scene.effects for scene in version.scenes)),
            footage=[known.get(scene.source, Footage()) for scene in version.scenes],
            role="draft", output_id=project.project_id, version=number, scene_cache=scene_cache(project),
            score=(version.music_mood or kit.music_mood) if fitted else "", on_beat=version.on_beat,
            loudness=kit.loudness if version.brand else None, covers=covers,
        ))
        with _LOCK:
            if not making.by and shape:
                _set_export(project, number, shape, edit_id=edit.edit_id)
            elif not making.by:
                _update(project, number, status="rendering", edit_id=edit.edit_id)
        if making.by:  # Stopped just as it started.
            video_edits.stop(edit.edit_id, by="you")
    except _Stopped:
        raise
    except (SourceError, ValueError) as error:
        reason = reason or (str(error) if isinstance(error, sound.SoundError)
                            else SOUND_REASON if isinstance(error, SourceError) else EXPORT_REASON)
        _record_failure(making, str(error)[:300], reason[:300])
        logger.info("A video project's video couldn't be made: %s", error)
    except Exception:
        logger.warning("A video project's video couldn't be made", exc_info=True)
        _record_failure(making, "Something went wrong while making the video.", EXPORT_REASON)


def caption_words(project: Project, version: Version, sounds: dict[str, tuple[Any, bytes, str]],
                  lasts: dict[str, float], found: dict[str, Any],
                  keeps: dict[str, tuple[tuple[float, float], ...]] | None = None,
                  wanted: set[str] | None = None) -> tuple[dict[str, tuple[Any, ...]], tuple[Any, ...]]:
    """Each captioned scene's words in time (C7; seconds from its start on the video), and one narration's over the
    whole video: a line at the times its voice says it, heard by the local speech model when it's installed, else
    spread over the voice by its letters; a scene with no line, its own clip's speech, heard only by the speech
    model, where it shows once its pauses are cut (*keeps*, C4). What was heard is kept with the project, so a make
    again hears nothing again. *wanted*: only these scenes' words (b-roll laid at its words), and no narration's."""
    from row_bot import sound
    from row_bot.video_editing import aligned_words, estimated_words, kept_words

    hearing = sound.can_transcribe()
    shelf = _words_shelf(project)
    words: dict[str, tuple[Any, ...]] = {}
    for scene in version.scenes:
        if wanted is not None and scene.scene_id not in wanted:
            continue
        if scene.line and scene.voice and _says_lines(version) and scene.voice in sounds:
            heard = sound.heard(shelf, f"voice|{scene.voice}|{scene.voiced}|{scene.voiced_as}",
                                sounds[scene.voice]) if hearing else None
            words[scene.scene_id] = (aligned_words(scene.line, heard) if heard
                                     else estimated_words(scene.line, lasts.get(scene.voice, 0.0)))
        elif not scene.line and hearing and footage_of(scene) in ("clip", "ai") and scene.source in found:
            heard = [word for word in _clip_heard(shelf, scene, found[scene.source]) or []
                     if word[0] >= scene.start - 0.05]
            parts = (keeps or {}).get(scene.scene_id) or ((scene.start, float("inf")),)
            words[scene.scene_id] = tuple((round(start / scene.speed, 3), round(end / scene.speed, 3), word)
                                          for start, end, word in kept_words(heard, parts))
    narrated: tuple[Any, ...] = ()
    if wanted is None and version.narration and hearing and version.narration in sounds:
        narrated = tuple(sound.heard(shelf, f"narration|{version.narration}", sounds[version.narration]) or ())
    return words, narrated


def _words_shelf(project: Project) -> Path:
    """Where a project keeps the words heard in its sounds."""
    return scene_cache(project).with_name(f"{project.project_id}-words")


def _clip_heard(shelf: Path, scene: Scene, media: Any) -> list[tuple[float, float, str]] | None:
    """The words heard in a scene's part of its clip, seconds on the clip (kept: heard once)."""
    from row_bot import sound

    identity = media.ref or f"{media.path}:{media.path.stat().st_size}:{media.path.stat().st_mtime_ns}"
    source = (media.path, b"", media.path.suffix) if media.path else (
        None, media.read_bytes(1 << 31), Path(media.label).suffix or ".mp4")
    return sound.heard(shelf, f"clip|{identity}|{scene.start}|{scene.end}", source, scene.start, scene.end)


def _tidied(project: Project, version: Version, found: dict[str, Any]) -> dict[str, tuple[tuple[float, float], ...]]:
    """The parts each clip scene carried by its own speech keeps once its pauses and fillers are cut (C4), seconds on
    its clip, from what the local speech model hears in it; a scene with nothing to cut keeps all of it."""
    from row_bot import sound
    from row_bot.video_editing import kept_parts, pauses_and_fillers

    talking = [scene for scene in version.scenes if _talks(scene) and scene.source in found]
    if talking and not sound.can_transcribe():
        raise ValueError("Cutting the pauses needs the Whisper speech model: the person installs it in Settings › "
                         "Voice, or the video is made with tidy off.")
    shelf = _words_shelf(project)
    keeps: dict[str, tuple[tuple[float, float], ...]] = {}
    for scene in talking:
        length = float("inf") if scene.end is None else scene.end - scene.start
        heard = [(start - scene.start, end - scene.start, word) for start, end, word in
                 _clip_heard(shelf, scene, found[scene.source]) or [] if start >= scene.start - 0.05]
        cuts = pauses_and_fillers(heard, None if scene.end is None else length)
        if heard and cuts:
            keeps[scene.scene_id] = tuple((round(start + scene.start, 3), until + scene.start)
                                          for start, until in kept_parts(cuts, 0.0, length))
    return keeps


def _laid(scene: Scene, words: tuple[Any, ...], number: int) -> tuple[tuple[str, float, float], ...]:
    """A scene's b-roll as the render lays it (C4): (source, from, until), seconds from its start on the video; one
    laid at its words shows while they're said (``said``), at least ``SHORTEST_COVER``."""
    from row_bot.video_editing import SHORTEST_COVER, EditError, said

    laid = []
    for shot in scene.cover:
        if not shot.get("words"):
            laid.append((shot["source"], float(shot["start"]), float(shot["end"])))
            continue
        try:
            start, end = said(list(words), shot["words"])
        except EditError as error:
            raise ValueError(f"Scene {number}'s b-roll {shot['source']}: {error}") from None
        laid.append((shot["source"], start, max(end, start + SHORTEST_COVER)))
    return tuple(laid)


def scene_cache(project: Project) -> Path:
    """Where a project keeps its scenes' drawn clips (with its conversation's projects, so they go with it)."""
    return _path(project.conversation_id, project.project_id).with_name(f"{project.project_id}-scenes")


def _record_failure(making: _Making, words: str, reason: str) -> None:
    """A version's video that didn't come out says why; so does an export in another shape (R5), with the *reason*
    its row in the Video panel shows."""
    with _LOCK:
        project = get(making.project_id, making.conversation_id)
        if project is None or making.by:  # Stopped already: that's what it says.
            return
        if not making.shape:
            _update(project, making.number, status="failed", problem=words)
            return
        _set_export(project, making.number, making.shape, problem=words, reason=reason)


# ── Reading ─────────────────────────────────────────────────────────────────


def _iso(value: float) -> str:
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()


class _Refs:
    """The files a version's live preview plays (5.3.1 B3): each scene's video and its voice line, by reference.
    A video in the workspace has none, so its scene previews as a still card until the version is made."""

    def __init__(self, conversation_id: str) -> None:
        self.conversation_id = conversation_id
        self._sources: dict[str, str | None] = {}
        self._files: dict[str, str] | None = None

    def source(self, value: str) -> str | None:
        if value not in self._sources:
            from row_bot.media_sources import SourceError, resolve

            try:
                found = resolve(value, self.conversation_id, allowed=frozenset())  # Chat files: nothing else plays.
            except (SourceError, ValueError, OSError):
                found = []
            self._sources[value] = found[0].ref or None if len(found) == 1 and found[0].kind == "video" else None
        return self._sources[value]

    def voice(self, name: str) -> str | None:
        if self._files is None:
            from row_bot.application.attachments import AttachmentError, list_conversation_files

            try:
                files = list_conversation_files(self.conversation_id)
            except (AttachmentError, OSError, ValueError):
                files = []
            self._files = {}
            for item in reversed(files):  # The newest of a name wins.
                self._files[str(item["name"]).casefold()] = str(item["attachment_ref"])
        return self._files.get(name.casefold())


def _kit_mood() -> str:
    from row_bot import video_brand

    return video_brand.load().music_mood


def view(project: Project, number: int | None = None) -> dict[str, Any]:
    """The client's view of a project at one version (the latest by default)."""
    from row_bot import video_edits

    version = project.version(number) or project.latest
    # Exports asked for a moment ago, before their edit is saved. Read first, then what is saved: one that moved on
    # in between is in the second.
    starting = [shape for shape in EXPORTS if (project.project_id, version.number, shape) in _EXPORTS_STARTING]
    saved = (get(project.project_id, project.conversation_id) or project).version(version.number) or version
    edit = video_edits.get(version.edit_id) if version.edit_id else None
    marks = list(edit.marks) if edit is not None and len(edit.marks) == len(version.scenes) + 1 else []
    makes = list(edit.scene_makes) if edit is not None and len(edit.scene_makes) == len(version.scenes) else []
    refs = _Refs(project.conversation_id)
    finish = finish_of(version)
    return {
        "project_id": project.project_id,
        "conversation_id": project.conversation_id,
        "title": project.title,
        "latest": project.latest.number,
        "versions": [{"number": item.number, "at": _iso(item.at), "by": item.by if item.by in {"you", "row-bot"}
                      else "row-bot", "note": item.note} for item in reversed(project.versions)],
        "number": version.number,
        "logline": version.logline,
        "scenes": [{"scene_id": scene.scene_id, "source": scene.source, "start": scene.start, "end": scene.end,
                    "speed": scene.speed, "zoom": scene.zoom, "shot": scene.shot, "card": scene.card,
                    "line": scene.line,
                    "voiced": bool(scene.voice) and scene.voiced == scene.line,
                    "at": marks[index] if marks else None,
                    "length": round(marks[index + 1] - marks[index], 3) if marks else None,
                    "source_ref": refs.source(scene.source) if scene.source else None,
                    "voice_ref": refs.voice(scene.voice) if scene.voice and scene.voiced == scene.line else None,
                    "footage": footage_of(scene), "shows": scene.shows,
                    "cue": scene.cue, "approved": scene.approved,
                    "has_frame": bool(scene.frame or scene.source),
                    "made": makes[index] if makes else "", "speaker": scene.speaker,
                    "effects": list(scene.effects)}
                   for index, scene in enumerate(version.scenes)],
        "changed": changed_scenes(project, version),
        "music": version.music,
        "music_volume": version.music_volume,
        "music_mood": version.music_mood or (_kit_mood() if version.music == FIT else ""),
        "on_beat": version.on_beat,
        "cast": [{"name": name, "voice": voice} for name, voice in version.cast.items()],
        "narration": version.narration,
        "captions": version.captions,
        "voice_lines": version.voice_lines,
        "silent": version.silent,
        "status": _status(version, edit),
        "problem": version.problem or (edit.detail if edit is not None and edit.status == "failed" else ""),
        "edit": None if edit is None else video_edits.view(edit),
        "checks": list(edit.checks) if edit is not None else [],
        "checks_passed": edit.checks_passed if edit is not None else None,
        "aspect": version.aspect,
        "brand": version.brand,
        "voice": version.voice,
        "voice_speed": version.voice_speed,
        # What making it would send to the person's cloud voice, for their yes first (5.6); None nothing to ask.
        "voice_ask": (_voice_ask_view(project, version) if _status(version, edit) in {"draft", "failed", "stopped"}
                      else None),
        # It stopped with lines the cloud voice hasn't said: Row-Bot's own voice can say the film instead.
        "own_voice_instead": version.status == "failed" and cloud_lines(project, version) is not None,
        # Its look as it's made (C5): its own choices, else its recipe's.
        "recipe": version.recipe,
        "grade": finish.grade,
        "grain": finish.grain,
        "letterbox": finish.letterbox,
        "transitions": finish.transition,
        # How its captions look, and a made video's chapters (C7).
        "caption_style": caption_style_of(version),
        "chapters": [{"at": at, "title": name} for at, name in
                     (chapters(version, project.title, marks, edit.expected_seconds or marks[-1])
                      if marks and edit is not None and edit.status == "saved" else [])],
        "review_sheet": edit.sheet if edit is not None and _status(version, edit) == "made" else "",
        "exports": [{"shape": shape, "edit": video_edits.view(found)} for shape in EXPORTS
                    if (found := video_edits.get(saved.exports.get(shape, ""))) is not None],
        "exports_starting": starting,
        "export_problems": [{"shape": shape, "reason": saved.export_reasons.get(shape) or EXPORT_REASON}
                            for shape in EXPORTS if shape in saved.export_problems],
        # Its publish kit, when the person named a platform (C10); None none.
        "publish": {key: value for key, value in version.publish.items() if key != "thumbnail_from"} or None,
    }


def scene_frame(project: Project, scene_id: str, number: int | None = None) -> bytes | None:
    """A storyboard card's frame (``video_studio.card_frame``): the scene's own still when it has one, else its
    picture, else its video half a second into the scene. None for a title card, footage still to make, or footage
    that can't be read here. A frame is read once, then kept with the project."""
    import hashlib

    from row_bot.media_sources import SourceError, resolve
    from row_bot.video_studio import card_frame

    version = project.version(number)
    scene = next((item for item in version.scenes if item.scene_id == scene_id), None) if version else None
    target = (scene.frame or scene.source) if scene is not None else ""
    if not target:
        return None
    try:
        found = resolve(target, project.conversation_id,
                        allowed=frozenset(Path(item["path"]) for item in project.outside))
        if len(found) != 1:
            return None
        media = found[0]
        picture = media.kind == "image"
        at = 0.0 if picture else scene.start + min(0.5, ((scene.end or scene.start + 1) - scene.start) / 2)
        if media.ref:
            identity = media.ref
        else:
            stat = media.path.stat()
            identity = f"{media.path}:{stat.st_size}:{stat.st_mtime_ns}"
        kept = scene_cache(project).with_name(f"{project.project_id}-frames") / (
            hashlib.sha256(f"{identity}|{at:.3f}".encode()).hexdigest()[:32] + ".jpg")
        if kept.is_file():
            return kept.read_bytes()
        frame = card_frame(media.path if media.path and not media.ref else media.read_bytes(1 << 31),
                           picture=picture, at=at)
    except ImportError:  # No PyAV (the media extra): the card shows its footage type instead.
        return None
    except (SourceError, OSError, ValueError):  # Footage that doesn't decode: the same.
        logger.debug("A storyboard frame couldn't be read", exc_info=True)
        return None
    kept.parent.mkdir(parents=True, exist_ok=True)
    partial = kept.with_name(f"{kept.name}.{uuid.uuid4().hex[:6]}.part")
    partial.write_bytes(frame)
    file_replace.replace(partial, kept)
    return frame


def _status(version: Version, edit: Any) -> str:
    if version.status in {"voicing", "failed", "stopped"}:
        return version.status
    if edit is None:
        return "rendering" if version.status == "rendering" and not version.edit_id else "draft"
    return {"saved": "made", "failed": "failed", "stopped": "stopped"}.get(edit.status, "rendering")


def _cover_words(shots: list[dict[str, Any]]) -> str:
    """A scene's b-roll as its summary line says it: "b-roll box.jpg “opens the box”, shelf.mp4 2–5 s"."""
    if not shots:
        return ""
    return "b-roll " + ", ".join(f"{shot['source']} “{shot['words']}”" if shot.get("words")
                                 else f"{shot['source']} {shot['start']:g}–{shot['end']:g} s" for shot in shots)


# A made video's checks are the finished check (C8): its sound, picture and words were read and its review sheet
# looked at once by the vision model, so Row-Bot fixes what they list instead of looking again itself.
REVIEW = ("Review sheet: {sheet} (frames of each scene, for the person to open). The checks above already "
          "include one look at it: don't look at it again with analyze_image. Fix what they list and make the video "
          "again; it's ready to share only when they pass. A line starting \"Check\" is worth a look but doesn't "
          "stop it. If something can't be fixed, tell the person. If a problem is still listed after two makes, stop, "
          "tell the person what's left, and ask whether to present it as it is.")


def summary(project: Project, number: int | None = None) -> str:
    """The tool result's first line, ``Video project vid-…: Output "…" v… (…)`` (the chat's card follows it; history
    masking keeps it), then the scenes."""
    data = view(project, number)
    words = {"draft": "nothing made yet", "voicing": "voicing the lines", "rendering": "making the video",
             "made": "made", "failed": "not made", "stopped": "stopped"}[data["status"]]
    made = data["edit"] if data["status"] == "made" and data["edit"] else None
    # Made before; its video was let go (S4) or deleted, so not a storyboard to make.
    freed = data["problem"] in (NOT_KEPT, DELETED)
    from row_bot.media_sources import identity, identity_of

    # A made version leads with its output (W4): history masking keeps a result's first line.
    named = (identity_of(str(made.get("media_ref") or ""))
             or identity({"name": made["output_name"], "role": "draft", "version": data["number"]})) if made else ""
    role = "storyboard" if data["status"] == "draft" and not freed else "draft"
    named = named or f'Output "{project.title}" v{data["number"]} ({role})'
    lines = [f"Video project {project.project_id}: {named}; version {data['number']} of {data['latest']}, "
             f"{len(data['scenes'])} scenes, {'made before' if freed else words}."]
    if data["logline"]:
        lines.append(f"Logline: {data['logline']}")
    if data["problem"]:
        lines.append(f"Why: {data['problem']}")
    shown = project.version(data["number"])
    found, missing, refused = footage(project, shown) if shown is not None else ({}, [], [])
    for words in (missing and missing_words(missing), refused and refused_words(refused)):
        if words and words not in data["problem"]:
            lines.append(words)
    fits = [scene.fit for scene in shown.scenes] if shown is not None else []
    for index, scene in enumerate(data["scenes"], start=1):
        span = f"{scene['start']:g}–{'end' if scene['end'] is None else format(scene['end'], 'g')} s"
        if getattr(found.get(scene["source"]), "kind", "") == "image":
            span = (f"picture, {scene['end']:g} s" if scene["end"] is not None
                    else "picture, as long as its line (else 3.5 s)")
        fit = fits[index - 1] if index <= len(fits) else None
        what = scene["source"] or "title card"
        if not scene["source"] and scene["footage"] != "card":  # Planned: its footage is still to make.
            what = f"{FOOTAGE_WORDS[scene['footage']]} to make,"
            span = f"{scene['end']:g} s" if scene["end"] is not None else "as long as its line"
        extras = ["AI shot" if scene["source"] and scene["footage"] == "ai" else "",
                  f"{scene['speed']:g}×" if scene["speed"] != 1 else "", "zoom" if scene["zoom"] else "",
                  f"{scene['shot']} shot" if scene["shot"] else "",
                  {True: "fit", False: "fill"}.get(fit, ""),
                  f"card \"{scene['card']}\"" if scene["card"] else "",
                  f"shows \"{scene['shows']}\"" if scene["shows"] else "",
                  f"music \"{scene['cue']}\"" if scene["cue"] else "",
                  f"said by {scene['speaker']}" if scene["speaker"] else "",
                  f"effects {', '.join(scene['effects'])}" if scene["effects"] else "",
                  _cover_words(shown.scenes[index - 1].cover) if shown is not None else "",
                  "approved" if scene["approved"] else ""]
        extra = ", ".join(item for item in extras if item)
        line = f" — \"{scene['line']}\"" if scene["line"] else ""
        lines.append(f"{index}. [{scene['scene_id']}] {what} {span}{', ' + extra if extra else ''}{line}")
    if data["status"] == "stopped" and data["edit"] is None:
        lines.append("Stopped before it was made; the lines already said are kept. Make it again only when the person "
                     "asks.")
    if data["status"] == "draft" and shown is not None and not freed:
        lines.append("Storyboard, nothing made yet: show it to the person (the Video panel shows each scene as a "
                     "card to approve, change or comment on). Make it with action make once they approve, or now when "
                     "they said to make the video.")
        if planned(shown):
            lines.append(planned_words(planned(shown)))
    makes = [scene["made"] for scene in data["scenes"]]
    if made and "reused" in makes:
        drawn = makes.count("new")
        lines.append(f"Drew {drawn} changed scene{'s' if drawn != 1 else ''} again and reused "
                     f"{makes.count('reused')} unchanged.")
    if data["silent"]:
        said = [str(number) for number, scene in enumerate(data["scenes"], start=1) if scene["line"]]
        scenes = f"scene{'s' if len(said) > 1 else ''} {', '.join(said)}"
        lines.append("Sound: none, as asked. Its lines, music and effects are kept, not heard; silent false brings "
                     "them back." + (f" Tell the person that the words of {scenes} won't be heard." if said else ""))
    elif data["status"] == "draft" and shown is not None and not freed and _nothing_planned(shown):
        lines.append("Sound: no voice, music or effects planned. If the person asked for no sound, change it now with "
                     "silent true; if they didn't, a video to watch needs lines or music.")
    if data["narration"] and not data["silent"]:
        lines.append(f"Narration: {data['narration']}, said over the whole video (the lines above aren't said "
                     "one by one).")
    from row_bot import video_brand

    if data["cast"]:
        lines.append("Voices: " + ", ".join(f"{item['name']} {item['voice']}" for item in data["cast"])
                     + " (each character's lines in its own voice).")
    if data["silent"]:
        pass
    elif data["music"] == FIT:
        lines.append(f"Music: made to fit the cut, {data['music_mood']}, its sections changing where the music cue does"
                     + (", with the cuts on its beat." if data["on_beat"] else "."))
    elif data["music"] and data["on_beat"]:
        lines.append(f"Cuts on the beat of {data['music']}.")
    elif data["on_beat"]:
        lines.append("No music, so the cuts aren't on a beat.")
    looks = [f"{data['grade']} grade" if data["grade"] != "natural" else "", "film grain" if data["grain"] else "",
             "2.39 letterbox" if data["letterbox"] else "",
             "crossfades" if data["transitions"] == "crossfade" else ""]
    if data["recipe"] or any(looks):
        lines.append(f"Look: {data['recipe'] + ', ' if data['recipe'] else ''}"
                     f"{', '.join(item for item in looks if item) or 'natural, cuts'}.")
    if shown is not None and shown.camera in ("spotlight", "still"):
        lines.append("Recordings: " + ("what was done is spotlit, the view wide." if shown.camera == "spotlight"
                                       else "the camera stays still, nothing marked."))
    tidy, clean = talk_of(shown) if shown is not None else (False, False)
    if tidy or clean:
        lines.append("Speech: " + " and ".join(words for words, on in (
            ("the clips' pauses and fillers cut", tidy), ("their voices cleaned", clean)) if on) + ".")
    if data["captions"] and shown is not None:
        from row_bot import sound

        lines.append(f"Captions: {data['caption_style']}.")
        if any(not scene.line and footage_of(scene) in ("clip", "ai") for scene in shown.scenes) \
                and not sound.can_transcribe():
            lines.append("A clip's own speech is captioned only with the Whisper speech model: the person installs "
                         "it in Settings › Voice.")
    if data["chapters"] and RECIPES.get(data["recipe"], {}).get("chapters"):
        from row_bot.video_editing import clock

        lines.append("Chapters: " + ", ".join(f"{clock(item['at'])} {item['title']}" for item in data["chapters"]))

    if shown is not None and shown.brand and video_brand.load().framing == "framed":
        lines.append("Framed: the brand kit sets 16:9 footage inset on its colour. To fill the frame, video action "
                     "brand with framing full.")
    if made:
        lines.append(f"Its edit: {made['edit_id']}.")
    if data["checks"]:
        verdict = "passed: ready to share" if data["checks_passed"] else "NOT passed: fix these, then make it again"
        lines.append(f"Checks {verdict}:\n" + "\n".join(f"- {line}" for line in data["checks"]))
    if data["review_sheet"]:
        lines.append(REVIEW.format(sheet=data["review_sheet"]))
    if data["checks"] and made:
        from row_bot.video_check import closer

        lines.append(closer(made["edit_id"]))
    for item in data["exports"]:
        made = item["edit"]
        state = {"saved": f"made: {made['output_name']}", "failed": f"not made: {made.get('detail') or 'it failed'}",
                 "stopped": "stopped"}.get(made["status"], "being made")
        lines.append(f"Export {item['shape']}: {state}.")
    for shape, words in (shown.export_problems if shown is not None else {}).items():
        lines.append(f"Export {shape}: not made: {words}")
    if shown is not None and shown.publish:
        from row_bot.video_publish import summary_lines

        lines += summary_lines(shown.publish, shown)
    return "\n".join(lines)
