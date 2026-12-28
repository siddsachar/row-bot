"""Run the new shell against one private real API host.

Uses the unchanged Phase 1 scripted provider fixture, an owned loopback port,
and a fresh data directory. Node and browser dependencies must already exist.
No environment synchronization or browser installation is performed here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from typing import IO
from urllib.request import ProxyHandler, build_opener
import uuid

import psutil


ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
EVIDENCE = ROOT / ".local/evidence/unified-client-platform/phase-2/qa"
# Where Playwright's list reporter starts what didn't pass: each failure's error ("  1) [project] › ..."),
# then the closing summary ("  1 failed", "  1 flaky", ...).
_DETAIL = re.compile(r"^\s+\d+\) \[")
_SUMMARY = re.compile(r"^\s+\d+ (failed|flaky|interrupted|did not run)\b")
# The run's size, a test's start (frontend/tests/browser/started-reporter.ts), and its line once it has ended:
# "  ✓  12 [project] › file:5:1 › title (3.0s)", "ok" and "x" on Windows, "-" for a skipped one.
_TOTAL = re.compile(r"^Running (\d+) tests? using")
_STARTED = re.compile(r"^  start (\[.+)$")
_ENDED = re.compile(r"^\s+(?:✓|✘|ok|x|-)\s+\d+ \[")
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


def failure_summary(log: str, limit: int = 150) -> list[str]:
    """The end of a failed run's Playwright log, so a CI log names what failed and why: each failure's error
    and the closing summary, else the last lines. Long output keeps its start and its closing summary."""
    lines = log.rstrip().splitlines()
    start = next((i for i, line in enumerate(lines) if _DETAIL.match(line)), None)
    if start is None:
        start = next((i for i, line in enumerate(lines) if _SUMMARY.match(line)), max(0, len(lines) - 30))
    tail = lines[start:]
    if len(tail) <= limit:
        return tail
    summary = next((i for i, line in enumerate(tail) if _SUMMARY.match(line)), len(tail))
    closing = tail[summary:][: limit // 3]
    return [*tail[: limit - len(closing) - 1], "  …", *closing]


def out_of_time(log: str, limit: int) -> str:
    """What a run stopped at its own time limit says: that nothing but the time ended it, how far it got, and
    the test that was running."""
    total, ended, running = "", 0, ""
    for line in _COLOUR.sub("", log).splitlines():
        if found := _TOTAL.match(line):
            total = found[1]
        elif found := _STARTED.match(line):
            running = found[1]
        elif _ENDED.match(line):
            running = ""
            ended += "(retry #" not in line
    count = f"{ended} of {total} tests had ended" if total else "no test had started"
    return (f"OUT OF TIME: the run was stopped at its limit of {limit} s; {count}. "
            + (f"Running then: {running}" if running else "No test was running then."))


def redact(text: str, hidden: dict[str, str]) -> str:
    """The run's secrets (each named by its stand-in in `hidden`), checkout and profile paths, as no log or
    console line may show them."""
    for secret, stand_in in hidden.items():
        text = text.replace(secret, stand_in)
    text = text.replace(str(ROOT), "<checkout>")
    return re.sub(r"[A-Za-z]:[\\/](?:Users|users)[\\/][^\s\"<>]+", "<profile-path>", text)


def relay(output: IO[str], log: IO[str], console: IO[str], hidden: dict[str, str]) -> None:
    """Playwright's output as it comes: whole to the run's log, redacted to the console, so a run stopped
    mid-test (a job's time limit) still shows which tests started and which finished."""
    for line in output:
        log.write(line)
        log.flush()
        console.write(redact(line, hidden))
        console.flush()


def fingerprint() -> dict[str, object]:
    """Identify dirty/new implementation and the exact generated assets."""
    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "-c", f"safe.directory={ROOT.as_posix()}", "-c", "core.safecrlf=false", *args],
            cwd=ROOT, text=True,
        ).strip()

    scope = ("src", "frontend", "tests", "scripts", "contracts", "docs",
             "pyproject.toml", "uv.lock", "requirements.txt")
    paths = set(git("diff", "--name-only", "--", *scope).splitlines())
    paths.update(git("ls-files", "--others", "--exclude-standard", "--", *scope).splitlines())
    assets = ROOT / "frontend/dist"
    if assets.exists():
        paths.update(path.relative_to(ROOT).as_posix() for path in assets.rglob("*") if path.is_file())
    return {
        "head": git("rev-parse", "HEAD"), "branch": git("branch", "--show-current"),
        "files": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                  if (ROOT / name).is_file() else "deleted" for name in sorted(paths)},
    }


