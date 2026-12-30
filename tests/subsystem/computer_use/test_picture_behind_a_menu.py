"""A picture Cua can't take while something lies over the app's window (5.6, 23 Dec).

Paint, qwen3.8:27b, Cua 0.64.4: after a click opened one of Paint's menus, every read of Paint's window came back
without a picture for six steps, and the model, told only "make sure it's not minimized", was blind until a key it
happened to press closed the menu. When Windows' own capture fails, Cua crops the screen instead, and refuses the
crop while another window lies over the app's. Row-Bot now pictures the app's own window in front, reads once more
when nothing of the app's is there, and otherwise says what's wrong: Escape only for a menu or popup, never for a
dialog, which may hold what the person typed. Cua's reason goes to the log as a kind, never its words.
"""

from __future__ import annotations

import io
import logging

import pytest
from PIL import Image

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_aim_by_control import ids
from tests.subsystem.computer_use.test_new_windows import click, controls

pytestmark = [pytest.mark.subsystem]

PAINT, MENU = 5101, 5105


def _menu(*, listed: bool = True) -> FakeWindow:
    """Paint's flyout menu: a popup over Paint's window, never the window in front."""

    return FakeWindow(pid=5001_0001, window_id=MENU, process="mspaint.exe", title="Pop-upHost" if listed else "",
                      bounds=(100, 100, 600, 500), popup=True, listed=listed,
                      controls=[FakeControl("MenuItem", "PNG picture", (10, 10, 300, 40)),
                                FakeControl("MenuItem", "JPEG picture", (10, 60, 300, 40))])


@pytest.fixture
def painting(turn: Turn, desktop: FakeDesktop) -> str:
    """Paint, whose window Windows' own capture can't picture, in front and chosen."""

    paint = FakeWindow(
        pid=5001_0001, window_id=PAINT, process="mspaint.exe", title="Untitled - Paint", bounds=(100, 100, 1000, 700),
        wgc_fails=True,
        controls=[FakeControl("MenuItem", "File", (10, 30, 40, 24))],
        on_keys={"escape": lambda desk, _window: MENU in [item.window_id for item in desk.windows]
                 and desk.close_window(MENU)})
    desktop.apps[5001_0001] = "Paint"
    desktop.open_window(paint)
    turn.mode = "full"
    result = turn.call("screenshot", app="Paint")
    assert result.startswith("Took a screenshot.")
    return result


def _steps(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records
            if record.name == "row_bot.computer_use.service" and record.getMessage().startswith("computer step")]


def test_paints_menu_in_front_is_pictured_instead_and_the_next_click_goes_to_it(turn, desktop, painting, caplog):
    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")
    desktop.open_window(_menu())  # Paint opened its menu.

    result = turn.call("screenshot")

    assert result.startswith("Took a screenshot.\nPaint · \"Pop-upHost\"")
    assert "Paint has a menu or popup open in front of its window" in result
    assert {"PNG picture", "JPEG picture"} <= set(controls(result))
    step = _steps(caplog)[-1]
    assert "no picture (covered)" in step and "pictured the window in front" in step
    assert "Untitled - Paint" not in step and "Pop-upHost" not in step

    click(turn, result, "PNG picture")

    assert desktop.inputs[-1]["window_id"] == MENU and desktop.inputs[-1]["control"] == "PNG picture"


def test_a_menu_cua_cant_list_gets_escape_and_after_it_paint_is_pictured_again(turn, desktop, painting):
    """The live shape: the click happened, the menu is open over Paint, and nothing of it can be pictured."""

    desktop.window(PAINT).control("File").on_click = lambda desk, _paint: desk.open_window(_menu(listed=False))

    clicked = click(turn, painting, "File")

    assert clicked.startswith("Error: Clicked at ") and "(File). But then: " in clicked
    assert "a menu or popup of it is open in front of its window" in clicked
    assert "Press Escape once" in clicked and "not minimized" not in clicked

    pressed = turn.call("key", keys="escape")

    assert MENU not in [window.window_id for window in desktop.windows]
    assert not pressed.startswith("Error") and "File" in controls(pressed)


