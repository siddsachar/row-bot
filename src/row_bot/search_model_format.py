"""Has a local search model compute in float32 where the format its weights are saved in is slow.

mxbai is saved in fp16 and Qwen3 in bf16, half of float32's size. PyTorch multiplies those quickly only with its oneDNN
library and a processor that has the instructions for them. Without either it falls back to a plain loop: reading a
document took many times as long on most computers, and on every Mac (U169).

The weights stay as they are saved, so nothing more is kept in memory. Each layer makes a float32 copy of its own when
it computes, and the copy is gone when it is done. Nothing is remembered between two layers, so a look-up that runs
between them (``_let_lookups_in``) never meets a half-changed model. The vectors are exactly those of the whole model in
float32, and so close to the saved format's that no index has to be made again.
"""

from __future__ import annotations

import functools
import logging
from typing import Any

logger = logging.getLogger(__name__)

# What a processor needs for each format, by the names of ``torch.cpu.get_capabilities``. Each was measured: what isn't
# here, such as fp16 on Arm, was slower than float32 or wasn't measured.
_QUICK_WITH = {"float16": ("avx512_fp16",), "bfloat16": ("avx512_bf16", "bf16")}

# Parts of a model that come out in float32 by themselves when they are given it.
_FOLLOWS = ("Qwen3RMSNorm",)


def _table(part: Any, *args: Any) -> Any:
    return type(part).forward(part, *args).float()  # Only the words looked up, not the whole table.


def _linear(part: Any, given: Any) -> Any:
    from torch.nn import functional

    return functional.linear(given.float(), part.weight.float(), _wide(part.bias))


def _norm(part: Any, given: Any) -> Any:
    from torch.nn import functional

    return functional.layer_norm(given.float(), part.normalized_shape, _wide(part.weight), _wide(part.bias), part.eps)


def _wide(value: Any) -> Any:
    return None if value is None else value.float()


def _is_quick(saved: set[str]) -> bool:
    import torch

    able = torch.cpu.get_capabilities()
    return torch.backends.mkldnn.is_available() and all(
        any(able.get(name) for name in _QUICK_WITH[one]) for one in saved)


def compute_quickly(model: Any, name: str) -> None:
    """Decide once, as *model* loads, and say in the log what it computes in."""
    import torch

    halves: dict[Any, set[str]] = {}
    for part in model.modules():
        own = {str(value.dtype).removeprefix("torch.")
               for value in (*part.parameters(recurse=False), *part.buffers(recurse=False))}
        if own := own & _QUICK_WITH.keys():
            halves[part] = own
    if not halves:
        return
    saved = set().union(*halves.values())
    ways = {torch.nn.Embedding: _table, torch.nn.Linear: _linear, torch.nn.LayerNorm: _norm}
    unknown = sorted({type(part).__name__ for part in halves if type(part) not in ways} - set(_FOLLOWS))
    if _is_quick(saved) or unknown:
        logger.info("Search model %s computes in %s, as it is saved%s", name, "/".join(sorted(saved)),
                    f": no float32 for {', '.join(unknown)}" if unknown else "")
        return
    for part in halves:
        if type(part) in ways:
            part.forward = functools.partial(ways[type(part)], part)
    logger.info("Search model %s computes in float32: %s, as it is saved, is slow on this computer", name,
                "/".join(sorted(saved)))
