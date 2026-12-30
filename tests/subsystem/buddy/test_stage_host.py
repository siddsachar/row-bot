"""Buddy's stage windows (WP2): one click-through layer per display and a pill that never takes the focus."""

from __future__ import annotations

import sys
from typing import Any

import pytest

from row_bot.buddy.overlay import ScreenArea
from row_bot.buddy.pet import Rect
from row_bot.buddy.stage_host import PILL_HEIGHT, PILL_MARGIN, PILL_WIDTH, StageHost, pill_frame, stage_callback
from tests.subsystem.buddy.test_native_host import Window

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

LEFT = ScreenArea(-2560, 0, 2560, 1400)
MAIN = ScreenArea(0, 0, 3840, 2100)


class Native:
    """The OS helpers, recording what they were asked."""

    def __init__(self, scale: float = 1.5) -> None:
        self.calls: list[tuple] = []
        self._scale = scale

    def prepare(self, window: Any) -> bool:
        self.calls.append(("prepare", window.options["title"]))
        return True

    def set_click_through(self, window: Any, through: bool) -> bool:
        self.calls.append(("through", window.options["title"], through))
        return True

    def float_over_apps(self, titles: tuple[str, ...]) -> None:
        self.calls.append(("float", titles))

    def on_every_space(self, window: Any) -> None:
        self.calls.append(("every_space", window.options["title"]))

    def reveal(self, window: Any) -> None:
        self.calls.append(("reveal", window.options["title"]))

    def place(self, window: Any, frame: Rect) -> bool:
        self.calls.append(("place", window.options["title"], frame))
        return True

    def scale(self, window: Any) -> float:
        return self._scale

    pointer: tuple[float, float] | None = None

    def cursor(self) -> tuple[float, float] | None:
        return self.pointer


def make(native: Native | None = None, displays=(MAIN, LEFT)):
    made: list[Window] = []
    attached: list[Window] = []

    def create(**options):
        window = Window(options)
        made.append(window)
        return window

    host = StageHost(create_window=create, screens=lambda: list(displays), attach=attached.append, port=8476,
                     native=native, on_ui_thread=lambda function, *args: function(*args))
    return host, made, attached


def test_the_stage_opens_hidden_on_every_display_with_one_pill_and_never_takes_the_focus():
    host, made, attached = make(Native())
    assert host.show() is True
    assert [window.options["title"] for window in made] == ["Row-Bot stage", "Row-Bot stage", "Row-Bot pill"]
    assert attached == made  # Each through the attested bridge.
    for window in made:
        options = window.options
        # On Windows it is put on top as it is shown (reveal): pywebview's own way would take the focus.
        assert (options["hidden"], options["focus"], options["on_top"], options["transparent"]) == (
            True, False, sys.platform != "win32", True)
        assert options["url"].startswith("http://127.0.0.1:8476/app-v2/buddy-overlay?surface=")
    assert made[1].options["url"].endswith("surface=stage&display=-2560,0,2560,1400")
    assert made[2].options["url"].endswith(
        "surface=pill&display=0,0,3840,2100&displays=0,0,3840,2100;-2560,0,2560,1400")
    assert host.show() is True and len(made) == 3  # Asked again while open: nothing new.


@pytest.mark.parametrize("system", ["win32", "darwin"])
def test_no_white_box_shows_before_the_stage_has_drawn(system):
    """On Windows pywebview shows a transparent window as its page starts to load, though it is asked to hide it."""

    made: list[Window] = []
    native = Native()

    def create(**options):
        made.append(Window(options))
        return made[-1]

    host = StageHost(create_window=create, screens=lambda: [MAIN, LEFT], attach=lambda _window: None, port=8476,
                     native=native, platform=system, on_ui_thread=lambda function, *args: function(*args))
    host.show()
    if system == "win32":
        assert all(window.options["y"] >= max(MAIN.bottom, LEFT.bottom) for window in made)
    else:  # Hidden there until it is revealed; below the screens macOS would move it back.
        assert not any("y" in window.options for window in made)
    for window in made:
        stage_callback(host, window)({"action": "stage_ready"})
    # In its place before it is revealed.
    assert [call[0] for call in native.calls if call[0] in ("place", "reveal")] == ["place", "reveal"] * 3


