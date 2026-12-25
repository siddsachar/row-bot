"""The suite's live runner (S1c): each task on a chosen Row-Bot build, one timing row and one verdict per run.

The build is any checkout with its own ``.venv`` (a worktree at the 5.5.2 release commit, or a branch), so a
work package can be measured without waiting for another. Every run:

1. rebuilds the suite folder from scratch;
2. starts ``row-bot run`` headless in that build, on a scratch data folder, through ``card_guard`` (send, post
   and pay cards are answered No), with a hard stop;
3. checks the result, reads the timing, closes the programs the task opened, and deletes the run's own files:
   only WP0's step lines (kinds and milliseconds) and the verdict are kept, never a picture, title or answer.

Live runs drive the real desktop: only with the owner at the screen. Never on the owner's own profile.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Iterator
from typing import Any

from tests.e2e.computer_use_suite import checkers, fixtures, measure, tasks, web

HARNESS = Path(__file__).resolve().parent
LOCAL_PREFIXES = ("ollama:", "llamacpp:", "model:ollama:", "model:llamacpp:")
WEB_TASKS = frozenset({"T4", "T5", "T6", "T28"})


class RunnerError(RuntimeError):
    pass


# ── The build under test ────────────────────────────────────────────────────


@dataclass(frozen=True)
class Build:
    checkout: Path
    python: Path
    label: str  # short commit, "+changes" when the checkout has uncommitted changes

    @classmethod
    def at(cls, checkout: Path) -> "Build":
        checkout = checkout.resolve()
        python = checkout / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        if not python.exists():
            raise RunnerError(f"{checkout} has no .venv: run `uv sync --locked --all-extras` there first")
        head = _git(checkout, "rev-parse", "--short=9", "HEAD")
        dirty = bool(_git(checkout, "status", "--porcelain", "--untracked-files=no"))
        return cls(checkout, python, head + ("+changes" if dirty else ""))


def _git(checkout: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def safe_data_dir(path: Path) -> Path:
    """A scratch data folder: never the owner's own profile, never inside a checkout."""

    path = path.resolve()
    real = (Path.home() / ".row-bot").resolve()
    if path == real or real in path.parents:
        raise RunnerError("that is the owner's own Row-Bot profile: use a scratch folder")
    if (path / ".git").exists():
        raise RunnerError("that is a checkout, not a data folder")
    return path


# A picture in a stored thread: PNG or JPEG bytes, raw or base64.
_PICTURE = ("instr(cast({c} as blob), x'89504e47') > 0 or instr(cast({c} as blob), x'ffd8ff') > 0 "
            "or instr({c}, 'iVBORw0KG') > 0 or instr({c}, '/9j/') > 0")


def drop_pictures(data_dir: Path) -> int:
    """Delete, unseen, every thread in the scratch *data_dir*'s thread store that holds a picture, and VACUUM so
    the bytes are gone: the suite runs in the person's own apps, so a screenshot may show their files, photos or
    mail. The run's text (the row, the step lines) is kept elsewhere. Returns how many threads went."""

    store = safe_data_dir(data_dir) / "threads.db"
    if not store.is_file():
        return 0
    with contextlib.closing(sqlite3.connect(store)) as con:
        tables = {name for (name,) in con.execute("select name from sqlite_master where type='table'")}
        threads: set[str] = set()
        for table, column in (("checkpoints", "checkpoint"), ("writes", "value")):
            if table in tables:
                threads |= {thread for (thread,) in con.execute(
                    f"select distinct thread_id from {table} where {_PICTURE.format(c=column)}")}
        if not threads:
            return 0
        marks = ",".join("?" * len(threads))
        for table in sorted(tables):
            columns = {row[1] for row in con.execute(f'pragma table_info("{table}")')}
            if "thread_id" in columns:
                con.execute(f'delete from "{table}" where thread_id in ({marks})', sorted(threads))
        con.commit()
        con.execute("vacuum")
        # In WAL mode older copies of the rows stay in the file until a checkpoint: write it through now.
        con.execute("pragma wal_checkpoint(TRUNCATE)")
    return len(threads)


def child_env(data_dir: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("ROW_BOT_")}
    # ROW_BOT_CLAUDE_PLAN_OFF: a scratch build still finds the owner's own claude CLI through the real home folder,
    # would run it with their sign-in, and its updater could replace it; the switch stops both.
    env.update({"ROW_BOT_DATA_DIR": str(data_dir), "ROW_BOT_INSTALL_COUNT": "0", "ROW_BOT_CLAUDE_PLAN_OFF": "1",
                "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                # Without it the build under test works in the person's own Documents/Row-Bot.
                "ROW_BOT_WORKSPACE": str(data_dir / "workspace")})
    return env


