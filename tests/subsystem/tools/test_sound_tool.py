"""Voice files, music and transcripts for video work (5.3.1 B), made on this computer and saved in the chat.

The voice and Whisper are fakes; the music is the real generator, short.
"""
from __future__ import annotations

import io
import wave
from types import SimpleNamespace

import numpy as np
import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _wav(seconds: float, rate: int = 24_000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"\0\0" * int(seconds * rate))
    return buffer.getvalue()


@pytest.fixture
def chat(tmp_path, monkeypatch, reload_for_data_dir):
    (threads,) = reload_for_data_dir(tmp_path / "data", "row_bot.threads")
    conversation = threads.create_thread("Demo video", seed_default_skills=False)
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: conversation)
    return conversation


def _files(conversation: str) -> dict[str, dict]:
    from row_bot.application.attachments import list_conversation_files

    return {item["name"]: item for item in list_conversation_files(conversation)}


@pytest.fixture
def voice(monkeypatch):
    """Row-Bot's voice: it records what it was asked to say and how."""
    import row_bot.tts as tts

    said: list[dict] = []

    class Voice:
        voice = "af_heart"

        def is_installed(self):
            return True

        def reload_settings(self):
            pass

        def synthesize_wav_bytes(self, text, **options):
            said.append({"text": text, **options})
            return _wav(len(text) / 15)

    monkeypatch.setattr(tts, "TTSService", Voice)
    return said


def test_a_voice_file_reads_the_whole_script_with_its_pronunciations(chat, voice):
    from row_bot.tools.sound_tool import _speak

    script = "Row-Bot runs on Qwen. " * 40
    result = _speak(script, name="scene 1", voice="bf_emma", speed=1.1, pronunciations={"Qwen": "Kwen"})

    assert result.startswith('Output "scene 1" v1 (working) · scene 1.wav\nVoice file: ') and "voice bf_emma" in result
    assert voice[0]["voice"] == "bf_emma" and voice[0]["speed"] == 1.1
    assert "Qwen" not in voice[0]["text"] and voice[0]["text"].count("Kwen") == 40
    assert _files(chat)["scene 1.wav"]["mime_type"] == "audio/wav"


def test_the_voice_says_row_bot_and_version_numbers_as_people_do(chat, voice):
    """R10 (12 Nov): narration read "Row-Bot" as "robot" and the owner heard 5.3.3 said wrong."""
    from row_bot.tools.sound_tool import _speak

    _speak("Row-Bot 5.3.3 is here, and v5.4.0 follows.", name="opening")
    _speak("Row-Bot ships today.", name="custom", pronunciations={"Row-Bot": "Roe Bot"})

    assert voice[0]["text"] == "Row Bot 5 point 3 point 3 is here, and 5 point 4 point 0 follows."
    assert voice[1]["text"] == "Roe Bot ships today.", "the caller's pronunciation goes first"

    # 5.4.1 V2: "Rowbot" is said exactly as "robot", and models often write the name with a non-breaking hyphen.
    _speak("Rowbot, RowBot and Row‑Bot’s voice.", name="spellings")
    assert voice[2]["text"] == "Row Bot, Row Bot and Row Bot’s voice."


def test_a_pronunciation_is_saved_while_windows_briefly_holds_the_file(chat, voice, monkeypatch):
    """5.4.1 V2: saving a pronunciation failed twice with "Access is denied" while the file was in use."""
    import os

    from row_bot import sound
    from row_bot.integrations import safe
    from row_bot.tools.sound_tool import _speak

    real_replace, held = os.replace, []

    def replace_once_held(source, target):
        if not held:
            held.append(target)
            error = PermissionError(13, "Access is denied")
            error.winerror = 5
            raise error
        real_replace(source, target)

    monkeypatch.setattr(safe.os, "replace", replace_once_held)

    taught = _speak("Meet Qwen.", name="intro", pronunciations={"Qwen": "Kwen"}, remember=True)

    assert held and "Saved how to say Qwen" in taught
    assert sound.saved_pronunciations() == {"Qwen": "Kwen"}
    assert not [path for path in sound._pronunciations_path().parent.iterdir() if path.suffix in (".tmp", ".part")]


