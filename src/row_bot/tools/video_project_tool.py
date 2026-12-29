"""The ``video`` tool (5.3.1 B3): a video project of scenes, shared with the Video panel.

Row-Bot writes the scenes (which piece of which video, its speed, zoom, card and line), makes
the video, reads its checks and changes it on request; the person edits the same project in
the Video panel beside the chat. A new video of several scenes is a storyboard first (C1):
create makes nothing, the person approves or comments on its scenes in the panel, and make
renders it; a video of one scene, and a change to a made video, are made straight away. Every
change is a new version with a note of what changed, so undo is one step. Making the video
voices the lines in the person's chosen voice, renders it with the music ducked under the voice,
and saves it to the chat's files. The call waits for it (``MAKE_SECONDS``); a video that takes
longer carries on, and a wait wakes the chat when it's made.

Approvals: downloading ffmpeg the first time, as in edit_video, and the local speech model the
first time a video cuts its clips' pauses or lays b-roll at their words (C4). Reading the chat's files and
the workspace, and writing new files to the chat, needs none. Footage elsewhere on this computer
is asked about by the approval level when it joins a video; that project then reads that exact
file in place, and any other file elsewhere asks again.
"""

from __future__ import annotations

from row_bot.refusals import BLOCKED_PREFIX
import threading
import time
from typing import Literal

from pydantic import BaseModel, Field

# How long make, change and export wait for the video, as long as run_command waits for a command
# (background_processes.INLINE_SECONDS): most short videos are made by then. A longer one carries on, and a wait
# starts a turn here once it's made, so nothing polls.
MAKE_SECONDS = 120.0


class _Cover(BaseModel):
    source: str = Field(description="A clip or picture.")
    start: float | None = None
    end: float | None = None
    words: str = Field(default="", description="Or: while these words of it are said.")


class _Scene(BaseModel):
    scene_id: str = Field(default="", description="Keep it when changing a scene.")
    source: str = Field(default="", description="Its video or picture: rec-…, edit-…, a chat file, a workspace path, "
                                                "or a full path (asks first). Empty: a title card, `end` seconds.")
    start: float = Field(default=0.0, description="Seconds into it.")
    end: float | None = Field(default=None, description="Empty: to its end. A picture: how long it shows.")
    speed: float = Field(default=1.0, description="2 = twice as fast.")
    zoom: list[float] | None = Field(default=None, description="[x, y, width, height], 0-1, held there. Empty: on a "
                                                               "recording, the camera follows what was done.")
    shot: Literal["wide", "medium", "close", "pan", "push"] | None = None
    card: str = Field(default="", description="A title over its first 3 seconds.")
    line: str = Field(default="", description="Said over it and captioned. Normal spelling (teach sounds with speak's "
                                              "pronunciations).")
    voice: str = Field(default="", description="A voice file made with speak for this line.")
    fit: bool | None = Field(default=None, description="true: inset on the brand colour; false: fills the frame.")
    footage: Literal["clip", "picture", "ai", "card", "screen"] | None = Field(default=None, description="No source: footage still to make.")
    shows: str | None = Field(default=None, description="What it shows.")
    frame: str | None = Field(default=None, description="A picture for its card.")
    cue: str | None = Field(default=None, description="Its music cue.")
    speaker: str | None = Field(default=None, description="The character saying its line (empty: the narrator).")
    effects: list[str] | None = Field(default=None, description="whoosh, hit, click, rain, wind, crowd, waves, "
                                                                "footsteps, or a sound file.")
    cover: list[_Cover] | None = Field(default=None, description="B-roll over it, from its start or at words.")


