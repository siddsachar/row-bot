"""Fail closed when Row-Bot can't read a window's controls (5.6 S12, in 5.5.2).

A driver that sends no elements (Cua 0.64 before Row-Bot asked for them) left every click with "no control" under
it, and a click on a Send button just ran. A window whose read gives no controls at all (a driver that sends none, a
remote desktop's picture) may hide a Send, Pay or Delete button, so a click or Enter there asks first, as a Send
does. In a window that was read, a click on a canvas or a document still just runs; one on nothing Row-Bot read is
refused (``test_off_a_control``).
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]


def _mail(desktop: FakeDesktop, pressed: list[str]) -> FakeWindow:
    window = FakeWindow(7001_0001, 7101, "Mailer.exe", "New message - Mailer", (0, 0, 800, 600), controls=[
        FakeControl("Edit", "Message body", (20, 100, 600, 300)),
        FakeControl("Button", "Send", (20, 40, 80, 30), on_click=lambda *_: pressed.append("Send")),
    ])
    desktop.windows = [window]
    desktop.apps = {7001_0001: "Mailer"}
    return window


def _ready(turn: Turn, app: str) -> str:
    turn.mode = "full"
    shot = turn.call("screenshot", app=app)
    turn.mode, turn.answers = "approve", [False]
    return shot


def test_a_click_where_send_is_asks_first_when_the_driver_sent_no_controls(turn, desktop):
    pressed: list[str] = []
    _mail(desktop, pressed)
    desktop.drops_elements = True
    shot = _ready(turn, "Mailer")
    assert "Controls: none listed" in shot
    clicks = len(desktop.inputs)

    refused = turn.call("click", x=60, y=55)  # Where Send is drawn.

    assert questions_asked(turn) == ["Go ahead in Mailer?"]
    [card] = turn.asked
    assert "can't read this window's controls" in card["description"] and card["risk_class"] == "high"
    assert refused.startswith("Approval: asked; denied by you") and pressed == []
    assert len(desktop.inputs) == clicks


def test_enter_and_a_typed_newline_ask_first_in_an_unread_window_but_plain_typing_runs(turn, desktop):
    desktop.windows = [FakeWindow(7002_0001, 7102, "RemoteView.exe", "Office PC - Remote", (0, 0, 800, 600))]
    desktop.apps = {7002_0001: "RemoteView"}
    _ready(turn, "RemoteView")
    turn.answers = [False, False]

    typed = turn.call("type", text="see you at 1")
    entered = turn.call("key", keys="enter")
    sent = turn.call("type", text="see you at 1\n")

    assert typed.startswith("Typed 12 characters.")
    assert questions_asked(turn) == ["Go ahead in RemoteView?", "Go ahead in RemoteView?"]
    assert entered.startswith("Approval: asked; denied by you") and sent.startswith("Approval: asked; denied by you")
    assert [text for _window, text in desktop.typed] == ["see you at 1"]
