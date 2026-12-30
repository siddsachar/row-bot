"""The downloads Settings starts with one button: how big each is, and how far it is while it runs (N19).

Kept apart from the settings snapshot: an open page of an older version refuses a snapshot with a field it
doesn't know, and this is read once a second while a download runs.
"""
from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_LOCK = threading.Lock()
# The bytes received so far, for the installs running now.
_RUNNING: dict[str, int] = {}


@contextmanager
def running(field: str) -> Iterator[None]:
    """While the install of *field* runs."""
    with _LOCK:
        _RUNNING[field] = 0
    try:
        yield
    finally:
        with _LOCK:
            _RUNNING.pop(field, None)


def received(field: str, done: int) -> None:
    with _LOCK:
        if field in _RUNNING:
            _RUNNING[field] = done


def search_model_download() -> tuple[int, int] | None:
    """The bytes received and the size of the search model's download or repair running now; None when none is."""
    from row_bot.embedding_config import LOCAL_MODELS, get_embedding_config

    with _LOCK:
        done = next((_RUNNING[field] for field in ("local_model.download", "local_model.repair")
                     if field in _RUNNING), None)
    model = LOCAL_MODELS.get(str(get_embedding_config().get("local_model")))
    return None if done is None or model is None else (done, int(model["download_bytes"]))


def _folder_bytes(folder: Path) -> int:
    """ModelScope tells nobody how far it is, but only ever appends to its files, so they say it.

    Each file is asked itself: Windows' folder listing is behind for a file still being written.
    """
    total = 0
    for parent, _folders, names in os.walk(folder):
        for name in names:
            try:
                total += os.stat(os.path.join(parent, name)).st_size
            except OSError:  # Renamed or removed as it was finished.
                continue
    return total


def snapshot() -> dict[str, object]:
    from row_bot import tts, voice
    from row_bot.browser.runtime import browser_download
    from row_bot.computer_use.readiness import selected_asset
    from row_bot.embedding_config import LOCAL_MODELS, get_embedding_config
    from row_bot.voice.local_provider import SENSEVOICE_DOWNLOAD_BYTES, sensevoice_cache_dir
    from row_bot.voice.setup import whisper_size

    size = whisper_size()
    browser = browser_download()
    totals = {
        "tts.install": tts.VOICE_DOWNLOAD_BYTES,
        "sensevoice.install": SENSEVOICE_DOWNLOAD_BYTES,
        "browser.install": browser.size_bytes,
    }
    if size in voice.WHISPER_DOWNLOAD_BYTES:
        totals["whisper.install"] = voice.WHISPER_DOWNLOAD_BYTES[size]
    if asset := selected_asset():
        totals["computer_use.install"] = int(asset["size_bytes"])
    if model := LOCAL_MODELS.get(str(get_embedding_config().get("local_model"))):
        totals["local_model.download"] = totals["local_model.repair"] = model["download_bytes"]
    with _LOCK:
        now = dict(_RUNNING)
    if "sensevoice.install" in now:
        now["sensevoice.install"] = _folder_bytes(sensevoice_cache_dir())
    return {"schema_version": 1, "downloads": [
        {"field": field, "total_bytes": total, "done_bytes": min(now.get(field, 0), total), "running": field in now,
         **({"about": True} if field == "browser.install" and browser.about else {})}
        for field, total in totals.items()
    ]}
