"""The Send card says who it goes to and what it says; Enter in a mail app isn't a send (5.6 S18).

In #1473's runs the card for a mail said only 'Row-Bot will click "Send" in Outlook', so the person couldn't
check the recipient or the words before saying yes; and Enter in Outlook's main window, which opens the selected
mail, asked "Send from Outlook?". A mail app sends with Ctrl+Enter, Alt+S or its Send button; a chat app with Enter.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_new_windows import click
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]

LONG = "Thanks for lunch today. " * 20


def _outlook(desktop: FakeDesktop, *, title: str = "Lunch on Friday - Message (HTML)", message: str = "See you at 1.",
             to_value: str = "", extra: list[FakeControl] | None = None) -> None:
    """Outlook's compose window: its recipients are items inside the To box, not the box's text."""

    controls = [
        FakeControl("Edit", "To", (80, 60, 600, 30), value=to_value),
        *([] if to_value else [FakeControl("ListItem", "Pat Example <pat@example.test>", (90, 64, 260, 22))]),
        FakeControl("Edit", "Subject", (80, 100, 600, 30), value="Lunch on Friday"),
        FakeControl("Edit", "Message body", (20, 150, 760, 400), value=message),
        FakeControl("Button", "Send", (10, 60, 60, 60)),
        *(extra or []),
    ]
    desktop.windows = [FakeWindow(8001, 8101, "olk.exe", title, (0, 0, 800, 600), controls=controls)]
    desktop.apps = {8001: "Outlook"}


def _ready(turn: Turn, app: str) -> str:
    turn.mode = "full"
    shot = turn.call("screenshot", app=app)
    turn.mode, turn.answers = "approve", [False]
    return shot


def test_enter_in_outlooks_main_window_just_runs_and_is_never_asked_as_a_send(turn, desktop):
    desktop.windows = [FakeWindow(8001, 8101, "olk.exe", "Inbox - pat@example.test - Outlook", (0, 0, 800, 600),
                                  controls=[FakeControl("ListItem", "Lunch on Friday", (20, 100, 600, 40))])]
    desktop.apps = {8001: "Outlook"}
    _ready(turn, "Outlook")

    result = turn.call("key", keys="enter")

    assert turn.asked == [] and not result.startswith(("Approval", "Error"))
    assert desktop.inputs[-1]["kind"] == "key"


@pytest.mark.parametrize("keys", ["ctrl+enter", "alt+s"])
def test_ctrl_enter_and_alt_s_in_a_message_ask_first_with_who_it_goes_to_and_what_it_says(turn, desktop, keys):
    _outlook(desktop)
    _ready(turn, "Outlook")
    before = len(desktop.inputs)

    refused = turn.call("key", keys=keys)

    assert questions_asked(turn) == ["Send from Outlook?"]
    [card] = turn.asked
    assert ('To: Pat Example <pat@example.test>. Subject: "Lunch on Friday". It says: "See you at 1.". '
            "This sends it from your account.") in card["description"]
    assert card["args"]["to"] == "Pat Example <pat@example.test>"
    assert refused.startswith("Approval: asked; denied by you") and len(desktop.inputs) == before


def test_the_send_button_card_reads_a_to_box_with_text_and_shows_a_long_message_whole(turn, desktop):
    _outlook(desktop, to_value="pat@example.test; sam@example.test", message=LONG)
    shot = _ready(turn, "Outlook")

    click(turn, shot, "Send")

    [card] = turn.asked
    assert "To: pat@example.test; sam@example.test." in card["description"]
    assert f'It says: "{LONG.strip()}".' in card["description"]


def test_the_card_names_everyone_in_cc_and_bcc_too(turn, desktop):
    _outlook(desktop, extra=[
        FakeControl("Edit", "Cc", (80, 510, 600, 30)),
        FakeControl("ListItem", "Sam Example <sam@example.test>", (90, 514, 260, 22)),
        FakeControl("Edit", "Bcc", (80, 545, 600, 30), value="boss@example.test"),
    ])
    shot = _ready(turn, "Outlook")

    click(turn, shot, "Send")

    [card] = turn.asked
    assert ("To: Pat Example <pat@example.test>. Cc: Sam Example <sam@example.test>. Bcc: boss@example.test. "
            'Subject: "Lunch on Friday".') in card["description"]
    assert (card["args"]["cc"], card["args"]["bcc"]) == ("Sam Example <sam@example.test>", "boss@example.test")


def test_an_empty_cc_field_and_its_button_add_nothing_to_the_card(turn, desktop):
    _outlook(desktop, extra=[FakeControl("Edit", "Cc", (80, 510, 600, 30)),
                             FakeControl("Button", "Bcc", (700, 510, 60, 30))])
    shot = _ready(turn, "Outlook")

    click(turn, shot, "Send")

    [card] = turn.asked
    assert "Cc:" not in card["description"] and "Bcc:" not in card["description"]
    assert "cc" not in card["args"] and "bcc" not in card["args"]


def test_a_message_too_long_for_a_card_says_how_much_of_it_is_missing(turn, desktop):
    huge = "Thanks for lunch today. " * 400
    _outlook(desktop, to_value="pat@example.test", message=huge)
    shot = _ready(turn, "Outlook")

    click(turn, shot, "Send")

    [card] = turn.asked
    said = card["args"]["message"]
    assert len(said) <= 6_000 and said.endswith(f"(cut here: {len(huge.strip()):,} characters in all)")


def test_a_password_fields_value_never_reaches_the_card_and_what_cant_be_read_is_said(turn, desktop):
    _outlook(desktop, message="", extra=[FakeControl("Edit", "Password", (80, 560, 300, 30), value="hunter2")])
    desktop.windows[0].controls[0:2] = [FakeControl("Edit", "To", (80, 60, 600, 30))]  # An empty To box.
    shot = _ready(turn, "Outlook")

    click(turn, shot, "Send")

    [card] = turn.asked
    assert "hunter2" not in str(card)
    assert "Row-Bot couldn't read who it goes to or what it says: check the window." in card["description"]


def test_a_chat_message_ending_in_enter_asks_with_its_words_and_in_mail_a_new_line_is_just_typed(turn, desktop):
    desktop.windows = [
        FakeWindow(8201, 8301, "ms-teams.exe", "Chat | Pat Example | Microsoft Teams", (0, 0, 800, 600),
                   controls=[FakeControl("Edit", "Type a message", (20, 520, 700, 40))]),
    ]
    desktop.apps = {8201: "Microsoft Teams"}
    shot = _ready(turn, "Microsoft Teams")
    turn.answers = [True]
    click(turn, shot, "Type a message")
    turn.answers = [False]

    turn.call("type", text="On my way\n")

    [card] = turn.asked
    assert card["question"] == "Send from Microsoft Teams?"
    assert 'It says: "On my way".' in card["description"] and "couldn't read" not in card["description"]

    _outlook(desktop)
    shot = _ready(turn, "Outlook")
    turn.answers = [True]
    click(turn, shot, "Message body")
    turn.asked.clear()

    assert turn.call("type", text="Thanks,\nSam").startswith("Typed 11 characters.")
    assert turn.asked == []


def test_a_card_says_the_true_length_of_a_very_long_message(turn, desktop):
    huge = "Thanks for lunch today. " * 1_500  # 36,000 characters: more than the driver's fields used to be read to.
    _outlook(desktop, to_value="pat@example.test", message=huge)

    click(turn, _ready(turn, "Outlook"), "Send")

    assert turn.asked[0]["args"]["message"].endswith("(cut here: 35,999 characters in all)")
