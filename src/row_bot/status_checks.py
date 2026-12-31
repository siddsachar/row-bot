"""Read-only system health checks shared by the status bar and clients.

Each check returns a ``CheckResult`` with a uniform interface.
All checks are read-only and non-destructive.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from row_bot.data_paths import get_row_bot_data_dir
logger = logging.getLogger(__name__)

_DATA_DIR = get_row_bot_data_dir()
_PROBE_CACHE_TTL_SECONDS = 30.0
_OLLAMA_ROUTINE_PROBE_TIMEOUT_SECONDS = 0.2
_OLLAMA_LIVE_PROBE_TIMEOUT_SECONDS = 1.0
_probe_cache: dict[str, tuple[float, CheckResult]] = {}


def log_ui_perf(name: str, elapsed_ms: float, *, threshold_ms: float, **metadata: object) -> None:
    """Keep status-check timing observable without importing UI code."""
    suffix = " ".join(f"{key}={value}" for key, value in sorted(metadata.items()) if value is not None)
    logger.info("ui perf: %s took %.1fms%s%s", name, elapsed_ms, " " if suffix else "", suffix)
    if elapsed_ms >= threshold_ms:
        logger.warning("ui perf slow: %s took %.1fms threshold=%.1fms%s%s",
                       name, elapsed_ms, threshold_ms, " " if suffix else "", suffix)


# ═════════════════════════════════════════════════════════════════════════════
# CHECK RESULT
# ═════════════════════════════════════════════════════════════════════════════

@dataclass
class CheckResult:
    """Uniform result from a single health check."""

    name: str
    status: str  # "ok" | "warn" | "error" | "inactive"
    detail: str = ""
    checked_at: float = field(default_factory=time.time)
    settings_tab: str = ""  # which settings tab to open on click
    metadata: dict[str, object] = field(default_factory=dict)

    @property
    def dot_color(self) -> str:
        return {
            "ok": "#4caf50",      # green
            "warn": "#ff9800",    # amber
            "error": "#f44336",   # red
            "inactive": "#666",   # grey
        }.get(self.status, "#666")

    @property
    def icon(self) -> str:
        return {
            "ok": "check_circle",
            "warn": "warning",
            "error": "error",
            "inactive": "radio_button_unchecked",
        }.get(self.status, "help")

    @property
    def status_label(self) -> str:
        return {
            "ok": "Healthy",
            "warn": "Warning",
            "error": "Error",
            "inactive": "Not configured",
        }.get(self.status, "Unknown")


# ═════════════════════════════════════════════════════════════════════════════
# INDIVIDUAL CHECKS
# ═════════════════════════════════════════════════════════════════════════════

def _cached_probe(name: str, factory: Callable[[], CheckResult], *, ttl_seconds: float = _PROBE_CACHE_TTL_SECONDS) -> CheckResult:
    now = time.time()
    cached = _probe_cache.get(name)
    if cached and now - cached[0] < ttl_seconds:
        return cached[1]
    result = factory()
    _probe_cache[name] = (now, result)
    return result


def _flatten_check_result(result: CheckResult | list[CheckResult]) -> list[CheckResult]:
    if isinstance(result, list):
        return result
    return [result]


def _status_counts(results: list[CheckResult]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1
    return counts


def _check_metadata(results: list[CheckResult]) -> dict[str, object]:
    if len(results) != 1:
        return {}
    metadata = dict(results[0].metadata or {})
    return metadata


def _run_timed_check(fn: Callable[[], CheckResult | list[CheckResult]], *, kind: str) -> list[CheckResult]:
    started = time.perf_counter()
    try:
        results = _flatten_check_result(fn())
    except Exception as exc:
        results = [CheckResult(fn.__name__, "error", str(exc))]
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    log_ui_perf(
        f"home.status_check.{fn.__name__}",
        elapsed_ms,
        threshold_ms=120.0 if kind == "light" else 350.0,
        check=fn.__name__,
        kind=kind,
        results=len(results),
        status_counts=_status_counts(results),
        **_check_metadata(results),
    )
    return results


def check_ollama(*, live_probe: bool = True) -> CheckResult:
    """Check if Ollama server is reachable."""
    timeout = (
        _OLLAMA_LIVE_PROBE_TIMEOUT_SECONDS
        if live_probe
        else _OLLAMA_ROUTINE_PROBE_TIMEOUT_SECONDS
    )
    metadata = {"live_probe": live_probe, "probe_timeout_seconds": timeout}
    try:
        from row_bot.models import _ollama_reachable, get_current_model, is_cloud_model

        if _ollama_reachable(timeout=timeout):
            return CheckResult(
                "Ollama",
                "ok",
                "Server reachable",
                settings_tab="Models",
                metadata=metadata,
            )

        try:
            model = get_current_model()
            using_local_model = bool(model and not is_cloud_model(model))
        except Exception as exc:
            return CheckResult(
                "Ollama",
                "warn",
                str(exc),
                settings_tab="Models",
                metadata=metadata,
            )

        if using_local_model:
            return CheckResult(
                "Ollama",
                "warn",
                "Local model server unreachable",
                settings_tab="Models",
                metadata=metadata,
            )
        return CheckResult(
            "Ollama",
            "inactive",
            "Server offline",
            settings_tab="Models",
            metadata=metadata,
        )
    except Exception as exc:
        return CheckResult(
            "Ollama",
            "warn",
            str(exc),
            settings_tab="Models",
            metadata=metadata,
        )


def check_active_model() -> CheckResult:
    """The main model is chosen and, for a provider's model, can run (G25).

    Readiness comes from what Row-Bot already knows (no sign-in is renewed, nothing is
    probed); a model on this computer is the Ollama check's to report.
    """
    try:
        from row_bot.models import get_current_model
        model = get_current_model()
        if not model:
            return CheckResult("Model", "warn", "No model selected", settings_tab="Models")
        from row_bot.providers.resolution import resolve_provider_config

        from row_bot.providers.backup import model_name

        # The model by its name, and why it can't run in the words the composer uses (W3): never its ref.
        name = model_name(model)
        resolved = resolve_provider_config(model, allow_legacy_local=True)
        if resolved.provider_id in {"ollama", "local"}:
            return CheckResult("Model", "ok", name, settings_tab="Models")
        from row_bot.providers.readiness import evaluate_runtime_readiness

        readiness = evaluate_runtime_readiness(resolved, refresh_provider_status=False)
        if readiness.selected_mode == "agent":
            return CheckResult("Model", "ok", name, settings_tab="Models")
        if readiness.selected_mode == "chat_only":
            return CheckResult("Model", "warn", f"{name} can chat, but tools and actions are off.",
                               settings_tab="Models")
        from row_bot.application.workspace_setup import checking_words, unavailable_reason, waits_for_check

        if waits_for_check(model, readiness):
            return CheckResult("Model", "ok", f"{name}: {checking_words(model)}.", settings_tab="Models")
        reason, _fix = unavailable_reason(model, resolved.provider_id, readiness, "agent")
        return CheckResult("Model", "error", f"{name} can't run: {reason}.", settings_tab="Models")
    except Exception as exc:
        return CheckResult("Model", "error", str(exc), settings_tab="Models")


def check_sign_ins() -> list[CheckResult]:
    """Subscription sign-ins (ChatGPT, Claude, Grok) that were set up and can't be used now (G24), and
    API keys a provider refused (T10).

    Local reads only, so it runs with the local checks: an expired sign-in shows in Needs you
    before a chat fails on it. Providers that are fine or never connected say nothing.
    """
    from row_bot.providers.status import sign_in_problems

    return [
        CheckResult(problem["title"], problem["status"], problem["detail"], settings_tab="Models",
                    metadata={"provider_id": problem["provider_id"]})
        for problem in sign_in_problems()
    ]


def check_cloud_api() -> CheckResult:
    """Check if cloud API keys are configured."""
    try:
        from row_bot.models import is_cloud_available
        if is_cloud_available():
            return CheckResult("Cloud API", "ok", "Keys configured", settings_tab="Models")
        return CheckResult("Cloud API", "inactive", "No API keys", settings_tab="Models")
    except Exception as exc:
        return CheckResult("Cloud API", "error", str(exc), settings_tab="Models")


def check_telegram() -> CheckResult:
    """Check Telegram bot status."""
    try:
        from row_bot.channels.telegram import is_configured, is_running
        if not is_configured():
            return CheckResult("Telegram", "inactive", "Not configured", settings_tab="Apps")
        if is_running():
            return CheckResult("Telegram", "ok", "Running", settings_tab="Apps")
        return CheckResult("Telegram", "warn", "Stopped", settings_tab="Apps")
    except Exception as exc:
        return CheckResult("Telegram", "error", str(exc), settings_tab="Apps")


def check_channels() -> list[CheckResult]:
    """Dynamic health checks for all registered channels."""
    results = []
    try:
        from row_bot.channels import config as ch_config
        from row_bot.channels.registry import all_channels
        for ch in all_channels():
            try:
                if not ch.is_configured():
                    results.append(CheckResult(ch.display_name, "inactive",
                                               "Not configured", settings_tab="Apps"))
                elif ch.is_running():
                    problem = getattr(ch, "reachability_problem", None)
                    problem = problem() if callable(problem) else None
                    if problem:
                        # Running, but not reachable: never "OK" (B106).
                        results.append(CheckResult(ch.display_name, "warn",
                                                   f"Running. {problem}",
                                                   settings_tab="Apps"))
                    else:
                        results.append(CheckResult(ch.display_name, "ok",
                                                   "Running", settings_tab="Apps"))
                elif ch_config.get(ch.name, "auto_start", False) is True:
                    results.append(CheckResult(ch.display_name, "warn",
                                               "Stopped", settings_tab="Apps"))
                else:
                    # Set up but not set to start: off by choice, not a problem (B293).
                    results.append(CheckResult(ch.display_name, "inactive",
                                               "Off", settings_tab="Apps"))
            except Exception as exc:
                results.append(CheckResult(ch.display_name, "error",
                                           str(exc), settings_tab="Apps"))
    except Exception:
        pass
    return results


def check_tunnel() -> CheckResult | list[CheckResult]:
    """Health check for the tunnel subsystem.

    A hosted Row-Bot has its own address from its host, so no row: "NGROK_AUTHTOKEN is not
    set · Not in use" only confuses there (U4). The desktop and self-hosted servers keep it.
    """
    from row_bot.hosting import hosted_by

    if hosted_by() is not None:
        return []
    try:
        from row_bot.tunnel import tunnel_manager
        # The manager reports what this process is doing, including a start
        # that failed, never "Ready" while a wanted tunnel is down (B106).
        status_code, detail = tunnel_manager.status()
        return CheckResult("Tunnel", status_code, detail, settings_tab="Devices & remote access")
    except Exception as exc:
        from row_bot.tunnel import describe_tunnel_error
        return CheckResult("Tunnel", "error", describe_tunnel_error(exc),
                           settings_tab="Devices & remote access")


def check_gmail_oauth() -> CheckResult:
    """Check Gmail OAuth token health."""
    try:
        from row_bot.tools import registry
        if not registry.is_enabled("gmail"):
            return CheckResult("Gmail OAuth", "inactive", "Tool disabled", settings_tab="Apps")
        tool = registry.get_tool("gmail")
        if tool is None or not tool.is_authenticated():
            return CheckResult("Gmail OAuth", "inactive", "Not authenticated", settings_tab="Apps")
        status, detail = tool.check_token_health()
        if status in ("valid", "refreshed"):
            label = "Valid" if status == "valid" else "Refreshed"
            return CheckResult("Gmail OAuth", "ok", label, settings_tab="Apps")
        if status == "expired":
            return CheckResult("Gmail OAuth", "warn", "Token expired", settings_tab="Apps")
        return CheckResult("Gmail OAuth", "error", detail, settings_tab="Apps")
    except Exception as exc:
        return CheckResult("Gmail OAuth", "error", str(exc), settings_tab="Apps")


def check_calendar_oauth() -> CheckResult:
    """Check Calendar OAuth token health."""
    try:
        from row_bot.tools import registry
        if not registry.is_enabled("calendar"):
            return CheckResult("Calendar OAuth", "inactive", "Tool disabled", settings_tab="Apps")
        tool = registry.get_tool("calendar")
        if tool is None or not tool.is_authenticated():
            return CheckResult("Calendar OAuth", "inactive", "Not authenticated", settings_tab="Apps")
        status, detail = tool.check_token_health()
        if status in ("valid", "refreshed"):
            label = "Valid" if status == "valid" else "Refreshed"
            return CheckResult("Calendar OAuth", "ok", label, settings_tab="Apps")
        if status == "expired":
            return CheckResult("Calendar OAuth", "warn", "Token expired", settings_tab="Apps")
        return CheckResult("Calendar OAuth", "error", detail, settings_tab="Apps")
    except Exception as exc:
        return CheckResult("Calendar OAuth", "error", str(exc), settings_tab="Apps")


def check_x_oauth() -> CheckResult:
    """Check X (Twitter) OAuth token health."""
    try:
        from row_bot.tools import registry
        if not registry.is_enabled("x"):
            return CheckResult("X OAuth", "inactive", "Tool disabled", settings_tab="Apps")
        tool = registry.get_tool("x")
        if tool is None or not tool.is_authenticated():
            return CheckResult("X OAuth", "inactive", "Not authenticated", settings_tab="Apps")
        status, detail = tool.check_token_health()
        if status in ("valid", "refreshed"):
            label = "Valid" if status == "valid" else "Refreshed"
            return CheckResult("X OAuth", "ok", label, settings_tab="Apps")
        if status == "expired":
            return CheckResult("X OAuth", "warn", "Token expired", settings_tab="Apps")
        return CheckResult("X OAuth", "error", detail, settings_tab="Apps")
    except Exception as exc:
        return CheckResult("X OAuth", "error", str(exc), settings_tab="Apps")


def check_github_oauth() -> CheckResult:
    """Check GitHub API credential health."""
    try:
        import row_bot.github_account as github_account

        status = github_account.get_verified_github_account_status(use_cache=True)
        rate = status.rate_limit
        quota = ""
        if rate and rate.limit:
            reset = f", resets {rate.reset_display}" if rate.reset_display else ""
            quota = f" - {rate.remaining}/{rate.limit}{reset}"
        if status.connected:
            user = f" as {status.user}" if status.user else ""
            return CheckResult("GitHub", "ok", f"Connected{user}{quota}", settings_tab="Apps")
        if status.state == github_account.GITHUB_STATE_ANONYMOUS:
            anon = status.anonymous_rate_limit or status.rate_limit
            detail = "Anonymous public access"
            if anon and anon.limit:
                detail += f" - {anon.remaining}/{anon.limit}"
            return CheckResult("GitHub", "inactive", detail, settings_tab="Apps")
        if status.state == github_account.GITHUB_STATE_INVALID_TOKEN:
            return CheckResult("GitHub", "error", status.settings_message or "Sign in again to GitHub", settings_tab="Apps")
        if not status.authenticated and status.state in {
            github_account.GITHUB_STATE_RATE_LIMITED,
            github_account.GITHUB_STATE_SECONDARY_LIMITED,
            github_account.GITHUB_STATE_OFFLINE,
        }:
            # No GitHub account set up: the shared public limit (or GitHub out of reach) is a note in
            # Monitor, not a warning on Home for someone who doesn't use GitHub (G18).
            detail = status.settings_message or status.message or "Anonymous public access unavailable"
            return CheckResult("GitHub", "inactive", detail, settings_tab="Apps")
        if status.state in {
            github_account.GITHUB_STATE_RATE_LIMITED,
            github_account.GITHUB_STATE_SECONDARY_LIMITED,
        }:
            detail = status.settings_message or status.message or "GitHub rate limited"
            return CheckResult("GitHub", "warn", detail, settings_tab="Apps")
        if status.state == github_account.GITHUB_STATE_NOT_CONFIGURED:
            return CheckResult("GitHub", "inactive", "Not connected", settings_tab="Apps")
        if status.state == github_account.GITHUB_STATE_CONFIGURED_UNCHECKED:
            return CheckResult("GitHub", "warn", "Credential discovered, not verified", settings_tab="Apps")
        return CheckResult("GitHub", "warn", status.settings_message or status.message or "Unable to check GitHub", settings_tab="Apps")
    except Exception as exc:
        return CheckResult("GitHub", "error", str(exc), settings_tab="Apps")


def check_task_scheduler() -> CheckResult:
    """Workflows on a schedule, workflow runs, and workflow runs waiting on an approval (B414).

    Row-Bot's own upkeep jobs share the scheduler but aren't workflows, and a
    chat's or a helper's approval waits on its own card in that chat, so
    neither is counted here.
    """
    try:
        from row_bot.tasks import _scheduler, count_scheduled_workflows, count_waiting_runs, get_running_tasks
        running = len(get_running_tasks())
        pending = count_waiting_runs()
        waiting = f"{pending} approval{'s' if pending != 1 else ''} waiting"
        if _scheduler is None:
            detail = "Scheduler not started"
            if running or pending:
                detail += f" · {running} running · {waiting}"
            return CheckResult("Workflows", "warn", detail)
        parts = [f"{count_scheduled_workflows()} scheduled", f"{running} running", waiting]
        return CheckResult("Workflows", "warn" if pending else "ok", " · ".join(parts))
    except Exception as exc:
        return CheckResult("Workflows", "error", str(exc))


def check_memory_extraction() -> CheckResult:
    """Check memory extraction pipeline status."""
    try:
        from row_bot.memory_extraction import get_extraction_status
        status = get_extraction_status()
        last = status.get("last_extraction")
        interval = int(status.get("interval_hours", 6))
        if last:
            try:
                dt = datetime.fromisoformat(last)
                age_h = (datetime.now() - dt).total_seconds() / 3600
                if age_h < interval * 2:
                    return CheckResult(
                        "Knowledge", "ok",
                        f"Last: {dt.strftime('%b %d, %I:%M %p')}",
                        settings_tab="Memory & documents",
                    )
                return CheckResult(
                    "Knowledge", "warn",
                    f"Overdue — last: {dt.strftime('%b %d')}",
                    settings_tab="Memory & documents",
                )
            except (ValueError, TypeError):
                return CheckResult("Knowledge", "ok", f"Last: {last}", settings_tab="Memory & documents")
        return CheckResult("Knowledge", "ok", "Not yet run", settings_tab="Memory & documents")
    except Exception as exc:
        return CheckResult("Knowledge", "error", str(exc), settings_tab="Memory & documents")


def check_disk_space() -> CheckResult:
    """Check free disk space on the data directory drive."""
    try:
        import shutil
        usage = shutil.disk_usage(str(_DATA_DIR))
        free_gb = usage.free / (1024 ** 3)
        pct_used = (usage.used / usage.total) * 100
        if pct_used > 95:
            return CheckResult("Disk", "error", f"{free_gb:.1f} GB free ({pct_used:.0f}% used)", settings_tab="System")
        if pct_used > 85:
            return CheckResult("Disk", "warn", f"{free_gb:.1f} GB free ({pct_used:.0f}% used)", settings_tab="System")
        return CheckResult("Disk", "ok", f"{free_gb:.1f} GB free", settings_tab="System")
    except Exception as exc:
        return CheckResult("Disk", "error", str(exc), settings_tab="System")


def check_threads_db() -> CheckResult:
    """Quick SQLite integrity check on threads.db."""
    db_path = _DATA_DIR / "threads.db"
    try:
        if not db_path.exists():
            return CheckResult("Threads DB", "ok", "No database yet", settings_tab="System")
        conn = sqlite3.connect(str(db_path), timeout=2)
        conn.execute("SELECT 1 FROM thread_meta LIMIT 1")
        count = conn.execute("SELECT COUNT(*) FROM thread_meta").fetchone()[0]
        conn.close()
        return CheckResult("Threads DB", "ok", f"{count} thread{'s' if count != 1 else ''}", settings_tab="System")
    except Exception as exc:
        return CheckResult("Threads DB", "error", str(exc), settings_tab="System")


def check_restored_data() -> list[CheckResult]:
    """Databases a restore by an earlier Row-Bot damaged (U108); no row while there is nothing to say."""
    from row_bot import restored_data

    try:
        damage = restored_data.check()
    except Exception:
        logger.warning("The databases of the last restore couldn't be checked", exc_info=True)
        damage = restored_data.found()
    if damage is None:
        return []
    return [CheckResult("Restored data", "error", restored_data.words(damage), settings_tab="Storage")]


def check_memory_index() -> CheckResult:
    """Whether memories can be searched by meaning, as Knowledge and Settings › Models say it: the cause first."""
    from row_bot.application.search_health import read_search_health
    from row_bot.application.settings_snapshot import MODEL_GONE, MODEL_NOT_YET, MODEL_PARTLY_DOWNLOADED
    from row_bot.search_model_files import SEARCH_MODEL_PAGE

    health = read_search_health(_DATA_DIR, with_documents=False)
    state, detail = health["state"], health["line"]
    if state in {"index_failed", "catching_up"}:
        detail = health["detail"]  # The whole sentence: why, and what to do.
    elif state in {"model_failed", "needs_key"}:
        detail = f"{detail} {health['detail']}".strip()
    status = {"index_failed": "error", "model_failed": "error", "needs_key": "warn",
              "needs_rebuild": "warn"}.get(state, "ok")
    # Memories wait (and are found by their words) until the search model is downloaded; with none, nothing waits.
    if state == "needs_model" and health["detail"] in {MODEL_GONE, MODEL_NOT_YET, MODEL_PARTLY_DOWNLOADED}:
        status, detail = "warn", health["detail"]
    # Its row, Rebuild and the Download are beside the search model; Memory has no index row.
    return CheckResult("Memory Index", status, detail, settings_tab=SEARCH_MODEL_PAGE[1])


def check_dream_cycle() -> CheckResult:
    """Check Dream Cycle status — enabled, last run time."""
    try:
        from row_bot.dream_cycle import get_dream_status
        status = get_dream_status()
        if not status.get("enabled"):
            return CheckResult("Dream Cycle", "inactive", "Disabled", settings_tab="Memory & documents")
        last = status.get("last_run")
        if last:
            try:
                dt = datetime.fromisoformat(last)
                summary = status.get("last_summary", "")
                return CheckResult(
                    "Dream Cycle", "ok",
                    f"{dt.strftime('%b %d, %I:%M %p')} — {summary}",
                    settings_tab="Memory & documents",
                )
            except (ValueError, TypeError):
                return CheckResult("Dream Cycle", "ok", f"Last: {last}", settings_tab="Memory & documents")
        return CheckResult("Dream Cycle", "ok", "Enabled — not yet run", settings_tab="Memory & documents")
    except Exception as exc:
        return CheckResult("Dream Cycle", "error", str(exc), settings_tab="Memory & documents")


def check_tts() -> CheckResult:
    """Check that Kokoro, the voice Read aloud and Talk speak with, is installed."""
    try:
        from row_bot import tts
        from row_bot.tts import TTSService
        svc = TTSService()
        if not svc.is_installed():
            # Only someone who set up a voice is missing it: on a profile that never did, it is a
            # note in Monitor, not a warning on Home (G7).
            status = "warn" if tts._SETTINGS_PATH.exists() else "inactive"
            return CheckResult("TTS", status, "Model not installed", settings_tab="Voice")
        voice = svc.voice or "default"
        return CheckResult("TTS", "ok", f"Kokoro · {voice}", settings_tab="Voice")
    except Exception as exc:
        return CheckResult("TTS", "error", str(exc), settings_tab="Voice")


def check_wiki_vault() -> CheckResult:
    """Check Wiki Vault status — enabled, article count, and sync state."""
    try:
        from row_bot.wiki_vault import check_vault_sync, folder_is_away, get_vault_stats, is_enabled
        if not is_enabled():
            return CheckResult("Wiki Vault", "inactive", "Disabled", settings_tab="Memory & documents")
        if folder_is_away():
            return CheckResult("Wiki Vault", "warn", "Row-Bot can't find its folder",
                               settings_tab="Memory & documents")
        stats = get_vault_stats()
        articles = stats.get("articles", 0)
        # Check for out-of-sync vault files
        try:
            out_of_sync = check_vault_sync()
        except Exception:
            out_of_sync = []
        if out_of_sync:
            count = len(out_of_sync)
            return CheckResult(
                "Wiki Vault", "warn",
                f"{articles} article{'s' if articles != 1 else ''} · {count} edited in vault",
                settings_tab="Memory & documents",
            )
        return CheckResult(
            "Wiki Vault", "ok",
            f"{articles} article{'s' if articles != 1 else ''}",
            settings_tab="Memory & documents",
        )
    except Exception as exc:
        return CheckResult("Wiki Vault", "error", str(exc), settings_tab="Memory & documents")


def check_document_store() -> CheckResult:
    """Check durable queue health plus legacy/sharded document retrieval."""
    try:
        from row_bot.document_jobs import DocumentJobService
        from row_bot.documents import document_vector_status, load_processed_files
        from row_bot.search_model_files import SEARCH_MODEL_PAGE

        service = DocumentJobService()
        durable_records = service.list_document_records()
        durable_names = {
            str(record["original_name"]) for record in durable_records
        }
        legacy_names = load_processed_files() - durable_names
        doc_count = len(durable_records) + len(legacy_names)
        vector_status = document_vector_status()
        stale = bool(vector_status.get("stale"))
        exists = bool(vector_status.get("exists"))
        queue_health = service.health()
        if not queue_health.get("db_ok"):
            return CheckResult(
                "Documents",
                "error",
                f"Queue database needs repair · {queue_health.get('error') or 'integrity check failed'}",
                settings_tab="Memory & documents",
            )
        partial = int(vector_status.get("partial_documents") or 0)
        interrupted = partial + (
            int(queue_health.get("missing_sources") or 0)
            + int(queue_health.get("staging_orphans") or 0)
            + int(queue_health.get("work_orphans") or 0)
            + int(vector_status.get("orphan_documents") or 0)
        )
        active = service.active_summary()
        remaining = int(active.get("remaining") or 0)
        paused = bool(active.get("paused"))
        label = f"{doc_count} doc{'s' if doc_count != 1 else ''} indexed"
        if interrupted:
            return CheckResult(
                "Documents",
                "warn",
                f"{label} · {interrupted} interrupted item{'s' if interrupted != 1 else ''} need recovery",
                # Only the index is behind: its Rebuild is beside the search model, not in the library.
                settings_tab=SEARCH_MODEL_PAGE[1] if interrupted == partial else "Memory & documents",
            )
        if paused and remaining:
            return CheckResult(
                "Documents",
                "warn",
                f"{label} · queue paused · {remaining} remaining",
                settings_tab="Memory & documents",
            )
        if remaining:
            return CheckResult(
                "Documents",
                "ok",
                f"{label} · {remaining} processing",
                settings_tab="Memory & documents",
            )
        if stale:
            return CheckResult("Documents", "warn", f"{label} · rebuild recommended",
                               settings_tab=SEARCH_MODEL_PAGE[1])
        if doc_count:
            return CheckResult("Documents", "ok", label, settings_tab="Memory & documents")
        if exists:
            return CheckResult("Documents", "ok", "Index ready · no docs", settings_tab="Memory & documents")
        return CheckResult("Documents", "ok", "No documents indexed", settings_tab="Memory & documents")
    except Exception as exc:
        return CheckResult("Documents", "error", str(exc), settings_tab="Memory & documents")


def check_network() -> CheckResult:
    """Quick outbound connectivity check."""
    def _check() -> CheckResult:
        try:
            import socket as _sock
            s = _sock.create_connection(("1.1.1.1", 53), timeout=2)
            s.close()
            return CheckResult("Network", "ok", "Connected", settings_tab="System")
        except OSError:
            return CheckResult("Network", "warn", "No internet", settings_tab="System")
        except Exception as exc:
            return CheckResult("Network", "error", str(exc), settings_tab="System")

    return _cached_probe("network", _check)


def check_logging() -> CheckResult:
    """Check that file logging is active and today's log file exists."""
    try:
        from row_bot.logging_config import get_log_stats
        stats = get_log_stats()
        if stats.get("today_file"):
            size = stats.get("today_size_kb", 0)
            return CheckResult(
                "Logging", "ok",
                f"Active — {size:.0f} KB today, {stats['total_files']} file(s)",
                settings_tab="System",
            )
        return CheckResult("Logging", "warn", "No log file for today",
                           settings_tab="System")
    except Exception as exc:
        return CheckResult("Logging", "error", str(exc), settings_tab="System")


