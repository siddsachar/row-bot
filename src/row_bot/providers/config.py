from __future__ import annotations

import copy
from contextlib import contextmanager
import hashlib
import json
import logging
import os
import pathlib
import tempfile
import threading
import time
from typing import Any, Callable

from row_bot import file_replace
from row_bot.data_paths import get_row_bot_data_dir
import row_bot.secret_store as secret_store

logger = logging.getLogger(__name__)

DATA_DIR = get_row_bot_data_dir(create=False)
CONFIG_PATH = DATA_DIR / "providers.json"
CONFIG_VERSION = 1
_WRITER_LOCK = threading.RLock()
_WRITER_LOCAL = threading.local()


class ProviderConfigError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@contextmanager
def _exclusive_file(lock_path: pathlib.Path, *, seconds: float, busy: str):
    """Hold an OS lock on *lock_path*, across processes; ProviderConfigError(*busy*) after *seconds*."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        deadline = time.monotonic() + seconds
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise ProviderConfigError(busy) from None
                time.sleep(0.01)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def provider_config_transaction(path: pathlib.Path | str | None = None):
    """Serialize canonical config writers across threads and processes."""
    target = _path(path).absolute()
    with _WRITER_LOCK:
        owned = getattr(_WRITER_LOCAL, "paths", set())
        if str(target) in owned:
            yield
            return
        with _exclusive_file(target.with_suffix(target.suffix + ".lock"), seconds=2, busy="provider_settings_busy"):
            _WRITER_LOCAL.paths = owned | {str(target)}
            try:
                yield
            finally:
                _WRITER_LOCAL.paths = owned


_RENEWALS: dict[str, threading.Lock] = {}
_RENEWALS_GUARD = threading.Lock()


@contextmanager
def sign_in_renewal(provider_id: str, path: pathlib.Path | str | None = None, *, seconds: float = 45):
    """One renewal of a provider's saved sign-in at a time, across threads and every Row-Bot process on this data
    folder (a launcher's server and the next one overlap on a restart).

    For sign-ins whose refresh tokens work once (Grok, ChatGPT): two renewals of one token sign the second out.
    It is held while the provider is asked, so it isn't the settings lock, which other writers wait on for 2 s.
    ProviderConfigError("sign_in_renewal_busy") when another renewal takes longer than *seconds*.
    """
    target = _path(path).absolute()
    with _RENEWALS_GUARD:
        held = _RENEWALS.setdefault(provider_id, threading.Lock())
    if not held.acquire(timeout=seconds):
        raise ProviderConfigError("sign_in_renewal_busy")
    try:
        with _exclusive_file(target.with_suffix(f"{target.suffix}.{provider_id}-renewal.lock"), seconds=seconds,
                             busy="sign_in_renewal_busy"):
            yield
    finally:
        held.release()


def provider_config_revision(config: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=True,
                                    separators=(",", ":")).encode()).hexdigest()

DEFAULT_CONFIG: dict[str, Any] = {
    "version": CONFIG_VERSION,
    "providers": {},
    # Background purpose -> provider-qualified model ref, read by
    # ``routing.task_route_model``. Nothing sets it today (D1).
    "task_routes": {},
    "custom_endpoints": [],
}


def _path(path: pathlib.Path | str | None = None) -> pathlib.Path:
    return pathlib.Path(path) if path is not None else CONFIG_PATH


def normalize_provider_config(raw: Any) -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        cfg.update(raw)
    cfg["version"] = CONFIG_VERSION
    if not isinstance(cfg.get("providers"), dict):
        cfg["providers"] = {}
    if not isinstance(cfg.get("task_routes"), dict):
        cfg["task_routes"] = {}
    if not isinstance(cfg.get("custom_endpoints"), list):
        cfg["custom_endpoints"] = []
    return cfg


def load_provider_config(path: pathlib.Path | str | None = None, *, strict: bool = False) -> dict[str, Any]:
    target = _path(path)
    try:
        if target.exists():
            if strict and target.stat().st_size > 2 * 1024 * 1024:
                raise ProviderConfigError("provider_settings_unavailable")
            raw = json.loads(target.read_text(encoding="utf-8"))
            if strict and (not isinstance(raw, dict) or not isinstance(raw.get("providers", {}), dict)):
                raise ProviderConfigError("provider_settings_unavailable")
            return normalize_provider_config(raw)
    except Exception:
        if strict:
            raise ProviderConfigError("provider_settings_unavailable") from None
        logger.warning("Failed to load provider config from %s", target, exc_info=True)
    return normalize_provider_config({})


def save_provider_config(config: dict[str, Any], path: pathlib.Path | str | None = None,
                         *, expected_revision: str | None = None) -> dict[str, Any]:
    target = _path(path)
    normalized = normalize_provider_config(config)
    with provider_config_transaction(target):
        if expected_revision is not None and provider_config_revision(load_provider_config(target, strict=True)) != expected_revision:
            raise ProviderConfigError("revision_conflict")
        write_provider_metadata(target, normalized)
    return normalized


def write_provider_metadata(target: pathlib.Path, payload: dict[str, Any]) -> None:
    """Publish provider-owned JSON under the caller's canonical writer admission."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", delete=False, dir=target.parent, encoding="utf-8") as tmp:
        json.dump(payload, tmp, indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        temp_name = tmp.name
    try:
        file_replace.replace(temp_name, target)
    finally:
        pathlib.Path(temp_name).unlink(missing_ok=True)


def update_provider_config(updater: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    with provider_config_transaction():
        cfg = load_provider_config(strict=True)
        revision = provider_config_revision(cfg)
        updater(cfg)
        return save_provider_config(cfg, expected_revision=revision)


def mask_provider_config(config: dict[str, Any]) -> dict[str, Any]:
    masked = copy.deepcopy(normalize_provider_config(config))

    def _mask(value: Any) -> Any:
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                lower = str(key).lower()
                if any(word in lower for word in ("secret", "token", "api_key", "key")) and isinstance(item, str):
                    result[key] = secret_store.fingerprint(item)
                else:
                    result[key] = _mask(item)
            return result
        if isinstance(value, list):
            return [_mask(item) for item in value]
        return value

    return _mask(masked)
