"""Video projects (5.3.1 B3): a video as scenes, versioned, shared by the Video panel and Row-Bot.

Real attachment storage in an isolated data folder; the voice, ffmpeg and the edit job are fakes,
so nothing is spoken, encoded or downloaded.
"""
from __future__ import annotations

import threading

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401
from tests.subsystem.agents.test_linked_conversations import linked, settle  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64


def _wav(seconds: float) -> bytes:
    """A silent WAV this long: the length a scene's voice line is measured by."""
    import io
    import wave

    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * int(8000 * seconds))
    return out.getvalue()


@pytest.fixture
def studio(platform, monkeypatch):  # noqa: F811
    """A chat holding two clips; speaking returns a tiny voice file; edits are captured, not run."""
    from row_bot import sound, video_edits
    from row_bot.application.attachments import register_attachment

    for name in ("signup.mp4", "pricing.mp4"):
        register_attachment("conversation-a", name, MP4)
    said: list[str] = []
    voices: list[dict] = []
    started: list = []

    def speak(text, **options):
        said.append(text)
        voices.append({key: options[key] for key in ("voice", "speed") if key in options})
        return sound.Speech(wav=_wav(1.5), seconds=1.5, voice="test-voice")

    def start(request):
        started.append(request)
        edit = video_edits.VideoEdit(edit_id=f"edit-{len(started):08x}", conversation_id=request.conversation_id,
                                     kind="video", summary="", output_name=request.output_name, started_at=1.0,
                                     status="editing")
        video_edits._ensure_loaded()
        video_edits._RECORDS[edit.edit_id] = edit
        return edit

    real_speak = sound.speak
    monkeypatch.setattr(sound, "speak", speak)
    monkeypatch.setattr("row_bot.tts.TTSService.is_installed", lambda self: True)  # Row-Bot's voice is here.
    monkeypatch.setattr(video_edits, "start", start)
    yield {"said": said, "voices": voices, "started": started, "real_speak": real_speak}
    # A make runs on its own thread; finish it here, so it never writes into the next test's fresh databases.
    for thread in threading.enumerate():
        if thread.name.startswith("row-bot-vid-"):
            thread.join(timeout=10)


def _wait(project_id: str, number: int):
    import threading

    from row_bot import video_projects

    for _ in range(300):
        version = video_projects.get(project_id).version(number)
        if version.edit_id or version.status == "failed":
            return version
        threading.Event().wait(0.01)
    raise AssertionError("the video was never started")


SCENES = [
    {"source": "signup.mp4", "start": 1, "end": 4, "line": "First, sign up.", "card": "Sign up"},
    {"source": "pricing.mp4", "speed": 2, "zoom": [0.5, 0, 0.5, 0.5], "line": "Then pick a plan."},
]


def test_every_change_is_a_new_version_that_keeps_voices_whose_lines_stayed_and_going_back_is_one_more(studio):
    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Launch demo", SCENES, music="", note="First cut")
    first = project.latest
    assert (first.number, first.by, first.note, len(first.scenes)) == (1, "row-bot", "First cut", 2)
    video_projects.make(project, 1)
    made = _wait(project.project_id, 1)
    assert studio["said"] == ["First, sign up.", "Then pick a plan."], "each line is voiced in the person's voice"
    render = studio["started"][0]  # Its render is a draft, version 1 of the project; its voice lines are working.
    assert (render.role, render.output_id, render.version) == ("draft", project.project_id, 1)
    from row_bot.application.attachments import list_conversation_files

    assert {item["role"] for item in list_conversation_files("conversation-a")
            if item["name"].endswith(".wav")} == {"working"}
    assert all(scene.voice and scene.voiced == scene.line for scene in made.scenes)

    scenes = [dict(SCENES[0], scene_id=made.scenes[0].scene_id),
              dict(SCENES[1], scene_id=made.scenes[1].scene_id, line="Then pick the plan that fits.")]
    second = video_projects.change(project, by="you", base=1, scenes=scenes, note="Edited in the panel")
    assert (second.number, second.by) == (2, "you")
    assert video_projects.changed_scenes(project, second) == [made.scenes[1].scene_id]
    assert second.scenes[0].voice == made.scenes[0].voice, "an unchanged line keeps its voice"
    assert [scene.line for scene in video_projects.needs_voice(second)] == ["Then pick the plan that fits."]

    with pytest.raises(video_projects.ProjectError) as refused:
        video_projects.change(project, by="you", base=1, scenes=scenes)
    assert refused.value.stale, "a change made on an older version never overwrites a newer one"

    back = video_projects.restore(project, 1, by="you")
    assert (back.number, back.note, back.edit_id) == (3, "Back to version 1", made.edit_id), "its video is reused"
    assert [item.number for item in video_projects.get(project.project_id).versions] == [1, 2, 3]


def test_a_change_saved_while_the_panel_reads_the_project_waits_for_the_read_and_is_kept(studio, monkeypatch):
    """On Windows a file open for reading refuses a save's replace (seen on CI): the save waits, then lands."""
    import pathlib
    import threading

    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Launch demo", SCENES, note="First cut")
    reading, release = threading.Event(), threading.Event()
    read_text = pathlib.Path.read_text

    def slow_read(self, *args, **kwargs):
        if self.name == f"{project.project_id}.json" and threading.current_thread() is reader:
            with open(self, encoding="utf-8"):  # The file is open, as a reader holds it.
                reading.set()
                release.wait(5)
        return read_text(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "read_text", slow_read)
    reader = threading.Thread(target=video_projects.get, args=(project.project_id,))
    reader.start()
    assert reading.wait(5)
    saved = threading.Event()
    errors: list[BaseException] = []

    def save():
        try:
            video_projects.change(project, by="you", base=1, title="Launch demo, shorter")
        except BaseException as error:  # noqa: BLE001 - reported below
            errors.append(error)
        saved.set()

    writer = threading.Thread(target=save)
    writer.start()
    assert not saved.wait(0.2), "the save waits while the project is being read"
    release.set()
    reader.join(5)
    writer.join(5)
    assert errors == []
    assert video_projects.get(project.project_id).latest.number == 2


def test_making_a_version_renders_its_scenes_in_one_edit_with_its_voices_music_and_checks(studio):
    from row_bot import video_projects
    from row_bot.application.attachments import register_attachment

    register_attachment("conversation-a", "music-calm.wav", b"RIFF\x00\x00\x00\x00WAVE" + b"0" * 32)
    project = video_projects.create("conversation-a", "Launch demo", SCENES, music="music-calm.wav",
                                    captions=True)
    video_projects.make(project, 1)
    version = _wait(project.project_id, 1)

    request = studio["started"][0]
    assert [media.label for media in request.sources] == ["signup.mp4", "pricing.mp4"]
    scenes, music = request.steps
    assert scenes.op == "scenes" and scenes.style == "caption"
    assert [(cut.input, cut.start, cut.end, cut.speed, cut.card) for cut in scenes.scenes] == [
        (0, 1.0, 4.0, 1.0, "Sign up"), (1, 0.0, None, 2.0, "")]
    assert scenes.scenes[1].zoom == (0.5, 0.0, 0.5, 0.5)
    assert (music.op, music.role, music.source, music.volume) == ("sound", "music", "music-calm.wav", 0.3)
    assert set(request.sounds) == {cut.voice for cut in scenes.scenes} | {"music-calm.wav"}
    assert [cut.voice_seconds for cut in scenes.scenes] == [1.5, 1.5], "each scene lasts at least its line"
    assert request.check, "the review card's checks are read from the finished video"
    view = video_projects.view(video_projects.get(project.project_id))
    assert (view["status"], view["edit"]["edit_id"]) == ("rendering", version.edit_id)


def test_the_finished_check_knows_what_a_recording_did_and_which_character_a_shot_shows(studio):
    """C8: words over a clicked button and AI shots of one character drifting apart are read from what each scene's
    footage is: its recording's action log, and its file's character or style tag in Library › Media."""
    import time

    from row_bot import media_library, recordings, video_projects
    from row_bot.application.attachments import register_attachment
    from row_bot.video_check import Footage

    saved = register_attachment("conversation-a", "generated-recording.mp4", MP4)
    record = recordings.Recording(recording_id="rec-0c8c8c8c", conversation_id="conversation-a", kind="browser",
                                  started_at=time.time() - 60, max_seconds=300, status="saved",
                                  media_ref=saved["attachment_ref"], mime_type="video/mp4",
                                  actions=[[1.0, 2.0, "click", 0.4, 0.9, 0.1, 0.05, "button \"Send\""]])
    recordings._ensure_loaded()
    recordings._RECORDS[record.recording_id] = record
    shot = register_attachment("conversation-a", "maya-at-the-door.mp4", MP4)
    media_library.set_tags(shot["attachment_ref"], ["character: maya", "draft"])
    project = video_projects.create("conversation-a", "Maya", [
        {"source": "rec-0c8c8c8c", "end": 3, "line": "Send it."}, {"card": "Later", "end": 2},
        {"source": "maya-at-the-door.mp4", "line": "Maya comes home."}])
    video_projects.make(project, 1)
    _wait(project.project_id, 1)

    assert studio["started"][0].footage == [
        Footage(actions=((1.0, 2.0, "click", 0.4, 0.9, 0.1, 0.05, "button \"Send\""),)), Footage(),
        Footage(look="character: maya")]


def test_each_scene_says_its_own_line_when_the_title_has_a_version_number_and_runs_long(studio):
    """A title like "Row-Bot 5.3.1 beta | …" once named every scene's voice "Row-Bot 5.3.wav", so each scene
    played the last one's line."""
    from row_bot import video_projects

    title = "Row-Bot 5.3.1 beta | Linked conversations, from meeting notes to a checklist in a sandbox"
    project = video_projects.create("conversation-a", title, SCENES)
    video_projects.make(project, 1)
    _wait(project.project_id, 1)

    request = studio["started"][0]
    voices = [cut.voice for cut in request.steps[0].scenes]
    assert len(set(voices)) == 2 and all(voice.startswith("Row-Bot 5.3.1 beta") for voice in voices)
    assert set(request.sounds) == set(voices)
    # The version is no part of the name (W4): a title that has one is never "… v2 v1.mp4".
    assert request.output_name == "Row-Bot 5.3.1 beta - Linked conversations, from meeting note.mp4"


def test_narration_said_over_the_whole_video_is_part_of_the_project_and_its_lines_are_not_said_again(studio):
    """The Release kit dubbed a whole-video voice onto a picture-only version outside the project, so the Video
    panel showed a silent video. Narration is the project's own now."""
    from row_bot import video_projects
    from row_bot.application.attachments import register_attachment

    register_attachment("conversation-a", "launch-script.wav", b"RIFF\x00\x00\x00\x00WAVE" + b"0" * 32)
    project = video_projects.create("conversation-a", "Launch demo", SCENES, narration="launch-script.wav")
    video_projects.make(project, 1)
    _wait(project.project_id, 1)

    request = studio["started"][0]
    scenes, narration = request.steps
    assert studio["said"] == [] and all(not cut.voice for cut in scenes.scenes), "no line is said one by one"
    assert (narration.op, narration.role, narration.source, narration.start) == (
        "sound", "voice", "launch-script.wav", 0.0)
    assert set(request.sounds) == {"launch-script.wav"}
    assert video_projects.view(video_projects.get(project.project_id))["narration"] == "launch-script.wav"
    assert "Narration: launch-script.wav" in video_projects.summary(video_projects.get(project.project_id))

    back = video_projects.change(video_projects.get(project.project_id), by="you", narration="")
    video_projects.make(video_projects.get(project.project_id), back.number)
    _wait(project.project_id, back.number)
    assert studio["said"] == ["First, sign up.", "Then pick a plan."], "without it, each scene says its line"


