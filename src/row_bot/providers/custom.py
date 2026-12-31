from __future__ import annotations

import logging
import json
import re
import hashlib
import sqlite3
import threading
import time
import asyncio
import uuid
from dataclasses import dataclass, field, replace
from contextlib import contextmanager
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from row_bot.providers.auth_store import get_provider_secret
from row_bot.providers.catalog import model_info_from_metadata, model_info_to_cache_entry
from row_bot.providers.config import (load_provider_config, save_provider_config,
    provider_config_transaction, provider_config_revision, ProviderConfigError)
from row_bot.providers.models import AuthMethod, ModelInfo, ProviderDefinition, TransportMode
from row_bot.providers import endpoint_addresses

CUSTOM_OPENAI_PREFIX = "custom_openai_"
DEFAULT_CUSTOM_ENDPOINT_PROFILE = "generic_openai"
DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK = 32_768
TOOL_PROBE_MAX_TOKENS = 1024
TOOL_ROUND_TRIP_PROBE_MAX_TOKENS = 256
STREAMING_PROBE_MAX_TOKENS = 128
VISION_PROBE_MAX_TOKENS = 256
VISION_PROBE_IMAGE_DATA_URL = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)
logger = logging.getLogger(__name__)


CUSTOM_ENDPOINT_REASONING_DEFAULTS: dict[str, Any] = {
    "supports_reasoning_content": False,
    "supports_reasoning_replay": False,
    "reasoning_mode": "auto",
    "preserve_thinking": True,
}


class CustomEndpointModelRefreshResult(list):
    def __init__(
        self,
        infos: list[ModelInfo],
        *,
        default_reset: bool = False,
    ) -> None:
        super().__init__(infos)
        self.default_reset = bool(default_reset)


def _positive_int(value: Any, default: int = 0) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _reasoning_mode(value: Any, default: str = "auto") -> str:
    mode = str(value or default or "auto").strip().lower()
    return mode if mode in {"auto", "on", "off"} else "auto"


CUSTOM_ENDPOINT_PROFILES: dict[str, dict[str, Any]] = {
    "generic_openai": {
        "display_name": "OpenAI-compatible",
        "transport": TransportMode.OPENAI_CHAT.value,
        "system_message_mode": "system_first",
        "tool_history_mode": "native_required",
        "message_content_mode": "openai",
        "drop_unsupported_params": True,
        "supports_runtime_context_override": False,
        "context_param_name": "",
        "unknown_context_fallback": DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    },
    "omlx": {
        "display_name": "oMLX",
        "transport": TransportMode.OPENAI_CHAT.value,
        "system_message_mode": "system_first",
        "tool_history_mode": "native_required",
        "message_content_mode": "string_text",
        "drop_unsupported_params": True,
        "supports_runtime_context_override": False,
        "context_param_name": "",
        "unknown_context_fallback": DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    },
    "rapid_mlx": {
        "display_name": "Rapid-MLX",
        "transport": TransportMode.OPENAI_CHAT.value,
        "system_message_mode": "system_first",
        "tool_history_mode": "native_required",
        "message_content_mode": "openai",
        "drop_unsupported_params": True,
        "supports_runtime_context_override": False,
        "context_param_name": "",
        "unknown_context_fallback": DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    },
    "vllm": {
        "display_name": "vLLM",
        "transport": TransportMode.OPENAI_CHAT.value,
        "system_message_mode": "system_first",
        "tool_history_mode": "native_required",
        "message_content_mode": "openai",
        "drop_unsupported_params": True,
        "supports_runtime_context_override": False,
        "context_param_name": "",
        "unknown_context_fallback": DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    },
    "lmstudio": {
        "display_name": "LM Studio",
        "transport": TransportMode.OPENAI_CHAT.value,
        "system_message_mode": "system_first",
        "tool_history_mode": "native_required",
        "message_content_mode": "string_text",
        "drop_unsupported_params": True,
        "supports_runtime_context_override": False,
        "context_param_name": "",
        "unknown_context_fallback": DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    },
    "llama_cpp": {
        "display_name": "llama.cpp",
        "transport": TransportMode.OPENAI_CHAT.value,
        "system_message_mode": "system_first",
        "tool_history_mode": "native_required",
        "message_content_mode": "string_text",
        "drop_unsupported_params": True,
        "supports_runtime_context_override": False,
        "context_param_name": "",
        "unknown_context_fallback": DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    },
    "localai": {
        "display_name": "LocalAI",
        "transport": TransportMode.OPENAI_CHAT.value,
        "system_message_mode": "system_first",
        "tool_history_mode": "native_required",
        "message_content_mode": "openai",
        "drop_unsupported_params": True,
        "supports_runtime_context_override": False,
        "context_param_name": "",
        "unknown_context_fallback": DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    },
    "litellm": {
        "display_name": "LiteLLM",
        "transport": TransportMode.OPENAI_CHAT.value,
        "system_message_mode": "system_first",
        "tool_history_mode": "native_required",
        "message_content_mode": "openai",
        "drop_unsupported_params": True,
        "supports_runtime_context_override": False,
        "context_param_name": "",
        "unknown_context_fallback": DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    },
    "sglang": {
        "display_name": "SGLang",
        "transport": TransportMode.OPENAI_CHAT.value,
        "system_message_mode": "system_first",
        "tool_history_mode": "native_required",
        "message_content_mode": "openai",
        "drop_unsupported_params": True,
        "supports_runtime_context_override": False,
        "context_param_name": "",
        "unknown_context_fallback": DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    },
}


def custom_endpoint_profile(profile_id: str | None) -> dict[str, Any]:
    profile = str(profile_id or DEFAULT_CUSTOM_ENDPOINT_PROFILE).strip().lower()
    result = dict(CUSTOM_ENDPOINT_REASONING_DEFAULTS)
    result.update(CUSTOM_ENDPOINT_PROFILES.get(profile) or CUSTOM_ENDPOINT_PROFILES[DEFAULT_CUSTOM_ENDPOINT_PROFILE])
    if profile in {"llama_cpp", "lmstudio", "vllm", "sglang", "litellm", "rapid_mlx"}:
        result["supports_reasoning_content"] = True
    return result


def slugify_endpoint_id(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(value or "").strip().lower()).strip("-")
    return slug or "endpoint"


def custom_provider_id(endpoint_id: str) -> str:
    return f"{CUSTOM_OPENAI_PREFIX}{slugify_endpoint_id(endpoint_id)}"


def endpoint_id_from_provider_id(provider_id: str) -> str:
    provider_id = str(provider_id or "")
    if provider_id.startswith(CUSTOM_OPENAI_PREFIX):
        return provider_id.removeprefix(CUSTOM_OPENAI_PREFIX)
    return slugify_endpoint_id(provider_id)


def is_custom_openai_provider(provider_id: str | None) -> bool:
    return str(provider_id or "").startswith(CUSTOM_OPENAI_PREFIX)


def normalize_custom_endpoint(endpoint: dict[str, Any]) -> dict[str, Any]:
    endpoint_id = slugify_endpoint_id(str(endpoint.get("id") or endpoint.get("name") or "endpoint"))
    base_url = str(endpoint.get("base_url") or endpoint.get("url") or "").rstrip("/")
    name = str(endpoint.get("name") or endpoint.get("display_name") or endpoint_id)
    profile = str(endpoint.get("profile") or endpoint.get("compatibility_profile") or DEFAULT_CUSTOM_ENDPOINT_PROFILE).strip().lower()
    profile_defaults = custom_endpoint_profile(profile)
    transport = str(endpoint.get("transport") or profile_defaults.get("transport") or TransportMode.OPENAI_CHAT.value)
    speaks_messages = transport == TransportMode.ANTHROPIC_MESSAGES.value
    if speaks_messages:
        base_url = base_url.removesuffix("/v1")  # Anthropic's SDK adds it; a gateway may give either.
    execution_location = str(endpoint.get("execution_location") or endpoint.get("privacy") or "remote")
    # Always from where it runs: a server changed to "remote" never keeps an earlier "private" label.
    risk_label = "local_private" if execution_location == "local" else "custom_endpoint"
    unknown_context_fallback = max(
        _positive_int(endpoint.get("unknown_context_fallback")),
        _positive_int(profile_defaults.get("unknown_context_fallback")),
        DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK,
    )
    system_message_mode = str(
        endpoint.get("system_message_mode")
        or profile_defaults.get("system_message_mode")
        or "system_first"
    )
    if profile == "litellm" and system_message_mode == "provider_default":
        system_message_mode = "system_first"
    supports_runtime_context_override = bool(
        endpoint.get("supports_runtime_context_override", profile_defaults.get("supports_runtime_context_override", False))
    )
    context_param_name = str(endpoint.get("context_param_name") or profile_defaults.get("context_param_name") or "")
    if profile in {"llama_cpp", "rapid_mlx"} or (
        profile in {"vllm", "sglang"} and context_param_name in {"max_model_len", "context_length"}
    ):
        supports_runtime_context_override = False
        context_param_name = ""

    normalized = {
        "id": endpoint_id,
        "provider_id": custom_provider_id(endpoint_id),
        "name": name,
        "display_name": name,
        "base_url": base_url,
        "profile": profile if profile in CUSTOM_ENDPOINT_PROFILES else DEFAULT_CUSTOM_ENDPOINT_PROFILE,
        "transport": transport,
        "auth_required": bool(endpoint.get("auth_required", bool(endpoint.get("api_key")))),
        "api_key_header": str(endpoint.get("api_key_header") or "Authorization"),
        "execution_location": execution_location,
        "risk_label": risk_label,
        "enabled": bool(endpoint.get("enabled", True)),
        "capability_probe": bool(endpoint.get("capability_probe", True)),
        "source_confidence": str(endpoint.get("source_confidence") or "user_configured"),
        "system_message_mode": system_message_mode,
        "tool_history_mode": _normalize_tool_history_mode(
            endpoint.get("tool_history_mode") or profile_defaults.get("tool_history_mode") or "native_required"
        ),
        "message_content_mode": str(endpoint.get("message_content_mode") or profile_defaults.get("message_content_mode") or "openai"),
        "drop_unsupported_params": bool(endpoint.get("drop_unsupported_params", profile_defaults.get("drop_unsupported_params", True))),
        "supports_runtime_context_override": supports_runtime_context_override,
        "context_param_name": context_param_name,
        "unknown_context_fallback": unknown_context_fallback,
        "supports_reasoning_content": bool(endpoint.get("supports_reasoning_content", profile_defaults.get("supports_reasoning_content", False))),
        "supports_reasoning_replay": bool(endpoint.get("supports_reasoning_replay", profile_defaults.get("supports_reasoning_replay", False))),
        "reasoning_mode": _reasoning_mode(endpoint.get("reasoning_mode"), str(profile_defaults.get("reasoning_mode") or "auto")),
        "preserve_thinking": bool(endpoint.get("preserve_thinking", profile_defaults.get("preserve_thinking", True))),
    }
    thinking_budget = _positive_int(endpoint.get("thinking_budget"))
    if thinking_budget:
        normalized["thinking_budget"] = thinking_budget
    effort = str(endpoint.get("reasoning_effort") or "").strip().lower()
    if re.fullmatch(r"[a-z]{1,16}", effort):
        normalized["reasoning_effort"] = effort  # The endpoint's own reasoning effort (low, medium, high, ...).
    manual = endpoint.get("manual_capabilities")
    if isinstance(manual, dict):
        normalized["manual_capabilities"] = dict(manual)
    if speaks_messages:
        # Its own field: an endpoint saved before it existed says "Authorization" and sends x-api-key.
        normalized["key_as_bearer"] = endpoint.get("key_as_bearer") is True
        normalized["api_key_header"] = "Authorization" if normalized["key_as_bearer"] else "x-api-key"
    model_names = endpoint.get("model_names")
    if isinstance(model_names, list) and model_names:
        normalized["model_names"] = [str(name) for name in model_names]
    headers = endpoint.get("headers")
    if isinstance(headers, dict):
        normalized["headers"] = {str(k): str(v) for k, v in headers.items()}
    models = endpoint.get("models")
    if isinstance(models, list):
        normalized["models"] = [dict(item) for item in models if isinstance(item, dict)]
    last_probe = endpoint.get("last_probe")
    if isinstance(last_probe, dict):
        normalized["last_probe"] = dict(last_probe)
    model_probes = endpoint.get("model_probes")
    if isinstance(model_probes, dict):
        kept = [(str(key), dict(value)) for key, value in model_probes.items() if isinstance(value, dict)]
        normalized["model_probes"] = dict(kept[-MODEL_PROBES_KEPT:])
    extra_body = endpoint.get("extra_body")
    if isinstance(extra_body, dict):
        normalized["extra_body"] = dict(extra_body)
    scope = endpoint.get("credential_scope")
    if isinstance(scope, str) and re.fullmatch(r"[a-f0-9]{32}", scope):
        normalized["credential_scope"] = scope
    if endpoint.get("managed") in MANAGED_SERVERS:
        normalized["managed"] = str(endpoint["managed"])
    allowed_origin = endpoint.get(endpoint_addresses.ALLOWED_ORIGIN)
    if isinstance(allowed_origin, str) and allowed_origin:
        normalized[endpoint_addresses.ALLOWED_ORIGIN] = allowed_origin
    return normalized


