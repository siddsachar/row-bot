"""The Video panel's API (5.3.1 B3): read a project at any version, change it (a new version by
"you", made on the version the person saw), go back, make again. Nothing is spoken or encoded:
the voice and the edit job are fakes.
"""

from __future__ import annotations

import threading
import time

import pytest

from row_bot import sound, video_edits
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

_MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64
_REAL_SPEAK = sound.speak


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """ffmpeg is here; speaking returns a tiny voice file; each edit saves a tiny video with its checks."""
    from row_bot import ffmpeg_runtime, sound

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: object())
    said: list[str] = []

    def speak(text, **_options):
        said.append(text)
        return sound.Speech(wav=b"RIFF\x00\x00\x00\x00WAVE" + b"0" * 32, seconds=1.0, voice="test-voice")

    def run(edit, request):
        from row_bot.application.attachments import register_attachment

        if request.gif:
            saved = register_attachment(edit.conversation_id, edit.output_name, b"GIF89a" + bytes(32))
            video_edits._set(edit, status="saved", media_ref=saved["attachment_ref"], mime_type="image/gif")
            edit.done.set()
            return
        saved = register_attachment(edit.conversation_id, edit.output_name, _MP4)
        scenes = request.steps[0].scenes
        video_edits._set(edit, status="saved", media_ref=saved["attachment_ref"], mime_type="video/mp4",
                         size_bytes=len(_MP4), expected_seconds=3.0 * len(scenes),
                         marks=[3.0 * index for index in range(len(scenes) + 1)],
                         checks=["Length 0:06, 640×360.", "Sound: present (average -18 dB, peak -2 dB)."],
                         checks_passed=True)
        edit.done.set()

    monkeypatch.setattr(sound, "speak", speak)
    monkeypatch.setattr(video_edits, "_run", run)
    yield said
    video_edits.stop_all(timeout=2)


def _made(client, headers, project_id):
    """The project once its video is made (waited for in-process, so the API's rate limit isn't spent)."""
    from row_bot import video_projects

    deadline = time.monotonic() + 30  # Generous: the whole suite may be running alongside.
    while time.monotonic() < deadline:
        if video_projects.view(video_projects.get(project_id))["status"] not in {"voicing", "rendering"}:
            return client.get(f"/api/v1/video-projects/{project_id}", headers=headers).json()
        threading.Event().wait(0.02)
    raise AssertionError("the video was never made")