def test_a_page_shows_only_once_drawn_the_stage_takes_no_clicks_and_the_pill_sits_top_centre():
    native = Native(scale=1.5)
    host, made, _ = make(native)
    host.show()
    stage, _left, pill = made
    assert stage_callback(host, stage)({"action": "stage_ready"}) == {"accepted": True}
    assert stage_callback(host, pill)({"action": "stage_ready"}) == {"accepted": True}
    # The app Row-Bot is using stays in front: pywebview's own show() would bring all of Row-Bot over it on a Mac.
    assert [call[1] for call in native.calls if call[0] == "reveal"] == ["Row-Bot stage", "Row-Bot pill"]
    assert not [window for window in made if ("show",) in window.calls]
    assert ("through", "Row-Bot stage", True) in native.calls
    assert ("through", "Row-Bot pill", False) in native.calls
    # A Mac app in full screen has its own desktop: the stage and the pill show there too.
    assert {call[1] for call in native.calls if call[0] == "every_space"} == {"Row-Bot stage", "Row-Bot pill"}
    assert ("place", "Row-Bot stage", Rect(0, 0, 3840, 2100)) in native.calls
    width = round(PILL_WIDTH * 1.5)
    assert native.calls[-2] == ("place", "Row-Bot pill", Rect((3840 - width) // 2, round(PILL_MARGIN * 1.5), width,
                                                             round(PILL_HEIGHT * 1.5)))


def test_the_pill_moves_to_a_known_display_and_edge_only_and_the_stage_cant_move_it():
    native = Native(scale=1.0)
    host, made, _ = make(native)
    host.show()
    stage, _left, pill = made
    move = {"action": "stage_pill", "side": "bottom", "display": [-2560, 0, 2560, 1400]}
    assert stage_callback(host, pill)(move) == {"accepted": True}
    assert native.calls[-1] == ("place", "Row-Bot pill", pill_frame(LEFT, 1.0, "bottom"))
    assert pill_frame(LEFT, 1.0, "bottom").y == 1400 - PILL_HEIGHT - PILL_MARGIN
    assert stage_callback(host, stage)(move) is None
    assert stage_callback(host, pill)({**move, "display": [0, 0, 10, 10]}) is None
    assert stage_callback(host, pill)({**move, "side": "left"}) is None
    assert stage_callback(host, pill)({"action": "layout", "expanded": True}) is None


def test_the_pill_grows_for_a_request_up_to_a_third_of_its_display_and_goes_back():
    native = Native(scale=1.5)
    host, made, _ = make(native)
    host.show()
    pill = stage_callback(host, made[2])
    ask = {"action": "stage_pill", "side": "bottom", "display": [0, 0, 3840, 2100]}
    assert pill({**ask, "height": 210}) == {"accepted": True}
    grown = native.calls[-1][2]
    assert (grown.width, grown.height) == (round(PILL_WIDTH * 1.5), 315)
    assert grown.bottom == 2100 - round(PILL_MARGIN * 1.5)  # It grows away from its edge.
    assert pill({**ask, "height": 5000}) == {"accepted": True}
    assert native.calls[-1][2].height == 700
    assert pill({**ask, "height": 3}) == {"accepted": True}
    assert native.calls[-1][2] == pill_frame(MAIN, 1.5, "bottom")
    assert pill(ask) == {"accepted": True}
    assert native.calls[-1][2] == pill_frame(MAIN, 1.5, "bottom")
    placed = len(native.calls)
    for height in (True, "300", None, float("nan"), float("inf")):
        assert pill({**ask, "height": height}) is None
    assert pill({**ask, "width": 900}) is None
    assert stage_callback(host, made[0])({**ask, "height": 210}) is None
    assert len(native.calls) == placed


def test_done_closes_every_stage_window_and_a_closed_window_answers_nothing():
    host, made, _ = make(Native())
    host.show()
    assert stage_callback(host, made[0])({"action": "stage_done"}) == {"accepted": True}
    assert all(("destroy",) in window.calls for window in made)
    assert host.open is False
    assert stage_callback(host, made[2])({"action": "stage_ready"}) is None