def test_a_title_card_scene_needs_no_video_and_a_video_of_cards_alone_needs_none_at_all(studio):
    """5.3.1 beta F17: a 3-second title card couldn't be made without a source clip, so the model made background
    videos with ffmpeg in the person's workspace."""
    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Launch demo", [
        {"card": "Row-Bot 5.3", "line": "Meet Row-Bot.", "speed": 2, "zoom": [0, 0, 0.5, 0.5]},
        {"source": "signup.mp4", "start": 1, "end": 4},
        {"card": "row-bot.ai", "end": 2}])
    title, _clip, end = project.latest.scenes
    assert (title.source, title.start, title.end, title.speed, title.zoom) == ("", 0.0, 3.0, 1.0, None)
    assert (end.start, end.end) == (0.0, 2.0)
    view = video_projects.view(project)
    assert view["scenes"][0]["source_ref"] is None, "the preview shows it as a still card"
    assert "1. [" in (text := video_projects.summary(project)) and "title card 0–3 s" in text

    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    request = studio["started"][0]
    assert len(request.sources) == 1, "only the clip is an input"
    cuts = request.steps[0].scenes
    assert [cut.input for cut in cuts] == [None, 0, None] and cuts[0].voice, "the card still says its line"

    cards = video_projects.create("conversation-a", "Teaser", [{"card": "Coming soon"}])
    video_projects.make(cards, 1)
    _wait(cards.project_id, 1)
    assert studio["started"][1].sources == [], "a video of cards alone has no input"


def test_a_title_with_its_own_version_number_names_every_version_once(studio):
    """W4: "Living Buddy v2" was saved as "Living Buddy v2 v1.mp4"; a version now lives in the file's record."""
    from row_bot import media_sources, video_projects
    from row_bot.application.attachments import register_attachment

    project = video_projects.create("conversation-a", "Living Buddy v2", SCENES)
    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    video_projects.change(project, by="you", base=1, scenes=[SCENES[0]], note="Shorter")
    video_projects.make(video_projects.get(project.project_id), 2)
    _wait(project.project_id, 2)

    renders = studio["started"]
    saved = [register_attachment("conversation-a", request.output_name, MP4 + bytes([request.version]),
                                 role=request.role, output_id=request.output_id, version=request.version)
             for request in renders]

    assert [request.output_name for request in renders] == ["Living Buddy v2.mp4"] * 2
    assert [item["name"] for item in saved] == ["Living Buddy v2.mp4"] * 2
    [older] = media_sources.find("Living Buddy v2@v1", "conversation-a")
    [newest] = media_sources.find("Living Buddy v2", "conversation-a")
    assert (older.ref, newest.ref) == (saved[0]["attachment_ref"], saved[1]["attachment_ref"])


def test_a_made_version_exports_in_another_shape_and_as_a_gif(studio):
    from row_bot import video_edits, video_projects
    from row_bot.application.attachments import register_attachment

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    with pytest.raises(video_projects.ProjectError, match="Make this version first"):
        video_projects.export(project, "9:16")
    video_projects.make(project, 1)
    made = video_edits.get(_wait(project.project_id, 1).edit_id)
    saved = register_attachment("conversation-a", "Launch demo v1.mp4", MP4)
    video_edits._set(made, status="saved", media_ref=saved["attachment_ref"], mime_type="video/mp4")

    video_projects.export(project, "9:16")
    for _ in range(300):
        if "9:16" in video_projects.get(project.project_id).latest.exports:
            break
        __import__("threading").Event().wait(0.01)
    tall = studio["started"][-1]
    assert tall.steps[0].aspect == "9:16" and tall.output_name == "Launch demo 9x16.mp4"
    video_projects.export(project, "gif")
    gif = studio["started"][-1]
    assert gif.gif and [media.ref for media in gif.sources] == [saved["attachment_ref"]]
    exports = video_projects.view(video_projects.get(project.project_id))["exports"]
    assert [item["shape"] for item in exports] == ["9:16", "gif"]
    assert video_projects.get(project.project_id).latest.edit_id == made.edit_id, "the version's own video stays"
    with pytest.raises(video_projects.ProjectError, match="Export as"):
        video_projects.export(project, "4:3")


def test_an_export_asked_for_is_in_the_answer_until_its_edit_is_there(studio, monkeypatch):
    """The panel's Make showed nothing: the answer left out an export whose edit wasn't saved yet (19 Dec)."""
    from row_bot import video_edits, video_projects
    from row_bot.application.attachments import register_attachment

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    video_projects.make(project, 1)
    made = video_edits.get(_wait(project.project_id, 1).edit_id)
    saved = register_attachment("conversation-a", "Launch demo v1.mp4", MP4)
    video_edits._set(made, status="saved", media_ref=saved["attachment_ref"], mime_type="video/mp4")

    ready, start = threading.Event(), video_edits.start

    def held(request):
        assert ready.wait(10)
        return start(request)

    def now():
        seen = video_projects.view(video_projects.get(project.project_id))
        return seen["exports_starting"], [item["shape"] for item in seen["exports"]]

    monkeypatch.setattr(video_edits, "start", held)
    assert now() == ([], [])
    video_projects.export(project, "9:16")
    before = video_projects.get(project.project_id)
    assert now() == (["9:16"], []), "asked for, its edit not there yet"
    ready.set()
    for thread in threading.enumerate():
        if thread.name == f"row-bot-{project.project_id}-9:16":
            thread.join(timeout=10)
    assert now() == ([], ["9:16"])
    moved_on = video_projects.view(before)
    assert [item["shape"] for item in moved_on["exports"]] == ["9:16"], \
        "an export that moved on since the project was read is never missing from both"


@pytest.mark.parametrize(("options", "scene", "silent"), [
    ({"voice_lines": False}, {}, True),
    ({}, {}, False),
    ({"voice_lines": False, "music": "fit"}, {}, False),
    ({"voice_lines": False}, {"effects": ["rain"]}, False),
])
def test_only_a_video_asked_for_with_no_voice_music_or_effects_may_be_silent(studio, options, scene, silent):
    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Slides", [{"source": "signup.mp4", "end": 3, **scene}], **options)
    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    assert studio["started"][0].silent is silent


def test_no_sound_goes_with_the_storyboard_and_keeps_what_would_be_heard(studio):
    from row_bot import video_projects

    scenes = [{"source": "signup.mp4", "end": 3, "line": "Sign up.", "effects": ["rain"]},
              {"source": "pricing.mp4", "end": 3}]
    project = video_projects.create("conversation-a", "Quiet", scenes, music="fit", silent=True)
    assert video_projects.view(project)["silent"] is True
    told = video_projects.summary(project)
    assert "Sound: none, as asked." in told and "the words of scene 1 won't be heard" in told
    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    asked = studio["started"][0]
    assert (asked.mute, asked.silent, asked.score, studio["said"]) == (True, True, "", [])
    assert [step.op for step in asked.steps] == ["scenes"], "nothing is laid"
    assert not any(cut.voice or cut.effects for cut in asked.steps[0].scenes)

    kept = video_projects.get(project.project_id)
    assert (kept.latest.music, kept.latest.scenes[0].line, kept.latest.scenes[0].effects) == ("fit", "Sign up.",
                                                                                             ["rain"])
    assert video_projects.change(kept, by="you", title="Quieter").silent, "it stays with the video"
    assert not video_projects.change(kept, by="row-bot", music="fit").silent, "asking for music is asking to hear it"
    assert video_projects.restore(kept, 1, by="you").silent


def test_a_wrong_video_id_names_the_videos_of_this_chat(studio, monkeypatch):
    from row_bot import video_projects
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    assert video_project_tool._video(action="status", project="film") == (
        "film isn't a video project in this chat: use action create.")
    made = video_projects.create("conversation-a", "Harbour", [{"source": "signup.mp4", "end": 3}])
    assert f'{made.project_id} "Harbour"' in video_project_tool._video(action="status", project="film")


def test_a_storyboard_with_nothing_to_hear_says_so_before_it_is_made(studio):
    from row_bot import video_projects

    silent_ones = [{"source": "signup.mp4", "end": 3}, {"source": "pricing.mp4", "end": 3}]
    nothing = video_projects.summary(video_projects.create("conversation-a", "Walk", silent_ones))
    assert "no voice, music or effects planned" in nothing and "silent true" in nothing
    said = video_projects.create("conversation-a", "Walk", [{**silent_ones[0], "line": "Hello."}, silent_ones[1]])
    assert "no voice, music" not in video_projects.summary(said)


def test_an_export_that_cannot_be_made_says_why_in_the_videos_summary(studio, monkeypatch):
    """R5 (12 Nov): a 9:16 export twice made no file and said nothing; the summary never listed exports."""
    import threading

    from row_bot import media_sources, video_edits, video_projects
    from row_bot.application.attachments import register_attachment

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    video_projects.make(project, 1)
    made = video_edits.get(_wait(project.project_id, 1).edit_id)
    saved = register_attachment("conversation-a", "Launch demo v1.mp4", MP4)
    video_edits._set(made, status="saved", media_ref=saved["attachment_ref"], mime_type="video/mp4")

    def gone(value, conversation, **_options):
        raise media_sources.SourceError(f"{value} isn't in this chat any more.")

    found = media_sources.resolve
    monkeypatch.setattr(media_sources, "resolve", gone)
    video_projects.export(project, "9:16")
    for _ in range(300):
        if "9:16" in video_projects.get(project.project_id).latest.export_problems:
            break
        threading.Event().wait(0.01)
    summary = video_projects.summary(video_projects.get(project.project_id))
    assert "Export 9:16: not made: Footage missing: scene 1 (signup.mp4), scene 2 (pricing.mp4)" in summary
    assert video_projects.get(project.project_id).latest.edit_id == made.edit_id, "the version's own video stays"

    monkeypatch.setattr(media_sources, "resolve", found)
    video_projects.export(project, "9:16")
    for _ in range(300):
        if "9:16" in video_projects.get(project.project_id).latest.exports:
            break
        threading.Event().wait(0.01)
    summary = video_projects.summary(video_projects.get(project.project_id))
    assert "not made" not in summary and "Export 9:16:" in summary, "trying again clears the old reason"


def test_the_brand_kit_is_used_for_every_video_unless_a_version_turns_it_off(studio):
    import io

    from PIL import Image

    from row_bot import video_brand, video_projects
    from row_bot.application.attachments import register_attachment

    assert video_brand.load() == video_brand.Brand(), "a plain default until it's saved"
    picture = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 0, 0)).save(picture, format="PNG")
    logo = register_attachment("conversation-a", "logo.png", picture.getvalue())["attachment_ref"]
    clip = next(item["ref"] for item in __import__("row_bot.media_library", fromlist=["items"]).items()
                if item["kind"] == "video")
    for wrong, words in (({"colour": "red"}, "hex colour"), ({"captions": "huge"}, "Captions are"),
                         ({"logo": clip}, "a picture from Library")):
        with pytest.raises(video_brand.BrandError, match=words):
            video_brand.save(wrong)
    saved = video_brand.save({"colour": "#112233", "captions": "bold", "logo": logo, "intro": "  Row-Bot  ",
                              "outro": "row-bot.ai", "music_mood": "upbeat"})
    assert video_brand.load() == saved and saved.intro == "Row-Bot"

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    look = studio["started"][-1].steps[0].look
    assert (look.colour, look.captions, look.intro, look.outro) == ((17, 34, 51), "bold", "Row-Bot", "row-bot.ai")
    assert look.logo.startswith(b"\x89PNG"), "the logo, ready to lay over the video"

    plain = video_projects.change(project, by="you", brand=False, note="Without the brand")
    video_projects.make(project, plain.number)
    _wait(project.project_id, plain.number)
    assert studio["started"][-1].steps[0].look is None
    assert video_projects.view(video_projects.get(project.project_id))["brand"] is False