class _VideoInput(BaseModel):
    action: Literal["create", "change", "make", "status", "undo", "export", "brand", "publish"] = "status"
    project: str = Field(default="", description="vid-…")
    title: str = ""
    logline: str | None = Field(default=None, description="What the video is, in one line.")
    recording: str = Field(default="", description="create: scenes from a recording's beats (rec-…).")
    scenes: list[_Scene] | None = Field(default=None, description="Every scene, in order.")
    music: str | None = Field(default=None, description="'fit' (made to its length), a music file, or '' none.")
    music_volume: float | None = Field(default=None, description="0-1, default 0.3.")
    narration: str | None = Field(default=None, description="One voice file over the whole video instead of the "
                                                            "lines; '' none.")
    captions: bool | None = None
    voice_lines: bool | None = None
    silent: bool | None = Field(default=None, description="No sound at all. Set true when they ask for a silent video "
                                                          "or for no voice and no music.")
    aspect: Literal["", "16:9", "1:1", "9:16", "4:5"] | None = None
    brand: bool | None = Field(default=None, description="Use the brand kit (default true).")
    voice: str | None = Field(default=None, description="One of Row-Bot's own voices, e.g. af_heart; '' the kit's, "
                                                        "else Settings'.")
    voice_speed: float | None = Field(default=None, description="0.9-1.25 (0: the kit's).")
    cast: dict[str, str] | None = Field(default=None, description='Voices the person chose, e.g. {"Maya": '
                                                                  '"bf_emma"}.')
    on_beat: bool | None = Field(default=None, description="Cut on the music's beat.")
    recipe: Literal["", "film", "youtube", "vlog", "montage", "explainer", "demo", "short"] | None = Field(default=None, description="Sets the look and captions (a short: 9:16, big word captions).")
    grade: Literal["", "natural", "warm", "cinematic", "vivid", "bw"] | None = None
    grain: bool | None = None
    letterbox: bool | None = None
    tidy: bool | None = Field(default=None, description="Cut pauses and fillers from clips without a line.")
    clean_voice: bool | None = None
    transitions: Literal["", "cut", "crossfade"] | None = None
    shape: Literal["16:9", "1:1", "9:16", "4:5", "gif"] | None = None
    framing: Literal["full", "framed"] | None = Field(default=None, description="framed only when asked.")
    caption_style: Literal["", "box", "clean", "bold", "title", "word"] | None = Field(default=None, description="word: a few big words at a time (shorts).")
    font: Literal["sans", "modern", "serif", "display"] | None = None
    title_style: Literal["studio", "minimal", "bold"] | None = None
    camera: Literal["", "follow", "spotlight", "still"] | None = Field(default=None, description="On recordings: follow zooms to each click; spotlight dims around it.")
    music_mood: Literal["calm", "upbeat", "focused", "warm"] | None = None
    loudness: float | None = Field(default=None, description="LUFS: -14 social, -16 podcasts, -23 broadcast.")
    note: str = Field(default="", description="What you changed.")
    version: int | None = Field(default=None, description="Default the latest.")
    platforms: list[Literal["youtube", "shorts", "tiktok", "reels", "instagram", "facebook", "x", "linkedin"]] \
        | None = None
    description: str = Field(default="", description="publish: the post's description.")
    thumbnail: str = Field(default="", description="publish: a picture with no words in it.")


def _conversation() -> str:
    from row_bot.tool_outputs import current_thread_id

    return str(current_thread_id() or "")


def _workflow_run(conversation: str) -> bool:
    """True while a workflow runs in this chat (F31): its message is the person's instruction, so a video is made."""
    from row_bot import tasks

    return tasks.active_run_for_conversation(conversation) is not None


def _wait_for(project_id: str, conversation: str, number: int, seconds: float, shape: str = "") -> bool:
    """Wait for a version's video (or its export in *shape*) while the turn waits; the turn's Stop stops it. True
    once it's made, failed or stopped, False while it's still being made."""
    from row_bot import video_edits, video_projects
    from row_bot.cancellation import current_cancellation_scope

    stopped = threading.Event()
    scope = current_cancellation_scope()
    unregister = scope.register(stopped.set, "video.stop") if scope is not None else None
    deadline = time.monotonic() + seconds
    try:
        while True:
            project = video_projects.get(project_id, conversation)
            version = project.version(number) if project else None
            if version is None:
                return True
            edit, done = video_projects.render_of(version, shape)
            if stopped.is_set():  # Its lines too: at most the one being said is still sent, then counted here.
                video_projects.stop(project, number, shape=shape, wait=video_projects.LINE_SECONDS)
            left = deadline - time.monotonic()
            if done or stopped.is_set():
                return True
            if left <= 0:
                return False
            # Before its edit starts (voicing, or an export setting out) there's nothing to wait on but the clock.
            (edit.done if edit is not None else stopped).wait(min(left, 0.5 if edit is not None else 0.2))
    finally:
        if unregister is not None:
            unregister()


