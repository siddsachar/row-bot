"""Scenarios run inside the launcher's window script by the fake ``webview``.

Each function receives the fake webview module, the window script's module
(``__main__``) and a report dict the test reads back. Everything the pages
would do goes through the real attested bridge (``native_client_dispatch``).
"""

from __future__ import annotations

import json
import os
from typing import Any


def _config() -> dict[str, Any]:
    path = os.path.join(os.environ["ROW_BOT_DATA_DIR"], "buddy_config.json")
    with open(path, encoding="utf-8") as stream:
        value = json.load(stream)
    return {
        "placement": value.get("placement"),
        "visible": value.get("visible"),
        "overlay": {key: value.get("overlay", {}).get(key) for key in ("x", "y")},
    }


def _picker() -> dict[str, Any]:
    return {"intentId": "intent_1", "intent": "open_existing",
            "conversationId": "conversation-1", "destination": "workspace"}


def overlay_lifecycle(webview: Any, script: Any, report: dict[str, Any]) -> None:
    main = webview.windows[0]
    report["main_options"] = sorted(main.options)
    main.load()
    report["main_discover"] = main.dispatch("discover", {"attestation": "attest-main"})
    report["main_terminal_external"] = main.dispatch("terminal_external", {"conversationId": "conversation-1"})
    report["main_terminal_external_path"] = main.dispatch("terminal_external", {"path": "/home/person"})
    report["main_read"] = main.dispatch("buddy_follow", {})
    report["main_publish"] = main.dispatch("buddy_follow", {"conversationId": "conversation-1"})
    report["main_hide"] = main.dispatch("buddy_placement", {"action": "hide"})
    report["tear_off"] = main.dispatch("buddy_placement", {"action": "tear_off", "x": 900, "y": 600})
    report["config_after_tear_off"] = _config()
    room = script._BUDDY.pet.window_at(816, 503)
    report["buddy_window"] = {"x": room.x, "width": room.width, "height": room.height}

    buddy = webview.windows[1]
    report["buddy_url"] = buddy.url
    report["buddy_options"] = buddy.options
    report["buddy_exposed"] = sorted(buddy.exposed)
    report["visible_before_ready"] = buddy.visible
    buddy.load()
    report["buddy_discover"] = buddy.dispatch("discover", {"attestation": "attest-buddy"})
    report["buddy_read"] = buddy.dispatch("buddy_follow", {})
    report["buddy_publish"] = buddy.dispatch("buddy_follow", {"conversationId": "conversation-9"})
    report["buddy_tear_off"] = buddy.dispatch("buddy_placement", {"action": "tear_off", "x": 1, "y": 1})
    report["buddy_refused"] = {
        operation: buddy.dispatch(operation, payload)
        for operation, payload in (
            ("select_file", _picker()),
            ("select_folder", _picker()),
            ("clipboard_read", {}),
            ("clipboard_write", {"text": "x"}),
            ("open_external", {"url": "https://example.invalid/"}),
            ("managed_window", {"route": "/app-v2/"}),
            ("save", {"reference": "fixture", "name": "fixture.txt"}),
            ("terminal_open", {"conversationId": None}),
            ("terminal_external", {"conversationId": None}),
        )
    }
    report["buddy_malformed"] = [
        buddy.dispatch("buddy_follow", {"conversationId": "bad id"}),
        buddy.dispatch("buddy_follow", {"conversationId": 7}),
        buddy.dispatch("buddy_follow", {"conversationId": "c", "extra": 1}),
        buddy.dispatch("main_window", {}),
        buddy.dispatch("main_window", {"conversationId": "../x"}),
        buddy.dispatch("buddy_placement", {"action": "ready", "extra": True}),
        buddy.dispatch("buddy_placement", {"action": "collapse"}),
    ]
    report["ready"] = buddy.dispatch("buddy_placement", {"action": "ready"})
    report["visible_after_ready"] = buddy.visible

    before = len(buddy.scripts)
    report["main_publish_same"] = main.dispatch("buddy_follow", {"conversationId": "conversation-1"})
    report["hints_after_same"] = len(buddy.scripts) - before
    report["main_publish_new"] = main.dispatch("buddy_follow", {"conversationId": "conversation-2"})
    report["hints_after_new"] = buddy.scripts[before:]
    report["buddy_read_new"] = buddy.dispatch("buddy_follow", {})

    main.hide()
    report["show_main"] = buddy.dispatch("main_window", {"conversationId": "conversation-2"})
    report["main_visible"] = main.visible
    report["main_open_scripts"] = [s for s in main.scripts if "row-bot-open-conversation" in s]

    # Closing the main window while Buddy is on the desktop only hides it.
    report["closing_torn_off"] = main.events.closing.fire()
    report["scale"] = script._screen_scale()
    # A drag: the page says it started, the window moves (physical pixels), Buddy's box follows in DIPs.
    report["pet_drag"] = buddy.dispatch("buddy_pet", {"action": "drag", "phase": "start"})
    window = script._BUDDY.pet.window_at(1234, 567)
    report["moved"] = buddy.events.moved.fire(window.x, window.y)
    report["pet_after_move"] = list(script._BUDDY.pet.position())
    report["pet_state"] = buddy.dispatch("buddy_pet", {"action": "state"})
    report["pet_bad"] = buddy.dispatch("buddy_pet", {"action": "teleport", "x": 1})
    report["pet_bad_mask"] = buddy.dispatch("buddy_pet", {"action": "hit", "pet": [0, 0, 1, 1], "cells": "!!"})

    # Navigating away from the overlay document drops its bridge.
    home = buddy.url
    buddy.url = home.replace("/app-v2/buddy-overlay", "/app-v2/")
    buddy.events.loaded.fire()
    report["bridge_after_navigation"] = buddy.exposed["native_client_dispatch"](
        buddy.proof(), "buddy_placement", {"action": "status"}
    )
    buddy.url = home
    buddy.load()
    buddy.dispatch("discover", {"attestation": "attest-buddy-2"})

    report["hide"] = buddy.dispatch("buddy_placement", {"action": "hide"})
    report["visible_after_hide"] = buddy.visible
    report["config_after_hide"] = _config()
    report["tray_show"] = script._BUDDY.show(True)
    report["visible_after_tray_show"] = buddy.visible
    report["dock"] = buddy.dispatch("buddy_placement", {"action": "dock"})
    report["destroyed_after_dock"] = buddy.destroyed
    report["config_after_dock"] = _config()
    report["closing_docked"] = main.events.closing.fire()
    report["main_open_overlay_route"] = main.dispatch("managed_window", {"route": "/app-v2/buddy-overlay"})
    report["main_status"] = main.dispatch("buddy_placement", {"action": "status"})


