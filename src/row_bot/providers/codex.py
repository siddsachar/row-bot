from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any

import row_bot.secret_store as secret_store

from row_bot.providers.models import (
    AuthMethod, ModelInfo, ModelModality, ModelTask, ProviderHealth, TransportMode, gpt_generation)
from row_bot.providers.oauth import DeviceCodePrompt, OAuthToken, expiry_from_seconds

CODEX_PROVIDER_ID = "codex"
CODEX_HOME_ENV = "CODEX_HOME"
DEFAULT_CODEX_HOME = pathlib.Path("~/.codex")
AUTH_FILENAME = "auth.json"
CODEX_OAUTH_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
CODEX_OAUTH_ISSUER = "https://auth.openai.com"
CODEX_OAUTH_TOKEN_URL = f"{CODEX_OAUTH_ISSUER}/oauth/token"
CODEX_MODELS_URL = "https://chatgpt.com/backend-api/codex/models?client_version=1.0.0"
CODEX_OAUTH_TIMEOUT_SECONDS = 15 * 60
SENSITIVE_KEY_PARTS = (
    "access",
    "api_key",
    "authorization",
    "credential",
    "id_token",
    "password",
    "refresh",
    "secret",
    "session",
    "token",
)


@dataclass(frozen=True)
class CodexDeviceFlow:
    verification_uri: str
    user_code: str
    device_auth_id: str
    expires_at: str
    interval_seconds: int = 5
    issuer: str = CODEX_OAUTH_ISSUER
    client_id: str = CODEX_OAUTH_CLIENT_ID

    @property
    def prompt(self) -> DeviceCodePrompt:
        return DeviceCodePrompt(
            verification_uri=self.verification_uri,
            user_code=self.user_code,
            expires_at=self.expires_at,
            interval_seconds=self.interval_seconds,
        )


@dataclass(frozen=True)
class CodexDeviceAuthorization:
    authorization_code: str
    code_verifier: str
    code_challenge: str = ""
    issuer: str = CODEX_OAUTH_ISSUER
    client_id: str = CODEX_OAUTH_CLIENT_ID


@dataclass(frozen=True)
class CodexTokenSet:
    access_token: str
    refresh_token: str = ""
    id_token: str = ""
    expires_at: str = ""
    account_id: str = ""
    plan_type: str = ""

    def oauth_token(self) -> OAuthToken:
        return OAuthToken(
            access_token=self.access_token,
            refresh_token=self.refresh_token,
            expires_at=self.expires_at,
        )


@dataclass(frozen=True)
class CodexTokenHealth:
    status: str
    detail: str
    credentials: CodexTokenSet = CodexTokenSet(access_token="")

    @property
    def runnable(self) -> bool:
        # "refresh_due": the access token ran out, and its refresh token renews it when it's next used.
        return self.status in {"valid", "refreshed", "refresh_due"} and bool(
            self.credentials.access_token and self.credentials.account_id
        )


FALLBACK_CODEX_MODELS = [
    {
        "id": "gpt-5.6-sol",
        "display_name": "GPT-5.6 Sol (ChatGPT)",
        "source_confidence": "documented_chatgpt_codex_model",
        "recommended": True,
    },
    {
        "id": "gpt-5.6-terra",
        "display_name": "GPT-5.6 Terra (ChatGPT)",
        "source_confidence": "documented_chatgpt_codex_model",
        "recommended": False,
    },
    {
        "id": "gpt-5.6-luna",
        "display_name": "GPT-5.6 Luna (ChatGPT)",
        "source_confidence": "documented_chatgpt_codex_model",
        "recommended": False,
    },
    {
        "id": "gpt-5.5",
        "display_name": "GPT-5.5 (ChatGPT)",
        "source_confidence": "documented_chatgpt_codex_model",
        "recommended": False,
    },
    {
        "id": "gpt-5.4",
        "display_name": "GPT-5.4 (ChatGPT)",
        "source_confidence": "documented_chatgpt_codex_model",
        "recommended": False,
    },
    {
        "id": "gpt-5.4-mini",
        "display_name": "GPT-5.4 Mini (ChatGPT)",
        "source_confidence": "documented_chatgpt_codex_model",
        "recommended": False,
    },
    {
        "id": "gpt-5.3-codex",
        "display_name": "GPT-5.3 Codex (ChatGPT)",
        "source_confidence": "documented_chatgpt_codex_model",
        "recommended": False,
    },
    {
        "id": "gpt-5.3-codex-spark",
        "display_name": "GPT-5.3 Codex Spark (ChatGPT Pro)",
        "source_confidence": "documented_chatgpt_pro_preview_model",
        "recommended": False,
    },
    {
        "id": "gpt-5.2",
        "display_name": "GPT-5.2 (ChatGPT)",
        "source_confidence": "documented_chatgpt_codex_alternative",
        "recommended": False,
    },
]
CURATED_CODEX_MODELS = FALLBACK_CODEX_MODELS


def codex_home() -> pathlib.Path:
    return pathlib.Path(os.environ.get(CODEX_HOME_ENV) or DEFAULT_CODEX_HOME).expanduser()


