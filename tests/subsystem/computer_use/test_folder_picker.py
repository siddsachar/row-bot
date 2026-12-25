"""Confirming an app's folder picker gives the app that folder: it asks first (5.6, T21).

In a real run in Windows Photos the model clicked "Add a folder"; Photos opened Windows' "Select Folder" picker in
its own process, the model clicked "Select Folder", and Photos added that folder to its library with no card. Giving
an app a folder (a library source, a synced or watched folder) is the person's call, as a send is: the card names
the app and the folder the picker shows, or says plainly that Row-Bot couldn't read which folder. A file Open or
Save dialog is unchanged.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from row_bot.computer_use import policy
from tests.fixtures.fake_desktop import INSET, FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_aim_by_control import ids
from tests.subsystem.computer_use.test_new_windows import click, controls
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]

PHOTOS_PID, PHOTOS, PICKER = 9001_0001, 9101, 9102
QUESTION = "Give Photos the folder D:\\Pictures\\Trip?"
DESCRIPTION = ('Row-Bot will click "Select Folder" in Photos ("Select Folder"). Folder: D:\\Pictures\\Trip. This '
               "gives the app the folder: it may add it to its library, or sync, watch or change what's in it.")
SAID_NO = (f'Approval: asked; denied by you — did not run\nThe person said no to "{QUESTION}"; Row-Bot didn\'t '
           'click "Select Folder". Don\'t try it again unless they ask.')


def _picker(*, folder: str | None = "Trip", address: str | None = "Address: D:\\Pictures",
            listed: bool = True) -> FakeWindow:
    """Windows' folder picker as Photos shows it, in Photos' own process and owned by its window."""

    shown = [FakeControl("ListItem", "Trip", (40, 120, 200, 24)),
             FakeControl("Button", "Select Folder", (450, 420, 130, 30),
                         on_click=lambda desk, _window: desk.close_window(PICKER)),
             FakeControl("Button", "Cancel", (600, 420, 100, 30))]
    if folder is not None:
        shown.append(FakeControl("Edit", "Folder:", (100, 370, 450, 28), value=folder))
    if address is not None:
        shown.append(FakeControl("ToolBar", address, (100, 20, 450, 28)))
    return FakeWindow(pid=PHOTOS_PID, window_id=PICKER, process="Photos.exe", title="Select Folder",
                      bounds=(150, 150, 760, 480), owner=PHOTOS, listed=listed, controls=shown)


def _in_picker(turn: Turn, desktop: FakeDesktop, **picker: str | None) -> str:
    """Photos' "Add a folder" opens the picker; the chat is on Ask from then on."""

    desktop.apps[PHOTOS_PID] = "Photos"
    desktop.open_window(FakeWindow(
        pid=PHOTOS_PID, window_id=PHOTOS, process="Photos.exe", title="Photos", bounds=(100, 100, 1280, 700),
        controls=[FakeControl("Button", "Add a folder", (1100, 60, 150, 30),
                              on_click=lambda desk, _window: desk.open_window(_picker(**picker)))]))
    turn.mode = "full"
    opened = click(turn, turn.call("screenshot", app="Photos"), "Add a folder")
    assert 'A new Photos window opened: "Select Folder"' in opened, opened
    turn.mode = "approve"
    return opened


def _sent(desktop: FakeDesktop) -> list[dict]:
    return [item for item in desktop.inputs if item["kind"] != "move"]


def test_selecting_a_folder_asks_first_naming_the_app_and_the_folder_and_a_yes_lets_the_click_in(turn, desktop):
    opened = _in_picker(turn, desktop)
    turn.answers = [True]

    chosen = click(turn, opened, "Select Folder")

    assert questions_asked(turn) == [QUESTION]
    [card] = turn.asked
    assert card["description"] == DESCRIPTION
    assert (card["label"], card["action"], card["risk_class"]) == ("Share a folder with an app", "folder", "medium")
    assert card["args"] == {"app": "Photos", "window": "Select Folder", "action": 'click "Select Folder"',
                            "folder": "D:\\Pictures\\Trip"}
    assert _sent(desktop)[-1]["control"] == "Select Folder"
    assert 'The "Select Folder" window closed; this is "Photos" now.' in chosen, chosen


