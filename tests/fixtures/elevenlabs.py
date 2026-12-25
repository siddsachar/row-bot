"""A stand-in for ElevenLabs' text to speech on loopback: what it was sent, and what it answers."""
from __future__ import annotations

from collections.abc import Iterator
import contextlib
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from typing import Any

KEY = "xi-synthetic-key-0001"
RATE = 24_000


@dataclass
class FakeElevenLabs:
    url: str = ""
    # Each request to speak: its voice, words, model, speed and key, in order.
    asked: list[dict[str, Any]] = field(default_factory=list)
    # The next answers, one each: (status, its error code), or "cut" for a sound that stops half way. Then it speaks.
    answers: list[Any] = field(default_factory=list)
    # Clear it, and what is asked next is answered only once it's set again: a line being said meanwhile.
    speaking: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self.speaking.set()

    @property
    def words(self) -> list[str]:
        return [request["text"] for request in self.asked]


GEORGE = "JBFqnCBsd6RMkjVDRZzb"


@contextlib.contextmanager
def chosen(monkeypatch: Any) -> Iterator[FakeElevenLabs]:
    """The person chose ElevenLabs' George in Settings › Voice, with their key saved; the stand-in answers."""
    from row_bot.voice import cloud_tts, runtime

    monkeypatch.setattr(runtime, "load_voice_runtime_settings", lambda: runtime.VoiceRuntimeSettings(
        speech_output_provider="elevenlabs", cloud_voices={"elevenlabs": GEORGE}))
    save_key(monkeypatch, KEY)
    with running() as fake:
        monkeypatch.setattr(cloud_tts, "ELEVENLABS_API", fake.url)
        yield fake


def save_key(monkeypatch: Any, key: str) -> None:
    from row_bot.voice import cloud_speech, cloud_tts

    made = cloud_tts.CloudSpeechOutput.__init__
    monkeypatch.setattr(cloud_speech, "api_key", lambda _option: key)
    monkeypatch.setattr(made, "__kwdefaults__", {**made.__kwdefaults__, "key": lambda _option: key})


def seconds_of(text: str) -> float:
    """How long the stand-in takes to say *text*: a tenth of a second a word."""
    return len(text.split()) / 10


@contextlib.contextmanager
def running() -> Iterator[FakeElevenLabs]:
    fake = FakeElevenLabs()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fake.asked.append({"voice": self.path.split("/text-to-speech/")[1].split("/")[0], "text": body["text"],
                               "model": body["model_id"], "speed": (body.get("voice_settings") or {}).get("speed", 1),
                               "key": self.headers.get("xi-api-key")})
            answer = fake.answers.pop(0) if fake.answers else None
            fake.speaking.wait(20)
            if isinstance(answer, tuple):
                error = json.dumps({"detail": {"code": answer[1], "message": f"no: {body['text']}"}}).encode()
                self.send_response(answer[0])
                self.send_header("Content-Length", str(len(error)))
                self.end_headers()
                self.wfile.write(error)
                return
            sound = b"\x00\x10" * int(RATE * seconds_of(body["text"]))
            self.send_response(200)
            self.send_header("Content-Length", str(len(sound)))
            self.end_headers()
            self.wfile.write(sound[:len(sound) // 4 * 2] if answer == "cut" else sound)

        def log_message(self, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fake.url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        yield fake
    finally:
        fake.speaking.set()
        server.shutdown()
        server.server_close()
        thread.join(5)