def _control(script: Any, route: str, headers: dict[str, str] | None = None) -> list[Any]:
    import urllib.error
    import urllib.request

    try:
        request = urllib.request.Request(f"http://127.0.0.1:{script._CONTROL_PORT}{route}", headers=headers or {})
        with urllib.request.urlopen(request, timeout=5) as response:
            return [response.status, json.loads(response.read())]
    except urllib.error.HTTPError as error:
        body = error.read()
        return [error.code, json.loads(body) if body else None]


def startup_and_tray(webview: Any, script: Any, report: dict[str, Any]) -> None:
    main = webview.windows[0]
    report["main_created_with"] = main.buddy_config_at_create
    report["config_at_start"] = _config()
    if os.name == "nt":
        import ctypes

        user32 = ctypes.windll.user32
        user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        report["per_monitor_v2"] = bool(user32.AreDpiAwarenessContextsEqual(
            ctypes.c_void_p(user32.GetThreadDpiAwarenessContext()), ctypes.c_void_p(-4)))
    report["show_while_docked"] = _control(script, "/buddy/show?manual=1")
    report["windows_while_docked"] = len(webview.windows)

    main.load()
    main.dispatch("discover", {"attestation": "attest-main"})
    main.dispatch("buddy_placement", {"action": "tear_off", "x": 900, "y": 600})
    buddy = webview.windows[1]
    buddy.load()
    buddy.dispatch("discover", {"attestation": "attest-buddy"})
    buddy.dispatch("buddy_placement", {"action": "ready"})
    report["visible_after_ready"] = buddy.visible

    report["hide_automatic"] = _control(script, "/buddy/hide?manual=0")
    report["after_hide_automatic"] = [buddy.visible, _config()["visible"]]
    report["show_automatic"] = _control(script, "/buddy/show?manual=false")
    report["hide_manual"] = _control(script, "/buddy/hide")
    report["after_hide_manual"] = [buddy.visible, _config()["visible"]]
    report["show_manual"] = _control(script, "/buddy/show?manual=1")
    report["after_show_manual"] = [buddy.visible, _config()["visible"]]
    main.hide()
    report["main_show"] = _control(script, "/main/show")
    report["main_visible"] = main.visible
    report["close"] = _control(script, "/buddy/close")
    report["after_close"] = [buddy.destroyed, _config()["placement"]]
    report["unknown"] = _control(script, "/buddy/collapse")
    # Computer use's allow-foreground asks only with the token the launcher piped to the window.
    report["allow_foreground_without_token"] = _control(script, "/main/allow-foreground?pid=4242")
    report["layers_without_token"] = _control(script, "/layers/leave")
    script.WINDOW_TOKEN = "the-window-s-token"
    report["layers_with_token"] = [_control(script, route, {"X-Row-Bot-Window-Token": script.WINDOW_TOKEN})
                                   for route in ("/layers/leave", "/layers/back")]


