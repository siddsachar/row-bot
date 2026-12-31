"""The finished check (C8): what Row-Bot reads in every video it makes before it says the video is done.

The render's plan is real (``build_plan``), the footage is tiny real clips (PyAV), and ffmpeg's one read is its
real words (as ffmpeg 7.1 prints them) unless ffmpeg is on this computer; the vision model is a fake.
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from row_bot import video_check
from row_bot.video_check import Footage, Measures, Render
from row_bot.video_editing import InputVideo, SceneCut, Step, TextBox, VideoInfo, build_plan
from tests.helpers.media_files import video

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

WIDE = VideoInfo(duration=3.0, width=640, height=360, fps=10.0, has_audio=False)
MINUTE = VideoInfo(duration=60.0, width=1280, height=720, fps=30.0, has_audio=True)
FINE = Measures(loudness=-16.0, peak=-1.6)


def _ebur128(integrated: str, peak: str) -> str:
    """ffmpeg's ebur128 summary, as it prints it."""
    return (f"[Parsed_ebur128_0 @ 000001c630400600] Summary:\n\n  Integrated loudness:\n    I:         {integrated} LUFS\n"
            "    Threshold: -31.8 LUFS\n\n  Loudness range:\n    LRA:         0.0 LU\n    Threshold: -41.8 LUFS\n\n"
            f"  True peak:\n    Peak:      {peak} dBFS\n")


@pytest.fixture
def clips(tmp_path):
    av = pytest.importorskip("av")
    try:
        av.codec.Codec("libx264", "w")
    except Exception:
        pytest.skip("No H.264 encoder in this copy")

    def made(name: str, **options) -> InputVideo:
        video(tmp_path / name, sound=False, **options)
        width, height = options.get("size", (320, 180))
        return InputVideo(path=name, info=VideoInfo(duration=3.0, width=width, height=height, fps=10.0,
                                                    has_audio=False))

    return made


def _render(inputs, scenes, *, aspect="", style="", footage=(), folder=None) -> Render:
    step = Step(op="scenes", scenes=scenes, aspect=aspect, style=style)
    plan = build_plan(inputs, [step], "output.mp4")
    return Render(plan=plan, inputs=inputs, step=step, footage=list(footage), folder=folder)


def test_one_read_measures_loudness_and_true_peak_black_still_and_jumping_stretches():
    args = " ".join(video_check.measure_arguments("output.mp4", has_audio=True, narrated=True))
    assert "ebur128=peak=true" in args and "volumedetect" not in args, "loudness in LUFS, not a mean volume"
    assert all(name in args for name in ("blackdetect", "freezedetect", "scdet", "silencedetect"))
    assert "scale=480" in args, "the picture is read shrunk: the check stays quick next to the render"
    assert "-af" not in video_check.measure_arguments("output.mp4", has_audio=False)
    assert "silencedetect" not in " ".join(video_check.measure_arguments("output.mp4", has_audio=True))

    read = video_check.read_measures(
        "[scdet @ 000001c62f4dd980] lavfi.scd.score: 36.256, lavfi.scd.time: 3\n" + _ebur128("-21.8", "-17.6")
        + "black_start:2 black_end:4 black_duration:2\n", MINUTE)
    assert (read.loudness, read.peak, read.black, read.jumps) == (-21.8, -17.6, [(2.0, 4.0)], [(3.0, 36.256)])


def test_the_read_says_how_much_each_frame_differs_from_the_one_before_it():
    printed = ("frame:0    pts:0       pts_time:0\nlavfi.scd.mafd=0.000\n"
               "frame:1    pts:512     pts_time:0.0333333\nlavfi.scd.mafd=0.042\n")
    assert video_check.read_measures("", WIDE, steps=printed).steps == [(0.0, 0.0), (0.0333333, 0.042)]


def test_a_quiet_mix_a_loud_one_and_peaks_that_clip_need_fixing():
    def sound(integrated: str, peak: str) -> list[str]:
        result = video_check.checks(MINUTE, video_check.read_measures(_ebur128(integrated, peak), MINUTE), [])
        return [line for line in result.lines if line.startswith("Sound")] + [str(result.passed)]

    assert sound("-16.0", "-1.6") == ["Sound: -16.0 LUFS, peaks -1.6 dBTP.", "True"]
    assert sound("-28.4", "-12.0") == ["Sound: too quiet (-28.4 LUFS; keep it between -23 and -9 LUFS, -14 suits "
                                       "most videos). Turn the voice or music up.", "False"]
    assert sound("-6.5", "-0.4")[0].startswith("Sound: too loud (-6.5 LUFS") and sound("-6.5", "-0.4")[1] == "False"
    assert sound("-14.0", "-0.3")[0].startswith("Sound: its peaks reach -0.3 dBTP, enough to crackle on phones")
    assert sound("-70.0", "-inf")[0].startswith("Sound: too quiet (silent;")
    silent = video_check.checks(WIDE, video_check.read_measures("", WIDE), [])
    assert not silent.passed and silent.lines[1].startswith("Sound: none.")


def test_a_video_asked_for_without_sound_passes_and_says_so_but_one_with_sound_is_checked_as_ever():
    """"No voice, no music" was marked Needs a look only for having no sound (19 Dec)."""
    nothing = video_check.checks(WIDE, video_check.read_measures("", WIDE), [], silent=True)
    assert nothing.passed and "Sound: none, as asked." in nothing.lines and nothing.lines[-1] == "Result: passed."
    track = video_check.checks(MINUTE, video_check.read_measures(_ebur128("-70.0", "-inf"), MINUTE), [], silent=True)
    assert track.passed and "Sound: none, as asked." in track.lines, "a clip's own silent track is none too"
    loud = video_check.checks(MINUTE, video_check.read_measures(_ebur128("-6.5", "-0.4"), MINUTE), [], silent=True)
    assert not loud.passed, "a clip's own loud sound still needs fixing"