def test_the_panel_reads_changes_and_goes_back_on_a_project(service, studio, monkeypatch):  # noqa: F811
    from row_bot import ffmpeg_runtime, threads, video_projects
    from row_bot.application.attachments import register_attachment

    chat = threads.create_thread("Launch demo", seed_default_skills=False)
    register_attachment(chat, "signup.mp4", _MP4)
    project = video_projects.create(chat, "Launch demo", [
        {"source": "signup.mp4", "end": 3, "line": "First, sign up."},
        {"source": "signup.mp4", "start": 3, "line": "Then pick a plan."}])

    with _client(service) as client:
        _, headers = bootstrap(client)
        # Made once the app is up: its start-up sweep marks an edit still running then as cut short.
        video_projects.make(project, 1)
        first = _made(client, headers, project.project_id)
        assert (first["status"], first["number"], first["checks_passed"]) == ("made", 1, True), first["problem"]
        assert [(scene["at"], scene["length"], scene["voiced"]) for scene in first["scenes"]] == [
            (0.0, 3.0, True), (3.0, 3.0, True)]
        assert first["edit"]["media_ref"] and first["checks"][1].startswith("Sound: present")

        scenes = [{key: scene[key] for key in ("scene_id", "source", "start", "end", "speed", "zoom", "card",
                                                "line")} for scene in first["scenes"]]
        scenes[1]["line"] = "Then pick the plan that fits."
        scenes.reverse()
        changed = client.put(f"/api/v1/video-projects/{project.project_id}", headers=headers,
                             json={"base": 1, "scenes": scenes, "captions": True})
        assert changed.status_code == 200, changed.text
        assert (changed.json()["number"], changed.json()["versions"][0]["by"]) == (2, "you")
        assert changed.json()["status"] in {"voicing", "rendering", "made"}, "the panel follows it being made"
        assert changed.json()["changed"] == [scenes[0]["scene_id"]]
        second = _made(client, headers, project.project_id)
        assert [scene["line"] for scene in second["scenes"]] == ["Then pick the plan that fits.", "First, sign up."]
        assert studio[-1] == "Then pick the plan that fits.", "only the changed line is voiced again"
        assert len(studio) == 3 and second["captions"]

        stale = client.put(f"/api/v1/video-projects/{project.project_id}", headers=headers,
                           json={"base": 1, "scenes": scenes})
        assert (stale.status_code, stale.json()["code"]) == (409, "video_project_stale")

        back = client.post(f"/api/v1/video-projects/{project.project_id}/restore", headers=headers,
                           json={"number": 1})
        assert back.status_code == 200, back.text
        assert (back.json()["number"], back.json()["status"], back.json()["edit"]["edit_id"]) == (
            3, "made", first["edit"]["edit_id"]), "going back reuses that version's video"
        older = client.get(f"/api/v1/video-projects/{project.project_id}", params={"version": 2}, headers=headers)
        assert older.json()["number"] == 2 and older.json()["latest"] == 3

        exported = client.post(f"/api/v1/video-projects/{project.project_id}/export", headers=headers,
                               json={"shape": "gif"})
        assert exported.status_code == 200, exported.text
        assert [item["shape"] for item in exported.json()["exports"]] == ["gif"]
        video_edits.wait(video_edits.get(exported.json()["exports"][0]["edit"]["edit_id"]), 10)
        gif = client.get(f"/api/v1/video-projects/{project.project_id}", headers=headers).json()["exports"][0]["edit"]
        assert (gif["status"], gif["mime_type"]) == ("saved", "image/gif"), "a GIF of the version's video"
        bad = client.post(f"/api/v1/video-projects/{project.project_id}/export", headers=headers,
                          json={"shape": "4:3"})
        assert bad.status_code == 422

        monkeypatch.setattr(ffmpeg_runtime, "find", lambda: None)
        refused = client.put(f"/api/v1/video-projects/{project.project_id}", headers=headers,
                             json={"base": 3, "scenes": scenes})
        assert (refused.status_code, refused.json()["code"]) == (409, "video_project_needs_ffmpeg")
        assert video_projects.get(project.project_id).latest.number == 3, "nothing changes when it can't be made"

        assert client.get("/api/v1/video-projects/vid-00000000", headers=headers).status_code == 404
        assert client.get("/api/v1/video-projects/not-a-project", headers=headers).status_code == 404
        assert client.get(f"/api/v1/video-projects/{project.project_id}", params={"version": 9},
                          headers=headers).status_code == 404


def test_the_brand_kit_is_read_and_saved_through_the_api(service, studio):  # noqa: F811
    with _client(service) as client:
        _, headers = bootstrap(client)
        kit = client.get("/api/v1/video-brand", headers=headers)
        assert kit.status_code == 200, kit.text
        assert (kit.json()["colour"], kit.json()["captions"], kit.json()["logo"]) == ("#1f2937", "box", "")
        saved = client.put("/api/v1/video-brand", headers=headers, json={
            **kit.json(), "colour": "#AA3300", "outro": "row-bot.ai", "music_mood": "warm"})
        assert saved.status_code == 200, saved.text
        assert client.get("/api/v1/video-brand", headers=headers).json() == saved.json()
        assert saved.json()["colour"] == "#aa3300"
        missing = client.put("/api/v1/video-brand", headers=headers, json={**kit.json(), "logo": "chat:not-a-file"})
        assert (missing.status_code, missing.json()["code"]) == (422, "video_brand_invalid")
        assert client.put("/api/v1/video-brand", headers=headers,
                          json={**kit.json(), "colour": "red"}).status_code == 422


