"""Buddy's presence bus (WP1): bounded, ordered events, the scene a new stage draws, and who is showing them."""

from __future__ import annotations

import asyncio
import math

import pytest

from row_bot.buddy import presence
from row_bot.buddy.presence import PresenceBus

pytestmark = [pytest.mark.subsystem]


def test_builders_keep_words_short_and_refuse_what_the_stage_cant_draw():
    event = presence.state("acting", label="x" * 300, app="Notepad", rect=(10, 20, 300, 200))
    assert len(event["label"]) == 80 and event["label"].endswith("…")
    assert event["rect"] == [10.0, 20.0, 300.0, 200.0]
    assert presence.typing("  two\n words  ")["text"] == "two words"
    for bad in (lambda: presence.point(math.nan, 1), lambda: presence.point(1, math.inf),
                lambda: presence.state("asleep"), lambda: presence.annotate("star", rect=(0, 0, 1, 1)),
                lambda: presence.annotate("circle"), lambda: presence.caption("x", near=(0, 0, -1, 4))):
        with pytest.raises(ValueError):
            bad()
    arrow = presence.annotate("arrow", points=[(0, 0), (40, 30)], text="Here")
    assert arrow["points"] == [[0.0, 0.0], [40.0, 30.0]]


def test_a_new_stage_draws_the_scene_since_the_latest_state_and_a_reader_catches_up_in_order():
    bus = PresenceBus(limit=4)
    bus.publish(presence.state("acting", app="Notepad"))
    bus.publish(presence.point(1, 2))
    bus.publish(presence.state("paused", label="Paused while you use the computer"))
    bus.publish(presence.point(3, 4))

    assert [event["kind"] for event in bus.scene()] == ["state", "point"]
    assert bus.scene()[0]["state"] == "paused"
    assert [event["seq"] for event in bus.after(2)] == [3, 4]
    assert bus.after(4) == []
    bus.publish(presence.clear())
    bus.publish(presence.clear())
    # Events 1 and 2 are gone: a reader that last saw 1 starts again from the scene.
    assert bus.after(1) is None


def test_the_stage_and_pill_are_counted_while_they_show_and_listeners_hear_them():
    bus = PresenceBus(motion=lambda: "expressive")
    heard: list[dict[str, int]] = []
    stop = bus.listen(heard.append)
    assert bus.lead() == 0.0  # Nobody draws the spark: actions don't wait for it.
    with bus.showing("stage"), bus.showing("pill"):
        assert bus.surfaces() == {"stage": 1, "pill": 1}
        assert bus.lead() == presence.MOTION_LEAD["expressive"]
    assert bus.surfaces() == {"stage": 0, "pill": 0}
    assert heard == [{"stage": 1, "pill": 0}, {"stage": 1, "pill": 1}, {"stage": 1, "pill": 0},
                     {"stage": 0, "pill": 0}]
    stop()
    with bus.showing("stage"):
        pass
    assert len(heard) == 4


def test_a_stream_wakes_when_an_event_is_published_from_another_thread():
    bus = PresenceBus()

    async def run() -> bool:
        watch = bus.watch(asyncio.get_running_loop())
        try:
            loop = asyncio.get_running_loop()
            loop.run_in_executor(None, bus.publish, presence.clear())
            return await watch.changed(timeout=5)
        finally:
            watch.close()

    assert asyncio.run(run()) is True
