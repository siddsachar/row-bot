"""Computer use task suite on a fake desktop (N12-B): what went wrong on 22 Oct, and what replaces it.

Each test drives the ``computer`` tool as the agent does: it reads the
controls and their positions from the previous result and clicks there. The
fake Cua Driver maps those points to the screen as the real one does, so a
click that lands on the right control proves the whole chain: the model's
picture → Cua's picture → the screen (DPI and a monitor left of the main one
included).

| 22 Oct | Here |
|---|---|
| 1. "verdict: take over" after every click that worked | ``test_the_homeserve_claim…`` |
| 2. The model never saw the screen | ``test_a_model_that_sees_images_gets_the_window_after_each_action`` |
| 3. Background synthetic events | ``test_actions_are_real_input_on_the_window_brought_to_the_front`` |
| 4. 5–12 KB of policy prose and tokens | ``test_results_are_under_a_kilobyte…`` |
| 5. ``list_apps`` listed 100+ processes | ``test_list_apps_lists_windows_with_their_titles…`` |
| 9. "Please select Leak" | ``test_the_homeserve_claim…`` (no card but the first use and the payment) |
"""

from __future__ import annotations

import base64
import io
import platform
import re

import pytest

from row_bot.application import approval_grants
from row_bot.computer_use.readiness import CuaReadiness, ReadinessCode
from tests.fixtures.fake_desktop import FakeBar, FakeControl, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]

_CONTROL = re.compile(r'(?:^|; )(?:\[\d+\] )?([a-z ]+) "([^"]+)" (\d+),(\d+)')


def controls(result: str) -> dict[str, tuple[int, int]]:
    """The controls a result lists: {label: (x, y)} in the latest screenshot."""

    line = next(line for line in result.splitlines() if line.startswith("Controls: "))
    return {label: (int(x), int(y)) for _role, label, x, y in _CONTROL.findall(line[len("Controls: "):])}


def click(turn: Turn, result: str, label: str, **named: str) -> str:
    x, y = controls(result)[label]
    return turn.call("click", x=x, y=y, **named)


def questions_asked(turn: Turn) -> list[str]:
    return [card.get("question") or card["questions"][0]["question"] for card in turn.asked]


# ── The 22 Oct journey ───────────────────────────────────────────────────────


def test_the_homeserve_claim_runs_click_after_click_and_asks_only_to_use_edge_and_to_pay(turn, desktop):
    turn.answers = [True, True]

    steps = [turn.call("list_apps")]
    steps.append(turn.call("screenshot", app="Microsoft Edge"))
    steps.append(click(turn, steps[-1], "What am I covered for?"))
    steps.append(click(turn, steps[-1], "Make a claim"))
    steps.append(click(turn, steps[-1], "Leak"))
    steps.append(click(turn, steps[-1], "Postcode"))
    steps.append(turn.call("type", text="SW1A 1AA"))
    steps.append(click(turn, steps[-1], "Confirm and pay £60"))

    # Every click landed on its control, as real input on Edge in front.
    assert [entry["control"] for entry in desktop.inputs if entry["kind"] == "click"] == [
        "What am I covered for?", "Make a claim", "Leak", "Postcode", "Confirm and pay £60"]
    assert desktop.window(501).control("Postcode").value == "SW1A 1AA"
    # Only Row-Bot's first use of Edge and the payment asked; nothing handed a click back to the person.
    assert questions_asked(turn) == ["Let Row-Bot use Microsoft Edge in this chat?", "Pay in Microsoft Edge?"]
    assert turn.asked[1]["description"] == (
        'Row-Bot will click "Confirm and pay £60" in Microsoft Edge ("HomeServe – Make a claim"). '
        "This can charge you.\nOnly you can approve payments.")
    for result in steps[2:]:
        lowered = result.casefold()
        assert "take over" not in lowered and "verdict" not in lowered and "please" not in lowered
    # Each action says what it did and shows the page it led to.
    assert steps[2].startswith("Clicked at ") and "(What am I covered for?)" in steps[2].splitlines()[0]
    assert '"HomeServe – What am I covered for? - Microsoft Edge"' in steps[2]
    assert steps[6].splitlines()[0] == "Typed 8 characters."
    assert len(steps) == 8


def test_a_click_maps_to_the_right_screen_point_on_any_monitor_and_scale(turn, desktop):
    turn.mode = "full"
    for app, window_id in (("Microsoft Edge", 501), ("Notepad", 701), ("Calculator", 801)):
        result = turn.call("screenshot", app=app)
        window = desktop.window(window_id)
        for label, (x, y) in controls(result).items():
            control = window.control(label)
            if control.on_click is not None:
                continue  # A click that changes the page is the journey's test.
            turn.call("click", x=x, y=y)
            landed = desktop.inputs[-1]
            expected = window.screen_point(control.centre())
            assert landed["control"] == label and landed["window_id"] == window_id
            assert abs(landed["screen"][0] - expected[0]) <= 2 and abs(landed["screen"][1] - expected[1]) <= 2
    # Edge sits on a monitor left of the main one, at a high resolution: its picture was scaled twice.
    assert desktop.window(501).bounds[0] < 0 and desktop.ratios[2501_0001] > 1.5


def smoke_notes(left: int) -> FakeWindow:
    """The real-driver smoke's Tk window as Cua 0.20.0 pictured it on a 150 % display (22 Oct).

    The app is DPI-unaware, so Windows stretches it: its frame on screen is 632×438 physical pixels, but it
    drew itself at two thirds of that in the top-left corner of Cua's 630×436 picture, the Count button at
    (20, 100), and Cua sends a picture point to the frame's origin + 1 + the point, 1:1. Count really is at
    (288, 392)–(528, 476) on the main monitor, where a click there before the fix never reached it.
    """

    return FakeWindow(pid=5101_0001, window_id=1101, process="python.exe", title="Smoke Notes",
                      bounds=(left, 240, 632, 438), window_dpi=96, monitor_dpi=144, border=(11, 0),
                      controls=[FakeControl("Button", "Count", (20, 100, 160, 56), colour=(255, 0, 255)),
                                FakeControl("Edit", "Notes", (20, 190, 300, 40), colour=(0, 255, 255))])


