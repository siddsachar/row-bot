"""Reviewed local mutations for the passive Settings snapshot.

Only explicitly allowlisted saved fields are handled here.  Live probes,
authentication, installs, runtime lifecycle actions, OS integrations, and
destructive subsystem actions without a Settings owner remain outside this
module.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any
from uuid import UUID

from row_bot import file_replace, google_mcp, learning
from row_bot.data_paths import get_row_bot_data_dir, in_program_folder
from row_bot.voice import cloud_speech
from row_bot.runtime import admissions

from . import settings_downloads
from .settings_snapshot import read_settings_snapshot, same_revision

_PAGES = {
    "voice",
    "system",
    "tracker",
    "knowledge",
    "documents",
    "tools",
    "accounts",
    "utilities",
    "preferences",
    "learning",
}
# The search model serves memories and documents, so it is set in Settings › Models (A1). Its fields keep
# their Documents names and files, and either page may send them: an older client still sends "documents".
_SEARCH_MODEL_FIELDS = {
    "embedding.provider",
    "embedding.local_model",
    "embedding.cloud_model",
    "embedding.dimension",
    "embedding.auto_unload",
    "vectors.rebuild",
    "memory_index.rebuild",
    "local_model.retry",
    "local_model.download",
    "local_model.repair",
}
_TOOL_IDS = {
    "web_search",
    "duckduckgo",
    "youcom_search",
    "searchapi_search",
    "wolfram_alpha",
    "arxiv",
    "wikipedia",
    "youtube",
}
_UTILITY_IDS = {
    "task",
    "timer",
    "url_reader",
    "calculator",
    "weather",
    "chart",
    "system_info",
    "conversation_search",
    "custom_tool_builder",
    "developer",
}
_SECRET_FIELDS = {
    ("voice", "openai_realtime_credential"): "OPENAI_API_KEY",
    ("system", "tunnel.credential"): "NGROK_AUTHTOKEN",
    ("system", "computer_use.system_binary_verify"): "CUA_SYSTEM_BINARY_PATH",
    ("tools", "web_search.credential"): "TAVILY_API_KEY",
    ("tools", "wolfram_alpha.credential"): "WOLFRAM_ALPHA_APPID",
    ("tools", "youcom_search.credential"): "YDC_API_KEY",
    ("tools", "searchapi_search.credential"): "SEARCHAPI_API_KEY",
    ("accounts", "github.credential"): "GITHUB_TOKEN",
    ("accounts", "x.client_id"): "X_CLIENT_ID",
    ("accounts", "x.client_secret"): "X_CLIENT_SECRET",
    # Cloud speech keys that have no provider in Providers (Deepgram, AssemblyAI, ElevenLabs, Cartesia).
    **{("voice", field): name for field, name in cloud_speech.KEY_FIELDS.items()},
}
_ENUMS = {
    ("voice", "runtime.talk_provider"): {"local", *cloud_speech.LISTEN_IDS},
    ("voice", "runtime.dictation_provider"): {"local"},
    ("voice", "runtime.turn_eagerness"): {"relaxed", "normal", "eager"},
    ("voice", "runtime.speech_output_provider"): {"local", *cloud_speech.SPEAK_IDS},
    # A cloud voice's presets; ElevenLabs' described voice is checked against the saved one below.
    **{("voice", f"runtime.{option.voice_field}"): {voice for voice, _ in option.voices}
       for option in cloud_speech.SPEAK_OPTIONS if option.voices and option.describe != "design"},
    ("voice", "runtime.realtime_voice"): {
        "alloy",
        "ash",
        "ballad",
        "coral",
        "echo",
        "sage",
        "shimmer",
        "verse",
        "marin",
        "cedar",
    },
    ("voice", "local.whisper_model"): {"tiny", "base", "small", "medium"},
    ("voice", "tts.voice"): {
        "af_heart",
        "af_bella",
        "af_nicole",
        "af_sarah",
        "af_nova",
        "am_michael",
        "am_fenrir",
        "am_puck",
        "bf_emma",
        "bm_george",
    },
    ("system", "tunnel.provider"): {"ngrok"},
    ("system", "remote_access.listen_mode"): {"local_only", "local_network"},
    ("system", "logging.level"): {"DEBUG", "INFO", "WARNING", "ERROR"},
    ("documents", "embedding.provider"): {"local", "cloud"},
    ("documents", "embedding.local_model"): {
        "qwen3-0.6b",
        "nomic-v1.5",
        "mxbai-large-v1",
    },
    ("documents", "embedding.cloud_model"): {
        "openai:text-embedding-3-small",
        "openai:text-embedding-3-large",
        "google:gemini-embedding-001",
    },
    ("tools", "external_loading_mode"): {"auto", "eager"},
    ("tools", "compression_mode"): {"off", "deep"},
    ("preferences", "window_mode"): {"native", "browser"},
    ("preferences", "updates.channel"): {"stable", "beta"},
    ("learning", "apply_mode"): set(learning.APPLY_MODES),
    ("learning", "train_where"): set(learning.TRAIN_PLACES),
}
# Removed settings that an older client may still send. A change is reviewed
# and accepted as before, but nothing is saved and nothing reads the value.
# "Trim search results" had no effect, and search results are not trimmed.
_RETIRED_FIELDS = {("tools", "compression_mode")}
_BOOL_FIELDS = {
    ("voice", "runtime.captions_enabled"),
    ("voice", "runtime.push_to_talk"),
    ("voice", "runtime.wake_word"),
    ("system", "shell.enabled"),
    ("system", "shell.allow_data_folder"),
    ("system", "browser.enabled"),
    ("system", "computer_use.enabled"),
    ("system", "file_operations.enabled"),
    ("tracker", "enabled"),
    ("knowledge", "memory_enabled"),
    ("documents", "embedding.auto_unload"),
    ("accounts", "gmail.enabled"),
    ("accounts", "calendar.enabled"),
    *(("accounts", f"{product}.enabled") for product in google_mcp.OPERATIONS),
    ("accounts", "x.enabled"),
    ("accounts", "outlook_mail.enabled"),
    ("accounts", "outlook_calendar.enabled"),
    ("preferences", "identity.self_improvement_enabled"),
    ("preferences", "dream_cycle.enabled"),
    ("preferences", "desktop_notifications"),
    ("preferences", "keep_awake"),
    ("preferences", "check_larger_jobs"),
    ("learning", "enabled"),
    ("learning", "paused"),
    ("learning", "sources.my_chats"),
    ("learning", "sources.workflows_and_goals"),
    ("learning", "sources.past_chats"),
    ("learning", "experimental"),
    ("learning", "train_in_quiet_hours"),
}
_ACTION_FIELDS = {
    ("voice", "setup"),
    ("voice", "tts.install"),
    ("voice", "whisper.install"),
    ("voice", "sensevoice.install"),
    ("voice", "tts.remove"),
    ("voice", "whisper.remove"),
    ("voice", "sensevoice.remove"),
    ("voice", "elevenlabs.design_voice"),
    ("system", "browser.install"),
    ("system", "computer_use.install"),
    ("system", "computer_use.check"),
    ("system", "computer_use.test"),
    ("system", "computer_use.use_managed_runtime"),
    ("system", "computer_use.remove"),
    ("system", "computer_use.ask_accessibility"),
    ("system", "computer_use.ask_screen_recording"),
    ("system", "computer_use.show_app"),
    ("system", "computer_use.restart"),
    ("system", "tunnel.check"),
    ("system", "tunnel.start_main"),
    ("system", "tunnel.stop_main"),
    ("system", "logging.open"),
    ("system", "tools.reset_unreadable"),
    ("system", "workspace.use_default"),
    ("documents", "vectors.rebuild"),
    ("documents", "memory_index.rebuild"),
    ("documents", "local_model.retry"),
    ("documents", "local_model.download"),
    ("documents", "local_model.repair"),
}
# A download or install that fails is reported as failed, never as an unconfirmed save (B377).
_ACTION_FAILURES = {
    ("system", "browser.install"): "Row-Bot couldn't install its browser.",
    ("system", "computer_use.install"): "Row-Bot couldn't install Cua Driver.",
    ("system", "computer_use.check"): "Row-Bot couldn't check Cua Driver.",
    ("system", "computer_use.test"): "Row-Bot couldn't check Cua Driver.",
    ("voice", "setup"): "Voice couldn't be set up: a download failed.",
    ("voice", "tts.install"): "The read-aloud voice couldn't be downloaded.",
    ("voice", "whisper.install"): "The speech model couldn't be downloaded.",
    ("voice", "sensevoice.install"): "The speech model couldn't be downloaded.",
    ("voice", "tts.remove"): "Some of its files are in use. Restart Row-Bot, then remove it again.",
    ("voice", "whisper.remove"): "Some of its files are in use. Restart Row-Bot, then remove it again.",
    ("voice", "sensevoice.remove"): "Some of its files are in use. Restart Row-Bot, then remove it again.",
    ("voice", "elevenlabs.design_voice"): (
        "ElevenLabs couldn't make that voice. Describe it in at least 20 characters, and check your key."),
    ("documents", "local_model.download"): "The search model couldn't be downloaded.",
    ("documents", "local_model.repair"): "The search model couldn't be repaired.",
}
_LOG = logging.getLogger(__name__)
# Cua Driver's checks log only why they failed, one line, so the log can name the cause (R23).
_SAY_WHY = {("system", "computer_use.check"), ("system", "computer_use.test")}
# What to do next when an action failed; a check of something on this computer isn't about the connection (R23).
_ACTION_REMEDIATION = {
    ("system", "computer_use.check"): "Try again. Settings › System › Logs says why.",
    ("system", "computer_use.test"): "Try again. Settings › System › Logs says why.",
}
_TEXT_FIELDS = {
    ("voice", "runtime.talk_model"): 128,
    ("voice", "runtime.dictation_model"): 128,
    ("voice", "runtime.speech_output_model"): 128,
    ("system", "shell.blocked_patterns"): 4096,
    ("preferences", "identity.name"): 128,
    ("preferences", "identity.personality"): 200,
    # "Describe a voice": a short description, sent to that company only when used.
    **{("voice", f"runtime.{option.description_field}"): cloud_speech.MAX_DESCRIPTION
       for option in cloud_speech.SPEAK_OPTIONS if option.describe},
}
_LIST_FIELDS = {
    ("system", "file_operations.selected"): {
        "read_file",
        "list_directory",
        "file_search",
        "write_file",
        "copy_file",
        "export_to_pdf",
        "move_file",
        "file_delete",
    },
    ("system", "remote_access.configured_origins"): None,
    ("accounts", "gmail.operations"): {
        "search_gmail",
        "get_gmail_message",
        "get_gmail_thread",
        "create_gmail_draft",
        "send_gmail_message",
    },
    ("accounts", "calendar.operations"): {
        "get_current_datetime",
        "search_events",
        "create_calendar_event",
        "create_calendar_events",
        "update_calendar_event",
        "delete_calendar_event",
    },
    **{("accounts", f"{product}.operations"): set(operations) for product, operations in google_mcp.OPERATIONS.items()},
    ("accounts", "x.read_operations"): {
        "x_search",
        "x_read_tweet",
        "x_timeline",
        "x_mentions",
        "x_user_info",
    },
    ("accounts", "x.post_operations"): {
        "x_post_tweet",
        "x_reply",
        "x_quote",
        "x_delete_tweet",
    },
    ("accounts", "x.engage_operations"): {
        "x_like",
        "x_unlike",
        "x_repost",
        "x_unrepost",
        "x_bookmark",
        "x_unbookmark",
    },
}
_SAFE_ID = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_OPAQUE_GRANT = re.compile(r"[A-Za-z0-9_-]{32,128}\Z")
_CONVERSATION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


class SettingsCommandError(ValueError):
    def __init__(self, code: str, current_revision: str | None = None):
        self.code = code
        self.current_revision = current_revision
        super().__init__(code)


def _uuid(value: Any) -> str:
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise SettingsCommandError("invalid_settings_command") from None
    return value


def _owner_page(page: Any, field: Any) -> Any:
    """The page that saves a field: Models sends the search model's, which Documents saves."""
    return "documents" if page == "models" and field in _SEARCH_MODEL_FIELDS else page