def test_a_brand_kit_set_quiet_for_broadcast_is_never_called_too_quiet():
    """C6: a mix brought to the kit's -24 (or -23) lands there, or a little under: that's as asked, not a fix. The
    remakes it would ask for couldn't fix it."""
    def sound(integrated: str, target: float | None) -> tuple[bool, list[str]]:
        result = video_check.checks(MINUTE, video_check.read_measures(_ebur128(integrated, "-3.0"), MINUTE), [],
                                    target=target)
        return result.passed, [line for line in result.lines if line.startswith("Sound")]

    assert sound("-24.3", -24) == (True, ["Sound: -24.3 LUFS, peaks -3.0 dBTP."])
    assert sound("-23.4", -23)[0] and sound("-25.9", -24)[0]
    assert sound("-30.0", -24) == (False, ["Sound: too quiet (-30.0 LUFS; keep it between -26 and -9 LUFS; this "
                                           "video's mix aims at -24, the brand kit's loudness). Turn the voice or "
                                           "music up."])
    assert sound("-23.4", -14)[0] is False and sound("-23.4", None)[0] is False, "-14 and no kit: as before"
    assert sound("-14.2", -14) == sound("-14.2", None) == (True, ["Sound: -14.2 LUFS, peaks -3.0 dBTP."])


def test_a_frozen_or_black_stretch_and_a_narrations_quiet_gaps_need_fixing():
    """The Release kit's demo said 3 s of each 18 s scene and held the picture for 14 s: "Sound: present" passed it."""
    loud = _ebur128("-16.0", "-2.0")
    held = video_check.checks(MINUTE, video_check.read_measures(
        loud + "lavfi.freezedetect.freeze_start: 4.4\nlavfi.freezedetect.freeze_duration: 14.2\n", MINUTE), [])
    assert not held.passed and "Still: 0:04.4 for 14 s: too long to watch. Cut those parts shorter or speed them " \
                                "up." in held.lines
    short = video_check.checks(MINUTE, video_check.read_measures(
        loud + "lavfi.freezedetect.freeze_start: 12.2\nlavfi.freezedetect.freeze_duration: 4.1\n"
        "black_start:0 black_end:0.6 black_duration:0.6\n", MINUTE), [])
    assert short.passed and "Black: none." in short.lines, "a fade-in at the start isn't a problem"
    assert "Still: 0:12.2 for 4 s (fine if nothing should move there)." in short.lines
    # Under the voice a viewer reads along: a narrated picture may hold up to 20 s, not longer.
    spoken = loud + "lavfi.freezedetect.freeze_start: 4.4\n"
    assert video_check.checks(MINUTE, video_check.read_measures(spoken + "lavfi.freezedetect.freeze_duration: 14.2\n",
                                                                 MINUTE, narrated=True), [], narrated=True).passed
    gappy = video_check.checks(MINUTE, video_check.read_measures(
        loud + "silence_start: 2.87\nsilence_end: 18.04 | silence_duration: 15.17\nsilence_start: 57.5\n", MINUTE,
        narrated=True), [], narrated=True)
    assert "Quiet: 0:02.9–0:18 with no voice. Give those parts a line, or cut them shorter." in gappy.lines
    black = video_check.checks(MINUTE, video_check.read_measures(loud + "black_start:20 black_end:23\n", MINUTE), [])
    assert "Black: 0:20–0:23. Cut it, or put a picture there." in black.lines and not black.passed


def test_a_clip_shown_far_larger_than_it_was_made_is_soft_and_a_little_larger_is_worth_a_look(clips, tmp_path):
    """Past 2× (a small clip at full size, a 720p clip zoomed in) a scene needs fixing; from 1.5× to 2× (a camera's
    zoom on a recording, a wide clip in a tall export) it's worth a look but doesn't hold the video back."""
    sharp, small = clips("sharp.mp4", size=(640, 360)), clips("small.mp4", size=(264, 148))
    render = _render([sharp, small], [SceneCut(input=0, end=3), SceneCut(input=1, end=3),
                                      SceneCut(input=0, end=3, zoom=(0.2, 0.2, 0.625, 0.625))], folder=tmp_path)

    found = [(item.line, item.fix) for item in video_check.findings(render, FINE)]
    assert found == [
        ("Scene 2, 0:03–0:06: soft. Its 264×148 footage is shown 2.4× larger. Use a sharper or larger copy.", True),
        ("Check scene 3, 0:06–0:09: a little soft. Its 640×360 footage is shown 1.6× larger, zoomed in 1.6×. Use a "
         "sharper or larger copy, or zoom in less.", False)], "scene 1 shows its footage as it was made"
    assert not video_check.checks(WIDE, FINE, video_check.findings(render, FINE)).passed, "2.4× needs fixing"
    gentle = _render([sharp], [SceneCut(input=0, end=3, zoom=(0.2, 0.2, 0.7, 0.7))], folder=tmp_path)
    assert video_check.findings(gentle, FINE) == [], "1.4× larger is still sharp enough"

    # The same wide footage exported tall: cropped to fill 9:16, its middle is shown 1.8× larger.
    tall = Step(op="scenes", scenes=[SceneCut(input=0, end=3)], aspect="9:16")
    drawn = build_plan([InputVideo("scenes.mp4", VideoInfo(3.0, 360, 640, 10.0, False))], [tall], "output.mp4")
    export = video_check.findings(Render(plan=drawn, inputs=[sharp], step=tall, folder=tmp_path), FINE)
    assert [item.line for item in export] == [
        "Check scene 1, 0:00–0:03: a little soft. Its 640×360 footage is shown 1.8× larger. Use a sharper or larger "
        "copy, or show its whole picture (fit)."]
    assert video_check.checks(WIDE, FINE, export).passed, "a tall export of wide footage is ready to share"


