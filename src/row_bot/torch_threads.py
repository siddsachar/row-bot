"""Starts PyTorch's threads before PyTorch is imported, so that Row-Bot does not stand still meanwhile.

On Windows PyTorch comes with Intel's OpenMP library, which visits every processor core as it starts and waits
for each one that is busy: seconds on a computer at work. ``import torch`` does that while it holds Python's
lock, and the whole app stops. Called from here the same start leaves the lock free.
"""

from __future__ import annotations

import ctypes
import importlib.util
import pathlib
import sys


def start() -> None:
    """Call right before an import that brings PyTorch in. It does nothing where PyTorch has no such library."""
    if sys.platform != "win32" or "torch" in sys.modules:
        return
    torch = importlib.util.find_spec("torch")
    if torch is None or not torch.submodule_search_locations:
        return
    library = pathlib.Path(torch.submodule_search_locations[0]) / "lib" / "libiomp5md.dll"
    if library.is_file():
        ctypes.CDLL(str(library)).omp_in_parallel()  # Any first call starts it.
