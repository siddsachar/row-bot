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

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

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
    desktop.windows = [FakeWindow(8001_0001, 8101, "olk.exe", title, (0, 0, 800, 600), controls=controls)]
    desktop.apps = {8001_0001: "Outlook"}


def _ready(turn: Turn, app: str) -> str:
    turn.mode = "full"
    shot = turn.call("screenshot", app=app)
    turn.mode, turn.answers = "approve", [False]
    return shot


def test_enter_in_outlooks_main_window_just_runs_and_is_never_asked_as_a_send(turn, desktop):
    desktop.windows = [FakeWindow(8001_0001, 8101, "olk.exe", "Inbox - pat@example.test - Outlook", (0, 0, 800, 600),
                                  controls=[FakeControl("ListItem", "Lunch on Friday", (20, 100, 600, 40))])]
    desktop.apps = {8001_0001: "Outlook"}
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


def _asked(turn: Turn, app: str) -> str:
    """What the card says once Row-Bot clicks Send."""

    click(turn, _ready(turn, app), "Send")
    [card] = turn.asked
    turn.asked.clear()
    return card["description"]


MORE = "There are more recipients that Row-Bot can't read: check the window."


def test_a_cc_field_that_shows_nobody_is_named_and_one_that_isnt_open_is_not(turn, desktop):
    """Cua gives an empty field and one it can't read alike, so the card says what Row-Bot sees."""

    _outlook(desktop, extra=[FakeControl("Edit", "Cc", (80, 510, 600, 30)),
                             FakeControl("Button", "Bcc", (700, 510, 60, 30))])

    said = _asked(turn, "Outlook")

    assert "No one shows in Cc." in said and "Bcc" not in said and MORE not in said


@pytest.mark.parametrize("cc", [
    [FakeControl("Edit", "Cc", (80, 510, 600, 30), value="Sam Example; Kim Example; +3 more")],
    [FakeControl("Edit", "Cc", (80, 510, 600, 30), value="Sam Example; Kim Example and 3 others")],
    [FakeControl("Edit", "Cc", (80, 510, 600, 30), value="Sam Example; Kim Example; Alex Exa…")],
    [FakeControl("Edit", "Cc", (80, 510, 600, 30), value="Sam Example; Kim Example"),
     FakeControl("Button", "+3 more", (600, 514, 60, 22))],
    [FakeControl("Edit", "Cc", (80, 510, 600, 30), value="Sam Example; Kim Example"),
     FakeControl("Text", "3 others", (600, 514, 60, 22))],
    [FakeControl("Edit", "Cc", (80, 510, 600, 30), value="\ufffc; \ufffc; \ufffc"),
     FakeControl("ListItem", "Sam Example", (90, 514, 100, 22)),
     FakeControl("ListItem", "Kim Example", (200, 514, 100, 22))],
    [FakeControl("Edit", "Cc", (80, 510, 600, 30)),
     FakeControl("ListItem", "Sam Example", (90, 514, 100, 22)),
     FakeControl("ListItem", "Kim Example", (200, 514, 100, 22)),
     FakeControl("ListItem", "", (310, 514, 100, 22))],
], ids=["value-more", "value-others", "value-cut", "button", "plain-words", "drawn-items", "nameless-item"])
def test_more_recipients_than_row_bot_can_name_are_said_beside_the_ones_it_can(turn, desktop, cc):
    _outlook(desktop, extra=[*cc, FakeControl("Edit", "Notes", (80, 560, 600, 30))])

    said = _asked(turn, "Outlook")

    assert MORE in said and "Sam Example; Kim Example" in said and "+3" not in said and "3 others" not in said


def test_a_number_elsewhere_in_the_window_or_in_an_address_counts_no_recipients(turn, desktop):
    _outlook(desktop, to_value="pat+3@example.test; +44 7700 900123",
             extra=[FakeControl("Button", "+3 more", (20, 560, 60, 20)), FakeControl("Text", "5 more", (90, 560, 60, 20))])

    said = _asked(turn, "Outlook")

    assert MORE not in said and "To: pat+3@example.test; +44 7700 900123." in said


