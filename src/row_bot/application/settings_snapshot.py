"""Passive saved-state snapshot for Settings surfaces without a client owner.

The richer Settings capabilities keep their existing bounded read/review/execute
owners.  This module only projects local, already-saved state for the Buddy,
Voice, System, Tracker, Knowledge, Wiki, Documents, Tools, Accounts, Utilities,
Preferences and Learning settings.  It never starts a runtime,
refreshes a token, probes a provider, or imports plugin entrypoints.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import copy
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any

from row_bot import account_tokens, google_mcp, server_memory, x_accounts
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.hosting import hosted_by, trial

_MAX_FILE_BYTES = 8 * 1024 * 1024
_MAX_ITEMS = 128
_MAX_GRAPH_COMPONENT_ENTITIES = 25_000
_MAX_GRAPH_COMPONENT_RELATIONS = 100_000
_MAX_GRAPH_QUERY_STEPS = 2_000_000
_GRAPH_QUERY_SECONDS = 1.0
_MAX_DOCUMENT_MARKERS = 100_000
_MAX_DOCUMENT_INDEX_ITEMS = 10_000

_UTILITY_PRESENTATION = {
    "task": ("Tasks", "Create and manage scheduled or one-off tasks."),
    "timer": ("Timer", "Set lightweight local timers."),
    "url_reader": ("URL Reader", "Read explicitly requested web pages."),
    "calculator": ("Calculator", "Evaluate calculations locally."),
    "weather": ("Weather", "Look up weather when explicitly requested."),
    "chart": ("Charts", "Create charts from supplied data."),
    "system_info": ("System Info", "Reports this computer's system, memory, disk, network and battery."),
    "conversation_search": ("Conversation Search", "Search saved conversations."),
    "custom_tool_builder": ("Custom Tool Builder", "Build reviewed local tools."),
    # Without it a conversation's code folder can be read but never changed,
    # and no other settings page offers the switch.
    "developer": ("Developer", "Read, change and run code in a conversation's code folder."),
}
_SEARCH_TOOL_PRESENTATION = {
    "web_search": "Tavily web search",
    "duckduckgo": "DuckDuckGo",
    "youcom_search": "You.com search",
    "wolfram_alpha": "Wolfram Alpha",
    "arxiv": "arXiv",
    "wikipedia": "Wikipedia",
    "youtube": "YouTube",
}
_TOOL_CREDENTIALS = {
    "web_search": (("Tavily API Key", "TAVILY_API_KEY"),),
    "wolfram_alpha": (("Wolfram Alpha App ID", "WOLFRAM_ALPHA_APPID"),),
    "youcom_search": (("You.com API key", "YDC_API_KEY"),),
}
_OPTIONAL_KEYS = {"YDC_API_KEY"}  # The tool works without it.
_WHISPER_OPTIONS = {
    "tiny": "Tiny (~78 MB, fastest)",
    "base": "Base (~148 MB, balanced)",
    "small": "Small (~486 MB, accurate)",
    "medium": "Medium (~1.5 GB, best accuracy)",
}
_REALTIME_VOICE_OPTIONS = {
    "alloy": "Alloy",
    "ash": "Ash",
    "ballad": "Ballad",
    "coral": "Coral",
    "echo": "Echo",
    "sage": "Sage",
    "shimmer": "Shimmer",
    "verse": "Verse",
    "marin": "Marin",
    "cedar": "Cedar",
}
_TTS_VOICE_OPTIONS = {
    "af_heart": "Heart (American Female)",
    "af_bella": "Bella (American Female)",
    "af_nicole": "Nicole (American Female)",
    "af_sarah": "Sarah (American Female)",
    "af_nova": "Nova (American Female)",
    "am_michael": "Michael (American Male)",
    "am_fenrir": "Fenrir (American Male)",
    "am_puck": "Puck (American Male)",
    "bf_emma": "Emma (British Female)",
    "bm_george": "George (British Male)",
}
_BUDDY_PERSONALITY_OPTIONS = {
    "warm_mystical": "Warm mystical",
    "calm_focus": "Calm focus",
    "playful_helper": "Playful helper",
    "quiet_guardian": "Quiet guardian",
    "curious_scholar": "Curious scholar",
}
_BUDDY_BUBBLE_OPTIONS = {
    "quiet": "Quiet",
    "normal": "Normal",
    "chatty": "Chatty",
}
_LOCAL_EMBEDDING_OPTIONS = {
    "qwen3-0.6b": "Qwen3 0.6B",
    "nomic-v1.5": "Nomic Embed Text v1.5",
    "mxbai-large-v1": "Mixedbread Embed Large v1",
}
_CLOUD_EMBEDDING_OPTIONS = {
    "openai:text-embedding-3-small": "OpenAI text-embedding-3-small",
    "openai:text-embedding-3-large": "OpenAI text-embedding-3-large",
    "google:gemini-embedding-001": "Google Gemini Embedding",
}
_LOCAL_EMBEDDING_METADATA = {
    "qwen3-0.6b": ("Qwen/Qwen3-Embedding-0.6B", 1024),
    "nomic-v1.5": ("nomic-ai/nomic-embed-text-v1.5", 768),
    "mxbai-large-v1": ("mixedbread-ai/mxbai-embed-large-v1", 1024),
}
_CLOUD_EMBEDDING_METADATA = {
    "openai:text-embedding-3-small": ("openai", "text-embedding-3-small", 1536),
    "openai:text-embedding-3-large": ("openai", "text-embedding-3-large", 3072),
    "google:gemini-embedding-001": ("google", "models/gemini-embedding-001", 3072),
}
_FILESYSTEM_OPERATIONS = (
    "read_file",
    "list_directory",
    "file_search",
    "write_file",
    "copy_file",
    "export_to_pdf",
    "move_file",
    "file_delete",
)
_GMAIL_DEFAULT_OPERATIONS = (
    "search_gmail",
    "get_gmail_message",
    "get_gmail_thread",
    "create_gmail_draft",
)
_CALENDAR_DEFAULT_OPERATIONS = (
    "get_current_datetime",
    "search_events",
    "create_calendar_event",
    "create_calendar_events",
    "update_calendar_event",
)
_X_READ_OPERATIONS = (
    "x_search",
    "x_read_tweet",
    "x_timeline",
    "x_mentions",
    "x_user_info",
)
_X_POST_OPERATIONS = ("x_post_tweet", "x_reply", "x_quote", "x_delete_tweet")
_X_ENGAGE_OPERATIONS = (
    "x_like",
    "x_unlike",
    "x_repost",
    "x_unrepost",
    "x_bookmark",
    "x_unbookmark",
)


def _read_json(path: Path, *, default: Any) -> Any:
    """Read one bounded JSON file and fail closed to the supplied default."""

    try:
        if not path.is_file() or path.stat().st_size > _MAX_FILE_BYTES:
            return default
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        return default
    return value


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _text(value: Any, maximum: int = 2048) -> str:
    return str(value or "")[:maximum]


def _strings(value: Any, *, allowed: tuple[str, ...] | None = None) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    items = [_text(item, 256) for item in value[:_MAX_ITEMS] if isinstance(item, str)]
    return [item for item in items if allowed is None or item in allowed]


def _choice_rows(values: Mapping[str, str]) -> list[dict[str, str]]:
    return [{"value": key, "label": label} for key, label in values.items()]


def _local_path_is_file(value: str) -> bool:
    normalized = value.replace("\\", "/")
    if normalized.startswith("//") or "://" in normalized:
        return False
    try:
        return Path(value).is_file()
    except OSError:
        return False


def _credential_status(name: str) -> dict[str, Any]:
    """Return display-safe credential metadata; never return the credential."""

    try:
        from row_bot.api_keys import key_status

        status = key_status(name)
    except Exception:
        status = {}
    return {
        "configured": status.get("configured") is True,
        "source": _text(status.get("source") or "none", 64),
        "fingerprint": _text(status.get("fingerprint"), 128),
    }


def _youcom_refused(fingerprint: str) -> bool:
    """Whether You.com refused this key when it was last used, as the loaded tool knows (a read never loads it)."""
    tool = sys.modules.get("row_bot.tools.youcom_search_tool")
    return tool is not None and tool.key_refused(fingerprint)


def _tool_documents(
    root: Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from row_bot import tool_configuration

    with tool_configuration.transaction():  # Never in the middle of a save, when it is briefly away (B408).
        raw = _mapping(_read_json(root / "tools_config.json", default={}))
    tools = (
        _mapping(raw.get("tools"))
        if isinstance(raw.get("tools"), Mapping)
        else {
            str(key): value
            for key, value in raw.items()
            if key not in {"tool_configs", "global"}
        }
    )
    return tools, _mapping(raw.get("tool_configs")), _mapping(raw.get("global"))


def _registered_tools() -> dict[str, dict[str, Any]]:
    """Inspect already-registered static metadata without constructing tools."""

    try:
        from row_bot.tools import registry

        records = registry.get_passive_tool_records()
    except Exception:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for raw in records[:_MAX_ITEMS]:
        if not isinstance(raw, Mapping):
            continue
        identity = _text(raw.get("id"), 256)
        if identity:
            result[identity] = dict(raw)
    return result


def _mac_permissions(runtime_state: str) -> dict[str, bool | str] | None:
    """Each macOS permission, read fresh, while setup waits for them; None otherwise (and off macOS)."""
    if runtime_state != "permission_missing":
        return None
    from row_bot.computer_use import mac_grants

    now = mac_grants.status()
    if now is None:
        return None
    asked = bool(mac_grants.asked())
    return {
        "accessibility": now.accessibility,
        "screen_recording": now.screen_recording,
        "restart_needed": now.restart_needed,
        "asked": asked,
        "can_restart": mac_grants.can_restart(),
        # Looked for only once a grant is still missing after the ask: macOS may have given it to that copy.
        "other_copy": mac_grants.other_copy() if asked and now.missing else "",
    }


def _browser_runtime_state() -> str:
    """Row-Bot's own Chromium, from its files only (no launch, no network): "installed" once the install
    finished, so Settings stops offering Install (G12)."""
    try:
        from row_bot.browser.runtime import check_managed_browser_runtime

        return "installed" if check_managed_browser_runtime().ready else "not_installed"
    except Exception:  # noqa: BLE001 - the browser extra may be missing; the state is then unknown
        return "cached_unknown"


def _enabled(
    tool_id: str,
    saved: Mapping[str, Any],
    registered: Mapping[str, Mapping[str, Any]],
) -> bool | None:
    if isinstance(saved.get(tool_id), bool):
        return bool(saved[tool_id])
    value = registered.get(tool_id, {}).get("enabled")
    return value if isinstance(value, bool) else None


def _buddy_pack_rows(root: Path, selected_id: str) -> list[dict[str, Any]]:
    """Read value-only Buddy manifests without importing Hatch or media owners."""

    try:
        from row_bot.runtime_paths import static_dir

        bases = (static_dir() / "buddy" / "builtins", root / "buddy" / "packs")
    except Exception:
        bases = (root / "buddy" / "packs",)
    pack_dirs: dict[str, Path] = {}
    for base in bases:
        try:
            children = sorted(base.iterdir(), key=lambda item: item.name.casefold())
        except OSError:
            continue
        for child in children[: _MAX_ITEMS + 1]:
            if (
                child.is_dir()
                and len(child.name) <= 128
                and all(char.isalnum() or char in "-_" for char in child.name)
            ):
                pack_dirs[child.name] = child
    rows: list[dict[str, Any]] = []
    for pack_id, directory in sorted(pack_dirs.items()):
        manifest = _mapping(_read_json(directory / "manifest.json", default={}))
        runtime = _text(manifest.get("runtime"), 64)
        if runtime not in {"living", "orb", "generated_still", "generated_motion_pack"}:
            runtime = (
                "living"
                if manifest.get("rig") or (directory / "rig.json").is_file()
                else "generated_motion_pack"
                if isinstance(manifest.get("clips"), Mapping)
                else "generated_still"
            )
        clips = _mapping(manifest.get("clips"))
        preview_name = _text(
            manifest.get("preview")
            or manifest.get("preview_path")
            or (manifest.get("art") if runtime == "living" else None)
            or ("art.png" if runtime == "living" else "preview.png"),
            512,
        )
        preview_leaf = Path(preview_name)
        preview = (
            directory / preview_name
            if preview_name
            and not preview_leaf.is_absolute()
            and ".." not in preview_leaf.parts
            else None
        )
        preview_available = bool(preview and _local_path_is_file(str(preview)))
        status = "available"
        message = "Ready"
        if not preview_available:
            status, message = "unavailable", "still image is missing or empty"
        elif runtime == "living" and not all(
            _local_path_is_file(str(directory / _text(manifest.get(key) or default, 512)))
            for key, default in (("art", "art.png"), ("rig", "rig.json"))
        ):
            status, message = "unavailable", "art or rig is missing"
        name = _text(manifest.get("name") or "Buddy", 256).strip()
        if name.casefold().startswith("buddy "):
            name = name[6:].strip()
        rows.append(
            {
                "pack_id": pack_id,
                "name": name or "Default",
                "version": _text(manifest.get("version") or "1.0.0", 64),
                # The Minimal look's orb is drawn live too. This list only names it, and a page 5.5.1
                # left open across the update refuses a runtime it doesn't know, with the whole answer.
                "runtime": "living" if runtime == "orb" else runtime,
                "status": status,
                "message": message,
                "motion_clip_count": len(clips),
                "preview_available": preview_available,
                "selected": pack_id == selected_id,
            }
        )
    return rows[:_MAX_ITEMS]


def _buddy(root: Path) -> dict[str, Any]:
    path = root / "buddy_config.json"
    raw = _read_json(path, default={})
    available = not path.exists() or isinstance(raw, Mapping)
    config = _mapping(raw)
    placement = _text(config.get("placement"), 32)
    if placement not in {"docked", "desktop"}:
        placement = (
            "desktop"
            if config.get("desktop_enabled") is True
            or _text(config.get("mode"), 32) == "desktop"
            else "docked"
        )
    personality = _text(config.get("personality") or "warm_mystical", 64)
    if personality not in _BUDDY_PERSONALITY_OPTIONS:
        personality = "warm_mystical"
    bubbles = _text(config.get("bubble_verbosity") or "normal", 32)
    if bubbles not in _BUDDY_BUBBLE_OPTIONS:
        bubbles = "normal"
    from row_bot.buddy.config import DEFAULT_PACK_ID

    pack_id = _text(config.get("pack_id") or DEFAULT_PACK_ID, 128)
    packs = _buddy_pack_rows(root, pack_id)
    if packs and not any(item["selected"] for item in packs):
        pack_id = packs[0]["pack_id"]
        packs[0]["selected"] = True
    visible = config.get("visible", config.get("enabled", True)) is not False
    enabled = config.get("enabled", visible) is not False
    return {
        "availability": "available" if available else "unavailable",
        "enabled": enabled,
        "visible": visible,
        "placement": placement,
        "collapsed": config.get("collapsed") is True and placement == "desktop",
        "personality": personality,
        "personality_description": _text(
            config.get("personality_description")
            or "Warm, curious, encouraging, and not too chatty.",
            200,
        ),
        "bubble_verbosity": bubbles,
        "hatch_prompt": _text(
            config.get("hatch_prompt")
            or config.get("hatch_generation_prompt")
            or "A cute tiny mystical coding familiar for Row-Bot",
            4096,
        ),
        "pack_id": pack_id,
        "personality_options": _choice_rows(_BUDDY_PERSONALITY_OPTIONS),
        "bubble_options": _choice_rows(_BUDDY_BUBBLE_OPTIONS),
        "packs": packs,
    }


def _whisper_installed(size: str) -> bool:
    from row_bot.voice import whisper_installed

    try:
        return whisper_installed(size)
    except OSError:
        return False


def _live_providers() -> list[dict[str, Any]]:
    """Each Live voice front, its price and whether its provider key is saved (never the key)."""
    try:
        from row_bot.voice.live_voice import live_voice_readiness

        return live_voice_readiness()
    except Exception:
        from row_bot.voice.live_voice import live_voice_rows

        return live_voice_rows({})


def _voice_language(runtime: Mapping[str, Any], local: Mapping[str, Any], chosen: str) -> dict[str, Any]:
    """Settings › Voice › Language: the choices, Kokoro's voices for other languages, and a plain notice
    for each engine in use that can't understand the language chosen (or the one it keeps hearing)."""
    from row_bot.voice import languages

    engines = {
        languages.WHISPER_ENGINE: "Whisper",
        languages.SENSEVOICE_ENGINE: "SenseVoice",
    }
    notices = []
    uses = [("dictation", "runtime.dictation_model", _text(runtime.get("dictation_model") or "local-whisper", 128))]
    if (runtime.get("talk_provider") or "local") == "local":
        uses.insert(0, ("talk", "runtime.talk_model", _text(runtime.get("talk_model") or "local-whisper", 128)))
    for use, field, engine in uses:
        understood = languages.engine_languages(engine)
        if understood is None:
            continue
        heard = chosen == languages.AUTO
        language = languages.heard_often(understood) if heard else chosen
        if language is None or language in understood:
            continue
        from row_bot.voice import speech_models

        model = speech_models.by_engine(engine)
        others = ["Whisper"]
        if (engine != languages.SENSEVOICE_ENGINE and _text(local.get("sensevoice_model_path"))
                and language in languages.SENSEVOICE_LANGUAGES):
            others.append("SenseVoice")
        notices.append({
            "use": use,
            "engine": model.name if model is not None else engines.get(engine, engine),
            "understands": [languages.name(code) for code in sorted(understood)],
            "language": language,
            "language_label": languages.name(language),
            "heard": heard,
            "alternatives": others,
            "switch_field": field,
            "switch_value": languages.WHISPER_ENGINE,
        })
    return {
        "options": [{"value": languages.AUTO, "label": "Detect automatically"},
                    *sorted(({"value": code, "label": label} for code, label in languages.LANGUAGES.items()),
                            key=lambda row: row["label"])],
        # What the chosen voice speaks: a cloud voice with its key saved, else Kokoro.
        "spoken": sorted(_spoken_languages(runtime)),
        "voice_options": [
            {"language": language, "label": languages.name(language), "options": _choice_rows(voices)}
            for language, voices in languages.KOKORO_VOICES.items()
        ],
        "notices": notices,
    }


