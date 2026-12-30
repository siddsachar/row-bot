"""
Row-Bot – Channel Base Class
============================
Abstract base for all messaging-channel adapters.

Every channel (Telegram, Slack, Discord, …) subclasses ``Channel`` and
declares its ``capabilities`` and ``config_fields``.  The registry and
settings UI read those declarations to auto-generate tooling, UI, and
task-delivery routing.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class ChannelStartRefused(RuntimeError):
    """The service refused to start the channel, for a reason the person can fix; its message says how."""


class ChannelSecretRejected(ValueError):
    """A secret the person is saving that can't work; the message says why, in words."""


@dataclass(frozen=True)
class CheckedSecret:
    """What a secret being saved reaches, and the values it offers another of the channel's fields to pick from
    instead of typing (SMS1: the Twilio account's numbers, for the phone number), by that field's key."""

    reaches: str
    choices: dict[str, tuple[str, ...]] = field(default_factory=dict)


# ── Capability flags ─────────────────────────────────────────────────

@dataclass
class ChannelCapabilities:
    """Feature flags describing what a channel adapter supports.

    Each flag is queried by the tool factory (outbound) and the media
    pipeline (inbound) to decide which features to wire up.
    """
    photo_in:       bool = False    # receive photos from user
    voice_in:       bool = False    # receive voice notes from user
    document_in:    bool = False    # receive files from user
    photo_out:      bool = False    # send photos to user
    document_out:   bool = False    # send files to user
    buttons:        bool = False    # interactive approval buttons
    streaming:      bool = False    # edit message as tokens arrive
    typing:         bool = False    # typing / "processing" indicator
    reactions:      bool = False    # emoji reactions for status
    slash_commands:  bool = False    # native slash / bot commands


# ── Config-field descriptor ──────────────────────────────────────────

@dataclass
class ConfigField:
    """Describes one user-configurable field rendered by the settings UI.

    Parameters
    ----------
    key : str
        Internal key (``"bot_token"``).
    label : str
        Human-readable label (``"Bot Token"``).
    field_type : str
        Widget type: ``"text"`` | ``"password"`` | ``"number"`` | ``"slider"`` |
        ``"toggle"`` (an on/off switch saved in ``channels_config.json``; its
        *default* is its value until the person changes it).
    storage : str
        Where the value lives: ``"env"`` → ``api_keys`` env vars,
        ``"config"`` → ``channels_config.json``.
    env_key : str | None
        Environment variable name when *storage* is ``"env"``.
    default : Any
        Default value used when nothing has been persisted yet.
    help_text : str
        Tooltip / description shown next to the field.
    slider_min : int
        Minimum for ``"slider"`` type.
    slider_max : int
        Maximum for ``"slider"`` type.
    slider_step : int
        Step for ``"slider"`` type.
    """
    key:         str
    label:       str
    field_type:  str            = "text"
    storage:     str            = "env"
    env_key:     str | None     = None
    default:     Any            = ""
    help_text:   str            = ""
    slider_min:  int            = 0
    slider_max:  int            = 100
    slider_step: int            = 1


import time as _time

# ── Channel activity tracker ─────────────────────────────────────────
# Lightweight session-level tracker — records the last time a channel
# received an inbound message.  Read by the sidebar channel monitor.

_channel_activity: dict[str, float] = {}   # channel_name → epoch timestamp


def record_activity(channel_name: str) -> None:
    """Record an inbound message event on *channel_name* (call from handlers)."""
    _channel_activity[channel_name] = _time.time()


def get_last_activity(channel_name: str) -> float | None:
    """Return epoch timestamp of last inbound message, or ``None``."""
    return _channel_activity.get(channel_name)


# ── Channel ABC ──────────────────────────────────────────────────────