def test_two_people_with_one_name_are_both_named_and_nobody_is_dropped_for_a_name_inside_anothers(turn, desktop):
    _outlook(desktop, to_value="Sam", extra=[
        FakeControl("Edit", "Cc", (80, 510, 600, 30), value="Sam Example <sam@one.test>; Kim"),
        FakeControl("ListItem", "Sam Example <sam@one.test>", (90, 514, 200, 22)),
        FakeControl("Button", "Remove Sam Example", (270, 516, 16, 16)),
        FakeControl("ListItem", "Sam Example <sam@two.test>", (300, 514, 200, 22)),
        FakeControl("ListItem", "Kimberly Example", (510, 514, 100, 22)),
    ])

    said = _asked(turn, "Outlook")

    assert "To: Sam. Cc: Sam Example <sam@one.test>; Sam Example <sam@two.test>; Kimberly Example; Kim." in said


def _gmail(desktop: FakeDesktop, controls: list[FakeControl]) -> None:
    """A message open over Gmail's list of mails: each person is an item before the box you type in, not in it."""

    desktop.windows = [FakeWindow(
        8401_0001, 8501, "msedge.exe", "Inbox (2) - me@example.test - Gmail - Profile 1 - Microsoft Edge",
        (0, 0, 1200, 800), controls=[
            FakeControl("ListItem", "Newsletter, 3 more offers", (10, 205, 500, 30)),
            FakeControl("Button", "Minimise", (1100, 150, 20, 20)),
            *controls,
            FakeControl("Edit", "Subject", (600, 300, 500, 30), value="Lunch on Friday"),
            FakeControl("Edit", "Message Body", (600, 340, 500, 300), value="See you at 1."),
            FakeControl("Button", "Send", (600, 700, 60, 30)),
        ])]
    desktop.apps = {8401_0001: "Microsoft Edge"}


def test_gmail_in_a_browser_names_everyone_in_to_cc_and_bcc(turn, desktop):
    _gmail(desktop, [
        FakeControl("Hyperlink", "To - Select contacts", (600, 180, 30, 20)),
        FakeControl("ListItem", "Pat Example (pat@example.test)", (640, 180, 200, 22)),
        FakeControl("Button", "Remove Pat Example", (820, 182, 16, 16)),
        FakeControl("ListItem", "Kim Example (kim@example.test)", (640, 205, 200, 22)),
        FakeControl("ComboBox", "To recipients", (850, 205, 200, 22)),
        FakeControl("Hyperlink", "Cc - Select contacts", (600, 235, 30, 20)),
        FakeControl("ListItem", "Sam Example (sam@example.test)", (640, 235, 200, 22)),
        FakeControl("ComboBox", "Cc recipients", (850, 235, 200, 22)),
        FakeControl("Hyperlink", "Bcc - Select contacts", (600, 265, 30, 20)),
        FakeControl("ListItem", "boss@example.test", (640, 265, 200, 22)),
        FakeControl("ComboBox", "Bcc recipients", (850, 265, 200, 22)),
    ])

    said = _asked(turn, "Microsoft Edge")

    assert ("To: Pat Example (pat@example.test); Kim Example (kim@example.test). Cc: Sam Example (sam@example.test). "
            "Bcc: boss@example.test. Subject:") in said
    assert MORE not in said and "Newsletter" not in said


def test_gmail_with_its_recipients_folded_away_says_it_cant_read_who_it_goes_to(turn, desktop):
    _gmail(desktop, [FakeControl("Text", "Pat, Kim, 3 more", (640, 180, 300, 22))])

    assert "Row-Bot couldn't read who it goes to: check the window." in _asked(turn, "Microsoft Edge")


def _outlook_page(desktop: FakeDesktop, app: str, controls: list[FakeControl]) -> None:
    """The new Outlook and Outlook on the web are one page: a box for each field, with its people and a box to type
    in inside it, and Cc and Bcc as buttons in the To box until they are opened."""

    process, title = {"Outlook": ("olk.exe", "Mail - Pat Example - Outlook"),
                      "Microsoft Edge": ("msedge.exe", "Mail - Pat Example - Outlook - Microsoft Edge")}[app]
    desktop.windows = [FakeWindow(8601_0001, 8701, process, title, (0, 0, 1200, 800), controls=[
        FakeControl("ListItem", "Alex Example, Invoice, 10:15", (10, 180, 400, 60)),
        FakeControl("Button", "Send", (600, 120, 60, 30)),
        *controls,
        FakeControl("Edit", "Add a subject", (600, 300, 500, 30), value="Lunch on Friday"),
        FakeControl("Edit", "Message body", (600, 340, 500, 300), value="See you at 1."),
    ])]
    desktop.apps = {8601_0001: app}