def test_a_caption_over_what_is_being_clicked_needs_fixing_and_one_clear_of_it_doesnt():
    recording = [InputVideo("input-1.mp4", VideoInfo(6.0, 640, 360, 30.0, False))]
    scenes = [SceneCut(input=0, end=6, line="Now send the note to every customer.", voice_seconds=5.0)]
    at_the_bottom = Footage(actions=((1.0, 2.0, "click", 0.45, 0.88, 0.1, 0.06, 'button "Send"'),))
    at_the_top = Footage(actions=((1.0, 2.0, "click", 0.45, 0.10, 0.1, 0.06, 'button "Send"'),
                                  (3.0, 4.0, "open", 0.0, 0.0, 1.0, 1.0, "example.com")))

    covered = video_check.findings(_render(recording, scenes, style="caption", footage=[at_the_bottom]), FINE)
    assert [item.line for item in covered] == [
        "Scene 1, 0:01: the caption covers what's being done (button \"Send\"). Frame the scene so it shows higher "
        "(its zoom), or move or shorten the words."]
    assert video_check.findings(_render(recording, scenes, style="caption", footage=[at_the_top]), FINE) == []
    assert video_check.findings(_render(recording, scenes, footage=[at_the_bottom]), FINE) == [], "no captions"


def test_words_at_the_edge_of_a_tall_export_reach_its_safe_area_and_captions_stay_clear_of_it():
    tall = [InputVideo("scenes.mp4", VideoInfo(6.0, 1080, 1920, 30.0, False))]
    # A web address as a scene's title: one word, too long for the frame's width.
    scenes = [SceneCut(input=0, end=6, card="shop.example.com/collections/summer-ceramics", line="Done.",
                       voice_seconds=2.0)]
    found = video_check.findings(_render(tall, scenes, aspect="9:16", style="caption"), FINE)
    assert [item.line for item in found] == [
        "Scene 1, 0:00.3: the scene's title reaches into the 9:16 video's right edge, where apps lay their own "
        "buttons and captions. Shorten it."], "the long title only: the caption is laid clear of the app's buttons"
    short = [SceneCut(input=0, end=6, card="Shipped", line="Done.", voice_seconds=2.0)]
    assert video_check.findings(_render(tall, short, aspect="9:16", style="caption"), FINE) == []
    wide = [InputVideo("scenes.mp4", VideoInfo(6.0, 1920, 1080, 30.0, False))]
    assert video_check.findings(_render(wide, scenes, style="caption"), FINE) == [], "a wide video has no safe area"


def test_a_title_and_a_caption_over_each_other_need_fixing_only_while_both_show():
    tall = InputVideo("tall.mp4", VideoInfo(duration=10.0, width=360, height=640, fps=30.0, has_audio=False))
    render = _render([tall], [SceneCut(input=0, end=8, card="Sign up", line="Open the page. Then press the button.")],
                     style="caption")
    assert video_check.findings(render, FINE) == [], "made clear of each other"
    title = next(text for text in render.plan.texts if text.kind == "title")
    captions = [text for text in render.plan.texts if text.kind == "caption"]
    others = [text for text in render.plan.texts if text.kind != "title"]
    over = replace(title, y=captions[0].y - title.height // 2)
    render.plan.texts = [over, *others]
    found = video_check.findings(render, FINE)
    assert [finding.fix for finding in found] == [True]
    assert found[0].line == ("Scene 1, 0:00.3: the scene's title and the caption cover each other. Shorten or move the "
                             "title, or choose another caption style.")
    render.plan.texts = [replace(over, start=captions[-1].end), *others]
    assert video_check.findings(render, FINE) == [], "one after the other is fine"


def test_with_no_model_to_look_a_sudden_change_inside_a_scene_is_named_but_no_cut_between_scenes_or_recordings_page(
        monkeypatch):
    blind = _Vision("", problem="Vision is disabled.")
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: blind)

    def seen(render, measures):
        return video_check.motion(object(), Path("made.mp4"), render, measures, 6.0)

    footage = [InputVideo("input-1.mp4", VideoInfo(6.0, 640, 360, 30.0, False))]
    render = _render(footage, [SceneCut(input=0, end=3), SceneCut(input=0, start=3, end=6)])
    jumps = Measures(loudness=-16.0, peak=-2.0, jumps=[(1.5, 30.0), (3.0, 60.0), (4.5, 6.0)])

    found = seen(render, jumps)
    assert [(item.line, item.fix) for item in found] == [
        ("Check scene 1, 0:01.5: the whole picture changes at once there: a cut inside the clip, or a jump. If it "
         "isn't wanted, start or end the scene away from it.", False)], "the cut at 0:03 is meant; a small change isn't a jump"
    recorded = Render(plan=render.plan, inputs=footage, step=render.step,
                      footage=[Footage(actions=((1.0, 1.4, "click", 0.1, 0.1, 0.1, 0.1, "link"),)), Footage()])
    assert seen(recorded, jumps) == [], "a recording's page changes at once"
    checks = video_check.checks(WIDE, jumps, found)
    assert checks.passed, "a heuristic is worth a look, not a reason to hold the video back"


def test_ai_shots_of_one_character_that_drift_apart_are_worth_a_look(clips, tmp_path):
    first, same = clips("maya-1.mp4", colour=(200, 160, 120)), clips("maya-2.mp4", colour=(200, 160, 120))
    changed = clips("maya-3.mp4", colour=(20, 40, 160))
    maya = Footage(look="character: maya")
    # (Before each clip's right half turns red.)
    render = _render([first, same, changed], [SceneCut(input=0, end=0.9), SceneCut(input=1, end=0.9),
                                              SceneCut(input=2, end=0.9)], footage=[maya, maya, maya], folder=tmp_path)

    found = video_check.findings(render, FINE)
    assert [(item.line, item.fix) for item in found] == [
        ("Check scene 3, 0:01.8: it may not look like scene 1 any more (character: maya): its colours have drifted. If "
         "the character or style changed, make that shot again from the same references.", False)]
    apart = _render([first, changed], [SceneCut(input=0, end=0.9), SceneCut(input=1, end=0.9)], folder=tmp_path)
    assert video_check.findings(apart, FINE) == [], "shots that share no character or style may differ"


