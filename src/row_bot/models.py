import contextvars
from dataclasses import dataclass
from datetime import datetime, timezone
import ipaddress
import json
import logging
import os
import threading
from urllib.parse import urlparse
import urllib.error
import urllib.request

from row_bot.data_paths import get_row_bot_data_dir
from row_bot.providers.minimax import ANTHROPIC_BASE_URL as MINIMAX_ANTHROPIC_BASE_URL
from row_bot.providers.minimax import supports_multimodal_input
from row_bot.providers.presets import PRESETS

try:
    import ollama as _ollama_mod
except ImportError:
    _ollama_mod = None  # type: ignore[assignment]

ChatOllama = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)

# ── Cloud provider URLs ─────────────────────────────────────────────────────
OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
REQUESTY_BASE_URL = "https://router.requesty.ai/v1"
ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1"
GOOGLE_GENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
XAI_BASE_URL = "https://api.x.ai/v1"
OLLAMA_CLOUD_BASE_URL = "https://ollama.com"
ATLASCLOUD_BASE_URL = "https://api.atlascloud.ai/v1"

# Provider-qualified maintained capacities. These are deliberately narrow:
# an unknown model must not inherit a plausible-looking generic capacity.
_EXACT_CONTEXT_LIMITS: dict[str, tuple[tuple[str, int], ...]] = {
    "openai": (
    ("gpt-4.1",       1_048_576),   # gpt-4.1 / mini / nano  — 1M
    ("gpt-4.5",       1_048_576),   # gpt-4.5 family          — 1M
    ("gpt-5",         1_048_576),   # gpt-5 / 5.4 etc         — 1M
    ("gpt-4o",          128_000),   # gpt-4o / 4o-mini        — 128K
    ("gpt-4-turbo",     128_000),   # gpt-4-turbo             — 128K
    ("gpt-4",             8_192),   # base gpt-4 (legacy)     — 8K
    ("gpt-3.5",          16_385),   # gpt-3.5-turbo           — 16K
    ("o1",              200_000),   # o1 / o1-mini / o1-pro   — 200K
    ("o3",              200_000),   # o3 / o3-mini / o3-pro   — 200K
    ("o4",              200_000),   # o4-mini etc              — 200K
    ("chatgpt-",        128_000),   # chatgpt- aliases        — 128K
    ),
    "anthropic": (
    # Claude 5 generation (5 and 5.x): 1M for every family, Haiku included.
    ("claude-opus-5",  1_000_000),  # Opus 5 / 5.5            — 1M
    ("claude-sonnet-5",1_000_000),  # Sonnet 5 / 5.5          — 1M
    ("claude-haiku-5", 1_000_000),  # Haiku 5.5               — 1M
    ("claude-fable-5", 1_000_000),  # Fable 5 / 5.1           — 1M
    ("claude-mythos-5",1_000_000),  # Mythos 5 / 5.1          — 1M
    ("claude-opus-4",  1_000_000),  # Opus 4.x                — 1M
    ("claude-sonnet-4",1_000_000),  # Sonnet 4.x              — 1M
    ("claude-haiku-4",   200_000),  # Haiku 4.x               — 200K
    ("claude-3-5",       200_000),  # Claude 3.5 family       — 200K
    ("claude-3",         200_000),  # Claude 3 family         — 200K
    ("claude-2",         100_000),  # Claude 2.x (legacy)     — 100K
    # No catch-alls: a new family must not inherit an old one's size (a 200K "claude" blocked 1M chats, I33).
    ),
    "google": (
    ("gemini-3",       1_048_576),  # Gemini 3.x              — 1M
    ("gemini-2.5",     1_048_576),  # Gemini 2.5 Flash/Pro    — 1M
    ("gemini-2.0",     1_048_576),  # Gemini 2.0              — 1M
    ("gemini-1.5-pro", 2_097_152),  # Gemini 1.5 Pro          — 2M
    ("gemini-1.5",     1_048_576),  # Gemini 1.5 Flash        — 1M
    ("gemini-1.0",        32_768),  # Legacy Gemini 1.0       — 32K
    ),
    "xai": (
    ("grok-4",         2_000_000),  # Grok 4 / 4.20           — 2M
    ("grok-3",           131_072),  # Grok 3 & 3-mini         — 131K
    ("grok-2",           131_072),  # Grok 2 family           — 131K
    ),
    "minimax": (
    ("minimax-m3",     1_000_000),  # MiniMax M3 Anthropic-compatible model
    ("minimax-m2",       204_800),  # MiniMax M2.x Anthropic-compatible models
    ),
}


def _maintained_context_limit(provider_id: str, model_name: str) -> int:
    """Return an exact maintained provider-qualified capacity, or zero."""
    bare = _runtime_model_name(model_name).split("/")[-1].lower()  # strip provider/ slug
    aliases = {
        "codex": "openai",
        "chatgpt_siwc": "openai",
        "claude_subscription": "anthropic",
        "xai_oauth": "xai",
    }
    provider = aliases.get(str(provider_id or "").strip(), str(provider_id or "").strip())
    for prefix, ctx in _EXACT_CONTEXT_LIMITS.get(provider, ()):
        if bare.startswith(prefix):
            return ctx
    return 0


def _parse_provider_model_ref(model_name: str | None) -> tuple[str, str] | None:
    try:
        from row_bot.providers.selection import parse_model_ref

        return parse_model_ref(model_name)
    except Exception:
        return None


def _runtime_model_name(model_name: str | None) -> str:
    raw = str(model_name or "")
    parsed = _parse_provider_model_ref(raw)
    return parsed[1] if parsed else raw


def _ollama_runtime_model_name(model_name: str | None, *, allow_probe: bool = True) -> str:
    """Resolve local Ollama family aliases to an installed daemon tag.

    Ollama accepts and displays model families such as ``llama3`` in some UI
    paths, but the daemon inventory commonly exposes only ``llama3:latest``.
    Keep explicit tags untouched, and only expand a bare family when the local
    daemon has one unambiguous installed match.
    """
    runtime_model = _runtime_model_name(model_name).strip()
    if not runtime_model or ":" in runtime_model or not allow_probe:
        return runtime_model
    try:
        local_models = list_local_models()
    except Exception:
        return runtime_model
    if runtime_model in local_models:
        return runtime_model
    latest = f"{runtime_model}:latest"
    if latest in local_models:
        return latest
    family_matches = [
        name for name in local_models
        if name.split(":", 1)[0] == runtime_model
    ]
    return family_matches[0] if len(family_matches) == 1 else runtime_model


def _provider_qualified_cloud_cache_key(provider_id: str | None, model_id: str | None) -> str:
    provider = str(provider_id or "").strip()
    model = str(model_id or "").strip()
    return f"model:{provider}:{model}" if provider and model else ""


def _cloud_cache_entry_for(model_name: str | None, provider_id: str | None = None) -> dict | None:
    parsed = _parse_provider_model_ref(model_name)
    runtime_model = _runtime_model_name(model_name)
    provider = provider_id or (parsed[0] if parsed else None)
    qualified_key = _provider_qualified_cloud_cache_key(provider, runtime_model)
    if qualified_key:
        info = _cloud_model_cache.get(qualified_key)
        if isinstance(info, dict):
            cached_provider = str(info.get("provider") or "")
            if not cached_provider or cached_provider == provider:
                return info
    info = _cloud_model_cache.get(runtime_model)
    if isinstance(info, dict):
        cached_provider = str(info.get("provider") or "")
        if not provider or not cached_provider or cached_provider == provider:
            return info
    return None

# Prefixes considered chat-capable when filtering OpenAI /v1/models
_OPENAI_CHAT_PREFIXES = ("gpt-", "o1", "o3", "o4", "chatgpt-")
# Substrings that indicate a non-chat model — skip these
_OPENAI_SKIP_SUBSTRINGS = ("dall-e", "whisper", "tts", "embedding", "davinci",
                           "babbage", "moderation", "realtime", "audio",
                           "transcri", "search")

# ── Dynamic cloud model cache ───────────────────────────────────────────────
_cloud_model_cache: dict[str, dict] = {}   # model_id → {label, ctx, provider}
_cloud_cache_lock = threading.Lock()
# Set while a refresh of every provider runs: it has asked models.dev itself, once.
_models_dev_asked: contextvars.ContextVar[bool] = contextvars.ContextVar("models_dev_asked", default=False)
_opencode_registry_refresh_state: contextvars.ContextVar[dict[str, object] | None] = contextvars.ContextVar(
    "opencode_registry_refresh_state",
    default=None,
)
_OPENCODE_REGISTRY_UNSET = object()

REFRESHABLE_CLOUD_PROVIDER_IDS: tuple[str, ...] = (
    "openai",
    "codex",
    "chatgpt_siwc",
    "ollama_cloud",
    "openrouter",
    "requesty",
    "anthropic",
    "google",
    "xai",
    "xai_oauth",
    "minimax",
    "opencode_zen",
    "opencode_go",
    "atlascloud",
    "claude_subscription",
    *PRESETS,
)

_SUBSCRIPTION_CATALOG_PROVIDER_IDS = frozenset({"codex", "chatgpt_siwc", "claude_subscription", "xai_oauth"})


def _chatgpt_siwc_status_infos() -> list:
    """The official ChatGPT route's models as last fetched for this account (C1)."""
    try:
        from row_bot.providers.chatgpt_siwc import list_chatgpt_siwc_model_infos_for_status

        return list_chatgpt_siwc_model_infos_for_status()
    except Exception:
        return []


@dataclass(frozen=True)
class ProviderCatalogRefreshResult:
    provider_id: str
    status: str
    effective_count: int
    update_count: int = 0
    live_count: int = 0
    preserved_count: int = 0
    source: str = ""
    message: str = ""
    # The fingerprint of the key the provider refused (401/403) for its model list; "" when it took it.
    refused_key: str = ""

    def status_payload(self) -> dict[str, object]:
        return {
            "status": self.status,
            "count": self.effective_count,
            "live_count": self.live_count,
            "preserved_count": self.preserved_count,
            "source": self.source,
            "message": self.message,
            **({"refused_key": self.refused_key} if self.refused_key else {}),
        }


# The provider being refreshed answered its model-list request with 401 or 403: its key was refused (T10).
_key_refused: contextvars.ContextVar[list[int] | None] = contextvars.ContextVar("catalog_key_refused", default=None)


def _raise_for_key_status(resp) -> None:
    """``resp.raise_for_status()`` for a provider's model list, noting first a refused key."""
    status_code = int(getattr(resp, "status_code", 0) or 0)
    refused = _key_refused.get()
    if status_code in (401, 403) and refused is not None:
        refused.append(status_code)
    resp.raise_for_status()


def _provider_cloud_cache_entries(provider_id: str) -> dict[str, dict]:
    provider = str(provider_id or "").strip()
    with _cloud_cache_lock:
        return {
            str(model_id): dict(info)
            for model_id, info in _cloud_model_cache.items()
            if isinstance(info, dict) and _cloud_cache_entry_belongs_to_provider(str(model_id), info, provider)
        }


def _cloud_cache_entry_belongs_to_provider(model_id: str, info: dict, provider_id: str) -> bool:
    cached_provider = str(info.get("provider") or "")
    if cached_provider:
        return cached_provider == provider_id
    if provider_id != "minimax":
        return False
    key = str(model_id or "")
    if key.startswith("model:minimax:"):
        return True
    return _runtime_model_name(key).split("/")[-1].lower().startswith("minimax")


def _replace_provider_cloud_cache_entries(
    provider_id: str,
    entries: dict[str, dict],
    *,
    allow_empty: bool = False,
) -> int:
    provider = str(provider_id or "").strip()
    staged = {
        str(model_id): dict(info)
        for model_id, info in entries.items()
        if model_id and isinstance(info, dict) and str(info.get("provider") or "") == provider
    }
    if not staged and not allow_empty:
        return 0
    with _cloud_cache_lock:
        stale_keys = [
            model_id
            for model_id, info in _cloud_model_cache.items()
            if isinstance(info, dict) and _cloud_cache_entry_belongs_to_provider(str(model_id), info, provider)
        ]
        for model_id in stale_keys:
            _cloud_model_cache.pop(model_id, None)
        _cloud_model_cache.update(staged)
    return len(staged)


def _provider_catalog_cache_stamp(provider_id: str) -> str:
    if provider_id not in _SUBSCRIPTION_CATALOG_PROVIDER_IDS:
        return ""
    try:
        from row_bot.providers.config import load_provider_config

        cache = load_provider_config().get("providers", {}).get(provider_id, {}).get("catalog_cache")
        return str(cache.get("fetched_at") or "") if isinstance(cache, dict) else ""
    except Exception:
        return ""

# ── Context catalog (keyless OpenRouter public data) ────────────────────────
_context_catalog: dict[str, int] = {}      # model_id → context_length
_context_catalog_lock = threading.Lock()

# ── Deprecated Ollama discovery cache (kept as inert compatibility state) ───
_trending_ollama_cache: list[str] = []
_trending_fetched: bool = False

DEFAULT_CONTEXT_SIZE = 32768
LOCAL_AUTO_TARGET_CONTEXT = 65_536
MIN_CONTEXT_SIZE = 16_384
MAX_CONTEXT_SIZE = 4_194_304

CONTEXT_SIZE_OPTIONS = [16384, 32768, 65536, 131072, 262144]
CONTEXT_SIZE_LABELS = {16384: "16K", 32768: "32K",
                       65536: "64K", 131072: "128K", 262144: "256K"}

# Cloud-model context options (user-selectable cap — reduces cost / rate-limit pressure)
DEFAULT_CLOUD_CONTEXT_SIZE = 131072   # 128K — safe default for most API tiers
CLOUD_CONTEXT_SIZE_OPTIONS = [16384, 32768, 65536, 131072, 262144, 524288, 1048576]
CLOUD_CONTEXT_SIZE_LABELS = {
    16384: "16K", 32768: "32K", 65536: "64K", 131072: "128K",
    262144: "256K", 524288: "512K", 1048576: "1M",
}

# ── Persistent settings file ────────────────────────────────────────────────
def _coerce_context_size(
    value,
    default: int,
    *,
    allowed: list[int] | tuple[int, ...] | None = None,
    minimum: int | None = None,
) -> int:
    """Return a numeric context size from persisted/UI values."""
    fallback = int(default or 0)
    try:
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, (int, float)):
            parsed = int(value)
        else:
            text = str(value or "").strip().lower().replace(",", "").replace("_", "")
            multiplier = 1
            if text.endswith("k"):
                multiplier = 1_000
                text = text[:-1]
            elif text.endswith("m"):
                multiplier = 1_000_000
                text = text[:-1]
            parsed = int(float(text) * multiplier)
    except (TypeError, ValueError):
        parsed = fallback
    if allowed:
        allowed_ints = sorted(int(item) for item in allowed)
        if parsed in allowed_ints:
            return parsed
        if parsed < allowed_ints[0]:
            return allowed_ints[0]
        return min(allowed_ints, key=lambda item: abs(item - parsed))
    if minimum is not None and parsed < int(minimum):
        return int(minimum)
    return parsed if parsed > 0 else fallback


def validate_context_size(value: object) -> int:
    """Return an exact user context value or raise a user-facing error."""
    if isinstance(value, bool):
        raise ValueError("Enter a whole number of context tokens.")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        text = value.strip().replace(",", "").replace("_", "")
        if not text or not text.isdigit():
            raise ValueError("Enter a whole number of context tokens.")
        parsed = int(text)
    else:
        raise ValueError("Enter a whole number of context tokens.")
    if not MIN_CONTEXT_SIZE <= parsed <= MAX_CONTEXT_SIZE:
        raise ValueError(
            f"Context must be between {MIN_CONTEXT_SIZE:,} and {MAX_CONTEXT_SIZE:,} tokens."
        )
    return parsed


_DATA_DIR = get_row_bot_data_dir(create=False)  # made by the first save, not at import
_SETTINGS_PATH = _DATA_DIR / "model_settings.json"
_CLOUD_CACHE_PATH = _DATA_DIR / "cloud_models_cache.json"
_CONTEXT_CATALOG_PATH = _DATA_DIR / "context_catalog_cache.json"
_CONTEXT_POLICY_VERSION = 4


def _valid_context_value(value, *, default: int) -> int:
    """Normalize persisted legacy values without snapping exact integers."""
    try:
        return validate_context_size(value)
    except ValueError:
        legacy_value = _coerce_context_size(value, default)
        try:
            return validate_context_size(legacy_value)
        except ValueError:
            return validate_context_size(default)


def _migrate_context_settings(settings: dict | None) -> tuple[dict, bool]:
    """Return merge-preserving context settings and whether they changed.

    Historical 32K local and 128K cloud defaults are intentionally interpreted
    as Auto because old files cannot distinguish a default from an explicit
    selection. Non-default values remain explicit.
    """
    original = dict(settings or {}) if isinstance(settings, dict) else {}
    migrated = dict(original)
    try:
        version = int(migrated.get("context_policy_version") or 1)
    except (TypeError, ValueError):
        version = 1

    old_local = _valid_context_value(
        migrated.get("context_size", DEFAULT_CONTEXT_SIZE),
        default=DEFAULT_CONTEXT_SIZE,
    )
    local_mode = str(migrated.get("local_context_mode") or "").strip().lower()
    if version < 2 or local_mode not in {"auto", "fixed"}:
        local_mode = "auto" if old_local == DEFAULT_CONTEXT_SIZE else "fixed"
    migrated["local_context_mode"] = local_mode
    migrated["context_size"] = LOCAL_AUTO_TARGET_CONTEXT if local_mode == "auto" else old_local
    if version < 4 and local_mode == "fixed":
        # Version 4 (U2): each local model has its own window. A fixed global one becomes the setting of the
        # Ollama model in use, once; it stays the default of every other Ollama model without its own.
        parsed = _parse_provider_model_ref(migrated.get("model"))
        if parsed and parsed[0] == "ollama":
            tag = parsed[1] if ":" in parsed[1] else f"{parsed[1]}:latest"
            saved = migrated.get("local_model_settings")
            saved = dict(saved) if isinstance(saved, dict) else {}
            if tag not in saved:
                saved[tag] = {"context": old_local}
                migrated["local_model_settings"] = saved

    override = migrated.get("cloud_context_override")
    if version < 2 or "cloud_context_override" not in migrated:
        old_cloud = _valid_context_value(
            migrated.get("cloud_context_size", DEFAULT_CLOUD_CONTEXT_SIZE),
            default=DEFAULT_CLOUD_CONTEXT_SIZE,
        )
        override = None if old_cloud == DEFAULT_CLOUD_CONTEXT_SIZE else old_cloud
    elif override is not None:
        override = _valid_context_value(
            override,
            default=DEFAULT_CLOUD_CONTEXT_SIZE,
        )
    migrated["cloud_context_override"] = override
    migrated["context_policy_version"] = _CONTEXT_POLICY_VERSION
    return migrated, migrated != original


