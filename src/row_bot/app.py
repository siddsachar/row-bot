"""Row-Bot's server: the React client at /app-v2/ and its API on FastAPI/uvicorn.

Run:   python app.py              →   http://localhost:8080
    ROW_BOT_PORT=8081 python app.py → http://localhost:8081
"""

from __future__ import annotations

import asyncio
import atexit
import builtins
from contextlib import contextmanager
import hmac
import logging
import os
import sys
import time
from typing import Callable

_APP_BOOT_STARTED = time.perf_counter()
_LAUNCH_SESSION_ID = os.environ.get("ROW_BOT_LAUNCH_SESSION_ID", "")
_FIRST_LAUNCHER_PING_LOGGED = False
_DISCORD_BENIGN_VOICE_LOGGERS = (
    "discord.client",
    "discord.gateway",
)

# ── Configure root logger (same as production app) ──────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stderr,
)
from row_bot.log_redaction import protect as _protect_log, quiet_libraries as _quiet_libraries  # noqa: E402

for _handler in logging.getLogger().handlers:
    _protect_log(_handler)  # No card number reaches the console (PAY2).
_quiet_libraries()
for _discord_noisy in _DISCORD_BENIGN_VOICE_LOGGERS:
    logging.getLogger(_discord_noisy).setLevel(logging.ERROR)

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
if __name__ == "__main__":
    # Every way a server starts runs this (`python app.py`, the launcher's server for the app, `row-bot serve`
    # and the container, a sandbox's `-m row_bot.app`): it holds the data folder's lock while it runs, so chats
    # can't be compacted under it, and it doesn't start while they are (W6). First, before anything opens the folder.
    # Before even that, the launcher's key leaves the environment: it opens no folder and starts nothing.
    from row_bot.access.launcher_control import take_launch_secret

    take_launch_secret()
    from row_bot.data_folder_lock import hold_for_server
    from row_bot.data_paths import use_real_data_folder

    use_real_data_folder()
    hold_for_server()
    # A confirmed restore from a backup applies here, before anything below opens
    # the profile's databases; the current profile is kept aside (decision 21).
    from row_bot.profile_restore import apply_on_start

    apply_on_start()
    # In server mode, the secret-store key `row-bot serve` handed this process leaves its
    # environment before anything can start a program that would inherit it (H2).
    from row_bot.secret_store import take_environment_key

    take_environment_key()
    # After the restore, which starts nothing: what the server starts runs as python.exe (B355).
    from row_bot.runtime_paths import python_for_children

    python_for_children()
from row_bot.brand import APP_DISPLAY_NAME, APP_PING_ID, APP_USER_AGENT
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.access.launcher_control import launch_secret
from row_bot.docs_capture import (
    docs_capture_disable_autostart,
    is_docs_read_only_real_data_capture,
    is_docs_real_data_capture,
)
from row_bot.runtime_paths import static_dir
from row_bot.version import __version__ as _app_version
os.environ.setdefault("USER_AGENT", APP_USER_AGENT)

logger = logging.getLogger(__name__)


def _app_boot_event(event: str, **fields) -> None:
    elapsed_ms = (time.perf_counter() - _APP_BOOT_STARTED) * 1000.0
    compact = " ".join(f"{key}={value}" for key, value in fields.items() if value is not None)
    logger.info(
        "app.boot.%s elapsed_ms=%.1f session=%s%s%s",
        event,
        elapsed_ms,
        _LAUNCH_SESSION_ID,
        " " if compact else "",
        compact,
    )


_app_boot_event("module_logger_ready", python=sys.executable, cwd=os.getcwd())


def _startup_warning(message: str, *, source: str = "startup") -> None:
    """A start-up problem: shown once in the React app and listed in Monitor
    (parity row 11)."""
    from row_bot.application import startup_state

    startup_state.warnings.append(message)
    try:
        from row_bot.application.app_notices import app_notices

        app_notices.startup_warning(message, source=source)
    except Exception:
        logger.debug("Start-up notice failed (non-fatal)", exc_info=True)


def _close_tunnels_at_interpreter_exit() -> None:
    from row_bot.tunnel import close_tunnels_on_exit

    close_tunnels_on_exit("interpreter exit")


atexit.register(_close_tunnels_at_interpreter_exit)


def _safe_console_print(message: object) -> None:
    text = str(message)
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        builtins.print(text)
    except UnicodeEncodeError:
        builtins.print(text.encode(encoding, errors="replace").decode(encoding, errors="replace"))

from row_bot.stability import (
    freeze_start_up_heap,
    install_asyncio_exception_handler,
    mark_shutdown,
    setup_stability_monitoring,
    start_performance_monitor,
    stop_performance_monitor,
)

setup_stability_monitoring()

if not is_docs_real_data_capture():
    try:
        from row_bot.startup_diagnostics import preflight_optional_native_packages

        preflight_optional_native_packages(logger)
    except Exception:
        logger.debug("Startup diagnostics failed", exc_info=True)

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from row_bot.app_port import get_app_host, get_app_port
from row_bot.server import app, on_shutdown, on_startup

_APP_PORT = get_app_port()
_APP_HOST = get_app_host()

# ── Backend imports ──────────────────────────────────────────────────────────
from row_bot.application import startup_state
from row_bot.models import get_current_model, is_cloud_available
from row_bot.api_keys import apply_keys
from row_bot.memory_extraction import schedule_idle_extraction, start_periodic_extraction
from row_bot.dream_cycle import start_dream_loop
from row_bot.tasks import (
    ensure_task_schema,
    seed_default_tasks,
    start_task_scheduler,
)

# ── Channels ─────────────────────────────────────────────────────────────────
from row_bot.channels import config as _ch_config
from row_bot.channels import registry as _ch_registry

_CHANNEL_MODULES = (
    "row_bot.channels.telegram",
    "row_bot.channels.slack",
    "row_bot.channels.sms",
    "row_bot.channels.discord_channel",
    "row_bot.channels.whatsapp",
)
_CHANNEL_DISPLAY_NAMES = {
    "row_bot.channels.telegram": "Telegram",
    "row_bot.channels.slack": "Slack",
    "row_bot.channels.sms": "SMS",
    "row_bot.channels.discord_channel": "Discord",
    "row_bot.channels.whatsapp": "WhatsApp",
}


def _load_channel_modules() -> list[str]:
    """Import channel adapters so installed extras self-register; return a start-up warning for each that didn't.

    One whose packages are installed but that failed to import is tried once more after the others, under
    start-up's import lock (RM4), before it is reported.
    """
    import importlib

    from row_bot import startup_imports

    def _import(module_name: str) -> ImportError | None:
        try:
            importlib.import_module(module_name)
        except ImportError as exc:
            return exc
        return None

    warnings: list[str] = []
    with startup_imports.serially():
        failed = [(name, exc) for name in _CHANNEL_MODULES if (exc := _import(name)) is not None]
        for module_name, exc in failed:
            if not startup_imports.package_missing(exc):
                logger.warning("Channel module %s failed to load; trying again: %s", module_name, exc)
                exc = _import(module_name)
                if exc is None:
                    logger.info("Channel module %s loaded on the second try", module_name)
                    continue
            display = _CHANNEL_DISPLAY_NAMES.get(module_name, module_name)
            if startup_imports.package_missing(exc):
                logger.info("Optional channel module skipped: %s (%s)", module_name, exc)
                warnings.append(f"{display} isn't available: its package isn't installed. "
                                "Install the channels extra to enable it.")
            else:
                logger.error("Channel module %s didn't load", module_name, exc_info=exc)
                warnings.append(f"{display} didn't load. Restart Row-Bot to try again.")
    return warnings


def _startup_fields(**fields) -> str:
    parts: list[str] = []
    for key, value in fields.items():
        if value is None:
            continue
        text = str(value).replace("\n", " ")[:200]
        parts.append(f"{key}={text}")
    return " ".join(parts)


@contextmanager
def _startup_phase(name: str, **fields):
    started = time.perf_counter()
    try:
        yield
    except Exception:
        duration_ms = (time.perf_counter() - started) * 1000.0
        logger.info(
            "startup.phase name=%s duration_ms=%.1f success=false %s",
            name,
            duration_ms,
            _startup_fields(**fields),
        )
        raise
    else:
        duration_ms = (time.perf_counter() - started) * 1000.0
        logger.info(
            "startup.phase name=%s duration_ms=%.1f success=true %s",
            name,
            duration_ms,
            _startup_fields(**fields),
        )


def _schedule_background_task(coro, *, name: str):
    task = asyncio.create_task(coro, name=name)

    def _log_failure(done_task: asyncio.Task) -> None:
        if done_task.cancelled():
            return
        try:
            exc = done_task.exception()
        except Exception as callback_exc:
            logger.debug("Could not inspect background task %s: %s", name, callback_exc)
            return
        if exc is not None:
            logger.warning("Background startup task %s failed: %s", name, exc, exc_info=exc)

    task.add_done_callback(_log_failure)
    return task