def _spoken_languages(runtime: Mapping[str, Any]) -> frozenset[str]:
    from row_bot.voice import cloud_speech, languages

    found = cloud_speech.option(str(runtime.get("speech_output_provider") or ""), "speak")
    if found is not None and cloud_speech.key_saved(found):
        return found.speaks
    return languages.KOKORO_LANGUAGES


def _cloud_labels(part: str) -> dict[str, str]:
    from row_bot.voice import cloud_speech

    return {option.id: option.label for option in cloud_speech.OPTIONS if option.part == part}


def _cloud_speech(runtime: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each cloud speech option, its price and whether its key is saved (never the key)."""
    from row_bot.voice import cloud_speech
    from row_bot.voice.runtime import VoiceRuntimeSettings, cloud_voice_settings

    return cloud_speech.rows(VoiceRuntimeSettings(**cloud_voice_settings(dict(runtime))), _credential_status)


def _voice(root: Path) -> dict[str, Any]:
    from row_bot.voice.runtime import talk_and_realtime

    runtime = _mapping(_read_json(root / "voice_runtime_settings.json", default={}))
    # An older file's "Listen with: OpenAI Realtime" reads as listening locally (its model kept for Live voice).
    runtime = {**runtime, **talk_and_realtime(dict(runtime))}
    local = _mapping(_read_json(root / "voice_settings.json", default={}))
    tts = _mapping(_read_json(root / "tts_settings.json", default={}))
    whisper = _text(local.get("whisper_model") or "small", 32)
    if whisper not in _WHISPER_OPTIONS:
        whisper = "small"
    realtime_voice = _text(runtime.get("realtime_voice") or "marin", 32)
    if realtime_voice not in _REALTIME_VOICE_OPTIONS:
        realtime_voice = "marin"
    tts_voice = _text(tts.get("voice") or "af_heart", 32)
    if tts_voice not in _TTS_VOICE_OPTIONS:
        tts_voice = "af_heart"
    try:
        speed = max(0.5, min(2.0, float(tts.get("speed", 1.0))))
    except (TypeError, ValueError):
        speed = 1.0
    from row_bot.data_paths import downloads_dir
    from row_bot.voice import languages

    kokoro = downloads_dir() / "kokoro"

    speech_language = languages.setting(runtime.get("speech_language"))
    picked = _mapping(tts.get("language_voices"))
    language_voices = {
        language: picked.get(language) if picked.get(language) in voices else languages.KOKORO_PRESETS[language]
        for language, voices in languages.KOKORO_VOICES.items()
    }
    return {
        "availability": "available",
        "runtime": {
            "talk_provider": _text(runtime.get("talk_provider") or "local", 64),
            "talk_model": _text(runtime.get("talk_model") or "local-whisper", 128),
            "dictation_provider": _text(
                runtime.get("dictation_provider") or "local", 64
            ),
            "dictation_model": _text(
                runtime.get("dictation_model") or "local-whisper", 128
            ),
            "speech_output_provider": _text(
                runtime.get("speech_output_provider") or "local", 64
            ),
            "speech_output_model": _text(
                runtime.get("speech_output_model") or "local-kokoro", 128
            ),
            "realtime_model": _text(runtime["realtime_model"], 128),
            "realtime_voice": realtime_voice,
            "captions_enabled": runtime.get("captions_enabled") is not False,
            "turn_eagerness": runtime.get("turn_eagerness")
            if runtime.get("turn_eagerness") in {"relaxed", "normal", "eager"}
            else "normal",
            "push_to_talk": runtime.get("push_to_talk") is True,
            "speech_language": speech_language,
            "wake_word": runtime.get("wake_word") is True,
        },
        "local": {
            "whisper_model": whisper,
            "whisper_installed": _whisper_installed(whisper),
            "sensevoice_path_configured": bool(
                _text(local.get("sensevoice_model_path"))
            ),
            "runtime_state": "cached_unknown",
        },
        "tts": {
            "installed": (kokoro / "kokoro-v1.0.fp16.onnx").is_file()
            and (kokoro / "voices-v1.0.bin").is_file(),
            "voice": tts_voice,
            "speed": speed,
            "language_voices": language_voices,
        },
        "language": _voice_language(runtime, local, speech_language),
        "live_providers": _live_providers(),
        "cloud_speech": _cloud_speech(runtime),
        "talk_providers": _choice_rows(
            {"local": "Local", **_cloud_labels("listen")}
        ),
        "dictation_providers": _choice_rows({"local": "Local"}),
        "speech_output_providers": _choice_rows({"local": "Local", **_cloud_labels("speak")}),
        "whisper_options": _choice_rows(_WHISPER_OPTIONS),
        "realtime_voice_options": _choice_rows(_REALTIME_VOICE_OPTIONS),
        "tts_voice_options": _choice_rows(_TTS_VOICE_OPTIONS),
        "say_to_run": _say_to_run(),
    }


def _say_to_run() -> list[dict[str, str]]:
    """Every Say to run phrase, each with the item it runs and why it does nothing now."""
    from row_bot.voice.phrases import in_use

    return [{"phrase": phrase.text[:256], "kind": phrase.kind, "item_id": phrase.item_id,
             "name": phrase.name[:256], "icon": phrase.icon[:32], "reason": phrase.reason}
            for phrase in in_use()[:600]]


def _system(
    root: Path,
    tools: Mapping[str, Any],
    tool_configs: Mapping[str, Any],
    registered: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    filesystem = _mapping(tool_configs.get("filesystem"))
    shell = _mapping(tool_configs.get("shell"))
    routes = _mapping(_read_json(root / "access_routes.json", default={}))
    channel_config = _mapping(_read_json(root / "channels_config.json", default={}))
    tunnel = _mapping(channel_config.get("tunnel"))
    raw_main_app_enabled = tunnel.get("tunnel_main_app")
    from row_bot.app_port import get_app_port
    from row_bot.tunnel import tunnel_manager

    main_app_url = tunnel_manager.get_url(get_app_port())
    tunnel_runtime = tunnel_manager.runtime_state()
    user = _mapping(_read_json(root / "user_config.json", default={}))
    cua = _mapping(_read_json(root / "computer_use_settings.json", default={}))
    from row_bot.computer_use.readiness import install_note, readiness
    import platform

    cua_state = readiness(enabled=bool(_enabled("computer_use", tools, registered)))
    cua_platform = platform.system().casefold()
    permissions = _mac_permissions(cua_state.code.value)
    log_level = _text(user.get("file_log_level") or "INFO", 16).upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        log_level = "INFO"
    workspace = _text(filesystem.get("workspace_root"), 4096)
    from row_bot.application.workspace_notice import in_use_words
    from row_bot.data_paths import workspace_now

    used = workspace_now(workspace, for_a_page=True)
    selected_ops = _strings(
        filesystem.get("selected_operations"), allowed=_FILESYSTEM_OPERATIONS
    )
    if not selected_ops:
        selected_ops = list(_FILESYSTEM_OPERATIONS)
    listen_mode = _text(routes.get("listen_mode") or "local_only", 32)
    if listen_mode not in {"local_only", "local_network"}:
        listen_mode = "local_only"
    configured_origins = _strings(routes.get("configured_origins"))
    return {
        "availability": "available",
        "workspace": {
            "label": Path(workspace).name if workspace else "",
            "configured": bool(workspace),
            "exists": not used.missing,
            # Where Row-Bot works now: the chosen folder, else (none chosen, or it isn't there) its own.
            "in_use": in_use_words(used),
        },
        "shell": {
            "available": "shell" in registered or "shell" in tools,
            "enabled": _enabled("shell", tools, registered),
            "blocked_patterns": _text(shell.get("blocked_commands"), 4096),
            "allow_data_folder": shell.get("allow_data_folder") is True,
        },
        "browser": {
            "available": "browser" in registered or "browser" in tools,
            "enabled": _enabled("browser", tools, registered),
            "runtime_state": _browser_runtime_state(),
        },
        "computer_use": {
            "available": "computer_use" in registered or "computer_use" in tools,
            "enabled": _enabled("computer_use", tools, registered),
            "screen_actions_available": True,
            "platform": "macos"
            if cua_platform == "darwin"
            else "windows"
            if cua_platform == "windows"
            else "unsupported",
            "system_binary_configured": cua.get("allow_system_cua") is True
            and bool(_text(cua.get("system_cua_path"))),
            "runtime_state": cua_state.code.value,
            "status_message": cua_state.message[:256],
            "remediation": cua_state.remediation[:256],
            "install_note": install_note(),
            # Left out, not null: a page 5.5.1 left open across the update refuses a field it doesn't know.
            **({"mac_permissions": permissions} if permissions else {}),
        },
        "file_operations": {
            "available": "filesystem" in registered or "filesystem" in tools,
            "enabled": _enabled("filesystem", tools, registered),
            "selected": selected_ops,
            "options": list(_FILESYSTEM_OPERATIONS),
        },
        "tunnel": {
            "provider": _text(tunnel.get("provider") or "ngrok", 64),
            "credential": _credential_status("NGROK_AUTHTOKEN"),
            "runtime_state": tunnel_runtime["runtime_state"],
            "active_count": tunnel_runtime["active_count"],
            "last_error": _text(tunnel_runtime["last_error"], 500) if tunnel_runtime["last_error"] else None,
            "main_app_enabled": raw_main_app_enabled is True
            or isinstance(raw_main_app_enabled, list)
            and bool(raw_main_app_enabled)
            and raw_main_app_enabled[0] is True,
            "main_app_url": _text(main_app_url, 512) if main_app_url else None,
        },
        "remote_access": {
            "listen_mode": listen_mode,
            "configured_origins": configured_origins,
            "host_admission_managed_externally": "ROW_BOT_ALLOWED_HOSTS" in os.environ,
            "tailscale_state": "not_checked",
        },
        "mobile_access": _mobile_access(root),
        "logging": {
            "level": log_level,
            "directory_available": (root / "logs").is_dir(),
        },
        # The company that runs this Row-Bot, from its reviewed entry (H13); None when none is known.
        "hosted_by": _hosted_by(),
        "memory": _server_memory(),
    }


def _hosted_by() -> dict[str, Any] | None:
    """The host's reviewed entry (H13), with its trial words while the server has a trial's memory (A4)."""
    host = hosted_by()
    if host is None:
        return None
    return {**host.to_public_dict(), "trial": trial(host, server_memory.limit_bytes())}


def _server_memory() -> dict[str, int] | None:
    """The server's memory limit and use now (H12), for the host card (U5); None without a limit."""
    limit = server_memory.limit_bytes()
    used = server_memory.working_set_bytes() if limit is not None else None
    return None if limit is None or used is None else {"limit_bytes": limit, "used_bytes": used}


def _mobile_access(root: Path) -> dict[str, Any]:
    path = root / "mobile.db"
    if not path.is_file():
        return {"availability": "missing", "active_devices": 0, "active_sessions": 0}
    try:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=1)
        try:
            connection.execute("PRAGMA query_only = ON")
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if not {"access_devices", "access_sessions"}.issubset(tables):
                return {
                    "availability": "unavailable",
                    "active_devices": 0,
                    "active_sessions": 0,
                }
            # Counted as Settings › Devices lists them: still signed in (a session not
            # signed out or run out), and never this computer's own windows (F7).
            from datetime import datetime, timezone

            from row_bot.access.service import THIS_COMPUTER_ROUTE

            live = (
                "FROM access_sessions s JOIN access_devices d ON d.id = s.device_id "
                "WHERE s.revoked_at IS NULL AND d.revoked_at IS NULL "
                "AND COALESCE(d.access_route, '') != ? AND s.expires_at > ?"
            )
            now = datetime.now(timezone.utc).isoformat()
            devices = int(
                connection.execute(
                    f"SELECT COUNT(DISTINCT d.id) {live}", (THIS_COMPUTER_ROUTE, now)
                ).fetchone()[0]
            )
            sessions = int(
                connection.execute(
                    f"SELECT COUNT(*) {live}", (THIS_COMPUTER_ROUTE, now)
                ).fetchone()[0]
            )
        finally:
            connection.close()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return {
            "availability": "unavailable",
            "active_devices": 0,
            "active_sessions": 0,
        }
    return {
        "availability": "available",
        "active_devices": max(0, devices),
        "active_sessions": max(0, sessions),
    }


