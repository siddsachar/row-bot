from __future__ import annotations

import json
import os
import pathlib
import shlex
import subprocess
import collections
import logging
import signal
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from row_bot.developer import change_ledger
from row_bot.developer.change_ledger import FileChange
from row_bot.developer.git_places import folder_prefix, own_git_environment
from row_bot.developer.sandbox import ApprovalDecision, decide_action
from row_bot.developer.state import ApprovalMode
from row_bot.process_cancellation import run_cancellable_subprocess, signal_group


@dataclass(frozen=True)
class CommandSpec:
    label: str
    command: str
    kind: str = "test"


@dataclass(frozen=True)
class CommandResult:
    command: str
    cwd: str
    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    decision: ApprovalDecision | None = None
    changed_files: list[str] = field(default_factory=list)
    execution_mode: str = "local"
    sandbox_backend: str = ""
    sandbox_pending_change_id: str = ""
    process_id: str = ""
    code: str = ""

    @property
    def ran(self) -> bool:
        return self.returncode is not None

    @property
    def ok(self) -> bool:
        return self.returncode == 0


@dataclass(frozen=True)
class ManagedProcess:
    workspace_path: str
    command: str
    pid: int


_SHELL_CONTROL_OPERATORS = ("&&", "||", "|", ">", "<")
# Read-only commands that run without approval, with the options ``tools.reading_commands`` lists for them.
# Everything else that executes is "run_command".
_READ_ONLY_COMMANDS = {"ls", "dir", "pwd", "cat", "type", "get-content", "gc", "rg", "grep", "findstr",
                       "head", "tail", "wc", "tree"}
_READ_ONLY_GIT = {"status", "log", "diff", "show", "branch"}
_VERSION_COMMANDS = {"node", "python", "python3", "py", "npm", "pnpm", "yarn", "bun", "git", "cargo", "go",
                     "deno", "uv", "rustc", "java", "dotnet"}
# "version" is a command of these; the others would run or build a file of that name, or change the project's version.
_VERSION_WORD_COMMANDS = {"npm", "pnpm", "git", "cargo", "go", "uv"}
_ACTIVE_PROCESSES: dict[str, list[subprocess.Popen]] = {}
_PROCESS_LOCK = threading.RLock()
_PROCESS_LIMIT = 32
_OUTPUT_LIMIT = 256 * 1024
_OUTPUT_ENTRY_LIMIT = 1024
_REMOTE_STOP_TIMEOUT = 8
# Once a process has exited, its output readers end at the end of its pipes, however long a stalled computer keeps
# them from the CPU. Waiting only 5 s for them lost a finished command's output (CI flakes, 4 Dec); this bound only
# guards against a reader that never ends.
_READERS_GRACE = 60.0
logger = logging.getLogger(__name__)


def _close_owned_stream(stream) -> None:
    try:
        stream.close()
    except (OSError, ValueError):
        # A stopped Windows pipe can reject a buffered flush. Its underlying
        # handle still belongs to this owner and must be closed without retrying
        # the failed write or abandoning lifecycle finalization.
        raw = getattr(stream, "raw", None)
        if raw is not None:
            try:
                raw.close()
            except (OSError, ValueError):
                pass


@dataclass
class TrackedProcess:
    """Private state attached to the existing registry's Popen object."""
    process_id: str
    command: str
    metadata: dict[str, str]
    process: subprocess.Popen
    on_quiesced: Callable[["TrackedProcess"], None] | None = None
    state: str = "starting"
    exit_code: int | None = None
    code: str = ""
    quiesced: bool = False
    finalization_complete: bool = False
    output_incomplete: bool = False
    output: collections.deque = field(default_factory=collections.deque)
    output_bytes: int = 0
    sequence: int = 0
    truncated: bool = False
    stop_requested: bool = False
    lock: threading.RLock = field(default_factory=threading.RLock)
    lifetime_lock: threading.Lock = field(default_factory=threading.Lock)
    ready: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    job: object | None = None
    containment_closed: bool | None = None
    threads: list[threading.Thread] = field(default_factory=list)
    guard: Callable[[], None] | None = None
    changed: threading.Condition = field(init=False)
    verify_receipt: Callable[[dict], dict] | None = None
    remote_receipt: dict | None = None
    remote_done: threading.Event = field(default_factory=threading.Event)
    host_quiesced: bool = False
    # The command's own process, as the worker reported it (the worker is ``process``).
    child_pid: int | None = None
    # Each piece of output as it arrives, for an owner that keeps its own log.
    on_output: Callable[[str, str], None] | None = None
    # A command that ends on its own leaves anything it deliberately launched (an app it
    # opened) running, as a plain subprocess did; Stop still ends the whole tree.
    release_on_exit: bool = False
    registry_key: str = ""

    def __post_init__(self):
        self.changed = threading.Condition(self.lock)

    def append(self, channel: str, value: str) -> None:
        if not value:
            return
        with self.lock:
            self.sequence += 1
            cost = len(value.encode("utf-8"))
            self.output.append((self.sequence, channel, value, cost))
            self.output_bytes += cost
            while self.output_bytes > _OUTPUT_LIMIT or len(self.output) > _OUTPUT_ENTRY_LIMIT:
                self.output_bytes -= self.output.popleft()[3]
                self.truncated = True
            self.changed.notify_all()
        if self.on_output is not None:
            try:
                self.on_output(channel, value)
            except Exception:
                logger.debug("A process output observer failed", exc_info=True)


def tracked_processes(workspace_path: str) -> tuple[TrackedProcess, ...]:
    """Passive snapshot from the sole existing process registry."""
    key = str(pathlib.Path(workspace_path).resolve())
    with _PROCESS_LOCK:
        return tuple(state for proc in _ACTIVE_PROCESSES.get(key, ())
                     if isinstance(state := getattr(proc, "_row_bot_state", None), TrackedProcess))


def _retirable_tracked_process(process: subprocess.Popen) -> bool:
    state = getattr(process, "_row_bot_state", None)
    return bool(state and state.quiesced and
                (state.on_quiesced is None or state.finalization_complete))


def retire_tracked_process(state: TrackedProcess) -> bool:
    """Drop a finished owner from the registry once its cleanup and history are complete."""
    with _PROCESS_LOCK:
        entries = _ACTIVE_PROCESSES.get(state.registry_key)
        if not entries or state.process not in entries or not _retirable_tracked_process(state.process):
            return False
        entries.remove(state.process)
        if not entries:
            del _ACTIVE_PROCESSES[state.registry_key]
        return True


def _releases_on_exit(state: TrackedProcess) -> bool:
    """A command that ended on its own (not stopped) leaves what it deliberately launched running."""
    return state.release_on_exit and not state.stop_requested and state.process.poll() is not None


def _group_has_live_members(pgid: int) -> bool:
    """Whether anything in process group *pgid* is still running (an ended, unreaped process is not)."""
    import psutil

    for process in psutil.process_iter():
        try:
            if os.getpgid(process.pid) == pgid and process.status() != psutil.STATUS_ZOMBIE:
                return True
        except (psutil.Error, OSError):
            continue
    return False