def codex_auth_path(home: pathlib.Path | str | None = None) -> pathlib.Path:
    root = pathlib.Path(home).expanduser() if home is not None else codex_home()
    return root / AUTH_FILENAME


def path_hash(path: pathlib.Path | str) -> str:
    expanded = pathlib.Path(path).expanduser()
    return hashlib.sha256(str(expanded).encode("utf-8")).hexdigest()[:12]


def _value_type(value: Any) -> str:
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if value is None:
        return "null"
    return type(value).__name__


def _looks_sensitive(key: str) -> bool:
    normalized = str(key or "").lower().replace("-", "_")
    return any(part in normalized for part in SENSITIVE_KEY_PARTS)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _safe_error_body(response: Any) -> str:
    try:
        text = str(getattr(response, "text", "") or "")
    except Exception:
        text = ""
    return text[:300]


def _json_response(response: Any) -> dict[str, Any]:
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError("Codex auth response was not a JSON object.")
    return payload


def _new_http_client(timeout: float = 30.0) -> Any:
    import httpx

    return httpx.Client(timeout=timeout)


def _is_pytest_running() -> bool:
    return "PYTEST_CURRENT_TEST" in os.environ


def _clean_model_id(value: Any) -> str:
    return str(value or "").strip()


def _is_hidden_codex_model(item: dict[str, Any]) -> bool:
    if item.get("hidden") is True or item.get("is_hidden") is True:
        return True
    if item.get("supported_in_api") is False:
        return True
    visibility = str(item.get("visibility") or item.get("status") or "").strip().lower()
    return visibility in {"hide", "hidden", "internal", "disabled", "unavailable"}


def _normalize_modalities(value: Any) -> set[str]:
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        values = []
    normalized: set[str] = set()
    for item in values:
        text = str(item or "").strip().lower()
        if text in {"text", "image", "audio", "video"}:
            normalized.add(text)
    return normalized


def _codex_model_info(
    model_id: str,
    *,
    display_name: str | None = None,
    context_window: int = 0,
    input_modalities: set[str] | None = None,
    source_confidence: str = "documented_chatgpt_codex_model",
    source: str = "codex_fallback_catalog",
    tool_calling: bool | None = None,
    streaming: bool | None = True,
) -> ModelInfo:
    from row_bot.providers.reasoning import reasoning_metadata_for_catalog

    inputs = set(input_modalities or {ModelModality.TEXT.value})
    if not inputs:
        inputs = {ModelModality.TEXT.value}
    capabilities = {"text", "chat"}
    if streaming:
        capabilities.add("streaming")
    if ModelModality.IMAGE.value in inputs:
        capabilities.add("vision")
    if tool_calling:
        capabilities.add("tool_calling")
    return ModelInfo(
        provider_id=CODEX_PROVIDER_ID,
        model_id=model_id,
        display_name=display_name or model_id,
        context_window=int(context_window or 0),
        transport=TransportMode.OPENAI_RESPONSES,
        capabilities=frozenset(capabilities),
        input_modalities=frozenset(inputs),
        output_modalities=frozenset({ModelModality.TEXT.value}),
        tasks=frozenset({ModelTask.RESPONSES.value}),
        tool_calling=tool_calling,
        streaming=streaming,
        endpoint_compatibility=frozenset({TransportMode.OPENAI_RESPONSES}),
        source_confidence=source_confidence,
        risk_label="subscription",
        source=source,
        reasoning=reasoning_metadata_for_catalog(CODEX_PROVIDER_ID, model_id, {}),
    )


def _codex_model_info_with_capabilities(model_info: ModelInfo, capabilities: set[str]) -> ModelInfo:
    merged = set(model_info.capabilities) | {str(item) for item in capabilities if str(item)}
    return replace(model_info, capabilities=frozenset(merged))


def _codex_model_info_from_live_item(item: dict[str, Any]) -> ModelInfo | None:
    if not isinstance(item, dict) or _is_hidden_codex_model(item):
        return None
    model_id = _clean_model_id(item.get("slug") or item.get("id") or item.get("model"))
    if not model_id:
        return None
    display_name = _clean_model_id(
        item.get("display_name")
        or item.get("displayName")
        or item.get("name")
        or model_id
    )
    context_window = item.get("context_window") or item.get("contextWindow") or item.get("contextTokens") or 0
    try:
        context_window = int(context_window or 0)
    except (TypeError, ValueError):
        context_window = 0
    input_modalities = _normalize_modalities(
        item.get("input_modalities")
        or item.get("inputModalities")
        or item.get("modalities")
    ) or {ModelModality.TEXT.value}
    tool_calling = item.get("tool_calling") or item.get("supports_tools") or item.get("supportsTools")
    if tool_calling is not None:
        tool_calling = bool(tool_calling)
    info = _codex_model_info(
        model_id,
        display_name=display_name,
        context_window=context_window,
        input_modalities=input_modalities,
        source_confidence="live_chatgpt_codex_catalog",
        source="codex_live_catalog",
        tool_calling=tool_calling,
        streaming=item.get("streaming") if isinstance(item.get("streaming"), bool) else True,
    )
    # The /models list names each model's levels as objects, ``supported_reasoning_levels: [{"effort": "low",
    # "description": ...}]`` with ``default_reasoning_level`` (ModelInfo in codex-rs/protocol/src/openai_models.rs,
    # openai/codex rust-v0.171.0); Codex's app server says ``supportedReasoningEfforts: [{"reasoningEffort": ...}]``
    # and ``defaultReasoningEffort``; older lists named them as strings.
    from row_bot.providers.reasoning import ReasoningCapabilities, effort_names

    levels = next(filter(None, (effort_names(item.get(key)) for key in (
        "supported_reasoning_levels", "supportedReasoningLevels",
        "supported_reasoning_efforts", "supportedReasoningEfforts",
    ))), ())
    if levels:
        default = next((item[key] for key in (
            "default_reasoning_level", "defaultReasoningLevel",
            "default_reasoning_effort", "defaultReasoningEffort",
        ) if isinstance(item.get(key), str)), "")
        reasoning = ReasoningCapabilities(
            supported_efforts=levels,
            default_effort=default,
            source="codex_live_catalog",
            request_style="openai_responses",
        ).to_json()
        return replace(_codex_model_info_with_capabilities(info, {"reasoning"}), reasoning=reasoning)
    return info


