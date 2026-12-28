"""Install this checkout's Windows installer over published Row-Bots, open and closed (CI only).

Setup once left the old version running: every version has its own folder, so Windows found no
file in use to close Row-Bot for, and Row-Bot.exe started before state.json named the new version.
This runs the real installer over the real earlier release and looks at the programs that run
afterwards, never only at state.json:

1. open: Row-Bot is open in its window. Setup closes it and opens the new version.
2. server: Row-Bot runs as a server, on another data folder and port. The same.
3. closed: nothing runs. Setup opens the new version.
4. unaskable: a Row-Bot from before 5.5, which can't be asked to quit. A silent Setup stops with
   exit code 3 instead of waiting for an answer, and the old version still runs, unchanged.
5. locked: another program holds state.json. Setup says so with exit code 20 and starts nothing.
6. nolaunch: with /NOLAUNCH nothing starts, and the next start opens the new version.
7. uninstalling: an uninstall is still going. Setup waits for it, so it deletes nothing of the new install.

    python scripts/smoke_setup_over_published.py previous --version 5.6.0
    python scripts/smoke_setup_over_published.py run --setup dist/Row-Bot-5.6.0-Windows-x64.exe \\
        --previous Row-Bot-5.5.2-Windows-x64.exe --unaskable Row-Bot-5.4.1-Windows-x64.exe --logs LOGS

``previous`` prints the newest published release older than this version (it reads them with gh).
``run`` installs and removes Row-Bot for the current user, so it refuses to work outside CI.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from row_bot.install_layout import compare_versions  # noqa: E402

#: Setup's exit codes: Inno Setup's own for "PrepareToInstall said no", and installer/row_bot_setup.iss's.
STILL_OPEN, NOT_RECORDED = 3, 20
SERVER_PORT = 8123
CASES = ("open", "server", "closed", "unaskable", "locked", "nolaunch", "uninstalling")


def previous_release(published: Iterable[str], version: str) -> str:
    """The newest of the *published* tags or versions that is older than *version*."""
    older = [name.removeprefix("v") for name in published if re.fullmatch(r"v?\d+\.\d+\.\d+", name)]
    older = [name for name in older if compare_versions(name, version) < 0]
    if not older:
        raise ValueError(f"no published release is older than {version}")
    return max(older, key=functools.cmp_to_key(compare_versions))


def version_of(installer: Path) -> str:
    match = re.fullmatch(r"Row-Bot-(.+)-Windows-x64\.exe", installer.name)
    if not match:
        raise ValueError(f"not a Windows installer: {installer.name}")
    return match.group(1)


def root() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Row-Bot"


def programs() -> dict[int, str]:
    """The programs running from the install, by process id, with their paths inside it."""
    listed = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "Get-CimInstance Win32_Process | Where-Object ExecutablePath | "
         "ForEach-Object { \"$($_.ProcessId)|$($_.ExecutablePath)\" }"],
        capture_output=True, text=True, timeout=120, check=True).stdout
    found = {}
    for line in listed.splitlines():
        pid, _, path = line.partition("|")
        if path.lower().startswith(str(root()).lower() + "\\"):
            found[int(pid)] = path[len(str(root())) + 1:]
    return found


def versions_running(running: dict[int, str]) -> set[str]:
    """The versions whose own folder a program runs from."""
    return {parts[1] for path in running.values() if (parts := path.split("\\"))[0] == "versions" and len(parts) > 2}


def answering() -> int | None:
    for port in (SERVER_PORT, *range(8080, 8090)):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=2) as answer:  # noqa: S310
                if answer.status == 200:
                    return port
        except (OSError, urllib.error.URLError):
            continue
    return None


def wait(what: str, ready: Callable[[], object], seconds: float) -> object:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = ready()
        if found:
            return found
        time.sleep(1)
    raise AssertionError(f"waited {seconds:.0f} s for {what}; running: {programs()}")


def state() -> dict:
    return json.loads((root() / "state.json").read_text(encoding="utf-8"))


class Check:
    def __init__(self, setup: Path, previous: Path, unaskable: Path, logs: Path) -> None:
        self.setup, self.previous, self.unaskable, self.logs = setup, previous, unaskable, logs
        self.new, self.old = version_of(setup), version_of(previous)
        self.case = ""

    def environment(self, data: str = "data") -> dict[str, str]:
        """A data folder of the case's own, for Row-Bot and for the Setup that opens it; and no updates, which an
        older release would find by itself."""
        return {**os.environ, "ROW_BOT_DATA_DIR": str(self.logs.with_name("over-published") / self.case / data),
                "ROW_BOT_UPDATE_FEED": "http://127.0.0.1:9/", "ROW_BOT_UPDATE_FEED_TESTING": "1"}

    # -- Steps -------------------------------------------------------------------------------------------------

    def install(self, installer: Path, *flags: str, seconds: float = 1200) -> int:
        """Setup's exit code. Without /SUPPRESSMSGBOXES, so a question in a silent run would hang here."""
        log = self.logs / f"{self.case}-{version_of(installer)}.log"
        began = time.monotonic()
        # Not subprocess pipes: the Row-Bot that Setup starts would keep them open.
        running = subprocess.Popen([str(installer), *flags, "/NORESTART", f"/LOG={log}"], env=self.environment())
        try:
            code = running.wait(seconds)
        except subprocess.TimeoutExpired:
            running.kill()
            raise AssertionError(f"{installer.name} {flags} did not finish in {seconds:.0f} s") from None
        print(f"  {installer.name} {' '.join(flags)}: exit code {code} after {time.monotonic() - began:.0f} s")
        return code

    def install_old(self, installer: Path) -> None:
        if root().exists():
            raise AssertionError(f"{root()} is still there from the case before")
        code = self.install(installer, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NOLAUNCH")
        if code:
            raise AssertionError(f"{installer.name} exited with {code}")

    def start(self, version: str, *arguments: str, data: str = "data") -> dict[int, str]:
        subprocess.Popen([str(root() / "Row-Bot.exe"), *arguments], env=self.environment(data), cwd=root(),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return self.opened(version)

    def opened(self, version: str) -> dict[int, str]:
        """Row-Bot answers, and it is *version*: the folder its programs run from says so."""
        wait(f"Row-Bot {version} to answer", answering, 300)
        running = programs()
        if versions_running(running) != {version}:
            raise AssertionError(f"Row-Bot {version} should be open, but these run: {running}; state.json: {state()}")
        print(f"  Row-Bot {version} is open: {running}")
        return running

    def quit(self) -> None:
        """Row-Bot.exe takes Windows' polite close; one from before 5.5 is ended by its process ids."""
        for pid, path in programs().items():
            if path == "Row-Bot.exe":
                subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, timeout=30)
        try:
            wait("Row-Bot to quit", lambda: not programs(), 120)
        except AssertionError:
            for pid in programs():
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=30)
            wait("Row-Bot to end", lambda: not programs(), 60)

    def uninstall(self) -> None:
        self.quit()
        uninstaller = next(root().glob("unins*.exe"), None)
        if uninstaller is None:
            return
        subprocess.run([str(uninstaller), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=600, check=True)
        try:
            wait("the uninstaller to finish", lambda: not root().exists(), 180)
        except AssertionError as error:
            left = sorted(str(path.relative_to(root())) for path in root().rglob("*"))
            raise AssertionError(f"{error}; it left {left[:20]}") from None

    # -- Cases -------------------------------------------------------------------------------------------------

    def replaced(self, before: dict[int, str], *flags: str) -> None:
        """Setup over what runs now: it all closes, and the new version is what opens."""
        code = self.install(self.setup, *flags)
        if code:
            raise AssertionError(f"Setup exited with {code}")
        if left := {pid: path for pid, path in programs().items() if before.get(pid) == path}:
            raise AssertionError(f"Setup finished while the old Row-Bot still ran: {left}")
        self.opened(self.new)
        found = state()
        if (found["active"], found["previous"]) != (self.new, self.old):
            raise AssertionError(f"state.json: {found}")

    def open(self) -> None:
        self.install_old(self.previous)
        self.replaced(self.start(self.old), "/VERYSILENT")

    def server(self) -> None:
        self.install_old(self.previous)
        running = self.start(self.old, "--server", "--no-open", "--no-splash", "--no-ollama", "--port",
                             str(SERVER_PORT), data="server-data")
        self.replaced(running, "/SILENT")

    def closed(self) -> None:
        self.install_old(self.previous)
        self.replaced({}, "/SILENT")

    def unaskable_(self) -> None:
        self.install_old(self.unaskable)
        version = version_of(self.unaskable)
        running = self.start(version)
        wait("Row-Bot to note that it opened", lambda: not state()["pending_verification"], 60)
        before = state(), (root() / "Row-Bot.exe").read_bytes()
        code = self.install(self.setup, "/SILENT", seconds=420)
        if code != STILL_OPEN:
            raise AssertionError(f"Setup exited with {code}, not {STILL_OPEN}, over an open Row-Bot it can't close")
        if (state(), (root() / "Row-Bot.exe").read_bytes()) != before:
            raise AssertionError(f"Setup stopped, but it changed the install: {state()}")
        if left := set(running) - set(self.opened(version)):
            raise AssertionError(f"Setup ended {left} of {running}")

    def locked(self) -> None:
        self.install_old(self.previous)
        # Python opens files without letting others replace them.
        with (root() / "state.json").open("rb"):
            code = self.install(self.setup, "/SILENT")
        if code != NOT_RECORDED:
            raise AssertionError(f"Setup exited with {code}, not {NOT_RECORDED}, though it couldn't record the install")
        if running := programs():
            raise AssertionError(f"Setup started {running} although it couldn't record the install")
        self.replaced({}, "/VERYSILENT")

    def nolaunch(self) -> None:
        self.install_old(self.previous)
        code = self.install(self.setup, "/VERYSILENT", "/NOLAUNCH")
        time.sleep(5)
        if code or programs():
            raise AssertionError(f"/NOLAUNCH: exit code {code}, running {programs()}")
        self.start(self.new)

    def uninstalling(self) -> None:
        self.install_old(self.previous)
        subprocess.Popen([str(next(root().glob("unins*.exe"))), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
        time.sleep(2)
        if not (root() / "state.json").exists():
            raise AssertionError("the uninstall was over before Setup began: this case tested nothing")
        code = self.install(self.setup, "/VERYSILENT")
        if code:
            raise AssertionError(f"Setup exited with {code}")
        self.opened(self.new)
        missing = [name for name in ("Row-Bot.exe", "state.json", "unins000.exe") if not (root() / name).exists()]
        if missing or state()["active"] != self.new:
            raise AssertionError(f"the uninstall took {missing} of the new install; state.json: {state()}")

    def run(self, cases: Iterable[str]) -> int:
        failed = []
        for case in cases:
            self.case = case
            print(f"== {case}", flush=True)
            try:
                getattr(self, {"unaskable": "unaskable_"}.get(case, case))()
                print(f"  passed: {case}")
            except Exception as error:  # noqa: BLE001 - every case runs, and each failure is shown
                print(f"::error::{case}: {error}")
                failed.append(case)
            finally:
                self.uninstall()
        print(f"{len(failed)} failed: {', '.join(failed)}" if failed else "Every case passed")
        return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    previous = commands.add_parser("previous")
    previous.add_argument("--version", required=True)
    run = commands.add_parser("run")
    for name in ("setup", "previous", "unaskable", "logs"):
        run.add_argument(f"--{name}", type=Path, required=True)
    run.add_argument("--case", action="append", choices=CASES)
    args = parser.parse_args(argv)
    if args.command == "previous":
        listed = subprocess.run(["gh", "release", "list", "--limit", "100", "--exclude-drafts", "--exclude-pre-releases",
                                 "--json", "tagName"], capture_output=True, text=True, check=True).stdout
        print(previous_release([entry["tagName"] for entry in json.loads(listed)], args.version))
        return 0
    if os.environ.get("GITHUB_ACTIONS") != "true" or sys.platform != "win32":
        parser.error("run installs and removes Row-Bot for this Windows account: only on a CI machine")
    if root().exists():
        parser.error(f"a Row-Bot is already installed at {root()}")
    args.logs.mkdir(parents=True, exist_ok=True)
    return Check(args.setup.resolve(), args.previous.resolve(), args.unaskable.resolve(), args.logs.resolve()).run(
        args.case or CASES)


if __name__ == "__main__":
    raise SystemExit(main())
