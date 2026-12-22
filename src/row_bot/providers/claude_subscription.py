"""Claude (your Claude plan): every model call runs the person's own Claude Code.

Row-Bot never reads, stores, refreshes or relays a Claude credential. It finds the ``claude`` program (the
person's own, or the one "Use my Claude plan" installed from Anthropic, ``claude_install.py``), asks it
``claude auth status``, and runs it as installed for each call (``transports/claude_plan_cli.py``). Signing
in happens only in Claude Code, with ``claude auth login`` in Claude's own sign-in panel
(``claude_sign_in.py``).

Claude Code is started with its non-essential traffic off (no telemetry, error reports or automatic
updates from these runs), without Row-Bot's own keys and settings in its environment, and without any
variable that would send it to an API key, another endpoint or another cloud instead of the person's plan.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Mapping

from row_bot.providers.models import ModelInfo, ModelModality, ModelTask, TransportMode

logger = logging.getLogger(__name__)

CLAUDE_SUBSCRIPTION_PROVIDER_ID = "claude_subscription"
CLAUDE_PLAN_LABEL = "Claude (your Claude plan)"
#: The first Claude Code release whose print mode Row-Bot's protocol was checked against.
MINIMUM_CLAUDE_CODE_VERSION = "2.1.263"
CLAUDE_CODE_INSTALL_URL = "https://code.claude.com/docs/en/setup"
#: Settings say this once, for a profile the old Claude sign-in had set up, until Claude is ready.
SET_UP_AGAIN = "set_up_again"
#: The person signed in to Claude in Row-Bot (``note_signed_in_here``).
SIGNED_IN_HERE = "signed_in_here"
# The plan Claude Code's live session names (``initialize``'s account), kept beside the model list for the
# sign-in it came from (a digest of ``claude auth status``'s answer, never a credential).
ACCOUNT_PLAN = "account_plan"
#: ``claude auth status`` names a Claude plan sign-in this way; anything else is not the person's plan.
PLAN_SIGN_IN_METHOD = "claude.ai"

# Variables Claude Code reads that would take a call off the person's plan sign-in, or change the request
# Row-Bot builds: an API key or bearer token, another endpoint, extra headers or body, another cloud.
# Everything named ANTHROPIC_* or CLAUDE* is left out except these two.
_KEPT_CLAUDE_VARIABLES = frozenset({"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_GIT_BASH_PATH"})
_LEFT_OUT_VARIABLES = frozenset({"MAX_THINKING_TOKENS"})
# Set for every run: no telemetry, error reports or auto-updates (AGENTS.md; Row-Bot updates Claude Code itself,
# ``claude_update.py``), no compaction of the conversation Row-Bot sends, and Row-Bot's tools listed to the model
# rather than behind Claude Code's search.
CLAUDE_CODE_RUN_VARIABLES: Mapping[str, str] = {
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_AUTOUPDATER": "1",
    "DISABLE_AUTO_COMPACT": "1",
    "DISABLE_COMPACT": "1",
    "ENABLE_TOOL_SEARCH": "false",
}

_STATUS_SECONDS = 15.0
_COMMAND_SECONDS = 20.0
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_PLAN_NAMES = {"pro": "Claude Pro", "max": "Claude Max", "team": "Claude Team", "enterprise": "Claude Enterprise"}

State = Literal["not_installed", "signed_out", "too_old", "ready", "error", "not_offered"]

# Set by the Row-Bot that starts a sandbox the person made without their Claude plan (SB4): Claude stays
# unavailable there, and its sign-in, sign-out and install are refused, so that sandbox never runs ``claude``.
NOT_OFFERED_ENV = "ROW_BOT_CLAUDE_PLAN_OFF"
NOT_OFFERED_MESSAGE = "Your Claude plan isn't offered in this sandbox: it was left off when the sandbox was made."


def claude_plan_offered(environ: Mapping[str, str] | None = None) -> bool:
    """False in a sandbox made without the person's Claude plan."""
    return str((os.environ if environ is None else environ).get(NOT_OFFERED_ENV) or "") != "1"