def check_client_build() -> list[CheckResult]:
    """In a development checkout, warn when the app serves a client older than its source (F13).

    Installed apps get no row; a checkout always gets one, so a rebuild clears the warning.
    """
    try:
        from row_bot.client_assets import checkout_client_build
        build = checkout_client_build()
    except Exception as exc:
        return [CheckResult("Client build", "error", str(exc), settings_tab="System")]
    if build is None:
        return []
    built, changed = build
    if changed <= built:
        return [CheckResult("Client build", "ok", f"Current: built {built:%d %b %H:%M}", settings_tab="System")]
    return [CheckResult(
        "Client build", "warn",
        f"Older than its source: built {built:%d %b %H:%M}, source changed {changed:%d %b %H:%M}. "
        "Run npm --prefix frontend run build and restart.",
        settings_tab="System",
    )]


def check_hosting() -> list[CheckResult]:
    """A hosted Row-Bot's host, and that this server answers (U4's final check).

    It is the server answering itself: no call leaves it. Without a known host
    (the desktop, a self-hosted server) there is no row.
    """
    from row_bot.hosting import hosted_by

    host = hosted_by()
    if host is None:
        return []
    return [CheckResult(f"Hosted by {host.name}", "ok", "Reachable", settings_tab="System")]


def check_search_tools() -> CheckResult:
    """Check search/research tool availability."""
    try:
        from row_bot.tools import registry as _tool_reg
        search_tools = {
            "web_search", "youcom_search", "searchapi_search", "duckduckgo", "wolfram_alpha", "arxiv",
            "wikipedia", "youtube",
        }
        available = [tool for tool in _tool_reg.get_all_tools() if tool.name in search_tools]
        enabled = [tool for tool in available if _tool_reg.is_enabled(tool.name)]
        total = len(available)
        if not total:
            return CheckResult("Search", "inactive", "No search tools", settings_tab="Tools")
        status = "ok" if enabled else "warn"
        return CheckResult("Search", status, f"{len(enabled)} / {total} enabled", settings_tab="Tools")
    except Exception as exc:
        return CheckResult("Search", "error", str(exc), settings_tab="Tools")


