"""The settings Row-Bot may change for the person: one list, one path (self system).

Each setting says what it is called in Settings and where its row is, how risky a change is (its tier),
what values it takes, and how a change is checked and saved by the owner that saves it from Settings.
A change is always checked first, so an invalid value never reaches an approval card; then the chat's
approval level decides who approves it (``tools.approval_gate``):

- **preference** and **capability** (turning a tool on): the person under Ask, the reviewer first under
  Auto, nobody under Hands-off (recorded); Block refuses.
- **security** (turning on Shell, file tools, Browser, Computer use or the MCP client): under Auto only the
  person approves it, whatever the reviewer would say.
- **repair** (running the Dream Cycle now): as a preference.
- **download** (setting up voice, Row-Bot's browser, the search model): only the person approves it, under every
  level, Hands-off included; Block refuses. Nothing is undone by Undo: removing a download stays in Settings.
- **memory on again**: only the person approves it, under every level, and only in their own chat: refused in an
  incognito or shared chat, a workflow's run, a helper and background work (``memory_switch.not_from_here``).

Everything else (approval levels apart from making a chat stricter, keys and sign-ins, devices and remote access
apart from whether phone notifications show details, install stats, Learning apart from pausing or turning it off,
data-folder access, updates, the workspace folder, other downloads and installs, anything that
deletes) is not here: Row-Bot shows the row instead.

A saved change's result ends with the call that undoes it, so the person's Undo and Row-Bot itself
restore exactly what was there.
"""

from __future__ import annotations

from row_bot.refusals import BLOCKED_PREFIX, is_blocked
import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

logger = logging.getLogger(__name__)

Tier = Literal["preference", "capability", "security", "repair", "download"]
TOOL = "row_bot_update_setting"
UNDO_PREFIX = f"Undo: {TOOL} "
BLOCKED = f"{BLOCKED_PREFIX}Changing Row-Bot settings is disabled in Block approval mode."

# What the Auto reviewer is told about each tier; the security one is the person's alone under Auto.
_PREFERENCE_RISK = "changes one of the person's Row-Bot settings, which they can undo"
_CAPABILITY_RISK = "turns on a Row-Bot tool the request needs"
_REPAIR_RISK = "runs Row-Bot maintenance on the person's own data"

# Tools that act on this computer: under Auto only the person turns them on.
SECURITY_TOOLS = frozenset({"shell", "filesystem", "browser", "computer_use", "mcp"})
# Row-Bot never turns these off: without them it can't turn anything back on.
_KEPT_ON = frozenset({"row_bot_status"})
_ON = frozenset({"on", "true", "yes", "enable", "enabled", "1"})
_OFF = frozenset({"off", "false", "no", "disable", "disabled", "0"})
_LOG_LEVELS = {"debug": "DEBUG", "info": "INFO", "warning": "WARNING", "error": "ERROR"}


class SettingRefused(ValueError):
    """A change that can't be made as asked: the message says why, and nobody is asked to approve it."""


class SetupNeeded(SettingRefused):
    """A change that waits on setup only the person can do: the chat shows them *card*'s steps instead."""

    def __init__(self, message: str, card: dict[str, object]) -> None:
        super().__init__(message)
        self.card = card


@dataclass(frozen=True)
class Value:
    canonical: str  # What row_bot_update_setting takes back (an undo passes this).
    words: str  # How the person reads it on a card and a step.


@dataclass(frozen=True)
class Action:
    """How an action's card reads (a change with no 'before': run, open, restart): its button and its status.

    Each action says it in its own words; a change without one reads as a setting change ("Change …?")."""

    verb: str  # The card's button: "Run", "Open", "Restart".
    doing: str  # Its status once the person agrees: "Running the Dream Cycle…".


@dataclass(frozen=True)
class Change:
    """A checked change, ready for its approval."""

    setting: str
    label: str
    where: str  # "Settings › Memory & documents › Dream Cycle" ("" when it has no row).
    href: str  # The row in the app ("" when it has no row).
    before: Value | None  # None for an action (run the Dream Cycle now).
    after: Value
    tier: Tier
    title: str
    description: str
    apply: Callable[[], str]
    cancelled: str
    setup: dict | None = None
    question: str = ""  # A download's card asks this, as Row-Bot's other download cards do.
    undone: str = ""  # What the person's Undo says when it ran this change (else "… is back to …").
    # An action's card asks "{after}?" with this verb, and shows *cancelled* when the person declines.
    action: Action | None = None
    # False: the card shows before → after, but only the person puts it back (a chat's looser approval level).
    undoable: bool = True
    # Why only the person approves it, on a card of its own, whatever the approval level ("": the tier's rules).
    persons_own: str = ""
    not_here: Callable[[], str] | None = None  # Why it can't even be asked for here, or "".


@dataclass(frozen=True)
class Setting:
    id: str
    label: str
    page: str  # The Settings page's id ("" for the chat's own model).
    page_title: str
    anchor: str
    tier: Tier
    takes: str  # What values it takes, in words, for the model.
    prepare: Callable[["Setting", str], Change]
    current: Callable[[], Value] | None = None
    offered: Callable[[], bool] | None = None  # Listed for the model only while this is true (a preview's own row).

    @property
    def href(self) -> str:
        if not self.page:
            return ""
        return f"/settings/{self.page}" + (f"#{self.anchor}" if self.anchor else "")

    @property
    def where(self) -> str:
        return f"Settings › {self.page_title} › {self.label}" if self.page else ""


def _on_off(value: str) -> bool:
    text = value.strip().lower()
    if text in _ON:
        return True
    if text in _OFF:
        return False
    raise SettingRefused(f"Use 'on' or 'off', not '{value}'.")


def _switch(on: bool) -> Value:
    return Value("on" if on else "off", "On" if on else "Off")


def _change(setting: Setting, before: Value | None, after: Value, apply: Callable[[], str], *,
            title: str = "", description: str = "", cancelled: str = "", action: Action | None = None) -> Change:
    words = f"{before.words} → {after.words}" if before is not None else after.words
    named = f"t{setting.label[1:]}" if setting.label.startswith("This ") else setting.label
    return Change(setting.id, setting.label, setting.where, setting.href, before, after, setting.tier,
                  title or f"Change {named}", description or f"{setting.label}: {words}", apply,
                  cancelled or f"{setting.label} wasn't changed.", action=action)


# ── Saving through the Settings service (the same validation and write as the Settings page) ────


def _snapshot() -> dict:
    from row_bot.application.settings_snapshot import read_settings_snapshot

    return read_settings_snapshot(validate=lambda: None)


def _save(page: str, field_name: str, value: object) -> None:
    from row_bot.application.settings_commands import apply_settings_change

    apply_settings_change(page, field_name, value)


def _clear_agent_cache() -> None:
    from row_bot.agent import clear_agent_cache

    clear_agent_cache()


# ── Models ────────────────────────────────────────────────────────────────────


def _runtime_context() -> dict:
    try:
        from row_bot.agent import get_active_runtime_context

        context = get_active_runtime_context()
    except Exception:
        return {}
    return dict(context) if isinstance(context, dict) else {}


def chat_model_words(ref: str) -> str:
    """A Brain model as the person knows it: its pinned name and its ref."""
    if not ref:
        return "not chosen"
    from row_bot.providers.selection import pinned_model_choice_summaries

    for choice in pinned_model_choice_summaries("chat", include_inactive=True):
        if choice.get("canonical_ref") == ref and choice.get("display_name"):
            return f"{choice['display_name']} ({ref})"
    return ref


def _refuse_child_model_switch() -> None:
    if str(_runtime_context().get("runtime_surface") or "") in {"agent_child", "agent_child_resume"}:
        raise SettingRefused(
            "Child Agents cannot switch their own runtime model. Ask the parent to spawn the child with "
            "delegate_work(model=...) or use /agent --model=model:provider:model-id for explicit command spawns."
        )


def _resolve_chat_model(value: str) -> tuple[str, bool]:
    """(ref, starred): a Brain model the person named, starred or not, from a provider that is connected and
    whose catalog lists it as able to use tools; else refused with why."""
    from row_bot.providers.selection import (AmbiguousModelSelectionError, ModelSelectionError,
                                             resolve_catalog_model_selection)

    if not value.strip():
        raise SettingRefused("No model was given. Choose one of the pinned Brain models (row_bot_status 'model').")
    try:
        return resolve_catalog_model_selection(value, surface="chat", require_agent_ready=True,
                                               require_pinned=True).ref, True
    except Exception as starred_error:
        try:
            found = resolve_catalog_model_selection(value, surface="chat", require_agent_ready=True)
        except AmbiguousModelSelectionError as ambiguous:  # More than one provider lists it: it names each ref.
            raise SettingRefused(f"{ambiguous} Ask the person which they mean, then use its full ref.") from None
        except ModelSelectionError:  # Not anywhere: the pinned choices are what the person can pick from.
            raise SettingRefused(str(starred_error)) from None
        if found.source == "provider_ref":  # Not in any provider's catalog.
            raise SettingRefused(str(starred_error)) from None
    from row_bot.providers.custom import awaits_check
    from row_bot.providers.readiness import evaluate_agent_readiness

    # A catalog outlives a disconnect: the provider must still be set up and the model able to use tools.
    ready = evaluate_agent_readiness(found.ref, refresh_provider_status=False)
    if not ready.ready and not awaits_check(ready.provider_id, ready.model_id):
        raise SettingRefused(ready.user_message())
    return found.ref, False


def _cost_words(provider_id: str, unit: str = "message") -> str:
    """How a model is paid for, for its change card: a model with a price says it costs money (5.5.1)."""
    from row_bot.providers.catalog import get_provider_definition, provider_billing

    definition = get_provider_definition(provider_id)
    name = definition.display_name if definition is not None else provider_id
    billing = provider_billing(provider_id)
    if billing == "pay_per_use":
        return f" It costs money: {name} bills each {unit} to your key."
    if billing == "credits":
        return f" It costs money: each {unit} uses your {name} credits."
    if billing == "subscription":
        return f" It counts against your {name} plan."
    return ""


def _ref_cost_words(ref: str) -> str:
    from row_bot.providers.selection import parse_model_ref

    parsed = parse_model_ref(ref)
    return _cost_words(parsed[0]) if parsed else ""


_STARS_TOO = (" It isn't starred yet, so Row-Bot stars it too: it then shows in the model picker. Unstar it in "
              "Settings › Models.")


def _star(ref: str) -> None:
    from row_bot.providers.model_visibility import star_model

    star_model(ref)


def _main_model_now() -> Value:
    from row_bot.models import get_current_model

    ref = get_current_model() or ""
    return Value(ref, chat_model_words(ref))


def _prepare_default_model(setting: Setting, value: str, *, legacy: bool = False) -> Change:
    _refuse_child_model_switch()
    ref, starred = _resolve_chat_model(value)

    def apply() -> str:
        from row_bot.models import set_model

        if not starred:
            _star(ref)
        set_model(ref)
        _clear_agent_cache()
        return f"{'Active model' if legacy else 'Global default model'} changed to: {ref}"

    before, after = _main_model_now(), Value(ref, chat_model_words(ref))
    return _change(setting, before, after, apply, title="Change the main model",
                   description=(f"{setting.label}: {before.words} → {after.words}" + _ref_cost_words(ref)
                                + ("" if starred else _STARS_TOO)),
                   cancelled="Model change cancelled." if legacy else "Default model change cancelled.")


def _thread_id() -> str:
    return str(_runtime_context().get("thread_id") or "").strip()


def _chat_model_now() -> Value:
    from row_bot.threads import _get_thread_model_override

    thread_id = _thread_id()
    ref = _get_thread_model_override(thread_id) if thread_id else ""
    if not ref:
        return Value("default", f"the main model, {_main_model_now().words}")
    return Value(ref, chat_model_words(ref))


def _prepare_thread_model(setting: Setting, value: str) -> Change:
    _refuse_child_model_switch()
    thread_id = _thread_id()
    if not thread_id:
        raise SettingRefused("Cannot change the conversation model because no active thread is in context. "
                             "Use setting='default_model' only if you want to change the global default.")
    clear = value.strip().lower() in {"", "default", "inherit", "global"}
    ref, starred = ("", True) if clear else _resolve_chat_model(value)

    def apply() -> str:
        from row_bot.application.client_platform import client_platform_service
        from row_bot.models import get_current_model
        from row_bot.threads import _set_thread_model_override

        if not starred:
            _star(ref)
        revision = _set_thread_model_override(thread_id, ref)
        # The chat's model menu shows it at once, as when the person picks it there.
        client_platform_service.projection.publish(thread_id, "resource.changed", {"revision": revision})
        _clear_agent_cache()
        if clear:
            return f"Thread model override cleared; using global default: {get_current_model()}"
        return f"Thread model override changed to: {ref}"

    after = Value("default", "the main model") if clear else Value(ref, chat_model_words(ref))
    before = _chat_model_now()
    return _change(setting, before, after, apply, title="Change this chat's model",
                   description=(f"{setting.label}: {before.words} → {after.words}" + _ref_cost_words(ref)
                                + ("" if starred else _STARS_TOO)),
                   cancelled="Thread model change cancelled.")


def _vision_now() -> Value:
    from row_bot.tools.vision_tool import _get_vision_service

    model = str(_get_vision_service().model or "")
    return Value(model or "same as chat", model or "Same as the chat model")


