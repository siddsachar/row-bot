"""ElevenLabs saying voice files and videos (5.6): asked first, never paid twice, every failure in plain words.

A stand-in for ElevenLabs on loopback counts what is sent; the video edit is a fake. No account, key or credits.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401
from tests.fixtures import elevenlabs
from tests.subsystem.agents.test_linked_conversations import linked  # noqa: F401
from tests.subsystem.tools.test_video_projects import _wait, studio  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

CHAT = "conversation-a"
SCENES = [{"source": "signup.mp4", "line": "First, sign up."}, {"source": "pricing.mp4", "line": "Then pick a plan."}]


@pytest.fixture
def chat(studio, monkeypatch, tmp_path):  # noqa: F811
    """A chat at Ask with George chosen; ``answers`` are the person's, in order (yes when there is none left)."""
    from row_bot import agent, sound, tool_outputs
    from row_bot.tools import approval_gate, video_editing_tool, video_project_tool

    monkeypatch.setattr(sound, "speak", studio["real_speak"])
    monkeypatch.setattr(sound, "_pronunciations_path", lambda: tmp_path / "pronunciations.json")
    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: CHAT)
    monkeypatch.setattr(video_editing_tool, "ffmpeg_consent", lambda *_a: ("", "", False))
    waits_for = video_project_tool._wait_for  # The turn's own wait, for what a Stop does.
    monkeypatch.setattr(video_project_tool, "_wait_for", lambda project, _chat, number, *_a: bool(_wait(project, number)))
    cards: list[dict] = []
    answers: list[bool] = []

    def ask(payload):
        cards.append(payload)
        return approval_gate.bound_answer(answers.pop(0) if answers else True, payload["binding"])

    monkeypatch.setattr(approval_gate, "_interrupt", ask)
    level = {"mode": "approve"}
    monkeypatch.setattr(agent, "get_approval_mode", lambda: level["mode"])
    with elevenlabs.chosen(monkeypatch) as fake:
        yield {"eleven": fake, "cards": cards, "answers": answers, "level": level, "started": studio["started"],
               "waits_for": waits_for}


def _speak(**options) -> str:
    from row_bot.tools.sound_tool import _speak

    return _speak(**options)


def _film(scenes=SCENES, **options):
    """A two-scene video made in the chat: (the tool's result, the project)."""
    from row_bot import video_projects
    from row_bot.tools.video_project_tool import _make

    project = video_projects.create(CHAT, "Plans", scenes, by="row-bot", **options)
    return _make(project, None), video_projects.get(project.project_id, CHAT)


def _again(project, **changes):
    from row_bot import video_projects
    from row_bot.tools.video_project_tool import _make

    number = video_projects.change(project, by="row-bot", **changes).number if changes else None
    return _make(video_projects.get(project.project_id, CHAT), number), video_projects.get(project.project_id, CHAT)


def test_the_card_says_what_goes_where_and_a_yes_covers_the_chat(chat):
    made = _speak(text="Hello there.", name="hello")

    [card] = chat["cards"]
    assert card["question"] == "Send 12 characters to ElevenLabs for a voice file?"
    for words in ("George", "go to ElevenLabs and use your ElevenLabs credits", "2,000 characters",
                  "its own voice on this computer instead"):
        assert words in card["description"]
    assert "voice ElevenLabs George" in made and "12 characters went to ElevenLabs." in made
    _speak(text="And hello again.", name="again")
    assert len(chat["cards"]) == 1 and len(chat["eleven"].asked) == 2


@pytest.mark.parametrize("level", ["approve", "auto"])
def test_no_sends_nothing_and_offers_row_bots_own_voice(chat, level, monkeypatch):
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "_review", lambda *_a, **_k: pytest.fail("the reviewer decided"), raising=False)
    chat["level"]["mode"] = level
    chat["answers"].append(False)
    refused = _speak(text="Hello there.")
    assert "The person said no" in refused and "voice: af_heart" in refused
    assert chat["eleven"].asked == [] and len(chat["cards"]) == 1


def test_block_refuses_hands_off_runs_and_says_what_went_and_a_workflow_stops(chat, monkeypatch):
    from row_bot import agent

    chat["level"]["mode"] = "block"
    assert "on Block" in _speak(text="Hello there.")
    chat["level"]["mode"] = "approve"
    monkeypatch.setattr(agent, "is_background_workflow", lambda: True)
    stopped = _speak(text="Hello there.")
    assert "nobody is here to ask" in stopped
    assert chat["eleven"].asked == [] and chat["cards"] == []
    chat["level"]["mode"] = "full"
    assert "12 characters went to ElevenLabs." in _speak(text="Hello there.")
    assert chat["cards"] == []
    # Hands-off is no yes of the person's: back at Ask, the chat asks its first time.
    monkeypatch.setattr(agent, "is_background_workflow", lambda: False)
    chat["level"]["mode"] = "approve"
    _speak(text="Something else.")
    assert len(chat["cards"]) == 1