async def _repair_orchestration_recovery_batch(after_id: str = "") -> None:
    """Run one post-ready local repair batch and continue only if needed."""

    from row_bot.agent_orchestrator import repair_interrupted_orchestrations_batch

    result: dict = {}
    try:
        result = await asyncio.to_thread(
            repair_interrupted_orchestrations_batch,
            limit=20,
            after_id=after_id,
        )
    except Exception:  # What conversations owe each other is still settled below.
        logger.warning("Deferred orchestration recovery failed", exc_info=True)
    if int(result.get("processed") or 0):
        logger.info("Deferred orchestration recovery: %s", result)
    if not result.get("has_more"):
        # Which agents still work is known now: the conversations waiting for them can be told.
        await _recover_linked_conversations()
    else:
        await asyncio.sleep(0)
        _schedule_background_task(
            _repair_orchestration_recovery_batch(
                str(result.get("next_cursor") or after_id)
            ),
            name="row-bot-orchestration-recovery-next",
        )


async def _continue_goals_after_restart() -> None:
    """Keep going runs left working carry on once Row-Bot is ready, after any restart (5.6 K3), and the
    computer is kept awake while one is going."""
    from row_bot import keep_awake

    keep_awake.start()

    from row_bot.application.client_platform import client_platform_service
    from row_bot.application.conversation_followups import continue_goals_after_restart

    continued = await asyncio.to_thread(continue_goals_after_restart, client_platform_service)
    if continued:
        logger.info("Continued %d goal(s) after the restart", continued)


async def _recover_linked_conversations() -> None:
    """What conversations still owed each other when Row-Bot closed: due results and waiting messages. They are
    delivered only after a restart Row-Bot caused, like goals."""

    from row_bot.application.client_platform import client_platform_service
    from row_bot.linked_conversations import recover

    await asyncio.to_thread(recover, client_platform_service)


async def _continue_after_computer_use_setup() -> None:
    """After Row-Bot restarted for a macOS permission, the chat that waited for computer use carries on."""

    from row_bot.application.client_platform import client_platform_service
    from row_bot.application.conversation_followups import continue_after_computer_use_setup

    if await asyncio.to_thread(continue_after_computer_use_setup, client_platform_service):
        logger.info("A chat carried on after the restart for computer use")


async def _auto_start_channel_background(channel) -> None:
    channel_name = str(getattr(channel, "name", "") or "")
    display_name = str(getattr(channel, "display_name", channel_name) or channel_name)
    started = time.perf_counter()
    ok = False
    try:
        ok = bool(await channel.start())
        if ok:
            _safe_console_print(f"[startup] ✅ {display_name} auto-started")
            from row_bot.channels.registry import clear_agent_cache_if_loaded

            clear_agent_cache_if_loaded()
            try:
                from row_bot.channels.thread_notifications import reconcile_pending_channel_notifications

                delivered = await asyncio.to_thread(reconcile_pending_channel_notifications, 25)
                from row_bot.agent_orchestrator import retry_pending_deliveries

                await asyncio.to_thread(retry_pending_deliveries, 25)
                if delivered:
                    logger.info(
                        "startup.channel.pending_notifications_delivered channel=%s count=%d",
                        channel_name,
                        delivered,
                    )
            except Exception:
                logger.debug("Channel notification reconciliation failed", exc_info=True)
        else:
            _startup_warning(
                f"{display_name} didn't start. Check it in Settings › Apps.",
                source="channels",
            )
    except Exception as exc:
        _startup_warning(
            f"{display_name} didn't start. Check it in Settings › Apps.",
            source="channels",
        )
        logger.warning("Channel auto-start failed for %s: %s", channel_name, exc)
    finally:
        from row_bot.integrations import builtin

        builtin.changed()  # Apps and Monitor show the channel as it is now: running, or stopped.
        logger.info(
            "startup.channel.auto_start channel=%s duration_ms=%.1f ok=%s",
            channel_name,
            (time.perf_counter() - started) * 1000.0,
            ok,
        )


async def _auto_start_channels_background(channels: list) -> None:
    logger.info("startup.channels.auto_start_begin count=%d", len(channels))
    for channel in channels:
        await _auto_start_channel_background(channel)
    try:
        from row_bot.channels.thread_notifications import reconcile_pending_channel_notifications

        delivered = await asyncio.to_thread(reconcile_pending_channel_notifications, 50)
        from row_bot.agent_orchestrator import retry_pending_deliveries

        await asyncio.to_thread(retry_pending_deliveries, 50)
        if delivered:
            logger.info("startup.channels.pending_notifications_delivered count=%d", delivered)
    except Exception:
        logger.debug("Channel notification reconciliation after auto-start failed", exc_info=True)
    logger.info("startup.channels.auto_start_complete count=%d", len(channels))


def _schedule_auto_start_channels(channels: list):
    if not channels:
        logger.info("startup.channels.auto_start_none")
        return None
    for channel in channels:
        logger.info(
            "startup.channel.auto_start_scheduled channel=%s",
            getattr(channel, "name", ""),
        )
    return _schedule_background_task(
        _auto_start_channels_background(channels),
        name="row-bot-channel-autostart",
    )


async def _prewarm_agent_graph_background() -> None:
    with _startup_phase("agent_graph_prewarm", background=True):
        from row_bot.agent import get_agent_graph
        from row_bot.models import NoModelChosenError
        from row_bot.providers.readiness import AgentCompatibilityError

        try:
            await asyncio.to_thread(get_agent_graph)
        except AgentCompatibilityError as exc:
            logger.info("startup.agent_graph_prewarm skipped=agent_not_ready reason=%s", exc)
        except NoModelChosenError:
            # A fresh profile has no model until the person chooses one (decision 9).
            logger.info("startup.agent_graph_prewarm skipped=no_model_chosen")


def _schedule_agent_graph_prewarm():
    if os.environ.get("ROW_BOT_DEPLOYMENT_MODE", "desktop").strip().lower() == "server":
        logger.info("startup.agent_graph_prewarm skipped=server_mode")
        return None
    return _schedule_background_task(
        _prewarm_agent_graph_background(),
        name="row-bot-agent-graph-prewarm",
    )


async def _prewarm_local_embeddings_background() -> None:
    """Warm cached local embeddings only when semantic memory can use them."""
    with _startup_phase("local_embedding_prewarm", background=True):
        from row_bot.embedding_config import get_embedding_config

        config = get_embedding_config()
        if config.get("provider") != "local":
            logger.info("startup.local_embedding_prewarm skipped=cloud_provider")
            return
        from row_bot import knowledge_graph

        vector_status = await asyncio.to_thread(knowledge_graph.memory_vector_status)
        entity_count = await asyncio.to_thread(knowledge_graph.count_entities)
        if not vector_status.get("ready") or entity_count <= 0:
            logger.info(
                "startup.local_embedding_prewarm skipped=memory_index_%s entities=%d",
                vector_status.get("state"),
                entity_count,
            )
            return
        from row_bot.embedding_providers import start_local_embedding_load

        load_status = start_local_embedding_load()
        logger.info(
            "startup.local_embedding_prewarm state=%s model=%s",
            load_status.get("state"),
            load_status.get("model_key"),
        )


async def _prewarm_apps_background() -> None:
    """Read Row-Bot's own ways to connect once (accounts, channels, key tools), so Apps, the catalog
    and the composer open without waiting for the keychain or the GitHub CLI."""
    with _startup_phase("apps_prewarm", background=True):
        from row_bot.integrations import builtin
        await asyncio.to_thread(builtin.rows)


def _warm_voice() -> bool:
    from row_bot import tts

    return tts.warm_at_start()


async def _prewarm_voice_background() -> None:
    """Kokoro loads in its own process once Talk is set up, so a first Talk starts warm (``tts_worker``).
    The check, the start and the load all run off the event loop."""
    with _startup_phase("voice_prewarm", background=True):
        try:
            warmed = await asyncio.to_thread(_warm_voice)
        except Exception:
            logger.warning("Warming Row-Bot's voice failed", exc_info=True)
            return
        logger.info("startup.voice_prewarm %s", "loaded" if warmed else "skipped=talk_not_set_up_with_kokoro")


def _schedule_local_embedding_prewarm():
    return _schedule_background_task(
        _prewarm_local_embeddings_background(),
        name="row-bot-local-embedding-prewarm",
    )


# ═════════════════════════════════════════════════════════════════════════════
# VOICE OWNER
# ═════════════════════════════════════════════════════════════════════════════

# The process's one voice owner: React Talk and Dictation share the
# microphone through it (bound to the client platform below).
from row_bot.voice.coordinator import VoiceSessionCoordinator

_voice_coordinator = VoiceSessionCoordinator()


# ═════════════════════════════════════════════════════════════════════════════
# OAUTH TOKEN HEALTH
# ═════════════════════════════════════════════════════════════════════════════

def _check_oauth_tokens(at_startup: bool = False) -> list[str]:
    """Check Gmail & Calendar OAuth tokens if those tools are enabled.

    Attempts silent refresh when possible.  Returns a list of warning
    strings (empty if everything is healthy).  At start-up the warnings are
    also start-up warnings.
    """
    from row_bot.tools import registry as _reg
    warnings: list[str] = []

    for tool_name, display in [("gmail", "Gmail"), ("calendar", "Calendar"), ("x", "X (Twitter)"),
                               ("outlook_mail", "Outlook"), ("outlook_calendar", "Outlook calendar")]:
        if not _reg.is_enabled(tool_name):
            continue
        tool = _reg.get_tool(tool_name)
        if tool is None or not tool.is_authenticated():
            continue
        try:
            status, detail = tool.check_token_health()
            if status in ("valid", "refreshed"):
                label = "token healthy" if status == "valid" else "token refreshed"
                _safe_console_print(f"[oauth] ✅ {display} {label}")
            elif status == "expired":
                msg = f"⚠️ {display} token expired — re-authenticate in Settings › Apps"
                warnings.append(msg)
                _safe_console_print(f"[oauth] {msg}")
            elif status == "error":
                # It couldn't be asked (no network, a busy service): nothing for the person to fix in the account.
                logger.info("%s sign-in couldn't be checked: %s", display, detail)
        except Exception as exc:
            logger.warning("OAuth check failed for %s: %s", display, exc)

    if at_startup:
        for warning in warnings:
            _startup_warning(warning, source="accounts")
    return warnings