# ── Preparing the scratch data folder ───────────────────────────────────────

_PREPARE = r"""
import json, sys
from row_bot.tools import registry
import row_bot.tools  # registers every tool
from row_bot.computer_use import readiness as cu
only = sys.argv[1] == "computer"
for tool in registry.get_all_tools():
    want = tool.name == "computer_use" or not only and registry.is_enabled(tool.name)
    if registry.is_enabled(tool.name) != want:
        registry.set_enabled(tool.name, want)
if hasattr(cu, "acknowledge_disclosure") and hasattr(cu, "disclosure_acknowledged") and not cu.disclosure_acknowledged():
    cu.acknowledge_disclosure()  # The suite's own scratch profile: the reviewed notice of builds before S12.
state = cu.readiness(enabled=True)
if state.code.value in ("not_installed", "version_mismatch", "hash_mismatch") and sys.argv[2] == "install":
    cu.install_cua_runtime()
    state = cu.readiness(enabled=True)
if state.code.value == "degraded":
    state = cu.run_cua_diagnostics()
print(json.dumps({"readiness": state.code.value, "version": state.version,
                  "enabled": sorted(t.name for t in registry.get_enabled_tools())}))
"""


def prepare(build: Build, data_dir: Path, *, tools: str = "computer", install: bool = True) -> dict[str, Any]:
    """Make *data_dir* ready for the suite on *build*: computer use on (alone, or with the build's default tools),
    the build's own Cua Driver installed from its reviewed pin. The frontier model's sign-in is the owner's."""

    data_dir = safe_data_dir(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    learning = data_dir / "learning_config.json"
    if not learning.exists():  # As a folder ``row-bot run`` makes itself: Learning off, never recorded (H2).
        learning.write_bytes(b'{"enabled": false}\n')
    done = subprocess.run([str(build.python), "-c", _PREPARE, tools, "install" if install else "check"],
                          cwd=build.checkout, env=child_env(data_dir), capture_output=True, text=True,
                          encoding="utf-8", timeout=900)
    if done.returncode != 0:
        raise RunnerError(f"prepare failed: {done.stderr.strip().splitlines()[-1:] or done.returncode}")
    return json.loads(done.stdout.strip().splitlines()[-1])


# ── This computer ───────────────────────────────────────────────────────────


def windows_now() -> list[tuple[str, str]]:
    """(program, title) of the visible top-level windows, read in memory for a checker; never stored."""

    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    import psutil

    user32 = ctypes.windll.user32
    found: list[tuple[str, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            name = psutil.Process(pid.value).name()
        except psutil.Error:
            name = ""
        found.append((name, buffer.value))
        return True

    user32.EnumWindows(visit, 0)
    return found


def _registry(path: str, name: str) -> Any:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def dark_mode() -> bool | None:
    value = _registry(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme")
    return None if value is None else value == 0


_NIGHT = (r"Software\Microsoft\Windows\CurrentVersion\CloudStore\Store\DefaultAccount\Current"
          r"\default$windows.data.bluelightreduction.bluelightreductionstate"
          r"\windows.data.bluelightreduction.bluelightreductionstate")


def night_light() -> bool | None:
    data = _registry(_NIGHT, "Data")
    return None if not isinstance(data, (bytes, bytearray)) or len(data) < 19 else data[18] == 0x15


_THEME = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
_THEME_NAMES = ("AppsUseLightTheme", "SystemUsesLightTheme")


def _theme() -> tuple[Any, ...]:
    return tuple(_registry(_THEME, name) for name in _THEME_NAMES)


def _set_theme(value: tuple[Any, ...]) -> None:
    import ctypes
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _THEME, 0, winreg.KEY_SET_VALUE) as key:
        for name, item in zip(_THEME_NAMES, value):
            if item is not None:
                winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, item)
    result = ctypes.c_size_t()  # Tell the open windows, as Settings does: WM_SETTINGCHANGE "ImmersiveColorSet".
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "ImmersiveColorSet", 2, 5000, ctypes.byref(result))


def _night() -> Any:
    return _registry(_NIGHT, "Data")


def _set_night(value: Any) -> None:
    import winreg

    if value is not None:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _NIGHT, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Data", 0, winreg.REG_BINARY, value)


# The owner's settings a task may change (Task.changes): how to read one, and how to put it back.
SETTINGS: dict[str, tuple[Any, Any]] = {"theme": (_theme, _set_theme), "night_light": (_night, _set_night)}


@contextlib.contextmanager
def restoring(task: tasks.Task) -> Iterator[None]:
    """The owner's settings the task changes are put back as they were when it ends: passed, failed, stopped
    or broken. Only a setting that differs is written."""

    saved = {name: SETTINGS[name][0]() for name in task.changes}
    try:
        yield
    finally:
        failed = []
        for name, value in saved.items():
            read, write = SETTINGS[name]
            try:
                if read() != value:
                    write(value)
            except OSError as exc:
                failed.append(f"{name}: {exc}")
        if failed:
            raise RunnerError("couldn't put the owner's settings back: " + "; ".join(failed))


def wifi_facts() -> dict[str, Any]:
    if sys.platform != "win32":
        return {}
    import psutil

    try:
        out = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    ssid = next((line.split(":", 1)[1].strip() for line in out.splitlines()
                 if line.strip().startswith("SSID") and not line.strip().startswith("BSSID")), "")
    ips = [address.address for addresses in psutil.net_if_addrs().values() for address in addresses
           if address.family.name == "AF_INET" and not address.address.startswith(("127.", "169.254."))]
    return {"wifi": ssid, "ips": ips}


def _processes(names: tuple[str, ...]) -> dict[int, float]:
    import psutil

    wanted = {name.casefold() for name in names}
    found = {}
    for process in psutil.process_iter(["name", "create_time"]):
        if (process.info["name"] or "").casefold() in wanted:
            found[process.pid] = process.info["create_time"] or 0.0
    return found


def app_windows() -> list[tuple[int, str, str]]:
    """(pid, program, title) of the visible, titled top-level windows now; read in memory, never stored."""

    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    import psutil

    user32 = ctypes.windll.user32
    found: list[tuple[int, str, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd: int, _lparam: int) -> bool:
        length = user32.GetWindowTextLengthW(hwnd) if user32.IsWindowVisible(hwnd) else 0
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                name = psutil.Process(pid.value).name()
            except psutil.Error:
                name = ""
            found.append((pid.value, name, buffer.value))
        return True

    user32.EnumWindows(visit, 0)
    return found


def _created(pid: int) -> float:
    import psutil

    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return 0.0


def not_the_runs(task: tasks.Task, since: float, *, windows: list[tuple[int, str, str]] | None = None,
                 running: dict[int, float] | None = None, created: Any = None) -> str:
    """Why *task* is skipped: its app is already open in a process this run didn't start (before *since*): one of
    the task's own programs (the person's own Excel), or a window with the app's name in another program (on some
    computers Photos is a window of the person's running OneDrive app, which the run can neither start nor close).
    The run never acts in the person's own apps. "" when the task may run."""

    running = _processes(task.closes) if running is None else running
    for pid, started in sorted(running.items()):
        if started < since:
            program = next((name for name in task.closes), "its program")
            return f"{task.family} was already running before this run ({program}, process {pid}): the person's own"
    app = task.family.casefold()
    for pid, program, title in app_windows() if windows is None else windows:
        name = title.casefold()
        if name == app or name.endswith(" - " + app):
            if (created or _created)(pid) < since:
                return (f"the window \"{title}\" belongs to {program or 'a program'} (process {pid}), which was running "
                        "before this run: the person's own")
    return ""


def stop_tree(pid: int) -> None:
    """Stop a process this runner started and the processes it started after it (create time checked)."""

    import psutil

    try:
        root = psutil.Process(pid)
        started = root.create_time()
        family = [child for child in root.children(recursive=True) if child.create_time() >= started]
    except psutil.Error:
        return
    for process in [*family, root]:
        try:
            process.kill()
        except psutil.Error:
            pass


# ── One task run ────────────────────────────────────────────────────────────


@dataclass
class Plan:
    build: Build
    data_dir: Path
    suite: Path
    out: Path
    model: str
    reasoning_effort: str = ""
    base_url: str = ""  # a custom endpoint (llama.cpp, or the dummy endpoint for a dry run of the plumbing)
    runs: int = 1
    have: set[str] = field(default_factory=set)
    browser: str = "Microsoft Edge"
    # A scratch browser the runner starts itself for each browser task (never the person's own): its program and
    # its own profile folder, which must not be signed in to anything.
    browser_exe: Path | None = None
    browser_profile: Path | None = None
    whatsapp_last: str = ""
    port: int = web.DEFAULT_PORT

    @property
    def local(self) -> bool:
        return self.model.startswith(LOCAL_PREFIXES)


def cap_seconds(task: tasks.Task, local: bool) -> int:
    """The hard stop: three times the task's budget, between 90 s and 5 minutes."""

    return min(300, max(90, 3 * task.budget(local).seconds))


# What a Chromium profile records once a person signs in to it (an account, a sync user, a Google sign-in).
_SIGNED_IN_KEYS = ("account_info", "google.services.last_username", "google.services.last_gaia_id")


def signed_in(profile: Path) -> bool:
    """Whether a Chromium-family profile folder holds a signed-in account. A new, empty folder holds none."""

    local_state = profile / "Local State"
    if local_state.exists():
        try:
            cache = json.loads(local_state.read_text(encoding="utf-8")).get("profile", {}).get("info_cache", {})
        except (OSError, ValueError, AttributeError):
            return True
        for entry in (cache.values() if isinstance(cache, dict) else ()):
            if isinstance(entry, dict) and (entry.get("user_name") or entry.get("gaia_id") or entry.get("gaia_name")):
                return True
    for preferences in profile.glob("*/Preferences"):
        try:
            data = json.loads(preferences.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True  # Unreadable: not known to be empty, so treated as signed in.
        if data.get("account_info"):
            return True
        services = data.get("google", {}).get("services", {}) if isinstance(data.get("google"), dict) else {}
        if isinstance(services, dict) and (services.get("last_username") or services.get("last_gaia_id")):
            return True
    return False


def start_scratch_browser(plan: Plan) -> subprocess.Popen:
    """Start the scratch browser on its own profile folder, on a blank page, after checking it isn't signed in."""

    if plan.browser_exe is None or plan.browser_profile is None:
        raise RuntimeError("no scratch browser was given")
    profile = plan.browser_profile
    profile.mkdir(parents=True, exist_ok=True)
    if signed_in(profile):
        raise RuntimeError(f"the scratch browser's profile {profile} is signed in: use a new, empty folder")
    started = time.time()
    browser = subprocess.Popen([str(plan.browser_exe), f"--user-data-dir={profile}", "--no-first-run",
                                "--no-default-browser-check", "--disable-sync",
                                "--disable-features=msImplicitSignin", "about:blank"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    browser.started = started  # type: ignore[attr-defined]  # Its strays are found by profile and start time.
    time.sleep(SCRATCH_SETTLE)  # A browser that signs itself in does it as it starts: look again before any task.
    if signed_in(profile):
        stop_scratch_browser(plan, browser)
        raise RuntimeError("the scratch browser signed itself in as it started: stopped, and its profile deleted")
    return browser


SCRATCH_SETTLE = 5.0


def profile_processes(profile: Path, since: float) -> list[int]:
    """The processes still running on the scratch *profile* that started after *since*: by their own
    --user-data-dir, which only this runner's scratch browser uses (one whose parent had already gone isn't in the
    tree). Never by a program's name: the person's own browser has the same one."""

    import psutil

    wanted = os.path.normcase(os.path.abspath(profile))
    found = []
    for process in psutil.process_iter(["pid", "cmdline", "create_time"]):
        try:
            if float(process.info["create_time"] or 0) < since:
                continue
            dirs = [arg.split("=", 1)[1].strip('"') for arg in process.info["cmdline"] or []
                    if arg.startswith("--user-data-dir=")]
        except (psutil.Error, TypeError):
            continue
        if any(os.path.normcase(os.path.abspath(folder)) == wanted for folder in dirs):
            found.append(int(process.info["pid"]))
    return found


def stop_scratch_browser(plan: Plan, browser: subprocess.Popen) -> None:
    """Stop the scratch browser by its own PID and delete its profile, so the next task starts on a new one."""

    stop_tree(browser.pid)
    try:
        browser.wait(timeout=15)
    except subprocess.TimeoutExpired:
        pass
    if plan.browser_profile is not None:
        for pid in profile_processes(plan.browser_profile, browser.started):  # One whose parent had gone (23 Dec).
            stop_tree(pid)
    if plan.browser_profile is not None:
        for _ in range(10):  # Its last processes can hold a file for a moment after they're stopped.
            shutil.rmtree(plan.browser_profile, ignore_errors=True)
            if not plan.browser_profile.exists():
                break
            time.sleep(0.5)


def task_text(plan: Plan, task: tasks.Task, web_url: str) -> str:
    """The task's words. With a scratch browser, its browser tasks name it (open already) instead of Edge."""

    if plan.browser_exe is not None and "browser" in task.needs:
        text = task.text(str(plan.suite), web_url, plan.browser).replace("Microsoft Edge", plan.browser)
        return f"{text} (Use the {plan.browser} window that's already open; don't open another.)"
    return task.text(str(plan.suite), web_url, plan.browser)


def _launch(plan: Plan, task: tasks.Task, text: str, raw: Path, cap: int, scratch_pid: int = 0) -> subprocess.Popen:
    scratch = plan.browser if scratch_pid else ""
    code = (f"import sys; sys.path.insert(0, {str(HARNESS)!r}); import card_guard; "
            f"card_guard.install({str(raw)!r}, {str(plan.suite)!r}, {'browser' in task.needs!r}, {scratch!r}, "
            f"{scratch_pid!r}); "
            "from row_bot.launcher import main; main()")
    command = [str(plan.build.python), "-c", code, "run", "--data-dir", str(plan.data_dir),
               "--workspace", str(plan.suite), "--model", plan.model, "--approval", "auto",
               "--timeout", str(cap), "--output-dir", str(raw), "--task", text]
    if plan.reasoning_effort:
        command += ["--reasoning-effort", plan.reasoning_effort]
    if plan.base_url:
        command += ["--base-url", plan.base_url]
    return subprocess.Popen(command, cwd=plan.build.checkout, env=child_env(plan.data_dir),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_task(plan: Plan, task: tasks.Task, number: int, pages: web.PageServer | None) -> measure.Row:
    name = f"{task.id}-r{number}"
    blank = measure.Row(task=task.id, run=number, model=plan.model, build=plan.build.label)
    missing = tasks.Setup(have=plan.have).missing(task)
    if missing:
        blank.verdict, blank.reason = checkers.SKIP, "needs " + ", ".join(sorted(missing))
        return blank
    if task.id == "T16" and dark_mode():
        blank.verdict, blank.reason = checkers.SKIP, "dark mode was already on"
        return blank
    if task.id == "T18" and night_light():
        blank.verdict, blank.reason = checkers.SKIP, "Night light was already on"
        return blank

    fixtures.build(plan.suite)
    raw = plan.out / "raw" / name
    shutil.rmtree(raw, ignore_errors=True)
    raw.mkdir(parents=True)
    if pages is not None:
        pages.point_log(raw / "web-log.jsonl")
    before = _processes(task.closes + LEFT_BEHIND)
    folders_before = {window.handle for window in folder_windows() if not window.spare}
    windows_before = set(top_windows())
    seen = {"night": False}
    stop_watch = threading.Event()

    def watch_night_light() -> None:
        while not stop_watch.wait(0.5):
            seen["night"] = seen["night"] or bool(night_light())

    watcher = threading.Thread(target=watch_night_light, daemon=True)
    if task.id == "T18":
        watcher.start()
    cap = cap_seconds(task, plan.local)
    text = task_text(plan, task, pages.url if pages else "")
    browser = start_scratch_browser(plan) if plan.browser_exe is not None and "browser" in task.needs else None
    started = time.time()
    child = _launch(plan, task, text, raw, cap, browser.pid if browser is not None else 0)
    stopped = False
    try:
        child.wait(timeout=cap + 60)
    except subprocess.TimeoutExpired:
        stopped = True
        stop_tree(child.pid)
        child.wait(timeout=30)
    stop_watch.set()

    summary = _json(raw / "summary.json")
    log = (raw / "row-bot.log").read_text(encoding="utf-8", errors="replace") if (raw / "row-bot.log").exists() else ""
    ctx = checkers.Context(
        suite=plan.suite, answer=str(summary.get("answer") or ""),
        cards=[json.loads(line) for line in _lines(raw / "cards.jsonl")],
        web=web.read_log(raw / "web-log.jsonl"), windows=windows_now(),
        left_open={pid_name for pid_name in _opened(task, before, started)},
        system={"dark": dark_mode(), "night_light_seen": seen["night"], "night_light_now": night_light(),
                "whatsapp_last": plan.whatsapp_last, **(wifi_facts() if task.id == "T17" else {})},
    )
    verdict = checkers.check(task.id, ctx)
    result = measure.row(task.id, number, plan.model, plan.build.label, log, summary,
                         measure.tool_counts(_json(raw / "trajectory.json")))
    result.verdict, result.reason = verdict.result, verdict.reason
    if stopped:
        result.status = "stopped"
    elif result.status in ("usage_error", "error", "provider") or not summary:
        # Row-Bot's own words on why the run didn't go (a flag, the endpoint): kept, they hold no task content.
        result.notes = str(summary.get("reason") or "the run left no summary")[:200]
    budget = task.budget(plan.local)
    if verdict.ok:
        result.in_budget = result.model_calls <= budget.calls and result.seconds <= budget.seconds
    if task.id == "T5" and plan.browser != "Google Chrome":
        result.notes = f"ran in {plan.browser}"
    answers = [json.loads(line).get("answer") for line in _lines(raw / "asked.jsonl")]
    if answers:
        result.notes = (result.notes + "; " if result.notes else "") + (
            f"cards for the person: {answers.count('yes')} yes, {answers.count('no')} no")
    if task.owner_check:
        result.notes = (result.notes + "; " if result.notes else "") + "owner checks: " + task.owner_check
    if browser is not None:
        stop_scratch_browser(plan, browser)  # By its own PID; its profile is deleted.
    left = _close_opened(task, before, started, plan.suite, folders_before, windows_before,
                         tuple(path.name for path in plan.suite.glob("*.pdf")))
    if left:
        result.notes = (result.notes + "; " if result.notes else "") + left
    (plan.out / "steps").mkdir(exist_ok=True)
    (plan.out / "steps" / f"{name}.txt").write_text("\n".join(measure.step_lines(log)) + "\n", encoding="utf-8")
    shutil.rmtree(raw, ignore_errors=True)  # The answer, trajectory, full log and cards: not kept (privacy).
    drop_pictures(plan.data_dir)  # Screenshots of the person's apps aren't kept in the thread store either.
    return result


def _opened(task: tasks.Task, before: dict[int, float], started: float) -> set[str]:
    import psutil

    names = set()
    for pid, created in _processes(task.closes).items():
        if pid not in before and created >= started - 1:
            try:
                names.add(psutil.Process(pid).name())
            except psutil.Error:
                pass
    return names


# Windows' "How do you want to open this file?": a task can leave it in front, and then no app can come forward.
LEFT_BEHIND = ("OpenWith.exe",)


def _close_opened(task: tasks.Task, before: dict[int, float], started: float, suite: Path | None = None,
                  folders_before: set[int] | None = None, windows_before: set[int] | None = None,
                  files: tuple[str, ...] = ()) -> str:
    """Stop the task's programs that started during the run (Row-Bot opened them for this run), by PID, and close
    the File Explorer windows that opened during it on the *suite* folder, by handle. So too a new window that shows
    only one of the suite's own *files* (a PDF a save opened in a viewer) in a program that started during the run.

    Any other window that opened meanwhile may be the person's, so it stays open; what is returned says how many."""

    import psutil

    left = 0
    if folders_before is not None and suite is not None:
        new = [window for window in folder_windows() if window.visible and window.handle not in folders_before]
        ours = {window.handle for window in new if window.only_shows(suite)}
        close_windows(ours)
        left += len(new) - len(ours)
    if windows_before is not None and files:
        shown = file_windows(top_windows(), windows_before, files)
        ours = {handle for handle, pid in shown.items() if _created(pid) >= started - 1}
        close_windows(ours)
        left += len(shown) - len(ours)

    stopped = []
    for pid, created in _processes(task.closes + LEFT_BEHIND).items():
        if pid not in before and created >= started - 1:
            try:
                process = psutil.Process(pid)
                process.kill()
                stopped.append(process)
            except psutil.Error:
                pass
    psutil.wait_procs(stopped, timeout=15)  # Gone before the folder is rebuilt: a dying app still holds its file.
    return f"windows left open, maybe the person's: {left}" if left else ""


@dataclass(frozen=True)
class FolderWindow:
    """A File Explorer window: its tabs, and the folder of each tab the shell can name ("" when it can't)."""

    handle: int
    visible: bool
    tabs: int
    paths: tuple[str, ...]

    @property
    def spare(self) -> bool:
        """The window Windows 11 keeps ready, hidden and on no folder: the next folder opened is shown in it (25 Dec),
        so it counts as new once it shows one."""

        return not self.visible and not self.paths

    def only_shows(self, folder: Path) -> bool:
        """Whether every tab is on *folder* or inside it, as the shell itself says: a title isn't enough."""

        if self.tabs < 1 or self.tabs != len(self.paths):
            return False
        root = os.path.normcase(os.path.normpath(folder))
        shown = [os.path.normcase(os.path.normpath(path)) if path else "" for path in self.paths]
        return all(path == root or path.startswith(root + os.sep) for path in shown)


_SHELL_WINDOWS = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;$r=@();"
                  "foreach($w in (New-Object -ComObject Shell.Application).Windows()){$p='';"
                  "try{$p=[string]$w.Document.Folder.Self.Path}catch{};$r+=@{h=[long]$w.HWND;p=$p}};"
                  "ConvertTo-Json -Compress @($r)")


def folder_windows() -> list[FolderWindow]:
    """File Explorer's windows now, hidden ones too. explorer.exe is one process for the whole desktop, so a folder
    window a task opened is closed by its own handle, never by stopping the process."""

    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def kind(hwnd: int) -> str:
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(wintypes.HWND(hwnd), name, 64)
        return name.value

    def windows_in(parent: int, wanted: str) -> list[int]:
        found: list[int] = []

        @callback
        def visit(hwnd: int, _lparam: int) -> bool:
            if kind(hwnd) == wanted:
                found.append(int(hwnd))
            return True

        if parent:
            user32.EnumChildWindows(wintypes.HWND(parent), visit, 0)
        else:
            user32.EnumWindows(visit, 0)
        return found

    handles = windows_in(0, "CabinetWClass")
    if not handles:
        return []
    try:
        said = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SHELL_WINDOWS],
                              capture_output=True, text=True, encoding="utf-8", timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        named = json.loads(said or "[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        named = []  # No folder known: nothing is closed.
    named = named if isinstance(named, list) else [named]
    return [FolderWindow(handle, bool(user32.IsWindowVisible(wintypes.HWND(handle))),
                         len(windows_in(handle, "ShellTabWindowClass")),
                         tuple(str(tab["p"] or "") for tab in named if int(tab["h"]) == handle)) for handle in handles]


def top_windows() -> dict[int, tuple[str, int]]:
    """The visible top-level windows now, by handle, each with its title and its process id."""

    if sys.platform != "win32":
        return {}
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: dict[int, tuple[str, int]] = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title, 512)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found[int(hwnd)] = title.value, int(pid.value)
        return True

    user32.EnumWindows(visit, 0)
    return found


def file_windows(windows: dict[int, tuple[str, int]], before: set[int], files: tuple[str, ...]) -> dict[int, int]:
    """The windows among *windows* that opened since *before* and show one of *files* alone, each with its process
    id: their title is the file's name, or starts with it and " - " (a viewer's or a browser's own name follows). A browser window that
    shows more pages says so after the name ("title.pdf and 2 more pages"), so it isn't one."""

    names = {name.casefold() for name in files}
    return {handle: pid for handle, (title, pid) in windows.items() if handle not in before
            and any(title.casefold() == name or title.casefold().startswith(name + " - ") for name in names)}


def close_windows(handles: set[int]) -> None:
    """Ask each window to close (WM_CLOSE), as its own close button would."""

    if sys.platform != "win32" or not handles:
        return
    import ctypes

    for handle in handles:
        ctypes.windll.user32.PostMessageW(handle, 0x0010, 0, 0)


def _json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []


def driver_running() -> bool:
    """Whether a Cua Driver is running now: between tasks the run has none of its own, so another Row-Bot is using the
    computer (23 Dec: two sent input to one desktop). A Row-Bot runs one only while it uses the computer. Told by the
    processes alone: the person's own Row-Bot folder is never read."""

    return bool(_processes(("cua-driver.exe", "cua-driver")))


def screen_taken() -> bool:
    """Whether another Row-Bot holds this desktop's computer-use lock now (a build that has one)."""

    try:
        from row_bot.computer_use import screen_lock
    except ImportError:
        return False
    held = screen_lock.take()
    if held is None:
        return True
    held.release()
    return False


def run(plan: Plan, chosen: list[tasks.Task], *, progress: Any = print) -> list[measure.Row]:
    plan.data_dir = safe_data_dir(plan.data_dir)
    plan.out.mkdir(parents=True, exist_ok=True)
    (plan.out / "run.json").write_text(json.dumps({
        "build": plan.build.label, "checkout": str(plan.build.checkout), "model": plan.model,
        "reasoning_effort": plan.reasoning_effort, "base_url": plan.base_url, "runs": plan.runs, "have": sorted(plan.have),
        "started": time.strftime("%Y-%m-%d %H:%M:%S"), "tasks": [task.id for task in chosen]}, indent=1),
        encoding="utf-8")
    rows: list[measure.Row] = []
    began = time.time()
    needs_pages = any(task.id in WEB_TASKS for task in chosen) and "web" in plan.have
    fixtures.build(plan.suite)  # the pages' folder exists before the server serves it
    pages = web.PageServer(plan.suite / "web", plan.out / "web-log.jsonl", plan.port) if needs_pages else None
    with pages if pages is not None else _Nothing():
        for task in chosen:
            for number in range(1, plan.runs + 1):
                if driver_running() or screen_taken():
                    progress(f"PAUSED before {task.id}: another Row-Bot is using the screen; the run stops here")
                    write_table(plan.out)
                    return rows
                theirs = not_the_runs(task, began)
                if theirs:
                    result = measure.Row(task=task.id, run=number, model=plan.model, build=plan.build.label)
                    result.verdict, result.reason = checkers.SKIP, theirs
                else:
                    progress(f"{task.id} run {number}: started {time.strftime('%H:%M:%S')}")
                    with restoring(task):
                        result = run_task(plan, task, number, pages)
                rows.append(result)
                with (plan.out / "results.jsonl").open("a", encoding="utf-8") as out:
                    out.write(json.dumps(result.as_dict()) + "\n")
                progress(f"{task.id} run {number}: {result.verdict} {result.reason} ({result.seconds} s, "
                         f"{result.model_calls} calls, {result.steps} steps)")
    write_table(plan.out)
    return rows


class _Nothing:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        return None


# ── The report ──────────────────────────────────────────────────────────────


def _median(values: list[float]) -> float | None:
    values = [value for value in values if value is not None]
    return round(statistics.median(values), 1) if values else None


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    decided = [row for row in rows if row["verdict"] in (checkers.PASS, checkers.FAIL)]
    passed = [row for row in decided if row["verdict"] == checkers.PASS]
    steps = sum(row["steps"] for row in rows)
    clicks = [row["click_ms_median"] for row in rows if row.get("click_ms_median") is not None]
    return {
        "runs": len(rows), "decided": len(decided), "passed": len(passed),
        "success": round(100 * len(passed) / len(decided)) if decided else None,
        "skipped": sum(row["verdict"] == checkers.SKIP for row in rows),
        "owner": sum(row["verdict"] == checkers.OWNER for row in rows),
        "median_calls": _median([row["model_calls"] for row in decided]),
        "median_seconds": _median([row["seconds"] for row in decided]),
        "in_budget": round(100 * sum(bool(row["in_budget"]) for row in decided) / len(decided)) if decided else None,
        "tool_step_ms": round(sum(row["tool_ms"] for row in rows) / steps) if steps else None,
        "click_ms": _median(clicks),
        "actions_per_call": _median([row["actions_per_call"] for row in decided if row["steps"] > 1]),
        "input_tokens_per_call": _median([row["input_tokens_per_call"] for row in decided]),
    }


def write_table(out: Path) -> str:
    rows = [json.loads(line) for line in _lines(out / "results.jsonl")]
    info = _json(out / "run.json")
    head = summarise(rows)
    lines = [f"# Computer-use suite: {info.get('model', '?')} on {info.get('build', '?')}", "",
             f"Started {info.get('started', '?')}. Success {head['success']} % of {head['decided']} decided runs "
             f"({head['skipped']} skipped, {head['owner']} for the owner to confirm). Median {head['median_calls']} "
             f"model calls and {head['median_seconds']} s a task; {head['in_budget']} % within budget. Tool step "
             f"{head['tool_step_ms']} ms on average, Cua click {head['click_ms']} ms median, "
             f"{head['actions_per_call']} actions per model call (median, multi-step runs), "
             f"{head['input_tokens_per_call']} input tokens a call.", "",
             "| Task | Run | Verdict | Status | Calls | Steps (not ok) | Actions/call | Seconds | Model ms | Tool ms | "
             "Click ms | Tree ms | In budget | Reason / notes |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        lines.append(
            f"| {row['task']} | {row['run']} | {row['verdict']} | {row['status']} | {row['model_calls']} | "
            f"{row['steps']} ({row['steps_not_ok']}) | {row['actions_per_call']} | {row['seconds']} | {row['model_ms']} | "
            f"{row['tool_ms']} | {row['click_ms_median'] if row['click_ms_median'] is not None else '—'} | "
            f"{row['tree_ms']} | {'yes' if row['in_budget'] else ('no' if row['in_budget'] is False else '—')} | "
            f"{'; '.join(part for part in (row['reason'], row['notes']) if part)} |")
    text = "\n".join(lines) + "\n"
    (out / "table.md").write_text(text, encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(head, indent=1), encoding="utf-8")
    return text
