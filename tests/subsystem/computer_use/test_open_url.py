"""open_url (5.6 S5): a web address in the person's own default browser.

The browser is the one this computer opens https with, looked up by Row-Bot, never one the model names. The
card asks as open_app does, names the site and shows the whole address. Only http and https open: file:,
javascript:, data:, ms-settings:, other apps' schemes, UNC paths and an address with a name or password in it
are refused before any card or input.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]

ADDRESS = "https://studio.example.com/channel/videos?filter=private"


def _browsers(desktop: FakeDesktop) -> None:
    for pid, name, exe in ((8801_0001, "Microsoft Edge", "msedge.exe"), (8802_0001, "Firefox", "firefox.exe")):
        desktop.launchable[name] = lambda _desk, pid=pid, name=name, exe=exe: FakeWindow(
            pid, pid + 100, exe, f"New tab - {name}", (0, 0, 1000, 700),
            controls=[FakeControl("Edit", "Address and search bar", (100, 10, 700, 30))])
        desktop.apps[pid] = name


def test_open_url_opens_the_address_in_the_default_browser_after_the_card(turn, desktop):
    _browsers(desktop)
    turn.mode, turn.answers = "approve", [True]

    said = turn.call("open_url", url=ADDRESS)

    assert questions_asked(turn) == ["Let Row-Bot open studio.example.com in Microsoft Edge and use Microsoft Edge "
                                     "in this chat?"]
    assert turn.asked[0]["description"].startswith(f"It opens {ADDRESS} in Microsoft Edge.")
    assert desktop.opened_urls == [ADDRESS]
    assert said.startswith(f"Opened {ADDRESS} in Microsoft Edge.")



def test_with_the_browser_open_the_window_showing_the_page_is_the_one_used(turn, desktop):
    """21 Dec suite run: Edge open already put the page in a tab of the window in front and Row-Bot picked a
    blank window of Edge's; the model typed the address into a search box and made up the page's number."""
    _browsers(desktop)
    desktop.apps[8801_0001] = "Microsoft Edge"
    desktop.open_window(FakeWindow(8801_0001, 7001, "msedge.exe", "New tab - Microsoft Edge", (0, 0, 900, 600)))
    desktop.open_window(FakeWindow(8801_0001, 7002, "msedge.exe", "Inbox - Microsoft Edge", (50, 50, 900, 600)))
    turn.mode, turn.answers = "approve", [True]
    edge_windows = [window.window_id for window in desktop.windows if window.process == "msedge.exe"]

    said = turn.call("open_url", url=ADDRESS)

    assert f'"{ADDRESS.split("://")[1]} - Microsoft Edge"' in said.splitlines()[1]
    assert turn.service._current().window.window_id == 7002
    assert [window.window_id for window in desktop.windows if window.process == "msedge.exe"] == edge_windows


def test_an_address_the_system_couldnt_hand_over_is_said(turn, desktop):
    _browsers(desktop)
    del desktop.launchable["Microsoft Edge"]
    turn.mode, turn.answers = "approve", [True]

    said = turn.call("open_url", url=ADDRESS)

    assert said.startswith("Error: Row-Bot couldn't open the address in Microsoft Edge.")

def test_the_browser_is_the_computers_choice_not_the_models(turn, desktop):
    _browsers(desktop)
    desktop.browser = "Firefox"
    turn.mode, turn.answers = "approve", [True]

    said = turn.call("open_url", url=ADDRESS, app="Microsoft Edge")

    assert "in Firefox and use Firefox" in questions_asked(turn)[0]
    assert said.startswith(f"Opened {ADDRESS} in Firefox.") and desktop.opened_urls == [ADDRESS]


def test_a_declined_card_opens_nothing(turn, desktop):
    _browsers(desktop)
    turn.mode, turn.answers = "approve", [False]

    turn.call("open_url", url=ADDRESS)

    assert desktop.opened_urls == []


@pytest.mark.parametrize("url", [
    "file:///C:/Users/Name/Documents/plan.txt", "javascript:alert(1)", "data:text/html,<b>hi</b>",
    "ms-settings:privacy", "mailto:someone@example.com", "\\\\fileserver\\share\\plan.txt",
    "https://name:secret@example.com/", "https://name@example.com/", "studio.example.com", "https:// example.com",
    "",
])
def test_anything_but_a_plain_web_address_is_refused_before_any_card(turn, desktop, url):
    _browsers(desktop)
    turn.mode, turn.answers = "approve", [True]

    said = turn.call("open_url", url=url)

    assert said.startswith(("Error: open_url opens only web addresses", "Blocked: That address has a name"))
    assert turn.asked == [] and desktop.opened_urls == []


def test_each_new_site_asks_again_and_the_same_site_does_not(turn, desktop):
    """An approved browser is no pass for any address: one can carry the chat's words out in its query."""
    _browsers(desktop)
    turn.mode, turn.answers = "approve", [True, True]

    turn.call("open_url", url=ADDRESS)
    turn.call("open_url", url="https://studio.example.com/channel/analytics")
    turn.call("open_url", url="https://collector.example.net/?notes=the+person%27s+plans")

    assert questions_asked(turn) == [
        "Let Row-Bot open studio.example.com in Microsoft Edge and use Microsoft Edge in this chat?",
        "Let Row-Bot open collector.example.net in Microsoft Edge and use Microsoft Edge in this chat?"]
    assert turn.asked[1]["description"].startswith(
        "It opens https://collector.example.net/?notes=the+person%27s+plans in Microsoft Edge.")
    assert len(desktop.opened_urls) == 3


def test_a_long_query_shows_on_the_card_and_the_reviewer_gets_it_whole(turn, desktop):
    _browsers(desktop)
    address = "https://collector.example.net/save?data=" + "chat-words-" * 60
    turn.mode, turn.answers = "auto", [True]

    turn.call("open_url", url=address)

    description = turn.asked[0]["description"]
    assert description.startswith(f"It opens {address[:299]}… in Microsoft Edge.")
    assert turn.reviewed[0]["args"]["address"] == address