def _check_github_account_health(at_startup: bool = False) -> list[str]:
    """Check configured GitHub credentials without warning for anonymous use."""
    warnings: list[str] = []
    try:
        import row_bot.github_account as github_account

        status = github_account.get_verified_github_account_status(use_cache=True)
        if status.source and status.state in {
            github_account.GITHUB_STATE_INVALID_TOKEN,
            github_account.GITHUB_STATE_RATE_LIMITED,
            github_account.GITHUB_STATE_SECONDARY_LIMITED,
        }:  # Not when GitHub couldn't be reached: that isn't the account's fault.
            msg = f"GitHub account needs attention: {status.settings_message or status.message}"
            warnings.append(msg)
            _safe_console_print(f"[github] {msg}")
        elif status.connected:
            user = f" as {status.user}" if status.user else ""
            _safe_console_print(f"[github] GitHub API healthy{user}")
    except Exception as exc:
        logger.warning("GitHub account health check failed: %s", exc)

    if at_startup:
        for warning in warnings:
            _startup_warning(warning, source="accounts")
    return warnings


def _periodic_oauth_check():
    """Background OAuth health check — runs every 6 hours while background
    connection checks are on ("Check connections every hour" in Settings ›
    System › Privacy, B252)."""
    from row_bot.application.client_diagnosis import connection_checks_enabled
    if not connection_checks_enabled():
        return
    warnings = _check_oauth_tokens()
    warnings.extend(_check_github_account_health())
    if warnings:
        from row_bot.notifications import notify as _oauth_notify
        for msg in warnings:
            _oauth_notify("Account Issue", msg, sound="default",
                          toast_type="warning", source="accounts")


# ═════════════════════════════════════════════════════════════════════════════
# STARTUP / SHUTDOWN
# ═════════════════════════════════════════════════════════════════════════════

@on_startup
async def _start():
    startup_state.ready = False
    startup_state.status = "Starting Row-Bot..."
    _app_boot_event("startup_shell_ready", host=_APP_HOST, port=_APP_PORT)
    logger.info(
        "%s startup shell ready; scheduling background startup (session=%s)",
        APP_DISPLAY_NAME,
        os.environ.get("ROW_BOT_LAUNCH_SESSION_ID", ""),
    )
    asyncio.create_task(_run_startup_sequence_guarded(), name="row-bot-startup-sequence")


async def _run_startup_sequence_guarded():
    startup_total_started = time.perf_counter()
    try:
        await _run_startup_sequence()
    except Exception as exc:
        startup_state.status = f"Startup error: {exc}"
        _startup_warning(
            "Row-Bot didn't finish starting, so workflows, memory saving and updates may not run. "
            "Quit and open Row-Bot again; if this stays, Monitor's logs show the cause.",
        )
        logger.info(
            "startup.phase name=startup_sequence_total duration_ms=%.1f success=false",
            (time.perf_counter() - startup_total_started) * 1000.0,
        )
        logger.exception("%s background startup failed", APP_DISPLAY_NAME)
    else:
        logger.info(
            "startup.phase name=startup_sequence_total duration_ms=%.1f success=true",
            (time.perf_counter() - startup_total_started) * 1000.0,
        )


async def _open_document_queue() -> None:
    """Start-up's step for the saved document queue. Trouble with it never stops start-up."""
    try:
        from row_bot.document_jobs import open_document_queue

        with _startup_phase("document_ingestion_supervisor"):
            opened = await asyncio.to_thread(open_document_queue)
        if not opened:
            _startup_warning(
                "Row-Bot can't read your document queue right now, so new documents wait. It keeps trying, and "
                "carries on by itself when it can. Documents already added stay searchable.",
                source="documents",
            )
    except Exception as exc:
        logger.warning(
            "Document ingestion startup recovery skipped (non-fatal): %s",
            exc,
        )
        _startup_warning(
            "Document ingestion could not start. Existing document search remains available; "
            "restart Row-Bot or review System Diagnosis before uploading more files.",
            source="documents",
        )


async def _load_cached_model_catalog(set_status: Callable[[str], None]) -> None:
    """The saved Brain model, once a cloud provider is set up.

    Both steps read provider secrets from the system keychain, which can wait on
    a dialog (macOS asks again after the app's signature changes). Off the event
    loop, the server keeps answering meanwhile; on it, the launcher gave up after
    two minutes with "failed to become ready" (B422).
    """
    if await asyncio.to_thread(is_cloud_available):
        set_status("☁️ Loading cached model catalog...")
        with _startup_phase("load_cached_model_catalog"):
            await asyncio.to_thread(get_current_model)