def _prepare_vision_model(setting: Setting, value: str) -> Change:
    if value.strip().lower() in {"same as chat", "same", "default", "chat"}:
        model = ""
    else:
        model, error = resolve_model_update_value(value, surface="vision")
        if error or not model:
            raise SettingRefused(error or f"Vision model '{value}' not found. Pin a Vision model in Settings › Models first.")

    def apply() -> str:
        from row_bot.tools.vision_tool import _get_vision_service

        _get_vision_service().model = model
        _clear_agent_cache()
        return f"Vision model changed to: {model or 'the chat model'}"

    after = Value(model or "same as chat", model or "Same as the chat model")
    before = _vision_now()
    return _change(setting, before, after, apply,
                   description=f"{setting.label}: {before.words} → {after.words}" + _ref_cost_words(model))


def _watch_route_now() -> Value:
    from row_bot import video_watch_routes

    route = video_watch_routes.chosen()
    return (Value(route.id, f"{route.label} ({route.key})") if route is not None
            else Value(video_watch_routes.FRAMES, f"{video_watch_routes.FRAMES_LABEL} (on this computer)"))


def _prepare_watch_route(setting: Setting, value: str) -> Change:
    """Row-Bot's frames, or a native route that is offered and whose key is connected (5.6 W4, D4): turned on in
    chat only after the person said yes to what it sends and costs, which the change's card repeats."""
    from row_bot import video_watch_routes

    routes = {route.id: route for route in video_watch_routes.available()}
    options = {video_watch_routes.FRAMES: video_watch_routes.FRAMES_LABEL,
               **{route.id: route.label for route in routes.values()}}
    key = _pick(value, options)
    if key is None:
        waiting = _pick(value, {route.id: route.label for route in video_watch_routes.offered()})
        if waiting:
            route = video_watch_routes.ROUTES[waiting]
            raise SettingRefused(f"{route.label} needs {route.key} first, which only the person adds: "
                                 f"[Models](/settings/models?provider={route.provider}). Row-Bot never asks for "
                                 "keys in a chat.")
        raise SettingRefused(f"'{value}' isn't one of the choices. Use one of: {', '.join(options)}.")
    route = routes.get(key)
    after = (Value(route.id, f"{route.label} ({route.key})") if route is not None
             else Value(key, f"{video_watch_routes.FRAMES_LABEL} (on this computer)"))

    def apply() -> str:
        from row_bot.vision_runtime import get_vision_service

        get_vision_service().watch_route = key
        return f"Videos are now watched with {after.words}."

    before = _watch_route_now()
    cost = (". Nothing is sent." if route is None else f". {route.hint}" if route.plan
            else f". {route.hint} Each watch shows its cost.")
    return _change(setting, before, after, apply, description=f"{setting.label}: {before.words} → {after.words}{cost}")


def _media_options(setting_id: str) -> dict[str, str]:
    if setting_id == "image_gen_model":
        from row_bot.tools.image_gen_tool import get_available_image_models

        return get_available_image_models()
    from row_bot.tools.video_gen_tool import get_available_video_models

    return get_available_video_models()


def _media_now(setting_id: str) -> Value:
    if setting_id == "image_gen_model":
        from row_bot.tools.image_gen_tool import _get_configured_selection
    else:
        from row_bot.tools.video_gen_tool import _get_configured_selection
    current = str(_get_configured_selection() or "")
    return Value(current, _media_options(setting_id).get(current, current) or "not chosen")


def _prepare_media_model(setting: Setting, value: str) -> Change:
    options = _media_options(setting.id)
    chosen = normalize_media_model(value, options)
    if chosen not in options:
        names = ", ".join(sorted(options.values())[:6]) or "none yet: connect a provider in Settings › Models"
        raise SettingRefused(f"'{value}' isn't one of the {setting.label.lower()}s Row-Bot can use. Choose one of: {names}.")
    tool = "image_gen" if setting.id == "image_gen_model" else "video_gen"

    def apply() -> str:
        from row_bot.tools import registry

        registry.set_tool_config(tool, "model", chosen)
        kind = "Image" if tool == "image_gen" else "Video"
        return f"{kind} generation model set to: {chosen}"

    if tool == "image_gen":
        from row_bot.tools.image_gen_tool import _parse_model_config
    else:
        from row_bot.tools.video_gen_tool import _parse_model_config
    before, after = _media_now(setting.id), Value(chosen, options[chosen])
    cost = _cost_words(_parse_model_config(chosen)[0], "picture" if tool == "image_gen" else "video")
    return _change(setting, before, after, apply,
                   description=f"{setting.label}: {before.words} → {after.words}" + cost)


def _tokens_words(value: int | None) -> str:
    return "Auto" if value is None else f"{value:,} tokens"


def _context(value: str) -> int | None:
    if value.strip().lower() == "auto":
        return None
    from row_bot.models import validate_context_size

    try:
        return validate_context_size(value)
    except ValueError as exc:
        raise SettingRefused(f"{exc} Or use 'auto'.") from None


def _main_local_model() -> tuple[str, dict]:
    """The main model and its settings sheet, when it runs on this computer with a window Row-Bot sets (Ollama
    or Run on this computer); else refused."""
    from row_bot.application.client_local_model_settings import read_local_model_settings
    from row_bot.models import get_current_model

    ref = get_current_model() or ""
    try:
        view = read_local_model_settings(ref)
    except ValueError:
        view = None
    if view is None or not view["context"]["editable"]:
        raise SettingRefused("The main model's window isn't set here: it is a cloud model (use "
                             "cloud_reading_limit), its server sets it, or it is the personal model, which runs as "
                             "Learning trained it. Settings › Models says which.")
    return ref, view


def _window_words(size: int | None) -> str:
    return "Automatic" if size is None else f"{size // 1024}K tokens"


def _local_context_now() -> Value:
    _ref, view = _main_local_model()
    size = view["context"]["chosen"]
    return Value("auto" if size is None else str(size), _window_words(size))


def _prepare_local_context(setting: Setting, value: str) -> Change:
    size = _context(value)
    ref, view = _main_local_model()
    sizes = [item["tokens"] for item in view["context"]["choices"]]
    if size is not None and size not in sizes:
        raise SettingRefused(f"{view['name']} can read {', '.join(str(item) for item in sizes)} tokens here, "
                             "or use 'auto'.")

    def apply() -> str:
        from row_bot.application.client_local_model_settings import save_local_model_settings

        save_local_model_settings(ref, context=size, thinking=view["thinking"]["value"],
                                  reply_limit=view["reply_limit"]["value"], validate=lambda: None)
        return f"{view['name']} now reads {_window_words(size)}."

    before = view["context"]["chosen"]
    return _change(setting, Value("auto" if before is None else str(before), _window_words(before)),
                   Value("auto" if size is None else str(size), _window_words(size)), apply,
                   title=f"Change how much {view['name']} reads")


def _provider_context_now() -> Value:
    from row_bot.models import get_cloud_context_override

    size = get_cloud_context_override()
    return Value("auto" if size is None else str(size), _tokens_words(size))


def _prepare_provider_context(setting: Setting, value: str) -> Change:
    size = _context(value)

    def apply() -> str:
        from row_bot.models import clear_cloud_context_override, set_cloud_context_size

        clear_cloud_context_override() if size is None else set_cloud_context_size(size)
        return f"Cloud reading limit set to {_tokens_words(size)}."

    return _change(setting, _provider_context_now(), Value("auto" if size is None else str(size), _tokens_words(size)),
                   apply, title="Change the Cloud reading limit")


# ── Preferences, Voice and System rows (saved through the Settings service) ───


def _field_now(page: str, *path: str) -> object:
    value: object = _snapshot()[page]
    for key in path:
        value = value[key]  # type: ignore[index]
    return value


def _prepare_name(setting: Setting, value: str) -> Change:
    name = " ".join(value.split())
    if not name or len(name) > 128:
        raise SettingRefused("The assistant's name needs 1 to 128 characters.")
    current = str(_field_now("preferences", "identity", "name"))

    def apply() -> str:
        _save("preferences", "identity.name", name)
        _clear_agent_cache()
        return f"Assistant name changed to: {name}"

    return _change(setting, Value(current, current), Value(name, name), apply)


def _prepare_personality(setting: Setting, value: str) -> Change:
    from row_bot.identity import sanitize_personality

    text = sanitize_personality(value)
    if len(value.strip()) > 200:
        raise SettingRefused("A personality can be up to 200 characters.")
    current = str(_field_now("preferences", "identity", "personality"))

    def apply() -> str:
        _save("preferences", "identity.personality", text)
        _clear_agent_cache()
        removed = " (Some text was removed due to disallowed patterns.)" if text != value.strip() else ""
        return "Personality updated." + removed

    return _change(setting, Value(current, current or "(none)"), Value(text, text or "(none)"), apply)


def _switch_setting(page: str, field_name: str, path: tuple[str, ...], result: Callable[[bool], str], *,
                    after_save: Callable[[bool], None] | None = None,
                    check: Callable[[bool], None] | None = None) -> Callable[[Setting, str], Change]:
    def prepare(setting: Setting, value: str) -> Change:
        on = _on_off(value)
        if check is not None:
            check(on)

        def apply() -> str:
            _save(page, field_name, on)
            if after_save is not None:
                after_save(on)
            return result(on)

        return _change(setting, _switch(bool(_field_now(page, *path))), _switch(on), apply,
                       title=f"Turn {'on' if on else 'off'} {setting.label}")

    return prepare


def _switch_now(page: str, *path: str) -> Callable[[], Value]:
    return lambda: _switch(bool(_field_now(page, *path)))


def _dream_window_now() -> Value:
    dream = _field_now("preferences", "dream_cycle")
    start, end = int(dream["window_start"]), int(dream["window_end"])  # type: ignore[index]
    return Value(f"{start}-{end}", f"{start}:00–{end}:00")


def _prepare_dream_window(setting: Setting, value: str) -> Change:
    match = re.fullmatch(r"\s*(\d{1,2})\s*[-–]\s*(\d{1,2})\s*", value)
    start, end = (int(match.group(1)), int(match.group(2))) if match else (-1, -1)
    if not (0 <= start <= 23 and 0 <= end <= 23) or start == end:
        raise SettingRefused(f"Invalid dream window '{value}'. Use 'START-END' with two different hours 0–23 "
                             "(e.g. '1-5').")

    def apply() -> str:
        _save("preferences", "dream_cycle.window_start", start)
        _save("preferences", "dream_cycle.window_end", end)
        return f"Dream cycle window set to {start}:00–{end}:00."

    return _change(setting, _dream_window_now(), Value(f"{start}-{end}", f"{start}:00–{end}:00"), apply,
                   title="Change the Dream Cycle hours")


def _prepare_run_dream(setting: Setting, value: str) -> Change:
    if value.strip().lower() not in {"now", "", "run"}:
        raise SettingRefused("Use 'now' to run the Dream Cycle.")
    if not bool(_field_now("preferences", "dream_cycle", "enabled")):
        raise SettingRefused("The Dream Cycle is off. Turn it on first (setting 'dream_cycle').")

    def apply() -> str:
        import threading

        from row_bot.dream_cycle import run_dream_cycle

        def run() -> None:
            try:
                run_dream_cycle()
            except Exception:
                logger.error("Manual dream cycle failed", exc_info=True)

        threading.Thread(target=run, name="manual-dream-cycle", daemon=True).start()
        return "Dream cycle started in background. It may take a few minutes to complete."

    return _change(setting, None, Value("now", "Run the Dream Cycle now"), apply, title="Run the Dream Cycle now",
                   description="Tidy up memory now instead of waiting for its hours.",
                   cancelled="The Dream Cycle didn't run.", action=Action("Run", "Running the Dream Cycle…"))


_PAYMENTS = "[Payments](/settings/payments)"
_RESUME = {"off", "resume", "unpause", "start", "no", "false", "0"}


# payments.PREVIEW_ENV, read here: every turn binds its tools, and with the preview off Payments import nothing.
_PAYMENTS_PREVIEW = "ROW_BOT_PAYMENTS_PREVIEW"


def _payments_offered() -> bool:
    """Offered with the preview and the person's own switch on: with Payments off there's nothing to pause. Turning
    the switch on or off rebuilds the tools for the next turn (client_payments.update_settings)."""
    if os.environ.get(_PAYMENTS_PREVIEW, "").strip() != "1":
        return False
    import row_bot.payments as payments

    return payments.preview() and payments.settings().enabled


