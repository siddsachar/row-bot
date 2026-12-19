"""The person's appearance (SB2): light or dark, accent, density and transparency.

The server keeps it in one small file in the data folder, so a restart, a new address (a sandbox's port) or another
browser shows the same look. The client keeps a copy only to paint the first screen before it signs in. A new sandbox
starts with its Row-Bot's appearance.
"""

from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from typing import Any

from row_bot import file_replace

logger = logging.getLogger(__name__)

FILE = "appearance.json"
_CHOICES = {
    "appearance": ("system", "light", "dark"),
    "accent": ("blue", "teal", "violet", "amber"),
    "density": ("comfortable", "compact"),
}


def _path() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir() / FILE


def _clean(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict) or data.get("version") != 1:
        return None
    if any(data.get(name) not in allowed for name, allowed in _CHOICES.items()):
        return None
    return {"version": 1, **{name: data[name] for name in _CHOICES},
            "reduce_transparency": data.get("reduce_transparency") is True}


def load() -> dict[str, Any] | None:
    """The saved appearance, or None while the person hasn't chosen one here."""
    try:
        return _clean(json.loads(_path().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def save(choice: dict[str, Any]) -> dict[str, Any]:
    cleaned = _clean(choice)
    if cleaned is None:
        raise ValueError("Not an appearance Row-Bot knows.")
    path = _path()
    partial = path.with_name(f"{FILE}.{uuid.uuid4().hex[:6]}.part")
    partial.write_text(json.dumps(cleaned), encoding="utf-8", newline="\n")
    file_replace.replace(partial, path)
    from row_bot.application.live_updates import publish

    publish("appearance")  # Every open window shows it, not only the one that chose it.
    return cleaned
