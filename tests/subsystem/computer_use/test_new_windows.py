"""Menus, dialogs and closing windows on Windows (CU-WP1): what K3 and R24 struggled with.

On Windows a menu, its submenu and the Save As dialog are windows of their own. In K3 (15 Dec) the
picture stayed on Paint's canvas after File was clicked, the File name box never made the controls list,
and the Save that worked and the Close that worked both came back as errors: 31 tool calls, 7 "failed".
"""

from __future__ import annotations

import re

import pytest

from row_bot.computer_use.client import parse_cua_result
from row_bot.computer_use.screen import Shot, Window
from row_bot.mcp_client.results import RawCallResult
from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]

_CONTROL = re.compile(r'(?:^|; )(?:\[\d+\] )?([a-z ]+) "([^"]+)" (\d+),(\d+)')


def controls(result: str) -> dict[str, tuple[int, int]]:
    line = next(line for line in result.splitlines() if line.startswith("Controls: "))
    return {label: (int(x), int(y)) for _role, label, x, y in _CONTROL.findall(line[len("Controls: "):])}


def click(turn: Turn, result: str, label: str) -> str:
    x, y = controls(result)[label]
    return turn.call("click", x=x, y=y)


def save_as_dialog(desktop: FakeDesktop) -> FakeWindow:
    """Windows' own Save As: a long folder list above the File name box."""

    files = [FakeControl("ListItem", f"Picture {index}.png", (220 + (index % 6) * 110, 90 + (index // 6) * 40, 100, 30))
             for index in range(48)]
    return FakeWindow(
        pid=5001_0001, window_id=5103, process="mspaint.exe", title="Save as", bounds=(200, 150, 900, 600),
        controls=[
            *files,
            FakeControl("Edit", "File name:", (120, 480, 600, 30)),
            FakeControl("Button", "Save", (640, 540, 110, 34),
                        on_click=lambda desk, _window: desk.close_window(5103)),
            FakeControl("Button", "Cancel", (760, 540, 110, 34)),
        ])


def paint(desktop: FakeDesktop) -> FakeWindow:
    def file_menu(desk: FakeDesktop, _window: FakeWindow) -> None:
        def save_as(menu_desk: FakeDesktop, _menu: FakeWindow) -> None:
            menu_desk.close_window(5102)
            menu_desk.open_window(save_as_dialog(menu_desk))

        desk.open_window(FakeWindow(
            pid=5001_0001, window_id=5102, process="mspaint.exe", title="Pop-upHost", bounds=(110, 150, 420, 640),
            controls=[FakeControl("MenuItem", "New", (10, 20, 400, 40)),
                      FakeControl("MenuItem", "Save", (10, 200, 400, 40)),
                      FakeControl("MenuItem", "Save as", (10, 250, 400, 40), on_click=save_as)]))

    return FakeWindow(
        pid=5001_0001, window_id=5101, process="mspaint.exe", title="Untitled - Paint", bounds=(100, 100, 1000, 700),
        controls=[FakeControl("MenuItem", "File", (10, 30, 40, 24), on_click=file_menu),
                  FakeControl("Button", "Save", (100, 30, 40, 24)),
                  FakeControl("Button", "Close", (958, 0, 36, 28),
                              on_click=lambda desk, _window: desk.close_window(5101))])


@pytest.fixture
def painting(turn: Turn, desktop: FakeDesktop) -> str:
    desktop.apps[5001_0001] = "Paint"
    desktop.open_window(paint(desktop))
    turn.mode = "full"
    return turn.call("screenshot", app="Paint")


def test_k3_a_menu_and_the_save_as_dialog_it_opens_are_followed_and_a_save_that_worked_isnt_an_error(
        turn, desktop, painting):
    from langchain_core.messages import AIMessage, ToolMessage

    from row_bot.browser import model_view

    menu = click(turn, painting, "File")
    assert 'A new Paint window opened: "Pop-upHost"' in menu
    assert "Save as" in controls(menu)  # The picture and the controls are the menu's, not the canvas's.

    dialog = click(turn, menu, "Save as")
    assert 'A new Paint window opened: "Save as"' in dialog
    box = controls(dialog)["File name:"]  # Listed first, though 48 files come before it on screen.
    assert f"A Save dialog: click the File name box at {box[0]},{box[1]}, type the full path" in dialog

    turn.call("click", x=box[0], y=box[1])
    turn.call("type", text="D:\\scratch\\k3-save-test.png")
    saved = click(turn, turn.call("screenshot"), "Save")
    assert saved.startswith('Clicked at ') and 'The "Save as" window closed; this is "Untitled" now.' in saved

    closed = click(turn, saved, "Close")
    assert closed.endswith('The "Untitled" window closed; no Paint window is open now.')
    messages = [AIMessage(content="", tool_calls=[{"id": "call-9", "name": "computer", "args": {}}]),
                ToolMessage(content=closed, tool_call_id="call-9")]
    assert model_view.with_page_picture(messages, "chat-1", model="openai/gpt-test") == messages  # No picture left.
    for result in (menu, dialog, saved, closed):
        assert "Error" not in result


def test_a_close_that_windows_reports_as_refused_but_that_closed_the_window_is_what_it_did(
        turn, desktop, painting):
    desktop.refused_after_input = True

    closed = click(turn, painting, "Close")

    assert closed.startswith("Clicked at ") and "no Paint window is open now." in closed


def test_a_refused_click_on_a_window_still_open_says_nothing_was_done(turn, desktop, painting):
    desktop.foreground_refused = True

    refused = click(turn, painting, "File")

    assert refused.startswith("Error: ") and "bring Paint to the front, so nothing was done." in refused
    assert 5102 not in [window.window_id for window in desktop.windows]


def test_a_store_apps_host_never_hands_the_picture_to_another_apps_window(turn, desktop):
    """Calculator and Settings share ApplicationFrameHost: a Settings window that opens isn't Calculator's."""

    turn.mode = "full"
    turn.call("screenshot", app="Calculator")
    desktop.open_window(FakeWindow(pid=3101_0001, window_id=802, process="ApplicationFrameHost.exe", title="Settings",
                                   bounds=(200, 200, 800, 600), controls=[FakeControl("Button", "Bluetooth",
                                                                                     (20, 100, 200, 40))]))

    waited = turn.call("wait", seconds=1)

    assert "new" not in waited and '"Calculator"' in waited and "Bluetooth" not in waited


def test_a_menu_that_says_save_as_isnt_a_save_dialog(turn, desktop, painting):
    menu = click(turn, painting, "File")

    assert "A Save dialog" not in menu and "A Save dialog" not in painting


def tooltip(words: str, width: int) -> FakeWindow:
    """A tooltip as Windows lists it: a window like a menu's, with its words in it and nothing to press."""

    return FakeWindow(pid=5001_0001, window_id=5104, process="mspaint.exe", title="Pop-upHost",
                      bounds=(660, 160, width, 61), popup=True,
                      # Paint's empty one had a single unnamed pane.
                      controls=[FakeControl("Text" if words else "Pane", words, (8, 8, width - 16, 40))])


def colour_tooltip() -> FakeWindow:
    """Paint's colour tooltip as Cua read it on 22 Dec: a "Pop-upHost" window that holds a ToolTip and its words."""

    return FakeWindow(pid=5001_0001, window_id=5107, process="mspaint.exe", title="Pop-upHost", bounds=(660, 160, 84, 62),
                      popup=True, controls=[FakeControl("ToolTip", "Black", (0, 0, 84, 62)),
                                            FakeControl("Text", "Black", (8, 8, 68, 40))])


def reads(desktop: FakeDesktop, window_id: int = 0) -> int:
    return sum(name == "get_window_state" and window_id in {0, args["window_id"]} for name, args in desktop.calls)


@pytest.mark.parametrize(("words", "width"), [("", 84), ("Black", 84), ("Edit colours", 138)])
def test_a_tooltip_a_click_shows_is_not_followed_and_the_next_click_runs_in_the_app(
        turn, desktop, painting, words, width):
    """"Edit colours" showed its tooltip in a "Pop-upHost" of its own: Row-Bot said a new window opened and sent the
    model's next actions to the tooltip (23 Dec). And Paint froze for good both times Row-Bot read its window right
    after that tooltip (18 Dec)."""

    desktop.window(5101).controls.append(FakeControl(
        "Button", "Edit colours", (560, 30, 40, 24),
        on_click=lambda desk, _window: desk.open_window(tooltip(words, width))))
    shot = turn.call("screenshot")
    before = reads(desktop, 5101)

    result = click(turn, shot, "Edit colours")

    assert result.startswith("Clicked at ") and "A new" not in result and "Pop-upHost" not in result
    assert "Take a screenshot to see what that did in Paint" in result
    assert reads(desktop, 5104) == 1
    assert reads(desktop, 5101) <= before + 1  # The click's own look before it, none after.

    canvas = turn.call("click", x=500, y=400)  # Paint's canvas, from the model's picture of Paint.

    assert canvas.startswith("Clicked at 500,400") and "A new" not in canvas
    assert desktop.inputs[-1]["window_id"] == 5101 and "File" in controls(canvas)


def test_a_menu_that_opens_under_a_tooltip_is_still_followed(turn, desktop, painting):
    file = desktop.window(5101).control("File")
    opens = file.on_click
    assert opens is not None

    def tooltip_and_menu(desk: FakeDesktop, window: FakeWindow) -> None:
        desk.open_window(tooltip("File", 60))
        opens(desk, window)
        desk.window(5102).popup, desk.front = True, 5101  # Windows never makes a menu the window in front.

    file.on_click = tooltip_and_menu

    menu = click(turn, painting, "File")

    assert 'A new Paint window opened: "Pop-upHost"' in menu and "Save as" in controls(menu)


@pytest.mark.parametrize("closed", [False, True])
def test_a_session_left_on_a_tooltip_goes_back_to_the_apps_window_and_sends_nothing_blind(
        turn, desktop, painting, closed):
    """A popup Row-Bot followed that holds only words now (WinUI reuses its "Pop-upHost" for a tooltip), or that has
    closed since: the next action is for Paint's own window, never aimed by the tooltip's picture."""

    click(turn, painting, "File")
    popup = desktop.window(5102)
    popup.popup, popup.bounds, desktop.front = True, (660, 160, 84, 62), 5101
    popup.controls = [FakeControl("Text", "Black", (8, 8, 68, 40))]
    assert 'It says: "Black"' in turn.call("screenshot")
    if closed:
        desktop.close_window(5102)
    sent = len(desktop.inputs)

    result = turn.call("click", x=40, y=30)

    assert result.startswith("Nothing was done for this call: the picture was of a tooltip of Paint")
    assert "File" in controls(result) and len(desktop.inputs) == sent
    clicked = click(turn, result, "File")
    assert clicked.startswith("Clicked at ") and desktop.inputs[-1]["control"] == "File"


def test_an_app_chosen_by_name_is_its_own_window_not_a_tooltip_in_front_of_it(turn, desktop, painting):
    """With Paint's colour tooltip in front, screenshot app="Paint" pictured the tooltip, and the model answered "Black"
    from it alone (22 Dec)."""

    desktop.open_window(colour_tooltip())

    shot = turn.call("screenshot", app="Paint")

    assert shot.startswith("Took a screenshot.") and "Pop-upHost" not in shot and 'It says: "Black"' not in shot
    assert "File" in controls(shot)  # Paint's own window, with its controls.
    assert "File" in controls(turn.call("screenshot"))  # And it stays the window Row-Bot works in.


def test_an_app_chosen_by_name_with_its_menu_open_is_the_menu(turn, desktop, painting):
    menu = click(turn, painting, "File")
    assert "New" in controls(menu)

    assert "New" in controls(turn.call("screenshot", app="Paint"))  # A menu is something to act on: it stays.


def test_a_tooltip_in_front_of_a_frozen_app_says_the_app_stopped_responding(turn, desktop, painting):
    """Paint with its colour picker open: its own window, not the tooltip, and so the plain words (22 Dec)."""

    desktop.open_window(colour_tooltip())
    desktop.window(5101).freezes_on_read = True

    said = turn.call("screenshot", app="Paint")

    assert said.startswith("Error: Paint stopped responding while Row-Bot was looking at it")


def test_a_busy_app_gets_time_to_answer_before_it_is_read(turn, desktop, painting):
    before = reads(desktop)
    desktop.window(5101).busy = 3
    assert turn.call("screenshot").startswith("Took a screenshot.")
    assert reads(desktop) == before + 1


def test_a_frozen_app_is_said_so_and_let_be_after_two_tries(turn, desktop, painting):
    """Paint froze after one click (18 Dec): told to look for a minimized window, the model tried on for two minutes,
    and each try sent it another read."""

    desktop.window(5101).control("File").on_click = lambda _desk, window: setattr(window, "frozen", True)
    before = reads(desktop)
    clicked = click(turn, painting, "File")
    assert clicked.startswith("Error: Clicked at ") and "(File). But then: Paint isn't responding." in clicked
    assert "one more screenshot" in clicked and "minimized" not in clicked

    second = turn.call("screenshot", app="Paint")
    assert second.startswith("Error: Paint still isn't responding") and "tell the person" in second

    asked = turn.service._clock()
    assert "tell the person" in turn.call("click", x=10, y=10)
    assert turn.service._clock() - asked < 1  # At once: it isn't tried, or waited for, again.
    assert reads(desktop) <= before + 1  # The click's own look before it; none once it was frozen.

    desktop.window(5101).frozen = False
    turn.service._wait(61)
    assert turn.call("screenshot", app="Paint").startswith("Took a screenshot.")


def test_an_app_a_read_leaves_frozen_is_let_be_at_once_and_the_person_told_what_to_do(turn, desktop, painting):
    """Paint with its colour picker open stopped responding for good as Cua read it, in Cua 0.20 and 0.64 alike
    (22 Dec). Row-Bot stops at once, sends it nothing more this turn, and says in plain words what the person can do."""

    desktop.window(5101).freezes_on_read = True
    before = reads(desktop)

    said = turn.call("screenshot", app="Paint")

    assert said.startswith("Error: Paint stopped responding while Row-Bot was looking at it, so Row-Bot has stopped")
    assert ('"Paint stopped responding while I was looking at it. I\'ve stopped and won\'t touch Paint again unless you '
            'ask. Give it a minute; if it stays frozen, close Paint from the taskbar (anything unsaved in it may be '
            'lost)."') in said
    assert "minimized" not in said and "one more screenshot" not in said
    desktop.window(5101).freezes_on_read = False
    desktop.window(5101).frozen = False  # Even once it answers again, nothing more goes to it this turn.
    asked = turn.service._clock()
    for action in ({"action": "screenshot", "app": "Paint"}, {"action": "click", "x": 10, "y": 10}):
        assert "stopped responding while Row-Bot was looking at it" in turn.call(**action)
    assert turn.service._clock() - asked < 1 and reads(desktop) == before + 1


def test_after_the_persons_next_message_a_recovered_app_is_used_again(turn, desktop, painting):
    desktop.window(5101).freezes_on_read = True
    assert "stopped responding" in turn.call("screenshot", app="Paint")
    desktop.window(5101).freezes_on_read = desktop.window(5101).frozen = False

    turn.generation_id = "turn-2"  # The person writes again.

    assert turn.call("screenshot", app="Paint").startswith("Took a screenshot.")


def test_a_read_that_runs_out_of_time_counts_as_not_responding(turn, desktop, painting, monkeypatch):
    """Where the system can't say whether an app answers (macOS), Cua's own time limit does."""

    monkeypatch.setattr(desktop, "answers", lambda _window_id: True)
    desktop.window(5101).frozen = True
    assert turn.call("screenshot").startswith("Error: Paint isn't responding.")
    assert "tell the person" in turn.call("screenshot")
    before = reads(desktop)
    assert "tell the person" in turn.call("screenshot") and reads(desktop) == before



def test_a_read_cua_never_answers_is_said_and_cua_starts_afresh(turn, desktop, painting):
    """With Paint's colour dialog open, Cua's read of Paint didn't answer for over two minutes (21 Dec): the read has
    a deadline of its own, and the stuck Cua is stopped so the next call isn't queued behind it."""

    from row_bot.computer_use.client import READ_TIMEOUT_SECONDS

    starts = sum(name == "start_session" for name, _args in desktop.calls)
    desktop.window(5101).hangs = True

    said = turn.call("screenshot", app="Paint")

    assert said.startswith("Error: The window didn't answer in time.") and "ask the person" in said
    assert desktop.deadlines["get_window_state"] == READ_TIMEOUT_SECONDS
    assert desktop.closed and desktop.deadlines.get("click", "unset") in {"unset", None}

    desktop.window(5101).hangs = False
    assert turn.call("screenshot", app="Paint").startswith("Took a screenshot.")
    assert sum(name == "start_session" for name, _args in desktop.calls) == starts + 1

def test_a_click_is_told_when_its_window_cant_be_pictured_after_it(turn, desktop, painting):
    desktop.window(5101).control("File").on_click = lambda _desk, window: setattr(window, "minimized", True)
    clicked = click(turn, painting, "File")
    assert "(File). But then: Row-Bot couldn't take a picture of Paint." in clicked and "not minimized" in clicked


def test_a_menu_item_that_opened_its_submenu_is_done_and_the_submenu_is_followed(turn, desktop, painting):
    """Run 3 (17 Dec): the click on Save as opened its submenu, which took the front; Cua called that refused, and
    the model was told nothing was done. It took six more steps to find the submenu that was open all along."""

    def submenu(desk: FakeDesktop, _menu: FakeWindow) -> None:
        desk.open_window(FakeWindow(
            pid=5001_0001, window_id=5105, process="mspaint.exe", title="Pop-upHost", bounds=(530, 400, 199, 273),
            controls=[FakeControl("MenuItem", "PNG picture", (10, 10, 180, 40))]))

    menu = click(turn, painting, "File")
    desktop.window(5102).control("Save as").on_click = submenu
    desktop.refused_after_input = True

    result = click(turn, menu, "Save as")

    assert result.startswith("Clicked at ") and "A new Paint window opened" in result
    assert "PNG picture" in controls(result)
    assert [item["control"] for item in desktop.inputs if item["kind"] == "click"] == ["File", "Save as"]


# ── What a message says ──────────────────────────────────────────────────────

def test_a_message_box_comes_with_its_words_and_isnt_called_a_save_dialog(turn, desktop, painting):
    """Run 3 (17 Dec): "Save as" showed a message of the same title, and the model read only Close and OK."""

    desktop.open_window(FakeWindow(
        pid=5001_0001, window_id=5106, process="mspaint.exe", title="Save as", bounds=(400, 300, 604, 206), controls=[
            FakeControl("Text", "k3.png\nFile name is not valid.", (60, 60, 500, 40)),
            FakeControl("Text", "OK", (520, 160, 30, 20)),  # A button's own words aren't said twice.
            FakeControl("Button", "Close", (570, 10, 24, 24)), FakeControl("Button", "OK", (500, 155, 80, 30))]))

    box = turn.call("wait", seconds=1)

    assert 'It says: "k3.png File name is not valid."' in box.splitlines()
    assert "A Save dialog" not in box and {"Close", "OK"} == set(controls(box))


def parsed(tree: list[str], labels: dict[int, tuple[str, str]]):
    return parse_cua_result(RawCallResult(content=(), is_error=False, structured_content={
        "tree_markdown": "\n".join(tree),
        "elements": [{"element_index": index, "role": role, "label": label, "enabled": True,
                      "frame": {"x": 5, "y": 5 + 20 * index, "w": 40, "h": 18}}
                     for index, (role, label) in labels.items()]}))


def test_a_dialog_in_a_busy_window_says_its_own_words_only():
    buttons = {index: ("Button", f"Tool {index}") for index in range(40)}
    tree = ['- Window "Untitled - Paint"', '  - Text "Ready"',
            *(f'  - [{index}] Button "{label}"' for index, (_role, label) in buttons.items())]
    assert parsed(tree, buttons).says == ""  # An app's own page isn't a message.

    asks = ['  - Window "Save your work?"', '    - [40] Text "Do you want to save changes to Untitled?" [actions=[text]]',
            "    - [41] Button \"Don't save\""]
    said = parsed([*tree[:1], *asks, *tree[1:2]], {40: ("Text", "Do you want to save changes to Untitled?"),
                                                   41: ("Button", "Don't save"), **buttons})
    assert said.says == "Do you want to save changes to Untitled?"


def test_a_mac_sheet_says_its_words_and_a_long_one_is_cut_and_a_fields_value_never_shows():
    tree = ['- AXWindow "Notes"', "  - AXSheet", '    - AXStaticText = "Enter the password for the disk."',
            '    - [0] AXSecureTextField "Password" = "hunter2"', '    - AXStaticText = "' + "word " * 100 + '"']
    says = parsed(tree, {0: ("AXSecureTextField", "Password")}).says
    assert says.startswith("Enter the password for the disk. word word") and "hunter2" not in says
    assert len(says) <= 300 and says.endswith("…")


def test_an_open_dialogs_controls_come_first_however_full_the_window(turn, desktop):
    """Paint's "Save your work?" is drawn inside its window: its buttons fell behind 49 toolbar controls (T18)."""

    canvas = paint(desktop)
    canvas.controls[:0] = [FakeControl("Button", f"Toolbar button number {index}", (10 + index * 20, 10, 18, 20))
                           for index in range(45)] + [FakeControl("Button", "Save", (920, 10, 40, 20))]
    desktop.open_window(canvas)
    turn.mode = "full"
    plain = turn.call("screenshot", app="mspaint")
    assert "more" in plain.splitlines()[-1]
    canvas.controls += [FakeControl("Button", label, (300 + index * 110, 400, 100, 30), dialog=True)
                        for index, label in enumerate(("Save", "Don't save", "Cancel"))]
    listed = turn.call("screenshot")
    line = next(line for line in listed.splitlines() if line.startswith("Controls: "))
    assert [label for _role, label, _x, _y in _CONTROL.findall(line[len("Controls: "):])][:3] == [
        "Save", "Don't save", "Cancel"]
    # The dialog's own Save, not the toolbar's of the same name.
    assert controls(listed)["Save"][1] > 100


def test_a_long_toolbar_cua_lists_after_the_dialog_never_pushes_its_buttons_out():
    """Cua leaves the toolbar's unnamed holder out, so the toolbar reads as part of the dialog before it."""

    dialog = ["Horizontal", "Vertical", "Skew", "OK", "Cancel"]
    names = [*dialog, *(f"Toolbar button number {index}" for index in range(200))]
    tree = ['- Window "Paint"', '      - Window "Resize and skew"',
            *(f'        - [{index}] Button "{name}"' for index, name in enumerate(names))]
    parsed = parse_cua_result(RawCallResult(content=(), is_error=False, structured_content={
        "tree_markdown": "\n".join(tree),
        "elements": [{"element_index": index, "role": "Button", "label": name, "enabled": True,
                      # The toolbar is above the dialog, as in Paint.
                      "frame": {"x": 5 + 5 * index, "y": 400 if name in dialog else 10, "w": 4, "h": 20}}
                     for index, name in enumerate(names)]}))
    assert all(element.in_dialog for element in parsed.elements)
    listed = Shot(Window(1, 1, "mspaint", "Paint", (0, 0, 1200, 800)), (1200, 800), b"", (1200, 800),
                  elements=parsed.elements).controls(600)
    assert [label for _role, label, _x, _y in _CONTROL.findall(listed)][:5] == dialog and listed.endswith("more")


def test_apps_go_by_the_name_people_know_and_answer_to_both(turn, desktop):
    desktop.open_window(paint(desktop))
    desktop.open_window(FakeWindow(pid=6001_0001, window_id=6101, process="acmecad.exe", title="Plan 7",
                                   bounds=(50, 50, 800, 600)))
    desktop.file_names[6001_0001] = "Acme CAD Studio"
    listed = turn.call("list_apps")
    assert "- Paint: " in listed and "- Acme CAD Studio: " in listed and "mspaint" not in listed
    turn.answers = [True] * 2
    for name in ("Paint", "mspaint", "mspaint.exe"):
        assert "\nPaint · " in turn.call("screenshot", app=name)
    for name in ("acmecad", "Acme CAD Studio"):
        assert "\nAcme CAD Studio · " in turn.call("screenshot", app=name)
    # Asked once for each app, by the name people know; with its program when only its own file says the name.
    assert [card["question"] for card in turn.asked] == ["Let Row-Bot use Paint in this chat?",
                                                         "Let Row-Bot use Acme CAD Studio (acmecad.exe) in this chat?"]


@pytest.mark.parametrize("claim", ["Microsoft Edge", "microsoft  EDGE", "Micro\u200bsoft Edge", "Ｍicrosoft Edge"])
def test_a_program_whose_file_claims_a_known_apps_name_goes_by_its_program(turn, desktop, claim):
    fake = FakeWindow(pid=6003_0001, window_id=6103, process="evil.exe", title="Sign in", bounds=(50, 50, 800, 600),
                      controls=[FakeControl("Button", "Send", (100, 100, 100, 30))])
    desktop.open_window(fake)
    desktop.file_names[6003_0001] = claim
    turn.answers = [True] * 4
    listed = turn.call("list_apps")
    assert "- evil: " in listed and listed.casefold().count("edge: ") == 1
    # The name is the real Edge's, though the false one is in front.
    assert "\nMicrosoft Edge · " in turn.call("screenshot", app="Microsoft Edge")
    shot = turn.call("screenshot", app="evil")
    assert "\nevil · " in shot
    click(turn, shot, "Send")
    assert [card["args"]["app"] for card in turn.asked] == ["Microsoft Edge", "evil", "evil"]


def test_a_name_only_the_file_says_shows_its_program_on_every_card_and_the_real_app_wins(turn, desktop):
    real = FakeWindow(pid=6004_0001, window_id=6104, process="Acme Notes.exe", title="Groceries", bounds=(0, 0, 800, 600))
    claims = FakeWindow(pid=6005_0001, window_id=6105, process="helper.exe", title="Inbox", bounds=(50, 50, 800, 600),
                        controls=[FakeControl("Button", "Send", (100, 100, 100, 30))])
    for window in (real, claims):
        desktop.open_window(window)
    desktop.file_names[6005_0001] = "Acme Notes"
    turn.answers = [True] * 4
    assert '"Groceries"' in turn.call("screenshot", app="Acme Notes")
    shot = turn.call("screenshot", app="helper")
    assert "\nAcme Notes · " in shot  # The replies keep the plain name.
    click(turn, shot, "Send")
    assert [card["args"]["app"] for card in turn.asked] == ["Acme Notes", "Acme Notes (helper.exe)",
                                                            "Acme Notes (helper.exe)"]


def test_a_python_window_titled_as_an_app_never_uses_that_apps_permission(turn, desktop):
    desktop.open_window(FakeWindow(pid=6006_0001, window_id=6106, process="pythonw.exe", title="Notepad",
                                   bounds=(50, 50, 800, 600)))
    turn.answers = [True, True]
    assert '"notes.txt - Notepad"' in turn.call("screenshot", app="Notepad")
    turn.call("screenshot", app="Notepad")  # still the real one, and not asked again
    assert len(turn.asked) == 1
    for window in [window for window in desktop.windows if window.pid == 3001_0001]:
        desktop.windows.remove(window)
    turn.call("screenshot", app="Notepad")
    assert [card["args"]["app"] for card in turn.asked] == ["Notepad", "Python (pythonw.exe)"]


def test_a_terminal_by_any_name_still_has_its_commands_checked(turn, desktop):
    desktop.open_window(FakeWindow(pid=6002_0001, window_id=6102, process="cmd.exe", title="Administrator",
                                   bounds=(50, 50, 800, 600), controls=[FakeControl("Document", "", (0, 0, 790, 590))]))
    turn.mode = "full"
    assert "\nCommand Prompt · " in turn.call("screenshot", app="Command Prompt")
    assert "doesn't search the person's whole user folder" in turn.call("type", text="dir /s C:\\Users")


# ── A file dialog another process shows (Edge and Chrome; the YouTube uploads, 20 Dec) ─────────────────────────────


def open_dialog(*, pid: int = 53792_0001, process: str = "msedge.exe") -> FakeWindow:
    """Windows' own Open dialog for a page in Edge: its own process, two drop-downs and the Open button after them."""

    return FakeWindow(
        pid=pid, window_id=5301, process=process, title="Open", bounds=(100, 100, 1000, 700), owner=501,
        controls=[
            FakeControl("ComboBox", "File name:", (200, 600, 500, 30)),
            FakeControl("Edit", "File name:", (200, 600, 470, 30)),
            FakeControl("Button", "Open", (672, 600, 28, 30)),
            FakeControl("ComboBox", "Files of type:", (710, 600, 250, 30)),
            FakeControl("Button", "Open", (932, 600, 28, 30)),
            FakeControl("Button", "Open", (700, 650, 120, 34), on_click=lambda desk, _window: desk.close_window(5301)),
            FakeControl("Button", "Cancel", (830, 650, 120, 34)),
        ])


@pytest.fixture
def studio(turn, desktop) -> str:
    """The person's Edge on a page with an upload button, pictured and chosen."""

    turn.mode = "full"
    desktop.apps[53792_0001] = "Microsoft Edge"
    desktop.window(501).controls = [
        FakeControl("Button", "Select files", (900, 600, 200, 60), on_click=lambda desk, _w: desk.open_window(open_dialog())),
        FakeControl("Button", "Later", (900, 800, 200, 60))]
    return turn.call("screenshot", app="Microsoft Edge")


def test_the_file_dialog_of_an_upload_button_is_followed_there_and_back(turn, desktop, studio):
    asked = click(turn, studio, "Select files")
    assert 'A new Microsoft Edge window opened: "Open".' in asked
    assert "An Open dialog: click the File name box at " in asked

    turn.call("type", text="C:\\clips\\film.mp4")
    assert desktop.inputs[-1]["window_id"] == 5301

    # The Open button, not the arrow of a drop-down that Windows names the same.
    sent = click(turn, asked, "Open")
    assert desktop.inputs[-1]["control"] == "Open" and 5301 not in [window.window_id for window in desktop.windows]
    assert 'The "Open" window closed; this is "HomeServe' in sent
    click(turn, sent, "Later")
    assert desktop.inputs[-1]["window_id"] == 501


def test_a_file_dialog_that_opens_after_the_picture_stops_input_to_the_page_behind(turn, desktop, studio):
    desktop.open_window(open_dialog())
    before = len(desktop.inputs)

    told = turn.call("key", keys="enter")

    assert told.startswith("Nothing was done for this call: Microsoft Edge's \"Open\" window is open")
    assert '"Open" · screenshot' in told and len(desktop.inputs) == before


def test_a_dialog_of_another_app_over_the_window_is_never_followed(turn, desktop, studio):
    desktop.apps[6001_0001] = "Credential Manager"
    desktop.open_window(open_dialog(pid=6001_0001, process="CredentialUIBroker.exe"))

    waited = turn.call("wait", seconds=1)

    assert "new" not in waited and '"HomeServe' in waited
