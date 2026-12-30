"""Stopping while lines are being said (5.6): nothing more is sent after a Stop, a newer make, a quit or a deleted chat.

A stand-in for ElevenLabs on loopback counts what is sent, and holds its answer while a line is "being said".
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import contextlib
import os
import threading
import time

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401
from tests.subsystem.tools.test_cloud_voice_asking import CHAT, _film, _speak, chat  # noqa: F401
from tests.subsystem.tools.test_video_projects import _wait, studio  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

LINES = ["First, sign up.", "Then pick a plan.", "Now you're ready."]
SCENES = [{"source": "signup.mp4", "line": LINES[0]}, {"source": "pricing.mp4", "line": LINES[1]},
          {"source": "pricing.mp4", "line": LINES[2]}]


def _until(true) -> None:
    for _ in range(1000):
        if true():
            return
        time.sleep(0.01)
    raise AssertionError("It didn't happen")


def _ended() -> None:
    """Every make's own thread is over, so nothing more can be sent."""
    for thread in threading.enumerate():
        if thread.name.startswith("row-bot-vid-"):
            thread.join(20)


@contextlib.contextmanager
def _saying(chat, work, scope=None):  # noqa: F811
    """*work* on a turn's thread, while ElevenLabs is saying its first line; the line ends when this does."""
    from row_bot.cancellation import use_cancellation_scope

    def run():
        with use_cancellation_scope(scope):
            return work()

    chat["eleven"].speaking.clear()
    with ThreadPoolExecutor(1) as pool:
        turn: Future = pool.submit(run)
        try:
            _until(lambda: len(chat["eleven"].asked) == 1)
            yield turn
        finally:
            chat["eleven"].speaking.set()
        turn.exception(30)
    _ended()


def _project():
    from row_bot import video_projects

    [project] = video_projects.list_projects(CHAT)
    return project


@pytest.fixture
def turn(chat, monkeypatch):  # noqa: F811
    """The turn waits for its video as it does in the app, with its Stop."""
    from row_bot.cancellation import CancellationScope
    from row_bot.tools import video_project_tool

    monkeypatch.setattr(video_project_tool, "_wait_for", chat["waits_for"])
    return CancellationScope()


def test_stop_during_the_first_line_sends_no_other_and_making_it_again_only_the_rest(chat, turn, monkeypatch):  # noqa: F811
    from row_bot import video_projects
    from row_bot.tools import video_project_tool

    with _saying(chat, lambda: _film(SCENES), turn) as film:
        turn.cancel("user")
    stopped, _project_then = film.result()

    assert chat["eleven"].words == LINES[:1]
    assert "stopped" in stopped and "15 characters went to ElevenLabs" in stopped and "not made" not in stopped
    project = _project()
    assert video_projects.view(project)["status"] == "stopped"
    assert [bool(scene.voice) for scene in project.latest.scenes] == [True, False, False], "the line said is kept"
    assert chat["started"] == []

    # Stop took their yes back: the rest is asked about again, and only the rest goes.
    monkeypatch.setattr(video_project_tool, "_wait_for", lambda *_a: bool(_wait(project.project_id, 1)))
    made = video_project_tool._make(project, None)
    assert [card["question"].split(" to ")[0] for card in chat["cards"]] == ["Send 49 characters", "Send 34 characters"]
    assert chat["eleven"].words == LINES and "34 characters went to ElevenLabs." in made
    assert len(chat["started"]) == 1


def test_stop_after_the_lines_are_said_still_stops_the_video(chat, turn, monkeypatch):  # noqa: F811
    """A Stop between the last line and the edit's own start isn't lost."""
    from row_bot import video_projects

    footage = video_projects.footage

    def stopped_here(*args):
        if threading.current_thread().name.startswith("row-bot-vid-"):
            turn.cancel("user")
            _until(lambda: video_projects.view(_project())["status"] == "stopped")
        return footage(*args)

    monkeypatch.setattr(video_projects, "footage", stopped_here)
    with _saying(chat, lambda: _film(SCENES), turn):
        pass
    assert chat["started"] == [] and video_projects.view(_project())["status"] == "stopped"