def _codex_model_cache_row(model_info: ModelInfo) -> dict[str, Any]:
    return {
        "id": model_info.model_id,
        "display_name": model_info.display_name,
        "context_window": model_info.context_window,
        "input_modalities": sorted(model_info.input_modalities),
        "output_modalities": sorted(model_info.output_modalities),
        "tasks": sorted(model_info.tasks),
        "capabilities": sorted(model_info.capabilities),
        "tool_calling": model_info.tool_calling,
        "streaming": model_info.streaming,
        "source_confidence": model_info.source_confidence,
        "source": model_info.source,
        "reasoning": dict(model_info.reasoning) if model_info.reasoning else None,
    }


def _codex_model_info_from_cache_row(row: dict[str, Any]) -> ModelInfo | None:
    model_id = _clean_model_id(row.get("id") or row.get("model_id"))
    if not model_id:
        return None
    info = _codex_model_info(
        model_id,
        display_name=_clean_model_id(row.get("display_name") or model_id),
        context_window=int(row.get("context_window") or 0),
        input_modalities=_normalize_modalities(row.get("input_modalities")) or {ModelModality.TEXT.value},
        source_confidence=str(row.get("source_confidence") or "cached_chatgpt_codex_catalog"),
        source=str(row.get("source") or "codex_cached_catalog"),
        tool_calling=row.get("tool_calling") if isinstance(row.get("tool_calling"), bool) else None,
        streaming=row.get("streaming") if isinstance(row.get("streaming"), bool) else True,
    )
    capabilities = _normalize_modalities([])
    raw_capabilities = row.get("capabilities")
    if isinstance(raw_capabilities, str):
        capabilities = {raw_capabilities}
    elif isinstance(raw_capabilities, (list, tuple, set, frozenset)):
        capabilities = {str(item) for item in raw_capabilities if str(item)}
    if capabilities:
        info = _codex_model_info_with_capabilities(info, capabilities)
    if isinstance(row.get("reasoning"), dict):
        info = replace(info, reasoning=dict(row["reasoning"]))
    return info


def _decode_jwt_claims(token: str) -> dict[str, Any]:
    if not isinstance(token, str) or not token.strip():
        return {}
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    try:
        import base64

        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")))
        return claims if isinstance(claims, dict) else {}
    except Exception:
        return {}


def codex_token_metadata(access_token: str = "", id_token: str = "") -> dict[str, Any]:
    claims = _decode_jwt_claims(access_token) or _decode_jwt_claims(id_token)
    auth_claims = claims.get("https://api.openai.com/auth")
    if not isinstance(auth_claims, dict):
        auth_claims = {}
    account_id = auth_claims.get("chatgpt_account_id")
    plan_type = auth_claims.get("chatgpt_plan_type")
    exp = claims.get("exp")
    expires_at = ""
    if isinstance(exp, (int, float)):
        try:
            expires_at = datetime.fromtimestamp(float(exp), timezone.utc).isoformat()
        except Exception:
            expires_at = ""
    return {
        "account_id": account_id if isinstance(account_id, str) else "",
        "account_id_hash": secret_store.fingerprint(account_id) if isinstance(account_id, str) and account_id else "",
        "plan_type": plan_type if isinstance(plan_type, str) else "",
        "expires_at": expires_at,
    }


