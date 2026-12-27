from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import re
from typing import Any, Mapping


def gpt_generation(model_id: str) -> int:
    """An OpenAI GPT model's major version ("openai/gpt-6.1-sol" is 6, "gpt-4o" 4); 0 for any other model."""
    found = re.match(r"gpt-(\d+)", str(model_id or "").split("/")[-1].strip().lower())
    return int(found.group(1)) if found else 0


class AuthMethod(StrEnum):
    NONE = "none"
    API_KEY = "api_key"
    OAUTH_DEVICE = "oauth_device"
    OAUTH_PKCE = "oauth_pkce"
    EXTERNAL_CLI = "external_cli"
    CUSTOM = "custom"


class TransportMode(StrEnum):
    OPENAI_CHAT = "openai_chat"
    OPENAI_RESPONSES = "openai_responses"
    OLLAMA_CHAT = "ollama_chat"
    OLLAMA_CLOUD_CHAT = "ollama_cloud_chat"
    ANTHROPIC_MESSAGES = "anthropic_messages"
    GOOGLE_GENAI = "google_genai"
    GOOGLE_CLOUDCODE = "google_cloudcode"
    COPILOT = "copilot"
    EXTERNAL_PROCESS = "external_process"


class ProviderHealth(StrEnum):
    UNKNOWN = "unknown"
    CONNECTED = "connected"
    MISSING_AUTH = "missing_auth"
    DISABLED = "disabled"
    ERROR = "error"


class ModelModality(StrEnum):
    TEXT = "text"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"


class ModelTask(StrEnum):
    CHAT = "chat"
    RESPONSES = "responses"
    IMAGE_GENERATION = "image_generation"
    IMAGE_EDIT = "image_edit"
    VIDEO_GENERATION = "video_generation"
    EMBEDDING = "embedding"
    TRANSCRIPTION = "transcription"
    TTS = "tts"
    MODERATION = "moderation"
    REALTIME = "realtime"
    COMPUTER_USE = "computer_use"


@dataclass(frozen=True)
class ProviderDefinition:
    id: str
    display_name: str
    auth_methods: tuple[AuthMethod, ...]
    default_transport: TransportMode
    base_url: str = ""
    risk_label: str = "api_key"
    supports_catalog: bool = True
    experimental: bool = False
    icon: str = ""


@dataclass
class ProviderConnection:
    provider_id: str
    auth_method: AuthMethod = AuthMethod.NONE
    health: ProviderHealth = ProviderHealth.UNKNOWN
    configured: bool = False
    source: str = ""
    fingerprint: str = ""
    scopes: list[str] = field(default_factory=list)
    expires_at: str = ""
    external_reference_label: str = ""
    last_error: str = ""
    updated_at: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "auth_method": self.auth_method.value,
            "health": self.health.value,
            "configured": self.configured,
            "source": self.source,
            "fingerprint": self.fingerprint,
            "scopes": list(self.scopes),
            "expires_at": self.expires_at,
            "external_reference_label": self.external_reference_label,
            "last_error": self.last_error,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class ModelInfo:
    provider_id: str
    model_id: str
    display_name: str
    context_window: int
    transport: TransportMode
    capabilities: frozenset[str] = frozenset()
    input_modalities: frozenset[str] = frozenset((ModelModality.TEXT.value,))
    output_modalities: frozenset[str] = frozenset((ModelModality.TEXT.value,))
    tasks: frozenset[str] = frozenset((ModelTask.CHAT.value,))
    tool_calling: bool | None = None
    streaming: bool | None = None
    endpoint_compatibility: frozenset[TransportMode] = frozenset()
    billing_label: str = ""
    source_confidence: str = "inferred"
    last_verified_at: str = ""
    risk_label: str = "api_key"
    source: str = "catalog"
    reasoning: Mapping[str, Any] | None = None
    generation_parameters: Mapping[str, Any] | None = None
    # The server said whether the model reads images; without it, text only is a guess.
    image_input_stated: bool = False

    def __post_init__(self) -> None:
        try:
            context_window = int(self.context_window or 0)
        except (TypeError, ValueError):
            context_window = 0
        object.__setattr__(self, "context_window", context_window)

    @property
    def selection_ref(self) -> str:
        return f"model:{self.provider_id}:{self.model_id}"

    def capability_snapshot(self) -> dict[str, Any]:
        return {
            "capabilities": sorted(self.capabilities),
            "input_modalities": sorted(self.input_modalities),
            "output_modalities": sorted(self.output_modalities),
            "tasks": sorted(self.tasks),
            "tool_calling": self.tool_calling,
            "streaming": self.streaming,
            "endpoint_compatibility": [mode.value for mode in self.endpoint_compatibility],
            "transport": self.transport.value,
            "billing_label": self.billing_label,
            "source_confidence": self.source_confidence,
            "last_verified_at": self.last_verified_at,
            "reasoning": dict(self.reasoning) if isinstance(self.reasoning, Mapping) else None,
            "generation_parameters": (
                dict(self.generation_parameters)
                if isinstance(self.generation_parameters, Mapping)
                else None
            ),
        }