def test_a_line_in_row_bots_own_voice_stops_the_same_way(studio, turn, monkeypatch):  # noqa: F811
    from row_bot import sound, video_projects

    said: list[str] = []
    speaking = threading.Event()

    def speak(text, **_options):
        from tests.subsystem.tools.test_video_projects import _wav

        said.append(text)
        speaking.wait(20)
        return sound.Speech(_wav(0.5), 0.5, "af_heart")

    monkeypatch.setattr(sound, "cloud_voice", lambda: None)
    monkeypatch.setattr(sound, "speak", speak)
    project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
    video_projects.make(project)
    _until(lambda: said)
    video_projects.stop(project)
    assert video_projects.view(_project())["status"] == "stopped", "it says so at once"
    speaking.set()
    _ended()
    assert said == LINES[:1] and studio["started"] == []
    assert [bool(scene.voice) for scene in _project().latest.scenes] == [True, False, False]


def test_a_newer_make_ends_an_older_one_still_saying_its_lines(chat):  # noqa: F811
    from row_bot import video_projects

    def newer():
        project = _project()
        scenes = [{"scene_id": scene.scene_id, "source": scene.source, "line": scene.line}
                  for scene in project.latest.scenes[:2]]
        scenes[1]["line"] = "Pick yours."
        number = video_projects.change(project, by="you", scenes=scenes).number
        return video_projects.make(_project(), number, cloud_agreed=True)

    project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
    with _saying(chat, lambda: video_projects.make(project, cloud_agreed=True)):
        assert newer().number == 2
    assert chat["eleven"].words == [LINES[0], "Pick yours."], "nothing for the version it replaced"
    first = video_projects.view(_project(), 1)
    assert first["status"] == "stopped" and "version 2" in first["problem"]
    assert _wait(project.project_id, 2).edit_id and len(chat["started"]) == 1


class _Queue:
    """The chat's own lock on saying lines, which also tells how many wait for it."""

    def __init__(self) -> None:
        self.lock, self.waiting = threading.Lock(), 0

    def __enter__(self):
        self.waiting += 1
        self.lock.acquire()
        self.waiting -= 1

    def __exit__(self, *_error) -> None:
        self.lock.release()


@pytest.fixture
def queue(chat, monkeypatch):  # noqa: F811
    from row_bot import cloud_narration

    made = _Queue()
    monkeypatch.setitem(cloud_narration._SAYING, CHAT, made)
    return made


@pytest.mark.parametrize("how", ["stop", "deleted chat", "quit"])
def test_a_line_waiting_its_turn_is_not_sent_once_nobody_waits_for_it(chat, queue, tmp_path, monkeypatch, how):  # noqa: F811
    """Version 1 is saying a line and version 2 waits to say its first: ending both sends nothing after that line."""
    from row_bot import video_projects
    from row_bot.thread_cleanup import delete_thread

    monkeypatch.setattr(video_projects, "LINE_SECONDS", 0.1)
    project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
    with _saying(chat, lambda: video_projects.make(project, cloud_agreed=True)):
        first = _project().latest.scenes[0]
        number = video_projects.change(_project(), by="you", scenes=[
            {"scene_id": first.scene_id, "source": first.source, "line": "Pick yours."}]).number
        video_projects.make(_project(), number, cloud_agreed=True)
        _until(lambda: queue.waiting == 1)
        if how == "stop":
            video_projects.stop(_project(), number)
        elif how == "quit":
            video_projects.stop_all()
        else:
            assert delete_thread(CHAT).deleted
    assert chat["eleven"].words == LINES[:1] and chat["started"] == []
    if how == "deleted chat":
        assert _left(tmp_path) == []
    else:
        assert video_projects.view(_project(), number)["status"] == "stopped"


@pytest.mark.parametrize("how", ["stop", "deleted chat"])
def test_a_voice_file_waiting_its_turn_is_not_sent_either(chat, queue, tmp_path, monkeypatch, how):  # noqa: F811
    from row_bot import video_projects
    from row_bot.cancellation import CancellationScope, use_cancellation_scope
    from row_bot.thread_cleanup import delete_thread

    monkeypatch.setattr(video_projects, "LINE_SECONDS", 0.1)
    scope = CancellationScope()

    def voice_file():
        with use_cancellation_scope(scope):
            return _speak(text="Welcome.")

    project = video_projects.create(CHAT, "Plans", SCENES[:1], by="row-bot")
    with ThreadPoolExecutor(1) as pool:
        with _saying(chat, lambda: video_projects.make(project, cloud_agreed=True)):
            waiting = pool.submit(voice_file)
            _until(lambda: queue.waiting == 1)
            if how == "stop":
                scope.cancel("user")
            else:
                assert delete_thread(CHAT).deleted
        said = waiting.result(30)
    assert chat["eleven"].words == LINES[:1]
    assert said.startswith("Not made: ") and "Nothing was sent" in said
    if how == "deleted chat":
        assert _left(tmp_path) == []