def test_a_window_over_paint_for_a_moment_costs_one_more_read_not_a_step(turn, desktop, painting, caplog):
    """Another app's notice lies over Paint as the picture is taken, and is gone a moment later."""

    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")
    desktop.overlays.append((7001, 6001_0001, (100, 100, 1000, 700)))
    read = desktop._get_window_state

    def read_then_clear(args):
        answer = read(args)
        desktop.overlays.clear()
        return answer

    desktop._get_window_state = read_then_clear

    result = turn.call("screenshot")

    assert result.startswith("Took a screenshot.\nPaint · \"Untitled - Paint\"") and "File" in controls(result)
    assert "in front of its window" not in result
    assert "no picture (covered)" in _steps(caplog)[-1]


def test_another_apps_window_over_paint_is_never_answered_with_escape(turn, desktop, painting):
    desktop.bring_forward(701)  # The person brought Notepad up over Paint.

    result = turn.call("screenshot")

    assert result.startswith("Error: Row-Bot couldn't take a picture of Paint. Another window may be in front of it.")
    assert "Escape" not in result and 'Take a screenshot with app="Paint"' in result

    assert turn.call("screenshot", app="Paint").startswith("Took a screenshot.\nPaint · \"Untitled - Paint\"")


def test_paints_own_dialog_in_front_is_pictured_and_escape_is_never_suggested(turn, desktop, painting):
    """A dialog may hold what the person typed (a Save As name): it's pictured, never closed with Escape."""

    desktop.open_window(FakeWindow(pid=5001_0001, window_id=5103, process="mspaint.exe", title="Save as",
                                   bounds=(100, 100, 800, 600), owner=PAINT,
                                   controls=[FakeControl("Edit", "File name:", (120, 480, 500, 30))]))

    result = turn.call("screenshot")

    assert result.startswith("Took a screenshot.\nPaint · \"Save as\"") and "File name:" in controls(result)
    assert "Paint's \"Save as\" window is open and waits for an answer, so this picture is of it" in result
    assert "Escape" not in result


# ── Paint's menu itself can't be pictured (Cua 0.64.4, T22, 23 Dec) ─────────────────────────────────────────────────

FILE_MENU = 5107


GREEN, MAGENTA = (30, 160, 60), (255, 0, 255)


def _file_menu(bounds: tuple[int, int, int, int] = (110, 140, 320, 260)) -> FakeWindow:
    """Paint's File menu: a WinUI popup ("Pop-upHost") that Paint owns, of which every way Cua has fails."""

    return FakeWindow(pid=5001_0001, window_id=FILE_MENU, process="mspaint.exe", title="Pop-upHost", bounds=bounds,
                      popup=True, owner=PAINT, capture_fails=True,
                      controls=[FakeControl("MenuItem", "New", (10, 10, 280, 36)),
                                FakeControl("MenuItem", "Save as", (10, 60, 280, 36), colour=GREEN),
                                FakeControl("MenuItem", "Print", (10, 110, 280, 36))])


def _open_paint(turn: Turn, desktop: FakeDesktop, bounds: tuple[int, int, int, int] = (100, 100, 1000, 700),
                menu: tuple[int, int, int, int] = (110, 140, 320, 260)) -> str:
    paint = FakeWindow(
        pid=5001_0001, window_id=PAINT, process="mspaint.exe", title="Untitled - Paint", bounds=bounds,
        controls=[FakeControl("MenuItem", "File", (10, 30, 40, 24),
                              on_click=lambda desk, _paint: desk.open_window(_file_menu(menu)))],
        on_keys={"escape": lambda desk, _window: FILE_MENU in [item.window_id for item in desk.windows]
                 and desk.close_window(FILE_MENU)})
    desktop.apps[5001_0001] = "Paint"
    desktop.open_window(paint)
    turn.mode = "full"
    result = turn.call("screenshot", app="Paint")
    assert result.startswith("Took a screenshot.")
    return result


