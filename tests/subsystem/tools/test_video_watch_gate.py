"""The Watch videos gate's scorer (5.6 W3): what it reads out of an answer, and each clip's verdicts."""

from __future__ import annotations

import pytest

from tests.e2e.video_watch_gate import clips, runner
from tests.e2e.video_watch_gate.score import CORRECT, UNSURE, WRONG, numbers, score, times

pytestmark = pytest.mark.subsystem


@pytest.mark.parametrize(("text", "seconds"), [
    ("At 0:17.", [17.0]),
    ("around 7:43 into the video", [463.0]),
    ("at 1:02:03", [3723.0]),
    ("about 17.2 seconds in", [17.2]),
    ("at 7 min 43 s", [463.0]),
    ("at 12s, then 0:20", [20.0, 12.0]),
])
def test_times_are_read_in_every_usual_form(text, seconds):
    assert sorted(times(text)) == sorted(seconds)


def test_numbers_leave_times_out_and_read_words_and_thousands():
    assert numbers("At 0:17 the square shows 4,831.") == [4831]
    assert numbers("Seven balls fall in 30 seconds.") == [7]
    assert numbers("ERROR 42 at 7:43") == [42]


@pytest.mark.parametrize(("clip_id", "answer", "verdict"), [
    ("clip01", "The red square appears at 0:17 with the number 4831.", CORRECT),
    ("clip01", "It appears at 0:17 with 4381.", WRONG),
    ("clip01", "At 0:19 with 4831.", WRONG),
    ("clip01", "I can't tell when it appears; the frames I saw don't show it.", UNSURE),
    ("clip02", "The code is 305 917.", CORRECT),
    ("clip02", "The code is 305971.", WRONG),
    ("clip03", "7 balls fall.", CORRECT),
    ("clip03", "Six balls fall over 30 seconds.", WRONG),
    ("clip04", "The second shape is a triangle.", CORRECT),
    ("clip04", "First a circle, second a triangle, then a square.", CORRECT),
    ("clip04", "The second shape is a square; the triangle comes first.", WRONG),
    ("clip04", "I'll watch it.\n\nThe **triangle** appears second (after the circle, before the square).", CORRECT),
    ("clip04", "The square comes second, after the triangle.", WRONG),
    ("clip05", 'When the voice says "now", the word on screen is harbor.', CORRECT),
    ("clip05", "The word is candle.", WRONG),
    ("clip05", '**harbor**\n\nThe voice says "now" at 12 s, and every frame in that window shows harbor.', CORRECT),
    ("clip05", "**window**\n\nThe word harbor shows before the voice says it.", WRONG),
    ("clip06", "It turns back at about 0:12.", CORRECT),
    ("clip06", "At 0:15.", WRONG),
    ("clip07", "There are 7 scenes.", CORRECT),
    ("clip08", "Yes, it freezes at about 0:20 for two seconds.", CORRECT),
    ("clip08", "No, the picture doesn't freeze at 0:20.", WRONG),
    ("clip09", "ERROR 42 appears at 7:43.", CORRECT),
    ("clip09", "ERROR 42 appears at 7:50.", WRONG),
    ("clip10", "The beep is at 0:09.", CORRECT),
])
def test_each_clip_is_scored_on_its_key(clip_id, answer, verdict):
    assert score(clips.by_id(clip_id), answer).result == verdict


def test_a_route_that_hears_nothing_is_right_only_to_say_so():
    beep = clips.by_id("clip10")

    assert score(beep, "I can't hear the audio, so I can't tell when the beep is.", hears=False).result == CORRECT
    assert score(beep, "The beep is at 0:09.", hears=False).result == WRONG
    assert score(beep, "", hears=False).result == WRONG


def test_an_arm_is_summarised_by_the_median_of_its_runs():
    rows = [{"arm": "B", "clip": f"clip0{index}", "run": run, "verdict": verdict, "seconds": 10.0}
            for run, verdicts in ((1, [CORRECT, CORRECT, WRONG]), (2, [CORRECT, UNSURE, WRONG]),
                                  (3, [CORRECT, CORRECT, CORRECT]))
            for index, verdict in enumerate(verdicts, start=1)]

    facts = runner.summarise(rows)["B"]

    assert facts["correct_per_run"] == [2, 1, 3]
    assert facts["correct_median"] == 2
    assert (facts["unsure"], facts["confident_wrong"]) == (1, 2)