def test_the_panel_gives_lines_to_characters_their_voices_and_scenes_their_effects(service, studio):  # noqa: F811
    """C6: who says each line, each character's voice and each scene's effects, read and written by the panel;
    the brand kit's loudness with the rest of the kit."""
    from row_bot import threads, video_projects
    from row_bot.application.attachments import register_attachment

    chat = threads.create_thread("Late", seed_default_skills=False)
    register_attachment(chat, "door.mp4", _MP4)
    project = video_projects.create(chat, "Late", [
        {"source": "door.mp4", "end": 3, "line": "Who's there?", "speaker": "Maya", "cue": "rain"},
        {"card": "Later", "end": 2, "line": "Only the wind."}], music="fit")
    path = f"/api/v1/video-projects/{project.project_id}"

    with _client(service) as client:
        _, headers = bootstrap(client)
        board = client.get(path, headers=headers).json()
        assert [(scene["speaker"], scene["effects"]) for scene in board["scenes"]] == [("Maya", ["rain"]), ("", [])]
        assert [member["name"] for member in board["cast"]] == ["Maya"] and board["music"] == "fit"
        scenes = [{key: scene[key] for key in ("scene_id", "source", "start", "end", "speed", "zoom", "card", "line")}
                  for scene in board["scenes"]]
        scenes[1].update(speaker="Sam", effects=["wind", "whoosh"])
        changed = client.put(path, headers=headers, json={"base": 1, "scenes": scenes,
                                                          "cast": [{"name": "Sam", "voice": "bm_george"}]})
        assert changed.status_code == 200, changed.text
        view = changed.json()
        assert [(scene["speaker"], scene["effects"]) for scene in view["scenes"]] == [
            ("Maya", ["rain"]), ("Sam", ["wind", "whoosh"])], "a scene left as it was keeps its own"
        assert {member["name"]: member["voice"] for member in view["cast"]}["Sam"] == "bm_george"
        bad = client.put(path, headers=headers, json={"base": 2, "scenes": [dict(scenes[1], effects=["thunder"])]})
        assert (bad.status_code, bad.json()["code"]) == (422, "video_project_invalid")

        kit = client.get("/api/v1/video-brand", headers=headers).json()
        assert kit["loudness"] == -14.0
        assert client.put("/api/v1/video-brand", headers=headers, json={**kit, "loudness": -16}).json()[
            "loudness"] == -16.0
        assert client.put("/api/v1/video-brand", headers=headers, json={**kit, "loudness": -30}).status_code == 422


def test_the_panel_sets_a_videos_look_and_the_brand_kit_its_type_and_titles(service, studio):  # noqa: F811
    """C5: the panel reads a video's look as it's made (its recipe's, else its own) and changes one choice, which
    makes it again; the kit keeps its font and title style."""
    from row_bot import threads, video_projects
    from row_bot.application.attachments import register_attachment

    chat = threads.create_thread("Trip", seed_default_skills=False)
    register_attachment(chat, "beach.mp4", _MP4)
    project = video_projects.create(chat, "Trip", [{"source": "beach.mp4", "end": 3}], look={"recipe": "film"})
    video_projects.make(project, 1)
    path = f"/api/v1/video-projects/{project.project_id}"

    with _client(service) as client:
        _, headers = bootstrap(client)
        view = _made(client, headers, project.project_id)
        assert (view["recipe"], view["grade"], view["grain"], view["letterbox"], view["transitions"]) == (
            "film", "cinematic", True, True, "cut")
        scenes = [{key: scene[key] for key in ("scene_id", "source", "start", "end", "speed", "zoom", "card", "line")}
                  for scene in view["scenes"]]
        changed = client.put(path, headers=headers, json={"base": 1, "scenes": scenes, "grade": "bw",
                                                          "letterbox": False})
        assert changed.status_code == 200, changed.text
        again = _made(client, headers, project.project_id)
        assert (again["number"], again["grade"], again["grain"], again["letterbox"]) == (2, "bw", True, False)
        assert client.put(path, headers=headers, json={"base": 2, "scenes": scenes, "grade": "sepia"}
                          ).status_code == 422

        kit = client.get("/api/v1/video-brand", headers=headers).json()
        assert (kit["font"], kit["titles"]) == ("sans", "studio")
        saved = client.put("/api/v1/video-brand", headers=headers, json={**kit, "font": "serif", "titles": "minimal"})
        assert (saved.json()["font"], saved.json()["titles"]) == ("serif", "minimal")
        assert client.put("/api/v1/video-brand", headers=headers, json={**kit, "font": "comic"}).status_code == 422


