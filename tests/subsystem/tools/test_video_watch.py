"""Watching a video (5.6 W1): the frames a stretch and rate give within the chat model's window, the frame cache,
and what's said in a stretch, heard in 60-second chunks. ffmpeg and the speech model are faked here; one slow test
takes real frames from a 3-second clip."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from row_bot import sound, video_watch
from row_bot.video_watch import Plan, WatchError

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

QWEN_WINDOW = 32_768


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


@pytest.fixture
def decodes(monkeypatch):
    """A fake ffmpeg: each read saves one numbered JPEG per time its select names; each read is recorded."""
    reads: list[list[str]] = []

    def run(_ffmpeg, args, _folder):
        expression = args[args.index("-vf") + 1]
        picked = re.findall(r"gte\(t,([0-9.]+)\)", expression)
        reads.append(picked)
        pattern = args[-1].removeprefix("file:")
        for index in range(1, len(picked) + 1):
            Path(pattern % index).write_bytes(b"\xff\xd8 frame " + str(index).encode())

    monkeypatch.setattr(video_watch, "_run", run)
    return reads


def test_a_stretch_at_a_rate_gives_evenly_spaced_frames_with_their_times():
    watch = video_watch.plan(120.0, start=10, end=14, fps=2, window=QWEN_WINDOW)

    assert watch.times == (10.25, 10.75, 11.25, 11.75, 12.25, 12.75, 13.25, 13.75)
    assert (watch.width, watch.sheets, watch.lowered) == (768, 0, "")


def test_without_times_the_whole_video_is_watched_in_as_many_frames_as_fit():
    watch = video_watch.plan(80.0, start=0, end=0, fps=0, window=QWEN_WINDOW)

    assert (watch.start, watch.end, len(watch.times)) == (0.0, 80.0, 8)
    assert watch.times[0] == 5.0 and watch.times[-1] == 75.0
    assert watch.lowered == ""


@pytest.mark.parametrize(("window", "frames"), [(QWEN_WINDOW, 8), (128_000, 16), (400_000, 32)])
def test_how_many_frames_one_watch_shows_follows_the_chat_models_window(window, frames):
    assert len(video_watch.plan(600.0, 0, 0, 0, window).times) == frames


@pytest.mark.parametrize(("start", "end", "fps", "count", "width"),
                         [(5, 5.4, 2, 1, 1568), (5, 7, 1.5, 3, 1280), (5, 7, 2, 4, 1280), (5, 8, 2, 6, 768)])
def test_fewer_frames_come_out_larger(start, end, fps, count, width):
    watch = video_watch.plan(60.0, start, end, fps, QWEN_WINDOW)

    assert (len(watch.times), watch.width) == (count, width)


def test_a_close_watch_that_doesnt_fit_goes_on_sheets_at_a_lower_rate_and_says_so():
    watch = video_watch.plan(300.0, start=0, end=60, fps=4, window=QWEN_WINDOW)

    assert (len(watch.times), watch.sheets) == (24, 2)
    assert watch.lowered == "asked 4 fps; sent 0.4 fps"


def test_a_slow_rate_that_doesnt_fit_sends_fewer_separate_frames_and_says_so():
    watch = video_watch.plan(900.0, start=0, end=600, fps=0.1, window=QWEN_WINDOW)

    assert (len(watch.times), watch.sheets) == (8, 0)
    assert watch.lowered == "asked 0.1 fps; sent 0.01 fps"


def test_a_stretch_that_ends_before_it_starts_is_refused_in_words():
    with pytest.raises(WatchError, match=r"The stretch ends before it starts \(1:30 to 0:20\)\. The video is 2:00"):
        video_watch.plan(120.0, start=90, end=20, fps=1, window=QWEN_WINDOW)


def test_an_end_past_the_video_watches_to_its_end():
    assert video_watch.plan(30.0, start=20, end=99, fps=1, window=QWEN_WINDOW).end == 30.0


def test_frames_are_taken_in_one_read_and_a_second_watch_of_the_same_moments_decodes_nothing(data, decodes):
    watch = video_watch.plan(60.0, start=0, end=2, fps=2, window=QWEN_WINDOW)

    first = video_watch.frames(object(), "clip.mp4", "ref:att-1@v1", watch, label="clip.mp4")
    again = video_watch.frames(object(), "clip.mp4", "ref:att-1@v1", watch, label="clip.mp4")

    assert decodes == [["0", "0.5", "1", "1.5"]]  # One read of the stretch, times from its start.
    assert [caption for _picture, caption in first] == ["clip.mp4 at 0:00.2", "clip.mp4 at 0:00.7",
                                                         "clip.mp4 at 0:01.2", "clip.mp4 at 0:01.7"]
    assert again == first


def test_a_watch_that_overlaps_an_earlier_one_takes_only_the_frames_it_lacks(data, decodes):
    earlier = Plan(0, 4, (1.0, 2.0), 1280, 0, 0.5, 0.5)
    later = Plan(0, 4, (1.0, 2.0, 3.0), 1280, 0, 0.75, 0.75)

    video_watch.frames(object(), "clip.mp4", "ref:att-1@v1", earlier, label="clip.mp4")
    taken = video_watch.frames(object(), "clip.mp4", "ref:att-1@v1", later, label="clip.mp4")

    assert decodes == [["0", "1"], ["0"]]  # The second read starts at 3 s and takes that frame alone.
    assert [caption for _picture, caption in taken] == ["clip.mp4 at 0:01.0", "clip.mp4 at 0:02.0",
                                                        "clip.mp4 at 0:03.0"]


def test_another_version_of_a_file_or_an_edited_file_is_decoded_again(data, decodes, tmp_path):
    from row_bot.media_sources import Media

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"one")
    before = video_watch.video_key(Media(label="clip.mp4", kind="video", path=clip))
    clip.write_bytes(b"two, longer")

    assert video_watch.video_key(Media(label="clip.mp4", kind="video", path=clip)) != before
    assert video_watch.video_key(Media(label="clip.mp4", kind="video", ref="att-1@v2")) != \
        video_watch.video_key(Media(label="clip.mp4", kind="video", ref="att-1@v3"))


def test_the_cache_is_trimmed_least_recently_used_first(data, tmp_path):
    root = tmp_path / "cache"
    for index, name in enumerate(["a", "b", "c"]):
        frame = root / "video" / f"{name}.jpg"
        frame.parent.mkdir(parents=True, exist_ok=True)
        frame.write_bytes(b"x" * 100)
        os.utime(frame, (1_000 + index, 1_000 + index))

    video_watch.trim(root, limit=250)

    assert sorted(path.name for path in root.glob("*/*.jpg")) == ["b.jpg", "c.jpg"]


def test_a_frame_watched_again_is_kept_when_the_cache_is_trimmed(data, decodes):
    old = Plan(0, 4, (1.0,), 1568, 0, 0.25, 0.25)
    video_watch.frames(object(), "clip.mp4", "ref:att-1@v1", old, label="clip.mp4")
    shelf = next(video_watch.cache_folder().glob("*/"))
    other = shelf / "9999-1568.jpg"
    other.write_bytes(b"x")
    os.utime(other, (1_000, 1_000))
    os.utime(shelf / "1000-1568.jpg", (1_000, 1_000))

    video_watch.frames(object(), "clip.mp4", "ref:att-1@v1", old, label="clip.mp4")  # Watched again: used now.
    video_watch.trim(video_watch.cache_folder(), limit=len(b"\xff\xd8 frame 1"))

    assert [path.name for path in shelf.glob("*.jpg")] == ["1000-1568.jpg"]


@pytest.fixture
def speech(data, monkeypatch):
    """The speech model is here; what it hears in each chunk it's given is recorded."""
    heard: list[tuple[float, float]] = []
    said = [(12.4, 12.7, "Now"), (12.8, 13.0, "press"), (13.1, 13.3, "the"), (13.4, 13.6, "blue"),
            (13.7, 14.0, "button."), (17.0, 17.2, "And"), (17.3, 17.5, "it"), (17.6, 17.9, "opens."),
            (75.0, 75.4, "Later.")]

    def transcribe(_path, start=0.0, end=None):
        heard.append((start, end))
        words = tuple(word for word in said if start <= word[0] < end)
        return ([sound.Segment(words[0][0], words[-1][1], " ".join(w for _a, _b, w in words), words)] if words
                else []), "en"

    monkeypatch.setattr(sound, "can_transcribe", lambda: True)
    monkeypatch.setattr(sound, "transcribe", transcribe)
    monkeypatch.setattr(sound, "_spelt_back", lambda: {})
    return heard


