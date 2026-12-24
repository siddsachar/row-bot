"""A recording whose video couldn't be saved to its chat is kept (5.6).

The video was deleted when its save failed (a full disk, a locked chat database), when Row-Bot closed before it
was saved, and at the next start; a locked database even said "saved". Now it stays where it was recorded until
the chat has it, the person deletes it or the chat is deleted, and the chat and the model say where it is.
Nothing records here: the capture is a fake whose file is a tiny MP4, and nothing opens a folder.
"""

from __future__ import annotations

import errno
import shutil
import sqlite3
from pathlib import Path

import pytest

from row_bot import disk_space, recordings
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.subsystem.client_protocol.test_recording_routes import _MP4, _start, data  # noqa: F401

# Where files are kept, and how they are removed while something holds them, differ by OS.
pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _faults() -> dict[str, Exception]:
    from row_bot.application.attachments import AttachmentError

    return {"disk full": OSError(errno.ENOSPC, "No space left on device"),
            "database locked": sqlite3.OperationalError("database is locked"),
            "chat takes no files": AttachmentError("not_found")}


@pytest.fixture
def chat(service, data):  # noqa: F811
    from row_bot import threads

    return threads.create_thread("Sign-up flow", seed_default_skills=False)


@pytest.fixture
def broken(monkeypatch):
    """Saving to the chat fails, until ``mend`` is called."""
    from row_bot.application import attachments

    real = attachments.register_attachment

    def use(fault: str):
        def fail(*_args, **_fields):
            raise _faults()[fault]

        monkeypatch.setattr(attachments, "register_attachment", fail)
        return lambda: monkeypatch.setattr(attachments, "register_attachment", real)

    return use


def _kept(chat: str, broken, fault: str = "disk full", kind: str = "browser"):
    mend = broken(fault)
    record, _captures = _start(chat, kind)
    recordings.stop(record.recording_id, by="you")
    return record, mend


def _playable(path: Path) -> bytes:
    """A real MP4 of a few frames."""
    import av

    with av.open(str(path), "w", format="mp4") as container:
        stream = container.add_stream("libx264", rate=10)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        for _ in range(5):
            container.mux(stream.encode(av.VideoFrame(64, 48, "yuv420p")))
        container.mux(stream.encode())
    return path.read_bytes()


def _restart() -> None:
    recordings.sweep_leftovers()  # As at start-up: every record is read again from the disk.


@pytest.mark.parametrize("fault", ["disk full", "database locked", "chat takes no files"])
def test_a_video_that_cant_be_saved_is_kept_through_a_restart_and_said_so(chat, broken, fault):
    record, _mend = _kept(chat, broken, fault)
    video = recordings.working_path(record)

    for _start_up in range(2):
        record = recordings.get(record.recording_id)
        assert (record.status, record.problem, record.media_ref) == ("failed", "not_saved", ""), "never 'saved'"
        assert video.read_bytes() == _MP4
        view = recordings.view(record)
        assert (view["kept_in"], view["kept_bytes"]) == (recordings.display_path(video.parent), len(_MP4))
        said = recordings.summary(record)
        assert "Saved" not in said and "couldn't be saved" in said
        assert f"kept on this computer: {recordings.display_path(video)}" in said
        _restart()


def test_what_a_recording_had_when_row_bot_closed_is_kept(chat):
    record, _captures = _start(chat, "screen")
    folder = recordings.working_path(record)
    (folder / "turn-00001").mkdir(parents=True)
    (folder / "turn-00001" / "screenshot.png").write_bytes(b"png")
    (folder / "recording.mp4").write_bytes(b"cut short")

    recordings._RECORDS.clear()  # Row-Bot closed: `row-bot run` after its 15 seconds, or a crash.
    _restart()

    record = recordings.get(record.recording_id)
    assert (record.status, record.stopped_by) == ("failed", "quit")
    assert recordings.kept_videos(record) == [folder / "recording.mp4"]
    assert [path.name for path in folder.iterdir()] == ["recording.mp4"], "Cua's pictures of each step go"
    with pytest.raises(recordings.SaveAgainError, match="cut_short"):
        recordings.save_again(record.recording_id)
    assert (folder / "recording.mp4").read_bytes() == b"cut short", "still the person's to keep"


def test_a_long_recording_is_saved_whole_or_kept_whole(chat, monkeypatch):
    from row_bot.application import attachments

    record, captures = _start(chat)
    first = recordings.working_path(record)
    captures[0].parts = [first, first.with_name(f"{first.stem}-2.mp4")]
    captures[0].parts[1].write_bytes(_MP4)
    real, saved = attachments.register_attachment, []

    def second_fails(*args, **fields):
        if saved:
            raise OSError(errno.ENOSPC, "No space left on device")
        saved.append(real(*args, **fields)["attachment_ref"])
        return {"attachment_ref": saved[0], "mime_type": "video/mp4"}

    monkeypatch.setattr(attachments, "register_attachment", second_fails)
    recordings.stop(record.recording_id, by="you")

    assert recordings.kept_videos(record) == captures[0].parts
    with pytest.raises(attachments.AttachmentError):
        attachments.read_attachment(saved[0])  # No half of it in the chat.


def test_a_write_the_disk_has_no_room_for_leaves_nothing_in_the_chat(chat, monkeypatch):
    from row_bot import threads
    from row_bot.application import attachments

    def full(_descriptor):
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as during:
        during.setattr(attachments.os, "fsync", full)
        record, _captures = _start(chat)
        recordings.stop(record.recording_id, by="you")

    assert recordings.kept_videos(record)
    assert not [path for path in (threads._MEDIA_DIR / chat).rglob("*") if path.is_file()]


