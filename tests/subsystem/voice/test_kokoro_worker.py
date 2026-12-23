"""Kokoro loads and speaks in a process of its own (``row_bot.tts_worker``), so its load never stalls the server.

The pull-request tests run the worker's real loop and protocol on a thread with a fake model. The ``platform``
tests start real worker processes (a fake model whose load holds the GIL, ``tests/fixtures/fake_kokoro_worker.py``):
the server's event loop keeps its pace through the load, Stop ends the process, and a worker whose server died
exits on its own.
"""
from __future__ import annotations

import asyncio
import io
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import time
from types import SimpleNamespace
import wave

import numpy as np
import pytest

from row_bot import tts, tts_worker
from row_bot.voice.engine.speech import ProviderSentenceSpeech
from row_bot.voice.provider_base import VoiceProviderError
from row_bot.voice.providers import LocalKokoroOutput
from tests.helpers.kokoro_worker import in_thread

pytestmark = pytest.mark.subsystem

FAKE_WORKER = Path(__file__).parents[2] / "fixtures" / "fake_kokoro_worker.py"


class _Kokoro:
    """A fake model: a short buzz per text; "crash" ends its process the way a native crash would."""

    loads = 0

    def __init__(self, model: str, voices: str) -> None:
        type(self).loads += 1

    def create(self, text, *, voice, speed, lang):
        if text.startswith("crash"):
            raise SystemExit(3)
        return np.full(240, 0.1, dtype=np.float32), 24_000


@pytest.fixture
def kokoro(tmp_path, monkeypatch):
    monkeypatch.setattr(tts, "kokoro_dir", lambda: tmp_path)
    for path in (tts.model_path(), tts.voices_path()):
        path.write_bytes(b"synthetic model")
    monkeypatch.setattr(tts, "_SETTINGS_PATH", tmp_path / "tts_settings.json")
    monkeypatch.setattr(_Kokoro, "loads", 0)
    monkeypatch.setitem(sys.modules, "kokoro_onnx", SimpleNamespace(Kokoro=_Kokoro))


def _frames(audio: bytes) -> int:
    with wave.open(io.BytesIO(audio), "rb") as reader:
        return reader.getnframes()


def test_a_crashed_speech_worker_is_a_plain_voice_error_and_the_next_need_starts_a_fresh_one(kokoro, monkeypatch,
                                                                                              request):
    workers = in_thread(monkeypatch, request)
    voice = LocalKokoroOutput(tts.TTSService())

    assert _frames(voice.synthesize("Hello.").audio) == 240
    with pytest.raises(VoiceProviderError) as closed:
        voice.synthesize("crash now.")
    assert closed.value.code == "speech_engine_closed"

    assert _frames(voice.synthesize("Still here.").audio) == 240
    assert len(workers.workers) == 2 and _Kokoro.loads == 2, "a fresh worker, with its own model"
    assert workers.workers[0].poll() is not None


def test_a_model_that_fails_to_load_is_an_error_and_the_next_request_tries_again(kokoro, monkeypatch, request):
    tries: list[str] = []

    def load(model: str, voices: str):
        tries.append(model)
        if len(tries) == 1:
            raise RuntimeError("a damaged model file")
        return _Kokoro(model, voices)

    workers = in_thread(monkeypatch, request, load)
    service = tts.TTSService()

    with pytest.raises(RuntimeError, match="could not load"):
        service.synthesize_wav_bytes("Hello.")
    assert _frames(service.synthesize_wav_bytes("Hello.")) == 240
    assert len(tries) == 2 and len(workers.workers) == 1, "the same worker, which loads it then"


def test_talks_end_stops_the_worker_and_the_next_talk_starts_another(kokoro, monkeypatch, request):
    workers = in_thread(monkeypatch, request)
    speech = ProviderSentenceSpeech(LocalKokoroOutput(tts.TTSService()))

    speech.warm()
    speech.release()  # Talk ended.

    assert workers.workers[0].poll() is not None, "its input closed, it ended"
    assert speech.synthesize("Hello again.").pcm16
    assert len(workers.workers) == 2