def test_the_panel_picks_a_videos_caption_style_and_reads_its_chapters(service, studio):  # noqa: F811
    """C7: a captioned video's style (its own, else its kind's, else the kit's) is read and changed by the panel,
    and the kit offers the new styles; a made video's chapters come with it."""
    from row_bot import threads, video_projects
    from row_bot.application.attachments import register_attachment

    chat = threads.create_thread("Tips", seed_default_skills=False)
    register_attachment(chat, "tips.mp4", _MP4)
    project = video_projects.create(chat, "Ten tips", [
        {"source": "tips.mp4", "end": 3, "line": "Start here."}, {"source": "tips.mp4", "card": "Pricing"},
        {"source": "tips.mp4", "card": "Wrap up"}], captions=True, look={"recipe": "youtube"})
    video_projects.make(project, 1)
    path = f"/api/v1/video-projects/{project.project_id}"

    with _client(service) as client:
        _, headers = bootstrap(client)
        view = _made(client, headers, project.project_id)
        assert view["caption_style"] == "box"
        assert view["chapters"] == [], "scenes of 3 s: no chapters YouTube would take"
        scenes = [{key: scene[key] for key in ("scene_id", "source", "start", "end", "speed", "zoom", "card", "line")}
                  for scene in view["scenes"]]
        changed = client.put(path, headers=headers, json={"base": 1, "scenes": scenes, "caption_style": "clean"})
        assert changed.status_code == 200, changed.text
        assert _made(client, headers, project.project_id)["caption_style"] == "clean"
        kit = client.get("/api/v1/video-brand", headers=headers).json()
        assert client.put("/api/v1/video-brand", headers=headers, json={**kit, "captions": "word"}).json()[
            "captions"] == "word"