def _load_settings() -> dict:
    """Load and migrate through the same canonical settings writer as clients."""
    from row_bot.providers.saved_model_settings import read_saved_model_settings, update_saved_model_settings
    try:
        raw, _revision, exists = read_saved_model_settings(_SETTINGS_PATH)
        migrated, changed = _migrate_context_settings(raw)
        if changed and exists:
            # Re-read under writer admission rather than overwrite a newer choice.
            return update_saved_model_settings(lambda current: _migrate_context_settings(current)[0], path=_SETTINGS_PATH)
        return migrated
    except Exception:
        logger.warning("Model settings could not be loaded")
        return _migrate_context_settings({})[0]


def _save_settings(settings: dict):
    """Merge and persist without dropping unrelated keys or racing other writers."""
    from row_bot.docs_capture import is_docs_real_data_capture
    from row_bot.providers.saved_model_settings import update_saved_model_settings
    if is_docs_real_data_capture():
        logger.warning("Suppressed model-settings write during authorized real-data docs capture")
        return
    def merge(existing):
        existing, _changed = _migrate_context_settings(existing)
        existing.update(dict(settings or {}))
        if "model" in settings:
            existing.pop("default_model_command", None)
        return _migrate_context_settings(existing)[0]
    update_saved_model_settings(merge, path=_SETTINGS_PATH)


def adopt_saved_default(model_ref: str) -> None:
    """Adopt a published choice for future work without creating/unloading clients."""
    global _current_model, _llm_instance
    _current_model = model_ref
    _llm_instance = None


def _load_cloud_cache() -> dict:
    """Load persisted cloud model cache from disk."""
    try:
        if _CLOUD_CACHE_PATH.exists():
            data = json.loads(_CLOUD_CACHE_PATH.read_text())
            if isinstance(data, dict):
                return data
    except Exception:
        logger.warning("Failed to load cloud cache from %s", _CLOUD_CACHE_PATH, exc_info=True)
    return {}


def _save_cloud_cache():
    """Persist current cloud model cache to disk."""
    try:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        with _cloud_cache_lock:
            _CLOUD_CACHE_PATH.write_text(json.dumps(_cloud_model_cache))
    except Exception:
        logger.warning("Failed to save cloud cache to %s", _CLOUD_CACHE_PATH, exc_info=True)


def _load_context_catalog() -> dict[str, int]:
    """Load persisted context catalog from disk."""
    try:
        if _CONTEXT_CATALOG_PATH.exists():
            data = json.loads(_CONTEXT_CATALOG_PATH.read_text())
            if isinstance(data, dict):
                return data
    except Exception:
        logger.warning("Failed to load context catalog from %s",
                       _CONTEXT_CATALOG_PATH, exc_info=True)
    return {}


def _save_context_catalog():
    """Persist current context catalog to disk."""
    try:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        with _context_catalog_lock:
            _CONTEXT_CATALOG_PATH.write_text(json.dumps(_context_catalog))
    except Exception:
        logger.warning("Failed to save context catalog to %s",
                       _CONTEXT_CATALOG_PATH, exc_info=True)


class NoModelChosenError(RuntimeError):
    """Nothing is preset (decision 9): a model call before any model is chosen."""

    def __init__(self, message: str = "") -> None:
        super().__init__(message or NO_MODEL_CHOSEN)


NO_MODEL_CHOSEN = "No model is chosen yet. Choose a model in Row-Bot, then try again."


def require_model_choice(value: str | None) -> str | None:
    """Return the model reference, or None when no model is chosen."""
    text = str(value or "").strip()
    return text or None


def initial_model_choice(saved: dict | None) -> str:
    """The saved chat default, canonicalised; "" when none was ever chosen."""
    stored = (saved or {}).get("model") if isinstance(saved, dict) else None
    if not isinstance(stored, str) or not stored.strip():
        return ""
    try:
        from row_bot.providers.selection import model_choice_value

        return model_choice_value(stored)
    except Exception:
        return stored


# Initialise from saved settings. A first run has no model until one is chosen.
_saved = _load_settings()

# Load persisted cloud cache so is_cloud_model() works before refresh
_cloud_model_cache.update(_load_cloud_cache())

# Load persisted context catalog so context resolution works before live fetch
_context_catalog.update(_load_context_catalog())

POPULAR_MODELS = [
    # ── Qwen family ──────────────────────────────────────────────────────
    "qwen3:8b", "qwen3:14b", "qwen3:30b", "qwen3:32b", "qwen3:235b",
    "qwen3.5:9b", "qwen3.5:27b", "qwen3.5:35b", "qwen3.5:122b",
    "qwen3-coder:30b",
    # ── Llama family ─────────────────────────────────────────────────────
    "llama3.1:8b", "llama3.1:70b", "llama3.1:405b",
    "llama3.3:70b",
    "llama3-groq-tool-use:8b", "llama3-groq-tool-use:70b",
    # ── Mistral family ───────────────────────────────────────────────────
    "mistral:7b",
    "mistral-nemo:12b",
    "mistral-small:22b", "mistral-small:24b",
    "mistral-small3.1:24b",
    "mistral-small3.2:24b",
    "mistral-large:123b",
    "mixtral:8x7b", "mixtral:8x22b",
    "magistral:24b",
    "ministral-3:8b", "ministral-3:14b",
    # ── Other tool-capable models ────────────────────────────────────────
    "rnj-1:8b",
    "glm-4.7-flash:30b",
    "nemotron-3-nano:30b",
    "nemotron:70b",
    "devstral-small-2:24b",
    "devstral-2:123b",
    "olmo-3.1:32b",
    "lfm2:24b",
    "gpt-oss:20b", "gpt-oss:120b",
    "firefunction-v2:70b",
]

# Set of all model *family* prefixes known to support Ollama tool calling.
# Used to flag downloaded models NOT in this set with a ⚠️ warning.
_TOOL_COMPATIBLE_FAMILIES: set[str] = {
    m.split(":")[0] for m in POPULAR_MODELS
}

_current_model = initial_model_choice(_saved)
_num_ctx = _coerce_context_size(
    _saved.get("context_size", DEFAULT_CONTEXT_SIZE),
    DEFAULT_CONTEXT_SIZE,
)
_local_context_mode = str(_saved.get("local_context_mode") or "auto")
_cloud_num_ctx = _coerce_context_size(
    _saved.get("cloud_context_override") or DEFAULT_CLOUD_CONTEXT_SIZE,
    DEFAULT_CLOUD_CONTEXT_SIZE,
)
_cloud_context_override = _saved.get("cloud_context_override")
if _cloud_context_override is not None:
    _cloud_context_override = _coerce_context_size(
        _cloud_context_override,
        DEFAULT_CLOUD_CONTEXT_SIZE,
    )
_llm_instance = None
_model_max_ctx_cache: dict[str, int | None] = {}  # model_name → max context
_observed_local_context: dict[str, int] = {}


# Compaction follows Claude Code (context plan, decision D2): old tool output is cleared first, and
# history is summarized only near the limit, leaving room for the reply and for the summary. The
# reply allowance is the request's headroom (usable input = window - reply allowance); compaction
# starts that much plus the summary allowance below the window. Both are a share of the window,
# capped: a 200K window compacts at 167K (33K free, as Claude Code; a larger one at 400K, below), and a local 32K or
# 64K window keeps a quarter of it free, as before (24K and 48K), so a reply always fits.
REPLY_ALLOWANCE_MAX_TOKENS = 20_000
SUMMARY_ALLOWANCE_MAX_TOKENS = 13_000
# A long chat on a very large window compacts at 400K, not near 967K (V16, owner 3 Dec): about 770K was sent
# on every turn of one, each timed wake-up included. Windows up to about 433K keep the point above.
COMPACT_AT_MAX_TOKENS = 400_000
_REPLY_PERCENT_COMBINED = 15  # input and output share the window (OpenAI, Ollama, most endpoints)
_REPLY_PERCENT_INPUT_ONLY = 5  # the provider limits input on its own (Anthropic, Google)
_SUMMARY_PERCENT = 10


_CONTEXT_FALLBACK_LOGGED: set[str] = set()


def _log_context_fallback_once(model_ref: str, fallback: int) -> None:
    """Say once per model that an endpoint which states no window runs in the assumed one (R8a, 6 Dec: a
    headless run at 32K had wait_for behind tool search, and nothing in its log said why)."""
    if model_ref in _CONTEXT_FALLBACK_LOGGED:
        return
    _CONTEXT_FALLBACK_LOGGED.add(model_ref)
    logger.warning("%s states no context window, so Row-Bot assumes %s tokens and a smaller tool set; "
                   "set the real window (row-bot run --context-window, or the endpoint's context setting) "
                   "for more.", model_ref, f"{fallback:,}")


