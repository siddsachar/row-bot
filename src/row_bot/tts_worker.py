"""Kokoro in a process of its own, so loading its model never stalls the server.

ONNX Runtime's Python binding holds the GIL while it builds an ``InferenceSession``: Kokoro's
two-second load, made in a worker thread, stalled the server's event loop for 1.8 s of it, and
5.3 s on a cold Talk with Whisper loading beside it (5.6 S10). So the model loads and speaks here,
in Row-Bot's own Python (``python -m row_bot.tts_worker <model> <voices>``, no console window):
one model, one voice at a time (its phonemizer is not thread-safe), started at the first need.

**Protocol** (private, over the worker's standard input and output): each message is a 4-byte
big-endian length and that many bytes. A request is JSON ``{"text", "voice", "speed", "lang"}``;
the reply is JSON ``{"rate"}`` followed by the samples (32-bit float, little-endian), or JSON
``{"error": "load" | "speak", "detail"}``, after which the worker takes the next request.

**Lifetime.** The server owns it: :data:`IDLE_SECONDS` after its last use, and at the server's own
stop, it is ended by its own process (never a tree). Every use (Talk, Read aloud, a spoken reply on a
chat app, a voice file, narration, the voice test) keeps it for another ten minutes, so the next Talk
starts warm. If the server dies, the worker reads the end of its closed input and exits. A worker that
closes unexpectedly is a plain voice error (:data:`ENGINE_CLOSED`); the next need starts a fresh one.
"""
from __future__ import annotations

import json
import logging
import os
import struct
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

logger = logging.getLogger(__name__)

ENGINE_CLOSED = "speech_engine_closed"
STOP_SECONDS = 5.0
IDLE_SECONDS = 600.0  # unused this long, the worker ends and gives its memory back
_HEADER = struct.Struct(">I")
_MAX_FRAME = 1 << 30  # a sanity bound on a length read from the pipe; 20,000 characters of speech is ~0.2 GB


# ── Framing (both ends) ──────────────────────────────────────────────────────

def write_frame(stream: BinaryIO, payload: bytes) -> None:
    stream.write(_HEADER.pack(len(payload)) + payload)
    stream.flush()


def _read_exactly(stream: BinaryIO, size: int) -> bytes:
    parts: list[bytes] = []
    while size:
        part = stream.read(size)
        if not part:
            raise EOFError
        parts.append(part)
        size -= len(part)
    return b"".join(parts)


def read_frame(stream: BinaryIO) -> bytes:
    (size,) = _HEADER.unpack(_read_exactly(stream, _HEADER.size))
    if size > _MAX_FRAME:
        raise ValueError("frame too large")
    return _read_exactly(stream, size)


# ── The worker ───────────────────────────────────────────────────────────────

def load_model(model: str, voices: str) -> Any:
    from row_bot import onnxruntime_telemetry

    onnxruntime_telemetry.switch_off()  # before Kokoro opens its ONNX Runtime session
    from kokoro_onnx import Kokoro

    return Kokoro(model, voices)


def serve(requests: BinaryIO, replies: BinaryIO, load: Callable[[], Any]) -> None:
    """Answer requests until the input ends. The model loads at the first request; a load that
    failed is tried again at the next."""
    import numpy as np

    model = None
    while True:
        try:
            request = json.loads(read_frame(requests))
        except EOFError:
            return
        try:
            if model is None:
                stage = "load"
                model = load()
            stage = "speak"
            samples, rate = model.create(request["text"], voice=request["voice"], speed=request["speed"],
                                         lang=request["lang"])
            audio = np.asarray(samples, dtype="<f4").tobytes()
        except Exception:
            write_frame(replies, json.dumps({"error": stage, "detail": traceback.format_exc()}).encode())
            continue
        write_frame(replies, json.dumps({"rate": int(rate)}).encode())
        write_frame(replies, audio)


def main(load: Callable[[str, str], Any] = load_model) -> None:
    model, voices = sys.argv[1], sys.argv[2]
    replies = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    # A library's stray print (or espeak's) goes to standard error, never into the replies.
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    serve(sys.stdin.buffer, replies, lambda: load(model, voices))


# ── The server's end ─────────────────────────────────────────────────────────

def command(model: Path, voices: Path) -> list[str]:
    return [sys.executable, "-m", "row_bot.tts_worker", str(model), str(voices)]