@pytest.fixture
def paint_with_file(turn: Turn, desktop: FakeDesktop) -> str:
    """Paint in front and chosen, whose own window Cua pictures; File opens a menu Cua can't picture."""

    return _open_paint(turn, desktop)


def _colours(shot) -> set[tuple[int, int, int]]:
    with Image.open(io.BytesIO(shot.native)) as picture:
        return {colour for _count, colour in picture.convert("RGB").getcolors(1 << 24)}


def _colour_at(shot, x: float, y: float) -> tuple[int, int, int]:
    """The colour of Row-Bot's picture at a point on screen."""

    with Image.open(io.BytesIO(shot.native)) as picture:
        model_x, model_y = shot.from_screen(x, y)
        across = shot.shown[0] * picture.width / (shot.cua_size[0] * shot.size[0])
        down = shot.shown[1] * picture.height / (shot.cua_size[1] * shot.size[1])
        return picture.convert("RGB").getpixel((round(model_x * across), round(model_y * down)))


def test_paints_menu_cua_cant_picture_is_cut_from_paint_and_its_items_are_clicked_by_id(
        turn, desktop, paint_with_file, caplog):
    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")

    opened = click(turn, paint_with_file, "File")

    assert not opened.startswith("Error"), opened
    assert "Paint · \"Pop-upHost\"" in opened
    assert "Paint's menu is open in front of its window, and Row-Bot can't take a picture of the menu." in opened
    assert "press Escape once to close the menu" in opened
    listed = ids(opened)
    assert {"New", "Save as", "Print"} <= set(listed)
    assert f'[{listed["Save as"]}] "Save as"' in opened  # In the note, by id.
    step = _steps(caplog)[-1]
    assert "no picture (capture failed)" in step and "cut from the window behind" in step
    assert "Pop-upHost" not in step and "Untitled - Paint" not in step
    assert not any(name == "bring_to_front" for name, _args in desktop.calls)  # Nothing was raised to picture it.

    turn.call("click", id=listed["Save as"])

    assert desktop.inputs[-1]["window_id"] == FILE_MENU and desktop.inputs[-1]["control"] == "Save as"


def test_a_menu_cut_from_paint_shows_paint_where_the_menu_is_on_screen(turn, desktop, paint_with_file):
    """The cut is of the screen the menu covers, so a point in it is that point on screen."""

    desktop.window(PAINT).controls.append(FakeControl("Button", "Brush", (60, 80, 40, 30), colour=(200, 30, 30)))
    opened = click(turn, paint_with_file, "File")
    shot = turn.service.ids_now().shot

    assert shot.window.window_id == FILE_MENU
    with Image.open(io.BytesIO(shot.native)) as picture:
        # Paint's Brush (screen 161..201, 181..211) lies inside the menu's frame (110..430, 140..400).
        x, y = shot.from_screen(191, 206)
        r, g, b = picture.convert("RGB").getpixel((x, y))
    assert r > 150 and g < 90 and b < 90, opened


def test_paints_own_dialog_cua_cant_picture_is_cut_from_paint_and_never_answered_with_escape(
        turn, desktop, paint_with_file):
    desktop.window(PAINT).control("File").on_click = lambda desk, _paint: desk.open_window(FakeWindow(
        pid=5001_0001, window_id=5109, process="mspaint.exe", title="Image properties", bounds=(300, 200, 500, 400),
        owner=PAINT, capture_fails=True, controls=[FakeControl("Edit", "Width", (20, 60, 200, 30))]))

    opened = click(turn, paint_with_file, "File")

    assert "Paint · \"Image properties\"" in opened and "Width" in ids(opened)
    assert "A window of Paint is open in front, and Row-Bot can't take a picture of it." in opened
    assert "Escape" not in opened