def test_the_person_tries_again_once_theres_room(service, chat, broken, monkeypatch):  # noqa: F811
    from row_bot.application.attachments import read_attachment

    record, mend = _kept(chat, broken)
    video = recordings.working_path(record)
    playable = _playable(video)
    save = f"/api/v1/recordings/{record.recording_id}/save"
    with _client(service) as client:
        _, headers = bootstrap(client)
        still = client.post(save, headers=headers)
        assert (still.status_code, still.json()["code"]) == (409, "recording_not_saved")
        mend()
        with monkeypatch.context() as during:
            during.setattr(disk_space, "free_bytes", lambda _path: 1_000_000)
            full = client.post(save, headers=headers)
        assert (full.status_code, full.json()["code"]) == (507, "recording_no_room")
        assert video.read_bytes() == playable

        saved = client.post(save, headers=headers)
        assert saved.status_code == 200, saved.text
        view = saved.json()
        assert (view["status"], view["problem"], view["kept_in"], view["kept_bytes"]) == ("saved", "", "", 0)
        assert read_attachment(view["media_ref"])[1] == playable
        assert not video.exists(), "only one copy stays"
        assert client.post(save, headers=headers).json()["media_ref"] == view["media_ref"], "never saved twice"
        assert client.post("/api/v1/recordings/rec-00000000/save", headers=headers).status_code == 404


def test_a_video_too_large_for_the_chat_is_kept_and_never_offered_again(chat, monkeypatch):
    from row_bot.application import attachments

    monkeypatch.setattr(attachments, "MAX_ATTACHMENT_BYTES", 10)
    record, _captures = _start(chat)
    recordings.stop(record.recording_id, by="you")

    assert record.problem == "too_large" and recordings.kept_videos(record)
    assert "Try saving again" not in recordings.summary(record)
    with pytest.raises(recordings.SaveAgainError, match="too_large"):
        recordings.save_again(record.recording_id)
    assert recordings.kept_videos(record)


def test_show_in_folder_opens_only_a_kept_recording(service, chat, broken, monkeypatch):  # noqa: F811
    from row_bot.application import export_folder

    shown: list[Path] = []
    monkeypatch.setattr(export_folder, "show_in_folder", shown.append)
    record, _mend = _kept(chat, broken)
    with _client(service) as client:
        _, headers = bootstrap(client)
        reveal = f"/api/v1/recordings/{record.recording_id}/reveal"
        assert client.get("/api/v1/recordings", headers=headers).json()["on_this_computer"] is True
        assert client.post(reveal, headers=headers).json() == {"status": "opened"}
        assert shown == [recordings.working_path(record)]
        recordings.working_path(record).unlink()  # The person deleted it there.
        assert client.post(reveal, headers=headers).json() == {"status": "not_found"}
        assert recordings.view(record)["kept_in"] == ""
        assert client.post("/api/v1/recordings/rec-00000000/reveal", headers=headers).json() == {
            "status": "not_found"}
    assert len(shown) == 1


@pytest.mark.parametrize("incognito", [False, True])
def test_a_kept_video_goes_with_its_chat(chat, broken, incognito):
    from row_bot import threads
    from row_bot.thread_cleanup import delete_thread

    if incognito:
        threads.set_thread_incognito(chat, True)
    record, _mend = _kept(chat, broken)
    folder = recordings.working_path(record).parent
    assert folder.is_dir()

    assert delete_thread(chat).deleted

    assert not folder.exists() and recordings.get(record.recording_id) is None


def test_a_save_that_fails_after_its_chat_was_deleted_keeps_nothing(chat, broken):
    from row_bot.thread_cleanup import delete_thread

    broken("chat takes no files")

    class Late:
        def request_stop(self, _reason: str) -> None:
            """Its last frames come after the chat has gone."""

    record = recordings.start(chat, "browser", max_minutes=5, begin=lambda _record, _path: Late())
    video = recordings.working_path(record)
    delete_thread(chat)
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(_MP4)
    recordings.finished(record, "conversation", video)

    assert not video.exists() and recordings.get(record.recording_id) is None


def test_clean_up_removes_only_the_videos_of_chats_that_are_gone(chat, broken):
    record, _mend = _kept(chat, broken)
    video = recordings.working_path(record)
    gone = recordings.recordings_root() / "a-deleted-chat"
    shutil.copytree(video.parent, gone)

    assert recordings.sweep_orphaned([chat], older_than=gone.stat().st_mtime - 60) == 0, "just made: it may be new"
    assert recordings.sweep_orphaned([chat], older_than=gone.stat().st_mtime + 60) == 1
    assert not gone.exists() and video.read_bytes() == _MP4


def test_a_kept_video_stays_listed_however_many_recordings_follow(chat, broken, monkeypatch):
    monkeypatch.setattr(recordings, "KEEP_PER_CONVERSATION", 1)
    kept, mend = _kept(chat, broken)
    mend()
    for _ in range(3):
        later, _captures = _start(chat)
        recordings.stop(later.recording_id, by="you")
    assert kept in recordings.list_recordings(chat)


def test_a_recording_doesnt_start_when_the_disk_couldnt_hold_it(chat, monkeypatch):
    monkeypatch.setattr(disk_space, "free_bytes", lambda _path: 50_000_000)
    with pytest.raises(recordings.RecordingError, match="There isn't room on the disk to record. .*50 MB free"):
        _start(chat)
    assert recordings.list_recordings(chat) == []
