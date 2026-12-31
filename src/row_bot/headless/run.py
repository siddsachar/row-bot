"""One headless run: the model, one conversation, the answers nobody is there to give, and the files it leaves.

Imported only after :func:`row_bot.headless.cli.prepare_process` has chosen the data folder. The task is sent
as one message on a new conversation, as the app sends it (``agent.stream_agent`` with every tool a fresh
profile has on), and the one follow-up the app would start after it runs too (it carries on a reply that
stopped on its next step, or checks files the reply says it saved). A wait the model set (``wait_for``: a
background job to finish, a time to come) starts its turn when it ends, as in the app, and the run waits for it
within its ``--timeout``. Nobody is there to answer what stops for a person, so:

- an action that needs approval is refused, as when the person says no, and the run goes on; its result says
  no person is available to approve it (``approval_gate.NO_PERSON_REFUSAL``). Under ``auto`` the reviewer
  decides first and only what it would ask the person about is refused;
- a question to the person (``ask_person``) is answered that no person is there to answer, so the agent goes
  on with its recommended option;
- the round ceiling's wrap-up and the app's carry-on follow-up use their headless lines;
- a commit the task asks for, which Git refuses for want of a name, is made in Row-Bot's (``commit_name``).

Those lines (:func:`harness_text`, reviewed by Learning) are the only model-visible text a run adds, and
the output files carry them with their hash. Nothing here weakens a check: shell classification, the sandbox,
MCP safety and the approval levels decide as in the app.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from row_bot import file_replace
from row_bot.cancellation import CancellationScope
from row_bot.headless import stopping
from row_bot.headless.cli import (
    API_STYLES,
    EXIT_BUDGET,
    EXIT_DONE,
    EXIT_ERROR,
    EXIT_PROVIDER,
    EXIT_REFUSED,
    EXIT_USAGE,
    RunOptions,
    UsageError,
)
from row_bot.providers.stop_reason import WITHDRAWN

logger = logging.getLogger(__name__)

SUMMARY_SCHEMA = "row-bot-run-summary/1"
RUN_ENDPOINT_ID = "row-bot-run"
FOLDER_IN_USE = "Quit Row-Bot (or stop its server) before a run uses this data folder."
#: Answers to waiting approvals and questions one turn may need before the run gives up on it.
MAX_ANSWERS = 50
#: How often a run looks whether a wait the model set has ended.
WAIT_POLL_SECONDS = 2.0
# Tool groups a run doesn't offer: it has no chat to show finals in, and offering present cost a round in 9
# Terminal-Bench trials (T7).
NOT_IN_A_RUN = frozenset({"presentation"})
# How long a run waits at its end for the video of a recording its task left running.
SAVE_SECONDS = 15.0
# How long a run tries to delete its throwaway data folder while something has a file in it open, and with a thread
# of its own still busy, which may never let go.
FORGET_SECONDS = 5.0
BUSY_FORGET_SECONDS = 1.0
_EXIT_BY_STATUS = {"done": EXIT_DONE, "refused": EXIT_REFUSED, "budget": EXIT_BUDGET,
                   "provider_error": EXIT_PROVIDER, "usage_error": EXIT_USAGE, "error": EXIT_ERROR}


@dataclass
class RunResult:
    """What a run did: its status (``done``, ``refused``, ``budget``, ``provider_error``, ``usage_error`` or
    ``error``), why, its final answer, and the actions and questions nobody could answer."""

    status: str = "error"
    reason: str = ""
    answer: str = ""
    last_reply: str = ""
    model: str = ""
    turns: int = 0
    tool_calls: int = 0
    # A thread of the run is still busy after it (it didn't stop in time, or a file is still being written).
    left_busy: bool = False
    refused_actions: list[dict[str, str]] = field(default_factory=list)
    unanswered_questions: int = 0
    prompts: list[str] = field(default_factory=list)
    # The waits the model set, as each ended: ``happened`` or ``ran_out`` (each started a turn), or
    # ``timed_out`` (the run's --timeout came first).
    waits: list[dict[str, str]] = field(default_factory=list)
    # Whether the finished work was checked against the task before the answer went out, and in how many steps.
    final_check: dict[str, Any] = field(default_factory=lambda: {"ran": False, "steps": 0})
    # The stand-in name and address on a commit the run made where Git had none (``commit_name``), else empty.
    commit_identity: dict[str, str] = field(default_factory=dict)

    @property
    def exit_code(self) -> int:
        return _EXIT_BY_STATUS.get(self.status, EXIT_ERROR)

    def stop(self, status: str, reason: str) -> None:
        if self.status in {"running", "done", "refused"}:
            self.status, self.reason = status, str(reason)[:1000]


def run(options: RunOptions, *, data_dir: Path, throwaway: bool) -> RunResult:
    """Run the task to its end, or until a signal stops it, and write the output files with what it did; the result
    (its ``exit_code`` is the process's). The task runs on a thread of its own (:mod:`row_bot.headless.stopping`)."""

    from row_bot.data_folder_lock import FolderInUse, alone

    started = time.time()
    result = RunResult(status="running")
    log = _file_log(options.output_dir)
    thread_id = ""
    written = True
    scope = CancellationScope()
    signals = stopping.Signals()

    def task() -> None:
        nonlocal thread_id
        try:
            model_ref = _setup(options, data_dir)
            result.model = model_ref
            from row_bot.application.data_stores import open_data_stores
            open_data_stores()  # as the app's start-up does: some readers open threads.db directly
            thread_id = _new_conversation(model_ref, options)
            drive(thread_id, model_ref, options, result, scope)
        except UsageError as exc:
            result.stop("usage_error", str(exc))
        except BaseException as exc:  # noqa: BLE001 - recorded; the exit code says it
            logger.exception("row-bot run failed")
            result.stop("error", f"{type(exc).__name__}: {exc}")

    def stopped() -> None:
        logger.warning("row-bot run was stopped by %s; writing what it did so far", signals.name())
        if result.status == "running":  # Else it ended by itself at that moment.
            result.stop("budget", f"the run was stopped from outside ({signals.name()}) before it finished")

    def write() -> None:
        try:
            _write_outputs(options, result, thread_id, started, throwaway)
        except Exception as exc:  # noqa: BLE001 - the run's answer is still printed
            logger.exception("row-bot run couldn't write its output files")
            result.stop("error", f"the output files weren't written: {type(exc).__name__}: {exc}")

    try:
        with alone(data_dir, message=FOLDER_IN_USE), signals.listening():
            if not stopping.run_until_stopped(task, signals, stopped, lambda: scope.cancel("stopped")):
                result.left_busy = True
                logger.warning("Something the run was doing didn't stop in time; its files are written without it")
            if options.output_dir is not None:
                written = stopping.run_within(stopping.WRITE_SECONDS, write, "row-bot-run-write")
                if not written:
                    result.left_busy = True
                    late = f"the output files weren't written in {stopping.WRITE_SECONDS:g} seconds"
                    result.stop("error", late)
                    _say(late)
            signals.ctrl_c_interrupts_again()  # It skips the wait for a recording.
            try:
                _save_recordings(throwaway, started)
            except (Exception, KeyboardInterrupt):  # noqa: BLE001 - the run's result stands
                logger.warning("A recording the run started may not be saved", exc_info=True)
    except FolderInUse as exc:
        result.stop("usage_error", str(exc))
    finally:
        # A server the task started keeps running after the run, for whatever checks the task next.
        processes = sys.modules.get("row_bot.background_processes")
        if processes is not None and (left := processes.release_running()):
            logger.info("%d background process(es) the run started keep running after it", left)
        # A sandbox it started stops with it, as when Row-Bot quits: nobody else can use or stop it.
        sandboxes = sys.modules.get("row_bot.sandboxes")
        if sandboxes is not None:
            try:
                sandboxes.stop_all()
            except Exception:  # noqa: BLE001 - the run's result stands
                logger.warning("A sandbox the run started may still be running", exc_info=True)
        if log is not None and not written:  # Not closed: the folder it is in may hang too.
            logging.getLogger().removeHandler(log)
        if throwaway:
            _forget(data_dir, BUSY_FORGET_SECONDS if result.left_busy else FORGET_SECONDS)
        if log is not None and written:
            logging.getLogger().removeHandler(log)
            log.close()
    return result


def _save_recordings(throwaway: bool, since: float) -> None:
    """A recording the task left running stops, and its video is saved before the process and its browser go, as
    when Row-Bot quits. Bounded, and Ctrl+C skips the wait: the run's outputs are written, and its result stands."""
    recordings = sys.modules.get("row_bot.recordings")
    if recordings is None:
        return
    if left := recordings.stop_running():
        _wait_for_videos(recordings, left, throwaway)
    # Every recording of this run whose video isn't in its chat, one that ended before the run did included.
    for record in recordings.list_recordings():
        if record.status == "failed" and record.problem != "nothing_recorded" and (record.ended_at or 0) >= since:
            kept = ", ".join(str(video) for video in recordings.kept_videos(record))
            _say("a recording couldn't be saved to its chat" + (
                "" if not kept else "; it goes with the run's throwaway data folder" if throwaway else
                f". Its video is kept: {kept}"))


def _wait_for_videos(recordings: Any, left: list, throwaway: bool) -> None:
    _say(f"saving {_recordings(len(left))} the task left running, {SAVE_SECONDS:g} seconds at most (Ctrl+C to skip)")
    unsaved = left
    deadline = time.monotonic() + SAVE_SECONDS
    try:
        while (unsaved := [record for record in unsaved if not recordings.wait(record, 0)]) \
                and time.monotonic() < deadline:
            recordings.wait(unsaved[0], 0.2)  # In short waits: on Windows Ctrl+C isn't seen during one.
    except KeyboardInterrupt:
        unsaved = [record for record in left if not recordings.wait(record, 0)]
    for record in unsaved:
        _say("a recording wasn't saved" + (
            ": it goes with the run's throwaway data folder" if throwaway else
            f" in time. Its unfinished file, which may not play, is kept: {recordings.working_path(record)}"))


def _recordings(count: int) -> str:
    return "a recording" if count == 1 else f"{count} recordings"


def _say(line: str) -> None:
    """On stderr, as the command says how a run ended: stdout has the answer to itself."""
    print(f"row-bot run: {line}", file=sys.stderr, flush=True)


def _forget(data_dir: Path, seconds: float) -> None:
    """Delete the throwaway data folder. Windows keeps a file something has open: what this process has open is
    closed first, and what is left is tried again for *seconds* at most; a stop signal ends that wait. A folder that
    stays is named, as it holds the run's chat."""

    signals = stopping.Signals()
    over = threading.Event()

    def forget() -> None:
        stopping.run_within(seconds / 2, _let_go, "row-bot-run-let-go", signals)
        while True:
            shutil.rmtree(data_dir, ignore_errors=True)
            if not data_dir.exists() or signals.heard or over.wait(0.1):
                return

    with signals.listening():
        stopping.run_within(seconds, forget, "row-bot-run-forget")
    over.set()
    if data_dir.exists():
        left = [str(Path(folder, name).relative_to(data_dir)) for folder, _, names in os.walk(data_dir) for name in names]
        logger.info("The run's throwaway data folder wasn't deleted: %s (%s)", data_dir, ", ".join(left[:10]))
        _say(f"this run's throwaway data folder wasn't deleted, and it holds its chat. Delete it yourself: {data_dir}")


def _let_go() -> None:
    """Close what this process has open in the data folder. The activity log's last rows are written first (its own
    thread writes them, one for a command that was just stopped too), and the browser, the slowest, goes last."""

    for name, close in (("activity_log", lambda module: module.flush(1.0)),
                        ("background_processes", lambda module: module.close_logs()),
                        ("threads", lambda module: module.conn.close()),
                        ("tools.browser_tool", lambda module: module.get_session_manager().kill_all())):
        module = sys.modules.get(f"row_bot.{name}")
        if module is not None:
            try:
                close(module)
            except Exception:  # noqa: BLE001 - the folder goes all the same, or what is left with it
                logger.debug("%s didn't close", name, exc_info=True)


# ── Set-up ───────────────────────────────────────────────────────────────────


def _setup(options: RunOptions, data_dir: Path) -> str:
    """Row-Bot loaded on the run's data folder, with the model and the limits; the model ref."""

    from row_bot import secret_store

    # Keys this process is handed live and die with it: never in the OS keychain or a file.
    secret_store.use_memory_backend()
    from row_bot import data_paths, learning
    from row_bot.environment_secrets import keep_environment_private, take_secret

    if Path(data_paths.get_row_bot_data_dir()).resolve() != data_dir.resolve():
        raise RuntimeError("Row-Bot was loaded on another data folder before the run chose its own")
    if learning.is_enabled():
        raise UsageError("Learning is on in this data folder, and a headless run is never recorded: "
                         "pause Learning there, or leave out --data-dir for a throwaway folder")
    try:
        keep_environment_private()
    except OSError as exc:
        logger.warning("This process's environment stays readable by its own user's programs: %s", exc)
    key = take_secret(options.api_key_env) if options.api_key_env else None
    if options.api_key_env and key is None:
        raise UsageError(f"the environment variable {options.api_key_env} (--api-key-env) is empty")

    import row_bot.agent  # noqa: F401 - loads the runtime before the settings below
    from row_bot import agent_settings, models
    from row_bot.providers import runtime
    from row_bot.tools import registry

    model_ref = _endpoint_model(options, key) if options.base_url else _provider_model(options.model, key)
    models.adopt_saved_default(model_ref)
    if options.context_window:
        _set_context_window(model_ref, options.context_window)
    runtime.limit_reply_tokens(options.max_output_tokens)
    agent_settings.limit_rounds(options.max_rounds)
    registry.set_tool_config("filesystem", "workspace_root", str(options.workspace))
    return model_ref


def _endpoint_model(options: RunOptions, key: str | None) -> str:
    """The endpoint at ``--base-url`` as this data folder's own custom endpoint, and its model's ref. With
    ``--sees-images`` its model is shown pictures, and they go to no other model."""

    from row_bot.providers import backup, custom
    from row_bot.providers.selection import model_ref
    from row_bot.vision_runtime import get_vision_service

    endpoint: dict[str, Any] = {
        "id": RUN_ENDPOINT_ID, "name": "row-bot run", "base_url": options.base_url,
        "transport": API_STYLES[options.api_style], "auth_required": bool(key), "api_key": key or "",
        "capability_probe": False,
    }
    if options.reasoning_effort:
        endpoint["reasoning_effort"] = options.reasoning_effort
    # What an earlier run in this data folder stated stays, but only this run's flag says its model sees images.
    earlier = (custom.get_custom_endpoint(RUN_ENDPOINT_ID) or {}).get("manual_capabilities") or {}
    stated = {name: value for name, value in earlier.items() if name != "vision"}
    if options.context_window:
        stated["context_window"] = options.context_window
    if options.sees_images:
        stated["vision"] = True
        # A named data folder can have a Vision model, a way to watch videos or a backup model of its own.
        get_vision_service().only_chat_model = True
        backup.off_in_this_process = True
    if stated or earlier:
        endpoint["manual_capabilities"] = stated
    custom.save_custom_endpoint(endpoint)
    custom.declare_endpoint_model(RUN_ENDPOINT_ID, options.model)
    return model_ref(custom.custom_provider_id(RUN_ENDPOINT_ID), options.model)


def _provider_model(text: str, key: str | None) -> str:
    """A configured provider's model (``provider:model`` or ``model:provider:model``) and its key, if any."""

    from row_bot import models
    from row_bot.environment_secrets import take_secret
    from row_bot.providers.auth_store import PROVIDER_API_KEY_ENV, replace_provider_api_key
    from row_bot.providers.catalog import get_provider_definition
    from row_bot.providers.selection import model_ref, parse_model_ref

    parsed = parse_model_ref(text if text.startswith("model:") else f"model:{text}")
    if parsed is None:
        raise UsageError("--model is provider:model (ollama:qwen3:8b), or use --base-url with the model's name")
    provider, model = parsed
    if get_provider_definition(provider) is None:
        raise UsageError(f"{provider} is not a provider here; use --base-url for an endpoint of your own")
    if key is None and provider in PROVIDER_API_KEY_ENV:
        key = take_secret(PROVIDER_API_KEY_ENV[provider])  # the provider's own variable, kept from commands
    if key:
        replace_provider_api_key(provider, key)
    try:
        if provider == "ollama":
            from row_bot.providers.model_catalog_cache import refresh_model_catalog_cache

            refresh_model_catalog_cache(reason="row-bot run", force=True, provider_id="ollama")
        else:
            models.refresh_cloud_provider_models(provider)
    except Exception as exc:  # noqa: BLE001 - the first turn's readiness error says the rest
        logger.warning("The %s model list wasn't refreshed: %s", provider, type(exc).__name__)
    return model_ref(provider, model)


def _set_context_window(model_ref: str, tokens: int) -> None:
    from row_bot import models
    from row_bot.providers.selection import parse_model_ref

    provider, model = parse_model_ref(model_ref) or ("", "")
    try:
        if provider == "ollama":
            # Only the window: the model's other settings (Thinking, reply limit, sampling) stay as saved.
            models.save_person_local_model_context("ollama", model, tokens)
        else:
            models.set_cloud_context_size(tokens)
    except ValueError as exc:
        if str(exc) == "learning_model":
            raise UsageError("--context-window: Learning's personal models read the window they were trained "
                             "at") from None
        raise UsageError(f"--context-window: {exc}") from None


def _new_conversation(model_ref: str, options: RunOptions) -> str:
    from row_bot import threads

    thread_id = f"run_{uuid.uuid4().hex[:12]}"
    threads.create_thread("row-bot run", thread_id=thread_id, approval_mode=options.approval_mode,
                          model_override=model_ref, seed_default_skills=False)
    if options.reasoning_effort:
        threads.set_thread_reasoning_selection(thread_id, model_ref,
                                               {"kind": "effort", "effort": options.reasoning_effort})
    return thread_id


# ── The turns ────────────────────────────────────────────────────────────────


def drive(thread_id: str, model_ref: str, options: RunOptions, result: RunResult | None = None,
          scope: CancellationScope | None = None) -> RunResult:
    """Run the task on the conversation *thread_id*: its turn, then the follow-up the app would start after it,
    if any, and the turn of each wait it sets once that wait ends, answering what waits for a person as nobody
    can. The settled result. Unlike the app, a reply that stops on its next step again after a carry-on that used
    tools gets another, when the stop check says a clear YES (``MAX_CARRY_ONS`` in all); a file check stays once.
    Cancelling *scope* ends it early; who does so says why in *result* first."""

    import row_bot.agent as agent
    from row_bot import waits
    from row_bot.cancellation import use_cancellation_scope
    from row_bot.prompts import for_a_command_line_run
    from row_bot.application.conversation_followups import MAX_CARRY_ONS, followup_after, stopped_on_next_step
    from row_bot.headless import commit_name
    from row_bot.tools import registry
    from row_bot.tools.approval_gate import nobody_to_ask
    from row_bot.tools.shell_tool import waits_end_by

    tools = [tool.name for tool in registry.get_enabled_tools() if tool.name not in NOT_IN_A_RUN]
    # As a chat's Stop does, --timeout ends what is going on at that moment too: a request the model hasn't answered
    # (one that never would be held the run for over an hour), a command it waits for (U52).
    scope = scope if scope is not None else CancellationScope()
    stop = scope.stop_event
    ran_out = f"the run's --timeout of {options.timeout or 0:g} seconds ran out"
    timer = threading.Timer(options.timeout, lambda: scope.cancel("time_limit")) if options.timeout else None
    if timer is not None:
        timer.daemon = True
        timer.start()
    result = result if result is not None else RunResult(status="running")
    prompt: str | None = options.task
    carry_ons = 0
    try:
        with (use_cancellation_scope(scope), nobody_to_ask(), waits_end_by(options.timeout),
              for_a_command_line_run(),
              commit_name.for_the_task(options.task, options.approval_mode, result.commit_identity)):
            while prompt is not None and result.status == "running":
                result.turns += 1
                result.last_reply = ""
                result.prompts.append(prompt)
                tools_before = result.tool_calls
                config = {"configurable": {
                    "thread_id": thread_id, "model_override": model_ref, "runtime_mode": "agent",
                    "runtime_surface": "normal_chat", "approval_mode": options.approval_mode,
                    "generation_id": uuid.uuid4().hex, "headless": True,
                }}
                events: Iterable[tuple[str, Any]] = agent.stream_agent(prompt, tools, config, stop_event=stop)
                for _ in range(MAX_ANSWERS):
                    waiting = _consume(events, result)
                    if not waiting or result.status != "running" or stop.is_set():
                        break
                    events = _answer(agent, tools, config, waiting, result, stop)
                else:
                    result.stop("refused", f"the turn still waited for a person after {MAX_ANSWERS} answers")
                if stop.is_set():
                    result.stop("budget", ran_out)
                if result.status != "running":
                    break
                again = result.turns > 1
                followup, owed = None, False
                if not _awaited(thread_id):  # A wait the model set carries on in its own turn.
                    if again and (result.tool_calls == tools_before or carry_ons >= MAX_CARRY_ONS):
                        # A follow-up that ran nothing didn't take; the cap is a backstop. Say if work is still owed.
                        owed = stopped_on_next_step(result.last_reply or result.answer)
                    else:
                        followup = followup_after(thread_id, result.answer, model_ref, headless=True, strict=again,
                                                  last_reply=result.last_reply)
                        if followup is not None and again and not followup.check_reply:
                            followup = None  # A file check, once per run.
                if followup is not None:
                    carry_ons += 1
                    prompt = followup.prompt
                    continue
                # A wait the model set (a background job to finish, a time to come) starts its turn when it ends,
                # as the app's ticker would start it: the run waits for it, within its --timeout.
                prompt = _when_a_wait_ends(thread_id, stop, result)
                if result.status != "running":  # Stopped from outside while it waited.
                    break
                if prompt is None and stop.is_set() and (awaited := _awaited(thread_id)):
                    for record in awaited:
                        waits.stop(record["id"], by="row-bot")
                        result.waits.append({"label": record["label"], "outcome": "timed_out"})
                    labels = "; ".join(f"“{record['label']}”" for record in awaited)
                    result.stop("budget", f"{ran_out} while it waited for {labels}")
                elif prompt is None and owed:
                    result.reason = (f"stopped after {carry_ons} carry-on(s); the last reply still says what it "
                                     "would do next")
    finally:
        if timer is not None:
            timer.cancel()
    if result.status == "running" and result.refused_actions:
        result.status = "refused"
        result.reason = (f"{len(result.refused_actions)} action(s) needed approval that nobody could give "
                         f"(--approval {options.approval}), so they did not run")
    elif result.status == "running":
        result.status = "done"
    return result


def _awaited(thread_id: str) -> list[dict[str, Any]]:
    """The conversation's waits the run waits for: a watch reports changes for a day, so it isn't one."""
    from row_bot import waits

    return [record for record in waits.waiting(thread_id) if record["kind"] != "watch"]


def _when_a_wait_ends(thread_id: str, stop: threading.Event, result: RunResult) -> str | None:
    """The prompt of the turn the conversation's first wait to end starts (the wait recorded in *result*), looked
    for every few seconds; None when nothing is waited for, or once *stop* is set."""
    from row_bot import waits

    while _awaited(thread_id):
        ended = waits.next_turn(thread_id)
        if ended is not None:
            prompt, record = ended
            result.waits.append({"label": record["label"],
                                 "outcome": "ran_out" if record["status"] == "ran_out" else "happened"})
            return prompt
        if stop.wait(WAIT_POLL_SECONDS):
            return None
    return None


def _consume(events: Iterable[tuple[str, Any]], result: RunResult) -> list[dict[str, Any]]:
    """Read one stream to its end: the answer, a stop, and what waits for a person."""

    waiting: list[dict[str, Any]] = []
    for kind, payload in events:
        if kind == "token":
            result.last_reply += str(payload or "")
        elif kind == "tool_done" or (kind == "provider_refusal" and payload.get("code") == WITHDRAWN):
            result.last_reply = ""
        elif kind == "done":
            result.answer = str(payload or "")
        elif kind == "error":
            result.stop("provider_error", str(payload or "the model call failed"))
        elif kind == "terminal":
            reason = payload.get("terminal_reason") if isinstance(payload, dict) else ""
            result.stop("budget", "the turn reached its round ceiling" if reason == "budget_exhausted"
                        else "the turn stopped repeating the same action" if reason == "no_progress"
                        else f"the turn stopped ({reason or 'terminal'})")
        elif kind == "interrupt":
            waiting.extend(item for item in (payload or []) if isinstance(item, dict))
        elif kind == "tool_call":
            result.last_reply = ""
            result.tool_calls += 1
            if result.final_check["ran"]:
                result.final_check["steps"] += 1
        elif kind == "final_check":
            result.final_check = {"ran": True, "steps": 0}
    return waiting


def _answer(agent: Any, tools: list[str], config: dict[str, Any], waiting: list[dict[str, Any]],
            result: RunResult, stop: threading.Event) -> Iterable[tuple[str, Any]]:
    """Resume a turn that waits for a person: its question first (nobody answered), else its approvals (no).
    The resumed turn keeps the run's *stop* (its --timeout, T23), as the turn it resumes had it."""

    from row_bot import questions

    # The model reads the headless lines Learning reviewed (harness_text): a refusal says no person is available
    # to approve it, a question that no person is there to answer. A headless line in the turn context was
    # turned down; any such line needs its own A/B first.
    if any(questions.is_question(item) for item in waiting):
        result.unanswered_questions += 1
        return agent.resume_stream_agent(tools, config, False,
                                         resume_values=questions.resume_values(waiting, questions.no_person()),
                                         stop_event=stop)
    for item in waiting:
        result.refused_actions.append({"tool": str(item.get("tool") or item.get("tool_name") or ""),
                                       "what": str(item.get("description") or item.get("summary") or "")[:300]})
    ids = [str(item["__interrupt_id"]) for item in waiting if item.get("__interrupt_id")]
    return agent.resume_stream_agent(tools, config, False, interrupt_ids=ids or None, stop_event=stop)


# ── Output ───────────────────────────────────────────────────────────────────


def _file_log(output_dir: Path | None) -> logging.Handler | None:
    if output_dir is None:
        return None
    output_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(output_dir / "row-bot.log", encoding="utf-8")
    from row_bot.log_redaction import protect, quiet_libraries

    protect(handler)
    quiet_libraries()  # As in the app: a request's address can hold the words searched.
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    return handler


def harness_text() -> dict[str, Any]:
    """The headless lines the model may read in a run (Learning reviewed them), with their SHA-256, so a published
    result says which harness text it used."""

    import hashlib

    from row_bot import questions
    from row_bot import final_check
    from row_bot.agent import HEADLESS_WRAP_UP
    from row_bot.application.conversation_followups import HEADLESS_CARRY_ON_PROMPT
    from row_bot.headless.commit_name import COMMIT_NOTE
    from row_bot.prompts import COMMAND_LINE_RUN_GUIDELINE
    from row_bot.tools.approval_gate import NO_PERSON_REFUSAL

    lines = {"refused_action": NO_PERSON_REFUSAL, "unanswered_question": questions.NO_PERSON_ANSWER,
             "round_ceiling_wrap_up": HEADLESS_WRAP_UP, "carry_on": HEADLESS_CARRY_ON_PROMPT,
             "benchmark_task": COMMAND_LINE_RUN_GUIDELINE, "commit_without_a_name": COMMIT_NOTE,
             "final_check": final_check.CHECK_NOTE, "final_check_ran_nothing": final_check.NOT_CHECKED.strip(),
             "final_check_not_again": final_check.NOT_AGAIN}
    digest = hashlib.sha256(json.dumps(lines, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {"sha256": digest, "lines": lines}


def _usage(started: float) -> dict[str, Any]:
    from row_bot.providers.usage_ledger import usage_summary

    try:
        totals = usage_summary(since=started)
    except Exception:  # noqa: BLE001 - no ledger: no calls were recorded
        logger.warning("The run's model calls couldn't be read", exc_info=True)
        return {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": None, "cost_usd": None}
    return {"calls": totals["calls"], "input_tokens": totals["input_tokens"],
            "output_tokens": totals["output_tokens"], "cache_read_tokens": totals["cache_read_tokens"],
            "cost_usd": totals["cost"], "unreported_calls": totals["unreported_calls"],
            "by_purpose": [{"purpose": row["purpose"], "calls": row["calls"], "input_tokens": row["input_tokens"],
                            "output_tokens": row["output_tokens"], "cost_usd": row["cost"]}
                           for row in totals["by_purpose"]]}


def _write_outputs(options: RunOptions, result: RunResult, thread_id: str, started: float,
                   throwaway: bool) -> None:
    """``trajectory.json`` (ATIF), ``answer.md`` and ``summary.json`` in the output folder."""

    from row_bot.headless import atif
    from row_bot.version import __version__

    folder = options.output_dir
    assert folder is not None
    usage = _usage(started)
    text = harness_text()
    messages: list[Any] = []
    if thread_id:
        from row_bot import threads

        messages = threads.get_latest_checkpoint_messages(thread_id)
    finished = time.time()
    summary = {
        "schema": SUMMARY_SCHEMA,
        "row_bot_version": __version__,
        "status": result.status,
        "exit_code": result.exit_code,
        "reason": result.reason,
        "answer": result.answer,
        "model": result.model,
        "approval": options.approval,
        "workspace": str(options.workspace),
        "data_folder": "throwaway" if throwaway else str(options.data_dir),
        "settings": {"api_style": options.api_style if options.base_url else "", "context_window":
                     options.context_window, "max_output_tokens": options.max_output_tokens,
                     "reasoning_effort": options.reasoning_effort, "timeout": options.timeout,
                     "max_rounds": options.max_rounds,
                     "sees_images": bool(options.base_url and options.sees_images)},
        "turns": result.turns,
        "refused_actions": result.refused_actions,
        "unanswered_questions": result.unanswered_questions,
        "waits": result.waits,
        "final_check": result.final_check,
        "commit_identity": result.commit_identity or None,
        "usage": usage,
        "harness_text": text,
        "started_at": _iso(started),
        "finished_at": _iso(finished),
        "seconds": round(finished - started, 3),
    }
    trajectory = atif.trajectory(
        messages, session_id=thread_id or "row-bot-run", agent_version=__version__, model_name=result.model,
        prompts=result.prompts, usage=usage, agent_extra={"harness_text": text},
        extra={"status": result.status, "exit_code": result.exit_code, "reason": result.reason,
               "approval": options.approval, "refused_actions": result.refused_actions, "waits": result.waits,
               "commit_identity": result.commit_identity or None},
    )
    _write(folder / "trajectory.json", json.dumps(trajectory, ensure_ascii=False, indent=1, default=str))
    _write(folder / "answer.md", result.answer)
    _write(folder / "summary.json", json.dumps(summary, ensure_ascii=False, indent=1, default=str))


def _write(path: Path, text: str) -> None:
    """The whole file or none of it, whenever the process ends. Unlike Row-Bot's private files (``write_atomic``),
    others on the computer may read it as any new file: a benchmark's runner is often another user."""
    partial = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        partial.write_bytes(text.encode("utf-8"))  # "\n" line endings on every system
        file_replace.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def _iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


__all__ = ["RunResult", "drive", "run"]
