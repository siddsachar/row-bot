"""What the browser records is decoded by Row-Bot itself, with no ffmpeg on the computer (5.5.2 T30).

Real recordings go through the real decoder: Chrome and Edge's WebM, Safari and the iPhone's MP4, Firefox's Ogg.
The decoder is a process of its own, so a broken or hostile recording can't hang or crash Row-Bot, and nothing
named inside one is ever opened.
"""

from __future__ import annotations

from array import array
import io
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import av
import pytest

from row_bot.voice import SAMPLE_RATE, browser_local
from row_bot.voice.browser_local import BrowserLocalVoiceService, BrowserVoiceError

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture(autouse=True)
def no_ffmpeg(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))


def _service() -> BrowserLocalVoiceService:
    return BrowserLocalVoiceService(voice_service=SimpleNamespace(), tts_service=SimpleNamespace())


def _recording(container: str, codec: str, *, seconds: float = 2.0, layout: str = "mono",
               options: dict[str, str] | None = None) -> bytes:
    """A 440 Hz tone as a browser records it."""
    rate = 48_000
    output = io.BytesIO()
    with av.open(output, "w", format=container, options=options or {}) as made:
        stream = made.add_stream(codec, rate=rate, layout=layout)
        samples = array("h", (int(12_000 * math.sin(2 * math.pi * 440 * index / rate))
                              for index in range(int(rate * seconds)) for _ in range(stream.layout.nb_channels)))
        frame = av.AudioFrame(format="s16", layout=layout, samples=int(rate * seconds))
        frame.planes[0].update(samples.tobytes())
        frame.sample_rate = rate
        resampler = av.AudioResampler(format=stream.format, layout=layout, rate=rate, frame_size=stream.frame_size)
        for piece in [*resampler.resample(frame), *resampler.resample(None)]:
            made.mux(stream.encode(piece))
        made.mux(stream.encode(None))
    return output.getvalue()


def _crossings(pcm: bytes) -> int:
    values = array("h", pcm)
    return sum(1 for before, after in zip(values, values[1:]) if before < 0 <= after)


# Safari writes fragmented MP4; a plain one has its index at the end.
FRAGMENTED = {"movflags": "frag_keyframe+empty_moov+default_base_moof"}


@pytest.mark.parametrize(("container", "codec", "layout", "options"), [
    ("webm", "libopus", "stereo", None),
    ("mp4", "aac", "mono", FRAGMENTED),
    ("mp4", "aac", "mono", None),
    ("ogg", "libopus", "mono", None),
    ("wav", "pcm_s16le", "stereo", None),
    ("mp3", "libmp3lame", "mono", None),
], ids=("chrome-webm", "safari-mp4", "plain-mp4", "firefox-ogg", "wav", "mp3"))
def test_each_browsers_recording_is_decoded_without_ffmpeg(container, codec, layout, options) -> None:
    pcm = _service()._decode(_recording(container, codec, layout=layout, options=options))

    # Two seconds of the same tone, as 16 kHz mono 16-bit samples.
    assert len(pcm) / (SAMPLE_RATE * 2) == pytest.approx(2.0, abs=0.12)
    assert _crossings(pcm) == pytest.approx(880, abs=40)


def test_only_the_longest_allowed_recording_is_decoded() -> None:
    pcm = _service()._decode(_recording("webm", "libopus", seconds=3), max_seconds=1)
    assert len(pcm) == SAMPLE_RATE * 2


def test_a_recording_cut_off_midway_keeps_what_was_said() -> None:
    whole = _recording("webm", "libopus", seconds=4)
    pcm = _service()._decode(whole[: len(whole) // 2])
    assert 1.0 < len(pcm) / (SAMPLE_RATE * 2) < 3.0


@pytest.mark.parametrize("audio", [b"not audio at all" * 64, b"\x1aE\xdf\xa3" + b"\xff" * 4_096, b"RIFF", b"OggS" * 999],
                         ids=("text", "broken-webm", "cut-header", "broken-ogg"))
def test_a_broken_recording_is_refused(audio: bytes) -> None:
    with pytest.raises(BrowserVoiceError) as refused:
        _service()._decode(audio)
    assert refused.value.code == "malformed_audio"


def test_a_recording_that_names_files_or_addresses_opens_none_of_them(tmp_path) -> None:
    secret = tmp_path / "secret.wav"
    secret.write_bytes(_recording("wav", "pcm_s16le"))
    asked: list[str] = []

    class Listener(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the library's name
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(secret.read_bytes())

        def log_message(self, *_args) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Listener) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}/secret.wav"
        path = secret.as_posix()
        hostile = [
            f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\n{address}\n#EXT-X-ENDLIST\n",
            f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\nfile:///{path}\n#EXT-X-ENDLIST\n",
            f"ffconcat version 1.0\nfile '{path}'\n",
            f"v=0\no=- 0 0 IN IP4 127.0.0.1\ns=x\nc=IN IP4 127.0.0.1\nt=0 0\nm=audio {server.server_port} RTP/AVP 0\n",
        ]
        for text in hostile:
            with pytest.raises(BrowserVoiceError) as refused:
                _service()._decode(text.encode())
            assert refused.value.code == "malformed_audio"
        server.shutdown()
    assert asked == []


def test_a_decode_that_never_ends_is_stopped(monkeypatch, tmp_path) -> None:
    stuck = tmp_path / "stuck.py"
    stuck.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    monkeypatch.setattr(browser_local, "DECODER", stuck)
    monkeypatch.setattr(browser_local, "DECODE_TIMEOUT_SECONDS", 1)

    started = time.monotonic()
    with pytest.raises(BrowserVoiceError) as refused:
        _service()._decode(b"audio")

    assert refused.value.code == "audio_decode_timeout" and refused.value.status_code == 408
    assert time.monotonic() - started < 20


def test_a_decoder_that_crashes_only_refuses_the_recording(monkeypatch, tmp_path) -> None:
    crashing = tmp_path / "crashing.py"
    crashing.write_text("import os\nos.abort()\n", encoding="utf-8")
    monkeypatch.setattr(browser_local, "DECODER", crashing)

    with pytest.raises(BrowserVoiceError) as refused:
        _service()._decode(b"audio")
    assert refused.value.code == "malformed_audio"