def _tracker(
    root: Path,
    tools: Mapping[str, Any],
    registered: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    result = {
        "availability": "missing",
        "tool_available": "tracker" in registered or "tracker" in tools,
        "enabled": _enabled("tracker", tools, registered),
        "items": [],
        "total_entries": 0,
    }
    path = root / "tracker" / "tracker.db"
    if not path.is_file():
        return result
    try:
        connection = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1
        )
        try:
            connection.execute("PRAGMA query_only = ON")
            rows = connection.execute(
                """
                SELECT t.id, t.name, t.type, t.unit, t.icon, COUNT(e.id), MAX(e.timestamp)
                  FROM trackers AS t
             LEFT JOIN entries AS e ON e.tracker_id = t.id
              GROUP BY t.id, t.name, t.type, t.unit, t.icon
              ORDER BY t.name COLLATE NOCASE
                 LIMIT ?
                """,
                (_MAX_ITEMS,),
            ).fetchall()
            total_entries = int(
                connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            )
        finally:
            connection.close()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        result["availability"] = "unavailable"
        return result
    result.update(
        availability="available",
        total_entries=max(0, total_entries),
        items=[
            {
                "tracker_id": _text(row[0], 128),
                "name": _text(row[1], 256),
                "kind": _text(row[2], 64),
                "unit": _text(row[3], 64) or None,
                "icon": _text(row[4], 64) or None,
                "entry_count": max(0, int(row[5] or 0)),
                "last_event_at": _text(row[6], 80) or None,
            }
            for row in rows
        ],
    )
    return result


