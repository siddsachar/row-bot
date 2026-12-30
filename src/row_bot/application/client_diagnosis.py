"""Monitor's system checks: run by themselves, on request, and kept (B252).

Local checks read this computer's state only; they run shortly after start and
then every 15 minutes. Checks that contact a provider, an account or the
internet run hourly while "Check connections every hour" is on, whenever the
person runs diagnosis, and for the local model right after one of its turns
failed. The last result of every check is kept on disk with its time, without
credential values or private paths, for Monitor, Overview and the attention
indicator; the Workflows line is read again each time they are read (B414).
Scheduled runs use the scheduler's worker threads, never a request.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import row_bot.status_checks as status_checks
from row_bot import file_replace
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.search_model_files import SEARCH_MODEL_PAGE

logger = logging.getLogger(__name__)

LOCAL_JOB = "system_health_local"
NETWORK_JOB = "system_health_network"
MODEL_JOB = "system_health_model"
CHANNELS_JOB = "system_health_channels"
DEFAULT_MODEL_JOB = "system_health_default_model"
SIGN_INS_JOB = "system_health_sign_ins"
ACCOUNT_JOB = "system_health_account"
# The first runs wait for start-up to settle.
_LOCAL_AFTER_START = timedelta(seconds=30)
_NETWORK_AFTER_START = timedelta(minutes=5)
_NETWORK_EVERY = timedelta(hours=1)
# A result is stale once its schedule has missed about two runs.
_LOCAL_STALE_S = 45 * 60
_NETWORK_STALE_S = 2 * 3600
_FILE = "system_health.json"
_MAX_CHECKS = 64
_STATUSES = {"ok", "warn", "error", "inactive"}
_ID = re.compile(r"[a-z0-9][a-z0-9:-]{0,63}")
# The attention indicator reads these areas from their own, finer readers.
ATTENTION_ELSEWHERE = ("tunnel", "mcp", "plugins", "channel:")
# What a check says stays readable ("Token expired"); a credential's value, a
# long opaque string and a private path are never kept.
_CREDENTIAL = re.compile(
    r"(?i)\b(?:api[_ -]?key|authorization|password|secret|token)\s*[:=]\s*\S+|\bbearer\s+\S+"
)
_OPAQUE = re.compile(r"\b[A-Za-z0-9_-]{32,}\b")
_PRIVATE_PATH = re.compile(
    r"""(?i)(['"])(?:[A-Z]:\\|/(?:Users|home|root|var|private|tmp|Volumes)/).*?\1"""
    r"""|\b[A-Z]:\\\S*|(?<![\w:/])/(?:Users|home|root|var|private|tmp|Volumes)/\S*"""
)

# Each problem's one fix (Phase 18): where a kept check that warns or fails
# is put right by hand, and what it is called there.
_PLACES: dict[str, tuple[str, str]] = {
    "cloud-api": ("/settings/models#providers-api", "Models"),
    "tunnel": ("/settings/access#tunnel", "Public link"),
    "github": ("/settings/apps/github", "GitHub"),
    "workflows": ("/?tab=workflows", "Workflows"),
    "knowledge": ("/settings/knowledge", "Memory & documents"),
    # The Memory index row is in Search index, beside the search model, on the page one constant names. It offers
    # Download while the model isn't here, and Rebuild otherwise.
    "memory-index": (f"/settings/{SEARCH_MODEL_PAGE[0]}#search-index", SEARCH_MODEL_PAGE[1]),
    "restored-data": ("/settings/storage#restored-data", "Storage"),
    "dream-cycle": ("/settings/knowledge#dream-cycle", "Dream Cycle"),
    "tts": ("/settings/voice#read-aloud", "Read aloud"),
    "wiki-vault": ("/settings/knowledge#wiki-vault", "Markdown copy"),
    "logging": ("/settings/system#logging.level", "Logging"),
    # The library and its queue, in Knowledge; the search model and its index are in Models (A1).
    "documents": ("/?tab=knowledge&view=documents", "Documents"),
    "search": ("/settings/tools#search-tools", "Search tools"),
    "skills": ("/settings/skills", "Skills"),
    "tracker": ("/settings/tracker#tracker.enabled", "Tracking"),
    "buddy": ("/settings/buddy", "Buddy"),
    "mcp": ("/settings/apps", "Apps"),
    "plugins": ("/settings/apps", "Apps"),
    "tools": ("/settings/tools#built-in-tools", "Tools"),
}
# Settings pages by the name a check gives them (status_checks' settings_tab), as Settings names them.
_PAGE_IDS = {
    "Preferences": "preferences", "Appearance": "appearance", "Buddy": "buddy", "Models": "models",
    "Voice": "voice", "Memory & documents": "knowledge", "Tracker": "tracker", "Tools": "tools",
    "Skills": "skills", "Apps": "apps", "System": "system", "Devices & remote access": "access",
    "Updates": "updates", "Data": "data", "Storage": "storage",
}
# Kept results saved before Settings renamed these pages name them the old way (G36). Connection checks
# can stay kept for hours, so they are read under the page's name today.
_RENAMED_PAGES = {
    "Providers": "Models", "Accounts": "Apps", "Channels": "Apps", "MCP": "Apps", "Plugins": "Apps",
    "Knowledge": "Memory & documents", "Memory": "Memory & documents", "Documents": "Memory & documents",
    "Access": "Devices & remote access",
}
# A sign-in Row-Bot can renew from its own row on Settings › Apps.
_ACCOUNTS = {"gmail-oauth": ("google", "Google"), "calendar-oauth": ("google", "Google"), "x-oauth": ("x", "X")}
# Nothing in Row-Bot fixes these; once they are fixed outside it, check again.
_CHECK_AGAIN = {"ollama": "/settings/models#providers-local", "network": None, "disk": None, "threads-db": None}

_lock = threading.Lock()
# The app's scheduler, once start-up has scheduled the checks.
_scheduler: Any = None

Checks = tuple[Callable[[], Any], ...]


def _path() -> Path:
    return get_row_bot_data_dir(create=False) / _FILE


def _safe_detail(value: object) -> str:
    text = _CREDENTIAL.sub("[credential hidden]", str(value or ""))
    text = _OPAQUE.sub("[hidden]", text)
    return _PRIVATE_PATH.sub("[private path]", text)[:512]


def _kept_entry(check_id: object, value: object) -> dict[str, Any] | None:
    if not (isinstance(check_id, str) and _ID.fullmatch(check_id) and isinstance(value, dict)):
        return None
    checked_at = value.get("checked_at")
    if not (
        isinstance(value.get("name"), str)
        and value.get("status") in _STATUSES
        and isinstance(value.get("detail"), str)
        and isinstance(checked_at, (int, float)) and not isinstance(checked_at, bool)
        and isinstance(value.get("settings_tab"), str)
        and isinstance(value.get("network"), bool)
    ):
        return None
    return {
        "name": value["name"][:128],
        "status": value["status"],
        "detail": value["detail"][:512],
        "checked_at": float(checked_at),
        "settings_tab": _RENAMED_PAGES.get(value["settings_tab"], value["settings_tab"])[:64],
        "network": value["network"],
    }


def _load() -> dict[str, Any]:
    state: dict[str, Any] = {"hourly_network_checks": True, "checks": {}}
    try:
        saved = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return state
    except (OSError, UnicodeError, ValueError):
        logger.warning("Monitor's kept check results could not be read", exc_info=True)
        return state
    if not isinstance(saved, dict):
        return state
    state["hourly_network_checks"] = saved.get("hourly_network_checks") is not False
    checks = saved.get("checks")
    if isinstance(checks, dict):
        for check_id, value in list(checks.items())[:_MAX_CHECKS]:
            entry = _kept_entry(check_id, value)
            # "FAISS Index" is Memory Index since 5.5.2: its kept row would stay beside the new one.
            if entry is not None and check_id != "faiss-index":
                state["checks"][check_id] = entry
    return state


def _save(state: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{_FILE}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(state, output)
        file_replace.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _entry(result: status_checks.CheckResult, *, network: bool) -> dict[str, Any]:
    return {
        "name": str(result.name)[:128],
        "status": result.status if result.status in _STATUSES else "error",
        "detail": _safe_detail(result.detail),
        "checked_at": float(result.checked_at),
        "settings_tab": str(result.settings_tab)[:64],
        "network": network,
    }


def _results(checks: Checks, *, network: bool) -> dict[str, dict[str, Any]]:
    return {
        check_id: _entry(result, network=network)
        for check_id, result in status_checks.run_checks(checks)
    }


# A check that reports only what is wrong (a sign-in that needs the person, data a restore damaged), by the prefix
# its results are kept under. Once it has run, a kept problem it no longer reports was put right (W18).
_PROBLEMS_ONLY: dict[Callable[[], Any], str] = {
    status_checks.check_sign_ins: "sign-in:", status_checks.check_restored_data: "restored-data"}
# The id a problems-only check's result gets when the check itself failed: then nothing is settled.
_FAILED_SIGN_IN_CHECK = "sign-in:provider"


def _settled(checks: Checks, results: dict[str, dict[str, Any]]) -> tuple[str, ...]:
    """The id prefixes whose kept problems this run of *checks* settles."""
    return tuple(prefix for fn, prefix in _PROBLEMS_ONLY.items()
                 if fn in checks and not (fn is status_checks.check_sign_ins and _FAILED_SIGN_IN_CHECK in results))


def _record(results: dict[str, dict[str, Any]], *, replace: bool = False, settled: tuple[str, ...] = ()) -> None:
    """Keep each result unless a newer one for that check is already kept.
    ``replace`` (a full diagnosis) also drops checks that no longer exist; ``settled`` drops the kept
    problems under those prefixes that this run no longer reported."""
    with _lock:
        state = _load()
        needed = _problems(state["checks"])
        checks = {} if replace else state["checks"]
        for check_id in [check_id for check_id in checks if check_id.startswith(settled) and check_id not in results]:
            del checks[check_id]
        for check_id, entry in results.items():
            kept = checks.get(check_id)
            if kept is None or kept["checked_at"] <= entry["checked_at"]:
                checks[check_id] = entry
        state["checks"] = dict(list(checks.items())[-_MAX_CHECKS:])
        _save(state)
        changed = _problems(state["checks"]) != needed
    if changed:  # Home and the count of what needs the person follow at once.
        from row_bot.application.live_updates import publish

        publish("monitor")


def _problems(checks: dict[str, dict[str, Any]]) -> dict[str, str]:
    return {check_id: entry["detail"] for check_id, entry in checks.items() if entry["status"] == "error"}


def _fix(kind: str, href: str | None, name: str, target: str | None = None) -> dict[str, Any]:
    return {"kind": kind, "href": href, "target": target, "name": name[:128]}


def channel_id(slug: str) -> str:
    """The channel a kept check names by its display name's slug, as the
    channel registry has it; the slug itself when the registry isn't loaded."""
    registry = sys.modules.get("row_bot.channels.registry")
    try:
        for channel in registry.all_channels() if registry is not None else ():
            label = str(getattr(channel, "display_name", "") or channel.name)
            if re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:48] == slug:
                return str(channel.name)
    except Exception:
        logger.debug("Channel registry unreadable for a Monitor fix", exc_info=True)
    return slug


def sign_in_provider(slug: str) -> tuple[str, str] | None:
    """(provider id, short name) of the subscription a sign-in check names by its id's slug."""
    from row_bot.providers.catalog import list_provider_definitions
    from row_bot.providers.status import short_provider_name

    for definition in list_provider_definitions():
        if re.sub(r"[^a-z0-9]+", "-", definition.id.lower()).strip("-") == slug:
            return definition.id, short_provider_name(definition.display_name)
    return None


def _place(check_id: str, settings_tab: str) -> tuple[str, str] | None:
    """The row a check is put right in, and its name; None for a check this table doesn't know."""
    if check_id == "documents" and settings_tab == SEARCH_MODEL_PAGE[1]:
        check_id = "memory-index"  # A document index to rebuild is beside the memory's, not in the library.
    return _PLACES.get(check_id)


def settings_href(check_id: str, settings_tab: str) -> str | None:
    """Where in Settings a check's setting is: its row when known, else its page; None when it has none."""
    place = _place(check_id, settings_tab)
    if place is not None and place[0].startswith("/settings/"):
        return place[0]
    page = _PAGE_IDS.get(settings_tab)
    return f"/settings/{page}" if page else None


def fix_for_check(check_id: str, entry: dict[str, Any]) -> dict[str, Any] | None:
    """The one fix for a kept check that warns or fails (Phase 18), or None."""
    if entry["status"] not in {"warn", "error"}:
        return None
    name = entry["name"]
    if check_id.startswith("channel:"):
        channel = channel_id(check_id.removeprefix("channel:"))
        # A package's channel can have any name; one a link can't carry opens Apps.
        href = f"/settings/apps/{channel}" if re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", channel) else "/settings/apps"
        if entry["status"] == "warn" and entry["detail"] == "Stopped":
            return _fix("restart_channel", href, name, channel)
        return _fix("open", href, name)
    if check_id == "model":
        return _fix("choose_model", "/settings/models#default-model", "Main model")
    if check_id.startswith("sign-in:"):
        provider = sign_in_provider(check_id.removeprefix("sign-in:"))
        if provider is not None:
            href = f"/settings/models?provider={provider[0]}"
            # A refused API key is checked or replaced there (O3); a sign-in is the person's own step (G24).
            if name.endswith(" API key"):
                return _fix("check_key", href, provider[1], provider[0])
            # The sign-in works; Claude Code needs an update, with its steps there.
            if provider[0] == "claude_subscription" and entry["status"] == "warn":
                return _fix("open", href, provider[1], provider[0])
            return _fix("reconnect_account", href, provider[1], provider[0])
        return _fix("open", "/settings/models#providers-subscription", "Subscriptions")
    if check_id in _ACCOUNTS:
        account, label = _ACCOUNTS[check_id]
        return _fix("reconnect_account", f"/settings/apps/{account}", label, account)
    if (place := _place(check_id, entry["settings_tab"])) is not None:
        return _fix("open", *place)
    if check_id in _CHECK_AGAIN:
        return _fix("check_again", _CHECK_AGAIN[check_id], name)
    # A check this table doesn't know yet: its settings page, else check again.
    page = _PAGE_IDS.get(entry["settings_tab"])
    if page:
        return _fix("open", f"/settings/{page}", entry["settings_tab"])
    return _fix("check_again", None, name)


def read_system_health(*, now: float | None = None) -> dict[str, Any]:
    """The last result of every check, as Monitor and Overview show it."""
    now = time.time() if now is None else now
    state = _load()
    if "workflows" in state["checks"]:
        # What the person changes from minute to minute (a workflow approval answered, a run started or
        # ended) is read now, not kept from the last 15-minute run: an answered approval clears its
        # warning at once (B414). It reads saved workflows and approvals only.
        state["checks"]["workflows"] = _entry(status_checks.check_task_scheduler(), network=False)
    ordered = sorted(
        state["checks"].items(),
        key=lambda item: status_checks.status_result_order_key(
            status_checks.CheckResult(item[1]["name"], item[1]["status"])
        ),
    )
    return {
        "schema_version": 1,
        "hourly_network_checks": state["hourly_network_checks"],
        "checks": [
            {
                "id": check_id,
                **entry,
                "stale": now - entry["checked_at"]
                > (_NETWORK_STALE_S if entry["network"] else _LOCAL_STALE_S),
                "fix": fix_for_check(check_id, entry),
                "settings_href": settings_href(check_id, entry["settings_tab"]),
            }
            for check_id, entry in ordered
        ],
    }


def run_system_diagnosis() -> dict[str, Any]:
    """Run every check now, on the person's request, and keep the results."""
    _record(
        {
            **_results(status_checks.LOCAL_CHECKS, network=False),
            **_results(status_checks.NETWORK_CHECKS, network=True),
        },
        replace=True,
    )
    return read_system_health()


def run_local_checks() -> None:
    """The scheduled local run; the slow checks wait while Row-Bot is busy."""
    from row_bot.memory_extraction import is_app_idle

    idle = is_app_idle(0)
    checks = tuple(
        fn for fn in status_checks.LOCAL_CHECKS if idle or fn not in status_checks.SLOW_CHECKS
    )
    results = _results(checks, network=False)
    _record(results, settled=_settled(checks, results))


def run_connection_checks() -> None:
    """The hourly run; nothing while "Check connections every hour" is off."""
    if not _load()["hourly_network_checks"]:
        return
    _record(_results(status_checks.NETWORK_CHECKS, network=True))


def _sync_connection_job(now: datetime) -> None:
    if _scheduler is None:
        return
    state = _load()
    if not state["hourly_network_checks"]:
        if _scheduler.get_job(NETWORK_JOB) is not None:
            _scheduler.remove_job(NETWORK_JOB)
        return
    newest = max(
        (entry["checked_at"] for entry in state["checks"].values() if entry["network"]),
        default=None,
    )
    first = now + _NETWORK_AFTER_START
    if newest is not None:
        first = max(first, datetime.fromtimestamp(newest) + _NETWORK_EVERY)
    _scheduler.add_job(
        run_connection_checks, trigger="interval", hours=1, id=NETWORK_JOB,
        replace_existing=True, coalesce=True, max_instances=1, next_run_time=first,
    )


def schedule_health_checks(scheduler: Any, *, now: datetime | None = None) -> None:
    """At start-up: the local checks soon and then every 15 minutes, and the
    connection checks hourly while their switch is on."""
    global _scheduler
    _scheduler = scheduler
    now = now or datetime.now()
    scheduler.add_job(
        run_local_checks, trigger="interval", minutes=15, id=LOCAL_JOB,
        replace_existing=True, coalesce=True, max_instances=1,
        next_run_time=now + _LOCAL_AFTER_START,
    )
    _sync_connection_job(now)


def connection_checks_enabled() -> bool:
    """Whether background checks may contact providers, accounts and the internet."""
    return bool(_load()["hourly_network_checks"])


def set_hourly_network_checks(enabled: bool) -> dict[str, Any]:
    """Save "Check connections every hour" and schedule accordingly."""
    with _lock:
        state = _load()
        state["hourly_network_checks"] = enabled
        _save(state)
    _sync_connection_job(datetime.now())
    return read_system_health()


def recheck_after_failed_turn(model_ref: str) -> None:
    """A turn on the local model failed: check its server again now. (Only
    the local model has a reachability check; cloud turns explain their own
    errors.)"""
    from row_bot.providers.selection import parse_model_ref

    if _scheduler is None or (parse_model_ref(model_ref) or ("",))[0] != "ollama":
        return
    _scheduler.add_job(_recheck_local_model, id=MODEL_JOB, replace_existing=True)


def _recheck_local_model() -> None:
    _record(_results((status_checks.check_ollama,), network=True))


def recheck_channels() -> None:
    """A channel was started or stopped (from Monitor's fix or Settings):
    check the channels again now, so their kept result and its fix follow."""
    if _scheduler is not None:
        _scheduler.add_job(_recheck_channels, id=CHANNELS_JOB, replace_existing=True)


def _recheck_channels() -> None:
    _record(_results((status_checks.check_channels,), network=False))


def recheck_default_model() -> None:
    """The default model was chosen or changed (first run, Settings): check it again now, so Home doesn't keep
    "No model selected" from a check that ran before the choice (B295). Learning's Home note names the default
    model too: its clients read it again (G6)."""
    from row_bot.application.live_updates import publish

    publish("learning")
    publish("models")  # An open chat on the default model, and every model list, read it again.
    if _scheduler is not None:
        _scheduler.add_job(_recheck_default_model, id=DEFAULT_MODEL_JOB, replace_existing=True)


def _recheck_default_model() -> None:
    _record(_results((status_checks.check_active_model,), network=False))


def recheck_sign_ins() -> None:
    """A subscription sign-in was saved, removed or restored: check the sign-ins again now, so Home and For you
    don't keep "couldn't read your ChatGPT sign-in" once it works (W18)."""
    if _scheduler is not None:
        _scheduler.add_job(_recheck_sign_ins, id=SIGN_INS_JOB, replace_existing=True)


def dismiss_restored_data() -> bool:
    """The person read what a restore damaged: it leaves Monitor with Settings › Storage (U108)."""
    from row_bot import restored_data

    dismissed = restored_data.dismiss()
    if dismissed:
        _record({}, settled=("restored-data",))
    return dismissed


def _recheck_sign_ins() -> None:
    checks = (status_checks.check_sign_ins,)
    results = _results(checks, network=False)
    _record(results, settled=_settled(checks, results))


# The kept checks an account's sign-in settles, by the account (Settings › Apps' Google or X sign-in).
_ACCOUNT_CHECKS: dict[str, tuple[str, ...]] = {
    "google": ("check_gmail_oauth", "check_calendar_oauth"),
    "x": ("check_x_oauth",),
}


def recheck_account(account: str) -> None:
    """An account was signed in again: check its sign-ins again now, so Home and Monitor don't keep "Token
    expired" from the check before it until the next diagnosis."""
    if _scheduler is not None and account in _ACCOUNT_CHECKS:
        _scheduler.add_job(_recheck_account, args=(account,), id=f"{ACCOUNT_JOB}_{account}", replace_existing=True)


def _recheck_account(account: str) -> None:
    _record(_results(tuple(getattr(status_checks, name) for name in _ACCOUNT_CHECKS[account]), network=True))


def attention_problems() -> list[dict[str, str]]:
    """A kept check whose last result is an error needs the person."""
    return [
        {
            "id": f"health:{check['id']}",
            "title": f"{check['name']} needs attention",
            "detail": check["detail"],
            "place": "health",
            "fix": check["fix"],
        }
        for check in read_system_health()["checks"]
        if check["status"] == "error" and not check["id"].startswith(ATTENTION_ELSEWHERE)
    ]