def context_reserves(effective_limit: int | None, limit_kind: str) -> tuple[int, int]:
    """(reply allowance, summary allowance) kept free of a window of *effective_limit* tokens."""
    window = max(0, int(effective_limit or 0))
    percent = _REPLY_PERCENT_INPUT_ONLY if limit_kind == "input_only" else _REPLY_PERCENT_COMBINED
    reply = min(REPLY_ALLOWANCE_MAX_TOKENS, -(-window * percent // 100))
    summary = min(SUMMARY_ALLOWANCE_MAX_TOKENS, -(-window * _SUMMARY_PERCENT // 100))
    return reply, summary


@dataclass(frozen=True)
class ContextPolicy:
    model_ref: str
    provider_id: str
    runtime_model: str
    native_max: int | None
    user_cap: int
    effective_context: int
    policy_kind: str
    cap_source: str
    request_application: str
    native_limit_tokens: int | None = None
    requested_limit_tokens: int | None = None
    effective_limit_tokens: int | None = None
    limit_kind: str = "unknown"
    usable_input_tokens: int | None = None
    compact_at_tokens: int | None = None
    capacity_source: str = "unknown"
    capacity_state: str = "unavailable"
    observed_limit_tokens: int | None = None
    warning: str = ""


def _context_settings_payload(**extra) -> dict:
    payload = {
        "context_policy_version": _CONTEXT_POLICY_VERSION,
        "local_context_mode": _local_context_mode,
        "context_size": _num_ctx,
        "cloud_context_override": _cloud_context_override,
        "cloud_context_size": _cloud_num_ctx,
    }
    payload.update(extra)
    return payload


def _normalize_ollama_client_host(host: str) -> str:
    normalized = (host or "127.0.0.1").strip()
    if normalized == "0.0.0.0":
        return "127.0.0.1"
    if normalized == "::":
        return "::1"
    return normalized


def _format_ollama_base_url(host: str, port: int, scheme: str = "http") -> str:
    formatted_host = host
    try:
        if isinstance(ipaddress.ip_address(host), ipaddress.IPv6Address):
            formatted_host = f"[{host}]"
    except ValueError:
        pass
    return f"{scheme or 'http'}://{formatted_host}:{port}"


def _ollama_endpoint_parts() -> tuple[str, int, str]:
    from row_bot.hosting import docker_host

    # In Row-Bot's own Docker container, Ollama runs on the computer that runs Docker, not in the
    # container; OLLAMA_HOST still says otherwise.
    raw = (os.environ.get("OLLAMA_HOST") or docker_host() or "127.0.0.1").strip() or "127.0.0.1"
    parsed = urlparse(raw if "://" in raw else f"//{raw}")
    host = _normalize_ollama_client_host(parsed.hostname or raw)
    try:
        port = parsed.port or 11434
    except ValueError:
        port = 11434
    return host, port, parsed.scheme or "http"


def _ollama_base_url() -> str:
    """Return a client-safe Ollama base URL derived from OLLAMA_HOST."""
    host, port, scheme = _ollama_endpoint_parts()
    return _format_ollama_base_url(host, port, scheme)


def _ollama_client():
    if not _ollama_mod:
        return None
    client_factory = getattr(_ollama_mod, "Client", None)
    if callable(client_factory):
        return client_factory(host=_ollama_base_url())
    return _ollama_mod


def _ollama_http_json(path: str, payload: dict | None = None, *, timeout: float = 4.0) -> dict:
    url = f"{_ollama_base_url().rstrip('/')}/{str(path or '').lstrip('/')}"
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    parsed = json.loads(raw.decode("utf-8") or "{}")
    return parsed if isinstance(parsed, dict) else {}


def _chat_ollama(model: str, **kwargs):
    global ChatOllama
    if ChatOllama is None:
        try:
            # Sends its num_ctx and keep_alive on every request (no runner reloads).
            from row_bot.providers.transports.ollama_local import RowBotChatOllama as _ChatOllama
        except ImportError as exc:
            raise RuntimeError("langchain-ollama is not installed") from exc
        ChatOllama = _ChatOllama
    saved_thinking = local_model_settings(model).get("reasoning")
    if "reasoning" not in kwargs and saved_thinking in _LOCAL_REASONING:
        # The model's saved Thinking: the person's, or Learning's off for a non-thinking model (O24).
        kwargs["reasoning"] = saved_thinking == "on"
    if "reasoning" not in kwargs:
        try:
            from row_bot.providers.reasoning import resolve_reasoning_capabilities

            # From the catalog (Ollama's own answer where it gave one), else the family list (F12).
            if resolve_reasoning_capabilities("ollama", model) is not None:
                kwargs["reasoning"] = True
        except Exception:
            logger.debug("Could not resolve thinking for Ollama model %s", model, exc_info=True)
    from row_bot.providers.runtime import with_reply_limit
    from row_bot.providers.usage_ledger import attach_usage_ledger

    return attach_usage_ledger(
        with_reply_limit(ChatOllama(model=model, base_url=_ollama_base_url(), **kwargs)),
        provider_id="ollama",
        model_name=model,
    )


def get_llm():
    """Return the current LLM instance, creating one if needed.

    If the default model is a cloud model, returns the appropriate
    ``ChatOpenAI`` instance.  Otherwise returns ``ChatOllama``.
    """
    global _llm_instance
    if _llm_instance is None:
        if not _current_model:
            raise NoModelChosenError()
        if is_cloud_model(_current_model):
            _llm_instance = _get_cloud_llm(_current_model)
        else:
            runtime_model = _ollama_runtime_model_name(_current_model)
            num_ctx = _local_num_ctx_for(_current_model)
            logger.info("Creating LLM instance: model=%s, num_ctx=%s", runtime_model, num_ctx)
            _llm_instance = _chat_ollama(model=runtime_model, num_ctx=num_ctx)
    return _llm_instance


_override_llm_cache: dict[tuple, object] = {}


def clear_llm_cache() -> None:
    """Drop cached chat model clients so provider credential changes take effect."""
    global _llm_instance
    _llm_instance = None
    _override_llm_cache.clear()


def cached_llm(key: tuple, build) -> object:
    """The chat model cached under ``key``, built on first use.

    It is dropped with the other cached clients (``clear_llm_cache`` and the
    context-size setters), so credential and context changes still take effect.
    """
    model = _override_llm_cache.get(key)
    if model is None:
        model = build()
        _override_llm_cache[key] = model
    return model


def _local_num_ctx_for(model_name: str | None) -> int:
    """Return the Ollama ``num_ctx`` after applying native model caps."""
    model_max = get_model_max_context(model_name)
    requested = LOCAL_AUTO_TARGET_CONTEXT if _local_context_mode == "auto" else _num_ctx
    own = local_model_settings(model_name).get("context")  # served as it was trained (O30)
    requested = own or requested
    user_ctx = _coerce_context_size(requested, DEFAULT_CONTEXT_SIZE, minimum=CONTEXT_SIZE_OPTIONS[0])
    model_ctx = _coerce_context_size(model_max, 0) if model_max else None
    runtime_model = _ollama_runtime_model_name(model_name)
    observed = _observed_local_context.get(runtime_model)
    candidates = [user_ctx]
    if model_ctx and model_ctx > 0:
        candidates.append(model_ctx)
    if observed and observed > 0:
        candidates.append(observed)
    return min(candidates)


def _ollama_tag(model_name: str | None) -> str:
    name = _runtime_model_name(model_name).strip()
    return name if not name or ":" in name else f"{name}:latest"


def ollama_chat_request_settings(model_name: str | None) -> dict | None:
    """What a direct Ollama call must send when it targets a local chat model.

    Chat requests for a model always carry the same ``num_ctx`` and the chat
    ``keep_alive`` (``RowBotChatOllama``). A direct ``Client.chat`` call to the
    same model (Vision on a multimodal chat model, the tool probe) sends them
    too, or Ollama reloads the runner with another context size and drops its
    prompt cache. Returns ``{"options": {"num_ctx": ...}, "keep_alive": ...}``
    (no ``keep_alive`` when ``OLLAMA_KEEP_ALIVE`` leaves it to the server), or
    ``None`` when ``model_name`` is not this conversation's or the default
    local chat model.
    """
    target = _ollama_tag(model_name)
    chat_model = next(
        (
            name
            for name in (_active_model_override.get(), _current_model)
            if name and target and _ollama_tag(name) == target and not is_cloud_model(name)
        ),
        None,
    )
    if chat_model is None:
        return None
    from row_bot.providers.transports.ollama_local import ollama_chat_keep_alive

    # Computed exactly as for the chat model's own requests.
    settings: dict = {"options": {"num_ctx": _local_num_ctx_for(chat_model)}}
    keep_alive = ollama_chat_keep_alive()
    if keep_alive is not None:
        settings["keep_alive"] = keep_alive
    return settings


def get_llm_for(model_name: str, num_ctx: int | None = None, *, reasoning_plan=None):
    """Return an LLM for a specific model (not the global singleton).

    For local (Ollama) models, returns a ``ChatOllama``.
    For cloud (OpenRouter) models, returns a ``ChatOpenAI`` pointed at
    the OpenRouter API.  Results are cached per (model, ctx) pair.
    """
    if not require_model_choice(model_name):
        raise NoModelChosenError()
    if is_cloud_model(model_name):
        return _get_cloud_llm(model_name, reasoning_plan=reasoning_plan)

    runtime_model = _ollama_runtime_model_name(model_name)
    if num_ctx is None:
        num_ctx = _local_num_ctx_for(model_name)
    fingerprint = getattr(reasoning_plan, "fingerprint", "reasoning:provider-default")
    key = (runtime_model, num_ctx, fingerprint)
    if key not in _override_llm_cache:
        logger.info("Creating override LLM: model=%s, num_ctx=%s", runtime_model, num_ctx)
        kwargs = {}
        if reasoning_plan is not None and not reasoning_plan.is_default:
            from row_bot.providers.runtime import _reasoning_constructor_kwargs

            kwargs.update(_reasoning_constructor_kwargs(reasoning_plan, provider="ollama"))
        _override_llm_cache[key] = _chat_ollama(model=runtime_model, num_ctx=num_ctx, **kwargs)
    return _override_llm_cache[key]


def get_model_max_context(model_name: str | None = None, *, allow_probe: bool = True) -> int | None:
    """Query Ollama for the model's native max context length.

    For cloud models, returns the hardcoded context size from the catalog.
    Returns the context_length from model metadata, or *None* if it
    cannot be determined.  Results are cached per model name.
    """
    raw_name = model_name or _current_model
    resolved = _resolved_context_identity(raw_name)
    if resolved and resolved.provider_id.startswith("custom_openai_"):
        endpoint = resolved.endpoint or {}
        manual = endpoint.get("manual_capabilities") if isinstance(endpoint, dict) else {}
        manual_ctx = _coerce_context_size(
            manual.get("context_window") if isinstance(manual, dict) else None,
            0,
        )
        if manual_ctx > 0:
            return manual_ctx
        models = endpoint.get("models") if isinstance(endpoint, dict) else []
        if isinstance(models, list):
            for item in models:
                if not isinstance(item, dict):
                    continue
                item_model = str(item.get("model_id") or item.get("id") or "")
                if item_model != resolved.runtime_model:
                    continue
                ctx = _coerce_context_size(item.get("context_window") or item.get("ctx"), 0)
                return ctx if ctx > 0 else None
        probe = endpoint.get("last_probe") if isinstance(endpoint.get("last_probe"), dict) else {}
        ctx = _coerce_context_size(probe.get("context_window"), 0)
        return ctx if ctx > 0 else None
    if is_cloud_model(raw_name):
        try:
            cloud_context = int(get_cloud_model_context(raw_name))
        except (TypeError, ValueError):
            return None
        return cloud_context if cloud_context > 0 else None
    name = _ollama_runtime_model_name(raw_name, **({"allow_probe":False} if not allow_probe else {}))
    if name in _model_max_ctx_cache:
        return _model_max_ctx_cache[name]
    if not allow_probe:
        return None
    client = _ollama_client()
    metadata: dict | None = None
    try:
        if client:
            info = client.show(name)
            metadata = getattr(info, "modelinfo", None) or getattr(info, "model_info", None) or {}
    except Exception:
        logger.debug("Could not query max context for model %s", name, exc_info=True)
    if metadata is None:
        try:
            info = _ollama_http_json("/api/show", {"model": name})
            metadata = info.get("model_info") or info.get("modelinfo") or {}
        except Exception:
            logger.debug("Could not query max context over Ollama HTTP for model %s", name, exc_info=True)
            metadata = {}
    arch = str(metadata.get("general.architecture") or "")
    ctx = metadata.get(f"{arch}.context_length") if arch else None
    if ctx is None:
        for key, value in metadata.items():
            if str(key).endswith(".context_length"):
                ctx = value
                break
    try:
        _model_max_ctx_cache[name] = int(ctx) if ctx is not None else None
    except (TypeError, ValueError):
        _model_max_ctx_cache[name] = None
    cached_context = _model_max_ctx_cache[name]
    return cached_context if cached_context is not None and cached_context > 0 else None


def release_current_ollama_model() -> bool:
    """Unload Row-Bot's own current Ollama model from the graphics card, as switching models does; another
    program's models are left alone. True when one was asked to unload."""
    client = _ollama_client()
    if not client or not _current_model or is_cloud_model(_current_model):
        return False
    try:
        client.generate(model=_ollama_runtime_model_name(_current_model), prompt="", keep_alive=0)
    except Exception:
        logger.debug("Could not unload %s", _current_model, exc_info=True)
        return False
    return True


def set_model(model_name: str):
    """Switch the active model.  Accepts both local Ollama and cloud model IDs.

    For local models: unloads the previous model from Ollama's VRAM.
    For cloud models: just updates the setting (no Ollama interaction).
    """
    global _current_model, _llm_instance
    if model_name != _current_model:
        logger.info("Switching model: %s → %s", _current_model, model_name)
        # Unload previous local model from Ollama memory
        client = _ollama_client()
        if not is_cloud_model(_current_model) and client:
            try:
                client.generate(model=_ollama_runtime_model_name(_current_model), prompt="", keep_alive=0)
            except Exception:
                logger.debug("Could not unload previous model %s", _current_model, exc_info=True)
    _current_model = model_name
    if is_cloud_model(model_name):
        _llm_instance = _get_cloud_llm(model_name)
    else:
        _llm_instance = _chat_ollama(
            model=_ollama_runtime_model_name(model_name),
            num_ctx=_local_num_ctx_for(model_name),
        )
    _save_settings(_context_settings_payload(model=_current_model))


# Thread-local model override — allows agent.py to propagate the per-thread
# cloud model override so that get_context_size() (and everything downstream:
# get_tool_budget, _keep_browser_snapshots, tool budgets) automatically uses
# the correct context window without every caller needing an explicit argument.
_active_model_override: contextvars.ContextVar[str] = contextvars.ContextVar(
    "active_model_override", default=""
)


def set_active_model_override(name: str) -> None:
    """Set the thread-local model override (called by agent.py before execution)."""
    _active_model_override.set(name)


def _resolved_context_identity(model_name: str):
    try:
        from row_bot.providers.resolution import resolve_provider_config

        return resolve_provider_config(model_name, allow_legacy_local=True)
    except Exception:
        return None


def get_context_policy(model_name: str | None = None, *, allow_probe: bool = True) -> ContextPolicy:
    """Return the resolved context policy for the given (or active) model."""
    name = model_name or _active_model_override.get() or _current_model
    resolved = _resolved_context_identity(name)
    provider_id = resolved.provider_id if resolved else (get_cloud_provider(name) or "ollama")
    runtime_model = resolved.runtime_model if resolved else _runtime_model_name(name)
    model_ref_value = resolved.selection_ref if resolved else name
    custom_endpoint_policy = provider_id.startswith("custom_openai_")
    remote_policy = (
        custom_endpoint_policy
        or bool(resolved and resolved.execution_location != "local")
        or is_cloud_model(name)
    )

    model_max = get_model_max_context(name, **({"allow_probe":False} if not allow_probe else {}))
    model_max_int = _coerce_context_size(model_max, 0) if model_max else 0
    native_max = model_max_int if model_max_int > 0 else None
    cache_entry = _cloud_cache_entry_for(name, provider_id) if remote_policy else None
    capacity_source = (
        "server_metadata"
        if native_max and custom_endpoint_policy
        else "provider_metadata"
        if native_max
        else "unknown"
    )
    endpoint = resolved.endpoint if resolved and isinstance(resolved.endpoint, dict) else {}
    manual = endpoint.get("manual_capabilities") if isinstance(endpoint.get("manual_capabilities"), dict) else {}
    manual_context = _coerce_context_size(manual.get("context_window"), 0)
    if native_max and manual_context == native_max:
        capacity_source = "manual_declaration"
    if native_max and cache_entry and not custom_endpoint_policy:
        capacity_source = str(cache_entry.get("source") or "provider_catalog")
    elif (
        native_max
        and not custom_endpoint_policy
        and _maintained_context_limit(provider_id, runtime_model) == native_max
    ):
        capacity_source = "maintained_table"

    explicit_endpoint_override = _coerce_context_size(
        endpoint.get("context_override"),
        0,
    )
    # The Cloud reading limit (U2) is for cloud models only: a server on this computer reads what it loaded.
    cloud_limit = (
        _cloud_context_override
        if remote_policy and not (custom_endpoint_policy and is_local_custom_endpoint(name))
        else None
    )
    if remote_policy:
        requested_limit = (
            explicit_endpoint_override
            if explicit_endpoint_override > 0
            else int(cloud_limit)
            if cloud_limit is not None
            else None
        )
    else:
        own_context = local_model_settings(runtime_model).get("context") if provider_id == "ollama" else None
        requested_limit = _coerce_context_size(
            own_context or (LOCAL_AUTO_TARGET_CONTEXT if _local_context_mode == "auto" else _num_ctx),
            DEFAULT_CONTEXT_SIZE,
            minimum=CONTEXT_SIZE_OPTIONS[0],
        )

    observed_limit = None
    if provider_id == "ollama" and not remote_policy:
        observed_limit = _observed_local_context.get(_ollama_runtime_model_name(name,
            **({"allow_probe":False} if not allow_probe else {})))

    # A custom endpoint whose server says nothing of the model's window, with no Native limit set,
    # gets its profile's stated fallback (32,768), as the docs promise; a setting can only trim it.
    unknown_fallback = None
    if custom_endpoint_policy and native_max is None:
        from row_bot.providers.custom import DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK

        unknown_fallback = _coerce_context_size(
            endpoint.get("unknown_context_fallback"), DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK
        ) or DEFAULT_CUSTOM_ENDPOINT_CONTEXT_FALLBACK
    candidates = [
        int(value)
        for value in (requested_limit, native_max, observed_limit, unknown_fallback)
        if value is not None and int(value) > 0
    ]
    if remote_policy and not custom_endpoint_policy and requested_limit is None and native_max is None:
        # Keep the persisted setting on Auto, but give unknown remote models a
        # conservative, explicitly disclosed application limit.  This is trim
        # and compaction authority only; it is never presented as provider
        # metadata or a user-selected override.
        effective_limit = DEFAULT_CLOUD_CONTEXT_SIZE
        capacity_source = "app_fallback"
    else:
        effective_limit = min(candidates) if candidates else None

    if unknown_fallback and effective_limit == unknown_fallback and requested_limit != unknown_fallback:
        # Row-Bot's assumption, not the server's: readiness says so, and a request over it isn't refused.
        capacity_source = "profile_default"
        _log_context_fallback_once(model_ref_value, unknown_fallback)
    elif requested_limit is not None and (
        explicit_endpoint_override > 0 or cloud_limit is not None
    ):
        capacity_source = "advanced_override"
    elif observed_limit is not None and effective_limit == observed_limit:
        capacity_source = "observed_allocation"
    elif not remote_policy and effective_limit is not None and native_max is None:
        capacity_source = "requested_local_allocation"

    limit_kind = "input_only" if provider_id in {"anthropic", "claude_subscription", "google"} else "combined"
    if cache_entry and str(cache_entry.get("limit_kind") or "") in {"input_only", "combined"}:
        limit_kind = str(cache_entry["limit_kind"])
    usable_input = None
    compact_at = None
    if effective_limit is not None and effective_limit > 0:
        # Near the limit, with room for the reply and the summary (see context_reserves).
        reply_allowance, summary_allowance = context_reserves(effective_limit, limit_kind)
        usable_input = effective_limit - reply_allowance
        compact_at = min(usable_input - summary_allowance, COMPACT_AT_MAX_TOKENS)
    capacity_state = "ready" if usable_input and compact_at else "unavailable"
    warning = ""
    if observed_limit and requested_limit and observed_limit < requested_limit:
        warning = (
            f"The loaded local model is using {observed_limit:,} context tokens, "
            f"below the requested {requested_limit:,}."
        )

    effective_legacy = int(effective_limit or 0)
    user_cap = int(requested_limit or 0)
    if provider_id == "ollama" and not remote_policy:
        request_application = "ollama_num_ctx"
    elif provider_id.startswith("custom_openai_"):
        context_param = str(endpoint.get("context_param_name") or "")
        if endpoint.get("supports_runtime_context_override") and context_param:
            request_application = f"request_param:{context_param}"
        else:
            request_application = "trim_only"
    else:
        request_application = "trim_only"

    return ContextPolicy(
        model_ref=model_ref_value,
        provider_id=provider_id,
        runtime_model=runtime_model,
        native_max=int(native_max) if native_max else None,
        user_cap=user_cap,
        effective_context=effective_legacy,
        policy_kind="provider" if remote_policy else "local",
        cap_source=capacity_source,
        request_application=request_application,
        native_limit_tokens=int(native_max) if native_max else None,
        requested_limit_tokens=int(requested_limit) if requested_limit else None,
        effective_limit_tokens=int(effective_limit) if effective_limit else None,
        limit_kind=limit_kind if effective_limit else "unknown",
        usable_input_tokens=usable_input,
        compact_at_tokens=compact_at,
        capacity_source=capacity_source,
        capacity_state=capacity_state,
        observed_limit_tokens=int(observed_limit) if observed_limit else None,
        warning=warning,
    )


def get_context_size(model_name: str | None = None, *, allow_probe: bool = True) -> int:
    """Return the *effective* context size for the given (or current) model.

    - **Cloud models** use ``min(user_cloud_cap, model_native_max)``.
      The user-configurable cap reduces cost and rate-limit pressure.
    - **Local (Ollama) models** use ``min(user_setting, model_native_max)``
      because ``num_ctx`` directly controls VRAM usage.

    Resolution order for the model name:
    1. Explicit *model_name* argument.
    2. Thread-local ``_active_model_override`` (set by agent.py).
    3. Global ``_current_model``.
    """
    policy = get_context_policy(model_name, **({"allow_probe":False} if not allow_probe else {}))
    if policy.effective_limit_tokens:
        return policy.effective_limit_tokens
    # Deprecated compatibility integer for unrelated legacy budgets. Main
    # request readiness/preparation uses the nullable safe policy fields.
    return DEFAULT_CLOUD_CONTEXT_SIZE if policy.policy_kind == "provider" else DEFAULT_CONTEXT_SIZE


def get_tool_budget(fraction: float, *,
                    floor: int = 10_000, ceiling: int = 200_000) -> int:
    """Dynamic char budget for a tool result, scaled to the model's context.

    Returns a *character* limit suitable for string slicing.
    Assumes ~3 chars per token for the tokens-to-chars conversion.
    Clamped between *floor* and *ceiling* to prevent extremes.
    """
    ctx = get_context_size()
    return min(ceiling, max(floor, int(ctx * fraction * 3)))


def get_user_context_size() -> int:
    """Return the raw user-selected context size (before model capping)."""
    requested = LOCAL_AUTO_TARGET_CONTEXT if _local_context_mode == "auto" else _num_ctx
    return _coerce_context_size(requested, DEFAULT_CONTEXT_SIZE, minimum=CONTEXT_SIZE_OPTIONS[0])


def get_local_context_mode() -> str:
    return _local_context_mode


def get_cloud_context_size() -> int:
    """Deprecated compatibility getter for the legacy cloud cap."""
    return _coerce_context_size(
        _cloud_context_override or DEFAULT_CLOUD_CONTEXT_SIZE,
        DEFAULT_CLOUD_CONTEXT_SIZE,
        minimum=CLOUD_CONTEXT_SIZE_OPTIONS[0],
    )


def get_cloud_context_override() -> int | None:
    return int(_cloud_context_override) if _cloud_context_override is not None else None


def set_cloud_context_size(size: int):
    """Deprecated compatibility setter which creates an advanced override."""
    global _cloud_context_override, _cloud_num_ctx, _llm_instance
    coerced = validate_context_size(size)
    logger.info("Cloud context override changed: %s → %s", _cloud_context_override, coerced)
    _cloud_context_override = coerced
    _cloud_num_ctx = coerced
    _override_llm_cache.clear()
    if is_cloud_model(_current_model):
        # Context policy changes must remain saveable while a provider is
        # disconnected.  Recreate the transport lazily on the next request.
        _llm_instance = None
    _save_settings(_context_settings_payload())


def clear_cloud_context_override() -> None:
    """Restore automatic provider capacity selection."""
    global _cloud_context_override, _cloud_num_ctx, _llm_instance
    _cloud_context_override = None
    _cloud_num_ctx = DEFAULT_CLOUD_CONTEXT_SIZE
    _override_llm_cache.clear()
    if is_cloud_model(_current_model):
        # Clearing an override is a local policy edit, not a provider call.
        _llm_instance = None
    _save_settings(_context_settings_payload())


def set_context_size(size: int):
    """Change the local context window and invalidate the active LLM."""
    global _local_context_mode, _num_ctx, _llm_instance
    coerced = validate_context_size(size)
    logger.info("Context size changed: %s → %s", _num_ctx, coerced)
    _local_context_mode = "fixed"
    _num_ctx = coerced
    _override_llm_cache.clear()
    if is_cloud_model(_current_model):
        _llm_instance = None
    else:
        _llm_instance = _chat_ollama(
            model=_ollama_runtime_model_name(_current_model),
            num_ctx=_local_num_ctx_for(_current_model),
        )
    _save_settings(_context_settings_payload())


def set_context_size_auto() -> None:
    """Use Row-Bot's 64K local target, capped by known or observed capacity."""
    global _local_context_mode, _num_ctx, _llm_instance
    _local_context_mode = "auto"
    _num_ctx = LOCAL_AUTO_TARGET_CONTEXT
    _override_llm_cache.clear()
    if not is_cloud_model(_current_model):
        _llm_instance = _chat_ollama(
            model=_ollama_runtime_model_name(_current_model),
            num_ctx=_local_num_ctx_for(_current_model),
        )
    _save_settings(_context_settings_payload())


# ── Per-model settings for local models ─────────────────────────────────────
# One store for every local model (U1), whatever runs it, in ``model_settings.json`` beside the context
# settings: an Ollama model by its tag ("qwen3:8b", as it always was), any other engine by its model reference
# ("model:custom_openai_llamacpp:qwen3.5-9b"; an Ollama tag never holds two colons after "model"). Each entry
# holds only what was chosen; a field left out is Automatic:
#   ``context``      the window in tokens (Ollama's ``num_ctx``; the built-in runtime's served ``ctx-size``);
#   ``reasoning``    "on" or "off", the model's own Thinking unless a chat chooses (the sheet's Thinking);
#   ``reply_limit``  the most tokens a reply may take;
#   ``sampling``     "engine" (the engine's own sampling) or the person's own values (``SAMPLING_FIELDS``), in
#                    place of the model card's preset (``providers.sampling_presets``, D2).
# Learning saves entries for its personal models (L2c), served the way they were trained: at their own context
# (O30) and, for a non-thinking model, with thinking off (O24). Those carry ``owner: "learning"``; one saved
# before the marker existed is known by its reserved name (``row-bot-personal``). The person's settings never
# show or change Learning's entries, and only Learning's make a model never think.
LOCAL_MODEL_SETTINGS_KEY = "local_model_settings"
LEARNING_OWNER = "learning"
_LOCAL_REASONING = frozenset({"on", "off"})
MIN_REPLY_LIMIT = 1_024
MAX_REPLY_LIMIT = 262_144
# The sampling values a person may set for a local model, with their ranges (OpenAI's and Ollama's names).
SAMPLING_FIELDS: dict[str, tuple[float, float]] = {
    "temperature": (0.0, 2.0), "top_p": (0.0, 1.0), "top_k": (0, 1000), "min_p": (0.0, 1.0),
    "presence_penalty": (-2.0, 2.0),
}
ENGINE_SAMPLING = "engine"


def _size_field(value: object, low: int, high: int) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else None


def _clean_sampling(value: object) -> str | dict[str, float | int] | None:
    """A saved sampling choice: ``"engine"``, the person's values (those in range), or None for Automatic."""
    if value == ENGINE_SAMPLING:
        return ENGINE_SAMPLING
    if not isinstance(value, dict):
        return None
    found: dict[str, float | int] = {}
    for name, (low, high) in SAMPLING_FIELDS.items():
        number = value.get(name)
        if isinstance(number, bool) or not isinstance(number, (int, float)) or not low <= number <= high:
            continue
        if name == "top_k":
            if int(number) == number:
                found[name] = int(number)
        else:
            found[name] = float(number)
    return found or None


def _clean_local_model_settings(raw: object) -> dict[str, dict]:
    found: dict[str, dict] = {}
    if not isinstance(raw, dict):
        return found
    for name, value in list(raw.items())[:256]:
        if not isinstance(name, str) or not name or len(name) > 512 or not isinstance(value, dict):
            continue
        entry: dict = {}
        context = _size_field(value.get("context"), MIN_CONTEXT_SIZE, MAX_CONTEXT_SIZE)
        if context is not None:
            entry["context"] = context
        if value.get("reasoning") in _LOCAL_REASONING:
            entry["reasoning"] = value["reasoning"]
        reply_limit = _size_field(value.get("reply_limit"), MIN_REPLY_LIMIT, MAX_REPLY_LIMIT)
        if reply_limit is not None:
            entry["reply_limit"] = reply_limit
        sampling = _clean_sampling(value.get("sampling"))
        if sampling is not None:
            entry["sampling"] = sampling
        if entry and value.get("owner") == LEARNING_OWNER:
            entry["owner"] = LEARNING_OWNER
        if entry:
            found[name] = entry
    return found


_local_model_settings: dict[str, dict] = _clean_local_model_settings(_saved.get(LOCAL_MODEL_SETTINGS_KEY))


def local_settings_key(provider_id: str | None, model_id: str | None) -> str:
    """Where a local model's settings are kept: its Ollama tag, or ``model:<provider>:<model>``."""
    provider = str(provider_id or "").strip()
    if provider in {"", "ollama", "local"}:
        return _ollama_tag(model_id)
    model = str(model_id or "").strip()
    return f"model:{provider}:{model}" if model else ""


def is_learning_local_entry(key: str, entry: dict | None) -> bool:
    """Whether a saved entry is Learning's: marked so, or (saved before the marker) for a personal model."""
    from row_bot.providers.model_visibility import WITHHELD_NAME

    if not entry:
        return False
    owner = entry.get("owner")
    return owner == LEARNING_OWNER or (owner is None and WITHHELD_NAME in str(key or "").lower())


def local_model_settings(model_name: str | None, provider_id: str = "ollama") -> dict:
    """The saved settings of a local model (``context``, ``reasoning``, ``reply_limit``, and Learning's
    ``owner``), whoever saved them, or ``{}``. ``model_name`` is an Ollama tag unless ``provider_id`` names
    another engine."""
    if not model_name:
        return {}
    return dict(_local_model_settings.get(local_settings_key(provider_id, _runtime_model_name(model_name))) or {})


def person_local_model_settings(provider_id: str, model_id: str) -> dict:
    """The person's own settings of a local model; ``{}`` for one Learning serves (its entries are its own)."""
    key = local_settings_key(provider_id, model_id)
    entry = _local_model_settings.get(key)
    return {} if not entry or is_learning_local_entry(key, entry) else dict(entry)


def local_model_never_thinks(model_name: str | None) -> bool:
    """Whether a local model is served with thinking off whatever a chat chooses: one of Learning's personal
    models (its reserved name), or one Learning saved as non-thinking (O24). They are served as they were
    trained (Learning's L4 constraint). The person's own Off is only the model's default: a chat may still
    turn thinking on."""
    from row_bot.providers.model_visibility import withheld

    if not model_name:
        return False
    if withheld("ollama", model_name):
        return True
    key = _ollama_tag(model_name)
    entry = _local_model_settings.get(key)
    return is_learning_local_entry(key, entry) and (entry or {}).get("reasoning") == "off"


def _write_local_model_entry(key: str, entry: dict) -> None:
    from row_bot.providers.saved_model_settings import update_saved_model_settings

    def merge(existing: dict) -> dict:
        settings = _clean_local_model_settings(existing.get(LOCAL_MODEL_SETTINGS_KEY))
        if entry:
            settings[key] = entry
        else:
            settings.pop(key, None)
        merged = {name: value for name, value in existing.items() if name != LOCAL_MODEL_SETTINGS_KEY}
        if settings:
            merged[LOCAL_MODEL_SETTINGS_KEY] = settings
        return merged

    update_saved_model_settings(merge, path=_SETTINGS_PATH)
    if entry:
        _local_model_settings[key] = entry
    else:
        _local_model_settings.pop(key, None)
    _override_llm_cache.clear()


def set_local_model_settings(model_name: str, *, context: int | None = None, reasoning: str | None = None,
                             owner: str | None = None) -> None:
    """Serve this Ollama model at ``context`` tokens and/or with thinking ``"on"``/``"off"`` (saved, replacing
    its entry). Learning passes ``owner="learning"`` for the models it serves."""
    tag = _ollama_tag(model_name)
    entry: dict = {}
    if context is not None:
        entry["context"] = validate_context_size(context)
    if reasoning is not None:
        if reasoning not in _LOCAL_REASONING:
            raise ValueError("Thinking can be saved as on or off for a local model.")
        entry["reasoning"] = reasoning
    if owner not in (None, LEARNING_OWNER):
        raise ValueError("Unknown owner for a local model's settings.")
    if not tag or not entry:
        raise ValueError("Name a local model and a setting.")
    if owner:
        entry["owner"] = owner
    _write_local_model_entry(tag, entry)


def save_person_local_model_settings(provider_id: str, model_id: str, *, context: int | None = None,
                                     reasoning: str | None = None, reply_limit: int | None = None,
                                     sampling: str | dict | None = None) -> dict:
    """Save the person's settings of a local model (None is Automatic; all None removes its entry). ``sampling``
    is ``"engine"`` or the person's own values (``SAMPLING_FIELDS``). Refuses a model Learning serves. Returns
    the saved entry."""
    global _llm_instance
    from row_bot.providers.model_visibility import withheld

    key = local_settings_key(provider_id, model_id)
    if not key:
        raise ValueError("Name a local model.")
    if withheld(provider_id, model_id) or is_learning_local_entry(key, _local_model_settings.get(key)):
        raise ValueError("learning_model")
    entry: dict = {}
    if context is not None:
        entry["context"] = validate_context_size(context)
    if reasoning is not None:
        if reasoning not in _LOCAL_REASONING:
            raise ValueError("Thinking is on, off or automatic.")
        entry["reasoning"] = reasoning
    if reply_limit is not None:
        if _size_field(reply_limit, MIN_REPLY_LIMIT, MAX_REPLY_LIMIT) is None:
            raise ValueError(f"A reply limit is between {MIN_REPLY_LIMIT:,} and {MAX_REPLY_LIMIT:,} tokens.")
        entry["reply_limit"] = reply_limit
    if sampling is not None:
        cleaned = _clean_sampling(sampling)
        given = sampling if isinstance(sampling, dict) else {}
        if cleaned is None or (isinstance(cleaned, dict) and set(cleaned) != set(given)):
            raise ValueError("Sampling is automatic, the engine's own, or values within their ranges.")
        entry["sampling"] = cleaned
    _write_local_model_entry(key, entry)
    _llm_instance = None  # made again on its next use, with the new settings
    if str(provider_id or "") in {"", "ollama", "local"}:
        # What Ollama loaded before no longer caps the window: the next request asks for the new one.
        _observed_local_context.pop(_ollama_runtime_model_name(model_id, allow_probe=False), None)
    return dict(entry)


def save_person_local_model_context(provider_id: str, model_id: str, context: int | None) -> dict:
    """Set only the window of a local model's settings (``row-bot run --context-window``), keeping the person's
    Thinking, reply limit and sampling. Refuses a model Learning serves, as the sheet does."""
    saved = person_local_model_settings(provider_id, model_id)
    return save_person_local_model_settings(provider_id, model_id, context=context, reasoning=saved.get("reasoning"),
                                            reply_limit=saved.get("reply_limit"), sampling=saved.get("sampling"))


def local_reply_limit(provider_id: str, model_id: str) -> int | None:
    """The person's reply limit for a local model, or None for Automatic."""
    value = person_local_model_settings(provider_id, model_id).get("reply_limit")
    return int(value) if value else None


def local_thinking(provider_id: str, model_id: str) -> bool | None:
    """The person's Thinking for a local model (True on, False off), or None for Automatic."""
    value = person_local_model_settings(provider_id, model_id).get("reasoning")
    return None if value is None else value == "on"


def local_sampling(provider_id: str, model_id: str) -> dict[str, float | int] | None:
    """The person's sampling for a local model: their own values, ``{}`` for the engine's own, or None for
    Automatic (the model card's preset)."""
    value = person_local_model_settings(provider_id, model_id).get("sampling")
    if value is None:
        return None
    return {} if value == ENGINE_SAMPLING else dict(value)


def clear_local_model_settings(model_name: str) -> None:
    _write_local_model_entry(_ollama_tag(model_name), {})


def record_observed_local_context(model_name: str, context_length: int | None) -> None:
    """Record an already-observed Ollama allocation without performing I/O."""
    runtime_model = _ollama_runtime_model_name(model_name)
    try:
        observed = int(context_length or 0)
    except (TypeError, ValueError):
        observed = 0
    if runtime_model and observed > 0:
        _observed_local_context[runtime_model] = observed


def refresh_observed_local_context_after_load(model_name: str) -> int | None:
    """Read Ollama's already-loaded allocation; never call this for UI repaint."""
    runtime_model = _ollama_runtime_model_name(model_name)
    try:
        payload = _ollama_http_json("/api/ps", timeout=2.0)
    except Exception:
        logger.debug("Could not read Ollama active allocation", exc_info=True)
        return None
    for item in payload.get("models", []) if isinstance(payload, dict) else []:
        if not isinstance(item, dict):
            continue
        loaded_name = str(item.get("name") or item.get("model") or "")
        if loaded_name not in {runtime_model, model_name}:
            continue
        try:
            observed = int(item.get("context_length") or 0)
        except (TypeError, ValueError):
            observed = 0
        if observed > 0:
            record_observed_local_context(runtime_model, observed)
            return observed
    return None


def get_current_model() -> str:
    """The saved chat default, or "" when no model has been chosen yet."""
    return _current_model


def _ollama_host_port() -> tuple[str, int]:
    """Return the TCP host/port configured for the local Ollama daemon."""
    host, port, _scheme = _ollama_endpoint_parts()
    return host, port


def _ollama_reachable(timeout: float = 1.0) -> bool:
    """Fast TCP probe to check if the Ollama server is listening."""
    import socket
    host, port = _ollama_host_port()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, TimeoutError):
        return False


def list_local_models() -> list[str]:
    """Return names of models currently exposed by the Ollama daemon."""
    if not _ollama_reachable():
        return []
    names: set[str] = set()
    client = _ollama_client()
    try:
        if client:
            response = client.list()
            for model in getattr(response, "models", []) or []:
                name = getattr(model, "model", None) or getattr(model, "name", None)
                if isinstance(model, dict):
                    name = model.get("model") or model.get("name") or name
                if name:
                    names.add(str(name))
    except Exception:
        logger.debug("Could not list local Ollama models", exc_info=True)
    if not names:
        try:
            response = _ollama_http_json("/api/tags")
            for model in response.get("models", []) or []:
                if not isinstance(model, dict):
                    continue
                name = model.get("model") or model.get("name")
                if name:
                    names.add(str(name))
        except Exception:
            logger.debug("Could not list local Ollama models over HTTP", exc_info=True)
    return sorted(names)


def list_all_models() -> list[str]:
    """Return models currently exposed by the Ollama daemon."""
    return sorted(set(list_local_models()))


def get_trending_models() -> list[str]:
    """Return no public Ollama discovery rows; Row-Bot manages daemon models only."""
    return []


def fetch_trending_ollama_models() -> list[str]:
    """Deprecated compatibility shim.

    Row-Bot no longer fetches public Ollama model listings or offers downloads.
    Local model management lives in Ollama; this app only reads daemon-exposed
    tags. The one exception is Learning's starting model for the personal model
    (D13, ``learning/training/weights.py``): pinned, and downloaded only after
    the person agrees inside personal-model setup.
    """
    global _trending_ollama_cache, _trending_fetched
    _trending_ollama_cache = []
    _trending_fetched = True
    return []


def is_model_local(model_name: str) -> bool:
    """Check whether a model is already downloaded."""
    parsed = _parse_provider_model_ref(model_name)
    if parsed and parsed[0] not in {"local", "ollama"}:
        return False
    runtime_model = _runtime_model_name(model_name)
    local = list_local_models()
    return any(
        runtime_model == m
        or f"{runtime_model}:latest" == m
        or runtime_model == m.split(":")[0]
        for m in local
    )


def _looks_like_cloud_model(model_name: str) -> bool:
    """Heuristic: return True if *model_name* looks like a cloud model.

    Only used as a last-resort fallback when the persisted cache is empty
    AND the in-memory cache hasn't been populated yet.
    """
    if "/" in model_name:                       # OpenRouter format: provider/model
        return True
    if any(model_name.startswith(p) for p in _OPENAI_CHAT_PREFIXES):
        # Exclude known Ollama models that happen to share a prefix
        family = model_name.split(":")[0]
        if family in _TOOL_COMPATIBLE_FAMILIES:
            return False
        return True
    if model_name.split("/")[-1].lower().startswith("minimax"):
        return True
    return False


def _infer_cloud_provider(model_name: str) -> str | None:
    """Infer a cloud provider from a model ID when the cache is unavailable."""
    parsed = _parse_provider_model_ref(model_name)
    if parsed:
        provider_id, _model_id = parsed
        if provider_id == "ollama":
            try:
                from row_bot.providers.ollama import is_ollama_cloud_offload_model
                return "ollama" if is_ollama_cloud_offload_model(_model_id) else None
            except Exception:
                return None
        return None if provider_id == "local" else provider_id
    model_name = _runtime_model_name(model_name)
    try:
        from row_bot.providers.ollama import is_ollama_cloud_offload_model
        if is_ollama_cloud_offload_model(model_name):
            return "ollama"
    except Exception:
        pass
    _sync_custom_model_cache()
    if model_name in _cloud_model_cache:
        return _cloud_model_cache[model_name]["provider"]
    if "/" in model_name:
        return "openrouter"

    bare_name = model_name.split("/")[-1]
    if any(bare_name.startswith(prefix) for prefix in _OPENAI_CHAT_PREFIXES):
        family = bare_name.split(":")[0]
        if family not in _TOOL_COMPATIBLE_FAMILIES:
            return "openai"
    if bare_name.startswith("claude"):
        return "anthropic"
    if bare_name.startswith("gemini"):
        return "google"
    if bare_name.startswith("grok"):
        return "xai"
    if bare_name.lower().startswith("minimax"):
        return "minimax"
    return None


def is_cloud_model(model_name: str) -> bool:
    """Return True if *model_name* is a known cloud model.

    Uses the persisted cache (loaded from disk at startup), then falls back
    to provider-prefix inference so a saved cloud default survives cache or
    key outages.
    """
    return _infer_cloud_provider(model_name) is not None


# Learning's personal models (its own server, ``managed: "learning"``, and the endpoints it registers on
# LM Studio, llama.cpp or vLLM, ``row-bot-personal-<runtime>``) are trained in the prompt shape they are
# served in (``learning/training/shape.py``), so they keep the tiers they have always had (Learning's L2
# constraint, until the tier rule and the shape change together).


def is_local_custom_endpoint(model_name: str) -> bool:
    """Whether *model_name* is a custom endpoint saved as running on this computer.

    Run on this computer (``managed: "local"``), a found server and one added by hand with
    ``execution_location: "local"`` count; Learning's personal-model endpoints do not. It decides the
    prompt tiers only: ``is_cloud_model`` still says the model is reached over the OpenAI-compatible
    transport, and the context setting still treats the endpoint as a provider (its window is the
    server's).
    """
    resolved = _resolved_context_identity(model_name) if model_name else None
    if resolved is None or not resolved.provider_id.startswith("custom_openai_"):
        return False
    if resolved.execution_location != "local":
        return False
    from row_bot.providers.model_visibility import is_personal_model_endpoint

    return not is_personal_model_endpoint(resolved.endpoint)


def get_cloud_provider(model_name: str) -> str | None:
    """Return the cloud provider id for a model, or ``None`` for local models."""
    return _infer_cloud_provider(model_name)


# ── Provider emoji mapping ───────────────────────────────────────────────────
_PROVIDER_EMOJI: dict[str | None, str] = {
    "openai": "⬡",
    "ollama": "☁️",
    "ollama_cloud": "☁️",
    "codex": "C",
    "chatgpt_siwc": "C",
    "claude_subscription": "C",
    "xai_oauth": "X",
    "opencode_zen": "OZ",
    "opencode_go": "OG",
    "atlascloud": "AC",
    "openrouter": "🌐",
    "requesty": "🛰️",
    "anthropic": "🔶",
    "google": "💎",
    "xai": "𝕏",
    "minimax": "M",
    **{preset.id: preset.icon for preset in PRESETS.values()},
    None: "☁️",  # fallback for unknown cloud
}

def get_provider_emoji(model_name: str) -> str:
    """Return a provider-specific emoji for a model.

    Local models get a desktop icon, cloud models get a provider-specific icon.
    """
    if not is_cloud_model(model_name):
        return "🖥️"
    prov = get_cloud_provider(model_name)
    return _PROVIDER_EMOJI.get(prov, _PROVIDER_EMOJI[None])


def is_cloud_available() -> bool:
    """Return True if any cloud API key is configured."""
    from row_bot.providers.runtime import list_configured_provider_ids
    return bool(list_configured_provider_ids())


def is_openai_available() -> bool:
    """Return True if an OpenAI API key is configured."""
    from row_bot.api_keys import get_key
    return bool(get_key("OPENAI_API_KEY"))


def is_openrouter_available() -> bool:
    """Return True if an OpenRouter API key is configured."""
    from row_bot.api_keys import get_key
    return bool(get_key("OPENROUTER_API_KEY"))


def is_requesty_available() -> bool:
    """Return True if a Requesty API key is configured."""
    from row_bot.api_keys import get_key
    return bool(get_key("REQUESTY_API_KEY"))


def is_ollama_cloud_available() -> bool:
    """Return True if an Ollama Cloud API key is configured."""
    from row_bot.api_keys import get_key
    return bool(get_key("OLLAMA_API_KEY"))


def is_anthropic_available() -> bool:
    """Return True if an Anthropic API key is configured."""
    from row_bot.api_keys import get_key
    return bool(get_key("ANTHROPIC_API_KEY"))


def is_google_available() -> bool:
    """Return True if a Google AI API key is configured."""
    from row_bot.api_keys import get_key
    return bool(get_key("GOOGLE_API_KEY"))


def is_xai_available() -> bool:
    """Return True if an xAI API key is configured."""
    from row_bot.api_keys import get_key
    return bool(get_key("XAI_API_KEY"))


def is_minimax_available() -> bool:
    """Return True if a MiniMax API key is configured."""
    from row_bot.api_keys import get_key
    return bool(get_key("MINIMAX_API_KEY"))


def is_atlascloud_available() -> bool:
    """Return True if an Atlas Cloud API key is configured."""
    from row_bot.api_keys import get_key
    return bool(get_key("ATLASCLOUD_API_KEY"))


def list_cloud_models(provider: str | None = None) -> list[str]:
    """Return cached cloud model IDs, optionally filtered by provider."""
    _sync_custom_model_cache()
    if provider:
        models = [m for m, info in _cloud_model_cache.items() if info["provider"] == provider]
        if provider == "codex":
            try:
                from row_bot.providers.codex import list_codex_model_infos_for_status
                seen = set(models)
                for model_info in list_codex_model_infos_for_status():
                    if model_info.model_id not in seen:
                        models.append(model_info.model_id)
                        seen.add(model_info.model_id)
            except Exception:
                pass
        if provider == "claude_subscription":
            try:
                from row_bot.providers.claude_subscription import list_claude_subscription_model_infos_for_status
                seen = set(models)
                for model_info in list_claude_subscription_model_infos_for_status():
                    if model_info.model_id not in seen:
                        models.append(model_info.model_id)
                        seen.add(model_info.model_id)
            except Exception:
                pass
        if provider == "xai_oauth":
            try:
                from row_bot.providers.xai_oauth import list_xai_oauth_model_infos_for_status
                seen = set(models)
                for model_info in list_xai_oauth_model_infos_for_status():
                    if model_info.model_id not in seen:
                        models.append(model_info.model_id)
                        seen.add(model_info.model_id)
            except Exception:
                pass
        if provider == "chatgpt_siwc":
            models.extend(info.model_id for info in _chatgpt_siwc_status_infos() if info.model_id not in models)
        return models
    return list(_cloud_model_cache.keys())


def _sync_custom_model_cache() -> None:
    try:
        from row_bot.providers.custom import custom_model_cache_entries
        entries = custom_model_cache_entries()
    except Exception:
        return
    with _cloud_cache_lock:
        for model_id, info in list(_cloud_model_cache.items()):
            if isinstance(info, dict) and str(info.get("provider") or "").startswith("custom_openai_"):
                replacement = entries.get(model_id)
                if not replacement or replacement.get("provider") != info.get("provider"):
                    _cloud_model_cache.pop(model_id, None)
        _cloud_model_cache.update(entries)


def reset_current_model_if_removed(
    provider_id: str,
    *,
    removed_model_ids: set[str] | None = None,
) -> bool:
    """Forget clients for a removed provider/model; never rewrite the choice.

    Removing a provider does not fall back to another model (decision 9): the
    saved default stays as chosen, reads as unavailable, and people reconnect or
    choose another model. Returns whether the default pointed at the removal.
    """
    global _llm_instance
    provider_id = str(provider_id or "").strip()
    if not provider_id:
        return False
    try:
        from row_bot.providers.selection import parse_model_ref
    except Exception:
        return False
    parsed = parse_model_ref(_current_model)
    if not parsed:
        return False
    current_provider, current_model = parsed
    removed = {str(model_id) for model_id in (removed_model_ids or set()) if str(model_id)}
    if current_provider != provider_id or (removed and current_model not in removed):
        return False
    _llm_instance = None
    _override_llm_cache.clear()
    logger.info("The default model's provider was removed; the default is kept and now unavailable")
    return False


def get_cloud_model_context(model_name: str) -> int:
    """Return the context window size for a cloud model.

    Resolution order:
    1. Exact provider-qualified cached value.
    2. Provider-native status metadata.
    3. Provider-qualified catalog or narrowly maintained exact model table.
    Unknown capacity returns zero; there is no generic cloud fallback.
    """
    parsed = _parse_provider_model_ref(model_name)
    provider_id = parsed[0] if parsed else None
    runtime_model = _runtime_model_name(model_name)
    _sync_custom_model_cache()
    if provider_id == "claude_subscription":
        # What Claude Code reported running the model with comes first; a size saved before it, last (I33).
        try:
            from row_bot.providers.claude_subscription import claude_plan_model_info

            model_info = claude_plan_model_info(runtime_model)
            if model_info is not None and model_info.context_window:
                return int(model_info.context_window)
        except Exception:
            pass
    info = _cloud_cache_entry_for(model_name, provider_id)
    if info and (not provider_id or info.get("provider") == provider_id):
        cached_ctx = int(info.get("ctx") or 0)
        if cached_ctx > 0:
            return cached_ctx
    if provider_id == "codex":
        try:
            from row_bot.providers.codex import list_codex_model_infos_for_status

            for model_info in list_codex_model_infos_for_status():
                if model_info.model_id == runtime_model and model_info.context_window:
                    return int(model_info.context_window)
        except Exception:
            pass
    if provider_id == "xai_oauth":
        try:
            from row_bot.providers.xai_oauth import list_xai_oauth_model_infos_for_status

            for model_info in list_xai_oauth_model_infos_for_status():
                if model_info.model_id == runtime_model and model_info.context_window:
                    return int(model_info.context_window)
        except Exception:
            pass
    if provider_id == "chatgpt_siwc":
        for model_info in _chatgpt_siwc_status_infos():
            if model_info.model_id == runtime_model and model_info.context_window:
                return int(model_info.context_window)
    return _catalog_or_heuristic(provider_id or "", runtime_model)


def list_cloud_vision_models() -> list[str]:
    """Return cloud model IDs that support vision / image input."""
    from row_bot.providers.capabilities import snapshot_supports_surface
    vision_models = [
        m for m, info in _cloud_model_cache.items()
        if info.get("vision")
        or (isinstance(info.get("capabilities_snapshot"), dict) and bool(info.get("capabilities_snapshot"))
            and snapshot_supports_surface(info.get("capabilities_snapshot"), "vision"))
    ]
    try:
        from row_bot.providers.codex import list_codex_model_infos_for_status
        seen = set(vision_models)
        for model_info in list_codex_model_infos_for_status():
            if model_info.model_id not in seen and snapshot_supports_surface(model_info.capability_snapshot(), "vision"):
                vision_models.append(model_info.model_id)
                seen.add(model_info.model_id)
    except Exception:
        pass
    try:
        from row_bot.providers.claude_subscription import list_claude_subscription_model_infos_for_status
        seen = set(vision_models)
        for model_info in list_claude_subscription_model_infos_for_status():
            if model_info.model_id not in seen and snapshot_supports_surface(model_info.capability_snapshot(), "vision"):
                vision_models.append(model_info.model_id)
                seen.add(model_info.model_id)
    except Exception:
        pass
    try:
        from row_bot.providers.xai_oauth import list_xai_oauth_model_infos_for_status
        seen = set(vision_models)
        for model_info in list_xai_oauth_model_infos_for_status():
            ref = model_info.selection_ref
            if ref not in seen and snapshot_supports_surface(model_info.capability_snapshot(), "vision"):
                vision_models.append(ref)
                seen.add(ref)
    except Exception:
        pass
    return vision_models


def is_cloud_vision_model(model_name: str) -> bool:
    """Return True if *model_name* is a cloud model with vision support."""
    parsed = _parse_provider_model_ref(model_name)
    runtime_model = _runtime_model_name(model_name)
    if parsed and parsed[0] == "codex":
        try:
            from row_bot.providers.capabilities import snapshot_supports_surface
            from row_bot.providers.codex import list_codex_model_infos_for_status
            return any(
                model_info.model_id == runtime_model
                and snapshot_supports_surface(model_info.capability_snapshot(), "vision")
                for model_info in list_codex_model_infos_for_status()
            )
        except Exception:
            return False
    if parsed and parsed[0] == "claude_subscription":
        try:
            from row_bot.providers.capabilities import snapshot_supports_surface
            from row_bot.providers.claude_subscription import claude_plan_model_info
            model_info = claude_plan_model_info(runtime_model)
            return model_info is not None and snapshot_supports_surface(model_info.capability_snapshot(), "vision")
        except Exception:
            return False
    if parsed and parsed[0] == "xai_oauth":
        try:
            from row_bot.providers.capabilities import snapshot_supports_surface
            from row_bot.providers.xai_oauth import list_xai_oauth_model_infos_for_status
            return any(
                model_info.model_id == runtime_model
                and snapshot_supports_surface(model_info.capability_snapshot(), "vision")
                for model_info in list_xai_oauth_model_infos_for_status()
            )
        except Exception:
            return False
    if parsed and parsed[0] == "chatgpt_siwc":
        from row_bot.providers.capabilities import snapshot_supports_surface
        return any(
            model_info.model_id == runtime_model
            and snapshot_supports_surface(model_info.capability_snapshot(), "vision")
            for model_info in _chatgpt_siwc_status_infos()
        )
    info = _cloud_cache_entry_for(model_name, parsed[0] if parsed else None)
    if not info:
        return False
    from row_bot.providers.capabilities import snapshot_supports_surface
    snapshot = info.get("capabilities_snapshot")
    return bool(
        info.get("vision")
        or (isinstance(snapshot, dict) and bool(snapshot) and snapshot_supports_surface(snapshot, "vision"))
    )


def _get_cloud_llm(model_name: str, *, reasoning_plan=None):
    """Return a cached LLM for a cloud model.

    OpenAI-direct models use ``ChatOpenAI``.  OpenRouter models use
    ``ChatOpenRouter`` which correctly surfaces ``reasoning_content``
    in ``additional_kwargs`` for reasoning models.
    """
    from row_bot.providers.runtime import create_chat_model

    provider = get_cloud_provider(model_name)
    runtime_model = _runtime_model_name(model_name)
    ctx = get_cloud_model_context(model_name)
    fingerprint = getattr(reasoning_plan, "fingerprint", "reasoning:provider-default")
    key = (f"{provider or 'openrouter'}:{runtime_model}", ctx, fingerprint)
    if key in _override_llm_cache:
        return _override_llm_cache[key]

    logger.info("Creating provider LLM: model=%s via %s", runtime_model, provider or "openrouter")

    _override_llm_cache[key] = create_chat_model(runtime_model, provider, reasoning_plan=reasoning_plan)
    return _override_llm_cache[key]


# ── Dynamic model fetching ──────────────────────────────────────────────────


def fetch_context_catalog() -> int:
    """Fetch the public OpenRouter model catalog (no API key needed).

    Populates ``_context_catalog`` with ``model_id → context_length``
    for every model OpenRouter lists.  Returns the number of entries.
    Safe to call from background threads.
    """
    import httpx

    try:
        resp = httpx.get(f"{OPENROUTER_BASE_URL}/models", timeout=15)
        resp.raise_for_status()
        data = resp.json().get("data", [])
    except Exception as exc:
        logger.warning("Failed to fetch context catalog: %s", exc)
        return 0

    count = 0
    with _context_catalog_lock:
        _context_catalog.clear()
        for m in data:
            mid = m.get("id", "")
            ctx = m.get("context_length")
            if mid and ctx and isinstance(ctx, int) and ctx > 0:
                _context_catalog[mid] = ctx
                count += 1
    _save_context_catalog()
    logger.info("Context catalog: %d models indexed", count)
    return count


def validate_openrouter_key(api_key: str) -> bool:
    """Validate an OpenRouter API key by hitting the auth endpoint.

    Returns True if the key is accepted, False otherwise.
    """
    import httpx

    try:
        resp = httpx.get(
            f"{OPENROUTER_BASE_URL}/auth/key",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
        )
        return resp.status_code == 200
    except Exception:
        return False


def validate_requesty_key(api_key: str) -> bool:
    """Validate a Requesty API key by listing OpenAI-compatible models."""
    import httpx
    from row_bot.providers.requesty import requesty_models_url

    try:
        resp = httpx.get(
            requesty_models_url(),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
        )
        if resp.status_code != 200:
            logger.warning("Requesty key validation: %d - %s", resp.status_code, resp.text[:200])
            return False
        try:
            body_json = resp.json()
        except Exception:
            body_json = {}
        return isinstance(body_json.get("data"), list)
    except Exception as exc:
        logger.warning("Requesty key validation error: %s", exc)
        return False


def validate_anthropic_key(api_key: str) -> bool:
    """Validate an Anthropic API key by listing models.

    Returns True if the key is accepted, False otherwise.
    """
    import httpx

    try:
        resp = httpx.get(
            f"{ANTHROPIC_BASE_URL}/models",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            params={"limit": 1},
            timeout=10,
        )
        return resp.status_code == 200
    except Exception:
        return False


def validate_google_key(api_key: str) -> bool:
    """Validate a Google AI API key by listing models.

    Returns True if the key is accepted, False otherwise.
    """
    import httpx

    try:
        resp = httpx.get(
            f"{GOOGLE_GENAI_BASE_URL}/models",
            params={"key": api_key, "pageSize": 1},
            timeout=10,
        )
        return resp.status_code == 200
    except Exception:
        return False


def validate_xai_key(api_key: str) -> bool:
    """Validate an xAI API key by attempting to list models.

    Returns True if the key is accepted, False otherwise.
    Uses the same ``_fetch_xai_models`` path to validate: if at least one
    model can be fetched, the key is valid.
    """
    import httpx

    try:
        resp = httpx.get(
            f"{XAI_BASE_URL}/language-models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
        )
        if resp.status_code == 200:
            return True
        logger.warning("xAI key validation: %d — %s", resp.status_code, resp.text[:200])
        return False
    except Exception as exc:
        logger.warning("xAI key validation error: %s", exc)
        return False


def validate_minimax_key(api_key: str) -> bool:
    """Validate a MiniMax API key with the Anthropic-compatible models API.

    MiniMax reports a
    valid key with no available balance as ``insufficient balance (1008)``;
    treat that as accepted credentials so the UI does not mislabel the key as
    invalid.
    """
    import httpx

    try:
        resp = httpx.get(
            f"{MINIMAX_ANTHROPIC_BASE_URL}/v1/models",
            headers={"x-api-key": api_key},
            params={"limit": 1},
            timeout=15,
        )
        if resp.status_code == 200:
            try:
                body_json = resp.json()
            except Exception:
                body_json = {}
            return isinstance(body_json.get("data"), list)
        body = resp.text[:500]
        lower_body = body.lower()
        if "insufficient balance" in lower_body or "1008" in lower_body:
            logger.warning(
                "MiniMax key validation accepted credentials but account is not billable: %d — %s",
                resp.status_code,
                resp.text[:200],
            )
            return True
        logger.warning("MiniMax key validation: %d — %s", resp.status_code, resp.text[:200])
        return False
    except Exception as exc:
        logger.warning("MiniMax key validation error: %s", exc)
        return False


def validate_atlascloud_key(api_key: str) -> bool:
    """Validate an Atlas Cloud API key by listing OpenAI-compatible models."""
    import httpx
    from row_bot.providers.atlascloud import atlascloud_models_url

    try:
        resp = httpx.get(
            atlascloud_models_url(),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
        )
        if resp.status_code == 200:
            try:
                body_json = resp.json()
            except Exception:
                body_json = {}
            return isinstance(body_json.get("data"), list)
        logger.warning("Atlas Cloud key validation: %d - %s", resp.status_code, resp.text[:200])
        return False
    except Exception as exc:
        logger.warning("Atlas Cloud key validation error: %s", exc)
        return False


def _catalog_or_heuristic(provider_id: str, model_id: str) -> int:
    """Resolve a cached or maintained provider-qualified context capacity."""
    provider = str(provider_id or "").strip()
    runtime_model = _runtime_model_name(model_id).strip()
    with _context_catalog_lock:
        cat_val = _context_catalog.get(f"{provider}/{runtime_model}")
        if cat_val:
            return cat_val
        # OpenRouter runtime IDs already contain their upstream provider slug,
        # so this remains provider-qualified rather than a bare cross-provider key.
        if provider == "openrouter" and "/" in runtime_model:
            cat_val = _context_catalog.get(runtime_model)
            if cat_val:
                return cat_val
    from row_bot.providers.capability_catalog import lookup

    # models.dev names a model as its provider lists it, without Claude Code's "[1m]" or a router's
    # "vendor/" prefix (Requesty's "anthropic/claude-opus-5-5" is "claude-opus-5-5" there, I33).
    bare = runtime_model.removesuffix("[1m]")
    for name in dict.fromkeys((runtime_model, bare, bare.rsplit("/", 1)[-1])):
        known = lookup(provider, name)
        if known and known.context_window:
            return known.context_window
    return _maintained_context_limit(provider, runtime_model)


# Anthropic model ID substrings to skip (non-chat or internal models)
_ANTHROPIC_SKIP_SUBSTRINGS = ("embed", "tokenizer")

# Google model substrings to skip
_GOOGLE_SKIP_SUBSTRINGS = ("embed", "aqa", "tts", "imagen")  # Imagen: retired, no key can use it.


def _fetch_ollama_cloud_models(api_key: str) -> int:
    """Fetch models from Ollama Cloud's native ``/api/tags`` endpoint."""
    import httpx
    from row_bot.providers.capabilities import model_supports_surface
    from row_bot.providers.catalog import model_info_from_metadata, model_info_to_cache_entry
    from row_bot.providers.transports.ollama_cloud import normalize_ollama_cloud_api_key

    clean_key = normalize_ollama_cloud_api_key(api_key)

    try:
        resp = httpx.get(
            f"{OLLAMA_CLOUD_BASE_URL}/api/tags",
            headers={"Authorization": f"Bearer {clean_key}"} if clean_key else {},
            timeout=15,
        )
        _raise_for_key_status(resp)
        models = resp.json().get("models", [])
        if not isinstance(models, list):
            logger.warning("Ollama Cloud model fetch returned invalid models payload")
            return 0
        if len(models) > 500:
            logger.warning("Ollama Cloud model fetch returned %d entries; limiting to first 500", len(models))
            models = models[:500]
    except Exception as exc:
        logger.warning("Failed to fetch ollama_cloud models: %s", exc)
        return 0

    entries: dict[str, dict] = {}
    for m in models:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("name") or m.get("model") or "").strip()
        if not mid:
            continue
        metadata = dict(m)
        details = m.get("details")
        if isinstance(details, dict):
            metadata.update({f"details_{key}": value for key, value in details.items()})
        ctx = int(m.get("context_length") or m.get("context_window") or 0)
        if ctx <= 0:
            ctx = _catalog_or_heuristic("ollama_cloud", mid)
        model_info = model_info_from_metadata(
            "ollama_cloud",
            mid,
            metadata,
            display_name=mid,
            context_window=ctx,
            source="ollama_cloud_catalog",
        )
        if not model_supports_surface(model_info, "chat"):
            continue
        entries[mid] = model_info_to_cache_entry(model_info)
    count = _replace_provider_cloud_cache_entries("ollama_cloud", entries)
    logger.info("Fetched %d ollama_cloud models", count)
    return count


def _fetch_cloud_models(provider: str) -> int:
    """Fetch available models from *provider*.

    Supported providers include OpenAI, ChatGPT/Codex, Ollama Cloud,
    OpenRouter, Requesty, Anthropic, Google, xAI, xAI OAuth, MiniMax,
    OpenCode, Atlas Cloud, and the Claude plan. Populates
    ``_cloud_model_cache`` and returns the number of models found. Safe to
    call from background threads.
    """
    import httpx
    from row_bot.providers.auth_store import get_provider_secret
    from row_bot.providers.capabilities import model_supports_surface
    from row_bot.providers.capability_catalog import lookup
    from row_bot.providers.catalog import model_info_from_metadata, model_info_to_cache_entry

    if provider == "openai":
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        url = f"{OPENAI_BASE_URL}/models"
        headers = {"Authorization": f"Bearer {api_key}"}
    elif provider == "ollama_cloud":
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        return _fetch_ollama_cloud_models(api_key)
    elif provider == "openrouter":
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        # Every kind of model, not only text: image and video models are kept for their tools.
        url = f"{OPENROUTER_BASE_URL}/models?output_modalities=all"
        headers = {"Authorization": f"Bearer {api_key}"}
    elif provider == "requesty":
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        return _fetch_requesty_models(api_key)
    elif provider == "anthropic":
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        return _fetch_anthropic_models(api_key)
    elif provider == "google":
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        return _fetch_google_models(api_key)
    elif provider == "xai":
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        return _fetch_xai_models(api_key)
    elif provider == "xai_oauth":
        return _fetch_xai_oauth_models()
    elif provider == "minimax":
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        return _fetch_minimax_models(api_key)
    elif provider in {"opencode_zen", "opencode_go"}:
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        return _fetch_opencode_models(provider)
    elif provider == "atlascloud":
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        return _fetch_atlascloud_models(api_key)
    elif provider in PRESETS:
        api_key = get_provider_secret(provider)
        if not api_key:
            return 0
        return _fetch_preset_models(provider, api_key)
    elif provider == "codex":
        return _fetch_codex_models()
    elif provider == "chatgpt_siwc":
        return _fetch_chatgpt_siwc_models()
    elif provider == "claude_subscription":
        return _fetch_claude_subscription_models()
    else:
        return 0

    try:
        resp = httpx.get(url, headers=headers, timeout=15)
        _raise_for_key_status(resp)
        data = resp.json().get("data", [])
    except Exception as exc:
        logger.warning("Failed to fetch %s models: %s", provider, exc)
        return 0
    media_parameters, media_named = _openrouter_media_parameters(headers) if provider == "openrouter" else ({}, {})

    entries: dict[str, dict] = {}
    if provider == "openai":
        for m in data:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            # OpenAI's list names its models and nothing else; models.dev says what each one does.
            known = lookup("openai", mid)
            if known:
                m = {**m, "tool_calling": known.tool_calling, "vision": known.vision,
                     "output_modalities": sorted(known.outputs)}
            model_info = model_info_from_metadata(
                "openai", mid, m,
                display_name=mid,
                context_window=_catalog_or_heuristic("openai", mid),
            )
            if not any(model_supports_surface(model_info, surface) for surface in ("chat", "image", "video")):
                continue
            entries[mid] = model_info_to_cache_entry(model_info)
    else:  # openrouter
        for m in data:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            name = str(m.get("name") or mid)
            ctx = int(m.get("context_length") or 0)  # unknown, not 128K: resolved later (I33)
            # Only include models with a '/' (provider/model format)
            if "/" not in mid:
                continue
            if mid in media_parameters:
                m = {**m, "generation_parameters": media_parameters[mid]}
            # Its images and videos are made through /images and /videos, which take only the models their
            # own lists name; the chat list says its routers (Auto Router) draw too (I26). A list that
            # couldn't be read leaves the chat list's word.
            architecture = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
            outputs = m.get("output_modalities") or architecture.get("output_modalities")
            if isinstance(outputs, list):
                kept = [kind for kind in outputs if not (
                    (kind == "image" and media_named.get("images") is not None and mid not in media_named["images"])
                    or (kind == "video" and media_named.get("videos") is not None and mid not in media_named["videos"]))]
                if not kept:
                    continue
                m = {**m, "output_modalities": kept, "architecture": {**architecture, "output_modalities": kept}}
            model_info = model_info_from_metadata(
                "openrouter", mid, m,
                display_name=name,
                context_window=ctx,
            )
            if not any(model_supports_surface(model_info, surface) for surface in ("chat", "image", "video")):
                continue
            entries[mid] = model_info_to_cache_entry(model_info)
    count = _replace_provider_cloud_cache_entries(provider, entries)
    logger.info("Fetched %d %s models", count, provider)
    return count


def _openrouter_media_parameters(headers: dict[str, str]) -> tuple[dict[str, dict], dict[str, set[str] | None]]:
    """The sizes, lengths and ratios OpenRouter lists for its image and video models, and the models each
    list names (``images``, ``videos``); none, and None, where a list fails."""
    import httpx
    from row_bot.providers.openrouter_catalog import openrouter_media_parameters

    rows: dict[str, list] = {}
    for kind in ("videos", "images"):
        try:
            resp = httpx.get(f"{OPENROUTER_BASE_URL}/{kind}/models", headers=headers, timeout=15)
            resp.raise_for_status()
            rows[kind] = resp.json().get("data") or []
        except Exception as exc:
            logger.warning("Failed to fetch OpenRouter's %s model settings: %s", kind[:-1], exc)
    named = {kind: {str(row.get("id") or "").strip() for row in rows[kind] if isinstance(row, dict)}
             if isinstance(rows.get(kind), list) else None for kind in ("images", "videos")}
    return openrouter_media_parameters(rows.get("videos"), rows.get("images")), named


def fetch_cloud_models(provider: str) -> int:
    """Refresh one provider and return its compatibility update count."""
    return refresh_cloud_provider_models(provider).update_count


def _fetch_anthropic_models(api_key: str) -> int:
    """Fetch models from the Anthropic ``/v1/models`` endpoint.

    Handles pagination via ``after_id``.  Uses ``max_input_tokens`` for
    context size when available, falling back to ``_catalog_or_heuristic``.
    """
    import httpx
    from row_bot.providers.catalog import model_info_from_metadata, model_info_to_cache_entry

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    after_id: str | None = None
    fetched: list[dict] = []

    try:
        while True:
            params: dict[str, str | int] = {"limit": 100}
            if after_id:
                params["after_id"] = after_id
            resp = httpx.get(
                f"{ANTHROPIC_BASE_URL}/models",
                headers=headers, params=params, timeout=15,
            )
            _raise_for_key_status(resp)
            body = resp.json()
            models = body.get("data", [])
            if not isinstance(models, list):
                logger.warning("Anthropic model fetch returned malformed data payload")
                return 0
            fetched.extend(item for item in models if isinstance(item, dict))

            if not body.get("has_more"):
                break
            after_id = str(body.get("last_id") or "")
            if not after_id:
                logger.warning("Anthropic model fetch indicated more pages without last_id")
                return 0
    except Exception as exc:
        logger.warning("Failed to fetch anthropic models: %s", exc)
        return 0

    entries: dict[str, dict] = {}
    for m in fetched:
        mid = str(m.get("id") or "").strip()
        if not mid or any(s in mid for s in _ANTHROPIC_SKIP_SUBSTRINGS):
            continue
        display = str(m.get("display_name") or mid)
        api_ctx = m.get("max_input_tokens", 0)
        ctx = api_ctx if api_ctx and api_ctx > 0 else _catalog_or_heuristic("anthropic", mid)
        caps = m.get("capabilities", {})
        has_vision = bool(
            isinstance(caps, dict)
            and isinstance(caps.get("image_input"), dict)
            and caps.get("image_input", {}).get("supported")
        )
        metadata = dict(m)
        metadata["vision"] = has_vision
        entries[mid] = model_info_to_cache_entry(model_info_from_metadata(
            "anthropic", mid, metadata,
            display_name=display,
            context_window=ctx,
        ))
    count = _replace_provider_cloud_cache_entries("anthropic", entries)
    logger.info("Fetched %d anthropic models", count)
    return count


def _fetch_google_models(api_key: str) -> int:
    """Fetch models from the Google Generative AI ``models.list`` endpoint.

    Includes chat, image, and video-capable models. Media generation models are
    often exposed through non-chat APIs, so they must stay in the provider cache
    for the image/video tools even when they are hidden from chat pickers.
    Uses ``inputTokenLimit`` for context size.
    """
    import httpx
    from row_bot.providers.capabilities import model_supports_surface
    from row_bot.providers.catalog import model_info_from_metadata, model_info_to_cache_entry

    page_token: str | None = None
    fetched: list[dict] = []

    try:
        while True:
            params: dict[str, str | int] = {"key": api_key, "pageSize": 100}
            if page_token:
                params["pageToken"] = page_token
            resp = httpx.get(
                f"{GOOGLE_GENAI_BASE_URL}/models",
                params=params, timeout=15,
            )
            _raise_for_key_status(resp)
            body = resp.json()
            models = body.get("models", [])
            if not isinstance(models, list):
                logger.warning("Google model fetch returned malformed data payload")
                return 0
            fetched.extend(item for item in models if isinstance(item, dict))

            page_token = body.get("nextPageToken")
            if not page_token:
                break
    except Exception as exc:
        logger.warning("Failed to fetch google models: %s", exc)
        return 0

    entries: dict[str, dict] = {}
    for m in fetched:
        name = str(m.get("name") or "")        # e.g. "models/gemini-2.5-flash"
        mid = name.removeprefix("models/")  # → "gemini-2.5-flash"
        if not mid or any(s in mid for s in _GOOGLE_SKIP_SUBSTRINGS):
            continue
        methods = m.get("supportedGenerationMethods", [])
        methods = methods if isinstance(methods, list) else []
        display = str(m.get("displayName") or mid)
        ctx = m.get("inputTokenLimit", 0)
        if not ctx or ctx <= 0:
            ctx = _catalog_or_heuristic("google", mid)
        metadata = dict(m)
        metadata["supportedGenerationMethods"] = methods
        metadata["vision"] = "generateContent" in methods
        model_info = model_info_from_metadata("google", mid, metadata, display_name=display, context_window=ctx)
        if not any(model_supports_surface(model_info, surface) for surface in ("chat", "image", "video")):
            continue
        entries[mid] = model_info_to_cache_entry(model_info)
    count = _replace_provider_cloud_cache_entries("google", entries)
    logger.info("Fetched %d google models", count)
    return count


# Substrings that mark non-chat xAI models to drop from the provider cache.
_XAI_SKIP_SUBSTRINGS: tuple[str, ...] = ()

_MINIMAX_FALLBACK_MODELS: tuple[tuple[str, int], ...] = (
    ("MiniMax-M3", 1_000_000),
    ("MiniMax-M2.7", 204_800),
    ("MiniMax-M2.7-highspeed", 204_800),
    ("MiniMax-M2.5", 204_800),
    ("MiniMax-M2.5-highspeed", 204_800),
    ("MiniMax-M2.1", 204_800),
    ("MiniMax-M2.1-highspeed", 204_800),
    ("MiniMax-M2", 204_800),
)
_MINIMAX_FALLBACK_CONTEXTS = dict(_MINIMAX_FALLBACK_MODELS)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _minimax_metadata_int(metadata: dict, *keys: str) -> int:
    for key in keys:
        value = metadata.get(key)
        if value is None:
            continue
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            continue
        if parsed > 0:
            return parsed
    return 0


def _minimax_context_window(model_id: str, metadata: dict | None = None) -> int:
    metadata = metadata or {}
    api_context = _minimax_metadata_int(
        metadata,
        "max_input_tokens",
        "input_token_limit",
        "inputTokenLimit",
        "context_window",
        "contextWindow",
        "context_length",
        "contextLength",
    )
    if api_context:
        return api_context
    if model_id in _MINIMAX_FALLBACK_CONTEXTS:
        return _MINIMAX_FALLBACK_CONTEXTS[model_id]
    return _catalog_or_heuristic("minimax", model_id)


def _minimax_metadata_modalities(metadata: dict, *keys: str) -> set[str]:
    modalities: set[str] = set()
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple, set, frozenset)):
            continue
        for item in value:
            text = str(item or "").strip().lower()
            if text in {"text", "image", "video", "audio"}:
                modalities.add(text)
    return modalities


