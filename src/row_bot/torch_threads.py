"""What PyTorch needs before it is imported: its threads started, and a limit where a computer promises too much.

The threads, so that Row-Bot does not stand still meanwhile.

On Windows PyTorch comes with Intel's OpenMP library, which visits every processor core as it starts and waits
for each one that is busy: seconds on a computer at work. ``import torch`` does that while it holds Python's
lock, and the whole app stops. Called from here the same start leaves the lock free.

The limit, so that Row-Bot does not end. Some rented Windows computers (Azure, with an Intel Xeon 8573C) report
Intel's matrix unit, AMX, with no room to work in, and refuse its instructions. PyTorch's oneDNN library believes
them, and a search model that computes in bf16 ended the whole app there
(https://github.com/actions/runner-images/issues/14483).
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import pathlib
import sys

_AMX = 1 << 18  # Windows' and the processor's bit for AMX's tiles.
_LIMITS = ("ONEDNN_MAX_CPU_ISA", "DNNL_MAX_CPU_ISA")  # oneDNN reads both, once, as it first computes.


def _enabled_processor_state() -> int:
    """What Windows has switched on in the processor, as bits."""
    ask = ctypes.WinDLL("kernel32").GetEnabledXStateFeatures
    ask.argtypes, ask.restype = (), ctypes.c_uint64
    return ask()


def _compute_without_amx() -> None:
    """Everything the processor has but AMX, unless the person set a limit. Only where Windows reports AMX: elsewhere
    a limit would take away what newer home processors compute these models with."""
    if not any(os.environ.get(name) for name in _LIMITS) and _enabled_processor_state() & _AMX:
        os.environ[_LIMITS[0]] = "AVX512_CORE_FP16"


def start() -> None:
    """Call right before an import that brings PyTorch in, everywhere: the first to compute settles the limit."""
    if sys.platform != "win32":
        return
    _compute_without_amx()
    if "torch" in sys.modules:
        return
    torch = importlib.util.find_spec("torch")
    if torch is None or not torch.submodule_search_locations:
        return
    library = pathlib.Path(torch.submodule_search_locations[0]) / "lib" / "libiomp5md.dll"
    if library.is_file():
        ctypes.CDLL(str(library)).omp_in_parallel()  # Any first call starts it.