_TRACKER_ENTRY_LIMIT = 50


def read_tracker_entries(
    tracker_id: str, *, validate: Callable[[], None] = lambda: None
) -> dict[str, Any]:
    """One saved tracker's newest entries: read-only, bounded, no paths."""

    if not isinstance(tracker_id, str) or not 1 <= len(tracker_id) <= 128:
        raise ValueError("not_found")
    validate()
    path = get_row_bot_data_dir(create=False).absolute() / "tracker" / "tracker.db"
    if not path.is_file():
        raise ValueError("not_found")
    found = False
    total = 0
    rows: list[Any] = []
    try:
        connection = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1
        )
        try:
            connection.execute("PRAGMA query_only = ON")
            found = (
                connection.execute(
                    "SELECT 1 FROM trackers WHERE id = ?", (tracker_id,)
                ).fetchone()
                is not None
            )
            if found:
                total = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM entries WHERE tracker_id = ?",
                        (tracker_id,),
                    ).fetchone()[0]
                )
                rows = connection.execute(
                    """
                    SELECT timestamp, value, notes
                      FROM entries
                     WHERE tracker_id = ?
                  ORDER BY timestamp DESC, rowid DESC
                     LIMIT ?
                    """,
                    (tracker_id, _TRACKER_ENTRY_LIMIT),
                ).fetchall()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        raise ValueError("settings_unavailable") from None
    if not found:
        raise ValueError("not_found")
    validate()
    return {
        "schema_version": 1,
        "tracker_id": tracker_id,
        "total": max(0, total),
        "items": [
            {
                "at": _text(row[0], 80),
                "value": _text(row[1], 256),
                "note": _text(row[2], 1024) or None,
            }
            for row in rows
        ],
    }