def _minimax_input_modalities(model_id: str, metadata: dict | None = None) -> set[str]:
    metadata = metadata or {}
    inputs = {"text"}
    inputs.update(_minimax_metadata_modalities(metadata, "input_modalities", "input", "modalities"))
    architecture = metadata.get("architecture")
    if isinstance(architecture, dict):
        inputs.update(_minimax_metadata_modalities(architecture, "input_modalities", "input", "modalities"))
    capabilities = metadata.get("capabilities")
    if isinstance(capabilities, dict):
        for key in ("image_input", "vision", "image"):
            value = capabilities.get(key)
            if value is True or (isinstance(value, dict) and value.get("supported")):
                inputs.add("image")
        for key in ("video_input", "video"):
            value = capabilities.get(key)
            if value is True or (isinstance(value, dict) and value.get("supported")):
                inputs.add("video")
    if metadata.get("vision") is True:
        inputs.add("image")
    if supports_multimodal_input(model_id):
        inputs.update({"image", "video"})
    return inputs


def _minimax_output_modalities(metadata: dict | None = None) -> set[str]:
    metadata = metadata or {}
    outputs = _minimax_metadata_modalities(metadata, "output_modalities", "output")
    return outputs or {"text"}


def _minimax_bool(metadata: dict, key: str, default: bool) -> bool:
    value = metadata.get(key)
    return value if isinstance(value, bool) else default