def _by_eye(picture: bytes, colour: tuple[int, int, int]) -> tuple[int, int]:
    """The middle of the patch of *colour* in the model's picture: where a model looking at it would aim."""

    from PIL import Image

    with Image.open(io.BytesIO(picture)) as image:
        rgb = image.convert("RGB")
        points = [(x, y) for y in range(rgb.height) for x in range(rgb.width)
                  if all(abs(a - b) < 40 for a, b in zip(rgb.getpixel((x, y)), colour))]
    xs, ys = [x for x, _y in points], [y for _x, y in points]
    return (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2


@pytest.mark.parametrize("left", [251, 3840 + 251], ids=["main-monitor", "second-monitor"])
def test_a_click_lands_on_a_window_windows_stretches_for_a_150_percent_display(turn, desktop, left):
    turn.mode = "full"
    desktop.windows.append(smoke_notes(left))

    result = turn.call("screenshot", app="Smoke Notes")
    # The model sees the window as it drew itself, not the black rest of Cua's picture.
    assert "screenshot 416×291" in result
    picture = turn.service.latest().image
    from PIL import Image

    with Image.open(io.BytesIO(picture)) as image:
        assert image.convert("L").getpixel((image.width - 3, image.height - 3)) > 200

    # By the controls list (the window's accessibility tree, in screen pixels) and by eye (its colours).
    x, y = controls(result)["Count"]
    assert turn.call("click", x=x, y=y).startswith(f"Clicked at {x},{y} (Count).")
    by_eye = _by_eye(picture, (0, 255, 255))
    assert turn.call("click", x=by_eye[0], y=by_eye[1]).startswith(f"Clicked at {by_eye[0]},{by_eye[1]} (Notes).")
    landed = [entry for entry in desktop.inputs if entry["kind"] == "click"]
    assert [entry["control"] for entry in landed] == ["Count", "Notes"]
    # Where the window really drew Count on screen, on either monitor.
    count_x, count_y = landed[0]["screen"]
    assert left + 37 <= count_x < left + 277 and 392 <= count_y < 476


def test_a_click_is_done_where_cua_says_it_clicked_though_it_puts_the_pointer_back(turn, desktop):
    """Cua 0.64 clicks and puts the pointer back where the person left it: the click still counts as done."""
    turn.mode = "full"
    result = turn.call("screenshot", app="Calculator")
    desktop.pointer = (5, 5)

    x, y = controls(result)["Seven"]
    clicked = turn.call("click", x=x, y=y)

    assert clicked.startswith(f"Clicked at {x},{y} (Seven)."), clicked
    assert [entry["control"] for entry in desktop.inputs if entry["kind"] == "click"] == ["Seven"]
    assert desktop.pointer == (5, 5)


def test_a_click_that_lands_away_from_its_aim_says_so_and_not_that_it_clicked(turn, desktop):
    turn.mode = "full"
    result = turn.call("screenshot", app="Calculator")
    desktop.pointer_drift = (40, 0)  # Cua clicked somewhere else than Row-Bot aimed, and put the pointer back.

    x, y = controls(result)["Seven"]
    clicked = turn.call("click", x=x, y=y)

    assert clicked.startswith("Error: Cua Driver clicked at ") and "so the click may have landed somewhere else" in clicked
    assert "Clicked" not in clicked
    assert clicked.endswith("Fix: Take a screenshot to see what happened before going on.")


def _notepad_text(turn: Turn, desktop) -> tuple[int, int]:
    """Where Notepad's text is in the latest picture (a document isn't in the controls list)."""

    window = desktop.window(701)
    return turn.service.latest().from_screen(*window.screen_point(window.control("Text editor").centre()))


def test_typing_says_what_the_field_shows_not_only_that_keys_were_sent(turn, desktop):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    turn.call("click", x=x, y=y)
    assert turn.call("type", text="1 2 3").splitlines()[0] == "Typed 5 characters."

    # The app took the keys wrongly (raw characters to a XAML editor): Cua still says it typed them.
    desktop.garble = lambda text: text.replace(" ", "")[::2]
    garbled = turn.call("type", text=" 4 5 6 7 8 9")
    assert garbled.startswith("Error: Typed 12 characters, but the field shows something else")
    assert garbled.endswith("Fix: Take a screenshot to see what the field holds, then put it right before going on.")

    # A window that shows no field with its words: Row-Bot can't tell, and says so.
    desktop.garble = None
    turn.call("screenshot", app="Calculator")
    unread = turn.call("type", text="7")
    assert unread.splitlines()[0] == ("Typed 1 characters. Row-Bot couldn't read the field back, so check the "
                                      "picture to see that the words are there.")


@pytest.mark.parametrize(("class_name", "said"), [
    ("SysListView32", "But a list had the keyboard, not a text box, so nothing was written: letters there only pick an "
                      "item, and Enter would open it. Open the text box first, then type."),
    # File Explorer's list, or a search box that Windows draws there without a window of its own: never a firm no.
    ("DirectUIHWND", "But a list seems to have the keyboard, not a text box, so probably nothing was written: check the "
                     "picture. If the words aren't there, don't press Enter, which could open an item: open the text "
                     "box first, then type."),
])
def test_typing_with_a_list_in_front_says_nothing_was_written(turn, desktop, monkeypatch, class_name, said):
    """The gate's T1, 25 Dec: no rename box had opened, the letters only picked a file, the answer said they were
    typed, and Enter then opened the file."""

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    turn.mode = "full"
    files = FakeWindow(pid=9004_0001, window_id=9104, process="explorer.exe", title="folder - File Explorer",
                       bounds=(100, 100, 900, 700))
    report = FakeControl("ListItem", "report.txt", (100, 200, 400, 30), class_name=class_name)
    files.controls = [FakeControl("List", "Items View", (100, 150, 600, 400)), report]
    desktop.apps[9004_0001] = "File Explorer"
    desktop.open_window(files)
    shown = turn.call("screenshot", app="File Explorer")
    assert "folder - File Explorer" in shown
    desktop.focused = report
    missed = turn.call("type", text="report-2026").splitlines()[0]
    assert missed == f"Typed 11 characters. {said}"

    # The rename box is open: a text box of its own, and nothing to warn about.
    box = FakeControl("Edit", "report.txt", (100, 200, 400, 30), class_name="Edit")
    files.controls.append(box)
    turn.call("screenshot", app="File Explorer")
    desktop.focused = box
    assert turn.call("type", text="report-2026").splitlines()[0] == "Typed 11 characters."


def test_words_a_long_document_already_held_are_no_proof_that_they_were_typed(turn, desktop):
    turn.mode = "full"
    desktop.window(701).control("Text editor").value = "Dear all, " * 300
    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    turn.call("click", x=x, y=y)
    assert turn.call("type", text="Best wishes").splitlines()[0] == "Typed 11 characters."

    desktop.garble = lambda _keys: ""  # The app drops every key.
    assert "couldn't read the field back" in turn.call("type", text="Dear all")


def test_a_busy_app_still_taking_the_keys_isnt_read_back_as_something_else(turn, desktop):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    turn.call("click", x=x, y=y)
    text = ("We walk through the \u201cbefore and after\u201d.\n\nGuide: https://example.com/guide?part=2\n\n"
            "Thanks! #garden #DIY")

    # The app takes the queued keys at its own pace: the first read finds only part of them.
    desktop.slow_keys = 40
    typed = turn.call("type", text=text)

    assert typed.splitlines()[0] == f"Typed {len(text)} characters."
    assert desktop.window(701).control("Text editor").value == text
    # One so slow it is still taking them when Row-Bot stops reading: not an error, which would get the words typed
    # twice.
    desktop.slow_keys = 1
    slower = turn.call("type", text=" " + "x" * 40)
    assert slower.splitlines()[0] == ("Typed 41 characters. The app was still taking the keys when Row-Bot last read "
                                      "the field, so take a screenshot to see that all the words are there before "
                                      "going on.")
    desktop.slow_keys = 1_000  # It catches up.
    # Keys the app dropped stay an error once the field has stopped changing.
    desktop.garble = lambda keys: keys[::2]
    assert turn.call("type", text=" and more words").startswith("Error: Typed 15 characters, but the field shows "
                                                                 "something else")


def test_real_mouse_input_never_lands_in_a_window_over_the_app(turn, desktop):
    from tests.fixtures.fake_desktop import FakeWindow

    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    calculator = desktop.window(801)
    # An always-on-top window over Notepad's text and Calculator's Seven.
    over = FakeWindow(pid=7001_0001, window_id=990, process="Teams.exe", title="Call", bounds=(150, 250, 1400, 400))
    desktop.windows.append(over)
    desktop.apps[7001_0001] = "Teams"
    desktop.overlays.append((over.window_id, over.pid, over.bounds))
    x, y = _notepad_text(turn, desktop)

    refused = [turn.call("drag", x=x, y=y, to_x=x + 100, to_y=y + 60), turn.call("click", x=x, y=y),
               turn.call("double_click", x=x, y=y)]

    for result in refused:
        assert result.startswith("Error: A Teams window is over that point, in front of Notepad, so the mouse would "
                                 "land on it. Nothing was done.")
    assert desktop.inputs == []
    # Below the window in the way, the same drag goes through.
    assert turn.call("drag", x=x, y=y + 200, to_x=x + 100, to_y=y + 260).startswith("Dragged from")
    # A button is invoked through UI Automation, not the mouse: the window over it doesn't matter.
    seven = turn.call("screenshot", app="Calculator")
    assert calculator.screen_point(calculator.control("Seven").centre())[1] < 650
    assert click(turn, seven, "Seven").startswith("Clicked")


def test_a_drag_is_real_mouse_input_and_done_only_when_the_pointer_ends_where_it_aimed(turn, desktop):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)

    assert turn.call("drag", x=x, y=y, to_x=x + 100, to_y=y + 60).startswith(f"Dragged from {x},{y} to ")
    drag = desktop.inputs[-1]
    assert (drag["kind"], drag["window_id"], drag["delivery"]) == ("drag", 701, "real")
    assert "drag" not in [name for name, _args in desktop.calls]  # Not Cua's drag, which Paint never sees.

    desktop.pointer_drift = (40, 0)  # The pointer ended somewhere else: the drag isn't said to be done.
    moved = turn.call("drag", x=x, y=y, to_x=x + 100, to_y=y + 60)
    assert moved.startswith("Error: Windows didn't take the whole drag: the pointer ended at ")
    assert "Dragged" not in moved


def test_typing_is_real_keys_into_the_app_in_front_and_a_terminal_keeps_the_drivers_typing(turn, desktop):
    turn.mode = "full"
    mail = turn.call("screenshot", app="Mail")
    click(turn, mail, "Email address")
    assert turn.call("type", text="me@example.com").splitlines()[0] == "Typed 14 characters."
    assert desktop.inputs[-1] == {"kind": "type", "window_id": 601, "delivery": "real"}
    assert desktop.window(601).control("Email address").value == "me@example.com"

    # Another window took the front since: no real keys go to it; Cua types into the app's window.
    desktop.foreground = lambda: (999, 9999_0001)
    click(turn, mail, "Message")
    turn.call("type", text="Hi")
    assert desktop.inputs[-1]["delivery"] == "foreground"

    del desktop.foreground
    turn.call("screenshot", app="Terminal")
    turn.call("type", text="git status")
    assert desktop.inputs[-1] == {"kind": "type", "window_id": 905, "delivery": "foreground"}
    assert [text for _window, text in desktop.typed] == ["me@example.com", "Hi", "git status"]


def test_typing_stops_at_once_when_another_window_takes_the_keyboard(turn, desktop):
    turn.mode = "full"
    mail = turn.call("screenshot", app="Mail")
    click(turn, mail, "Message")
    desktop.switch_front = (1, 701)  # Notepad comes to the front after the first batch of keys.
    words = "Thanks for the photos from the weekend, see you soon"

    stopped = turn.call("type", text=words)

    assert stopped.startswith("Error: Stopped typing: Notepad took the keyboard. Mail has the first 16 of 52 characters.")
    assert desktop.window(601).control("Message").value == words[:16]
    # Not one key after the switch: Notepad got nothing.
    assert [(window, text) for window, text in desktop.typed] == [(601, words[:16])]
    assert desktop.window(701).control("Text editor").value == ""


@pytest.mark.parametrize("words", ["Thanks for the photos from the weekend, see you soon", "See you at ten!!"])
def test_typing_says_how_much_arrived_when_a_window_takes_the_keyboard_inside_a_batch(turn, desktop, words):
    """About 10 of 464 characters reported as typed in Paint were in the other window (N22): the last batch too."""

    turn.mode = "full"
    click(turn, turn.call("screenshot", app="Mail"), "Message")
    desktop.switch_front, desktop.stray = (1, 701), 10

    stopped = turn.call("type", text=words)

    assert desktop.window(601).control("Message").value == words[:6]
    assert stopped.startswith(
        f"Error: Stopped typing: Notepad took the keyboard. Mail has the first 6 of {len(words)} characters; the next "
        "10 went to Notepad, so tell the person.")