@dataclass(frozen=True)
class ClaudePlanStatus:
    """What Settings shows for Claude, and whether a call can run. ``program`` and ``account`` (a digest naming
    the sign-in, ``_account_key``) stay on the server."""

    state: State
    version: str = ""
    plan: str = ""
    detail: str = ""
    program: str = ""
    account: str = ""

    @property
    def ready(self) -> bool:
        return self.state == "ready"

    def to_json(self, *, set_up_again: bool = False, signed_in_before: bool = False) -> dict[str, Any]:
        return {
            "state": self.state,
            "version": self.version,
            "minimum_version": MINIMUM_CLAUDE_CODE_VERSION,
            "plan": self.plan,
            "detail": self.detail,
            "set_up_again": bool(set_up_again and not self.ready),
            # Claude had this profile signed in once (it listed its models): a signed-out Claude signed them out.
            "signed_in_before": bool(signed_in_before and self.state == "signed_out"),
        }


class ClaudePlanUnavailable(RuntimeError):
    """Claude Code can't take a call right now; the message says why and what to do."""

    def __init__(self, message: str, *, state: str = "error") -> None:
        super().__init__(message)
        self.state = state


# ── Finding and running Claude Code ─────────────────────────────────────────


def _install_folders() -> list[Path]:
    """Where Claude Code's installers put ``claude``, for a Row-Bot started without the shell's PATH."""
    home = Path.home()
    folders = [home / ".local" / "bin", home / ".claude" / "local", home / ".npm-global" / "bin",
               home / ".bun" / "bin", home / ".volta" / "bin", home / "bin"]
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            folders.append(Path(appdata) / "npm")
    else:
        folders += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    return folders


def find_claude_code() -> str:
    """The person's ``claude`` program: on PATH first, then the usual install folders; "" when absent."""
    # Windows: the native claude.exe before an npm claude.cmd shim, which runs through cmd.exe.
    names = ("claude.exe", "claude.cmd", "claude") if sys.platform == "win32" else ("claude",)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for folder in _install_folders():
        for name in names:
            candidate = folder / name
            if candidate.is_file() and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
                return str(candidate)
    return ""


def claude_code_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment Claude Code runs with: the person's own, minus Row-Bot's settings and secrets and
    anything that would move a call off their plan sign-in, plus the run variables above."""
    from row_bot.application.external_terminal import terminal_environment

    kept: dict[str, str] = {}
    for name, value in terminal_environment(environ).items():
        upper = name.upper()
        if upper in _LEFT_OUT_VARIABLES:
            continue
        if upper.startswith(("ANTHROPIC_", "CLAUDE")) and upper not in _KEPT_CLAUDE_VARIABLES:
            continue
        kept[name] = value
    kept.update(CLAUDE_CODE_RUN_VARIABLES)
    return kept


def claude_code_workdir() -> Path:
    """An empty folder of this profile's own for Claude Code to run in; the same one every call."""
    from row_bot.data_paths import get_row_bot_data_dir

    folder = get_row_bot_data_dir() / "runtime" / "claude-code"
    folder.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(folder, 0o700)
    return folder


class ClaudeCodeRuns:
    """Claude Code's runs and its replacement by an update exclude each other.

    Every Claude Code process Row-Bot starts (a call, or a status command) counts as a run until it ends. An
    update replaces the program only once no run is live, and a run that would start meanwhile waits until the
    replacement is over.
    """

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._live = 0
        self._replacing = False

    def started(self) -> None:
        with self._changed:
            self._changed.wait_for(lambda: not self._replacing)
            self._live += 1

    def ended(self) -> None:
        with self._changed:
            self._live = max(0, self._live - 1)
            self._changed.notify_all()

    def busy(self) -> bool:
        with self._changed:
            return self._live > 0 or self._replacing

    @contextmanager
    def replacing(self, wait: float) -> Iterator[bool]:
        """True, with no run able to start, once no run is live within ``wait`` seconds; else False."""
        with self._changed:
            free = self._changed.wait_for(lambda: self._live == 0 and not self._replacing, timeout=wait)
            if free:
                self._replacing = True
        try:
            yield free
        finally:
            if free:
                with self._changed:
                    self._replacing = False
                    self._changed.notify_all()


_runs = ClaudeCodeRuns()