def _minimax_model_info(
    model_id: str,
    metadata: dict | None = None,
    *,
    display_name: str | None = None,
    source: str = "minimax_live_catalog",
    source_confidence: str = "live_minimax_model_list",
    last_verified_at: str = "",
):
    from row_bot.providers.models import ModelInfo, ModelModality, ModelTask, TransportMode

    metadata = dict(metadata or {})
    inputs = _minimax_input_modalities(model_id, metadata)
    outputs = _minimax_output_modalities(metadata)
    tool_calling = _minimax_bool(metadata, "tool_calling", True)
    streaming = _minimax_bool(metadata, "streaming", True)
    capabilities = {"text", "chat"}
    if ModelModality.IMAGE.value in inputs:
        capabilities.add("vision")
    if ModelModality.VIDEO.value in inputs:
        capabilities.add("video_input")
    if tool_calling:
        capabilities.add("tool_calling")
    if streaming:
        capabilities.add("streaming")
    if model_id.lower().startswith("minimax-m"):
        capabilities.add("thinking")
    return ModelInfo(
        provider_id="minimax",
        model_id=model_id,
        display_name=display_name or str(metadata.get("display_name") or model_id),
        context_window=_minimax_context_window(model_id, metadata),
        transport=TransportMode.ANTHROPIC_MESSAGES,
        capabilities=frozenset(capabilities),
        input_modalities=frozenset(inputs),
        output_modalities=frozenset(outputs),
        tasks=frozenset({ModelTask.CHAT.value}),
        tool_calling=tool_calling,
        streaming=streaming,
        endpoint_compatibility=frozenset({TransportMode.ANTHROPIC_MESSAGES}),
        source_confidence=source_confidence,
        last_verified_at=last_verified_at,
        source=source,
    )


