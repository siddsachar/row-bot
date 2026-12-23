"""Kokoro's worker (``row_bot.tts_worker``) on a thread, speaking its real protocol over pipes.

``in_thread(monkeypatch, request)`` gives ``row_bot.tts`` a fresh worker whose processes are threads running the
real ``serve`` loop: by default with the real ``load_model``, so a fake ``kokoro_onnx`` in ``sys.modules``
is what loads. No process starts and no model loads; the worker stops when the test ends.
"""
from __future__ import annotations

from collections.abc import Callable
import itertools
import os
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace
from typing import Any

from row_bot import tts_worker

_PIDS = itertools.count(900_001)


class ThreadWorker:
    """A worker on a thread with ``Popen``'s surface: ``stdin``, ``stdout``, ``pid``, ``poll``, ``wait``, ``kill``."""

    def __init__(self, load: Callable[[], Any]) -> None:
        requests_in, requests_out = os.pipe()
        replies_in, replies_out = os.pipe()
        self.stdin = open(requests_out, "wb", buffering=0)  # noqa: SIM115 - closed by the worker's end
        self.stdout = open(replies_in, "rb", buffering=0)  # noqa: SIM115
        self._requests = open(requests_in, "rb", buffering=0)  # noqa: SIM115
        self._replies = open(replies_out, "wb", buffering=0)  # noqa: SIM115
        self.pid = next(_PIDS)
        self.killed = False
        self._thread = threading.Thread(target=self._run, args=(load,), daemon=True)
        self._thread.start()

    def _run(self, load: Callable[[], Any]) -> None:
        try:
            tts_worker.serve(self._requests, self._replies, load)
        except SystemExit:
            pass  # the fake model ended its "process"
        except (OSError, ValueError):
            pass  # its output was closed under it: a crash
        finally:
            self.crash()
            self._requests.close()

    def crash(self) -> None:
        """The worker's output closes, as when its process dies."""
        try:
            self._replies.close()
        except OSError:
            pass

    def poll(self) -> int | None:
        return None if self._thread.is_alive() else 0

    def wait(self, timeout: float | None = None) -> int:
        self._thread.join(timeout)
        if self._thread.is_alive():
            raise subprocess.TimeoutExpired("kokoro-worker", timeout or 0)
        return 0

    def kill(self) -> None:
        self.killed = True
        self.crash()


class InThreadKokoro:
    def __init__(self, load: Callable[[str, str], Any]) -> None:
        self.load = load
        self.workers: list[ThreadWorker] = []

    def start(self, model: Path, voices: Path) -> ThreadWorker:
        worker = ThreadWorker(lambda: self.load(str(model), str(voices)))
        self.workers.append(worker)
        return worker


class IdleTimer:
    """``KokoroWorker``'s idle timer, moved by the test: ``fire()`` runs every timer armed so far."""

    def __init__(self) -> None:
        self.armed: list[tuple[float, Callable[[], None]]] = []

    def __call__(self, seconds: float, call: Callable[[], None]) -> SimpleNamespace:
        self.armed.append((seconds, call))
        return SimpleNamespace(cancel=lambda: None)  # a cancelled timer firing late must still do no harm

    def fire(self) -> None:
        for _seconds, call in list(self.armed):
            call()


def in_thread(monkeypatch, request, load: Callable[[str, str], Any] = tts_worker.load_model,
              **options: Any) -> InThreadKokoro:
    """``row_bot.tts`` speaks through a fresh worker whose processes are threads (``.workers``, in start order).
    *options* go to ``KokoroWorker`` (``clock``, ``timer``)."""
    from row_bot import tts

    fake = InThreadKokoro(load)
    worker = tts_worker.KokoroWorker(lambda: (tts.model_path(), tts.voices_path()), start=fake.start, **options)
    monkeypatch.setattr(tts, "_WORKER", worker)
    request.addfinalizer(worker.stop)
    return fake
