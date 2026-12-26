"""settings_page (5.6 S5): this computer's Settings at a page, by its name.

The page comes from Row-Bot's own list (Windows' ms-settings: pages, the Mac's System Settings panes), never an
address the model gives. Opening Settings asks as open_app does; changing a setting there still asks.
"""

from __future__ import annotations

import pytest

from row_bot.computer_use.service import settings_address
from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]


def _settings(desktop: FakeDesktop) -> None:
    desktop.launchable["Settings"] = lambda _desk: FakeWindow(
        8900_0001, 8901, "SystemSettings.exe", "Settings", (0, 0, 1000, 700),
        controls=[FakeControl("Button", "Bluetooth", (40, 120, 200, 30)),
                  FakeControl("Switch", "Bluetooth on", (600, 120, 60, 30))])
    desktop.apps[8900_0001] = "Settings"


def test_settings_page_opens_settings_at_the_page_after_the_card(turn, desktop):
    _settings(desktop)
    turn.mode, turn.answers = "approve", [True]

    said = turn.call("settings_page", text="Bluetooth")

    assert questions_asked(turn) == ["Let Row-Bot open and use Settings in this chat?"]
    assert desktop.opened_urls == ["ms-settings:bluetooth"]
    assert said.startswith("Opened Settings at Bluetooth.")


def test_a_setting_changed_there_still_asks(turn, desktop):
    _settings(desktop)
    turn.mode, turn.answers = "approve", [True, False]
    turn.call("settings_page", text="bluetooth")

    said = turn.call("click", x=630, y=135)

    assert len(questions_asked(turn)) == 2 and "did not run" in said
    assert not [entry for entry in desktop.inputs if entry["kind"] == "click"]


@pytest.mark.parametrize("page", ["ms-settings:privacy-webcam", "x-apple.systempreferences:anything",
                                  "https://example.com", "passwords", ""])
def test_only_pages_from_row_bots_own_list_open(turn, desktop, page):
    _settings(desktop)
    turn.mode, turn.answers = "approve", [True]

    said = turn.call("settings_page", text=page)

    assert said.startswith("Error:") and "isn't a Settings page Row-Bot opens" in said
    assert turn.asked == [] and desktop.opened_urls == []


@pytest.mark.parametrize(("said", "windows", "mac"), [
    ("Wi-Fi", "ms-settings:network-wifi", "x-apple.systempreferences:com.apple.wifi-settings-extension"),
    ("Date & Time", "ms-settings:dateandtime", "x-apple.systempreferences:com.apple.Date-Time-Settings.extension"),
    ("software update", "ms-settings:windowsupdate",
     "x-apple.systempreferences:com.apple.Software-Update-Settings.extension"),
])
def test_names_people_use_find_the_page_on_windows_and_mac(said, windows, mac):
    assert settings_address(said, mac=False) == windows
    assert settings_address(said, mac=True) == mac