def test_whats_said_in_a_stretch_comes_with_each_lines_time(speech):
    lines, note = video_watch.transcript("ref:att-1@v1", (Path("clip.mp4"), b"", ""), 12, 20, 134.0)

    assert lines == ["[0:12.4] Now press the blue button.", "[0:17.0] And it opens."]
    assert note == ""


def test_a_stretch_is_heard_in_60_second_chunks_each_heard_once(speech):
    video_watch.transcript("ref:att-1@v1", (Path("clip.mp4"), b"", ""), 50, 70, 134.0)
    video_watch.transcript("ref:att-1@v1", (Path("clip.mp4"), b"", ""), 55, 80, 134.0)
    lines, _note = video_watch.transcript("ref:att-1@v1", (Path("clip.mp4"), b"", ""), 125, 134, 134.0)

    assert speech == [(0.0, 60.0), (60.0, 120.0), (120.0, 134.0)]
    assert lines == []


def test_a_stretch_where_nothing_is_said_says_so(speech):
    assert video_watch.transcript("ref:att-1@v1", (Path("clip.mp4"), b"", ""), 30, 40, 134.0) == \
        ([], "Nothing is said in this stretch.")


def test_without_the_speech_model_the_result_says_the_speech_wasnt_transcribed(data, monkeypatch):
    monkeypatch.setattr(sound, "can_transcribe", lambda: False)
    monkeypatch.setattr(sound, "transcribe", lambda *_a, **_k: pytest.fail("nothing is transcribed"))

    lines, note = video_watch.transcript("ref:att-1@v1", (Path("clip.mp4"), b"", ""), 0, 20, 134.0)

    assert lines == []
    assert note == ("The speech wasn't transcribed: the Whisper speech model isn't on this computer (Settings › "
                    "Voice).")


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="No ffmpeg on this computer")
def test_real_frames_from_a_three_second_clip(data, tmp_path):
    from row_bot import ffmpeg_runtime
    from row_bot.media_sources import Media

    real = ffmpeg_runtime.find()
    clip = tmp_path / "clip.mp4"
    subprocess.run([real.executable, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=25:duration=3", "-pix_fmt", "yuv420p", str(clip)], check=True)
    watch = video_watch.plan(3.0, start=0, end=3, fps=2, window=QWEN_WINDOW)

    key = video_watch.video_key(Media(label="clip.mp4", kind="video", path=clip))

    taken = video_watch.frames(real, str(clip), key, watch, label="clip.mp4", folder=tmp_path)

    assert len(taken) == 6
    assert all(picture.startswith(b"\xff\xd8") for picture, _caption in taken)
    assert taken[0][1] == "clip.mp4 at 0:00.2"