def _check_back(project, number: int, shape: str = "") -> str:
    """A video still being made: a wait that starts a turn here once it's made (one per video), and about how long
    that will be when its edit says how far it is."""
    from row_bot import video_edits, video_projects, waits

    spec = {"project_id": project.project_id, "number": number, "shape": shape}
    waiting = waits.waiting(project.conversation_id)
    if not any(record["kind"] == "video" and record["spec"] == spec for record in waiting):
        try:
            waits.create(project.conversation_id, "video", f"“{project.title}” version {number}"
                         f"{' in ' + shape if shape else ''} is made", spec=spec, hours=6)
        except waits.WaitError as error:
            return (f"Still being made in the background, and Row-Bot can't check back for it: {error} Tell the "
                    "person it's still being made; look with action status in a later turn, or when they ask.")
    fresh = video_projects.get(project.project_id, project.conversation_id) or project
    version = fresh.version(number)
    edit = video_projects.render_of(version, shape)[0] if version is not None else None
    fraction = video_edits.progress(edit)[0] if edit is not None else None
    minutes = max(1, round(edit.elapsed() * (1 - fraction) / fraction / 60)) if fraction and fraction >= 0.05 else 0
    left = f", about {minutes} more minute{'s' if minutes != 1 else ''}" if minutes else ""
    return (f"Still being made in the background{left}. Row-Bot checks back here when it's made, with its status "
            "and checks. Don't call status meanwhile: tell the person in a line, finish anything else they asked "
            "for, and end the turn.")


def _both_downloads_consent() -> tuple[str, str] | None:
    """(refusal, approval line) for a narrated video that needs ffmpeg and Row-Bot's voice: one card for both,
    asked once before making it, not two in a row (U25). None when they aren't both missing."""
    from row_bot import ffmpeg_runtime, tts
    from row_bot.tools.approval_gate import approval_check

    if ffmpeg_runtime.find() is not None or tts.TTSService().is_installed():
        return None
    wheel = ffmpeg_runtime.current_wheel()
    if wheel is None:
        return None
    voice = f"about {round(tts.VOICE_DOWNLOAD_BYTES / 1_000_000)} MB"
    request = ffmpeg_runtime.consent_request(
        "edit", "video", wheel=wheel,
        also=(f"It also downloads Row-Bot's voice (Kokoro and its voices, {voice}) from {tts.VOICE_DOWNLOAD_HOST}, "
              "checked against the fingerprints saved in Row-Bot, to read the lines aloud on this computer."))
    request["label"] = "Download ffmpeg and Row-Bot's voice"
    request["question"] = (f"To make this video, Row-Bot needs two one-time downloads: a video tool "
                           f"({ffmpeg_runtime.size_words(wheel.size)}) and a voice ({voice.removeprefix('about ')}).")
    request["args"] = {**request["args"], "voice": f"Kokoro voice ({voice}) from {tts.VOICE_DOWNLOAD_HOST}"}
    refusal, line = approval_check(
        request,
        risks=(*ffmpeg_runtime.consent_risks(wheel),
               f"downloads a voice model ({voice}) from GitHub and keeps it in Row-Bot's models folder"),
        blocked_message=(f"{BLOCKED_PREFIX}making this video needs ffmpeg and Row-Bot's voice, and downloading them needs "
                         "approval, but this chat is on Block. Install the voice in Settings › Voice, or change "
                         "the approval level."),
        cancelled_message="The person didn't allow the downloads; nothing was downloaded or made.",
    )
    if refusal:
        return refusal, ""
    from row_bot import disk_space

    try:
        tts.TTSService().download_model()
    except disk_space.NotEnoughSpace as error:
        return f"Row-Bot's voice couldn't be downloaded: {error} {disk_space.TELL_THE_PERSON}", ""
    except Exception as error:  # A network or fingerprint problem: said in words, nothing kept.
        return f"Row-Bot's voice couldn't be downloaded: {error}", ""
    return "", line