def test_words_over_a_face_in_footage_need_fixing(clips, tmp_path, monkeypatch):
    clip = clips("talk.mp4", size=(640, 360))
    monkeypatch.setattr(video_check, "faces", lambda picture: [(0.42, 0.78, 0.16, 0.16)])  # A face low in the frame.
    scenes = [SceneCut(input=0, end=3, line="Welcome to my little shop on the corner", voice_seconds=2.5)]

    found = video_check.findings(_render([clip], scenes, style="caption", folder=tmp_path), FINE)
    assert [item.line for item in found] == [
        "Scene 1, 0:01: the caption covers a face. Frame the scene so the face shows higher (its zoom), or move or "
        "shorten the words."]


def test_a_voiced_line_heard_well_after_its_scenes_picture_is_worth_a_look_and_never_holds_the_video():
    footage = [InputVideo("input-1.mp4", VideoInfo(9.0, 640, 360, 30.0, True))]
    late = ((0.9, 1.3, "Open"), (1.3, 1.8, "the"), (1.8, 2.2, "shop."))
    on_time = ((0.2, 0.6, "Ship"), (0.6, 1.0, "it."))
    scenes = [SceneCut(input=0, end=3, line="Open the shop.", voice="a.wav", voice_seconds=2.2, words=late),
              SceneCut(input=0, start=3, end=6, line="Ship it.", voice="b.wav", voice_seconds=1.0, words=on_time),
              # Its own clip's speech, captioned: in step with its picture by nature.
              SceneCut(input=0, start=6, end=9, words=late)]
    step = Step(op="scenes", scenes=scenes, style="caption")
    plan = build_plan(footage, [step], "output.mp4", sounds={"a.wav": "a.wav", "b.wav": "b.wav"})

    found = video_check.findings(Render(plan=plan, inputs=footage, step=step), FINE)

    assert [(item.line, item.fix) for item in found] == [
        ("Check scene 1, 0:00: its line starts 0.9 s after the scene's picture. If that pause isn't meant, trim the "
         "silence at the start of its voice.", False)]
    assert video_check.checks(MINUTE, FINE, found).passed


# A video of five scenes on 0-3, 3-5 (a title card), 5-8, 8-10 and 10-12 s.
FIVE = [InputVideo("input-1.mp4", VideoInfo(12.0, 640, 360, 30.0, False))]
FIVE_SCENES = [SceneCut(input=0, end=3), SceneCut(input=None, end=2, card="Later"), SceneCut(input=0, start=3, end=6),
               SceneCut(input=0, start=6, end=8), SceneCut(input=0, start=8, end=10)]


def test_the_stretches_watched_moving_are_chosen_from_what_the_read_flagged_then_scene_starts():
    render = _render(FIVE, FIVE_SCENES)
    assert render.plan.marks == [0.0, 3.0, 5.0, 8.0, 10.0, 12.0]
    flagged = Measures(loudness=-16.0, peak=-2.0, jumps=[(1.5, 30.0), (3.0, 60.0), (9.0, 6.0)],
                       frozen=[(3.5, 1.5), (6.5, 3.0)])

    chosen = video_check.motion_stretches(render, flagged, 12.0)

    assert [(item.start, item.end, item.label) for item in chosen] == [
        (0.5, 2.5, "scene 1 · 0:00.5–0:02.5, around a sudden change"),
        (5.5, 7.5, "scene 3 · 0:05.5–0:07.5, where the picture freezes"),
        (8.0, 10.0, "scene 4 · 0:08–0:10, as the scene starts")], (
        "the cut at 0:03 and a small change aren't jumps; the title card's hold isn't a freeze; scene 1 and 3's starts "
        "are already watched; three at most")
    assert [item.label for item in video_check.motion_stretches(render, FINE, 12.0)] == [
        "scene 1 · 0:00–0:02, as the scene starts", "scene 3 · 0:05–0:07, as the scene starts",
        "scene 4 · 0:08–0:10, as the scene starts"], "nothing flagged: the starts of the scenes that move"


def test_pictures_and_recordings_arent_watched_moving_and_a_video_with_no_scenes_only_where_flagged():
    picture = InputVideo("photo.png", VideoInfo(3.0, 640, 360, 30.0, False, still=True))
    recording = InputVideo("rec.mp4", VideoInfo(6.0, 640, 360, 30.0, False))
    step = Step(op="scenes", scenes=[SceneCut(input=0, end=3), SceneCut(input=1, end=3)])
    plan = build_plan([picture, recording], [step], "output.mp4")
    render = Render(plan=plan, inputs=[picture, recording], step=step,
                    footage=[Footage(), Footage(actions=((1.0, 1.4, "click", 0.1, 0.1, 0.1, 0.1, "link"),))])
    paging = Measures(loudness=None, peak=None, jumps=[(4.2, 40.0)], frozen=[(0.2, 2.8)])
    assert video_check.motion_stretches(render, paging, 6.0) == [], "a still picture rests, a page changes at once"

    flagged = Measures(loudness=None, peak=None, jumps=[(0.4, 40.0), (20.0, 15.0)], frozen=[(29.5, 4.0)])
    assert [item.label for item in video_check.motion_stretches(None, flagged, 30.0)] == [
        "0:00–0:02, around a sudden change", "0:19–0:21, around a sudden change",
        "0:28–0:30, where the picture freezes"], "kept inside the video"
    assert video_check.motion_stretches(None, FINE, 30.0) == [], "a video with no scenes: only what was flagged"


def _steps(sizes) -> Measures:
    """A read of a video at 30 frames a second whose frames differ by these sizes."""
    return Measures(loudness=None, peak=None, steps=[(round(index / 30, 4), size) for index, size in enumerate(sizes)])