def spawn(model: Path, voices: Path) -> subprocess.Popen:
    """The worker, started the way Row-Bot starts its own helpers: this Python, no console window."""
    from row_bot import with_code_on_path

    return subprocess.Popen(  # noqa: S603 - this interpreter, a fixed module, no shell
        command(model, voices), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        bufsize=0, env=with_code_on_path(dict(os.environ)),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _end(process: Any) -> None:
    """Close its input (it exits once a request in hand is answered); kill it, by its own process, if it doesn't."""
    try:
        process.stdin.close()
    except OSError:
        pass
    try:
        process.wait(STOP_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(STOP_SECONDS)
    try:
        process.stdout.close()
    except OSError:
        pass


def _timer(seconds: float, call: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(seconds, call)
    timer.daemon = True
    timer.start()
    return timer


class KokoroWorker:
    """The server's end of the worker: ``create`` has Kokoro's own signature, one request at a time."""

    def __init__(self, files: Callable[[], tuple[Path, Path]],
                 start: Callable[[Path, Path], Any] = spawn, *,
                 clock: Callable[[], float] = time.monotonic,
                 timer: Callable[[float, Callable[[], None]], Any] = _timer) -> None:
        self._files = files
        self._start = start
        self._clock = clock
        self._timer = timer
        self._lock = threading.Lock()  # one request at a time: one model, one voice at a time
        self._state = threading.Lock()
        self._process: Any = None
        self._loaded = False
        self._used = 0.0
        self._idle: Any = None  # the armed idle timer

    def _running(self) -> Any:
        with self._state:
            process = self._process
            if process is not None and process.poll() is None:
                return process
            self._process, self._loaded = None, False
        if process is not None:
            logger.warning("The Kokoro speech worker had closed (pid %s, exit %s)", process.pid, process.poll())
            _end(process)
        process = self._start(*self._files())
        logger.info("Loading Kokoro TTS model in its own process (pid %s)", process.pid)
        with self._state:
            self._process = process
        return process

    def create(self, text: str, *, voice: str, speed: float, lang: str) -> tuple[Any, int]:
        request = json.dumps({"text": text, "voice": voice, "speed": speed, "lang": lang}).encode()
        with self._lock:
            try:
                return self._create(request)
            finally:
                self._rest()

    def _create(self, request: bytes) -> tuple[Any, int]:
        import numpy as np

        process = None
        try:
            process = self._running()
            write_frame(process.stdin, request)
            reply = json.loads(read_frame(process.stdout))
            audio = b"" if "error" in reply else read_frame(process.stdout)
        except (OSError, EOFError, ValueError):
            if process is None:
                logger.warning("The Kokoro speech worker could not start", exc_info=True)
            else:
                with self._state:
                    if self._process is process:
                        self._process, self._loaded = None, False
                logger.warning("The Kokoro speech worker closed (pid %s)", process.pid)
                _end(process)
            from row_bot.voice.provider_base import VoiceProviderError

            raise VoiceProviderError(ENGINE_CLOSED) from None
        if reply.get("error") == "load":
            logger.warning("Failed to load Kokoro TTS model:\n%s", reply.get("detail", ""))
            raise RuntimeError("Kokoro's model could not load")
        if "error" in reply:
            logger.debug("Kokoro could not speak a text:\n%s", reply.get("detail", ""))
            raise RuntimeError("Kokoro could not speak this text")
        if not self._loaded:
            self._loaded = True
            logger.info("Kokoro TTS model loaded successfully")
        return np.frombuffer(audio, dtype="<f4"), int(reply["rate"])

    def _rest(self) -> None:
        """A use just ended: the worker ends :data:`IDLE_SECONDS` from now unless it is used again."""
        self._used = self._clock()
        if self._idle is not None:
            self._idle.cancel()
        self._idle = self._timer(IDLE_SECONDS, self._idle_end) if self._process is not None else None

    def _idle_end(self) -> None:
        if not self._lock.acquire(blocking=False):
            return  # in use: that use arms the timer again when it ends
        try:
            if self._clock() - self._used < IDLE_SECONDS:
                return
            with self._state:
                process, self._process, self._loaded = self._process, None, False
        finally:
            self._lock.release()
        if process is not None:
            _end(process)
            logger.info("Kokoro speech worker stopped after %d idle minutes (pid %s)", IDLE_SECONDS // 60,
                        process.pid)

    def stop(self) -> None:
        """End the worker, if one runs (the server stops); the next need starts a fresh one."""
        with self._state:
            process, self._process, self._loaded = self._process, None, False
            idle, self._idle = self._idle, None
        if idle is not None:
            idle.cancel()
        if process is not None:
            _end(process)
            logger.info("Kokoro speech worker stopped (pid %s)", process.pid)


if __name__ == "__main__":
    main()