def test_captions_heard_in_a_voice_show_the_written_words(chat, tmp_path, monkeypatch):
    """5.4.1 V2: a narration's captions are the words heard in it; the respellings it was said with ("Kwen", the
    app's name as two words) show as written, and a word taught later shows in captions heard before."""
    from row_bot import sound, voice as voice_module

    sound.remember_pronunciations({"Qwen": "Kwen"})
    narration = tmp_path / "narration.wav"
    narration.write_bytes(_wav(2.0, rate=16_000))
    said = [sound.Segment(0.0, 2.0, "Meet Row Bot, and Kwen. Ollama runs.",
                          ((0.0, 0.3, "Meet"), (0.3, 0.6, "Row"), (0.6, 0.9, "Bot,"), (0.9, 1.1, "and"),
                           (1.1, 1.4, "Kwen."), (1.4, 1.7, "Oh-lama"), (1.7, 2.0, "runs.")))]
    monkeypatch.setattr(voice_module, "get_voice_service", lambda: SimpleNamespace(
        whisper_model_available=lambda: True, transcribe_words=lambda pcm: (said, "en")))
    shelf = tmp_path / "words"

    heard = sound.heard(shelf, "narration|narration.wav", (narration, b"", ".wav"))

    assert heard == [(0.0, 0.3, "Meet"), (0.3, 0.9, "Row-Bot,"), (0.9, 1.1, "and"), (1.1, 1.4, "Qwen."),
                     (1.4, 1.7, "Oh-lama"), (1.7, 2.0, "runs.")]
    sound.remember_pronunciations({"Ollama": "Oh-lama"})
    monkeypatch.setattr(voice_module, "get_voice_service", lambda: SimpleNamespace(
        whisper_model_available=lambda: False))  # Heard once: read back from the shelf.
    again = sound.heard(shelf, "narration|narration.wav", (narration, b"", ".wav"))
    assert [word for _start, _end, word in again] == ["Meet", "Row-Bot,", "and", "Qwen.", "Ollama", "runs."]


def test_a_name_taught_once_is_said_right_in_every_later_voice_file_and_video_line(chat, voice, monkeypatch):
    """M9 (22 Nov): narration needed "Roe-bot" written into the script, and a later file said it wrong again. A
    pronunciation the person teaches is kept; only the voice hears it, and captions keep the written word."""
    import threading

    from row_bot import video_edits, video_projects
    from row_bot.application.attachments import register_attachment
    from row_bot.tools.sound_tool import _speak

    taught = _speak("Meet Qwen and Ollama.", name="intro", pronunciations={"Qwen": "Kwen"}, remember=True)
    assert "Saved how to say Qwen for every later voice file and video line." in taught
    assert "Kwen" not in taught.split("Saved")[0], "the result names the word, never a saved list"
    _speak("Qwen again, and QWEN.", name="later")
    _speak("Qwen once more.", name="other", pronunciations={"Qwen": "Chwen"})
    assert [said["text"] for said in voice] == ["Meet Kwen and Ollama.", "Kwen again, and Kwen.",
                                                 "Chwen once more."], "saved for later; a call's own goes first"

    register_attachment(chat, "clip.mp4", b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)
    started: list = []
    monkeypatch.setattr(video_edits, "start", lambda request: started.append(request) or video_edits.VideoEdit(
        edit_id="edit-0000000a", conversation_id=chat, kind="video", summary="", output_name="x.mp4", started_at=1.0))
    project = video_projects.create(chat, "Launch", [{"source": "clip.mp4", "line": "Qwen runs here."}])
    video_projects.make(project, 1)
    for _ in range(300):
        if started:
            break
        threading.Event().wait(0.01)
    assert voice[-1]["text"] == "Kwen runs here.", "a video's line is voiced with the saved pronunciation"
    assert started[0].steps[0].scenes[0].line == "Qwen runs here.", "its caption keeps the written word"

    forgot = _speak("Qwen at last.", name="plain", pronunciations={"Qwen": ""}, remember=True)
    assert "Forgot how to say Qwen." in forgot and voice[-1]["text"] == "Qwen at last."


def test_a_transcript_of_a_respelled_voice_shows_the_written_word(chat, monkeypatch):
    from row_bot import sound, voice as voice_module
    from row_bot.application.attachments import read_attachment, register_attachment
    from row_bot.tools.sound_tool import _transcribe

    sound.remember_pronunciations({"Qwen": "Kwen"})
    register_attachment(chat, "intro.wav", _wav(2.0, rate=16_000))
    heard = [sound.Segment(0.0, 1.5, "Meet Kwen, our model.", ((0.0, 0.4, "Meet"), (0.4, 0.9, "Kwen")))]
    monkeypatch.setattr(voice_module, "get_voice_service", lambda: SimpleNamespace(
        whisper_model_available=lambda: True, transcribe_words=lambda pcm: (heard, "en")))

    result = _transcribe("intro.wav")

    assert "[0:00] Meet Qwen, our model." in result and "Kwen" not in result
    subtitles = read_attachment(_files(chat)["intro-subtitles.srt"]["attachment_ref"])[1].decode()
    assert "Meet Qwen, our model." in subtitles