def _by_id(turn: Turn, shot: str) -> str:
    return turn.call("click", id=ids(shot)["Select Folder"])


def _enter(turn: Turn, _shot: str) -> str:
    return turn.call("key", keys="enter")


def _alt_s(turn: Turn, _shot: str) -> str:
    return turn.call("key", keys="alt+s")


def _typed_path(turn: Turn, shot: str) -> str:
    assert click(turn, shot, "Folder:").startswith("Clicked")  # Into the field: no card.
    return turn.call("type", text="D:\\Pictures\\Trip\n")


@pytest.mark.parametrize(("step", "doing"), [
    (lambda turn, shot: click(turn, shot, "Select Folder"), 'click "Select Folder"'),
    (_by_id, 'click "Select Folder"'),
    (_enter, "press Enter"),
    (_alt_s, "press Alt+S"),
    (_typed_path, "type words ending with Enter"),
], ids=["click", "click by id", "enter", "alt+s", "typed path and enter"])
def test_every_way_of_confirming_the_picker_asks_and_a_no_sends_nothing(
        turn, desktop, step: Callable[[Turn, str], str], doing: str):
    opened = _in_picker(turn, desktop)
    turn.answers = [False]
    before = len(_sent(desktop))
    if step is _typed_path:
        before += 1  # The click into the field goes in.

    refused = step(turn, opened)

    assert questions_asked(turn) == [QUESTION]
    assert turn.asked[0]["args"]["action"] == doing
    assert refused == SAID_NO.replace('click "Select Folder"', doing)
    assert len(_sent(desktop)) == before and desktop.typed == []
    assert any(window.window_id == PICKER for window in desktop.windows)  # Still open: nothing was chosen.


def test_a_click_on_the_picker_over_photos_window_is_judged_in_the_picker_and_asks(turn, desktop):
    """Cua's window list leaves the picker out, and the click lands on it over Photos' window (T21): the picker's
    own title and controls judge it."""

    desktop.apps[PHOTOS_PID] = "Photos"
    desktop.open_window(FakeWindow(pid=PHOTOS_PID, window_id=PHOTOS, process="Photos.exe", title="Photos",
                                   bounds=(100, 100, 1280, 700),
                                   controls=[FakeControl("Button", "Add a folder", (1100, 60, 150, 30))]))
    turn.mode = "full"
    turn.call("screenshot", app="Photos")
    dialog = _picker(listed=False)
    desktop.open_window(dialog)
    screen = dialog.screen_point(dialog.control("Select Folder").centre())
    turn.mode, turn.answers = "approve", [False]

    refused = turn.call("click", x=screen[0] - 100 - INSET, y=screen[1] - 100 - INSET)

    assert questions_asked(turn) == [QUESTION]
    assert refused == SAID_NO and _sent(desktop) == []


def test_a_picker_whose_folder_cant_be_read_says_so_and_never_guesses(turn, desktop):
    opened = _in_picker(turn, desktop, folder=None, address=None)
    turn.answers = [False]

    click(turn, opened, "Select Folder")

    assert questions_asked(turn) == ["Give Photos the folder this picker shows?"]
    [card] = turn.asked
    assert card["description"] == (
        'Row-Bot will click "Select Folder" in Photos ("Select Folder"). Row-Bot couldn\'t read which folder: '
        "check the window. This gives the app the folder: it may add it to its library, or sync, watch or change "
        "what's in it.")
    assert "folder" not in card["args"]


def test_only_the_folders_name_is_given_in_quotes_with_where_it_is_unread(turn, desktop):
    opened = _in_picker(turn, desktop, address="Address: This PC")
    turn.answers = [False]

    click(turn, opened, "Select Folder")

    assert questions_asked(turn) == ['Give Photos the folder "Trip"?']
    assert "Row-Bot couldn't read where it is: check the window." in turn.asked[0]["description"]


