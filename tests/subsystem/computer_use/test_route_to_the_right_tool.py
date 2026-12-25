"""The computer tool points a plain web task at Row-Bot's own browser tools, and a browser's Find bar at find (5.6 S8).

Websites are faster through browser_* tools, which read the page; the person's own browser stays theirs to ask for, so
the result says so once a chat and never refuses. Edge's Find bar and its match count can't be read through Cua
("couldn't read the field back" after Ctrl+F, 21 Dec, I5): after Ctrl+F in a browser the result says so and points
to find, which searches the page's controls and scrolls the match into view.
"""

from __future__ import annotations

import pytest

from row_bot.tools.computer_use_tool import BROWSER_NOTE
from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]

EDGE, NOTEPAD = 8101, 8201
FIND_NOTE = "Find bar and its match count can't be read here: to search the page, use find"


@pytest.fixture
def apps(turn: Turn, desktop: FakeDesktop, request, monkeypatch) -> Turn:
    from row_bot.tools import registry

    turn.thread_id = f"route-{request.node.name}"  # The note is once a chat: each test is a chat of its own.
    enabled = registry.is_enabled
    turn.browser_tools = True
    monkeypatch.setattr(registry, "is_enabled",
                        lambda name: turn.browser_tools if name == "browser" else enabled(name))
    desktop.apps[8001_0001] = "Microsoft Edge"
    desktop.open_window(FakeWindow(pid=8001_0001, window_id=EDGE, process="msedge.exe",
                                   title="Train times - Personal - Microsoft Edge", bounds=(100, 100, 900, 700),
                                   controls=[FakeControl("Document", "Train times", (20, 80, 800, 500))]))
    desktop.apps[8002_0001] = "Notepad"
    desktop.open_window(FakeWindow(pid=8002_0001, window_id=NOTEPAD, process="notepad.exe", title="notes - Notepad",
                                   bounds=(150, 150, 700, 500),
                                   controls=[FakeControl("Edit", "Text editor", (10, 40, 600, 400))]))
    turn.mode = "full"
    return turn


def test_the_first_look_at_a_browser_in_a_chat_points_once_to_the_browser_tools(apps):
    first = apps.call("screenshot", app="Microsoft Edge")
    again = apps.call("screenshot")

    assert BROWSER_NOTE in first
    assert BROWSER_NOTE not in again  # Once a chat: the person may well have asked for their own browser.


def test_a_chat_without_the_browser_tools_is_never_pointed_at_them(apps):
    apps.browser_tools = False

    assert BROWSER_NOTE not in apps.call("screenshot", app="Microsoft Edge")
    apps.browser_tools = True
    assert BROWSER_NOTE in apps.call("screenshot")  # Turned on later in the chat: said then.


def test_another_app_never_gets_the_browser_note(apps):
    assert BROWSER_NOTE not in apps.call("screenshot", app="Notepad")
    assert BROWSER_NOTE not in apps.call("key", keys="ctrl+f")


def test_ctrl_f_in_a_browser_says_the_find_bar_cant_be_read_and_points_to_find(apps):
    apps.call("screenshot", app="Microsoft Edge")

    result = apps.call("key", keys="ctrl+f")

    assert result.startswith("Pressed Ctrl+F.")
    assert FIND_NOTE in result


def test_ctrl_f_in_another_app_is_only_a_key(apps):
    apps.call("screenshot", app="Notepad")

    result = apps.call("key", keys="ctrl+f")

    assert FIND_NOTE not in result
