"""Checkpoint-safe model-iteration budgets for Row-Bot's full agent loops."""

from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import hmac
import inspect
import io
import json
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated, Any, Mapping, NotRequired, TypedDict

from langgraph.channels.untracked_value import UntrackedValue
from langgraph.prebuilt.chat_agent_executor import AgentState
from langgraph.errors import GraphBubbleUp
from langgraph.types import Command
from langchain_core.callbacks.base import BaseCallbackManager
from langchain_core.callbacks.manager import BaseRunManager
from langchain_core.runnables import RunnableConfig

from row_bot.agent_settings import AgentRuntimeSettings, load_agent_runtime_settings


class ExecutionBudgetState(TypedDict):
    schema_version: int
    budget_id: str
    logical_turn_id: str
    max_iterations: int
    used_iterations: int
    finalization_started: bool
    finalization_completed: bool
    terminal_reason: str


class RowBotAgentState(AgentState):
    execution_budget: ExecutionBudgetState
    # The provider request the pre-model hook prepares for the model call right after it. It is
    # rebuilt for every call, so it is never checkpointed (F30): each checkpoint used to carry the
    # whole prompt a second time. A model call resumed after a failure prepares it again.
    llm_input_messages: NotRequired[Annotated[list[Any], UntrackedValue]]


class ExecutionBudgetError(RuntimeError):
    """Base class for authoritative agent-budget terminal conditions."""

    def __init__(self, message: str, budget: ExecutionBudgetState | None = None) -> None:
        super().__init__(message)
        self.budget = budget


class ExecutionBudgetExhausted(ExecutionBudgetError):
    pass


class AgentNoProgress(ExecutionBudgetError):
    """The turn ended making no progress. *kind* says how: ``repeat`` (the same call five times in a row) or
    ``polling`` (the same poll ``POLLING_REPEAT_LIMIT`` times in a row over ``POLLING_MIN_SECONDS``, its result
    never changing)."""

    def __init__(self, message: str, budget: ExecutionBudgetState | None = None, *, kind: str = "repeat") -> None:
        super().__init__(message, budget)
        self.kind = kind


class InvalidExecutionBudget(ExecutionBudgetError):
    pass


class ModelCallRefused(RuntimeError):
    """A model call refused before it was sent by its caller's own limit (Learning's evaluation worker
    gives every task the same token budget). The turn ends quietly with the reason: it is never
    reported as a provider or API error (no desktop notification, no error sound)."""


@dataclass(frozen=True)
class ExecutionBudget:
    """Small constructor used by runtime plumbing and deterministic tests."""

    max_iterations: int
    logical_turn_id: str
    budget_id: str = ""

    def to_state(self) -> ExecutionBudgetState:
        maximum = _strict_nonnegative_int(self.max_iterations, "max_iterations", positive=True)
        logical_turn_id = str(self.logical_turn_id or "").strip()
        if not logical_turn_id:
            raise InvalidExecutionBudget("logical_turn_id is required")
        return {
            "schema_version": 1,
            "budget_id": str(self.budget_id or secrets.token_urlsafe(18)),
            "logical_turn_id": logical_turn_id,
            "max_iterations": maximum,
            "used_iterations": 0,
            "finalization_started": False,
            "finalization_completed": False,
            "terminal_reason": "",
        }


