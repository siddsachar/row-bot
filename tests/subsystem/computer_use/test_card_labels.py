"""Cards say what a click really does in a browser's window (5.6 T20/T28).

In the suite's runs "Save as" in "form.pdf - Profile 1 - Microsoft Edge" asked "Change your account in Microsoft
Edge?": the browser's window title ends with the person's profile ("Profile 1"), and "profile" in a page's title
marks an account page. Only the page's own title says that.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_task_suite import click, questions_asked

pytestmark = [pytest.mark.subsystem]


def _edge(desktop: FakeDesktop, title: str, controls: list[FakeControl]) -> None:
    desktop.windows = [FakeWindow(9001_0001, 9101, "msedge.exe", title, (0, 0, 1200, 800), controls=controls)]
    desktop.apps = {9001_0001: "Microsoft Edge"}


def _clicked(turn: Turn, desktop: FakeDesktop, title: str, label: str, role: str = "Button") -> str:
    _edge(desktop, title, [FakeControl(role, label, (500, 40, 120, 36))])
    turn.mode = "full"
    shot = turn.call("screenshot", app="Microsoft Edge")
    turn.mode = "approve"
    return click(turn, shot, label)


@pytest.mark.parametrize(("title", "label"), [
    ("form.pdf - Profile 1 - Microsoft\u200b Edge", "Save as"),
    ("form.pdf - Work account - Microsoft\u200b Edge", "Save"),  # A profile named for the person's work account.
    ("Suite studio - Profile 1 - Microsoft\u200b Edge", "Apply"),
    ("Suite studio - Google Chrome - Profile 2", "Update"),  # Chrome names the profile after itself.
    ("form.pdf \u2014 Mozilla Firefox", "Save"),
])
def test_saving_in_a_browser_is_not_an_account_change_because_of_the_persons_profile(turn, desktop, title, label):
    assert _clicked(turn, desktop, title, label).startswith("Clicked at")
    assert turn.asked == []
    assert desktop.inputs[-1]["control"] == label


@pytest.mark.parametrize("title", [
    "Account settings - Profile 1 - Microsoft\u200b Edge",
    "Account settings - Work - Microsoft\u200b Edge",
    "Account settings - Personal - Microsoft\u200b Edge",
    "Account settings - Microsoft\u200b Edge",
    "Settings - Google Account - Profile 1 - Microsoft\u200b Edge",
])
def test_saving_on_an_account_page_still_asks(turn, desktop, title):
    turn.answers = [False]

    refused = _clicked(turn, desktop, title, "Save")

    assert questions_asked(turn) == ["Change your account in Microsoft Edge?"]
    assert refused.startswith("Approval: asked; denied by you")
    assert desktop.inputs == []


@pytest.mark.parametrize("role", ["CheckBox", "RadioButton", "ToggleButton"])
def test_ticking_a_box_named_publish_sends_nothing(turn, desktop, role):
    assert _clicked(turn, desktop, "Suite studio - Profile 1 - Microsoft\u200b Edge",
                    "Publish to subscriptions feed", role).startswith("Clicked at")
    assert turn.asked == []


def test_the_publish_button_still_asks(turn, desktop):
    turn.answers = [False]

    _clicked(turn, desktop, "Suite studio - Profile 1 - Microsoft\u200b Edge", "Publish")

    assert questions_asked(turn) == ["Send from Microsoft Edge?"]
    assert desktop.inputs == []