def test_a_storyboard_is_approved_by_scene_its_frames_load_and_a_change_makes_nothing(service, studio):  # noqa: F811
    """C1: the panel's cards. Approving marks scenes on their version; each card's frame is its own route; a change
    to a storyboard stays a storyboard (making it is the person's call), and footage still to make can't be made."""
    import io

    from PIL import Image

    from row_bot import threads, video_projects
    from row_bot.application.attachments import register_attachment

    chat = threads.create_thread("First snow", seed_default_skills=False)
    picture = io.BytesIO()
    Image.new("RGB", (640, 360), (200, 40, 40)).save(picture, format="PNG")
    register_attachment(chat, "town.png", picture.getvalue())
    project = video_projects.create(chat, "First snow", [
        {"card": "Winter", "line": "It came early."},
        {"footage": "ai", "shows": "a fox in deep snow", "end": 4, "cue": "strings swell"},
        {"source": "town.png", "line": "Then the town woke."}], logline="A fox and a town meet winter.")
    path = f"/api/v1/video-projects/{project.project_id}"

    with _client(service) as client:
        _, headers = bootstrap(client)
        board = client.get(path, headers=headers).json()
        assert (board["status"], board["logline"]) == ("draft", "A fox and a town meet winter.")
        assert [(scene["footage"], scene["shows"], scene["cue"], scene["has_frame"]) for scene in board["scenes"]] == [
            ("card", "", "", False), ("ai", "a fox in deep snow", "strings swell", False), ("picture", "", "", True)]
        card, fox, town = (scene["scene_id"] for scene in board["scenes"])

        frame = client.get(f"{path}/scenes/{town}/frame", headers=headers)
        assert (frame.status_code, frame.headers["content-type"]) == (200, "image/jpeg")
        assert Image.open(io.BytesIO(frame.content)).getpixel((5, 5))[0] > 150
        assert client.get(f"{path}/scenes/{card}/frame", headers=headers).status_code == 404, "a card draws itself"
        assert client.get(f"{path}/scenes/not-a-scene/frame", headers=headers).status_code == 404

        approved = client.post(f"{path}/approve", headers=headers,
                               json={"base": 1, "scene_ids": [card, town], "approved": True})
        assert approved.status_code == 200, approved.text
        assert [scene["approved"] for scene in approved.json()["scenes"]] == [True, False, True]
        assert approved.json()["latest"] == 1, "approving is no new version"
        stale = client.post(f"{path}/approve", headers=headers, json={"base": 2, "scene_ids": [fox], "approved": True})
        assert (stale.status_code, stale.json()["code"]) == (409, "video_project_stale")

        scenes = [{key: scene[key] for key in ("scene_id", "source", "start", "end", "speed", "zoom", "card", "line")}
                  for scene in board["scenes"]]
        scenes[0]["line"] = "Winter came early."
        changed = client.put(path, headers=headers, json={"base": 1, "scenes": scenes})
        assert changed.status_code == 200, changed.text
        assert (changed.json()["number"], changed.json()["status"]) == (2, "draft"), "still a storyboard"
        assert [scene["approved"] for scene in changed.json()["scenes"]] == [False, False, True]
        assert changed.json()["scenes"][1]["shows"] == "a fox in deep snow", "the panel's change keeps the plan"
        assert studio == [], "nothing voiced"

        refused = client.post(f"{path}/make", headers=headers)
        assert (refused.status_code, refused.json()["code"]) == (422, "video_project_invalid"), \
            "the AI shot is still to make: Row-Bot makes it"


def test_the_panel_exports_a_portrait_post_and_reads_a_videos_publish_kit(service, studio):  # noqa: F811
    """C10: a made video exports at 4:5 for Instagram, and once a platform was named its publish kit comes with it:
    the post's words, its thumbnails and its subtitles, by reference."""
    from row_bot import threads, video_projects, video_publish
    from row_bot.application.attachments import register_attachment

    chat = threads.create_thread("Desk", seed_default_skills=False)
    register_attachment(chat, "desk.mp4", _MP4)
    project = video_projects.create(chat, "Desk", [{"source": "desk.mp4", "end": 3, "line": "One sheet."}])
    video_projects.make(project, 1)
    path = f"/api/v1/video-projects/{project.project_id}"

    with _client(service) as client:
        _, headers = bootstrap(client)
        view = _made(client, headers, project.project_id)
        assert view["publish"] is None, "no kit until a platform is named"
        exported = client.post(f"{path}/export", headers=headers, json={"shape": "4:5"})
        assert exported.status_code == 200, exported.text
        deadline = time.monotonic() + 30
        while "4:5" not in video_projects.get(project.project_id).latest.exports and time.monotonic() < deadline:
            threading.Event().wait(0.02)
        edit = video_edits.get(view["edit"]["edit_id"])
        video_edits._set(edit, words=[(0.2, 0.9, "One"), (0.9, 1.6, "sheet.")], shape="16:9")
        video_publish.make(video_projects.get(project.project_id), ["youtube"], description="No saw.")
        read = client.get(path, headers=headers).json()
        assert [item["shape"] for item in read["exports"]] == ["4:5"]
        kit = read["publish"]
        assert kit["platforms"] == ["youtube"] and (kit["title"], kit["description"]) == ("Desk", "No saw.")
        assert [(item["shape"], item["name"]) for item in kit["thumbnails"]] == [("16:9", "Desk thumbnail 16x9.jpg")]
        assert [(item["format"], item["name"]) for item in kit["subtitles"]] == [("srt", "Desk.srt"),
                                                                                 ("vtt", "Desk.vtt")]