_ACTIVE_BUDGET_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "row_bot_execution_budget_id",
    default="",
)
_REGISTRY_LOCK = threading.RLock()
_PROCESS_DIGEST_KEY = secrets.token_bytes(32)
_REPEAT_REGISTRY: dict[str, tuple[bytes, int, bool]] = {}
_FINALIZATION_CLAIMS: set[str] = set()
_ACTIVE_TOOL_CALL_ID: contextvars.ContextVar[str] = contextvars.ContextVar("row_bot_tool_call_id", default="")
# The tool calls of a turn that paused on an interrupt (an approval, a question), by turn: when the turn resumes,
# each runs again from its start, and that one replay is the same call, not a repeat of it.
_PAUSED_CALLS: dict[str, set[str]] = {}
_REPLAYING_CALLS: dict[str, set[str]] = {}
# A turn's run of identical polls: (the call's digest, its last result's digest, how many in a row gave it, and
# when the run began on ``_monotonic``, in process only).
_POLL_RUNS: dict[str, tuple[bytes, bytes, int, float]] = {}
# The clock a run of polls is timed by (tests give their own).
_monotonic: Callable[[], float] = time.monotonic
# How a turn ended without progress, when it wasn't the plain repeat (``AgentNoProgress.kind``).
_NO_PROGRESS_KIND: dict[str, str] = {}
# A turn that ends normally leaves its entry; the oldest go first past this many turns in one process.
_REPEAT_REGISTRY_TURNS = 512

# Calls a model makes again with the same arguments while it waits for something outside the turn: a helper
# agent, a process, an encode, a sandbox install or reply, a page, the screen. Each of these waits a while per
# call or reads something that changes by itself, so a run of them is waiting, not a loop: they are never
# blocked, and one between two identical calls of another tool starts that run again. Only a run of
# ``POLLING_REPEAT_LIMIT`` identical ones lasting ``POLLING_MIN_SECONDS`` ends the turn, so a poll that never
# changes can't run to the turn's round ceiling (``agent_settings.MAX_ROUNDS``), and fast polls of something
# that takes a minute or two are never cut off.
POLLING_TOOL_NAMES = frozenset({
    "agent_wait",  # waits up to its timeout for a helper
    "check_process",  # a process started with run_command or start_process: its own output says to check it
    "read_terminal",  # the person's terminal, which changes by itself
    "run_command",  # re-running a check (a health URL, CI status) while waiting; waits up to 10 minutes itself
    "developer_prepare_sandbox",  # "call developer_prepare_sandbox again to wait for it": waits 2 minutes a call
    "browser_wait_for",  # waits up to 90 seconds for text on a page
})
# The same call this many times in a row ends the turn; the one before it is blocked.
REPEAT_LIMIT = 5
POLLING_REPEAT_LIMIT = 50
POLLING_MIN_SECONDS = 600.0
# What a poll's result says that changes with the clock alone, left out when results are compared: a poll whose
# only change is its elapsed time made no progress. JSON results also leave out every key ending in "_at".
POLLING_RESULT_CLOCK: Mapping[str, tuple[re.Pattern[str], ...]] = {
    # "Background process p-1: running for 3m 20s." / "finished (exit code 0) after 12s"
    "check_process": (re.compile(r"\b(running for|after) \d+[hms](?: \d+[ms])?"),),
    # "[Exit code: 0 | Duration: 1.23s | cwd: …]"
    "run_command": (re.compile(r"Duration: [\d.]+s"),),
    # "Paused 4 s while the person used the computer."
    "computer": (re.compile(r"Paused \d+ s while the person used the computer\. "),),
}
# Tools that wait only in some of their actions.
POLLING_TOOL_ACTIONS: Mapping[str, frozenset[str]] = {
    "computer": frozenset({"screenshot", "wait"}),  # looking, and waiting up to 10 seconds; never input
    "edit_video": frozenset({"status"}),  # waits up to 60 seconds for an edit
}


