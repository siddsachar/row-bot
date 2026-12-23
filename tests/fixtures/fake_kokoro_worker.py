"""A stand-in for Kokoro's worker process: the real ``tts_worker.main`` with a fake model.

Its load holds the GIL the way ONNX Runtime's session build does (one long C call), for about
``ROW_BOT_FAKE_KOKORO_LOAD`` integers summed (default 2e8, a second or two); it speaks a 440 Hz
tone as long as its text. No model file is read.
"""
from __future__ import annotations

import math
import os

from row_bot import tts_worker


class _Tone:
    def create(self, text: str, *, voice: str, speed: float, lang: str):
        import numpy as np

        if text == "crash":
            os._exit(3)
        samples = np.arange(240 * len(text), dtype=np.float32)
        return 0.2 * np.sin(2 * math.pi * 440 * samples / 24_000), 24_000


def _load(model: str, voices: str) -> _Tone:
    sum(range(int(float(os.environ.get("ROW_BOT_FAKE_KOKORO_LOAD", "2e8")))))  # holds the GIL throughout
    return _Tone()


if __name__ == "__main__":
    tts_worker.main(load=_load)