@pytest.mark.parametrize("app", ["Outlook", "Microsoft Edge"])
def test_the_new_outlook_and_outlook_on_the_web_name_everyone(turn, desktop, app):
    _outlook_page(desktop, app, [
        FakeControl("Button", "To", (600, 180, 40, 30)),
        FakeControl("Edit", "To", (650, 180, 450, 30)),
        FakeControl("ListItem", "Pat Example", (655, 184, 100, 22)),
        FakeControl("Edit", "To", (770, 184, 200, 22)),
        FakeControl("Button", "Bcc", (1050, 184, 40, 22)),
        FakeControl("Button", "Cc", (600, 220, 40, 30)),
        FakeControl("Edit", "Cc", (650, 220, 450, 30)),
        FakeControl("ListItem", "Sam Example", (655, 224, 100, 22)),
        FakeControl("Edit", "Cc", (770, 224, 200, 22), value="kim@example.test"),
    ])

    said = _asked(turn, app)

    assert "To: Pat Example. Cc: Sam Example; kim@example.test. Subject:" in said and MORE not in said


@pytest.mark.parametrize("app", ["Outlook", "Microsoft Edge"])
def test_outlooks_folded_lines_name_who_they_name_and_say_there_are_more(turn, desktop, app):
    _outlook_page(desktop, app, [FakeControl("Button", "To: Pat Example; Kim Example; +2 others", (600, 180, 500, 30)),
                                 FakeControl("Button", "Cc: Sam Example", (600, 220, 500, 30))])

    said = _asked(turn, app)

    assert f"To: Pat Example; Kim Example. Cc: Sam Example. {MORE}" in said


def test_a_folded_cc_line_that_is_only_words_is_read_beside_an_open_to_field(turn, desktop):
    _outlook_page(desktop, "Outlook", [FakeControl("Edit", "To", (650, 180, 450, 30), value="Pat Example"),
                                       FakeControl("Text", "Cc: Sam Example; +2 others", (600, 220, 500, 30))])

    assert f"To: Pat Example. Cc: Sam Example. {MORE}" in _asked(turn, "Outlook")


def test_a_new_chat_in_teams_names_its_people_and_a_page_that_isnt_mail_asks_as_before(turn, desktop):
    desktop.windows = [FakeWindow(8201_0001, 8301, "ms-teams.exe", "New chat | Microsoft Teams", (0, 0, 800, 600), controls=[
        FakeControl("Edit", "To:", (20, 60, 700, 30)),
        FakeControl("ListItem", "Pat Example", (30, 64, 100, 22)),
        FakeControl("ListItem", "+2", (140, 64, 40, 22)),
        FakeControl("Edit", "Type a message", (20, 520, 700, 40), value="On my way"),
        FakeControl("Button", "Send", (730, 520, 40, 40)),
    ])]
    desktop.apps = {8201_0001: "Microsoft Teams"}
    said = _asked(turn, "Microsoft Teams")
    assert f"To: Pat Example. {MORE}" in said

    desktop.windows = [FakeWindow(8801_0001, 8901, "msedge.exe", "To-do list - Microsoft Edge", (0, 0, 800, 600), controls=[
        FakeControl("Edit", "To do", (20, 60, 700, 30), value="Buy milk"),
        FakeControl("Edit", "Your message", (20, 120, 700, 30), value="Hello"),
        FakeControl("Button", "Send", (730, 520, 40, 40)),
    ])]
    desktop.apps = {8801_0001: "Microsoft Edge"}
    said = _asked(turn, "Microsoft Edge")
    assert "To:" not in said and "couldn't read" not in said and 'It says: "Hello".' in said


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
        FakeWindow(8201_0001, 8301, "ms-teams.exe", "Chat | Pat Example | Microsoft Teams", (0, 0, 800, 600),
                   controls=[FakeControl("Edit", "Type a message", (20, 520, 700, 40))]),
    ]
    desktop.apps = {8201_0001: "Microsoft Teams"}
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