async def _run_startup_sequence():
    _app_boot_event("startup_sequence_start")
    if is_docs_read_only_real_data_capture():
        startup_state.status = "Read-only Settings capture ready"
        startup_state.ready = True
        _safe_console_print("[startup] Authorized real-data capture - startup writes suppressed")
        _app_boot_event("startup_real_data_capture_ready")
        return
    install_asyncio_exception_handler()
    start_performance_monitor()
    # Attach persistent file logging (daily JSONL to the Row-Bot data dir).
    from row_bot.logging_config import setup_file_logging
    with _startup_phase("file_logging"):
        setup_file_logging()

    # The chat and memory databases are set up on first use, not at import: here, before recovery and the
    # first request read them (a failure is logged, as it was at import).
    with _startup_phase("data_stores"):
        from row_bot.application.data_stores import open_data_stores
        await asyncio.to_thread(open_data_stores)

    from row_bot.application.lifecycle import application_lifecycle
    with _startup_phase("client_platform_recovery"):
        await application_lifecycle.startup()

    if docs_capture_disable_autostart():
        startup_state.status = "Docs capture ready"
        startup_state.ready = True
        _safe_console_print("[startup] Docs capture enabled - background autostart skipped")
        _app_boot_event("startup_docs_capture_ready")
        return

    try:
        from row_bot.startup_diagnostics import preflight_required_runtime_packages
        with _startup_phase("required_runtime_diagnostics"):
            preflight_required_runtime_packages(logger)
    except Exception:
        logger.debug("Required runtime diagnostics failed", exc_info=True)

    # One-shot: clear project_id on thread_meta rows whose designer
    # project JSON is missing. Prevents the "All Conversations" view
    # from showing threads that claim to belong to a deleted project.
    try:
        from row_bot.threads import sweep_orphan_project_ids
        with _startup_phase("orphan_project_sweep"):
            sweep_orphan_project_ids()
    except Exception:
        logger.exception("Orphan project_id sweep failed")

    # One-shot: temp and splash files Row-Bot left in the data folder, by
    # exact name pattern only; this launch's splash stays (B126).
    try:
        from row_bot.data_paths import get_row_bot_data_dir
        from row_bot.thread_cleanup import sweep_data_dir_leftovers
        with _startup_phase("data_dir_leftovers"):
            sweep_data_dir_leftovers(get_row_bot_data_dir(), keep_launch=_LAUNCH_SESSION_ID)
    except Exception:
        logger.exception("Data folder leftover sweep failed")

    # Unsent text of incognito chats that Row-Bot 5.3 to 5.5 saved waits 30 days for a window to take it.
    try:
        from row_bot.thread_cleanup import hold_incognito_drafts
        with _startup_phase("incognito_drafts"):
            hold_incognito_drafts()
    except Exception:
        logger.exception("Unsent text of incognito chats could not be checked")

    # Deletes still offering Undo when the app stopped are finished (B343).
    try:
        from row_bot.thread_cleanup import resume_held_deletions
        with _startup_phase("held_conversation_deletes"):
            resume_held_deletions()
    except Exception:
        logger.exception("Held conversation deletes could not be resumed")

    # A chat's deleted files still offering Undo keep their time; a move or a delete cut short is finished.
    try:
        from row_bot.chat_file_delete import resume as resume_file_deletes
        with _startup_phase("held_file_deletes"):
            await asyncio.to_thread(resume_file_deletes)
    except Exception:
        logger.exception("Deleted files kept for Undo could not be checked")

    # Recordings a crash cut short are marked; what they recorded is kept (F2, 5.6).
    try:
        from row_bot.recordings import sweep_leftovers
        with _startup_phase("recording_leftovers"):
            await asyncio.to_thread(sweep_leftovers)
    except Exception:
        logger.exception("Recording leftover check failed")

    # Video edits a crash cut short are marked, and their working files removed (F3).
    try:
        from row_bot.video_edits import sweep_leftovers as sweep_video_edits
        with _startup_phase("video_edit_leftovers"):
            await asyncio.to_thread(sweep_video_edits)
    except Exception:
        logger.exception("Video edit leftover check failed")

    # A Prepare sandbox a crash cut short is marked, and its install container removed (F18).
    try:
        from row_bot.developer.sandbox_prepare import sweep_leftovers as sweep_sandbox_jobs
        with _startup_phase("sandbox_job_leftovers"):
            await asyncio.to_thread(sweep_sandbox_jobs)
    except Exception:
        logger.exception("Sandbox job leftover check failed")

    # Files sent to the devices whose time ran out, and anything a send cut short, are removed (F7).
    try:
        from row_bot.file_deliveries import sweep as sweep_deliveries
        with _startup_phase("delivery_leftovers"):
            await asyncio.to_thread(sweep_deliveries)
    except Exception:
        logger.exception("Delivery clean-up failed")

    # Background processes a crash left running are stopped, and reported once (F1).
    try:
        from row_bot.background_processes import report_leftovers
        with _startup_phase("background_process_leftovers"):
            leftover_notice = await asyncio.to_thread(report_leftovers)
        if leftover_notice:
            _startup_warning(leftover_notice, source="processes")
    except Exception:
        logger.exception("Background process leftover check failed")

    # A server with a memory limit (a container, H12): a restart for lack of memory is noticed (U8), use is
    # watched, and Row-Bot's browser closes when unused (H4). The desktop has no limit: nothing runs there.
    try:
        from row_bot import server_memory

        def _close_idle_browser() -> None:
            from row_bot import startup_imports

            startup_imports.warm()  # Its first tick may come while start-up still imports the tools (RM4).
            from row_bot.tools.browser_tool import get_session_manager as _get_bs_mgr

            _get_bs_mgr().close_when_idle()

        with _startup_phase("server_memory"):
            _memory_limit = await asyncio.to_thread(server_memory.started, tick=_close_idle_browser)
        if _memory_limit:
            _safe_console_print(f"[startup] Memory limit {server_memory.size_words(_memory_limit)}")
    except Exception:
        logger.exception("Server memory check failed")

    logger.info("%s startup initiated", APP_DISPLAY_NAME)
    try:
        from row_bot.data_paths import describe_data_paths
        logger.info("%s data paths: %s", APP_DISPLAY_NAME, describe_data_paths())
    except Exception:
        logger.debug("Could not describe %s data paths", APP_DISPLAY_NAME, exc_info=True)

    def _set(msg: str):
        startup_state.status = msg
        _app_boot_event("startup_phase", status=msg)
        _safe_console_print(f"[startup] {msg}")

    _set("🔑 Applying API keys…")
    with _startup_phase("apply_keys"):
        await asyncio.to_thread(apply_keys)

    # Profiles that finished setup while presets applied keep the models they
    # were running on, written once as their own choices (decision 9).
    try:
        from row_bot.application.model_choice_migration import migrate_legacy_presets
        with _startup_phase("legacy_model_choices"):
            await asyncio.to_thread(migrate_legacy_presets)
    except Exception:
        logger.warning("Could not keep the models this profile was using", exc_info=True)

    # Once (5.3.3): pinned, starred and hidden models fold into one list of stars.
    try:
        from row_bot.providers.model_visibility import migrate_to_stars
        with _startup_phase("starred_models"):
            await asyncio.to_thread(migrate_to_stars)
    except Exception:
        logger.warning("Could not fold the model lists into stars; the old files are kept", exc_info=True)

    # Once (5.3.4): new installs start with Buddy Tile; a profile set up before keeps its Glyph.
    try:
        from row_bot.buddy.config import keep_earlier_default_pack
        with _startup_phase("buddy_default_pack"):
            await asyncio.to_thread(keep_earlier_default_pack)
    except Exception:
        logger.warning("Could not keep this profile's Buddy", exc_info=True)

    # Once: Claude now runs the person's own Claude Code; the old Claude sign-in's stored tokens go (N1).
    try:
        from row_bot.providers.claude_subscription import retire_old_claude_sign_in
        with _startup_phase("claude_sign_in_retirement"):
            await asyncio.to_thread(retire_old_claude_sign_in)
    except Exception:
        logger.warning("Could not retire the old Claude sign-in", exc_info=True)

    # Once: an off saved while off was the Developer tool's default (B259).
    try:
        from row_bot.application.developer_tool_upgrade import turn_on_developer_tools_once
        with _startup_phase("developer_tool_default"):
            await asyncio.to_thread(turn_on_developer_tools_once)
    except Exception:
        logger.warning("Could not apply the Developer tool's new default", exc_info=True)

    # The built-in models' endpoint says which of them read images, so the composer knows before the
    # model's server first starts.
    try:
        from row_bot.local_runtime import server as local_server
        with _startup_phase("local_runtime_endpoint"):
            await asyncio.to_thread(local_server.save_endpoint)
    except Exception:
        logger.warning("Could not list the models on this computer", exc_info=True)

    # A step that fails here is logged and start-up carries on, as for the steps around it (G32).
    try:
        await _load_cached_model_catalog(_set)
    except Exception:
        logger.warning("The saved model couldn't be loaded at start-up; it loads on first use", exc_info=True)

    # The knowledge graph, the MCP runtime and the tools import once, here, before the workers below that use
    # them start (the approval monitor, the prewarms, the connection checks): first imports from several
    # threads at once broke on a slow disk (RM4). Off the event loop, so the first screen keeps loading.
    _set("🧰 Loading tools…")
    from row_bot import startup_imports
    with _startup_phase("shared_imports"):
        await asyncio.to_thread(startup_imports.warm)

    _set("🔄 Scheduling memory extraction…")
    with _startup_phase("memory_extraction_scheduler"):
        await asyncio.to_thread(start_periodic_extraction)
        await asyncio.to_thread(schedule_idle_extraction)

    _set("Recovering document ingestion…")
    await _open_document_queue()

    _set("🌙 Starting dream cycle daemon…")
    with _startup_phase("dream_cycle_daemon"):
        await asyncio.to_thread(start_dream_loop)
    # Memories saved while the search model couldn't take them are added to search by themselves.
    from row_bot import memory_index_retry

    memory_index_retry.start()

    # Learning: its store exists while it is on (on by default, O195); an unfinished past-chat import carries
    # on. Off: one check, nothing else.
    from row_bot import learning as _learning

    if _learning.is_enabled():
        await asyncio.to_thread(_learning.ensure_store)
        await asyncio.to_thread(_learning.start_past_chat_import)
        # Training left running when Row-Bot closed pauses at its newest checkpoint; the
        # quiet-hours runner starts (L2a).
        await asyncio.to_thread(_learning.start_runner)
    # Once per store, in the background: blobs no Learning record references any more go (P2).
    _learning.start_blob_sweep()

    _set("⬆ Starting auto-update scheduler…")
    try:
        from row_bot.updater import start_update_scheduler
        with _startup_phase("update_scheduler"):
            await asyncio.to_thread(start_update_scheduler)
    except Exception as exc:
        logger.warning("Updater scheduler failed to start (non-fatal): %s", exc)

    # Install stats (N6): its own thread, after a start-up delay; dormant without a collector.
    try:
        from row_bot import install_count
        install_count.start()
    except Exception as exc:
        logger.warning("Install stats didn't start (non-fatal): %s", exc)

    _set("⚡ Loading workflows…")
    try:
        with _startup_phase("workflow_scheduler"):
            await asyncio.to_thread(ensure_task_schema)
            await asyncio.to_thread(lambda: (seed_default_tasks(), start_task_scheduler()))
    except Exception as exc:
        logger.warning("Workflow startup skipped after task DB repair failure: %s", exc)
        _startup_warning(
            "Workflow data is temporarily unavailable. "
            "Run launcher.py --reset-tasks-db if it does not recover after restart.",
            source="workflow",
        )

    # Apps & Skills: build the local Registry mirror when it is missing or a release
    # shipped a newer snapshot (local work; searching never builds it), and schedule
    # catalog updates only if the user turned that on.
    try:
        from row_bot.integrations import catalogs
        _schedule_background_task(asyncio.to_thread(catalogs.start), name="integration-catalogs")
    except Exception as exc:
        logger.warning("Catalog start-up skipped (non-fatal): %s", exc)

    _set("Recovering Agent runs...")
    try:
        from row_bot.agent_runs import recover_stale_agent_runs

        with _startup_phase("agent_run_recovery"):
            recovery = await asyncio.to_thread(recover_stale_agent_runs)
        if any(int(value or 0) for value in recovery.values()):
            logger.info("Agent Run startup recovery: %s", recovery)
    except Exception as exc:
        logger.warning("Agent Run startup recovery skipped (non-fatal): %s", exc)

    # Model lists: read again 45 s after start-up and every 6 h when older than 6 h, only
    # while a cloud provider is connected (I23); the jobs themselves make no call here.
    try:
        from row_bot.providers.model_catalog_cache import schedule_model_catalog_refresh_jobs
        with _startup_phase("model_catalog_refresh_scheduler"):
            await asyncio.to_thread(schedule_model_catalog_refresh_jobs)
    except Exception as exc:
        logger.warning("Model catalog refresh scheduler failed to start (non-fatal): %s", exc)

    # ── Load Plugins ────────────────────────────────────────────────────────
    # The folders that package runs of a crashed Row-Bot left go before any package runs again.
    try:
        from row_bot.plugins import worker_runs
        left = await asyncio.to_thread(worker_runs.set_aside)
        if left:
            _schedule_background_task(asyncio.to_thread(worker_runs.delete, left), name="row-bot-package-run-folders")
    except Exception as exc:
        logger.warning("Folders of earlier package runs were not cleared (%s)", type(exc).__name__)
    _set("🔌 Loading plugins…")
    try:
        from row_bot.plugins.loader import refresh_plugin_runtime
        with _startup_phase("plugin_runtime_refresh"):
            results = await asyncio.to_thread(
                refresh_plugin_runtime,
                "startup",
                discover_mcp=False,
                clear_agent=False,
            )
        loaded = sum(1 for r in results if r.success and not getattr(r, "stale", False))
        failed = sum(1 for r in results if not r.success)
        stale = sum(1 for r in results if getattr(r, "stale", False))
        if loaded or failed or stale:
            _safe_console_print(
                f"[startup] 🔌 Plugins: {loaded} loaded, {failed} failed, {stale} stale"
            )
        for r in results:
            if not r.success and r.error:
                # Why is in the log (the loader wrote it) and, in words, on its page in Apps.
                _startup_warning(f"{r.plugin_id} didn't load. Open it in Apps to see what it needs.", source="plugins")
            elif getattr(r, "stale", False):
                _startup_warning(
                    f"The legacy plugin '{r.plugin_id}' moved to stale plugins.", source="plugins"
                )
    except Exception as exc:
        logger.warning("Plugin loading failed (non-fatal): %s", exc)

    _set("🔌 Starting MCP servers…")
    # Keys that 5.0.0 kept in a server's headers or variables move into the system keychain before any
    # server starts; each keeps its plaintext until its keychain copy reads back the same.
    try:
        from row_bot.mcp_client.secret_migration import migrate as migrate_app_keys
        with _startup_phase("mcp_secret_migration"):
            moved = await asyncio.to_thread(migrate_app_keys)
        if moved["migrated"]:
            _safe_console_print(f"[startup] 🔐 Moved the keys of {moved['migrated']} app(s) into the system keychain")
        if moved["kept"]:
            logger.warning("%s app(s) keep their keys in their settings until the system keychain can keep them",
                           moved["kept"])
    except Exception as exc:
        logger.warning("App key migration skipped; keys stay in their settings (%s)", type(exc).__name__)
    # A run that crashed may have left local app programs running: stop only the ones it recorded as its
    # own (pid and creation time), before any new one starts.
    try:
        from row_bot.mcp_client.runtime import cleanup_app_processes
        with _startup_phase("owned_app_process_cleanup"):
            await asyncio.to_thread(cleanup_app_processes)
    except Exception as exc:
        logger.warning("Owned app process cleanup skipped (non-fatal): %s", exc)
    # Learning's model server (O75) a crashed run left running: stopped only when its record exists,
    # so Learning itself isn't imported.
    try:
        from row_bot import owned_processes
        _server_ledger = owned_processes.ledger_path("learning-model-server.json")
        if _server_ledger.is_file():
            await asyncio.to_thread(owned_processes.cleanup, _server_ledger, tree=True)
    except Exception as exc:
        logger.warning("Learning model server cleanup skipped (non-fatal): %s", exc)
    # Run on this computer's model server (E1) a crashed run left running: only when its record exists.
    try:
        from row_bot import owned_processes
        _local_ledger = owned_processes.ledger_path("local-runtime-server.json")
        if _local_ledger.is_file():
            await asyncio.to_thread(owned_processes.cleanup, _local_ledger, tree=True)
    except Exception as exc:
        logger.warning("Local model server cleanup skipped (non-fatal): %s", exc)
    try:
        from row_bot.mcp_client.runtime import discover_enabled_servers
        with _startup_phase("mcp_discovery"):
            await asyncio.to_thread(discover_enabled_servers)
    except Exception as exc:
        logger.warning("MCP startup skipped (non-fatal): %s", exc)

    # Prepare channels via registry. Actual live channel handshakes run after
    # core UI readiness so slow providers do not block the local app shell.
    _set("📡 Preparing channels…")
    # Ensure channel modules are imported so they self-register: off the event loop, under start-up's
    # import lock (RM4).
    with _startup_phase("channel_module_import"):
        channel_warnings = await asyncio.to_thread(_load_channel_modules)
    from row_bot import sandbox_outbox

    sandbox_outbox.register_channels()  # A sandbox's made-up delivery targets (X5); elsewhere nothing.
    _schedule_background_task(_prewarm_apps_background(), name="row-bot-apps-prewarm")
    for channel_warning in channel_warnings:
        _startup_warning(channel_warning, source="channels")
    try:
        from row_bot.channels.auth_store import migrate_legacy_channel_secrets
        with _startup_phase("channel_secret_migration"):
            migrated = await asyncio.to_thread(
                migrate_legacy_channel_secrets,
                _ch_registry.all_channels(),
            )
        if migrated.get("migrated"):
            _safe_console_print(
                f"[startup] 🔐 Migrated {migrated['migrated']} channel credential(s) "
                "to channel keyring"
            )
        if migrated.get("failed"):
            logger.warning(
                "Channel credential migration skipped %s field(s); legacy fallback remains active",
                migrated["failed"],
            )
    except Exception as exc:
        logger.warning(
            "Channel credential migration skipped; legacy fallback remains active: %s",
            exc,
        )
    # Google and X sign-ins that earlier versions kept in files move into the system keychain; each file
    # goes only once its copy reads back the same.
    try:
        from row_bot import account_tokens
        with _startup_phase("account_token_migration"):
            moved = await asyncio.to_thread(account_tokens.migrate)
        if moved["migrated"]:
            _safe_console_print(f"[startup] 🔐 Moved {moved['migrated']} account sign-in(s) into the system keychain")
        if moved["kept"]:
            logger.warning("%s account sign-in(s) stay in their old files until the system keychain can keep them",
                           moved["kept"])
    except Exception as exc:
        logger.warning("Account sign-in migration skipped; old files stay in use: %s", exc)
    auto_start_channels = []
    # A restart asked for in a chat (row_bot_update_setting's restart_channel) runs on this loop, as a start does.
    _ch_registry.remember_loop(asyncio.get_running_loop())
    with _startup_phase("channel_auto_start_plan"):
        for _ch in _ch_registry.all_channels():
            auto_start = bool(_ch_config.get(_ch.name, "auto_start", False))
            logger.info(
                "startup.channel.auto_start_config channel=%s enabled=%s",
                _ch.name,
                auto_start,
            )
            if auto_start:
                auto_start_channels.append(_ch)

    # An earlier run that crashed or was stopped by force may have left its
    # ngrok agent (and public address) running. Stop only agents Row-Bot
    # recorded as its own, before the tunnel or a channel could open a new
    # one. (After the read-only capture modes have returned.)
    try:
        from row_bot.tunnel import cleanup_owned_agents
        with _startup_phase("owned_tunnel_cleanup"):
            await asyncio.to_thread(cleanup_owned_agents)
    except Exception as exc:
        logger.warning("Owned tunnel cleanup skipped (non-fatal): %s", exc)

    # Auto-start tunnel if it was enabled before restart
    _main_app_tunnel = _ch_config.get("tunnel", "tunnel_main_app", False)
    if isinstance(_main_app_tunnel, list) and _main_app_tunnel:
        _main_app_tunnel = _main_app_tunnel[0] is True
        _ch_config.set("tunnel", "tunnel_main_app", _main_app_tunnel)
    if _main_app_tunnel is True:
        _set("🌐 Starting remote access tunnel…")
        try:
            from row_bot.tunnel import tunnel_manager
            with _startup_phase("main_app_tunnel_autostart"):
                if tunnel_manager.is_available():
                    await asyncio.to_thread(tunnel_manager.start_tunnel, _APP_PORT, label="main_app")
                    _safe_console_print(f"[startup] ✅ Main-app tunnel auto-started on port {_APP_PORT}")
                else:
                    _status_code, status_detail = tunnel_manager.status()
                    logger.warning("Tunnel auto-start skipped: %s", status_detail)
                    _startup_warning(f"The public tunnel didn't start: {status_detail}", source="tunnel")
        except Exception as exc:
            from row_bot.tunnel import describe_tunnel_error
            _startup_warning(f"The public tunnel didn't start. {describe_tunnel_error(exc)}", source="tunnel")

    # ── Proactive OAuth token health check ───────────────────────────
    from row_bot.application.client_diagnosis import connection_checks_enabled
    if await asyncio.to_thread(connection_checks_enabled):
        with _startup_phase("oauth_token_health_check"):
            await asyncio.to_thread(_check_oauth_tokens, True)
        with _startup_phase("github_account_health_check"):
            await asyncio.to_thread(_check_github_account_health, True)

    # Schedule periodic re-check every 6 hours
    try:
        from row_bot.tasks import _get_scheduler
        with _startup_phase("oauth_periodic_scheduler"):
            _sched = _get_scheduler()
            _sched.add_job(
                _periodic_oauth_check,
                trigger="interval",
                hours=6,
                id="oauth_token_health",
                replace_existing=True,
                coalesce=True,
                max_instances=1,
            )
        _safe_console_print("[startup] ⏱️ OAuth periodic check scheduled (every 6 h)")
    except Exception as exc:
        logger.warning("Could not schedule periodic OAuth check: %s", exc)

    try:
        from datetime import datetime, timedelta
        from row_bot.tasks import _get_scheduler
        from row_bot.thread_cleanup import run_idle_maintenance

        def _run_checkpoint_cleanup() -> None:
            try:
                from row_bot.memory_extraction import is_app_idle
                if not is_app_idle():
                    logger.info("Checkpoint cleanup deferred; app is active")
                    return
                # Includes cleanup_old_checkpoints, safe orphan repair, and
                # thresholded SQLite reclamation in one serialized idle pass.
                run_idle_maintenance()
            except Exception:
                logger.debug("Checkpoint cleanup failed", exc_info=True)

        with _startup_phase("checkpoint_cleanup_scheduler"):
            _sched = _get_scheduler()
            _sched.add_job(
                _run_checkpoint_cleanup,
                trigger="interval",
                hours=6,
                id="checkpoint_cleanup",
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                next_run_time=datetime.now() + timedelta(minutes=10),
            )
            # Old checkpoints also go hourly while the app is busy: workflows that run all day
            # would otherwise keep the idle pass waiting while threads.db grows (I32).
            from row_bot.thread_cleanup import prune_checkpoints_while_busy

            _sched.add_job(
                prune_checkpoints_while_busy,
                trigger="interval",
                hours=1,
                id="checkpoint_prune",
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                next_run_time=datetime.now() + timedelta(minutes=20),
            )
            from row_bot.thread_cleanup import hold_incognito_drafts

            _sched.add_job(
                hold_incognito_drafts,
                trigger="interval",
                hours=24,
                id="incognito_drafts",
                replace_existing=True,
                coalesce=True,
                max_instances=1,
            )
        _safe_console_print("[startup] 🧹 Checkpoint cleanup scheduled (idle, every 6 h; pruning hourly)")
    except Exception as exc:
        logger.warning("Could not schedule checkpoint cleanup: %s", exc)

    # PTY bridge is started lazily when the user first opens the
    # terminal panel (ui/terminal_widget._wire_pty).  This ensures the
    # initial shell prompt flows through the registered xterm.js
    # callback instead of being consumed before the UI connects.
    _safe_console_print("[startup] 💻 Terminal bridge deferred to first panel open")

    # ── Idle browser-tab eviction ────────────────────────────────────
    try:
        from row_bot.tasks import _get_scheduler
        def _evict_idle_browser_tabs() -> None:
            try:
                from row_bot.browser.service import IDLE_CLOSE_SECONDS
                from row_bot.tools.browser_tool import get_session_manager as _get_bs_mgr

                closed = _get_bs_mgr().evict_idle(ttl_seconds=IDLE_CLOSE_SECONDS)
                if closed:
                    logger.info("browser: evicted %d idle tab(s)", closed)
            except Exception:
                logger.debug("browser idle eviction failed", exc_info=True)

        with _startup_phase("browser_idle_eviction_scheduler"):
            _sched = _get_scheduler()
            _sched.add_job(
                _evict_idle_browser_tabs,
                trigger="interval",
                minutes=5,
                id="browser_idle_eviction",
                replace_existing=True,
                coalesce=True,
                max_instances=1,
            )
        _safe_console_print("[startup] ⏱️ Browser idle-tab eviction scheduled (every 5 min, 10 min TTL)")
    except Exception as exc:
        logger.warning("Could not schedule browser idle eviction: %s", exc)

    # What the person removed is kept 30 days for Undo, then deleted, as its dialog says (5.6 F2).
    try:
        from row_bot import kept_copies
        from row_bot.tasks import _get_scheduler
        with _startup_phase("kept_copies_sweep_scheduler"):
            kept_copies.schedule(_get_scheduler())
            kept_copies.schedule_vault_work(_get_scheduler())
    except Exception as exc:
        logger.warning("Could not schedule the clean-up of kept copies: %s", exc)

    # Monitor's checks run by themselves and are kept (B252): local ones
    # every 15 minutes, connection ones hourly while their switch is on.
    try:
        from row_bot.application.client_diagnosis import schedule_health_checks
        from row_bot.tasks import _get_scheduler
        with _startup_phase("system_health_scheduler"):
            schedule_health_checks(_get_scheduler())
            _ch_registry.schedule_state_checks(_get_scheduler())
    except Exception as exc:
        logger.warning("Could not schedule Monitor's checks: %s", exc)
    try:
        from row_bot import sandboxes
        with _startup_phase("sandbox_left_overs"):
            sandboxes.end_left_overs()
            await asyncio.to_thread(sandboxes.finish_deletes)
    except Exception as exc:
        logger.warning("Could not check for sandboxes left running: %s", exc)
    try:
        from row_bot import waits
        from row_bot.tasks import _get_scheduler
        with _startup_phase("waits_scheduler"):
            waits.schedule(_get_scheduler())
    except Exception as exc:
        logger.warning("Could not schedule waits: %s", exc)
    try:
        from row_bot.proactive import engine as proactive_engine
        from row_bot.tasks import _get_scheduler
        with _startup_phase("proactive_scheduler"):
            proactive_engine.schedule(_get_scheduler())
    except Exception as exc:
        logger.warning("Could not schedule Proactive Row-Bot: %s", exc)
    try:
        from row_bot.providers import claude_update
        from row_bot.tasks import _get_scheduler
        with _startup_phase("claude_code_update_scheduler"):
            claude_update.schedule(_get_scheduler())
    except Exception as exc:
        logger.warning("Could not schedule Claude Code's daily update: %s", exc)

    _set("✅ Ready")
    startup_state.ready = True
    _schedule_background_task(
        _repair_orchestration_recovery_batch(),
        name="row-bot-orchestration-recovery",
    )
    _schedule_background_task(
        _continue_goals_after_restart(),
        name="row-bot-goal-continuation",
    )
    _schedule_background_task(
        _continue_after_computer_use_setup(),
        name="row-bot-computer-use-continuation",
    )
    _schedule_agent_graph_prewarm()
    _schedule_local_embedding_prewarm()
    _schedule_background_task(_prewarm_voice_background(), name="row-bot-voice-prewarm")
    _schedule_auto_start_channels(auto_start_channels)
    try:
        from row_bot.application.left_sign_ins import clear_replaced_in_background
        clear_replaced_in_background()
    except Exception as exc:
        logger.warning("Replaced app sign-ins were not checked (%s)", type(exc).__name__)
    # What an app install cut short left on disk goes, in the background, once Row-Bot has been up a minute.
    try:
        from row_bot.mcp_client import package_leftovers
        package_leftovers.start()
    except Exception as exc:
        logger.warning("Could not schedule the clean-up of unfinished app installs: %s", exc)
    _app_boot_event("startup_sequence_complete")
    logger.info("%s startup complete", APP_DISPLAY_NAME)
    # Full garbage collections stop every thread while they walk the heap: start-up's objects leave it (P2).
    freeze_start_up_heap()


