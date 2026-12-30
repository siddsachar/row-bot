"""One answer to "does search work?": one state, its cause, one line and one action.

Memories and documents are searched with the same model, so what stops one usually stops both. Knowledge's pill,
Settings › Models, Home's Needs you, Monitor and the chat read this, so they can't disagree. The cause comes
first: while the search model's files aren't here, that is what it says, never that an index failed.

Reads files, bookkeeping and the running downloads only: it loads no model and makes no network call. The action
opens the setting that does it, where Download still shows its size and asks.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from row_bot.search_model_files import SEARCH_MODEL_PAGE

_PAGE = f"/settings/{SEARCH_MODEL_PAGE[0]}"
_FILES = f"{_PAGE}#search-model-files"
_INDEX = f"{_PAGE}#search-index"
_MANIFEST_BYTES = 64 * 1024 * 1024
CHANGED_MODEL = {
    "state": "stale",
    "detail": "Built with a different search model. Rebuild to search by meaning with the current one.",
}
_BY_WORDS = "Memories are still saved and found by their words."


def _count(number: int, one: str, many: str) -> str:
    return f"{number:,} {one if number == 1 else many}"


def _things(memories: int, documents: int) -> str:
    parts = [_count(memories, "memory", "memories")] if memories else []
    if documents:
        parts.append(_count(documents, "document", "documents"))
    return " and ".join(parts)


def combine(
    *,
    provider: str,
    place: str,
    size: str,
    local_runtime: Mapping[str, str],
    memory_index: Mapping[str, str],
    document_vectors: Mapping[str, str],
    memory_on: bool,
    memories: int,
    documents: int,
    waiting: int,
    key_saved: bool,
    percent: int | None,
) -> dict[str, Any]:
    """The one state from every read. *place* is who runs the model; *percent* is None unless it downloads."""

    def answer(state: str, line: str, detail: str = "", kind: str = "", label: str = "", href: str = "") -> dict:
        return {
            "schema_version": 1, "state": state, "line": line, "detail": detail,
            "percent": percent if state == "downloading" else None,
            "action": {"kind": kind, "label": label, "href": href} if kind else None,
        }

    from .settings_snapshot import DEFERRED_INDEX, MODEL_GONE, MODEL_NOT_YET, MODEL_PARTLY_DOWNLOADED

    model, model_detail = local_runtime["state"], local_runtime["detail"]
    memory, memory_detail = memory_index["state"], memory_index["detail"]
    if provider == "cloud":
        if not key_saved:
            return answer("needs_key", f"Cloud search needs an API key from {place}.", _BY_WORDS,
                          "add_key", "Add key", "/settings/models#providers-api")
    elif percent is not None:
        return answer("downloading", f"Downloading the search model… {percent}%", _BY_WORDS)
    elif model in {"missing", "partial"}:
        line = (f"Search needs its model ({size})." if model == "missing"
                else f"Search needs the rest of its model ({size} in all).")
        # The memory index knows whether the model was here before.
        known = memory_detail in {MODEL_GONE, MODEL_NOT_YET, MODEL_PARTLY_DOWNLOADED}
        return answer("needs_model", line, memory_detail if known else _BY_WORDS, "download", "Download", _FILES)
    elif model == "loading":
        return answer("loading", "Getting search ready…", _BY_WORDS)
    elif model in {"failed", "unavailable"}:
        return answer("model_failed", "The search model didn't load.", model_detail, "retry", "Retry", _FILES)

    if memory_detail in {MODEL_GONE, MODEL_NOT_YET, MODEL_PARTLY_DOWNLOADED}:
        # The model is back since that was noted: the memories that waited for it are added by themselves.
        memory, memory_detail = "pending", DEFERRED_INDEX

    # A switched-off memory isn't searched, so its index isn't a problem to fix.
    old_memories = memory_on and memory == "stale"
    old_documents = document_vectors["state"] == "stale"
    if memory_on and memory in {"failed", "unavailable"}:
        # "Building it failed: the disk is full. Free some space, …": the pill says why, the detail what to do.
        _, _, why = memory_detail.partition(". ")[0].partition("Building it failed: ")
        return answer("index_failed", f"Memory search couldn't be built{': ' + why if why else ''}.", memory_detail,
                      "rebuild", "Rebuild", _INDEX)
    if document_vectors["state"] in {"partial", "unavailable"}:
        return answer("index_failed", "Some documents can't be searched.", document_vectors["detail"],
                      "rebuild", "Rebuild", _INDEX)
    if old_memories or old_documents:
        what = _things(memories if old_memories else 0, documents if old_documents else 0)
        return answer("needs_rebuild",
                      f"Search model changed: rebuild {what or 'the index'}.",
                      (memory_index if old_memories else document_vectors)["detail"], "rebuild", "Rebuild", _INDEX)
    if not memory_on:
        kept = f" Your {_count(memories, 'memory is', 'memories are')} kept." if memories else ""
        return answer("memory_paused", f"Memory is paused: nothing new is saved or recalled.{kept}", "",
                      "turn_on", "Turn on", "/settings/knowledge")
    if memory == "missing" and memories:
        return answer("needs_rebuild", f"Rebuild {_things(memories, 0)} to search them by meaning.", memory_detail,
                      "rebuild", "Rebuild", _INDEX)
    if memory in {"pending", "updating"}:
        return answer("catching_up",
                      f"{_count(waiting, 'new memory is', 'new memories are')} waiting to be added to search."
                      if waiting and memory == "pending" else "Adding new memories to search…", memory_detail)
    return answer("ready", f"Search ready · {'on this computer' if provider == 'local' else place}")


@lru_cache(maxsize=4)
def _generation(manifest: str) -> tuple[str, bool]:
    """The model a memory index was built with, and whether it ever held a memory (its manifest never changes once
    written). An empty one is made without the model: by a search before the first memory, or once all are deleted."""
    path = Path(manifest)
    if path.stat().st_size > _MANIFEST_BYTES:
        raise ValueError("manifest too large")
    saved = json.loads(path.read_text(encoding="utf-8"))
    return (json.dumps(saved["embedding"], sort_keys=True),
            bool(saved.get("segments") or (saved.get("base") or {}).get("count")))


def _manifest(root: Path, generation: str) -> str:
    return str(root / "memory_vectors" / "generations" / generation / "manifest.json")


def index_holds_memories(root: Path, generation: str) -> bool:
    """Whether the memory index on disk was made with its search model: nothing else puts a memory in it."""
    if not re.fullmatch(r"[a-f0-9]{32}", generation):
        return False
    try:
        return _generation(_manifest(root, generation))[1]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return False


def built_with_another_model(root: Path, active: Mapping[str, Any]) -> bool:
    """The memory index on disk is for a different search model than *active*, so it can't be searched."""
    try:
        connection = sqlite3.connect(f"{(root / 'memory.db').resolve().as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            row = connection.execute(
                "SELECT generation FROM knowledge_projection_state WHERE singleton = 1").fetchone()
        finally:
            connection.close()
        generation = str(row[0] or "") if row else ""
        if not re.fullmatch(r"[a-f0-9]{32}", generation):
            return False
        built, _memories = _generation(_manifest(root, generation))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return False  # Unreadable is for the index's own status to say.
    return built != json.dumps(dict(active), sort_keys=True)


