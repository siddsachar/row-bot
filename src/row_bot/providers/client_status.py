"""Allowlisted, passive views of saved provider and model catalog metadata.

Reading these views never discovers models, changes defaults or refreshes a
provider. Scoped Models availability uses local credential state and saved model
metadata; the legacy passive Providers view leaves runtime readiness unknown.
"""
from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import math
import os
import pathlib
import re
import threading
import time
from typing import Literal

from row_bot.providers.catalog import PROVIDER_DEFINITIONS
from row_bot.providers.config import load_provider_config
from row_bot.providers.custom import normalize_custom_endpoint
from row_bot.providers.model_catalog import (CatalogModelRow, build_saved_model_catalog_rows, newest_first,
                                             picker_options, project_saved_catalog_readiness, waits_for_first_check)
from row_bot.providers.model_catalog_cache import (
    CATALOG_CACHE_TTL_SECONDS,
    is_model_catalog_refresh_running,
    read_model_catalog_cache,
)

Freshness = Literal["fresh", "stale", "unavailable"]
CatalogState = Literal["cached", "verified_empty", "unavailable", "error"]
ProviderGroup = Literal["local", "subscription", "api", "custom"]
_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
_MODALITIES = ("text", "image", "audio", "video")


class ProviderStatusError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class CachedReasoning:
    supported_efforts: tuple[str, ...]
    default_effort: str | None
    default_enabled: bool | None
    can_disable: bool
    mandatory: bool
    supports_budget: bool
    budget_min: int | None
    budget_max: int | None
    thinking_mode: Literal["none", "toggle", "manual"]


@dataclass(frozen=True)
class CachedModelRow:
    provider_id: str
    model_id: str
    selection_ref: str
    display_name: str
    provider_display_name: str
    categories: tuple[str, ...]
    input_modalities: tuple[str, ...]
    output_modalities: tuple[str, ...]
    tool_calling: bool | None
    reasoning: CachedReasoning | None
    context_window: int | None
    installed: bool | None
    configured: bool
    runtime_ready: bool
    status_reason: str
    runtime_mode: str
    source: str
    runtime_state: Literal["unknown", "ready", "unavailable"] = "unknown"
    # Learning's offered personal models are listed in chat without a star (L2c2).
    offered: bool = False
    # A star's place, on a catalog page only: starred models are what every picker lists.
    favourite_rank: int | None = None
    # It runs on this computer and has its own settings sheet (U1): Ollama, Run on this computer or a server
    # the person runs; never Learning's personal models.
    local_settings: bool = False
    # On a catalog page, a model of a server the person added that isn't ready: its own check hasn't run,
    # runs now, or found that it can't be used (U68).
    check: Literal["", "waiting", "running", "failed"] = ""


@dataclass(frozen=True)
class ProviderStatusRow:
    provider_id: str
    display_name: str
    group: ProviderGroup
    auth_methods: tuple[str, ...]
    catalog_state: CatalogState
    model_count: int | None
    enabled: bool | None
    runtime_state: Literal["unknown"] = "unknown"


@dataclass(frozen=True)
class ProviderStatusSnapshot:
    schema_version: int
    revision: str
    generated_at: float | None
    freshness: Freshness
    refresh_running: bool
    providers: tuple[ProviderStatusRow, ...]
    total_models: int


@dataclass(frozen=True)
class CachedModelPage:
    schema_version: int
    revision: str
    generated_at: float | None
    freshness: Freshness
    items: tuple[CachedModelRow, ...]
    total: int
    next_cursor: str | None


def _label(value: object, fallback: str) -> str:
    # Text, never HTML. The frontend renders this through its escaping primitive.
    return ("".join(c for c in value if c.isprintable())[:256] or fallback) if isinstance(value, str) else fallback