def test_typing_into_a_field_it_cant_read_says_what_it_doesnt_know(turn, desktop):
    turn.mode = "full"
    click(turn, turn.call("screenshot", app="Mail"), "Message")
    desktop.window(601).control("Message").role = "Canvas"
    desktop.switch_front, desktop.stray = (1, 701), 4

    stopped = turn.call("type", text="Thanks for the photos from the weekend, see you soon")

    assert "16 of 52 characters were typed, and up to the last 16 of them may have gone to Notepad." in stopped


def test_a_shortcut_cua_cant_find_in_a_newer_windows_app_is_pressed_as_real_keys(turn, desktop):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    desktop.no_shortcut = True
    assert turn.call("key", keys="ctrl+a").startswith("Pressed Ctrl+A.")
    assert desktop.inputs[-1] == {"kind": "key", "keys": ["ctrl", "a"], "window_id": 701, "delivery": "real"}
    # What Row-Bot never presses it still never presses.
    sent = len(desktop.inputs)
    assert turn.call("key", keys="win+r").startswith("Blocked: ") and len(desktop.inputs) == sent


def test_the_question_about_an_app_never_shows_another_apps_picture(turn, computer):
    """"Let Row-Bot use Test note" came with the picture of Paint, the app in use before (N21)."""

    seen: list[tuple] = []
    turn.while_asked = lambda card: seen.append((card["args"]["app"], computer.ephemeral_picture(),
                                                 computer.status_snapshot()["has_thumbnail"],
                                                 computer.status_snapshot()["app"]))
    turn.answers = [True, True]
    turn.call("screenshot", app="Mail")
    assert computer.ephemeral_picture() is not None
    turn.call("screenshot", app="Notepad")
    asked = [item for item in seen if item[0] == "Notepad"]
    assert asked and set(asked) == {("Notepad", None, False, "Notepad")}
    assert computer.ephemeral_picture() is not None and computer.status_snapshot()["app"] == "Notepad"


@pytest.mark.parametrize("ending", ["said no", "ran out of time", "turn stopped"])
def test_the_picture_is_back_after_a_question_that_wasnt_a_yes(turn, computer, ending):
    turn.answers = [True]
    turn.call("screenshot", app="Mail")
    if ending == "said no":
        turn.answers = [False]
        assert "Row-Bot won't use Notepad" in turn.call("screenshot", app="Notepad")
        assert computer.status_snapshot()["app"] == "Mail" and computer.ephemeral_picture() is not None
    else:
        turn.answers = []  # The card is up, and nobody answers it.
        with pytest.raises(AssertionError, match="Nobody answered"):
            turn.call("screenshot", app="Notepad")
        assert computer.status_snapshot()["app"] == "Notepad" and computer.ephemeral_picture() is None
        if ending == "turn stopped":
            computer.stop()
        turn.generation_id = "turn-2"
    # The next app: its own picture and name, with nothing of the question before.
    turn.answers = [True]
    turn.call("screenshot", app="Mail")
    assert computer.status_snapshot()["app"] == "Mail" and computer.status_snapshot()["has_thumbnail"]
    assert computer.ephemeral_picture() is not None
    turn.call("screenshot", app="Microsoft Edge")
    assert computer.status_snapshot()["app"] == "Microsoft Edge" and computer.ephemeral_picture() is not None


def test_an_app_in_full_screen_on_a_mac_comes_forward_by_activating_it(turn, desktop, monkeypatch):
    """Full screen has its own desktop, where Cua can't raise a window from here (T12)."""

    turn.mode = "full"
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    desktop.window(701).elsewhere = True
    assert "\nNotepad · " in turn.call("screenshot", app="Notepad")
    assert desktop.activated == [desktop.window(701).pid] and desktop.front == 701

    desktop.window(701).elsewhere, desktop.switches_space, desktop.front = True, False, 601
    sent = len(desktop.inputs)
    refused = turn.call("screenshot", app="Notepad")
    assert refused.startswith("Error: Notepad is in full screen or on another desktop, and macOS didn't switch to it")
    assert 'asking the person: "Please click Notepad in the Dock' in refused and len(desktop.inputs) == sent


def test_a_full_screen_window_comes_forward_though_its_app_has_hidden_windows_on_this_desktop(turn, desktop,
                                                                                            monkeypatch):
    """Activating the app doesn't switch desktops while it has minimized or closed-but-kept windows here; raising its
    window through Accessibility does (M1, T26 on RC11)."""

    turn.mode = "full"
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    desktop.window(701).elsewhere, desktop.switches_space, desktop.raises_window = True, False, True
    desktop.windows.append(FakeWindow(pid=desktop.window(701).pid, window_id=702, process="Notepad.exe",
                                      title="list.txt - Notepad", bounds=(300, 300, 800, 600), minimized=True))

    assert "\nNotepad · " in turn.call("screenshot", app="notes.txt")
    assert desktop.raised == [701] and desktop.activated == [] and desktop.front == 701


@pytest.fixture
def full_screen(turn, desktop, monkeypatch) -> FakeWindow:
    """Notepad in full screen on a Mac: a desktop of its own, where Cua never says it raised the window (T26)."""

    turn.mode = "full"
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    window = desktop.window(701)
    window.elsewhere = window.full_screen = True
    return window


def test_every_action_works_in_an_app_in_full_screen_on_a_mac(turn, desktop, full_screen):
    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    for action, arguments in (("click", {"x": x, "y": y}), ("type", {"text": "hello"}), ("key", {"keys": "enter"}),
                              ("scroll", {"x": x, "y": y, "scroll": "down"}),
                              ("drag", {"x": x, "y": y, "to_x": x + 60, "to_y": y + 30})):
        sent = len(desktop.inputs)
        said = turn.call(action, **arguments)
        assert not said.startswith("Error") and len(desktop.inputs) == sent + 1, (action, said)
        assert desktop.inputs[-1]["window_id"] == 701
    assert desktop.activated == [full_screen.pid]  # The desktop switched once, and nothing waited for it again.


def test_a_full_screen_window_on_screen_gets_no_input_while_another_app_is_in_front(turn, desktop, full_screen):
    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    desktop.front, sent = 601, len(desktop.inputs)
    assert turn.call("click", x=x, y=y).startswith("Error: Row-Bot couldn't bring Notepad to the front")
    assert len(desktop.inputs) == sent


def test_row_bot_goes_back_to_the_full_screen_app_when_the_person_left_its_desktop(turn, desktop, full_screen):
    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    full_screen.elsewhere, desktop.front = True, 601
    assert not turn.call("click", x=x, y=y).startswith("Error")
    assert desktop.activated == [full_screen.pid] * 2 and desktop.inputs[-1]["window_id"] == 701


def test_an_app_with_a_window_here_too_is_used_here_and_its_full_screen_document_is_named(turn, desktop, full_screen):
    """macOS doesn't switch desktops for an app that also has a window on this one (T27)."""

    here = FakeWindow(pid=full_screen.pid, window_id=702, process="Notepad.exe", title="list.txt - Notepad",
                      bounds=(300, 300, 800, 600))
    desktop.windows.append(here)
    desktop.front = 701  # First in macOS's order, though on the other desktop.
    assert '\nNotepad · "list.txt - Notepad"' in turn.call("screenshot", app="Notepad")

    refused = turn.call("screenshot", app="notes.txt")
    assert refused.startswith('Error: "notes.txt" in Notepad is in full screen or on another desktop.')
    assert 'because Notepad has "list.txt" open on this desktop too' in refused and 'app="list.txt"' in refused
    assert desktop.activated == []  # It wouldn't help, so nobody waits for it.


def test_row_bot_stays_with_its_document_though_the_app_has_another_on_this_desktop(turn, desktop, full_screen):
    """Never another document in silence: not when only the app is named again, once the person left its desktop."""

    turn.call("screenshot", app="notes.txt")
    desktop.windows.append(FakeWindow(pid=full_screen.pid, window_id=702, process="Notepad.exe",
                                      title="list.txt - Notepad", bounds=(300, 300, 800, 600)))
    full_screen.elsewhere = True
    said = turn.call("screenshot", app="Notepad")
    assert said.startswith('Error: "notes.txt" in Notepad is in full screen') and '"list.txt"' in said


def test_the_other_document_in_full_screen_is_said_when_only_the_app_was_named(turn, desktop, full_screen):
    desktop.windows.append(FakeWindow(pid=full_screen.pid, window_id=702, process="Notepad.exe",
                                      title="list.txt - Notepad", bounds=(300, 300, 800, 600)))
    said = turn.call("screenshot", app="Notepad")
    assert 'Notepad also has "notes.txt" open in full screen or on another desktop' in said
    assert 'tell the person you used "list.txt".' in said
    assert "also has" not in turn.call("screenshot", app="list.txt")  # They named the document.


