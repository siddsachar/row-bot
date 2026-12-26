"""What Row-Bot asks about is on its card whole, and what was approved is exactly what it does (5.6).

The card for a command typed into a terminal stopped after 2,000 characters without a sign, so its end could be
approved unseen; and typing itself stopped after 4,000 while the step said that all of it was typed.
"""

from __future__ import annotations

import pytest

from row_bot.application.approval_projection import project_approval_context
from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

LAST = "https://example.test/the-last-one.git"


def _command(length: int) -> str:
    """A command that asks, exactly *length* long, whose end is what matters."""

    start = "git push "
    return start + "-" + "v" * (length - len(start) - len(LAST) - 2) + " " + LAST


def _in_a_terminal(turn: Turn) -> None:
    turn.mode = "full"
    turn.call("screenshot", app="Terminal")
    turn.mode, turn.answers = "approve", [True]


def _typed(desktop: FakeDesktop) -> list[str]:
    return [text for _window, text in desktop.typed]


@pytest.mark.parametrize("length", [300, 2_001, 3_900])
def test_a_command_for_a_terminal_is_on_its_card_whole_and_is_typed_as_it_was_approved(turn, desktop, length):
    command = _command(length)
    _in_a_terminal(turn)

    turn.call("type", text=command)

    [card] = turn.asked
    assert card["args"]["command"] == command and card["description"].endswith(f"and run: {command}")
    assert LAST in project_approval_context(card)["reason"]
    assert _typed(desktop) == [command]


def test_a_text_too_long_to_type_is_refused_before_anything_is_asked_or_typed(turn, desktop):
    _in_a_terminal(turn)

    refused = turn.call("type", text=_command(4_001))

    assert "4,001 characters" in refused and "script" in refused
    assert turn.asked == [] and _typed(desktop) == []

    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    refused = turn.call("type", text="a" * 4_001)
    assert "4,001 characters" in refused and "in parts" in refused and _typed(desktop) == []


def test_a_long_window_title_or_button_name_on_a_card_says_that_it_was_cut(turn, desktop):
    title, button = "Quarterly report " * 20 + "- Message (HTML)", "Send to " + "everyone in the team and " * 12 + "all"
    desktop.windows = [FakeWindow(8001_0001, 8101, "olk.exe", title, (0, 0, 800, 600), controls=[
        FakeControl("Edit", "To", (80, 60, 600, 30), value="pat@example.test"),
        FakeControl("Edit", "Message body", (20, 150, 760, 400), value="See you at 1."),
        FakeControl("Button", button, (10, 60, 60, 60)),
    ])]
    desktop.apps = {8001_0001: "Outlook"}
    turn.mode = "full"
    turn.call("screenshot", app="Outlook")
    turn.mode, turn.answers = "approve", [False]

    turn.call("click", x=40, y=90)

    [card] = turn.asked
    window, action = card["args"]["window"], card["args"]["action"]
    assert window.startswith("Quarterly report") and window.endswith(f"(cut here: {len(title)} characters in all)")
    assert action.startswith('click "Send to everyone') and f"(cut here: {len(button)} characters in all)" in action
    assert window in card["description"] and action in card["description"]