def test_how_recordings_show_and_who_says_the_lines_are_the_persons_choice(studio):
    """5.3.2: nothing about a video's look or voice is fixed: the brand kit sets it for every video, and a video
    may choose its own voice; choosing another voice says its lines again in it."""
    from row_bot import video_brand, video_projects

    for wrong, words in (({"framing": "tilted"}, "Footage is"), ({"camera": "shaky"}, "The camera is"),
                         ({"voice": "nobody"}, "no voice called"), ({"voice_speed": 3}, "speed is")):
        with pytest.raises(video_brand.BrandError, match=words):
            video_brand.save(wrong)
    video_brand.save({"framing": "full", "camera": "still", "voice": "bm_george", "voice_speed": 0.9})

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    look = studio["started"][-1].steps[0].look
    assert (look.framing, look.camera) == ("full", "still")
    assert studio["voices"] and all(options == {"voice": "bm_george", "speed": 0.9} for options in studio["voices"])

    studio["voices"].clear()
    own = video_projects.change(project, by="you", voice="af_heart", note="Another voice")
    video_projects.make(project, own.number)
    _wait(project.project_id, own.number)
    assert len(studio["voices"]) == len(SCENES) and studio["voices"][0] == {"voice": "af_heart", "speed": 0.9}, \
        "every line said again in the video's own voice, at the kit's speed"
    view = video_projects.view(video_projects.get(project.project_id))
    assert (view["voice"], view["voice_speed"]) == ("af_heart", 0.0)
    studio["voices"].clear()
    again = video_projects.change(project, by="you", note="Same voice")
    video_projects.make(project, again.number)
    _wait(project.project_id, again.number)
    assert studio["voices"] == [], "lines already said in that voice aren't said again"


def test_a_recordings_beats_become_its_scenes_live_as_it_is_work_sped_up_and_cuts_left_out(studio):
    import time

    from row_bot import recordings, video_projects
    from row_bot.application.attachments import register_attachment

    saved = register_attachment("conversation-a", "generated-recording.mp4", MP4)
    record = recordings.Recording(recording_id="rec-0a0b0c0d", conversation_id="conversation-a", kind="browser",
                                  started_at=time.time() - 30, max_seconds=300, status="saved",
                                  media_ref=saved["attachment_ref"], mime_type="video/mp4",
                                  beats=[[4.0, "work", "Waiting for the build"],
                                         [16.5, "live", "Your shop's orders", "Here are this morning's orders."],
                                         [22.0, "cut", "", ""], [25.0, "live", "", ""]])
    recordings._ensure_loaded()
    recordings._RECORDS[record.recording_id] = record

    scenes = video_projects.scenes_from_beats("rec-0a0b0c0d", "conversation-a")
    assert [(scene["start"], scene["end"], scene["speed"]) for scene in scenes] == [
        (0.0, 4.0, 1.0), (4.0, 16.5, 4.0), (16.5, 22.0, 1.0), (25.0, None, 1.0)]
    assert [(scene["card"], scene["line"]) for scene in scenes[1:3]] == [
        ("Waiting for the build", ""), ("Your shop's orders", "Here are this morning's orders.")], \
        "each beat's note is its scene's title and its line is said over it (a beat from before 5.3.2 has none)"
    project = video_projects.create("conversation-a", "Sign-up walkthrough", scenes)
    assert [scene.source for scene in project.latest.scenes] == ["rec-0a0b0c0d"] * 4
    with pytest.raises(video_projects.ProjectError, match="isn't a recording in this chat"):
        video_projects.scenes_from_beats("rec-0a0b0c0d", "conversation-b")


def test_the_live_preview_gets_each_scenes_video_and_its_voice_while_its_line_is_unchanged(studio):
    from row_bot import video_projects
    from row_bot.application.attachments import list_conversation_files

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    files = {item["name"]: item["attachment_ref"] for item in list_conversation_files("conversation-a")}
    before = video_projects.view(video_projects.get(project.project_id))["scenes"]
    assert [scene["source_ref"] for scene in before] == [files["signup.mp4"], files["pricing.mp4"]]
    assert [scene["voice_ref"] for scene in before] == [None, None], "nothing voiced yet"

    video_projects.make(project, 1)
    made = _wait(project.project_id, 1)
    voices = {item["name"]: item["attachment_ref"] for item in list_conversation_files("conversation-a")}
    after = video_projects.view(video_projects.get(project.project_id))["scenes"]
    assert [scene["voice_ref"] for scene in after] == [voices[scene.voice] for scene in made.scenes]

    edited = [dict(SCENES[0], scene_id=made.scenes[0].scene_id, line="A new first line."),
              dict(SCENES[1], scene_id=made.scenes[1].scene_id)]
    changed = video_projects.change(project, by="you", scenes=edited)
    scenes = video_projects.view(video_projects.get(project.project_id), changed.number)["scenes"]
    assert scenes[0]["voice_ref"] is None and scenes[1]["voice_ref"] == after[1]["voice_ref"]


def test_scenes_that_cannot_be_used_are_refused_plainly(studio):
    from row_bot import video_projects

    for scenes, words in (([], "at least one scene"), ([{"source": "missing.mp4"}], "Scene 1"),
                          ([{"source": "signup.mp4", "speed": 9}], "speed is 0.25 to 4"),
                          ([{"source": "signup.mp4", "start": 5, "end": 4}], "ends before it starts"),
                          ([{"line": "Hello."}], "give it a card to make it a title card"),
                          ([{"footage": "ai"}], "say what it shows, so its AI shot can be made"),
                          ([{"footage": "film"}], "its footage is one of clip, picture, ai, card or screen")):
        with pytest.raises(video_projects.ProjectError, match=words):
            video_projects.create("conversation-a", "Demo", scenes)


def test_the_video_tool_makes_a_project_and_its_step_shows_the_project_card(studio, monkeypatch):
    from row_bot import ffmpeg_runtime
    from row_bot.application.conversation_traces import _public_specialization, specialize_tool_result
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(video_project_tool, "MAKE_SECONDS", 0.0)
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())

    result = video_project_tool._video(action="create", title="Launch demo", scenes=SCENES, note="First cut")
    first = result.splitlines()[0]
    assert first.startswith("Video project vid-") and first.endswith(
        ': Output "Launch demo" v1 (storyboard); version 1 of 1, 2 scenes, nothing made yet.')
    assert '1. [s' in result and 'signup.mp4 1–4 s, card "Sign up" — "First, sign up."' in result
    assert studio["started"] == [], "a video of several scenes is a storyboard first: nothing is made"
    project_id = first.split()[2].rstrip(":")
    public = _public_specialization(specialize_tool_result({"name": "video", "content": result}))
    assert (public["kind"], public["project_id"]) == ("video_project", project_id)
    made = video_project_tool._video(action="make", project=project_id)
    assert made.splitlines()[0].endswith(': Output "Launch demo" v1 (draft); version 1 of 1, 2 scenes, '
                                         'voicing the lines.')
    assert _wait(project_id, 1).edit_id and len(studio["started"]) == 1

    assert "no earlier version" in video_project_tool._video(action="undo", project=project_id)
    assert "isn't a video project in this chat" in video_project_tool._video(action="status", project="vid-00000000")


def test_a_scene_follows_where_its_recordings_pointer_was(studio):
    """V3: a square or tall cut of a scene without a zoom is centred on the pointer, so what's used stays in frame."""
    import time

    from row_bot import recordings, video_projects

    record = recordings.Recording(recording_id="rec-0f0e0d0c", conversation_id="conversation-a", kind="browser",
                                  started_at=time.time() - 30, max_seconds=300, status="saved",
                                  trail=[[1.0, 0.2, 0.3], [2.0, 0.25, 0.35], [3.0, 0.3, 0.3],
                                         [11.0, 0.9, 0.1], [12.0, 0.95, 0.05]])
    recordings._ensure_loaded()
    recordings._RECORDS[record.recording_id] = record

    assert video_projects.pointer_focus("rec-0f0e0d0c", 0.0, 5.0) == (0.25, 0.3)
    assert video_projects.pointer_focus("rec-0f0e0d0c", 10.0, None) == (0.925, 0.075)
    assert video_projects.pointer_focus("rec-0f0e0d0c", 5.0, 9.0) is None, "no moves then: the middle"
    assert video_projects.pointer_focus("clip.mp4", 0.0, 5.0) is None, "a file has no pointer"


def test_making_a_narrated_video_without_rowbots_voice_asks_for_it_first(studio, monkeypatch):
    from row_bot import ffmpeg_runtime, video_projects
    from row_bot.tools import approval_gate, video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())
    monkeypatch.setattr("row_bot.tts.TTSService.is_installed", lambda self: False)
    asked: list[str] = []
    monkeypatch.setattr(approval_gate, "approval_check", lambda payload, **_: asked.append(payload["question"]) or (
        "The person didn't allow downloading Row-Bot's voice; nothing was downloaded.", ""))
    project = video_projects.create("conversation-a", "Launch demo", SCENES)

    said = video_project_tool._video(action="make", project=project.project_id)

    assert said.startswith("The person didn't allow downloading Row-Bot's voice")
    assert asked == ["To narrate this video, Row-Bot needs a one-time 206 MB voice download."]
    assert video_projects.get(project.project_id, "conversation-a").latest.status != "rendering", "nothing made"


def test_a_made_video_comes_with_a_review_sheet_the_checks_already_looked_at(studio):
    """5.3.2: Row-Bot checks what it made, as a viewer sees it, before it says the video is finished; since C8
    the check looks at the sheet once itself, and the agent no longer runs its own vision passes."""
    from row_bot import video_edits, video_projects

    assert video_edits.review_times([0.0, 5.0, 6.0]) == [(1, 1.0), (1, 4.4), (2, 5.5)], \
        "a second into each scene and near its end; a short scene once"
    assert len(video_edits.review_times([float(at) for at in range(0, 200, 5)])) == video_edits.REVIEW_TILES
    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    video_projects.make(project, 1)
    made = video_edits.get(_wait(project.project_id, 1).edit_id)
    assert "Review sheet" not in video_projects.summary(video_projects.get(project.project_id)), "not before it's made"
    video_edits._set(made, status="saved", sheet="Launch demo v1 review.jpg")

    words = video_projects.summary(video_projects.get(project.project_id))
    assert "Review sheet: Launch demo v1 review.jpg" in words
    # C8: the checks already include one look at the sheet; Row-Bot fixes what they list, it doesn't look again.
    assert "don't look at it again with analyze_image" in words and "Look at it with analyze_image" not in words
    assert ("If a problem is still listed after two makes, stop, tell the person what's left, and ask whether to "
            "present it as it is.") in words
    assert video_projects.view(video_projects.get(project.project_id))["review_sheet"] == "Launch demo v1 review.jpg"


def test_a_narrated_video_needing_ffmpeg_and_the_voice_asks_once_for_both(studio, monkeypatch):
    """U25: one card before making it, naming both downloads, not two in a row."""
    from row_bot import ffmpeg_runtime, video_projects
    from row_bot.tools import approval_gate, video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: None)
    wheel = ffmpeg_runtime.WHEELS["windows-x86_64"]
    monkeypatch.setattr(ffmpeg_runtime, "current_wheel", lambda: wheel)
    monkeypatch.setattr("row_bot.tts.TTSService.is_installed", lambda self: False)
    asked: list[str] = []
    monkeypatch.setattr(approval_gate, "approval_check", lambda payload, **_: asked.append(payload["question"]) or (
        "The person didn't allow the downloads; nothing was downloaded or made.", ""))
    project = video_projects.create("conversation-a", "Launch demo", SCENES)

    said = video_project_tool._video(action="make", project=project.project_id)

    assert said.startswith("The person didn't allow the downloads")
    assert asked == [f"To make this video, Row-Bot needs two one-time downloads: a video tool "
                     f"({ffmpeg_runtime.size_words(wheel.size)}) and a voice (206 MB)."]
    assert video_projects.get(project.project_id, "conversation-a").latest.status != "rendering", "nothing made"