def test_without_the_os_helpers_or_a_display_there_is_no_stage_so_the_tk_bar_stays():
    host, made, _ = make(None)
    assert host.show() is False and made == []
    host, made, _ = make(Native(), displays=())
    assert host.show() is False and made == []


class Pet:
    def __init__(self, out: bool = True) -> None:
        self.calls: list[tuple] = []
        self.out = out

    def acting(self, on: bool) -> None:
        self.calls.append(("acting", on))

    def clear_of(self, x: float, y: float) -> None:
        self.calls.append(("clear_of", x, y))


def test_buddy_stands_aside_while_the_stage_is_up_and_only_the_pill_says_where_row_bot_acts():
    made: list[Window] = []
    buddy = Pet()

    def create(**options):
        made.append(Window(options))
        return made[-1]

    host = StageHost(create_window=create, screens=lambda: [MAIN], attach=None, port=8476, native=Native(),
                     on_ui_thread=lambda function, *args: function(*args), pet=buddy)
    assert host.show()
    stage, pill = made
    assert host.page(pill, {"action": "stage_target", "x": 1200, "y": 900}) == {"accepted": True}
    assert host.page(stage, {"action": "stage_target", "x": 1200, "y": 900}) is None
    assert host.page(pill, {"action": "stage_target", "x": float("nan"), "y": 900}) is None
    assert host.page(pill, {"action": "stage_target", "x": True, "y": 900}) is None
    host.hide()
    assert buddy.calls == [("acting", True), ("clear_of", 1200.0, 900.0), ("acting", False)]


def test_with_buddy_out_on_the_desktop_the_stage_draws_no_buddy_of_its_own():
    for out in (True, False):
        made: list[Window] = []

        def create(**options):
            made.append(Window(options))
            return made[-1]

        host = StageHost(create_window=create, screens=lambda: [MAIN], attach=None, port=8476, native=Native(),
                         on_ui_thread=lambda function, *args: function(*args), pet=Pet(out=out))
        assert host.show()
        stage, pill = made
        assert ("&pet=1" in stage.options["url"]) is out
        assert "&pet=1" not in pill.options["url"]  # the pill's Buddy is its own part
        host.hide()


def test_once_done_the_stage_takes_clicks_only_over_its_own_buttons_and_a_new_run_takes_none():
    """A card's Dismiss and teach mode's Show again work after Row-Bot is done; everywhere else, and from the
    moment Row-Bot works again, the stage lets every click through to the apps under it."""

    native = Native()
    made: list[Window] = []

    def create(**options):
        made.append(Window(options))
        return made[-1]

    host = StageHost(create_window=create, screens=lambda: [MAIN], attach=None, port=8476, native=native,
                     on_ui_thread=lambda function, *args: function(*args), poll_every=None)
    assert host.show()
    stage, pill = made
    through = lambda: [call[2] for call in native.calls if call[:2] == ("through", "Row-Bot stage")]  # noqa: E731

    dismiss = [3000, 400, 40, 40]
    assert host.page(stage, {"action": "stage_hit", "rects": [dismiss]}) == {"accepted": True}
    # Only the stage says where its buttons are, on its own display, a few at most.
    assert host.page(pill, {"action": "stage_hit", "rects": [dismiss]}) is None
    assert host.page(stage, {"action": "stage_hit", "rects": [[5000, 400, 40, 40]]}) is None
    assert host.page(stage, {"action": "stage_hit", "rects": [[3000, 400, True, 40]]}) is None
    assert host.page(stage, {"action": "stage_hit", "rects": [dismiss] * 9}) is None
    assert through() == []

    native.pointer = (3020, 420)
    assert host.track()
    native.pointer = (2000, 420)
    host.track()
    assert through() == [False, True]

    # Row-Bot works again: before anything else, the stage takes no click, even under the pointer.
    native.pointer = (3020, 420)
    host.track()
    assert host.show()
    assert through()[-1] is True and not host.track()

    assert host.page(stage, {"action": "stage_hit", "rects": [dismiss]}) == {"accepted": True}
    assert through()[-1] is False
    host.hide()
    assert not host.track()