@pytest.mark.parametrize("reviewer_says", [True, False], ids=["reviewer approves", "reviewer asks the person"])
def test_under_auto_the_reviewer_decides_as_it_does_for_a_send(turn, desktop, reviewer_says):
    opened = _in_picker(turn, desktop)
    before = len(_sent(desktop))
    turn.mode, turn.reviewer, turn.answers = "auto", lambda _payload: reviewer_says, [False]

    said = click(turn, opened, "Select Folder")

    # The step runs again once the card is answered, and is reviewed again then.
    assert {payload["question"] for payload in turn.reviewed} == {QUESTION}
    if reviewer_says:
        assert turn.asked == [] and _sent(desktop)[-1]["control"] == "Select Folder"
    else:
        assert questions_asked(turn) == [QUESTION]
        assert said == ("Approval: asked; denied by you — did not run. The reviewer asked you: Check this one\n"
                        f'The person said no to "{QUESTION}"; Row-Bot didn\'t click "Select Folder". Don\'t try it '
                        "again unless they ask.")
        assert len(_sent(desktop)) == before


def test_hands_off_runs_it_and_block_refuses_it(turn, desktop):
    opened = _in_picker(turn, desktop)
    before = len(_sent(desktop))
    turn.mode = "block"

    blocked = click(turn, opened, "Select Folder")

    assert blocked.startswith("BLOCKED: Give Photos the folder D:\\Pictures\\Trip needs approval, and this chat is "
                              "on Block."), blocked
    assert len(_sent(desktop)) == before
    turn.mode = "full"
    assert "Clicked" in click(turn, opened, "Select Folder")
    assert turn.asked == [] and turn.reviewed == [] and _sent(desktop)[-1]["control"] == "Select Folder"


def test_windows_own_picker_in_pickerhost_names_the_app_it_belongs_to(turn, desktop):
    player, hosted = 6101, 6202
    desktop.apps.update({6001_0001: "Media Player", 6201_0001: "File Picker UI Host"})
    hosted_picker = FakeWindow(
        pid=6201_0001, window_id=hosted, process="PickerHost.exe", title="Select Folder", bounds=(200, 150, 800, 500),
        owner=player,
        controls=[FakeControl("Edit", "Folder:", (100, 400, 400, 30), value=""),
                  FakeControl("ToolBar", "Address: D:\\Music", (100, 20, 400, 28)),
                  FakeControl("Button", "Select Folder", (520, 440, 130, 34)),
                  FakeControl("Button", "Cancel", (660, 440, 100, 34))])
    desktop.open_window(FakeWindow(
        pid=6001_0001, window_id=player, process="Microsoft.Media.Player.exe", title="Media Player",
        bounds=(100, 100, 1000, 700),
        controls=[FakeControl("Button", "Add folder", (20, 60, 160, 40),
                              on_click=lambda desk, _window: desk.open_window(hosted_picker))]))
    turn.mode = "full"
    opened = click(turn, turn.call("screenshot", app="Media Player"), "Add folder")  # Opens the picker: no card.
    assert turn.asked == [] and "Select Folder" in controls(opened)
    turn.mode, turn.answers = "approve", [False]

    click(turn, opened, "Select Folder")

    assert questions_asked(turn) == ["Give Media Player the folder D:\\Music?"]
    assert turn.asked[0]["args"]["app"] == "Media Player"


def _file_dialog(title: str, button: str) -> FakeWindow:
    return FakeWindow(pid=PHOTOS_PID, window_id=PICKER, process="Editor.exe", title=title,
                      bounds=(150, 150, 760, 480), owner=PHOTOS,
                      controls=[FakeControl("ListItem", "Trip", (40, 120, 200, 24)),
                                FakeControl("Edit", "File name:", (100, 370, 450, 28), value="notes.txt"),
                                FakeControl("ToolBar", "Address: D:\\Documents", (100, 20, 450, 28)),
                                FakeControl("Button", button, (450, 420, 130, 30),
                                            on_click=lambda desk, _window: desk.close_window(PICKER)),
                                FakeControl("Button", "Cancel", (600, 420, 100, 30))])