def test_a_wait_in_a_recorded_scene_needs_attention_once_its_line_is_said(studio):
    """Run 10: a "Thinking… 26s" shot survived into a finished demo; a spinner or a ticking timer moves, so the
    still check missed it. What the recording logged (clicks, typing, scrolls) shows where nothing was done: a
    wait of 8 s or more on the video after the scene's line needs attention; one sped up below that doesn't."""
    import time

    from row_bot import recordings, video_projects
    from row_bot.application.attachments import register_attachment
    from row_bot.video_editing import InputVideo, SceneCut, Step, VideoInfo, build_plan

    saved = register_attachment("conversation-a", "generated-recording.mp4", MP4)
    record = recordings.Recording(recording_id="rec-1a2b3c4d", conversation_id="conversation-a", kind="browser",
                                  started_at=time.time() - 60, max_seconds=300, status="saved",
                                  media_ref=saved["attachment_ref"], mime_type="video/mp4",
                                  actions=[[1.0, 2.0, "click"], [3.0, 6.0, "type"], [40.0, 41.0, "scroll"]])
    record.duration_seconds = 50.0
    recordings._ensure_loaded()
    recordings._RECORDS[record.recording_id] = record

    waits = video_projects.scene_waits("rec-1a2b3c4d", 0.0, 50.0)
    assert waits == ((0.0, 1.0), (2.0, 3.0), (6.0, 40.0), (41.0, 50.0))

    recording = [InputVideo("input-1.mp4", VideoInfo(50.0, 640, 360, 30.0, False))]

    def review(speed: float) -> list[str]:
        scene = SceneCut(input=0, start=0.0, end=50.0, speed=speed, line="Row-Bot reads the brief.",
                         voice="line-1.wav", voice_seconds=5.0, waits=waits)
        return build_plan(recording, [Step(op="scenes", scenes=[scene])], "output.mp4",
                          sounds={"line-1.wav": "sound-1.wav"}).review

    assert [line for line in review(1.0) if line.startswith("Waiting")] == [
        "Waiting: 0:06–0:40 shows nothing being done. Speed that part up or cut it.",
        "Waiting: 0:41–0:50 shows nothing being done. Speed that part up or cut it."]
    assert not [line for line in review(8.0) if line.startswith("Waiting")], "sped up, the waits pass quickly"


def test_make_returns_the_finished_video_when_it_is_made_within_the_wait(studio, monkeypatch):
    """92 status calls in one chat (22 Nov): make waits for the video instead of being polled."""
    from row_bot import ffmpeg_runtime, video_edits, waits
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())
    capture = video_edits.start

    def made(request):  # The renderer: done as soon as it starts.
        edit = capture(request)
        video_edits._set(edit, status="saved", ended_at=2.0)
        edit.done.set()
        return edit

    monkeypatch.setattr(video_edits, "start", made)

    project_id = video_project_tool._video(action="create", title="Launch demo", scenes=SCENES).split()[2][:-1]
    result = video_project_tool._video(action="make", project=project_id)

    assert result.splitlines()[0].endswith(
        ': Output "Launch demo" v1 (draft) · Launch demo.mp4; version 1 of 1, 2 scenes, made.')
    assert "checks back" not in result and waits.waiting("conversation-a") == []


def test_a_video_that_takes_longer_checks_back_by_itself_when_it_is_made(studio, linked, platform, monkeypatch):  # noqa: F811
    from row_bot import ffmpeg_runtime, video_edits, waits
    from row_bot.tools import video_project_tool
    from tests.subsystem.workflows.test_workflow_runs_as_chat import Recording, reply

    fake = Recording(reply("The video is made: here it is."))
    platform.stream_factory = fake.stream
    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(video_project_tool, "MAKE_SECONDS", 0.0)
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())

    project_id = video_project_tool._video(action="create", title="Launch demo", scenes=SCENES).split()[2][:-1]
    result = video_project_tool._video(action="make", project=project_id)

    assert "Row-Bot checks back here when it's made" in result and "Don't call status meanwhile" in result
    edit = video_edits.get(_wait(project_id, 1).edit_id)
    [record] = waits.waiting("conversation-a")
    assert (record["kind"], record["label"]) == ("video", "“Launch demo” version 1 is made")
    assert "checks back" in video_project_tool._video(action="status", project=project_id)
    assert len(waits.waiting("conversation-a")) == 1, "asking again sets no second wait"
    assert waits.tick(record["next_at"] + 1) == 0 and fake.prompts == [], "nothing runs while it's being made"

    video_edits._set(edit, status="saved", ended_at=2.0)
    assert waits.tick(record["next_at"] + 1 + waits.TICK_SECONDS) == 1
    settle(platform, "conversation-a")

    assert fake.prompts[0].startswith("Checked back: “Launch demo” version 1 is made.")
    assert "2 scenes, made." in fake.prompts[0] and waits.waiting("conversation-a") == []


def test_a_kit_saved_before_full_bleed_was_the_default_loads_full_and_a_chosen_framing_stays(studio):
    import json

    from row_bot import video_brand
    from row_bot.data_paths import get_row_bot_data_dir

    path = get_row_bot_data_dir() / "video-brand.json"
    path.write_text(json.dumps({"colour": "#112233", "framing": "framed"}), encoding="utf-8")
    assert (video_brand.load().framing, video_brand.load().colour) == ("full", "#112233"), \
        "its old default, not a choice"
    video_brand.update({"framing": "framed"})
    assert video_brand.load().framing == "framed", "chosen since: kept"


def test_how_the_person_says_videos_should_look_is_saved_for_every_next_video(studio):
    """R3 (12 Nov): "full screen, no captions" was said in three chats and never kept; a new kit is full screen."""
    from row_bot import video_brand
    from row_bot.tools.video_project_tool import _video

    assert video_brand.load().framing == "full", "edge to edge unless the person chooses framed"
    video_brand.save({"colour": "#112233", "intro": "Row-Bot", "framing": "framed"})

    said = _video(action="brand", framing="full", music_mood="upbeat")

    kit = video_brand.load()
    assert (kit.framing, kit.music_mood) == ("full", "upbeat")
    assert (kit.colour, kit.intro) == ("#112233", "Row-Bot"), "what wasn't said stays as it was"
    assert "every new video starts this way" in said and "framing full" in said
    assert _video(action="brand", music_mood="loud").startswith("The music mood is"), "a wrong value is refused"
    assert video_brand.load().music_mood == "upbeat"


# ── Any footage (C2) ────────────────────────────────────────────────────────


@pytest.fixture
def footage(studio, tmp_path, monkeypatch):
    """A workspace with a clip, a camera folder elsewhere with a photo, and the person answering approvals."""
    from row_bot.tools import approval_gate, registry

    workspace = tmp_path / "workspace"
    (workspace / "clips").mkdir(parents=True)
    (workspace / "clips" / "beach.mp4").write_bytes(MP4)
    camera = tmp_path / "camera"
    camera.mkdir()
    (camera / "DSC0001.JPG").write_bytes(b"\xff\xd8\xff photo")
    registry.set_tool_config("filesystem", "workspace_root", str(workspace))
    state = {"workspace": workspace, "photo": camera / "DSC0001.JPG", "asked": [], "answer": True, **studio}
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")  # Ask: the person answers.
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: state["asked"].append(payload) or state["answer"])
    return state


def test_a_picture_is_a_scene_held_for_its_line_and_never_sped_or_trimmed(footage):
    from row_bot import video_projects
    from row_bot.application.attachments import register_attachment

    register_attachment("conversation-a", "sunset.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    project = video_projects.create("conversation-a", "Holiday", [
        {"source": "sunset.png", "start": 4, "speed": 2, "line": "The last evening."},
        {"source": "sunset.png", "end": 6, "zoom": [0.6, 0.2, 0.3, 0.3]},
        {"source": "signup.mp4", "start": 1, "end": 4}])
    held, pushed, clip = project.latest.scenes
    assert (held.start, held.end, held.speed) == (0.0, None, 1.0), "a picture has no time of its own to cut"
    assert (pushed.end, pushed.zoom) == (6.0, [0.6, 0.2, 0.3, 0.3]), "shown 6 s, pushed in to its region"
    text = video_projects.summary(project)
    assert "sunset.png picture, as long as its line (else 3.5 s)" in text and "sunset.png picture, 6 s" in text

    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    request = footage["started"][0]
    assert [(media.label, media.kind) for media in request.sources] == [("sunset.png", "image"),
                                                                       ("signup.mp4", "video")]


def test_footage_in_the_workspace_and_elsewhere_is_used_where_it_is_never_copied_into_the_chat(footage):
    """Real footage is big: a phone's clip in the workspace or a camera's photo elsewhere is read in place when the
    video is made, never copied into the chat (whose files hold 200 MB at most). A file elsewhere is asked about
    once, when it joins the video."""
    from row_bot import video_projects
    from row_bot.application.attachments import list_conversation_files

    photo = str(footage["photo"])
    before = [item["name"] for item in list_conversation_files("conversation-a")]
    project = video_projects.create("conversation-a", "Holiday", [
        {"source": "clips/beach.mp4", "start": 2, "end": 9}, {"source": photo}, {"source": photo, "end": 2}])
    assert [asked["description"] for asked in footage["asked"]] == [
        f"Outside the workspace: {footage['photo'].resolve()}"], "asked once, for the file outside the workspace"

    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    [request] = footage["started"]
    assert [(media.path, media.ref) for media in request.sources] == [
        (footage["workspace"] / "clips" / "beach.mp4", ""), (footage["photo"].resolve(), "")], "read in place"
    assert [item["name"] for item in list_conversation_files("conversation-a")] == before, "nothing copied in"

    video_projects.change(project, by="row-bot", scenes=[
        *[{"scene_id": scene.scene_id, "source": scene.source, "start": scene.start, "end": scene.end}
          for scene in project.latest.scenes], {"card": "The end"}])
    assert len(footage["asked"]) == 1, "footage already in the video isn't asked about again"


def test_footage_moved_or_deleted_later_is_named_by_its_scene(footage):
    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Holiday", [
        {"card": "Day one"}, {"source": "clips/beach.mp4", "start": 2, "end": 9}, {"source": "signup.mp4"}])
    (footage["workspace"] / "clips" / "beach.mp4").unlink()

    words = ("Footage missing: scene 2 (clips/beach.mp4): moved, renamed or deleted since it joined the video. Ask "
             "the person to put it back, or give those scenes other footage.")
    assert words in video_projects.summary(video_projects.get(project.project_id))
    video_projects.make(project, 1)
    failed = _wait(project.project_id, 1)
    assert failed.status == "failed" and failed.problem.startswith(words) and footage["started"] == []


def test_a_video_holds_two_hundred_scenes_from_a_hundred_videos_and_pictures(footage):
    """60 scenes and 10 different sources were the most a video could have: too few for real footage."""
    from row_bot import video_edits, video_projects

    clips = footage["workspace"] / "clips"
    for index in range(100):
        (clips / (f"clip-{index:02d}.mp4" if index < 80 else f"photo-{index:02d}.jpg")).write_bytes(MP4)
    names = [f"clips/clip-{index:02d}.mp4" if index < 80 else f"clips/photo-{index:02d}.jpg" for index in range(100)]
    scenes = [{"source": names[number % 100], "start": 5, "end": 8} for number in range(200)]
    project = video_projects.create("conversation-a", "Year in review", scenes)
    assert len(project.latest.scenes) == 200

    video_projects.make(project, 1)
    edit = video_edits.get(_wait(project.project_id, 1).edit_id)
    assert len(footage["started"][0].sources) == 100 and len(footage["started"][0].steps[0].scenes) == 200
    video_edits._set(edit, status="saved", marks=[round(3.0 * index, 1) for index in range(201)])
    video_edits.sweep_leftovers()  # Read back from its saved record, as after a restart.
    shown = video_projects.view(video_projects.get(project.project_id))["scenes"]
    assert (shown[199]["at"], shown[199]["length"]) == (597.0, 3.0), "every scene's place on the made video is kept"

    for too_many, words in ((scenes + [{"card": "One more"}], "At most 200 scenes"),
                            ([*scenes[:100], {"source": "signup.mp4"}], "at most 100 different videos and pictures")):
        with pytest.raises(video_projects.ProjectError, match=words):
            video_projects.create("conversation-a", "Too long", too_many)