@pytest.mark.parametrize(("sizes", "at"), [
    ([0.04] * 150, None),  # Rolling evenly.
    ([0.04] * 60 + [0.56] + [0.04] * 60, 60),  # One leap.
    ([0.0] * 60 + [0.6] * 60, None),  # It starts to move.
    ([0.0, 0.6] * 60, None),  # Drawn at half the rate: every second frame is held.
    ([0.0] * 60 + [0.5, 0.6, 0.5] + [0.0] * 60, None),  # A quick move.
    ([0.001] * 60 + [0.1] + [0.001] * 60, None),  # Too small to see.
    ([3.2, 3.3, 3.4] * 20 + [5.2] + [3.3, 3.2, 3.4] * 20, 60),  # Frames missing from an even pan.
    ([4.0, 5.0, 4.4, 5.1] * 15 + [6.0] + [4.2, 5.0, 4.6] * 20, None),  # A camera shaken by hand.
    ([0.0, 4.0] * 60, None),  # A pan at half the rate.
], ids=["even", "leap", "start", "held", "quick", "tiny", "pan", "shaken", "held pan"])
def test_a_skip_is_one_step_far_larger_than_those_around_it(sizes, at):
    expected = [] if at is None else [(round((at - 1) / 30, 4), round(at / 30, 4))]
    assert video_check.skips(None, _steps(sizes)) == expected


def test_a_skip_at_a_cut_on_a_card_or_in_a_recording_isnt_one():
    sizes = [0.04] * 360
    for frame in (90, 120, 200):  # At the cut to the card (3 s), on the card (4 s), in scene 3 (6.7 s).
        sizes[frame] = 5.0
    render = _render(FIVE, FIVE_SCENES)
    assert video_check.skips(render, _steps(sizes)) == [(round(199 / 30, 4), round(200 / 30, 4))]
    recorded = replace(render, footage=[Footage(actions=((1.0, 1.4, "click", 0.1, 0.1, 0.1, 0.1, "link"),))] * 5)
    assert video_check.skips(recorded, _steps(sizes)) == [], "a recording's pages change at once"


@pytest.fixture
def pairs(monkeypatch):
    """The two frames a skip is between: a ball that is elsewhere in the second, or (``words``) new words low in it."""
    import io

    from PIL import Image, ImageDraw

    from row_bot import video_watch

    def shown(words: bool):
        def taken(_ffmpeg, _source, _key, times, _width, **_options):
            pictures = []
            for index, moment in enumerate(times):
                image = Image.new("RGB", (640, 360), (200, 220, 230))
                left = 60 if words or index < len(times) // 2 else 460
                ImageDraw.Draw(image).ellipse((left, 100, left + 60, 160), fill=(220, 110, 30))
                if words and index:
                    ImageDraw.Draw(image).rectangle((200, 300, 440, 340), fill=(0, 0, 0))
                out = io.BytesIO()
                image.save(out, "PNG")
                pictures.append((moment, out.getvalue()))
            return pictures
        monkeypatch.setattr(video_watch, "timed_frames", taken)

    return shown


def test_a_measured_skip_the_vision_model_calls_a_jump_is_named_at_its_measured_time(pairs, monkeypatch):
    pairs(words=False)
    vision = _Vision("", moving="JUMP: the ball, from the left to the right.")
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: vision)
    sizes = [0.04] * 200 + [0.56] + [0.04] * 159
    render = _render(FIVE, FIVE_SCENES)

    [found] = video_check.skip_looks(object(), "made.mp4", render, _steps(sizes))

    assert found == video_check.Finding(
        "Check scene 3 · 0:06.7: the picture jumps from one frame to the next (measured): the ball, from the left to "
        "the right. (Seen in this video; input-1.mp4 itself wasn't looked at.)", fix=False), "its clip can't be read here"
    [(images, _question)] = vision.watched
    assert [label for _data, label in images] == ["the frame before", "the next frame"], "two pictures, not a sheet"

    whole = replace(_steps(sizes), jumps=[(6.667, 30.0)])  # The whole picture changed.
    for answer in ("CUT", "WORDS: a caption", "FINE, a light goes on"):
        vision.moving = answer
        assert video_check.skip_looks(object(), "made.mp4", render, _steps(sizes)) == [], answer
        assert video_check.skip_looks(object(), "made.mp4", render, whole) == [], "a cut inside the clip is no jump"
    for answer in ("I can't tell.", "Vision analysis failed: x"):
        vision.moving = answer
        assert video_check.skip_looks(object(), "made.mp4", render, _steps(sizes)) == [], answer
        [unsure] = video_check.skip_looks(object(), "made.mp4", render, whole)
        assert "a cut inside the clip, or a jump" in unsure.line and not unsure.fix


@pytest.mark.parametrize(("own", "said"), [
    ([0.04] * 30 + [0.56] + [0.04] * 29, "walk.mp4 itself jumps there too, at 0:04.7."),
    ([0.04] * 60, "walk.mp4 itself doesn't jump there: it comes from this video."),
    ([], "(Seen in this video; walk.mp4 itself wasn't looked at.)"),
], ids=["in the file", "made here", "unreadable"])
def test_a_jump_says_whether_the_persons_own_clip_has_it(own, said, pairs, monkeypatch):
    from types import SimpleNamespace

    pairs(words=False)
    vision = _Vision("", moving="JUMP: the ball")
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: vision)
    read = []

    def run(args, **_options):
        read.append(args)
        printed = "".join(f"frame:{index} pts:{index} pts_time:{index / 30:.4f}\nlavfi.scd.mafd={size}\n"
                          for index, size in enumerate(own))
        return SimpleNamespace(stdout=printed, stderr="", returncode=0)

    monkeypatch.setattr(video_check.subprocess, "run", run)
    render = _render([replace(FIVE[0], label="walk.mp4")], FIVE_SCENES)
    sizes = [0.04] * 200 + [0.56] + [0.04] * 159

    [found] = video_check.skip_looks(SimpleNamespace(command=lambda *args: ["ffmpeg", *args]), "made.mp4", render,
                                     _steps(sizes))

    assert found.line.endswith(said)
    [args] = read
    assert args[args.index("-ss") + 1].startswith("3.66"), "only the two seconds around it are read"


def test_a_leap_in_a_moving_shot_is_compared_with_the_steps_beside_it(pairs, monkeypatch):
    pairs(words=False)
    vision = _Vision("", moving="JUMP: the whole view, to the left")
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: vision)
    sizes = [3.3] * 200 + [5.2] + [3.3] * 159

    [found] = video_check.skip_looks(object(), "made.mp4", _render(FIVE, FIVE_SCENES), _steps(sizes))

    assert "0:06.7: the picture jumps from one frame to the next (measured): the whole view" in found.line
    [(images, question)] = vision.watched
    assert [label for _data, label in images] == ["1", "2", "3", "4"] and "from image 2 to image 3" in question