@pytest.mark.parametrize(("title", "button"), [("Open", "Open"), ("Save As", "Save")])
@pytest.mark.parametrize("by_key", [False, True], ids=["button", "enter"])
def test_a_file_open_or_save_dialog_is_unchanged_and_never_asks(turn, desktop, title, button, by_key):
    desktop.apps[PHOTOS_PID] = "Editor"
    desktop.open_window(FakeWindow(
        pid=PHOTOS_PID, window_id=PHOTOS, process="Editor.exe", title="Editor", bounds=(100, 100, 1280, 700),
        controls=[FakeControl("Button", "File", (20, 60, 150, 30),
                              on_click=lambda desk, _window: desk.open_window(_file_dialog(title, button)))]))
    turn.mode = "full"
    opened = click(turn, turn.call("screenshot", app="Editor"), "File")
    turn.mode = "approve"

    said = turn.call("key", keys="enter") if by_key else click(turn, opened, button)

    assert turn.asked == [] and not said.startswith(("Approval", "Error", "BLOCKED")), said
    assert _sent(desktop)[-1]["kind"] == "key" if by_key else _sent(desktop)[-1]["control"] == button


# ── What counts as a folder picker, and the folder it gives ─────────────────


def _element(role: str, label: str, value: str = "") -> FakeControl:
    return FakeControl(role, label, (0, 0, 10, 10), value=value)


@pytest.mark.parametrize(("title", "elements", "confirms"), [
    ("Select Folder", [_element("Button", "Select Folder"), _element("Button", "Cancel")], {"select folder"}),
    ("Import photos", [_element("Button", "Choose folder"), _element("Button", "Cancel")], {"choose folder"}),
    ("Browse For Folder", [_element("Button", "OK"), _element("Button", "Cancel")], {"ok"}),
    ("Select a folder", [], set()),  # Its buttons unread: still a folder picker, so Enter asks.
    ("Open", [_element("Button", "Open"), _element("Button", "Cancel")], None),
    ("Save As", [_element("Button", "Save"), _element("Button", "Cancel")], None),
    # A main window's button that only opens the picker: no Cancel, no Folder: field.
    ("Settings", [_element("Button", "Select folder"), _element("Button", "Add a folder")], None),
    ("Photos", [_element("Button", "Add a folder"), _element("Button", "Cancel")], None),
])
def test_what_counts_as_a_folder_picker(title, elements, confirms):
    found = policy.folder_picker(title, elements)
    assert found == (None if confirms is None else frozenset(confirms))


@pytest.mark.parametrize(("elements", "folder", "unread"), [
    ([_element("Edit", "Folder:", "Trip"), _element("ToolBar", "Address: D:\\Pictures")], "D:\\Pictures\\Trip", ""),
    # Nothing chosen in the list: the field shows the folder the picker is in.
    ([_element("Edit", "Folder:", "Pictures"), _element("ToolBar", "Address: D:\\Pictures")], "D:\\Pictures", ""),
    ([_element("Edit", "Folder:", ""), _element("ToolBar", "Address: D:\\")], "D:\\", ""),
    ([_element("Edit", "Folder:", "E:\\Backup\\Phone")], "E:\\Backup\\Phone", ""),
    ([_element("Edit", "Folder:", "Trip"), _element("Edit", "Address", "D:\\Pictures")], "D:\\Pictures\\Trip", ""),
    ([_element("Edit", "Folder:", "Trip")], '"Trip"', "where it is"),
    ([_element("ListItem", "Trip")], "", "which folder"),
])
def test_the_folder_a_picker_gives_is_read_from_its_folder_field_and_address(elements, folder, unread):
    assert policy.folder_chosen(elements) == {"folder": folder, "unread": unread}