def test_a_file_elsewhere_is_allowed_for_that_video_only_and_a_new_one_asks_again(footage, tmp_path):
    """Allowing a camera's photo for one video is never a general permission to read outside the workspace: the
    project remembers that exact file, another file elsewhere asks, and another video asks for the same file."""
    from row_bot import video_projects

    photo = str(footage["photo"])
    other = tmp_path / "camera" / "DSC0002.JPG"
    other.write_bytes(b"\xff\xd8\xff photo")
    asked = footage["asked"]
    project = video_projects.create("conversation-a", "Holiday", [{"source": photo}])
    assert len(asked) == 1 and project.outside == [{"path": str(footage["photo"].resolve()), "by": "person"}]

    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    assert len(asked) == 1 and footage["started"][0].sources[0].path == footage["photo"].resolve(), \
        "made without asking again"
    video_projects.change(project, by="row-bot", scenes=[{"source": photo}, {"source": str(other)}])
    assert [item["description"] for item in asked[1:]] == [f"Outside the workspace: {other.resolve()}"], \
        "only the new file is asked about"
    video_projects.create("conversation-a", "Another video", [{"source": photo}])
    assert [item["description"] for item in asked[2:]] == [f"Outside the workspace: {footage['photo'].resolve()}"], \
        "another video asks for the same file"

    footage["answer"] = False
    with pytest.raises(video_projects.ProjectError, match="nothing outside the workspace was read"):
        video_projects.create("conversation-a", "Refused", [{"source": str(other)}])


def test_footage_inside_row_bots_data_folder_is_refused_by_its_full_path(footage):
    """A chat's own files are named by their name, never by where Row-Bot keeps them."""
    from row_bot import video_projects
    from row_bot.data_paths import get_row_bot_data_dir

    kept = get_row_bot_data_dir() / "media" / "secret.mp4"
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_bytes(MP4)
    with pytest.raises(video_projects.ProjectError, match="Row-Bot's private data folder"):
        video_projects.create("conversation-a", "Peek", [{"source": str(kept)}])
    assert footage["asked"] == [], "refused before anything is asked"


def test_a_file_elsewhere_the_reviewer_allows_on_auto_is_recorded_as_the_reviewers_and_shown_in_the_step(
        footage, monkeypatch):
    """The person sees an outside read the reviewer granted: the step's approval line says so, and the project
    keeps who allowed each file."""
    import json

    from row_bot import approval_review, ffmpeg_runtime, video_projects
    from row_bot.tools import approval_gate, video_project_tool

    def reviewer(messages, _runtime):
        case = json.loads(messages[1]["content"])
        if case["action"]["tool"] == "video" and "holiday" in case["person_asked"][0]:
            return '{"decision": "approve", "reason": "You asked for a video of your holiday photos."}'
        return '{"decision": "ask", "reason": "Not what you asked for."}'

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "auto")
    monkeypatch.setattr(approval_review, "current_request", lambda _runtime=None: approval_review.ReviewRequest(
        messages=("Make a video of my holiday photos from the camera folder",)))
    monkeypatch.setattr(approval_review, "_model_ref", lambda _runtime: "model:openai:gpt-test")
    monkeypatch.setattr(approval_review, "_call_reviewer", reviewer)
    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(video_project_tool, "MAKE_SECONDS", 0.0)
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())

    result = video_project_tool._video(action="create", title="Holiday",
                                       scenes=[{"source": str(footage["photo"])}])

    assert footage["asked"] == [], "the reviewer allowed it: the person wasn't interrupted"
    assert result.splitlines()[0] == ("Approval: approved by the reviewer: You asked for a video of your holiday "
                                      "photos")
    [project] = video_projects.list_projects("conversation-a")
    assert project.outside == [{"path": str(footage["photo"].resolve()), "by": "reviewer"}]


# ── The storyboard (C1): plan first, approve and comment, make what changed ──────────────────────────────────


STORYBOARD = [
    {"card": "Winter", "line": "It came early that year."},
    {"footage": "ai", "shows": "a fox crossing deep snow at dawn", "end": 4, "line": "The fox knew first.",
     "cue": "strings swell"},
    {"source": "signup.mp4", "end": 2, "shows": "the town waking up", "line": "Then everyone else."},
]


def test_a_storyboard_plans_every_kind_of_footage_and_makes_nothing_until_its_footage_is_there(studio, monkeypatch):
    """G6: a new video of several scenes is its storyboard first: a logline, then each scene's footage type, what it
    shows, its length, line and music cue. An AI shot can be planned before it exists; making waits for it."""
    from row_bot import ffmpeg_runtime, video_projects
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(video_project_tool, "MAKE_SECONDS", 0.0)
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())

    result = video_project_tool._video(action="create", title="First snow", logline="A fox and a town meet winter.",
                                       scenes=STORYBOARD)

    lines = result.splitlines()
    assert lines[0].endswith(': Output "First snow" v1 (storyboard); version 1 of 1, 3 scenes, nothing made yet.')
    assert lines[1] == "Logline: A fox and a town meet winter."
    assert 'title card 0–3 s, card "Winter" — "It came early that year."' in lines[2]
    assert ('AI shot to make, 4 s, shows "a fox crossing deep snow at dawn", music "strings swell" — '
            '"The fox knew first."') in lines[3]
    assert 'signup.mp4 0–2 s, shows "the town waking up"' in lines[4]
    assert lines[5] == ("Storyboard, nothing made yet: show it to the person (the Video panel shows each scene as "
                        "a card to approve, change or comment on). Make it with action make once they approve, or now "
                        "when they said to make the video.")
    assert lines[6].startswith('No footage yet: scene 2 (AI shot: a fox crossing deep snow at dawn).')
    assert studio["started"] == [] and studio["said"] == [], "nothing is voiced or made"
    [project] = video_projects.list_projects("conversation-a")
    view = video_projects.view(project)
    assert [(scene["footage"], scene["has_frame"]) for scene in view["scenes"]] == [
        ("card", False), ("ai", False), ("clip", True)]
    assert view["status"] == "draft" and view["logline"] == "A fox and a town meet winter."

    refused = video_project_tool._video(action="make", project=project.project_id)
    assert refused.startswith("No footage yet: scene 2") and studio["started"] == [], "its AI shot comes first"

    scenes = [{"scene_id": scene.scene_id} for scene in project.latest.scenes]
    scenes[0].update(STORYBOARD[0])
    scenes[1].update(source="pricing.mp4", footage="ai", line="The fox knew first.", end=4)  # The shot, made.
    scenes[2].update(source="signup.mp4", end=2, line="Then everyone else.")
    changed = video_project_tool._video(action="change", project=project.project_id, scenes=scenes,
                                        note="The fox's shot is made")
    assert "(storyboard); version 2 of 2" in changed.splitlines()[0], "a storyboard stays one until it's made"
    assert 'pricing.mp4 0–4 s, AI shot, shows "a fox crossing deep snow at dawn", music "strings swell"' in changed, \
        "what a scene shows and its cue stay when a change leaves them out"
    assert studio["started"] == []

    made = video_project_tool._video(action="make", project=project.project_id)
    assert "(draft); version 2 of 2, 3 scenes, voicing the lines." in made.splitlines()[0]
    assert _wait(project.project_id, 2).edit_id and len(studio["started"]) == 1 and studio["started"][0].scene_cache == video_projects.scene_cache(project)


def test_a_video_of_one_scene_and_a_change_to_a_made_video_are_made_at_once(studio, monkeypatch):
    from row_bot import ffmpeg_runtime, video_projects
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(video_project_tool, "MAKE_SECONDS", 0.0)
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())

    result = video_project_tool._video(action="create", title="Sign up", scenes=[SCENES[0]])
    [project] = video_projects.list_projects("conversation-a")
    assert "(draft); version 1 of 1" in result.splitlines()[0] and _wait(project.project_id, 1).edit_id,         "a quick video: made at once"
    scene = video_projects.get(project.project_id).latest.scenes[0]
    video_project_tool._video(action="change", project=project.project_id, note="Shorter",
                              scenes=[dict(SCENES[0], scene_id=scene.scene_id, end=3)])
    assert _wait(project.project_id, 2).edit_id and len(studio["started"]) == 2, "a quick edit of a made video is made straight away"


def test_the_person_approves_scenes_and_a_scene_keeps_its_approval_only_while_it_is_unchanged(studio):
    from row_bot import video_projects

    project = video_projects.create("conversation-a", "First snow", STORYBOARD)
    ids = [scene.scene_id for scene in project.latest.scenes]
    version = video_projects.approve(project, ids[:2], True, base=1)
    assert [scene.approved for scene in version.scenes] == [True, True, False]
    assert len(video_projects.get(project.project_id).versions) == 1, "approving makes no new version"
    with pytest.raises(video_projects.ProjectError) as stale:
        video_projects.approve(project, ids[:1], True, base=2)
    assert stale.value.stale
    with pytest.raises(video_projects.ProjectError, match="aren't in this version"):
        video_projects.approve(project, ["s000000"], True, base=1)

    edited = [{"scene_id": ids[0], **STORYBOARD[0]}, {"scene_id": ids[1], **STORYBOARD[1], "line": "The fox knew."},
              {"scene_id": ids[2], **STORYBOARD[2]}]
    second = video_projects.change(project, by="you", base=1, scenes=edited)
    assert [scene.approved for scene in second.scenes] == [True, False, False], \
        "the line changed: that scene's approval goes"
    assert video_projects.changed_scenes(project, second) == [ids[1]]
    assert video_projects.summary(project).splitlines()[1].endswith('approved — "It came early that year."')


def test_a_make_that_drew_only_the_changed_scenes_says_so(studio):
    from row_bot import video_edits, video_projects

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    video_projects.make(project, 1)
    edit = video_edits.get(_wait(project.project_id, 1).edit_id)
    video_edits._set(edit, status="saved", scene_makes=["reused", "new"], marks=[0.0, 3.0, 5.0])

    project = video_projects.get(project.project_id)
    assert "Drew 1 changed scene again and reused 1 unchanged." in video_projects.summary(project)
    assert [scene["made"] for scene in video_projects.view(project)["scenes"]] == ["reused", "new"]


def test_a_workflows_video_of_several_scenes_is_made_at_once_with_no_storyboard_to_wait_on(studio, monkeypatch):
    """A workflow's run has nobody to approve a storyboard: its message is the person's instruction, so it's made."""
    from row_bot import ffmpeg_runtime, tasks
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(video_project_tool, "MAKE_SECONDS", 0.0)
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())
    monkeypatch.setattr(tasks, "active_run_for_conversation",
                        lambda thread_id: {"id": "run-1"} if thread_id == "conversation-a" else None)

    result = video_project_tool._video(action="create", title="Weekly changes", scenes=SCENES)

    assert "(storyboard)" not in result.splitlines()[0] and "Storyboard, nothing made yet" not in result
    assert studio["said"], "its lines are voiced: the video is being made"