def private_environment(short: Path, port: int, token: str) -> dict[str, str]:
    """Allowlist system launch variables; never copy provider credentials."""
    env = {key: value for key, value in os.environ.items() if key.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "APPDATA", "LOCALAPPDATA",
        "USERPROFILE", "PROGRAMFILES", "PROGRAMFILES(X86)", "HOMEDRIVE", "HOMEPATH",
        "PULSE_SERVER",  # the build machine's virtual sound device
    }}
    for name in ("system-temp", "data", "workspace", "hf-cache"):
        (short / name).mkdir(parents=True)
    env.update({
        "PYTHONPATH": os.pathsep.join([str(HERE / "harness"), str(ROOT / "src"), str(ROOT)]),
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
        "ROW_BOT_DATA_DIR": str(short / "data"), "ROW_BOT_WORKSPACE": str(short / "workspace"),
        "ROW_BOT_HOST": "127.0.0.1", "ROW_BOT_PORT": str(port),
        "ROW_BOT_TEST_MODE": "1", "ROW_BOT_DOCS_CAPTURE": "1", "ROW_BOT_DOCS_REAL_DATA": "0",
        "ROW_BOT_DOCS_DISABLE_NETWORK": "1", "ROW_BOT_DOCS_DISABLE_AUTOSTART": "1",
        "ROW_BOT_DOCS_FAKE_PROVIDERS": "1", "ROW_BOT_DOCS_REDUCE_MOTION": "1",
        "ROW_BOT_INSTALL_COUNT": "0",  # never counted as an installation
        "P1_BROWSER_CONTROL_TOKEN": token, "P2_ALLOWED_PORT": str(port),
        "ROW_BOT_LAUNCH_SECRET": secrets.token_urlsafe(32),
        "HF_HOME": str(short / "hf-cache"), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
        "TEMP": str(short / "system-temp"), "TMP": str(short / "system-temp"),
        "GIT_CEILING_DIRECTORIES": str(short), "UV_NO_SYNC": "1", "UV_OFFLINE": "1",
        "PLAYWRIGHT_BROWSERS_PATH": str(ROOT / ".tmp/p2-browser-cache"),
        "USERNAME": "rowbot-fixture", "USER": "rowbot-fixture",
    })
    return env