def _make(project, number: int | None, approved: list[str] | None = None) -> str:
    """Make a version's video and wait for it; the result leads with every approval given for it (*approved*:
    reading footage outside the workspace, so the chat's step shows who allowed it)."""
    from row_bot import video_projects
    from row_bot.tools.approval_gate import with_approval
    from row_bot.tools.video_editing_tool import ffmpeg_consent

    target = project.version(number) if number else project.latest
    if target is not None and video_projects.planned(target):  # Its footage first: nothing to download yet.
        return video_projects.planned_words(video_projects.planned(target))
    heard = ""
    if target is not None and video_projects.hears(target):  # Its clips' speech is heard on this computer (C4).
        from row_bot.tools.sound_tool import speech_model_consent

        refusal, heard = speech_model_consent("video")
        if refusal:
            return refusal
    narrated = target is not None and video_projects.own_voice_lines(target)
    both = _both_downloads_consent() if narrated else None
    if both is not None:
        refusal, line = both
        if refusal:
            return refusal
        download = True
    else:
        refusal, line, download = ffmpeg_consent("edit", "video")
        if refusal:
            return refusal
        if narrated:
            from row_bot.tools.sound_tool import voice_consent

            refusal, voiced = voice_consent("video", "To narrate this video")
            if refusal:
                return refusal
            line = "\n".join(part for part in (line, voiced) if part)
    cloud = video_projects.cloud_lines(project, target) if target is not None else None
    before = 0
    if cloud is not None:  # One card for the whole video, after what it needs to be made at all.
        from row_bot import cloud_narration
        from row_bot.tools.sound_tool import cloud_voice_consent

        scenes = len(cloud.lines)
        refusal, agreed = cloud_voice_consent(
            "video", cloud.voice, cloud.lines, cloud.characters,
            f"a video with {scenes} narrated scene{'s' if scenes != 1 else ''}", project.conversation_id,
            note="Characters in it keep their own voices, on this computer." if cloud.others else "")
        if refusal:
            return refusal
        line = "\n".join(part for part in (line, agreed) if part)
        before = cloud_narration.sent(project.conversation_id, cloud.voice)
    version = video_projects.make(project, number, download=download, cloud_agreed=cloud is not None)
    made = _wait_for(project.project_id, project.conversation_id, version.number, MAKE_SECONDS)
    fresh = video_projects.get(project.project_id, project.conversation_id) or project
    text = video_projects.summary(fresh, version.number)
    if cloud is not None:
        text += "\n" + _cloud_result(fresh, version.number, cloud, before)
    if not made:
        text += "\n" + _check_back(fresh, version.number)
    line = "\n".join(part for part in (*(approved or []), heard, line) if part)
    return with_approval(line, text) if line else text


def _cloud_result(project, number: int, cloud, before: int) -> str:
    """What a video's result says of its cloud voice: the characters that went, a speed it had to change, and how to
    go on when a line of it couldn't be said."""
    from row_bot import cloud_narration, video_projects
    from row_bot.tools.sound_tool import OWN_VOICE, _sent_words

    voice, version = cloud.voice, project.version(number)
    went = cloud_narration.sent(project.conversation_id, voice) - before
    left = version is not None and version.status == "failed" and video_projects.cloud_lines(project, version) is not None
    if version is not None and version.status == "stopped":
        text = f"{went:,} characters went to {voice.company}" if went else f"Nothing went to {voice.company}"
        if video_projects.finishing(project, number):
            return f"{text} so far; the line being said is let finish, and kept."
        return text + ("; making it again sends only the rest." if went and version.scenes else ".")
    if left and not went:
        return f"{voice.company} said none of its lines. {OWN_VOICE}"
    if version is not None and version.status == "voicing":
        return f"{voice.label} is saying its lines: {went:,} characters went to {voice.company} so far."
    text = f"{'Partly narrated' if left else 'Narrated'} by {voice.label}. {_sent_words(voice, went)}"
    if any(speed and voice.speed(speed) != speed for _line, speed in cloud.lines):
        text += f" {voice.company} speaks at {voice.speeds[1]:g}× at most, so the lines are at that speed."
    if left:
        text += f" The lines it said are kept, and making it again sends only the rest. {OWN_VOICE}"
    return text


def _with(approved: list[str], text: str) -> str:
    """A result that leads with the approvals given for it (reading footage outside the workspace)."""
    from row_bot.tools.approval_gate import with_approval

    return with_approval("\n".join(approved), text) if approved else text


def _export(project, shape: str, number: int | None) -> str:
    from row_bot import video_projects
    from row_bot.tools.approval_gate import with_approval
    from row_bot.tools.video_editing_tool import ffmpeg_consent

    refusal, line, download = ffmpeg_consent("edit", "video")
    if refusal:
        return refusal
    version = video_projects.export(project, shape, number, download=download)
    made = _wait_for(project.project_id, project.conversation_id, version.number, MAKE_SECONDS, shape)
    fresh = video_projects.get(project.project_id, project.conversation_id) or project
    text = video_projects.summary(fresh, version.number)
    if not made:
        text += "\n" + _check_back(fresh, version.number, shape)
    return with_approval(line, text) if line else text