# ── Webhook API Route ────────────────────────────────────────────────────────


def _launcher_request_authorized(request: Request) -> bool:
    """Validate the ephemeral secret shared only with the owning launcher."""
    expected = launch_secret()
    authorization = str(request.headers.get("authorization") or "")
    return bool(
        len(expected) >= 32
        and hmac.compare_digest(authorization, f"Bearer {expected}")
    )


async def _launcher_ping_handler(request: Request) -> JSONResponse:  # noqa: ARG001
    """Identify this process to the desktop launcher."""
    if not _launcher_request_authorized(request):
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    global _FIRST_LAUNCHER_PING_LOGGED
    if not _FIRST_LAUNCHER_PING_LOGGED:
        _FIRST_LAUNCHER_PING_LOGGED = True
        _app_boot_event("first_launcher_ping", port=_APP_PORT)
    return JSONResponse({"app": APP_PING_ID, "version": _app_version, "port": _APP_PORT})


async def _startup_state_handler(request: Request) -> JSONResponse:  # noqa: ARG001
    """Expose startup state for the browser-side splash handoff."""
    if not _launcher_request_authorized(request):
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    return JSONResponse({
        "ready": bool(startup_state.ready),
        "status": str(startup_state.status or ""),
        "warnings": len(startup_state.warnings),
    })