def test_a_sudden_change_in_busy_footage_is_looked_at_too(pairs, monkeypatch):
    pairs(words=False)
    vision = _Vision("", moving="JUMP: the ball")
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: vision)
    render = _render(FIVE, FIVE_SCENES)
    shaky = [4.0, 6.0, 9.0, 12.0] * 90
    shaky[200] = 20.0  # It doesn't stand out from what's around it, but the whole picture changes.
    busy = replace(_steps(shaky), jumps=[(6.667, 14.0)])
    assert video_check.skips(render, busy) == []

    [found] = video_check.skip_looks(object(), "made.mp4", render, busy)
    assert found.line.startswith("Check scene 3 · 0:06.7: the picture jumps from one frame to the next (measured)")
    assert len(vision.watched) == 1, "looked at once"

    vision.moving = "CUT"
    assert video_check.skip_looks(object(), "made.mp4", render, busy) == [], "a cut inside the clip is no jump"
    vision.watched.clear()
    many = replace(busy, jumps=[(round(frame / 30, 3), 14.0) for frame in (170, 180, 190, 200, 210)])
    video_check.skip_looks(object(), "made.mp4", render, many)
    assert len(vision.watched) == video_check.MAX_SKIPS, "a clip full of cuts doesn't cost a look each"


def test_what_is_seen_in_a_scene_isnt_said_of_the_file_it_shows():
    photo = InputVideo("input-1.png", VideoInfo(3.0, 1280, 720, 30.0, False, still=True), label="product.png")
    clip = replace(FIVE[0], label="walk.mp4")
    scenes = [SceneCut(input=0, end=3), SceneCut(input=1, end=3), SceneCut(input=None, end=2, card="Later")]
    seen = [video_check.Finding(f"Check scene {number} · 0:0{number}.4: the square is cut off", fix=False)
            for number in (1, 2, 3)] + [video_check.Finding("Look: nothing wrong.", fix=False)]

    lines = [item.line for item in video_check.credited(_render([photo, clip], scenes), seen)]

    assert lines == [
        "Check scene 1 · 0:01.4: the square is cut off (This video moves in on product.png, which crops its edges; "
        "the file itself wasn't looked at.)",
        "Check scene 2 · 0:02.4: the square is cut off (Seen in this video; walk.mp4 itself wasn't looked at.)",
        "Check scene 3 · 0:03.4: the square is cut off", "Look: nothing wrong."]


def test_a_caption_changing_is_no_skip_and_nobody_is_asked(pairs, monkeypatch):
    pairs(words=True)
    vision = _Vision("", moving="JUMP: the words")
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: vision)
    render = _render(FIVE, FIVE_SCENES)
    words = TextBox(x=200, y=300, width=240, height=40, start=6.65, end=8.0, kind="caption")
    render.plan.texts.append(words)
    steps = _steps([0.04] * 200 + [0.9] + [0.04] * 159)
    assert video_check.skip_looks(object(), "made.mp4", render, steps) == [] and vision.watched == []


@pytest.fixture
def frames_taken(tmp_path, monkeypatch):
    """A fake ffmpeg for ``video_watch``: each read saves a small real JPEG for each frame it selects; reads are
    recorded."""
    import io
    import re

    from PIL import Image

    from row_bot import video_watch

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    reads: list[int] = []

    def run(_ffmpeg, args, _folder):
        picked = re.findall(r"gte\(t,([0-9.]+)\)", args[args.index("-vf") + 1])
        reads.append(len(picked))
        out = io.BytesIO()
        Image.new("RGB", (64, 36), (90, 120, 160)).save(out, "JPEG")
        for index in range(1, len(picked) + 1):
            Path(args[-1].removeprefix("file:") % index).write_bytes(out.getvalue())

    monkeypatch.setattr(video_watch, "_run", run)
    return reads


def test_each_stretch_goes_on_one_sheet_from_the_frame_cache_which_a_later_watch_reuses(frames_taken, tmp_path):
    from row_bot import video_watch

    clip = tmp_path / "made.mp4"
    clip.write_bytes(b"a made video")
    stretches = video_check.motion_stretches(_render(FIVE, FIVE_SCENES), FINE, 12.0)[:2]

    sheets = video_check.motion_sheets(object(), clip, stretches, 12.0)
    assert frames_taken == [8, 8], "one read of 8 frames (2 s at 4 fps) for each stretch"
    assert [label for _sheet, label in sheets] == ["scene 1 · 0:00–0:02, as the scene starts",
                                                   "scene 3 · 0:05–0:07, as the scene starts"]
    assert all(sheet.startswith(b"\xff\xd8") for sheet, _label in sheets), "each a JPEG contact sheet"

    assert video_check.motion_sheets(object(), clip, stretches, 12.0) == sheets
    watch = video_watch.plan(12.0, 5.0, 7.0, 4, 32_768)
    key = video_watch.video_key(type("Media", (), {"ref": "", "path": clip})())
    assert len(video_watch.frames(object(), str(clip), key, watch, label="made.mp4")) == 8
    assert frames_taken == [8, 8], "checked again, or watched at that rate with watch_video: nothing is decoded"


def test_a_stretch_whose_frames_cant_be_taken_is_left_out(frames_taken, tmp_path, monkeypatch):
    from row_bot import video_watch

    def broken(*_args):
        raise video_watch.WatchError("Taking the frames took too long.")

    monkeypatch.setattr(video_watch, "_run", broken)
    clip = tmp_path / "made.mp4"
    clip.write_bytes(b"a made video")
    stretches = video_check.motion_stretches(_render(FIVE, FIVE_SCENES), FINE, 12.0)
    assert video_check.motion_sheets(object(), clip, stretches, 12.0) == []