def check_tools() -> CheckResult:
    """Check how many tools are enabled."""
    try:
        from row_bot.tools import registry as _tool_reg
        n_enabled = len(_tool_reg.get_enabled_tools())
        n_total = len(_tool_reg.get_all_tools())
        if n_enabled:
            return CheckResult("Tools", "ok", f"{n_enabled} / {n_total} enabled", settings_tab="Tools")
        return CheckResult("Tools", "error", f"0 / {n_total} enabled", settings_tab="Tools")
    except Exception as exc:
        return CheckResult("Tools", "error", str(exc), settings_tab="Tools")


def check_skills() -> CheckResult:
    """Check manually configurable skills."""
    try:
        import row_bot.skills as skills_mod
        if not skills_mod.get_all_skills():
            skills_mod.load_skills()
        manual = skills_mod.get_manual_skills()
        enabled = [sk for sk in manual if skills_mod.is_enabled(sk.name)]
        pinned = skills_mod.get_pinned_skill_names()
        if not manual:
            return CheckResult("Skills", "inactive", "No manual skills", settings_tab="Skills")
        return CheckResult(
            "Skills",
            "ok" if enabled else "inactive",
            f"{len(enabled)} / {len(manual)} available, {len(pinned)} pinned",
            settings_tab="Skills",
        )
    except Exception as exc:
        return CheckResult("Skills", "error", str(exc), settings_tab="Skills")