def test_no_input_goes_to_a_mac_desktop_where_no_stop_shows(turn, desktop, full_screen, clock):
    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    bar, sent = FakeBar.instances[-1], len(desktop.inputs)
    bar.reach = False
    refused = turn.call("click", x=x, y=y)
    assert refused.startswith("Error: Row-Bot can't show its Stop button on the desktop Notepad is on, so nothing was")
    assert 'asking the person: "Please take Notepad out of full screen' in refused
    assert len(desktop.inputs) == sent

    # The slim bar comes by itself a moment later, and the same click goes through.
    start = clock.now

    def comes(now: float) -> None:
        bar.reach = now > start + 1

    clock.meanwhile = comes
    assert not turn.call("click", x=x, y=y).startswith("Error")
    assert len(desktop.inputs) == sent + 1


@pytest.mark.parametrize("starts_after, works", [(8.0, True), (None, False)])
def test_the_stop_bar_gets_longer_for_its_first_start_on_a_mac(turn, desktop, full_screen, clock, caplog, starts_after,
                                                              works):
    """On a busy Mac its helper needs seconds before it has looked at all: that isn't "no Stop shows here"."""

    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    bar, sent, start = FakeBar.instances[-1], len(desktop.inputs), clock.now
    bar.reach = None

    def looks(now: float) -> None:
        if starts_after is not None and now >= start + starts_after:
            bar.reach = now >= start + starts_after + 2.5  # It has looked; the bar comes 2.5 s later.

    clock.meanwhile = looks
    said = turn.call("click", x=x, y=y)
    assert len(desktop.inputs) == sent + works
    if not works:
        assert said.startswith("Error: Row-Bot's Stop button didn't start, so nothing was done.")
        assert 11.5 <= clock.now - start <= 13
        assert "the Stop bar didn't start" in caplog.text


def test_what_cua_said_of_a_window_it_did_not_raise_is_in_the_normal_log(turn, desktop, full_screen, caplog):
    """The facts only, never a title: once a run when they hold, each time they don't."""

    caplog.set_level("INFO", logger="row_bot.computer_use.service")

    def told() -> list[str]:
        return [r.getMessage().split("window: ")[1] for r in caplog.records if "didn't raise" in r.getMessage()]

    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    for _ in range(3):
        turn.call("click", x=x, y=y)
    held = "app in front True, window on screen True, window focused True, frontmost window False"
    assert told().count(held) == 1
    before = len(told())
    desktop.front = 601  # Another app is in front now.
    turn.call("click", x=x, y=y)
    assert len(told()) > before and all("app in front False" in line for line in told()[before:])


def test_a_window_that_comes_over_the_point_as_a_drag_begins_gets_no_press(turn, desktop):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    x, y = _notepad_text(turn, desktop)
    desktop.apps[7001_0001] = "Teams"
    desktop.windows.append(FakeWindow(pid=7001_0001, window_id=990, process="Teams.exe", title="Call",
                                      bounds=(150, 250, 1400, 400)))
    desktop.cover_on_press = (990, 7001_0001, (150, 250, 1400, 400))

    refused = turn.call("drag", x=x, y=y, to_x=x + 100, to_y=y + 60)

    assert refused.startswith("Error: A Teams window is over that point, in front of Notepad")
    assert [entry for entry in desktop.inputs if entry["kind"] == "drag"] == []


def test_a_model_that_sees_images_gets_the_window_after_each_action(turn, monkeypatch):
    from langchain_core.messages import AIMessage, ToolMessage
    from PIL import Image

    from row_bot.browser import model_view

    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service",
                        lambda: pytest.fail("no separate vision service"), raising=False)
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    messages = [AIMessage(content="", tool_calls=[{"id": "call-1", "name": "computer", "args": {}}]),
                ToolMessage(content=result, tool_call_id="call-1")]

    sent = model_view.with_page_picture(messages, "chat-1", model="openai/gpt-test")

    caption, picture = sent[-1].content
    assert caption["text"] == "Microsoft Edge after that action (1280×693; x,y are in this picture)."
    data = picture["image_url"]["url"]
    assert data.startswith("data:image/jpeg;base64,")
    with Image.open(io.BytesIO(base64.b64decode(data.split(",", 1)[1]))) as image:
        assert image.size == (1280, 693)
    assert "screenshot 1280×693" in result


def test_a_model_without_vision_gets_the_controls_list_alone(turn, monkeypatch):
    from langchain_core.messages import AIMessage, ToolMessage

    from row_bot.browser import model_view

    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: False)
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    messages = [AIMessage(content="", tool_calls=[{"id": "c", "name": "computer", "args": {}}]),
                ToolMessage(content=result, tool_call_id="c")]

    assert model_view.with_page_picture(messages, "chat-1", model="local/text-only") == messages
    assert "(no picture: this model reads the controls below)" in result
    assert set(controls(result)) == {"HomeServe – Your cover", "What am I covered for?", "Sign out"}


def test_actions_are_real_input_on_the_window_brought_to_the_front(turn, desktop):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    desktop.front = 701  # Another window came to the front since (a notification, a pop-up).

    click(turn, result, "Sign out")

    landed = desktop.inputs[-1]
    assert (landed["window_id"], landed["control"], landed["delivery"]) == (501, "Sign out", "foreground")
    names = [name for name, _args in desktop.calls]
    # The window first comes to the front, then the click, then the window's picture after it.
    assert names[-4:] == ["bring_to_front", "click", "list_windows", "get_window_state"]
    assert all(args.get("delivery_mode") == "foreground" for name, args in desktop.calls
               if name in {"click", "double_click", "right_click", "type_text", "press_key", "hotkey", "scroll",
                           "drag"})