class _Vision:
    def __init__(self, answer: str, problem: str = "", moving: str = "OK") -> None:
        self.answer, self.problem, self.moving, self.asked, self.watched = answer, problem, moving, [], []

    def cannot_see(self, chat_model=None) -> str:
        return self.problem

    def analyze(self, image_bytes: bytes, question: str, **_options) -> str:
        self.asked.append((image_bytes, question))
        return self.answer

    def analyze_many(self, images, question: str, **_options) -> str:
        self.watched.append((list(images), question))
        return self.moving


SHEETS = [(b"sheet one", "scene 1 · 0:00–0:02, as the scene starts"),
          (b"sheet two", "scene 2 · 0:01.5–0:03, around a sudden change")]


def test_what_the_vision_model_sees_moving_badly_is_worth_a_look_and_never_holds_the_video(monkeypatch):
    vision = _Vision("", moving="1. scene 2 · 0:02.1: the hand stutters as it turns\nThe rest moves smoothly.\n"
                                "- 0:00.6: the title shows too briefly to read")
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: vision)

    found = video_check.motion_look(SHEETS)

    [(images, question)] = vision.watched
    assert images == SHEETS, "one look at every stretch's sheet, labelled"
    assert "2-second stretch" in question and "4 frames a second" in question and "in one line" in question
    assert all(words in question for words in ("stutter", "freeze", "warp or melt", "too briefly to read", "reply OK"))
    assert [(item.line, item.fix) for item in found] == [
        ("Check scene 2 · 0:02.1: the hand stutters as it turns", False),
        ("Check 0:00.6: the title shows too briefly to read", False)]
    assert video_check.checks(WIDE, FINE, found).passed

    assert 'for example "scene 2 · 0:04.5: the hand stutters"' in question

    # A video with no scenes: its tiles say only their time, and qwen numbered the tile first (23 Dec).
    vision.moving = "2 · scene 2 · 0:03.3: the grey"
    [numbered] = video_check.motion_look(SHEETS)
    assert numbered.line == "Check scene 2 · 0:03.3: the grey", "as qwen wrote it (29 Dec)"
    vision.moving = "tile 2 · 0:03.3: the grey square melts into the wall"
    plain = [(b"sheet", "0:02–0:04, around a sudden change")]
    assert [item.line for item in video_check.motion_look(plain)] == [
        "Check 0:03.3: the grey square melts into the wall"]
    assert 'for example "0:04.5: the hand stutters"' in vision.watched[-1][1]

    # A jump is measured, never guessed from frames a quarter of a second apart (U103, 29 Dec).
    vision.moving = ("scene 2 · 0:03.8: the ball jumps back to the left edge of the frame\n"
                     "scene 2 · 0:04.6: the ball skips to the left\nscene 1 · 0:01: the hand warps")
    assert [item.line for item in video_check.motion_look(SHEETS)] == ["Check scene 1 · 0:01: the hand warps"]
    vision.moving = "scene 2 · 0:03.8: the ball jumps back to the left edge of the frame"
    assert [item.line for item in video_check.motion_look(SHEETS)] == [
        "Motion: watched scene 1 · 0:00–0:02, scene 2 · 0:01.5–0:03 at 4 frames a second; nothing moved badly."]

    vision.moving = "OK."
    assert [item.line for item in video_check.motion_look(SHEETS)] == [
        "Motion: watched scene 1 · 0:00–0:02, scene 2 · 0:01.5–0:03 at 4 frames a second; nothing moved badly."]
    vision.moving = "Vision analysis failed: the provider timed out"
    [failed] = video_check.motion_look(SHEETS)
    assert failed == video_check.Finding(
        "Motion: the vision model couldn't watch it move (Vision analysis failed: the provider timed out).", fix=False)
    assert video_check.checks(WIDE, FINE, [failed]).passed


@pytest.fixture
def made(tmp_path, monkeypatch, reload_for_data_dir):
    """A project's video just rendered: ffmpeg's read, its review sheet and its stretches' sheets are given, the vision
    model is a fake."""
    reload_for_data_dir(tmp_path / "data", "row_bot.threads")
    from row_bot import video_edits

    monkeypatch.setattr(video_edits, "measure_file", lambda *_args, **_options: (WIDE, FINE))
    monkeypatch.setattr(video_edits, "_review_sheet", lambda *_args: b"review sheet")
    monkeypatch.setattr(video_check, "motion_sheets", lambda *_args, **_options: [])
    footage = [InputVideo("input-1.mp4", WIDE)]
    step = Step(op="scenes", scenes=[SceneCut(input=0, end=1.5, line="Open the shop."),
                                     SceneCut(input=0, start=1.5, end=3, card="Ship it")])
    plan = build_plan(footage, [step], "output.mp4")

    def check(vision: _Vision):
        monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: vision)
        edit = video_edits.VideoEdit(edit_id="edit-0000c8c8", conversation_id="conversation-a", kind="video",
                                     summary="", output_name="Shop v1.mp4", started_at=1.0, status="editing")
        video_edits._check_video(edit, None, tmp_path, plan,
                                 video_edits.Request(conversation_id="conversation-a", kind="video", sources=[],
                                                     output_name="Shop v1.mp4", check=True),
                                 (footage, step))
        return edit

    return check


def test_the_check_looks_at_the_review_sheet_once_with_a_fixed_rubric_and_lists_what_it_saw(made):
    vision = _Vision("Here's what I noticed:\n1. scene 2 · 0:02: the hand on the box looks warped\n"
                     "- 0:00.5: the caption runs off the right edge\nEverything else reads well.")
    edit = made(vision)

    [(sheet, question)] = vision.asked
    assert sheet == b"review sheet", "one call, on the review sheet"
    assert "scene 1: Open the shop." in question and "scene 2: Ship it" in question, "what each scene says"
    assert "warped hands or faces" in question and "cut off at an edge" in question and "reply OK" in question
    # F10: a big caption over an illustrated fox, where no face finder sees a face, is asked about too.
    assert "cover a face, a character or the scene's main subject" in question
    [warped] = [line for line in edit.checks if line.startswith("Check scene 2 · 0:02: the hand on the box looks warped")]
    assert warped.endswith("itself wasn't looked at.)"), "seen in this video, not in the person's file"
    assert "Check 0:00.5: the caption runs off the right edge" in edit.checks
    assert not any("reads well" in line for line in edit.checks), "only problems, not what's fine"
    assert edit.checks_passed is True, "a fresh look each make can always find something: it never holds a video"
    assert edit.detail == "", "the card no longer says it's checking"

    assert made(_Vision("OK")).checks_passed is True


