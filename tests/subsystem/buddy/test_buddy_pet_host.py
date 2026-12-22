"""The desktop pet's live loop with a fake window system and clock."""

import base64

import pytest

from row_bot.buddy import pet
from row_bot.buddy.overlay import ScreenArea
from row_bot.buddy.pet_host import WINDOW_HEIGHT, WINDOW_WIDTH, PetController

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


class FakeNative:
    def __init__(self):
        self.cursor_at = (0.0, 0.0)
        self.placed: list[pet.Rect] = []
        self.through: list[bool] = []
        self.front: pet.OtherWindow | None = None
        self.others: list[pet.OtherWindow] = []
        self.whole_screen = False
        self.shown: list[bool] = []
        self.on_top = 0
        self.screen_scale = lambda: 1.0

    mixed = False

    def mixed_scales(self):
        return self.mixed

    def keep_on_top(self, window):
        self.on_top += 1

    def prepare(self, window):
        return True

    def place(self, window, frame):
        self.placed.append(frame)
        return True

    def set_click_through(self, window, through):
        self.through.append(through)
        return True

    def cursor(self):
        return self.cursor_at

    def frame(self, window):
        return self.placed[-1] if self.placed else pet.Rect(0, 0, pet.PET_WIDTH, pet.PET_HEIGHT)

    def scale(self, window):
        return self.screen_scale()

    def windows(self):
        return list(self.others)

    def foreground(self):
        return self.front

    def full_screen(self):
        return self.whole_screen

    def show(self, window, shown):
        self.shown.append(shown)


class FakeHost:
    def __init__(self, screens):
        self.screens = screens
        self.rests: list[tuple[float, float]] = []
        self.config = {}

    def screen_areas(self):
        return self.screens

    def _factor(self):
        return 1.0

    def _on_ui(self, function, *args):
        function(*args)

    def _load_config(self):
        return self.config

    def pet_rest(self, x, y):
        self.rests.append((x, y))


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


SCREEN = ScreenArea(0, 0, 1920, 1040)
FLOOR_Y = 1040 - pet.PET_HEIGHT + pet.FOOT
#: Buddy's box in its window: the bottom centre.
BOX = [(WINDOW_WIDTH - pet.PET_WIDTH) / 2, WINDOW_HEIGHT - pet.PET_HEIGHT, pet.PET_WIDTH, pet.PET_HEIGHT]


def controller(x=400.0, y=300.0, *, drop=True):
    native, host, clock = FakeNative(), FakeHost([SCREEN]), Clock()
    control = PetController(host, native, clock=clock, threaded=False)
    control.attach(object(), x, y, drop=drop)
    return control, native, host, clock


def carry(control, x, y):
    """The person drags Buddy's box to (x, y): the window system reports where the window went."""
    control.moved(x - BOX[0], y - BOX[1])


def drawn(native):
    """Where Buddy is on screen: its place in the window, which the page never changes."""
    frame = native.placed[-1]
    return frame.x + BOX[0], frame.y + BOX[1]


def run(control, clock, seconds):
    for _ in range(round(seconds * 30)):
        clock.now += 1 / 30
        control.tick(clock.now)


def test_a_torn_off_buddy_falls_to_the_floor_and_rests_there():
    control, native, host, clock = controller()
    run(control, clock, 1.5)
    assert control.position() == (400, FLOOR_Y)
    assert drawn(native) == (400, FLOOR_Y)
    assert control.state()["landed"] == 1 and host.rests[-1] == (400, FLOOR_Y)


def test_a_popped_out_buddy_goes_to_sit_on_your_window_until_you_put_it_on_the_floor():
    control, native, host, clock = controller()
    run(control, clock, 1.5)
    assert control.position() == (400, FLOOR_Y)
    yours = pet.OtherWindow(4, pet.Rect(300, 500, 900, 400))
    native.front, native.others = yours, [yours]
    run(control, clock, 5)
    assert control.state()["perched"] and control.position()[1] == 500 - pet.PET_HEIGHT + pet.FOOT
    control.drag("start")
    carry(control, 400, 700)  # down to the floor, by hand
    control.drag("end")
    run(control, clock, 1.5)
    other = pet.OtherWindow(5, pet.Rect(900, 300, 900, 400))
    native.front, native.others = other, [yours, other]
    run(control, clock, 30)
    assert control.position() == (400, FLOOR_Y) and not control.state()["perched"]