def _knowledge(
    root: Path,
    tools: Mapping[str, Any],
    registered: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Read the memory-graph summary without initializing its owner."""

    result = {
        "availability": "missing",
        "memory_available": "memory" in registered or "memory" in tools,
        "memory_enabled": _enabled("memory", tools, registered),
        "entities": 0,
        "relations": 0,
        "entity_types": [],
        "connected_components": 0,
        "largest_component": 0,
        "isolated_entities": 0,
        "status_counts": {
            "active": 0,
            "needs_review": 0,
            "superseded": 0,
            "archived": 0,
        },
    }
    path = root / "memory.db"
    if not path.is_file():
        return result
    try:
        connection = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1
        )
        try:
            connection.execute("PRAGMA query_only = ON")
            deadline = time.monotonic() + _GRAPH_QUERY_SECONDS
            steps = 0

            def interrupted() -> bool:
                nonlocal steps
                steps += 1000
                return steps >= _MAX_GRAPH_QUERY_STEPS or time.monotonic() >= deadline

            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _MAX_FILE_BYTES)
            connection.set_progress_handler(interrupted, 1000)
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if not {"entities", "relations"}.issubset(tables):
                result["availability"] = "unavailable"
                return result
            entity_count = int(
                connection.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
            )
            relation_count = int(
                connection.execute("SELECT COUNT(*) FROM relations").fetchone()[0]
            )
            type_rows = connection.execute(
                """SELECT substr(COALESCE(entity_type, 'unknown'), 1, 64), COUNT(*)
                   FROM entities GROUP BY substr(COALESCE(entity_type, 'unknown'), 1, 64)
                   ORDER BY substr(COALESCE(entity_type, 'unknown'), 1, 64)
                   LIMIT ?""",
                (_MAX_ITEMS + 1,),
            ).fetchall()
            entity_columns = {
                str(row[1])
                for row in connection.execute('PRAGMA table_xinfo("entities")')
            }
            status_counts = {
                "active": entity_count,
                "needs_review": 0,
                "superseded": 0,
                "archived": 0,
            }
            if "properties" in entity_columns:
                status_rows = connection.execute(
                    """SELECT CASE
                               WHEN json_valid(properties) AND lower(json_extract(properties, '$.status'))
                                    IN ('active', 'needs_review', 'superseded', 'archived')
                               THEN lower(json_extract(properties, '$.status'))
                               ELSE 'active'
                              END, COUNT(*)
                         FROM entities GROUP BY 1"""
                ).fetchall()
                status_counts = {
                    "active": 0,
                    "needs_review": 0,
                    "superseded": 0,
                    "archived": 0,
                }
                for status, count in status_rows:
                    status_counts[str(status)] = max(0, int(count))
            result.update(
                entities=max(0, entity_count),
                relations=max(0, relation_count),
                entity_types=[
                    {"kind": _text(kind or "unknown", 64), "count": max(0, int(count))}
                    for kind, count in type_rows[:_MAX_ITEMS]
                ],
                status_counts=status_counts,
            )
            if (
                entity_count > _MAX_GRAPH_COMPONENT_ENTITIES
                or relation_count > _MAX_GRAPH_COMPONENT_RELATIONS
                or len(type_rows) > _MAX_ITEMS
            ):
                result["availability"] = "unavailable"
                return result
            entity_rows = connection.execute(
                "SELECT substr(id, 1, 129) FROM entities"
            ).fetchall()
            relation_rows = connection.execute(
                "SELECT substr(source_id, 1, 129), substr(target_id, 1, 129) "
                "FROM relations"
            ).fetchall()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        result["availability"] = "unavailable"
        return result

    identifiers = {_text(row[0], 128) for row in entity_rows if _text(row[0], 128)}
    parents = {identifier: identifier for identifier in identifiers}
    sizes = {identifier: 1 for identifier in identifiers}

    def find(identifier: str) -> str:
        while parents[identifier] != identifier:
            parents[identifier] = parents[parents[identifier]]
            identifier = parents[identifier]
        return identifier

    for source, target in relation_rows:
        source_id, target_id = _text(source, 128), _text(target, 128)
        if source_id not in parents or target_id not in parents:
            continue
        source_root, target_root = find(source_id), find(target_id)
        if source_root == target_root:
            continue
        if sizes[source_root] < sizes[target_root]:
            source_root, target_root = target_root, source_root
        parents[target_root] = source_root
        sizes[source_root] += sizes[target_root]
    component_sizes = [
        sizes[identifier] for identifier in parents if find(identifier) == identifier
    ]
    result.update(
        availability="available",
        connected_components=len(component_sizes),
        largest_component=max(component_sizes, default=0),
        isolated_entities=sum(1 for size in component_sizes if size == 1),
    )
    return result


def _wiki_folder(root: Path, config: Mapping[str, Any]) -> tuple[str, str, Path | None]:
    vault_path = _text(config.get("vault_path") or str(root / "vault"), 4096)
    normalized = vault_path.replace("\\", "/")
    if normalized.startswith("//") or "://" in normalized:
        return vault_path, "not_local", None
    vault = Path(vault_path)
    try:
        return vault_path, "available" if vault.is_dir() else "missing", vault
    except OSError:
        return vault_path, "unavailable", vault


def read_wiki_copies(*, validate: Callable[[], None]) -> dict[str, Any]:
    """Copies in the vault that hold a person's own text their article lost before 5.6. A read of its own, made by
    the Wiki vault section alone: the first look opens every copy, which can take a minute in an old vault."""
    from row_bot.wiki_vault import older_own_copies

    validate()
    root = get_row_bot_data_dir(create=False)
    _, state, vault = _wiki_folder(root, _mapping(_read_json(root / "wiki_config.json", default={})))
    found = older_own_copies(vault) if vault is not None and state == "available" else []
    validate()
    return {"schema_version": 1, "older": {
        "folder": "wiki/.row-bot-recovery",
        "count": len(found),
        "items": [{"article": _text(article, 512), "file": _text(name, 128)} for article, name in found[:50]],
    } if found else None, "notes": _wiki_kept_notes()}


def _wiki(root: Path) -> dict[str, Any]:
    path = root / "wiki_config.json"
    raw = _read_json(path, default={})
    available = not path.exists() or isinstance(raw, Mapping)
    config = _mapping(raw)
    vault_path, path_state, vault = _wiki_folder(root, config)
    articles = conversations = 0
    if vault is not None and path_state == "available":
        try:
            wiki_dir = vault / "wiki"
            if wiki_dir.is_dir():
                from row_bot.wiki_vault import articles_in

                articles = articles_in(wiki_dir)
            conversations_dir = vault / "conversations"
            if conversations_dir.is_dir():
                conversations = sum(1 for _item in conversations_dir.rglob("*.md"))
        except OSError:
            path_state = "unavailable"
            articles = conversations = 0
    return {
        "availability": "available" if available else "unavailable",
        "enabled": config.get("enabled") is True,
        "vault_path": vault_path,
        "path_state": path_state,
        "articles": articles,
        "conversations": conversations,
        "tidy": _wiki_tidy(vault) if vault is not None and path_state == "available" else None,
    }


def _wiki_tidy(vault: Path) -> dict[str, Any] | None:
    """The vault's one-time naming tidy, as its ownership manifest records it."""
    manifest = _mapping(_read_json(vault / "wiki" / ".row-bot-ownership.json", default={}))
    report = _mapping(manifest.get("tidy"))
    moved = report.get("moved") if isinstance(report.get("moved"), list) else []
    review = report.get("review") if isinstance(report.get("review"), list) else []
    tidied = report.get("tidied") if type(report.get("tidied")) is int and report["tidied"] >= 0 else 0
    if not (tidied or moved or review):
        return None
    return {
        "date": _text(report.get("date"), 32),
        "tidied": tidied,
        "moved": len(moved),
        "folder": _text(report.get("folder"), 512),
        "review": [_text(_mapping(item).get("relative"), 512) for item in review[:50]],
    }


def _wiki_kept_notes() -> dict[str, Any] | None:
    """Files with a person's own notes from memories deleted since, in the vault and any folder used before."""
    from row_bot.wiki_vault import kept_notes

    try:
        found = kept_notes()
    except (OSError, ValueError, sqlite3.Error):
        logging.getLogger(__name__).warning("The kept wiki notes couldn't be listed", exc_info=True)
        return None
    if not found:
        return None
    return {
        "count": len(found),
        "items": [{"id": item.id, "name": _text(item.name, 256), "folder": _text(item.folder, 512),
                   "file": _text(item.file, 256), "whole": item.whole} for item in found[:50]],
    }


def _processing_model(root: Path) -> str | None:
    value = _mapping(_read_json(root / "document_processing.json", default={})).get("model")
    if isinstance(value, str) and len(value) <= 512 and value.startswith("model:"):
        from row_bot.providers.selection import parse_model_ref

        if parse_model_ref(value) is not None:
            return value
    return None


def read_document_processing_model() -> str | None:
    """The model picked for document processing; None follows the conversation (U45)."""
    from row_bot.data_paths import get_row_bot_data_dir

    return _processing_model(get_row_bot_data_dir(create=False))


def has_documents(root: Path) -> bool:
    """Whether Knowledge holds documents the person added; also when the list can't be read."""
    markers = _read_json(root / "processed_files.json", default=[])
    names = {item for item in markers if isinstance(item, str)} if isinstance(markers, list) else set()
    return _searchable_documents(root, names) != 0


def _searchable_documents(root: Path, legacy_names: set[str]) -> int | None:
    """Documents search can find: saved records not removed, plus legacy markers no record replaced (B329).

    The document list reads the same records; the legacy marker file alone undercounted to zero.
    """
    path = root / "document_ingestion" / "jobs.db"
    if not path.is_file():
        return len(legacy_names)
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            connection.execute("PRAGMA query_only = ON")
            tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "document_records" not in tables:
                return len(legacy_names)
            removed = (
                "AND NOT EXISTS (SELECT 1 FROM document_removals d WHERE d.target = r.document_id"
                " AND json_extract(d.result, '$.status') = 'complete')"
                if "document_removals" in tables else ""
            )
            names = [
                str(row[0])
                for row in connection.execute(f"SELECT r.original_name FROM document_records r WHERE 1 {removed}")
            ]
            return len(names) + len(legacy_names - set(names))
        finally:
            connection.close()
    except (sqlite3.Error, OSError, ValueError):
        return None


def _documents(root: Path) -> dict[str, Any]:
    config = _mapping(_read_json(root / "embedding_config.json", default={}))
    provider = _text(config.get("provider") or "local", 16)
    if provider not in {"local", "cloud"}:
        provider = "local"
    local_model = _text(config.get("local_model") or "mxbai-large-v1", 128)
    if local_model not in _LOCAL_EMBEDDING_OPTIONS:
        local_model = "mxbai-large-v1"
    cloud_model = _text(
        config.get("cloud_model") or "openai:text-embedding-3-small", 128
    )
    if cloud_model not in _CLOUD_EMBEDDING_OPTIONS:
        cloud_model = "openai:text-embedding-3-small"
    dimension = config.get("dimension")
    if not isinstance(dimension, int) or isinstance(dimension, bool) or dimension <= 0:
        dimension = None
    marker_value = _read_json(root / "processed_files.json", default=[])
    indexed_documents: int | None
    if (
        isinstance(marker_value, list)
        and len(marker_value) <= _MAX_DOCUMENT_MARKERS
        and all(isinstance(item, str) for item in marker_value)
    ):
        saved = _searchable_documents(root, set(marker_value))
        indexed_documents = None if saved is None else saved
    else:
        indexed_documents = None
    active_model = local_model if provider == "local" else cloud_model
    active_embedding = (
        f"{(_LOCAL_EMBEDDING_OPTIONS if provider == 'local' else _CLOUD_EMBEDDING_OPTIONS)[active_model]} "
        f"({provider})"
    )
    normalized_config = {
        "provider": provider,
        "local_model": local_model,
        "cloud_model": cloud_model,
        "dimension": dimension,
        "auto_unload": config.get("auto_unload") is True,
    }
    document_vectors = _document_vector_status(root, normalized_config)
    local_runtime = _local_embedding_status(normalized_config)
    memory_index = _with_changed_model(root, normalized_config, memory_index_status(
        root / "memory.db", model=local_runtime if provider == "local" else None))
    return {
        "availability": "available",
        # "" follows the conversation's model (the picker's first choice).
        "processing_model": _processing_model(root) or "",
        "indexed_documents": indexed_documents,
        "active_embedding": active_embedding,
        "document_vectors": document_vectors,
        "local_runtime": local_runtime,
        "memory_index": memory_index,
        "embedding": {
            "provider": provider,
            "local_model": local_model,
            "cloud_model": cloud_model,
            "dimension": dimension,
            "auto_unload": config.get("auto_unload") is True,
            "runtime_state": "cached_unknown",
            "local_options": _choice_rows(_LOCAL_EMBEDDING_OPTIONS),
            "cloud_options": _choice_rows(_CLOUD_EMBEDDING_OPTIONS),
        },
    }


def _active_embedding_metadata(config: Mapping[str, Any]) -> dict[str, Any]:
    provider = str(config["provider"])
    if provider == "local":
        model, default_dimension = _LOCAL_EMBEDDING_METADATA[str(config["local_model"])]
        metadata_provider = "local"
    else:
        metadata_provider, model, default_dimension = _CLOUD_EMBEDDING_METADATA[
            str(config["cloud_model"])
        ]
    requested_dimension = config.get("dimension")
    dimension = (
        min(int(requested_dimension), default_dimension)
        if isinstance(requested_dimension, int)
        and not isinstance(requested_dimension, bool)
        and requested_dimension > 0
        else default_dimension
    )
    return {
        "version": 1,
        "provider": metadata_provider,
        "model": model,
        "dimension": dimension,
        "normalize": True,
    }


def _document_vector_status(root: Path, config: Mapping[str, Any]) -> dict[str, str]:
    """Read document index metadata without loading vectors or a model."""

    index_root = root / "document_index"
    corpus_path = index_root / "manifest.json"
    legacy_root = root / "vector_store"
    try:
        corpus_exists = corpus_path.is_file()
        legacy_exists = legacy_root.exists()
    except OSError:
        return {
            "state": "unavailable",
            "detail": "Row-Bot couldn't read the document index.",
        }
    if not corpus_exists and not legacy_exists:
        return {
            "state": "current",
            "detail": "No document is indexed with another search model.",
        }
    active = _active_embedding_metadata(config)
    stale = False
    partial = False
    if corpus_exists:
        corpus = _read_json(corpus_path, default=None)
        if not isinstance(corpus, Mapping) or not isinstance(
            corpus.get("documents"), list
        ):
            return {
                "state": "unavailable",
                "detail": "Row-Bot couldn't read the document index. Rebuild to make it again.",
            }
        documents = corpus["documents"]
        if len(documents) > _MAX_DOCUMENT_INDEX_ITEMS:
            return {
                "state": "unavailable",
                "detail": "The document index is too large to check here.",
            }
        for entry in documents:
            if not isinstance(entry, Mapping):
                partial = True
                continue
            document_id = entry.get("document_id")
            generation = entry.get("generation")
            parts = [document_id] if generation is None else [document_id, generation]
            if any(
                not isinstance(part, str)
                or not part
                or part in {".", ".."}
                or any(character in part for character in "/\\:")
                for part in parts
            ):
                partial = True
                continue
            manifest = _read_json(
                index_root.joinpath("documents", *parts, "manifest.json"),
                default=None,
            )
            if not isinstance(manifest, Mapping) or not manifest.get("complete"):
                partial = True
            elif any(
                _mapping(manifest.get("embedding")).get(key) != active[key]
                for key in ("provider", "model", "dimension")
            ):
                stale = True
    if legacy_exists:
        stored = _read_json(legacy_root / "embedding_metadata.json", default=None)
        if not isinstance(stored, Mapping) or any(
            stored.get(key) != active[key]
            for key in ("provider", "model", "dimension", "normalize")
        ):
            stale = True
    if stale:
        return {
            "state": "stale",
            "detail": "Built with a different search model. Rebuild to search by meaning with the current one.",
        }
    if partial:
        return {
            "state": "partial",
            "detail": "Some documents were not fully indexed. Rebuild to repair it.",
        }
    return {
        "state": "current",
        "detail": "Up to date with the current search model.",
    }


def _local_embedding_status(config: dict[str, Any]) -> dict[str, str]:
    """Inspect only the selected model's cached/local runtime state."""

    if config.get("provider") != "local":
        return {"state": "inactive", "detail": "Cloud embeddings are selected."}
    loaded = sys.modules.get("row_bot.embedding_providers")
    if loaded is not None:
        try:
            status = loaded.get_local_embedding_status(probe_cache=False, config=config)
            state = _text(status.get("state") or "unavailable", 32)
            if state != "idle":
                return {
                    "state": state
                    if state in {"loading", "ready", "missing", "partial", "cached", "failed"}
                    else "unavailable",
                    "detail": _text(status.get("detail") or status.get("label"), 512),
                }
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
    from row_bot.search_model_files import files_state

    model, _dimension = _LOCAL_EMBEDDING_METADATA[str(config["local_model"])]
    # Row-Bot's own copy (S10), else one downloaded before 5.5 into the shared Hugging Face cache.
    try:
        files = files_state(model)
    except OSError:
        return {
            "state": "unavailable",
            "detail": "Saved local model cache status could not be read.",
        }
    return {
        "complete": {"state": "cached", "detail": "Available in the local cache."},
        # A download that stopped: Download finishes it.
        "partial": {"state": "partial",
                    "detail": "Partly downloaded: Download finishes it, keeping the files already here."},
        "missing": {"state": "missing", "detail": "Not available in the local cache."},
    }[files]


from row_bot.search_model_files import SEARCH_MODEL_PAGE, SEARCH_MODEL_PLACE  # noqa: E402 - folders only

# knowledge_graph.DEFERRED_PROJECTION_CODES: a save or removal whose search update waits, not a failed build.
_DEFERRED_INDEX_CODES = frozenset({"upsert_incomplete", "removal_incomplete"})
# Why a rebuild or repair failed (knowledge_graph.projection_failure_cause), in words.
_INDEX_FAILURE_WORDS = {
    "disk_full": "Building it failed: the disk is full. Free some space, then Rebuild.",
    "no_permission": "Building it failed: Row-Bot wasn't allowed to write its files. Rebuild to try again.",
    "timed_out": "Building it failed: the search model took too long. Rebuild to try again.",
    "local_model_failed": (
        f"Building it failed: the search model didn't load. Repair it in {SEARCH_MODEL_PLACE}, then Rebuild."
    ),
    "local_model_timeout": "Building it failed: the search model took too long to load. Rebuild to try again.",
    "local_runtime_import_failed": (
        "Building it failed: the search model's software didn't load. Restart Row-Bot, then Rebuild."
    ),
    "search_unreachable": (
        "Building it failed: Row-Bot couldn't reach the search model. Check your connection, then Rebuild."
    ),
    "search_key_missing": "Building it failed: the search model needs an API key. Save one in Settings › Models.",
    "search_key_refused": "Building it failed: the search model's API key was refused. Check it in Settings › Models.",
    "search_no_credit": "Building it failed: the search model's account has no credit left.",
    "search_rate_limited": (
        "Building it failed: the search model's API key reached its limit for now. Rebuild in a few minutes."
    ),
}
# Memories are saved either way, and found by their words until the search model is back.
_STILL_SAVED = "Memories are still saved and found by their words."
MODEL_GONE = (
    "Row-Bot's memory search model isn't on this computer any more. "
    f"Download it again in {SEARCH_MODEL_PLACE}. {_STILL_SAVED}"
)
MODEL_NOT_YET = f"Row-Bot's memory search model isn't downloaded yet. Download it in {SEARCH_MODEL_PLACE}. {_STILL_SAVED}"
MODEL_PARTLY_DOWNLOADED = (
    "Row-Bot's memory search model is only partly downloaded. "
    f"Download finishes it in {SEARCH_MODEL_PLACE}. {_STILL_SAVED}"
)
DEFERRED_INDEX = (
    "New memories are waiting to be added to search. Row-Bot adds them by itself, and finds them by their words until then."
)


def _waiting_words(failure: str) -> str:
    """A failed build's words for memories that wait and are tried again: why, without a Rebuild to press."""
    why = failure.replace("Building it failed: ", "").replace(", then Rebuild", "")
    why = re.sub(r" Rebuild [^.]*\.", "", why)
    return f"New memories are waiting to be added to search: {why} Row-Bot tries again by itself."


# Why the last try to add them didn't work, where it is known.
_WAITING_WORDS = {cause: _waiting_words(words) for cause, words in _INDEX_FAILURE_WORDS.items()}


# The same sentences beside the search model's own Download and Repair: no page to go to.
_IN_PLACE = {
    words: words.replace(f" in {SEARCH_MODEL_PLACE}", "")
    for words in (MODEL_GONE, MODEL_NOT_YET, MODEL_PARTLY_DOWNLOADED, _INDEX_FAILURE_WORDS["local_model_failed"],
                  _WAITING_WORDS["local_model_failed"])
}


def _in_place(documents: dict[str, Any]) -> dict[str, Any]:
    """*documents* as Settings shows it: its memory index sits beside the buttons its words name."""
    index = documents.get("memory_index")
    if not index:
        return documents
    return {**documents, "memory_index": {**index, "detail": _IN_PLACE.get(index["detail"], index["detail"])}}


def memory_index_for(root: Path) -> dict[str, str]:
    """The memory index as Settings says it, with the selected local search model's files taken into account."""
    return _documents(root)["memory_index"]


def _with_changed_model(root: Path, config: Mapping[str, Any], index: dict[str, str]) -> dict[str, str]:
    """*index*, unless it was built with another search model: then nothing in it can be searched."""
    from .search_health import CHANGED_MODEL, built_with_another_model

    if index["detail"] == MODEL_GONE and built_with_another_model(root, _active_embedding_metadata(config)):
        return {**index, "detail": MODEL_NOT_YET}  # The one that built it was here; this one never was.
    if index["state"] in {"not_checked", "pending"} and built_with_another_model(
            root, _active_embedding_metadata(config)):
        return dict(CHANGED_MODEL)
    return index


def memory_index_status(path: Path, *, model: Mapping[str, str] | None = None) -> dict[str, str]:
    """Read bounded projection bookkeeping without importing its initializing owner.

    *model* is the local search model's status (None for a cloud one): without its files no build can work, so
    that is what the index says. A change whose search update waits reads as pending and catches up by itself
    (``memory_index_retry``), as updating while it does; only a rebuild or repair that failed says so, and why where
    it is known.
    """

    if not path.is_file():
        return {
            "state": "missing",
            "detail": "Nothing to index yet: no memories are saved.",
        }
    try:
        connection = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1
        )
        try:
            connection.execute("PRAGMA query_only = ON")
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if not {
                "knowledge_projection_state",
                "knowledge_projection_work",
            }.issubset(tables):
                return {
                    "state": "not_checked",
                    "detail": "It is set up when the first memories are saved.",
                }
            state_columns = {
                str(row[1])
                for row in connection.execute(
                    'PRAGMA table_xinfo("knowledge_projection_state")'
                )
            }
            work_columns = {
                str(row[1])
                for row in connection.execute(
                    'PRAGMA table_xinfo("knowledge_projection_work")'
                )
            }
            if (
                not {"singleton", "generation", "vector_error"}.issubset(state_columns)
                or "semantic_pending" not in work_columns
            ):
                return {
                    "state": "unavailable",
                    "detail": "Row-Bot couldn't read the memory index.",
                }
            state_row = connection.execute(
                "SELECT generation, vector_error FROM knowledge_projection_state WHERE singleton = 1"
            ).fetchone()
            pending, first = connection.execute(
                "SELECT COUNT(*), MIN(revision) FROM knowledge_projection_work "
                "WHERE semantic_pending = 1"
            ).fetchone()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return {
            "state": "unavailable",
            "detail": "Row-Bot couldn't read the memory index.",
        }
    model_state = str((model or {}).get("state") or "")
    code, _, cause = str((state_row[1] if state_row is not None else "") or "").partition(":")
    # Without the search model's files no build can work: that is what to fix, with Download.
    if model_state == "partial":
        return {"state": "missing", "detail": MODEL_PARTLY_DOWNLOADED}
    if model_state == "missing" or (model is not None and cause == "local_model_missing"):
        # Built once with it, it was removed; never built, it was never downloaded.
        from .search_health import index_holds_memories

        built = state_row is not None and index_holds_memories(path.parent, str(state_row[0] or ""))
        return {"state": "missing", "detail": MODEL_GONE if built else MODEL_NOT_YET}
    # Said only while it runs (memory_index_retry, a save or a rebuild).
    retry = sys.modules.get("row_bot.memory_index_retry")
    if (pending or code) and retry is not None and retry.working():
        return {"state": "updating", "detail": "New memories are being added to it."}
    if code and code not in _DEFERRED_INDEX_CODES:
        return {
            "state": "failed",
            "detail": _INDEX_FAILURE_WORDS.get(cause, "Building it failed. Rebuild to try again."),
        }
    if code:
        # Saved, and found by their words meanwhile: memory_index_retry adds them to search by itself (and builds
        # the index first if it never was, as 5.5.2 left some).
        return {"state": "pending", "detail": _WAITING_WORDS.get(cause, DEFERRED_INDEX)}
    # A cloud model isn't sent the memories saved before there was an index until the person rebuilds it.
    never_built = state_row is None or not state_row[0]
    if never_built and not (pending and (model is not None or first)):
        return {
            "state": "missing",
            "detail": "Rebuild to make it from your saved memories.",
        }
    if pending:
        return {"state": "pending", "detail": DEFERRED_INDEX}
    return {
        "state": "not_checked",
        "detail": "Its records are up to date. The index itself is checked when memories are searched.",
    }