def check_tracker() -> CheckResult:
    """Check habit/activity tracker state."""
    try:
        from row_bot.tools import registry as _tool_reg
        enabled = _tool_reg.is_enabled("tracker")
        from row_bot.tools.tracker_tool import _get_db, _get_all_trackers
        conn = _get_db()
        try:
            trackers = _get_all_trackers(conn)
            total_entries = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        finally:
            conn.close()
        status = "ok" if enabled else "inactive"
        detail = f"{len(trackers)} tracker{'s' if len(trackers) != 1 else ''} · {total_entries} entries"
        if not enabled:
            detail = f"Disabled · {detail}"
        return CheckResult("Tracker", status, detail, settings_tab="Tracker")
    except Exception as exc:
        return CheckResult("Tracker", "error", str(exc), settings_tab="Tracker")


def check_buddy() -> CheckResult:
    """Check Buddy companion configuration."""
    try:
        from row_bot.buddy.config import get_buddy_config
        cfg = get_buddy_config()
        if not cfg.get("enabled", True):
            return CheckResult("Buddy", "inactive", "Disabled", settings_tab="Buddy")
        mode = str(cfg.get("mode") or "sidebar").replace("_", " ")
        pack = str(cfg.get("pack_id") or "default")
        return CheckResult("Buddy", "ok", f"{mode} · {pack}", settings_tab="Buddy")
    except Exception as exc:
        return CheckResult("Buddy", "error", str(exc), settings_tab="Buddy")