def _normal_value(page: Any, field: Any, value: Any) -> tuple[str, str, Any, bool]:
    page = _owner_page(page, field)
    if page not in _PAGES or type(field) is not str or not 1 <= len(field) <= 128:
        raise SettingsCommandError("invalid_settings_command")
    key = (page, field)
    secret = key in _SECRET_FIELDS
    if secret:
        if value is not None and (
            type(value) is not str
            or not value.strip()
            or len(value.encode("utf-8"))
            > (
                4096
                if key == ("system", "computer_use.system_binary_verify")
                else 16 * 1024
            )
        ):
            raise SettingsCommandError("invalid_settings_command")
        return page, field, value.strip() if isinstance(value, str) else None, True
    if key in _ENUMS:
        if type(value) is not str or value not in _ENUMS[key]:
            raise SettingsCommandError("invalid_settings_command")
    elif key == ("system", "computer_use.restart"):
        # True, or the chat waiting for computer use, which carries on after the restart.
        if value is not True and (type(value) is not str or not _CONVERSATION_ID.fullmatch(value)):
            raise SettingsCommandError("invalid_settings_command")
    elif key in _ACTION_FIELDS:
        if value is not True:
            raise SettingsCommandError("invalid_settings_command")
    elif key == ("system", "workspace.folder_grant"):
        if type(value) is not str or not _OPAQUE_GRANT.fullmatch(value):
            raise SettingsCommandError("invalid_settings_command")
    elif key in _BOOL_FIELDS:
        if type(value) is not bool:
            raise SettingsCommandError("invalid_settings_command")
    elif key in _TEXT_FIELDS:
        if (
            type(value) is not str
            or "\0" in value
            or len(value.encode("utf-8")) > _TEXT_FIELDS[key]
        ):
            raise SettingsCommandError("invalid_settings_command")
        value = value.strip() if field in {"identity.name"} else value
        if field == "identity.name" and not value:
            raise SettingsCommandError("invalid_settings_command")
        if field == "identity.personality":
            from row_bot.identity import sanitize_personality

            value = sanitize_personality(value)
    elif key in _LIST_FIELDS:
        allowed = _LIST_FIELDS[key]
        if (
            type(value) is not list
            or len(value) > 128
            or any(
                type(item) is not str or not item or len(item) > 256 for item in value
            )
            or allowed is not None
            and any(item not in allowed for item in value)
        ):
            raise SettingsCommandError("invalid_settings_command")
        value = list(dict.fromkeys(value))
        if key == ("system", "remote_access.configured_origins"):
            try:
                from row_bot.access.config import canonical_origin

                value = list(dict.fromkeys(canonical_origin(item) for item in value))
            except ValueError:
                raise SettingsCommandError("invalid_settings_command") from None
    elif key == ("voice", "runtime.elevenlabs_voice"):
        from row_bot.voice.runtime import load_voice_runtime_settings

        found = cloud_speech.option("elevenlabs", "speak")
        if found is None or value not in cloud_speech.voice_choices(found, load_voice_runtime_settings()):
            raise SettingsCommandError("invalid_settings_command")
    elif key == ("voice", "runtime.realtime_model"):
        # Live voice's OpenAI Realtime model: a gpt-realtime model name.
        if (
            type(value) is not str
            or not re.fullmatch(r"gpt-realtime[A-Za-z0-9._-]{0,115}", value)
        ):
            raise SettingsCommandError("invalid_settings_command")
    elif key == ("voice", "tts.speed"):
        if (
            type(value) not in {int, float}
            or not math.isfinite(value)
            or not 0.5 <= value <= 2
        ):
            raise SettingsCommandError("invalid_settings_command")
        value = float(value)
    elif key == ("documents", "processing_model"):
        # "" or None: follow the conversation's model (U45).
        if value in ("", None):
            value = None
        else:
            from row_bot.providers.selection import parse_model_ref

            if type(value) is not str or len(value) > 512 or parse_model_ref(value) is None:
                raise SettingsCommandError("invalid_settings_command")
    elif key == ("documents", "embedding.dimension"):
        if value is not None and (type(value) is not int or not 1 <= value <= 100000):
            raise SettingsCommandError("invalid_settings_command")
    elif key in {
        ("preferences", "dream_cycle.window_start"),
        ("preferences", "dream_cycle.window_end"),
    }:
        if type(value) is not int or not 0 <= value <= 23:
            raise SettingsCommandError("invalid_settings_command")
    elif key == ("learning", "monthly_token_limit"):
        # None: no limit (Learning's spending still shows); 0: no Learning model calls.
        if value is not None and (type(value) is not int or not 0 <= value <= learning.MAX_MONTHLY_TOKEN_LIMIT):
            raise SettingsCommandError("invalid_settings_command")
    elif page == "voice" and (field == "runtime.speech_language" or field.startswith("tts.language_voices.")):
        from row_bot.voice import languages

        if field == "runtime.speech_language":
            allowed = {languages.AUTO, *languages.LANGUAGES}
        else:
            allowed = set(languages.KOKORO_VOICES.get(field.removeprefix("tts.language_voices."), ()))
        if type(value) is not str or value not in allowed:
            raise SettingsCommandError("invalid_settings_command")
    elif page == "tools" and field.endswith(".enabled"):
        tool_id = field.removesuffix(".enabled")
        if tool_id not in _TOOL_IDS or type(value) is not bool:
            raise SettingsCommandError("invalid_settings_command")
    elif page == "utilities" and field.endswith(".enabled"):
        tool_id = field.removesuffix(".enabled")
        if tool_id not in _UTILITY_IDS or type(value) is not bool:
            raise SettingsCommandError("invalid_settings_command")
    elif key == ("tracker", "delete_all"):
        if value is not True:
            raise SettingsCommandError("invalid_settings_command")
    elif key == ("tracker", "delete_tracker"):
        # One saved tracker, by its id, with all of its entries.
        if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
            raise SettingsCommandError("invalid_settings_command")
    else:
        raise SettingsCommandError("settings_action_unavailable")
    return page, field, deepcopy(value), False