def _close_process_containment(state: TrackedProcess) -> bool:
    with state.lifetime_lock:
        if state.containment_closed is not None:
            return state.containment_closed
        release = _releases_on_exit(state)
        if state.verify_receipt and not state.remote_done.is_set():
            def request_remote_stop():
                try:
                    state.process.stdin.write(b"stop\n")
                    state.process.stdin.flush()
                except (OSError, ValueError):
                    pass
            sender = threading.Thread(target=request_remote_stop, daemon=True,
                                      name="row-bot-developer-remote-stop")
            state.threads.append(sender)
            sender.start()
            state.remote_done.wait(timeout=_REMOTE_STOP_TIMEOUT)
        if release:
            closed = state.job.release() if state.job is not None else True
        elif state.job is not None:
            closed = state.job.close()
        elif os.name != "nt":
            try:
                signal_group(state.process, signal.SIGKILL)
                closed = True
            except ProcessLookupError:
                closed = True
            except PermissionError:
                # macOS refuses to signal a group whose members have all ended but are not yet reaped.
                closed = not _group_has_live_members(state.process.pid)
            except OSError:
                closed = False
        else:
            # The trusted bootstrap never receives a command before assignment.
            try:
                if state.process.poll() is None:
                    state.process.kill()
                closed = True
            except OSError:
                closed = False
        state.host_quiesced = bool(closed)
        state.containment_closed = bool(closed) and (not state.verify_receipt or state.remote_done.is_set())
        return state.containment_closed


def release_tracked_process(state: TrackedProcess) -> bool:
    """Leave this owned process, with everything it started, running after Row-Bot's own process exits (the
    end of a headless ``row-bot run``): its containment no longer ends it with Row-Bot. Called last, as Row-Bot
    exits; the app never calls it, so quitting the app still ends every process. False if it has ended or
    couldn't be released (it then ends with Row-Bot, as before)."""
    with state.lifetime_lock:
        if state.containment_closed is not None or state.process.poll() is not None:
            return False
        try:
            if state.verify_receipt:
                state.process.stdin.write(b"release\n")
                state.process.stdin.flush()
            if state.job is not None and not state.job.release():
                return False
        except (OSError, ValueError):
            return False
        return True


def stop_tracked_process(state: TrackedProcess) -> None:
    """Request cleanup of this exact owned process, without arbitrary PID input."""
    with state.lock:
        if state.quiesced or state.stop_requested:
            return
        state.stop_requested = True
        state.state = "stopping"
    threading.Thread(target=_close_process_containment, args=(state,),
                     name="row-bot-developer-stop", daemon=True).start()


def _frame_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate frame field")
        result[key] = value
    return result