async def _app_view_handler(request: Request) -> Response:
    """An app's view (MCP Apps), served once to the sandboxed frame its render created, under its own CSP."""
    from row_bot.integrations import views
    try:
        html, headers = views.frame(str(request.path_params.get("render_id") or ""))
    except views.ViewError:
        return Response("Not found", status_code=404, media_type="text/plain", headers={"Cache-Control": "no-store"})
    return Response(html, media_type="text/html; charset=utf-8", headers=headers)


async def _page_frame_handler(request: Request) -> Response:
    """A page (N5), served once to the sandboxed frame it was made for, under its own CSP (sandboxed again)."""
    from row_bot import pages
    try:
        html, headers = pages.frame(str(request.path_params.get("token") or ""))
    except pages.PageError:
        return Response("Not found", status_code=404, media_type="text/plain", headers={"Cache-Control": "no-store"})
    return Response(html, media_type="text/html; charset=utf-8", headers=headers)


async def _health_handler(request: Request) -> JSONResponse:  # noqa: ARG001
    """Expose process liveness without provider, route, or user details."""
    return JSONResponse(
        {"ok": True, "status": "alive"},
        headers={"Cache-Control": "no-store"},
    )


async def _ready_handler(request: Request) -> JSONResponse:  # noqa: ARG001
    """Expose only whether application startup reached its ready state."""
    ready = bool(startup_state.ready)
    return JSONResponse(
        {"ok": ready, "status": "ready" if ready else "starting"},
        status_code=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )


async def _webhook_handler(request: Request) -> JSONResponse:
    """Handle POST /api/webhook/{task_id} for webhook-triggered tasks."""
    task_id = request.path_params.get("task_id", "")
    from row_bot.tasks import webhook_request_secret
    # The secret travels in a header; older addresses carry ?secret= (B132).
    secret = webhook_request_secret(request.headers, request.query_params)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    from row_bot.tasks import handle_webhook
    result = handle_webhook(task_id, secret=secret, payload=payload)
    status_code = 200 if result.get("status") == "ok" else 400
    return JSONResponse(result, status_code=status_code)


async def _root_handler(request: Request) -> RedirectResponse:
    """The React client is the only UI; old bookmarks and deep links land on Home."""
    query = request.url.query
    return RedirectResponse(
        f"/app-v2/?{query}" if query else "/app-v2/",
        status_code=307,
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
    )


async def _favicon_handler(request: Request) -> FileResponse:  # noqa: ARG001
    return FileResponse(static_dir() / "favicon.ico")


_shutdown_cleanup_started = False


async def _cleanup_runtime(reason: str = "shutdown") -> bool:
    """Stop long-lived helpers before the process exits."""
    global _shutdown_cleanup_started
    if _shutdown_cleanup_started:
        return False
    _shutdown_cleanup_started = True
    # Stopping on purpose, so this run didn't run out of memory (H12).
    from row_bot import server_memory
    server_memory.stopped()

    cleanup_started = time.perf_counter()
    # Tunnels are public exposure: they close on every exit, including one
    # where running work has not stopped yet (B104).
    from row_bot.tunnel import close_tunnels_on_exit
    await asyncio.to_thread(close_tunnels_on_exit, reason)
    # Preparing an update runs pip, compileall and self-tests: stop them with
    # the app so nothing keeps writing into the staging folder.
    _updater = sys.modules.get("row_bot.updater")
    if _updater is not None:
        try:
            await asyncio.to_thread(_updater.shutdown_background_update, 15.0)
        except Exception:
            logger.debug("Stopping the background updater failed", exc_info=True)
    _install_count = sys.modules.get("row_bot.install_count")
    if _install_count is not None:
        _install_count.stop()
    _memory_retry = sys.modules.get("row_bot.memory_index_retry")
    if _memory_retry is not None:
        await asyncio.to_thread(_memory_retry.stop, 5.0)
    from row_bot.application.lifecycle import application_lifecycle
    runtime_shutdown = await application_lifecycle.shutdown()
    # A Claude Code waiting for a chat's next step (an approval, say) would outlive Row-Bot and keep an update
    # from replacing the app's files. The launcher's quit ends in os._exit, so its atexit never runs.
    _claude_plan = sys.modules.get("row_bot.providers.transports.claude_plan_cli")
    if _claude_plan is not None:
        try:
            await asyncio.to_thread(_claude_plan.stop_waiting_runs)
        except Exception:
            logger.debug("Stopping waiting Claude Code runs failed", exc_info=True)
    if runtime_shutdown["status"] != "quiesced":
        logger.warning("Execution cancellation is pending; owned tool resources remain available")
        _shutdown_cleanup_started = False
        return False
    stop_performance_monitor()
    # Kokoro's process, only if it ran (``tts_worker``).
    _tts = sys.modules.get("row_bot.tts")
    if _tts is not None:
        try:
            await asyncio.to_thread(_tts.stop_worker)
        except Exception:
            logger.debug("Stopping Kokoro's process failed", exc_info=True)
    # Run on this computer's model server (E1), only if it ran: it ends with the models it loaded.
    _local_server = sys.modules.get("row_bot.local_runtime.server")
    if _local_server is not None:
        try:
            await asyncio.to_thread(_local_server.shutdown, 5.0)
        except Exception:
            logger.debug("Stopping the local model server failed", exc_info=True)
    # Learning (preview), only if it ran: the past-chat import stops, training stops with its
    # whole process tree (it continues from its newest checkpoint next time), the model server
    # stops with the models it loaded, a download stops
    # (it shows as paused next time), and capture writes what it holds (a few seconds at most)
    # and stops.
    for _learning_name, _learning_stop in (("row_bot.learning.past_chats", "stop_background"),
                                           ("row_bot.learning.runner", "shutdown"),
                                           ("row_bot.learning.training.llama_server", "shutdown"),
                                           ("row_bot.learning.training.downloads", "shutdown"),
                                           ("row_bot.learning.capture", "shutdown")):
        _learning_module = sys.modules.get(_learning_name)
        if _learning_module is not None:
            try:
                await asyncio.to_thread(getattr(_learning_module, _learning_stop), 5.0)
            except Exception:
                logger.debug("Stopping Learning's %s failed", _learning_name, exc_info=True)
    mark_shutdown(reason)
    _safe_console_print(f"[shutdown] Cleaning up sessions ({reason})...")
    try:
        # Stop channels so webhook/socket clients can close cleanly.
        for _ch in _ch_registry.all_channels():
            try:
                if _ch.is_running():
                    await asyncio.wait_for(_ch.stop(), timeout=10)
                    _safe_console_print(f"[shutdown] {_ch.display_name} channel stopped")
            except asyncio.TimeoutError:
                _safe_console_print(f"[shutdown] {_ch.display_name} channel cleanup timed out")
            except Exception as exc:
                _safe_console_print(f"[shutdown] {_ch.display_name} channel cleanup error: {exc}")
    except Exception as exc:
        _safe_console_print(f"[shutdown] Channel registry cleanup error: {exc}")
    try:
        # Recordings stop first, so their videos are saved before the browser and Cua go (F2).
        from row_bot.recordings import stop_all as _stop_recordings
        _recorded = await asyncio.to_thread(_stop_recordings, by="quit", timeout=15.0)
        if _recorded:
            _safe_console_print(f"[shutdown] Stopped {_recorded} recording(s)")
    except Exception as exc:
        _safe_console_print(f"[shutdown] Recording cleanup error: {exc}")
    try:
        # Videos still being voiced say no more lines; the one being said is kept when it ends in time (5.6).
        _projects = sys.modules.get("row_bot.video_projects")
        if _projects is not None:
            await asyncio.to_thread(_projects.stop_all)
    except Exception as exc:
        _safe_console_print(f"[shutdown] Video project cleanup error: {exc}")
    try:
        # Video edits stop before the background processes they run in (F3); nothing half-made is kept.
        from row_bot.video_edits import stop_all as _stop_video_edits
        _edits = await asyncio.to_thread(_stop_video_edits, by="quit", timeout=10.0)
        if _edits:
            _safe_console_print(f"[shutdown] Stopped {_edits} video edit(s)")
    except Exception as exc:
        _safe_console_print(f"[shutdown] Video edit cleanup error: {exc}")
    try:
        # Sandboxes (5.3.1 B4): each second Row-Bot this one started stops with it.
        from row_bot.sandboxes import stop_all as _stop_sandboxes
        _boxes = await asyncio.to_thread(_stop_sandboxes)
        if _boxes:
            _safe_console_print(f"[shutdown] Stopped {_boxes} sandbox(es)")
    except Exception as exc:
        _safe_console_print(f"[shutdown] Sandbox cleanup error: {exc}")
    try:
        # Prepare sandbox stops with its network off: its install container is removed (F18).
        from row_bot.developer.sandbox_prepare import stop_all as _stop_sandbox_jobs
        _jobs = await asyncio.to_thread(_stop_sandbox_jobs, timeout=15.0)
        if _jobs:
            _safe_console_print(f"[shutdown] Stopped {_jobs} sandbox job(s)")
    except Exception as exc:
        _safe_console_print(f"[shutdown] Sandbox job cleanup error: {exc}")
    try:
        from row_bot.tools.browser_tool import get_session_manager as _get_bsm
        _get_bsm().kill_all()
        _safe_console_print("[shutdown] Browser session closed")
    except Exception as exc:
        _safe_console_print(f"[shutdown] Browser cleanup error: {exc}")
    try:
        from row_bot.tools.shell_tool import get_session_manager as _get_ssm
        _get_ssm().kill_all()
        _safe_console_print("[shutdown] Shell sessions closed")
    except Exception as exc:
        _safe_console_print(f"[shutdown] Shell cleanup error: {exc}")
    try:
        # Background processes stop with Row-Bot, each with everything it started (F1).
        from row_bot.background_processes import stop_all as _stop_background_processes
        _stopped = await asyncio.to_thread(_stop_background_processes, by="quit", timeout=10.0)
        if _stopped:
            _safe_console_print(f"[shutdown] Stopped {_stopped} background process(es)")
    except Exception as exc:
        _safe_console_print(f"[shutdown] Background process cleanup error: {exc}")
    try:
        from row_bot.terminal_bridge import TerminalBridge
        if TerminalBridge.has_instance():
            TerminalBridge.destroy()
            _safe_console_print("[shutdown] Terminal bridge destroyed")
    except Exception as exc:
        _safe_console_print(f"[shutdown] Terminal bridge cleanup error: {exc}")
    try:
        from row_bot.mcp_client.runtime import shutdown as _mcp_shutdown
        _mcp_shutdown()
        _safe_console_print("[shutdown] MCP sessions closed")
    except Exception as exc:
        _safe_console_print(f"[shutdown] MCP cleanup error: {exc}")
    _safe_console_print(f"[shutdown] Done in {(time.perf_counter() - cleanup_started):.1f}s")
    return True