def test_with_nothing_of_paint_to_picture_the_menu_still_gets_escape(turn, desktop, paint_with_file):
    desktop.window(PAINT).capture_fails = True  # Not even Paint's own window behind the menu.

    opened = click(turn, paint_with_file, "File")

    assert opened.startswith("Error: Clicked at ") and "(File). But then: " in opened
    assert "Paint's menu or popup is open" in opened and "Press Escape once" in opened
    assert "not minimized" not in opened and "Take a screenshot with app=" not in opened


# ── Row-Bot's own picture, when only the app's own windows can be in it (Windows) ─────────────────────────────────


def test_paints_menu_cua_cant_picture_is_pictured_by_row_bot_itself_and_clicked_by_id(
        turn, desktop, paint_with_file, caplog):
    caplog.set_level(logging.INFO)
    desktop.screen_copies = True

    opened = click(turn, paint_with_file, "File")

    assert "Paint · \"Pop-upHost\"" in opened and "cut from a picture" not in opened
    shot = turn.service.ids_now().shot
    assert _colour_at(shot, 111 + 250, 141 + 88) == GREEN  # The menu's own "Save as", where it is on screen.
    step = _steps(caplog)[-1]
    assert "no picture (capture failed)" in step and "Row-Bot's own picture" in step
    said = [record.getMessage() for record in caplog.records if "Row-Bot's own" in record.getMessage()]
    assert said and not any("Pop-upHost" in words or "Paint" in words for words in said)

    turn.call("click", id=ids(opened)["Save as"])

    assert desktop.inputs[-1]["window_id"] == FILE_MENU and desktop.inputs[-1]["control"] == "Save as"


@pytest.mark.parametrize("cover", [(262, 262, 16, 16), (150, 200, 30, 30)],
                         ids=["on one of the nine points", "between the points"])
def test_another_apps_window_over_the_menu_means_no_picture_of_row_bots_own(turn, desktop, paint_with_file, cover):
    """A notice of another app's over the menu: on a sampled point, or in front of it between them."""

    desktop.screen_copies = True
    desktop.overlays.append((7001, 6001_0001, cover))

    opened = click(turn, paint_with_file, "File")

    assert "cut from a picture of the Paint window behind it" in opened  # Not Row-Bot's own picture.
    assert MAGENTA not in _colours(turn.service.ids_now().shot)
    assert "Save as" in ids(opened)


def test_paint_maximized_with_its_menu_partly_off_the_screen(turn, desktop):
    """Cua's screen crop refuses a frame partly off-screen; Row-Bot's picture leaves that part black."""

    desktop.screen_copies = True
    opened = click(turn, _open_paint(turn, desktop, bounds=(0, 0, 1920, 1040), menu=(-8, 40, 320, 260)), "File")

    shot = turn.service.ids_now().shot
    assert "cut from a picture" not in opened and shot.window.window_id == FILE_MENU
    assert _colour_at(shot, -3, 200) == (0, 0, 0) and _colour_at(shot, -7 + 250, 41 + 88) == GREEN

    turn.call("click", id=ids(opened)["Save as"])

    assert desktop.inputs[-1]["window_id"] == FILE_MENU and desktop.inputs[-1]["control"] == "Save as"


def test_a_menu_reaching_past_paint_never_copies_the_app_under_it(turn, desktop):
    """A menu's see-through shadow would show what's under it: only where it lies over Paint is copied."""

    desktop.screen_copies = True
    desktop.beneath.append((9001, 9002_0001, (0, 0, 1920, 1080)))  # Another app's window under them both.
    opened = click(turn, _open_paint(turn, desktop, menu=(60, 140, 320, 260)), "File")

    shot = turn.service.ids_now().shot
    assert "cut from a picture" not in opened and shot.window.window_id == FILE_MENU
    assert MAGENTA not in _colours(shot)
    assert _colour_at(shot, 80, 300) == (0, 0, 0) and _colour_at(shot, 61 + 250, 141 + 88) == GREEN


def test_paint_under_a_menu_cua_cant_list_is_pictured_by_row_bot_with_escape(turn, desktop, painting):
    desktop.screen_copies = True
    desktop.open_window(_menu(listed=False))

    result = turn.call("screenshot")

    assert result.startswith("Took a screenshot.\nPaint · \"Untitled - Paint\"")
    assert "Paint has a menu or popup open in front of its window, which this picture shows" in result
    assert "press Escape once" in result