def test_with_no_vision_model_the_look_is_skipped_and_said_so(made):
    vision = _Vision("", problem="No model is chosen yet, so Row-Bot can't look at images. Choose a model, then "
                                 "try again.")
    edit = made(vision)

    assert vision.asked == [], "nothing is sent"
    assert edit.checks_passed is True, "the rest of the check still decides"
    assert "Look: not done. No model is chosen yet, so Row-Bot can't look at images. Choose a model, then try " \
           "again." in edit.checks
    failed = made(_Vision("Vision analysis failed: the provider timed out"))
    assert failed.checks_passed is True
    assert "Look: the vision model couldn't look at the review sheet (Vision analysis failed: the provider timed " \
           "out). Tell the person the frames weren't looked at, so they can open the review sheet and check by " \
           "eye." in failed.checks


def test_the_check_watches_its_stretches_with_the_persons_vision_model_and_never_through_a_watch_route(
        made, monkeypatch):
    """D11: the check run on every make never uses a native (paid) route; only a closer check the person asks for
    does, through watch_video."""
    from row_bot.tools import watch_video_tool

    def refused(*_args, **_options):
        raise AssertionError("the check never watches through watch_video's routes")

    monkeypatch.setattr(watch_video_tool, "watch_video", refused)
    monkeypatch.setattr(watch_video_tool, "_watch", refused)
    chosen = []
    monkeypatch.setattr(video_check, "motion_sheets",
                        lambda _ffmpeg, _path, stretches, _duration, **_options: chosen.append(stretches) or SHEETS)
    vision = _Vision("OK", moving="scene 1 · 0:00.6: the box melts as it opens")

    edit = made(vision)

    assert [item.label for item in chosen[0]] == ["scene 1 · 0:00–0:02, as the scene starts"]
    assert len(vision.asked) == 1 and [images for images, _question in vision.watched] == [SHEETS], \
        "one look at the review sheet and one at the stretches, both by the person's vision model"
    assert any(line.startswith("Check scene 1 · 0:00.6: the box melts as it opens (Seen in this video;")
               for line in edit.checks) and edit.checks_passed is True

    blind = _Vision("", problem="Vision is disabled. Enable it in Settings › Models.")
    chosen.clear()
    assert made(blind).checks_passed is True and chosen == [] and blind.watched == [], \
        "a vision model that can't see: no frames are taken for it"


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="No ffmpeg on this computer")
def test_edit_videos_check_reads_any_video_and_looks_at_a_sheet_of_its_frames_once(tmp_path, monkeypatch,
                                                                                    reload_for_data_dir):
    (threads,) = reload_for_data_dir(tmp_path / "data", "row_bot.threads")
    from row_bot.application.attachments import list_conversation_files, register_attachment
    from row_bot.tools import video_editing_tool

    chat = threads.create_thread("Holiday", seed_default_skills=False)
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: chat)
    register_attachment(chat, "beach.mp4", video(tmp_path / "beach.mp4", sound="silence").read_bytes())
    vision = _Vision("OK")
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: vision)

    said = video_editing_tool._edit_video(action="check", inputs=["beach.mp4"])

    assert said.startswith("Checks for beach.mp4 NOT passed: fix these, then check it again:\n- Length 0:03, 320×180.")
    assert "- Sound: too quiet (silent;" in said
    assert "- Look: the vision model saw nothing wrong on the review sheet." in said and len(vision.asked) == 1
    # The picture changes at 0:01 (its right half turns red): the two frames there are compared once, for a jump or a
    # cut, and that stretch is watched moving once, for what only shows in motion. Nothing else is asked.
    assert "- Motion: watched 0:00–0:02 at 4 frames a second; nothing moved badly." in said
    [(frames, compared), (sheets, moving)] = vision.watched
    assert [label for _frame, label in frames] == ["the frame before", "the next frame"] and "JUMP" in compared
    assert "Jumps and cuts are measured from every frame already: leave them out." in moving
    assert [label for _sheet, label in sheets] == ["0:00–0:02, around a sudden change"]
    assert "\nReview sheet: beach review.jpg in this chat's files (the checks include one look at it).\n" in said
    assert "\nFor a closer look at motion and sound if asked: watch_video beach.mp4." in said, \
        "how to check it closer, if the person asks"
    assert "These checks are about beach.mp4 itself." in said, "the person's own file: what's wrong is in it"
    assert "unless a line above says that clip itself has it, or this check, run on that clip, finds it there" in said, \
        "a clip is measured before it's blamed"
    assert "beach review.jpg" in [item["name"] for item in list_conversation_files(chat)], "the person can open it"

    from row_bot import video_watch

    taking = []
    monkeypatch.setattr(video_watch, "_take", lambda *args: taking.append(args))
    again = video_editing_tool._edit_video(action="check", inputs=["beach.mp4"])
    assert taking == [] and "- Motion: watched 0:00–0:02" in again, "checked again: its frames come from the cache"


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="No ffmpeg on this computer")
def test_ffmpegs_one_read_of_a_real_video_finds_a_silent_mix_too_quiet(clips, tmp_path):
    from row_bot import ffmpeg_runtime, video_edits

    ffmpeg = ffmpeg_runtime.find()
    for sound, passed in (("silence", False), (True, True)):
        path = video(tmp_path / f"clip-{passed}.mp4", sound=sound)
        info, measures = video_edits.measure_file(ffmpeg, path, tmp_path)
        checks = video_check.checks(info, measures, [])
        assert checks.passed is passed, checks.lines
    assert measures.loudness is not None and -20 < measures.loudness < -9 and measures.peak < -1