def test_a_drop_on_a_title_bar_perches_and_it_rides_along():
    control, native, host, clock = controller(drop=False)
    native.others = [pet.OtherWindow(9, pet.Rect(300, 500, 900, 400))]
    control.drag("start")
    carry(control, 500, 500 - pet.PET_HEIGHT + 20)  # feet near the title bar
    control.drag("end")
    run(control, clock, 1.0)
    assert control.position()[1] == 500 - pet.PET_HEIGHT + pet.FOOT and control.state()["perched"]
    native.others = [pet.OtherWindow(9, pet.Rect(340, 450, 900, 400))]  # the window moved
    run(control, clock, 0.3)
    assert control.position() == (540, 450 - pet.PET_HEIGHT + pet.FOOT)


def test_only_the_silhouette_takes_clicks_and_a_drag_keeps_them():
    control, native, host, clock = controller(drop=False)
    cells = bytearray(pet.MASK_CELLS * pet.MASK_CELLS // 8)
    middle = 12 * pet.MASK_CELLS + 12
    cells[middle >> 3] |= 0x80 >> (middle & 7)
    control.hit(pet.parse_hit_mask({"pet": BOX,
                                    "cells": base64.b64encode(bytes(cells)).decode()}))
    native.cursor_at = (400 + 2, 300 + 2)  # a transparent corner
    run(control, clock, 0.1)
    assert native.through[-1] is True
    native.cursor_at = (400 + pet.PET_WIDTH / 2, 300 + pet.PET_HEIGHT / 2)
    run(control, clock, 0.1)
    assert native.through[-1] is False
    control.drag("start")
    native.cursor_at = (400 + 2, 300 + 2)
    run(control, clock, 0.1)
    assert native.through[-1] is False
    state = control.state()
    assert state["cursor"]["x"] == pytest.approx(2) and state["cursor"]["age"] >= 0


@pytest.mark.parametrize("main, other", [(1.5, 1.0), (1.0, 2.0)])
def test_dragged_between_screens_of_different_scales_buddy_stays_under_the_cursor(main, other):
    """The page's coordinates jump where the screens meet; the cursor's own don't (physical pixels)."""

    edge = 1920 * main
    native, clock = FakeNative(), Clock()
    host = FakeHost([SCREEN, ScreenArea(1920, 0, round(2560 * other / main), round(1440 * other / main))])
    host._factor = lambda: main
    native.mixed = True
    native.screen_scale = lambda: (
        other if native.placed and native.placed[-1].x + native.placed[-1].width / 2 >= edge else main)
    control = PetController(host, native, clock=clock, threaded=False)
    control.attach(object(), 1700.0, 300.0, drop=False)

    def held() -> tuple[float, float]:
        """Where the cursor is in the page: the spot on Buddy it holds."""
        frame, scale = native.placed[-1], native.screen_scale()
        return (native.cursor_at[0] - frame.x) / scale, (native.cursor_at[1] - frame.y) / scale

    frame = native.placed[-1]
    native.cursor_at = (frame.x + (BOX[0] + 60) * main, frame.y + (BOX[1] + 40) * main)
    assert control.drag("start") is True
    for step in range(60):
        native.cursor_at = (native.cursor_at[0] + 25, native.cursor_at[1] + 3)
        before = native.screen_scale()
        control.drag("move")
        if native.screen_scale() != before:
            control.drag("move")  # the window is on the other screen now: drawn at its scale from here
        assert held() == pytest.approx((BOX[0] + 60, BOX[1] + 40), abs=0.01)
    assert native.screen_scale() == other and native.placed[-1].width == WINDOW_WIDTH * other
    # Let go, Buddy lands straight below where it was held.
    middle = control.position()[0] + pet.PET_WIDTH / 2
    control.drag("end")
    run(control, clock, 2)
    assert control.position()[0] + pet.PET_WIDTH / 2 == pytest.approx(middle, abs=1)


def test_on_screens_of_one_scale_the_page_moves_the_window_as_it_always_did():
    control, native, host, clock = controller(drop=False)
    placed = len(native.placed)
    native.cursor_at = (500, 400)
    assert control.drag("start") is False
    native.cursor_at = (700, 500)
    assert control.drag("move") is False
    run(control, clock, 0.2)
    assert len(native.placed) == placed  # nothing but the page places it while it is dragged
    carry(control, 600, 400)
    assert control.drag("end") is False and control.position() == (600, 400)


def test_buddy_is_put_on_top_once_its_window_shows():
    control, native, host, clock = controller()
    assert native.on_top == 1


@pytest.mark.parametrize("x, side", [(0, "right"), (400, "right"), (1700, "left"), (1920 - pet.PET_WIDTH, "left")])
def test_opening_and_closing_the_bubble_never_moves_or_resizes_the_window(x, side):
    control, native, host, clock = controller(x, FLOOR_Y, drop=False)
    run(control, clock, 0.2)
    assert control.state()["side"] == side  # known before anything opens
    placed = list(native.placed)
    for _ in range(3):
        assert control.layout(True)["side"] == side
        run(control, clock, 0.2)
        control.layout(False)
        run(control, clock, 0.2)
    assert native.placed == placed and control.position() == (x, FLOOR_Y)


def test_the_side_stays_while_the_bubble_is_open_and_buddy_is_carried_across():
    control, native, host, clock = controller(400, FLOOR_Y, drop=False)
    control.layout(True)
    control.drag("start")
    carry(control, 1700, FLOOR_Y)
    assert control.state()["side"] == "right"
    control.drag("end")
    control.layout(False)
    assert control.state()["side"] == "left"


def test_the_empty_room_around_buddy_never_takes_a_click():
    control, native, host, clock = controller(400, FLOOR_Y, drop=False)
    beside = (400 + pet.PET_WIDTH + 60, FLOOR_Y + 20)  # where the bubble opens
    native.cursor_at = beside
    run(control, clock, 0.1)
    assert native.through[-1] is True
    native.cursor_at = (400 + pet.PET_WIDTH / 2, FLOOR_Y + pet.PET_HEIGHT / 2)
    run(control, clock, 0.1)
    assert native.through[-1] is True  # nor Buddy, until the page has said where it is drawn
    native.cursor_at = beside
    _silhouette_everywhere(control, bubble=[BOX[0] + pet.PET_WIDTH + 8, 8, 380, 236])
    run(control, clock, 0.1)
    assert native.through[-1] is False  # the open bubble does
    control.layout(True)
    control.layout(False)
    run(control, clock, 0.1)
    assert native.through[-1] is True  # at once when it closes, before the page's next mask


def test_it_follows_you_to_another_window_but_not_while_its_bubble_is_open():
    control, native, host, clock = controller(drop=False)
    perch = pet.OtherWindow(1, pet.Rect(200, 600, 900, 300))
    native.others = [perch]
    control.drag("start")
    carry(control, 400, 600 - pet.PET_HEIGHT + 20)
    control.drag("end")
    run(control, clock, 1.0)
    other = pet.OtherWindow(2, pet.Rect(800, 200, 900, 500))
    native.front, native.others = other, [perch, other]
    control.layout(True)
    run(control, clock, 5)
    assert control.state()["perched"] and control.position()[1] == 600 - pet.PET_HEIGHT + pet.FOOT
    control.layout(False)
    run(control, clock, 5)
    assert control.position()[1] == 200 - pet.PET_HEIGHT + pet.FOOT
    host.config["follow_windows"] = False
    third = pet.OtherWindow(3, pet.Rect(100, 400, 900, 500))
    native.front, native.others = third, [other, third]
    run(control, clock, 30)
    assert control.position()[1] == 200 - pet.PET_HEIGHT + pet.FOOT  # following is off


def _silhouette_everywhere(control, bubble=None):
    cells = base64.b64encode(b"\xff" * (pet.MASK_CELLS * pet.MASK_CELLS // 8)).decode()
    control.hit(pet.parse_hit_mask({"pet": BOX, "cells": cells, "bubble": bubble}))


def test_while_row_bot_uses_the_computer_its_clicks_pass_through_buddy_and_buddy_hops_clear_of_them():
    control, native, host, clock = controller(400, FLOOR_Y, drop=False)
    _silhouette_everywhere(control)
    native.cursor_at = (400 + pet.PET_WIDTH / 2, FLOOR_Y + pet.PET_HEIGHT / 2)
    run(control, clock, 0.1)
    assert native.through[-1] is False  # the person can click Buddy

    control.acting(True)
    run(control, clock, 0.1)
    assert native.through[-1] is True  # Row-Bot's click on Buddy's spot reaches the app under it

    target = (400 + pet.PET_WIDTH / 2, FLOOR_Y + 40)
    assert control.clear_of(*target)
    run(control, clock, 1.5)
    x, y = control.position()
    assert y == FLOOR_Y and (x + pet.PET_WIDTH + pet.CLEAR_MARGIN <= target[0] or x - pet.CLEAR_MARGIN >= target[0])
    assert not control.clear_of(*target)  # already clear
    yours = pet.OtherWindow(4, pet.Rect(300, 500, 900, 400))
    native.front, native.others = yours, [yours]
    run(control, clock, 30)
    assert control.position() == (x, y)  # it doesn't follow windows while Row-Bot works

    control.acting(False)
    native.cursor_at = (x + pet.PET_WIDTH / 2, y + pet.PET_HEIGHT / 2)  # over Buddy where it now sits
    run(control, clock, 0.1)
    assert native.through[-1] is False


def test_buddy_hides_while_another_app_has_the_whole_screen_and_comes_back_after():
    control, native, host, clock = controller(400, FLOOR_Y, drop=False)
    native.whole_screen = True
    run(control, clock, 0.5)
    assert native.shown == [False]
    assert not control.clear_of(400 + pet.PET_WIDTH / 2, FLOOR_Y + 40)  # hidden: nothing to move
    native.whole_screen = False
    run(control, clock, 0.5)
    assert native.shown == [False, True]


def test_buddy_stays_out_while_row_bots_own_stage_covers_the_screen():
    # Windows reports the stage (a screen-sized window above the rest) as a full-screen app.
    control, native, host, clock = controller(400, FLOOR_Y, drop=False)
    control.acting(True)
    native.whole_screen = True
    run(control, clock, 2)
    assert native.shown == []
    target = (400 + pet.PET_WIDTH / 2, FLOOR_Y + 40)
    assert control.clear_of(*target)  # it still hops clear of where Row-Bot acts

    control.acting(False)  # the stage closed, and another app really has the whole screen
    run(control, clock, 0.5)
    assert native.shown == [False]


def test_the_clear_spot_is_on_the_floor_beside_the_target_and_stays_on_screen():
    screens = [SCREEN]
    assert pet.clear_of((400, FLOOR_Y), (1000, 500), screens) is None  # not under Buddy
    near_left = pet.clear_of((0, FLOOR_Y), (40, FLOOR_Y + 60), screens)
    assert near_left is not None and near_left[0] >= 40 + pet.CLEAR_MARGIN  # no room on the left: the right
    near_right = pet.clear_of((1920 - pet.PET_WIDTH, FLOOR_Y), (1900, FLOOR_Y + 60), screens)
    assert near_right is not None and near_right[0] + pet.PET_WIDTH + pet.CLEAR_MARGIN <= 1900


def test_the_page_says_where_buddy_takes_clicks_once_even_before_its_window_shows():
    native, host, clock = FakeNative(), FakeHost([SCREEN]), Clock()
    control = PetController(host, native, clock=clock, threaded=False)
    _silhouette_everywhere(control)
    control.attach(object(), 400, FLOOR_Y, drop=False)
    native.cursor_at = (400 + pet.PET_WIDTH / 2, FLOOR_Y + pet.PET_HEIGHT / 2)
    run(control, clock, 0.1)
    assert native.through[-1] is False
    control.detach()  # hidden, then shown again: the same page
    control.attach(object(), 400, FLOOR_Y, drop=False)
    run(control, clock, 0.1)
    assert native.through[-1] is False
    control.detach(closed=True)  # a new window's page hasn't said yet
    control.attach(object(), 400, FLOOR_Y, drop=False)
    run(control, clock, 0.1)
    assert native.through[-1] is True


class Screens(FakeNative):
    """Windows with screens of different scales: physical pixels, and a window has the scale of the screen
    that holds most of it."""

    def __init__(self, areas):
        super().__init__()
        self.areas = areas  # (physical area, scale), the main screen first

    def scale(self, window):
        if not self.placed:
            return self.areas[0][1]
        frame = self.placed[-1]

        def held(area):
            width = min(frame.x + frame.width, area.x + area.width) - max(frame.x, area.x)
            height = min(frame.y + frame.height, area.y + area.height) - max(frame.y, area.y)
            return max(0, width) * max(0, height)

        return max(self.areas, key=lambda item: held(item[0]))[1]


class ScaledHost(FakeHost):
    """Places in the main screen's DIPs, as ``BuddyWindowHost`` gives them."""

    def __init__(self, areas):
        self.factor = areas[0][1]
        super().__init__([ScreenArea(round(a.x / self.factor), round(a.y / self.factor), round(a.width / self.factor),
                                     round(a.height / self.factor)) for a, _scale in areas])

    def _factor(self):
        return self.factor


WIDE, SMALL = ScreenArea(0, 0, 3840, 2100), ScreenArea(3840, 0, 1920, 1040)
MIXED = {"main at 150 %, second at 100 %": [(WIDE, 1.5), (SMALL, 1.0)],
         "main at 100 %, second at 150 %": [(ScreenArea(0, 0, 1920, 1040), 1.0), (ScreenArea(1920, 0, 3840, 2100), 1.5)],
         "main at 100 %, second at 200 %": [(ScreenArea(0, 0, 1920, 1040), 1.0), (ScreenArea(1920, 0, 2880, 1800), 2.0)]}


def feet(native):
    """Buddy's middle and feet on screen, in physical pixels, as the page draws it at its screen's scale."""
    frame, scale = native.placed[-1], native.scale(None)
    return frame.x + frame.width / 2, frame.y + frame.height - pet.FOOT * scale


@pytest.mark.parametrize("areas", MIXED.values(), ids=MIXED.keys())
def test_the_window_keeps_the_scale_of_the_screen_buddy_stands_on(areas):
    """The wide window reaches onto the next screen long before Buddy does."""
    native, host, clock = Screens(areas), ScaledHost(areas), Clock()
    control = PetController(host, native, clock=clock, threaded=False)
    edge = areas[1][0].x
    for number, (area, scale) in enumerate(areas):
        box = pet.PET_WIDTH * scale
        # Against the shared edge and well away from it: Buddy whole on this screen.
        for left in ((edge - box, edge - box - 300) if number == 0 else (edge, edge + 300)):
            # A Buddy drawn smaller than its box keeps the box on the screen.
            x = max((left + box / 2) / host.factor - pet.PET_WIDTH / 2, host.screens[number].x)
            left = (x + pet.PET_WIDTH / 2) * host.factor - box / 2
            y = (area.y + area.height) / host.factor - pet.PET_HEIGHT + pet.FOOT
            control.attach(object(), x, y, drop=False)
            run(control, clock, 0.3)
            frame = native.placed[-1]
            assert native.scale(None) == scale
            assert (frame.width, frame.height) == (WINDOW_WIDTH * scale, WINDOW_HEIGHT * scale)
            assert feet(native) == pytest.approx((left + box / 2, area.y + area.height), abs=1)
            # The cursor on Buddy's middle is on Buddy's middle for the page too.
            middle = (left + box / 2, frame.y + frame.height - pet.PET_HEIGHT * scale / 2)
            _silhouette_everywhere(control)
            native.cursor_at = middle
            run(control, clock, 0.1)
            assert native.through[-1] is False
            assert control.state()["cursor"]["x"] == pytest.approx(pet.PET_WIDTH / 2, abs=1)
            # Opening and closing the bubble moves nothing here either.
            before = len(native.placed)
            control.layout(True)
            run(control, clock, 0.2)
            control.layout(False)
            run(control, clock, 0.2)
            assert all(item == frame for item in native.placed[before:])


def test_a_window_carried_to_a_screen_with_another_scale_takes_its_size_once_let_go():
    areas = MIXED["main at 150 %, second at 100 %"]
    native, host, clock = Screens(areas), ScaledHost(areas), Clock()
    control = PetController(host, native, clock=clock, threaded=False)
    control.attach(object(), 300, 300, drop=False)
    control.drag("start")
    native.placed.append(pet.Rect(4200, 100, WINDOW_WIDTH * 1.5, WINDOW_HEIGHT * 1.5))  # the page moves the window
    control.moved(4200 / 1.5, 100 / 1.5)
    before = len(native.placed)
    run(control, clock, 0.3)
    assert len(native.placed) == before  # nothing pulls at it in the person's hand
    middle = feet(native)[0]
    control.drag("end")
    run(control, clock, 1.5)
    assert native.placed[-1].width == WINDOW_WIDTH and feet(native) == pytest.approx((middle, 1040), abs=1)


def test_a_larger_buddy_stands_whole_at_its_screens_edge():
    areas = MIXED["main at 100 %, second at 200 %"]
    native, host, clock = Screens(areas), ScaledHost(areas), Clock()
    control = PetController(host, native, clock=clock, threaded=False)
    control.attach(object(), 1920 + 2880 - pet.PET_WIDTH, 1800 - pet.PET_HEIGHT + pet.FOOT, drop=False)
    run(control, clock, 0.3)
    assert feet(native)[0] == 1920 + 2880 - pet.PET_WIDTH  # half its doubled width from the edge
    assert control.state()["side"] == "left"