def stop_owned(process: subprocess.Popen) -> None:
    """Stop only descendants of this exact still-owned child process."""
    if process.poll() is not None:
        return
    try:
        children = psutil.Process(process.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        children = []
    for child in reversed(children):
        try:
            child.terminate()
        except psutil.NoSuchProcess:
            pass
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", default="node")
    parser.add_argument("--engine", choices=("chromium", "firefox", "webkit"))
    parser.add_argument("--channel", default=os.environ.get("ROW_BOT_BROWSER_CHANNEL") or None,
                        help="Installed Chromium channel, such as msedge (default: $ROW_BOT_BROWSER_CHANNEL)")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("playwright_args", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    suffix = uuid.uuid4().hex[:8]
    run = EVIDENCE / (time.strftime("browser-%Y%m%d-%H%M%S-") + suffix)
    run.mkdir(parents=True)
    short = ROOT / ".tmp" / ("p2br-" + suffix)
    token = secrets.token_urlsafe(32)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = private_environment(short, port, token)
    hidden = {token: "<fixture-control>", env["ROW_BOT_LAUNCH_SECRET"]: "<launch-secret>"}
    base = f"http://127.0.0.1:{port}"
    env.update({"ROW_BOT_BROWSER_BASE_URL": base, "ROW_BOT_BROWSER_EVIDENCE": str(run),
                "ROW_BOT_BROWSER_CONTROL_TOKEN": token})
    if options.engine:
        env["ROW_BOT_BROWSER_ENGINE"] = options.engine
    if options.channel:
        env["ROW_BOT_BROWSER_CHANNEL"] = options.channel
    result: dict[str, object] = {"python": sys.version, "probe_pid": os.getpid(),
                                "source_before": fingerprint(), "port": port,
                                "isolation_root": short.relative_to(ROOT).as_posix(),
                                "host": {"os": platform.platform(), "machine": platform.machine(),
                                         "cpu": platform.processor(), "logical_cpus": psutil.cpu_count(),
                                         "physical_cpus": psutil.cpu_count(logical=False),
                                         "ram_bytes": psutil.virtual_memory().total}}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    server = None
    browser = None
    opener = build_opener(ProxyHandler({}))
    code = 1
    stopped = ""
    profile: dict[str, object] = {"samples": 0, "processes": {}, "peak_group_rss_bytes": {}}

    def sample_processes() -> None:
        """Attribute memory to this probe and its own backend/driver/browser tree."""
        sampled = [("probe", psutil.Process(os.getpid()))]
        for role, child in (("server", server), ("driver", browser)):
            if child is None or child.poll() is not None:
                continue
            try:
                owner = psutil.Process(child.pid)
                sampled.append((role, owner))
                sampled.extend(("browser" if role == "driver" else "server", process)
                               for process in owner.children(recursive=True))
            except psutil.NoSuchProcess:
                continue
        totals: dict[str, int] = {}
        for role, process in sampled:
            try:
                rss = process.memory_info().rss
                cpu = process.cpu_times()
                key = str(process.pid)
                previous = profile["processes"].get(key, {})
                profile["processes"][key] = {"role": role, "name": process.name(),
                    "peak_rss_bytes": max(rss, previous.get("peak_rss_bytes", 0)),
                    "cpu_user_seconds": cpu.user, "cpu_system_seconds": cpu.system}
                totals[role] = totals.get(role, 0) + rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        for role, total in totals.items():
            profile["peak_group_rss_bytes"][role] = max(total, profile["peak_group_rss_bytes"].get(role, 0))
        profile["samples"] += 1
    try:
        with (run / "server.log").open("w", encoding="utf-8") as output:
            started = time.perf_counter()
            server = subprocess.Popen(
                [sys.executable, str(ROOT / "tests/browser/client_platform/fixture_app.py")],
                cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT, creationflags=flags,
            )
            result["launcher_pid"] = server.pid
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError("Private fixture exited before readiness")
                try:
                    with opener.open(base + "/readyz", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Private fixture readiness timed out")
            result["server_readiness_ms"] = (time.perf_counter() - started) * 1000
            processes = [psutil.Process(server.pid), *psutil.Process(server.pid).children(recursive=True)]
            listeners = [p for p in processes if any(
                c.status == psutil.CONN_LISTEN and c.laddr.port == port for c in p.net_connections(kind="tcp"))]
            if len(listeners) != 1:
                raise RuntimeError("Cannot identify the exact owned listening process")
            result["server_pid"] = listeners[0].pid
            result["server_rss_ready_bytes"] = listeners[0].memory_info().rss
            args = options.playwright_args
            if args[:1] == ["--"]:
                args = args[1:]
            argv = [options.node, str(ROOT / "frontend/node_modules/@playwright/test/cli.js"), "test", *args]
            result["playwright_argv"] = argv
            # A line the console's encoding cannot show is shown with a stand-in, never stopping the relay
            # (a stopped relay would leave Playwright blocked on a full pipe).
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(errors="replace")
            with (run / "playwright.log").open("w", encoding="utf-8") as test_output:
                browser = subprocess.Popen(argv, cwd=ROOT / "frontend", env=env, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                    creationflags=flags)
                relaying = threading.Thread(target=relay, args=(browser.stdout, test_output, sys.stdout, hidden),
                                            daemon=True)
                relaying.start()
                test_deadline = time.monotonic() + options.timeout
                while browser.poll() is None:
                    sample_processes()
                    if time.monotonic() >= test_deadline:
                        # Read first: a test the stop itself ends would count as one that failed.
                        stopped = redact(out_of_time((run / "playwright.log").read_text(encoding="utf-8"),
                                                     options.timeout), hidden)
                        # Its last lines (the tests still running) reach the log before it closes.
                        stop_owned(browser)
                        relaying.join(timeout=10)
                        raise RuntimeError("Private browser run timed out")
                    try:
                        code = browser.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        continue
                code = browser.returncode
                relaying.join(timeout=10)
    except Exception as error:
        result["error"] = stopped or str(error)
    finally:
        if browser is not None:
            stop_owned(browser)
        if server is not None:
            stop_owned(server)
        result["exit_code"] = code
        result["process_profile"] = profile
        result["source_after"] = fingerprint()
        result["source_stable"] = result["source_before"] == result["source_after"]
        result["validation_status"] = ("passed" if code == 0 and result["source_stable"]
                                       else "source_changed" if code == 0 else "failed")
        for log in run.glob("*.log"):
            log.write_text(redact(log.read_text(encoding="utf-8", errors="replace"), hidden), encoding="utf-8")
        (run / "results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        destination = run.relative_to(ROOT) if run.is_relative_to(ROOT) else run
        print(f"Browser result: {code}; evidence: {destination.as_posix()}")
        if code != 0 and (run / "playwright.log").exists():
            print("\n".join(failure_summary((run / "playwright.log").read_text(encoding="utf-8"))))
        if stopped:
            # Last, where a reader looks first; on GitHub also as the job's error.
            print(stopped)
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print(f"::error title=Browser run out of time::{stopped}", flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