def check_mcp() -> CheckResult:
    """Check external MCP server/tool status."""
    try:
        from row_bot.mcp_client.runtime import get_status_summary
        status = get_status_summary()
        if not status.get("sdk_available"):
            # "Missing" only when the package isn't installed; one that failed to load says so (RM4).
            failed = status.get("sdk_state") == "failed"
            return CheckResult("MCP", "warn", "SDK didn't load · restart Row-Bot" if failed else "SDK missing",
                               settings_tab="Apps")
        server_count = int(status.get("server_count") or 0)
        enabled_servers = int(status.get("enabled_server_count") or 0)
        connected = int(status.get("connected_server_count") or 0)
        enabled_tools = int(status.get("enabled_tool_count") or 0)
        if not status.get("enabled"):
            return CheckResult("MCP", "inactive", f"Disabled · {server_count} servers", settings_tab="Apps")
        if enabled_servers and connected < enabled_servers:
            return CheckResult("MCP", "warn", f"{connected}/{enabled_servers} connected · {enabled_tools} tools", settings_tab="Apps")
        detail = f"{connected} connected · {enabled_tools} tools"
        if not server_count:
            detail = "No servers configured"
        return CheckResult("MCP", "ok", detail, settings_tab="Apps")
    except Exception as exc:
        return CheckResult("MCP", "error", str(exc), settings_tab="Apps")