# Local servers Row-Bot runs itself, by owner (Learning's llama.cpp server for personal models, O75; the
# llama.cpp server of Run on this computer, E1). Such a server runs only while it is needed, on a loopback
# port with a key it is given at each start, so requests and probes ask its owner for the address and key
# each time (the owner starts it then).
MANAGED_SERVERS = {"learning": "row_bot.learning.training.llama_server", "local": "row_bot.local_runtime.server"}
# A server runs several models, so each keeps its own probe evidence (``model_probes``) beside the endpoint's
# last probe (checking one doesn't forget the others); the newest few are kept.
MODEL_PROBES_KEPT = 16


def managed_connection(endpoint: dict[str, Any] | None, *, start: bool = True) -> tuple[str, str] | None:
    """``(base_url, api_key)`` of a managed endpoint's server now (started when ``start``), or None:
    not a managed endpoint, or its server can't run."""

    owner = MANAGED_SERVERS.get(str((endpoint or {}).get("managed") or ""))
    if owner is None:
        return None
    import importlib

    found = importlib.import_module(owner).endpoint_connection(start=start)
    return (str(found[0]), str(found[1])) if found else None


def list_custom_endpoints() -> list[dict]:
    return [normalize_custom_endpoint(item) for item in load_provider_config().get("custom_endpoints", []) if isinstance(item, dict)]


MODELS_IN_USE_PROBED = 3


def models_in_use(endpoint_or_provider_id: str) -> list[str]:
    """The endpoint's models Row-Bot uses: the main model, then the chats' own, newest first. Probe checks
    these rather than whichever the server happens to list first (T64)."""
    import sys

    endpoint = get_custom_endpoint(endpoint_or_provider_id)
    if not endpoint:
        return []
    from row_bot.providers.selection import parse_model_ref

    refs: list[str] = []
    models = sys.modules.get("row_bot.models")  # Loaded in the app; never imported here.
    if models is not None:
        refs.append(str(models.get_current_model() or ""))
    threads = sys.modules.get("row_bot.threads")
    if threads is not None:
        try:
            with sqlite3.connect(threads.DB_PATH) as connection:
                refs += [str(row[0]) for row in connection.execute(
                    "SELECT model_override FROM thread_meta WHERE COALESCE(model_override, '') LIKE ? "
                    "ORDER BY updated_at DESC LIMIT 50", (f"model:{endpoint['provider_id']}:%",))]
        except sqlite3.Error:
            logger.debug("Chats' models couldn't be read for a probe", exc_info=True)
    found: list[str] = []
    for ref in refs:
        parsed = parse_model_ref(ref)
        if parsed and parsed[0] == endpoint["provider_id"] and parsed[1] not in found:
            found.append(parsed[1])
    return found[:MODELS_IN_USE_PROBED]


def get_custom_endpoint(endpoint_or_provider_id: str) -> dict[str, Any] | None:
    endpoint_id = endpoint_id_from_provider_id(endpoint_or_provider_id)
    for endpoint in list_custom_endpoints():
        if endpoint.get("id") == endpoint_id or endpoint.get("provider_id") == endpoint_or_provider_id:
            return endpoint
    return None


def list_custom_provider_definitions() -> list[ProviderDefinition]:
    definitions: list[ProviderDefinition] = []
    for endpoint in list_custom_endpoints():
        if not endpoint.get("enabled", True):
            continue
        try:
            transport = TransportMode(str(endpoint.get("transport") or TransportMode.OPENAI_CHAT.value))
        except ValueError:
            transport = TransportMode.OPENAI_CHAT
        definitions.append(ProviderDefinition(
            id=str(endpoint["provider_id"]),
            display_name=str(endpoint.get("display_name") or endpoint["id"]),
            auth_methods=(AuthMethod.API_KEY, AuthMethod.NONE),
            default_transport=transport,
            base_url=str(endpoint.get("base_url") or ""),
            risk_label=str(endpoint.get("risk_label") or "custom_endpoint"),
            supports_catalog=True,
            experimental=True,
            icon="↔",
        ))
    return definitions


def save_custom_endpoint(endpoint: dict, *, expected_revision: str | None = None,
                         validate: Callable[[], None] = lambda: None,
                         record_commit: Callable[[dict], None] | None = None,
                         manage_secret: bool = True) -> None:
    extra_body = endpoint.get("extra_body")
    if isinstance(extra_body, dict) and _extra_body_contains_credentials(extra_body):
        raise ValueError("Custom endpoint extra_body must not contain credentials or secrets.")
    with provider_config_transaction():
        validate()
        cfg = load_provider_config(strict=True)
        revision = provider_config_revision(cfg)
        if expected_revision is not None and revision != expected_revision:
            raise ProviderConfigError("revision_conflict")
        endpoints = cfg.get("custom_endpoints", [])
        secret = str(endpoint.get("api_key") or "")
        if not manage_secret and secret:
            raise ValueError("credential_action_required")
        normalized = normalize_custom_endpoint(endpoint)
        endpoint_id = normalized["id"]
        old = next((item for item in endpoints if isinstance(item, dict) and item.get("id") == endpoint_id), {})
        # Keep unknown canonical metadata; never copy renderer-owned private fields.
        replacement = {**old, **normalized}
        if not old:
            replacement["credential_scope"] = uuid.uuid4().hex
        elif "credential_scope" in old:
            replacement["credential_scope"] = old["credential_scope"]
        else:
            replacement.pop("credential_scope", None)
        for optional in ("thinking_budget", "model_names", endpoint_addresses.ALLOWED_ORIGIN):
            if optional in endpoint and optional not in normalized:
                replacement.pop(optional, None)
        if old and endpoint_configuration_revision(old) != endpoint_configuration_revision(replacement):
            replacement.pop("last_probe", None)
            replacement.pop("model_probes", None)
            replacement.pop("models", None)
        cfg["custom_endpoints"] = [item for item in endpoints if not isinstance(item, dict) or item.get("id") != endpoint_id] + [replacement]
        validate()
        if record_commit is not None:
            record_commit(cfg)
        if manage_secret and (secret or not normalized.get("auth_required")):
            from row_bot.providers.auth_store import replace_provider_api_key
            def prepare(staged):
                staged["custom_endpoints"] = cfg["custom_endpoints"]
                if record_commit is not None:
                    record_commit(staged)
            replace_provider_api_key(str(normalized["provider_id"]), secret or None, validate=validate, prepare_config=prepare)
        else:
            save_provider_config(cfg, expected_revision=revision)
    _models_changed()


def endpoint_configuration_revision(endpoint: dict) -> str:
    """Bind saved probe work to connection/configuration, excluding its outputs."""
    value = normalize_custom_endpoint(endpoint)
    value.pop("models", None)
    value.pop("last_probe", None)
    value.pop("model_probes", None)
    # Its name changes no connection: renamed, it keeps what its checks found (B204).
    value.pop("name", None)
    value.pop("display_name", None)
    if value.get("managed"):
        value.pop("base_url", None)  # the server's address now, which its owner gives at each request
    if value.get("managed") == "local":
        # Run on this computer sizes each model's window to this computer (its models list carries them), so a
        # new window, or the endpoint-wide one it used to save, keeps the same models' probe evidence.
        value.pop("manual_capabilities", None)
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class EndpointAuthorityError(ProviderConfigError):
    """A probe lost its reviewed target or caller authority; stop all requests."""


class EndpointKeyMissing(ValueError):
    """The endpoint needs an API key and none is saved."""


class EndpointModelListMissing(ValueError):
    """The server has no list of models, and none are named in the endpoint."""


def speaks_anthropic_messages(endpoint: dict[str, Any] | None) -> bool:
    """Whether a custom endpoint's API format is Anthropic Messages rather than OpenAI's."""
    return bool(endpoint) and endpoint.get("transport") == TransportMode.ANTHROPIC_MESSAGES.value


def _api_root(endpoint: dict[str, Any]) -> str:
    """The address an endpoint's own paths (``/models``, ``/messages``) follow."""
    base_url = str(endpoint["base_url"]).rstrip("/")
    return f"{base_url}/v1" if speaks_anthropic_messages(endpoint) else base_url


def key_rejected(error: BaseException) -> bool:
    """Whether the endpoint answered a request by refusing its key (401 or 403)."""

    import httpx

    return isinstance(error, httpx.HTTPStatusError) and error.response.status_code in {401, 403}


def _endpoint_probe_authority(endpoint: dict, headers: dict, validate: Callable[[], None]) -> Callable[[], None]:
    revision = endpoint_configuration_revision(endpoint)
    deadline = time.monotonic() + 120
    checks = 0
    def guard():
        nonlocal checks
        checks += 1
        if checks > 512 or time.monotonic() >= deadline:
            raise EndpointAuthorityError("provider_probe_limit")
        try:
            validate()
            current = get_custom_endpoint(endpoint["id"])
            if current is None or endpoint_configuration_revision(current) != revision or _custom_endpoint_headers(current) != headers:
                raise EndpointAuthorityError("revision_conflict")
        except EndpointAuthorityError:
            raise
        except Exception as exc:
            raise EndpointAuthorityError(getattr(exc, "code", "action_denied")) from None
    guard.remaining_seconds = lambda: max(0.0, min(deadline - time.monotonic(), getattr(validate, "remaining_seconds", lambda: 120.0)()))
    # Where this endpoint's requests may connect (H16); None: anywhere, as before.
    guard.connections = endpoint_addresses.connection_check(endpoint)
    return guard