def _strict_nonnegative_int(value: Any, field: str, *, positive: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidExecutionBudget(f"{field} must be an integer")
    if value < 0 or (positive and value == 0):
        raise InvalidExecutionBudget(f"{field} is outside its valid range")
    return value


def new_execution_budget(
    logical_turn_id: str,
    settings: AgentRuntimeSettings | None = None,
) -> ExecutionBudgetState:
    effective = settings or load_agent_runtime_settings()
    return ExecutionBudget(
        max_iterations=effective.max_iterations,
        logical_turn_id=str(logical_turn_id or secrets.token_urlsafe(12)),
    ).to_state()


def validate_execution_budget(value: Mapping[str, Any] | None) -> ExecutionBudgetState:
    if not isinstance(value, Mapping):
        raise InvalidExecutionBudget("Missing checkpointed execution budget")
    if value.get("schema_version") != 1:
        raise InvalidExecutionBudget("Unsupported execution budget schema")
    budget_id = str(value.get("budget_id") or "").strip()
    logical_turn_id = str(value.get("logical_turn_id") or "").strip()
    if not budget_id or not logical_turn_id:
        raise InvalidExecutionBudget("Execution budget identity is missing")
    maximum = _strict_nonnegative_int(value.get("max_iterations"), "max_iterations", positive=True)
    used = _strict_nonnegative_int(value.get("used_iterations"), "used_iterations")
    if used > maximum:
        raise InvalidExecutionBudget("Execution budget usage exceeds its maximum")
    started = value.get("finalization_started")
    completed = value.get("finalization_completed")
    if not isinstance(started, bool) or not isinstance(completed, bool):
        raise InvalidExecutionBudget("Execution budget finalization flags are invalid")
    if completed and not started:
        raise InvalidExecutionBudget("Completed finalization must have been started")
    terminal_reason = value.get("terminal_reason", "")
    if not isinstance(terminal_reason, str):
        raise InvalidExecutionBudget("Execution budget terminal reason is invalid")
    return {
        "schema_version": 1,
        "budget_id": budget_id,
        "logical_turn_id": logical_turn_id,
        "max_iterations": maximum,
        "used_iterations": used,
        "finalization_started": started,
        "finalization_completed": completed,
        "terminal_reason": terminal_reason,
    }


def remaining_iterations(value: Mapping[str, Any]) -> int:
    budget = validate_execution_budget(value)
    return max(0, budget["max_iterations"] - budget["used_iterations"])


def framework_recursion_limit(remaining: int) -> int:
    remaining = _strict_nonnegative_int(remaining, "remaining")
    return 4 * remaining + 8


def current_execution_budget_id() -> str:
    return _ACTIVE_BUDGET_ID.get("")


def activate_execution_budget(value: Mapping[str, Any]) -> ExecutionBudgetState:
    budget = validate_execution_budget(value)
    _ACTIVE_BUDGET_ID.set(budget["budget_id"])
    return budget


def _restore_budget_id(token: contextvars.Token[str]) -> None:
    try:
        _ACTIVE_BUDGET_ID.reset(token)
    except ValueError:  # Closed from another context (a generator finished elsewhere): leave none active.
        _ACTIVE_BUDGET_ID.set("")


@contextlib.contextmanager
def execution_budget_scope(budget_id: str) -> Iterator[str]:
    """Make *budget_id* the active turn's for the block, and put back what was active before.

    LangGraph runs each node and tool in a copy of the context it starts the step from, so a budget activated
    inside a model hook never reaches the tools. Set here, by the caller of a graph run, every node and tool of
    the run inherits it: the exact-repeat stop and the tools that end a turn write to this turn's entry."""

    token = _ACTIVE_BUDGET_ID.set(str(budget_id or ""))
    try:
        yield str(budget_id or "")
    finally:
        _restore_budget_id(token)


def iterate_in_execution_budget(iterator: Iterator[Any], budget_id: str) -> Iterator[Any]:
    """Each step of *iterator* in the turn's budget scope, and none between them: its consumer, and whatever the
    consumer runs between two items, never sees the turn's id. Closing this closes *iterator* in the scope."""

    try:
        while True:
            with execution_budget_scope(budget_id):
                try:
                    item = next(iterator)
                except StopIteration:
                    return
            yield item
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            with execution_budget_scope(budget_id):
                close()


def begin_graph_run(agent: Any, input_data: Any, config: Mapping[str, Any] | None, *_args: Any,
                    **_kwargs: Any) -> str:
    """The budget id of the turn a graph run (``agent.stream(input_data, config)``) goes on with: the new turn's,
    from its input, or the checkpointed one a resume or a continued turn keeps. Empty when there is none (a graph
    without budgets). A resume (a ``Command``) runs each paused tool call again from its start: that replay, by
    its tool-call id, is the same call, not a repeat of it."""

    raw = input_data.get("execution_budget") if isinstance(input_data, Mapping) else None
    if raw is None:
        try:
            state = agent.get_state(config)
        except Exception:
            return ""
        values = getattr(state, "values", None)
        raw = values.get("execution_budget") if isinstance(values, Mapping) else None
    try:
        budget_id = validate_execution_budget(raw)["budget_id"]
    except InvalidExecutionBudget:
        return ""
    if isinstance(input_data, Command):
        with _REGISTRY_LOCK:
            paused = _PAUSED_CALLS.pop(budget_id, set())
            if paused:
                _REPLAYING_CALLS.setdefault(budget_id, set()).update(paused)
    return budget_id


def enter_graph_run(agent: Any, input_data: Any, config: Mapping[str, Any] | None) -> str:
    """Activate the budget of the turn this graph run goes on with (``begin_graph_run``) in the caller's context,
    for a runner decorated with ``runs_in_execution_budget()``, which puts back what was active when it ends."""

    budget_id = begin_graph_run(agent, input_data, config)
    _ACTIVE_BUDGET_ID.set(budget_id)
    return budget_id


def runs_in_execution_budget(
    resolve: Callable[..., str] | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Run the decorated graph runner in its turn's budget scope, and put back what was active before when it
    returns, raises or is closed.

    *resolve* takes the runner's arguments and gives the budget id (``begin_graph_run`` fits a runner called as
    ``(agent, input_data, config, ...)``). Without it the runner starts with the caller's id and activates its
    turn's itself, once it has made the turn's budget (``enter_graph_run``). A generator runner has the scope for
    each of its steps only (``iterate_in_execution_budget``), so its consumer never sees the turn's id."""

    def decorate(function: Callable[..., Any]) -> Callable[..., Any]:
        if inspect.isgeneratorfunction(function):
            if resolve is None:
                raise TypeError("A generator runner needs a resolver for its budget id")

            @functools.wraps(function)
            def steps(*args: Any, **kwargs: Any) -> Iterator[Any]:
                budget_id = resolve(*args, **kwargs)
                return (yield from iterate_in_execution_budget(function(*args, **kwargs), budget_id))

            return steps

        @functools.wraps(function)
        def call(*args: Any, **kwargs: Any) -> Any:
            budget_id = resolve(*args, **kwargs) if resolve is not None else current_execution_budget_id()
            with execution_budget_scope(budget_id):
                return function(*args, **kwargs)

        return call

    return decorate


def current_tool_call_id() -> str:
    return _ACTIVE_TOOL_CALL_ID.get("")


def counted_tool_call(tool_call_id: str, execute: Callable[..., Any]) -> Callable[..., Any]:
    """*execute* (a tool node's call of one tool) with its tool-call id known to the repeat stop: a call that
    pauses on an interrupt is noted, so its replay on resume isn't counted again, and a poll's result is
    compared with the one before it (``note_poll_result``)."""

    def run(*args: Any, **kwargs: Any) -> Any:
        token = _ACTIVE_TOOL_CALL_ID.set(str(tool_call_id or ""))
        try:
            result = execute(*args, **kwargs)
        except GraphBubbleUp:
            _note_paused_call(str(tool_call_id or ""))
            raise
        finally:
            _ACTIVE_TOOL_CALL_ID.reset(token)
        note_poll_result(str(tool_call_id or ""), result)
        return result

    return run


def _note_paused_call(tool_call_id: str) -> None:
    budget_id = current_execution_budget_id()
    if budget_id and tool_call_id:
        with _REGISTRY_LOCK:
            _PAUSED_CALLS.setdefault(budget_id, set()).add(tool_call_id)


def _result_text(result: Any) -> Any:
    """A tool node's result as the model reads it: a ToolMessage's content, also inside a Command."""

    update = getattr(result, "update", None)
    if isinstance(update, Mapping):
        messages = update.get("messages") or []
        return [getattr(message, "content", message) for message in messages]
    return getattr(result, "content", result)


def _without_clock(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _without_clock(item) for key, item in value.items() if not str(key).endswith("_at")}
    if isinstance(value, list):
        return [_without_clock(item) for item in value]
    return value


def _result_digest(tool_name: str, result: Any) -> bytes:
    content = _result_text(result)
    if isinstance(content, str):
        try:
            content = _without_clock(json.loads(content))
        except ValueError:
            for pattern in POLLING_RESULT_CLOCK.get(str(tool_name or ""), ()):
                content = pattern.sub("", content)
    payload = json.dumps(content, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hmac.new(_PROCESS_DIGEST_KEY, payload, hashlib.sha256).digest()


# The poll a tool call made, by turn and tool-call id, until its result comes back.
_PENDING_POLLS: dict[tuple[str, str], tuple[str, bytes]] = {}
# A poll's picture (a screenshot), as a small grey thumbnail, until its result comes back.
_PENDING_PICTURES: dict[tuple[str, str], bytes | None] = {}
# A turn's run of screenshots: the thumbnail it started with and, once one differed, the first that did.
_POLL_PICTURES: dict[str, tuple[bytes, bytes | None]] = {}
# A screenshot's thumbnail: this many cells a side, each the average grey of its part of the picture. A cell
# changes when it moves by more than ``_THUMBNAIL_CHANGE`` of 255 grey levels: a progress bar's step, a render,
# a video do; a caret, a blinking cursor or JPEG noise, a few dozen pixels of a cell of about a thousand, don't.
_THUMBNAIL_CELLS = 32
_THUMBNAIL_CHANGE = 16


def _thumbnail(image: bytes) -> bytes | None:
    """The picture's thumbnail, in memory only; None when it can't be read."""

    try:
        from PIL import Image

        with Image.open(io.BytesIO(image)) as picture:
            picture.draft("L", (_THUMBNAIL_CELLS * 4, _THUMBNAIL_CELLS * 4))  # a JPEG decodes at a fraction
            return picture.convert("L").resize((_THUMBNAIL_CELLS, _THUMBNAIL_CELLS), Image.BOX).tobytes()
    except Exception:
        return None


def _close(thumbnail: bytes, reference: bytes | None) -> bool:
    """No cell of *thumbnail* moved past the change level from *reference*."""

    return (reference is not None and len(reference) == len(thumbnail)
            and max(abs(a - b) for a, b in zip(reference, thumbnail)) <= _THUMBNAIL_CHANGE)


def _picture_run(
    thumbnail: bytes | None, references: tuple[bytes, bytes | None] | None, same_poll: bool,
) -> tuple[bool, tuple[bytes, bytes | None] | None]:
    """Whether *thumbnail* shows no change on screen, and the run's references after it.

    A run of screenshots is compared with its references, never with the latest picture, so a progress bar
    that grows a little each time leaves them however slowly it moves. The first reference is the run's first
    picture. The first picture after it that differs is a change (the count starts again: it can't yet be told
    from progress) and becomes the second reference, once a run and never moved, so a cursor blinking between
    two states matches one of them from then on. A picture that matches neither is progress and starts a new run.
    """

    if thumbnail is None:
        return same_poll and references is None, None
    if not same_poll or references is None:
        return False, (thumbnail, None)
    first, second = references
    if _close(thumbnail, first) or _close(thumbnail, second):
        return True, references
    if second is None:
        return False, (first, thumbnail)
    return False, (thumbnail, None)


def note_result_picture(image: bytes | None) -> None:
    """The picture a poll returns (the computer tool's screenshot, which goes to the model separately from its
    text): a change on screen is progress, as a changed result is. Only a pending poll's picture is kept, as a
    thumbnail in memory; it is never stored, logged or sent."""

    budget_id, call_id = current_execution_budget_id(), current_tool_call_id()
    if not (budget_id and call_id and image):
        return
    with _REGISTRY_LOCK:
        if (budget_id, call_id) not in _PENDING_POLLS:
            return
    thumbnail = _thumbnail(bytes(image))
    with _REGISTRY_LOCK:
        _PENDING_PICTURES[(budget_id, call_id)] = thumbnail


def note_poll_result(tool_call_id: str, result: Any) -> None:
    """After a poll returns: the same poll with the same result (``POLLING_RESULT_CLOCK`` left out) as the one
    before it makes the run one longer; any change starts it again, and its clock. The ``POLLING_REPEAT_LIMIT``th
    in a row ends the turn at its next model call, once ``POLLING_MIN_SECONDS`` have passed since the run began. Results are digested in memory only, like calls; a screenshot's picture
    (``note_result_picture``) changing counts as a changed result."""

    budget_id = current_execution_budget_id()
    if not budget_id:
        return
    with _REGISTRY_LOCK:
        pending = _PENDING_POLLS.pop((budget_id, str(tool_call_id or "")), None)
        thumbnail = _PENDING_PICTURES.pop((budget_id, str(tool_call_id or "")), None)
    if pending is None:
        return
    tool_name, call = pending
    outcome = _result_digest(tool_name, result)
    with _REGISTRY_LOCK:
        previous = _POLL_RUNS.get(budget_id)
        same_poll = bool(previous and hmac.compare_digest(previous[0], call)
                         and hmac.compare_digest(previous[1], outcome))
        same, references = _picture_run(thumbnail, _POLL_PICTURES.get(budget_id), same_poll)
        now = _monotonic()
        count, began = (previous[2] + 1, previous[3]) if same and previous else (1, now)
        _POLL_RUNS[budget_id] = (call, outcome, count, began)
        if references is None:
            _POLL_PICTURES.pop(budget_id, None)
        else:
            _POLL_PICTURES[budget_id] = references
        if count >= POLLING_REPEAT_LIMIT and now - began >= POLLING_MIN_SECONDS:
            entry = _REPEAT_REGISTRY.get(budget_id, (call, count, False))
            _remember(budget_id, (entry[0], entry[1], True))
            _NO_PROGRESS_KIND[budget_id] = "polling"


def pre_model_budget_hook(
    state: Mapping[str, Any],
    config: RunnableConfig = None,
) -> ExecutionBudgetState:
    """Validate capacity immediately before a provider model call."""

    del config
    budget = activate_execution_budget(state.get("execution_budget"))
    with _REGISTRY_LOCK:
        repeat = _REPEAT_REGISTRY.get(budget["budget_id"])
        no_progress_pending = bool(repeat and repeat[2])
    if no_progress_pending or budget["terminal_reason"] == "no_progress":
        budget["terminal_reason"] = "no_progress"
        with _REGISTRY_LOCK:
            kind = _NO_PROGRESS_KIND.get(budget["budget_id"], "repeat")
        raise AgentNoProgress("The same tool action repeated without progress", budget, kind=kind)
    if budget["used_iterations"] >= budget["max_iterations"]:
        budget["terminal_reason"] = "budget_exhausted"
        raise ExecutionBudgetExhausted("The model-iteration budget is exhausted", budget)
    return budget


def post_model_budget_hook(
    state: Mapping[str, Any],
    config: RunnableConfig = None,
) -> dict[str, ExecutionBudgetState]:
    """Charge exactly one successful provider response to the logical turn."""

    budget = activate_execution_budget(state.get("execution_budget"))
    if budget["used_iterations"] >= budget["max_iterations"]:
        budget["terminal_reason"] = "budget_exhausted"
        raise ExecutionBudgetExhausted("The model-iteration budget is exhausted", budget)
    budget["used_iterations"] += 1
    configurable = dict((config or {}).get("configurable") or {})
    run_id = str(configurable.get("agent_run_id") or "")
    if run_id:
        try:
            from row_bot.agent_runs import update_agent_budget_progress

            update_agent_budget_progress(
                run_id,
                used_iterations=budget["used_iterations"],
                max_iterations=budget["max_iterations"],
            )
        except (ImportError, AttributeError):
            pass
    return {"execution_budget": budget}


def _framework_argument(value: Any) -> bool:
    """What LangChain hands a tool function besides the model's arguments: the run's config (for a ``config``
    parameter) or its callback manager. Both are new on every call, so they never make two calls differ."""

    if isinstance(value, (BaseCallbackManager, BaseRunManager)):
        return True
    return isinstance(value, Mapping) and isinstance(value.get("callbacks"), BaseCallbackManager)


def _call_digest(tool_name: str, arguments: Mapping[str, Any] | None) -> bytes:
    given = {key: value for key, value in dict(arguments or {}).items() if not _framework_argument(value)}
    payload = json.dumps(
        [str(tool_name or ""), given],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hmac.new(_PROCESS_DIGEST_KEY, payload, hashlib.sha256).digest()


def is_polling_request(tool_name: str, arguments: Mapping[str, Any] | None) -> bool:
    """A call that waits for something outside the turn (``POLLING_TOOL_NAMES``, ``POLLING_TOOL_ACTIONS``, and a
    sandbox's reply read with an empty message): never blocked as a repeat."""

    name = str(tool_name or "")
    if name in POLLING_TOOL_NAMES:
        return True
    given = dict(arguments or {})
    action = str(given.get("action") or "").strip().casefold()
    if action and action in POLLING_TOOL_ACTIONS.get(name, frozenset()):
        return True
    # sandbox(action="send") with no message reads the sandbox chat's reply, waiting up to 2 minutes for it.
    return name == "sandbox" and action == "send" and not str(given.get("message") or "").strip()


def _remember(active_id: str, entry: tuple[bytes, int, bool]) -> None:
    _REPEAT_REGISTRY.pop(active_id, None)
    _REPEAT_REGISTRY[active_id] = entry
    while len(_REPEAT_REGISTRY) > _REPEAT_REGISTRY_TURNS:
        oldest = next(iter(_REPEAT_REGISTRY))
        _REPEAT_REGISTRY.pop(oldest, None)
        _forget_turn(oldest)


def _forget_turn(budget_id: str) -> None:
    _PAUSED_CALLS.pop(budget_id, None)
    _REPLAYING_CALLS.pop(budget_id, None)
    _POLL_RUNS.pop(budget_id, None)
    _NO_PROGRESS_KIND.pop(budget_id, None)
    _POLL_PICTURES.pop(budget_id, None)
    for key in [key for key in _PENDING_POLLS if key[0] == budget_id]:
        _PENDING_POLLS.pop(key, None)
    for key in [key for key in _PENDING_PICTURES if key[0] == budget_id]:
        _PENDING_PICTURES.pop(key, None)


def register_exact_tool_request(
    tool_name: str,
    arguments: Mapping[str, Any] | None,
    *,
    budget_id: str = "",
) -> str:
    """Return ``allow``, ``block``, or ``terminal`` without persisting inputs.

    The same call (tool and arguments) a fourth time in a row in one turn is blocked, and a fifth ends the turn.
    A polling call (``is_polling_request``) is never blocked: only the ``POLLING_REPEAT_LIMIT``th identical one in
    a row with an identical result ends the turn (``note_poll_result``). The one replay of a call that paused on
    an interrupt, when its turn resumes (matched by its tool-call id), is the same call, not a repeat."""

    active_id = str(budget_id or current_execution_budget_id() or "")
    if not active_id:
        return "allow"
    digest = _call_digest(tool_name, arguments)
    with _REGISTRY_LOCK:
        previous = _REPEAT_REGISTRY.get(active_id)
        terminal = bool(previous and previous[2])
        same = bool(previous and hmac.compare_digest(previous[0], digest))
        if terminal:
            _remember(active_id, (digest, (previous[1] + 1) if same else 1, True))
            return "terminal"
        call_id = current_tool_call_id()
        replaying = _REPLAYING_CALLS.get(active_id)
        if call_id and replaying and call_id in replaying:
            replaying.discard(call_id)  # The approved call itself, once: counted when it was first made.
            if is_polling_request(tool_name, arguments):
                _PENDING_POLLS[(active_id, call_id)] = (str(tool_name or ""), digest)
            return "allow"
        if is_polling_request(tool_name, arguments):
            # Never blocked; its result decides whether the run of identical polls goes on (note_poll_result).
            _remember(active_id, (digest, 0, False))
            if call_id:
                _PENDING_POLLS[(active_id, call_id)] = (str(tool_name or ""), digest)
            return "allow"
        _POLL_RUNS.pop(active_id, None)
        count = previous[1] + 1 if same else 1
        if count >= REPEAT_LIMIT:
            _remember(active_id, (digest, count, True))
            return "terminal"
        _remember(active_id, (digest, count, False))
        return "block" if count == REPEAT_LIMIT - 1 else "allow"


def end_turn_without_progress(budget_id: str = "") -> bool:
    """End the active turn at its next model call, as the exact-repeat guard's terminal does (``no_progress``): for
    a tool that told the model to stop, and was called again anyway. False outside a turn with a budget."""

    active_id = str(budget_id or current_execution_budget_id() or "")
    if not active_id:
        return False
    with _REGISTRY_LOCK:
        digest, count, _terminal = _REPEAT_REGISTRY.get(active_id, (b"", 0, False))
        _REPEAT_REGISTRY[active_id] = (digest, count, True)
    return True


def exact_repeat_block_payload(*, terminal: bool = False) -> str:
    return json.dumps(
        {
            "ok": False,
            "error": True,
            "error_code": "no_progress" if terminal else "repeated_action_blocked",
            "retryable": False,
            "display_summary": (
                "The repeated action was stopped because it made no progress."
                if terminal
                else "The fourth identical action was blocked; choose a different method or finish."
            ),
        },
        separators=(",", ":"),
    )


def claim_budget_finalization(value: Mapping[str, Any]) -> tuple[bool, ExecutionBudgetState]:
    budget = validate_execution_budget(value)
    with _REGISTRY_LOCK:
        if budget["finalization_started"] or budget["budget_id"] in _FINALIZATION_CLAIMS:
            budget["finalization_started"] = True
            return False, budget
        _FINALIZATION_CLAIMS.add(budget["budget_id"])
        budget["finalization_started"] = True
        return True, budget


def complete_budget_finalization(
    value: Mapping[str, Any],
    terminal_reason: str,
) -> ExecutionBudgetState:
    budget = validate_execution_budget(value)
    budget["finalization_started"] = True
    budget["finalization_completed"] = True
    budget["terminal_reason"] = str(terminal_reason or "")
    clear_execution_budget_runtime(budget["budget_id"])
    return budget


def clear_execution_budget_runtime(budget_id: str) -> None:
    with _REGISTRY_LOCK:
        _REPEAT_REGISTRY.pop(str(budget_id or ""), None)
        _FINALIZATION_CLAIMS.discard(str(budget_id or ""))
        _forget_turn(str(budget_id or ""))


def reset_agent_budget_test_state() -> None:
    """Clear process-local registries for deterministic tests."""

    with _REGISTRY_LOCK:
        _REPEAT_REGISTRY.clear()
        _FINALIZATION_CLAIMS.clear()
        for budget_id in {*_PAUSED_CALLS, *_REPLAYING_CALLS, *_POLL_RUNS, *_NO_PROGRESS_KIND, *_POLL_PICTURES}:
            _forget_turn(budget_id)
        _PENDING_POLLS.clear()
        _PENDING_PICTURES.clear()
    _ACTIVE_BUDGET_ID.set("")
