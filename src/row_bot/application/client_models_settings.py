"""Typed Models settings projection and local mutations for the React client."""
from __future__ import annotations

from dataclasses import asdict
from typing import Callable

from row_bot.application.provider_default_model import read_default_model
from row_bot.providers import client_status
from row_bot.providers.catalog import get_provider_definition, provider_billing
from row_bot.providers.model_catalog import picker_options
from row_bot.providers.model_visibility import ModelVisibility, annotate, read_model_visibility
from row_bot.providers.resolution import where_a_model_runs
from row_bot.providers.selection import format_model_choice_label, model_choice_value, parse_model_ref

SURFACES = ("chat", "vision", "image", "video")


def _media_ref(value: str, *, default_provider: str) -> str:
    provider_id, _, model_id = value.partition("/")
    if not model_id:
        provider_id, model_id = default_provider, provider_id
    return model_choice_value(model_id, provider_id=provider_id) if provider_id and model_id else ""


def _unlisted(current: str, rows: tuple) -> str:
    """A saved model its provider's list no longer has, once that provider has listed models."""
    parsed = parse_model_ref(current)
    if not parsed or parsed[0] == "ollama" or any(row.selection_ref == current for row in rows):
        return ""
    provider_id, model_id = parsed
    if not any(row.provider_id == provider_id for row in rows):
        return ""
    definition = get_provider_definition(provider_id)
    name = definition.display_name if definition else provider_id
    return f"{name} no longer lists {model_id}, so it may have been retired. Choose another model."


def _unavailable_words(current: str, option: dict | None) -> str:
    """Why a saved default can't run, by the model's name and in /status's words (W3)."""
    from row_bot.providers.backup import model_name
    from row_bot.providers.selection import provider_display_label

    parsed = parse_model_ref(current)
    name = model_name(current)
    provider = provider_display_label(parsed[0]) if parsed else "its provider"
    if parsed and parsed[0] == "ollama":
        return f"{name} isn't available in {provider} right now. Check it below, or choose another model."
    if option is None or option.get("unavailable_reason") == "configuration_required":
        return f"{name} can't run: {provider} isn't connected. Connect it below, or choose another model."
    return f"{name} isn't available right now. Check {provider} below, or choose another model."


def _picker(surface: str, current: str, rows: tuple, *, enabled: bool | None = None,
            media_options: dict[str, str] | None = None, visibility: ModelVisibility | None = None) -> dict:
    options = picker_options(rows, surface, current,
                             favourites=visibility.favourites if visibility is not None else None)
    if current and not any(option["selection_ref"] == current for option in options):
        parsed = parse_model_ref(current)
        provider_id, model_id = parsed if parsed else ("", current)
        media_value = f"{provider_id}/{model_id}"
        available = bool(media_options and media_value in media_options)
        options.append({
            "selection_ref": current, "provider_id": provider_id,
            "label": (media_options.get(media_value) if available and media_options else
                      format_model_choice_label(provider_id, model_id, include_icon=False))[:256],
            "source": "configured_default" if available else "included_value",
            "available": available, "unavailable_reason": None if available else "unavailable",
            "context_window": None, "billing": provider_billing(provider_id, model_id),
            "execution_location": where_a_model_runs(current)[0] if parsed else "unknown",
            "reason": "" if available else "This saved model is not available in the local catalog.",
        })
    current_option = next((option for option in options if option["selection_ref"] == current), None)
    warning = ""
    if current and (current_option is None or not current_option["available"]):
        unlisted = _unlisted(current, rows)
        if unlisted:
            warning = unlisted
            if current_option is not None:
                current_option["reason"] = "No longer listed"
        else:
            warning = _unavailable_words(current, current_option)
    return {"current_ref": current, "enabled": enabled, "warning": warning,
            "options": annotate(options[:4096], key="selection_ref", visibility=visibility)}


