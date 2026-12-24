"""Downloads from Hugging Face: how far they are, and their logs kept in Row-Bot's data folder."""
from __future__ import annotations

import os
import sys
from collections.abc import Callable
from typing import Any


def keep_logs_in_data_folder() -> None:
    """Call it before ``huggingface_hub`` downloads. Its transfer library keeps logs and working files, never models,
    in ``~/.cache/huggingface/xet``: removing Row-Bot's data would leave them. A folder the person set is kept."""
    if not (os.environ.get("HF_XET_CACHE") or os.environ.get("HF_HOME")):
        from row_bot.data_paths import get_row_bot_data_dir

        os.environ["HF_XET_CACHE"] = str(get_row_bot_data_dir() / "cache" / "xet")


def no_hub_telemetry() -> None:
    """Call it before ``huggingface_hub`` sends anything. Left alone, 1.27 and later add the torch version and any AI
    coding agent they detect to their User-Agent, and fetch that list of agents from huggingface.co once a day, into
    ``~/.cache/huggingface``. ``hf_xet`` 1.8, which moves the files, also reports each transfer (its size, speed and
    outcome, the system and its processor count). Row-Bot turns all of it off: a download asks for the model's files
    and nothing else. The package sets the switch at process start (``row_bot/__init__.py``); this is the backstop, for
    an environment changed since and for a hub loaded before Row-Bot, which read the switch when it was imported."""
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    constants = sys.modules.get("huggingface_hub.constants")
    if constants is not None:
        constants.HF_HUB_DISABLE_TELEMETRY = True


def download(*, progress: Callable[[int], None] | None = None, **request: Any) -> str:
    """``huggingface_hub.snapshot_download``; *progress* is told the bytes so far."""
    keep_logs_in_data_folder()
    no_hub_telemetry()
    from huggingface_hub import snapshot_download
    from tqdm import tqdm

    class Received(tqdm):
        """Hugging Face's progress bar, drawn nowhere: the bytes it counts go to *progress*."""

        most = 0  # It keeps one bar for the bytes it received and one for the bytes it wrote.

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **{**kwargs, "disable": True})
            self._bytes = kwargs.get("unit") == "B"

        def update(self, n: float | None = 1) -> None:
            self.n += n or 0
            if self._bytes and progress is not None and self.n > Received.most:
                Received.most = int(self.n)
                progress(Received.most)

    return snapshot_download(tqdm_class=Received, **request)