def claude_code_runs() -> ClaudeCodeRuns:
    return _runs


def _run(program: str, *args: str) -> subprocess.CompletedProcess[str]:
    options: dict[str, Any] = {}
    if sys.platform == "win32":
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    _runs.started()
    try:
        return subprocess.run([program, *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=_COMMAND_SECONDS, check=False, stdin=subprocess.DEVNULL,
                              cwd=str(claude_code_workdir()), env=claude_code_environment(), **options)
    finally:
        _runs.ended()


def parse_version(text: str) -> tuple[int, int, int] | None:
    match = _VERSION.search(str(text or ""))
    return tuple(int(part) for part in match.groups()) if match else None  # type: ignore[return-value]


def _plan_name(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text.lower().startswith("claude "):
        return text
    return _PLAN_NAMES.get(text.lower(), f"Claude {text[:1].upper()}{text[1:]}")


def check_claude_code() -> ClaudePlanStatus:
    """Ask the installed Claude Code for its version and sign-in; never reads its files."""
    if not claude_plan_offered():
        return ClaudePlanStatus("not_offered")
    program = find_claude_code()
    if not program:
        return ClaudePlanStatus("not_installed")
    try:
        answer = _run(program, "--version")
    except (OSError, subprocess.SubprocessError):
        logger.info("Claude Code didn't start to report its version", exc_info=True)
        return ClaudePlanStatus("error", detail="Claude Code didn't start.", program=program)
    version = parse_version(answer.stdout)
    if answer.returncode != 0 or version is None:
        return ClaudePlanStatus("error", detail="Claude Code didn't say which version it is.", program=program)
    shown = ".".join(str(part) for part in version)
    if version < parse_version(MINIMUM_CLAUDE_CODE_VERSION):  # type: ignore[operator]
        return ClaudePlanStatus("too_old", version=shown, program=program)
    try:
        answer = _run(program, "auth", "status")
    except (OSError, subprocess.SubprocessError):
        logger.info("Claude Code didn't answer auth status", exc_info=True)
        return ClaudePlanStatus("error", version=shown, detail="Claude Code didn't say whether it is signed in.",
                                program=program)
    try:
        report = json.loads(answer.stdout)
    except ValueError:
        report = None
    if not isinstance(report, dict) or not isinstance(report.get("loggedIn"), bool):
        return ClaudePlanStatus("error", version=shown, detail="Claude Code didn't say whether it is signed in.",
                                program=program)
    if not report["loggedIn"]:
        return ClaudePlanStatus("signed_out", version=shown, program=program)
    if report.get("authMethod") != PLAN_SIGN_IN_METHOD or report.get("apiProvider", "firstParty") != "firstParty":
        return ClaudePlanStatus(
            "signed_out", version=shown, program=program,
            detail="Claude Code is signed in without a Claude plan, so it would bill another way.",
        )
    return ClaudePlanStatus("ready", version=shown, plan=_plan_name(report.get("subscriptionType")),
                            program=program, account=_account_key(report))


def _account_key(report: Mapping[str, Any]) -> str:
    """Which sign-in ``claude auth status`` describes, as a digest of its answer (no account text is kept)."""
    return hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]


def _with_live_plan(status: ClaudePlanStatus) -> ClaudePlanStatus:
    """The plan the live session named at the last model listing, while the sign-in is the same one.

    ``claude auth status`` can name an older plan of the same Claude account (Max after a switch to Ultra);
    Claude Code's ``initialize`` names the plan its session runs on. Before any listing, auth status's stays.
    """
    if not status.ready or not status.account:
        return status
    saved = _saved_entry().get(ACCOUNT_PLAN)
    if isinstance(saved, dict) and saved.get("account") == status.account and str(saved.get("plan") or ""):
        return replace(status, plan=str(saved["plan"]))
    return status


_status_lock = threading.Lock()
_status_cache: tuple[float, ClaudePlanStatus] | None = None


def claude_plan_status(*, fresh: bool = False) -> ClaudePlanStatus:
    """``check_claude_code`` at most every few seconds; ``fresh`` asks again now."""
    global _status_cache
    with _status_lock:
        now = time.monotonic()
        if not fresh and _status_cache is not None and now - _status_cache[0] < _STATUS_SECONDS:
            return _status_cache[1]
        status = _with_live_plan(check_claude_code())
        _status_cache = (time.monotonic(), status)
        return status


def forget_claude_plan_status() -> None:
    global _status_cache
    with _status_lock:
        _status_cache = None


def sign_out_claude_code() -> bool:
    """Claude Code's own ``auth logout``, so the person can sign in to another Claude account.

    Claude Code keeps one sign-in for the person's account on this computer, so this signs out ``claude`` in
    a terminal too. Row-Bot runs the command and reads only its exit code; it never opens Claude Code's files
    or keychain entries. True when Claude Code says it signed out.
    """
    if not claude_plan_offered():
        return False
    program = find_claude_code()
    if not program:
        return False
    try:
        answer = _run(program, "auth", "logout")
    except (OSError, subprocess.SubprocessError):
        logger.info("Claude Code didn't start to sign out", exc_info=True)
        return False
    finally:
        forget_claude_plan_status()
    if answer.returncode != 0:
        logger.info("Claude Code didn't sign out (exit code %s)", answer.returncode)
        return False
    logger.info("Claude Code signed out to switch accounts")
    return True


#: Where the person fixes anything about Claude: the words of Settings › Models.
CLAUDE_PLAN_SETTINGS = "Settings › Models › Claude (your Claude plan)"
SIGNED_OUT_MESSAGE = "Claude signed you out. Sign in again to keep using your plan."


def too_old_message() -> str:
    return f"Row-Bot needs Claude Code {MINIMUM_CLAUDE_CODE_VERSION} or newer."


def unavailable_message(status: ClaudePlanStatus) -> str:
    """What a call says when Claude Code can't take it, with the one thing to do (never a terminal)."""
    if status.state == "not_offered":
        return NOT_OFFERED_MESSAGE
    if status.state == "not_installed":
        return f"Your Claude plan isn't set up. Choose Use my Claude plan in {CLAUDE_PLAN_SETTINGS}."
    if status.state == "too_old":
        return f"{too_old_message()} Update Claude Code in {CLAUDE_PLAN_SETTINGS}."
    if status.state == "signed_out":
        if status.detail:
            return f"{status.detail} Sign in with your Claude plan in {CLAUDE_PLAN_SETTINGS}."
        return f"{SIGNED_OUT_MESSAGE} Sign in in {CLAUDE_PLAN_SETTINGS}."
    return (f"Row-Bot couldn't use Claude Code: {status.detail or 'it did not answer.'} Check it in "
            f"{CLAUDE_PLAN_SETTINGS}.")


def require_claude_plan() -> ClaudePlanStatus:
    """The status of a Claude Code that can take a call, else the reason it can't."""
    status = claude_plan_status()
    if not status.ready:
        status = claude_plan_status(fresh=True)
    if status.ready:
        return status
    if status.state == "signed_out":
        from row_bot.providers.runtime import ProviderSignInRequired

        raise ProviderSignInRequired(CLAUDE_SUBSCRIPTION_PROVIDER_ID, "Claude", unavailable_message(status))
    raise ClaudePlanUnavailable(unavailable_message(status), state=status.state)


def claude_subscription_runtime_available() -> bool:
    try:
        return claude_plan_status().ready
    except Exception:
        logger.debug("Claude Code status unavailable", exc_info=True)
        return False


# ── The provider's saved settings ───────────────────────────────────────────


def _saved_entry() -> dict[str, Any]:
    from row_bot.providers.config import load_provider_config

    entry = load_provider_config().get("providers", {}).get(CLAUDE_SUBSCRIPTION_PROVIDER_ID, {})
    return dict(entry) if isinstance(entry, dict) else {}


def _set_up_again() -> bool:
    return bool(_saved_entry().get(SET_UP_AGAIN))


def claude_plan_provider_status(*, fresh: bool = False) -> dict[str, Any]:
    """The provider status card for Claude: Claude Code's state, no credential facts of any kind."""
    status = claude_plan_status(fresh=fresh)
    set_up_again = _set_up_again()
    if status.ready and set_up_again:
        _clear_set_up_again()
    return {
        "provider_id": CLAUDE_SUBSCRIPTION_PROVIDER_ID,
        "configured": status.ready,
        "runtime_enabled": status.ready,
        "source": "claude_code" if status.state != "not_installed" else "",
        "plan_type": status.plan,
        "cli_installed": status.state != "not_installed",
        "cli_version": status.version,
        "claude_plan": status.to_json(set_up_again=set_up_again, signed_in_before=signed_in_before()),
        "last_error": "" if status.ready else unavailable_message(status),
    }


def signed_in_before() -> bool:
    """The person used Claude here: signed in to it in Row-Bot, or a Claude reply ran here. Its models listed by
    themselves (this computer's Claude Code was signed in) don't count (S6). A file read, no Claude Code run."""
    return _saved_entry().get(SIGNED_IN_HERE) is True or bool(reported_context_windows())


def note_signed_in_here() -> None:
    """The person signed in to Claude in Row-Bot: from now on a signed-out Claude Code is a problem to say."""
    from row_bot.providers.config import update_provider_config

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.setdefault("providers", {}).setdefault(CLAUDE_SUBSCRIPTION_PROVIDER_ID, {})
        entry["provider_id"] = CLAUDE_SUBSCRIPTION_PROVIDER_ID
        entry[SIGNED_IN_HERE] = True

    update_provider_config(_update)


def _clear_set_up_again() -> None:
    from row_bot.providers.config import update_provider_config

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.get("providers", {}).get(CLAUDE_SUBSCRIPTION_PROVIDER_ID)
        if isinstance(entry, dict):
            entry.pop(SET_UP_AGAIN, None)

    try:
        update_provider_config(_update)
    except Exception:
        logger.debug("Could not clear Claude's set-up-again note", exc_info=True)


# Keys only the old Claude sign-in (Row-Bot's own OAuth, or a reference to Claude Code's credential file) wrote.
_OLD_SIGN_IN_KEYS = ("oauth_bundle_ref", "oauth_bundle_previous", "oauth_bundle_command", "auth_method",
                     "fingerprint", "expires_at", "external_reference_exists", "external_reference_path_hash",
                     "last_runtime_probe", "subscription_options_command", "subscription_probe_command")


def retire_old_claude_sign_in() -> bool:
    """Once, on upgrade: delete the Claude tokens the old sign-in left (keychain and files) and its settings.

    A profile that had it set up is told, once in Settings, to set Claude up again. True when there was
    anything to retire.
    """
    entry = _saved_entry()
    if not any(key in entry for key in _OLD_SIGN_IN_KEYS) and entry.get("source") not in {"external_cli",
                                                                                       "oauth_pkce"}:
        return False
    from row_bot.providers.auth_store import forget_provider_oauth_credentials

    had_setup = bool(entry.get("configured") or entry.get("oauth_bundle_ref")
                     or entry.get("source") in {"external_cli", "oauth_pkce"})
    replacement: dict[str, Any] = {"provider_id": CLAUDE_SUBSCRIPTION_PROVIDER_ID}
    if had_setup:
        replacement[SET_UP_AGAIN] = True
    stored = forget_provider_oauth_credentials(CLAUDE_SUBSCRIPTION_PROVIDER_ID, entry=replacement)
    logger.info("Retired the old Claude sign-in (stored tokens deleted: %s)", stored)
    return True


# ── Models: Claude Code's own list ──────────────────────────────────────────


_CONTEXT_WINDOWS = "context_windows"


def reported_context_windows() -> dict[str, int]:
    """The context windows Claude Code reported running each model with, by the name Row-Bot asked for."""
    saved = _saved_entry().get(_CONTEXT_WINDOWS)
    return {str(name): value for name, value in saved.items() if type(value) is int and value > 0} \
        if isinstance(saved, dict) else {}


def remember_context_window(model_id: str, window: int) -> None:
    """Claude Code's reply named the context window it ran ``model_id`` with: that is its size from now on.

    A change refreshes the model list in the background, so every picker and the reading limit show it.
    """
    if not model_id or type(window) is not int or window <= 0 or reported_context_windows().get(model_id) == window:
        return
    from row_bot.providers.config import update_provider_config

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.setdefault("providers", {}).setdefault(CLAUDE_SUBSCRIPTION_PROVIDER_ID, {})
        windows = entry.get(_CONTEXT_WINDOWS) if isinstance(entry.get(_CONTEXT_WINDOWS), dict) else {}
        entry[_CONTEXT_WINDOWS] = {**windows, model_id: window}

    update_provider_config(_update)
    logger.info("Claude Code runs %s with a %d-token context", model_id, window)
    try:
        from row_bot.providers.model_catalog_cache import start_model_catalog_refresh_background

        start_model_catalog_refresh_background(reason="claude_context", provider_id=CLAUDE_SUBSCRIPTION_PROVIDER_ID,
                                               force=True, follow_up=True)
    except Exception:
        logger.debug("Could not refresh the Claude plan model list", exc_info=True)


def _model_info(
    model_id: str,
    *,
    display_name: str = "",
    efforts: tuple[str, ...] | None = None,
    adaptive: bool = True,
    source: str = "claude_code_models",
) -> ModelInfo:
    from row_bot.models import _catalog_or_heuristic
    from row_bot.providers.reasoning import ReasoningCapabilities, reasoning_metadata_for_catalog

    # The size Claude Code last reported running the model with; before any reply, "[1m]", then
    # models.dev's and Row-Bot's own Claude sizes; else unknown. The name alone read as 200K and
    # blocked a long Opus chat, though Claude Code 2.1.322 runs every Claude 5 model at 1M (I33).
    context = (reported_context_windows().get(model_id)
               or (1_000_000 if model_id.endswith("[1m]") else 0)
               or _catalog_or_heuristic(CLAUDE_SUBSCRIPTION_PROVIDER_ID, model_id))
    if efforts is None:
        reasoning = reasoning_metadata_for_catalog(CLAUDE_SUBSCRIPTION_PROVIDER_ID, model_id.removesuffix("[1m]"), {})
    elif efforts:
        reasoning = ReasoningCapabilities(
            supported_efforts=efforts, thinking_mode="adaptive" if adaptive else "none",
            source="claude_code_models", request_style="anthropic",
        ).to_json()
    else:
        reasoning = None
    return ModelInfo(
        provider_id=CLAUDE_SUBSCRIPTION_PROVIDER_ID,
        model_id=model_id,
        display_name=display_name or model_id,
        context_window=context,
        transport=TransportMode.ANTHROPIC_MESSAGES,
        capabilities=frozenset({"text", "chat", "streaming", "tool_calling", "vision"}),
        input_modalities=frozenset({ModelModality.TEXT.value, ModelModality.IMAGE.value}),
        output_modalities=frozenset({ModelModality.TEXT.value}),
        tasks=frozenset({ModelTask.CHAT.value}),
        tool_calling=True,
        streaming=True,
        endpoint_compatibility=frozenset({TransportMode.ANTHROPIC_MESSAGES}),
        source_confidence=source,
        risk_label="subscription",
        source=source,
        reasoning=reasoning,
    )


def model_infos_from_initialize(models: Any) -> list[ModelInfo]:
    """Claude models from the model list in Claude Code's ``initialize`` answer.

    A row names its exact model in ``resolvedModel``; a row without one, or an alias of a model already
    listed (``default``), is skipped so every saved choice names one exact model. A row whose ``value``
    asks for the model's 1M context (Claude Code 2.1.322 lists Fable as ``claude-fable-5-1[1m]`` resolved to
    ``claude-fable-5-1``) keeps that ``[1m]``: it is what Claude Code runs, and how its context is known.
    """
    infos: list[ModelInfo] = []
    seen: set[str] = set()
    for row in models if isinstance(models, list) else []:
        if not isinstance(row, dict):
            continue
        model_id = str(row.get("resolvedModel") or "").strip()
        if model_id and str(row.get("value") or "").strip().endswith("[1m]") and not model_id.endswith("[1m]"):
            model_id = f"{model_id}[1m]"
        if not model_id or not re.fullmatch(r"[A-Za-z0-9._\-\[\]]{1,128}", model_id) or model_id in seen:
            continue
        seen.add(model_id)
        described = str(row.get("description") or "").split("·")[0].strip()
        name = described or str(row.get("displayName") or "").strip() or model_id
        efforts = row.get("supportedEffortLevels") if row.get("supportsEffort") else []
        infos.append(_model_info(
            model_id,
            display_name=name if name.lower().startswith("claude") else f"Claude {name}",
            efforts=tuple(str(item) for item in efforts if isinstance(item, str)) if isinstance(efforts, list) else (),
            adaptive=bool(row.get("supportsAdaptiveThinking")),
        ))
    return infos


def discover_claude_plan_models() -> list[ModelInfo]:
    """Claude Code's model list, from its ``initialize`` answer; no message is sent to any model.

    The same answer names the plan this sign-in's session runs on, kept for the label (``_with_live_plan``).
    """
    from row_bot.providers.transports.claude_plan_cli import initialize_claude_code

    status = claude_plan_status()
    if not status.ready:
        return []
    answer = initialize_claude_code(status.program)
    account = answer.get("account")
    plan = _plan_name(account.get("subscriptionType")) if isinstance(account, dict) else ""
    if plan and status.account:
        _save_account_plan(status.account, plan)
    return model_infos_from_initialize(answer.get("models"))


def _save_account_plan(account: str, plan: str) -> None:
    from row_bot.providers.config import update_provider_config

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.setdefault("providers", {}).setdefault(CLAUDE_SUBSCRIPTION_PROVIDER_ID, {})
        entry["provider_id"] = CLAUDE_SUBSCRIPTION_PROVIDER_ID
        entry[ACCOUNT_PLAN] = {"account": account, "plan": plan}

    try:
        update_provider_config(_update)
    except Exception:
        logger.debug("Could not keep the plan Claude Code named", exc_info=True)
        return
    forget_claude_plan_status()


def _cache_row(info: ModelInfo) -> dict[str, Any]:
    return {"id": info.model_id, "display_name": info.display_name,
            "reasoning": dict(info.reasoning) if info.reasoning else None}


def _save_catalog_cache(infos: list[ModelInfo]) -> None:
    from row_bot.providers.config import update_provider_config

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.setdefault("providers", {}).setdefault(CLAUDE_SUBSCRIPTION_PROVIDER_ID, {})
        entry["provider_id"] = CLAUDE_SUBSCRIPTION_PROVIDER_ID
        entry["catalog_cache"] = {"fetched_at": datetime.now(timezone.utc).isoformat(),
                                  "models": [_cache_row(info) for info in infos]}

    update_provider_config(_update)


def _load_catalog_cache() -> list[ModelInfo]:
    cache = _saved_entry().get("catalog_cache")
    rows = cache.get("models") if isinstance(cache, dict) else None
    infos: list[ModelInfo] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not str(row.get("id") or "").strip():
            continue
        info = _model_info(str(row["id"]), display_name=str(row.get("display_name") or ""), efforts=())
        if isinstance(row.get("reasoning"), dict):
            info = replace(info, reasoning=dict(row["reasoning"]))
        infos.append(info)
    return infos


def list_claude_subscription_model_infos(*, force_refresh: bool = False) -> list[ModelInfo]:
    """The Claude models this plan offers: asked of Claude Code on a refresh, else the last list it gave."""
    if force_refresh:
        try:
            infos = discover_claude_plan_models()
        except Exception as exc:
            logger.warning("Claude Code didn't list its models: %s", exc)
            infos = []
        if infos:
            _save_catalog_cache(infos)
            return infos
    return _load_catalog_cache()


def list_claude_subscription_model_infos_for_status() -> list[ModelInfo]:
    """The last model list Claude Code gave, without starting it."""
    return _load_catalog_cache()


def claude_plan_model_info(model_id: str) -> ModelInfo | None:
    """A Claude model's facts: from Claude Code's list, else a Claude model as Claude Code takes any.

    A chat saved on a model the list no longer names keeps its choice; Claude Code says itself if the plan
    can't use it.
    """
    for info in _load_catalog_cache():
        if info.model_id == model_id:
            return info
    if re.fullmatch(r"claude-[A-Za-z0-9._\-]{1,120}(\[1m\])?", str(model_id or "")):
        return _model_info(model_id, display_name=model_id)
    return None