def test_a_much_bigger_job_asks_again(chat):
    _speak(text="Hello there.")
    _speak(text="word " * 500)
    assert [card["question"] for card in chat["cards"]] == [
        f"Send {len(words):,} characters to ElevenLabs for a voice file?" for words in chat["eleven"].words]
    assert len(chat["cards"]) == 2


def test_a_film_asks_once_and_an_unchanged_line_is_never_paid_twice(chat):
    from row_bot import video_projects

    made, project = _film()
    assert [card["question"] for card in chat["cards"]] == [
        "Send 32 characters to ElevenLabs for a video with 2 narrated scenes?"]
    assert "Narrated by ElevenLabs George. 32 characters went to ElevenLabs." in made
    assert chat["eleven"].words == ["First, sign up.", "Then pick a plan."]
    # The cuts follow the real sound.
    [request] = chat["started"]
    assert [cut.voice_seconds for cut in request.steps[0].scenes] == [
        pytest.approx(elevenlabs.seconds_of(line), abs=0.01) for line in chat["eleven"].words]

    _again(project)  # Made again as it is.
    video_projects._make(project.project_id, CHAT, 1, False, "9:16")  # Its export.
    _speak(text="First, sign up.")  # The same words, as a file.
    assert len(chat["eleven"].asked) == 2
    scenes = [{"scene_id": scene.scene_id, "source": scene.source, "line": scene.line}
              for scene in project.latest.scenes]
    scenes[1]["line"] = "Then pick the plan that fits."
    made, project = _again(project, scenes=scenes)
    scenes[1]["line"] = "Then pick a plan."
    made, project = _again(project, scenes=scenes)  # Back to words said before.
    assert "Nothing new went to ElevenLabs" in made
    assert chat["eleven"].words[2:] == ["Then pick the plan that fits."]


def test_a_film_that_stops_half_way_keeps_its_paid_lines(chat):
    chat["eleven"].answers = [None, (402, "insufficient_credits")]
    made, project = _film()
    assert "Your ElevenLabs account doesn't have enough credits left" in made
    assert "15 characters went to ElevenLabs." in made and "sends only the rest" in made and "af_heart" in made
    assert [bool(scene.voice) for scene in project.latest.scenes] == [True, False]
    assert chat["started"] == []

    made, project = _again(project)
    assert chat["eleven"].words == ["First, sign up.", "Then pick a plan.", "Then pick a plan."]
    assert len({scene.voiced_as for scene in project.latest.scenes}) == 1 and len(chat["started"]) == 1


def test_a_film_whose_first_line_is_refused_says_none_was_said(chat):
    chat["eleven"].answers = [(401, "invalid_api_key")]
    made, project = _film()
    assert "refused the key saved" in made and "ElevenLabs said none of its lines" in made and "af_heart" in made
    assert "already made" not in made and "Narrated by" not in made
    from row_bot import video_projects

    assert video_projects.view(project)["own_voice_instead"] is True


def test_a_film_changed_to_row_bots_own_voice_has_one_narrator(chat, monkeypatch):
    from row_bot import sound
    from row_bot.voice.cloud_tts import wav_bytes

    chat["eleven"].answers = [None, (402, "insufficient_credits")]
    _made, project = _film()
    real = sound.speak
    monkeypatch.setattr(sound, "speak", lambda text, *, voice="", **options: sound.Speech(
        wav_bytes(b"\0\0" * 24000), 1.0, voice) if voice else real(text, **options))
    made, project = _again(project, voice="af_heart")
    assert {scene.voiced_as.split("@")[0] for scene in project.latest.scenes} == {"af_heart"}
    assert len(chat["eleven"].asked) == 2 and "ElevenLabs" not in made


@pytest.mark.parametrize(("answer", "words"), [
    ((401, "invalid_api_key"), "refused the key saved in Settings › Voice"),
    ((402, "insufficient_credits"), "doesn't have enough credits left"),
    ((401, "quota_exceeded"), "doesn't have enough credits left"),
    ((404, "voice_not_found"), "no longer has the voice George"),
    ((403, "subscription_required"), "plan doesn't include the voice George"),
    ((429, "rate_limit_exceeded"), "Try again in a minute"),
    ((418, "something_new"), "couldn't make this sound"),
    ("cut", "stopped before the end"),
])
def test_each_failure_in_plain_words_without_a_retry_the_key_or_the_words(chat, answer, words, caplog):
    chat["eleven"].answers = [answer]
    with caplog.at_level(logging.DEBUG, logger="row_bot"):
        failed = _speak(text="My very private words.")
    assert words in failed and "af_heart" in failed
    assert len(chat["eleven"].asked) == 1, "nothing is tried again by itself"
    assert elevenlabs.KEY not in failed + caplog.text and "private words" not in failed + caplog.text


def test_no_key_and_no_connection_send_nothing(chat, monkeypatch):
    from row_bot.voice import cloud_tts

    monkeypatch.setattr(cloud_tts, "ELEVENLABS_API", "http://127.0.0.1:9/v1")
    assert "couldn't be reached, so nothing was sent" in _speak(text="Hello there.")
    elevenlabs.save_key(monkeypatch, "")
    assert "its key isn't saved there" in _speak(text="Hello there.")
    assert len(chat["cards"]) == 1, "a missing key is said before the person is asked"


