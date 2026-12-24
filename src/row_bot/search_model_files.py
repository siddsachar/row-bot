"""Whether a local search model's files are on this computer: all of them, some, or none.

Read from the folders only (no ``huggingface_hub``, no network), so Settings and the memory search retry can ask
cheaply. Row-Bot's own copy is in the models folder (``downloads_dir()/cache/embeddings``, 5.5); one downloaded
before 5.5 may be in the shared Hugging Face cache, which other apps use too.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

FilesState = Literal["complete", "partial", "missing"]
# The Settings page with the search model and its Download: its route and the name Settings shows for it
# (application/client_self.SETTINGS_PAGES, frontend/src/features/settings/model.ts). Where it moves, change it here.
SEARCH_MODEL_PAGE = ("documents", "Documents")
SEARCH_MODEL_PLACE = f"Settings › {SEARCH_MODEL_PAGE[1]}"
_WEIGHTS = ("model.safetensors", "pytorch_model.bin", "model.safetensors.index.json", "pytorch_model.bin.index.json")
_TOKENIZER = ("tokenizer.json", "vocab.txt", "tokenizer.model")


def cache_roots() -> list[Path]:
    """Where a local search model may be: Row-Bot's models folder first, then the shared Hugging Face cache."""
    from row_bot.data_paths import downloads_dir

    roots = [downloads_dir() / "cache" / "embeddings"]
    if os.environ.get("HF_HUB_CACHE"):
        roots.append(Path(os.environ["HF_HUB_CACHE"]))
    elif os.environ.get("HF_HOME"):
        roots.append(Path(os.environ["HF_HOME"]) / "hub")
    elif os.environ.get("XDG_CACHE_HOME"):
        roots.append(Path(os.environ["XDG_CACHE_HOME"]) / "huggingface" / "hub")
    elif os.environ.get("USERPROFILE"):
        roots.append(Path(os.environ["USERPROFILE"]) / ".cache" / "huggingface" / "hub")
    return roots


def snapshot_complete(snapshot: Path) -> bool:
    """A sentence-transformers snapshot has its config, its weights and every module folder it lists."""
    if (not (snapshot / "config.json").is_file() or not any((snapshot / name).is_file() for name in _WEIGHTS)
            or not any((snapshot / name).is_file() for name in _TOKENIZER)):
        return False
    modules = snapshot / "modules.json"
    if modules.is_file():
        try:
            listed = json.loads(modules.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        for module in listed if isinstance(listed, list) else []:
            folder = str(module.get("path") or "") if isinstance(module, dict) else ""
            if not folder:
                continue
            if not (snapshot / folder).is_dir():
                return False
            if "Pooling" in str(module.get("type") or "") and not (snapshot / folder / "config.json").is_file():
                return False
    return True


def _repo_state(repo: Path) -> FilesState:
    snapshots = repo / "snapshots"
    try:
        found = [item for item in snapshots.iterdir() if item.is_dir()] if snapshots.is_dir() else []
    except OSError:
        return "missing"
    if not found:
        return "partial" if repo.is_dir() and any(repo.iterdir()) else "missing"
    named = (repo / "refs" / "main")
    if named.is_file():
        try:
            revision = named.read_text(encoding="utf-8").strip()
        except OSError:
            revision = ""
        found = sorted(found, key=lambda item: item.name != revision)
    if any(snapshot_complete(snapshot) for snapshot in found):
        return "complete"
    return "partial"


def files_state(repo_id: str) -> FilesState:
    """All of *repo_id*'s files in one of :func:`cache_roots`, some of them (a download that stopped), or none."""
    folder = "models--" + repo_id.replace("/", "--")
    states = []
    for root in cache_roots():
        try:
            states.append(_repo_state(root / folder))
        except OSError:
            states.append("missing")
    if "complete" in states:
        return "complete"
    return "partial" if "partial" in states else "missing"


def local_model_files(model_key: str) -> FilesState:
    from row_bot.embedding_config import LOCAL_MODELS

    return files_state(str(LOCAL_MODELS[model_key]["model"]))


def local_model_complete(model_key: str) -> bool:
    return local_model_files(model_key) == "complete"


# Why a download of the search model stopped, from the error behind it (the Hub's, the disk's or Windows').
_UNREACHABLE = {"ConnectError", "ConnectTimeout", "ReadTimeout", "ReadError", "RemoteProtocolError", "WriteError",
                "PoolTimeout", "NetworkError", "TransportError", "ProxyError", "LocalEntryNotFoundError",
                "OfflineModeIsEnabled", "gaierror", "ConnectionError", "TimeoutError"}


def download_failure_cause(exc: BaseException | None) -> str:
    """``no_links``, ``disk_full``, ``no_permission`` or ``unreachable``; "" when the cause isn't one of them."""
    import errno

    seen = 0
    while exc is not None and seen < 12:
        seen += 1
        winerror = getattr(exc, "winerror", None)
        if winerror == 1314:  # ERROR_PRIVILEGE_NOT_HELD: making a link needs Developer Mode or an administrator
            return "no_links"
        if isinstance(exc, OSError) and (exc.errno == errno.ENOSPC or winerror in {39, 112}):
            return "disk_full"
        if any(kind.__name__ in _UNREACHABLE for kind in type(exc).__mro__):
            return "unreachable"
        if isinstance(exc, OSError) and (exc.errno in {errno.EACCES, errno.EPERM} or winerror == 5):
            return "no_permission"
        exc = exc.__cause__ or exc.__context__
    return ""


_KEPT = "what's already downloaded is kept"
_DOWNLOAD_WORDS = {
    "no_links": ("Windows didn't let Row-Bot make links in its models folder.",
                 f"Turn on Developer Mode in Windows Settings, or press Download again: {_KEPT}."),
    "disk_full": ("the disk is full.", f"Free some space, then press Download again: {_KEPT}."),
    "no_permission": ("Row-Bot wasn't allowed to write to its models folder.",
                      f"Check the models folder in Settings › Storage, then press Download again: {_KEPT}."),
    "unreachable": ("Row-Bot couldn't reach Hugging Face, where the search model comes from.",
                    f"Check your connection, then press Download again: {_KEPT}."),
}


def download_failure(exc: BaseException | None, *, repair: bool = False) -> tuple[str, str]:
    """What Settings says when a Download (or Repair) of the search model stopped: why, and what to do next."""
    cause = download_failure_cause(exc)
    first = "The search model couldn't be repaired" if repair else "The search model couldn't be downloaded"
    if cause in _DOWNLOAD_WORDS:
        why, then = _DOWNLOAD_WORDS[cause]
        return f"{first}: {why}", then.replace("Download", "Repair") if repair else then
    if repair:
        return f"{first}.", "Press Repair to try again. Settings › System › Logs says why."
    return f"{first}.", f"Press Download again to carry on: {_KEPT}. Settings › System › Logs says why."