def test_a_storyboard_cards_frame_is_its_picture_or_a_frame_of_its_clip_and_a_card_has_none(studio, tmp_path):
    """The frames are read here, once, from the footage itself: no provider makes a picture for a card."""
    pytest.importorskip("av")
    import io

    from PIL import Image

    from row_bot import video_projects
    from row_bot.application.attachments import register_attachment
    from tests.helpers.media_files import video

    register_attachment("conversation-a", "town.mp4", video(tmp_path / "town.mp4", sound=False).read_bytes())
    still = io.BytesIO()
    Image.new("RGB", (1200, 800), (30, 90, 200)).save(still, format="PNG")
    register_attachment("conversation-a", "fox.png", still.getvalue())
    project = video_projects.create("conversation-a", "First snow", [
        STORYBOARD[0], {"footage": "ai", "shows": "a fox", "frame": "fox.png"},
        {"source": "town.mp4", "start": 1.5, "end": 2.5}])
    card, fox, town = (scene.scene_id for scene in project.latest.scenes)

    assert video_projects.scene_frame(project, card) is None, "a title card draws itself"
    picture = Image.open(io.BytesIO(video_projects.scene_frame(project, fox)))
    assert (picture.format, picture.size, picture.getpixel((10, 10))[2] > 150) == ("JPEG", (480, 320), True)
    frame = Image.open(io.BytesIO(video_projects.scene_frame(project, town)))
    assert frame.size == (320, 180) and frame.getpixel((300, 90))[0] > 150, "from inside the scene: the red half"
    kept = list(video_projects.scene_cache(project).with_name(f"{project.project_id}-frames").iterdir())
    assert len(kept) == 2, "each frame is read once, then kept with the project"
    assert video_projects.scene_frame(project, "s000000") is None


def test_a_project_saved_before_storyboards_opens_with_each_scenes_footage_told_from_its_source(studio):
    import json

    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Launch demo", [STORYBOARD[0], SCENES[0]])
    path = video_projects._path("conversation-a", project.project_id)
    saved = json.loads(path.read_text(encoding="utf-8"))
    for scene in saved["versions"][0]["scenes"]:
        for key in ("footage", "shows", "frame", "cue", "approved"):
            scene.pop(key)
    saved["versions"][0].pop("logline")
    path.write_text(json.dumps(saved), encoding="utf-8")

    view = video_projects.view(video_projects.get(project.project_id))
    assert [(scene["footage"], scene["approved"]) for scene in view["scenes"]] == [("card", False), ("clip", False)]
    assert view["logline"] == "" and view["status"] == "draft"


# ── C6: sound that carries the story ─────────────────────────────────────────

DIALOGUE = [
    {"card": "The door", "end": 2, "line": "It was late when Maya came home."},
    {"source": "signup.mp4", "end": 3, "line": "Who left the light on?", "speaker": "Maya", "cue": "rain, tense"},
    {"source": "pricing.mp4", "end": 3, "line": "I did. Sit down.", "speaker": "Sam", "effects": ["hit"]},
    {"source": "signup.mp4", "start": 3, "end": 5, "line": "Fine.", "speaker": "maya"},
]


def test_each_character_speaks_in_its_own_voice_kept_with_it_and_a_changed_voice_says_only_its_lines(studio):
    """G4: dialogue in a voice per character, unlike the narrator's and each other's; a voice given for a saved
    character is kept with it in Library › Media, so its next video uses it too."""
    from row_bot import media_library, video_projects
    from row_bot.application.attachments import register_attachment

    maya = register_attachment("conversation-a", "maya.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    media_library.set_tags(maya["attachment_ref"], ["character: maya"])
    project = video_projects.create("conversation-a", "Late", DIALOGUE, voice="af_heart")
    cast = project.latest.cast
    assert list(cast) == ["Maya", "Sam"] and len({"af_heart", *cast.values()}) == 3, "three voices, all different"
    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    assert [options["voice"] for options in studio["voices"]] == ["af_heart", cast["Maya"], cast["Sam"],
                                                                 cast["Maya"]], "a character's lines in its voice"

    changed = video_projects.change(project, by="you", base=1, cast={"Maya": "bf_emma"}, kept=(kept := []))
    assert changed.cast["Maya"] == "bf_emma" and kept == ["Maya"]
    assert [scene.line for scene in video_projects.needs_voice(changed)] == ["Who left the light on?", "Fine."], \
        "only Maya's lines are said again"
    assert media_library.character_voice("Maya") == "bf_emma", "kept with the character"
    later = video_projects.create("conversation-a", "Next day", [{"card": "Morning", "end": 2, "line": "Hi.",
                                                                  "speaker": "Maya"}])
    assert later.latest.cast == {"Maya": "bf_emma"}, "her next video uses her voice"
    with pytest.raises(video_projects.ProjectError, match="no voice called robot"):
        video_projects.change(project, by="you", cast={"Sam": "robot"})


def test_pronunciations_reach_every_characters_lines_and_captions_keep_the_written_words(studio, monkeypatch):
    """W6's pronunciations apply to dialogue as to narration: only the voice hears them."""
    from row_bot import sound, tts, video_projects

    heard: list[tuple[str, str]] = []
    monkeypatch.setattr(sound, "speak", studio["real_speak"])
    monkeypatch.setattr(tts.TTSService, "synthesize_wav_bytes",
                        lambda self, text, voice=None, speed=None: heard.append((text, voice)) or _wav(1.0))
    sound.remember_pronunciations({"Qwen": "Kwen"})
    project = video_projects.create("conversation-a", "Models", [
        {"card": "Qwen", "end": 2, "line": "Meet Qwen.", "speaker": "Ada"}])
    video_projects.make(project, 1)
    made = _wait(project.project_id, 1)
    assert heard == [("Meet Kwen.", project.latest.cast["Ada"])]
    assert made.scenes[0].line == "Meet Qwen.", "the line and its caption keep the real spelling"


def test_music_made_to_fit_effects_from_a_scene_or_its_cue_and_the_kits_loudness_go_to_the_make(studio):
    from row_bot import video_brand, video_projects
    from row_bot.application.attachments import register_attachment
    from row_bot.video_editing import SCORE

    register_attachment("conversation-a", "door.wav", _wav(0.5))
    video_brand.update({"music_mood": "warm", "loudness": -16})
    scenes = [dict(DIALOGUE[1]), dict(DIALOGUE[2], effects=["hit", "door.wav"])]
    project = video_projects.create("conversation-a", "Late", scenes, music="FIT", on_beat=True)
    assert [scene.effects for scene in project.latest.scenes] == [["rain"], ["hit", "door.wav"]], \
        "a new scene's effects come from its music cue unless it names its own"
    video_projects.make(project, 1)
    _wait(project.project_id, 1)

    request = studio["started"][0]
    cuts, music = request.steps
    assert [cut.effects for cut in cuts.scenes] == [("rain",), ("hit", "door.wav")]
    assert [cut.cue for cut in cuts.scenes] == ["rain, tense", ""]
    assert (music.source, music.role, music.volume) == (SCORE, "music", 0.3), "music made to fit, at its volume"
    assert (request.score, request.on_beat, request.loudness) == ("warm", True, -16)
    assert "door.wav" in request.sounds and SCORE not in request.sounds, "the score is made with the video"
    summary = video_projects.summary(video_projects.get(project.project_id))
    assert "said by Maya, effects rain" in summary and "effects hit, door.wav" in summary
    assert "Music: made to fit the cut, warm, its sections changing where the music cue does, with the cuts on " \
           "its beat." in summary
    assert "Voices: Maya " in summary

    plain = video_projects.create("conversation-a", "Plain", [dict(SCENES[0])], brand=False)
    video_projects.make(plain, 1)
    _wait(plain.project_id, 1)
    assert (studio["started"][-1].score, studio["started"][-1].loudness) == ("", None), "-14 without the kit"
    with pytest.raises(video_projects.ProjectError, match="its effects are whoosh"):
        video_projects.create("conversation-a", "Bad", [dict(SCENES[0], effects=["thunder"])])
    with pytest.raises(video_projects.ProjectError, match="at most 4 effects"):
        video_projects.create("conversation-a", "Bad", [dict(SCENES[0], effects=list(
            ("whoosh", "hit", "click", "rain", "wind")))])


def test_the_video_tool_takes_a_cast_and_says_where_each_voice_is_kept(studio, monkeypatch):
    from row_bot import ffmpeg_runtime, media_library
    from row_bot.application.attachments import register_attachment
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())
    sam = register_attachment("conversation-a", "sam.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    media_library.set_tags(sam["attachment_ref"], ["character: sam"])
    said = video_project_tool._video(action="create", title="Late", scenes=DIALOGUE[1:3],
                                     cast={"Sam": "bm_george"}, music="fit")
    assert said.startswith("Video project vid-")
    assert said.endswith("\nKept each voice with Sam in Library › Media: their lines in every video use it.")
    assert "Voices: Maya " in said and "Sam bm_george" in said
    assert video_project_tool._brand(loudness=-16).endswith("loudness -16.0.")
    assert video_project_tool._brand(loudness=-30).startswith("The loudness is -24 to -10 LUFS")

    again = video_project_tool._video(action="create", title="Later", scenes=DIALOGUE[1:3], cast={"Sam": "bm_george"})
    assert "Kept each voice" not in again, "Sam already speaks in that voice: nothing was kept, so nothing is said"
    assert not media_library.keep_character_voice("Sam", "bm_george")
    assert media_library.keep_character_voice("Sam", "am_puck") and media_library.character_voice("Sam") == "am_puck"


def test_cuts_on_the_beat_without_music_say_there_is_no_beat_and_make_as_they_are(studio):
    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Montage", [dict(SCENES[0]), dict(SCENES[1])], on_beat=True,
                                    narration="")
    assert "No music, so the cuts aren't on a beat." in video_projects.summary(project)
    scored = video_projects.create("conversation-a", "Montage", [dict(SCENES[0])], on_beat=True, music="fit")
    assert "No music" not in video_projects.summary(scored)


def test_a_recipe_sets_a_videos_look_its_own_choices_win_and_the_make_gets_both(studio, monkeypatch):
    """C5: a film is graded cinematic with grain and a letterbox, a montage crossfades, a short is tall; a video's
    own choice wins over its recipe's, stays through changes and going back, and reaches the render with which
    scenes take part in colour matching (never a screen recording)."""
    from row_bot import ffmpeg_runtime, video_projects
    from row_bot.application.attachments import register_attachment
    from row_bot.tools import video_project_tool

    register_attachment("conversation-a", "rec-shot.mp4", MP4)
    film = video_projects.create("conversation-a", "Night", [dict(SCENES[0]), dict(SCENES[1])],
                                 look={"recipe": "film"})
    view = video_projects.view(film)
    assert (view["recipe"], view["grade"], view["grain"], view["letterbox"], view["transitions"]) == (
        "film", "cinematic", True, True, "cut")
    warmer = video_projects.change(film, by="you", look={"grade": "warm", "transitions": "crossfade"})
    assert (video_projects.finish_of(warmer).grade, video_projects.finish_of(warmer).grain,
            video_projects.finish_of(warmer).transition) == ("warm", True, "crossfade"), "its own choices win"
    kept = video_projects.change(film, by="row-bot", note="Shorter title", title="Night two")
    assert video_projects.finish_of(kept) == video_projects.finish_of(warmer), "a change keeps the look"
    back = video_projects.restore(film, 1, by="you")
    assert video_projects.finish_of(back).grade == "cinematic", "going back goes back to its look"

    reel = video_projects.create("conversation-a", "Reel", [dict(SCENES[0])], look={"recipe": "short"})
    assert video_projects.view(reel)["aspect"] == "9:16", "a short is tall"
    montage = video_projects.create("conversation-a", "Summer", [dict(SCENES[0])], look={"recipe": "montage"})
    assert video_projects.finish_of(montage.latest).transition == "crossfade"
    with pytest.raises(video_projects.ProjectError, match="The grade is"):
        video_projects.create("conversation-a", "Bad", [dict(SCENES[0])], look={"grade": "sepia"})

    mixed = video_projects.create("conversation-a", "Mixed", [dict(SCENES[0]), {"source": "rec-shot.mp4",
                                                                                 "footage": "screen", "end": 2}],
                                  look={"recipe": "film", "letterbox": False})
    video_projects.make(mixed, 1)
    _wait(mixed.project_id, 1)
    step = studio["started"][-1].steps[0]
    assert step.finish == video_projects.finish_of(mixed.latest) and not step.finish.letterbox
    assert [scene.matched for scene in step.scenes] == [True, False], "a clip is matched; a screen recording isn't"
    assert "Look: film, cinematic grade, film grain." in video_projects.summary(mixed)

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())
    said = video_project_tool._video(action="create", title="Trip", scenes=SCENES, recipe="vlog", grade="bw")
    made = video_projects.list_projects("conversation-a")[0]
    assert (made.latest.recipe, made.latest.grade) == ("vlog", "bw") and "Look: vlog, bw grade." in said
    assert "font display" in video_project_tool._brand(font="display", titles="minimal")