def read_models_settings(*, validate: Callable[[], None] = lambda: None) -> dict:
    """Read actual defaults and pinned choices; never refresh or probe a provider."""
    validate()
    from row_bot.models import (get_cloud_context_override, get_context_policy, get_current_model,
                                is_local_custom_endpoint)
    from row_bot.tools import registry
    from row_bot.tools.image_gen_tool import get_available_image_models
    from row_bot.tools.video_gen_tool import get_available_video_models
    from row_bot.vision_runtime import get_vision_service

    default = read_default_model(validate=validate)
    vision = get_vision_service()
    image_tool = registry.get_tool("image_gen")
    video_tool = registry.get_tool("video_gen")
    # Nothing is preset (decision 9): an unset surface reads as unset, not as a default.
    image_value = image_tool.get_config("model", "") if image_tool else registry.get_tool_config("image_gen", "model", "")
    video_value = video_tool.get_config("model", "") if video_tool else registry.get_tool_config("video_gen", "model", "")
    brain_ref = model_choice_value(get_current_model()) or default.selection_ref or ""
    vision_ref = model_choice_value(vision.model)
    image_ref = _media_ref(str(image_value), default_provider="openai")
    video_ref = _media_ref(str(video_value), default_provider="google")
    cache, rows = client_status._read(None, include_readiness=True)
    shown = read_model_visibility()
    from row_bot.providers import backup
    backup_setting = backup.read_setting()
    policy = get_context_policy(brain_ref or None, allow_probe=False)
    # The Cloud reading limit (U2): how much Row-Bot sends a cloud model at most. A local model's window is set
    # in its own settings (client_local_model_settings).
    cap = get_cloud_context_override()
    main_local = policy.policy_kind == "local" or is_local_custom_endpoint(brain_ref)
    result = {
        "schema_version": 1,
        "brain": _picker("chat", brain_ref, rows, visibility=shown),
        # A backup takes tools, is never a Learning personal model and never the main model (#140).
        "backup": _picker("chat", backup_setting["ref"],
                          tuple(row for row in rows if row.runtime_mode != "chat_only" and not row.offered
                                and row.selection_ref != brain_ref),
                          enabled=backup_setting["enabled"], visibility=shown),
        "vision": _picker("vision", vision_ref, rows, enabled=vision.enabled, visibility=shown),
        "image": _picker("image", image_ref, rows, enabled=registry.is_enabled("image_gen") if image_tool else False,
                         media_options=get_available_image_models(), visibility=shown),
        "video": _picker("video", video_ref, rows, enabled=registry.is_enabled("video_gen") if video_tool else False,
                         media_options=get_available_video_models(), visibility=shown),
        "camera_index": max(0, min(64, int(vision.camera_index))),
        "video_watch": _video_watch(),
        "context": {"policy_kind": "local" if main_local else "provider", "selected_cap": cap,
                    "native_max": policy.native_max, "effective_cap": policy.effective_context or None,
                    "warning": policy.warning[:512]},
        "freshness": cache.freshness, "generated_at": cache.generated_at,
        "refresh_running": cache.refresh_running,
    }
    validate()
    return result


def _video_watch() -> dict:
    """"Watch videos with" (5.6 W4): Row-Bot's frames or a native route; no choices while none is offered."""
    from row_bot import video_watch_routes

    options = video_watch_routes.settings_options()
    route = video_watch_routes.chosen()
    return {"route": route.id if route is not None and options else video_watch_routes.FRAMES, "options": options}


