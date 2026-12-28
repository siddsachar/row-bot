from __future__ import annotations

from dataclasses import dataclass, field, replace
import logging
import re
import time
from typing import Any, Collection, Iterable

from row_bot.providers.capabilities import normalize_snapshot, snapshot_supports_surface
from row_bot.providers.catalog import get_provider_definition, provider_billing
from row_bot.providers.models import TransportMode
from row_bot.providers.ollama import is_ollama_cloud_offload_model
from row_bot.providers.resolution import where_a_model_runs
from row_bot.providers.selection import format_model_choice_label, model_ref, provider_display_label

CATALOG_SURFACES = ("chat", "vision", "image", "video", "voice")
MISSING_METADATA_REASON = "No saved details for this model yet. Refresh the catalog."
CUSTOM_ENDPOINT_NOT_CHECKED_REASON = "Row-Bot checks this model when you first use it."
CUSTOM_ENDPOINT_CHECK_FAILED_REASON = "This server didn't pass Row-Bot's check. Probe it again in Settings › Models."
logger = logging.getLogger(__name__)
_AGENT_MODE_MIN_CONTEXT = 32_000
_CHAT_ONLY_MIN_CONTEXT = 16_384
_CATALOG_AGENT_TRANSPORTS = {
    TransportMode.OPENAI_CHAT.value,
    TransportMode.OPENAI_RESPONSES.value,
    TransportMode.OLLAMA_CHAT.value,
    TransportMode.OLLAMA_CLOUD_CHAT.value,
    TransportMode.ANTHROPIC_MESSAGES.value,
    TransportMode.GOOGLE_GENAI.value,
}
_CATALOG_TRUSTED_AGENT_PROVIDERS = {
    "openai",
    "anthropic",
    "google",
    "xai",
    "minimax",
    "opencode_zen",
    "opencode_go",
    "codex",
    "chatgpt_siwc",
    "claude_subscription",
    "xai_oauth",
    "ollama_cloud",
}


def _positive_int(value: Any, default: int = 0) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


@dataclass(frozen=True)
class CatalogModelRow:
    provider_id: str
    model_id: str
    display_name: str
    categories: tuple[str, ...]
    capabilities_snapshot: dict[str, Any] = field(default_factory=dict)
    selection_ref: str = ""
    provider_display_name: str = ""
    provider_icon: str = ""
    context_window: int = 0
    runtime_ready: bool = True
    configured: bool = True
    installed: bool = True
    downloadable: bool = False
    # Learning's offered personal models are listed in chat without a star (L2c2).
    offered: bool = False
    source: str = "catalog"
    risk_label: str = "api_key"
    status_reason: str = ""
    availability: str = ""
    runtime_mode: str = ""

    def supports(self, surface: str) -> bool:
        return surface in self.categories


def _known(value: Any) -> bool:
    return value is not None and value != "" and not (isinstance(value, (set, frozenset, dict)) and not value)


def _richness(snapshot: dict[str, Any]) -> int:
    return sum(_known(value) for value in snapshot.values())


def _merged_row(existing: CatalogModelRow | None, row: CatalogModelRow) -> CatalogModelRow:
    """One model from several saved sources: the richer capability metadata
    leads and the other only fills what it lacks."""
    if existing is None:
        return row
    rich, poor = (existing, row)
    if _richness(row.capabilities_snapshot) > _richness(existing.capabilities_snapshot):
        rich, poor = row, existing
    snapshot = normalize_snapshot({
        **{key: value for key, value in poor.capabilities_snapshot.items() if _known(value)},
        **{key: value for key, value in rich.capabilities_snapshot.items() if _known(value)},
    })
    return replace(
        rich,
        display_name=next((item.display_name for item in (rich, poor) if item.display_name != item.model_id),
                          rich.display_name),
        provider_display_name=next((item.provider_display_name for item in (rich, poor)
                                    if item.provider_display_name != item.provider_id), rich.provider_display_name),
        categories=categories_for_snapshot(snapshot), capabilities_snapshot=snapshot,
        context_window=rich.context_window or poor.context_window,
        installed=rich.installed or poor.installed, source=existing.source,
    )