def test_a_voice_file_needs_a_known_voice(chat, voice):
    from row_bot.tools.sound_tool import _speak

    assert _speak("Hello", voice="nobody").startswith("Not made: There's no voice called nobody.")
    assert voice == [] and _files(chat) == {}


def test_a_voice_file_is_not_slowed_to_fill_time(chat, voice):
    from row_bot.tools.sound_tool import _speak

    result = _speak("Row-Bot plans the week.", speed=0.72)

    assert result.startswith("Not made: Speed is between 0.9 and 1.5") and "write more words" in result
    assert voice == [] and _files(chat) == {}


def test_without_rowbots_voice_speaking_asks_once_to_download_it(chat, voice, monkeypatch):
    """V4: a scheduled video on a fresh profile can narrate: the voice downloads after one card, as ffmpeg does."""
    import row_bot.tts as tts
    from row_bot.tools import approval_gate
    from row_bot.tools.sound_tool import _speak

    installed = {"value": False}
    downloads: list[str] = []
    monkeypatch.setattr(tts.TTSService, "is_installed", lambda self: installed["value"])
    monkeypatch.setattr(tts.TTSService, "download_model",
                        lambda self, progress=None: downloads.append("kokoro") or installed.update(value=True),
                        raising=False)
    cards: list[dict] = []
    answer = {"value": ("The person didn't allow downloading Row-Bot's voice; nothing was downloaded.", "")}
    monkeypatch.setattr(approval_gate, "approval_check", lambda payload, **_: cards.append(payload) or answer["value"])

    assert _speak("Hello").startswith("The person didn't allow downloading Row-Bot's voice")
    assert downloads == [] and voice == []
    assert cards[0]["question"] == "Speaking needs Row-Bot's voice (Kokoro, about 206 MB) from GitHub. Download it now?"
    assert "check both against the fingerprints saved in Row-Bot" in cards[0]["description"]

    answer["value"] = (None, "Approval: asked; approved by you")
    made = _speak("Hello")
    assert made.startswith('Approval: asked; approved by you\nOutput "voice" v1 (working) · voice.wav\nVoice file: ')
    assert downloads == ["kokoro"]
    assert _speak("Again").startswith('Output "voice-2" v1'), "once: it's there now, so nothing asks"
    assert len(cards) == 2


def test_a_voice_download_is_kept_only_when_its_fingerprint_matches(tmp_path, monkeypatch):
    import hashlib

    import requests

    import row_bot.tts as tts

    data = b"kokoro" * 1000

    class Response:
        headers = {"content-length": str(len(data))}

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size):
            yield from (data[i:i + chunk_size] for i in range(0, len(data), chunk_size))

    monkeypatch.setattr(requests, "get", lambda *a, **k: Response())
    target = tmp_path / "kokoro.onnx"
    with pytest.raises(RuntimeError, match="didn't match the fingerprint saved in Row-Bot"):
        tts._download_file("https://example.invalid/kokoro.onnx", target, size=len(data), sha256="0" * 64)
    assert list(tmp_path.iterdir()) == [], "nothing kept, not even part of it"
    tts._download_file("https://example.invalid/kokoro.onnx", target, size=len(data),
                       sha256=hashlib.sha256(data).hexdigest())
    assert target.read_bytes() == data


def test_music_is_saved_in_the_chat_for_the_videos_length(chat):
    from row_bot import music
    from row_bot.tools.sound_tool import _make_music

    result = _make_music(3, mood="upbeat", name="demo music")

    assert result.startswith('Output "demo music" v1 (working) · demo music.wav\nMusic file: 3.0 seconds, upbeat')
    saved = _files(chat)["demo music.wav"]
    assert saved["mime_type"] == "audio/wav" and saved["size_bytes"] == 3 * music.SR * 4 + 44
    assert _make_music(0.5).startswith("Not made: music is between 1 second and 20 minutes long")