def _prepare_pause_payments(setting: Setting, value: str) -> Change:
    """The kill switch, asked for in a chat: pause only. Resuming is the person's own, in Settings › Payments: no
    value resumes, and there is no Undo for the model to call."""
    import row_bot.payments as payments

    text = value.strip().lower()
    if text in _RESUME:
        raise SettingRefused(f"Only the person resumes payments, in {_PAYMENTS}. Row-Bot can pause them, never "
                             "resume them.")
    if text not in {"", "now", "on", "pause", "paused", "yes", "true", "1"}:
        raise SettingRefused("Use 'now' to pause every payment.")
    if not payments.preview():
        raise SettingRefused("Payments aren't part of this Row-Bot, so there's nothing to pause.")
    current = payments.settings()
    if current.paused:
        raise SettingRefused(f"Payments are already paused. Only the person resumes them, in {_PAYMENTS}.")
    if not current.enabled:
        raise SettingRefused("Payments are off, so nothing pays and there's nothing to pause.")

    def apply() -> str:
        from row_bot.application.client_payments import set_paused

        set_paused(True)  # As Settings › Payments' Pause: every payment not yet sent stops, Link's requests too.
        return (f"Payments are paused: nothing pays, and every payment not yet sent was stopped. Only the person "
                f"resumes them, in {_PAYMENTS}.")

    # No Undo (no 'before'): resuming is the person's own, in Settings › Payments.
    change = _change(setting, None, Value("paused", "Pause payments"), apply, title="Pause payments",
                     description="Pause every payment at once: nothing pays, and every payment not yet sent stops. "
                                 "Only you resume them, in Settings › Payments.",
                     cancelled="Payments weren't paused.", action=Action("Pause", "Pausing payments…"))
    # Its card opens Payments, where resuming is: a page of its own while the preview is on, with no searchable row.
    return replace(change, where="Settings › Payments", href="/settings/payments")


def _chat_apps() -> dict[str, str]:
    from row_bot.channels import registry

    return {channel.name: str(getattr(channel, "display_name", "") or channel.name)
            for channel in registry.all_channels()}


def _prepare_restart_channel(setting: Setting, value: str) -> Change:
    """Restart a chat app that's meant to be running: stopped by a fault, or stuck. Never one the person turned off,
    and never one that isn't set up; its settings, pairing and allow-list stay, and nothing is sent."""
    from row_bot.channels import config as channel_config, registry

    apps = _chat_apps()
    name = _pick(value, apps)
    if name is None:
        known = ", ".join(apps) or "none here"
        raise SettingRefused(f"'{value}' isn't a chat app Row-Bot has. Use one of: {known}.")
    channel, label = registry.get(name), apps[name]
    here = f"[Apps](/settings/apps/{name})" if re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", name) else "[Apps](/settings/apps)"
    if channel is None or not channel.is_set_up():
        raise SettingRefused(f"{label} isn't set up: the person sets it up in {here}.")
    if not channel.is_running() and not bool(channel_config.get(name, "auto_start", False)):
        raise SettingRefused(f"{label} is off because the person turned it off; they turn it on in {here}. Row-Bot "
                             "restarts only a chat app that's meant to be running.")

    def apply() -> str:
        from row_bot.channels.base import ChannelStartRefused

        try:
            started = registry.restart(name)
        except ChannelStartRefused as refused:
            return f"{label} didn't start again: {refused}"
        except registry.RestartUnavailable:
            return f"{label} can't be restarted right now. The person can restart it in {here}."
        finally:
            try:
                from row_bot.integrations import builtin

                builtin.changed()  # Apps and Monitor show it as it is now.
            except Exception:
                logger.debug("Couldn't refresh the apps after restarting %s", name, exc_info=True)
        if not started:
            return f"{label} didn't start again. Check it in {here}."
        # Who checks is said: a model read "Send it a message" as its own next step (qwen3.8:27b, #1852).
        return f"Restarted {label}. Nothing was sent; to check it, the person messages it from {label}."

    return _change(setting, None, Value(name, f"Restart {label}"), apply, title=f"Restart {label}",
                   description=f"Stop {label} and start it again as it's set up. Its settings, pairing and who may "
                               "message it stay the same, and nothing is sent.",
                   cancelled=f"{label} wasn't restarted.", action=Action("Restart", f"Restarting {label}…"))


_UNDO_BACKUP = "delete:"
_BACKUP_TOKEN = re.compile(r"[a-f0-9]{32}")


def _prepare_back_up_now(setting: Setting, value: str) -> Change:
    """Back up now, asked in a chat: the same local backup as Settings › Data's, into the workspace's Backups folder
    on this computer, never anywhere else (no value names a place). Its Undo deletes the one file it made."""
    import uuid
    from dataclasses import replace

    from row_bot.application import client_data_backup as backups
    from row_bot.application.client_platform import ClientPlatformError

    text = value.strip()
    if text.lower().startswith(_UNDO_BACKUP):
        token = text[len(_UNDO_BACKUP):].strip().lower()
        found = backups.backup_made(token) if _BACKUP_TOKEN.fullmatch(token) else None
        if found is None:
            raise SettingRefused("That backup isn't there as Row-Bot made it any more, so it's left alone.")

        def delete() -> str:
            if not backups.delete_backup_made(token):
                raise SettingRefused("That backup changed or went since, so it's left alone.")
            return f"Deleted the backup Row-Bot made, {found['name']}."

        undo = _change(setting, Value(token, found["name"]), Value("deleted", "Deleted"), delete,
                       title="Delete the backup Row-Bot made", description=f"Delete {found['name']}, which Row-Bot "
                       "made when asked: only that file.", cancelled="The backup was kept.",
                       action=Action("Delete", "Deleting the backup…"))
        # A deleted file can't be brought back, so deleting it offers no Undo.
        return replace(undo, undone=f"Undone: deleted the backup Row-Bot made, {found['name']}.", undoable=False)
    if text.lower() not in {"", "now", "yes", "on", "back up", "backup"}:
        raise SettingRefused("Use 'now' to back up into the Backups folder on this computer; Row-Bot backs up "
                             "nowhere else.")
    folder = backups._folder_words()
    if backups._workspace() is None:  # Nothing is made before it's approved, the Backups folder included.
        raise SettingRefused("There's no workspace folder to keep backups in. The person chooses one in "
                             "[Workspace folder](/settings/system#workspace-folder).")
    missing = backups.backup_room()
    if missing is not None:
        raise SettingRefused(f"There isn't room for a backup: {missing.words()} The person can free up space in "
                             "[Storage](/settings/storage).")
    token = uuid.uuid4().hex

    def apply() -> str:
        try:
            made = backups.back_up_and_wait(token)
        except ClientPlatformError as error:
            if error.code == "data_job_running":
                raise SettingRefused("A backup or restore is already running; Settings › Data shows it.") from None
            raise
        if not made and backups.job_code() == "backup_storage_full":
            missing = backups.backup_room()
            words = f" {missing.words()}" if missing is not None else ""
            return (f"There wasn't room for the backup, so nothing was written.{words} The person can free up space "
                    "in [Storage](/settings/storage).")
        if not made:
            return (f"The backup didn't finish ({backups.job_code() or 'backup_failed'}). Settings › Data says "
                    "what happened.")
        return (f"Backed up to {made['folder']} › {made['name']} on this computer ({_size_words(made['size'])}). "
                "Keys and passwords are never in a backup.")

    # What its step's card says: "Backed up to …", and once undone, "Undone: deleted the new backup".
    return _change(setting, Value(_UNDO_BACKUP + token, "deleted the new backup"), Value(token, f"Backed up to {folder}"),
                   apply, title="Back up now",
                   description=f"Back up Row-Bot's data now into a zip in {folder} on this computer, as Settings › "
                               "Data does. Keys and passwords are never in it.",
                   cancelled="No backup was made.", action=Action("Back up", "Backing up…"))


def _size_words(size: int) -> str:
    from row_bot.disk_space import size_words

    return size_words(size)


def _log_now() -> Value:
    level = str(_field_now("system", "logging", "level")).upper()
    return Value(level.lower(), level.capitalize())


def _prepare_log_detail(setting: Setting, value: str) -> Change:
    level = _LOG_LEVELS.get(value.strip().lower())
    if level is None:
        raise SettingRefused("Use debug, info, warning or error.")

    def apply() -> str:
        _save("system", "logging.level", level)
        return f"Log detail set to {level.capitalize()}. It applies from Row-Bot's next start."

    return _change(setting, _log_now(), Value(level.lower(), level.capitalize()), apply)


# ── Downloads the person asks for (only the person approves them, under every level) ──


def _now_only(value: str, what: str) -> None:
    if value.strip().lower() not in {"now", "", "download", "yes", "on"}:
        raise SettingRefused(f"Use 'now' to download {what}.")


def _download(setting: Setting, apply: Callable[[], str], *, title: str, question: str, description: str) -> Change:
    from dataclasses import replace

    proposed = _change(setting, None, Value("now", "Download now"), apply, title=title, description=description,
                       cancelled="The person didn't allow the download; nothing was downloaded. Don't ask again "
                                 "unless they ask.")
    return replace(proposed, question=question)


def _failed(what: str, error: Exception) -> str:
    from row_bot import disk_space

    if isinstance(error, disk_space.NotEnoughSpace):
        return f"{what} couldn't be downloaded: {error} {disk_space.TELL_THE_PERSON}"
    return f"{what} couldn't be downloaded: {error}"


def _once(size: str) -> str:
    """A download's size as its card says it: "a one-time 486 MB"."""
    return f"a one-time {size.removeprefix('about ')}"


def _voice_question(parts: list) -> str:
    """What Set up voice asks, in plain words: each part's own name is in the card's details."""
    kinds = ["voice" if part.id == "kokoro" else "speech model" for part in parts]
    if len(parts) == 1:
        return f"To set up voice, Row-Bot needs a one-time download: a {kinds[0]} ({parts[0].size})."
    each = [f"a {kind} ({part.size})" for kind, part in zip(kinds, parts)]
    count = {2: "two", 3: "three"}.get(len(parts), str(len(parts)))
    return f"To set up voice, Row-Bot needs {count} one-time downloads: {', '.join(each[:-1])} and {each[-1]}."


def _prepare_voice_setup(setting: Setting, value: str) -> Change:
    from row_bot.data_paths import models_folder_words
    from row_bot.voice import setup as voice_setup

    _now_only(value, "what voice needs")
    parts = voice_setup.missing()
    if not parts:
        raise SettingRefused("Voice is already set up: Talk, Dictate and spoken replies have what they need. If "
                             "Talk still fails, row_bot_status 'voice' says why.")

    def apply() -> str:
        try:
            done = voice_setup.run()
        except Exception as error:  # A network, fingerprint or disk problem: said in words.
            logger.warning("Setting up voice failed", exc_info=True)
            return _failed("Voice", error)
        return " ".join(done) + " The person can press Talk now."

    return _download(setting, apply, title="Set up voice",
                     question=_voice_question(parts),
                     description=(f"Row-Bot will download {voice_setup.describe(parts)}, and keep "
                                  f"{'it' if len(parts) == 1 else 'them'} in {models_folder_words()}. "
                                  "Voice then runs on this computer, so what you say never leaves it."))


def _prepare_browser_runtime(setting: Setting, value: str) -> Change:
    from row_bot.browser.runtime import (DISK_WORDS, DOWNLOAD_HOST, browser_download,
                                         check_managed_browser_runtime)

    _now_only(value, "Row-Bot's browser")
    if check_managed_browser_runtime().ready:
        raise SettingRefused("Row-Bot's own browser is already installed.")
    size = browser_download().words

    def apply() -> str:
        from row_bot.browser.runtime import install_managed_browser_runtime

        try:
            result = install_managed_browser_runtime()
        except Exception as error:
            logger.warning("Installing Row-Bot's browser failed", exc_info=True)
            return _failed("Row-Bot's browser", error)
        if not result.ok:
            return f"Row-Bot's browser couldn't be downloaded: {result.message}"
        return "Row-Bot's browser is installed: websites work in the next step."

    return _download(setting, apply, title="Download Row-Bot's browser",
                     question=f"To use its own browser, Row-Bot needs a one-time download ({size}).",
                     description=(f"Row-Bot will download Chromium, the open-source browser Chrome is built on: "
                                  f"{size} from {DOWNLOAD_HOST}, {DISK_WORDS} once unpacked in "
                                  "Row-Bot's data folder. Row-Bot uses it when this computer has no Chrome or "
                                  "Edge, or when you choose it."))


def _prepare_search_model(setting: Setting, value: str) -> Change:
    from row_bot.data_paths import models_folder_words
    from row_bot.disk_space import size_words
    from row_bot.embedding_config import LOCAL_MODELS, get_embedding_config
    from row_bot.embedding_providers import get_local_embedding_status

    _now_only(value, "the search model")
    config = get_embedding_config()
    if config.get("provider") != "local":
        raise SettingRefused("Documents and memory are searched with a cloud model, so there's nothing to "
                             "download. [Search model](/settings/models#search-model) chooses.")
    status = get_local_embedding_status(config=config)
    if status["state"] in {"ready", "cached", "loading"}:
        raise SettingRefused(f"The search model ({status['label']}) is already downloaded.")
    key = str(status["model_key"])
    model = LOCAL_MODELS[key]
    size = "about " + size_words(int(model["download_bytes"]))  # Every download card says its size.

    def apply() -> str:
        from row_bot.embedding_providers import download_local_embedding_model

        try:
            download_local_embedding_model(key)
        except Exception as error:
            logger.warning("Downloading the search model failed", exc_info=True)
            return _failed("The search model", error)
        return f"The search model ({status['label']}) is downloaded."

    return _download(setting, apply, title="Download the search model",
                     question=f"To search your documents and memory, Row-Bot needs {_once(size)} download.",
                     description=(f"Row-Bot will download {status['label']} ({size}, from Hugging Face, "
                                  f"{model['model']}) and keep it in {models_folder_words()}. It finds things in "
                                  "your documents and memory on this computer."))


