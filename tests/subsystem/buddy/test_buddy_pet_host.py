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
        return 1.0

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
    assert native.through[-1] is True  # even before the page has read Buddy's silhouette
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