class Channel(ABC):
    """Abstract base class for a Row-Bot messaging-channel adapter.

    Subclasses **must** implement the abstract methods/properties.
    Optional outbound helpers (``send_photo``, ``send_document``, …) have
    default ``NotImplementedError`` stubs — override only those that
    the channel actually supports.
    """

    # ── Identity (must override) ─────────────────────────────────────

    @property
    @abstractmethod
    def name(self) -> str:
        """Internal unique identifier, e.g. ``"telegram"``."""
        ...

    @property
    @abstractmethod
    def display_name(self) -> str:
        """Human-readable label, e.g. ``"Telegram"``."""
        ...

    @property
    def icon(self) -> str:
        """Material-icon name used in the settings tab, e.g. ``"send"``."""
        return "chat"

    @property
    def setup_guide(self) -> str:
        """Markdown string rendered as a collapsible setup guide in settings."""
        return ""

    # ── Capabilities & config ────────────────────────────────────────

    @property
    def capabilities(self) -> ChannelCapabilities:
        """Return a ``ChannelCapabilities`` instance."""
        return ChannelCapabilities()

    @property
    def config_fields(self) -> list[ConfigField]:
        """Ordered list of user-configurable fields for settings UI."""
        return []

    # ── Webhook / tunnel support ─────────────────────────────────────

    @property
    def webhook_port(self) -> int | None:
        """Port for the inbound webhook server, or ``None`` if no webhook
        is needed (e.g. polling-based channels)."""
        return None

    @property
    def needs_tunnel(self) -> bool:
        """``True`` when this channel benefits from a public tunnel URL."""
        return self.webhook_port is not None

    def public_address(self) -> str | None:
        """The public https address a service calls this channel at, while
        it has one (SMS's Twilio webhook). Shown as "Reachable at …"."""
        return None

    def link_status(self) -> dict | None:
        """For a channel linked by scanning a code (WhatsApp): ``{"state":
        "starting" | "scan" | "linked", "code": str | None}`` while it runs.
        A channel that can link again also defines ``async reset_link()``."""
        return None

    # ── Lifecycle ────────────────────────────────────────────────────

    @abstractmethod
    async def start(self) -> bool:
        """Start the channel adapter.  Return ``True`` on success."""
        ...

    @abstractmethod
    async def stop(self) -> None:
        """Stop the channel adapter gracefully."""
        ...

    @abstractmethod
    def is_configured(self) -> bool:
        """Return ``True`` if all required credentials/config are present."""
        ...

    @abstractmethod
    def is_running(self) -> bool:
        """Return ``True`` if the adapter is actively listening."""
        ...

    def is_set_up(self) -> bool:
        """Set up to deliver to: configured, and for a channel that links a device, linked (B345)."""
        return self.is_configured() is True

    def check_secret(self, key: str, value: str) -> str | CheckedSecret | None:
        """Check a secret the person is saving, on Save only: a short line naming what it reaches
        ("@row_bot in Acme"), or a ``CheckedSecret`` that also offers values to pick from, or None when there is
        nothing to check. Raises ``ChannelSecretRejected`` when it can't work; any other failure (the service
        unreachable, say) leaves it unchecked, and it is saved."""
        return None

    def setup_link(self, key: str, value: str) -> str | None:
        """A link the person opens next, built from a secret being saved without any network call (Discord's
        invite), or None. It is kept with the secret and forgotten with it."""
        return None

    # ── Outbound messaging ───────────────────────────────────────────

    @abstractmethod
    def send_message(self, target: str | int, text: str) -> None:
        """Send a text message.  Required for every channel."""
        ...

    def send_photo(self, target: str | int, file_path: str,
                   caption: str | None = None) -> None:
        """Send a photo.  Override if ``capabilities.photo_out`` is True."""
        raise NotImplementedError(f"{self.name} does not support send_photo")

    def send_document(self, target: str | int, file_path: str,
                      caption: str | None = None) -> None:
        """Send a document/file.  Override if ``capabilities.document_out``."""
        raise NotImplementedError(f"{self.name} does not support send_document")

    def send_approval_request(self, target: str | int,
                              interrupt_data: Any,
                              config: dict) -> str | None:
        """Send an approval prompt (buttons / interactive element).

        Returns a message reference (e.g. message_id) that can be used
        later with :meth:`update_approval_message` to mark it resolved.
        Returns ``None`` if no reference is available.
        """
        raise NotImplementedError(f"{self.name} does not support approval buttons")

    def update_approval_message(self, message_ref: str,
                                status: str,
                                source: str = "") -> None:
        """Update a previously-sent approval message to show resolution.

        *status* is ``"approved"`` or ``"denied"``.
        *source* is the name of the channel/UI that performed the action.
        Override to edit the original message and remove interactive buttons.
        """
        pass  # default: no-op (channel may not support editing)

    # ── Default target ───────────────────────────────────────────────

    def get_default_target(self) -> str | int:
        """Return the default delivery target for this channel.

        Channels like Telegram always send to the configured user ID.
        Override to provide a channel-specific default (e.g., env-based
        user ID lookup).  The tool factory calls this so the LLM does
        not need to supply a target explicitly.

        Raises ``RuntimeError`` if no sensible default exists.
        """
        raise RuntimeError(
            f"Channel '{self.name}' has no default target. "
            "Override get_default_target() or pass target explicitly."
        )

    # ── Thread management ────────────────────────────────────────────

    def make_thread_id(self, external_id: str) -> str:
        """Derive a Row-Bot thread-id from a platform-specific ID.

        Default: ``f"{self.name}_{external_id}"``.
        """
        return f"{self.name}_{external_id}"

    # ── Extension hooks ──────────────────────────────────────────────

    def extra_tools(self) -> list:
        """Return additional LangChain tools beyond the auto-generated ones.

        Override to add channel-specific tools (e.g. thread replies).
        """
        return []