_TOO_BIG = "doesn't fit this computer's memory"


def _prepare_local_model(setting: Setting, value: str) -> Change:
    """A model to run on this computer (Run on this computer, E1): downloaded in the background, with progress in
    Settings › Models. 'recommended' is the one Row-Bot suggests for this computer."""
    from row_bot.application import client_local_runtime
    from row_bot.disk_space import TELL_THE_PERSON
    from row_bot.disk_space import size_words
    from row_bot.local_runtime import builds

    view = client_local_runtime.snapshot()
    if view["state"] == "unavailable":
        raise SettingRefused("Row-Bot can't run models on this computer (no llama.cpp build for it). "
                             "[Models](/settings/models#download-with-row-bot) says why.")
    if view["state"] == "downloading":
        raise SettingRefused("A download is already running: [Models](/settings/models#download-with-row-bot) "
                             "shows its progress.")
    rows = {row["id"]: row for row in view["models"]}
    wanted = view["recommended"] if value.strip().lower() in {"", "recommended"} else _pick(
        value, {row["id"]: row["name"] for row in view["models"]})
    if not wanted:
        raise SettingRefused("No model fits this computer well. Use one of: "
                             + ", ".join(row["name"] for row in view["models"]) + ".")
    row = rows[wanted]
    if row["installed"]:
        raise SettingRefused(f"{row['name']} is already downloaded: choose it with default_model "
                             f"({row['model_ref']}).")
    if row["fit"] == "too_big":
        raise SettingRefused(f"{row['name']} {_TOO_BIG}. Choose a smaller one: "
                             + ", ".join(item["name"] for item in view["models"]
                                         if item["fit"] != "too_big") + ".")
    size = size_words(int(row["download_bytes"]))
    sources = "Hugging Face" if view["build_installed"] else f"Hugging Face, and llama.cpp {builds.RELEASE} from GitHub"

    def apply() -> str:
        after = client_local_runtime.install_model(wanted, int(row["download_bytes"]))
        if after["failure"] is not None:
            reason = after["failure"].get("reason", "")
            if reason == "out_of_disk":
                return (f"{row['name']} wasn't downloaded: there isn't enough free space. "
                        f"{TELL_THE_PERSON}")
            return f"{row['name']} couldn't start downloading ({reason or 'it failed'}). Try again in Models."
        return (f"{row['name']} is downloading in the background ({size}); "
                "[Models](/settings/models#download-with-row-bot) shows its progress. Once it's done it can be the "
                f"main model: default_model {row['model_ref']}.")

    return _download(setting, apply, title=f"Download {row['name']}",
                     question=f"To run {row['name']} on this computer, Row-Bot needs {_once(size)} download.",
                     description=(f"Row-Bot will download {row['name']} ({size}, from {sources}). It runs on this "
                                  "computer, without sending your chats anywhere. Models in Settings shows the "
                                  "download and can remove it."))


def _prepare_speech_model(setting: Setting, value: str) -> Change:
    """A faster speech-to-text model for Talk (Settings › Voice): downloaded in the background; once it's in,
    Talk listens with it, as Settings' Download does. 'recommended' is the one that suits this computer."""
    from row_bot.application import client_speech_models
    from row_bot.disk_space import TELL_THE_PERSON
    from row_bot.disk_space import size_words

    view = client_speech_models.snapshot()
    if view["state"] == "unavailable":
        raise SettingRefused("Faster speech models can't run on this computer. Talk keeps its own model: "
                             "[Voice](/settings/voice#talk).")
    if view["state"] == "downloading":
        raise SettingRefused("A speech model is already downloading: [Voice](/settings/voice#talk) shows its "
                             "progress.")
    rows = {row["id"]: row for row in view["models"]}
    wanted = view["recommended"] if value.strip().lower() in {"", "recommended"} else _pick(
        value, {row["id"]: row["name"] for row in view["models"]})
    if not wanted:
        raise SettingRefused("Use 'recommended' or one of: " + ", ".join(row["name"] for row in view["models"]) + ".")
    row = rows[wanted]
    if row["installed"]:
        raise SettingRefused(f"{row['name']} is already downloaded: [Voice](/settings/voice#talk) chooses which "
                             "model Talk listens with.")
    size = size_words(int(row["download_bytes"]))

    def apply() -> str:
        after = client_speech_models.install(wanted, int(row["download_bytes"]))
        if after["failure"] is not None:
            reason = after["failure"].get("reason", "")
            if reason == "out_of_disk":
                return f"{row['name']} wasn't downloaded: there isn't enough free space. {TELL_THE_PERSON}"
            return f"{row['name']} couldn't start downloading ({reason or 'it failed'}). Try again in Voice."
        return (f"{row['name']} is downloading in the background ({size}); [Voice](/settings/voice#talk) shows its "
                "progress. Once it's in, Talk listens with it.")

    return _download(setting, apply, title=f"Download {row['name']}",
                     question=f"To use {row['name']} for Talk, Row-Bot needs {_once(size)} download.",
                     description=(f"Row-Bot will download {row['name']} ({size}, from {row['source']}; licence "
                                  f"{row['licence']}). It listens on this computer, so what you say stays here. "
                                  "Once it's in, Talk uses it. Voice in Settings shows the download and can "
                                  "remove it."))


# ── Choices saved through the Settings table (voice, updates, the window) ──────


def _checked(page: str, field_name: str, value: object, words: str) -> object:
    """*value* as the Settings table saves it, or refused before anyone is asked."""
    from row_bot.application.settings_commands import SettingsCommandError, check_settings_value

    try:
        return check_settings_value(page, field_name, value)
    except SettingsCommandError:
        raise SettingRefused(words) from None


def _pick(value: str, options: dict[str, str]) -> str | None:
    """The option *value* names, by its id or its words (case and spacing ignored)."""
    wanted = normalize_lookup_token(value)
    for key, words in options.items():
        short = re.sub(r"\s*\([^)]*\)\s*$", "", words)  # "Bella" for "Bella (American Female)"
        if wanted in {normalize_lookup_token(key), normalize_lookup_token(words), normalize_lookup_token(short)}:
            return key
    return None


def _choice(page: str, field_name: str, path: tuple[str, ...], options: Callable[[], dict[str, str]], *,
            check: Callable[[str], None] | None = None) -> tuple[Callable[[Setting, str], Change],
                                                                 Callable[[], Value]]:
    """A row that takes one of *options* (id → words), saved through the Settings table."""
    def now() -> Value:
        current = str(_field_now(page, *path))
        return Value(current, options().get(current, current))

    def prepare(setting: Setting, value: str) -> Change:
        choices = options()
        key = _pick(value, choices)
        if key is None:
            raise SettingRefused(f"'{value}' isn't one of the choices. Use one of: {', '.join(choices.values())}.")
        if check is not None:
            check(key)
        saved = _checked(page, field_name, key, f"{setting.label} can't be {choices[key]} here.")

        def apply() -> str:
            _save(page, field_name, saved)
            return f"{setting.label} is now {choices[key]}."

        return _change(setting, now(), Value(key, choices[key]), apply)

    return prepare, now


def _snapshot_choices(name: str) -> Callable[[], dict[str, str]]:
    return lambda: {row["value"]: row["label"] for row in _snapshot()["voice"][name]}


def _cloud_key_check(part: str) -> Callable[[str], None]:
    def check(key: str) -> None:
        from row_bot.voice import cloud_speech

        found = cloud_speech.option(key, part)  # type: ignore[arg-type]
        if found is not None and not cloud_speech.key_saved(found):
            raise SettingRefused(f"{found.label} needs its key first, which only the person adds: "
                                 "[Voice](/settings/voice). Row-Bot never asks for keys in a chat.")
    return check


def _languages() -> dict[str, str]:
    from row_bot.voice import languages

    return {languages.AUTO: "Detect it", **languages.LANGUAGES}


_TALK_WITH = _choice("voice", "runtime.talk_provider", ("runtime", "talk_provider"),
                     _snapshot_choices("talk_providers"), check=_cloud_key_check("listen"))
_SPEAK_WITH = _choice("voice", "runtime.speech_output_provider", ("runtime", "speech_output_provider"),
                      _snapshot_choices("speech_output_providers"), check=_cloud_key_check("speak"))
_NEXT_LIVE = "It's used the next time Live voice starts with OpenAI Realtime."


def _prepare_realtime_voice(setting: Setting, value: str) -> Change:
    """The voice OpenAI Realtime speaks with in Live voice (Settings › Voice › Live voice)."""
    choices = _snapshot_choices("realtime_voice_options")()
    key = _pick(value, choices)
    if key is None:
        raise SettingRefused(f"'{value}' isn't one of OpenAI Realtime's voices. Use one of: "
                             f"{', '.join(choices.values())}.")
    saved = _checked("voice", "runtime.realtime_voice", key, f"Realtime voice can't be {choices[key]} here.")

    def apply() -> str:
        _save("voice", "runtime.realtime_voice", saved)
        return f"Realtime voice is now {choices[key]}. {_NEXT_LIVE}"

    return _named("Realtime voice", _change(setting, _realtime_voice_now(), Value(key, choices[key]), apply,
                                            title="Change Realtime voice",
                                            cancelled="Realtime voice wasn't changed."))


def _named(label: str, change: Change) -> Change:
    """*change* called by its own control's name (Live voice's row holds two: Realtime voice and Realtime model)."""
    from dataclasses import replace

    words = f"{change.before.words} → {change.after.words}" if change.before is not None else change.after.words
    return replace(change, label=label, description=f"{label}: {words}")


def _realtime_voice_now() -> Value:
    current = str(_field_now("voice", "runtime", "realtime_voice"))
    return Value(current, _snapshot_choices("realtime_voice_options")().get(current, current))


_REALTIME_DEFAULT = "gpt-realtime-2"


def _prepare_realtime_model(setting: Setting, value: str) -> Change:
    """OpenAI Realtime's model in Live voice: a gpt-realtime model name, as Settings' Realtime model takes."""
    text = value.strip()
    model = _REALTIME_DEFAULT if text.lower() in {"default", "the default", "reset"} else text
    saved = _checked("voice", "runtime.realtime_model", model,
                     f"'{value}' isn't a gpt-realtime model. Use a name like {_REALTIME_DEFAULT} (the default) or "
                     "gpt-realtime-mini.")

    def apply() -> str:
        _save("voice", "runtime.realtime_model", saved)
        return f"Realtime model is now {saved}. {_NEXT_LIVE}"

    return _named("Realtime model", _change(setting, _realtime_model_now(), Value(str(saved), str(saved)), apply,
                                            title="Change Realtime model",
                                            cancelled="Realtime model wasn't changed."))


def _realtime_model_now() -> Value:
    current = str(_field_now("voice", "runtime", "realtime_model") or _REALTIME_DEFAULT)
    return Value(current, current)


_READ_ALOUD_VOICE = _choice("voice", "tts.voice", ("tts", "voice"), _snapshot_choices("tts_voice_options"))
_LANGUAGE = _choice("voice", "runtime.speech_language", ("runtime", "speech_language"), _languages)
_PAUSE = _choice("voice", "runtime.turn_eagerness", ("runtime", "turn_eagerness"),
                 lambda: {"relaxed": "Wait longer", "normal": "Normal", "eager": "Answer quickly"})
_UPDATE_CHANNEL = _choice("preferences", "updates.channel", ("updates", "channel"),
                          lambda: {"stable": "Stable", "beta": "Beta"})
_WINDOW = _choice("preferences", "window_mode", ("window_mode",),
                  lambda: {"native": "Its own window", "browser": "Your browser"})


# ── The look (SB2): saved by the server, so every open window shows a change at once ──────────

_LOOKS = {
    "appearance": {"system": "System (follows the device)", "light": "Light", "dark": "Dark"},
    "accent": {"blue": "Blue", "teal": "Teal", "violet": "Violet", "amber": "Amber"},
    "density": {"comfortable": "Comfortable", "compact": "Compact"},
}


def _look_saved() -> dict:
    from row_bot import appearance

    return appearance.load() or {"version": 1, "appearance": "system", "accent": "blue", "density": "comfortable",
                                 "reduce_transparency": False}


def _save_look(name: str, value: object) -> None:
    from row_bot import appearance

    appearance.save({**_look_saved(), name: value})


def _look(name: str) -> tuple[Callable[[Setting, str], Change], Callable[[], Value]]:
    options = _LOOKS[name]

    def now() -> Value:
        current = str(_look_saved()[name])
        return Value(current, options.get(current, current))

    def prepare(setting: Setting, value: str) -> Change:
        key = _pick(value, options)
        if key is None:
            raise SettingRefused(f"'{value}' isn't one of the choices. Use one of: {', '.join(options.values())}.")

        def apply() -> str:
            _save_look(name, key)
            return f"{setting.label} is now {options[key]} in every open Row-Bot window."

        return _change(setting, now(), Value(key, options[key]), apply)

    return prepare, now


def _transparency_now() -> Value:
    return _switch(_look_saved()["reduce_transparency"] is True)


def _prepare_transparency(setting: Setting, value: str) -> Change:
    on = _on_off(value)

    def apply() -> str:
        _save_look("reduce_transparency", on)
        return f"Reduce transparency is now {'on' if on else 'off'} in every open Row-Bot window."

    return _change(setting, _transparency_now(), _switch(on), apply)