def test_the_panel_puts_the_persons_own_music_under_a_video(service, studio, monkeypatch):  # noqa: F811
    """V12: a music file the person added to the chat is chosen in the panel; the video is made with it."""
    from row_bot import threads, video_projects
    from row_bot.application.attachments import register_attachment

    made, run = [], video_edits._run
    monkeypatch.setattr(video_edits, "_run", lambda edit, request: (made.append(request), run(edit, request))[1])

    chat = threads.create_thread("Trip", seed_default_skills=False)
    register_attachment(chat, "beach.mp4", _MP4)
    register_attachment(chat, "our song.mp3", b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 64)
    project = video_projects.create(chat, "Trip", [{"source": "beach.mp4", "end": 3}])
    video_projects.make(project, 1)
    path = f"/api/v1/video-projects/{project.project_id}"

    with _client(service) as client:
        _, headers = bootstrap(client)
        view = _made(client, headers, project.project_id)
        scenes = [{key: scene[key] for key in ("scene_id", "source", "start", "end", "speed", "zoom", "card", "line")}
                  for scene in view["scenes"]]
        changed = client.put(path, headers=headers, json={"base": 1, "scenes": scenes, "music": "our song.mp3"})
        assert changed.status_code == 200, changed.text
        again = _made(client, headers, project.project_id)

    assert (again["number"], again["music"]) == (2, "our song.mp3")
    [music] = [step for step in made[-1].steps if step.op == "sound" and step.role == "music"]
    assert music.source == "our song.mp3"


def test_a_track_from_another_chat_is_copied_in_as_the_videos_music_and_only_a_sound_file(
        service, studio, monkeypatch):  # noqa: F811
    """V15's track library: the panel offers the person's tracks from their other chats; the one chosen is copied
    into the video's chat, and the video is made with it there. A file that isn't sound is refused."""
    from row_bot import threads, video_projects
    from row_bot.application.attachments import list_conversation_files, register_attachment

    made, run = [], video_edits._run
    monkeypatch.setattr(video_edits, "_run", lambda edit, request: (made.append(request), run(edit, request))[1])

    chat = threads.create_thread("Trip", seed_default_skills=False)
    register_attachment(chat, "beach.mp4", _MP4)
    other = threads.create_thread("Playlist", seed_default_skills=False)
    song = register_attachment(other, "road trip.mp3", b"ID3\x04" + bytes(70), "audio/mpeg")
    notes = register_attachment(other, "notes.txt", b"not a song")
    project = video_projects.create(chat, "Trip", [{"source": "beach.mp4", "end": 3}])
    video_projects.make(project, 1)
    path = f"/api/v1/video-projects/{project.project_id}"

    with _client(service) as client:
        _, headers = bootstrap(client)
        view = _made(client, headers, project.project_id)
        scenes = [{key: scene[key] for key in ("scene_id", "source", "start", "end", "speed", "zoom", "card", "line")}
                  for scene in view["scenes"]]
        refused = client.put(path, headers=headers,
                             json={"base": 1, "scenes": scenes, "music_from": notes["attachment_ref"]})
        changed = client.put(path, headers=headers,
                             json={"base": 1, "scenes": scenes, "music_from": song["attachment_ref"]})
        assert changed.status_code == 200, changed.text
        again = _made(client, headers, project.project_id)

    assert refused.status_code == 422
    assert (again["number"], again["music"]) == (2, "road trip.mp3")
    assert "road trip.mp3" in [item["name"] for item in list_conversation_files(chat)], "copied into this chat"
    assert "road trip.mp3" in [item["name"] for item in list_conversation_files(other)], "and kept in its own"
    [music] = [step for step in made[-1].steps if step.op == "sound" and step.role == "music"]
    assert music.source == "road trip.mp3"