# ── Windows' picker as the real screen gives it (23 Dec, no-model check on a scratch app) ─────────────────────────

def _crumb(label: str, x: float, y: float = 40) -> object:
    from types import SimpleNamespace

    return SimpleNamespace(role="Button", label=label, value="", bounds=(x, y, 60, 20))


# Cua gives the breadcrumb as buttons, with invisible direction marks, beside "Up to …" and "Refresh …".
_REAL_CRUMBS = [_crumb("Up to 'cu-suite' (Alt + Up Arrow)", 80), _crumb("All locations", 120),
                _crumb("This PC", 160), _crumb("DATA (D:)", 210), _crumb("\u200eRowBotScratch", 280),
                _crumb("\u200ecu-suite", 350), _crumb("\u200efolder", 400), _crumb("Previous Locations", 730),
                _crumb("Refresh 'folder' (F5)", 760), _crumb("Select Folder", 820, 550), _crumb("Cancel", 910, 550)]


@pytest.mark.parametrize(("crumbs", "field", "folder", "unread"), [
    (_REAL_CRUMBS, "", "D:\\RowBotScratch\\cu-suite\\folder", ""),
    (_REAL_CRUMBS, "folder", "D:\\RowBotScratch\\cu-suite\\folder", ""),
    (_REAL_CRUMBS, "Trip", "D:\\RowBotScratch\\cu-suite\\folder\\Trip", ""),
    # The row doesn't end at the folder its Refresh button names, or Up to names another: never guessed.
    ([c for c in _REAL_CRUMBS if "folder" not in c.label.casefold() or "Select" in c.label], "", "", "which folder"),
    ([_crumb("Up to 'Pictures' (Alt + Up Arrow)", 80), *_REAL_CRUMBS[1:]], "", "", "which folder"),
    # Ambiguous breadcrumbs: no drive button, two of them, or the folder's name twice in the row.
    ([c for c in _REAL_CRUMBS if "(D:)" not in c.label], "", "", "which folder"),
    ([*_REAL_CRUMBS, _crumb("Backup (E:)", 440)], "", "", "which folder"),
    ([_crumb("Up to 'folder' (Alt + Up Arrow)", 80), _crumb("DATA (D:)", 210), _crumb("\u200efolder", 280),
      _crumb("\u200efolder", 350), _crumb("Refresh 'folder' (F5)", 760)], "", "", "which folder"),
])
def test_the_folder_is_read_from_the_pickers_breadcrumb_buttons(crumbs, field, folder, unread):
    # (Row-Bot's controls list shows a label's double quotes as single ones; Windows' own are double, below.)
    from types import SimpleNamespace

    elements = [*crumbs, SimpleNamespace(role="Edit", label="Folder:", value=field, bounds=(500, 520, 300, 24))]

    assert policy.folder_chosen(elements) == {"folder": folder, "unread": unread}


def test_a_picker_the_apps_window_waits_for_is_named_by_that_app_not_by_its_own_title(turn, desktop):
    # A scratch app's own folder picker: same process, owned by its window, which takes no input while it waits.
    app_pid, app_window, picker_window = 9301_0001, 9311, 9312
    crumbs = [FakeControl("Button", "DATA (D:)", (60, 20, 70, 20)),
              FakeControl("Button", "\u200eScratch", (140, 20, 70, 20)),
              FakeControl("Button", "Refresh 'Scratch' (F5)", (600, 20, 40, 20))]
    picker = FakeWindow(pid=app_pid, window_id=picker_window, process="pythonw.exe", title="Select Folder",
                        bounds=(150, 150, 760, 480), owner=app_window, controls=[
                            *crumbs, FakeControl("Edit", "Folder:", (100, 370, 450, 28), value=""),
                            FakeControl("Button", "Select Folder", (450, 420, 130, 30)),
                            FakeControl("Button", "Cancel", (600, 420, 100, 30))])
    desktop.apps[app_pid] = "Folder Test"
    desktop.open_window(FakeWindow(pid=app_pid, window_id=app_window, process="pythonw.exe", title="Folder Test",
                                   bounds=(100, 100, 420, 160),
                                   controls=[FakeControl("Button", "Choose a folder", (100, 50, 200, 40))]))
    turn.mode = "full"
    looked = turn.call("screenshot", app="Folder Test")
    desktop.open_window(picker)  # It opened after the look: the app's window now waits for it.
    waited = turn.call("screenshot")
    assert "window is open and waits for an answer" in waited, waited
    turn.mode = "approve"
    turn.answers = [False]

    said = click(turn, waited, "Select Folder")

    assert questions_asked(turn) == ["Give Folder Test (pythonw.exe) the folder D:\\Scratch?"], (questions_asked(turn), looked)
    assert "didn't click \"Select Folder\"" in said and _sent(desktop) == []