def _speed_now() -> Value:
    speed = float(_field_now("voice", "tts", "speed"))  # type: ignore[arg-type]
    return Value(f"{speed:g}", f"{speed:g}×")


def _prepare_speed(setting: Setting, value: str) -> Change:
    try:
        speed = float(value.strip().rstrip("x×"))
    except ValueError:
        raise SettingRefused("Use a speed from 0.5 to 2 (1 is normal).") from None
    saved = _checked("voice", "tts.speed", speed, "Use a speed from 0.5 to 2 (1 is normal).")

    def apply() -> str:
        _save("voice", "tts.speed", saved)
        return f"Read aloud speed is now {speed:g}×."

    return _change(setting, _speed_now(), Value(f"{speed:g}", f"{speed:g}×"), apply,
                   title="Change the read-aloud speed")


_WAKE_WORD = _switch_setting("voice", "runtime.wake_word", ("runtime", "wake_word"),
                             lambda on: "Row-Bot listens for \u201cHey Row-Bot\u201d while its desktop app is "
                             "open on this computer." if on else "Wake word turned off.")


def _learning_now() -> Value:
    learning = _field_now("learning")
    if not learning["enabled"]:  # type: ignore[index]
        return Value("off", "Off")
    return Value("paused", "Paused") if learning["paused"] else Value("on", "On")  # type: ignore[index]


def _prepare_learning(setting: Setting, value: str) -> Change:
    wanted = value.strip().lower()
    if wanted not in {"pause", "paused", "off"}:
        raise SettingRefused("Row-Bot can only pause Learning or turn it off. Resuming it or turning it on is the "
                             "person's own: [Learning](/settings/learning).")
    before = _learning_now()
    if before.canonical == "off" or (wanted.startswith("pause") and before.canonical == "paused"):
        raise SettingRefused(f"Learning is already {before.words.lower()}.")
    off = wanted == "off"

    def apply() -> str:
        _save("learning", "enabled" if off else "paused", False if off else True)
        if off:
            return "Learning is off: nothing new is recorded, tested or trained. Its data stays until deleted."
        return "Learning is paused: nothing new is recorded, tested or trained."

    after = Value("off", "Off") if off else Value("paused", "Paused")
    return _change(setting, before, after, apply, title="Turn off Learning" if off else "Pause Learning")


# Row-Bot only makes a chat stricter; loosening it (Hands-off above all) is the person's own, in its level menu.
_STRICTER = {"block": "Block", "approve": "Ask", "auto": "Auto"}
# What each level does, as the level picker says it under its name.
_LEVEL_DOES = {"block": "nothing that makes changes runs or asks", "approve": "it asks before anything that makes changes",
               "auto": "a reviewer approves what the person asked for; the rest asks"}
# How people say the level they want, as the picker names it: "ask first" is Ask; Block changes nothing at all.
_LEVEL_WORDS = {
    "approve": ("ask", "ask first", "ask me first", "ask before", "ask me before", "ask before anything",
                "ask me before anything", "ask before changing anything", "check with me", "check with me first",
                "confirm first", "approve", "approval"),
    "block": ("block", "blocked", "don't change anything", "dont change anything", "change nothing",
              "nothing at all", "read only", "read-only", "hands off everything"),
    "auto": ("auto", "automatic", "reviewer"),
}


def _chat_level_named(value: str) -> str | None:
    """The level *value* names: the picker's words or how people say it ("ask me first" is Ask)."""
    wanted = normalize_lookup_token(value.strip().rstrip(".!"))
    for key, phrases in _LEVEL_WORDS.items():
        if wanted in {normalize_lookup_token(phrase) for phrase in phrases}:
            return key
    return _pick(value, _STRICTER)


def _chat_level_now() -> Value:
    from row_bot.approval_policy import APPROVAL_MODE_LABELS
    from row_bot.threads import _get_thread_approval_mode

    mode = _get_thread_approval_mode(_thread_id())
    return Value(mode, APPROVAL_MODE_LABELS[mode])  # type: ignore[index]


def _prepare_chat_level(setting: Setting, value: str) -> Change:
    from row_bot.approval_policy import stricter_approval_mode

    thread_id = _thread_id()
    if not thread_id:
        raise SettingRefused("This isn't a chat, so it has no approval level to change.")
    key = _chat_level_named(value)
    if key is None:
        raise SettingRefused("Row-Bot can only make this chat stricter: 'Ask' or 'Block' ('Auto' from Hands-off). "
                             "Loosening it is the person's own, in the chat's approval level menu.")
    before = _chat_level_now()
    if before.canonical == key:
        raise SettingRefused(f"{setting.label} is already {before.words}.")
    if stricter_approval_mode(key, before.canonical) != key:
        raise SettingRefused(f"{_STRICTER[key]} is less strict than {before.words}: only the person loosens a "
                             "chat's approval level, in its menu.")

    def apply() -> str:
        from row_bot.application.client_platform import client_platform_service
        from row_bot.approval_policy import EXCEPT_CODE_FOLDER_EDITS
        from row_bot.developer.tool_context import infer_workspace_id_from_thread
        from row_bot.threads import tighten_thread_approval_mode

        revision = tighten_thread_approval_mode(thread_id, key)
        client_platform_service.projection.publish(thread_id, "resource.changed", {"revision": revision})
        does = _LEVEL_DOES[key]
        if key != "block" and infer_workspace_id_from_thread(thread_id):
            does += EXCEPT_CODE_FOLDER_EDITS
        return (f"This chat's approval level is now {_STRICTER[key]} ({does}), from the person's next "
                "message. Only the person loosens it again, in the chat's level menu.")

    # No Undo: putting the looser level back is the person's own, in the chat's level menu.
    return replace(_change(setting, before, Value(key, _STRICTER[key]), apply, title="Make this chat stricter"),
                   undoable=False)


def _chat_model_ref() -> str:
    from row_bot.models import get_current_model
    from row_bot.providers.selection import model_choice_value
    from row_bot.threads import _get_thread_model_override

    # As the chat's controls read it, so the choice lands on the model its thinking menu shows.
    return model_choice_value(_get_thread_model_override(_thread_id()) or get_current_model())


def _thinking_choices(model_ref: str) -> dict[str, str]:
    """This model's thinking choices (their JSON → words), or none when it has no control for it."""
    from row_bot.providers.reasoning import reasoning_choices, resolve_reasoning_capabilities_for_ref

    return {json.dumps(choice.to_json(), sort_keys=True): choice.label
            for choice in reasoning_choices(resolve_reasoning_capabilities_for_ref(model_ref))}


def _thinking_now() -> Value:
    from row_bot.application.reasoning_controls import reasoning_view

    model_ref = _chat_model_ref()
    choices = _thinking_choices(model_ref)
    chosen = json.dumps(reasoning_view(_thread_id(), model_ref)["selection"], sort_keys=True)
    return Value(chosen, choices.get(chosen, "Provider default"))


def _prepare_thinking(setting: Setting, value: str) -> Change:
    thread_id = _thread_id()
    if not thread_id:
        raise SettingRefused("This isn't a chat, so it has no thinking to change.")
    model_ref = _chat_model_ref()
    choices = _thinking_choices(model_ref)
    if not choices:
        raise SettingRefused(f"{chat_model_words(model_ref)} has no thinking choice to make.")
    key = _pick(value, choices) or _pick(value.replace("default", "provider default"), choices)
    if key is None:
        raise SettingRefused(f"'{value}' isn't one of this model's choices. Use one of: {', '.join(choices.values())}.")

    def apply() -> str:
        from row_bot.application.client_platform import client_platform_service
        from row_bot.threads import set_thread_reasoning_choice

        from row_bot.providers.reasoning import clear_reasoning_suppression

        revision = set_thread_reasoning_choice(thread_id, model_ref, json.loads(key))
        clear_reasoning_suppression(thread_id, model_ref)  # A choice made now is tried again, as the menu's is.
        client_platform_service.projection.publish(thread_id, "resource.changed", {"revision": revision})
        return f"This chat thinks at {choices[key]} with {chat_model_words(model_ref)}, from the next message."

    return _change(setting, _thinking_now(), Value(key, choices[key]), apply)


def _prepare_open_logs(setting: Setting, value: str) -> Change:
    if value.strip().lower() not in {"now", "", "open"}:
        raise SettingRefused("Use 'now' to open the log folder.")

    def apply() -> str:
        from row_bot.application.settings_commands import _run_system_action

        _run_system_action("logging.open")
        return "Opened Row-Bot's log folder."

    return _change(setting, None, Value("now", "Open Row-Bot's log folder"), apply,
                   title="Open Row-Bot's log folder",
                   description="Open the folder with Row-Bot's logs on this computer.",
                   cancelled="The log folder wasn't opened.", action=Action("Open", "Opening the log folder…"))


# ── Phone notifications (saved by the push store, as Settings › Devices does) ──


def _push_details_now() -> Value:
    from row_bot.access.push import PushStore

    return _switch(PushStore().show_details())


def _prepare_push_details(setting: Setting, value: str) -> Change:
    on = _on_off(value)

    def apply() -> str:
        from row_bot.access.push import PushStore

        PushStore().set_show_details(on)
        if on:
            return "Phone notifications now show what they're about."
        return "Phone notifications now say only \"Row-Bot is waiting for you\"."

    return _change(setting, _push_details_now(), _switch(on), apply,
                   title=f"Turn {'on' if on else 'off'} {setting.label}")


# ── Skills and tools ──────────────────────────────────────────────────────────


def normalize_lookup_token(value: str) -> str:
    """A human or tool label as a stable lookup token ("Web Search Tool" → "web_search")."""
    token = re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower())
    token = re.sub(r"_+", "_", token).strip("_")
    return token[:-5] if token.endswith("_tool") else token


def tool_display_label(tool) -> str:
    """A tool's name as Settings shows it, without its leading emoji."""
    label = getattr(tool, "display_name", "") or getattr(tool, "name", "")
    label = re.sub(r"^[^A-Za-z0-9]+", "", str(label)).strip()
    return label or getattr(tool, "name", "")


def _name_and_switch(value: str, kind: str) -> tuple[str, bool]:
    name, sep, toggle = value.rpartition(":")
    if not sep or not name.strip():
        raise SettingRefused(f"Invalid value '{value}'. Use '{kind}_name:on' or '{kind}_name:off'.")
    return name.strip(), _on_off(toggle)


def resolve_tool_name(value: str) -> tuple[str | None, str | None, list[str]]:
    """(tool name, label, suggestions) for a tool named by its id or label ("video generation")."""
    from row_bot.tools import registry

    raw = (value or "").strip()
    if not raw:
        return None, None, []
    direct = registry.get_tool(raw)
    if direct is not None:
        return direct.name, tool_display_label(direct), []
    wanted = normalize_lookup_token(raw)
    for tool in registry.get_all_tools():
        if wanted in {tool.name, normalize_lookup_token(tool.name), normalize_lookup_token(tool_display_label(tool))}:
            return tool.name, tool_display_label(tool), []
    suggestions = [tool_display_label(tool) for tool in registry.get_all_tools()
                   if wanted and (wanted in normalize_lookup_token(tool_display_label(tool))
                                  or wanted in normalize_lookup_token(tool.name))]
    return None, None, suggestions[:3]


# Where each tool is switched on and off in Settings: (page id, page title, row anchor).
_TOOL_ROWS = {
    "image_gen": ("models", "Models", "image-model"),
    "video_gen": ("models", "Models", "video-model"),
    "shell": ("system", "System", "shell.enabled"),
    "filesystem": ("system", "System", "file-operations"),
    "browser": ("system", "System", "browser-computer-use"),
    "computer_use": ("system", "System", "browser-computer-use"),
    "mcp": ("apps", "Apps", ""),
    "memory": ("knowledge", "Memory & documents", ""),
    **{name: ("tools", "Tools", "search-tools")
       for name in ("web_search", "youcom_search", "searchapi_search", "duckduckgo", "wolfram_alpha", "arxiv",
                    "wikipedia", "youtube")},
}


# What turning a tool off means, in one line on its card, where it isn't plain from its name.
_OFF_MEANS = {
    "memory": ". Row-Bot stops recalling memories and saving new ones; what it remembers now is kept. What you say "
              "while it's off is never read for memories later.",
}
# What turning a tool on sends elsewhere, on its card: said before the person agrees.
_ON_MEANS = {
    "youcom_search": " Web searches then go to You.com: with your You.com key if you saved one, else to its free service.",
    "searchapi_search": " Web searches then go to SearchApi, with your SearchApi key. Without a saved key they fail.",
}
# What the model tells the person comes from here, not from its own guess.
MEMORY_TURNED_OFF = (
    "Memory is off. From the next message on, Row-Bot recalls no memories and saves no new ones, in any chat. What it "
    "remembered before is kept, and what is said while memory is off is never read for memories later. Memories already "
    "recalled in this chat are still in it. Tell the person this in a sentence or two; memory is turned on again in "
    "[Settings › Memory & documents](/settings/knowledge)."
)


MEMORY_TURNED_ON = (
    "Memory is on from the person's next message. This turn still runs without it, and nothing said while memory was "
    "off, this turn included, is saved or read for memories: don't save any of it later unless they ask again. Tell "
    "them in a sentence or two that memory is on, and that anything from meanwhile they want remembered they say "
    "again. It is turned off again in [Settings › Memory & documents](/settings/knowledge)."
)