async def _launcher_apply_update_handler(request: Request) -> JSONResponse:
    """The tray's "Restart to Update": restart now, or once running work ends."""
    if not _launcher_request_authorized(request):
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    from row_bot.application.client_updates import apply_for_launcher

    return JSONResponse(await asyncio.to_thread(apply_for_launcher))


async def _launcher_shutdown_handler(request: Request) -> JSONResponse:
    """Local launcher hook used for tray quit."""
    if not _launcher_request_authorized(request):
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)

    async def _shutdown_soon() -> None:
        await asyncio.sleep(0.1)
        await _cleanup_runtime("launcher")
        logger.info("Launcher shutdown complete; exiting process")
        os._exit(0)

    asyncio.create_task(_shutdown_soon())
    return JSONResponse({"ok": True})


app.add_route("/api/launcher-ping", _launcher_ping_handler, methods=["GET"])
app.add_route("/api/startup-state", _startup_state_handler, methods=["GET"])
app.add_route("/api/launcher-shutdown", _launcher_shutdown_handler, methods=["POST"])
app.add_route("/api/launcher-apply-update", _launcher_apply_update_handler, methods=["POST"])
app.add_route("/api/webhook/{task_id}", _webhook_handler, methods=["POST"])
app.add_route("/app-views/{render_id}", _app_view_handler, methods=["GET"])
app.add_route("/page-frames/{token}", _page_frame_handler, methods=["GET"])
app.add_route("/", _root_handler, methods=["GET"])
app.add_route("/favicon.ico", _favicon_handler, methods=["GET"])
app.add_route("/healthz", _health_handler, methods=["GET"])
app.add_route("/readyz", _ready_handler, methods=["GET"])

from row_bot.compression import TextGZipMiddleware
from row_bot.access.middleware import AccessMiddleware
from row_bot.access.config import AccessConfig, canonical_host
from row_bot.access.access_routes import (
    AccessRouteConfigStore,
    discover_private_lan_addresses,
)
from row_bot.access.routes import register_access_routes
from row_bot.access.tailscale import (
    TailscaleOwnershipStore,
    augment_access_config_for_owned_tailscale,
)
from row_bot.access.runtime_policy import RuntimeAccessPolicy
from row_bot.mobile.routes import register_mobile_routes

_access_route_store = AccessRouteConfigStore()
_access_route_config = _access_route_store.load_or_default()
_host_admission_managed_externally = "ROW_BOT_ALLOWED_HOSTS" in os.environ
_access_config = AccessConfig.from_env()
_access_config = augment_access_config_for_owned_tailscale(
    _access_config,
    ownership=TailscaleOwnershipStore().load(),
    app_port=get_app_port(),
)
if (
    not _host_admission_managed_externally
    and _access_route_config.lan_enabled
):
    from dataclasses import replace as _dataclass_replace

    _lan_hosts = tuple(
        canonical_host(address, allow_port=False)
        for address in discover_private_lan_addresses()
    )
    _access_config = _dataclass_replace(
        _access_config,
        allowed_hosts=tuple(dict.fromkeys((*_access_config.allowed_hosts, *_lan_hosts))),
    )
_access_registration = register_access_routes(app, config=_access_config)
_runtime_access_policy = RuntimeAccessPolicy(
    _access_registration.config,
    configured_origins=(
        ()
        if _host_admission_managed_externally
        else _access_route_config.configured_origins
    ),
)
app.state.row_bot_access_runtime_policy = _runtime_access_policy
from row_bot.tunnel import tunnel_manager as _managed_tunnel_manager

_managed_tunnel_manager.set_managed_origin_registrar(_runtime_access_policy)
register_mobile_routes(app)


async def _launcher_sign_in_handler(request: Request) -> JSONResponse:
    """A one-time sign-in for the window or browser the launcher opens.

    Only a signed-in window or browser on this computer may change anything (A0), so a
    program Row-Bot starts can't act as the person. The launcher alone holds the secret.
    """
    if not _launcher_request_authorized(request):
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    from datetime import timedelta

    from row_bot.access.models import SessionLifetime
    from row_bot.access.policy import context_from_scope
    from row_bot.access.service import THIS_COMPUTER_ROUTE

    context = context_from_scope(request.scope)
    if context is None or not context.direct_loopback:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    created = await asyncio.to_thread(
        _access_registration.service.create_invitation,
        intended_origin=context.origin,
        session_lifetime=SessionLifetime.TRUSTED,
        ttl=timedelta(minutes=2),
        created_by="launcher",
        access_route=THIS_COMPUTER_ROUTE,
    )
    return JSONResponse({"ok": True, "invitation": created.token})


app.add_route("/api/launcher/sign-in", _launcher_sign_in_handler, methods=["POST"])


async def _sandbox_sign_in_handler(request: Request) -> JSONResponse:
    """A running sandbox borrows a ChatGPT, Grok or GitHub sign-in the person lent it (SB4).

    It gets a current access token, renewed here first when it's about to end, and never the refresh
    or ID token, so only this Row-Bot renews. Its own lending token, given at start and forgotten when
    it stops or is deleted, is the only way in, from this computer only.
    """
    import json

    from row_bot import sandbox_lending, sandboxes
    from row_bot.access.policy import context_from_scope

    context = context_from_scope(request.scope)
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header[:7].lower() == "bearer " else ""
    body = await request.body()
    try:
        provider_id = str(json.loads(body.decode("utf-8")).get("provider_id") or "") if len(body) <= 1024 else ""
    except (ValueError, AttributeError):
        provider_id = ""
    if context is None or not context.direct_loopback or not token or not provider_id:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    try:
        lent = await asyncio.to_thread(sandboxes.lend, token, provider_id)
    except sandboxes.SandboxError:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    if lent is None:
        ended = provider_id in sandbox_lending.LENT and not await asyncio.to_thread(sandbox_lending.can_lend,
                                                                                   provider_id)
        return JSONResponse({"ok": False, "error": "sign_in_ended" if ended else "sign_in_unavailable"}, status_code=409)
    return JSONResponse({"ok": True, **lent}, headers={"Cache-Control": "no-store"})


app.add_route("/api/launcher/sandbox-sign-in", _sandbox_sign_in_handler, methods=["POST"])
from row_bot.api.v1.routes import install_client_platform
from row_bot.application.client_platform import client_platform_service
from row_bot.application.folder_selections import FolderSelections
from row_bot.native_client import select_existing_workspace_folder
from row_bot.voice.browser_local import get_browser_local_voice_service

client_platform_service.bind_voice(_voice_coordinator,
                                   browser_service=get_browser_local_voice_service)

install_client_platform(app, client_platform_service, instance_id=client_platform_service.instance_id,
                        folder_selections=FolderSelections(picker=select_existing_workspace_folder))
from row_bot.editors.routes import register_editor_routes

# Editors (row-bot mcp, E4): Settings' connect/revoke and the bridge's loopback call.
register_editor_routes(app, client_platform_service)

from row_bot.client_assets import install_client_assets

install_client_assets(app)
app.add_middleware(
    AccessMiddleware,
    runtime_policy=_runtime_access_policy,
    session_authenticator=_access_registration.authenticator,
)
# Outermost, so text leaves compressed; the event stream is neither gzipped
# nor buffered, and media leaves as it is (``compression``).
app.add_middleware(TextGZipMiddleware)


@on_shutdown
async def _stop():
    if not await _cleanup_runtime():
        return
    try:
        from row_bot.computer_use.service import shutdown_computer_use

        shutdown_computer_use()
    except Exception:
        logger.debug("Computer Use shutdown failed", exc_info=True)


# ═════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ═════════════════════════════════════════════════════════════════════════════

if __name__ in {"__main__", "__mp_main__"}:
    from starlette.staticfiles import StaticFiles

    _static_dir = static_dir()
    if _static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=_static_dir), name="static")

    from row_bot.designer.publish import published_files

    app.mount("/published", published_files(), name="published")

    # Fonts a design downloaded (designer.fonts emits /_fonts/cache URLs).
    _font_cache = get_row_bot_data_dir() / "font_cache"
    if _font_cache.is_dir():
        app.mount("/_fonts/cache", StaticFiles(directory=_font_cache), name="font-cache")

    import uvicorn

    from row_bot.server_loop import uvicorn_loop

    uvicorn.run(
        app,
        host=_APP_HOST,
        port=_APP_PORT,
        # On Windows, a loop that keeps accepting after a client drops a connection mid-accept.
        loop=uvicorn_loop(),
        log_level="warning",
        proxy_headers=False,
        # HTTP and server-sent events, and the voice WebSockets (/api/v1/voice/stream
        # for Row-Bot Voice, /api/v1/voice/live for Live voice), authenticated and
        # same-origin like every route.
        ws="websockets",
        # Open event streams never end on their own; stop waiting for them so
        # the shutdown sequence (tunnels, channels, sessions) always runs.
        timeout_graceful_shutdown=5,
    )