def _endpoint_timeout(validate: Callable[[], None], maximum: float) -> float:
    validate()
    remaining = getattr(validate, "remaining_seconds", lambda: maximum)()
    if remaining <= 0:
        raise EndpointAuthorityError("provider_probe_limit")
    return min(maximum, remaining)


def _checked_probe_lines(lines, validate: Callable[[], None]):
    count = 0
    size = 0
    for line in lines:
        validate()
        count += 1
        size += len(line if isinstance(line, bytes) else str(line).encode("utf-8"))
        if count > 4096 or size > 1024 * 1024:
            raise EndpointAuthorityError("provider_probe_limit")
        yield line


def _probe_request(method: str, url: str, *, headers: dict, timeout: float,
                   validate: Callable[[], None], strict: bool = False,
                   json_body: dict | None = None, maximum_bytes: int = 8 * 1024 * 1024):
    """Strict client operations bound the complete body and cancel stalled reads.

    On a hosted server each connection is checked first (``endpoint_addresses``)."""
    import httpx
    connections = getattr(validate, "connections", None)
    if not strict:
        if connections is not None:
            with httpx.Client(event_hooks=connections.event_hooks()) as client:
                return client.request(method, url, headers=headers, json=json_body, timeout=timeout)
        if method == "GET":
            return httpx.get(url, headers=headers, timeout=timeout)
        return httpx.post(url, headers=headers, json=json_body, timeout=timeout)
    hooks = {} if connections is None else {"event_hooks": connections.event_hooks(asynchronous=True)}
    async def receive():
        duration = _endpoint_timeout(validate, timeout)
        try:
            async with asyncio.timeout(duration):
                async with httpx.AsyncClient(follow_redirects=False, **hooks) as client:
                    # Bound decoded content by requesting identity and rejecting
                    # encoded replies rather than expanding untrusted compressed data.
                    async with client.stream(method, url, headers={**headers, "Accept-Encoding": "identity"}, json=json_body,
                                             timeout=duration) as response:
                        response.raise_for_status()
                        if response.headers.get("content-encoding", "identity").lower() not in {"", "identity"}:
                            raise EndpointAuthorityError("provider_response_encoding_unsupported")
                        content = bytearray()
                        async for chunk in response.aiter_raw():
                            validate()
                            if len(content) + len(chunk) > maximum_bytes:
                                raise EndpointAuthorityError("provider_response_too_large")
                            content.extend(chunk)
                        validate()
                        return httpx.Response(response.status_code, content=bytes(content), request=response.request)
        except TimeoutError:
            raise EndpointAuthorityError("provider_probe_limit") from None
    return asyncio.run(receive())


@contextmanager
def _probe_stream(url: str, *, headers: dict, json_body: dict, timeout: float,
                  validate: Callable[[], None], strict: bool = False):
    import httpx
    if strict:
        response = _probe_request("POST", url, headers=headers, json_body=json_body, timeout=timeout,
                                  validate=validate, strict=True, maximum_bytes=1024 * 1024)
        try:
            yield response
        finally:
            response.close()
    elif (connections := getattr(validate, "connections", None)) is not None:
        with httpx.Client(event_hooks=connections.event_hooks()) as client:
            with client.stream("POST", url, headers=headers, json=json_body, timeout=timeout) as response:
                yield response
    else:
        with httpx.stream("POST", url, headers=headers, json=json_body, timeout=timeout) as response:
            yield response


def delete_custom_endpoint_configuration(endpoint_id: str, *, expected_revision: str,
                                         validate: Callable[[], None], record_commit: Callable[[dict], None]) -> None:
    """Remove an endpoint with its saved key, every copy of it; global selections stay. All or nothing: a keychain that
    refuses raises ``auth_store.KeyNotRemoved``, and the endpoint and its key are still there to remove again."""
    from row_bot.providers.auth_store import remove_every_api_key

    with provider_config_transaction():
        validate()
        cfg = load_provider_config(strict=True)
        if provider_config_revision(cfg) != expected_revision:
            raise ProviderConfigError("revision_conflict")
        endpoints = cfg["custom_endpoints"]
        if not any(isinstance(item, dict) and item.get("id") == endpoint_id for item in endpoints):
            raise ProviderConfigError("not_found")
        cfg["custom_endpoints"] = [item for item in endpoints if not isinstance(item, dict) or item.get("id") != endpoint_id]
        provider_id = custom_provider_id(endpoint_id)
        entry = cfg.get("providers", {}).pop(provider_id, None)
        validate()
        record_commit(cfg)
        put_back = remove_every_api_key(provider_id, entry if isinstance(entry, dict) else {})
        try:
            save_provider_config(cfg, expected_revision=expected_revision)
        except Exception:
            put_back()
            raise
    _models_changed()


def _extra_body_contains_credentials(value: Any) -> bool:
    secret_keys = {
        "authorization", "api_key", "api-key", "x-api-key", "access_token",
        "refresh_token", "password", "secret", "bearer",
    }
    if isinstance(value, dict):
        return any(
            str(key).strip().lower() in secret_keys or _extra_body_contains_credentials(nested)
            for key, nested in value.items()
        )
    if isinstance(value, list):
        return any(_extra_body_contains_credentials(item) for item in value)
    return False


def custom_endpoint_secret(endpoint_or_provider_id: str) -> str:
    endpoint = get_custom_endpoint(endpoint_or_provider_id)
    provider_id = str(endpoint.get("provider_id") if endpoint else endpoint_or_provider_id)
    return get_provider_secret(provider_id, "api_key")


def custom_endpoint_auth_missing_message(endpoint: dict[str, Any]) -> str:
    label = str(endpoint.get("display_name") or endpoint.get("id") or endpoint.get("provider_id") or "custom endpoint")
    return (
        f"Custom endpoint '{label}' requires an API key, but no key is available. "
        "Re-enter the key for this session or configure a secure keyring backend for persistent storage."
    )


def custom_endpoint_models(endpoint_or_provider_id: str) -> list[dict[str, Any]]:
    endpoint = get_custom_endpoint(endpoint_or_provider_id)
    if not endpoint:
        return []
    models = endpoint.get("models")
    return [dict(item) for item in models if isinstance(item, dict)] if isinstance(models, list) else []


def with_tool_choice(endpoint: dict[str, Any], probe: dict[str, Any]) -> dict[str, Any]:
    """What a check found, with the person's own Tool calling choice for this server (On or Off, not Auto) in
    place of what the check saw. A model that answered no chat stays unavailable."""
    found = dict(probe)
    choice = (endpoint.get("manual_capabilities") or {}).get("tool_calling")
    if type(choice) is bool and found.get("chat_ok") is True:
        found["tool_calling"] = found["tool_round_trip"] = choice
        _classify_probe_result(found)
    return found


def custom_probe_for_model(
    endpoint_or_provider_id: dict[str, Any] | str,
    model_id: str,
) -> dict[str, Any]:
    """Return persisted probe evidence only when it belongs to *model_id*."""
    endpoint = (
        normalize_custom_endpoint(endpoint_or_provider_id)
        if isinstance(endpoint_or_provider_id, dict)
        else get_custom_endpoint(endpoint_or_provider_id)
    )
    if not endpoint:
        return {}
    requested_model = str(model_id or "").strip()
    own = (endpoint.get("model_probes") or {}).get(requested_model) if requested_model else None
    if isinstance(own, dict) and own:
        return with_tool_choice(endpoint, own)
    probe = endpoint.get("last_probe")
    if not isinstance(probe, dict) or not probe:
        return {}
    if not requested_model:
        return {}
    probed_model = str(probe.get("model_id") or probe.get("vision_model") or "").strip()
    if probed_model:
        return with_tool_choice(endpoint, probe) if probed_model == requested_model else {}

    # Older probes did not record their model. Preserve them only when the
    # endpoint catalog cannot identify more than one possible target.
    model_ids = {
        str(item.get("model_id") or item.get("id") or "").strip()
        for item in endpoint.get("models", [])
        if isinstance(item, dict) and str(item.get("model_id") or item.get("id") or "").strip()
    }
    if len(model_ids) > 1:
        return {}
    if model_ids and requested_model not in model_ids:
        return {}
    return with_tool_choice(endpoint, probe)


def custom_model_cache_entries() -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    for endpoint in list_custom_endpoints():
        for item in custom_endpoint_models(str(endpoint["id"])):
            model_id = str(item.get("model_id") or item.get("id") or "")
            if not model_id:
                continue
            entry = dict(item)
            entry.setdefault("label", entry.get("display_name") or model_id)
            entry.setdefault("ctx", int(entry.get("context_window") or 0))
            entry.setdefault("provider", endpoint["provider_id"])
            entry.setdefault("risk_label", endpoint.get("risk_label") or "custom_endpoint")
            entries[model_id] = entry
    return entries


def refresh_custom_endpoint_models(endpoint_or_provider_id: str, *, validate: Callable[[], None] = lambda: None,
                                   record_commit: Callable[[dict], None] | None = None, strict: bool = False) -> list[ModelInfo]:
    endpoint = get_custom_endpoint(endpoint_or_provider_id)
    if not endpoint:
        raise ValueError("Custom endpoint not found.")
    if not endpoint.get("base_url"):
        raise ValueError("Custom endpoint is missing a base URL.")

    validate()
    headers = _custom_endpoint_headers(endpoint)
    guard = _endpoint_probe_authority(endpoint, headers, validate)
    guard()
    payload = _listed_models(endpoint, headers, guard, strict)
    guard()
    native_metadata = _fetch_custom_endpoint_native_model_metadata(
        endpoint,
        headers=headers,
        model_ids=_catalog_model_ids(payload),
        validate=guard, strict=strict,
    )
    infos = model_infos_from_openai_compatible_catalog(endpoint, payload, native_metadata_by_model=native_metadata)
    _store_custom_endpoint_models(endpoint["id"], infos, validate=guard, record_commit=record_commit)
    guard()
    if strict:
        # A reviewed catalog refresh does not authorize changing saved selections.
        return CustomEndpointModelRefreshResult(infos)
    valid_model_ids = {info.model_id for info in infos}
    default_reset = False
    try:
        previous_model_ids = {
            str(item.get("model_id") or item.get("id") or "")
            for item in (endpoint.get("models") if isinstance(endpoint.get("models"), list) else [])
            if isinstance(item, dict) and str(item.get("model_id") or item.get("id") or "")
        }
        removed_model_ids = previous_model_ids - valid_model_ids
        try:
            from row_bot.models import get_current_model
            from row_bot.providers.selection import parse_model_ref

            parsed_current = parse_model_ref(get_current_model())
            if (
                parsed_current
                and parsed_current[0] == str(endpoint["provider_id"])
                and parsed_current[1] not in valid_model_ids
            ):
                removed_model_ids.add(parsed_current[1])
        except Exception:
            pass
        if removed_model_ids:
            from row_bot.models import reset_current_model_if_removed

            default_reset = reset_current_model_if_removed(str(endpoint["provider_id"]), removed_model_ids=removed_model_ids)
    except Exception:
        logger.debug("Failed to reset current model after refreshing %s", endpoint["provider_id"], exc_info=True)
    return CustomEndpointModelRefreshResult(infos, default_reset=default_reset)