def _tool_row(name: str) -> tuple[str, str, str]:
    return _TOOL_ROWS.get(name, ("tools", "Tools", "built-in-tools"))


def _tool_is_on(name: str) -> bool:
    from row_bot.tools import registry

    if name == "mcp":
        from row_bot.mcp_client import config as mcp_config

        return bool(mcp_config.is_globally_enabled())
    return registry.is_enabled(name)


def _computer_use_ready() -> None:
    from row_bot.computer_use.readiness import resolve_cua_executable

    if not resolve_cua_executable():
        raise SetupNeeded(
            "Computer use needs its setup first, which only you can do: install Cua Driver in "
            "[Browser and computer use](/settings/system#browser-computer-use). Row-Bot can't install it for you.",
            # Its steps in the chat: each is the person's own click on Settings' reviewed action, never Row-Bot's.
            {"ok": True, "kind": "computer_use_setup", "display_summary": "Set up computer use",
             "next": "The person sees computer use's setup steps (turning it on and installing Cua Driver, a "
                     "check); only they can press them. Say in one sentence what you'll do once it's set up, then "
                     "stop: their next message says when it is."},
        )


def _turned_on(name: str, label: str) -> str:
    """What the model hears once a tool is on. This turn's tools were fixed when it began, so this says when the
    tool can be called: next turn only where Row-Bot starts one and that turn gets it."""
    from row_bot.application.conversation_followups import after_tool_turned_on, no_next_turn
    from row_bot.conversation_resources import current_execution_context
    from row_bot.tool_outputs import current_thread_id

    context = current_execution_context()
    if name in {"filesystem", "shell"} and context is not None and any(
            binding.kind == "workspace" for binding in context.bindings):
        return (f"{label} is on, for chats without a code folder. This chat reads, changes and runs things in its code "
                "folder with the Developer tools instead: carry on with those.")
    if after_tool_turned_on(current_thread_id(), label):
        return (f"{label} is on. It's ready in your next turn, which Row-Bot starts by itself: end this turn "
                "now with one short line saying you'll do it, without asking the person to send anything.")
    return f"{label} is on. {no_next_turn(label)}"


def tool_change(name: str, label: str, on: bool, *, why: str = "") -> Change:
    """Turning one tool on or off, checked: the change the "Turn on" card asks about."""
    if not on and name in _KEPT_ON:
        raise SettingRefused(f"Row-Bot can't turn off {label}: it would have no way to turn anything back on. "
                             "Turn it off in [Built-in tools](/settings/tools#built-in-tools) if you want to.")
    if on and name == "computer_use":
        _computer_use_ready()
    page, page_title, anchor = _tool_row(name)
    href = f"/settings/{page}" + (f"#{anchor}" if anchor else "")
    tier: Tier = ("security" if name in SECURITY_TOOLS else "capability") if on else "preference"

    def apply() -> str:
        from row_bot.tools import registry

        if name == "mcp":
            from row_bot.mcp_client import config as mcp_config

            mcp_config.set_global_enabled(on)
            actual = mcp_config.is_globally_enabled() and registry.is_enabled(name)
        else:
            registry.set_enabled(name, on)
            actual = registry.is_enabled(name)
        if actual != on:
            return f"Failed to {'enable' if on else 'disable'} tool '{label}'. The setting did not take effect."
        if name == "memory":
            return MEMORY_TURNED_ON if on else MEMORY_TURNED_OFF
        if on:
            return _turned_on(name, label)
        return f"MCP client and tool '{label}' disabled." if name == "mcp" else f"Tool '{label}' disabled."

    if on:
        from row_bot.tools.conversation_setup_tool import declined

        cancelled = declined(label) + " Answer without it."
        description = (why or f"Row-Bot needs {label} for this.") + \
            _ON_MEANS.get(name, "") + f" You can turn it off again in Settings › {page_title}."
        title = f"Turn on {label}"
        if name == "memory":
            description = ("From your next message, Row-Bot remembers what it learns and recalls it, in every chat. "
                           "Nothing said while memory was off is read. You can turn it off again in "
                           "Settings › Memory & documents.")
    else:
        cancelled, description, title = "Tool toggle cancelled.", f"{label}: On → Off", f"Turn off {label}"
        description += _OFF_MEANS.get(name, "")
    was = _tool_is_on(name)
    gate: dict = {}
    if on and name == "memory":
        from row_bot.memory_switch import not_from_here

        gate = {"persons_own": "Only you can turn memory on again.", "not_here": not_from_here}
    return Change("tool_toggle", label, f"Settings › {page_title}", href,
                  Value(f"{name}:{'on' if was else 'off'}", "On" if was else "Off"),
                  Value(f"{name}:{'on' if on else 'off'}", "On" if on else "Off"), tier, title, description, apply,
                  cancelled, setup={"kind": "tool", "label": label} if on else None, **gate)


def _prepare_tool_toggle(setting: Setting, value: str) -> Change:
    name_part, on = _name_and_switch(value, "tool")
    name, label, suggestions = resolve_tool_name(name_part)
    if not name or not label:
        hint = f" Try one of: {', '.join(suggestions)}." if suggestions else ""
        raise SettingRefused(f"Unknown tool '{name_part}'.{hint}")
    return tool_change(name, label, on)


def resolve_skill_name(value: str) -> tuple[str | None, str | None, list[str]]:
    """(skill name, label, suggestions) for a Skill Library item named by its id or label."""
    from row_bot.skills import get_manual_skill_statuses

    raw = (value or "").strip()
    if not raw:
        return None, None, []
    statuses = get_manual_skill_statuses()
    wanted = normalize_lookup_token(raw)
    for skill, _available in statuses:
        if raw == skill.name or wanted in {skill.name, normalize_lookup_token(skill.name),
                                           normalize_lookup_token(skill.display_name)}:
            return skill.name, skill.display_name, []
    suggestions = [skill.display_name for skill, _available in statuses
                   if wanted and (wanted in normalize_lookup_token(skill.display_name)
                                  or wanted in normalize_lookup_token(skill.name))]
    return None, None, suggestions[:3]


def _prepare_skill(setting: Setting, value: str) -> Change:
    from row_bot import skills

    name_part, on = _name_and_switch(value, "skill")
    try:
        name, label, suggestions = resolve_skill_name(name_part)
    except Exception as exc:
        raise SettingRefused(f"Failed to inspect Skill Library: {exc}") from None
    if not name or not label:
        hint = f" Try one of: {', '.join(suggestions)}." if suggestions else ""
        raise SettingRefused(f"Unknown Skill Library item '{name_part}'.{hint}")
    pin = setting.id == "skill_pin"
    was = skills.is_pinned(name) if pin else skills.is_enabled(name)
    words = ("Pinned", "Not pinned") if pin else ("Available", "Off")

    def apply() -> str:
        if pin:
            skills.set_pinned(name, on)
            if on:
                return (f"Skill '{label}' is now pinned and Available. It will start active in new chats, tasks, "
                        "designer threads, and developer threads.")
            if skills.is_enabled(name):
                return f"Skill '{label}' is no longer pinned. It remains Available unless you turn it off separately."
            return f"Skill '{label}' is no longer pinned. It is Off and will stay Off unless you make it Available."
        was_pinned = skills.is_pinned(name)
        skills.set_enabled(name, on)
        if not on and was_pinned:
            return f"Skill '{label}' is now Off and no longer pinned."
        return f"Skill '{label}' is now {'Available' if on else 'Off'}."

    verb = ("Pin" if on else "Unpin") if pin else ("Turn on" if on else "Turn off")
    return Change(setting.id, label, f"Settings › Skills › {label}", f"/settings/skills/{name}",
                  Value(f"{name}:{'on' if was else 'off'}", words[0] if was else words[1]),
                  Value(f"{name}:{'on' if on else 'off'}", words[0] if on else words[1]), setting.tier,
                  f"{verb} skill '{label}'", f"{label}: {words[0] if was else words[1]} → {words[0] if on else words[1]}",
                  apply, "Skill pin change cancelled." if pin else "Skill toggle cancelled.")


# ── Model resolution kept from the status tool ────────────────────────────────


def normalize_media_model(value: str, options: dict[str, str]) -> str:
    """The catalog value an image or video model is named by: its value, id or label, when only one fits."""
    normalized = (value or "").strip()
    if not normalized or normalized in options:
        return normalized

    def tokens(text: str) -> set[str]:
        raw = re.sub(r"^[^A-Za-z0-9]+", "", str(text or "")).strip()
        found = {normalize_lookup_token(raw)}
        without_icon = re.sub(r"^[A-Za-z]{1,3}\s{2,}", "", raw).strip()
        if without_icon and without_icon != raw:
            found.add(normalize_lookup_token(without_icon))
        stripped = re.sub(r"\s*\([^)]*\)\s*$", "", raw).strip()
        found.add(normalize_lookup_token(stripped))
        without_prefix = re.sub(r"^[A-Za-z]{1,3}\s{2,}", "", stripped).strip()
        if without_prefix and without_prefix != stripped:
            found.add(normalize_lookup_token(without_prefix))
        if "/" in stripped:
            found.add(normalize_lookup_token(stripped.split("/", 1)[1]))
        return {token for token in found if token}

    desired = normalize_lookup_token(normalized)
    desired_tokens = tokens(normalized)
    exact: list[str] = []
    close: list[str] = []
    for config_value, label in options.items():
        provider, _, model_id = config_value.partition("/")
        candidates = {config_value, model_id or config_value, label, f"{provider} {model_id}", f"{provider} {label}"}
        found = set().union(*(tokens(candidate) for candidate in candidates))
        if desired in found:
            exact.append(config_value)
        elif desired_tokens & found:
            close.append(config_value)
    if len(exact) == 1:
        return exact[0]
    if not exact and len(close) == 1:
        return close[0]
    return normalized


def _surface_label(surface: str) -> str:
    return {"chat": "Brain", "vision": "Vision"}.get(surface, surface.replace("_", " ").title())


def resolve_model_update_value(value: str, *, surface: str) -> tuple[str | None, str | None]:
    """A Vision model named by its ref, label or installed name: (model, None) or (None, why not)."""
    from row_bot.models import is_model_local, list_cloud_models, list_cloud_vision_models
    from row_bot.providers.capabilities import snapshot_supports_surface
    from row_bot.providers.selection import list_model_choice_options, model_ref, resolve_selection, star_cannot_run

    raw = (value or "").strip()
    if not raw:
        return None, f"No {_surface_label(surface)} model was provided."
    resolved = resolve_selection(raw)
    if not resolved:
        return None, f"Model '{raw}' not found. Pin it in Settings › Models first."
    provider_id = resolved.provider_id or "local"
    model_id = resolved.model_id
    starred = {str(option["value"]): option for option in list_model_choice_options(surface, include_inactive=True)}
    star = starred.get(resolved.ref)
    if star:
        if star_cannot_run(star):
            reason = str(star.get("reason") or "This Quick Choice is inactive.")
            return None, f"Model '{raw}' is not active for {_surface_label(surface)}. {reason}"
        return model_id, None
    if provider_id in {"local", "ollama"}:
        if not is_model_local(model_id):
            return None, (f"Local model '{raw}' is not installed. Install it with Ollama or pin an installed model "
                          "in Settings › Models.")
        if surface == "vision":
            from row_bot.providers.capability_resolution import resolve_capability_snapshot

            snapshot = resolve_capability_snapshot("ollama", model_id)
            if not snapshot or not snapshot_supports_surface(snapshot, "vision"):
                return None, (f"Local model '{raw}' is installed, but Row-Bot does not have Vision capability "
                              "metadata for it. Choose a Vision model from Settings › Models.")
        return model_id, None
    if model_id not in set(list_cloud_models(provider_id)):
        return None, (f"Provider model '{raw}' is not in the current catalog. Refresh the catalog in "
                      "Settings › Models or pin the model there first.")
    if surface == "vision" and model_id not in set(list_cloud_vision_models()):
        from row_bot.models import is_cloud_vision_model

        if not is_cloud_vision_model(model_ref(provider_id, model_id)):
            return None, f"Provider model '{raw}' is not marked as Vision-capable in the catalog."
    return model_id, None


# ── The list ──────────────────────────────────────────────────────────────────


def _dream_switch_result(on: bool) -> str:
    return f"Dream cycle {'enabled' if on else 'disabled'}."


# ── Proactive Row-Bot ─────────────────────────────────────────────────────────


def _proactive(name: str) -> Callable[[Setting, str], Change]:
    def prepare(setting: Setting, value: str) -> Change:
        from row_bot.proactive import settings as proactive

        return proactive.prepare_change(name, setting, value)

    return prepare


def _proactive_now(name: str) -> Callable[[], Value]:
    def current() -> Value:
        from row_bot.proactive import settings as proactive

        return proactive.current_value(name)

    return current


_PROACTIVE_KINDS = "follow_up, meeting_prep, brief, date, change or workflow_offer"