def _publish(project, platforms: list[str], number: int | None, title: str, description: str,
             thumbnail: str) -> str:
    """Make a version's publish kit (C10) and wait for its videos in other shapes, like export."""
    from row_bot import video_projects, video_publish
    from row_bot.tools.approval_gate import with_approval
    from row_bot.tools.video_editing_tool import ffmpeg_consent

    shapes = video_publish.shapes_for(platforms)  # A platform named first: nothing is asked or made without one.
    refusal, line, download = ffmpeg_consent("edit", "video")
    if refusal:
        return refusal
    version = video_publish.make(project, platforms, number, title=title, description=description,
                                 picture=thumbnail, download=download)
    deadline = time.monotonic() + MAKE_SECONDS
    waiting = [shape for shape in shapes if shape != video_publish.own_shape(version)]
    making = [shape for shape in waiting if not _wait_for(project.project_id, project.conversation_id, version.number,
                                                          max(0.0, deadline - time.monotonic()), shape)]
    fresh = video_projects.get(project.project_id, project.conversation_id) or project
    text = video_projects.summary(fresh, version.number)
    said = [_check_back(fresh, version.number, shape) for shape in making]
    text += ("\n" + said[-1]) if said else ""
    return with_approval(line, text) if line else text


def _video(action: str = "status", project: str = "", title: str = "", scenes: list | None = None,
           recording: str = "",
           music: str | None = None, music_volume: float | None = None, narration: str | None = None,
           captions: bool | None = None, voice_lines: bool | None = None, silent: bool | None = None,
           note: str = "", version: int | None = None, aspect: str | None = None,
           shape: str | None = None, brand: bool | None = None, voice: str | None = None,
           voice_speed: float | None = None, framing: str | None = None, caption_style: str | None = None,
           music_mood: str | None = None, logline: str | None = None, cast: dict | None = None,
           on_beat: bool | None = None, loudness: float | None = None, recipe: str | None = None,
           grade: str | None = None, grain: bool | None = None, letterbox: bool | None = None,
           transitions: str | None = None, font: str | None = None, title_style: str | None = None,
           tidy: bool | None = None, clean_voice: bool | None = None, camera: str | None = None,
           platforms: list | None = None, description: str = "", thumbnail: str = "") -> str:
    from row_bot import video_projects
    from row_bot.video_projects import ProjectError

    if action == "brand":
        return _brand(framing=framing, captions=caption_style or None, music_mood=music_mood, voice=voice,
                      voice_speed=voice_speed, loudness=loudness, font=font, titles=title_style,
                      camera=camera or None)
    look = {"recipe": recipe, "grade": grade, "grain": grain, "letterbox": letterbox, "transitions": transitions,
            "caption_style": caption_style, "tidy": tidy, "clean_voice": clean_voice, "camera": camera}
    conversation = _conversation()
    if not conversation:
        return "Video projects need a conversation."
    # A storyboard field left out keeps the scene's own.
    raw = [{key: value for key, value in (item.model_dump() if hasattr(item, "model_dump") else dict(item)).items()
            if value is not None or key in ("end", "zoom", "fit")} for item in scenes or []]
    for item in raw:  # Like its zoom, a shot the video tool leaves out is none.
        item["shot"] = item.get("shot") or ""
    try:
        if action == "create":
            if recording and not raw:
                raw = video_projects.scenes_from_beats(recording.strip(), conversation)
            found = video_projects.create(conversation, title, raw, music=music or "",
                                          music_volume=0.3 if music_volume is None else music_volume,
                                          narration=narration or "",
                                          captions=captions, voice_lines=voice_lines is not False, silent=bool(silent),
                                          aspect=aspect or "", brand=brand is not False, by="row-bot",
                                          note=note, voice=voice or "", voice_speed=voice_speed,
                                          logline=logline or "", approvals=(approved := []), cast=cast,
                                          music_mood=music_mood or "", on_beat=bool(on_beat), kept=(kept := []),
                                          look=look)
            # A new video of several scenes: its storyboard first (G6), but a workflow's run has nobody to approve it.
            if len(found.latest.scenes) > 1 and not _workflow_run(conversation):
                return _with(approved, video_projects.summary(found) + _kept(kept))
            return _make(found, None, approved) + _kept(kept)
        found = video_projects.get(project, conversation)
        if found is None:
            here = [f'{item.project_id} "{item.title}"' for item in video_projects.list_projects(conversation)[:5]]
            return (f"{project or 'That'} isn't a video project in this chat: "
                    + (f"here are {', '.join(here)}." if here else "use action create."))
        if action == "change":
            storyboard = video_projects.storyboard(found.latest)
            changed = video_projects.change(found, by="row-bot", note=note, scenes=raw if scenes is not None else None,
                                            title=title or None, music=music, music_volume=music_volume, narration=narration,
                                            captions=captions, voice_lines=voice_lines, silent=silent, aspect=aspect,
                                            brand=brand, voice=voice, voice_speed=voice_speed, logline=logline,
                                            approvals=(approved := []), cast=cast, music_mood=music_mood,
                                            on_beat=on_beat, kept=(kept := []), look=look)
            if storyboard:  # A storyboard stays one until it's made.
                return _with(approved, video_projects.summary(found, changed.number) + _kept(kept))
            return _make(found, changed.number, approved) + _kept(kept)
        if action == "undo":
            if len(found.versions) < 2:
                return "There's no earlier version to go back to."
            back = video_projects.restore(found, found.versions[-2].number, by="row-bot")
            return video_projects.summary(found, back.number)
        if action == "make":
            text = _make(found, version)
            if f"Video project {found.project_id}:" in text:  # Its scenes, not a question or a refusal.
                video_projects.show_chat(found, version or found.latest.number)
            return text
        if action == "export":
            return _export(found, shape or "", version)
        if action == "publish":
            return _publish(found, list(platforms or []), version, title, description, thumbnail)
        if action == "status":
            number = version or found.latest.number
            text = video_projects.summary(found, number)
            video_projects.show_chat(found, number)
            shown = found.version(number)
            # Whatever of it is still being made checks back by itself.
            making = [shape for shape in ("", *video_projects.EXPORTS) if shown is not None
                      and (not shape or shape in shown.exports) and not video_projects.render_of(shown, shape)[1]]
            said = [_check_back(found, number, shape) for shape in making]
            return text + ("\n" + said[-1] if said else "")
    except ProjectError as error:
        return str(error)
    return "Use action create, change, make, status, undo, export, publish or brand."