def test_an_export_that_cannot_start_says_why_in_plain_words_until_it_is_made_again(service, studio, monkeypatch):  # noqa: F811
    """The panel went back to Make and said nothing. The reason stays when it's read again, names files without their
    folders, and goes when the shape is asked for again."""
    from row_bot import media_sources, threads, video_projects
    from row_bot.application.attachments import register_attachment

    chat = threads.create_thread("Desk", seed_default_skills=False)
    register_attachment(chat, "desk.mp4", _MP4)
    project = video_projects.create(chat, "Desk", [{"source": "desk.mp4", "end": 3}], voice_lines=False)
    video_projects.make(project, 1)
    path = f"/api/v1/video-projects/{project.project_id}"
    start = video_edits.start

    def ended(shape):
        for thread in threading.enumerate():
            if thread.name == f"row-bot-{project.project_id}-{shape}":
                thread.join(timeout=10)
        read = client.get(path, headers=headers).json()
        return read["exports_starting"], read["export_problems"], [item["shape"] for item in read["exports"]]

    def asked(shape):
        answer = client.post(f"{path}/export", headers=headers, json={"shape": shape})
        assert answer.status_code == 200, answer.text
        return ended(shape)

    def fails(error):
        def failing(*_args, **_options):
            raise error
        return failing

    with _client(service) as client:
        _, headers = bootstrap(client)
        made = _made(client, headers, project.project_id)
        assert made["export_problems"] == []

        with monkeypatch.context() as patch:
            patch.setattr(video_projects, "footage", lambda *_args: (
                {}, [(1, r"C:\Users\someone\Videos\desk.mp4"), (2, "rec-1a2b3c4d")], [(3, "/home/someone/private.mov")]))
            starting, problems, exports = asked("9:16")
        assert (starting, exports) == ([], [])
        assert problems == [{"shape": "9:16", "reason": (
            "Footage can't be found: scene 1 (desk.mp4), scene 2. Put it back and try again, or give it other footage. "
            "Row-Bot isn't allowed to read the footage of scene 3 (private.mov). Ask it in the chat to use that file "
            "again.")}]

        raw = "ffmpeg: C:\\Users\\someone\\x.mp4: Invalid data found when processing input"
        for error in (ValueError(raw), RuntimeError(raw)):
            monkeypatch.setattr(video_edits, "start", fails(error))
            problems = asked("1:1")[1]
            assert {"shape": "1:1", "reason": "Something went wrong. Try again."} in problems and len(problems) == 2

        monkeypatch.setattr(video_edits, "start", start)
        with monkeypatch.context() as patch:  # A GIF is made from the version's own video.
            patch.setattr(media_sources, "resolve", fails(media_sources.SourceError(raw)))
            gif = [item["reason"] for item in asked("gif")[1] if item["shape"] == "gif"]
        assert gif == ["The video it's made from can't be found. Make this version again first."]

        starting, problems, exports = asked("9:16")
        assert (starting, exports) == ([], ["9:16"]), "asked for again, it's made"
        assert [item["shape"] for item in problems] == ["1:1", "gif"], "its own reason goes, the others' stay"