def update_model_surface(surface: str, action: str, *, selection_ref: str | None = None,
                         enabled: bool | None = None, camera_index: int | None = None, route: str | None = None,
                         validate: Callable[[], None]) -> dict:
    """Write through the Vision and tool owners."""
    validate()
    from row_bot.tools import registry
    from row_bot.vision_runtime import get_vision_service

    if surface == "backup" and action in {"default", "enabled"}:
        from row_bot.providers import backup
        if action == "enabled" and type(enabled) is bool:
            backup.save_setting(enabled=enabled)
        elif action == "default" and selection_ref and any(
                item["selection_ref"] == selection_ref and item["available"]
                for item in read_models_settings(validate=validate)["backup"]["options"]):
            backup.save_setting(ref=selection_ref)
        else:
            raise ValueError("model_configuration_unavailable" if action == "default" else "invalid_model_surface_action")
    elif action == "default" and surface == "vision" and selection_ref == "":
        # "Same as chat model" (decision 11): Vision follows the chat model.
        get_vision_service().model = ""
        from row_bot.agent import clear_agent_cache
        clear_agent_cache()
    elif action == "default":
        state = read_models_settings(validate=validate)
        options = state[surface]["options"]
        if not selection_ref or not any(item["selection_ref"] == selection_ref and item["available"] for item in options):
            raise ValueError("model_configuration_unavailable")
        parsed = parse_model_ref(selection_ref)
        if not parsed:
            raise ValueError("invalid_model_selection")
        provider_id, model_id = parsed
        if surface == "vision":
            get_vision_service().model = selection_ref
            from row_bot.agent import clear_agent_cache
            clear_agent_cache()
        else:
            tool = registry.get_tool("image_gen" if surface == "image" else "video_gen")
            if tool is None:
                raise ValueError("model_surface_unavailable")
            tool.set_config("model", f"{provider_id}/{model_id}")
    elif action == "enabled" and type(enabled) is bool:
        if surface == "vision":
            get_vision_service().enabled = enabled
        else:
            registry.set_enabled("image_gen" if surface == "image" else "video_gen", enabled)
    elif action == "camera" and surface == "vision" and type(camera_index) is int and 0 <= camera_index <= 64:
        get_vision_service().camera_index = camera_index
    elif action == "watch_route" and surface == "vision":
        from row_bot import video_watch_routes

        if not any(item["value"] == route and item["available"] for item in video_watch_routes.settings_options()):
            raise ValueError("model_configuration_unavailable")
        get_vision_service().watch_route = route
    else:
        raise ValueError("invalid_model_surface_action")
    validate()
    return read_models_settings(validate=validate)


def update_model_context(cap: int | None, *, validate: Callable[[], None]) -> dict:
    """Save the Cloud reading limit (None: as much as each cloud model reads). Cloud models only."""
    validate()
    from row_bot import models
    if cap is not None:
        models.validate_context_size(cap)
    models.clear_cloud_context_override() if cap is None else models.set_cloud_context_size(cap)
    validate()
    return read_models_settings(validate=validate)


def read_agent_settings(*, validate: Callable[[], None] = lambda: None) -> dict:
    from row_bot.agent_settings import load_agent_runtime_settings
    validate()
    result = asdict(load_agent_runtime_settings())
    validate()
    return result


def save_agent_settings(fields: dict | None, *, validate: Callable[[], None]) -> dict:
    from row_bot.agent_settings import reset_agent_runtime_settings, save_agent_runtime_settings
    validate()
    saved = reset_agent_runtime_settings() if fields is None else save_agent_runtime_settings(fields)
    validate()
    return asdict(saved)


def catalog_provider_summary(surface: str, *, validate: Callable[[], None] = lambda: None) -> dict:
    if surface not in (*SURFACES, "voice"):
        raise ValueError("invalid_model_surface")
    validate()
    snapshot, rows = client_status._read(None, include_readiness=True)
    starred = set(read_model_visibility().favourites)
    groups: dict[str, dict] = {}
    for row in rows:
        if surface not in row.categories:
            continue
        group = groups.setdefault(row.provider_id, {"provider_id": row.provider_id,
            "display_name": row.provider_display_name, "total": 0, "ready": 0, "pinned": 0})
        group["total"] += 1
        group["ready"] += int(row.configured and row.runtime_ready and bool(row.installed))
        # Listed in its pickers: starred.
        group["pinned"] += int(row.selection_ref in starred)
    validate()
    return {"schema_version": 1, "revision": snapshot.revision, "surface": surface,
            "providers": sorted(groups.values(), key=lambda row: (row["display_name"].casefold(), row["provider_id"]))}