def desktop_save_and_tear_off_rounds(webview: Any, script: Any, report: dict[str, Any]) -> None:
    """Saves through the real Save-dialog path, and three tear-off/dock rounds
    after which the main window's bridge still works (B224, B238)."""
    main = webview.windows[0]
    main.load()
    main.dispatch("discover", {"attestation": "attest-main"})
    downloads = os.path.join(os.path.dirname(os.environ["ROW_BOT_DATA_DIR"]), "Downloads")
    os.makedirs(downloads)
    chosen = os.path.join(downloads, "conversation-export.pdf")
    save = {"reference": "conversation-1:export-1", "name": "conversation-export.pdf"}
    # Windows' and macOS' save dialogs answer one plain string.
    main.dialog_answers = [chosen]
    report["save"] = main.dispatch("save", save)
    with open(chosen, "rb") as stream:
        report["saved_bytes"] = stream.read().decode("utf-8")
    report["save_dialog"] = main.dialogs[-1]
    # A relative answer, and a folder that cannot be written, save nothing and say so.
    main.dialog_answers = ["C"]
    report["save_relative"] = main.dispatch("save", save)
    main.dialog_answers = [os.path.join(downloads, "missing", "conversation-export.pdf")]
    report["save_unwritable"] = main.dispatch("save", save)
    report["working_folder"] = sorted(os.listdir(os.getcwd()))

    rounds = []
    for number in range(3):
        tear_off = main.dispatch("buddy_placement", {"action": "tear_off", "x": 900, "y": 600})
        buddy = webview.windows[-1]
        buddy.load()
        buddy.dispatch("discover", {"attestation": f"attest-buddy-{number}"})
        ready = buddy.dispatch("buddy_placement", {"action": "ready"})
        # Docked from the desktop Buddy, then from the main window, in turn.
        docker = buddy if number % 2 == 0 else main
        dock = docker.dispatch("buddy_placement", {"action": "dock"})
        main.dialog_answers = [chosen]
        rounds.append({
            "tear_off": tear_off, "ready": ready, "dock": dock["status"] if docker is buddy else dock,
            "destroyed": buddy.destroyed, "main_status": main.dispatch("buddy_placement", {"action": "status"}),
            "main_save": main.dispatch("save", save),
        })
    report["rounds"] = rounds
    report["windows"] = len(webview.windows)


def opened_address(webview: Any, script: Any, report: dict[str, Any]) -> None:
    """The address the main window opened (R5: its sign-in came in the script's pipe)."""
    report["main_url"] = webview.windows[0].url