def check_plugins() -> CheckResult:
    """Check installed plugin load state."""
    try:
        from row_bot.plugins import loader as plugin_loader
        from row_bot.plugins import registry as plugin_registry
        from row_bot.plugins import state as plugin_state
        summary = plugin_loader.get_load_summary()
        manifests = plugin_registry.get_loaded_manifests()
        total = len(manifests) or int(summary.get("total") or 0)
        enabled = sum(1 for manifest in manifests if plugin_state.is_plugin_enabled(manifest.id))
        failed = int(summary.get("failed") or 0)
        stale = int(summary.get("stale") or 0)
        if failed:
            detail = f"{enabled} enabled · {failed} failed"
            if stale:
                detail += f" · {stale} stale"
            return CheckResult("Plugins", "warn", detail, settings_tab="Apps")
        if stale and not manifests:
            return CheckResult("Plugins", "warn", f"{stale} stale legacy moved aside", settings_tab="Apps")
        if not total:
            return CheckResult("Plugins", "inactive", "No plugins installed", settings_tab="Apps")
        detail = f"{enabled} / {len(manifests)} enabled"
        if stale:
            detail += f" · {stale} stale moved aside"
        return CheckResult("Plugins", "ok", detail, settings_tab="Apps")
    except Exception as exc:
        return CheckResult("Plugins", "error", str(exc), settings_tab="Apps")


