"""Row-Bot's own local models on the graphics card: which ones this process used, and giving the card back.

Ollama is shared: LM Studio, the person's own Ollama app or another Row-Bot profile may hold models in it, so
only a model this process asked Ollama for is ever unloaded, and only while Ollama has it loaded (unloading a
model that isn't loaded would load it first). Row-Bot's own llama.cpp server (Run on this computer) belongs to
this process, so it is stopped as a whole.

Nothing is released on a runtime while something is answered there: a request in flight, or a chat turn whose
model runs on it; and nothing at all while Learning trains or checks a version on the card (its lease's
``training_holds`` and ``evaluation_holds``, read through ``sys.modules`` so they cost nothing while Learning never
loaded). A release is short (a few seconds at most) and never raises.

- :func:`release_idle_models` gives the card back on both runtimes; Learning calls it when the person asks it to
  train now.
- :func:`before_turn` runs as a chat turn starts: a turn on one local runtime releases Row-Bot's own model on
  the other, so the two don't share the card (G15: 31 GB held and a 70 s first reply).
- :func:`answering` marks an Ollama request in flight (the chat transport and vision use it).
"""

from __future__ import annotations

import logging
import sys
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager

logger = logging.getLogger(__name__)

OLLAMA = "ollama"
LLAMACPP = "llamacpp"
_UNLOAD_SECONDS = 4.0

_lock = threading.Lock()
_used: dict[str, set[str]] = {OLLAMA: set(), LLAMACPP: set()}
_in_flight: Counter[str] = Counter()


def _name(model: str) -> str:
    text = str(model or "").strip()
    return text if ":" in text else f"{text}:latest" if text else ""


def note_used(runtime: str, model: str) -> None:
    """This process asked ``runtime`` for ``model``."""

    name = _name(model) if runtime == OLLAMA else str(model or "").strip()
    if name:
        with _lock:
            _used.setdefault(runtime, set()).add(name)


@contextmanager
def answering(runtime: str, model: str) -> Iterator[None]:
    """A request to ``model`` on ``runtime`` is in flight while this is open."""

    note_used(runtime, model)
    with _lock:
        _in_flight[runtime] += 1
    try:
        yield
    finally:
        with _lock:
            _in_flight[runtime] -= 1


def runtime_of(model_ref: str) -> tuple[str, str] | None:
    """``(runtime, model)`` for a model on a local runtime, else None (a cloud model, or none)."""

    from row_bot.local_runtime import is_local_runtime_provider
    from row_bot.providers.selection import parse_model_ref

    parsed = parse_model_ref(str(model_ref or ""))
    if parsed is None:
        return None
    if parsed[0] == OLLAMA:
        return OLLAMA, parsed[1]
    return (LLAMACPP, parsed[1]) if is_local_runtime_provider(parsed[0]) else None


def _turn_runtimes() -> set[str]:
    """The local runtimes a running chat turn uses (a turn without its own model uses the default)."""

    executions = sys.modules.get("row_bot.runtime.executions")
    if executions is None:
        return set()
    from row_bot.models import get_current_model

    found = set()
    for handle in executions.generation_registry.active():
        local = runtime_of(handle.model_ref or get_current_model())
        if local is not None:
            found.add(local[0])
    return found


def _busy(runtime: str, turns: set[str]) -> bool:
    with _lock:
        if _in_flight[runtime] > 0:
            return True
    return runtime in turns


def _release_ollama() -> list[tuple[str, str]]:
    from row_bot.models import _ollama_http_json

    with _lock:
        own = set(_used[OLLAMA])
    if not own:
        return []
    listed = _ollama_http_json("/api/ps", timeout=2.0)
    loaded = {str(item.get("name") or item.get("model") or "") for item in (listed or {}).get("models", [])
              if isinstance(item, dict)}
    released = []
    for name in sorted(own & {_name(item) for item in loaded if item}):
        _ollama_http_json("/api/generate", {"model": name, "keep_alive": 0}, timeout=_UNLOAD_SECONDS)
        released.append((OLLAMA, name))
    return released


def _release_llamacpp() -> list[tuple[str, str]]:
    from row_bot.local_runtime import server

    released = []
    for found in server.loaded():
        if found.state not in {"starting", "running"}:
            continue
        if found.release_gpu():
            with _lock:
                models = sorted(_used[LLAMACPP]) or [""]
            released += [(LLAMACPP, model) for model in models]
    return released


def _learning_holds() -> bool:
    """Whether Learning is training, or checking or comparing a version, on the card now."""

    lease = sys.modules.get("row_bot.learning.lease")
    return any(bool(hold()) for name in ("training_holds", "evaluation_holds")
               if (hold := getattr(lease, name, None)) is not None)


def _release(runtimes: set[str]) -> list[tuple[str, str]]:
    if _learning_holds():
        return []  # Learning has the card and gives it back itself.
    try:
        turns = _turn_runtimes()
    except Exception:  # noqa: BLE001
        logger.warning("Row-Bot couldn't tell which chats are running, so it kept its local models", exc_info=True)
        return []
    released: list[tuple[str, str]] = []
    for runtime, release in ((OLLAMA, _release_ollama), (LLAMACPP, _release_llamacpp)):
        if runtime not in runtimes or _busy(runtime, turns):
            continue
        try:
            released += release()
        except Exception:  # noqa: BLE001
            logger.warning("Row-Bot couldn't give back the graphics card on %s", runtime, exc_info=True)
    if released:
        logger.info("Row-Bot released its own local models: %s", ", ".join(f"{r} {m}".strip() for r, m in released))
    return released


def release_idle_models() -> list[tuple[str, str]]:
    """Release Row-Bot's own local models on every runtime where nothing is being answered; returns
    ``(runtime, model)`` for each one released ("" for a llama.cpp server whose model this process didn't name)."""

    return _release({OLLAMA, LLAMACPP})


def before_turn(model_ref: str) -> list[tuple[str, str]]:
    """A chat turn starts on ``model_ref``: on a local runtime, Row-Bot's own model on the other one goes."""

    try:
        local = runtime_of(model_ref)
    except Exception:  # noqa: BLE001
        logger.debug("Couldn't read the turn's model", exc_info=True)
        return []
    if local is None:
        return []
    note_used(*local)
    return _release({OLLAMA, LLAMACPP} - {local[0]})


def _forget() -> None:
    """Tests: nothing used, nothing in flight."""

    with _lock:
        for models in _used.values():
            models.clear()
        _in_flight.clear()
