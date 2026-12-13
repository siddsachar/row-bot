"""Static metadata for rendering core channels before adapters are loaded.

The real adapters remain the lifecycle and mutation owners.  This catalog is
only a value-free description of the five bundled Settings panels so a local
client can render saved credential state without importing optional SDKs or
starting a channel.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from row_bot.channels.base import ChannelCapabilities, ConfigField


@dataclass(frozen=True)
class PassiveCoreChannel:
    name: str
    display_name: str
    config_fields: tuple[ConfigField, ...]
    capabilities: ChannelCapabilities
    required_fields: tuple[str, ...]
    packaged_configuration: Path | None = None
    passive_only: bool = True

    def is_configured(self) -> None:
        """The redacted control owner derives this from field statuses."""

        return None

    def is_running(self) -> bool:
        """An unloaded adapter is stopped in the current application process."""

        return False


def _secret(
    key: str,
    label: str,
    env_key: str,
    help_text: str,
    *,
    password: bool = True,
) -> ConfigField:
    return ConfigField(
        key=key,
        label=label,
        field_type="password" if password else "text",
        storage="env",
        env_key=env_key,
        help_text=help_text,
    )


def passive_core_channels() -> list[PassiveCoreChannel]:
    """Return the bundled channel descriptions in navigation order."""

    from row_bot.runtime_paths import PACKAGE_DIR

    return [
        PassiveCoreChannel(
            "telegram",
            "Telegram",
            (
                _secret(
                    "bot_token",
                    "Bot token",
                    "TELEGRAM_BOT_TOKEN",
                    "Bot token from @BotFather",
                ),
                _secret(
                    "user_id",
                    "Your Telegram user ID",
                    "TELEGRAM_USER_ID",
                    "The number @userinfobot gives you. Only this account can talk to Row-Bot.",
                    password=False,
                ),
            ),
            ChannelCapabilities(
                photo_in=True,
                voice_in=True,
                document_in=True,
                photo_out=True,
                document_out=True,
                buttons=True,
                streaming=True,
                typing=True,
                reactions=True,
            ),
            ("bot_token", "user_id"),
        ),
        PassiveCoreChannel(
            "slack",
            "Slack",
            (
                _secret(
                    "bot_token",
                    "Bot token (starts xoxb-)",
                    "SLACK_BOT_TOKEN",
                    "From your Slack app's OAuth & Permissions page.",
                ),
                _secret(
                    "app_token",
                    "App token (starts xapp-)",
                    "SLACK_APP_TOKEN",
                    "From your Slack app's Basic Information page, with Socket Mode on.",
                ),
                _secret(
                    "user_id",
                    "Your Slack user ID (optional)",
                    "SLACK_USER_ID",
                    "Lets Row-Bot recognise you straight away. Or pair by sending the bot a direct message.",
                    password=False,
                ),
            ),
            ChannelCapabilities(
                photo_in=True,
                voice_in=True,
                document_in=True,
                photo_out=True,
                document_out=True,
                buttons=True,
                streaming=True,
                reactions=True,
                slash_commands=True,
            ),
            ("bot_token", "app_token"),
        ),
        PassiveCoreChannel(
            "sms",
            "SMS",
            (
                _secret(
                    "account_sid",
                    "Account SID",
                    "TWILIO_ACCOUNT_SID",
                    "From your Twilio console.",
                ),
                _secret(
                    "auth_token",
                    "Auth token",
                    "TWILIO_AUTH_TOKEN",
                    "From your Twilio console.",
                ),
                _secret(
                    "phone_number",
                    "Twilio phone number",
                    "TWILIO_PHONE_NUMBER",
                    "With the country code, like +14155550123.",
                    password=False,
                ),
                _secret(
                    "user_phone",
                    "Your phone number",
                    "SMS_USER_PHONE",
                    "With the country code. Only this number can talk to Row-Bot.",
                    password=False,
                ),
            ),
            ChannelCapabilities(slash_commands=True),
            ("account_sid", "auth_token", "phone_number"),
        ),
        PassiveCoreChannel(
            "discord",
            "Discord",
            (
                _secret(
                    "bot_token",
                    "Bot token",
                    "DISCORD_BOT_TOKEN",
                    "From the Discord Developer Portal, under Bot.",
                ),
                _secret(
                    "user_id",
                    "Your Discord user ID (optional)",
                    "DISCORD_USER_ID",
                    "Lets Row-Bot recognise you straight away. Or pair by sending the bot a direct message.",
                    password=False,
                ),
            ),
            ChannelCapabilities(
                photo_in=True,
                voice_in=True,
                document_in=True,
                photo_out=True,
                document_out=True,
                buttons=True,
                streaming=True,
                typing=True,
                reactions=True,
                slash_commands=True,
            ),
            ("bot_token",),
        ),
        PassiveCoreChannel(
            "whatsapp",
            "WhatsApp",
            (
                _secret(
                    "user_phone",
                    "Your phone number (optional)",
                    "WHATSAPP_USER_PHONE",
                    "With the country code, so Row-Bot recognises you. Or pair by sending a message first.",
                    password=False,
                ),
            ),
            ChannelCapabilities(
                photo_in=True,
                voice_in=True,
                document_in=True,
                photo_out=True,
                document_out=True,
                streaming=True,
                typing=True,
                reactions=True,
                slash_commands=True,
            ),
            (),
            PACKAGE_DIR / "channels" / "whatsapp_bridge" / "bridge.js",
        ),
    ]


def core_channel_secret_names() -> frozenset[str]:
    return frozenset(
        field.env_key
        for channel in passive_core_channels()
        for field in channel.config_fields
        if field.env_key
    )


__all__ = [
    "PassiveCoreChannel",
    "core_channel_secret_names",
    "passive_core_channels",
]