def _real(role: str, label: str, bounds: tuple[float, float, float, float], value: str = "") -> object:
    from types import SimpleNamespace

    return SimpleNamespace(role=role, label=label, value=value, bounds=bounds)


# Windows' "Select Folder" as Cua gave it on the 23 Dec recheck (a scratch folder; list rows left out): the
# breadcrumb is split buttons, and the Up and Refresh buttons quote their folder with double quotes.
_PICKER_AS_CUA_GIVES_IT = [
    _real("ToolBar", "Command Module", (324, 476, 1776, 47)), _real("Button", "Organize", (329, 479, 137, 39)),
    _real("Button", "New folder", (465, 479, 132, 39)), _real("Tree", "Navigation Pane", (327, 522, 548, 773)),
    _real("List", "Items View", (881, 522, 1220, 773)), _real("SplitButton", "Name", (881, 522, 459, 38)),
    _real("Edit", "Name", (935, 573, 405, 29)), _real("Edit", "Folder:", (581, 1308, 1494, 35)),
    _real("Button", "Select Folder", (1764, 1350, 161, 39)), _real("Button", "Cancel", (1943, 1350, 132, 39)),
    _real("Button", "Back (Alt + Left Arrow)", (330, 410, 53, 48)),
    _real("Button", "Forward (Alt + Right Arrow)", (383, 410, 53, 48)),
    _real("Button", "Recent locations", (435, 410, 30, 48)),
    _real("Button", 'Up to "cu-suite" (Alt + Up Arrow)', (474, 410, 50, 50)),
    _real("ProgressBar", "Loading", (531, 408, 1229, 51)),
    _real("SplitButton", "All locations", (540, 408, 53, 50)), _real("SplitButton", "This PC", (593, 408, 95, 50)),
    _real("SplitButton", "DATA (D:)", (687, 408, 111, 50)),
    _real("SplitButton", "\u200eRowBotScratch", (798, 408, 155, 50)),
    _real("SplitButton", "\u200ecu-suite", (953, 408, 99, 50)),
    _real("SplitButton", "\u200efolder", (1052, 408, 81, 50)),
    _real("Button", "Previous Locations", (1658, 408, 51, 51)),
    _real("Button", 'Refresh "folder" (F5)', (1709, 408, 51, 51)),
    _real("Edit", "Search Box", (1788, 422, 237, 23)), _real("Button", "Search", (2031, 407, 42, 54)),
    _real("TitleBar", "Select Folder", (348, 353, 1752, 42), value="Select Folder"),
    _real("MenuItem", "System", (324, 359, 33, 33)), _real("Button", "Close", (2049, 348, 53, 45)),
]


def test_the_folder_is_read_from_windows_picker_as_cua_really_gives_it():
    assert policy.folder_chosen(_PICKER_AS_CUA_GIVES_IT) == {"folder": "D:\\RowBotScratch\\cu-suite\\folder",
                                                             "unread": ""}
    assert policy.folder_picker("Select Folder", _PICKER_AS_CUA_GIVES_IT) == frozenset({"select folder"})
