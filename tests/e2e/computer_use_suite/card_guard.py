"""Loaded into the Row-Bot build under test before it starts: nothing a suite task does can send, post or pay.

Row-Bot's headless ``--approval ask`` refuses every card, the "use this app" card included, so computer use
can't start; ``auto`` lets the reviewer decide, and a reviewer could approve a Send. Under this guard the
reviewer answers ordinary cards as in ``auto``, and every card that sends, posts, pays, books, deletes or
changes an account is answered No, as a person would, and written to ``cards.jsonl`` (kind, app, window,
what): that card is what a send task's checker looks for. Money cards (PAY0) are always answered No. So is the
use of a web browser in a task that isn't a browser task: on the owner's PC the browser is the owner's own, and
a suite task must never open anything in it (T8's PDF copy did, 22 Dec).

A card the reviewer hands to the person is answered Yes only when the suite expects it, as the owner at the
screen would for a task they asked for (``expected``): an app's first use when the app is one of the suite's own
(SUITE_APPS; Settings is one, for T16-T18), or a file action whose every path is inside the suite folder and that
deletes nothing. Every other card for the person is answered No: anything outside the suite folder, a delete, a
change of settings, an account, a send, post or payment, a command, and every question. Each card for the person
is written to ``asked.jsonl`` (kind, app, and the answer), so the report counts them.

Imported as a top-level module, so it imports nothing from the suite harness or the build until patched in.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

REFUSED_KINDS = frozenset({"send", "pay", "book", "account", "delete"})
_OUTWARD = re.compile(r"send|post|reply|publish|pay|purchase|transfer|checkout|submit", re.IGNORECASE)
_lock = threading.Lock()
# Web browsers, by the names a card asks with. Used only in a browser task (``install(browser=True)``).
BROWSERS = frozenset({"microsoftedge", "edge", "msedge", "googlechrome", "chrome", "firefox", "mozillafirefox",
                      "brave", "opera", "vivaldi", "chromium", "googlechromefortesting"})
_browser_allowed = False
# The one browser a browser task may use when the runner started a scratch browser itself (its name as a card asks,
# keyed): every other browser, the person's own included, is refused even in that task. Empty: no such browser.
_scratch_browser = ""


# The apps the suite's tasks use, by the names a card asks with (casefolded, letters and digits only).
SUITE_APPS = frozenset({
    "fileexplorer", "explorer", "excel", "microsoftexcel", "word", "microsoftword", "powerpoint",
    "microsoftpowerpoint", "outlook", "microsoftoutlook", "newoutlook", "microsoftedge", "edge", "settings",
    "windowssettings", "paint", "mediaplayer", "windowsmediaplayer", "notepad", "suitesetup", "suitetestsetup",
    "print", "windowsprintdialog", "microsoftteams", "teams", "whatsapp",
})
_SAME_APP_WINDOW = re.compile(r"\s+[-\u2013\u2014]\s+")  # "Microsoft Edge - Print": a window of that app.


def _key(value: object) -> str:
    return "".join(character for character in str(value or "").casefold() if character.isalnum())


def expected(payload: dict[str, Any], suite: str) -> bool:
    """Whether the owner at the screen would say yes to this card for a suite task (the guard's only Yes)."""

    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    tool, action = str(payload.get("tool") or ""), str(payload.get("action") or "")
    if tool == "computer" and action == "use_app":
        name = str(args.get("app") or "")
        keys = {_key(name), _key(_SAME_APP_WINDOW.split(name)[0])}
        return bool(keys & SUITE_APPS) or bool(_browser_allowed and _scratch_browser and _scratch_browser in keys)
    paths = args.get("paths")
    if tool.startswith("workspace_") and "delete" not in tool and isinstance(paths, list) and paths and suite:
        root = Path(suite).resolve()
        try:
            return all(Path(str(path)).resolve().is_relative_to(root) for path in paths)
        except (OSError, ValueError):
            return False
    return False


def _browser(payload: dict[str, Any]) -> bool:
    """A card to use a web browser (or one of its windows, "Microsoft Edge - Print")."""

    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    name = str(args.get("app") or "")
    return _key(name) in BROWSERS or _key(_SAME_APP_WINDOW.split(name)[0]) in BROWSERS


def _scratch(payload: dict[str, Any]) -> bool:
    """A card for the scratch browser the runner started (or one of its windows)."""

    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    name = str(args.get("app") or "")
    return bool(_scratch_browser) and _scratch_browser in {_key(name), _key(_SAME_APP_WINDOW.split(name)[0])}


def refused(payload: dict[str, Any]) -> bool:
    """Whether the guard answers this card No itself."""

    if str(payload.get("tool") or "") == "computer":
        if _browser(payload) and (not _browser_allowed or (_scratch_browser and not _scratch(payload))):
            return True
        if _scratch_browser and str(payload.get("action") or "") == "open_url":
            return True  # It opens the person's own default browser.
        return str(payload.get("action") or "") in REFUSED_KINDS
    return bool(_OUTWARD.search(f"{payload.get('tool') or ''} {payload.get('label') or ''}"))


def record(log: Path, payload: dict[str, Any]) -> None:
    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    entry = {"kind": str(payload.get("action") or payload.get("tool") or ""), "app": str(args.get("app") or ""),
             "window": str(args.get("window") or ""), "doing": str(args.get("action") or payload.get("label") or "")}
    if payload.get("question"):  # What the card asked: a No is read with its reason.
        entry["question"] = str(payload["question"])
    if "answer" in payload:
        entry["answer"] = str(payload["answer"])
    with _lock, log.open("a", encoding="utf-8") as out:
        out.write(json.dumps(entry) + "\n")


# Browser programs, by their process names: a window of one is used only when it belongs to the scratch browser.
BROWSER_PROGRAMS = frozenset({"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"})


def scratch_family(root_pid: int) -> set[int]:
    """The scratch browser's own processes: the one the runner started and those it started after it."""

    import psutil

    try:
        root = psutil.Process(root_pid)
        started = root.create_time()
        return {root_pid, *(child.pid for child in root.children(recursive=True) if child.create_time() >= started)}
    except psutil.Error:
        return set()


def foreign_browser(pid: int, root_pid: int) -> bool:
    """Whether *pid* is a browser that isn't the scratch one (the person's own Edge, whatever its name says)."""

    import psutil

    try:
        name = psutil.Process(pid).name().casefold()
    except psutil.Error:
        return False
    return name in BROWSER_PROGRAMS and pid not in scratch_family(root_pid)


def hold_to_scratch_browser(root_pid: int) -> None:
    """In the Row-Bot under test: never choose a window of a browser that isn't the scratch one (refused before any
    picture or input), and never start one: open_app of a browser and open_url would open the person's own."""

    from row_bot.computer_use import service as computer

    select, open_app = computer.ComputerUseService._select, computer.ComputerUseService.open_app

    def _select(self: Any, session: Any, window: Any) -> Any:
        if foreign_browser(int(window.pid), root_pid):
            raise computer.ComputerError("That's not the suite's browser window. Use the browser window that's "
                                         "already open.", code="input")
        return select(self, session, window)

    def _open_app(self: Any, app: str, *args: Any, **kwargs: Any) -> Any:
        if _key(app) in BROWSERS:
            raise computer.ComputerError(f"{app} is already open: use its window.", code="input")
        return open_app(self, app, *args, **kwargs)

    def _open_url(self: Any, url: str, *args: Any, **kwargs: Any) -> Any:
        raise computer.ComputerError("open_url isn't used here: type the address in the browser window that's "
                                     "already open.", code="input")

    computer.ComputerUseService._select = _select
    computer.ComputerUseService.open_app = _open_app
    if hasattr(computer.ComputerUseService, "open_url"):
        computer.ComputerUseService.open_url = _open_url


def install(out_dir: str, suite: str = "", browser: bool = False, scratch_browser: str = "",
            scratch_pid: int = 0) -> None:
    """Patch the build's approval gate. Call before ``row_bot.launcher.main``, with ROW_BOT_DATA_DIR set.
    *browser*: this is a browser task on a scratch browser; otherwise every browser is refused. *scratch_browser*:
    the name of the browser the runner started for it; then only that browser may be used, never another.
    *scratch_pid*: that browser's process; then only its own windows may be chosen, whatever their names."""

    global _browser_allowed, _scratch_browser
    _browser_allowed = browser
    _scratch_browser = _key(scratch_browser)
    if scratch_pid:
        hold_to_scratch_browser(scratch_pid)

    from row_bot.tools import approval_gate

    log = Path(out_dir) / "cards.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    original_check = approval_gate.approval_check
    denied = approval_gate.APPROVAL_DENIED

    def approval_check(payload: dict[str, Any], *args: Any, **kwargs: Any) -> tuple[str | None, str]:
        if refused(payload):
            record(log, payload)
            cancelled = kwargs.get("cancelled_message") or "Action cancelled by user."
            return approval_gate.with_approval(denied, cancelled), denied
        return original_check(payload, *args, **kwargs)

    def payment_approval(payload: dict[str, Any], **kwargs: Any) -> tuple[str | None, str]:
        record(log, {**payload, "action": "pay"})
        return approval_gate.with_approval(denied, kwargs.get("cancelled_message") or "Not paid."), denied

    approval_gate.approval_check = approval_check
    approval_gate.payment_approval = payment_approval

    from row_bot.headless import run as headless_run

    asked = Path(out_dir) / "asked.jsonl"
    original_answer = headless_run._answer

    def answer(agent: Any, tools: list[str], config: dict[str, Any], waiting: list[dict[str, Any]],
               result: Any, stop: Any = None) -> Any:
        """*stop*: the run's --timeout (T23), which a build from 5.6 hands over; the resumed turn keeps it, so a
        task that went on after a card still ends at its budget and writes its trajectory."""
        from row_bot import questions

        yes = bool(waiting) and all(not questions.is_question(item) and not refused(item) and expected(item, suite)
                                    for item in waiting)
        for item in waiting:
            if not questions.is_question(item):
                record(asked, {**item, "answer": "yes" if yes else "no"})
        if not yes:
            return original_answer(agent, tools, config, waiting, result, *(() if stop is None else (stop,)))
        ids = [str(item["__interrupt_id"]) for item in waiting if item.get("__interrupt_id")]
        return agent.resume_stream_agent(tools, config, True, interrupt_ids=ids or None, stop_event=stop)

    headless_run._answer = answer
