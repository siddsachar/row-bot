from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from row_bot.providers.catalog import get_provider_definition, infer_provider_id
from row_bot.providers.models import TransportMode
from row_bot.providers.presets import get_preset, preset_endpoint
from row_bot.providers.selection import model_ref, parse_model_ref, provider_display_label, provider_icon_label


@dataclass(frozen=True)
class ResolvedProviderConfig:
    selection_ref: str
    provider_id: str
    model_id: str
    runtime_model: str
    provider_display_name: str
    provider_icon: str = ""
    transport: TransportMode = TransportMode.OPENAI_CHAT
    base_url: str = ""
    execution_location: str = "remote"
    risk_label: str = "api_key"
    source: str = "inferred"
    endpoint_id: str = ""
    endpoint: dict[str, Any] = field(default_factory=dict)


def resolve_provider_config(
    value: str,
    provider_id: str | None = None,
    *,
    allow_legacy_local: bool = True,
) -> ResolvedProviderConfig:
    raw = str(value or "").strip()
    parsed = parse_model_ref(raw)
    if parsed:
        parsed_provider, model_id = parsed
        provider = provider_id or parsed_provider
        source = "provider_ref"
    else:
        model_id = raw
        provider = provider_id or infer_provider_id(model_id)
        source = "explicit_provider" if provider_id else "inferred"
        if not provider:
            if not allow_legacy_local:
                raise ValueError(
                    f"Provider is required for model '{model_id}'. Select a provider-backed model "
                    "instead of relying on implicit OpenRouter routing."
                )
            provider = "local"
            source = "legacy_local"

    provider = "ollama" if provider == "local" else str(provider or "")
    if not provider or not model_id:
        raise ValueError("Model selection is missing a provider or model id.")

    if provider.startswith("custom_openai_"):
        return _resolve_custom_openai(provider, model_id, source)

    definition = get_provider_definition(provider)
    transport = definition.default_transport if definition else TransportMode.OLLAMA_CHAT if provider == "ollama" else TransportMode.OPENAI_CHAT
    base_url = definition.base_url if definition else ""
    risk_label = definition.risk_label if definition else ("local_private" if provider == "ollama" else "api_key")
    if provider in {"opencode_zen", "opencode_go"}:
        try:
            from row_bot.providers.opencode import opencode_base_url, opencode_known_route

            base_url = opencode_base_url(provider)
            route = opencode_known_route(provider, model_id)
            if route:
                transport = route.transport
        except Exception:
            pass
    if provider == "ollama":
        try:
            from row_bot.providers.ollama import is_ollama_cloud_offload_model

            if is_ollama_cloud_offload_model(model_id):
                risk_label = "cloud_provider"
        except Exception:
            pass
    execution_location = "local" if risk_label == "local_private" else "remote"
    preset = get_preset(provider)
    return ResolvedProviderConfig(
        selection_ref=model_ref(provider, model_id),
        provider_id=provider,
        model_id=model_id,
        runtime_model=model_id,
        provider_display_name=definition.display_name if definition else provider_display_label(provider),
        provider_icon=definition.icon if definition else provider_icon_label(provider),
        transport=transport,
        base_url=base_url,
        execution_location=execution_location,
        risk_label=risk_label,
        source=source,
        endpoint=preset_endpoint(preset) if preset else {},
    )


def where_it_runs(resolved: Any) -> str:
    """Where the model runs, as far as Row-Bot knows: ``local`` only for this computer, ``cloud`` only for a
    known cloud provider, and ``remote`` for a server the person connected, wherever that is."""
    from row_bot.browser.addresses import url_host_kind

    location = getattr(resolved, "execution_location", None)
    location = str(getattr(location, "value", location) or "")
    provider = str(getattr(resolved, "provider_id", "") or "")
    if provider == "local":  # A model saved before models named their provider: Ollama runs it.
        provider, location = "ollama", "local"
    if provider.startswith("custom_openai_"):
        # Marked local means private, which may be another computer on the person's network; an address here
        # that the person marked remote passes documents on.
        here = url_host_kind(getattr(resolved, "base_url", "")) == "this_computer"
        return "local" if here and location == "local" else "remote"
    if location == "local" and provider == "ollama":
        from row_bot.hosting import docker_host
        from row_bot.models import _ollama_endpoint_parts

        host = _ollama_endpoint_parts()[0]
        here = url_host_kind(f"http://{f'[{host}]' if ':' in host else host}") == "this_computer"
        return "local" if here or host == docker_host() else "remote"
    if location == "local":
        return "local"
    known = get_provider_definition(provider) is not None
    return "cloud" if known and location in {"remote", "cloud"} else "unknown"


def server_it_runs_on(resolved: Any, *, address: bool = True) -> tuple[str, str]:
    """``where_it_runs`` and, for a server the person connected, what to call that server. Ollama elsewhere has
    only its address for a name; ``address=False`` leaves it out of words that are kept or that a model reads."""
    where = where_it_runs(resolved)
    if where != "remote":
        return where, ""
    if resolved.provider_id in {"ollama", "local"}:  # Its name says this computer; the person set the address.
        from row_bot.models import _ollama_endpoint_parts

        return where, _ollama_endpoint_parts()[0][:128] if address else "Ollama on another computer"
    return where, str(getattr(resolved, "provider_display_name", "") or "")[:128]


def where_a_model_runs(selection_ref: str) -> tuple[str, str]:
    """``server_it_runs_on`` for a chosen model. Whatever tells the person where their words go asks here."""
    try:
        return server_it_runs_on(resolve_provider_config(selection_ref))
    except Exception:  # A saved choice can name anything, and its endpoint may be gone.
        return "unknown", ""


def who_reads_it(selection_ref: str) -> dict[str, str]:
    """Where a chosen model runs, and the name of whoever gets what it is sent: the person's server, the
    provider, or the provider's own cloud."""
    where, server = where_a_model_runs(selection_ref)
    parsed = parse_model_ref(selection_ref)
    provider = parsed[0] if parsed else ""
    if provider in {"ollama", "local"}:
        server = server and f"Ollama on {server}"
        provider = "ollama_cloud" if where == "cloud" else provider
    return {"provider": (server or provider_display_label(provider))[:120], "execution_location": where}


def _resolve_custom_openai(provider: str, model_id: str, source: str) -> ResolvedProviderConfig:
    from row_bot.providers.custom import endpoint_id_from_provider_id, get_custom_endpoint

    endpoint = get_custom_endpoint(provider) or {}
    try:
        transport = TransportMode(str(endpoint.get("transport") or TransportMode.OPENAI_CHAT.value))
    except ValueError:
        transport = TransportMode.OPENAI_CHAT
    return ResolvedProviderConfig(
        selection_ref=model_ref(provider, model_id),
        provider_id=provider,
        model_id=model_id,
        runtime_model=model_id,
        provider_display_name=str(endpoint.get("display_name") or endpoint.get("name") or provider_display_label(provider)),
        provider_icon=provider_icon_label(provider),
        transport=transport,
        base_url=str(endpoint.get("base_url") or ""),
        execution_location=str(endpoint.get("execution_location") or "remote"),
        risk_label=str(endpoint.get("risk_label") or "custom_endpoint"),
        source=source,
        endpoint_id=endpoint_id_from_provider_id(provider),
        endpoint=dict(endpoint),
    )
