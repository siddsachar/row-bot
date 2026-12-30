"""Before a reply's first word: is Row-Bot looking through the memories, is the local model loading into memory, or
reading the message? (P1-6c, U128)

A local model's first answer can take a minute: it loads, then reads the whole prompt. The chat says which,
when the model's server tells:

- Row-Bot's own llama.cpp: its router lists the model as loading or loaded, and its slot says it is working.
- Ollama: ``/api/ps`` lists a model from the moment it starts loading, so it can't tell loading from loaded.
  What it tells is whether the model was in memory when the turn began: not yet, and the wait is its load;
  already, and the wait is reading.
- A server's model that Row-Bot has not checked yet: its turn waits for that check first, then for the reading.
- Any other server tells nothing, and the chat keeps "Waiting for the model…".

Before that Row-Bot looks through the memories, for any model. That is quick, unless the search model is busy or
loading: then the chat says so ("memories"), and that it is over ("model") when no server tells what comes next.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

_LOG = logging.getLogger(__name__)

# Said at every poll while the wait lasts, not only when it changes: a client that reads the chat after an event
# (a new chat's first read, a reconnect) never hears that event, and a new chat's client first read the real
# model's wait 3 s in when it was said every 3 s (P1-6c's check on Ollama).
POLL_SECONDS = 1.0


def _ollama_loaded(model_id: str) -> bool | None:
    """Whether Ollama has ``model_id`` in memory; None when it can't be asked."""

    from row_bot import models

    try:
        listed = models._ollama_http_json("/api/ps", timeout=2.0)
    except Exception:  # noqa: BLE001 - the chat keeps its plain waiting line
        return None
    wanted = model_id if ":" in model_id else f"{model_id}:latest"
    return any(wanted in {str(item.get("name") or ""), str(item.get("model") or "")}
               for item in listed.get("models") or () if isinstance(item, dict))


def _probe(model_ref: str) -> Callable[[], str] | None:
    """How to read the wait's phase for ``model_ref``, or None for a model whose server tells nothing."""

    from row_bot import local_runtime
    from row_bot.providers.selection import parse_model_ref

    parsed = parse_model_ref(model_ref or "")
    if parsed is None:
        return None
    provider_id, model_id = parsed
    if local_runtime.is_local_runtime_provider(provider_id):
        from row_bot.local_runtime import server

        return lambda: server.get().phase(model_id)
    if provider_id == "ollama":
        loaded = _ollama_loaded(model_id)
        if loaded is None:
            return None
        phase = "reading" if loaded else "loading"
        return lambda: phase
    from row_bot.providers import custom

    if custom.awaits_check(provider_id, model_id):
        return lambda: "checking" if custom.awaits_check(provider_id, model_id) else "reading"
    return None


def watch(model_ref: str, publish: Callable[[str], None], done: threading.Event, *,
          generation_id: str = "", poll: float | None = None) -> None:
    """Publish the wait's phase every :data:`POLL_SECONDS` while it lasts, from a thread of its own, until ``done`` is
    set (at the model's first output, or when the turn ends). For a model whose server tells nothing it publishes
    only a long look through the memories."""

    every = POLL_SECONDS if poll is None else poll

    def run() -> None:
        from row_bot.memory_policy import is_recalling

        try:
            probe = _probe(model_ref)
        except Exception:  # noqa: BLE001
            _LOG.debug("The local model's wait can't be read", exc_info=True)
            probe = None
        last = ""
        while not done.is_set():
            if generation_id and is_recalling(generation_id):
                last = "memories"
            else:
                last = "model" if last == "memories" else last
                try:
                    last = (probe() if probe is not None else "") or last  # a moment that shows neither keeps it
                except Exception:  # noqa: BLE001
                    _LOG.debug("Reading the local model's wait failed", exc_info=True)
            if last and not done.is_set():
                publish(last)
            if done.wait(every):
                return

    threading.Thread(target=run, name="row-bot-model-wait", daemon=True).start()
