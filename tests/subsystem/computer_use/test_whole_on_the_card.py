"""What Row-Bot asks about is on its card whole, and what was approved is exactly what it does (5.6).

The card for a command typed into a terminal stopped after 2,000 characters without a sign, so its end could be
approved unseen; and typing itself stopped after 4,000 while the step said that all of it was typed.
"""

from __future__ import annotations

import pytest

from row_bot.application.approval_projection import project_approval_context
from row_bot.approval_messages import ApprovalText, helper_words, normalize_interrupts
from row_bot.channels.approval import asked_words
from row_bot.computer_use import policy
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


def test_a_long_git_command_that_only_reads_is_on_its_card_whole_with_why_it_asks(turn, desktop):
    """Row-Bot doesn't know the terminal's folder, so Git asks there; the reason stands below the whole command."""

    paths = " ".join(f"src/a-folder-with-a-long-name/file-{number:03}.txt" for number in range(88))
    command = f"git diff -- {paths} the-last-one.txt"
    assert 3_500 < len(command) < 4_000
    _in_a_terminal(turn)

    turn.call("type", text=command)

    [card] = turn.asked
    assert card["args"]["command"] == command and card["grant_kind"] == "git_unknown_folder"
    typed, why = card["description"].split("\n")
    assert typed.endswith(f"and run: {command}") and "can't tell which folder that terminal is in" in why
    said = _in_a_chat(card)
    assert said.whole and command in said.text and why in said.text  # So a chat app offers Approve.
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


# ── In a chat app, where nobody can look at the window ─────────────────────────────────────────────────────────────


def _in_a_chat(card: dict) -> ApprovalText:
    """What a chat app is told, as a turn asks it and as a helper's request that waited in the task store says it."""

    asked = asked_words([card])
    helper = helper_words(normalize_interrupts([card], source_label="Helper"))
    assert helper.whole is asked.whole
    return asked


def _mail(turn: Turn, desktop: FakeDesktop, *fields: FakeControl, message: str = "See you at 1.") -> ApprovalText:
    """Send in Outlook with these fields beside Subject and the message: what a chat app is told."""

    desktop.windows = [FakeWindow(8001_0001, 8101, "olk.exe", "Lunch - Message (HTML)", (0, 0, 800, 600), controls=[
        *fields,
        FakeControl("Edit", "Subject", (80, 110, 600, 24), value="Lunch on Friday"),
        FakeControl("Edit", "Message body", (20, 150, 760, 400), value=message),
        FakeControl("Button", "Send", (10, 60, 60, 60)),
    ])]
    desktop.apps = {8001_0001: "Outlook"}
    turn.mode = "full"
    turn.call("screenshot", app="Outlook")
    turn.mode, turn.answers = "approve", [False]
    turn.call("click", x=40, y=90)
    [card] = turn.asked
    return _in_a_chat(card)


TO = FakeControl("Edit", "To", (80, 40, 600, 22), value="pat@example.test")


def test_a_chat_app_is_told_everyone_a_mail_goes_to_and_all_it_says_and_may_approve_it(turn, desktop):
    message = "Bring the plans. " * 300
    said = _mail(turn, desktop, TO, FakeControl("Edit", "Cc", (80, 64, 600, 22), value="sam@example.test"),
                 FakeControl("Edit", "Bcc", (80, 87, 600, 22), value="alex@example.test"), message=message)

    assert said.whole
    for words in ("To: pat@example.test", "Cc: sam@example.test", "Bcc: alex@example.test", "Lunch on Friday",
                  message.strip()):
        assert words in said.text


@pytest.mark.parametrize("fields, message, words", [
    ([TO, FakeControl("Edit", "Cc", (80, 64, 600, 22), value="sam@example.test +3 more")], "Hi.", "more recipients"),
    ([], "Hi.", "couldn't read who it goes to"),
    ([TO], "", "couldn't read what it says"),
    ([TO], "Bring the plans. " * 500, "characters in all"),
    ([FakeControl("Edit", "To", (80, 40, 600, 22), value="; ".join(f"person{n}@example.test" for n in range(120)))],
     "Hi.", "characters in all"),
])
def test_a_mail_row_bot_couldnt_read_or_had_to_cut_isnt_approved_in_a_chat_app(turn, desktop, fields, message, words):
    said = _mail(turn, desktop, *fields, message=message)

    assert words in said.text and not said.whole


def test_a_whole_command_reaches_a_chat_app_and_a_cut_name_isnt_approved_there(turn, desktop):
    command = _command(3_900)
    _in_a_terminal(turn)
    turn.call("type", text=command)
    said = _in_a_chat(turn.asked[0])
    assert said.whole and command in said.text

    turn.asked.clear()
    desktop.windows = [FakeWindow(8001_0001, 8101, "olk.exe", "Lunch - Message (HTML)", (0, 0, 800, 600), controls=[
        TO, FakeControl("Edit", "Message body", (20, 150, 760, 400), value="Hi."),
        FakeControl("Button", "Send to " + "everyone and " * 20, (10, 60, 60, 60))])]
    desktop.apps = {8001_0001: "Outlook"}
    turn.mode = "full"
    turn.call("screenshot", app="Outlook")
    turn.mode, turn.answers = "approve", [False]
    turn.call("click", x=40, y=90)
    assert not _in_a_chat(turn.asked[0]).whole


def test_an_action_where_row_bot_reads_no_controls_isnt_approved_in_a_chat_app(turn, desktop):
    """It may be a payment, and only someone at the window can see whether it is."""

    desktop.windows = [FakeWindow(8401_0001, 8501, "RemoteView.exe", "Office PC - Remote", (0, 0, 800, 600))]
    desktop.apps = {8401_0001: "RemoteView"}
    turn.mode = "full"
    turn.call("screenshot", app="RemoteView")
    turn.mode, turn.answers = "approve", [False, False]

    turn.call("click", x=60, y=55)
    turn.call("key", keys="Enter")

    assert len(turn.asked) == 2
    for card in turn.asked:
        said = _in_a_chat(card)
        assert "can't tell whether this sends, pays or deletes" in said.text and not said.whole


def test_a_chat_message_says_what_the_box_already_held(turn, desktop):
    """Enter sends the box's own words with the typed ones: both are on the card."""

    desktop.windows = [FakeWindow(8201_0001, 8301, "ms-teams.exe", "Chat | Pat Example | Microsoft Teams",
                                  (0, 0, 800, 600), controls=[
                                      FakeControl("Edit", "Type a message", (20, 500, 700, 60), value="Buy the old one,")])]
    desktop.apps = {8201_0001: "Microsoft Teams"}
    turn.mode = "full"
    turn.call("screenshot", app="Microsoft Teams")
    turn.mode, turn.answers = "approve", [False]

    turn.call("type", text="please.\n")

    [card] = turn.asked
    assert card["args"]["message"] == "please." and card["args"]["already_there"] == "Buy the old one,"
    assert 'The box already says: "Buy the old one,"' in card["description"]
    said = _in_a_chat(card)
    assert said.whole and "Buy the old one," in said.text


def test_a_long_folder_path_is_on_the_card_whole():
    folder = "D:\\" + "\\".join(f"a folder with a long name {number}" for number in range(9))
    asked = policy.approval_request(policy.Consequence("folder", "Photos", "Select Folder", 'click "Select Folder"',
                                                       **policy.folder_chosen([FakeControl("Edit", "Folder:", (0, 0, 9, 9),
                                                                                           value=folder)])))
    assert asked["args"]["folder"] == folder and folder in asked["description"] and len(asked["question"]) < 240
    said = _in_a_chat(asked)
    assert said.whole and folder in said.text
