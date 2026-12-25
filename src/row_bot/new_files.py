"""A file under a name nothing else has: two made in the same second never take each other's place."""

from __future__ import annotations

import itertools
import os
from pathlib import Path


def write_new(folder: Path, name: str, data: bytes, *, suffix: str = "", mode: int = 0o666) -> Path:
    """Write *data* to ``<name><suffix>`` in *folder*, or to ``<name>-2<suffix>``, ``-3``… when that is taken.

    The file is created here or not at all (``O_EXCL``), so nothing that exists is ever written over, even by two
    writers at once. *mode* is the new file's permissions, before the umask, on systems that have them.
    """
    for number in itertools.count(1):
        path = folder / (f"{name}{suffix}" if number == 1 else f"{name}-{number}{suffix}")
        try:
            stream = open(path, "xb", opener=lambda file, flags: os.open(file, flags, mode))
        except FileExistsError:
            continue
        try:
            with stream:
                stream.write(data)
        except BaseException:  # Half a copy is no copy: this one is ours to remove.
            path.unlink(missing_ok=True)
            raise
        return path
    raise AssertionError("unreachable")