@pytest.mark.slow
def test_music_builds_at_the_videos_beats():
    from row_bot import music

    track = music.compose(20, mood="calm", beats=[6, 12])
    quiet, full = (float(np.sqrt((track[int(a * music.SR):int(b * music.SR)] ** 2).mean()))
                   for a, b in ((1.5, 4.5), (13, 15)))
    assert full > quiet * 1.5, "pads alone, then the groove from the second beat"


def test_a_clip_is_transcribed_with_timings_and_subtitles_are_saved(chat, monkeypatch):
    """Whisper's own decoder reads the sound: no ffmpeg needed (U18)."""
    from row_bot import ffmpeg_runtime, sound, voice as voice_module
    from row_bot.application.attachments import register_attachment
    from row_bot.tools.sound_tool import _transcribe

    register_attachment(chat, "interview.wav", _wav(3.0, rate=44_100))
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: None)
    heard = [sound.Segment(0.0, 1.4, "Welcome to the show.", ((0.0, 0.5, "Welcome"), (0.5, 0.7, "to"))),
             sound.Segment(61.2, 63.0, "Thanks for having me.", ((61.2, 61.8, "Thanks"),))]
    given: list[bytes] = []
    monkeypatch.setattr(voice_module, "get_voice_service", lambda: SimpleNamespace(
        whisper_model_available=lambda: True, transcribe_words=lambda pcm: (given.append(pcm), (heard, "en"))[1]))

    result = _transcribe("interview.wav")

    assert result.startswith('Output "interview-subtitles" v1 (working) · interview-subtitles.srt\n'
                             "Transcript of interview.wav (1:03, 3 words, language en).")
    assert "[0:00] Welcome to the show.\n[1:01] Thanks for having me." in result
    assert abs(len(given[0]) - 3 * 16_000 * 2) < 2_000, "3 seconds as 16 kHz mono 16-bit for Whisper"
    from row_bot.application.attachments import read_attachment
    subtitles = read_attachment(_files(chat)["interview-subtitles.srt"]["attachment_ref"])[1].decode()
    assert subtitles.startswith("1\n00:00:00,000 --> 00:00:01,400\nWelcome to the show.\n")


def test_without_the_speech_model_transcribing_asks_once_to_download_it(chat, monkeypatch):
    """A voice memo on a fresh profile: one card for the speech model, then the transcript (U32)."""
    from row_bot import sound, voice as voice_module
    from row_bot.application.attachments import register_attachment
    from row_bot.tools import approval_gate
    from row_bot.tools.sound_tool import _transcribe

    register_attachment(chat, "memo.wav", _wav(1.0))
    installed = {"value": False}
    heard = [sound.Segment(0.0, 0.8, "Buy milk.", ((0.0, 0.8, "Buy"),))]
    monkeypatch.setattr(voice_module, "get_voice_service", lambda: SimpleNamespace(
        whisper_size="small", whisper_model_available=lambda: installed["value"],
        install_whisper_model=lambda: installed.update(value=True), transcribe_words=lambda pcm: (heard, "en")))
    cards: list[dict] = []
    answer = {"value": ("The person didn't allow downloading the speech model; nothing was downloaded.", "")}
    monkeypatch.setattr(approval_gate, "approval_check", lambda payload, **_: cards.append(payload) or answer["value"])

    assert _transcribe("memo.wav").startswith("The person didn't allow downloading the speech model")
    assert not installed["value"]
    assert cards[0]["question"] == "To transcribe this, Row-Bot needs a one-time 486 MB speech download."

    answer["value"] = (None, "Approval: asked; approved by you")
    assert _transcribe("memo.wav").startswith('Approval: asked; approved by you\nOutput "memo-subtitles" v1')
    assert installed["value"]
    assert _transcribe("memo.wav").startswith('Output "memo-subtitles-2" v1'), "once: it's there now, so nothing asks"
    assert len(cards) == 2