SETTINGS: tuple[Setting, ...] = (
    Setting("chat_approval_level", "This chat's approval level", "", "", "", "preference",
            "'Ask' (ask first) or 'Block' (change nothing) ('Auto' from Hands-off): stricter only; loosening is "
            "the person's own",
            _prepare_chat_level, _chat_level_now),
    Setting("chat_thinking", "This chat's thinking", "", "", "", "preference",
            "one of the chat model's thinking choices, such as 'Low', 'High', 'Off' or 'Provider default'",
            _prepare_thinking, _thinking_now),
    Setting("thread_model", "This chat's model", "", "", "", "preference",
            "a Brain model's canonical ref or exact label: a pinned one, or any tool-ready one a connected "
            "provider lists (Row-Bot stars it too); 'default' uses the main model",
            _prepare_thread_model, _chat_model_now),
    Setting("default_model", "Main model", "models", "Models", "default-model", "preference",
            "a Brain model's canonical ref or exact label: a pinned one (row_bot_status 'model') or any "
            "tool-ready one a connected provider lists (Row-Bot stars it too)",
            _prepare_default_model, _main_model_now),
    Setting("vision_model", "Vision model", "models", "Models", "vision-model", "preference",
            "a Vision model's ref or label, or 'same as chat'", _prepare_vision_model, _vision_now),
    Setting("video_watch_route", "Watch videos with", "models", "Models", "video-watch", "preference",
            "'frames' (Row-Bot's, on this computer) or a route a watch_video result offers, only after the person "
            "says yes to what it sends and costs", _prepare_watch_route, _watch_route_now),
    Setting("image_gen_model", "Image model", "models", "Models", "image-model", "preference",
            "an image model's provider/model-id or exact label", _prepare_media_model,
            lambda: _media_now("image_gen_model")),
    Setting("video_gen_model", "Video model", "models", "Models", "video-model", "preference",
            "a video model's provider/model-id or exact label", _prepare_media_model,
            lambda: _media_now("video_gen_model")),
    Setting("local_model_context", "Main model's window", "models", "Models", "", "preference",
            "'auto' or a token count the main model's settings offer, when it runs on this computer (Ollama or "
            "Run on this computer)", _prepare_local_context, _local_context_now),
    Setting("cloud_reading_limit", "Cloud reading limit", "models", "Models", "reading-limit", "preference",
            "'auto' or a token count: the most Row-Bot sends a cloud model", _prepare_provider_context,
            _provider_context_now),
    Setting("name", "Assistant name", "preferences", "Preferences", "identity.name", "preference",
            "a name, 1 to 128 characters", _prepare_name,
            lambda: (lambda name: Value(name, name))(str(_field_now("preferences", "identity", "name")))),
    Setting("personality", "Personality", "preferences", "Preferences", "identity.personality", "preference",
            "up to 200 characters about how to talk", _prepare_personality,
            lambda: (lambda text: Value(text, text or "(none)"))(str(_field_now("preferences", "identity",
                                                                                "personality")))),
    # Its row is Settings › Skills' (D29, audit #9), with Learning on or off; Preferences still saves it.
    Setting("self_improvement", "Create skills while chatting", "skills", "Skills",
            "identity.self_improvement_enabled", "preference", "'on' or 'off'",
            _switch_setting("preferences", "identity.self_improvement_enabled", ("identity", "self_improvement_enabled"),
                            lambda on: f"Create skills while chatting is {'on' if on else 'off'}.",
                            after_save=lambda _on: _clear_agent_cache()),
            _switch_now("preferences", "identity", "self_improvement_enabled")),
    Setting("learning", "Learning", "learning", "Learning", "", "preference",
            "'pause' or 'off' only; resuming or turning Learning on is the person's own", _prepare_learning,
            _learning_now),
    Setting("appearance", "Light or dark", "appearance", "Appearance", "theme", "preference",
            "'Light', 'Dark' or 'System' (follows the device)", *_look("appearance")),
    Setting("accent", "Colour theme", "appearance", "Appearance", "accent", "preference",
            "'Blue', 'Teal', 'Violet' or 'Amber'", *_look("accent")),
    Setting("density", "Density", "appearance", "Appearance", "density", "preference",
            "'Comfortable' or 'Compact'", *_look("density")),
    Setting("reduce_transparency", "Reduce transparency", "appearance", "Appearance", "transparency",
            "preference", "'on' (solid surfaces) or 'off' (frosted glass)", _prepare_transparency, _transparency_now),
    Setting("window_mode", "Open Row-Bot in", "preferences", "Preferences", "window_mode", "preference",
            "'Its own window' or 'Your browser' (from Row-Bot's next start)", _WINDOW[0], _WINDOW[1]),
    Setting("update_channel", "Update channel", "updates", "Updates", "updates.channel", "preference",
            "'Stable' or 'Beta' (only which releases are offered; installing follows their update settings)", _UPDATE_CHANNEL[0], _UPDATE_CHANNEL[1]),
    Setting("dream_cycle", "Dream Cycle", "knowledge", "Memory & documents", "dream-cycle", "preference", "'on' or 'off'",
            _switch_setting("preferences", "dream_cycle.enabled", ("dream_cycle", "enabled"), _dream_switch_result),
            _switch_now("preferences", "dream_cycle", "enabled")),
    Setting("dream_window", "Dream Cycle", "knowledge", "Memory & documents", "dream-cycle", "preference",
            "'START-END' hours, 0–23 (e.g. '1-5')", _prepare_dream_window, _dream_window_now),
    Setting("run_dream_cycle", "Dream Cycle", "knowledge", "Memory & documents", "dream-cycle", "repair",
            "'now' runs it once", _prepare_run_dream),
    Setting("talk_with", "Talk", "voice", "Voice", "talk", "preference",
            "who listens when the person talks: 'Local' (on this computer) or a cloud service whose key is saved",
            _TALK_WITH[0], _TALK_WITH[1]),
    Setting("speak_with", "Speak with", "voice", "Voice", "runtime.speech_output_provider", "preference",
            "who speaks Row-Bot's replies: 'Local' (Kokoro) or a cloud voice whose key is saved",
            _SPEAK_WITH[0], _SPEAK_WITH[1]),
    Setting("realtime_voice", "Live voice", "voice", "Voice", "live-voice", "preference",
            "the voice OpenAI Realtime speaks with in Live voice (e.g. 'Marin', 'Cedar')",
            _prepare_realtime_voice, _realtime_voice_now),
    Setting("realtime_model", "Live voice", "voice", "Voice", "live-voice", "preference",
            "OpenAI Realtime's model in Live voice: a gpt-realtime model name, or 'default' (gpt-realtime-2)",
            _prepare_realtime_model, _realtime_model_now),
    Setting("read_aloud_voice", "Read aloud", "voice", "Voice", "read-aloud", "preference",
            "one of Row-Bot's own voices (row_bot_status 'voice' names the one in use)",
            _READ_ALOUD_VOICE[0], _READ_ALOUD_VOICE[1]),
    Setting("read_aloud_speed", "Read aloud", "voice", "Voice", "read-aloud", "preference",
            "a speed from 0.5 to 2 (1 is normal)", _prepare_speed, _speed_now),
    Setting("speech_language", "Language", "voice", "Voice", "language", "preference",
            "the language the person speaks, by name or code, or 'Detect it'", _LANGUAGE[0], _LANGUAGE[1]),
    Setting("when_you_pause", "When you pause", "voice", "Voice", "runtime.turn_eagerness", "preference",
            "'Wait longer', 'Normal' or 'Answer quickly': how soon a pause ends the person's turn in Talk",
            _PAUSE[0], _PAUSE[1]),
    Setting("push_to_talk", "Push to talk", "voice", "Voice", "runtime.push_to_talk", "preference", "'on' or 'off'",
            _switch_setting("voice", "runtime.push_to_talk", ("runtime", "push_to_talk"),
                            lambda on: f"Push to talk is {'on' if on else 'off'}."),
            _switch_now("voice", "runtime", "push_to_talk")),
    Setting("wake_word", "Wake word", "voice", "Voice", "", "preference",
            "'on' (listens for \u201cHey Row-Bot\u201d while the desktop app is open) or 'off'", _WAKE_WORD,
            _switch_now("voice", "runtime", "wake_word")),
    Setting("live_captions", "Live captions", "voice", "Voice", "runtime.captions_enabled", "preference",
            "'on' or 'off'",
            _switch_setting("voice", "runtime.captions_enabled", ("runtime", "captions_enabled"),
                            lambda on: f"Live captions are {'on' if on else 'off'}."),
            _switch_now("voice", "runtime", "captions_enabled")),
    Setting("desktop_notifications", "Desktop notifications", "preferences", "Preferences", "desktop_notifications",
            "preference", "'on' or 'off' (notices and their sounds on the computer running Row-Bot)",
            _switch_setting("preferences", "desktop_notifications", ("desktop_notifications",),
                            lambda on: f"Desktop notifications are {'on' if on else 'off'}."),
            _switch_now("preferences", "desktop_notifications")),
    Setting("keep_awake", "Keep the computer awake", "preferences", "Preferences", "keep_awake", "preference",
            "'on' or 'off' (while Row-Bot keeps going and the computer is plugged in; the screen still turns off)",
            _switch_setting("preferences", "keep_awake", ("keep_awake",),
                            lambda on: ("The computer stays awake while Row-Bot keeps going and it's plugged in."
                                        if on else "The computer sleeps as usual while Row-Bot keeps going.")),
            _switch_now("preferences", "keep_awake")),
    Setting("check_larger_jobs", "Check larger jobs before answering", "preferences", "Preferences",
            "check_larger_jobs", "preference",
            "'on' or 'off' (goes back to the request once before the answer to a larger job)",
            _switch_setting("preferences", "check_larger_jobs", ("check_larger_jobs",),
                            lambda on: ("Row-Bot checks a larger job against your request before it answers."
                                        if on else "Row-Bot answers without that check.")),
            _switch_now("preferences", "check_larger_jobs")),
    # Downloads the person asks for: only the person approves them, under every level.
    Setting("voice_setup", "Talk", "voice", "Voice", "talk", "download",
            "'now' downloads what Talk, Dictate and spoken replies still need (row_bot_status 'voice' lists it)",
            _prepare_voice_setup),
    Setting("browser_runtime", "Browser and computer use", "system", "System", "browser-computer-use", "download",
            "'now' downloads Row-Bot's own browser (Chromium), for a computer without Chrome or Edge",
            _prepare_browser_runtime),
    Setting("local_model", "On this computer", "models", "Models", "providers-local", "download",
            "'recommended' (the model that suits this computer) or a model's name (a name it doesn't know is "
            "answered with the list); downloads it to run here", _prepare_local_model),
    Setting("speech_model", "Talk", "voice", "Voice", "talk", "download",
            "'recommended' (the faster model that suits this computer) or a model's name; downloads it and Talk "
            "listens with it", _prepare_speech_model),
    Setting("search_model", "Search model", "models", "Models", "search-model", "download",
            "'now' downloads the local model that searches documents and memory, when it isn't there",
            _prepare_search_model),
    Setting("back_up_now", "Back up and restore", "data", "Data", "backup", "preference",
            "'now' backs up Row-Bot's data into a zip in the workspace's Backups folder on this computer (never "
            "anywhere else); its Undo deletes only the file it made", _prepare_back_up_now),
    # No Settings row to point at: Payments is a preview's page, kept out of Settings search.
    Setting("pause_payments", "Pause payments", "", "", "", "preference",
            "'now' pauses every payment at once and stops those not yet sent (the kill switch); resuming is the "
            "person's own, in Settings › Payments", _prepare_pause_payments, offered=_payments_offered),
    Setting("restart_channel", "Restart a chat app", "apps", "Apps", "", "repair",
            "a chat app's id or name (telegram, discord, slack, whatsapp, sms, or a package's), when it's set up and "
            "meant to be running: it stops and starts again, keeping its settings and pairing, and sends nothing",
            _prepare_restart_channel),
    Setting("log_detail", "Log detail", "system", "System", "logging.level", "preference",
            "debug, info, warning or error", _prepare_log_detail, _log_now),
    Setting("open_logs", "Log detail", "system", "System", "logging.level", "repair",
            "'now' opens the folder with Row-Bot's logs on this computer", _prepare_open_logs),
    Setting("notification_details", "Show details in notifications", "access", "Devices & remote access",
            "notification-details", "preference",
            "'on' (a phone's notice says what it's about) or 'off' (only \"Row-Bot is waiting for you\")",
            _prepare_push_details, _push_details_now),
    Setting("skill_toggle", "Skills", "skills", "Skills", "", "preference",
            "'skill_name:on' (Available) or 'skill_name:off'", _prepare_skill),
    Setting("skill_pin", "Skills", "skills", "Skills", "", "preference",
            "'skill_name:on' (pinned for new chats) or 'skill_name:off'", _prepare_skill),
    Setting("tool_toggle", "Tools", "tools", "Tools", "built-in-tools", "preference",
            "'tool_name:on' or 'tool_name:off' ('mcp:on' or 'mcp:off' for the MCP client)", _prepare_tool_toggle),
    # Proactive Row-Bot: the rows of Settings › Proactive.
    Setting("proactive_level", "Proactive level", "proactive", "Proactive", "level", "preference", "off, quiet, balanced or eager",
            _proactive("level"), _proactive_now("level")),
    Setting("proactive_quiet_hours", "Do not disturb", "proactive", "Proactive", "quiet-hours", "preference",
            "'START-END' times, like '22:00-07:30'", _proactive("quiet_hours"), _proactive_now("quiet_hours")),
    Setting("proactive_desktop_context", "Desktop context for timing", "proactive", "Proactive", "desktop-context",
            "preference", "'on' or 'off'",
            _proactive("desktop_context"), _proactive_now("desktop_context")),
    Setting("proactive_kind", "What to bring up", "proactive", "Proactive", "kinds", "preference",
            f"'kind:on' or 'kind:off', a kind being {_PROACTIVE_KINDS}", _proactive("kind")),
    Setting("proactive_source", "Sources", "proactive", "Proactive", "sources", "preference",
            "'source:on' or 'source:off', a source being mail, calendar, chats, memory, workflows or monitor",
            _proactive("source")),
    Setting("proactive_urgent", "Urgent in chat apps", "proactive", "Proactive", "urgent", "preference",
            f"'kind:on' marks a kind urgent (only urgent kinds reach a chat app), 'kind:off' unmarks it; a kind "
            f"being {_PROACTIVE_KINDS}", _proactive("urgent")),
    Setting("proactive_wrap", "End-of-day wrap", "proactive", "Proactive", "wrap", "preference",
            "'on', 'off', or 'level' to follow the level (off at Quiet, on at Balanced and Eager)",
            _proactive("wrap"), _proactive_now("wrap")),
)
# ── Connecting a model provider: a card, not a change ────────────────────────────────────────