def _listed_models(endpoint: dict[str, Any], headers: dict[str, str], guard: Callable[[], None],
                   strict: bool) -> dict[str, Any]:
    """The server's list of models, and those the person named: a gateway may have no list, or leave some out."""
    import httpx

    named = [{"id": name} for name in endpoint.get("model_names") or []]
    try:
        response = _probe_request("GET", f"{_api_root(endpoint)}/models", headers=headers,
                                  timeout=_endpoint_timeout(guard, 15), validate=guard, strict=strict)
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in {404, 405, 501}:
            raise
        if not named:
            raise EndpointModelListMissing("The server has no list of models.") from exc
        payload = {}
    if not named:
        return payload
    listed = _catalog_model_items(payload)
    known = {str(item.get("id") or "") for item in listed if isinstance(item, dict)}
    return {"data": [*listed, *(item for item in named if item["id"] not in known)]}


class LmStudioReloadError(ValueError):
    """LM Studio didn't load the model at the window asked for; ``words`` says why, plainly."""

    def __init__(self, words: str) -> None:
        self.words = words
        super().__init__(words)


def reload_lmstudio_model(endpoint_or_provider_id: str, model_id: str, context: int, *,
                          validate: Callable[[], None] = lambda: None) -> int:
    """Load a model in LM Studio on this computer again with a window of ``context`` tokens (the person
    pressed "Reload in LM Studio"; U1), through its REST API (LM Studio 0.4+, ``/api/v1``): each loaded
    instance of it is unloaded (``POST /api/v1/models/unload``), then it is loaded with ``context_length``
    (``POST /api/v1/models/load``), and the endpoint's models are read again so Row-Bot uses the new window.
    Returns the window LM Studio loaded. Raises ``ValueError`` for an endpoint that isn't LM Studio on this
    computer and :class:`LmStudioReloadError` when LM Studio refuses."""

    endpoint = get_custom_endpoint(endpoint_or_provider_id)
    if (not endpoint or str(endpoint.get("profile") or "") != "lmstudio" or endpoint.get("managed")
            or str(endpoint.get("execution_location") or "") != "local"):
        raise ValueError("not_lmstudio")
    headers = _custom_endpoint_headers(endpoint)
    guard = _endpoint_probe_authority(endpoint, headers, validate)
    root = _native_root_url(str(endpoint.get("base_url") or ""))

    def call(method: str, path: str, body: dict | None = None) -> Any:
        guard()
        response = _probe_request(method, f"{root}{path}", headers=headers, timeout=_endpoint_timeout(guard, 120),
                                  validate=guard, json_body=body)
        if response.status_code >= 400:
            try:
                detail = response.json().get("error")
                detail = detail.get("message") if isinstance(detail, dict) else detail
            except Exception:  # noqa: BLE001 - its words are optional
                detail = ""
            raise LmStudioReloadError(str(detail or f"LM Studio answered {response.status_code}.")[:240])
        return response.json() if response.content else {}

    try:
        listed = call("GET", "/api/v1/models")
    except LmStudioReloadError:
        raise LmStudioReloadError("This LM Studio can't load models for Row-Bot. Update it to 0.4 or later.") from None
    item = next((entry for entry in (listed.get("models") or ()) if isinstance(entry, dict)
                 and model_id in {str(entry.get("key") or ""), str(entry.get("id") or "")}), None)
    if item is None:
        raise LmStudioReloadError("LM Studio doesn't list this model any more.")
    most = _positive_int(item.get("max_context_length"))
    if most and int(context) > most:
        raise LmStudioReloadError(f"This model reads at most {most:,} tokens. Choose a smaller size.")
    for instance in item.get("loaded_instances") or ():
        if isinstance(instance, dict) and instance.get("id"):
            call("POST", "/api/v1/models/unload", {"instance_id": str(instance["id"])})
    loaded = call("POST", "/api/v1/models/load", {"model": str(item.get("key") or model_id),
                                                  "context_length": int(context), "echo_load_config": True})
    config = loaded.get("load_config") if isinstance(loaded, dict) else None
    window = _positive_int(config.get("context_length")) if isinstance(config, dict) else 0
    try:
        refresh_custom_endpoint_models(str(endpoint["id"]), validate=validate)
    except Exception:  # noqa: BLE001 - loaded; the window is read again at the next refresh
        logger.debug("LM Studio's models weren't read again after a reload", exc_info=True)
    return window or int(context)


def _models_changed() -> None:
    """Every open page reads which models there are again (an endpoint or its models changed)."""
    from row_bot.application.live_updates import publish

    publish("models")


@dataclass(eq=False)
class _RunningCheck:
    """A check of an endpoint's model that is running now."""

    provider_id: str
    model_id: str
    done: threading.Event = field(default_factory=threading.Event)


_running_checks: list[_RunningCheck] = []
_running_checks_lock = threading.Lock()
# A check that ran out of time says nothing of the model (it may still be loading), so a first message asks again.
FIRST_CHECK_TRIES = 3


def _begin_check(provider_id: str, model_id: str) -> _RunningCheck:
    check = _RunningCheck(provider_id, model_id)
    with _running_checks_lock:
        _running_checks.append(check)
    return check


def _end_check(check: _RunningCheck) -> None:
    """The check is over, whatever came of it: open pages read the model again, and so does Needs you."""
    with _running_checks_lock:
        _running_checks.remove(check)
    check.done.set()
    from row_bot.application.client_diagnosis import recheck_default_model

    recheck_default_model()


def _running_check(provider_id: str, model_id: str) -> _RunningCheck | None:
    with _running_checks_lock:
        return next((check for check in _running_checks
                     if (check.provider_id, check.model_id) == (provider_id, model_id)), None)


def is_being_checked(provider_id: str, model_id: str) -> bool:
    return _running_check(provider_id, model_id) is not None


def awaits_check(provider_id: str, model_id: str) -> bool:
    """A server's model that Row-Bot has not checked yet: the first message to it waits for its check.

    Never one whose check failed, nor a model of a server Row-Bot runs itself: what those can do is known (R9)."""
    if not model_id or not is_custom_openai_provider(provider_id):
        return False
    endpoint = get_custom_endpoint(provider_id)
    if not endpoint or not endpoint.get("enabled", True) or endpoint.get("managed") in MANAGED_SERVERS:
        return False
    return not custom_probe_for_model(endpoint, model_id)


def can_check(provider_id: str, model_id: str) -> bool:
    """A model the person can have checked by itself: one that a server they added lists and Row-Bot doesn't run."""
    if not model_id or not is_custom_openai_provider(provider_id):
        return False
    endpoint = get_custom_endpoint(provider_id)
    return bool(endpoint and endpoint.get("enabled", True) and endpoint.get("managed") not in MANAGED_SERVERS
                and any(isinstance(item, dict) and model_id == str(item.get("model_id") or item.get("id") or "")
                        for item in endpoint.get("models", [])))


def start_check(model_ref: str) -> bool:
    """Check one model now, in the background: the person pressed Check on it. False when it can't be checked.
    Never more than the one asked for, as a server may load gigabytes for each."""
    from row_bot.providers.selection import parse_model_ref

    parsed = parse_model_ref(str(model_ref or ""))
    if not parsed or not can_check(*parsed):
        return False
    _join_check(*parsed, tries=FIRST_CHECK_TRIES, again=True)
    return True


def check_once_chosen(model_ref: str) -> None:
    """Check a model the person just made the main one, unless it has been checked."""
    from row_bot.providers.selection import parse_model_ref

    parsed = parse_model_ref(str(model_ref or ""))
    if parsed and awaits_check(*parsed):
        _join_check(*parsed, tries=FIRST_CHECK_TRIES)


def _join_check(provider_id: str, model_id: str, *, tries: int = 1, again: bool = False) -> _RunningCheck:
    """The check of this model that is running, or one started now (one for two first messages at once).
    ``again``: also when it was checked before. ``tries``: how often one that ran out of time is asked."""
    with _running_checks_lock:
        for running in _running_checks:
            if (running.provider_id, running.model_id) == (provider_id, model_id):
                return running
        check = _RunningCheck(provider_id, model_id)
        _running_checks.append(check)

    def run() -> None:
        try:
            for attempt in range(tries):
                # A check that ended just before this one was listed has answered already.
                if awaits_check(provider_id, model_id) or (again and not attempt):
                    _probe_custom_endpoint(provider_id, model_id, keep_timed_out=False)
        except Exception:  # noqa: BLE001 - what the model can do stays unknown; the turn says so
            logger.warning("The check of a model before its first use didn't finish", exc_info=True)
        finally:
            _end_check(check)

    threading.Thread(target=run, name="row-bot-first-use-check", daemon=True).start()
    return check


def check_before_first_use(model_ref: str, stop_event: threading.Event | None = None) -> bool:
    """Wait for the check of a model not checked yet, starting it when none runs. True when there was one to
    wait for. The person sent a message to this model, so asking its server is what they want; ``stop_event``
    (their Stop) ends the wait, and the check goes on by itself."""
    from row_bot.providers.selection import parse_model_ref

    parsed = parse_model_ref(str(model_ref or ""))
    if not parsed or not awaits_check(*parsed):
        return False
    for _attempt in range(FIRST_CHECK_TRIES):
        check = _join_check(*parsed)
        while not check.done.wait(0.2):
            if stop_event is not None and stop_event.is_set():
                return True
        if not awaits_check(*parsed):
            break
    return True


def probe_custom_endpoint(endpoint_or_provider_id: str, model_id: str | None = None, *,
                          validate: Callable[[], None] = lambda: None,
                          record_commit: Callable[[dict], None] | None = None, strict: bool = False,
                          keep_timed_out: bool = True) -> dict[str, Any]:
    """Check an endpoint's model and save what it can do. ``keep_timed_out=False``: a check that failed only
    because a step ran out of time (a busy card) is not saved, as it says nothing of the model (R9)."""
    check = _begin_check(custom_provider_id(endpoint_id_from_provider_id(endpoint_or_provider_id)), str(model_id or ""))
    try:
        return _probe_custom_endpoint(endpoint_or_provider_id, model_id, validate=validate,
                                      record_commit=record_commit, strict=strict, keep_timed_out=keep_timed_out)
    finally:
        _end_check(check)