# ═════════════════════════════════════════════════════════════════════════════
# CHECK REGISTRY
# ═════════════════════════════════════════════════════════════════════════════

# Ordered list of all checks — determines display order in status bar
ALL_CHECKS = [
    check_hosting,
    check_ollama,
    check_active_model,
    check_cloud_api,
    check_sign_ins,
    check_channels,
    check_tunnel,
    check_gmail_oauth,
    check_calendar_oauth,
    check_x_oauth,
    check_github_oauth,
    check_task_scheduler,
    check_memory_extraction,
    check_dream_cycle,
    check_tts,
    check_wiki_vault,
    check_logging,
    check_client_build,
    check_disk_space,
    check_threads_db,
    check_restored_data,
    check_memory_index,
    check_document_store,
    check_search_tools,
    check_skills,
    check_tracker,
    check_buddy,
    check_mcp,
    check_plugins,
    check_network,
    check_tools,
]


_RESULT_ORDER = {
    "Ollama": 0,
    "Model": 1,
    "Cloud API": 2,
    "Tunnel": 4,
    "Gmail OAuth": 5,
    "Calendar OAuth": 6,
    "X OAuth": 7,
    "GitHub": 8,
    "Workflows": 9,
    "Knowledge": 10,
    "Dream Cycle": 11,
    "TTS": 12,
    "Wiki Vault": 13,
    "Logging": 14,
    "Client build": 14.5,
    "Disk": 15,
    "Threads DB": 16,
    "Restored data": 16.5,
    "Memory Index": 17,
    "Documents": 18,
    "Search": 19,
    "Skills": 20,
    "Tracker": 21,
    "Buddy": 22,
    "MCP": 23,
    "Plugins": 24,
    "Network": 25,
    "Tools": 26,
}


