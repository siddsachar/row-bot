"""A chat app's voice note and a file to transcribe are decoded in a process of their own, as Dictate's recordings are.

Real files go through the real decoder: the formats Telegram, WhatsApp, Discord and Slack send, and the files a
person gives to transcribe. A broken or hostile file can at worst stall or crash that process, never Row-Bot, and a
file that names other files or addresses opens none of them.
"""

from __future__ import annotations

from array import array
import io
import math
from pathlib import Path
import time
from types import SimpleNamespace

import av
import pytest

from row_bot import sound
from row_bot.voice import decoding

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

RATE = 16_000


@pytest.fixture(autouse=True)
def no_ffmpeg(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))


def _tone(container: str, codec: str, *, seconds: float = 2.0, rate: int = 48_000) -> bytes:
    """A 440 Hz tone as a chat app sends it."""
    output = io.BytesIO()
    with av.open(output, "w", format=container) as made:
        stream = made.add_stream(codec, rate=rate, layout="mono")
        samples = array("h", (int(12_000 * math.sin(2 * math.pi * 440 * index / rate))
                              for index in range(int(rate * seconds))))
        frame = av.AudioFrame(format="s16", layout="mono", samples=int(rate * seconds))
        frame.planes[0].update(samples.tobytes())
        frame.sample_rate = rate
        resampler = av.AudioResampler(format=stream.format, layout="mono", rate=rate, frame_size=stream.frame_size)
        for piece in [*resampler.resample(frame), *resampler.resample(None)]:
            made.mux(stream.encode(piece))
        made.mux(stream.encode(None))
    return output.getvalue()


def _file(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


@pytest.mark.parametrize(("name", "container", "codec"), [
    ("voice.ogg", "ogg", "libopus"),   # Telegram, WhatsApp and Discord voice notes
    ("clip.m4a", "mp4", "aac"),        # Slack's audio clips, and an iPhone's
    ("song.mp3", "mp3", "libmp3lame"),
    ("memo.flac", "flac", "flac"),
    ("memo.wav", "wav", "pcm_s16le"),
])
def test_each_chat_apps_voice_note_is_decoded_apart(tmp_path, name, container, codec) -> None:
    pcm = sound.decoded_speech(_file(tmp_path, name, _tone(container, codec)))

    assert abs(len(pcm) / 2 / RATE - 2.0) < 0.1


def test_only_the_part_asked_for_is_decoded(tmp_path) -> None:
    pcm = sound.decoded_speech(_file(tmp_path, "talk.ogg", _tone("ogg", "libopus", seconds=3)), 1.0, 2.0)

    assert abs(len(pcm) / 2 / RATE - 1.0) < 0.05


@pytest.mark.parametrize("text", [
    "#EXTM3U\n#EXTINF:2,\n{path}\n",
    "ffconcat version 1.0\nfile '{path}'\n",
    "not a sound at all",
])
def test_a_file_that_names_other_files_or_has_no_sound_is_refused(tmp_path, text) -> None:
    secret = _file(tmp_path, "secret.wav", _tone("wav", "pcm_s16le"))
    hostile = _file(tmp_path, "note.ogg", text.format(path=secret.as_posix()).encode())

    with pytest.raises(sound.SoundError, match="no sound Row-Bot can read"):
        sound.decoded_speech(hostile)


def test_a_decode_that_never_ends_is_stopped(monkeypatch, tmp_path) -> None:
    stuck = _file(tmp_path, "stuck.py", b"import time\ntime.sleep(60)\n")
    monkeypatch.setattr(decoding, "DECODER", stuck)
    monkeypatch.setattr(sound, "DECODE_MIN_SECONDS", 1)

    started = time.monotonic()
    with pytest.raises(sound.SoundError, match="took too long"):
        sound.decoded_speech(_file(tmp_path, "voice.ogg", b"OggS"), 0.0, 1.0)
    assert time.monotonic() - started < 20


def test_a_voice_note_that_crashes_its_decoder_is_only_not_transcribed(monkeypatch, tmp_path) -> None:
    from row_bot.channels import media
    from row_bot.voice import providers

    crashing = _file(tmp_path, "crashing.py", b"import os\nos.abort()\n")
    monkeypatch.setattr(decoding, "DECODER", crashing)
    heard: list[bytes] = []
    speech = SimpleNamespace(provider_id="fake", status=lambda: SimpleNamespace(ready=True),
                             transcribe_bytes=lambda pcm: heard.append(pcm) or "hello")
    monkeypatch.setattr(providers, "speech_to_text_provider", lambda *_args, **_kwargs: speech)

    assert media.transcribe_audio(_tone("ogg", "libopus"), ".ogg") == ""
    assert heard == []

    monkeypatch.setattr(decoding, "DECODER", decoding.Path(decoding.__file__).with_name("audio_decoder.py"))
    assert media.transcribe_audio(_tone("ogg", "libopus"), ".ogg") == "hello"
    assert abs(len(heard[0]) / 2 / RATE - 2.0) < 0.1