def _memory_counts(root: Path) -> tuple[int, int]:
    """How many memories are saved, and how many wait to be added to search."""
    path = root / "memory.db"
    if not path.is_file():
        return 0, 0
    counts = []
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            for query in ("SELECT COUNT(*) FROM entities",
                          "SELECT COUNT(*) FROM knowledge_projection_work WHERE semantic_pending = 1"):
                counts.append(int(connection.execute(query).fetchone()[0]))
        finally:
            connection.close()
    except sqlite3.Error:
        pass
    return (*counts, 0, 0)[:2]  # type: ignore[return-value]


def _percent() -> int | None:
    from row_bot.application.settings_downloads import search_model_download

    now = search_model_download()
    return None if now is None else min(99, now[0] * 100 // max(1, now[1]))


def read_search_health(root: Path | None = None, *, with_documents: bool = True) -> dict[str, Any]:
    """Search as it is now, for the data folder *root* (this profile's own by default).

    Without *with_documents* the document index is left out: Monitor checks documents on their own.
    """
    from row_bot.application import settings_snapshot as saved
    from row_bot.data_paths import get_row_bot_data_dir
    from row_bot.disk_space import size_words
    from row_bot.embedding_config import CLOUD_MODELS, LOCAL_MODELS

    root = root or get_row_bot_data_dir(create=False).absolute()
    documents = saved._documents(root)
    embedding = documents["embedding"]
    provider = embedding["provider"]
    place, key_saved = "", True
    if provider == "cloud":
        from row_bot.embedding_providers import _provider_name
        from row_bot.providers.runtime import is_provider_available

        company = str(CLOUD_MODELS[embedding["cloud_model"]]["provider"])
        place, key_saved = _provider_name(company), is_provider_available(company)
    tools, _configs, _config = saved._tool_documents(root)
    memories, waiting = _memory_counts(root)
    return combine(
        provider=provider, place=place,
        size=size_words(int(LOCAL_MODELS[embedding["local_model"]]["download_bytes"])),
        local_runtime=documents["local_runtime"], memory_index=documents["memory_index"],
        document_vectors=documents["document_vectors"] if with_documents else {"state": "current", "detail": ""},
        memory_on=saved._enabled("memory", tools, saved._registered_tools()) is not False,
        memories=memories, documents=documents["indexed_documents"] or 0, waiting=waiting,
        key_saved=key_saved, percent=_percent() if provider == "local" else None,
    )