def _provider_connected(provider_id: str) -> bool:
    from row_bot.providers.runtime import provider_status

    try:
        return bool(provider_status(provider_id, refresh_tokens=False).get("configured"))  # Local state only.
    except Exception:
        logger.warning("Couldn't read whether %s is connected", provider_id, exc_info=True)
        return False


def connect_card(value: str) -> str:
    """A card that opens the provider's sheet in Settings › Models, where the person adds its key or signs in.

    Nothing is saved and nobody approves anything here: the key or sign-in never passes through the chat.
    """
    from row_bot.providers.catalog import PROVIDER_DEFINITIONS

    from row_bot.hosting import official_chatgpt_sign_in

    providers = {provider_id: definition.display_name for provider_id, definition in PROVIDER_DEFINITIONS.items()
                 if provider_id != "chatgpt_siwc" or official_chatgpt_sign_in()}
    provider_id = _pick(value, providers)
    if provider_id is None:
        raise SettingRefused(f"'{value}' isn't a provider Row-Bot knows. Use one of: {', '.join(providers)}.")
    name = providers[provider_id]
    if _provider_connected(provider_id):
        return (f"{name} is already connected: choose one of its models with default_model or thread_model, or "
                f"the person manages it in [Models](/settings/models?provider={provider_id}).")
    return json.dumps({
        "ok": True, "kind": "connect_provider", "provider": provider_id, "label": name,
        "display_summary": f"Connect {name}",
        "next": (f"The person sees a card that opens {name} in Settings › Models, where they add its key or sign "
                 "in; you never see either. Say in one sentence what you'll do once it's connected, then stop: "
                 "their next message says when it is."),
    }, ensure_ascii=False)


_CARDS: dict[str, Callable[[str], str]] = {"connect_provider": connect_card}

BY_ID = {setting.id: setting for setting in SETTINGS}
IDS = (*BY_ID, *_CARDS)


def search_words() -> tuple[str, ...]:
    """What tool_search finds row_bot_update_setting by: each offered setting's id and label ("pause_payments",
    "Pause payments"), as bound, so a setting that isn't offered here isn't found either."""
    offered = offered_ids()
    return tuple(word for key in offered for word in (key, BY_ID[key].label if key in BY_ID else ""))


def offered_ids() -> tuple[str, ...]:
    """The ids the model may name now. A setting offered only to some installations (Payments' preview) is left out
    elsewhere, so its name never reaches the model's tool schema."""
    return tuple(key for key in IDS if key not in BY_ID or BY_ID[key].offered is None or BY_ID[key].offered())
# Names the settings had before (U2), still understood.
ALIASES = {"context_size": "local_model_context", "cloud_context_size": "cloud_reading_limit"}


# ── Asking and saving ─────────────────────────────────────────────────────────


def _risks(tier: Tier) -> tuple[str, ...]:
    from row_bot.tools.approval_gate import ASKED_DOWNLOAD_RISK, SECURITY_CAPABILITY_RISK

    return {"preference": (_PREFERENCE_RISK,), "capability": (_CAPABILITY_RISK,),
            "security": (SECURITY_CAPABILITY_RISK,), "repair": (_REPAIR_RISK,),
            "download": (ASKED_DOWNLOAD_RISK,)}[tier]


def approval_payload(change: Change) -> dict:
    """The approval card's question: the change in words, where its row is, and what it was."""
    payload = {
        "tool": TOOL,
        "label": change.title,
        "description": change.description,
        "args": {"setting": change.setting, "value": change.after.canonical},
    }
    if change.question:
        # A download reads as Row-Bot's other download cards do: what, how big, from where, kept where.
        payload.update(question=change.question, approve_verb="Download", risk_class="medium")
        return payload
    payload["change"] = {"label": change.label, "where": change.where, "href": change.href,
                         "before": change.before.words if change.before else "", "after": change.after.words,
                         "tier": change.tier}
    if change.action:  # Asked as the action it is: "{title}?", its verb, and what it says either way.
        # Never before → after: an action that can be undone (Back up now) keeps those for its step's Undo.
        payload["change"].update(before="", after=change.title)
        payload["change"].update(_action_words(change))
    if change.setup:
        payload["setup"] = change.setup
    return payload


def approve(change: Change) -> str | None:
    """None when the change may be saved; else what the model hears (blocked, or not approved)."""
    from row_bot.approval_policy import decision_for_action
    from row_bot.tools.approval_gate import approval_check, call_binding, current_approval_mode, person_approval

    if change.not_here is not None and (refused := change.not_here()):
        return refused
    if change.persons_own and decision_for_action(current_approval_mode()) != "block":
        payload = approval_payload(change)
        approved, _line = person_approval(payload, binding=call_binding(TOOL, payload["args"]),
                                          reason=change.persons_own)
        return None if approved else change.cancelled
    refusal, _line = approval_check(approval_payload(change), risks=_risks(change.tier), blocked_message=BLOCKED,
                                    cancelled_message="")
    if refusal is None:
        return None
    return refusal if is_blocked(refusal) else change.cancelled


_UNDO_KEYS = ("setting", "value", "now")
_UNDO_WORDS = ("label", "where", "href", "before", "after")


def undo_line(change: Change) -> str:
    """The call that puts the setting back, with the change in words: for Row-Bot, and for the step's card
    and its Undo button."""
    if change.before is None or not change.undoable:
        return ""
    return UNDO_PREFIX + json.dumps({"setting": change.setting, "value": change.before.canonical,
                                     "now": change.after.canonical, "label": change.label, "where": change.where,
                                     "href": change.href, "before": change.before.words,
                                     "after": change.after.words, **_action_words(change)}, ensure_ascii=False)


def _action_words(change: Change) -> dict[str, dict[str, str]]:
    """An action in words, as its approval card and its step's card take them; {} for a setting change."""
    return {} if change.action is None else {"action": {"verb": change.action.verb, "doing": change.action.doing,
                                                        "declined": change.cancelled}}


def _undo_of(result: str) -> dict:
    """What a saved change's Undo line holds; {} without one."""
    for line in reversed(str(result or "").splitlines()):
        if line.startswith(UNDO_PREFIX):
            try:
                found = json.loads(line[len(UNDO_PREFIX):])
            except ValueError:
                return {}
            return found if isinstance(found, dict) else {}
    return {}


def parse_undo(result: str) -> dict[str, str] | None:
    """The undo a saved change's result ends with ({setting, value, now} and its words), or None."""
    found = _undo_of(result)
    if not all(isinstance(found.get(key), str) for key in _UNDO_KEYS):
        return None
    return {key: str(found.get(key) or "") for key in (*_UNDO_KEYS, *_UNDO_WORDS)}


def undo_action(result: str) -> dict[str, str] | None:
    """The action an undoable result took ({verb, doing, declined}); None for a setting change."""
    action = _undo_of(result).get("action")
    names = ("verb", "doing", "declined")
    if not isinstance(action, dict) or not all(isinstance(action.get(name), str) and action[name] for name in names):
        return None
    return {name: action[name] for name in names}


def save(change: Change) -> str:
    """Save an approved change; its result ends with how to undo it."""
    try:
        result = change.apply()
    except SettingRefused as exc:
        return str(exc)
    except Exception as exc:
        logger.warning("Saving %s failed", change.setting, exc_info=True)
        return f"Failed to change {change.label}: {exc}"
    line = undo_line(change)
    return f"{result}\n{line}" if line else result


def change(setting_id: str, value: str) -> str:
    """Check, approve and save one change; what the model hears."""
    key = (setting_id or "").strip().lower()
    key = ALIASES.get(key, key)
    raw = (value or "").strip()
    try:
        if key == "model":
            # The legacy alias: the global default, unless a conversation makes it ambiguous.
            if _thread_id():
                _refuse_child_model_switch()
                return ("Model scope is ambiguous in this conversation, so I did not change anything. Use "
                        "setting='thread_model' to change this conversation, or setting='default_model' to change "
                        "the global default for new conversations and workflows.")
            proposed = _prepare_default_model(BY_ID["default_model"], raw, legacy=True)
        elif key in BY_ID:
            proposed = BY_ID[key].prepare(BY_ID[key], raw)
        elif key in _CARDS:
            return _CARDS[key](raw)
        else:
            return f"Unknown setting '{setting_id}'. Supported: {', '.join(IDS)}."
    except SetupNeeded as exc:
        return json.dumps(exc.card, ensure_ascii=False)
    except SettingRefused as exc:
        return str(exc)
    if proposed.before is not None and proposed.before.canonical == proposed.after.canonical:
        return f"{proposed.label} is already {proposed.after.words}."
    refusal = approve(proposed)
    return refusal if refusal is not None else save(proposed)


def undo(setting_id: str, value: str, now: str) -> tuple[str, str]:
    """The person's Undo: put *value* back if the setting still holds *now* (their own action, no card).

    (status, words): "undone", "changed_since" or "unavailable".
    """
    setting = BY_ID.get(ALIASES.get(setting_id, setting_id))
    if setting is None:
        return "unavailable", "That change can't be undone here."
    try:
        proposed = setting.prepare(setting, value)
    except SettingRefused as exc:
        return "unavailable", f"Couldn't undo: {exc}"
    if proposed.before is None or proposed.before.canonical != now:
        return "changed_since", f"{proposed.label} has changed since, so it wasn't undone. Change it in Settings."
    try:
        proposed.apply()
    except Exception as exc:
        logger.warning("Undoing %s failed", setting_id, exc_info=True)
        return "unavailable", f"Couldn't undo {proposed.label}: {exc}"
    return "undone", proposed.undone or f"Undone: {proposed.label} is back to {proposed.after.words}."


def turn_on(name: str, label: str, why: str) -> bool:
    """Ask to turn a tool on with the "Turn on" card, by the approval level; True once it is on."""
    if _tool_is_on(name):
        return True
    try:
        proposed = tool_change(name, label, True, why=why)
    except SettingRefused:
        return False
    if approve(proposed) is not None:
        return False
    proposed.apply()
    return _tool_is_on(name)


def describe() -> str:
    """What Row-Bot can change, what each is now, and where it is (row_bot_status 'settings')."""
    lines = ["**Settings Row-Bot can change** (row_bot_update_setting; the chat's approval level decides who "
             "approves, and each change can be undone; a download is approved only by the person and isn't undone)"]
    for setting in SETTINGS:
        if setting.offered is not None and not setting.offered():
            continue
        now = ""
        if setting.current is not None:
            try:
                now = f" Now: {setting.current().words}."
            except Exception as exc:
                now = f" Now: unavailable ({exc})."
        where = f" [{setting.where.removeprefix('Settings › ')}]({setting.href})" if setting.href else ""
        lines.append(f"- {setting.id}: {setting.label}{where}.{now} Takes {setting.takes}.")
    from row_bot.hosting import official_chatgpt_sign_in

    official = (" chatgpt_siwc (OpenAI's official ChatGPT sign-in: chat on paid plans),"
                if official_chatgpt_sign_in() else "")
    lines.append("- connect_provider: a card that opens a model provider in [Models](/settings/models), where the "
                 "person adds its key or signs in (never in the chat). Takes a provider id: openai, anthropic, "
                 f"google, xai, openrouter, codex (ChatGPT sign-in: every plan, chat and pictures),{official} "
                 "claude_subscription (Claude plan), xai_oauth (Grok sign-in), ollama_cloud, requesty, minimax and "
                 "others in Models.")
    lines.append(
        "Row-Bot never changes these, only shows where they are: approval levels (apart from making this chat "
        "stricter), keys and sign-ins, devices and "
        "remote access (apart from whether notifications show details), install stats, Learning (apart from Create "
        "skills while chatting and pausing or turning it off), data-folder access, the workspace folder, downloads and installs "
        "other than voice_setup, speech_model, browser_runtime, search_model and local_model, and anything that deletes. Updates have their "
        "own tools (row_bot_check_for_updates, row_bot_install_update)."
    )
    return "\n".join(lines)