def test_captions_follow_each_lines_voice_and_a_clips_own_speech_heard_once(studio, monkeypatch):
    """C7: a line's caption takes the times the local speech model hears its voice say it (the written words kept);
    a scene with no line is captioned with what its clip says; what was heard is kept, so making it again hears
    nothing again. Without the speech model, a line is spread over its voice and a clip's speech isn't captioned."""
    from row_bot import sound, video_projects

    heard: list[tuple] = []

    def hear(*args):
        heard.append(args)
        return [sound.Segment(0.1, 1.4, "First sign up", ((0.1, 0.5, "First"), (0.5, 0.9, "sign"),
                                                           (0.9, 1.4, "up")))], "en"

    monkeypatch.setattr(sound, "can_transcribe", lambda: True)
    monkeypatch.setattr(sound, "transcribe", hear)
    monkeypatch.setattr(sound, "transcribe_bytes", hear)
    scenes = [{"source": "signup.mp4", "end": 4, "line": "First, sign up."}, {"source": "pricing.mp4", "end": 3}]
    project = video_projects.create("conversation-a", "Trip", scenes, captions=True)
    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    line, clip = (cut.words for cut in studio["started"][-1].steps[0].scenes)
    assert line == ((0.1, 0.5, "First,"), (0.5, 0.9, "sign"), (0.9, 1.4, "up.")), "heard times, written words"
    assert [word for _start, _end, word in clip] == ["First", "sign", "up"], "the clip's own speech"
    assert len(heard) == 2

    again = video_projects.change(project, by="you", note="Again")
    video_projects.make(project, again.number)
    _wait(project.project_id, again.number)
    assert len(heard) == 2 and studio["started"][-1].steps[0].scenes[0].words == line, "kept: nothing heard again"

    monkeypatch.setattr(sound, "can_transcribe", lambda: False)
    plain = video_projects.create("conversation-a", "Plain", scenes, captions=True)
    video_projects.make(plain, 1)
    _wait(plain.project_id, 1)
    line, clip = (cut.words for cut in studio["started"][-1].steps[0].scenes)
    assert [word for _start, _end, word in line] == ["First,", "sign", "up."] and line[-1][1] == pytest.approx(1.5), \
        "spread over its voice (1.5 s)"
    assert clip == () and "Whisper speech model" in video_projects.summary(plain)


def test_a_recipe_sets_the_words_a_short_has_big_captions_and_a_youtube_video_opens_with_its_title(studio):
    """C7: a short is captioned word by word in big words and ends without the kit's end card; a YouTube video opens
    with its title (its first scene's card) and lists chapters YouTube accepts."""
    from row_bot import video_brand, video_projects

    video_brand.update({"outro": "row-bot.ai"})
    short = video_projects.create("conversation-a", "Reel", [dict(SCENES[0]), dict(SCENES[1])], captions=None,
                                  look={"recipe": "short"})
    assert short.latest.captions and video_projects.view(short)["caption_style"] == "word"
    video_projects.make(short, 1)
    _wait(short.project_id, 1)
    look = studio["started"][-1].steps[0].look
    assert (look.captions, look.outro) == ("word", ""), "big words, and no end card on a short"
    plain = video_projects.create("conversation-a", "Plain", [dict(SCENES[0])], captions=True)
    assert video_projects.view(plain)["caption_style"] == "box" and not video_projects.create(
        "conversation-a", "Quiet", [dict(SCENES[0])], captions=None).latest.captions

    youtube = video_projects.create("conversation-a", "Ten tips", [{"source": "signup.mp4", "end": 40},
                                                                   {"source": "pricing.mp4", "card": "Pricing"},
                                                                   {"source": "signup.mp4", "card": "Wrap up"}],
                                    look={"recipe": "youtube"})
    assert youtube.latest.scenes[0].card == "Ten tips", "it opens with its title, there to change"
    assert video_projects.chapters(youtube.latest, youtube.title, [0.0, 40.0, 52.5, 80.0], 80.0) == [
        (0.0, "Ten tips"), (40.0, "Pricing"), (52.0, "Wrap up")]
    assert video_projects.chapters(youtube.latest, youtube.title, [0.0, 40.0, 45.0, 80.0], 80.0) == [], \
        "a chapter under ten seconds is dropped, and two aren't enough for YouTube"



def test_a_project_is_there_while_it_is_being_saved(studio):
    """On Windows a file being replaced is gone for a moment: the project is looked for once the save is done."""
    from concurrent.futures import ThreadPoolExecutor, wait

    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Plans", [dict(SCENES[0])])
    path = video_projects._path("conversation-a", project.project_id)
    looks = (lambda: video_projects.get(project.project_id),
             lambda: video_projects.get(project.project_id, "conversation-a"),
             lambda: (video_projects.list_projects("conversation-a") or [None])[0])
    with ThreadPoolExecutor(len(looks)) as pool:
        with video_projects._LOCK:  # A save half done.
            aside = path.rename(path.with_suffix(".part"))
            found = [pool.submit(look) for look in looks]
            wait(found, timeout=0.3)
            aside.rename(path)
        assert [look.result(timeout=10).project_id for look in found] == [project.project_id] * 3


# ── Real footage (C4) ───────────────────────────────────────────────────────

TALKING = ((0.8, 1.0, "So,"), (1.1, 1.4, "um,"), (1.5, 1.9, "today"), (1.9, 2.1, "we"), (2.1, 2.4, "open"),
           (2.4, 2.5, "the"), (2.5, 2.9, "box."), (4.0, 4.3, "And"), (4.3, 4.6, "here"), (4.6, 4.8, "it"),
           (4.8, 5.2, "is."))


@pytest.fixture
def hearing(monkeypatch):
    """The local speech model is here and hears TALKING in any clip, at the file's own times."""
    from row_bot import sound

    heard: list[tuple] = []

    def transcribe(*args):
        heard.append(args)
        return [sound.Segment(0.8, 5.2, "So, um, today we open the box. And here it is.", TALKING)], "en"

    monkeypatch.setattr(sound, "can_transcribe", lambda: True)
    monkeypatch.setattr(sound, "transcribe", transcribe)
    monkeypatch.setattr(sound, "transcribe_bytes", lambda _data, _suffix, *rest: transcribe(*rest))
    return heard


def test_a_vlog_cuts_its_clips_pauses_cleans_their_voices_and_its_captions_follow_the_cut(studio, hearing):
    """C4: a vlog's clips that speak for themselves keep only their speech (the um and every pause cut down to a
    breath), their voices are cleaned, and captions of that speech fall where it shows once the pauses are gone. A
    scene with a line said over it keeps all of its clip; the video's own choice wins over its recipe's."""
    from row_bot import video_projects

    vlog = video_projects.create("conversation-a", "Unboxing", [
        {"source": "signup.mp4", "end": 6, "card": "Unboxing"}, {"source": "pricing.mp4", "end": 3,
                                                                 "line": "Then pick a plan."}],
        captions=True, look={"recipe": "vlog"})
    assert video_projects.talk_of(vlog.latest) == (True, True) and video_projects.hears(vlog.latest)
    assert "Speech: the clips' pauses and fillers cut and their voices cleaned." in video_projects.summary(vlog)

    video_projects.make(vlog, 1)
    _wait(vlog.project_id, 1)
    request = studio["started"][-1]
    talking, narrated = request.steps[0].scenes
    assert talking.keeps == ((0.7, 1.1), (1.4, 3.05), (3.9, 5.35)) and narrated.keeps == ()
    assert [word for _start, _end, word in talking.words][:3] == ["So,", "today", "we"], "the um is cut"
    assert talking.words[1][:2] == (0.5, 0.9), "'today' where it shows once the pauses are gone"
    assert [(step.role, step.clean) for step in request.steps if step.op == "sound"] == [("original", True)]

    plain = video_projects.change(vlog, by="you", look={"tidy": False, "clean_voice": False})
    assert video_projects.talk_of(plain) == (False, False) and not video_projects.hears(plain)
    video_projects.make(vlog, plain.number)
    _wait(vlog.project_id, plain.number)
    assert studio["started"][-1].steps[0].scenes[0].keeps == () and not any(
        step.op == "sound" for step in studio["started"][-1].steps)
    assert hearing == [(0.0, 6.0), (0.0, None)], "its clip's part and its voice line, each heard once and kept"


def test_b_roll_over_a_scene_shows_at_its_times_or_while_its_words_are_said(studio, hearing):
    """C4: b-roll on a scene, from a clip or a picture, at seconds from the scene's start or while words of it are
    said; its files are checked and read like any footage, and a missing one is named by its scene."""
    import io

    from PIL import Image

    from row_bot import video_projects
    from row_bot.application.attachments import register_attachment

    picture = io.BytesIO()
    Image.new("RGB", (64, 36), (200, 40, 40)).save(picture, format="JPEG")
    register_attachment("conversation-a", "box.jpg", picture.getvalue())
    project = video_projects.create("conversation-a", "Unboxing", [
        {"source": "signup.mp4", "end": 6, "cover": [{"source": "box.jpg", "words": "open the box"},
                                                     {"source": "pricing.mp4", "start": 4, "end": 5.5}]}])
    assert "b-roll box.jpg “open the box”, pricing.mp4 4–5.5 s" in video_projects.summary(project)
    changed = video_projects.change(project, by="you", note="Shorter", scenes=[
        {"scene_id": project.latest.scenes[0].scene_id, "source": "signup.mp4", "end": 5}])
    assert changed.scenes[0].cover == project.version(1).scenes[0].cover, "a scene changed without its b-roll keeps it"

    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    request = studio["started"][-1]
    assert request.steps[0].scenes[0].covers == (("box.jpg", 2.1, 3.6), ("pricing.mp4", 4.0, 5.5))
    assert sorted(request.covers) == ["box.jpg", "pricing.mp4"] and [item.label for item in request.sources] == [
        "signup.mp4"], "b-roll is read as b-roll, not as a scene's footage"

    with pytest.raises(video_projects.ProjectError, match="its b-roll needs when"):
        video_projects.create("conversation-a", "Bad", [{"source": "signup.mp4", "cover": [{"source": "box.jpg"}]}])
    with pytest.raises(video_projects.ProjectError, match="Scene 1"):
        video_projects.create("conversation-a", "Gone", [{"source": "signup.mp4",
                                                          "cover": [{"source": "nowhere.jpg", "start": 0, "end": 2}]}])


def test_making_a_tidy_video_without_the_speech_model_asks_for_it_first(studio, monkeypatch):
    from types import SimpleNamespace

    from row_bot import ffmpeg_runtime, voice, video_projects
    from row_bot.tools import approval_gate, video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())
    monkeypatch.setattr(voice, "get_voice_service", lambda: SimpleNamespace(
        whisper_size="small", whisper_model_available=lambda: False))
    asked: list[str] = []
    monkeypatch.setattr(approval_gate, "approval_check", lambda payload, **_: asked.append(payload["question"]) or (
        "The person didn't allow downloading the speech model; nothing was downloaded.", ""))

    said = video_project_tool._video(action="create", title="Unboxing", scenes=[{"source": "signup.mp4", "end": 6}],
                                     recipe="vlog")

    assert said.startswith("The person didn't allow downloading the speech model")
    assert asked == ["To transcribe this, Row-Bot needs a one-time 486 MB speech download."]
    assert video_projects.list_projects("conversation-a")[0].latest.status == "", "nothing made"