def categories_for_snapshot(snapshot: dict[str, Any] | None) -> tuple[str, ...]:
    normalized = normalize_snapshot(snapshot)
    has_structured_metadata = bool(
        normalized.get("tasks")
        or normalized.get("input_modalities")
        or normalized.get("output_modalities")
        or normalized.get("capabilities")
    )
    if not has_structured_metadata:
        return ()
    return tuple(surface for surface in CATALOG_SURFACES if snapshot_supports_surface(snapshot, surface))


def load_ollama_catalog_rows() -> list[dict[str, Any]]:
    from row_bot.models import list_local_models
    from row_bot.providers.ollama import ollama_catalog_rows

    started = time.perf_counter()
    local = list_local_models()
    metadata = _probe_ollama_show_metadata(local)
    rows = ollama_catalog_rows(
        local,
        [],
        metadata_by_model=metadata,
    )
    logger.info(
        "perf: ollama catalog rows loaded in %.3fs (daemon_models=%d show_metadata=%d rows=%d)",
        time.perf_counter() - started,
        len(local),
        len(metadata),
        len(rows),
    )
    return rows


def ollama_reported_snapshot(model_id: str) -> dict[str, Any]:
    """What Ollama's /api/show says one model does, as a capability snapshot; {} when Ollama doesn't answer."""
    from row_bot.providers.ollama import ollama_model_info

    metadata = _probe_ollama_show_metadata([model_id]).get(model_id)
    if not metadata:
        return {}
    return ollama_model_info(model_id, installed=True, context_window=int(metadata.get("context_window") or 0),
                             metadata=metadata).capability_snapshot()