def status_result_order_key(result: CheckResult) -> tuple[float, str]:
    """Return a stable display key matching the registry order."""
    if result.name.startswith("Hosted by "):
        return (-1.0, result.name)  # The host's row leads (U4), as check_hosting leads the registry.
    return (_RESULT_ORDER.get(result.name, 3.0), result.name)


# Checks that contact a provider, an account or the internet (B252). They run
# hourly only while Monitor's "Check connections every hour" is on, and when
# the person runs diagnosis. Every other check reads local state only and runs
# by itself every 15 minutes.
NETWORK_CHECKS = (
    check_ollama,
    check_gmail_oauth,
    check_calendar_oauth,
    check_x_oauth,
    check_github_oauth,
    check_network,
)
LOCAL_CHECKS = tuple(fn for fn in ALL_CHECKS if fn not in NETWORK_CHECKS)
# Local checks slow enough (files or databases read whole) to wait for a
# quiet moment when they run in the background.
SLOW_CHECKS = (check_wiki_vault, check_restored_data)


def _check_id(fn: Callable[[], CheckResult | list[CheckResult]], result: CheckResult) -> str:
    if fn is check_sign_ins:
        # By the provider, so its fix opens that provider's row whatever the name says.
        provider = str(result.metadata.get("provider_id") or "")
        return "sign-in:" + (re.sub(r"[^a-z0-9]+", "-", provider.lower()).strip("-")[:48] or "provider")
    slug = re.sub(r"[^a-z0-9]+", "-", result.name.lower()).strip("-")[:48] or "check"
    return f"channel:{slug}" if fn is check_channels else slug


def run_checks(
    checks: tuple[Callable[[], CheckResult | list[CheckResult]], ...],
) -> list[tuple[str, CheckResult]]:
    """Run *checks* in order; each result with the id it is kept under."""
    return [
        (_check_id(fn, result), result)
        for fn in checks
        for result in _run_timed_check(fn, kind="full")
    ]
