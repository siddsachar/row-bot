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


# ── Beside deleting a chat's file, with its Undo ────────────────────────────


@pytest.fixture
def files(monkeypatch):
    """Deleting a chat's file, with no timer running."""
    from row_bot import chat_file_delete

    monkeypatch.setattr(chat_file_delete, "_schedule", lambda delay=600.0: None)
    monkeypatch.setattr(chat_file_delete, "_SEEN", {})
    return chat_file_delete


def _saved(chat: str, parts: int = 1):
    record, captures = _start(chat)
    first = recordings.working_path(record)
    captures[0].parts = [first, *(first.with_name(f"{first.stem}-{n}.mp4") for n in range(2, parts + 1))]
    for number, part in enumerate(captures[0].parts[1:], start=2):
        part.write_bytes(_MP4 + bytes([number]))
    recordings.stop(record.recording_id, by="you")
    return record


def _listed(chat: str) -> list[str]:
    from row_bot.application.attachments import list_conversation_files

    return sorted(item["name"] for item in list_conversation_files(chat))


def test_a_video_the_person_deleted_is_never_one_that_is_kept_and_undo_brings_its_card_back(chat, files, monkeypatch):
    record = _saved(chat, parts=2)
    refs = [record.media_ref, *record.later_parts]
    held = files.delete(refs[1], chat)
    recordings.working_path(record).write_bytes(_MP4)  # Left behind: it was open elsewhere when it was saved.

    for _start_up in range(2):
        view = recordings.view(recordings.get(record.recording_id))
        assert (view["problem"], view["kept_in"], view["kept_bytes"]) == ("deleted", "", 0)
        assert "kept on this computer" not in recordings.summary(recordings.get(record.recording_id))
        with pytest.raises(recordings.SaveAgainError, match="not_kept"):
            recordings.save_again(record.recording_id)
        files.resume()
        _restart()
        assert not recordings.working_path(record).exists(), "a deleted video leaves no copy"

    files.undo(held["hold_id"], chat)
    view = recordings.view(recordings.get(record.recording_id))
    assert (view["status"], view["problem"], view["kept_in"]) == ("saved", "", "")
    assert [view["media_ref"], *view["later_parts"]] == refs

    files.delete(refs[0], chat)
    monkeypatch.setattr(files, "UNDO_SECONDS", -1.0)  # Its ten minutes are over.
    files.resume()
    _restart()
    view = recordings.view(recordings.get(record.recording_id))
    assert (view["problem"], view["media_ref"], view["kept_in"], _listed(chat)) == ("deleted", None, "", [])


@pytest.mark.parametrize("crash_between", [False, True])
def test_start_up_finishes_a_delete_cut_short_and_keeps_a_recording_cut_short(chat, files, broken, monkeypatch,
                                                                              crash_between):
    deleted, half_moved = _saved(chat, parts=2), _saved(chat, parts=2)
    files.delete(deleted.media_ref, chat)
    with monkeypatch.context() as during:  # Row-Bot closes with one of the two files moved.
        moved, real = [], files.file_replace.rename

        class Closed(BaseException):
            pass

        def rename(source, target):
            if len(moved) == 2:
                raise Closed
            moved.append(source)
            real(source, target)

        during.setattr(files.file_replace, "rename", rename)
        with pytest.raises(Closed):
            files.delete(half_moved.media_ref, chat)
    recording, _captures = _start(chat)
    recordings.working_path(recording).write_bytes(b"cut short")
    recordings._RECORDS.clear()

    monkeypatch.setattr(recordings, "_LOADED_ROOT", None)
    files.resume()
    if crash_between:
        recordings._RECORDS.clear()
        monkeypatch.setattr(recordings, "_LOADED_ROOT", None)
        files.resume()
    _restart()

    assert recordings.get(deleted.recording_id).problem == "deleted"
    assert [hold["title"] for hold in files.held(chat)] and len(files.held(chat)) == 1
    back = recordings.get(half_moved.recording_id)
    assert (back.status, len(_listed(chat))) == ("saved", 2)
    kept = recordings.get(recording.recording_id)
    assert (kept.status, kept.stopped_by, kept.problem) == ("failed", "quit", "not_saved")
    assert [path.read_bytes() for path in recordings.kept_videos(kept)] == [b"cut short"]


@pytest.mark.parametrize("in_chat", [1, 2])
def test_row_bot_closing_while_a_video_goes_into_its_chat_saves_it_once_or_keeps_it_whole(chat, files, monkeypatch,
                                                                                        in_chat):
    from row_bot.application import attachments

    real, saved = attachments.register_attachment, []

    def register(*args, **fields):
        if len(saved) == in_chat:
            raise OSError(errno.EIO, "closed")
        saved.append(real(*args, **fields))
        return saved[-1]

    with monkeypatch.context() as during:
        during.setattr(attachments, "register_attachment", register)
        during.setattr(recordings, "_take_back", lambda _refs: None)
        during.setattr(recordings, "_ended", lambda record, _problem: record.done.set())
        record = _saved(chat, parts=2)
    assert len(_listed(chat)) == in_chat
    _restart()

    record = recordings.get(record.recording_id)
    assert files.held(chat) == [] and record.stopped_by == "you"
    if in_chat == 2:
        assert record.status == "saved" and len(record.later_parts) == 1 and len(_listed(chat)) == 2
        assert not recordings.working_path(record).exists()
    else:
        assert len(recordings.kept_videos(record)) == 2 and _listed(chat) == []
        assert record.problem == "not_saved", "Try saving again is offered"


def test_parts_taken_back_are_not_files_the_person_deleted(service, chat, files, monkeypatch):  # noqa: F811
    from row_bot.application import attachments

    real, saved = attachments.register_attachment, []

    def second_fails(*args, **fields):
        if saved:
            raise OSError(errno.ENOSPC, "No space left on device")
        saved.append(real(*args, **fields))
        return saved[0]

    monkeypatch.setattr(attachments, "register_attachment", second_fails)
    record = _saved(chat, parts=2)

    assert saved and _listed(chat) == [] and len(recordings.kept_videos(record)) == 2
    assert files.held(chat) == [] and files.brought_back(chat) == frozenset()
    assert recordings.view(record)["problem"] == "not_saved"


@pytest.mark.parametrize("undo_first", [False, True])
def test_a_chat_with_a_kept_video_and_a_deleted_file_goes_with_both(chat, files, broken, undo_first):
    from row_bot import threads
    from row_bot.thread_cleanup import delete_thread

    deleted = _saved(chat)
    kept, _mend = _kept(chat, broken)
    held = files.delete(deleted.media_ref, chat)
    assert recordings.kept_videos(kept) and recordings.get(kept.recording_id).problem == "not_saved"
    if undo_first:
        files.undo(held["hold_id"], chat)
        assert recordings.kept_videos(kept), "Undo of one file leaves the kept video as it was"

    assert delete_thread(chat).deleted
    files.finish_due()  # The hold's timer comes after its chat went.

    assert not recordings.working_path(kept).parent.exists()
    assert not (threads._MEDIA_DIR / chat).exists()
    assert files.find(held["hold_id"]) is None and recordings.list_recordings(chat) == []