def test_without_room_for_the_speech_model_the_model_tells_the_person_and_deletes_nothing(chat, monkeypatch, tmp_path):
    """A full disk refuses the download before it starts; the result says what's missing and that the person acts
    (Learning review, L3-1): no agent clears files to make room."""
    from row_bot import disk_space, voice as voice_module
    from row_bot.application.attachments import register_attachment
    from row_bot.tools import approval_gate
    from row_bot.tools.sound_tool import _transcribe

    register_attachment(chat, "memo.wav", _wav(1.0))
    monkeypatch.setattr(disk_space, "free_bytes", lambda _path: 300_000_000)

    def install() -> None:
        disk_space.require(tmp_path, 500_000_000)

    monkeypatch.setattr(voice_module, "get_voice_service", lambda: SimpleNamespace(
        whisper_size="small", whisper_model_available=lambda: False, install_whisper_model=install))
    cards: list[dict] = []
    monkeypatch.setattr(approval_gate, "approval_check",
                        lambda payload, **_: cards.append(payload) or (None, "Approval: asked; approved by you"))

    result = _transcribe("memo.wav")

    assert result.startswith("The speech model couldn't be downloaded: Needs 1.6 GB, 300 MB free on ")
    assert result.endswith("Tell the person; they can free up space or choose another models folder in "
                           "Settings › Storage. Don't delete files to make room.")
    assert "Row-Bot's models folder (" in cards[0]["description"], "the card names where it's kept"


def test_transcribing_says_what_it_cannot_read(chat, monkeypatch):
    from row_bot import voice as voice_module
    from row_bot.application.attachments import register_attachment
    from row_bot.tools.sound_tool import _transcribe

    register_attachment(chat, "talk.mp3", b"ID3 synthetic")
    monkeypatch.setattr(voice_module, "get_voice_service", lambda: SimpleNamespace(
        whisper_model_available=lambda: True, transcribe_words=lambda pcm: ([], "")))
    assert _transcribe("talk.mp3") == "Not transcribed: That file has no sound Row-Bot can read."
    assert _transcribe("nothing.mp3").startswith("Not transcribed: Couldn't find nothing.mp3")


def test_voices_made_together_share_one_model_and_never_overlap(monkeypatch, tmp_path, request):
    """30 Oct demo run 3: seven voice files asked for at once traded lines in Kokoro's phonemizer ("number of lines
    in input and output must be equal"), and each loaded its own copy of the model. One worker loads it once."""
    import sys
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    from row_bot import sound, tts
    from tests.helpers.kokoro_worker import in_thread

    loads: list[str] = []
    busy = threading.Lock()

    class Model:
        def __init__(self, *_paths) -> None:
            loads.append("kokoro")

        def create(self, text, **_kw):
            if not busy.acquire(blocking=False):
                raise RuntimeError("number of lines in input and output must be equal")
            try:
                time.sleep(0.01)
                return np.zeros(2400, dtype=np.float32), 24_000
            finally:
                busy.release()

    monkeypatch.setitem(sys.modules, "kokoro_onnx", SimpleNamespace(Kokoro=Model))
    worker = in_thread(monkeypatch, request)
    monkeypatch.setattr(tts.TTSService, "is_installed", lambda self: True)
    monkeypatch.setattr(tts.TTSService, "reload_settings", lambda self: None)

    with ThreadPoolExecutor(7) as pool:
        made = list(pool.map(lambda n: sound.speak(f"Line {n}. And another sentence."), range(14)))

    assert all(speech.seconds > 0 for speech in made)
    assert loads == ["kokoro"] and len(worker.workers) == 1, "one model for every voice file"


@pytest.mark.parametrize(("sound", "heard"), [(True, True), ("silence", False), (False, False)])
def test_a_video_has_sound_only_when_there_is_something_to_hear(tmp_path, sound, heard):
    """A demo cut only from screen recordings had no sound track and went out to X silent, twice (3 Nov). A
    video's sound is read from the file: a voice or tone is heard; a track of silence or none at all is not."""
    pytest.importorskip("av")
    from row_bot.sound import has_sound
    from tests.helpers.media_files import video

    assert has_sound(video(tmp_path / "clip.mp4", sound=sound, codec="mpeg4")) is heard
    (tmp_path / "broken.mp4").write_bytes(b"not a video")
    assert has_sound(tmp_path / "broken.mp4") is None, "unreadable is never called silent"


def test_only_the_part_of_a_clip_a_scene_uses_is_read_for_its_speech(tmp_path):
    """C7: a scene's caption hears only its part of a long clip, not the whole file from the start."""
    pytest.importorskip("av")
    from row_bot.sound import decoded_speech
    from tests.helpers.media_files import video

    clip = video(tmp_path / "talk.mp4", sound=True, codec="mpeg4", seconds=3)
    assert len(decoded_speech(clip)) / 32000 == pytest.approx(3.0, abs=0.1)
    assert len(decoded_speech(clip, 1.0, 2.5)) / 32000 == pytest.approx(1.5, abs=0.05)