# ── Real processes ───────────────────────────────────────────────────────────

@pytest.fixture
def fake_process(monkeypatch):
    """The worker's command runs the fake model's script."""
    monkeypatch.setattr(tts_worker, "command", lambda model, voices: [sys.executable, str(FAKE_WORKER), str(model),
                                                                        str(voices)])
    monkeypatch.setenv("ROW_BOT_FAKE_KOKORO_LOAD", "2e8")


def _files():
    return Path("model.onnx"), Path("voices.bin")


@pytest.mark.platform
@pytest.mark.slow
def test_a_model_load_that_holds_the_gil_never_stalls_the_servers_event_loop(fake_process):
    worker = tts_worker.KokoroWorker(_files)

    async def measure() -> tuple[float, float, tuple]:
        lag, tick = 0.0, 0.01
        made = asyncio.create_task(asyncio.to_thread(worker.create, "Hello there.", voice="af_heart", speed=1.0,
                                                     lang="en-us"))
        started = time.perf_counter()
        while not made.done():
            before = time.perf_counter()
            await asyncio.sleep(tick)
            lag = max(lag, time.perf_counter() - before - tick)
        return lag, time.perf_counter() - started, await made

    try:
        lag, took, (samples, rate) = asyncio.run(measure())
    finally:
        worker.stop()
    assert rate == 24_000 and len(samples) == 240 * len("Hello there.") and np.abs(samples).max() > 0.1
    assert took > 0.5, "the fake load held the GIL long enough to matter"
    assert lag < 0.25, f"the event loop stalled {lag:.2f} s while Kokoro loaded"


@pytest.mark.platform
@pytest.mark.slow
def test_stop_ends_the_worker_process_and_a_crash_is_a_plain_error(fake_process, monkeypatch):
    monkeypatch.setenv("ROW_BOT_FAKE_KOKORO_LOAD", "1e6")
    worker = tts_worker.KokoroWorker(_files)
    try:
        worker.create("One.", voice="af_heart", speed=1.0, lang="en-us")
        first = worker._process
        with pytest.raises(VoiceProviderError, match="speech_engine_closed"):
            worker.create("crash", voice="af_heart", speed=1.0, lang="en-us")
        assert first.poll() == 3
        worker.create("Two.", voice="af_heart", speed=1.0, lang="en-us")
        second = worker._process
        assert second.pid != first.pid
    finally:
        worker.stop()
    assert second.poll() == 0, "its input closed, it exited by itself"


@pytest.mark.platform
@pytest.mark.slow
def test_a_worker_whose_server_died_exits_on_its_own(tmp_path):
    """The server is killed outright: nothing stops the worker, which reads the end of its closed input and exits."""
    import psutil
    from row_bot import with_code_on_path

    server = tmp_path / "server.py"
    server.write_text(textwrap.dedent(f"""
        import os, sys
        from pathlib import Path
        from row_bot import tts_worker
        tts_worker.command = lambda model, voices: [sys.executable, {str(FAKE_WORKER)!r}, str(model), str(voices)]
        worker = tts_worker.KokoroWorker(lambda: (Path("model.onnx"), Path("voices.bin")))
        worker.create("Hi.", voice="af_heart", speed=1.0, lang="en-us")
        print(worker._process.pid, flush=True)
        os._exit(9)
    """), encoding="utf-8")
    env = with_code_on_path({**os.environ, "ROW_BOT_FAKE_KOKORO_LOAD": "1e6"})
    ran = subprocess.run([sys.executable, str(server)], capture_output=True, text=True, timeout=60, env=env,
                         check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert ran.returncode == 9, ran.stderr
    pid = int(ran.stdout.strip())

    deadline = time.monotonic() + 15
    while psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE:
        assert time.monotonic() < deadline, "the worker outlived its server"
        time.sleep(0.1)