def test_another_apps_window_over_paint_still_gets_no_picture_of_row_bots_own(turn, desktop, painting):
    desktop.screen_copies = True
    desktop.bring_forward(701)  # The person brought Notepad up over Paint.

    result = turn.call("screenshot")

    assert result.startswith("Error: Row-Bot couldn't take a picture of Paint. Another window may be in front of it.")
    assert "Escape" not in result


@pytest.mark.parametrize(("pid", "own"), [(6001_0001, False), (4242_0001, True)],
                         ids=["another program's window titled as Row-Bot's stage", "Row-Bot's own stage"])
def test_a_window_titled_as_row_bots_stage_is_allowed_only_from_row_bots_own_process(
        turn, desktop, paint_with_file, pid, own):
    """Any program can call its window "Row-Bot stage": only Row-Bot's own process makes it Row-Bot's layer."""

    desktop.screen_copies = True
    desktop.row_bot_pids.add(4242_0001)
    desktop.overlays.append((7101, pid, (150, 200, 30, 30)))  # Over the menu, between the nine points.
    desktop.titles[7101] = "Row-Bot stage"

    opened = click(turn, paint_with_file, "File")

    assert ("cut from a picture of the Paint window behind it" in opened) is not own
    assert MAGENTA not in _colours(turn.service.ids_now().shot)
    assert desktop.layer_asks == ([True, False] if own else [])


def _with_the_stage_up(desktop) -> None:
    """Row-Bot's stage over the whole screen and its pill over the menu, as when it works."""

    desktop.screen_copies = True
    desktop.row_bot_pids.add(4242_0001)
    desktop.overlays += [(7102, 4242_0001, (150, 200, 30, 30)), (7101, 4242_0001, (0, 0, 1920, 1080))]
    desktop.titles.update({7101: "Row-Bot stage", 7102: "Row-Bot pill"})
    seen = desktop.window_at  # The stage and the pill let the mouse through.

    def under_the_layers(x, y):
        layers, desktop.overlays = desktop.overlays, []
        try:
            return seen(x, y)
        finally:
            desktop.overlays = layers

    desktop.window_at = under_the_layers


def test_row_bots_own_layers_are_never_in_its_own_picture_and_come_back_after_it(turn, desktop, paint_with_file):
    _with_the_stage_up(desktop)
    asked, row_bot_process = [], desktop.row_bot_process
    desktop.row_bot_process = lambda pid: asked.append(pid) or row_bot_process(pid)

    opened = click(turn, paint_with_file, "File")

    assert asked == [4242_0001]  # Once for a picture: Windows takes long to say whose a process is.
    shot = turn.service.ids_now().shot
    assert "cut from a picture" not in opened and shot.window.window_id == FILE_MENU
    assert MAGENTA not in _colours(shot) and _colour_at(shot, 111 + 250, 141 + 88) == GREEN
    assert desktop.layer_asks == [True, False] and desktop.left_out == set()


@pytest.mark.parametrize("fault", ["one never leaves", "one is back during the copy", "the copy fails"])
def test_without_every_layer_out_there_is_no_picture_of_row_bots_own_and_they_come_back(
        turn, desktop, paint_with_file, fault):
    _with_the_stage_up(desktop)
    copied, grab = [], desktop.grab
    if fault == "one never leaves":
        desktop.stuck_layers.add(7102)

    def copy(box):
        copied.append(box)
        if fault == "the copy fails":
            return None
        picture = grab(box)
        desktop.left_out.discard(7102)
        return picture

    desktop.grab = copy

    opened = click(turn, paint_with_file, "File")

    assert "cut from a picture of the Paint window behind it" in opened  # Not Row-Bot's own picture.
    assert bool(copied) is (fault != "one never leaves")
    assert desktop.layer_asks == [True, False] and desktop.left_out == set()