def _kept(names: list[str]) -> str:
    """The result's line for voices kept with saved characters ("" none)."""
    return (f"\nKept each voice with {', '.join(names)} in Library › Media: their lines in every video use it."
            if names else "")


def _brand(**changes: object) -> str:
    """Save how every video should look, as the person said it (R3): the kit the Video settings show."""
    from dataclasses import asdict

    from row_bot import video_brand

    try:
        kit = video_brand.update(changes)
    except video_brand.BrandError as error:
        return str(error)
    shown = {key: value for key, value in asdict(kit).items() if key in {"framing", "captions", "music_mood",
                                                                      "voice", "voice_speed", "loudness", "font",
                                                                      "titles", "camera"}}
    return ("Saved in the brand kit (the Video panel’s Brand kit); every new video starts this way: "
            + ", ".join(f"{key} {value or 'default'}" for key, value in shown.items()) + ".")


def langchain_tool():
    from langchain_core.tools import StructuredTool

    return StructuredTool.from_function(
        func=_video,
        name="video",
        description=(
            "Make a video as scenes the person also edits in the Video panel: each a piece of a video (start, end) "
            "or a picture, with speed, zoom, a card and a line (voiced when made). create with a logline and each "
            "scene's footage, shows and line: several scenes are a storyboard, made once the person approves (or at "
            "once if they said to make it); one scene is made at once. change with every scene (keep scene_id) and a "
            "note: a new version, made again if it was made. make, change and export wait; a longer one checks back "
            "here, so never poll status. A made video lists its checks by scene and time: fix them and make it again; "
            "it is ready only when they pass (no analyze_image passes of yours). undo: back one version. export: the "
            "same version in another shape or a GIF. publish: its publish kit, only when the person names a platform. "
            "brand: how every video looks (framing, camera, caption_style, font, title_style, music_mood, voice, "
            "loudness). One quick edit: edit_video. A title or end card is a scene with no source: never make "
            "background videos or working files for it."
        ),
        args_schema=_VideoInput,
    )
