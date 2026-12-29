"""The client's views of video projects (5.3.1 B3): the Video panel reads and changes them.

The person's changes are new versions by "you", made on the version they saw (a newer one is
refused, so two editors never overwrite each other). A change to a made video makes it again; a
change to a storyboard (C1) stays a storyboard until the person makes it. Approving a scene marks
it on its version. Making a video downloads nothing: when ffmpeg isn't here yet, the panel says
to ask Row-Bot, whose step asks to download it. When its lines would go to the person's cloud voice (5.6), a
version is saved but not made until they agree in the panel (``voice_ask``).
"""

from __future__ import annotations

from typing import Any

from row_bot import video_projects
from row_bot.video_projects import ProjectError


class ProjectRefused(ValueError):
    """The change can't be made: ``video_project_stale`` (a newer version is there), ``video_project_invalid``
    (a scene can't be used), ``video_project_needs_ffmpeg`` or ``video_project_asks_voice`` (more would go to the
    cloud voice than the person agreed to)."""


def _project(project_id: str) -> video_projects.Project | None:
    return video_projects.get(project_id)


def _stored(project: video_projects.Project) -> video_projects.Project:
    """The project as it is now: making a video records its progress there, not on this copy."""
    return video_projects.get(project.project_id, project.conversation_id) or project


def read_video_project(project_id: str, number: int | None = None) -> dict[str, Any] | None:
    project = _project(project_id)
    if project is None or (number is not None and project.version(number) is None):
        return None
    return video_projects.view(project, number)


def _need_ffmpeg() -> None:
    from row_bot import ffmpeg_runtime

    if ffmpeg_runtime.find() is None:
        raise ProjectRefused("video_project_needs_ffmpeg")


def _make_unless_asking(project: video_projects.Project, number: int) -> None:
    """Make a version, unless its lines need the person's yes first: it waits, saved, for their answer."""
    fresh = _stored(project)
    version = fresh.version(number)
    if version is not None and video_projects.voice_ask(fresh, version) is None:
        video_projects.make(fresh, number, cloud_agreed=video_projects.cloud_lines(fresh, version) is not None)


def change_video_project(project_id: str, body: dict[str, Any]) -> dict[str, Any] | None:
    project = _project(project_id)
    if project is None:
        return None
    base = project.version(int(body["base"]))
    making = base is not None and not video_projects.storyboard(base)
    if making:
        _need_ffmpeg()
    music = _track(body["music_from"], project.conversation_id) if body.get("music_from") else body.get("music")
    try:
        version = video_projects.change(project, by="you", base=int(body["base"]), scenes=list(body["scenes"]),
                                        title=body.get("title") or None, music=music,
                                        music_volume=body.get("music_volume"),
                                        captions=body.get("captions"), silent=body.get("silent"),
                                        brand=body.get("brand"),
                                        voice=body.get("voice"), note=body.get("note") or "Edited in the panel",
                                        cast=None if body.get("cast") is None
                                        else {item["name"]: item["voice"] for item in body["cast"]},
                                        look={key: body.get(key) for key in ("grade", "grain", "letterbox",
                                                                             "transitions", "caption_style")})
    except ProjectError as error:
        raise ProjectRefused("video_project_stale" if error.stale else "video_project_invalid") from None
    if making:
        _make_unless_asking(project, version.number)
    return video_projects.view(_stored(project), version.number)


def _track(reference: str, conversation_id: str) -> str:
    """The name, in this chat, of one of the person's own tracks (V15's track library): a sound file of any chat,
    copied into this one when it is another's."""
    from row_bot.application.attachments import AttachmentError, copy_attachment, inspect_attachment

    try:
        track = inspect_attachment(reference)
        if not str(track["mime_type"]).startswith("audio/"):
            raise ProjectRefused("video_project_invalid")
        if reference.rsplit(":", 1)[0] != conversation_id:
            track = copy_attachment(reference, conversation_id)
    except AttachmentError:
        raise ProjectRefused("video_project_invalid") from None
    return str(track["name"])


def approve_video_scenes(project_id: str, body: dict[str, Any]) -> dict[str, Any] | None:
    project = _project(project_id)
    if project is None:
        return None
    try:
        version = video_projects.approve(project, list(body["scene_ids"]), bool(body["approved"]),
                                         base=int(body["base"]))
    except ProjectError as error:
        raise ProjectRefused("video_project_stale" if error.stale else "video_project_invalid") from None
    return video_projects.view(_stored(project), version.number)


def video_scene_frame(project_id: str, scene_id: str, number: int | None = None) -> bytes | None:
    """A storyboard card's frame, a JPEG; None when the scene has none to show."""
    project = _project(project_id)
    return None if project is None else video_projects.scene_frame(project, scene_id, number)


def restore_video_project(project_id: str, number: int) -> dict[str, Any] | None:
    project = _project(project_id)
    if project is None:
        return None
    old = project.version(number)
    if old is not None and not old.edit_id:
        _need_ffmpeg()
    try:
        version = video_projects.restore(project, number, by="you")
    except ProjectError:
        raise ProjectRefused("video_project_invalid") from None
    if not version.edit_id:
        _make_unless_asking(project, version.number)
    return video_projects.view(_stored(project), version.number)


def stop_video_project(project_id: str, number: int) -> dict[str, Any] | None:
    """The person's Stop: no approval. No line is said after the one under way. That one, or its edit, is waited for
    briefly, so what the panel asks next is only the rest."""
    from row_bot import video_edits

    project = _project(project_id)
    if project is None or project.version(number) is None:
        return None
    edit = video_projects.stop(project, number, wait=video_projects.LINE_SECONDS)
    if edit is not None:
        video_edits.wait(edit, 15)
    return video_projects.view(_stored(project), number)


def export_video_project(project_id: str, shape: str) -> dict[str, Any] | None:
    project = _project(project_id)
    if project is None:
        return None
    _need_ffmpeg()
    try:
        video_projects.export(project, shape)
    except ProjectError:
        raise ProjectRefused("video_project_not_made") from None
    return video_projects.view(_stored(project))


def make_video_project(project_id: str, number: int | None = None, *, voice: str = "",
                       characters: int = 0) -> dict[str, Any] | None:
    """Make a version. *voice* "cloud": the person agreed to *characters* going to their cloud voice; "own": they
    chose Row-Bot's own voice for it instead, as a new version, so one voice says the whole film."""
    from row_bot import cloud_narration
    from row_bot.tts import TTSService

    project = _project(project_id)
    if project is None or (number is not None and project.version(number) is None):
        return None
    _need_ffmpeg()
    try:
        version = project.version(number or project.latest.number) or project.latest
        if voice == "own":
            service = TTSService()
            service.reload_settings()
            version = video_projects.change(project, by="you", base=version.number, voice=service.voice,
                                            note="Row-Bot's own voice")
            project = _stored(project)
        asked = video_projects.voice_ask(project, version)
        if asked is not None:
            if voice != "cloud" or characters < asked.characters:
                raise ProjectRefused("video_project_asks_voice")
            cloud_narration.agree(project.conversation_id, asked.voice, characters)
        video_projects.make(project, version.number,
                            cloud_agreed=video_projects.cloud_lines(project, version) is not None)
    except ProjectError as error:
        raise ProjectRefused("video_project_stale" if error.stale else "video_project_invalid") from None
    return video_projects.view(_stored(project), version.number)