def _parse_expires_at(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _expires_soon(expires_at: str, *, skew_seconds: int = 120) -> bool:
    parsed = _parse_expires_at(expires_at)
    if parsed is None:
        return False
    return parsed <= _utcnow() + timedelta(seconds=max(0, skew_seconds))


def codex_runtime_credentials(*, refresh_if_needed: bool = True, http_client: Any | None = None, _snapshot: tuple | None = None) -> CodexTokenSet:
    """Return Row-Bot-owned Codex OAuth credentials for direct runtime use.

    This intentionally ignores metadata-only external CLI references. Runtime
    callers need actual bearer/account values, which Row-Bot only treats as
    available when they are stored in its provider keyring namespace.
    """
    from dataclasses import replace
    from row_bot.providers.auth_store import read_provider_oauth_bundle_snapshot

    captured, provider_cfg, revision = _snapshot if _snapshot is not None else read_provider_oauth_bundle_snapshot(CODEX_PROVIDER_ID)

    access_token = captured["access_token"]
    refresh_token = captured["refresh_token"]
    id_token = captured["id_token"]
    account_id = captured["account"]
    if provider_cfg.get("source") != AuthMethod.OAUTH_DEVICE.value or provider_cfg.get("auth_method") != AuthMethod.OAUTH_DEVICE.value:
        return CodexTokenSet(access_token="")
    expires_at = str(provider_cfg.get("expires_at") or "")
    plan_type = str(provider_cfg.get("plan_type") or "")

    metadata = codex_token_metadata(access_token, id_token)
    if not account_id:
        account_id = str(metadata.get("account_id") or "")
    if not expires_at:
        expires_at = str(metadata.get("expires_at") or "")
    if not plan_type:
        plan_type = str(metadata.get("plan_type") or "")

    if refresh_if_needed and refresh_token and (not access_token or _expires_soon(expires_at)):
        refreshed = refresh_saved_codex(refresh_token, http_client=http_client)
        access_token = refreshed.access_token
        refresh_token = refreshed.refresh_token or refresh_token
        id_token = refreshed.id_token or id_token
        account_id = refreshed.account_id or account_id
        expires_at = refreshed.expires_at or expires_at
        plan_type = refreshed.plan_type or plan_type

    return CodexTokenSet(
        access_token=access_token,
        refresh_token=refresh_token,
        id_token=id_token,
        expires_at=expires_at,
        account_id=account_id,
        plan_type=plan_type,
    )


def check_codex_token_health(*, refresh_if_needed: bool = True, http_client: Any | None = None) -> CodexTokenHealth:
    """Probe Codex OAuth credentials and silently refresh when possible."""
    from dataclasses import replace
    from row_bot.providers.auth_store import read_provider_oauth_bundle_snapshot
    try:
        captured = read_provider_oauth_bundle_snapshot(CODEX_PROVIDER_ID)
        credentials = codex_runtime_credentials(refresh_if_needed=False, _snapshot=captured)
    except Exception as exc:
        return CodexTokenHealth("error", f"Could not read ChatGPT credentials: {exc}")

    if not credentials.access_token and not credentials.refresh_token:
        return CodexTokenHealth(
            "missing",
            "ChatGPT needs to be connected in Settings › Models before Codex models can run.",
            credentials,
        )

    should_refresh = bool(
        refresh_if_needed
        and credentials.refresh_token
        and (not credentials.access_token or _expires_soon(credentials.expires_at))
    )
    if should_refresh:
        try:
            refreshed = refresh_saved_codex(credentials.refresh_token, http_client=http_client)
            credentials = CodexTokenSet(
                access_token=refreshed.access_token,
                refresh_token=refreshed.refresh_token or credentials.refresh_token,
                id_token=refreshed.id_token or credentials.id_token,
                expires_at=refreshed.expires_at or credentials.expires_at,
                account_id=refreshed.account_id or credentials.account_id,
                plan_type=refreshed.plan_type or credentials.plan_type,
            )
            return CodexTokenHealth("refreshed", "ChatGPT token refreshed successfully.", credentials)
        except Exception as exc:
            text = str(exc)
            lowered = text.lower()
            if any(marker in lowered for marker in ("invalid_grant", "revoked", "expired")):
                return CodexTokenHealth(
                    "expired",
                    "ChatGPT sign-in expired or was revoked. Reconnect ChatGPT in Settings › Models.",
                    credentials,
                )
            return CodexTokenHealth("error", f"ChatGPT token refresh failed: {text}", credentials)

    if not credentials.access_token:
        return CodexTokenHealth(
            "missing",
            "ChatGPT access token is missing and no refresh was possible. Reconnect ChatGPT in Settings › Models.",
            credentials,
        )
    if not credentials.account_id:
        return CodexTokenHealth(
            "expired",
            "ChatGPT account id is missing. Reconnect ChatGPT in Settings › Models.",
            credentials,
        )
    if _expires_soon(credentials.expires_at):
        if credentials.refresh_token:  # Not refreshed now: the next request renews it (B351).
            return CodexTokenHealth("refresh_due", "ChatGPT token renews when it's next used.", credentials)
        return CodexTokenHealth(
            "expired",
            "ChatGPT token is expired and no refresh token is available. Reconnect ChatGPT in Settings › Models.",
            credentials,
        )
    return CodexTokenHealth("valid", "ChatGPT token is valid.", credentials)


def codex_runtime_available() -> bool:
    """Whether a Codex model can run now, renewing an expired access token first (B351)."""
    try:
        health = check_codex_token_health(refresh_if_needed=True)
    except Exception:
        return False
    return health.runnable


def codex_reconnect_message(detail: str = "") -> str:
    suffix = f" {detail}" if detail else ""
    return (
        "ChatGPT needs to be reconnected before using this Codex model. "
        "Open Settings › Models › ChatGPT / Codex, reconnect, then try again."
        f"{suffix}"
    )


def fetch_codex_model_infos(
    *,
    access_token: str | None = None,
    account_id: str | None = None,
    http_client: Any | None = None,
) -> list[ModelInfo]:
    token = str(access_token or "").strip()
    if not token:
        credentials = codex_runtime_credentials(refresh_if_needed=True)
        token = credentials.access_token
        account_id = account_id or credentials.account_id
    if not token:
        return []
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    if account_id:
        headers["ChatGPT-Account-ID"] = str(account_id)
    client = http_client or _new_http_client(timeout=10.0)
    owns_client = http_client is None
    try:
        response = client.get(CODEX_MODELS_URL, headers=headers, timeout=10.0)
    finally:
        if owns_client:
            client.close()
    status_code = int(getattr(response, "status_code", 0) or 0)
    if status_code < 200 or status_code >= 300:
        return []
    try:
        payload = response.json()
    except Exception:
        return []
    if not isinstance(payload, dict):
        return []
    entries = payload.get("models") or payload.get("data") or []
    if not isinstance(entries, list):
        return []
    infos: list[ModelInfo] = []
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        info = _codex_model_info_from_live_item(item)
        if not info or info.model_id in seen:
            continue
        seen.add(info.model_id)
        infos.append(info)
    return infos


def _save_codex_catalog_cache(infos: list[ModelInfo]) -> None:
    if not infos:
        return
    from row_bot.providers.config import update_provider_config

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.setdefault("providers", {}).setdefault(CODEX_PROVIDER_ID, {})
        entry["catalog_cache"] = {
            "fetched_at": _utcnow().isoformat(),
            "source": "live_chatgpt_codex_catalog",
            "models": [_codex_model_cache_row(info) for info in infos],
        }

    update_provider_config(_update)


def _load_codex_catalog_cache() -> list[ModelInfo]:
    from row_bot.providers.config import load_provider_config

    cache = load_provider_config().get("providers", {}).get(CODEX_PROVIDER_ID, {}).get("catalog_cache")
    if not isinstance(cache, dict):
        return []
    rows = cache.get("models")
    if not isinstance(rows, list):
        return []
    infos: list[ModelInfo] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        info = _codex_model_info_from_cache_row(row)
        if not info or info.model_id in seen:
            continue
        seen.add(info.model_id)
        infos.append(info)
    return infos


def fallback_codex_model_infos() -> list[ModelInfo]:
    return [
        _codex_model_info(
            str(model["id"]),
            display_name=str(model["display_name"]),
            input_modalities=set(model.get("input_modalities") or ({ModelModality.TEXT.value, ModelModality.IMAGE.value} if gpt_generation(str(model["id"])) >= 5 else {ModelModality.TEXT.value})),
            source_confidence=str(model.get("source_confidence") or "documented_chatgpt_codex_model"),
            source="codex_documented_fallback_catalog",
            tool_calling=None,
            streaming=True,
        )
        for model in FALLBACK_CODEX_MODELS
    ]


def summarize_auth_json(path: pathlib.Path | str | None = None) -> dict[str, Any]:
    """Return display-safe metadata about a Codex auth cache.

    The Codex docs state that file-based credentials live in ``auth.json`` and
    must be treated like a password. This function never returns values from the
    file; it only returns top-level key names and broad JSON types.
    """
    target = pathlib.Path(path).expanduser() if path is not None else codex_auth_path()
    summary: dict[str, Any] = {
        "label": str(path or pathlib.Path("~/.codex") / AUTH_FILENAME),
        "path_hash": path_hash(target),
        "exists": target.exists(),
        "key_names": [],
        "key_types": {},
        "sensitive_key_names": [],
        "error": "",
    }
    if not target.exists():
        return summary
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        summary["error"] = "invalid_json"
        return summary
    if not isinstance(payload, dict):
        summary["error"] = "not_object"
        return summary
    key_names = sorted(str(key) for key in payload.keys())
    summary["key_names"] = key_names
    summary["key_types"] = {str(key): _value_type(value) for key, value in payload.items()}
    summary["sensitive_key_names"] = [key for key in key_names if _looks_sensitive(key)]
    return summary


def codex_cli_info(binary: str = "codex") -> dict[str, Any]:
    source = shutil.which(binary) or ""
    return {
        "installed": bool(source),
        "source": source,
    }


def discover_codex_credentials(
    *,
    auth_path: pathlib.Path | str | None = None,
    binary: str = "codex",
) -> dict[str, Any]:
    auth_summary = summarize_auth_json(auth_path)
    cli = codex_cli_info(binary)
    return {
        "provider_id": CODEX_PROVIDER_ID,
        "source": "codex_cli",
        "label": auth_summary["label"],
        "path_hash": auth_summary["path_hash"],
        "exists": auth_summary["exists"],
        "cli_installed": cli["installed"],
        "cli_source": cli["source"],
        "auth_key_names": auth_summary["key_names"],
        "auth_key_types": auth_summary["key_types"],
        "auth_sensitive_key_names": auth_summary["sensitive_key_names"],
        "auth_error": auth_summary["error"],
    }


def start_codex_device_flow(
    *,
    http_client: Any | None = None,
    issuer: str = CODEX_OAUTH_ISSUER,
    client_id: str = CODEX_OAUTH_CLIENT_ID,
) -> CodexDeviceFlow:
    """Start OpenAI's Codex device-code flow without persisting secrets."""
    normalized_issuer = str(issuer or CODEX_OAUTH_ISSUER).rstrip("/")
    client = http_client or _new_http_client()
    owns_client = http_client is None
    try:
        response = client.post(
            f"{normalized_issuer}/api/accounts/deviceauth/usercode",
            json={"client_id": client_id},
            headers={"Content-Type": "application/json"},
        )
    finally:
        if owns_client:
            client.close()

    status_code = int(getattr(response, "status_code", 0) or 0)
    if status_code < 200 or status_code >= 300:
        raise RuntimeError(f"Codex device-code request failed with HTTP {status_code}: {_safe_error_body(response)}")
    payload = _json_response(response)
    user_code = str(payload.get("user_code") or payload.get("usercode") or "").strip()
    device_auth_id = str(payload.get("device_auth_id") or "").strip()
    if not user_code or not device_auth_id:
        raise RuntimeError("Codex device-code response was missing user_code or device_auth_id.")
    try:
        interval_seconds = int(str(payload.get("interval") or "5").strip())
    except ValueError:
        interval_seconds = 5
    return CodexDeviceFlow(
        verification_uri=f"{normalized_issuer}/codex/device",
        user_code=user_code,
        device_auth_id=device_auth_id,
        interval_seconds=max(0, interval_seconds),
        expires_at=expiry_from_seconds(CODEX_OAUTH_TIMEOUT_SECONDS),
        issuer=normalized_issuer,
        client_id=client_id,
    )


def poll_codex_device_authorization(
    flow: CodexDeviceFlow,
    *,
    http_client: Any | None = None,
) -> CodexDeviceAuthorization | None:
    """Poll once for a Codex authorization code. Returns None while pending."""
    client = http_client or _new_http_client()
    owns_client = http_client is None
    try:
        response = client.post(
            f"{flow.issuer.rstrip('/')}/api/accounts/deviceauth/token",
            json={"device_auth_id": flow.device_auth_id, "user_code": flow.user_code},
            headers={"Content-Type": "application/json"},
        )
    finally:
        if owns_client:
            client.close()

    status_code = int(getattr(response, "status_code", 0) or 0)
    if status_code in {403, 404}:
        return None
    if status_code < 200 or status_code >= 300:
        raise RuntimeError(f"Codex device authorization failed with HTTP {status_code}: {_safe_error_body(response)}")
    payload = _json_response(response)
    authorization_code = str(payload.get("authorization_code") or "").strip()
    code_verifier = str(payload.get("code_verifier") or "").strip()
    code_challenge = str(payload.get("code_challenge") or "").strip()
    if not authorization_code or not code_verifier:
        raise RuntimeError("Codex device authorization response was missing authorization_code or code_verifier.")
    return CodexDeviceAuthorization(
        authorization_code=authorization_code,
        code_verifier=code_verifier,
        code_challenge=code_challenge,
        issuer=flow.issuer,
        client_id=flow.client_id,
    )


def wait_for_codex_device_authorization(
    flow: CodexDeviceFlow,
    *,
    http_client: Any | None = None,
    timeout_seconds: int = CODEX_OAUTH_TIMEOUT_SECONDS,
    sleep: Any = time.sleep,
) -> CodexDeviceAuthorization:
    deadline = time.monotonic() + max(0, timeout_seconds)
    while True:
        authorization = poll_codex_device_authorization(flow, http_client=http_client)
        if authorization is not None:
            return authorization
        if time.monotonic() >= deadline:
            raise TimeoutError("Codex device authorization timed out.")
        sleep_for = min(max(0, flow.interval_seconds), max(0, deadline - time.monotonic()))
        sleep(sleep_for)


def _token_set_from_payload(payload: dict[str, Any]) -> CodexTokenSet:
    access_token = str(payload.get("access_token") or "").strip()
    if not access_token:
        raise RuntimeError("Codex token response did not include an access_token.")
    refresh_token = str(payload.get("refresh_token") or "").strip()
    id_token = str(payload.get("id_token") or "").strip()
    metadata = codex_token_metadata(access_token, id_token)
    expires_at = metadata.get("expires_at") or ""
    expires_in = payload.get("expires_in")
    if not expires_at and isinstance(expires_in, (int, float)):
        expires_at = (_utcnow() + timedelta(seconds=max(0, float(expires_in)))).isoformat()
    return CodexTokenSet(
        access_token=access_token,
        refresh_token=refresh_token,
        id_token=id_token,
        expires_at=expires_at,
        account_id=str(metadata.get("account_id") or ""),
        plan_type=str(metadata.get("plan_type") or ""),
    )


def exchange_codex_device_authorization(
    authorization: CodexDeviceAuthorization,
    *,
    http_client: Any | None = None,
) -> CodexTokenSet:
    client = http_client or _new_http_client()
    owns_client = http_client is None
    try:
        response = client.post(
            f"{authorization.issuer.rstrip('/')}/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": authorization.authorization_code,
                "redirect_uri": f"{authorization.issuer.rstrip('/')}/deviceauth/callback",
                "client_id": authorization.client_id,
                "code_verifier": authorization.code_verifier,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    finally:
        if owns_client:
            client.close()

    status_code = int(getattr(response, "status_code", 0) or 0)
    if status_code < 200 or status_code >= 300:
        raise RuntimeError(f"Codex token exchange failed with HTTP {status_code}: {_safe_error_body(response)}")
    return _token_set_from_payload(_json_response(response))


class CodexRenewalError(RuntimeError):
    """ChatGPT's sign-in couldn't be renewed; ``ended`` when only signing in again helps."""

    def __init__(self, message: str, *, ended: bool = False) -> None:
        super().__init__(message)
        self.ended = ended


def refresh_codex_token(refresh_token: str, *, http_client: Any | None = None) -> CodexTokenSet:
    if not str(refresh_token or "").strip():
        raise CodexRenewalError("Codex refresh token is missing.", ended=True)
    client = http_client or _new_http_client()
    owns_client = http_client is None
    try:
        response = client.post(
            CODEX_OAUTH_TOKEN_URL,
            json={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": CODEX_OAUTH_CLIENT_ID,
            },
            headers={"Content-Type": "application/json"},
        )
    finally:
        if owns_client:
            client.close()

    status_code = int(getattr(response, "status_code", 0) or 0)
    if status_code < 200 or status_code >= 300:
        body = _safe_error_body(response)
        ended = status_code == 401 or any(word in body.lower() for word in ("invalid_grant", "revoked", "expired"))
        raise CodexRenewalError(f"Codex token refresh failed with HTTP {status_code}: {body}", ended=ended)
    payload = _json_response(response)
    if not payload.get("refresh_token"):
        payload["refresh_token"] = refresh_token
    return _token_set_from_payload(payload)


def refresh_saved_codex(stale_refresh_token: str, *, http_client: Any | None = None) -> CodexTokenSet:
    """Renew the saved ChatGPT sign-in and save it; what every caller uses instead of renewing on its own.

    One renewal at a time, across threads and Row-Bot processes: OpenAI's refresh tokens work once, so two callers
    renewing the same one together (the Settings check, a chat, an image) made the second fail. When the saved
    refresh token is no longer ``stale_refresh_token``, someone renewed it meanwhile, and that sign-in is returned
    without asking OpenAI again. A renewal is saved even when another setting was saved meanwhile.
    """
    from row_bot.providers.auth_store import read_provider_oauth_bundle_snapshot, save_renewed_sign_in
    from row_bot.providers.config import ProviderConfigError, sign_in_renewal

    try:
        with sign_in_renewal(CODEX_PROVIDER_ID):
            captured = read_provider_oauth_bundle_snapshot(CODEX_PROVIDER_ID)
            current = codex_runtime_credentials(refresh_if_needed=False, _snapshot=captured)
            if current.access_token and current.refresh_token and current.refresh_token != stale_refresh_token:
                return current
            refreshed = refresh_codex_token(current.refresh_token, http_client=http_client)
            refreshed = replace(refreshed, refresh_token=refreshed.refresh_token or current.refresh_token,
                                id_token=refreshed.id_token or current.id_token,
                                account_id=refreshed.account_id or current.account_id)
            saved = save_renewed_sign_in(
                CODEX_PROVIDER_ID, lambda revision: save_codex_oauth_tokens(refreshed, expected_revision=revision),
                spent=current.refresh_token, revision=captured[2])
    except ProviderConfigError as exc:
        if str(exc) != "sign_in_renewal_busy":
            raise
        raise CodexRenewalError("ChatGPT's sign-in is being renewed; try again in a moment.") from None
    return replace(refreshed, expires_at=refreshed.expires_at or str(saved.get("expires_at") or ""),
                   plan_type=refreshed.plan_type or str(saved.get("plan_type") or current.plan_type))


def save_codex_oauth_tokens(token_set: CodexTokenSet, *, expected_revision: str | None = None,
                            validate: Any = lambda: None, command_proof: dict | None = None) -> dict[str, Any]:
    """Persist Row-Bot-owned Codex OAuth tokens in keyring and metadata in providers.json."""
    from row_bot.providers.auth_store import replace_provider_oauth_bundle

    if not token_set.access_token:
        raise ValueError("missing_access_token")

    token_metadata = codex_token_metadata(token_set.access_token, token_set.id_token)
    fingerprint = secret_store.fingerprint(token_set.access_token)
    now = _utcnow().isoformat()

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.setdefault("providers", {}).setdefault(CODEX_PROVIDER_ID, {})
        entry.update({
            "provider_id": CODEX_PROVIDER_ID,
            "auth_method": AuthMethod.OAUTH_DEVICE.value,
            "configured": True,
            "health": ProviderHealth.CONNECTED.value,
            "source": AuthMethod.OAUTH_DEVICE.value,
            "fingerprint": fingerprint,
            "expires_at": token_set.expires_at or token_metadata.get("expires_at") or "",
            "account_id_hash": token_metadata.get("account_id_hash") or "",
            "plan_type": token_set.plan_type or token_metadata.get("plan_type") or "",
            "updated_at": now,
            "last_error": "",
            "external_reference_exists": False,
        })

    return replace_provider_oauth_bundle(CODEX_PROVIDER_ID, {"access_token": token_set.access_token, "refresh_token": token_set.refresh_token, "id_token": token_set.id_token, "account": token_set.account_id},
        update_metadata=_update, expected_revision=expected_revision, validate=validate, command_proof=command_proof)


def external_reference_metadata(path: pathlib.Path | str | None = None) -> dict[str, Any]:
    discovered = discover_codex_credentials(auth_path=path)
    return {
        "provider_id": CODEX_PROVIDER_ID,
        "source": "external_cli",
        "external_reference_label": discovered["label"],
        "external_reference_path_hash": discovered["path_hash"],
        "external_reference_exists": bool(discovered["exists"]),
        "auth_key_names": list(discovered.get("auth_key_names") or []),
        "auth_sensitive_key_names": list(discovered.get("auth_sensitive_key_names") or []),
    }


def save_external_reference(path: pathlib.Path | str | None = None, *, expected_revision: str | None = None,
                            validate: Any = lambda: None, command_proof: dict | None = None,
                            _captured_metadata: dict | None = None) -> dict[str, Any]:
    """Persist an explicit reference to an existing Codex auth cache.

    This records only metadata. It never copies token values from the external
    file and never edits Codex CLI-managed files.
    """
    from row_bot.providers.config import update_provider_config, provider_config_revision, ProviderConfigError

    validate()
    metadata = dict(_captured_metadata) if _captured_metadata is not None else external_reference_metadata(path)

    def _update(cfg: dict[str, Any]) -> None:
        validate()
        if expected_revision is not None and provider_config_revision(cfg) != expected_revision:
            raise ProviderConfigError("revision_conflict")
        entry = cfg.setdefault("providers", {}).setdefault(CODEX_PROVIDER_ID, {})
        if (_captured_metadata is not None and entry and entry.get("source") != "external_cli"
                and not (entry.get("oauth_bundle_ref") == {"cleared": True} and isinstance(entry.get("oauth_bundle_previous"), dict))):
            entry["oauth_bundle_previous"] = {"reference": entry.get("oauth_bundle_ref", {"legacy": True}),
                "metadata": {name: value for name, value in entry.items() if name not in {"oauth_bundle_previous", "oauth_bundle_ref", "oauth_bundle_command"}}}
        entry.update(metadata)
        entry.update({
            "provider_id": CODEX_PROVIDER_ID,
            "auth_method": AuthMethod.EXTERNAL_CLI.value,
            "configured": bool(metadata["external_reference_exists"]),
            "health": ProviderHealth.CONNECTED.value if metadata["external_reference_exists"] else ProviderHealth.MISSING_AUTH.value,
            "source": "external_cli",
            "fingerprint": "",
            "last_error": "" if metadata["external_reference_exists"] else "Codex auth cache was not found.",
        })

        if command_proof is not None:
            entry["subscription_options_command"] = dict(command_proof)
        else:
            entry.pop("subscription_options_command", None)
        validate()

    cfg = update_provider_config(_update)
    return dict(cfg.get("providers", {}).get(CODEX_PROVIDER_ID, {}))


def disconnect_codex_metadata(*, remove_row_bot_tokens: bool = True, expected_revision: str | None = None,
                                  validate: Any = lambda: None, command_proof: dict | None = None) -> None:
    """Remove Row-Bot-owned Codex metadata and optional Row-Bot-owned token secrets."""
    from row_bot.providers.auth_store import replace_provider_oauth_bundle, disconnect_provider_oauth_metadata

    def _update(cfg: dict[str, Any]) -> None:
        cfg.setdefault("providers", {}).pop(CODEX_PROVIDER_ID, None)

    if remove_row_bot_tokens:
        replace_provider_oauth_bundle(CODEX_PROVIDER_ID, None, update_metadata=_update,
            expected_revision=expected_revision, validate=validate, command_proof=command_proof)
    else:
        disconnect_provider_oauth_metadata(CODEX_PROVIDER_ID, update_metadata=_update,
            expected_revision=expected_revision, validate=validate)


def list_codex_model_infos(*, force_refresh: bool = False, http_client: Any | None = None) -> list[ModelInfo]:
    if force_refresh or (http_client is not None):
        try:
            live_infos = fetch_codex_model_infos(http_client=http_client)
        except Exception:
            live_infos = []
        if live_infos:
            _save_codex_catalog_cache(live_infos)
            return live_infos

    cached_infos = _load_codex_catalog_cache()
    if cached_infos:
        return cached_infos
    return fallback_codex_model_infos()


def list_codex_model_infos_for_status() -> list[ModelInfo]:
    """Return Codex catalog metadata for status cards without live discovery."""
    cached_infos = _load_codex_catalog_cache()
    if cached_infos:
        return cached_infos
    return fallback_codex_model_infos()