def test_results_are_under_a_kilobyte_of_plain_text_without_tokens_or_policy_words(turn, desktop):
    crowded = desktop.window(701)
    crowded.controls = [FakeControl("Button", f"Button number {index}", (10 + (index % 10) * 95, 60 + (index // 10) * 30,
                                                                         90, 26)) for index in range(200)]
    turn.mode = "full"

    result = turn.call("screenshot", app="Notepad")

    assert len(result.encode("utf-8")) <= 1024
    assert re.search(r"; \d+ more$", result)
    for word in ("token", "lease", "verdict", "untrusted", "target_id", "route", "delivery"):
        assert word not in result.casefold()


def test_list_apps_lists_windows_with_their_titles_never_row_bot_or_the_shell(turn):
    listed = turn.call("list_apps")

    assert listed.splitlines() == [
        "Open windows:",
        '- Microsoft Edge: "HomeServe – Your cover - Microsoft Edge"',
        '- Notepad: "notes.txt - Notepad"',
        '- Calculator: "Calculator"',
        '- Terminal: "Windows PowerShell"',
        '- Mail: "Mail – Sign in"',
        'Use one with app="…" (the app\'s name, or words from its window\'s title).',
    ]
    assert turn.asked == []  # Listing windows asks nothing and takes no picture.


def test_an_app_is_found_by_its_name_or_words_from_its_title(turn, desktop):
    turn.mode = "full"
    assert '"notes.txt - Notepad"' in turn.call("screenshot", app="notes.txt")
    assert "Microsoft Edge" in turn.call("screenshot", app="edge")
    assert turn.call("screenshot", app="Spotify") == (
        'Error: No window of "Spotify" is open.\nFix: Call list_apps to see what\'s open, or open_app to open it.')


# ── Save dialogs (R24) ───────────────────────────────────────────────────────

def save_line(x: int, y: int) -> str:
    return (f"A Save dialog: click the File name box at {x},{y}, type the full path, then press Enter; don't browse "
            "the folder list.")


def test_a_save_as_dialog_says_to_type_the_path_and_no_other_window_does(turn, desktop):
    """11 Dec real test: four of six minutes went on browsing Save As's folder list."""

    turn.mode = "full"
    desktop.windows.append(FakeWindow(
        pid=3001_0001, window_id=702, process="Notepad.exe", title="Save As", bounds=(300, 250, 900, 600), controls=[
            FakeControl("List", "Items View", (200, 80, 680, 380)),
            FakeControl("Edit", "File name:", (120, 480, 600, 30)),
            FakeControl("Button", "Save", (640, 540, 110, 34)),
        ]))

    dialog = turn.call("screenshot", app="Save As")
    assert save_line(*controls(dialog)["File name:"]) in dialog.splitlines()
    assert "A Save dialog" not in turn.call("screenshot", app="notes.txt")
    assert "A Save dialog" not in turn.call("screenshot", app="Microsoft Edge")


def test_a_save_sheet_inside_its_apps_window_says_it_too(turn, desktop):
    """macOS: the Save sheet is part of the document's window, found by its Save As box and Save button."""

    turn.mode = "full"
    desktop.windows.append(FakeWindow(
        pid=3201_0001, window_id=1101, process="TextEdit", title="Untitled", bounds=(300, 250, 900, 600), controls=[
            FakeControl("TextField", "Save As:", (200, 40, 400, 30)),
            FakeControl("Button", "Cancel", (520, 300, 110, 34)),
            FakeControl("Button", "Save", (640, 300, 110, 34)),
        ]))

    sheet = turn.call("screenshot", app="TextEdit")
    assert save_line(*controls(sheet)["Save As:"]) in sheet.splitlines()


# ── This Row-Bot's own page (R15) ────────────────────────────────────────────

OWN_PAGE = ("Blocked: Row-Bot can't control its own window. To open something in Row-Bot, tell the person where "
            "it is.")


@pytest.fixture
def this_row_bot(monkeypatch):
    """This Row-Bot runs on port 8197, and the person reaches it remotely at rowbot.example.com."""

    monkeypatch.setattr("row_bot.computer_use.service._this_instance",
                        lambda: (8197, frozenset({"rowbot.example.com"})))


def _edge(desktop, title: str, address: str = "") -> None:
    """Edge, in front, showing *title*; its address bar shows *address* (none: it can't be read)."""

    controls = [FakeControl("Edit", "Address and search bar", (300, 4, 900, 36), value=address)] if address else []
    desktop.windows[0] = FakeWindow(pid=2501_0001, window_id=501, process="msedge.exe", title=title,
                                    bounds=(0, 40, 1400, 900),
                                    controls=[*controls, FakeControl("Button", "Storyboard", (100, 200, 200, 60)),
                                              FakeControl("Button", "Approve", (100, 400, 160, 44))])


def _clicked(desktop) -> list[str]:
    return [entry["control"] for entry in desktop.inputs if entry["kind"] == "click"]


@pytest.mark.parametrize("mode", ["approve", "full"])
def test_this_row_bots_own_page_is_refused_at_every_level(turn, desktop, this_row_bot, mode):
    """11 Dec real test: asked to open a storyboard, the model took Edge's picture of Row-Bot's own page (R15).
    From there a click could approve Row-Bot's own cards."""

    turn.mode, turn.answers = mode, [True]
    _edge(desktop, "Storyboard - Microsoft Edge", address="127.0.0.1:8197/app-v2/#/chat/1")

    assert turn.call("screenshot", app="Microsoft Edge") == OWN_PAGE
    # Nothing of it was kept to act on.
    assert turn.call("click", x=200, y=230).startswith("Error: ")
    assert desktop.inputs == []


def test_this_row_bot_through_its_remote_address_is_refused(turn, desktop, this_row_bot):
    turn.mode = "full"
    _edge(desktop, "Row-Bot - Microsoft Edge", address="rowbot.example.com/app-v2/")

    assert turn.call("screenshot", app="Microsoft Edge") == OWN_PAGE


def test_a_demo_copy_of_row_bot_on_another_port_is_driven_like_any_page(turn, desktop, this_row_bot):
    """The owner's Demo videos workflow drives a sandbox copy of Row-Bot on its own port: clicks and pictures."""

    turn.mode = "full"
    _edge(desktop, "Row-Bot - Microsoft Edge", address="127.0.0.1:57590/app-v2/#/chat/demo")

    shot = turn.call("screenshot", app="Microsoft Edge")
    assert '"Storyboard"' in shot
    click(turn, shot, "Storyboard")
    click(turn, shot, "Approve")  # The demo copy's own card, in the demo.

    assert _clicked(desktop) == ["Storyboard", "Approve"]


def test_a_row_bot_page_whose_address_cant_be_read_is_seen_but_its_cards_are_never_decided(
        turn, desktop, this_row_bot):
    turn.mode = "full"
    _edge(desktop, "Row-Bot and 2 more pages - Personal - Microsoft\u200b Edge")

    shot = turn.call("screenshot", app="Microsoft Edge")
    assert '"Storyboard"' in shot
    click(turn, shot, "Storyboard")

    assert click(turn, shot, "Approve") == OWN_PAGE
    assert turn.call("key", keys="ctrl+enter") == OWN_PAGE
    assert _clicked(desktop) == ["Storyboard"]


def test_a_demo_copys_own_window_is_an_ordinary_app_and_this_row_bots_stays_out(turn, desktop, this_row_bot):
    turn.mode = "full"
    desktop.windows.append(FakeWindow(pid=5001_0001, window_id=1201, process="Row-Bot.exe", title="Row-Bot",
                                      bounds=(100, 100, 1200, 800),
                                      controls=[FakeControl("Button", "New chat", (20, 20, 160, 40))]))
    desktop.apps[5001_0001] = "Row-Bot"
    turn.monkeypatch.setattr(turn.service, "_other_instances", lambda: {5001_0001})

    listed = turn.call("list_apps")
    assert listed.count("- Row-Bot:") == 1  # The demo copy's window; this Row-Bot's own (4001) stays out.
    shot = turn.call("screenshot", app="Row-Bot")
    click(turn, shot, "New chat")
    assert _clicked(desktop) == ["New chat"]


def test_a_page_about_row_bot_is_used_like_any_page(turn, desktop, this_row_bot):
    turn.mode = "full"
    _edge(desktop, "Row-Bot docs – Computer use - Microsoft Edge", address="https://row-bot.ai/docs/computer-use")

    assert '"Storyboard"' in turn.call("screenshot", app="Microsoft Edge")


# ── The Stop bar and the person's own input ──────────────────────────────────


def test_the_stop_bar_shows_while_row_bot_works_and_esc_ends_the_turn_at_once(turn, desktop, computer,
                                                                                stopped_turns):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    [bar] = FakeBar.instances
    assert bar.shown[-1] == "Row-Bot is using Notepad"

    bar.press("esc")

    assert stopped_turns == ["chat-1"]
    assert bar.closed and desktop.closed
    assert computer.status_snapshot()["active"] is False


def test_stop_in_the_chat_releases_the_computer_and_the_bar(turn, computer):
    from row_bot.application.client_computer_controls import stop_computer_use

    turn.mode = "full"
    turn.call("screenshot", app="Notepad")

    stop_computer_use("chat-1", computer=computer)

    assert FakeBar.instances[0].closed
    assert computer.status_snapshot()["active"] is False


def test_the_persons_input_pauses_row_bot_and_it_goes_on_by_itself_without_asking(turn, desktop, computer, clock):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    [bar] = FakeBar.instances
    bar.person_moves_the_mouse()
    clicks = len(desktop.inputs)

    assert bar.shown[-1] == "Paused while you use the computer"
    assert computer.status_snapshot()["state"] == "paused"

    went_on = click(turn, result, "Sign out")

    # No "Carry on?": once the person stopped, Row-Bot looked again; the click aimed at the old picture wasn't made.
    assert turn.asked == []
    assert went_on.startswith("Paused 2 s while the person used the computer. Nothing was done for this call; this "
                              "is the window now: take your next step from it, not from your last "
                              "picture.\nMicrosoft Edge")
    assert len(desktop.inputs) == clicks
    assert bar.shown[-1] == "Row-Bot is using Microsoft Edge"
    assert computer.status_snapshot()["state"] == "working"
    # The next action goes on as usual, and says nothing about a pause.
    assert click(turn, went_on, "Sign out").startswith("Clicked at")
    assert desktop.inputs[-1]["control"] == "Sign out"


def test_the_pause_lasts_while_the_person_keeps_using_the_computer(turn, desktop, clock):
    turn.mode = "full"
    result = turn.call("screenshot", app="Notepad")
    bar = FakeBar.instances[0]
    started = clock.now
    bar.person_moves_the_mouse()
    # They type for five seconds, a key every quarter second.
    clock.meanwhile = lambda now: bar.on_input("key") if now - started < 5 else None

    went_on = turn.call("click", x=20, y=100)

    assert went_on.startswith("Paused 7 s while the person used the computer. Nothing was done")
    assert not [entry for entry in desktop.inputs if entry["kind"] == "click"]
    del result


def test_the_bar_says_row_bot_is_working_again_by_itself_between_actions(turn, computer, clock):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    bar = FakeBar.instances[0]
    bar.person_moves_the_mouse()
    bar.person_moves_the_mouse()  # One pause, one watch.
    [watch] = clock.watches

    watch()  # While the model is still thinking.

    assert bar.shown[-2:] == ["Paused while you use the computer", "Row-Bot is using Notepad"]
    assert computer.status_snapshot()["state"] == "working"
    # The next result says once that Row-Bot paused; a screenshot needs no fresh picture first.
    assert turn.call("screenshot").startswith("Paused 2 s while the person used the computer. Took a screenshot.")
    assert turn.call("screenshot").startswith("Took a screenshot.")


def test_a_person_still_at_the_computer_after_a_minute_gets_nothing_done_and_no_question(turn, desktop, clock):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    bar = FakeBar.instances[0]
    bar.person_moves_the_mouse()
    clock.meanwhile = lambda _now: bar.on_input("mouse")

    result = turn.call("click", x=20, y=100)

    assert result == ("Paused 60 s while the person used the computer. They are still using it, so nothing was "
                      "done for this call. Call computer again to go on once they stop.")
    assert turn.asked == [] and not [entry for entry in desktop.inputs if entry["kind"] == "click"]
    assert bar.shown[-1] == "Paused while you use the computer"


def test_esc_during_a_pause_ends_the_turn(turn, desktop, computer, clock, stopped_turns):
    import concurrent.futures

    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    bar = FakeBar.instances[0]
    bar.person_moves_the_mouse()

    def press_esc(_now: float) -> None:
        clock.cancelled = True
        bar.press("esc")

    clock.meanwhile = press_esc

    with pytest.raises(concurrent.futures.CancelledError):
        turn.call("click", x=20, y=100)

    assert stopped_turns == ["chat-1"]
    assert computer.status_snapshot()["active"] is False and bar.closed
    assert not [entry for entry in desktop.inputs if entry["kind"] == "click"]


def test_the_pills_stop_during_a_pause_ends_the_run_at_once(turn, desktop, computer, clock):
    import concurrent.futures

    from row_bot.application.client_computer_controls import stop_computer_use

    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    bar = FakeBar.instances[0]
    bar.person_moves_the_mouse()  # Going to Buddy's pill paused Row-Bot (where the pill isn't known).
    assert computer.status_snapshot()["state"] == "paused"
    # The person keeps the mouse moving and presses the pill's Stop: the conversation's Stop command.
    pressed: list[float] = []

    def press_stop(now: float) -> None:
        bar.on_input("mouse")
        if not pressed:
            pressed.append(now)
            stop_computer_use("chat-1", computer=computer)

    clock.meanwhile = press_stop

    with pytest.raises(concurrent.futures.CancelledError):
        turn.call("click", x=20, y=100)

    assert clock.now - pressed[0] <= 0.1  # At once, not when the pause ends.
    assert computer.status_snapshot()["active"] is False and bar.closed
    assert not [entry for entry in desktop.inputs if entry["kind"] == "click"]


def test_a_step_row_bot_asked_the_person_to_do_is_expected_and_row_bot_goes_on_after_it(turn, desktop, computer):
    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    click(turn, result, "Password")
    assert turn.call("type", text="hunter2").startswith("Blocked: That's a password field.")
    bar = FakeBar.instances[0]
    seen: list[tuple[str, str]] = []

    def the_person_signs_in(_card: dict) -> None:
        seen.append((bar.shown[-1], computer.status_snapshot()["state"]))
        bar.person_moves_the_mouse()  # They click the field and type their password.
        bar.on_input("key")

    turn.while_asked = the_person_signs_in
    turn.answers = [Turn.choose(0)]

    answer = turn.ask_person([{"header": "Sign in", "question": "Please type your Mail password, then choose Done.",
                               "options": [{"label": "Done"}, {"label": "Skip"}]}])

    assert '"outcome": "answered"' in answer
    # The bar said what Row-Bot waits for, and the person's typing didn't pause or stop anything.
    assert seen == [("Waiting for you: Sign in", "waiting_person")] * 2
    assert "Paused while you use the computer" not in bar.shown
    assert bar.shown[-1] == "Row-Bot is using Mail"
    assert computer.status_snapshot()["state"] == "working"
    # Row-Bot goes on from a fresh picture: a click aimed at the old one isn't made.
    went_on = click(turn, result, "Sign in")
    assert went_on.startswith("The person used the computer since your last picture. Nothing was done for this call")
    assert click(turn, went_on, "Sign in").startswith("Clicked at")
    assert desktop.inputs[-1]["control"] == "Sign in"
    assert questions_asked(turn) == ["Please type your Mail password, then choose Done."]


@pytest.mark.parametrize("nobody", ["no_person", "timed_out"])
def test_a_question_nobody_answered_isnt_the_person_using_the_computer(turn, desktop, computer, nobody):
    """An unattended run's question (T20): nobody touched the computer, so the click aimed at Row-Bot's own
    picture goes through, with no "The person used the computer since your last picture"."""
    from row_bot import questions

    turn.answers = [True]
    result = turn.call("screenshot", app="Mail")
    turn.answers = [getattr(questions, nobody)()]

    answer = turn.ask_person([{"header": "Sign in", "question": "Please type your Mail password, then choose Done.",
                               "options": [{"label": "Done"}, {"label": "Skip"}]}])

    assert f'"outcome": "{nobody}"' in answer
    assert computer.status_snapshot()["state"] == "working"
    assert click(turn, result, "Sign in").startswith("Clicked at")
    assert desktop.inputs[-1]["control"] == "Sign in"


def test_a_question_in_a_chat_without_computer_use_leaves_computer_use_alone(turn, computer):
    turn.answers = [Turn.choose(0)]

    turn.ask_person([{"header": "Size", "question": "Which size?", "options": [{"label": "M"}, {"label": "L"}]}])

    assert computer.status_snapshot()["active"] is False and FakeBar.instances == []


def test_answering_row_bot_in_the_chat_isnt_the_person_using_the_computer(turn, desktop, computer, clock):
    turn.answers = [True]
    result = turn.call("screenshot", app="Microsoft Edge")
    result = click(turn, result, "What am I covered for?")
    bar = FakeBar.instances[0]
    # The person moves the mouse to the payment's card and clicks Allow, then lets go of it.
    turn.answers = [True]
    turn.while_asked = lambda _card: bar.person_moves_the_mouse()
    result = click(turn, click(turn, result, "Make a claim"), "Confirm and pay £60")
    clock.now += 0.4
    bar.person_moves_the_mouse()

    assert desktop.inputs[-1]["control"] == "Confirm and pay £60"
    assert questions_asked(turn) == ["Let Row-Bot use Microsoft Edge in this chat?", "Pay in Microsoft Edge?"]
    assert computer.status_snapshot()["state"] == "working"
    clock.now += 2
    bar.person_moves_the_mouse()
    assert computer.status_snapshot()["state"] == "paused"


# ── Asking first (D19) and what Row-Bot never does ───────────────────────────


def test_the_first_use_of_each_app_asks_once_per_chat(turn, computer):
    turn.answers = [True]
    turn.call("screenshot", app="Notepad")
    turn.call("screenshot", app="Notepad")
    turn.call("click", x=20, y=100)
    assert questions_asked(turn) == ["Let Row-Bot use Notepad in this chat?"]
    assert turn.asked[0]["description"] == (
        "Row-Bot will use Notepad with your mouse and keyboard while you watch. A bar on the screen shows it; "
        "press Esc or Stop to stop it at any time.")

    computer.stop()  # The turn ends; a later turn in the same chat doesn't ask again.
    turn.generation_id = "turn-2"
    turn.call("screenshot", app="Notepad")
    assert len(turn.asked) == 1

    computer.stop()
    turn.thread_id, turn.answers = "chat-2", [True]
    turn.call("screenshot", app="Notepad")
    assert len(turn.asked) == 2


def test_a_denied_app_is_never_pictured_or_touched(turn, desktop):
    turn.answers = [False]

    refused = turn.call("screenshot", app="Notepad")

    assert refused == ("Approval: asked; denied by you — did not run\nThe person said no: Row-Bot won't use Notepad.")
    assert not [name for name, _args in desktop.calls if name in {"get_window_state", "bring_to_front"}]


@pytest.mark.parametrize(("mode", "expected"), [
    ("full", "Took a screenshot."),
    ("block", "BLOCKED: Using Notepad needs approval, and this chat is on Block."),
])
def test_hands_off_runs_and_block_refuses_the_first_use(turn, mode, expected):
    turn.mode = mode
    assert turn.call("screenshot", app="Notepad").startswith(expected)
    assert turn.asked == []


def test_under_auto_the_reviewer_may_allow_an_app_but_ask_still_asks_the_person(turn):
    turn.mode, turn.reviewer = "auto", lambda _payload: True
    turn.call("screenshot", app="Notepad")
    assert [payload["question"] for payload in turn.reviewed] == ["Let Row-Bot use Notepad in this chat?"]
    assert turn.asked == []

    turn.mode, turn.answers = "approve", [True]
    turn.call("screenshot", app="Notepad")
    assert questions_asked(turn) == ["Let Row-Bot use Notepad in this chat?"]


@pytest.mark.parametrize(("app", "label", "question", "said_no"), [
    ("Microsoft Edge", "Confirm and pay £60", "Pay in Microsoft Edge?",
     "The person said no; Row-Bot didn't pay. Don't look for another way to pay unless they ask."),
    ("Mail", "Send", "Send from Mail?", 'The person said no to "Send from Mail?"; Row-Bot didn\'t click "Send". '
     "Don't try it again unless they ask."),
])
def test_paying_and_sending_ask_first_and_a_no_means_no_click(turn, desktop, app, label, question, said_no):
    turn.mode = "full"
    result = turn.call("screenshot", app=app)
    if app == "Microsoft Edge":
        result = click(turn, click(turn, result, "What am I covered for?"), "Make a claim")
    clicks = len(desktop.inputs)
    turn.mode, turn.answers = "approve", [False]

    refused = click(turn, result, label)

    assert questions_asked(turn) == [question]
    assert refused == f"Approval: asked; denied by you — did not run\n{said_no}"
    assert len(desktop.inputs) == clicks


def test_a_no_under_auto_says_what_the_card_asked_and_why_the_reviewer_asked(turn, desktop):
    """The model and the person reading the chat see what was asked (a mislabelled card shows), and the
    reviewer's reason stays."""
    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    clicks = len(desktop.inputs)
    turn.mode, turn.answers = "auto", [False]

    refused = click(turn, result, "Send")

    assert refused == ("Approval: asked; denied by you — did not run. The reviewer asked you: Check this one\n"
                       'The person said no to "Send from Mail?"; Row-Bot didn\'t click "Send". Don\'t try it again '
                       "unless they ask.")
    assert len(desktop.inputs) == clicks


def test_the_payment_card_shows_the_window_with_where_row_bot_will_click(turn, computer):
    from PIL import Image, ImageChops

    turn.mode = "full"
    result = click(turn, click(turn, turn.call("screenshot", app="Microsoft Edge"), "What am I covered for?"),
                   "Make a claim")
    seen = []
    turn.while_asked = lambda _card: seen.append((computer.status_snapshot()["state"],
                                                  computer.ephemeral_picture()))
    turn.mode, turn.answers = "approve", [True]
    click(turn, result, "Confirm and pay £60")

    (state, (picture, mime, _revision)) = seen[0]  # While the card was up.
    assert (state, mime) == ("waiting_approval", "image/jpeg")
    plain = turn.service.latest().thumbnail()
    with Image.open(io.BytesIO(picture)) as marked, Image.open(io.BytesIO(plain)) as unmarked:
        left, top, right, bottom = ImageChops.difference(marked.convert("RGB"), unmarked.convert("RGB")).point(
            lambda value: 255 if value > 40 else 0).getbbox()
        x, y = controls(result)["Confirm and pay £60"]
        scale = marked.width / 1280
    # The ring sits on the button Row-Bot will click.
    assert abs((left + right) / 2 - x * scale) <= 3 and abs((top + bottom) / 2 - y * scale) <= 3


@pytest.mark.parametrize("level", ["auto", "full"])
def test_a_payment_click_is_the_persons_own_under_auto_and_hands_off(turn, desktop, level):
    """PAY0: neither the reviewer nor Hands-off ever approves a click that pays."""
    turn.mode = "full"
    result = click(turn, click(turn, turn.call("screenshot", app="Microsoft Edge"), "What am I covered for?"),
                   "Make a claim")
    turn.mode, turn.reviewer, turn.answers = level, lambda _payload: True, [True]

    click(turn, result, "Confirm and pay £60")

    assert turn.reviewed == []
    [card] = turn.asked
    assert (card["question"], card["risk_class"]) == ("Pay in Microsoft Edge?", "high")
    assert card["review"]["reason"] == "Only you can approve payments."
    assert desktop.inputs[-1]["control"] == "Confirm and pay £60"


def test_a_yes_for_another_payment_never_clicks_this_one(turn, desktop):
    from row_bot.tools.approval_gate import bound_answer

    turn.mode = "full"
    result = click(turn, click(turn, turn.call("screenshot", app="Microsoft Edge"), "What am I covered for?"),
                   "Make a claim")
    turn.answers = [bound_answer(True, "another payment")]

    refused = click(turn, result, "Confirm and pay £60")

    assert "Confirm and pay £60" not in [step.get("control") for step in desktop.inputs]
    assert "didn't" in refused


@pytest.mark.parametrize(("window", "keys", "question"), [
    (FakeWindow(7001_0001, 7101, "Mail.exe", "New message – Mail", (0, 0, 800, 600)), "ctrl+enter", "Send from Mail?"),
    (FakeWindow(7002_0001, 7102, "explorer.exe", "Downloads - File Explorer", (0, 0, 800, 600)), "shift+delete",
     "Delete in File Explorer?"),
])
def test_keys_that_send_or_delete_files_ask_first(turn, desktop, window, keys, question):
    desktop.windows = [window]
    desktop.apps = {window.pid: "Mail" if "Mail" in window.process else "File Explorer"}
    turn.mode = "full"
    turn.call("screenshot", app=desktop.apps[window.pid])
    turn.mode, turn.answers = "approve", [True]

    turn.call("key", keys=keys)

    assert questions_asked(turn) == [question]
    assert desktop.inputs[-1]["kind"] == "key"


def test_changing_a_system_setting_asks_first(turn, desktop):
    settings = FakeWindow(7201_0001, 7301, "ApplicationFrameHost.exe", "Settings", (0, 0, 1000, 700), controls=[
        FakeControl("Button", "Bluetooth", (600, 200, 80, 40)),
        FakeControl("ListItem", "Bluetooth & devices", (20, 200, 200, 40)),
    ])
    desktop.windows, desktop.apps = [settings], {7201: "ApplicationFrameHost"}
    turn.mode = "full"
    result = turn.call("screenshot", app="Settings")
    click(turn, result, "Bluetooth & devices")  # Finding the page just runs.
    turn.mode, turn.answers = "approve", [True]

    click(turn, result, "Bluetooth")

    assert questions_asked(turn) == ["Change a setting in Settings?"]


def test_row_bot_never_types_a_password_and_the_model_never_sees_one(turn, desktop):
    from PIL import Image

    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    click(turn, result, "Email address")
    assert turn.call("type", text="me@example.com").startswith("Typed 14 characters.")

    click(turn, result, "Password")
    refused = turn.call("type", text="hunter2")

    assert refused == ("Blocked: That's a password field. Row-Bot never types passwords: ask the person (ask_person) "
                       "to type it on the computer; when they answer, go on from a fresh screenshot.")
    assert [text for _window, text in desktop.typed] == ["me@example.com"]
    x, y = controls(result)["Password"]
    with Image.open(io.BytesIO(turn.service.latest().image)) as image:
        covered = image.convert("RGB").getpixel((x, y))
    assert all(abs(channel - expected) < 24 for channel, expected in zip(covered, (96, 104, 116)))


def test_a_model_that_names_the_app_on_every_action_still_never_types_a_password(turn, desktop):
    """23 Dec (S7 trace): qwen named the app on each action; that chose the window afresh and forgot the field
    it had clicked, so a password field's refusal was skipped."""

    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    click(turn, result, "Password", app="Mail")
    refused = turn.call("type", text="hunter2", app="Mail")
    turn.call("screenshot", app="Mail")
    refused_again = turn.call("type", text="hunter2")

    assert refused.startswith("Blocked: That's a password field.")
    assert refused_again.startswith("Blocked: That's a password field.")
    assert desktop.typed == []


def test_naming_the_app_row_bot_works_in_aims_at_the_picture_the_model_saw(turn, desktop):
    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    read = sum(name == "get_window_state" for name, _args in desktop.calls)

    click(turn, result, "Email address", app="Mail")
    assert turn.call("type", text="me@example.com", app="Mail").startswith("Typed 14 characters.")

    # One read after each action: no second read and window choice before it.
    assert sum(name == "get_window_state" for name, _args in desktop.calls) - read == 2
    assert turn.call("screenshot", app="Mail").startswith("Took a screenshot.")
    assert sum(name == "get_window_state" for name, _args in desktop.calls) - read == 3


def test_a_terminal_takes_commands_checked_as_the_shell_tool_checks_them(turn, desktop):
    """5.3.1 A3: a REPL or an interactive tool works; each command asks like run_command, and nothing pastes."""
    turn.answers = [True, False, True]
    turn.call("screenshot", app="Terminal")

    assert turn.call("type", text="ls -la dir").startswith("Typed 10 characters.")  # Read-only: no card.
    assert "didn't type that command" in turn.call("type", text="npm install left-pad\n")
    assert turn.call("type", text="npm test\n").startswith("Typed 9 characters.")
    assert turn.call("type", text="rm -rf /").startswith("Blocked: BLOCKED: this command would delete the root")
    assert turn.call("type", text="rm -r /").startswith("Blocked: BLOCKED: this command would delete the root")
    assert turn.call("type", text="mkfs /dev/sda1").startswith("Blocked: BLOCKED: that command matches a blocked")
    assert turn.call("key", keys="ctrl+v").startswith("Blocked: In a terminal Row-Bot types each command")
    assert turn.call("key", keys="Enter").startswith("Pressed Enter.")

    assert [card["label"] for card in turn.asked[1:]] == ["Run shell command", "Run shell command"]
    assert turn.asked[1]["args"] == {"command": "npm install left-pad"}
    # Which folder the terminal is in isn't known: what the person allowed never covers a command typed there.
    assert [approval_grants.approval_kinds(card) for card in turn.asked[1:]] == [None, None]
    assert [text for _window, text in desktop.typed] == ["ls -la dir", "npm test\n"]


@pytest.mark.parametrize("command", ["git status", 'g"i"t log', "ls\ngit status"], ids=["one", "two", "three"])
def test_git_typed_into_a_terminal_asks_because_its_folder_isnt_known(turn, desktop, command):
    turn.answers = [True, False]
    turn.call("screenshot", app="Terminal")

    assert "didn't type that command" in turn.call("type", text=command)
    card = turn.asked[-1]
    assert "can't tell which folder that terminal is in" in card["description"]
    assert not desktop.typed

    # Allowing the chat's other read-only commands doesn't cover it; allowing this one covers only its own kind.
    others = approval_grants.approval_kinds({"tool": "run_command", "args": {"command": "ls"},
                                             "command_covers": {"kinds": ["run_safe_command"], "folder": "work"}})
    own = approval_grants.approval_kinds(card)
    assert own and others and not own & others


def test_git_typed_into_a_terminal_follows_block_and_hands_off(turn, desktop):
    turn.answers = [True]
    turn.call("screenshot", app="Terminal")
    asked = len(turn.asked)

    turn.mode = "block"
    assert "BLOCKED" in turn.call("type", text="git status")
    assert not desktop.typed
    turn.mode = "full"
    assert turn.call("type", text="git status").startswith("Typed 10 characters.")
    assert len(turn.asked) == asked


USER_FOLDER_SEARCH = ("Blocked: Row-Bot doesn't search the person's whole user folder or drive from a terminal. "
                      "What Row-Bot made is in Row-Bot's Outputs: tell the person to open it there. For their own "
                      "file, use workspace_find or ask them where it is.")


@pytest.mark.parametrize("command", [
    # The R15 qwen check, word for word.
    "Get-ChildItem -Path C:\\Users -Recurse -Include *storyboard* -ErrorAction SilentlyContinue | Select-Object FullName",
    "gci $env:USERPROFILE -rec -Filter *.mp4",
    "dir /s C:\\Users\\*storyboard*",
    "find ~ -name '*storyboard*'",
    "ls -R /Users/me",
    "where /r C:\\ launch.mp4",
    # The path written into its switch, and a quoted path with spaces.
    "Get-ChildItem -Path:C:\\Users -Recurse -Filter *.mp4",
    "Get-ChildItem -LiteralPath:\"$env:USERPROFILE\" -Recurse",
    "Get-ChildItem \"C:\\Users\\Jane Doe\" -Recurse -Include *storyboard*",
    "fd launch --search-path='/Users/Jane Doe'",
])
def test_a_terminal_search_of_the_whole_user_folder_is_refused_before_it_is_typed(turn, desktop, command):
    turn.mode = "full"
    turn.call("screenshot", app="Terminal")

    assert turn.call("type", text=command) == USER_FOLDER_SEARCH
    assert desktop.typed == []


@pytest.mark.parametrize("command", [
    "Get-ChildItem -Recurse C:\\Users\\me\\Documents\\launch -Filter *.md",
    "Get-ChildItem C:\\Users",
    "rg storyboard src",
    "Get-ChildItem \"C:\\Users\\Jane Doe\\Documents\\launch\" -Recurse -Filter *.md",
    "Get-ChildItem -Path:C:\\Users\\me\\Documents\\launch -Recurse",
])
def test_a_terminal_search_in_one_folder_runs_as_before(turn, desktop, command):
    turn.mode = "full"
    turn.call("screenshot", app="Terminal")

    assert turn.call("type", text=command).startswith(f"Typed {len(command)} characters.")


def test_row_bot_doesnt_use_keys_that_open_other_apps(turn, desktop):
    turn.mode = "full"
    assert turn.call("screenshot", app="Row-Bot").startswith('Error: No window of "Row-Bot" is open.')
    turn.call("screenshot", app="Notepad")
    assert turn.call("key", keys="win+r") == (
        "Blocked: Row-Bot doesn't press the Windows key: it opens other apps. Use open_app to open an app.")
    assert turn.call("key", keys="ctrl+alt+delete").startswith("Blocked: Row-Bot doesn't press Ctrl+Alt+Delete")
    assert not [entry for entry in desktop.inputs if entry["kind"] == "key"]


# ── The other actions ────────────────────────────────────────────────────────


def test_keys_scroll_drag_and_other_clicks_map_as_the_model_names_them(turn, desktop):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    tab, link = controls(result)["HomeServe – Your cover"], controls(result)["Sign out"]

    assert turn.call("key", keys="ctrl+s").startswith("Pressed Ctrl+S.")
    assert turn.call("key", keys="Enter").startswith("Pressed Enter.")
    assert turn.call("scroll", scroll="up 3").startswith("The view didn't move")  # Nothing there scrolls.
    assert turn.call("double_click", x=link[0], y=link[1]).startswith("Double-clicked at")
    assert turn.call("right_click", x=link[0], y=link[1]).startswith("Right-clicked at")
    assert turn.call("drag", x=tab[0], y=tab[1], to_x=link[0], to_y=link[1]).startswith("Dragged from")
    assert turn.call("wait", seconds=0.5).startswith("Waited 0.5 seconds.")

    keys = [entry["keys"] for entry in desktop.inputs if entry["kind"] == "key"]
    assert keys == [["ctrl", "s"], ["return"]]
    scroll = next(entry for entry in desktop.inputs if entry["kind"] == "scroll")
    assert (scroll["direction"], scroll["amount"]) == ("up", 3)
    drag = desktop.inputs[-1]
    window = desktop.window(501)
    for point, label in ((drag["screen"], "HomeServe – Your cover"), (drag["end"], "Sign out")):
        expected = window.screen_point(window.control(label).centre())
        assert abs(point[0] - expected[0]) <= 2 and abs(point[1] - expected[1]) <= 2


def test_open_app_opens_an_app_after_asking_and_uses_its_window(turn, desktop):
    desktop.launchable["Paint"] = lambda _desktop: FakeWindow(
        5001_0001, 5101, "mspaint.exe", "Untitled - Paint", (100, 100, 800, 600),
        controls=[FakeControl("Button", "Brushes", (100, 100, 90, 40))])
    desktop.apps[5001_0001] = "Paint"
    turn.answers = [True, True]  # Paint, then Mail (open already).

    opened = turn.call("open_app", app="Paint")

    assert questions_asked(turn) == ["Let Row-Bot open and use Paint in this chat?"]
    # Row-Bot started Paint, so it's told to close it when done unless the person used it (or to say it's open).
    assert opened.startswith("Opened Paint. It wasn't open: when you're done, close it unless the person used it, "
                             "or tell them it's still open.\nPaint · \"Untitled - Paint\"")
    assert desktop.front == 5101
    assert "It wasn't open" in turn.call("open_app", app="Paint")  # Still Row-Bot's: it started it this run.
    assert turn.call("open_app", app="Mail").startswith('Opened Mail.\n')  # Open already: the person's own.
    assert turn.call("open_app", app="C:/Windows/system32/cmd.exe").startswith("Error: open_app takes an app's name")


@pytest.mark.parametrize(("code", "message", "fix"), [
    (ReadinessCode.NOT_INSTALLED, "Computer use isn't set up yet.",
     "Open Settings › System › Browser and computer use › Set up… › Install."),
    (ReadinessCode.PERMISSION_MISSING, "Row-Bot doesn't have permission to see or control this computer.",
     "Open Settings › System › Browser and computer use › Set up… › Allow on this Mac."),
])
def test_setup_problems_say_how_to_fix_them_and_the_chat_shows_it(turn, computer, monkeypatch, code, message, fix):
    from row_bot.application.client_computer_controls import read_computer_controls

    monkeypatch.setattr("row_bot.computer_use.readiness.readiness", lambda **_kw: CuaReadiness(code, "x"))

    assert turn.call("screenshot", app="Notepad") == f"Error: {message}\nFix: {fix}"
    card = read_computer_controls(None, "chat-1", validate=lambda: None, computer=computer)
    assert (card["active"], card["problem"]) == (False, {"message": message, "fix": fix, "setup": True})


def test_a_closed_window_a_point_off_the_picture_and_another_chat_say_what_to_do(turn, desktop, monkeypatch):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    assert turn.call("click", x=5000, y=10) == (
        "Error: 5000,10 is outside the screenshot (998×698).\nFix: Use x and y from the latest screenshot.")

    other = Turn(turn.service, desktop, monkeypatch, thread_id="chat-2", mode="full")
    assert other.call("list_apps") == ("Error: Row-Bot is using the computer in another chat.\n"
                                       "Fix: Wait for it to finish there, or stop it with Esc.")

    desktop.windows = [window for window in desktop.windows if window.window_id != 701]
    assert turn.call("click", x=20, y=100) == (
        'Error: The Notepad window ("notes.txt - Notepad") closed.\n'
        "Fix: Call list_apps and choose a window, or open_app.")


@pytest.mark.parametrize(("system", "said"), [
    # The window in front is named where Windows says which it is.
    ("Windows", "Windows didn't let Row-Bot bring Notepad to the front, so nothing was done. Microsoft Edge "
                '"HomeServe – Your cover" is in front.'),
    ("Darwin", "Row-Bot couldn't bring Notepad to the front, so nothing was done."),  # Never "Windows" on a Mac.
    ("Linux", "Row-Bot couldn't bring Notepad to the front, so nothing was done. Microsoft Edge \"HomeServe – Your "
              'cover" is in front.'),
])
def test_when_the_system_keeps_another_window_in_front_nothing_is_typed_or_clicked_and_it_says_why(
        turn, desktop, monkeypatch, system, said):
    monkeypatch.setattr(platform, "system", lambda: system)
    turn.mode = "full"
    desktop.foreground_refused = True

    assert turn.call("screenshot", app="Notepad").startswith("Took a screenshot.")  # The window's own picture.
    assert turn.call("click", x=20, y=100) == (
        f"Error: {said}\n"
        "Fix: Row-Bot needs Notepad in front: ask the person to click its window once, or to leave the keyboard for a "
        "moment, then try again. If the screen is locked, unlock it.")
    assert desktop.inputs == [] and desktop.typed == []


def test_a_channel_chat_never_uses_the_computer(turn, desktop):
    turn.surface = "channel"

    assert turn.call("list_apps").startswith("Error: Computer use works in Row-Bot on this computer, "
                                             "not from a channel chat")
    assert desktop.opened is False


@pytest.mark.parametrize("surface", ["workflow", "agent", "agent_child", "goal"])
def test_a_workflow_goal_or_helper_uses_the_computer_as_a_chat_does(turn, desktop, surface):
    """5.3.1 B4: unattended work can use an app too; each app still asks first by the approval level."""
    turn.surface = surface

    assert not turn.call("list_apps").startswith("Error:")


def test_a_finished_turn_gives_the_computer_back_and_a_waiting_one_keeps_it(turn, computer):
    from row_bot.application.client_computer_controls import release_after_turn

    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    release_after_turn("chat-1", "turn-1", "waiting_approval", computer=computer)
    assert computer.status_snapshot()["active"] is True

    release_after_turn("chat-1", "turn-1", "completed", computer=computer)
    assert computer.status_snapshot()["active"] is False and FakeBar.instances[0].closed


def test_the_chats_picture_stays_live_between_actions_and_hides_while_the_person_has_the_computer(
        turn, computer, desktop):
    now = [50.0]
    computer._clock = lambda: now[0]
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    pictures = sum(1 for name, _args in desktop.calls if name == "get_window_state")

    assert computer.ephemeral_picture() is not None
    now[0] += 2
    assert computer.ephemeral_picture() is not None
    assert sum(1 for name, _args in desktop.calls if name == "get_window_state") == pictures + 1
    assert desktop.calls[-1][1]["max_elements"] == 1  # Only the picture, not the controls.

    FakeBar.instances[0].person_moves_the_mouse()
    assert computer.ephemeral_picture() is None