def _intent(
    settings_revision: Any, page: Any, field: Any, value: Any
) -> dict[str, Any]:
    if type(settings_revision) is not str or not re.fullmatch(
        r"[a-f0-9]{64}", settings_revision
    ):
        raise SettingsCommandError("invalid_settings_command")
    page, field, value, secret = _normal_value(page, field, value)
    return {
        "settings_revision": settings_revision,
        "page": page,
        "field": field,
        "value": value,
        "secret": secret,
    }


def review_settings_update(
    settings_revision: str,
    page: str,
    field: str,
    value: Any,
    *,
    validate: Callable[[], None],
    resolve_folder_grant: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    validate()
    intent = _intent(settings_revision, page, field, value)
    # The review names the page that asked; the change is the saving page's, on either page.
    requested_page, page = page, intent["page"]
    current = read_settings_snapshot(validate=validate)
    deletes_trackers = page == "tracker" and field in {"delete_all", "delete_tracker"}
    if not same_revision(current["revision"], settings_revision, trackers=deletes_trackers):
        raise SettingsCommandError("settings_changed", current["revision"])
    if (page, field) == ("system", "workspace.folder_grant"):
        if resolve_folder_grant is None:
            raise SettingsCommandError("settings_action_unavailable")
        if in_program_folder(Path(resolve_folder_grant(intent["value"]))):
            raise SettingsCommandError("workspace_in_program_folder")
    if page == "preferences" and field in {
        "dream_cycle.window_start",
        "dream_cycle.window_end",
    }:
        other = (
            current["preferences"]["dream_cycle"]["window_end"]
            if field.endswith("window_start")
            else current["preferences"]["dream_cycle"]["window_start"]
        )
        if intent["value"] == other:
            raise SettingsCommandError("invalid_settings_command")
    digest = admissions.keyed_digest(
        {key: item for key, item in intent.items() if key != "secret"}
    )
    if (page, field) in _RETIRED_FIELDS:
        summary = "This setting was removed; nothing changes"
    elif (page, field) == ("system", "computer_use.system_binary_verify"):
        summary = "Verify and use the explicitly selected local Cua executable"
    elif intent["secret"]:
        summary = (
            "Remove saved credential"
            if intent["value"] is None
            else "Replace saved credential"
        )
    elif isinstance(intent["value"], list):
        summary = f"Save {len(intent['value'])} selected values"
    elif (page, field) == ("tracker", "delete_all"):
        summary = (
            "Delete all tracker data, including every tracker and entry. "
            "This cannot be undone."
        )
    elif (page, field) == ("tracker", "delete_tracker"):
        tracker = _saved_tracker(current, intent["value"])
        entries = tracker["entry_count"]
        name = tracker["name"] if len(tracker["name"]) <= 120 else tracker["name"][:119] + "\u2026"
        summary = (
            f"Delete the tracker \u201c{name}\u201d and its "
            f"{entries} {'entry' if entries == 1 else 'entries'}. "
            "This cannot be undone."
        )
    elif (page, field) == ("system", "workspace.folder_grant"):
        summary = "Use the explicitly selected local folder as the filesystem workspace"
    elif (page, field) == ("system", "workspace.use_default"):
        summary = "Use Row-Bot's own workspace folder instead of the one chosen before"
    elif (page, field) == ("learning", "enabled"):
        summary = (
            "Turn on Learning: Row-Bot keeps a private record of how it handled your "
            "requests, on this computer"
            if intent["value"]
            else "Turn off Learning: nothing new is recorded, tested or trained; your "
            "learning data is kept until you delete it"
        )
    elif (page, field) == ("learning", "paused"):
        summary = (
            "Pause Learning: nothing new is recorded, tested or trained; changes and "
            "models in use stay in use"
            if intent["value"]
            else "Resume Learning"
        )
    elif (page, field) == ("learning", "monthly_token_limit") and intent["value"] is None:
        summary = (
            "No monthly limit for Learning: nothing caps its spending, comparing methods "
            "included; what it spends still shows each month"
        )
    elif (page, field) == ("voice", "setup"):
        from row_bot.hosting import on_server
        from row_bot.voice import setup as voice_setup

        parts = voice_setup.missing()
        # Where Row-Bot runs: on a server, voice is downloaded to the server, not the person's computer.
        summary = (f"Download {voice_setup.describe(parts)}, {on_server()}" if parts
                   else "Voice is set up; nothing to download")
        summary = summary if len(summary) <= 256 else summary[:255] + "…"
    elif (page, field) == ("voice", "tts.install"):
        summary = "Download and install Kokoro speech output locally"
    elif (page, field) == ("voice", "sensevoice.install"):
        summary = "Download and install SenseVoice Small locally"
    elif (page, field) == ("voice", "tts.remove"):
        summary = "Delete Row-Bot's copy of the Kokoro read-aloud voices; you can download them again later"
    elif (page, field) == ("voice", "whisper.remove"):
        summary = "Delete Row-Bot's copies of the Whisper speech models; you can download one again later"
    elif (page, field) == ("voice", "sensevoice.remove"):
        summary = "Delete Row-Bot's copy of SenseVoice Small; you can download it again later"
    elif (page, field) == ("voice", "elevenlabs.design_voice"):
        summary = (
            "Send your voice description (words only) to ElevenLabs with your key, save the voice it makes "
            "in your ElevenLabs account and speak with it. ElevenLabs bills the design."
        )
    elif (page, field) == ("voice", "whisper.install"):
        from row_bot.hosting import on_server

        summary = f"Download the selected Whisper speech recognition model from Hugging Face and keep it {on_server()}"
    elif (page, field) == ("system", "browser.install"):
        from row_bot.browser.runtime import browser_download

        summary = f"Download and install Row-Bot's own browser, Chromium ({browser_download().words})"
    elif (page, field) == ("system", "computer_use.install"):
        summary = (
            "Download and install the reviewed Cua Driver runtime for this platform"
        )
    elif (page, field) == ("system", "computer_use.check"):
        summary = "Run local Cua Driver diagnostics and check required permissions"
    elif (page, field) == ("system", "computer_use.test"):
        summary = "Open Calculator and take a picture of it, to show computer use works"
    elif (page, field) == ("system", "computer_use.use_managed_runtime"):
        summary = "Use Row-Bot's reviewed managed Cua Driver runtime"
    elif (page, field) == ("system", "computer_use.remove"):
        summary = "Remove Row-Bot's Cua Driver and turn computer use off"
    elif (page, field) == ("system", "computer_use.ask_accessibility"):
        summary = "Ask macOS for Accessibility for Row-Bot"
    elif (page, field) == ("system", "computer_use.ask_screen_recording"):
        summary = "Ask macOS for Screen Recording for Row-Bot"
    elif (page, field) == ("system", "computer_use.show_app"):
        summary = "Show Row-Bot in Finder, to drag into a macOS permission list"
    elif (page, field) == ("system", "computer_use.restart"):
        summary = "Restart Row-Bot so it can use the permissions macOS gave it"
    elif (page, field) == ("system", "tunnel.check"):
        summary = "Check saved ngrok configuration without opening a tunnel"
    elif (page, field) == ("system", "tunnel.start_main"):
        summary = "Expose the local Row-Bot app and task webhook endpoint through ngrok"
    elif (page, field) == ("system", "tunnel.stop_main"):
        summary = "Stop the Row-Bot app tunnel managed by this process"
    elif (page, field) == ("system", "logging.open"):
        summary = "Open Row-Bot's local log folder with the operating system"
    elif (page, field) == ("system", "tools.reset_unreadable"):
        summary = "Keep the unreadable tool settings file aside and start tool settings from the defaults"
    elif (page, field) == ("documents", "vectors.rebuild"):
        summary = "Rebuild saved document vectors from the local document vault"
    elif (page, field) == ("documents", "memory_index.rebuild"):
        summary = "Rebuild the local memory vector index"
    elif (page, field) == ("documents", "local_model.retry"):
        summary = "Retry loading the selected local embedding model from its cache"
    elif (page, field) == ("documents", "local_model.download"):
        summary = "Download the selected local embedding model"
    elif (page, field) == ("documents", "local_model.repair"):
        summary = "Repair the selected local embedding model cache"
    else:
        summary = str(intent["value"])[:256]
    validate()
    return {
        "schema_version": 1,
        "operation": "settings.update",
        "settings_revision": settings_revision,
        "page": requested_page,
        "field": field,
        "value_summary": summary,
        "secret": intent["secret"],
        "action_digest": digest,
    }


def _read_document(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise SettingsCommandError("settings_unavailable") from None
    if type(value) is not dict:
        raise SettingsCommandError("settings_unavailable")
    return value


def _write_document(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False)
        if len(data.encode("utf-8")) > 8 * 1024 * 1024:
            raise ValueError
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=path.name + ".",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        # Windows refuses to replace a file another program (antivirus, an indexer) is reading (5 or 32);
        # it lets go within moments (B408).
        file_replace.replace(temporary, path)
    except (OSError, TypeError, ValueError, RecursionError):
        try:
            temporary.unlink(missing_ok=True)
        except (OSError, UnboundLocalError):
            pass
        raise SettingsCommandError("settings_save_unconfirmed") from None


def _set_path(document: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    target = document
    for part in path[:-1]:
        child = target.setdefault(part, {})
        if type(child) is not dict:
            child = target[part] = {}
        target = child
    target[path[-1]] = deepcopy(value)


def _write_json_setting(root: Path, page: str, field: str, value: Any) -> None:
    if page == "voice" and field.startswith("runtime."):
        path, keys = root / "voice_runtime_settings.json", (field.split(".", 1)[1],)
    elif page == "voice" and field == "local.whisper_model":
        path, keys = root / "voice_settings.json", ("whisper_model",)
    elif page == "voice" and field.startswith("tts."):
        # tts.voice, tts.speed; tts.language_voices.fr is "language_voices" › "fr".
        path, keys = root / "tts_settings.json", tuple(field.split(".")[1:])
    elif page == "documents" and field.startswith("embedding."):
        path, keys = root / "embedding_config.json", (field.split(".", 1)[1],)
    elif page == "documents" and field == "processing_model":
        path, keys = root / "document_processing.json", ("model",)
    elif page == "system" and field in {"tunnel.provider", "tunnel.main_app_enabled"}:
        key = "provider" if field == "tunnel.provider" else "tunnel_main_app"
        path, keys = root / "channels_config.json", ("tunnel", key)
    elif page == "system" and field.startswith("remote_access."):
        path, keys = root / "access_routes.json", (field.split(".", 1)[1],)
    elif page == "system" and field == "logging.level":
        path, keys = root / "user_config.json", ("file_log_level",)
    elif page == "preferences" and field.startswith("identity."):
        key = field.split(".", 1)[1]
        key = "self_improvement" if key == "self_improvement_enabled" else key
        path, keys = root / "user_config.json", ("identity", key)
    elif page == "preferences" and field == "window_mode":
        path, keys = root / "app_config.json", ("window_mode",)
    elif page == "preferences" and field in {"desktop_notifications", "keep_awake", "check_larger_jobs"}:
        path, keys = root / "user_config.json", (field,)
    elif page == "preferences" and field.startswith("dream_cycle."):
        path, keys = root / "dream_config.json", (field.split(".", 1)[1],)
    elif page == "preferences" and field == "updates.channel":
        path, keys = root / "update_config.json", ("channel",)
    elif page == "learning":
        path, keys = root / learning.SETTINGS_FILE, tuple(field.split("."))
    else:
        raise SettingsCommandError("settings_action_unavailable")
    from row_bot.providers.config import provider_config_transaction

    with provider_config_transaction(path):
        document = _read_document(path)
        if page == "system" and field.startswith("remote_access."):
            document.setdefault("version", 2)
        if path.name == "voice_runtime_settings.json":
            from row_bot.voice.runtime import retire_realtime_listen

            # An older "Listen with: OpenAI Realtime" is rewritten before any voice setting is saved.
            retire_realtime_listen(document)
        _set_path(document, keys, value)
        _write_document(path, document)
    if page == "preferences" and field == "updates.channel":
        from row_bot import updater

        updater.reload_saved_update_state(path)
    if page == "learning":
        # Turning Learning on creates its store; turning it off keeps the data.
        learning.settings_saved(field, value)
    elif page == "preferences" and field in ("dream_cycle.window_start", "dream_cycle.window_end"):
        # Learning works in the same quiet hours: its next look moves with them (FL5).
        learning.changed()


def write_learning_settings(values: Mapping[str, Any]) -> None:
    """Save several Learning settings in one write (turning Learning on with the setup
    sheet's choices), then let Learning react to each. Callers validate the values."""

    root = get_row_bot_data_dir(create=False).absolute()
    path = root / learning.SETTINGS_FILE
    from row_bot.providers.config import provider_config_transaction

    with provider_config_transaction(path):
        document = _read_document(path)
        for field, value in values.items():
            _set_path(document, tuple(field.split(".")), value)
        _write_document(path, document)
    for field, value in values.items():
        learning.settings_saved(field, value)


def _write_tool_setting(root: Path, page: str, field: str, value: Any) -> None:
    path = root / "tools_config.json"
    from row_bot import tool_configuration
    from row_bot.providers.config import provider_config_transaction

    # The tool registry saves this file too: read and replace it between its saves, never in the middle of
    # one, when the file is briefly away and this read would start from nothing (B408).
    with provider_config_transaction(path), tool_configuration.transaction():
        document = _read_document(path)
        tools = document.get("tools")
        if tools is None:
            tools = {
                key: item
                for key, item in document.items()
                if key not in {"tool_configs", "global"} and type(item) is bool
            }
            document["tools"] = tools
        configs = document.setdefault("tool_configs", {})
        global_config = document.setdefault("global", {})
        if any(type(item) is not dict for item in (tools, configs, global_config)):
            raise SettingsCommandError("settings_unavailable")
        if page == "tracker" and field == "enabled":
            tools["tracker"] = value
        elif page == "knowledge" and field == "memory_enabled":
            from row_bot import memory_switch

            memory_switch.note_switch(document, value)
            tools["memory"] = value
        elif page == "utilities" and field.endswith(".enabled"):
            tools[field.removesuffix(".enabled")] = value
        elif page == "tools" and field.endswith(".enabled"):
            tools[field.removesuffix(".enabled")] = value
        elif page == "tools" and field == "external_loading_mode":
            global_config["external_tool_loading_mode"] = value
        elif page == "system" and field == "workspace.path":
            configs.setdefault("filesystem", {})["workspace_root"] = value
        elif page == "system" and field == "shell.blocked_patterns":
            configs.setdefault("shell", {})["blocked_commands"] = value
        elif page == "system" and field == "shell.allow_data_folder":
            configs.setdefault("shell", {})["allow_data_folder"] = value
        elif page == "system" and field == "file_operations.selected":
            configs.setdefault("filesystem", {})["selected_operations"] = value
        elif page == "system" and field in {
            "shell.enabled",
            "browser.enabled",
            "computer_use.enabled",
            "file_operations.enabled",
        }:
            identity = {
                "shell.enabled": "shell",
                "browser.enabled": "browser",
                "computer_use.enabled": "computer_use",
                "file_operations.enabled": "filesystem",
            }[field]
            tools[identity] = value
        elif page == "accounts" and field.endswith(".enabled"):
            tools[field.removesuffix(".enabled")] = value
        elif page == "accounts" and (page, field) in _LIST_FIELDS:
            identity, name = field.split(".", 1)
            key = "selected_operations" if identity in {"gmail", "calendar", *google_mcp.OPERATIONS} else name
            configs.setdefault(identity, {})[key] = value
        else:
            raise SettingsCommandError("settings_action_unavailable")
        _write_document(path, document)
    registry = sys.modules.get("row_bot.tools.registry")
    if registry is not None:
        registry.reload_saved_config()


def _saved_tracker(snapshot: dict[str, Any], tracker_id: str) -> dict[str, Any]:
    """The one saved tracker a reviewed deletion names, from the snapshot."""

    for item in snapshot["tracker"]["items"]:
        if item["tracker_id"] == tracker_id:
            return item
    raise SettingsCommandError("settings_changed", snapshot["revision"])


def _delete_tracker(
    root: Path, settings_revision: str, tracker_id: str, *, validate: Callable[[], None]
) -> None:
    """Atomically delete one reviewed tracker and its entries."""

    path = root / "tracker" / "tracker.db"
    if not path.is_file():
        raise SettingsCommandError("settings_changed")
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(str(path), timeout=5)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        validate()
        current = read_settings_snapshot(validate=validate)
        if not same_revision(current["revision"], settings_revision, trackers=True):
            raise SettingsCommandError("settings_changed", current["revision"])
        _saved_tracker(current, tracker_id)
        connection.execute("DELETE FROM entries WHERE tracker_id = ?", (tracker_id,))
        deleted = connection.execute(
            "DELETE FROM trackers WHERE id = ?", (tracker_id,)
        ).rowcount
        if deleted != 1:
            raise SettingsCommandError("settings_changed", current["revision"])
        validate()
        connection.commit()
    except SettingsCommandError:
        if connection is not None:
            connection.rollback()
        raise
    except sqlite3.Error:
        if connection is not None:
            connection.rollback()
        raise SettingsCommandError("settings_save_unconfirmed") from None
    finally:
        if connection is not None:
            connection.close()


def _clear_tracker_data(
    root: Path, settings_revision: str, *, validate: Callable[[], None]
) -> None:
    """Atomically clear the reviewed local tracker rows."""

    path = root / "tracker" / "tracker.db"
    if not path.is_file():
        return
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(str(path), timeout=5)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        validate()
        current = read_settings_snapshot(validate=validate)
        if not same_revision(current["revision"], settings_revision, trackers=True):
            raise SettingsCommandError("settings_changed", current["revision"])
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if not {"entries", "trackers"}.issubset(tables):
            raise SettingsCommandError("settings_unavailable")
        connection.execute("DELETE FROM entries")
        connection.execute("DELETE FROM trackers")
        validate()
        connection.commit()
    except SettingsCommandError:
        if connection is not None:
            connection.rollback()
        raise
    except sqlite3.Error:
        if connection is not None:
            connection.rollback()
        raise SettingsCommandError("settings_save_unconfirmed") from None
    finally:
        if connection is not None:
            connection.close()


def _run_voice_action(field: str) -> dict[str, str] | None:
    def progress(done: int) -> None:
        settings_downloads.received(field, done)

    if field == "setup":
        from row_bot.voice import setup as voice_setup

        # What was installed, in words the card shows as they are. A failure part-way keeps what came before
        # it, and the card offers the rest again from the snapshot.
        done = voice_setup.run()
        return {"code": "installed" if done else "nothing_to_do",
                "message": (" ".join(done) or "Voice was already set up: nothing to download.")[:256],
                "remediation": ""}
    if field == "whisper.install":
        from row_bot.voice import setup as voice_setup

        voice_setup.install_whisper(progress)
        return
    if field == "tts.install":
        from row_bot.tts import TTSService

        TTSService().download_model(progress)
        return
    if field == "sensevoice.install":
        from row_bot.voice import VoiceService

        VoiceService().install_sensevoice_model()
        return
    if field in {"tts.remove", "whisper.remove", "sensevoice.remove"}:
        from row_bot.voice import remove_voice_model

        remove_voice_model(field.removesuffix(".remove"))
        return
    if field == "elevenlabs.design_voice":
        _design_elevenlabs_voice()
        return
    raise SettingsCommandError("settings_action_unavailable")


def _design_elevenlabs_voice() -> None:
    """Make an ElevenLabs voice from the saved description (words only) and speak with it."""
    from row_bot.voice.cloud_tts import design_voice
    from row_bot.voice.provider_base import VoiceProviderError
    from row_bot.voice.runtime import load_voice_runtime_settings, save_voice_settings

    description = " ".join(load_voice_runtime_settings().voice_descriptions.get("elevenlabs", "").split())
    if len(description) < cloud_speech.MIN_DESIGN_DESCRIPTION:
        raise SettingsCommandError("voice_description_too_short")
    try:
        voice_id = design_voice(description)
    except VoiceProviderError as error:
        raise SettingsCommandError(error.code) from None
    save_voice_settings({"elevenlabs_designed_voice": voice_id, "elevenlabs_voice": cloud_speech.DESIGNED_VOICE})


def _restart_for_mac_permissions(value: Any) -> dict[str, str]:
    """Restart Row-Bot for a macOS permission; the chat whose computer use stopped at setup carries on."""

    from row_bot.computer_use import mac_grants

    try:
        from row_bot.application.client_platform import client_platform_service
        from row_bot.application.conversation_followups import chat_waiting_for_setup

        conversation_id, revision = chat_waiting_for_setup(
            client_platform_service, value if isinstance(value, str) else "")
    except Exception:  # noqa: BLE001 - the restart still finishes the permission
        _LOG.info("No chat to carry on after the restart for computer use", exc_info=True)
        conversation_id, revision = "", ""
    try:
        mac_grants.restart(conversation_id, revision)
    except RuntimeError:
        _LOG.info("Row-Bot couldn't restart itself for the macOS permissions", exc_info=True)
        raise SettingsCommandError("settings_action_unavailable") from None
    return {"code": "restarting", "message": "Row-Bot is restarting.", "remediation": ""}


def _run_system_action(field: str) -> dict[str, str] | None:
    if field == "browser.install":
        from row_bot.mcp_client.requirements import install_managed_runtime

        result = install_managed_runtime("playwright-chrome")
        if not result.ok:
            raise SettingsCommandError("runtime_install_failed")
        return
    if field == "computer_use.install":
        from row_bot.computer_use.readiness import install_cua_runtime

        result = install_cua_runtime(received=lambda done, _total: settings_downloads.received(field, done))
        if not result.ok:
            raise SettingsCommandError("runtime_install_failed")
        return
    if field == "computer_use.check":
        from row_bot.computer_use.readiness import run_cua_diagnostics

        state = run_cua_diagnostics()
        return {
            "code": state.code.value,
            "message": state.message[:256],
            "remediation": state.remediation[:256],
        }
    if field == "computer_use.test":
        from row_bot.computer_use.readiness import test_local_computer_use

        test_local_computer_use()
        return {
            "code": "ready",
            "message": "Computer use works: Row-Bot opened Calculator and saw its window.",
            "remediation": "",
        }
    if field == "computer_use.use_managed_runtime":
        from row_bot.computer_use.readiness import configure_system_cua

        configure_system_cua("", enabled=False)
        return None
    if field in {
        "computer_use.ask_accessibility",
        "computer_use.ask_screen_recording",
        "computer_use.show_app",
    }:
        from row_bot.computer_use import mac_grants

        if not mac_grants.on_mac():
            raise SettingsCommandError("settings_action_unavailable")
        try:
            if field == "computer_use.show_app":
                mac_grants.show_app()
                return {"code": "opened", "message": "Row-Bot is selected in Finder.",
                        "remediation": "Drag it into the list in System Settings."}
            permission = "accessibility" if field.endswith("accessibility") else "screen_recording"
            if not mac_grants.ask(permission):
                return {"code": "asked", "message": "Choose Open System Settings in macOS's message.",
                        "remediation": "Then turn on Row-Bot. No message? Press Allow again."}
        except (OSError, RuntimeError, subprocess.SubprocessError):
            _LOG.warning("A macOS permission action failed: %s", field, exc_info=True)
            raise SettingsCommandError("settings_action_unavailable") from None
        return {
            "code": "opened",
            "message": f"Opened macOS {'Accessibility' if permission == 'accessibility' else 'Screen Recording'} settings.",
            "remediation": "Turn on Row-Bot in the list.",
        }
    if field in {"tunnel.check", "tunnel.start_main", "tunnel.stop_main"}:
        from row_bot.app_port import get_app_port
        from row_bot.tunnel import tunnel_manager

        if field == "tunnel.check":
            code, detail = tunnel_manager.status()
            state = tunnel_manager.runtime_state()
            if state["runtime_state"] == "active":
                message = f"The tunnel is running ({state['active_count']} active)."
                remediation = ""
            elif state["runtime_state"] == "failed":
                message = "The tunnel isn't running."
                remediation = state["last_error"] or detail
            elif state["runtime_state"] == "not_configured":
                message = "No ngrok authtoken is saved."
                remediation = "Add one in Tunnel credential, then check again."
            else:
                message = "The tunnel is set up and not running."
                remediation = "Start app tunnel opens it."
            return {"code": code[:64], "message": message[:256], "remediation": remediation[:256]}
        elif field == "tunnel.start_main":
            port = get_app_port()
            existing_url = tunnel_manager.get_url(port)
            tunnel_manager.start_tunnel(port, label="main_app")
            try:
                _write_json_setting(
                    get_row_bot_data_dir(create=False).absolute(),
                    "system",
                    "tunnel.main_app_enabled",
                    True,
                )
            except Exception:
                if existing_url is None:
                    tunnel_manager.stop_tunnel(port)
                raise
        else:
            tunnel_manager.stop_tunnel(get_app_port())
            _write_json_setting(
                get_row_bot_data_dir(create=False).absolute(),
                "system",
                "tunnel.main_app_enabled",
                False,
            )
        return
    if field == "logging.open":
        from row_bot.logging_config import get_log_dir

        directory = str(get_log_dir())
        if sys.platform == "win32":
            subprocess.Popen(["explorer", directory])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", directory])
        else:
            subprocess.Popen(["xdg-open", directory])
        return
    if field == "tools.reset_unreadable":
        from row_bot import tool_configuration
        from row_bot.application.settings_snapshot import (
            workspace_folder_words,
            workspace_kept_by_tool_settings_reset,
        )

        registry = sys.modules.get("row_bot.tools.registry")
        with tool_configuration.LOCK:
            # The folder the agent works in stays the person's when this process loaded it before the file
            # became unreadable; the unreadable file is never read for it.
            workspace = workspace_kept_by_tool_settings_reset()
            try:
                kept = tool_configuration.set_aside_unreadable()
            except tool_configuration.ToolConfigurationError:
                raise SettingsCommandError("settings_unavailable") from None
            if kept is None:
                return None  # It reads again: nothing to set aside.
            if registry is not None:
                registry.reload_saved_config()  # The registry kept every tool off while the file couldn't be read.
                if workspace:
                    try:
                        registry.set_tool_config("filesystem", "workspace_root", workspace)
                    except Exception:  # The reset stands; the message says the folder is the default now.
                        _LOG.warning("The workspace folder couldn't be kept after resetting tool settings", exc_info=True)
                        workspace = None
        folder = workspace_folder_words(workspace or "")[:150]  # The message holds 256 characters.
        if workspace is not None:
            return {"code": "tool_settings_reset", "remediation": "",
                    "message": f"The unreadable file was kept as {kept}. The workspace folder is still {folder}."}
        return {"code": "tool_settings_reset",
                "message": f"The unreadable file was kept as {kept}. The workspace folder is now {folder}.",
                "remediation": "Choose yours again in Settings › System › Workspace."}
    raise SettingsCommandError("settings_action_unavailable")


def _run_documents_action(field: str, root: Path) -> dict | None:
    if field == "vectors.rebuild":
        from row_bot.documents import rebuild_vector_store_from_vault

        if rebuild_vector_store_from_vault() == 0:
            return {"code": "document_index_empty", "message": "There are no documents to index.", "remediation": ""}
        return None
    if field == "memory_index.rebuild":
        from row_bot import knowledge_graph

        knowledge_graph.rebuild_index()
        return
    if field == "local_model.retry":
        from row_bot.embedding_providers import (
            get_embedding_provider_for_recall,
            retry_local_embedding_load,
        )

        retry_local_embedding_load()
        get_embedding_provider_for_recall()
        return
    if field in {"local_model.download", "local_model.repair"}:
        from row_bot.embedding_config import get_embedding_config
        from row_bot.embedding_providers import download_local_embedding_model

        model_key = str(get_embedding_config().get("local_model") or "")
        if model_key not in _ENUMS[("documents", "embedding.local_model")]:
            raise SettingsCommandError("settings_unavailable")
        download_local_embedding_model(
            model_key,
            repair=field == "local_model.repair",
            progress=lambda done: settings_downloads.received(field, done),
        )
        return
    raise SettingsCommandError("settings_action_unavailable")


def _apply(
    intent: dict[str, Any],
    *,
    validate: Callable[[], None],
    resolve_folder_grant: Callable[[str], str] | None = None,
) -> tuple[dict[str, Any], dict[str, str] | None]:
    validate()
    root = get_row_bot_data_dir(create=False).absolute()
    page, field, value = intent["page"], intent["field"], intent["value"]
    action_result = None
    if (page, field) in _RETIRED_FIELDS:
        pass
    elif (page, field) == ("tracker", "delete_all"):
        _clear_tracker_data(root, intent["settings_revision"], validate=validate)
    elif (page, field) == ("tracker", "delete_tracker"):
        _delete_tracker(root, intent["settings_revision"], value, validate=validate)
    elif (page, field) == ("system", "computer_use.system_binary_verify"):
        from row_bot.computer_use.readiness import configure_system_cua, verify_system_cua

        configure_system_cua(value, enabled=True)
        state = verify_system_cua()
        action_result = {
            "code": state.code.value,
            "message": state.message[:256],
            "remediation": state.remediation[:256],
        }
    elif (page, field) == ("system", "computer_use.remove"):
        from row_bot.computer_use.readiness import uninstall_cua_runtime

        removed = uninstall_cua_runtime()
        _write_tool_setting(root, "system", "computer_use.enabled", False)
        action_result = {
            "code": "removed" if removed else "not_installed",
            "message": "Cua Driver removed."
            if removed
            else "Cua Driver wasn't installed.",
            "remediation": "Install Cua Driver to use computer use again.",
        }
    elif (page, field) == ("system", "workspace.folder_grant"):
        if resolve_folder_grant is None:
            raise SettingsCommandError("settings_action_unavailable")
        selected = resolve_folder_grant(value)
        _write_tool_setting(root, "system", "workspace.path", selected)
    elif (page, field) == ("system", "workspace.use_default"):
        _write_tool_setting(root, "system", "workspace.path", "")
    elif page == "voice" and (page, field) in _ACTION_FIELDS:
        with settings_downloads.running(field):
            action_result = _run_voice_action(field)
    elif (page, field) == ("system", "computer_use.restart"):
        action_result = _restart_for_mac_permissions(value)
    elif page == "system" and (page, field) in _ACTION_FIELDS:
        with settings_downloads.running(field):
            action_result = _run_system_action(field)
    elif page == "documents" and (page, field) in _ACTION_FIELDS:
        with settings_downloads.running(field):
            action_result = _run_documents_action(field, root)
    elif intent["secret"]:
        from row_bot import api_keys

        name = _SECRET_FIELDS[(page, field)]
        if value is None:
            try:
                api_keys.remove_key(name)
            except api_keys.secret_store.SecretStoreError:
                raise _KeyNotRemoved from None
        else:
            api_keys.set_key(name, value)
        _forget_cached_key(name)
    elif (
        page in {"tools", "tracker", "knowledge", "utilities"}
        or page == "system"
        and field
        in {
            "workspace.path",
            "shell.enabled",
            "shell.blocked_patterns",
            "shell.allow_data_folder",
            "browser.enabled",
            "computer_use.enabled",
            "file_operations.enabled",
            "file_operations.selected",
        }
        or page == "accounts"
    ):
        _write_tool_setting(root, page, field, value)
        if page == "system" and field == "computer_use.enabled" and not value:
            from row_bot.computer_use.service import get_computer_use_service

            get_computer_use_service().stop()
    else:
        _write_json_setting(root, page, field, value)
    validate()
    return read_settings_snapshot(validate=validate), action_result


def execute_settings_update(
    *,
    owner_id: str,
    key: str,
    command: dict[str, Any],
    validate: Callable[[], None],
    validate_review: Callable[[dict[str, Any]], None],
    resolve_folder_grant: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    validate()
    if type(command) is not dict or command.get("type") != "settings.update":
        raise SettingsCommandError("invalid_settings_command")
    command_id = _uuid(command.get("command_id"))
    if key != command_id or type(command.get("payload")) is not dict:
        raise SettingsCommandError("invalid_settings_command")
    payload = command["payload"]
    expected = {
        "settings_revision",
        "page",
        "field",
        "value",
        "action_digest",
        "review_id",
    }
    if set(payload) != expected or type(payload.get("action_digest")) is not str:
        raise SettingsCommandError("invalid_settings_command")
    intent = _intent(
        payload["settings_revision"],
        payload["page"],
        payload["field"],
        payload["value"],
    )
    target = f"settings:snapshot:{intent['page']}:{intent['field']}"
    previous = admissions.read_command_metadata(owner_id, command_id)
    if previous is not None:
        try:
            replay = admissions.claim_command(owner_id, key, command, target)
        except admissions.AdmissionError as error:
            if str(error) != "operation_uncertain":
                raise SettingsCommandError(str(error), error.current_revision) from None
            replay = admissions.read_command_receipt(owner_id, command_id)
        if replay is None:
            raise SettingsCommandError("settings_save_unconfirmed")
        return replay
    review = review_settings_update(
        intent["settings_revision"],
        payload["page"],
        intent["field"],
        intent["value"],
        validate=validate,
        resolve_folder_grant=resolve_folder_grant,
    )
    if review["action_digest"] != payload["action_digest"]:
        raise SettingsCommandError("settings_review_changed")
    validate_review(review)
    initial = {
        "command_id": command_id,
        "status": "partial",
        "code": "settings_save_unconfirmed",
    }
    try:
        replay = admissions.claim_command(
            owner_id,
            key,
            command,
            target,
            exclusive_target=True,
            initial_result=initial,
        )
    except admissions.AdmissionError as error:
        raise SettingsCommandError(str(error), error.current_revision) from None
    if replay is not None:
        return replay
    try:
        snapshot, action_result = _apply(
            intent,
            validate=validate,
            resolve_folder_grant=resolve_folder_grant,
        )
        result = {
            "command_id": command_id,
            "status": "completed",
            "code": None,
            "settings_revision": snapshot["revision"],
            "snapshot": snapshot,
            "action_result": action_result,
        }
    except Exception as exc:
        from row_bot.embedding_providers import search_model_failure

        failure = _ACTION_FAILURES.get((intent["page"], intent["field"]))
        if (search_model := search_model_failure(exc)) is not None:
            from row_bot.memory_policy import fallback_next_action

            _LOG.warning("Settings action %s.%s failed: %s", intent["page"], intent["field"], search_model.code)
            result = {
                "command_id": command_id,
                "status": "rejected",
                "code": "settings_action_failed",
                "settings_revision": None,
                "snapshot": None,
                "action_result": {"code": "failed", "message": search_model.detail,
                                  "remediation": fallback_next_action(search_model.code)},
            }
        elif isinstance(exc, _KeyNotRemoved):
            _LOG.warning("Secure storage refused to delete the key of %s.%s", intent["page"], intent["field"])
            result = {
                "command_id": command_id,
                "status": "rejected",
                "code": "settings_action_failed",
                "settings_revision": None,
                "snapshot": None,
                "action_result": {"code": "failed",
                                  "message": "The key couldn’t be removed. It’s still saved and in use.",
                                  "remediation": "Unlock your computer’s keychain, then try again."},
            }
        elif (refused := _rebuild_refused(exc)) is not None:
            result = {
                "command_id": command_id,
                "status": "rejected",
                "code": "settings_action_failed",
                "settings_revision": None,
                "snapshot": None,
                "action_result": {"code": "failed", "message": refused.detail, "remediation": refused.fix},
            }
        elif failure is None:
            result = {
                "command_id": command_id,
                "status": "partial",
                "code": "settings_save_unconfirmed",
                "settings_revision": None,
                "snapshot": None,
            }
        else:
            if (intent["page"], intent["field"]) in _SAY_WHY:
                _LOG.warning("Settings action %s.%s failed: %s", intent["page"], intent["field"], _why(exc))
            else:
                _LOG.warning("Settings action %s.%s failed", intent["page"], intent["field"], exc_info=True)
            remediation = _ACTION_REMEDIATION.get(
                (intent["page"], intent["field"]),
                "Check your connection and try again. Settings › System › Logs says why.")
            if intent["page"] == "documents" and intent["field"] in {"local_model.download", "local_model.repair"}:
                # Says why it stopped, and that pressing Download again carries on from the files it has.
                from row_bot.search_model_files import download_failure

                failure, remediation = download_failure(exc, repair=intent["field"] == "local_model.repair")
            result = {
                "command_id": command_id,
                "status": "rejected",
                "code": "settings_action_failed",
                "settings_revision": None,
                "snapshot": None,
                "action_result": {
                    "code": "failed",
                    "message": failure,
                    "remediation": remediation,
                },
            }
    return admissions.complete_command(owner_id, key, result)


class _KeyNotRemoved(Exception):
    """Secure storage refused to delete a key: nothing changed, and it is still saved and used."""


def _forget_cached_key(name: str) -> None:
    """What this process keeps of a key that was just replaced or removed."""
    if name == "GITHUB_TOKEN" and (github := sys.modules.get("row_bot.github_account")) is not None:
        github.clear_github_caches()
    if name == "NGROK_AUTHTOKEN" and (tunnel := sys.modules.get("row_bot.tunnel")) is not None:
        tunnel.forget_authtoken()


def _rebuild_refused(exc: BaseException):
    """The document rebuild's own refusal, or None. It changed nothing, so nothing is unconfirmed."""
    documents = sys.modules.get("row_bot.documents")
    return exc if documents is not None and isinstance(exc, documents.DocumentRebuildRefused) else None


def _why(exc: BaseException) -> str:
    """The exception's type and message for one log line, with the home folder shown as ~ (no user name)."""
    text = f"{type(exc).__name__}: {exc}"
    home = str(Path.home())
    for form in sorted({home, home.replace("\\", "\\\\"), home.replace("\\", "/")}, key=len, reverse=True):
        text = text.replace(form, "~")
    return text[:500]


def check_settings_value(page: str, field: str, value: Any) -> Any:
    """The value as the Settings table would save it, or ``SettingsCommandError``: Row-Bot checks a change
    with this before anyone is asked to approve it."""
    return _normal_value(page, field, value)[2]


def apply_settings_change(page: str, field: str, value: Any) -> dict[str, Any]:
    """Save one allowlisted field for Row-Bot itself (``row_bot.self_settings``): the same validation and
    write as a reviewed command from the Settings page, without the client's review id and receipt.

    Secrets and actions (installs, removals, deletes) are never saved this way, and Learning only pauses
    or turns off (turning it on or choosing what it learns from is the person's own).
    """
    page, field, value, secret = _normal_value(page, field, value)
    learning_down = (page, field, value) in {("learning", "paused", True), ("learning", "enabled", False)}
    if secret or (page, field) in _ACTION_FIELDS or (page == "learning" and not learning_down):
        raise SettingsCommandError("settings_action_unavailable")
    snapshot, _result = _apply({"page": page, "field": field, "value": value, "secret": False,
                                "settings_revision": ""}, validate=lambda: None)
    return snapshot


def read_settings_receipt(
    command_id: str, *, owner_id: str, validate: Callable[[], None]
) -> dict[str, Any] | None:
    validate()
    command_id = _uuid(command_id)
    metadata = admissions.read_command_metadata(owner_id, command_id)
    if (
        metadata is None
        or metadata["type"] != "settings.update"
        or not metadata["target"].startswith("settings:snapshot:")
    ):
        return None
    result = admissions.read_command_receipt(owner_id, command_id)
    validate()
    return result


__all__ = [
    "SettingsCommandError",
    "apply_settings_change",
    "check_settings_value",
    "execute_settings_update",
    "read_settings_receipt",
    "review_settings_update",
    "write_learning_settings",
]