def test_a_recordings_scenes_carry_what_was_done_and_each_video_chooses_how_it_shows(studio):
    """C9: a recorded scene reaches the studio pass with what its recording logged, so it's zoomed in on and
    ringed (follow, the default), spotlit with the view wide, or left still, as the video or the brand kit says.
    A recording with no beats marked is cut into a scene per burst of what was done."""
    import time

    from row_bot import recordings, video_brand, video_projects
    from row_bot.application.attachments import register_attachment
    from row_bot.tools import video_project_tool

    saved = register_attachment("conversation-a", "generated-screen-recording.mp4", MP4)
    record = recordings.Recording(recording_id="rec-0c9c9c9c", conversation_id="conversation-a", kind="screen",
                                  started_at=time.time() - 60, max_seconds=300, status="saved",
                                  media_ref=saved["attachment_ref"], mime_type="video/mp4",
                                  actions=[[2.0, 2.5, "click", 0.7, 0.1, 0.05, 0.04, ""],
                                           [3.0, 5.0, "type", 0.7, 0.1, 0.05, 0.04, ""],
                                           [20.0, 20.4, "click", 0.2, 0.6, 0.0, 0.0, ""]])
    record.duration_seconds = 40.0
    recordings._ensure_loaded()
    recordings._RECORDS[record.recording_id] = record

    scenes = video_projects.scenes_from_beats("rec-0c9c9c9c", "conversation-a")
    assert [(scene["start"], scene["end"], scene["speed"]) for scene in scenes] == [
        (0.0, 6.5, 1.0), (6.5, 19.0, 4.0), (19.0, 21.9, 1.0)], \
        "no beats: a scene per burst of what was done, the quiet between sped up and the quiet end left out"
    assert "makes a scene of each burst of what was done (recording=rec-0c9c9c9c)" in recordings.summary(record)

    project = video_projects.create("conversation-a", "Desktop demo", scenes[:1])
    video_projects.make(project, 1)
    _wait(project.project_id, 1)
    step = studio["started"][-1].steps[0]
    assert step.look.camera == "follow", "zoomed in and ringed by default"
    assert [action[2] for action in step.scenes[0].actions] == ["click", "type"], "what was done in that scene"

    spotlit = video_projects.change(project, by="row-bot", look={"camera": "spotlight"}, note="No zooms")
    video_projects.make(project, spotlit.number)
    _wait(project.project_id, spotlit.number)
    assert studio["started"][-1].steps[0].look.camera == "spotlight"
    assert "Recordings: what was done is spotlit, the view wide." in video_projects.summary(
        video_projects.get(project.project_id))
    with pytest.raises(video_projects.ProjectError, match="The camera is follow, spotlight, still"):
        video_projects.change(project, by="row-bot", look={"camera": "shaky"})

    assert "camera still" in video_project_tool._video(action="brand", camera="still")
    assert video_brand.load().camera == "still"

def _saved(studio, project_id: str, number: int) -> str:
    """Make a version and save its video as the edit would: a draft file of the project; its reference."""
    from row_bot import video_edits, video_projects
    from row_bot.application.attachments import register_attachment

    video_projects.make(video_projects.get(project_id), number)
    made = video_edits.get(_wait(project_id, number).edit_id)
    request = studio["started"][-1]
    saved = register_attachment("conversation-a", request.output_name, MP4 + bytes([len(studio["started"])]),
                                role="draft", output_id=project_id, version=number)
    video_edits._set(made, status="saved", media_ref=saved["attachment_ref"], mime_type="video/mp4")
    return str(saved["attachment_ref"])


def _files(project_id: str) -> set[str]:
    from row_bot.application.attachments import output_versions

    return {item["attachment_ref"] for item in output_versions("conversation-a", project_id)}


def test_a_project_keeps_the_videos_of_its_three_newest_made_versions(studio):
    """S4: older versions' videos are deleted when a new one is made; their scenes stay, to make again."""
    from row_bot import video_projects
    from row_bot.application.attachments import AttachmentError, read_attachment, set_role

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    refs = [_saved(studio, project.project_id, 1)]
    set_role(refs[0], "final")  # The one the person was given stays theirs.
    for number in (2, 3, 4):
        video_projects.change(video_projects.get(project.project_id), by="you", base=number - 1,
                              scenes=SCENES[: 1 + number % 2], note=f"Take {number}")
        refs.append(_saved(studio, project.project_id, number))
    video_projects.change(video_projects.get(project.project_id), by="you", base=4, scenes=[SCENES[0]], note="Take 5")
    refs.append(_saved(studio, project.project_id, 5))

    assert _files(project.project_id) == {refs[0], *refs[2:]}, "v2 went; v3, v4, v5 and the final stay"
    with pytest.raises(AttachmentError):
        read_attachment(refs[1])
    project = video_projects.get(project.project_id)
    old = video_projects.view(project, 2)
    assert old["status"] == "draft" and old["problem"] == video_projects.NOT_KEPT and old["edit"] is None
    assert [scene["line"] for scene in old["scenes"]], "its scenes stay, to make again"
    told = video_projects.summary(project, 2)
    assert "made before" in told and video_projects.NOT_KEPT in told and "Storyboard" not in told,         "Row-Bot reads it as made before, not as a storyboard waiting to be made"
    assert video_projects.view(project, 3)["status"] == "made"


def test_a_version_made_again_leaves_its_last_cut_behind(studio):
    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    first = _saved(studio, project.project_id, 1)
    again = _saved(studio, project.project_id, 1)

    assert _files(project.project_id) == {again} and first != again


def test_nothing_is_deleted_while_another_version_is_still_being_made(studio):
    from row_bot import video_projects

    project = video_projects.create("conversation-a", "Launch demo", SCENES)
    first = _saved(studio, project.project_id, 1)
    video_projects.change(video_projects.get(project.project_id), by="you", base=1, scenes=[SCENES[0]], note="Two")
    video_projects.make(video_projects.get(project.project_id), 2)
    _wait(project.project_id, 2)  # Its edit is still running.

    video_projects.make(video_projects.get(project.project_id), 1)

    assert first in _files(project.project_id), "the tidy waits for the next make"


def test_a_scenes_shot_is_kept_until_changed_and_reaches_the_studio(studio, monkeypatch):
    """V15: the video tool gives a scene its shot; the panel, which leaves it out, keeps it; the tool clears it."""
    from row_bot import ffmpeg_runtime, video_projects
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    monkeypatch.setattr(video_project_tool, "MAKE_SECONDS", 0.0)
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())

    project = video_projects.create("conversation-a", "Launch demo", [dict(SCENES[0], shot="close"), SCENES[1]])
    assert [scene.shot for scene in project.latest.scenes] == ["close", ""]
    assert "close shot" in video_projects.summary(project)
    kept = video_projects.change(project, by="you", base=1, scenes=[
        {key: value for key, value in vars(scene).items() if key != "shot"} for scene in project.latest.scenes])
    assert [scene.shot for scene in kept.scenes] == ["close", ""], "the panel's change keeps it"
    with pytest.raises(video_projects.ProjectError, match="its shot is one of"):
        video_projects.change(video_projects.get(project.project_id), by="row-bot", base=2,
                              scenes=[dict(SCENES[0], shot="dolly")])

    video_projects.make(video_projects.get(project.project_id), 2)
    _wait(project.project_id, 2)
    assert [cut.shot for cut in studio["started"][-1].steps[0].scenes] == ["close", ""]

    words = video_project_tool._video(action="change", project=project.project_id, scenes=[
        {"scene_id": scene.scene_id, "source": scene.source} for scene in kept.scenes])
    assert words.startswith("Video project"), words
    assert [scene.shot for scene in video_projects.get(project.project_id).latest.scenes] == ["", ""], \
        "left out by the video tool: none"


@pytest.fixture
def shared_video(studio, monkeypatch):
    """A storyboard the chat made and the person then edited in the panel: its first line is theirs now."""
    from row_bot import video_projects
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    video_project_tool._video(action="create", title="Launch demo", scenes=SCENES)
    [project] = video_projects.list_projects("conversation-a")
    ids = [scene.scene_id for scene in project.latest.scenes]
    mine = [dict(scene, scene_id=scene_id) for scene, scene_id in zip(SCENES, ids, strict=True)]
    theirs = [dict(mine[0], line="Sign up in a minute."), mine[1]]
    video_projects.change(project, by="you", base=1, scenes=theirs)

    def chat(action: str, **changes):
        return video_project_tool._video(action=action, project=project.project_id, **changes)

    def lines() -> list[str]:
        return [scene.line for scene in video_projects.get(project.project_id).latest.scenes]

    return {"id": project.project_id, "chat": chat, "lines": lines, "mine": mine, "theirs": theirs}


def test_a_chat_never_replaces_scenes_the_person_changed_since_it_saw_them(shared_video):
    chat, lines, mine, theirs = (shared_video[key] for key in ("chat", "lines", "mine", "theirs"))
    ours = "Then pick the plan that fits."

    for _call in range(2):  # Two calls of one step were both written before the first one's answer.
        refused = chat("change", scenes=[mine[0], dict(mine[1], line=ours)])
        assert refused.startswith("This video was changed since you last saw it (it's version 2 now)")
        assert "action status" in refused and lines() == ["Sign up in a minute.", "Then pick a plan."]

    assert "Sign up in a minute." in chat("status")
    assert "version 3 of 3" in chat("change", scenes=[theirs[0], dict(theirs[1], line=ours)])
    assert lines() == ["Sign up in a minute.", ours]
    # Its own change it knows, so the next one needs no look first.
    assert "version 4 of 4" in chat("change", scenes=[theirs[0], mine[1]])


def test_a_chats_other_changes_land_on_the_persons_scenes_and_dont_count_as_seeing_them(shared_video):
    chat, lines, mine = shared_video["chat"], shared_video["lines"], shared_video["mine"]

    assert "version 3 of 3" in chat("change", music_volume=0.1, title="Launch")
    assert lines()[0] == "Sign up in a minute."
    assert "version 3 now" in chat("change", scenes=mine) and lines()[0] == "Sign up in a minute."


def test_a_chat_undoes_only_what_it_has_seen(shared_video):
    chat, lines = shared_video["chat"], shared_video["lines"]

    assert "version 2 now" in chat("undo") and lines()[0] == "Sign up in a minute."
    chat("status")
    assert "version 3 of 3" in chat("undo") and lines()[0] == "First, sign up."


def test_looking_at_an_older_version_isnt_seeing_the_newest(shared_video):
    chat, mine = shared_video["chat"], shared_video["mine"]

    chat("status", version=1)
    assert "version 2 now" in chat("change", scenes=mine)


def test_a_change_of_the_persons_that_leaves_the_scenes_alone_stops_nothing(studio, monkeypatch):
    from row_bot import video_projects
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_conversation", lambda: "conversation-a")
    video_project_tool._video(action="create", title="Launch demo", scenes=SCENES)
    [project] = video_projects.list_projects("conversation-a")
    video_projects.change(project, by="you", base=1, music_volume=0.1)
    scenes = [dict(scene, scene_id=old.scene_id) for scene, old in zip(SCENES, project.latest.scenes, strict=True)]
    scenes[1]["line"] = "Then pick one."

    assert "version 3 of 3" in video_project_tool._video(action="change", project=project.project_id, scenes=scenes)
    latest = video_projects.get(project.project_id).latest
    assert (latest.music_volume, latest.scenes[1].line) == (0.1, "Then pick one.")


def test_a_video_made_for_the_chat_shows_it_the_scenes_the_person_changed(shared_video, monkeypatch):
    from row_bot import ffmpeg_runtime
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "MAKE_SECONDS", 0.0)
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())
    chat, theirs = shared_video["chat"], shared_video["theirs"]

    assert "Sign up in a minute." in chat("make")
    assert "version 3 of 3" in chat("change", scenes=[theirs[0], dict(theirs[1], line="Then pick one.")])
    assert shared_video["lines"]() == ["Sign up in a minute.", "Then pick one."]