def _probe_custom_endpoint(endpoint_or_provider_id: str, model_id: str | None = None, *,
                           validate: Callable[[], None] = lambda: None,
                           record_commit: Callable[[dict], None] | None = None, strict: bool = False,
                           keep_timed_out: bool = True) -> dict[str, Any]:
    import httpx

    endpoint = get_custom_endpoint(endpoint_or_provider_id)
    if not endpoint:
        raise ValueError("Custom endpoint not found.")
    if not endpoint.get("base_url"):
        raise ValueError("Custom endpoint is missing a base URL.")

    validate()
    headers = _custom_endpoint_headers(endpoint)
    guard = _endpoint_probe_authority(endpoint, headers, validate)
    result: dict[str, Any] = {
        "ok": False,
        "agent_ok": False,
        "chat_only_ok": False,
        "classification": "unavailable",
        "models_ok": False,
        "chat_ok": False,
        "streaming_ok": None,
        "tool_calling": None,
        "tool_round_trip": None,
        "streaming_tool_calling": None,
        "vision_ok": None,
        "vision_probed": False,
        "vision_probe_skip_reason": "",
        "vision_error": "",
        "vision_probe_response": "",
        "vision_model": "",
        "vision_content_format": "",
        "model_id": "",
        "context_window": 0,
        "profile": endpoint.get("profile") or DEFAULT_CUSTOM_ENDPOINT_PROFILE,
        "transport": endpoint.get("transport") or TransportMode.OPENAI_CHAT.value,
        "errors": [],
    }
    timed_out = False

    def failed(step: str, exc: Exception) -> None:
        nonlocal timed_out
        timed_out = timed_out or isinstance(exc, httpx.TimeoutException)
        result["errors"].append(f"{step}: {exc}")

    try:
        infos = refresh_custom_endpoint_models(endpoint_or_provider_id, validate=guard, strict=strict)
        result["models_ok"] = True
    except (EndpointAuthorityError, endpoint_addresses.EndpointAddressRefused):
        raise
    except Exception as exc:
        if strict and (key_rejected(exc) or isinstance(exc, EndpointModelListMissing)):
            raise  # A reviewed probe says what is wrong, not "unavailable".
        infos = []
        failed("models", exc)

    target_model = str(model_id or "")
    if not target_model and infos:
        target_model = infos[0].model_id
    if not target_model:
        result["errors"].append("chat: no model available to probe")
        _classify_probe_result(result)
        if strict:
            _redact_probe_diagnostics(result)
        _store_custom_endpoint_probe(endpoint["id"], result, validate=guard, record_commit=record_commit)
        if strict:
            logger.info("Reviewed endpoint probe completed: unavailable")
            return result
        logger.warning(
            "Custom endpoint probe failed: id=%s base_url=%s profile=%s errors=%s",
            endpoint["id"],
            endpoint.get("base_url"),
            endpoint.get("profile"),
            "; ".join(str(error) for error in result.get("errors", [])) or "unknown error",
        )
        return result

    result["model_id"] = target_model

    matched = next((info for info in infos if info.model_id == target_model), None)
    result["vision_model"] = target_model
    if matched and matched.context_window:
        result["context_window"] = int(matched.context_window)

    chat_url, request, answer, stream = f"{_api_root(endpoint)}/chat/completions", dict, dict, iter
    if speaks_anthropic_messages(endpoint):
        from row_bot.providers.messages_probe import chat_answer, chat_stream, messages_request

        chat_url, request, answer, stream = f"{_api_root(endpoint)}/messages", messages_request, chat_answer, chat_stream
    body = {
        "model": target_model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
        "stream": False,
    }
    try:
        guard()
        response = _probe_request("POST", chat_url, headers=headers, json_body=request(body), timeout=_endpoint_timeout(guard, 20), validate=guard, strict=strict)
        response.raise_for_status()
        result["chat_ok"] = True
    except EndpointAuthorityError:
        raise
    except Exception as exc:
        failed("chat", exc)

    tool_body = {
        "model": target_model,
        "messages": [{
            "role": "user",
            "content": "Call the row_bot_probe_echo tool with value set to ok. Do not answer in text.",
        }],
        "tools": [_probe_tool_schema()],
        "tool_choice": "auto",
        "max_tokens": TOOL_PROBE_MAX_TOKENS,
        "stream": False,
    }
    tool_call_payload: dict[str, Any] | None = None
    try:
        guard()
        response = _probe_request("POST", chat_url, headers=headers, json_body=request(tool_body), timeout=_endpoint_timeout(guard, 30), validate=guard, strict=strict)
        response.raise_for_status()
        payload = answer(response.json())
        tool_call_payload = _extract_structured_tool_call(payload, "row_bot_probe_echo")
        result["tool_calling"] = tool_call_payload is not None
        if tool_call_payload is None:
            result["errors"].append("tools: no structured tool call returned")
    except EndpointAuthorityError:
        raise
    except Exception as exc:
        result["tool_calling"] = False
        failed("tools", exc)

    if tool_call_payload is not None:
        call_id = str(tool_call_payload.get("id") or "call_row_bot_probe_echo")
        round_trip_body = {
            "model": target_model,
            "messages": [
                tool_body["messages"][0],
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [tool_call_payload],
                },
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": "{\"value\":\"ok\"}",
                },
            ],
            "max_tokens": TOOL_ROUND_TRIP_PROBE_MAX_TOKENS,
            "stream": False,
        }
        try:
            guard()
            response = _probe_request("POST", chat_url, headers=headers, json_body=request(round_trip_body), timeout=_endpoint_timeout(guard, 30), validate=guard, strict=strict)
            response.raise_for_status()
            result["tool_round_trip"] = True
        except EndpointAuthorityError:
            raise
        except Exception as exc:
            result["tool_round_trip"] = False
            failed("tool_round_trip", exc)
    stream_body = dict(body)
    stream_body["stream"] = True
    stream_body["max_tokens"] = STREAMING_PROBE_MAX_TOKENS
    try:
        saw_stream_event = False
        guard()
        with _probe_stream(chat_url, headers=headers, json_body=request(stream_body), timeout=_endpoint_timeout(guard, 20), validate=guard, strict=strict) as response:
            response.raise_for_status()
            for line in stream(_checked_probe_lines(response.iter_lines(), guard)):
                text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line or "")
                if _stream_line_has_usable_delta(text):
                    saw_stream_event = True
                    break
        result["streaming_ok"] = saw_stream_event
        if not saw_stream_event:
            result["errors"].append("streaming: no usable stream delta returned")
    except EndpointAuthorityError:
        raise
    except Exception as exc:
        result["streaming_ok"] = False
        failed("streaming", exc)

    stream_tool_body = dict(tool_body)
    stream_tool_body["stream"] = True
    stream_tool_body["max_tokens"] = TOOL_PROBE_MAX_TOKENS
    try:
        guard()
        with _probe_stream(chat_url, headers=headers, json_body=request(stream_tool_body), timeout=_endpoint_timeout(guard, 30), validate=guard, strict=strict) as response:
            response.raise_for_status()
            tool_call_payload = _extract_streamed_structured_tool_call(stream(_checked_probe_lines(response.iter_lines(), guard)), "row_bot_probe_echo")
        result["streaming_tool_calling"] = tool_call_payload is not None
        if tool_call_payload is None:
            result["streaming_tool_error"] = "no streamed structured tool call returned"
            result["errors"].append("streaming_tools: no streamed structured tool call returned")
    except EndpointAuthorityError:
        raise
    except Exception as exc:
        result["streaming_tool_calling"] = False
        result["streaming_tool_error"] = str(exc)
        failed("streaming_tools", exc)

    should_probe_vision, vision_skip_reason = _vision_probe_decision(endpoint, matched, target_model)
    if should_probe_vision:
        result["vision_probed"] = True
        result["vision_content_format"] = "anthropic_image" if speaks_anthropic_messages(endpoint) else "openai_image_url"
        vision_body = _vision_probe_body(target_model)
        try:
            guard()
            response = _probe_request("POST", chat_url, headers=headers, json_body=request(vision_body), timeout=_endpoint_timeout(guard, 30), validate=guard, strict=strict)
            response.raise_for_status()
            text = _extract_probe_text(answer(response.json())).strip().lower()
            result["vision_probe_response"] = text[:200]
            if _vision_probe_text_indicates_success(text):
                result["vision_ok"] = True
            elif _vision_probe_text_indicates_failure(text):
                result["vision_ok"] = False
                result["vision_error"] = f"unexpected response: {text or '<empty>'}"
                result["errors"].append(f"vision: {result['vision_error']}")
            else:
                result["vision_ok"] = None
                result["vision_error"] = f"probe inconclusive: unexpected response: {text or '<empty>'}"
        except EndpointAuthorityError:
            raise
        except Exception as exc:
            result["vision_ok"] = False
            result["vision_error"] = str(exc)
            failed("vision", exc)
    else:
        result["vision_probe_skip_reason"] = vision_skip_reason

    _classify_probe_result(result)
    if strict:
        _redact_probe_diagnostics(result)
    if timed_out and not keep_timed_out and not result["ok"]:
        logger.warning("Endpoint check ran out of time and wasn't kept: id=%s errors=%s",
                       endpoint["id"], "; ".join(result["errors"]))
        return result
    _store_custom_endpoint_probe(endpoint["id"], result, validate=guard, record_commit=record_commit)
    if strict:
        logger.info("Reviewed endpoint probe completed: %s", result["classification"])
        return result
    summary = custom_probe_summary(result)
    if result["ok"]:
        logger.info(
            "Custom endpoint probe ok: id=%s base_url=%s classification=%s models_ok=%s chat_ok=%s "
            "streaming_ok=%s tool_calling=%s tool_round_trip=%s streaming_tool_calling=%s "
            "vision_probed=%s vision_ok=%s vision_model=%s vision_content_format=%s vision_error=%s vision_skip=%s vision_response=%s",
            endpoint["id"],
            endpoint.get("base_url"),
            result.get("classification"),
            result.get("models_ok"),
            result.get("chat_ok"),
            result.get("streaming_ok"),
            result.get("tool_calling"),
            result.get("tool_round_trip"),
            result.get("streaming_tool_calling"),
            result.get("vision_probed"),
            result.get("vision_ok"),
            result.get("vision_model"),
            result.get("vision_content_format"),
            result.get("vision_error"),
            result.get("vision_probe_skip_reason"),
            result.get("vision_probe_response"),
        )
    else:
        logger.warning(
            "Custom endpoint probe failed: id=%s base_url=%s profile=%s classification=%s details=%s errors=%s",
            endpoint["id"],
            endpoint.get("base_url"),
            endpoint.get("profile"),
            result.get("classification"),
            summary.get("text"),
            "; ".join(str(error) for error in result.get("errors", [])) or "unknown error",
        )
    return result


def _redact_probe_diagnostics(result: dict) -> None:
    """Keep strict probe evidence useful without persisting remote text or URLs."""
    result["errors"] = ["Probe stage did not complete successfully."] if result.get("errors") else []
    for key in ("vision_error", "streaming_tool_error"):
        if result.get(key):
            result[key] = "Probe stage did not complete successfully."
    result["vision_probe_response"] = ""


def _component_status(value: Any, *, probed: bool = True, missing: str = "unknown") -> str:
    if not probed:
        return "not_probed"
    if value is True:
        return "ok"
    if value is False:
        return "failed"
    return missing


def _component_label(name: str, status: str) -> str:
    label = {
        "ok": "ok",
        "failed": "failed",
        "inconclusive": "inconclusive",
        "not_probed": "not probed",
        "unknown": "unknown",
    }.get(status, status)
    return f"{name}: {label}"