def _unique_ordered(values: Iterable[str]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for value in values:
        item = str(value or "").strip()
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def _probe_ollama_show_metadata(model_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    try:
        from row_bot.models import _ollama_client, _ollama_reachable
    except Exception:
        return {}
    if not _ollama_reachable():
        return {}
    client = _ollama_client()
    if client is None:
        return {}
    results: dict[str, dict[str, Any]] = {}
    for model_id in _unique_ordered(model_ids):
        try:
            raw = client.show(model_id)
        except Exception:
            continue
        metadata = _normalize_ollama_show_response(raw)
        if metadata:
            results[model_id] = metadata
    return results


def _normalize_ollama_show_response(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        data = dict(raw)
    elif hasattr(raw, "model_dump"):
        try:
            data = dict(raw.model_dump())
        except Exception:
            data = {}
    else:
        data = {
            key: getattr(raw, key)
            for key in ("details", "modelinfo", "capabilities", "parameters", "template")
            if hasattr(raw, key)
        }
    metadata: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            for subkey, subvalue in value.items():
                metadata[f"{key}_{subkey}"] = subvalue
        else:
            metadata[key] = value
    modelinfo = data.get("modelinfo") if isinstance(data.get("modelinfo"), dict) else {}
    context = modelinfo.get("general.context_length") or modelinfo.get("llama.context_length")
    if context:
        metadata["context_window"] = context
    return metadata


_VERSION = re.compile(r"\d+(?:\.\d+)*")


def newest_first(display_name: str) -> tuple[str, tuple[int, ...], str]:
    """A model name's place in its provider's list: by family, the newest version first.

    "GPT-6.2 Sol" comes before "GPT-5.6 Luna"; a name without a number keeps
    its alphabetical place.
    """
    name = display_name.casefold()
    match = _VERSION.search(name)
    if match is None:
        return name, (), ""
    # Negated so a higher version sorts first; the trailing 1 puts 6.2 before 6.
    version = tuple(-int(part) for part in match.group().split(".")) + (1,)
    return name[:match.start()], version, name[match.end():]


def build_saved_model_catalog_rows(
    *,
    cloud_cache: dict[str, dict[str, Any]],
    ollama_rows: Iterable[dict[str, Any]],
    provider_config: dict[str, Any],
) -> list[CatalogModelRow]:
    """Compose only supplied saved metadata, without runtime or credential reads.

    Unlike the interactive catalog, missing capabilities stay unknown and
    subscription fallbacks, curated models and runtime probes are not consulted.
    This is a passive projection of the existing catalog, not another catalog.
    Rows for one model from several sources merge, the richer metadata leading.
    """
    from row_bot.providers.catalog import split_model_cache_key
    from row_bot.providers.custom import normalize_custom_endpoint

    rows: dict[str, CatalogModelRow] = {}

    def add(provider: str, model: str, info: dict[str, Any], *, label: str = "", local: bool = False) -> None:
        if not isinstance(provider, str) or not isinstance(model, str) or not provider or not model:
            return
        snapshot = info.get("capabilities_snapshot")
        snapshot = snapshot if isinstance(snapshot, dict) else info
        normalized = normalize_snapshot(snapshot)
        # Model metadata is advisory: never infer a working runtime from a cache.
        definition = get_provider_definition(provider)
        ref = model_ref(provider, model)
        try:
            context = _positive_int(info.get("context_window") or info.get("ctx"))
        except (OverflowError, ValueError):
            context = 0
        rows[ref] = _merged_row(rows.get(ref), CatalogModelRow(
            provider_id=provider, model_id=model, selection_ref=ref,
            display_name=next((value for value in (info.get("display_name"), info.get("label")) if isinstance(value, str) and value), model),
            provider_display_name=label or (definition.display_name if definition else provider),
            categories=categories_for_snapshot(normalized), capabilities_snapshot=normalized,
            context_window=context, runtime_ready=False, configured=False,
            installed=info.get("installed") is True if local else False,
            source="saved_catalog",
        ))

    for key, info in cloud_cache.items():
        if not isinstance(info, dict):
            continue
        provider, model = split_model_cache_key(key)
        add(info.get("provider") or provider or "", model, info)
    providers = provider_config.get("providers", {})
    for provider, entry in providers.items() if isinstance(providers, dict) else ():
        cache = entry.get("catalog_cache") if isinstance(entry, dict) else None
        models = cache.get("models") if isinstance(cache, dict) else None
        for info in models if isinstance(models, list) else ():
            if isinstance(info, dict):
                add(provider, info.get("model_id") or info.get("id") or "", info)
    for endpoint in provider_config.get("custom_endpoints", []):
        if not isinstance(endpoint, dict):
            continue
        try:
            endpoint = normalize_custom_endpoint(endpoint)
        except (ValueError, TypeError, OverflowError):
            continue
        for info in endpoint.get("models", []):
            add(endpoint["provider_id"], info.get("model_id") or info.get("id") or "", info,
                label=endpoint["display_name"])
    for info in ollama_rows:
        if isinstance(info, dict):
            add("ollama", info.get("model_id") or "", info, local=True)
    return sorted(rows.values(), key=lambda row: (
        row.provider_display_name.casefold(), newest_first(row.display_name), row.provider_id, row.model_id,
    ))


def project_saved_catalog_readiness(rows: Iterable[CatalogModelRow]) -> list[CatalogModelRow]:
    """Apply the availability rules using local status and saved metadata.

    A cached cloud row means catalog presence, not a verified provider response.
    Status reads must not refresh tokens or contact provider runtimes.
    """
    statuses = _provider_status_by_id()
    projected = []
    for row in rows:
        assessed = _catalog_row(
            provider_id=row.provider_id, model_id=row.model_id,
            display_name=row.display_name, categories=row.categories,
            capabilities_snapshot=row.capabilities_snapshot,
            provider_status=statuses, context_window=row.context_window,
            installed=row.installed if row.provider_id == "ollama" else True,
            downloadable=False, source=row.source, risk_label=row.risk_label,
        )
        projected.append(replace(assessed, provider_display_name=row.provider_display_name, offered=row.offered))
    return projected


def waits_for_first_check(row: Any) -> bool:
    """A server's model Row-Bot has not checked yet: not ready, and still a choice, as its first message runs
    the check (``custom.check_before_first_use``)."""
    return bool(row.configured and row.installed and row.status_reason == CUSTOM_ENDPOINT_NOT_CHECKED_REASON)


def picker_options(
    rows: Iterable[Any], surface: str, current: str = "", *, favourites: Collection[str] | None = None,
) -> list[dict[str, Any]]:
    """The one model list and availability rule for every picker and save check.

    A picker lists your starred models that can do its job and its current
    value; a provider with none starred for the job (a new profile, a provider
    just connected) lists every ready model of its that can do it. A starred
    model without saved capability metadata stays listed, unavailable with a
    reason to refresh, instead of vanishing. Rows must carry readiness
    (``project_saved_catalog_readiness``); nothing here reads a provider.
    ``favourites`` defaults to the saved stars.
    """
    if favourites is None:
        from row_bot.providers.model_visibility import read_model_visibility

        favourites = read_model_visibility().favourites
    starred = set(favourites)
    rows = list(rows)

    def starred_for_job(row: Any) -> bool:
        return row.selection_ref in starred and (surface in row.categories or not row.categories)

    # A star keeps its provider's list to the starred ones.
    choosing = {row.provider_id for row in rows if starred_for_job(row)}
    # Each provider is named once for the whole list, not once per model.
    names: dict[str, str] = {}
    # Where each runs and how it is paid for, too: only Ollama has models in more than one place (its own cloud's).
    places: dict[tuple[str, bool], tuple[str, str | None]] = {}
    options = []
    for row in rows:
        known = bool(row.categories)
        usable = row.runtime_ready or (surface == "chat" and waits_for_first_check(row))
        listed = (starred_for_job(row) or (row.offered and surface == "chat")
                  or (row.provider_id not in choosing and known and surface in row.categories
                      and row.configured and usable and row.installed))
        if row.selection_ref != current and (not listed or (known and surface not in row.categories)):
            continue
        unavailable, reason = None, ""
        if not row.configured:
            unavailable, reason = "configuration_required", row.status_reason
        elif not known:
            unavailable, reason = "metadata_missing", MISSING_METADATA_REASON
        elif surface not in row.categories:
            unavailable, reason = "unavailable", f"This model can't be used for {surface}."
        elif not (usable and row.installed):
            unavailable, reason = "unavailable", row.status_reason
        if row.provider_id not in names:
            names[row.provider_id] = provider_display_label(row.provider_id)
        place = (row.provider_id, row.provider_id == "ollama" and is_ollama_cloud_offload_model(row.model_id))
        if place not in places:
            places[place] = (where_a_model_runs(row.selection_ref)[0],
                             provider_billing(row.provider_id, row.model_id))
        options.append({
            "selection_ref": row.selection_ref, "provider_id": row.provider_id,
            "label": format_model_choice_label(row.provider_id, row.model_id, row.display_name, include_icon=False,
                                               provider_label=names[row.provider_id])[:256],
            "source": row.source[:80], "available": unavailable is None,
            "unavailable_reason": unavailable, "reason": reason[:256],
            "context_window": row.context_window or None, "billing": places[place][1],
            "execution_location": places[place][0],
            # It can't use tools: chat only (I15).
            "chat_only": row.runtime_mode == "chat_only",
        })
    return options


def _catalog_row(
    *,
    provider_id: str,
    model_id: str,
    display_name: str,
    categories: tuple[str, ...],
    capabilities_snapshot: dict[str, Any],
    provider_status: dict[str, dict[str, Any]],
    context_window: int,
    installed: bool,
    downloadable: bool,
    source: str,
    risk_label: str,
    availability: str = "",
) -> CatalogModelRow:
    definition = get_provider_definition(provider_id)
    status = provider_status.get(provider_id, {})
    ref = model_ref(provider_id, model_id)
    configured = bool(status.get("configured")) if status else provider_id == "ollama" or provider_id.startswith("custom_openai_")
    if provider_id == "ollama":
        configured = str(status.get("source") or "") != "not_running" if status else True
    runtime_ready = configured and installed
    status_reason = ""
    if not configured:
        status_reason = "Connect this provider before using this model."
    elif not installed:
        status_reason = "This model is not currently available from the provider."
    if provider_id == "codex" and not bool(status.get("runtime_enabled")):
        runtime_ready = False
        # A sign-in that is saved but can't be used now (unreadable, expired or refused): sign in again (W3).
        if configured:
            status_reason = "Row-Bot can't use your ChatGPT sign-in right now. Sign in again in Settings › Models."
    if provider_id == "chatgpt_siwc" and not bool(status.get("runtime_enabled")):
        runtime_ready = False
        if configured:
            status_reason = str(status.get("token_health_detail") or "Sign in again in Settings › Models.")
    if provider_id == "claude_subscription" and not bool(status.get("runtime_enabled")):
        runtime_ready = False
        status_reason = "Set up Claude in Settings › Models: it runs Claude Code on this computer."
    if configured and status.get("key_refused"):
        # The provider refused the saved key at its last model list (O4): its models can't run until it's fixed.
        from row_bot.providers.status import key_refused_words, short_provider_name

        runtime_ready = False
        status_reason = key_refused_words(short_provider_name(definition.display_name if definition else provider_id))
    if provider_id == "xai_oauth" and not bool(status.get("runtime_enabled")):
        runtime_ready = False
        status_reason = "xAI Grok runtime needs a Row-Bot OAuth connection."
    if "chat" in categories and runtime_ready:
        runtime_ready, availability, status_reason = _catalog_runtime_summary(
            provider_id=provider_id,
            model_id=model_id,
            snapshot=capabilities_snapshot,
            context_window=context_window,
            availability=availability,
            status_reason=status_reason,
        )
    return CatalogModelRow(
        provider_id=provider_id,
        model_id=model_id,
        display_name=display_name,
        selection_ref=ref,
        provider_display_name=definition.display_name if definition else provider_id,
        provider_icon=definition.icon if definition else "",
        categories=categories,
        capabilities_snapshot=dict(capabilities_snapshot),
        context_window=_positive_int(context_window),
        runtime_ready=runtime_ready,
        configured=configured,
        installed=installed,
        downloadable=downloadable,
        source=source,
        risk_label=risk_label,
        status_reason=status_reason,
        availability=availability,
        runtime_mode=availability if availability in {"agent", "chat_only", "blocked"} else "",
    )


def _catalog_runtime_summary(
    *,
    provider_id: str,
    model_id: str,
    snapshot: dict[str, Any],
    context_window: int,
    availability: str,
    status_reason: str,
) -> tuple[bool, str, str]:
    normalized = normalize_snapshot(snapshot)
    transport = normalized.get("transport") or ""
    output_modalities = normalized.get("output_modalities") or set()
    tool_calling = normalized.get("tool_calling")
    if output_modalities and "text" not in output_modalities:
        return False, availability or "blocked", "Model does not produce text output."
    if transport and transport not in _CATALOG_AGENT_TRANSPORTS:
        return False, availability or "blocked", f"Transport {transport} is not supported for chat."
    if context_window and context_window < _CHAT_ONLY_MIN_CONTEXT:
        return False, availability or "blocked", "Context window is too small for chat."
    if provider_id.startswith("custom_openai_"):
        try:
            from row_bot.providers.custom import custom_probe_for_model

            probe = custom_probe_for_model(provider_id, model_id)
        except Exception:
            probe = {}
        # Chat readiness needs the endpoint's own check to have answered a chat: an
        # endpoint not checked yet is not ready, as its model can't be used until it is.
        # Row-Bot's own pinned models are known to run tools (R9): one not checked yet is ready.
        from row_bot import local_runtime

        if not probe and provider_id != local_runtime.PROVIDER_ID:
            return False, "", CUSTOM_ENDPOINT_NOT_CHECKED_REASON
        if not probe:
            if context_window and context_window < _AGENT_MODE_MIN_CONTEXT:
                return True, availability or "chat_only", "Chat Only: tools and actions are off."
            return True, "agent", status_reason
        if probe.get("chat_ok") is not True:
            return False, "blocked", CUSTOM_ENDPOINT_CHECK_FAILED_REASON
        if context_window and context_window < _AGENT_MODE_MIN_CONTEXT:
            return True, availability or "chat_only", "Chat Only: tools and actions are off."
        if probe.get("tool_calling") is True and probe.get("tool_round_trip") is True:
            return True, "agent", status_reason
        return True, "chat_only", "Chat Only: endpoint probe did not verify a tool round trip."
    if context_window and context_window < _AGENT_MODE_MIN_CONTEXT:
        return True, availability or "chat_only", "Chat Only: tools and actions are off."
    if provider_id in {"openrouter", "requesty"} and tool_calling is not True:
        return True, availability or "chat_only", "Chat Only: tools and actions are off."
    if tool_calling is False:
        return True, availability or "chat_only", "Chat Only: tools and actions are off."
    if provider_id in _CATALOG_TRUSTED_AGENT_PROVIDERS or tool_calling is True:
        return True, availability or "agent", status_reason
    return True, availability or "chat_only", "Chat Only: tools and actions are off."


def _provider_status_by_id() -> dict[str, dict[str, Any]]:
    statuses: dict[str, dict[str, Any]] = {}
    try:
        from row_bot.providers.auth_store import provider_secret_status
        from row_bot.providers.catalog import list_provider_definitions
        from row_bot.providers.model_catalog_cache import read_model_catalog_cache
        from row_bot.providers.runtime import provider_status
        from row_bot.providers.status import _key_refused

        # The key each provider refused at its last model list (T10), read from the saved catalog itself:
        # client_status's view of it is built from these rows.
        refused = {key: str(value.get("refused_key") or "")
                   for key, value in read_model_catalog_cache(allow_runtime_bootstrap=False).provider_status.items()
                   if isinstance(value, dict)}

        for definition in list_provider_definitions():
            provider_id = str(definition.id)
            if provider_id == "ollama":
                statuses[provider_id] = {
                    "provider_id": provider_id,
                    "configured": True,
                    "runtime_enabled": True,
                    "source": "catalog_cache",
                }
                continue
            if provider_id in {"codex", "chatgpt_siwc", "claude_subscription", "xai_oauth"}:
                try:
                    statuses[provider_id] = dict(provider_status(provider_id, refresh_tokens=False) or {})
                except TypeError:
                    statuses[provider_id] = dict(provider_status(provider_id) or {})
                except Exception:
                    statuses[provider_id] = {"provider_id": provider_id, "configured": False, "runtime_enabled": False}
                continue
            status = dict(provider_secret_status(provider_id, "api_key") or {})
            status["provider_id"] = provider_id
            status["runtime_enabled"] = bool(status.get("configured"))
            status["key_refused"] = _key_refused(status, refused.get(provider_id))
            statuses[provider_id] = status
    except Exception:
        logger.debug("Could not build lightweight provider status map for catalog", exc_info=True)
    try:
        from row_bot.providers.custom import list_custom_endpoints

        for endpoint in list_custom_endpoints():
            if not isinstance(endpoint, dict):
                continue
            provider_id = str(endpoint.get("provider_id") or "")
            if not provider_id:
                continue
            statuses[provider_id] = {
                "provider_id": provider_id,
                "configured": bool(endpoint.get("enabled", True)),
                "runtime_enabled": bool(endpoint.get("enabled", True)),
                "source": "custom_endpoint",
            }
    except Exception:
        pass
    return statuses