def _identity(value: object, maximum: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= maximum and all(c.isprintable() for c in value)


def _boolean(value: object) -> bool | None:
    return value if type(value) is bool else None


def _integer(value: object) -> int | None:
    return value if type(value) is int and 0 < value <= 2**53 - 1 else None


def _provider_identity(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value) is not None


def _reasoning(value: object) -> CachedReasoning | None:
    if not isinstance(value, dict):
        return None
    efforts = value.get("supported_efforts")
    efforts = efforts if isinstance(efforts, (list, tuple)) else []
    default = value.get("default_effort")
    mode = value.get("thinking_mode")
    return CachedReasoning(
        tuple(effort for effort in _EFFORTS if effort in efforts),
        default if default in _EFFORTS else None,
        _boolean(value.get("default_enabled")), value.get("can_disable") is True,
        value.get("mandatory") is True, value.get("supports_budget") is True,
        _integer(value.get("budget_min")), _integer(value.get("budget_max")),
        mode if mode in ("none", "toggle", "manual") else "none",
    )


def _public_model(row: CatalogModelRow, *, provider_label: str, installed: bool | None,
                  include_readiness: bool) -> CachedModelRow:
    snapshot = row.capabilities_snapshot
    return CachedModelRow(
        row.provider_id, row.model_id, row.selection_ref, _label(row.display_name, row.model_id),
        provider_label, row.categories,
        tuple(item for item in _MODALITIES if item in snapshot.get("input_modalities", ())),
        tuple(item for item in _MODALITIES if item in snapshot.get("output_modalities", ())),
        _boolean(snapshot.get("tool_calling")), _reasoning(snapshot.get("reasoning")),
        _integer(row.context_window), installed,
        row.configured, row.runtime_ready, _label(row.status_reason, ""),
        row.runtime_mode, row.source,
        "ready" if include_readiness and row.configured and row.runtime_ready and installed is True
        else "unavailable" if include_readiness and not waits_for_first_check(row) else "unknown",
        row.offered,
    )


@dataclass(frozen=True)
class _Built:
    revision: str
    generated_at: float | None
    providers: tuple[ProviderStatusRow, ...]
    models: tuple[CachedModelRow, ...]
    catalog_empty: bool
    refused_keys: dict[str, str]


# What _read built, per readiness, with what it was built from (P10). The handshake and every Models read
# parsed the whole saved catalog and read every provider's key; now only a change does: the catalog or
# provider settings file, a saved or removed secret, a provider key in the environment, the models
# topic (a disconnect), or the personal-model versions Learning offers. Sign-ins kept outside Row-Bot (Codex's, Claude Code's) and a token's expiry
# change none of these, so nothing built is older than _BUILT_MAX_AGE_SECONDS.
_built: dict[bool, tuple[tuple, float, _Built]] = {}
_built_lock = threading.Lock()
_BUILT_MAX_AGE_SECONDS = 30.0


def _file_stamp(path: pathlib.Path) -> tuple[int, int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size, stat.st_ino  # a file replaced whole is a new one


def _sources() -> tuple:
    from row_bot import learning, secret_store
    from row_bot.application.live_updates import live_updates
    from row_bot.providers import config, model_catalog_cache
    from row_bot.providers.auth_store import PROVIDER_API_KEY_ENV

    return (
        str(model_catalog_cache.CATALOG_CACHE_PATH), _file_stamp(model_catalog_cache.CATALOG_CACHE_PATH),
        str(config.CONFIG_PATH), _file_stamp(config.CONFIG_PATH),
        secret_store.change_count(),
        live_updates.frame()["topics"]["models"],
        tuple(bool(os.environ.get(name)) for name in PROVIDER_API_KEY_ENV.values()),
        # The personal-model versions Learning offers now (one path check while there are none).
        tuple(sorted(learning.offered_personal_models().items())),
    )


def forget_saved_reads() -> None:
    """The next read builds from the files again (tests that fake what they're read from)."""
    with _built_lock:
        _built.clear()


def _read(now: float | None, *, include_readiness: bool = False) -> tuple[ProviderStatusSnapshot, tuple[CachedModelRow, ...]]:
    built = _built_for(include_readiness)
    clock = time.time() if now is None else now
    generated = built.generated_at
    freshness: Freshness = "unavailable" if generated is None else "stale" if clock - generated >= CATALOG_CACHE_TTL_SECONDS else "fresh"
    return ProviderStatusSnapshot(1, built.revision, generated, freshness, is_model_catalog_refresh_running(),
                                  built.providers, len(built.models)), built.models


def _built_for(include_readiness: bool) -> _Built:
    sources = _sources()
    with _built_lock:
        kept = _built.get(include_readiness)
        if kept is not None and kept[0] == sources and time.monotonic() - kept[1] < _BUILT_MAX_AGE_SECONDS:
            return kept[2]
        built = _build(include_readiness)
        _built[include_readiness] = (sources, time.monotonic(), built)
        return built


def refused_keys() -> dict[str, str]:
    """Providers whose last model-list read refused their key: provider id -> that key's fingerprint (T10).

    A later read that the provider answers clears it, and a key saved since is not the refused one.
    """
    return dict(_built_for(False).refused_keys)


def catalog_is_stale() -> bool:
    """Whether the saved catalog is empty or older than its refresh interval (the handshake says so)."""
    built = _built_for(True)
    return built.catalog_empty or built.generated_at is None or time.time() - built.generated_at >= CATALOG_CACHE_TTL_SECONDS


def _build(include_readiness: bool) -> _Built:
    saved = read_model_catalog_cache(allow_runtime_bootstrap=False)
    config = load_provider_config()
    rows = build_saved_model_catalog_rows(
        cloud_cache=saved.cloud_cache, ollama_rows=saved.ollama_rows, provider_config=config,
    )
    if include_readiness:
        rows = project_saved_catalog_readiness(rows)
    from row_bot.providers.model_visibility import withheld

    # Learning's personal models are offered only once Learning offers a version (L2c2): every ready
    # version, as "Personal model v1", listed in chat; the starting model it compares with, never.
    from row_bot import learning

    offered = learning.offered_personal_models() if any(withheld(row.provider_id, row.model_id) for row in rows) else {}
    kept = []
    for row in rows:
        if not (_provider_identity(row.provider_id) and _identity(row.model_id, 512)):
            continue
        if withheld(row.provider_id, row.model_id):
            label = offered.get(row.selection_ref)
            if label is None:
                continue
            row = replace(row, display_name=label, offered=True)
        kept.append(row)
    rows = kept
    endpoints = {}
    # Learning's personal-model endpoint is no provider of its own, but its offered models are listed
    # under its name, never its id (T11).
    withheld_names: dict[str, str] = {}
    for raw in config.get("custom_endpoints", []):
        if not isinstance(raw, dict):
            continue
        try:
            endpoint = normalize_custom_endpoint(raw)
        except (ValueError, TypeError, OverflowError):
            continue
        if not _provider_identity(endpoint["provider_id"]):
            continue
        name = _label(raw.get("name") or raw.get("display_name"), endpoint["provider_id"])
        if withheld(endpoint["provider_id"]):
            withheld_names[endpoint["provider_id"]] = name
            continue
        endpoint["display_name"] = name
        endpoints[endpoint["provider_id"]] = endpoint
    labels = {key: definition.display_name for key, definition in PROVIDER_DEFINITIONS.items()}
    labels.update({key: _label(item["display_name"], key) for key, item in endpoints.items()})
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.provider_id] = counts.get(row.provider_id, 0) + 1
        labels.setdefault(row.provider_id, withheld_names.get(row.provider_id, row.provider_id))
    local_install = {item["model_id"]: _boolean(item.get("installed")) for item in saved.ollama_rows if isinstance(item.get("model_id"), str)}
    from row_bot import local_runtime
    from row_bot.providers.model_visibility import is_personal_model_endpoint

    def has_sheet(row: CatalogModelRow) -> bool:
        if withheld(row.provider_id, row.model_id):
            return False
        if row.provider_id == "ollama":
            return True
        endpoint = endpoints.get(row.provider_id)
        return bool(endpoint and endpoint.get("execution_location") == "local"
                    and not is_personal_model_endpoint(endpoint)
                    and endpoint.get("managed") in (None, "", local_runtime.OWNER))

    models = tuple(sorted((
        replace(_public_model(row, provider_label=labels[row.provider_id], include_readiness=include_readiness,
                              installed=local_install.get(row.model_id) if row.provider_id == "ollama"
                              else True if include_readiness else None),
                local_settings=has_sheet(row))
        for row in rows
    ), key=lambda row: (row.provider_display_name.casefold(), newest_first(row.display_name), row.provider_id,
                        row.model_id)))
    providers = []
    for key, label in sorted(labels.items(), key=lambda item: (item[1].casefold(), item[0])):
        definition = PROVIDER_DEFINITIONS.get(key)
        endpoint = endpoints.get(key)
        state: CatalogState = "cached" if key in counts else "unavailable"
        count = counts.get(key)
        status = saved.provider_status.get(key, {})
        if count is None:
            if status.get("status") in ("error", "failed"):
                state = "error"
            elif status.get("status") in ("ok", "live", "empty_verified") and type(status.get("count")) is int and status["count"] == 0:
                state, count = "verified_empty", 0
        group: ProviderGroup = "custom" if key.startswith("custom_openai_") else "local" if key == "ollama" else "subscription" if definition and definition.risk_label == "subscription" else "api"
        entry = config.get("providers", {}).get(key, {})
        enabled = endpoint["enabled"] if endpoint else _boolean(entry.get("enabled")) if isinstance(entry, dict) else None
        providers.append(ProviderStatusRow(
            key, label, group,
            tuple(method.value for method in definition.auth_methods) if definition else ("api_key", "none") if endpoint else (),
            state, count, enabled,
        ))
    generated = saved.generated_at if math.isfinite(saved.generated_at) and saved.generated_at > 0 else None
    public = {"generated_at": generated, "providers": [asdict(row) for row in providers], "models": [asdict(row) for row in models]}
    revision = hashlib.sha256(json.dumps(public, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
    refused = {key: str(status["refused_key"]) for key, status in saved.provider_status.items()
               if isinstance(status.get("refused_key"), str) and status["refused_key"]}
    return _Built(revision, generated, tuple(providers), models, saved.is_empty, refused)


def read_provider_snapshot(*, now: float | None = None) -> ProviderStatusSnapshot:
    """Read public saved status; no refresh or authentication side effects."""
    return _read(now)[0]


def picker_choices(surface: str, current: str = "") -> list[dict]:
    """A picker's options from saved metadata and local status; never reads a provider."""
    return picker_options(_read(None, include_readiness=True)[1], surface, current)


def list_cached_models(
    *, provider_id: str | None = None, query: str = "", cursor: str | None = None,
    limit: int = 50, surface: str | None = None, readiness: bool = False,
    now: float | None = None,
) -> CachedModelPage:
    """Search the entire saved catalog, then page a stable public revision."""
    if type(limit) is not int or not 1 <= limit <= 100 or not isinstance(query, str) or len(query) > 256 or (provider_id is not None and not _identity(provider_id, 128)) or (surface is not None and surface not in {"chat", "vision", "image", "video", "voice"}):
        raise ProviderStatusError("invalid_catalog_query")
    query = query.strip().casefold()
    snapshot, models = _read(now, include_readiness=readiness)
    matches = tuple(row for row in models if (surface is None or surface in row.categories) and (provider_id is None or row.provider_id == provider_id) and (
        not query or any(query in value.casefold() for value in (row.model_id, row.display_name, row.provider_display_name, row.provider_id))
    ))
    offset = 0
    if cursor is not None:
        try:
            if not isinstance(cursor, str) or len(cursor) > 2048:
                raise ValueError
            fields = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
            if not isinstance(fields, list) or len(fields) != (5 if surface else 4):
                raise ValueError
            revision, previous_provider, previous_query, offset = fields[:4]
            if revision != snapshot.revision or previous_provider != provider_id or previous_query != query or (surface and fields[4] != surface) or type(offset) is not int or not 0 <= offset <= len(matches):
                raise ValueError
        except (ValueError, TypeError, UnicodeError) as exc:
            raise ProviderStatusError("cursor_expired") from exc
    end = min(len(matches), offset + limit)
    next_cursor = base64.urlsafe_b64encode(json.dumps([snapshot.revision, provider_id, query, end] + ([surface] if surface else [])).encode()).decode() if end < len(matches) else None
    return CachedModelPage(1, snapshot.revision, snapshot.generated_at, snapshot.freshness,
                           _marked(_with_check(matches[offset:end]) if readiness else matches[offset:end]),
                           len(matches), next_cursor)


def _with_check(rows: tuple[CachedModelRow, ...]) -> tuple[CachedModelRow, ...]:
    """A page's rows with what each model's own check says now (never part of the revision)."""
    from row_bot.providers import custom
    from row_bot.providers.model_catalog import CUSTOM_ENDPOINT_CHECK_FAILED_REASON

    def check(row: CachedModelRow) -> str:
        waits = waits_for_first_check(row)
        if not waits and row.status_reason != CUSTOM_ENDPOINT_CHECK_FAILED_REASON:
            return ""
        if custom.is_being_checked(row.provider_id, row.model_id):
            return "running"
        if not custom.can_check(row.provider_id, row.model_id):
            return ""
        return "waiting" if waits else "failed"

    return tuple(replace(row, check=check(row)) for row in rows)


def _marked(rows: tuple[CachedModelRow, ...]) -> tuple[CachedModelRow, ...]:
    """A page's rows with the person's stars (never part of the revision)."""
    from row_bot.providers.model_visibility import read_model_visibility

    shown = read_model_visibility()
    return tuple(replace(row, favourite_rank=shown.rank(row.selection_ref))
                 for row in rows)