def custom_probe_summary(last_probe: dict[str, Any] | None) -> dict[str, Any]:
    probe = dict(last_probe or {}) if isinstance(last_probe, dict) else {}
    if not probe:
        return {"classification": "unknown", "components": [], "text": "No probe details recorded yet."}
    vision_probed = bool(probe.get("vision_probed"))
    if "vision_probed" not in probe:
        vision_probed = bool(probe.get("vision_content_format") or probe.get("vision_error") or probe.get("vision_ok") is not None)
    vision_status = _component_status(
        probe.get("vision_ok"),
        probed=vision_probed,
        missing="inconclusive" if vision_probed else "not_probed",
    )
    components = [
        {"id": "models", "name": "models", "status": _component_status(probe.get("models_ok"), missing="not_probed")},
        {"id": "chat", "name": "chat", "status": _component_status(probe.get("chat_ok"), missing="not_probed")},
        {"id": "streaming", "name": "streaming", "status": _component_status(probe.get("streaming_ok"), missing="not_probed")},
        {"id": "tools", "name": "tools", "status": _component_status(probe.get("tool_calling"), missing="not_probed")},
        {"id": "tool_round_trip", "name": "tool round-trip", "status": _component_status(probe.get("tool_round_trip"), missing="not_probed")},
        {"id": "streaming_tools", "name": "streaming tools", "status": _component_status(probe.get("streaming_tool_calling"), missing="not_probed")},
        {
            "id": "vision",
            "name": "vision",
            "status": vision_status,
            "detail": probe.get("vision_error") or probe.get("vision_probe_skip_reason") or (
                f"response: {probe.get('vision_probe_response')}" if probe.get("vision_probe_response") else ""
            ),
        },
    ]
    errors = probe.get("errors") if isinstance(probe.get("errors"), list) else []
    lines = [_component_label(str(item["name"]), str(item["status"])) for item in components]
    if probe.get("classification"):
        lines.insert(0, f"classification: {probe.get('classification')}")
    if probe.get("vision_model"):
        lines.append(f"vision model: {probe.get('vision_model')}")
    if probe.get("vision_content_format"):
        lines.append(f"vision format: {probe.get('vision_content_format')}")
    if probe.get("vision_probe_response"):
        lines.append(f"vision response: {probe.get('vision_probe_response')}")
    if errors:
        lines.append("errors: " + "; ".join(str(error) for error in errors[:4]))
    return {
        "classification": str(probe.get("classification") or "unknown"),
        "components": components,
        "text": "\n".join(lines),
    }


def _classify_probe_result(result: dict[str, Any]) -> None:
    agent_ok = bool(
        result.get("chat_ok") is True
        and result.get("tool_calling") is True
        and result.get("tool_round_trip") is True
    )
    chat_only_ok = bool(result.get("chat_ok") is True and not agent_ok)
    result["agent_ok"] = agent_ok
    result["chat_only_ok"] = chat_only_ok
    result["classification"] = "agent_ready" if agent_ok else "chat_only" if chat_only_ok else "unavailable"
    # Preserve the existing meaning of ok: fully Agent-ready.
    result["ok"] = agent_ok


def _probe_tool_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "row_bot_probe_echo",
            "description": "Echo a probe value to verify structured tool calling.",
            "parameters": {
                "type": "object",
                "properties": {
                    "value": {"type": "string"},
                },
                "required": ["value"],
            },
        },
    }


def _vision_probe_decision(endpoint: dict[str, Any], model_info: ModelInfo | None, target_model: str) -> tuple[bool, str]:
    if not str(target_model or "").strip():
        return False, "no target model"
    manual = endpoint.get("manual_capabilities")
    if isinstance(manual, dict) and isinstance(manual.get("vision"), bool):
        return bool(manual.get("vision")), "manual vision capability enabled" if manual.get("vision") else "manual vision capability disabled"
    if model_info is not None:
        try:
            from row_bot.providers.capabilities import model_supports_surface

            if model_supports_surface(model_info, "vision"):
                return True, "model metadata advertises vision"
        except Exception:
            pass
    try:
        info = model_info_from_metadata(
            str(endpoint.get("provider_id") or custom_provider_id(str(endpoint.get("id") or ""))),
            target_model,
            {},
            transport=TransportMode(str(endpoint.get("transport") or TransportMode.OPENAI_CHAT.value)),
            source="custom_openai_probe",
        )
        from row_bot.providers.capabilities import model_supports_surface

        if model_supports_surface(info, "vision"):
            return True, "inferred model metadata advertises vision"
    except Exception:
        pass
    return False, "model metadata does not advertise vision"


def _should_probe_vision(endpoint: dict[str, Any], model_info: ModelInfo | None, target_model: str) -> bool:
    return _vision_probe_decision(endpoint, model_info, target_model)[0]


def _vision_probe_body(target_model: str) -> dict[str, Any]:
    return {
        "model": target_model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": "Look at the image. What is the dominant color? Answer with one color word."},
                {"type": "image_url", "image_url": {"url": VISION_PROBE_IMAGE_DATA_URL}},
            ],
        }],
        "max_tokens": VISION_PROBE_MAX_TOKENS,
        "stream": False,
    }


def _extract_probe_text(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") if isinstance(payload, dict) else []
    if isinstance(choices, list) and choices:
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        content = message.get("content")
        if isinstance(content, str):
            if content.strip():
                return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
            joined = "".join(parts)
            if joined.strip():
                return joined
        reasoning = message.get("reasoning_content") or message.get("reasoning") or first.get("reasoning_content")
        if isinstance(reasoning, str):
            return reasoning
        text = first.get("text")
        if isinstance(text, str):
            return text
    return ""


def _vision_probe_text_indicates_success(text: str) -> bool:
    lowered = str(text or "").strip().lower()
    if not lowered:
        return False
    if lowered == "vision-ok":
        return True
    if _vision_probe_text_indicates_failure(lowered):
        return False
    return bool(re.search(r"\b(red|reddish|crimson|scarlet)\b", lowered))


def _vision_probe_text_indicates_failure(text: str) -> bool:
    lowered = str(text or "").strip().lower()
    if not lowered:
        return False
    failure_markers = (
        "cannot see",
        "can't see",
        "cannot access",
        "can't access",
        "no image",
        "image input unsupported",
        "unsupported image",
        "does not support image",
        "text only",
    )
    return any(marker in lowered for marker in failure_markers)


def _extract_structured_tool_call(payload: dict[str, Any], expected_name: str) -> dict[str, Any] | None:
    choices = payload.get("choices") if isinstance(payload, dict) else []
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    tool_calls = message.get("tool_calls")
    if not isinstance(tool_calls, list):
        return None
    for index, call in enumerate(tool_calls):
        if not isinstance(call, dict):
            continue
        function = call.get("function") if isinstance(call.get("function"), dict) else {}
        if str(function.get("name") or "") != expected_name:
            continue
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                parsed = json.loads(arguments or "{}")
            except json.JSONDecodeError:
                return None
            if not isinstance(parsed, dict):
                return None
        elif isinstance(arguments, dict):
            function = dict(function)
            function["arguments"] = json.dumps(arguments)
            call = dict(call)
            call["function"] = function
        else:
            return None
        normalized = dict(call)
        normalized.setdefault("id", f"call_row_bot_probe_{index}")
        normalized.setdefault("type", "function")
        return normalized
    return None


def _extract_streamed_structured_tool_call(lines: Any, expected_name: str) -> dict[str, Any] | None:
    states: dict[int, dict[str, Any]] = {}
    order: list[int] = []
    for line in lines:
        payload = _decode_sse_payload(line)
        if not payload:
            continue
        choices = payload.get("choices") if isinstance(payload, dict) else []
        if isinstance(choices, list) and choices:
            choice = choices[0] if isinstance(choices[0], dict) else {}
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            tool_calls = delta.get("tool_calls")
        else:
            message = payload.get("message") if isinstance(payload, dict) and isinstance(payload.get("message"), dict) else {}
            tool_calls = message.get("tool_calls")
        if not isinstance(tool_calls, list):
            continue
        for fallback_index, call in enumerate(tool_calls):
            if not isinstance(call, dict):
                continue
            if call.get("index") is None and len(order) == 1:
                index = order[0]
            else:
                try:
                    index = int(call.get("index") if call.get("index") is not None else fallback_index)
                except (TypeError, ValueError):
                    index = fallback_index
            if index not in states:
                states[index] = {"id": "", "type": "", "name": "", "arguments": []}
                order.append(index)
            state = states[index]
            if call.get("id") and not state["id"]:
                state["id"] = str(call.get("id"))
            if call.get("type") and not state["type"]:
                state["type"] = str(call.get("type"))
            function = call.get("function") if isinstance(call.get("function"), dict) else {}
            if function.get("name") and not state["name"]:
                state["name"] = str(function.get("name")).strip()
            if "arguments" in function:
                arguments = function.get("arguments")
                if not isinstance(arguments, str):
                    arguments = json.dumps(arguments if arguments is not None else {})
                state["arguments"].append(arguments)
    for index in order:
        state = states[index]
        if str(state.get("name") or "") != expected_name:
            continue
        arguments = "".join(state.get("arguments") or [])
        try:
            parsed = json.loads(arguments or "{}")
        except json.JSONDecodeError:
            return None
        if not isinstance(parsed, dict) or parsed.get("value") != "ok":
            return None
        return {
            "id": str(state.get("id") or f"call_row_bot_probe_stream_{index}"),
            "type": str(state.get("type") or "function"),
            "function": {
                "name": expected_name,
                "arguments": json.dumps(parsed),
            },
        }
    return None


def _decode_sse_payload(line: Any) -> dict[str, Any] | None:
    text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line or "")
    text = text.strip()
    if not text:
        return None
    if text.startswith("data:"):
        text = text[5:].strip()
    if not text or text == "[DONE]":
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _stream_line_has_usable_delta(line: str) -> bool:
    text = str(line or "").strip()
    if not text:
        return False
    if text.startswith("data:"):
        text = text[5:].strip()
    if not text or text == "[DONE]":
        return False
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return False
    choices = payload.get("choices") if isinstance(payload, dict) else []
    if isinstance(choices, list) and choices:
        choice = choices[0] if isinstance(choices[0], dict) else {}
        delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
        if delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning") or delta.get("tool_calls"):
            return True
    message = payload.get("message") if isinstance(payload, dict) and isinstance(payload.get("message"), dict) else {}
    return bool(message.get("content") or message.get("thinking") or message.get("tool_calls"))


def _custom_endpoint_headers(endpoint: dict[str, Any]) -> dict[str, str]:
    headers = dict(endpoint.get("headers") or {})
    if speaks_anthropic_messages(endpoint):
        headers.setdefault("anthropic-version", "2023-06-01")
    if endpoint.get("managed"):
        live = managed_connection(endpoint)
        if live is None:
            raise ValueError("Row-Bot's own model server isn't available on this computer.")
        headers["Authorization"] = f"Bearer {live[1]}"
        return headers
    secret = custom_endpoint_secret(str(endpoint["provider_id"])) if endpoint.get("auth_required") else ""
    if endpoint.get("auth_required") and not secret:
        raise EndpointKeyMissing(custom_endpoint_auth_missing_message(endpoint))
    if not secret:
        return headers
    header_name = str(endpoint.get("api_key_header") or "Authorization")
    headers[header_name] = f"Bearer {secret}" if header_name.lower() == "authorization" else secret
    return headers


def store_managed_endpoint_models(endpoint_id: str, models: list[tuple[str, str, int]]) -> None:
    """A managed endpoint's models as its owner knows them (id, name, context), before any probe."""

    endpoint = get_custom_endpoint(endpoint_id)
    if endpoint is None or not endpoint.get("managed"):
        raise ValueError("not_found")
    payload = {"data": [{"id": model_id, "name": name, "context_window": int(context)}
                        for model_id, name, context in models]}
    _store_custom_endpoint_models(endpoint_id, model_infos_from_openai_compatible_catalog(endpoint, payload))


