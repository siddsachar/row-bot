"""Put a finished file or folder in its place, waiting out a moment's hold on Windows.

A virus scanner or the search indexer often opens a file that was just written, and Windows refuses to move or
replace it until they let go (WinError 5 or 32). Nothing was moved then, so trying again is the same move.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable

StrPath = str | os.PathLike[str]
_PAUSES = (0.05, 0.1, 0.15, 0.2)  # Half a second in all.


def replace(source: StrPath, target: StrPath) -> None:
    """``os.replace``, tried again while another program holds one of the files."""
    _again(os.replace, source, target)


def rename(source: StrPath, target: StrPath) -> None:
    """``os.rename``, tried again while another program holds a file in the folder."""
    _again(os.rename, source, target)


def _again(move: Callable[[StrPath, StrPath], None], source: StrPath, target: StrPath) -> None:
    for pause in _PAUSES:
        try:
            return move(source, target)
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32):  # Only Windows errors have one.
                raise
        time.sleep(pause)
    move(source, target)