def _is_minimax_cache_entry(model_id: str, info: dict) -> bool:
    provider = str(info.get("provider") or "")
    if provider:
        return provider == "minimax"
    key = str(model_id or "")
    if key.startswith("model:minimax:"):
        return True
    return _runtime_model_name(key).split("/")[-1].lower().startswith("minimax")


def _fetch_xai_models(api_key: str) -> int:
    """Fetch xAI models and populate API-key provider cache rows.

    xAI exposes different slices of metadata from ``/models`` and
    ``/language-models``. Merge both so new chat rows and Grok Imagine media
    rows appear automatically when the provider lists them.
    """
    import httpx
    from row_bot.providers.catalog import model_info_from_metadata, model_info_to_cache_entry
    from row_bot.providers.capabilities import model_supports_surface
    from row_bot.providers.models import TransportMode
    from row_bot.providers.xai_catalog import (
        is_hidden_xai_model,
        merge_xai_curated_chat_extras,
        merged_xai_model_entries,
        xai_generation_parameters_from_item,
        xai_model_id_from_item,
    )

    pages: list[list] = []
    errors: list[str] = []
    for path in ("/models", "/language-models", "/image-generation-models", "/video-generation-models"):
        try:
            resp = httpx.get(
                f"{XAI_BASE_URL}{path}",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=15,
            )
            if int(getattr(resp, "status_code", 0) or 0) == 404:
                continue
            _raise_for_key_status(resp)
            body = resp.json()
            entries = body.get("data") or body.get("models")
            if isinstance(entries, list):
                if path == "/video-generation-models":
                    # Every row of this list is a video model, whatever its name.
                    entries = [{**item, "output_modalities": ["video"]} if isinstance(item, dict) else item
                               for item in entries]
                pages.append(entries)
        except Exception as exc:
            errors.append(f"{path}: {exc}")
            continue
    if not pages:
        logger.warning("Failed to fetch xai models: %s", "; ".join(errors) if errors else "no model list returned")
        return 0

    model_infos = []
    verified_at = _utc_now_iso()
    seen: set[str] = set()
    for m in merged_xai_model_entries(pages):
        mid = xai_model_id_from_item(m)
        if not mid or mid in seen:
            continue
        seen.add(mid)
        if any(s in mid for s in _XAI_SKIP_SUBSTRINGS) or is_hidden_xai_model(m, mid):
            continue
        display = str(m.get("display_name") or m.get("displayName") or m.get("label") or mid)
        try:
            ctx = int(m.get("context_window") or m.get("contextWindow") or m.get("context_length") or m.get("contextLength") or 0)
        except (TypeError, ValueError):
            ctx = 0
        if ctx <= 0:
            ctx = _catalog_or_heuristic("xai", mid)
        metadata = dict(m)
        generation_parameters = xai_generation_parameters_from_item(metadata)
        if generation_parameters:
            metadata["generation_parameters"] = generation_parameters
        modalities = metadata.get("input_modalities") or metadata.get("inputModalities") or metadata.get("modalities")
        if isinstance(modalities, str):
            modalities = [modalities]
        metadata["input_modalities"] = modalities if isinstance(modalities, list) else metadata.get("input_modalities", [])
        metadata["vision"] = any(str(item).lower() == "image" for item in metadata.get("input_modalities", []))
        model_info = model_info_from_metadata(
            "xai", mid, metadata,
            display_name=display,
            context_window=ctx,
        )
        if not any(model_supports_surface(model_info, surface) for surface in ("chat", "image", "video")):
            continue
        model_infos.append(model_info)

    model_infos = merge_xai_curated_chat_extras(
        model_infos,
        "xai",
        transport=TransportMode.OPENAI_CHAT,
        source="row_bot_xai_curated_catalog",
        risk_label="api_key",
        verified_at=verified_at,
    )
    if not model_infos:
        logger.warning("xai model fetch returned no usable model rows; preserving previous cache")
        return 0

    entries = {
        model_info.model_id: model_info_to_cache_entry(model_info)
        for model_info in model_infos
    }
    count = _replace_provider_cloud_cache_entries("xai", entries)
    logger.info("Fetched %d xai models", count)
    return count