def declare_endpoint_model(endpoint_id: str, model_id: str) -> None:
    """A model its owner states can chat and call tools, kept with no probe (``row-bot run``: the endpoint and
    the model are named on its command line). The first call shows whether it can. Tool requests stream too; a
    stream that shows nothing is asked again without streaming."""

    endpoint = get_custom_endpoint(endpoint_id)
    if endpoint is None:
        raise ValueError("not_found")
    _store_custom_endpoint_models(endpoint_id, model_infos_from_openai_compatible_catalog(
        endpoint, {"data": [{"id": model_id}]}))
    declared = {"model_id": model_id, "chat_ok": True, "streaming_ok": True, "tool_calling": True,
                "tool_round_trip": True, "streaming_tool_calling": True, "declared": True,
                "profile": endpoint.get("profile"), "transport": endpoint.get("transport"), "errors": []}
    _classify_probe_result(declared)
    _store_custom_endpoint_probe(endpoint_id, declared)


def remove_managed_endpoint(endpoint_id: str) -> bool:
    """Remove a managed endpoint its owner no longer runs (its models were removed). True when it was saved."""

    with provider_config_transaction():
        cfg = load_provider_config(strict=True)
        revision = provider_config_revision(cfg)
        endpoints = [item for item in cfg.get("custom_endpoints", []) if isinstance(item, dict)]
        kept = [item for item in endpoints if not (item.get("id") == endpoint_id and item.get("managed"))]
        if len(kept) == len(endpoints):
            return False
        cfg["custom_endpoints"] = kept
        save_provider_config(cfg, expected_revision=revision)
    _models_changed()
    return True


def _store_custom_endpoint_models(endpoint_or_provider_id: str, infos: list[ModelInfo], *,
                                  validate: Callable[[], None] = lambda: None,
                                  record_commit: Callable[[dict], None] | None = None) -> None:
    endpoint_id = endpoint_id_from_provider_id(endpoint_or_provider_id)
    with provider_config_transaction():
        return _publish_custom_endpoint_models(endpoint_id, infos, validate, record_commit)


def _publish_custom_endpoint_models(endpoint_id: str, infos: list[ModelInfo], validate: Callable[[], None],
                                    record_commit: Callable[[dict], None] | None) -> None:
    validate()
    cfg = load_provider_config(strict=True)
    revision = provider_config_revision(cfg)
    endpoints = [item for item in cfg.get("custom_endpoints", []) if isinstance(item, dict)]
    stored_models = []
    for info in infos:
        entry = model_info_to_cache_entry(info)
        entry.update({
            "id": info.model_id,
            "model_id": info.model_id,
            "display_name": info.display_name,
            "context_window": info.context_window,
        })
        if info.image_input_stated:
            entry["image_input_stated"] = True
        stored_models.append(entry)
    changed = False
    for item in endpoints:
        if normalize_custom_endpoint(item).get("id") == endpoint_id:
            changed = item.get("models") != stored_models
            item["models"] = stored_models
            break
    cfg["custom_endpoints"] = endpoints
    validate()
    if record_commit is not None:
        record_commit(cfg)
    save_provider_config(cfg, expected_revision=revision)
    if changed:
        _models_changed()


@provider_config_transaction()
def _store_custom_endpoint_probe(endpoint_or_provider_id: str, probe: dict[str, Any], *,
                                 validate: Callable[[], None] = lambda: None,
                                 record_commit: Callable[[dict], None] | None = None) -> None:
    endpoint_id = endpoint_id_from_provider_id(endpoint_or_provider_id)
    validate()
    cfg = load_provider_config(strict=True)
    revision = provider_config_revision(cfg)
    endpoints = [item for item in cfg.get("custom_endpoints", []) if isinstance(item, dict)]
    for item in endpoints:
        if normalize_custom_endpoint(item).get("id") == endpoint_id:
            before = item.get("last_probe") if isinstance(item.get("last_probe"), dict) else {}
            item["last_probe"] = dict(probe)
            model = str(probe.get("model_id") or "")
            if model:
                kept = dict(item.get("model_probes") or {})
                if before.get("model_id"):  # A check from before each model kept its own.
                    kept.setdefault(str(before["model_id"]), dict(before))
                probes = {key: value for key, value in kept.items() if key != model}
                probes[model] = dict(probe)
                item["model_probes"] = dict(list(probes.items())[-MODEL_PROBES_KEPT:])
            elif item.get("managed") not in MANAGED_SERVERS:
                item.pop("model_probes", None)  # The server didn't answer at all: none of its models counts as checked.
            break
    cfg["custom_endpoints"] = endpoints
    validate()
    if record_commit is not None:
        record_commit(cfg)
    save_provider_config(cfg, expected_revision=revision)


def model_infos_from_openai_compatible_catalog(
    endpoint: dict[str, Any],
    payload: dict[str, Any],
    *,
    native_metadata_by_model: dict[str, dict[str, Any]] | None = None,
) -> list[ModelInfo]:
    normalized = normalize_custom_endpoint(endpoint)
    try:
        transport = TransportMode(str(normalized.get("transport") or TransportMode.OPENAI_CHAT.value))
    except ValueError:
        transport = TransportMode.OPENAI_CHAT
    data = _catalog_model_items(payload)
    if not isinstance(data, list):
        return []
    results: list[ModelInfo] = []
    native_metadata_by_model = native_metadata_by_model or {}
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "")
        if not model_id:
            continue
        metadata = dict(item)
        metadata.update(native_metadata_by_model.get(model_id) or {})
        stated = bool(normalized.get("managed")) or _states_image_input(metadata)
        _apply_native_capability_fields(metadata)
        if _managed_model_sees_images(normalized, model_id):
            metadata["vision"] = True
            _merge_input_modalities(metadata, {"image", "text"})
        manual = normalized.get("manual_capabilities")
        if isinstance(manual, dict):
            metadata.update(manual)
        # A profile fallback is useful compatibility metadata, not evidence of
        # the server's loaded capacity. Auto must remain unknown until the
        # endpoint reports a value or the user declares one manually. A
        # declared window wins over anything the server reports (Learning
        # saves each endpoint at the context its model was trained for).
        context_window = (
            _positive_int(manual.get("context_window")) if isinstance(manual, dict) else 0
        ) or _managed_model_context(normalized, model_id) or _metadata_context_window(metadata)
        if context_window:
            metadata["context_window"] = context_window
        info = model_info_from_metadata(
            str(normalized["provider_id"]),
            model_id,
            metadata,
            display_name=str(item.get("name") or _managed_model_name(normalized, model_id) or model_id),
            context_window=context_window,
            transport=transport,
            risk_label=str(normalized.get("risk_label") or "custom_endpoint"),
            source="custom_openai_catalog",
        )
        results.append(replace(info, image_input_stated=stated))
    return results


def _managed_model_name(endpoint: dict[str, Any], model_id: str) -> str | None:
    """The name Run on this computer gives its model (W12): llama.cpp lists only the id ("qwen3.5-4b")."""

    if endpoint.get("managed") != "local":
        return None
    from row_bot import local_runtime

    return local_runtime.model_label(model_id)


def _managed_model_context(endpoint: dict[str, Any], model_id: str) -> int:
    """The window Run on this computer serves its model at (its presets say so); llama.cpp's router reports
    nothing for a model it hasn't loaded."""

    if endpoint.get("managed") != "local":
        return 0
    from row_bot import local_runtime

    return local_runtime.model_context(model_id) or 0


def _managed_model_sees_images(endpoint: dict[str, Any], model_id: str) -> bool:
    """Run on this computer's model reads images once its projector is downloaded (5.4.1 R11): llama.cpp's
    router says nothing about a model it hasn't loaded, and the person shouldn't have to press Refresh."""

    if endpoint.get("managed") != "local":
        return False
    from row_bot import local_runtime

    return local_runtime.model_sees_images(model_id)


def _catalog_model_items(payload: dict[str, Any]) -> list[Any]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if isinstance(data, list):
        return data
    models = payload.get("models")
    if isinstance(models, list):
        return models
    return []


def _catalog_model_ids(payload: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for item in _catalog_model_items(payload):
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or item.get("model") or item.get("name") or "").strip()
        if model_id:
            ids.append(model_id)
    return ids


_CONTEXT_METADATA_KEYS = (
    "context_length",
    "context_window",
    "max_model_len",
    "max_context_length",
    "max_input_tokens",
    "max_sequence_length",
    "context_size",
    "n_ctx",
    "num_ctx",
)
_NESTED_CONTEXT_METADATA_KEYS = ("meta", "metadata", "details", "parameters", "model_info", "config")


def _metadata_context_window(metadata: dict[str, Any], *, fallback: int = 0) -> int:
    for key in _CONTEXT_METADATA_KEYS:
        value = _positive_int(metadata.get(key))
        if value > 0:
            return value
    for key in _NESTED_CONTEXT_METADATA_KEYS:
        nested = metadata.get(key)
        if isinstance(nested, dict):
            value = _metadata_context_window(nested, fallback=0)
            if value > 0:
                return value
    return _positive_int(fallback)


def _apply_native_capability_fields(metadata: dict[str, Any]) -> None:
    max_context = _metadata_context_window(metadata)
    if max_context > 0:
        metadata.setdefault("context_window", max_context)
    for container in _capability_containers(metadata):
        if _bool_field(container, "supports_vision", "vision", "image_input", "supports_image_input", "multimodal", "has_image_understanding"):
            metadata["vision"] = True
        if _bool_field(container, "supports_audio", "audio", "has_audio_understanding"):
            metadata["audio"] = True
        if _bool_field(container, "supports_function_calling", "supports_tool_calling", "supports_tools", "trained_for_tool_use", "function_calling", "tool_calling", "tools"):
            metadata["tool_calling"] = True
        if _bool_field(container, "supports_reasoning", "reasoning", "reasoning_content", "thinking", "supports_thinking"):
            metadata["reasoning"] = True
        for key in ("input_modalities", "input", "modalities"):
            modalities = _normalize_modalities(container.get(key))
            if modalities.intersection({"image", "vision", "multimodal"}):
                metadata["vision"] = True
                _merge_input_modalities(metadata, {"image", "text"})
            if "audio" in modalities:
                metadata["audio"] = True
                _merge_input_modalities(metadata, {"audio", "text"})
        model_type = str(container.get("type") or container.get("backend") or container.get("mode") or "").strip().lower()
        if model_type in {"vlm", "mlx-vlm"} or any(marker in model_type for marker in ("vision", "llava", "vlm")):
            metadata["vision"] = True
            _merge_input_modalities(metadata, {"image", "text"})
    capabilities = metadata.get("capabilities")
    if isinstance(capabilities, dict):
        if _bool_field(capabilities, "trained_for_tool_use", "supports_function_calling", "supports_tool_calling", "tools", "tool_calling"):
            metadata["tool_calling"] = True
        if _bool_field(capabilities, "vision", "supports_vision", "multimodal", "image_input"):
            metadata["vision"] = True
            _merge_input_modalities(metadata, {"image", "text"})
        if _bool_field(capabilities, "reasoning", "supports_reasoning", "thinking"):
            metadata["reasoning"] = True
    elif isinstance(capabilities, list):
        normalized = {str(capability).lower() for capability in capabilities}
        if normalized.intersection({"tool_use", "tools", "tool_calling", "function_calling"}):
            metadata["tool_calling"] = True
        if normalized.intersection({"vision", "image", "images", "multimodal"}):
            metadata["vision"] = True
            _merge_input_modalities(metadata, {"image", "text"})
        if normalized.intersection({"reasoning", "thinking"}):
            metadata["reasoning"] = True