def test_making_the_same_version_twice_makes_it_once(chat):  # noqa: F811
    from row_bot import video_projects

    project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
    with _saying(chat, lambda: video_projects.make(project, cloud_agreed=True)):
        video_projects.make(_project(), cloud_agreed=True)
    assert chat["eleven"].words == LINES and len(chat["started"]) == 1


def _left(tmp_path) -> list[str]:
    from row_bot import threads, video_projects

    folders = (video_projects._path(CHAT, "x").parent, threads._MEDIA_DIR / CHAT)
    return [str(path) for folder in folders if folder.exists() for path in (folder, *folder.rglob("*"))]


@pytest.mark.parametrize("what", ["film", "voice file"])
def test_a_chat_deleted_while_a_line_is_said_sends_no_more_and_leaves_nothing(chat, tmp_path, what):  # noqa: F811
    from row_bot import video_projects
    from row_bot.thread_cleanup import delete_thread

    def work():
        if what == "film":
            project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
            return video_projects.make(project, cloud_agreed=True)
        return _speak(text=LINES[0])

    with _saying(chat, work):
        assert _left(tmp_path)
        with ThreadPoolExecutor(1) as pool:
            deleting = pool.submit(delete_thread, CHAT)
            time.sleep(0.3)
            chat["eleven"].speaking.set()  # The line ends, before or after the chat has gone.
            assert deleting.result(60).deleted
    assert chat["eleven"].words == LINES[:1]
    assert _left(tmp_path) == []


def test_a_chat_whose_line_outlasts_its_deletion_is_not_put_back(chat, tmp_path, monkeypatch):  # noqa: F811
    from row_bot import video_projects
    from row_bot.thread_cleanup import delete_thread

    monkeypatch.setattr(video_projects, "LINE_SECONDS", 0.1)
    project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
    with _saying(chat, lambda: video_projects.make(project, cloud_agreed=True)):
        assert delete_thread(CHAT).deleted
        assert _left(tmp_path) == []
    assert chat["eleven"].words == LINES[:1]
    assert _left(tmp_path) == []


def test_quitting_ends_it_and_nothing_is_sent_at_the_next_start(chat, monkeypatch):  # noqa: F811
    from row_bot import video_projects, waits

    project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
    waits.create(CHAT, "video", "“Plans” version 1 is made", hours=6,
                 spec={"project_id": project.project_id, "number": 1, "shape": ""})
    with _saying(chat, lambda: video_projects.make(project, cloud_agreed=True)):
        with ThreadPoolExecutor(1) as pool:
            quitting = pool.submit(video_projects.stop_all)
            _until(lambda: video_projects.view(_project())["status"] == "stopped")
            chat["eleven"].speaking.set()
            assert quitting.result(30) == 1
    assert [bool(scene.voice) for scene in _project().latest.scenes] == [True, False, False], "a paid line is kept"

    turns: list = []
    monkeypatch.setattr(waits, "_start_turn", lambda *args, **options: turns.append(args) or True)
    waits.tick(time.time() + 60)
    assert turns == [] and waits.waiting(CHAT) == [], "the chat isn't woken to make it again"
    assert chat["eleven"].words == LINES[:1]


def test_a_video_row_bot_was_making_when_it_was_cut_off_says_it_stopped(chat, monkeypatch):  # noqa: F811
    """A crash or a power cut: no thread makes it any more, so it doesn't say "Voicing" for ever."""
    from row_bot import video_projects

    project = video_projects.create(CHAT, "Plans", SCENES, by="row-bot")
    here = video_projects._run()
    monkeypatch.setattr(video_projects, "_run", lambda: f"{os.getpid()}:1.0")  # An earlier Row-Bot with the same number.
    with _saying(chat, lambda: video_projects.make(project, cloud_agreed=True)):
        assert video_projects.view(_project())["status"] == "voicing"
        monkeypatch.setattr(video_projects, "_run", lambda: here)
        seen = video_projects.view(_project())
        assert seen["status"] == "stopped" and "Row-Bot closed" in seen["problem"]
        assert video_projects.render_of(_project().latest) == (None, True)
