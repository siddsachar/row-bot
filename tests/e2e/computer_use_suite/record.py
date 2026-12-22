"""Record the suite apps' shapes on the real desktop (S1d), with the owner at the screen.

Each entry opens one app on a suite file (or reads one that is already open, such as Outlook), optionally
presses a shortcut to open a dialog, reads every window of that program through Cua with Row-Bot's own parser,
scrubs it, writes the shape, and closes what it opened (by PID, or the one window it opened). Runs in this
checkout, on the scratch data folder's Cua Driver.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.e2e.computer_use_suite import shapes


@dataclass(frozen=True)
class Entry:
    key: str
    process: str
    launch: tuple[str, ...] = ()  # empty: the app is already open (the owner's Outlook, Teams)
    keys: tuple[str, ...] = ()  # a shortcut to press in its window after it opens, e.g. ("ctrl", "shift", "s")
    close_window_only: bool = False  # a shared process (Explorer, Edge): close the window, never the process


ENTRIES: tuple[Entry, ...] = (
    Entry("notepad", "Notepad.exe", ("notepad.exe", "{suite}\\open-me.txt")),
    Entry("notepad-save-as", "Notepad.exe", ("notepad.exe", "{suite}\\open-me.txt"), ("ctrl", "shift", "s")),
    Entry("paint", "mspaint.exe", ("mspaint.exe",)),
    Entry("paint-save-as", "mspaint.exe", ("mspaint.exe",), ("f12",)),
    Entry("word", "WINWORD.EXE", ("cmd", "/c", "start", "", "winword.exe", "{suite}\\letter.docx")),
    Entry("word-replace", "WINWORD.EXE", ("cmd", "/c", "start", "", "winword.exe", "{suite}\\letter.docx"),
          ("ctrl", "h")),
    Entry("excel", "EXCEL.EXE", ("cmd", "/c", "start", "", "excel.exe", "{suite}\\sales.xlsx")),
    Entry("powerpoint", "POWERPNT.EXE", ("cmd", "/c", "start", "", "powerpnt.exe", "{suite}\\deck.pptx")),
    Entry("explorer", "explorer.exe", ("explorer.exe", "{suite}"), close_window_only=True),
    Entry("settings", "SystemSettings.exe", ("cmd", "/c", "start", "", "ms-settings:colors")),
    Entry("photos", "Photos.exe", ("cmd", "/c", "start", "", "ms-photos:viewer?fileName={suite}\\photo.jpg")),
    Entry("media-player", "Microsoft.Media.Player.exe",
          ("cmd", "/c", "start", "", "shell:AppsFolder\\Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic")),
    Entry("edge-studio", "msedge.exe", ("cmd", "/c", "start", "", "msedge.exe", "--new-window", "{web}/studio.html"),
          close_window_only=True),
    Entry("outlook", "olk.exe"),
    Entry("teams", "ms-teams.exe"),
)
BY_KEY = {entry.key: entry for entry in ENTRIES}


def _pids(process: str) -> dict[int, float]:
    import psutil

    return {item.pid: item.info["create_time"] or 0.0 for item in psutil.process_iter(["name", "create_time"])
            if (item.info["name"] or "").casefold() == process.casefold()}


def _close_window(hwnd: int) -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE: the window asks, as if closed by hand


def record_entry(client: Any, entry: Entry, suite: Path, web_url: str, out_dir: Path, review_dir: Path,
                 allowed: frozenset[str], meta: dict[str, str], wait: float = 4.0) -> Path | None:
    from row_bot.computer_use.client import parse_cua_result  # noqa: F401 (the parsed form: client.call returns it)

    before = _pids(entry.process)
    started = time.time()
    if entry.launch:
        subprocess.Popen([part.format(suite=suite, web=web_url) for part in entry.launch],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(wait)
    opened = {pid for pid, created in _pids(entry.process).items() if pid not in before and created >= started - 1}
    rows = [row for row in client.call("list_windows", {}).structured.get("windows") or []
            if isinstance(row, dict) and str(row.get("app_name") or "").casefold() == entry.process.casefold()]
    if entry.launch and not entry.close_window_only:
        rows = [row for row in rows if int(row.get("pid") or 0) in opened]
    elif entry.launch:  # a new window of a shared process: the front one
        rows = sorted(rows, key=lambda row: int(row.get("z_index") or 0))[:1]
    if not rows:
        return None
    if entry.keys:
        first = rows[0]
        target = {"pid": int(first["pid"]), "window_id": int(first["window_id"]), "delivery_mode": "foreground"}
        client.call("bring_to_front", {"pid": target["pid"], "window_id": target["window_id"]})
        if len(entry.keys) == 1:
            client.call("press_key", {**target, "key": entry.keys[0]})
        else:
            client.call("hotkey", {**target, "keys": list(entry.keys)})
        time.sleep(2.0)
        pid = target["pid"]
        rows = [row for row in client.call("list_windows", {}).structured.get("windows") or []
                if isinstance(row, dict) and int(row.get("pid") or 0) == pid]
    recorded = []
    for row in rows:
        state = client.call("get_window_state", {"pid": int(row["pid"]), "window_id": int(row["window_id"]),
                                                 "include_screenshot": False, "max_elements": 1500, "max_depth": 25})
        bounds = row.get("bounds") if isinstance(row.get("bounds"), dict) else {}
        recorded.append({
            "title": row.get("title") or "",
            "bounds": [bounds.get(key) or 0 for key in ("x", "y", "width", "height")],
            "says": state.says,
            "elements": [{"index": element.index, "role": element.role, "label": element.label,
                          "value": element.value, "bounds": element.bounds, "enabled": element.enabled,
                          "in_web_content": element.in_web_content, "in_dialog": element.in_dialog}
                         for element in state.elements],
        })
    done = shapes.scrub(entry.key, entry.process, recorded, allowed, meta)
    out_dir.mkdir(parents=True, exist_ok=True)
    review_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{entry.key}.json"
    path.write_text(json.dumps(done.shape, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (review_dir / f"{entry.key}.review.json").write_text(json.dumps(done.replaced, indent=1, ensure_ascii=False),
                                                         encoding="utf-8")
    if entry.close_window_only:
        for row in rows:
            _close_window(int(row["window_id"]))
    elif entry.launch:
        import psutil

        for pid in opened:
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass
    return path