_IMAGE_INPUT_FIELDS = ("supports_vision", "vision", "image_input", "supports_image_input", "multimodal",
                       "has_image_understanding")


def _states_image_input(metadata: dict[str, Any]) -> bool:
    """Whether a server's answer about a model says if it reads images, yes or no. Many model lists give only ids
    (Ollama's does), and a null says nothing."""
    containers = _capability_containers(metadata)
    for container in containers:
        capabilities = container.get("capabilities")
        if isinstance(capabilities, dict):
            containers.append(capabilities)
        elif isinstance(capabilities, list) and capabilities:
            return True
    for container in containers:
        if any(isinstance(container.get(key), bool) or str(container.get(key) or "").strip().lower() in {"true", "false"}
               for key in _IMAGE_INPUT_FIELDS):
            return True
        for key in ("input_modalities", "input", "modalities"):
            modalities = container.get(key)
            if isinstance(modalities, dict) and {"vision", "image"}.intersection(modalities):
                return True
            if not isinstance(modalities, dict) and "text" in _normalize_modalities(modalities):
                return True
        # LM Studio names a model that reads images "vlm" and one that doesn't "llm".
        if str(container.get("type") or "").strip().lower() in {"llm", "vlm", "mlx-vlm"}:
            return True
    return False


def _capability_containers(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    containers = [metadata]
    for key in ("model_info", "metadata", "details", "config"):
        nested = metadata.get(key)
        if isinstance(nested, dict):
            containers.append(nested)
    return containers


def _bool_field(container: dict[str, Any], *keys: str) -> bool:
    for key in keys:
        value = container.get(key)
        if value is True:
            return True
        if isinstance(value, str) and value.strip().lower() in {"true", "yes", "1", "enabled"}:
            return True
    return False


def _normalize_modalities(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value.strip().lower()} if value.strip() else set()
    if isinstance(value, dict):
        return {str(key).strip().lower() for key, enabled in value.items() if enabled is True}
    if isinstance(value, (list, tuple, set, frozenset)):
        return {str(item).strip().lower() for item in value if str(item).strip()}
    return set()


def _merge_input_modalities(metadata: dict[str, Any], modalities: set[str]) -> None:
    current = _normalize_modalities(metadata.get("input_modalities"))
    merged = current | {str(item).strip().lower() for item in modalities if str(item).strip()}
    if merged:
        metadata["input_modalities"] = sorted(merged)


def _normalize_tool_history_mode(value: Any) -> str:
    mode = str(value or "").strip()
    if mode in {"flatten_for_non_tool_models", "native_or_drop", "native_when_supported"}:
        return "native_required"
    return mode or "native_required"


def _fetch_custom_endpoint_native_model_metadata(
    endpoint: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    model_ids: list[str] | None = None,
    validate: Callable[[], None] = lambda: None,
    strict: bool = False,
) -> dict[str, dict[str, Any]]:
    profile = str(endpoint.get("profile") or "").lower()

    root_url = _native_root_url(str(endpoint.get("base_url") or ""))
    if not root_url:
        return {}
    if profile == "llama_cpp":
        def props(url: str) -> dict[str, Any]:
            try:
                validate()
                response = _probe_request("GET", url, headers=headers or {}, timeout=_endpoint_timeout(validate, 10), validate=validate, strict=strict)
                response.raise_for_status()
                payload = response.json()
                return payload if isinstance(payload, dict) else {}
            except EndpointAuthorityError:
                raise
            except Exception:
                if not strict:
                    logger.debug("llama.cpp props metadata fetch failed for %s", url, exc_info=True)
                return {}

        # A single-model server answers /props for its one model.
        metadata = _llamacpp_props_metadata_by_id(props(f"{root_url}/props"))
        if metadata and (not model_ids or set(metadata).intersection(model_ids)):
            return metadata
        # Router mode serves several models, each with its own n_ctx: /props?model=<id> asks that model,
        # without loading one that isn't (autoload=false), so a model not loaded stays unknown.
        routed: dict[str, dict[str, Any]] = {}
        for model_id in (model_ids or [])[:_LLAMACPP_ROUTER_PROPS_MODELS]:
            found = _llamacpp_props_metadata(props(f"{root_url}/props?model={quote(model_id, safe='')}&autoload=false"))
            if found:
                routed[model_id] = found
        return routed or metadata
    if profile == "litellm":
        for root in _metadata_roots(root_url, str(endpoint.get("base_url") or "")):
            for path in ("/model_group/info", "/model/info"):
                try:
                    validate()
                    response = _probe_request("GET", f"{root}{path}", headers=headers or {}, timeout=_endpoint_timeout(validate, 10), validate=validate, strict=strict)
                    response.raise_for_status()
                    metadata = _litellm_native_models_by_id(response.json())
                    if metadata:
                        return metadata
                except EndpointAuthorityError:
                    raise
                except Exception:
                    if not strict:
                        logger.debug("LiteLLM native metadata fetch failed for %s%s", root, path, exc_info=True)
        return {}
    if profile == "sglang":
        try:
            validate()
            response = _probe_request("GET", f"{root_url}/get_model_info", headers=headers or {}, timeout=_endpoint_timeout(validate, 10), validate=validate, strict=strict)
            response.raise_for_status()
            metadata = _sglang_model_info_metadata_by_id(response.json(), model_ids=model_ids or [])
            if metadata:
                return metadata
        except EndpointAuthorityError:
            raise
        except Exception:
            if not strict:
                logger.debug("SGLang model metadata fetch failed for %s/get_model_info", root_url, exc_info=True)
        return {}
    if profile == "localai":
        metadata: dict[str, dict[str, Any]] = {}
        for model_id in model_ids or []:
            try:
                encoded = quote(model_id, safe="")
                validate()
                response = _probe_request("GET", f"{root_url}/api/models/config-json/{encoded}", headers=headers or {}, timeout=_endpoint_timeout(validate, 10), validate=validate, strict=strict)
                response.raise_for_status()
                item = response.json()
                if isinstance(item, dict):
                    model_metadata = dict(item)
                    _apply_native_capability_fields(model_metadata)
                    metadata[model_id] = model_metadata
            except EndpointAuthorityError:
                raise
            except Exception:
                if not strict:
                    logger.debug("LocalAI model config metadata fetch failed for %s", model_id, exc_info=True)
        return metadata
    if profile != "lmstudio":
        return {}
    for path in ("/api/v1/models", "/api/v0/models"):
        try:
            validate()
            response = _probe_request("GET", f"{root_url}{path}", headers=headers or {}, timeout=_endpoint_timeout(validate, 10), validate=validate, strict=strict)
            response.raise_for_status()
            metadata = _lmstudio_native_models_by_id(response.json())
            if metadata:
                return metadata
        except EndpointAuthorityError:
            raise
        except Exception:
            if not strict:
                logger.debug("LM Studio native metadata fetch failed for %s%s", root_url, path, exc_info=True)
    return {}


def _metadata_roots(root_url: str, base_url: str) -> list[str]:
    roots: list[str] = []
    for value in (root_url, str(base_url or "").rstrip("/")):
        if value and value not in roots:
            roots.append(value)
    return roots


def _native_root_url(base_url: str) -> str:
    value = str(base_url or "").rstrip("/")
    for suffix in ("/v1", "/api/v1", "/api/v0"):
        if value.endswith(suffix):
            return value[: -len(suffix)]
    return value


_LLAMACPP_ROUTER_PROPS_MODELS = 64  # router-mode models asked for their own /props on one refresh


def _llamacpp_props_metadata_by_id(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if not isinstance(payload, dict):
        return {}
    model_id = str(payload.get("model_alias") or "").strip()
    if not model_id:
        return {}
    metadata = _llamacpp_props_metadata(payload)
    return {model_id: metadata} if metadata else {}


def _llamacpp_props_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    """One model's context and modalities from llama.cpp's /props."""
    if not isinstance(payload, dict):
        return {}
    metadata: dict[str, Any] = {}
    modalities = payload.get("modalities")
    if isinstance(modalities, dict):
        metadata["modalities"] = dict(modalities)
        if modalities.get("vision") is True:
            metadata["vision"] = True
            metadata["input_modalities"] = ["text", "image"]
        if modalities.get("audio") is True:
            metadata["audio"] = True
    settings = payload.get("default_generation_settings")
    if isinstance(settings, dict):
        metadata.update(settings)
        params = settings.get("params")
        if isinstance(params, dict):
            metadata.update({key: value for key, value in params.items() if key in _CONTEXT_METADATA_KEYS})
    for key in _CONTEXT_METADATA_KEYS:
        if key in payload:
            metadata[key] = payload[key]
    context_window = _metadata_context_window(metadata)
    if context_window:
        metadata["context_window"] = context_window
    _apply_native_capability_fields(metadata)
    return metadata


def _lmstudio_native_models_by_id(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        models = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for item in models:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or item.get("key") or "").strip()
        if not model_id:
            continue
        metadata = dict(item)
        _apply_native_capability_fields(metadata)
        loaded = _lmstudio_loaded_context(item)
        if loaded:
            # What a request gets is the context the model was loaded with, not its trained maximum.
            metadata["context_window"] = loaded
        result[model_id] = metadata
    return result


def _lmstudio_loaded_context(item: dict[str, Any]) -> int:
    """The context LM Studio loaded the model with: ``loaded_instances[].config.context_length`` (REST
    v1) or ``loaded_context_length`` (v0); the smallest when several instances are loaded; 0 when it
    isn't loaded."""
    found = [_positive_int(item.get("loaded_context_length"))]
    instances = item.get("loaded_instances")
    for instance in instances if isinstance(instances, list) else ():
        config = instance.get("config") if isinstance(instance, dict) else None
        if isinstance(config, dict):
            found.append(_positive_int(config.get("context_length")))
    found = [value for value in found if value > 0]
    return min(found) if found else 0


def _litellm_native_models_by_id(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        metadata = dict(item)
        model_info = item.get("model_info")
        if isinstance(model_info, dict):
            metadata.update(model_info)
            metadata["model_info"] = dict(model_info)
        litellm_params = item.get("litellm_params")
        if isinstance(litellm_params, dict):
            metadata.setdefault("litellm_params", dict(litellm_params))
        _apply_native_capability_fields(metadata)
        aliases = {
            str(item.get("model_group") or "").strip(),
            str(item.get("model_name") or "").strip(),
            str(item.get("id") or "").strip(),
        }
        if isinstance(model_info, dict):
            aliases.add(str(model_info.get("key") or "").strip())
        if isinstance(litellm_params, dict):
            aliases.add(str(litellm_params.get("model") or "").strip())
        for alias in {alias for alias in aliases if alias}:
            result[alias] = dict(metadata)
    return result


def _sglang_model_info_metadata_by_id(
    payload: dict[str, Any],
    *,
    model_ids: list[str],
) -> dict[str, dict[str, Any]]:
    if not isinstance(payload, dict):
        return {}
    metadata = dict(payload)
    _apply_native_capability_fields(metadata)
    aliases = {
        str(payload.get("model_path") or "").strip(),
        str(payload.get("tokenizer_path") or "").strip(),
        str(payload.get("served_model_name") or "").strip(),
    }
    for model_id in model_ids:
        if len(model_ids) == 1:
            aliases.add(str(model_id).strip())
    return {alias: dict(metadata) for alias in aliases if alias and metadata}
