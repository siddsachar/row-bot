"""Put a finished file or folder in its place, or delete it, waiting out a moment's hold on Windows.

A virus scanner or the search indexer often opens a file that was just written, and Windows refuses to move or
replace it until they let go (WinError 5 or 32). Nothing was moved then, so trying again is the same move.
``os.link`` needs none of this: a file open elsewhere can still be linked.
"""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Callable

StrPath = str | os.PathLike[str]
_PAUSES = (0.05, 0.1, 0.15, 0.2)  # Half a second in all.
_HELD = (5, 32)


def replace(source: StrPath, target: StrPath) -> None:
    """``os.replace``, tried again while another program holds one of the files."""
    _again(os.replace, source, target)


def rename(source: StrPath, target: StrPath) -> None:
    """``os.rename``, tried again while another program holds a file in the folder."""
    _again(os.rename, source, target)


def unlink(path: StrPath) -> None:
    """``os.unlink``, tried again while another program holds the file."""
    _again(os.unlink, path)


def remove_tree(path: StrPath) -> None:
    """``shutil.rmtree``, tried again while another program holds a file in the folder: what is left goes then."""
    _again(shutil.rmtree, path, held=(*_HELD, 145))  # A file on its way out still counts as in its folder.


def _again(act: Callable[..., None], *paths: StrPath, held: tuple[int, ...] = _HELD) -> None:
    for pause in _PAUSES:
        try:
            return act(*paths)
        except OSError as exc:
            if getattr(exc, "winerror", None) not in held:  # Only Windows errors have one.
                raise
        time.sleep(pause)
    act(*paths)