def _tools(
    tools: Mapping[str, Any],
    tool_configs: Mapping[str, Any],
    global_config: Mapping[str, Any],
    registered: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    loading_mode = _text(global_config.get("external_tool_loading_mode") or "auto", 16)
    if loading_mode not in {"auto", "eager"}:
        loading_mode = "auto"
    items = []
    for tool_id, fallback_label in _SEARCH_TOOL_PRESENTATION.items():
        record = registered.get(tool_id, {})
        credentials = [
            {"label": label, "name": name, "optional": name in _OPTIONAL_KEYS, **status,
             "refused": name == "YDC_API_KEY" and _youcom_refused(status["fingerprint"])}
            for label, name in _TOOL_CREDENTIALS.get(tool_id, ())
            for status in (_credential_status(name),)
        ]
        items.append(
            {
                "tool_id": tool_id,
                "label": _text(record.get("label") or fallback_label, 256),
                "available": tool_id in registered or tool_id in tools,
                "enabled": _enabled(tool_id, tools, registered),
                "configured_fields": sorted(
                    _text(key, 128)
                    for key, value in _mapping(tool_configs.get(tool_id)).items()
                    if not str(key).startswith("_") and value not in (None, "", [])
                )[:_MAX_ITEMS],
                "credentials": credentials,
            }
        )
    return {
        "availability": "available",
        "external_loading_mode": loading_mode,
        "items": items,
    }


def _account(
    *,
    account_id: str,
    enabled: bool | None,
    configured: bool,
    authentication_state: str,
    credential: dict[str, Any] | None = None,
    operations: list[str] | None = None,
    read_operations: list[str] | None = None,
    post_operations: list[str] | None = None,
    engage_operations: list[str] | None = None,
    callback_url: str | None = None,
    address: str | None = None,
    x_accounts: list[dict[str, str]] | None = None,
    server_off: bool = False,
) -> dict[str, Any]:
    return {
        "account_id": account_id,
        "enabled": enabled,
        "configured": configured,
        "authentication_state": authentication_state,
        "credential": credential,
        "operations": operations or [],
        "read_operations": read_operations or [],
        "post_operations": post_operations or [],
        "engage_operations": engage_operations or [],
        "callback_url": callback_url,
        "address": address,
        "x_accounts": x_accounts or [],
        "server_off": server_off,
    }


# One GitHub status for Accounts and Monitor (B118), in the account states.
_GITHUB_STATES = {
    "connected": "connected",
    "rate_limited": "connected",
    "secondary_limited": "connected",
    "invalid_token": "invalid",
    "configured_unchecked": "configured_unchecked",
    "offline": "configured_unchecked",
}


# X's fixed OAuth callback (``tools/x_tool.py``), registered in the X
# developer portal; read here without loading the tool.
X_OAUTH_CALLBACK_URL = "http://127.0.0.1:17638/callback"


def _github_state() -> str:
    try:
        from row_bot import github_account

        status = github_account.shared_github_status()
    except Exception:
        return "unavailable"
    if github_account.no_account(status):
        return "not_configured"
    return _GITHUB_STATES.get(status.state, "configured_unchecked")


def _accounts(
    root: Path,
    tools: Mapping[str, Any],
    tool_configs: Mapping[str, Any],
    registered: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    github_credential = _credential_status("GITHUB_TOKEN")
    github_state = _github_state()
    gmail = _mapping(tool_configs.get("gmail"))
    calendar = _mapping(tool_configs.get("calendar"))
    x_config = _mapping(tool_configs.get("x"))
    # Gmail and Calendar share one Google client and sign-in, both in the system keychain.
    google_client = account_tokens.google_client(str(gmail.get("credentials_path") or "")) is not None
    google_state = account_tokens.state("google")
    # Google lets the person untick Gmail or Calendar: the one not allowed reads as not signed in.
    google_granted = account_tokens.google_granted()
    google_off = google_mcp.servers_off()  # Each shows on its row, with the page that turns it on.

    def _google(tool: str) -> str:
        signed_in = google_state in {"connected", "saved_unchecked"}
        return "not_authenticated" if signed_in and tool not in google_granted else google_state
    x_id = _credential_status("X_CLIENT_ID")
    x_secret = _credential_status("X_CLIENT_SECRET")
    gmail_ops = _strings(gmail.get("selected_operations")) or list(
        _GMAIL_DEFAULT_OPERATIONS
    )
    # Moving an event between calendars went in 5.6: Google's Calendar server has no such tool.
    calendar_ops = [
        name
        for name in _strings(calendar.get("selected_operations"))
        if name != "move_calendar_event"
    ] or list(_CALENDAR_DEFAULT_OPERATIONS)
    read_ops = _strings(x_config.get("read_operations")) or list(_X_READ_OPERATIONS)
    post_ops = _strings(x_config.get("post_operations")) or list(_X_POST_OPERATIONS)
    engage_ops = _strings(x_config.get("engage_operations")) or list(
        _X_ENGAGE_OPERATIONS
    )
    # Outlook's mail and calendar share one Microsoft sign-in through the person's own app, in the keychain.
    from row_bot import microsoft_account

    microsoft_configured = microsoft_account.client() is not None
    microsoft_state = microsoft_account.state()
    microsoft_address = microsoft_account.address() or None
    return {
        "availability": "available",
        "github": _account(
            account_id="github",
            enabled=None,
            configured=github_credential["configured"] or github_state != "not_configured",
            authentication_state=github_state,
            credential=github_credential,
        ),
        "gmail": _account(
            account_id="gmail",
            enabled=_enabled("gmail", tools, registered),
            configured=google_client,
            authentication_state=_google("gmail"),
            operations=gmail_ops,
            server_off="gmail" in google_off,
        ),
        "calendar": _account(
            account_id="calendar",
            enabled=_enabled("calendar", tools, registered),
            configured=google_client,
            authentication_state=_google("calendar"),
            operations=calendar_ops,
            server_off="calendar" in google_off,
        ),
        # Google's other products: their actions are Google MCP tools, the risky ones off until chosen.
        **{
            product: _account(
                account_id=product,
                enabled=_enabled(product, tools, registered),
                configured=google_client,
                authentication_state=_google(product),
                server_off=product in google_off,
                operations=[
                    name
                    for name in _strings(
                        _mapping(tool_configs.get(product)).get("selected_operations")
                    )
                    if name in operations
                ]
                or [name for name, kind in operations.items() if kind != "high"],
            )
            for product, operations in google_mcp.OPERATIONS.items()
        },
        "x": _account(
            account_id="x",
            enabled=_enabled("x", tools, registered),
            configured=x_id["configured"] and x_secret["configured"],
            authentication_state=(
                x_accounts.overall_state()
                if x_id["configured"] and x_secret["configured"]
                else "not_configured"
            ),
            credential={
                "configured": x_id["configured"] and x_secret["configured"],
                "source": x_id["source"]
                if x_id["source"] == x_secret["source"]
                else "mixed",
                "fingerprint": "configured"
                if x_id["configured"] and x_secret["configured"]
                else "",
            },
            operations=[*read_ops, *post_ops, *engage_ops],
            read_operations=read_ops,
            post_operations=post_ops,
            engage_operations=engage_ops,
            callback_url=X_OAUTH_CALLBACK_URL,
            # Each connected X account, read from the list and the keychain only (no X call).
            x_accounts=x_accounts.summaries(),
        ),
        **{
            tool: _account(
                account_id=tool,
                enabled=_enabled(tool, tools, registered),
                configured=microsoft_configured,
                authentication_state=microsoft_state,
                address=microsoft_address,
            )
            for tool in ("outlook_mail", "outlook_calendar")
        },
    }


def _utilities(
    tools: Mapping[str, Any], registered: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    items = []
    for tool_id, (fallback_label, description) in _UTILITY_PRESENTATION.items():
        items.append(
            {
                "utility_id": tool_id,
                # Stable friendly display names; registry labels are internal
                # identifiers on some adapters.
                "label": fallback_label,
                "description": description,
                # This is a fixed bundled Utilities catalogue that
                # reports its nine entries as available even when an adapter
                # has not yet been registered in this process.  Registration
                # or saved configuration still determines the separately
                # reported enabled state.
                "available": True,
                "enabled": _enabled(tool_id, tools, registered),
            }
        )
    return {"availability": "available", "items": items}


def _preferences(root: Path) -> dict[str, Any]:
    user = _mapping(_read_json(root / "user_config.json", default={}))
    identity = _mapping(user.get("identity"))
    app = _mapping(_read_json(root / "app_config.json", default={}))
    dream = _mapping(_read_json(root / "dream_config.json", default={}))
    journal = _read_json(root / "dream_journal.json", default=[])
    last_dream = (
        journal[-1]
        if isinstance(journal, list) and journal and isinstance(journal[-1], Mapping)
        else {}
    )
    updates = _mapping(_read_json(root / "update_config.json", default={}))
    try:
        from row_bot.version import __version__
    except Exception:
        __version__ = "unknown"
    channel = _text(updates.get("channel") or "stable", 16)
    if channel not in {"stable", "beta"}:
        channel = "stable"
    # "ask", the default before 5.4, is the app window: it opens first, else the browser.
    window_mode = "browser" if app.get("window_mode") == "browser" else "native"
    try:
        start = max(0, min(23, int(dream.get("window_start", 1))))
        end = max(0, min(23, int(dream.get("window_end", 5))))
    except (TypeError, ValueError):
        start, end = 1, 5
    return {
        "availability": "available",
        "identity": {
            "name": _text(identity.get("name") or "Row-Bot", 128),
            "personality": _text(identity.get("personality"), 200),
            "personality_max_length": 200,
            "self_improvement_enabled": identity.get("self_improvement") is not False,
        },
        "window_mode": window_mode,
        "desktop_notifications": user.get("desktop_notifications") is not False,
        "keep_awake": user.get("keep_awake") is not False,
        "dream_cycle": {
            "enabled": dream.get("enabled") is not False,
            "window_start": start,
            "window_end": end,
            "last_run": _text(last_dream.get("timestamp"), 80) or None,
            "last_summary": _text(last_dream.get("summary"), 2048),
        },
        "updates": {
            "current_version": _text(__version__, 64),
            "channel": channel,
            "last_check": _text(updates.get("last_check"), 80) or None,
            "last_success": _text(updates.get("last_success"), 80) or None,
            "runtime_state": "cached",
        },
        "migration": {"available": True, "sources": ["Hermes Agent", "OpenClaw"]},
    }


def _learning(root: Path) -> dict[str, Any]:
    """Learning's saved settings, read by its switch alone (no store, no other import).

    ``has_data`` is a path check: Learning data kept after turning it off.
    """

    from row_bot import learning

    settings = learning.read_settings(root)
    return {
        "availability": "available" if settings.readable else "unavailable",
        "enabled": settings.enabled,
        "paused": settings.paused,
        "sources": {
            "my_chats": settings.my_chats,
            "workflows_and_goals": settings.workflows_and_goals,
            "past_chats": settings.past_chats,
        },
        "apply_mode": settings.apply_mode,
        "monthly_token_limit": settings.monthly_token_limit,
        "experimental": settings.experimental,
        "train_in_quiet_hours": settings.train_in_quiet_hours,
        "train_where": settings.train_where,
        "has_data": learning.store_exists(root),
    }


def _plugins(validate: Callable[[], None]) -> dict[str, Any]:
    """Reuse the manifest-only plugin catalog owner, never the plugin loader."""

    try:
        from row_bot.application.plugin_commands import read_plugin_catalog

        page = read_plugin_catalog(limit=50, validate=validate)
    except Exception:
        return {
            "availability": "unavailable",
            "total": 0,
            "installed": 0,
            "enabled": 0,
            "items": [],
        }
    items = [
        {
            "plugin_id": _text(item.get("plugin_id"), 128),
            "name": _text(item.get("name"), 256),
            "version": _text(item.get("version"), 64),
            "enabled": item.get("enabled") is True,
            "health": _text(item.get("health") or "unknown", 64),
        }
        for item in page.get("items", [])
        if isinstance(item, Mapping) and item.get("installed") is True
    ]
    return {
        "availability": _text(page.get("availability") or "unavailable", 32),
        "total": max(0, int(page.get("total") or 0)),
        "installed": len(items),
        "enabled": sum(1 for item in items if item["enabled"]),
        "items": items,
    }


# What a fresh profile reads back for each saved field: the fallbacks the
# section readers above use. Clients mark a field that differs as modified
# and offer a one-step reset to this value. A subsystem test keeps these in
# step with the readers.
SETTING_DEFAULTS: dict[str, dict[str, Any]] = {
    "voice": {
        "runtime.talk_provider": "local",
        "runtime.talk_model": "local-whisper",
        "runtime.dictation_provider": "local",
        "runtime.dictation_model": "local-whisper",
        "runtime.speech_output_provider": "local",
        "runtime.speech_output_model": "local-kokoro",
        "runtime.realtime_model": "gpt-realtime-2",
        "runtime.realtime_voice": "marin",
        "runtime.captions_enabled": True,
        "runtime.turn_eagerness": "normal",
        "runtime.push_to_talk": False,
        "runtime.speech_language": "auto",
        "runtime.wake_word": False,
        "local.whisper_model": "small",
        "tts.voice": "af_heart",
        "tts.speed": 1.0,
        "tts.language_voices.es": "ef_dora",
        "tts.language_voices.fr": "ff_siwis",
        "tts.language_voices.hi": "hf_alpha",
        "tts.language_voices.it": "if_sara",
        "tts.language_voices.pt": "pf_dora",
    },
    "system": {
        "remote_access.listen_mode": "local_only",
        "tunnel.provider": "ngrok",
        "logging.level": "INFO",
    },
    "documents": {
        "processing_model": "",
        "embedding.provider": "local",
        "embedding.local_model": "mxbai-large-v1",
        "embedding.cloud_model": "openai:text-embedding-3-small",
        "embedding.dimension": None,
        "embedding.auto_unload": False,
    },
    "tools": {
        "external_loading_mode": "auto",
    },
    "preferences": {
        "identity.name": "Row-Bot",
        "identity.personality": "",
        "identity.self_improvement_enabled": True,
        "window_mode": "native",
        "desktop_notifications": True,
        "keep_awake": True,
        "dream_cycle.enabled": True,
        "dream_cycle.window_start": 1,
        "dream_cycle.window_end": 5,
        "updates.channel": "stable",
    },
    # Learning on, for learning from corrections; its experimental parts and the personal model off (O195).
    "learning": {
        "enabled": True,
        "paused": False,
        "sources.my_chats": True,
        "sources.workflows_and_goals": True,
        "sources.past_chats": False,
        "apply_mode": "ask_first",
        "monthly_token_limit": 2_000_000,
        "experimental": False,
        "train_in_quiet_hours": False,
        "train_where": "this_computer",
    },
}


# What Row-Bot changes or finds out by itself, some of it seconds after a start: a document or download that finished,
# a new memory, a run of the Dream Cycle, a sign-in checked. None is a setting the person saved, so none makes a
# change they are making stale (L-6, U81). "*" is every item. The trackers are the other half of the revision.
_CHANGES_BY_ITSELF = (
    "accounts.*.authentication_state",
    "accounts.github.configured",
    "documents.document_vectors",
    "documents.indexed_documents",
    "documents.local_runtime",
    "documents.memory_index",
    "knowledge.availability",
    "knowledge.connected_components",
    "knowledge.entities",
    "knowledge.entity_types",
    "knowledge.isolated_entities",
    "knowledge.largest_component",
    "knowledge.relations",
    "knowledge.status_counts",
    "learning.has_data",
    "plugins",
    "preferences.dream_cycle.last_run",
    "preferences.dream_cycle.last_summary",
    "preferences.updates.last_check",
    "preferences.updates.last_success",
    "system.browser.runtime_state",
    "system.computer_use.install_note",
    "system.computer_use.mac_permissions",
    "system.computer_use.remediation",
    "system.computer_use.runtime_state",
    "system.computer_use.status_message",
    "system.logging.directory_available",
    "system.memory",
    "system.mobile_access",
    "system.tunnel.active_count",
    "system.tunnel.last_error",
    "system.tunnel.main_app_url",
    "system.tunnel.runtime_state",
    "system.workspace.exists",
    "tracker.availability",
    "tracker.items",
    "tracker.total_entries",
    "voice.language.notices",
    "voice.live_providers",
    "voice.local.sensevoice_path_configured",
    "voice.local.whisper_installed",
    "voice.say_to_run",
    "voice.tts.installed",
    "wiki.articles",
    "wiki.conversations",
    "wiki.path_state",
    "wiki.tidy",
)


def _leave_out(value: Any, path: tuple[str, ...]) -> None:
    if not isinstance(value, dict):
        return
    if len(path) == 1:
        value.pop(path[0], None)
        return
    for child in value.values() if path[0] == "*" else [value.get(path[0])]:
        _leave_out(child, path[1:])


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
                          ).hexdigest()[:32]


def _revision(sections: Mapping[str, Any]) -> str:
    """Two halves: the saved settings, then what the trackers hold (``same_revision``)."""
    saved = copy.deepcopy(dict(sections))
    for path in _CHANGES_BY_ITSELF:
        _leave_out(saved, tuple(path.split(".")))
    tracker = sections["tracker"]
    return _digest(saved) + _digest([tracker["items"], tracker["total_entries"]])


def same_revision(current: str, seen: str, *, trackers: bool = False) -> bool:
    """Whether the settings are still those the person saw. Deleting trackers also asks that no entry came since."""
    return current == seen if trackers else current[:32] == seen[:32]


def read_settings_snapshot(
    *, validate: Callable[[], None] = lambda: None
) -> dict[str, Any]:
    """Return one bounded, cached-only Settings snapshot."""

    validate()
    root = get_row_bot_data_dir(create=False).absolute()
    tools, tool_configs, global_config = _tool_documents(root)
    registered = _registered_tools()
    sections = {
        "buddy": _buddy(root),
        "voice": _voice(root),
        "system": _system(root, tools, tool_configs, registered),
        "tracker": _tracker(root, tools, registered),
        "knowledge": _knowledge(root, tools, registered),
        "wiki": _wiki(root),
        "documents": _in_place(_documents(root)),
        "tools": _tools(tools, tool_configs, global_config, registered),
        "accounts": _accounts(root, tools, tool_configs, registered),
        "utilities": _utilities(tools, registered),
        "plugins": _plugins(validate),
        "preferences": _preferences(root),
        "learning": _learning(root),
    }
    from row_bot import tool_configuration

    # The registry keeps every tool off while this file can't be read; Settings says so and offers a reset.
    unreadable = tool_configuration.unreadable(root / "tools_config.json")
    validate()
    return {
        "schema_version": 1,
        "revision": _revision(sections),
        **sections,
        "tool_settings_unreadable": unreadable,
        "tool_settings_reset_workspace": tool_settings_reset_workspace() if unreadable else None,
        # Defaults never change the revision: they are not saved state.
        "defaults": copy.deepcopy(SETTING_DEFAULTS),
    }


def workspace_kept_by_tool_settings_reset() -> str | None:
    """The workspace folder Start from defaults keeps ("" for the default), else None when it can't be known.

    Only this process's loaded setting counts: it was read before tools_config.json became unreadable. When the
    file was already unreadable at start-up the loaded value is a stand-in, and the unreadable file itself is
    never read as configuration, not even the parts that still parse.
    """
    registry = sys.modules.get("row_bot.tools.registry")
    if registry is None:
        return None
    known, value = registry.loaded_tool_config("filesystem", "workspace_root")
    if not known:
        return None
    return value if type(value) is str else ""


def workspace_folder_words(folder: str) -> str:
    """How Settings names a workspace folder: its own name, or "Documents › Row-Bot" for the default."""
    from row_bot.data_paths import default_workspace_root

    if folder:
        return Path(folder).expanduser().name or folder
    default = default_workspace_root()
    return f"{default.parent.name} › {default.name}" if default.parent.name else default.name


def tool_settings_reset_workspace() -> dict[str, Any]:
    """Whether Start from defaults keeps the workspace folder, and the folder after it."""
    kept = workspace_kept_by_tool_settings_reset()
    return {"kept": kept is not None, "folder": workspace_folder_words(kept or "")[:512]}


__all__ = ["SETTING_DEFAULTS", "read_settings_snapshot", "read_tracker_entries"]