def _fetch_requesty_models(api_key: str) -> int:
    """Fetch models from Requesty's OpenAI-compatible ``/v1/models`` endpoint.

    Requesty uses slash-style upstream model IDs such as ``openai/gpt-4o-mini``.
    Cache entries are provider-qualified so they cannot collide with OpenRouter
    rows or fallback provider inference.
    """
    import httpx
    from row_bot.providers.capabilities import model_supports_surface
    from row_bot.providers.catalog import model_info_to_cache_entry
    from row_bot.providers.requesty import requesty_model_info_from_metadata, requesty_models_url

    existing_requesty_rows = _provider_cloud_cache_entries("requesty")

    try:
        resp = httpx.get(
            requesty_models_url(),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
        _raise_for_key_status(resp)
        raw_data = resp.json().get("data", [])
        if not isinstance(raw_data, list):
            logger.warning("Requesty model fetch returned malformed data payload")
            return 0
        data = [item for item in raw_data if isinstance(item, dict)]
    except Exception as exc:
        if existing_requesty_rows:
            logger.warning("Failed to fetch requesty models: %s; preserving previous Requesty cache", exc)
            return 0
        logger.warning("Failed to fetch requesty models: %s", exc)
        return 0

    verified_at = _utc_now_iso()
    model_infos = []
    seen: set[str] = set()
    for metadata in data:
        model_id = str(metadata.get("id") or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        model_info = requesty_model_info_from_metadata(
            model_id,
            metadata,
            display_name=str(metadata.get("name") or metadata.get("display_name") or metadata.get("displayName") or model_id),
            context_window=_catalog_or_heuristic("requesty", model_id),
            last_verified_at=verified_at,
        )
        if not model_info:
            continue
        if not any(model_supports_surface(model_info, surface) for surface in ("chat", "vision")):
            continue
        model_infos.append(model_info)
    model_infos.extend(_requesty_image_model_infos(api_key, verified_at, seen))

    if not model_infos:
        logger.warning("Requesty model fetch returned no usable chat model rows; preserving previous cache")
        return 0

    entries = {
        model_info.selection_ref: model_info_to_cache_entry(model_info)
        for model_info in model_infos
    }
    count = _replace_provider_cloud_cache_entries("requesty", entries)
    logger.info("Fetched %d requesty models", count)
    return count


def _requesty_image_model_infos(api_key: str, verified_at: str, seen: set[str]) -> list:
    """Requesty's image models, from its separate image list; none when that list fails."""
    import httpx
    from dataclasses import replace
    from row_bot.providers.catalog import model_info_from_metadata
    from row_bot.providers.requesty import requesty_models_url

    try:
        resp = httpx.get(f"{requesty_models_url()}/image", headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
        resp.raise_for_status()
        rows = resp.json().get("data", [])
    except Exception as exc:
        logger.warning("Failed to fetch requesty image models: %s", exc)
        return []
    infos = []
    for row in rows if isinstance(rows, list) else []:
        model_id = str(row.get("id") or "").strip() if isinstance(row, dict) else ""
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        info = model_info_from_metadata("requesty", model_id, {"output_modalities": ["image"]},
                                        display_name=model_id, context_window=0)
        infos.append(replace(info, last_verified_at=verified_at))
    return infos


def _dashscope_media_model_infos(api_key: str, verified_at: str, seen: set[str]) -> list:
    """Qwen's (Alibaba Cloud's) image and video models, from its own model list; none when that list fails."""
    import httpx
    from dataclasses import replace
    from row_bot.providers.catalog import model_info_from_metadata
    from row_bot.providers.media import IMAGE_PROVIDER_META

    rows: list = []
    try:
        for page in range(1, 11):
            resp = httpx.get(
                f"{IMAGE_PROVIDER_META['dashscope']['base_url']}/models",
                params={"capabilities": ["IG", "VG"], "page_no": page, "page_size": 100},
                headers={"Authorization": f"Bearer {api_key}"}, timeout=15,
            )
            resp.raise_for_status()
            output = resp.json().get("output") or {}
            batch = output.get("models") if isinstance(output.get("models"), list) else []
            rows.extend(batch)
            if not batch or len(rows) >= int(output.get("total") or 0):
                break
    except Exception as exc:
        logger.warning("Failed to fetch Qwen (Alibaba Cloud) image and video models: %s", exc)
        return []
    infos = []
    for row in rows:
        model_id = str(row.get("model") or "").strip() if isinstance(row, dict) else ""
        modality = (row.get("inference_metadata") or {}).get("response_modality") if model_id else None
        outputs = {str(item).lower() for item in modality} if isinstance(modality, list) else set()
        kind = "video" if "video" in outputs else "image" if outputs == {"image"} else ""
        if not kind or model_id in seen:
            continue
        seen.add(model_id)
        info = model_info_from_metadata("dashscope", model_id, {"output_modalities": [kind]},
                                        display_name=str(row.get("name") or model_id), context_window=0,
                                        source="dashscope_media_list")
        infos.append(replace(info, last_verified_at=verified_at))
    return infos


def _documented_media_model_infos(provider_id: str, seen: set[str]) -> list:
    """The image and video models a provider's docs name but its model list leaves out (MiniMax, Z.AI; I24)."""
    from row_bot.providers.catalog import model_info_from_metadata
    from row_bot.providers.media import UNLISTED_MEDIA_MODELS

    return [
        model_info_from_metadata(provider_id, model_id, {"output_modalities": [kind]}, display_name=label,
                                 context_window=0, source="provider_docs")
        for kind in ("image", "video")
        for model_id, label in UNLISTED_MEDIA_MODELS[kind].get(provider_id, {}).items()
        if model_id not in seen
    ]


def _fetch_preset_models(provider_id: str, api_key: str) -> int:
    """Fetch one table provider's models from its OpenAI-compatible ``/models``."""
    import httpx
    from row_bot.providers.catalog import model_info_to_cache_entry
    from row_bot.providers.presets import model_infos_from_catalog, models_url

    preset = PRESETS[provider_id]
    try:
        resp = httpx.get(models_url(preset), headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
        _raise_for_key_status(resp)
        payload = resp.json()
    except Exception as exc:
        logger.warning("Failed to fetch %s models: %s; keeping the saved list", preset.name, exc)
        return 0
    verified_at = _utc_now_iso()
    model_infos = model_infos_from_catalog(preset, payload, verified_at=verified_at)
    if model_infos and provider_id == "dashscope":
        # Its compatible list has the chat models; its own list says which models draw or film.
        model_infos.extend(_dashscope_media_model_infos(api_key, verified_at, {info.model_id for info in model_infos}))
    if model_infos:
        model_infos.extend(_documented_media_model_infos(provider_id, {info.model_id for info in model_infos}))
    if not model_infos:
        logger.warning("%s listed no chat models; keeping the saved list", preset.name)
        return 0
    entries = {info.selection_ref: model_info_to_cache_entry(info) for info in model_infos}
    count = _replace_provider_cloud_cache_entries(provider_id, entries)
    logger.info("Fetched %d %s models", count, preset.name)
    return count


def _atlascloud_media_model_infos(api_key: str, verified_at: str, seen: set[str]) -> list:
    """Atlas Cloud's image and video models, from its own model list; none when that list fails."""
    import httpx
    from row_bot.providers.atlascloud import atlascloud_media_model_info
    from row_bot.providers.media import IMAGE_PROVIDER_META

    try:
        resp = httpx.get(f"{IMAGE_PROVIDER_META['atlascloud']['base_url']}/models",
                         headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
        resp.raise_for_status()
        rows = resp.json().get("data")
    except Exception as exc:
        logger.warning("Failed to fetch Atlas Cloud image and video models: %s", exc)
        return []
    infos = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("display_console") is False:
            continue
        model_id = str(row.get("model") or "").strip()
        kind = str(row.get("type") or "").lower()
        if not model_id or kind not in {"image", "video"} or model_id in seen:
            continue
        seen.add(model_id)
        infos.append(atlascloud_media_model_info(model_id, kind, display_name=str(row.get("displayName") or model_id),
                                                 last_verified_at=verified_at))
    return infos


def _fetch_atlascloud_models(api_key: str) -> int:
    """Fetch models from the Atlas Cloud OpenAI-compatible ``/v1/models`` endpoint.

    Atlas Cloud exposes an OpenAI-compatible catalog, but phase 1 only admits
    LLM chat/vision rows. Cache entries are provider-qualified because Atlas
    IDs commonly use the same slash form as OpenRouter model IDs.
    """
    import httpx
    from row_bot.providers.atlascloud import (
        atlascloud_model_info_from_metadata,
        atlascloud_models_url,
        list_atlascloud_fallback_model_infos,
    )
    from row_bot.providers.capabilities import model_supports_surface
    from row_bot.providers.catalog import model_info_to_cache_entry

    existing_atlas_rows = _provider_cloud_cache_entries("atlascloud")

    source = "live"
    data: list[dict] = []
    try:
        resp = httpx.get(
            atlascloud_models_url(),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
        _raise_for_key_status(resp)
        raw_data = resp.json().get("data", [])
        if not isinstance(raw_data, list):
            logger.warning("Atlas Cloud model fetch returned malformed data payload")
            return 0
        data = [item for item in raw_data if isinstance(item, dict)]
    except Exception as exc:
        if existing_atlas_rows:
            logger.warning("Failed to fetch atlascloud models: %s; preserving previous Atlas cache", exc)
            return 0
        logger.warning("Failed to fetch atlascloud models: %s; using static fallback", exc)
        source = "fallback"

    verified_at = _utc_now_iso()
    model_infos = []
    if source == "live":
        seen: set[str] = set()
        for m in data:
            mid = str(m.get("id") or "").strip()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            ctx = m.get("context_length") or m.get("context_window") or _catalog_or_heuristic("atlascloud", mid)
            model_info = atlascloud_model_info_from_metadata(
                mid,
                m,
                display_name=str(m.get("name") or m.get("display_name") or m.get("displayName") or mid),
                context_window=ctx,
                source="atlascloud_live_catalog",
                source_confidence="live_atlascloud_model_list",
                last_verified_at=verified_at,
            )
            if not model_info or not model_supports_surface(model_info, "chat"):
                continue
            model_infos.append(model_info)
    if not model_infos:
        if source == "live" and data:
            if existing_atlas_rows:
                logger.warning("Atlas Cloud live catalog returned no usable chat models; preserving previous cache")
                return 0
            logger.warning("Atlas Cloud live catalog returned no usable chat models; using static fallback")
            model_infos = list_atlascloud_fallback_model_infos()
            source = "fallback"
        else:
            model_infos = list_atlascloud_fallback_model_infos()
            source = "fallback"
    if not model_infos:
        return 0

    if source == "live":
        model_infos.extend(_atlascloud_media_model_infos(api_key, verified_at, {info.model_id for info in model_infos}))

    if source == "fallback" and existing_atlas_rows:
        logger.warning("Atlas Cloud fallback skipped because previous Atlas cache exists")
        return 0

    entries: dict[str, dict] = {}
    for model_info in model_infos:
        entry = model_info_to_cache_entry(model_info)
        entry["source"] = "atlascloud_live_catalog" if source == "live" else "atlascloud_static_fallback"
        entries[model_info.selection_ref] = entry
    count = _replace_provider_cloud_cache_entries("atlascloud", entries)
    logger.info("Fetched %d atlascloud models", count)
    return count


def _fetch_minimax_models(api_key: str) -> int:
    """Populate MiniMax Anthropic-compatible models from the live provider catalog."""
    if not api_key:
        return 0
    import httpx
    from row_bot.providers.catalog import model_info_to_cache_entry

    fetched: list[dict] = []
    after_id: str | None = None
    verified_at = _utc_now_iso()
    try:
        while True:
            params: dict[str, str | int] = {"limit": 100}
            if after_id:
                params["after_id"] = after_id
            resp = httpx.get(
                f"{MINIMAX_ANTHROPIC_BASE_URL}/v1/models",
                headers={"x-api-key": api_key},
                params=params,
                timeout=15,
            )
            _raise_for_key_status(resp)
            body = resp.json()
            page = body.get("data")
            if not isinstance(page, list):
                logger.warning("MiniMax model fetch returned malformed data payload")
                return 0
            fetched.extend(item for item in page if isinstance(item, dict))
            if not body.get("has_more"):
                break
            after_id = str(body.get("last_id") or "")
            if not after_id:
                logger.warning("MiniMax model fetch indicated more pages without last_id")
                return 0
    except Exception as exc:
        logger.warning("Failed to fetch minimax models: %s", exc)
        return 0

    if not fetched:
        logger.warning("MiniMax model fetch returned no models; preserving previous cache")
        return 0

    model_infos = []
    seen: set[str] = set()
    for item in fetched:
        model_id = str(item.get("id") or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        display_name = str(item.get("display_name") or item.get("name") or model_id)
        model_infos.append(_minimax_model_info(
            model_id,
            item,
            display_name=display_name,
            source="minimax_live_catalog",
            source_confidence="live_minimax_model_list",
            last_verified_at=verified_at,
        ))

    if not model_infos:
        logger.warning("MiniMax model fetch contained no usable model ids; preserving previous cache")
        return 0
    model_infos.extend(_documented_media_model_infos("minimax", seen))

    entries = {
        model_info.model_id: model_info_to_cache_entry(model_info)
        for model_info in model_infos
    }
    count = _replace_provider_cloud_cache_entries("minimax", entries)
    logger.info("Fetched %d minimax models", count)
    return count


def _fetch_opencode_registry_payload() -> dict[str, object]:
    """Fetch OpenCode's public native routing metadata during explicit refresh."""
    import httpx

    from row_bot.providers.opencode import OPENCODE_MODELS_DEV_URL

    response = httpx.get(OPENCODE_MODELS_DEV_URL, timeout=15)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("models.dev returned a non-object registry payload.")
    return payload


def _opencode_registry_payload(
    explicit_payload: object = _OPENCODE_REGISTRY_UNSET,
) -> dict[str, object]:
    if explicit_payload is not _OPENCODE_REGISTRY_UNSET:
        if not isinstance(explicit_payload, dict):
            raise ValueError("OpenCode registry payload is unavailable or malformed.")
        return explicit_payload

    state = _opencode_registry_refresh_state.get()
    if state is None:
        return _fetch_opencode_registry_payload()
    cached = state.get("payload")
    if isinstance(cached, dict):
        return cached
    cached_error = state.get("error")
    if isinstance(cached_error, BaseException):
        raise RuntimeError("models.dev registry fetch failed earlier in this refresh.") from cached_error
    try:
        payload = _fetch_opencode_registry_payload()
    except Exception as exc:
        state["error"] = exc
        raise
    state["payload"] = payload
    return payload


def _fetch_opencode_models(
    provider_id: str,
    *,
    registry_payload: object = _OPENCODE_REGISTRY_UNSET,
) -> int:
    """Intersect one OpenCode gateway catalog with native routing metadata."""
    import httpx

    from row_bot.providers.auth_store import get_provider_secret
    from row_bot.providers.catalog import model_info_to_cache_entry
    from row_bot.providers.opencode import (
        is_free_opencode_model,
        list_opencode_model_infos,
        opencode_model_info,
        opencode_models_url,
        opencode_native_model_route,
        opencode_native_package,
        parse_opencode_registry_provider,
    )

    def _use_static_fallback() -> int:
        entries = {
            model_info.selection_ref: {
                **model_info_to_cache_entry(model_info),
                "source": "opencode_static_fallback",
            }
            for model_info in list_opencode_model_infos(provider_id)
        }
        return _replace_provider_cloud_cache_entries(provider_id, entries)

    existing_rows = _provider_cloud_cache_entries(provider_id)
    api_key = get_provider_secret(provider_id)
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        resp = httpx.get(opencode_models_url(provider_id), headers=headers, timeout=15)
        _raise_for_key_status(resp)
        payload = resp.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise ValueError("OpenCode gateway returned a malformed model catalog.")
    except Exception as exc:
        if existing_rows:
            logger.warning("Failed to fetch %s models: %s; preserving previous OpenCode cache", provider_id, exc)
            return 0
        logger.warning("Failed to fetch %s models: %s; using static OpenCode fallback", provider_id, exc)
        return _use_static_fallback()

    try:
        registry = parse_opencode_registry_provider(
            _opencode_registry_payload(registry_payload),
            provider_id,
        )
    except Exception as exc:
        if existing_rows:
            logger.warning(
                "Failed to resolve %s native model metadata: %s; preserving previous OpenCode cache",
                provider_id,
                exc,
            )
            return 0
        logger.warning(
            "Failed to resolve %s native model metadata: %s; using static OpenCode fallback",
            provider_id,
            exc,
        )
        return _use_static_fallback()

    entries: dict[str, dict] = {}
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        if is_free_opencode_model(model_id, registry.models.get(model_id)):
            continue
        route = opencode_native_model_route(provider_id, item, registry)
        if route is None:
            package = opencode_native_package(registry, model_id) or "<missing>"
            safe_package = package[:120].replace("\r", "").replace("\n", "")
            safe_model_id = model_id[:200].replace("\r", "").replace("\n", "")
            logger.warning(
                "Skipping OpenCode model %s/%s with unsupported native protocol %s",
                provider_id,
                safe_model_id,
                safe_package,
            )
            continue
        model_info = opencode_model_info(route)
        entry = model_info_to_cache_entry(model_info)
        entry["source"] = "opencode_live_catalog"
        entries[model_info.selection_ref] = entry
    count = _replace_provider_cloud_cache_entries(provider_id, entries, allow_empty=True)
    logger.info("Fetched %d %s models", count, provider_id)
    return count


def _fetch_codex_models() -> int:
    """Populate ChatGPT/Codex models from Row-Bot-owned OAuth discovery."""
    from row_bot.providers.catalog import model_info_to_cache_entry
    from row_bot.providers.codex import list_codex_model_infos

    try:
        infos = list_codex_model_infos(force_refresh=True)
    except Exception as exc:
        logger.warning("Failed to fetch codex models: %s", exc)
        return 0
    if not infos:
        return 0
    # Its list names chat models only; the plan also makes images (codex_media).
    infos = [*infos, *_documented_media_model_infos("codex", {info.model_id for info in infos})]
    entries = {
        model_info.selection_ref: model_info_to_cache_entry(model_info)
        for model_info in infos
    }
    count = _replace_provider_cloud_cache_entries("codex", entries)
    logger.info("Fetched %d codex models", count)
    return count


def _fetch_chatgpt_siwc_models() -> int:
    """The official ChatGPT route's models: the account's own list (``GET /v1/models``), chat only (C1)."""
    from row_bot.providers.catalog import model_info_to_cache_entry
    from row_bot.providers.chatgpt_siwc import list_chatgpt_siwc_model_infos

    try:
        infos = list_chatgpt_siwc_model_infos(force_refresh=True)
    except Exception as exc:
        logger.warning("Failed to fetch the official ChatGPT route's models: %s", exc)
        return 0
    if not infos:
        return 0
    entries = {info.selection_ref: model_info_to_cache_entry(info) for info in infos}
    count = _replace_provider_cloud_cache_entries("chatgpt_siwc", entries)
    logger.info("Fetched %d chatgpt_siwc models", count)
    return count


def _fetch_claude_subscription_models() -> int:
    """Populate the Claude plan's models from Claude Code's own model list."""
    from row_bot.providers.catalog import model_info_to_cache_entry
    from row_bot.providers.claude_subscription import list_claude_subscription_model_infos

    try:
        infos = list_claude_subscription_model_infos(force_refresh=True)
    except Exception as exc:
        logger.warning("Failed to fetch claude_subscription models: %s", exc)
        return 0
    if not infos:
        return 0
    entries = {
        model_info.selection_ref: model_info_to_cache_entry(model_info)
        for model_info in infos
    }
    count = _replace_provider_cloud_cache_entries("claude_subscription", entries)
    logger.info("Fetched %d claude_subscription models", count)
    return count


def _fetch_xai_oauth_models() -> int:
    """Populate xAI OAuth models from Row-Bot-owned OAuth catalog."""
    from row_bot.providers.catalog import model_info_to_cache_entry
    from row_bot.providers.xai_oauth import (
        list_xai_oauth_model_infos,
        run_xai_oauth_vision_probe,
        xai_oauth_vision_probe_needed,
    )

    try:
        infos = list_xai_oauth_model_infos(force_refresh=True)
    except Exception as exc:
        logger.warning("Failed to fetch xai_oauth models: %s", exc)
        return 0
    if not infos:
        return 0
    try:
        if xai_oauth_vision_probe_needed():
            logger.info("Running xai_oauth vision probe during model refresh")
            probe = run_xai_oauth_vision_probe()
            confirmed = probe.get("confirmed_model_ids") if isinstance(probe, dict) else []
            failed = probe.get("failed_model_ids") if isinstance(probe, dict) else []
            logger.info(
                "Completed xai_oauth vision probe during model refresh: confirmed=%d failed=%d",
                len(confirmed) if isinstance(confirmed, list) else 0,
                len(failed) if isinstance(failed, list) else 0,
            )
            infos = list_xai_oauth_model_infos()
    except Exception as exc:
        logger.warning("Failed to probe xai_oauth vision during model refresh: %s", exc)
    entries = {
        model_info.selection_ref: model_info_to_cache_entry(model_info)
        for model_info in infos
    }
    count = _replace_provider_cloud_cache_entries("xai_oauth", entries)
    logger.info("Fetched %d xai_oauth models", count)
    return count


def refresh_cloud_provider_models(provider_id: str) -> ProviderCatalogRefreshResult:
    """Refresh one provider while retaining its last-known-good catalog."""
    from row_bot.providers import capability_catalog

    provider = str(provider_id or "").strip()
    before_stamp = _provider_catalog_cache_stamp(provider)
    # What models.dev says fills gaps in lists that only name their models (at most hourly).
    if not _models_dev_asked.get():
        capability_catalog.refresh()
    refused: list[int] = []
    refusals = _key_refused.set(refused)
    try:
        update_count = _fetch_cloud_models(provider)
    except Exception as exc:
        logger.warning("Failed to refresh %s model catalog: %s", provider, exc)
        update_count = 0
    finally:
        _key_refused.reset(refusals)
    refused_key = ""
    if refused:
        from row_bot.providers.auth_store import provider_secret_status

        # Which key: Settings says so only while that key is still the one saved (T10).
        refused_key = str(provider_secret_status(provider, "api_key").get("fingerprint") or "")
        logger.warning("%s refused its API key (HTTP %d) for its model list", provider, refused[-1])
    after_entries = _provider_cloud_cache_entries(provider)
    after_stamp = _provider_catalog_cache_stamp(provider)

    sources = {
        str(info.get("source") or "")
        for info in after_entries.values()
        if isinstance(info, dict)
    }
    uses_fallback = bool(sources) and all("fallback" in source for source in sources)
    subscription_cache_reused = (
        provider in _SUBSCRIPTION_CATALOG_PROVIDER_IDS
        and bool(before_stamp)
        and before_stamp == after_stamp
        and bool(after_entries)
    )
    if uses_fallback:
        status = "fallback"
        source = "static_fallback"
    elif update_count > 0 and not subscription_cache_reused:
        status = "live"
        source = "provider_catalog"
    elif after_entries:
        status = "cached"
        source = "last_known_good"
    else:
        status = "empty"
        source = ""

    effective_count = len(after_entries)
    preserved_count = effective_count if status == "cached" else 0
    live_count = update_count if status == "live" else 0
    message = ""
    if status == "cached":
        message = f"No live catalog update; kept {effective_count} cached model(s)."
    elif status == "fallback":
        message = f"Using {effective_count} documented fallback model(s)."
    elif status == "empty":
        message = "No usable models were discovered."

    return ProviderCatalogRefreshResult(
        provider_id=provider,
        status=status,
        effective_count=effective_count,
        update_count=update_count,
        live_count=live_count,
        preserved_count=preserved_count,
        source=source,
        message=message,
        refused_key=refused_key,
    )


def refresh_cloud_models_detailed() -> dict[str, ProviderCatalogRefreshResult]:
    """Refresh every registered remote catalog and return provider outcomes.

    Also refreshes the context catalog (keyless) for accurate context sizes.
    If the current default model is temporarily absent from the refreshed
    cache, keep the user's saved choice instead of rewriting it to a local
    fallback.
    """
    from row_bot.providers import capability_catalog

    global _current_model, _llm_instance
    # Remember the current model so a refresh gap cannot rewrite its default.
    _prev_model = _current_model
    _was_cloud = is_cloud_model(_prev_model)

    # Fetch context catalog first so OpenAI models get accurate sizes
    fetch_context_catalog()
    # Once for all providers, also when it fails: without a connection, asking for each took over a minute.
    capability_catalog.refresh()
    asked_token = _models_dev_asked.set(True)
    registry_token = _opencode_registry_refresh_state.set({})
    try:
        results = {
            provider_id: refresh_cloud_provider_models(provider_id)
            for provider_id in REFRESHABLE_CLOUD_PROVIDER_IDS
        }
    finally:
        _opencode_registry_refresh_state.reset(registry_token)
        _models_dev_asked.reset(asked_token)
    _save_cloud_cache()

    # Do not rewrite the user's default just because a provider refresh missed
    # it. Keyring migrations, offline starts, and provider list gaps can all be
    # temporary, and clobbering model_settings.json makes new threads surprise
    # the user with the first local Ollama model.
    if _was_cloud and not _cloud_model_available_after_refresh(_prev_model):
        logger.warning(
            "Default cloud model '%s' was not returned by refresh; preserving saved default.",
            _prev_model,
        )
        _llm_instance = None  # lazy-recreate on next get_llm()

    return results


def _cloud_model_available_after_refresh(model_name: str) -> bool:
    """Return whether a saved cloud default is known after provider refresh.

    Direct API providers store bare runtime IDs in ``_cloud_model_cache`` while
    newer selectors may save provider-qualified refs such as
    ``model:codex:gpt-5.6-sol``. Subscription providers also keep their own
    provider catalog cache, so check that cache before warning about a missing
    default when the shared refresh cache is unavailable.
    """
    runtime_model = _runtime_model_name(model_name)
    if model_name in _cloud_model_cache or runtime_model in _cloud_model_cache:
        return True

    parsed = _parse_provider_model_ref(model_name)
    if not parsed:
        return False
    provider_id, parsed_model = parsed
    if _provider_qualified_cloud_cache_key(provider_id, parsed_model) in _cloud_model_cache:
        return True
    if parsed_model in _cloud_model_cache:
        info = _cloud_model_cache.get(parsed_model, {})
        return not provider_id or info.get("provider") == provider_id
    if provider_id == "codex":
        try:
            from row_bot.providers.codex import list_codex_model_infos_for_status

            return any(
                model_info.model_id == parsed_model
                for model_info in list_codex_model_infos_for_status()
            )
        except Exception:
            logger.debug("Could not validate Codex default model after refresh", exc_info=True)
    if provider_id == "claude_subscription":
        try:
            from row_bot.providers.claude_subscription import claude_plan_model_info

            return claude_plan_model_info(parsed_model) is not None
        except Exception:
            logger.debug("Could not validate the Claude plan default model after refresh", exc_info=True)
    if provider_id == "xai_oauth":
        try:
            from row_bot.providers.xai_oauth import list_xai_oauth_model_infos_for_status

            return any(
                model_info.model_id == parsed_model
                for model_info in list_xai_oauth_model_infos_for_status()
            )
        except Exception:
            logger.debug("Could not validate xAI OAuth default model after refresh", exc_info=True)
    if provider_id == "chatgpt_siwc":
        return any(model_info.model_id == parsed_model for model_info in _chatgpt_siwc_status_infos())
    return False


def is_tool_compatible(model_name: str) -> bool:
    """Check whether a model is in the known tool-compatible set.

    All cloud models (fetched dynamically) support tool calling."""
    if is_cloud_model(model_name):
        info = _cloud_model_cache.get(model_name, {})
        snapshot = info.get("capabilities_snapshot") if isinstance(info, dict) else {}
        if isinstance(snapshot, dict) and snapshot:
            return snapshot.get("tool_calling") is not False
        return True
    try:
        from row_bot.providers.capability_resolution import cached_ollama_capability_snapshot
        from row_bot.providers.ollama import is_ollama_tool_capable

        snapshot = cached_ollama_capability_snapshot(model_name)
        if isinstance(snapshot.get("tool_calling"), bool):
            return snapshot["tool_calling"]  # what Ollama reported, cached by the catalog (F12)
        return is_ollama_tool_capable(model_name)
    except Exception:
        pass
    family = model_name.split(":")[0]
    return family in _TOOL_COMPATIBLE_FAMILIES


def check_tool_support(model_name: str) -> bool:
    """Send a minimal tool-call request to verify the model supports tools.

    Returns True if the model accepts tools, False if it rejects them (400).
    """
    client = _ollama_client()
    if not client:
        return False
    try:
        client.chat(
            model=model_name,
            messages=[{"role": "user", "content": "hi"}],
            tools=[{
                "type": "function",
                "function": {
                    "name": "_ping",
                    "description": "test",
                    "parameters": {"type": "object", "properties": {}},
                },
            }],
        )
        return True
    except Exception as exc:
        if "does not support tools" in str(exc) or "400" in str(exc):
            return False
        logger.debug("Tool support check for %s failed: %s", model_name, exc)
        return True  # Network or other error — don't block