def test_the_panel_agrees_before_a_films_words_go_to_elevenlabs(service, studio, monkeypatch, tmp_path):  # noqa: F811
    """5.6: the view says what would be sent; making it without that yes is refused, and a page opened before the
    update, which sends no body, agrees to nothing."""
    from row_bot import sound, threads, video_projects
    from row_bot.application.attachments import register_attachment
    from tests.fixtures import elevenlabs

    monkeypatch.setattr(sound, "_pronunciations_path", lambda: tmp_path / "pronunciations.json")
    monkeypatch.setattr(sound, "speak", _REAL_SPEAK)
    chat = threads.create_thread("Launch", seed_default_skills=False)
    register_attachment(chat, "signup.mp4", _MP4)
    with elevenlabs.chosen(monkeypatch) as eleven:
        project = video_projects.create(chat, "Launch", [{"source": "signup.mp4", "line": "First, sign up."}])
        path = f"/api/v1/video-projects/{project.project_id}"
        with _client(service) as client:
            _, headers = bootstrap(client)
            assert client.get(path, headers=headers).json()["voice_ask"] == {
                "company": "ElevenLabs", "voice": "George", "characters": 15, "scenes": 1, "covers": 2000,
                "others": False}
            for choice in ({}, {"json": {}}, {"json": {"voice": "cloud", "characters": 14}}):
                refused = client.post(f"{path}/make", headers=headers, **choice)
                assert (refused.status_code, refused.json()["code"]) == (409, "video_project_asks_voice")
            assert eleven.asked == []
            agreed = client.post(f"{path}/make", headers=headers, json={"voice": "cloud", "characters": 15})
            assert agreed.status_code == 200, agreed.text
            made = _made(client, headers, project.project_id)
        assert (made["status"], made["voice_ask"], eleven.words) == ("made", None, ["First, sign up."])


def test_the_panel_stops_a_film_while_its_lines_are_said(service, studio, monkeypatch, tmp_path):  # noqa: F811
    """5.6: the panel's Stop. The line being said is the last one sent, and it isn't sent again."""
    from row_bot import cloud_narration, sound, threads, video_projects
    from row_bot.application.attachments import register_attachment
    from tests.fixtures import elevenlabs

    monkeypatch.setattr(sound, "_pronunciations_path", lambda: tmp_path / "pronunciations.json")
    monkeypatch.setattr(sound, "speak", _REAL_SPEAK)
    chat = threads.create_thread("Launch", seed_default_skills=False)
    register_attachment(chat, "signup.mp4", _MP4)
    lines = ["First, sign up.", "Then pick a plan.", "Now you're ready."]
    with elevenlabs.chosen(monkeypatch) as eleven:
        project = video_projects.create(chat, "Launch", [{"source": "signup.mp4", "line": line} for line in lines])
        path = f"/api/v1/video-projects/{project.project_id}"
        with _client(service) as client:
            _, headers = bootstrap(client)
            monkeypatch.setattr(video_projects, "LINE_SECONDS", 0.1)  # The line outlasts the Stop here.
            eleven.speaking.clear()
            client.post(f"{path}/make", headers=headers, json={"voice": "cloud", "characters": 49})
            for _ in range(500):
                if eleven.asked:
                    break
                time.sleep(0.01)
            stopped = client.post(f"{path}/stop", headers=headers, json={"number": 1})
            assert (stopped.status_code, stopped.json()["status"]) == (200, "stopped"), stopped.text
            eleven.speaking.set()
            for _ in range(500):
                if not video_projects.finishing(project, 1):
                    break
                time.sleep(0.01)
            assert eleven.words == lines[:1]
            seen = client.get(path, headers=headers).json()
            assert [scene["voiced"] for scene in seen["scenes"]] == [True, False, False]
            # Its Stop took their yes back: the rest is asked about, for its own count.
            assert seen["voice_ask"]["characters"] == 34
            client.post(f"{path}/make", headers=headers, json={"voice": "cloud", "characters": 34})
            assert _made(client, headers, project.project_id)["status"] == "made"
        assert eleven.words == lines and cloud_narration.sent(chat, sound.cloud_voice()) == 49
        for missing in ("vid-00000000", project.project_id):
            with _client(service) as client:
                _, headers = bootstrap(client)
                assert client.post(f"/api/v1/video-projects/{missing}/stop", headers=headers,
                                   json={"number": 9}).status_code == 404