def test_a_speed_it_cannot_speak_is_said(chat):
    made = _speak(text="Hello there.", speed=1.4)
    assert "at 1.2× at most, so it's 1.2×" in made and chat["eleven"].asked[0]["speed"] == 1.2


def test_the_chats_record_holds_no_words_or_key_and_goes_with_the_chat(chat):
    from row_bot import cloud_narration, video_projects

    _speak(text="My very private words.")
    record = cloud_narration._path(CHAT)
    kept = record.read_text(encoding="utf-8")
    assert "private" not in kept and elevenlabs.KEY not in kept
    video_projects.delete_conversation(CHAT)
    assert not record.exists()


def test_a_record_windows_holds_for_a_moment_is_still_saved_and_never_written_over(chat, monkeypatch):
    """Something opens the chat's record just as a line is noted: the save is tried again, and a record that can't be
    read at all is left alone, so the lines already paid for stay paid."""
    from row_bot import cloud_narration, file_replace

    move, held = os.replace, []

    def replace(source, target):
        if str(target).endswith("cloud-voice.json") and len(held) < 2:
            held.append(target)
            refused = PermissionError("in use")
            refused.winerror = 5
            raise refused
        return move(source, target)

    monkeypatch.setattr(file_replace.os, "replace", replace)
    _speak(text="Hello there.")
    assert len(held) == 2
    _speak(text="Hello there.")
    assert chat["eleven"].words == ["Hello there."]

    record, read = cloud_narration._path(CHAT), Path.read_text
    before = record.read_bytes()

    def read_text(path, *args, **options):
        if path == record:
            raise PermissionError("in use")
        return read(path, *args, **options)

    monkeypatch.setattr(cloud_narration.time, "sleep", lambda _seconds: None)
    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_text", read_text)
        made = _speak(text="Another line.")
        assert "voice-2.wav" in made and "13 characters went to ElevenLabs." in made, "handed over, and counted"
    assert record.read_bytes() == before
    assert not list(record.parent.glob("*.part"))
    _speak(text="Hello there.")
    assert chat["eleven"].words == ["Hello there.", "Another line."]


def test_the_panel_saves_a_change_and_waits_for_the_persons_yes(chat, monkeypatch):
    from row_bot import ffmpeg_runtime, video_projects
    from row_bot.application import video_project_views as panel

    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: "ffmpeg")
    project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
    asked = panel.read_video_project(project.project_id)["voice_ask"]
    assert asked == {"company": "ElevenLabs", "voice": "George", "characters": 32, "scenes": 2, "covers": 2000,
                     "others": False}
    for refused in ({}, {"voice": "cloud", "characters": 31}):  # No yes, or one for less than would go.
        with pytest.raises(panel.ProjectRefused, match="video_project_asks_voice"):
            panel.make_video_project(project.project_id, **refused)
    assert chat["eleven"].asked == [] and chat["started"] == []

    assert panel.make_video_project(project.project_id, voice="cloud", characters=32)["voice_ask"] is None
    made = _wait(project.project_id, 1)
    assert len(chat["eleven"].asked) == 2
    # A small change is covered by that yes: made at once. A much bigger one is saved and waits.
    scenes = [{"scene_id": scene.scene_id, "source": scene.source, "line": scene.line} for scene in made.scenes]
    scenes[0]["line"] = "Sign up first."
    panel.change_video_project(project.project_id, {"base": 1, "scenes": scenes})
    _wait(project.project_id, 2)
    assert len(chat["eleven"].asked) == 3
    scenes += [{"source": "pricing.mp4", "line": f"Scene {number}. " + "word " * 55} for number in range(8)]
    waiting = panel.change_video_project(project.project_id, {"base": 2, "scenes": scenes})
    assert (waiting["number"], waiting["status"], waiting["voice_ask"]["scenes"]) == (3, "draft", 8)
    assert len(chat["eleven"].asked) == 3


def test_the_panel_can_use_row_bots_own_voice_for_the_whole_film(chat, monkeypatch):
    from row_bot import ffmpeg_runtime, sound, video_projects
    from row_bot.application import video_project_views as panel
    from row_bot.voice.cloud_tts import wav_bytes

    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: "ffmpeg")
    monkeypatch.setattr(sound, "speak", lambda text, *, voice="", **_o: sound.Speech(wav_bytes(b"\0\0" * 24000), 1.0,
                                                                                     voice))
    project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
    view = panel.make_video_project(project.project_id, voice="own")
    made = _wait(project.project_id, view["number"])
    assert view["number"] == 2 and view["voice"] and view["voice_ask"] is None
    assert {scene.voiced_as.split("@")[0] for scene in made.scenes} == {view["voice"]}
    assert chat["eleven"].asked == [] and chat["cards"] == []