def _read_process_frames(state: TrackedProcess) -> None:
    sequence = 0
    started = False
    ended = False
    try:
        while True:
            line = state.process.stdout.readline(32769)
            if not line:
                break
            if len(line) > 32768 or not line.endswith(b"\n"):
                raise ValueError("process_output_invalid")
            value = json.loads(line, object_pairs_hook=_frame_object,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite frame")))
            if (type(value) is not dict or type(value.get("version")) is not int or value.get("version") != 1
                    or type(value.get("sequence")) is not int or value["sequence"] != sequence + 1 or ended):
                raise ValueError("process_output_invalid")
            sequence += 1
            event = value.get("event")
            proof = None
            if state.verify_receipt and "receipt" in value:
                proof = state.verify_receipt(value.pop("receipt"))
                state.remote_receipt = proof
                if proof["payload"]["quiesced"]:
                    state.remote_done.set()
            if event == "started" and not started and set(value) == {"version", "sequence", "event", "pid"}:
                if type(value["pid"]) is not int or value["pid"] <= 0:
                    raise ValueError("process_output_invalid")
                if state.verify_receipt and (not proof or proof["payload"]["state"] != "running"):
                    raise ValueError("process_output_invalid")
                started = True
                with state.lock:
                    state.child_pid = value["pid"]
                    if not state.stop_requested:
                        state.state = "running"
                state.ready.set()
            elif event == "output" and started and set(value) == {"version", "sequence", "event", "channel", "text"}:
                if (value["channel"] not in {"stdout", "stderr"} or type(value["text"]) is not str
                        or len(value["text"]) > 2048 or len(json.dumps(value["text"], ensure_ascii=True)) > 8192):
                    raise ValueError("process_output_invalid")
                state.append(value["channel"], value["text"])
            elif event == "failed" and not started and set(value) == {"version", "sequence", "event", "code"}:
                if value["code"] not in {"process_start_failed", "process_containment_unavailable", "process_owner_unavailable"}:
                    raise ValueError("process_output_invalid")
                if state.verify_receipt and not proof:
                    if value["code"] not in {"process_containment_unavailable", "process_owner_unavailable"}:
                        raise ValueError("process_output_invalid")
                    state.remote_done.set()  # Trusted bootstrap rejected before command execution.
                with state.lock:
                    state.code = value["code"]
                    state.state = "failed"
                ended = True
                state.ready.set()
            elif event == "exited" and started and set(value) == {"version", "sequence", "event", "exit_code", "output_incomplete"}:
                if type(value["exit_code"]) is not int or type(value["output_incomplete"]) is not bool:
                    raise ValueError("process_output_invalid")
                if state.verify_receipt and (not proof or proof["payload"]["state"] != "complete"
                        or proof["payload"]["exit_code"] != value["exit_code"]
                        or proof["payload"]["output_incomplete"] != value["output_incomplete"]):
                    raise ValueError("process_output_invalid")
                with state.lock:
                    state.exit_code = value["exit_code"]
                    state.output_incomplete = value["output_incomplete"]
                ended = True
            else:
                raise ValueError("process_output_invalid")
    except (OSError, ValueError, TypeError, RecursionError):
        with state.lock:
            state.code = "process_output_invalid"
        stop_tracked_process(state)
    finally:
        _close_owned_stream(state.process.stdout)


def _read_bootstrap_errors(state: TrackedProcess) -> None:
    # Bootstrap diagnostics may include host runtime paths; expose only a stable
    # code. Continue draining so errors cannot block the owned process.
    try:
        while state.process.stderr.read(4096):
            with state.lock:
                state.code = "process_bootstrap_failed"
    except (OSError, ValueError):
        pass
    finally:
        _close_owned_stream(state.process.stderr)


def _watch_tracked_process(state: TrackedProcess) -> None:
    """Follow the process to its end and end its record. The record always ends: a watcher that failed would leave
    the process "running" for the person for good, and a Stop waiting on it for ever."""
    try:
        _follow_tracked_process(state)
    except BaseException:  # noqa: BLE001 -- the record must end, whatever stopped the watcher
        logger.exception("The Developer process watcher failed; the process is stopped and its record ended")
        if state.quiesced:  # Only its history was left to write.
            with state.lock:
                state.code = "process_history_incomplete"
        else:
            try:
                _close_process_containment(state)
            except BaseException:  # noqa: BLE001
                logger.exception("The Developer process could not be stopped after its watcher failed")
            with state.lock:
                state.state, state.code = "cleanup_incomplete", "process_cleanup_incomplete"
    finally:
        state.ready.set()
        state.done.set()


def _follow_tracked_process(state: TrackedProcess) -> None:
    while True:
        try:
            state.process.wait(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            if state.guard and not state.stop_requested:
                try:
                    state.guard()
                except BaseException:  # noqa: BLE001 -- any guard failure revokes, never kills the watcher
                    with state.lock:
                        state.code = "process_revoked"
                    stop_tracked_process(state)
        except OSError:
            with state.lock:
                state.code = "process_cleanup_incomplete"
            break
    closed = _close_process_containment(state)
    try:
        state.process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        closed = False
    deadline = time.monotonic() + _READERS_GRACE
    for thread in state.threads:
        thread.join(timeout=max(0.0, deadline - time.monotonic()))
    readers_done = all(not thread.is_alive() for thread in state.threads)
    if readers_done and not state.process.stdin.closed:
        _close_owned_stream(state.process.stdin)
    with state.lock:
        state.quiesced = closed and readers_done
        if not state.quiesced:
            state.state, state.code = "cleanup_incomplete", "process_cleanup_incomplete"
        elif state.code:
            state.state = "failed"
        else:
            state.state = "exited"
        if state.exit_code is None:
            state.exit_code = 130 if state.stop_requested else state.process.returncode
    state.ready.set()
    if state.quiesced and state.on_quiesced:
        try:
            state.on_quiesced(state)
            state.finalization_complete = True
        except Exception:
            with state.lock:
                state.code = "process_history_incomplete"
            logger.exception("Developer process history finalization failed")


def _worker_interpreter() -> str:
    """The interpreter for the stdlib-only process worker.

    On Windows a virtual environment's python.exe is a redirector that runs the
    real interpreter inside its own job, one that lets children break away
    silently: a command started by a worker there left the owning job and
    outlived Stop (B191). The worker needs no packages (-I -S), so it runs on the
    real interpreter directly.
    """
    if os.name == "nt":
        return getattr(sys, "_base_executable", "") or sys.executable
    return sys.executable


def launch_tracked_process(root: pathlib.Path, argv: list[str], command: str, *,
        process_id: str | None = None, metadata: dict[str, str] | None = None,
        on_quiesced: Callable[[TrackedProcess], None] | None = None,
        validate: Callable[[], None] | None = None, startup_timeout: float = 15,
        bootstrap_argv: list[str] | None = None, request_fields: dict | None = None,
        verify_receipt: Callable[[dict], dict] | None = None,
        on_owner: Callable[[TrackedProcess], None] | None = None,
        env: dict[str, str] | None = None,
        on_output: Callable[[str, str], None] | None = None,
        release_on_exit: bool = False,
        registry_key: str | None = None, contained: bool = True) -> TrackedProcess:
    """Start only after trusted bootstrap containment and current admission.

    ``env`` adds variables to the command's environment (Row-Bot's own, without its keys);
    ``on_output`` sees each piece of output as it arrives; ``release_on_exit`` lets what a
    command that ended on its own launched keep running (Stop still ends the whole tree);
    ``registry_key`` keeps the owner in its own bucket of the one registry (default: the folder).
    ``contained=False`` does without Linux's supervised owner, for a caller whose contained launch this computer
    refused (``process_containment_unavailable``): the process has its own group, as on a Mac, and Stop ends that.
    """
    identity = process_id or str(uuid.uuid4())
    if contained and bootstrap_argv is None and sys.platform.startswith("linux"):
        if verify_receipt is None:
            # Callers without a durable client command receipt use the same
            # supervised owner. No detached-child group fallback.
            from row_bot.developer.process_worker import verify_receipt as check_receipt
            secret, target = os.urandom(32), "0" * 64
            request_fields = {"owner_id": identity, "container_id": target, "key": secret.hex()}
            if release_on_exit:
                request_fields["release"] = True
            def verify_receipt(receipt):
                return check_receipt(receipt, identity, target, secret)
    request = json.dumps({**(request_fields or {}), "argv": argv}, ensure_ascii=True).encode("ascii") + b"\n"
    if len(request) > 32768:
        raise ValueError("process_command_too_large")
    environment = _command_environment()
    if env:
        environment.update(env)
    key = registry_key or str(root.resolve())
    with _PROCESS_LOCK:
        while sum(len(values) for values in _ACTIVE_PROCESSES.values()) >= 128:
            old = next(((name, proc) for name, values in _ACTIVE_PROCESSES.items() for proc in values
                        if _retirable_tracked_process(proc)), None)
            if old is None:
                raise ValueError("process_limit")
            _ACTIVE_PROCESSES[old[0]].remove(old[1])
            if not _ACTIVE_PROCESSES[old[0]]:
                del _ACTIVE_PROCESSES[old[0]]
        entries = _ACTIVE_PROCESSES.setdefault(key, [])
        # Completed tail entries are discarded only when making room; active
        # and unquiesced entries always remain discoverable and stoppable.
        while len(entries) >= _PROCESS_LIMIT:
            old = next((proc for proc in entries if _retirable_tracked_process(proc)), None)
            if old is None:
                raise ValueError("process_limit")
            entries.remove(old)
        kwargs = {"cwd": str(root.resolve()), "stdin": subprocess.PIPE, "stdout": subprocess.PIPE,
                  "stderr": subprocess.PIPE, "shell": False, "close_fds": True, "env": environment}
        if os.name != "nt":
            kwargs["start_new_session"] = True
        process = subprocess.Popen(bootstrap_argv or [_worker_interpreter(), "-I", "-S", "-B",
            str(pathlib.Path(__file__).with_name("process_worker.py"))], **kwargs)
        state = TrackedProcess(identity, command, dict(metadata or {}), process, on_quiesced)
        state.guard = validate
        state.verify_receipt = verify_receipt
        state.on_output = on_output
        state.release_on_exit = release_on_exit
        state.registry_key = key
        process._row_bot_state = state
        entries.append(process)
    try:
        if os.name == "nt":
            from row_bot.plugins.worker_ownership import WindowsJob
            state.job = WindowsJob(process)
        if on_owner:
            on_owner(state)
        if validate:
            validate()
    except Exception:
        state.code = "process_admission_failed"
        if bootstrap_argv is None:
            # The trusted local bootstrap cannot execute without the request.
            # admit() has not started, so there are no command descendants.
            # Remote launchers still require their own completion proof.
            state.remote_done.set()
        _close_process_containment(state)
        process.wait(timeout=5)
        for stream in (process.stdin, process.stdout, process.stderr):
            _close_owned_stream(stream)
        state.quiesced, state.state = bool(state.containment_closed), "failed"
        state.ready.set()
        try:
            if state.quiesced and on_quiesced:
                on_quiesced(state)
                state.finalization_complete = True
        finally:
            state.done.set()
        raise
    def admit():
        try:
            process.stdin.write(request)
            process.stdin.flush()
        except OSError:
            with state.lock:
                if not state.stop_requested:
                    state.code = "process_start_failed"
        finally:
            if not verify_receipt:
                _close_owned_stream(process.stdin)
    threads = tuple(threading.Thread(target=target, args=args, daemon=True, name="row-bot-developer-process")
                    for target, args in ((_read_process_frames, (state,)), (_read_bootstrap_errors, (state,)), (admit, ())))
    state.threads = list(threads)
    # Not over state.threads: a stop adds its own thread there, even before this ends (output refused at once).
    # Started twice, it raised here, the watcher below never ran and the process stayed on "stopping" for good.
    for thread in threads:
        thread.start()
    threading.Thread(target=_watch_tracked_process, args=(state,), daemon=True,
                     name="row-bot-developer-lifetime").start()
    if not state.ready.wait(startup_timeout):
        with state.lock:
            state.code = "process_start_timeout"
        stop_tracked_process(state)
    return state


def run_process_control_query(argv: list[str], payload: dict | None = None, *, timeout: float = 15) -> bytes:
    """Bounded explicit Docker inspect/recovery control, never a public shell."""
    request = json.dumps(payload, ensure_ascii=True).encode("ascii") + b"\n" if payload is not None else b""
    if len(request) > 8192:
        raise ValueError("process_control_unavailable")
    kwargs = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
              "shell": False, "close_fds": True}
    if os.name != "nt":
        kwargs["start_new_session"] = True
    process = subprocess.Popen(argv, **kwargs)
    job = None
    output, errors, overflow = bytearray(), bytearray(), threading.Event()
    def read(stream, buffer):
        try:
            while block := stream.read(1024):
                if len(buffer) + len(block) > 8192:
                    overflow.set()
                    process.kill()
                    return
                buffer.extend(block)
        except (OSError, ValueError):
            overflow.set()
        finally:
            _close_owned_stream(stream)
    def write():
        try:
            process.stdin.write(request)
            process.stdin.flush()
        except OSError:
            pass
        finally:
            _close_owned_stream(process.stdin)
    threads = []
    try:
        if os.name == "nt":
            from row_bot.plugins.worker_ownership import WindowsJob
            job = WindowsJob(process)
        threads = [threading.Thread(target=target, args=args, daemon=True)
            for target, args in ((read, (process.stdout, output)), (read, (process.stderr, errors)), (write, ()))]
        for thread in threads:
            thread.start()
        process.wait(timeout=timeout)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        overflow.set()
    finally:
        if job:
            if not job.close():
                overflow.set()
        elif os.name != "nt":
            try:
                signal_group(process, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                overflow.set()
        elif process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            overflow.set()
        for thread in threads:
            thread.join(timeout=2)
        if not threads:
            for stream in (process.stdin, process.stdout, process.stderr):
                _close_owned_stream(stream)
    if overflow.is_set() or any(thread.is_alive() for thread in threads) or process.returncode != 0:
        raise ValueError("process_control_unavailable")
    return bytes(output)


def _unresolved_workspace_result(
    *,
    command: str,
    root: pathlib.Path,
    workspace_id: str,
) -> CommandResult:
    reason = f"Developer workspace could not be resolved: {workspace_id}"
    return CommandResult(
        command=command,
        cwd=str(root),
        returncode=None,
        stderr=reason,
        decision=ApprovalDecision("block", reason),
    )


def _command_environment() -> dict[str, str]:
    return command_environment()


def _workspace_environment(*, reads: bool, lookalike: bool) -> dict[str, str]:
    """The same for a command that only *reads* and that the person didn't approve themself: Git uses no folder that
    only looks like its own. A ValueError says why it can't run: a Git too old to be told that."""
    from row_bot.tools.shell_tool import unasked_git

    env = _command_environment()
    return {**env, **unasked_git(lookalike, env)} if reads else env


def command_environment() -> dict[str, str]:
    """A workspace command's environment (the agent's shell, Developer Studio): Row-Bot's, without saved keys
    or Row-Bot's own secrets, and without Row-Bot's own Python (G8: ``pip install`` went into the app itself) or
    browsers (a project's own Playwright is another version, and looked for its browsers among Row-Bot's).
    On a Mac without Apple's command-line tools, ``python3``/``pip3`` say there is no Python instead of opening
    the tools' install dialog (G17)."""
    from row_bot.api_keys import child_environment
    from row_bot.sandbox_places import github_variables

    env = {**child_environment(), **github_variables()}
    if _is_own_browsers(env.get("PLAYWRIGHT_BROWSERS_PATH", "")):
        del env["PLAYWRIGHT_BROWSERS_PATH"]
    key = next((name for name in env if name.upper() == "PATH"), "PATH")
    own = _own_python_folders()
    if own:
        env[key] = os.pathsep.join(part for part in env.get(key, "").split(os.pathsep)
                                   if part and os.path.normcase(os.path.abspath(part)) not in own)
    shims = _no_python_shims(env.get(key, ""))
    if shims:
        env[key] = os.pathsep.join(part for part in (shims, env.get(key, "")) if part)
    return _with_projects_python(env, key)


def _with_projects_python(env: dict[str, str], key: str) -> dict[str, str]:
    """The Python Row-Bot installed for the person's code (L3-5), on the PATH: after a Python the computer has,
    and ahead of the Windows Store's stand-in or the no-Python note when it has none."""
    from row_bot import python_runtime

    folders = python_runtime.path_folders()
    if not folders:
        return env
    current = env.get(key, "")
    parts = [current, *folders] if python_runtime.on_path(current) else [*folders, current]
    env[key] = os.pathsep.join(part for part in parts if part)
    return env


def _is_own_browsers(folder: str) -> bool:
    """Whether *folder* is where Row-Bot keeps the Playwright browsers it uses itself: installed with it, in the
    hosted image, or in its data folder. The launchers name it in Row-Bot's environment."""
    if not folder:
        return False
    from row_bot.data_paths import get_row_bot_data_dir

    prefix = pathlib.Path(sys.prefix)  # The installed app's Python, or the image's venv beside its browsers.
    named = os.path.normcase(os.path.realpath(folder))
    return any(named == os.path.normcase(os.path.realpath(place / "playwright-browsers"))
               for place in (prefix, prefix.parent, get_row_bot_data_dir()))


def _own_python_folders() -> set[str]:
    """The bundled interpreter's folders when Row-Bot runs packaged (``<root>/python`` beside ``<root>/app``);
    a developer's venv or the system's Python is never one."""
    import row_bot

    own, base = getattr(sys, "prefix", ""), getattr(sys, "base_prefix", "")
    if not own or own != base:
        return set()
    prefix = pathlib.Path(own).resolve()
    if prefix != pathlib.Path(row_bot.__file__).resolve().parents[3] / "python":
        return set()
    return {os.path.normcase(str(folder)) for folder in (prefix, prefix / "Scripts", prefix / "bin")}


def _no_python_shims(path: str) -> str:
    """macOS only: a folder whose ``python3``/``pip3`` say there's no Python, when the ones found are Apple's
    stubs and the command-line tools aren't installed (each call would open their install dialog); else ""."""
    import shutil

    if getattr(sys, "platform", "") != "darwin" or shutil.which("python3", path=path) != "/usr/bin/python3" \
            or _apple_tools():
        return ""
    from row_bot.data_paths import downloads_dir

    folder = downloads_dir() / "runtimes" / "no-python"
    text = ("#!/bin/sh\necho \"There's no Python on this Mac: Apple's python3 needs its Command Line Developer "
            "Tools, which aren't installed. Python code can't run here until Python is installed (python.org).\" >&2\n"
            "exit 127\n")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("python3", "python", "pip3", "pip"):
            shim = folder / name
            if not shim.is_file() or shim.read_text(encoding="utf-8") != text:
                shim.write_text(text, encoding="utf-8")
            shim.chmod(0o755)
    except OSError:
        logger.warning("The no-Python note for commands couldn't be written", exc_info=True)
        return ""
    return str(folder)


_apple_tools_found: bool | None = None


def _apple_tools() -> bool:
    """Apple's command-line tools are installed (``xcode-select -p`` names their folder); read once."""
    global _apple_tools_found
    if _apple_tools_found is None:
        try:
            _apple_tools_found = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True,  # noqa: S603
                                                timeout=5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            _apple_tools_found = False
    return _apple_tools_found


def split_command(command: str) -> list[str]:
    """Split a simple command without invoking the platform shell."""
    return shlex.split(command, posix=True)


def _command_shells() -> tuple[str, ...]:
    """The shells a command for a code folder may run in: this computer's, and sh in the container (which also splits
    words as a command run without a shell gets them)."""
    from row_bot.tools.reading_commands import SH, shells_here

    return tuple(dict.fromkeys((*shells_here(), SH)))


def _marked(command: str, shell: str = "sh") -> list[tuple[str, str]]:
    """Each character of *command* and how *shell* reads it: "" as it is, "quoted", "escaped", or "mark" for the
    quotes themselves. In a line whose quotes don't end, what follows the last one counts as it is."""
    escape = "`" if shell == "powershell" else "\\"
    marked: list[tuple[str, str]] = []
    quote, opened, escaped = "", 0, False
    for char in command:
        if escaped:
            escaped = False
            marked.append((char, "quoted" if quote else "escaped"))
        elif char == escape and quote != "'":
            escaped = True
            marked.append((char, "quoted" if quote else ""))
        elif quote:
            marked.append((char, "mark" if char == quote else "quoted"))
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote, opened = char, len(marked)
            marked.append((char, "mark"))
        else:
            marked.append((char, ""))
    if quote:
        marked[opened + 1:] = [(char, "") for char, _how in marked[opened + 1:]]
    return marked


def _unquoted_text(command: str, shell: str = "sh") -> str:
    return "".join(char for char, how in _marked(command, shell) if how in ("", "escaped"))


def has_shell_control_operator(command: str, shells: Iterable[str] | None = None) -> bool:
    """Whether *command* chains, pipes or redirects, as any of *shells* reads it: ("sh",) for one that runs without a
    shell, whose words are split as sh splits them."""
    for shell in shells or _command_shells():
        text = "".join(char for char, how in _marked(command, shell) if not how)
        if any(operator in text for operator in _SHELL_CONTROL_OPERATORS):
            return True
    return False


def detect_project_commands(workspace_path: str) -> list[CommandSpec]:
    root = pathlib.Path(workspace_path).expanduser()
    commands: list[CommandSpec] = []
    if (root / "package.json").exists():
        try:
            data = json.loads((root / "package.json").read_text(encoding="utf-8"))
            scripts = data.get("scripts", {}) if isinstance(data, dict) else {}
            if isinstance(scripts, dict):
                package_runner = _detect_js_runner(root)
                if "test" in scripts:
                    commands.append(CommandSpec(f"{package_runner} test", f"{package_runner} test", "test"))
                if "lint" in scripts:
                    commands.append(CommandSpec(f"{package_runner} run lint", f"{package_runner} run lint", "lint"))
                if "typecheck" in scripts:
                    commands.append(CommandSpec(f"{package_runner} run typecheck", f"{package_runner} run typecheck", "typecheck"))
                for dev_name in ("dev", "start"):
                    if dev_name in scripts:
                        commands.append(CommandSpec(f"{package_runner} run {dev_name}", f"{package_runner} run {dev_name}", "server"))
        except Exception:
            pass
    if (root / "pytest.ini").exists() or (root / "pyproject.toml").exists() or (root / "tests").exists():
        commands.append(CommandSpec("pytest", "python -m pytest"))
    if (root / "manage.py").exists():
        commands.append(CommandSpec("Django tests", "python manage.py test"))
    if (root / "Cargo.toml").exists():
        commands.append(CommandSpec("cargo test", "cargo test"))
    if (root / "go.mod").exists():
        commands.append(CommandSpec("go test", "go test ./..."))

    seen: set[str] = set()
    deduped: list[CommandSpec] = []
    for spec in commands:
        if spec.command in seen:
            continue
        seen.add(spec.command)
        deduped.append(spec)
    return deduped


def _detect_js_runner(root: pathlib.Path) -> str:
    if (root / "pnpm-lock.yaml").exists():
        return "pnpm"
    if (root / "yarn.lock").exists():
        return "yarn"
    if (root / "bun.lockb").exists() or (root / "bun.lock").exists():
        return "bun"
    return "npm"


# The most serious action first: a chained command is as serious as its most serious part.
_ACTION_SEVERITY = ("run_install", "run_network", "git_push", "git_pr", "git_commit", "delete",
                    "start_server", "run_command", "run_safe_command")


def _command_parts(command: str, shell: str = "sh") -> list[str]:
    """The commands a line chains with ``&&``, ``||``, ``|``, ``;``, ``&`` or a new line, outside quotes."""
    parts: list[str] = []
    current: list[str] = []
    marked = _marked(command, shell)
    for index, (char, how) in enumerate(marked):
        # An "&" beside a "<" or ">" belongs to a redirect ("2>&1").
        joins = char == "&" and (index > 0 and marked[index - 1][0] in "<>" or marked[index + 1:index + 2] == [(">", "")])
        if not how and char in "&|;\n" and not joins:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def classify_command_action(command: str, shells: Iterable[str] | None = None,
                            folder: str | os.PathLike[str] | None = None) -> str:
    """What *command* does, as the most serious reading of the *shells* that may run it (any that can when not given):
    a chained command counts for its most serious part. *folder* is where it runs, when that is known."""
    raw_text = str(command or "")
    shells = tuple(shells or _command_shells())
    actions: set[str] = set()
    for shell in shells:
        # Each chained command for what it does (5.3.1 A1): "pytest | tee out.txt" is not network use.
        # A redirect can write, so the chain is at least an ordinary command.
        parts = _command_parts(raw_text, shell)
        operator = any(sign in "".join(char for char, how in _marked(raw_text, shell) if not how)
                       for sign in _SHELL_CONTROL_OPERATORS)
        if len(parts) > 1 or operator:
            actions |= {_classify_one_action(part, shell) for part in parts}
            actions.add("run_command")
        else:
            actions.add(_classify_one_action(parts[0] if parts else raw_text, shell))
    if actions == {"run_safe_command"} and not _is_read_only_command(raw_text, shells, folder):
        return "run_command"
    return next(action for action in _ACTION_SEVERITY if action in actions)


def classify_workspace_command(command: str, workspace: object | None, root: pathlib.Path) -> str:
    """``classify_command_action`` for a command as ``run_workspace_shell_command`` runs it: in this computer's shell,
    or in the container's sh."""
    from row_bot.tools.reading_commands import SH, shells_here

    in_container = getattr(workspace, "execution_mode", "") == "docker"
    return classify_command_action(command, (SH,) if in_container else shells_here(), root)


def _classify_one_action(command: str, shell: str) -> str:
    """What one command does; "run_safe_command" when nothing here says it does more than read."""
    text = command.lower()
    unquoted = _unquoted_text(command, shell).lower()
    try:
        tokens = [token.lower() for token in shlex.split(unquoted, posix=True)]
    except ValueError:
        tokens = unquoted.split()

    def has_sequence(*parts: str) -> bool:
        if not parts:
            return False
        width = len(parts)
        return any(tokens[idx:idx + width] == list(parts) for idx in range(0, max(len(tokens) - width + 1, 0)))

    first = tokens[0] if tokens else ""
    if (
        has_sequence("pip", "install")
        or has_sequence("uv", "pip", "install")
        or has_sequence("python", "-m", "pip", "install")
        or has_sequence("python3", "-m", "pip", "install")
        or has_sequence("py", "-m", "pip", "install")
        or has_sequence("pipx", "install")
        or has_sequence("npm", "install")
        or has_sequence("pnpm", "install")
        or has_sequence("yarn", "install")
        or has_sequence("bun", "install")
        or has_sequence("cargo", "install")
        or has_sequence("poetry", "add")
        or has_sequence("uv", "add")
    ):
        return "run_install"
    if first in {"rm", "del", "erase", "rmdir", "unlink"} or has_sequence("remove-item") or "shutil.rmtree" in text:
        return "delete"
    if has_sequence("git", "commit"):
        return "git_commit"
    if has_sequence("git", "push"):
        return "git_push"
    if has_sequence("gh", "pr", "create") or has_sequence("hub", "pull-request") or has_sequence("git", "request-pull"):
        return "git_pr"
    if first in {"curl", "wget"} or "http://" in unquoted or "https://" in unquoted:
        return "run_network"
    if any(token in text for token in ("urlopen(", "requests.get", "requests.post", "httpx.", "aiohttp.")):
        return "run_network"
    if first == "docker":
        return "run_network"
    if any(token in unquoted for token in (" run dev", " start", "serve", "uvicorn", "flask run")):
        return "start_server"
    return "run_safe_command"


_GIT_IDENTITY_KEYS = ("user.name", "user.email", "author.name", "author.email", "committer.name", "committer.email")
_GIT_IDENTITY_VARIABLES = ("git_author_name", "git_author_email", "git_committer_name", "git_committer_email")


# Package managers and installers that put software on the computer for everyone, outside a project and
# outside Row-Bot: (program, the words that install with it; empty for a program that only installs).
_SYSTEM_INSTALLERS = {
    "winget": {"install", "upgrade", "import"}, "choco": {"install", "upgrade"}, "scoop": {"install", "update"},
    "brew": {"install", "upgrade", "reinstall"}, "port": {"install", "upgrade"},
    "apt": {"install", "upgrade", "full-upgrade"}, "apt-get": {"install", "upgrade", "dist-upgrade"},
    "dnf": {"install", "upgrade"}, "yum": {"install", "update"}, "zypper": {"install", "in", "update"},
    "pacman": {"-s", "-syu", "-sy", "-u"}, "snap": {"install"}, "flatpak": {"install"},
    "install-package": set(), "install-module": set(), "add-appxpackage": set(), "msiexec": set(),
}


def installs_system_software(command: str) -> bool:
    """Whether a command installs software on the computer for everyone (winget, Homebrew, apt, an MSI…): only
    the person may decide that. A project's own packages (pip, npm into the project) are not that."""
    text = str(command or "")
    for shell, part in [(shell, part) for shell in _command_shells() for part in _command_parts(text, shell) or [text]]:
        unquoted = _unquoted_text(part, shell).lower()
        try:
            tokens = shlex.split(unquoted, posix=True)
        except ValueError:
            tokens = unquoted.split()
        tokens = [token.removesuffix(".exe") for token in tokens if token not in {"sudo", "doas"}]
        for index, token in enumerate(tokens):
            verbs = _SYSTEM_INSTALLERS.get(token)
            if verbs is not None and (not verbs or verbs & set(tokens[index + 1:])):
                return True
    return False


def sets_git_identity(command: str) -> bool:
    """Whether a command sets or changes the name and email Git records on commits.

    ``git config user.email …`` (any scope, or --unset), ``git -c user.name=… commit`` and the
    GIT_AUTHOR_*/GIT_COMMITTER_* variables all choose who a commit says it is from: only the
    person can choose that. Reading them (``git config --get user.name``) does not.
    """
    text = " ".join(_unquoted_text(str(command or ""), shell) for shell in _command_shells()).lower()
    try:
        tokens = [token.lower() for token in shlex.split(str(command or ""), posix=True)]
    except ValueError:
        tokens = str(command or "").lower().split()
    if any(name in text for name in _GIT_IDENTITY_VARIABLES):
        return True
    if any(token.startswith(tuple(f"{key}=" for key in _GIT_IDENTITY_KEYS)) for token in tokens):
        return True
    if "git" not in tokens or "config" not in tokens:
        return False
    keys = [index for index, token in enumerate(tokens) if token in _GIT_IDENTITY_KEYS]
    if not keys:
        return False
    reading = {"--get", "--get-all", "--get-regexp", "--list", "-l", "--show-origin", "--show-scope"}
    # A value after the key, or --unset/--replace-all, changes it; a bare key or --get only reads it.
    return any(token.startswith("--unset") or token == "--replace-all" for token in tokens) or (
        not reading & set(tokens) and any(index + 1 < len(tokens) for index in keys)
    )


def reviewed_command_action(command: str) -> str:
    """The action for a custom tool's own command: its code was reviewed when the person created the tool,
    so only network, install, delete, Git and server actions still ask."""
    action = classify_command_action(command)
    return "run_safe_command" if action == "run_command" else action


def _is_read_only_command(command: str, shells: Iterable[str], folder: str | os.PathLike[str] | None = None) -> bool:
    from row_bot.tools.reading_commands import only_reads, pipeline

    for shell in shells:
        parts = pipeline(command, shell, folders=True)
        if not parts or len(parts) > 1:
            return False
        first, rest = parts[0][0].lower(), parts[0][1:]
        if first in _VERSION_COMMANDS and (rest in (["--version"], ["-v"], ["-V"]) or (
                rest == ["version"] and first in _VERSION_WORD_COMMANDS)):
            continue
        if first not in _READ_ONLY_COMMANDS and not (first == "git" and rest and rest[0] in _READ_ONLY_GIT):
            return False
        if not only_reads(command, shells=(shell,), folder=folder, folders=True):
            return False
    return True


def _records_checks(func):
    """A finished run of a detected check command counts for Checks (B302); a stopped one doesn't."""
    from functools import wraps

    @wraps(func)
    def run(workspace_path, command, *args, **kwargs):
        result = func(workspace_path, command, *args, **kwargs)
        if result.returncode not in (None, 130) and kwargs.get("workspace_id"):
            from row_bot.developer.check_results import record

            record(str(kwargs["workspace_id"]), workspace_path, command, result.returncode)
        return result

    return run


@_records_checks
def run_workspace_command(
    workspace_path: str,
    command: str,
    approval_mode: ApprovalMode,
    *,
    timeout: int = 120,
    workspace_id: str = "",
    thread_id: str = "",
    detected_test: bool = False,
    reviewed_tool: bool = False,
    confirmed: bool = False,
) -> CommandResult:
    """Run one command without a shell, under the approval mode.

    ``detected_test`` marks one of the project's own detected commands: in the Docker sandbox it runs without
    asking. On this computer it asks like any other code, since the agent can rewrite what a test script runs.
    ``reviewed_tool`` marks a custom tool's own command, reviewed by the person who created the tool.
    """
    root = pathlib.Path(workspace_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Workspace folder does not exist: {workspace_path}")
    action = reviewed_command_action(command) if reviewed_tool else classify_command_action(command, folder=root)
    workspace = None
    if workspace_id:
        try:
            from row_bot.developer.storage import get_workspace
            workspace = get_workspace(workspace_id)
        except Exception:
            workspace = None
        if workspace is None:
            return _unresolved_workspace_result(
                command=command,
                root=root,
                workspace_id=workspace_id,
            )
    if refused := refused_first(command, workspace, root, approval_mode, confirmed=confirmed):
        return refused
    reads, lookalike = action == "run_safe_command", False
    if action == "run_safe_command" and not reviewed_tool and getattr(workspace, "execution_mode", "") != "docker":
        from row_bot.tools.shell_tool import git_reads_a_lookalike

        lookalike = git_reads_a_lookalike(command, root)
        action = "run_command" if lookalike else action
    decision = decide_action(approval_mode, action)  # type: ignore[arg-type]
    if decision.requires_approval and detected_test and getattr(workspace, "execution_mode", "") == "docker":
        decision = ApprovalDecision("allow", "The project's detected commands run in the container without asking.")
    if decision.requires_approval and confirmed:
        decision = ApprovalDecision("allow", "User explicitly approved this command.")
    decision = _apply_docker_network_policy(workspace, action, decision)
    if decision.decision != "allow":
        return CommandResult(
            command=command,
            cwd=str(root),
            returncode=None,
            stderr=decision.reason,
            decision=decision,
        )
    if workspace is not None and workspace.execution_mode == "docker":
        from row_bot.developer.sandbox_runtime import run_docker_sandbox_command

        outcome = run_docker_sandbox_command(
            workspace,
            command,
            thread_id=thread_id,
            timeout=timeout,
        )
        return CommandResult(
            command=command,
            cwd=outcome.cwd,
            returncode=outcome.returncode,
            stdout=outcome.stdout,
            stderr=outcome.stderr,
            decision=decision,
            changed_files=outcome.changed_files,
            execution_mode="docker",
            sandbox_backend=outcome.sandbox_backend,
            sandbox_pending_change_id=outcome.pending_change_id,
        )
    args = local_argv(command, root, own_folder=root if workspace is not None else None)
    try:
        env = _workspace_environment(reads=reads and not reviewed_tool and not (lookalike and confirmed),
                                     lookalike=lookalike)
    except ValueError as exc:
        return CommandResult(command=command, cwd=str(root), returncode=None, stderr=str(exc),
                             decision=ApprovalDecision("block", str(exc)))
    completed = run_cancellable_subprocess(
        args,
        cwd=str(root),
        timeout=timeout,
        text=True,
        env=env,
    )
    if completed.timed_out:
        return CommandResult(
            command=command,
            cwd=str(root),
            returncode=124,
            stdout=completed.stdout[-20_000:],
            stderr=f"Command timed out after {timeout}s.",
            decision=decision,
        )
    if completed.cancelled:
        return CommandResult(
            command=command,
            cwd=str(root),
            returncode=130,
            stdout=completed.stdout[-20_000:],
            stderr=_append_command_note(completed.stderr, "Command stopped by user.")[-20_000:],
            decision=decision,
        )
    return CommandResult(
        command=command,
        cwd=str(root),
        returncode=completed.returncode,
        stdout=completed.stdout[-20_000:],
        stderr=completed.stderr[-20_000:],
        decision=decision,
    )


def local_argv(command: str, root: pathlib.Path, *, own_folder: pathlib.Path | None = None,
               shell: bool = False) -> list[str]:
    """What runs *command* in *root* on this computer, through its shell or as one program. A command that would
    delete the workspace or a code folder raises ``DeleteRefused``, whatever was asked before. *own_folder*: the code
    folder whose own chat runs it."""
    from row_bot.tools.workspace_delete import refuse_delete

    refuse_delete(command, root, split=not shell, own_folder=own_folder)
    return _platform_shell_args(command) if shell else split_command(command)


def refused_first(command: str, workspace: object | None, root: pathlib.Path, approval_mode: str, *,
                  confirmed: bool = False, shell: bool = False) -> CommandResult | None:
    """What never runs, whatever anyone approves, refused before its card: in a sandbox, a command that reaches the
    Row-Bot that made it; and one that would delete the workspace, a code folder or a folder that holds one. In a
    container the real folder is out of reach (it works on a copy). On Hands-off, where nobody is asked, a recursive
    delete whose target can't be read doesn't run either."""
    from row_bot.approval_policy import normalize_approval_mode
    from row_bot.tools.shell_tool import outside_refusal
    from row_bot.tools.workspace_delete import UNREAD_DELETE_REFUSAL, delete_check, split_delete_check

    container = getattr(workspace, "execution_mode", "") == "docker"
    refused = outside_refusal(command, container=container)
    if not refused and not container:
        refused, unread = (delete_check if shell else split_delete_check)(
            command, root, own_folder=root if workspace is not None else None)
        if unread and not refused and not confirmed and normalize_approval_mode(approval_mode) == "full":
            refused = UNREAD_DELETE_REFUSAL
    return CommandResult(command=command, cwd=str(root), returncode=None, stderr=refused,
                         decision=ApprovalDecision("block", refused)) if refused else None


@_records_checks
def run_workspace_shell_command(
    workspace_path: str,
    command: str,
    approval_mode: ApprovalMode,
    *,
    workspace_id: str,
    thread_id: str,
    timeout: int = 120,
    confirmed: bool = False,
    by_person: bool | None = None,
) -> CommandResult:
    """Run a shell command in the workspace and ledger file side effects.

    This is the Developer-native escape hatch for repo-specific commands.
    Action-capable commands follow the shared thread approval mode. *by_person*: whether the person themself
    *confirmed* it (as when it isn't given), not the reviewer or a standing rule.
    """
    from row_bot.data_paths import is_private_data_path
    from row_bot.tools.command_paths import Reach
    from row_bot.tools.shell_tool import (git_reads_a_lookalike, outside_workspace_reach, private_data_reach,
                                          private_data_refusal)

    root = pathlib.Path(workspace_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Workspace folder does not exist: {workspace_path}")

    workspace = None
    if workspace_id:
        try:
            from row_bot.developer.storage import get_workspace
            workspace = get_workspace(workspace_id)
        except Exception:
            workspace = None
    if workspace_id and workspace is None:
        return _unresolved_workspace_result(
            command=command,
            root=root,
            workspace_id=workspace_id,
        )
    if refused := refused_first(command, workspace, root, approval_mode, confirmed=confirmed, shell=True):
        return refused
    action = classify_workspace_command(command, workspace, root)
    reads, lookalike = action == "run_safe_command", False
    if getattr(workspace, "execution_mode", "") != "docker":
        reach = Reach.NO if is_private_data_path(root) else private_data_reach(command, root)
        if reach is Reach.YES and (refused := private_data_refusal()):
            return CommandResult(command=command, cwd=str(root), returncode=None, stderr=refused,
                                 decision=ApprovalDecision("block", refused))
        # A read outside the code folder asks, as the file tools do (5.6 run_cmd); in the container it can't reach.
        lookalike = action == "run_safe_command" and git_reads_a_lookalike(command, root)
        if action == "run_safe_command" and (lookalike or reach is not Reach.NO
                                            or outside_workspace_reach(command, root, root)):
            action = "run_command"
    decision = decide_action(approval_mode, action)  # type: ignore[arg-type]
    decision = _apply_docker_network_policy(workspace, action, decision)
    if decision.requires_approval and confirmed:
        decision = ApprovalDecision("allow", "User explicitly approved this shell command.")
    decision = _apply_docker_network_policy(workspace, action, decision)
    if not decision.allowed:
        return CommandResult(
            command=command,
            cwd=str(root),
            returncode=None,
            stderr=decision.reason,
            decision=decision,
        )

    if workspace is not None and workspace.execution_mode == "docker":
        from row_bot.developer.sandbox_runtime import run_docker_sandbox_command

        outcome = run_docker_sandbox_command(
            workspace,
            command,
            thread_id=thread_id,
            timeout=timeout,
        )
        return CommandResult(
            command=command,
            cwd=outcome.cwd,
            returncode=outcome.returncode,
            stdout=outcome.stdout,
            stderr=outcome.stderr,
            decision=decision,
            changed_files=outcome.changed_files,
            execution_mode="docker",
            sandbox_backend=outcome.sandbox_backend,
            sandbox_pending_change_id=outcome.pending_change_id,
        )

    try:
        by_person = confirmed if by_person is None else by_person
        env = _workspace_environment(reads=reads and not (action != "run_safe_command" and by_person),
                                     lookalike=lookalike)
    except ValueError as exc:
        return CommandResult(command=command, cwd=str(root), returncode=None, stderr=str(exc),
                             decision=ApprovalDecision("block", str(exc)))
    before = _snapshot_changed_files(root)
    completed = run_cancellable_subprocess(
        local_argv(command, root, own_folder=root if workspace is not None else None, shell=True),
        cwd=str(root),
        timeout=timeout,
        text=True,
        env=env,
    )
    if completed.timed_out:
        return CommandResult(
            command=command,
            cwd=str(root),
            returncode=124,
            stdout=completed.stdout[-20_000:],
            stderr=f"Command timed out after {timeout}s.",
            decision=decision,
        )
    if completed.cancelled:
        return CommandResult(
            command=command,
            cwd=str(root),
            returncode=130,
            stdout=completed.stdout[-20_000:],
            stderr=_append_command_note(completed.stderr, "Command stopped by user.")[-20_000:],
            decision=decision,
        )
    after = _snapshot_changed_files(root)
    changed_paths = sorted(set(before) | set(after))
    file_changes: list[FileChange] = []
    for rel_path in changed_paths:
        before_text = before.get(rel_path)
        if rel_path not in before:
            before_text = _head_text(root, rel_path)
        after_text = after.get(rel_path)
        if change_ledger.text_hash(before_text) == change_ledger.text_hash(after_text):
            continue
        if before_text is None and after_text is not None:
            action_name = "create"
        elif before_text is not None and after_text is None:
            action_name = "delete"
        else:
            action_name = "update"
        file_changes.append(
            FileChange(
                path=rel_path,
                action=action_name,
                before_hash=change_ledger.text_hash(before_text),
                after_hash=change_ledger.text_hash(after_text),
                before_text=before_text,
            )
        )
    if file_changes:
        change_ledger.record_change_set(
            workspace_id=workspace_id,
            thread_id=thread_id,
            summary=f"Shell command: {command[:120]}",
            files=file_changes,
        )
    return CommandResult(
        command=command,
        cwd=str(root),
        returncode=completed.returncode,
        stdout=completed.stdout[-20_000:],
        stderr=completed.stderr[-20_000:],
        decision=decision,
        changed_files=[item.path for item in file_changes],
    )


def _apply_docker_network_policy(workspace, action: str, decision: ApprovalDecision) -> ApprovalDecision:
    if (
        workspace is not None
        and getattr(workspace, "execution_mode", "") == "docker"
        and action in {"run_network", "run_install"}
        and getattr(workspace, "sandbox_network", "off") == "off"
    ):
        label = "package install" if action == "run_install" else "network command"
        return ApprovalDecision(
            "block",
            f"The container network is Off. Switch the container network to Ask or On before running this {label}.",
        )
    return decision


def _platform_shell_args(command: str) -> list[str]:
    if os.name == "nt":
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command]
    return ["/bin/sh", "-lc", command]


def _append_command_note(output: str, note: str) -> str:
    text = str(output or "").rstrip()
    return f"{text}\n{note}" if text else note


def _snapshot_changed_files(root: pathlib.Path) -> dict[str, str | None]:
    paths = _git_status_paths(root)
    snapshot: dict[str, str | None] = {}
    for rel_path in paths:
        target = (root / rel_path).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            continue
        if not target.exists() or not target.is_file():
            snapshot[rel_path] = None
            continue
        if not _looks_text(target):
            snapshot[rel_path] = None
            continue
        try:
            snapshot[rel_path] = target.read_text(encoding="utf-8", errors="replace")
        except Exception:
            snapshot[rel_path] = None
    return snapshot


def _git_status_paths(root: pathlib.Path) -> set[str]:
    try:
        # Unquoted names, each ended by a NUL: a space or a letter outside ASCII reads as it is.
        proc = subprocess.run(
            ["git", "status", "--porcelain", "-z", "-uall"],
            cwd=str(root),
            env=own_git_environment(root),
            capture_output=True,
            timeout=10,
            check=False,
        )
    except Exception:
        return set()
    paths: set[str] = set()
    entries = iter(proc.stdout.decode("utf-8", errors="surrogateescape").split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        paths.add(entry[3:])
        if set(entry[:2]) & {"R", "C"} and (old := next(entries, "")):  # The name it had comes after it.
            paths.add(old)
    # Git counts these from the top of the repository; the code folder may be a folder inside it.
    prefix = folder_prefix(root) if paths else ""
    return set() if prefix is None else {path.removeprefix(prefix) for path in paths if path.startswith(prefix)}


def _head_text(root: pathlib.Path, rel_path: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "show", f"HEAD:./{rel_path}"],
            cwd=str(root),
            env=own_git_environment(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def _looks_text(path: pathlib.Path, *, sniff_bytes: int = 4096) -> bool:
    try:
        data = path.read_bytes()[:sniff_bytes]
    except Exception:
        return False
    return b"\0" not in data


def start_workspace_process(
    workspace_path: str,
    command: str,
    approval_mode: ApprovalMode,
    *,
    workspace_id: str = "",
    thread_id: str = "",
    confirmed: bool = False,
) -> CommandResult:
    """Start a tracked long-running process for later cleanup.

    ``confirmed``: the approval it needs was given (by the person, or by the level through
    ``tools.approval_gate``).

    This is intentionally small for the first Developer phase. The UI does not
    expose arbitrary server starts yet, but this gives future preview/server
    flows one cleanup path instead of ad hoc subprocess management.
    """
    root = pathlib.Path(workspace_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Workspace folder does not exist: {workspace_path}")
    action = classify_command_action(command)
    if action in {"run_safe_command", "run_command"}:
        action = "start_server"
    workspace = None
    if workspace_id:
        try:
            from row_bot.developer.storage import get_workspace
            workspace = get_workspace(workspace_id)
        except Exception:
            workspace = None
        if workspace is None:
            return _unresolved_workspace_result(
                command=command,
                root=root,
                workspace_id=workspace_id,
            )
    if refused := refused_first(command, workspace, root, approval_mode, confirmed=confirmed):
        return refused
    decision = decide_action(approval_mode, action)  # type: ignore[arg-type]
    if decision.requires_approval and confirmed:
        decision = ApprovalDecision("allow", "User explicitly approved this server command.")
    if decision.decision != "allow":
        return CommandResult(command=command, cwd=str(root), returncode=None, stderr=decision.reason, decision=decision)
    if workspace is not None and workspace.execution_mode == "docker":
        from row_bot.developer.sandbox_runtime import start_docker_sandbox_process

        outcome = start_docker_sandbox_process(workspace, command, thread_id=thread_id)
        return CommandResult(
            command=command,
            cwd=outcome.cwd,
            returncode=outcome.returncode,
            stdout=outcome.stdout,
            stderr=outcome.stderr,
            decision=decision,
            execution_mode="docker",
            sandbox_backend=outcome.sandbox_backend,
        )

    argv = local_argv(command, root, own_folder=root if workspace is not None else None)
    state = launch_tracked_process(root, argv, command)
    return CommandResult(command=command, cwd=str(root), returncode=0 if not state.code else None,
        stdout=f"Started PID {state.process.pid}" if not state.code else "", decision=decision,
        process_id=state.process_id, code=state.code)
