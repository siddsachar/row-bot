"""Deleting one of a chat's files, with ten minutes to undo it (5.6).

One delete takes what one tile shows (every version, every part of a recording), moves all of it or none, and is
final only once ten minutes have passed, whatever the clocks say and however Row-Bot stopped. Nothing in use goes.
Real attachment storage in an isolated data folder; the clocks and the timer are the test's own.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401

pytestmark = pytest.mark.subsystem

A, B = "conversation-a", "conversation-b"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
WAV = b"RIFF\x00\x00\x00\x00WAVE" + b"0" * 64


def _mp4(n: int) -> bytes:
    return b"\x00\x00\x00\x18ftypmp42" + bytes([n]) * 64


def _kit(logo: str):
    from row_bot.video_brand import Brand

    return Brand(logo=logo)


class Clocks:
    """The calendar clock and the computer's running clock, each moved by hand."""

    def __init__(self) -> None:
        self.wall, self.running = 1_800_000_000.0, 50_000.0

    def time(self) -> float:
        return self.wall

    def monotonic(self) -> float:
        return self.running

    def passes(self, seconds: float) -> None:
        self.wall += seconds
        self.running += seconds


@pytest.fixture
def files(platform, tmp_path, monkeypatch):  # noqa: F811
    from row_bot import chat_file_delete, recordings, video_brand, video_edits
    from row_bot.tools import x_posting

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    clocks, schedule = Clocks(), chat_file_delete._schedule
    monkeypatch.setattr(chat_file_delete, "time", clocks)
    monkeypatch.setattr(chat_file_delete, "_schedule", lambda delay=600.0: None)
    monkeypatch.setattr(chat_file_delete, "_SEEN", {})
    monkeypatch.setattr(recordings, "_RECORDS", {})
    monkeypatch.setattr(recordings, "_LOADED_ROOT", None)
    monkeypatch.setattr(video_edits, "_RECORDS", {})
    monkeypatch.setattr(video_edits, "_LOADED_ROOT", video_edits.edits_root())
    monkeypatch.setattr(video_brand, "load", lambda: _kit(""))
    monkeypatch.setattr(x_posting, "_waiting_files", lambda: [])
    return SimpleNamespace(delete=chat_file_delete, schedule=schedule, clocks=clocks, media=tmp_path / "media", data=tmp_path)


def _add(name: str, data: bytes, chat: str = A, **lineage) -> str:
    from row_bot.application.attachments import register_attachment

    return register_attachment(chat, name, data, **lineage)["attachment_ref"]


def _recording(number: str = "1", parts: int = 3, chat: str = A):
    """A saved recording in several files, as ``recordings.finished`` leaves it."""
    from row_bot import recordings

    recording_id = f"rec-0000000{number}"
    refs = [_add(f"generated-recording{f'-part-{n}' if n > 1 else ''}.mp4", _mp4(int(number) * 10 + n), chat,
                 role="working", output_id=recording_id + (f"-{n}" if n > 1 else "")) for n in range(1, parts + 1)]
    record = recordings.Recording(recording_id=recording_id, conversation_id=chat, kind="browser", started_at=1.0,
                                  max_seconds=0, status="saved", stopped_by="idle", ended_at=13_331.0,
                                  duration_seconds=13_330.0, media_ref=refs[0], later_parts=refs[1:],
                                  mime_type="video/mp4", size_bytes=1)
    recordings._ensure_loaded()
    recordings._RECORDS[recording_id] = record
    recordings._save(record)
    return record, refs


def _names(chat: str = A) -> list[str]:
    from row_bot.application.attachments import list_conversation_files

    return [item["name"] for item in list_conversation_files(chat)]


def _on_disk(folder) -> dict[str, bytes]:
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("attachment_*")
            if path.is_file()}


def _restarted(files) -> None:
    """Row-Bot starts again: nothing it saw or held in memory is left."""
    from row_bot import recordings

    files.delete._SEEN.clear()
    recordings.sweep_leftovers()


# ── What one delete takes ───────────────────────────────────────────────────


def test_a_long_recording_is_one_item_and_goes_and_comes_back_whole(files):
    from row_bot import media_library, recordings

    record, refs = _recording()
    other = _add("cake.png", PNG, role="final")
    before = _on_disk(files.media / A)

    [listed] = [item for item in media_library.items() if item["kind"] == "video"]
    assert (listed["ref"], listed["parts"], listed["size"]) == (refs[0], 3, 3 * len(_mp4(1)))
    [tile] = media_library.outputs(conversation_id=A, show="working")["items"]
    assert (tile["ref"], tile["later_parts"], tile["size"]) == (refs[0], refs[1:], 3 * len(_mp4(1)))

    held = files.delete.delete(refs[1], A)  # Any part names the whole recording.
    assert (held["title"], held["parts"], held["versions"], held["seconds_left"]) == ("Recording", 3, 1, 600)
    assert [item["ref"] for item in media_library.items()] == [other]
    page = media_library.outputs(conversation_id=A, show="working")
    assert page["items"] == [] and [item["hold_id"] for item in page["deleted"]] == [held["hold_id"]]
    view = recordings.view(recordings.get(record.recording_id))
    assert (view["problem"], view["media_ref"], view["later_parts"]) == ("deleted", None, [])

    files.delete.undo(held["hold_id"], A)
    assert _on_disk(files.media / A) == before
    assert recordings.view(recordings.get(record.recording_id))["later_parts"] == refs[1:]
    assert files.delete.held(A) == []


def test_an_undo_is_remembered_until_the_same_file_is_deleted_again(files):
    """Its step's card says it is back after a reload, and Row-Bot, whose chat says it deleted the file, is told."""
    from row_bot.tools import media_tool

    ref = _add("a.mp4", _mp4(1))
    first = files.delete.delete(ref, A)["hold_id"]
    assert not files.delete.undone(first)
    files.delete.undo(first, A)
    _restarted(files)
    files.clocks.passes(100_000)
    files.delete.resume()
    assert files.delete.undone(first) and files.delete.find(first) is None
    assert "brought it back with Undo" in media_tool._media_find()

    second = files.delete.delete(ref, A)["hold_id"]
    assert not files.delete.undone(first)
    files.clocks.passes(600)
    files.delete.finish_due()
    assert not files.delete.undone(second) and not (files.media / A / "held").exists()


def test_every_version_goes_and_a_part_no_record_joins_stays_its_own_item(files):
    from row_bot import media_library

    versions = [_add("Birthday.mp4", _mp4(n), role="draft", output_id="vid-0001", version=n) for n in (1, 2, 3)]
    _add("Birthday review.jpg", b"\xff\xd8\xff" + b"0" * 64, role="working", output_id="vid-0001")
    lone = _add("generated-recording-part-2.mp4", _mp4(9), role="working", output_id="rec-0000000f-2")

    held = files.delete.delete(versions[0], A)
    assert (held["versions"], held["parts"], held["title"]) == (3, 1, "Birthday")
    assert sorted(_names()) == ["Birthday review.jpg", "generated-recording-part-2.mp4"]
    assert files.delete.item(lone, A).parts == 1
    assert [item["ref"] for item in media_library.items(kind="video")] == [lone]


def test_files_saved_before_each_had_its_own_name_keep_the_names_they_are_listed_under(files):
    """Two files that share a stored name are told apart by number: one deleted never gives its name away."""
    first, second = _add("clip.mp4", _mp4(1)), _add("clip.mp4", _mp4(2))
    record = files.media / A / f"attachment_{second.rpartition(':')[2]}.json"
    record.write_text(json.dumps({**json.loads(record.read_text()), "name": "clip.mp4"}))
    named = {ref: name for ref, name in ((item["attachment_ref"], item["name"]) for item in _listed())}
    newest, older = (first, second) if named[first] == "clip.mp4" else (second, first)
    assert named[older] == "clip-2.mp4"

    held = files.delete.delete(newest, A)
    assert _names() == ["clip-2.mp4"]
    assert _add("clip.mp4", _mp4(3)) and sorted(_names()) == ["clip-2.mp4", "clip-3.mp4"]  # Its name is still taken.
    files.delete.undo(held["hold_id"], A)
    assert {item["attachment_ref"]: item["name"] for item in _listed()}[newest] == "clip.mp4"


def _listed() -> list[dict]:
    from row_bot.application.attachments import list_conversation_files

    return list_conversation_files(A)


def test_another_chats_file_or_none_is_refused(files):
    theirs = _add("plan.pdf", b"%PDF-1.4 x", B)
    for ref in (theirs, f"{A}:{theirs.rpartition(':')[2]}", "nonsense", f"{A}:../../x"):
        with pytest.raises(files.delete.DeleteError, match="no such file in this chat"):
            files.delete.delete(ref, A)
    assert _names(B) == ["plan.pdf"]


# ── All or none ─────────────────────────────────────────────────────────────


def test_a_part_that_cant_move_leaves_every_part_in_place(files, monkeypatch):
    from row_bot import recordings

    record, refs = _recording()
    before = _on_disk(files.media / A)
    real = files.delete.file_replace.rename

    def rename(source, target):
        if refs[2].rpartition(":")[2] in str(source) and "held" in str(target):
            raise PermissionError(32, "in use")
        real(source, target)

    monkeypatch.setattr(files.delete, "file_replace", SimpleNamespace(rename=rename,
                                                                      replace=files.delete.file_replace.replace))
    with pytest.raises(files.delete.DeleteError, match="It’s open somewhere. Close it and try again."):
        files.delete.delete(refs[0], A)
    assert _on_disk(files.media / A) == before and not (files.media / A / "held").exists()
    assert recordings.get(record.recording_id).status == "saved"


def test_a_delete_cut_short_is_put_back_at_the_next_start(files, monkeypatch):
    from row_bot import recordings

    record, refs = _recording()
    before = _on_disk(files.media / A)
    real = files.delete.file_replace.rename
    moved = []

    def rename(source, target):
        if len(moved) == 3:
            raise SystemExit  # Row-Bot stops in the middle.
        moved.append(source)
        real(source, target)

    monkeypatch.setattr(files.delete, "file_replace", SimpleNamespace(rename=rename,
                                                                      replace=files.delete.file_replace.replace))
    with pytest.raises(SystemExit):
        files.delete.delete(refs[0], A)
    assert _on_disk(files.media / A) != before
    monkeypatch.setattr(files.delete, "file_replace", SimpleNamespace(rename=real, replace=__import__(
        "row_bot.file_replace", fromlist=["replace"]).replace))

    _restarted(files)
    assert files.delete.held(A) == []  # Never offered as deleted.
    files.delete.resume()
    assert _on_disk(files.media / A) == before
    assert recordings.get(record.recording_id).status == "saved"


# ── The ten minutes ─────────────────────────────────────────────────────────


def test_undo_works_for_ten_minutes_and_then_the_files_are_gone_for_good(files):
    from row_bot import media_library, recordings, storage_areas

    record, refs = _recording()
    media_library.set_tags(refs[0], ["demo"])
    held = files.delete.delete(refs[0], A)
    storage = storage_areas.size_of([files.media], [])
    assert storage >= 3 * len(_mp4(1))  # Counted until it's gone.

    files.clocks.passes(599)
    files.delete.finish_due()
    assert files.delete.find(held["hold_id"])["seconds_left"] == 1

    files.clocks.passes(1)
    files.delete.finish_due()
    assert files.delete.find(held["hold_id"]) is None and _on_disk(files.media) == {}
    assert not (files.media / A / "held").exists() and media_library._tags() == {}
    assert recordings.get(record.recording_id).media_ref == ""
    assert recordings.summary(recordings.get(record.recording_id)).endswith("its video was deleted.")
    with pytest.raises(files.delete.DeleteError, match="gone for good"):
        files.delete.undo(held["hold_id"], A)


@pytest.mark.parametrize(("wall", "running", "over"), [
    (30, 30, False),              # Started again half a minute later.
    (700, 700, True),             # Started again after the ten minutes.
    (86_400, 30, False),          # The date was set a day ahead.
    (-86_400, 700, False),        # The date was set back: this run waits its own ten minutes.
    (3_600, -49_900, False),      # The computer was started again: it has run for only 100 seconds.
    (3_600, -49_300, True),       # The computer was started again and has run for more than ten minutes.
    (100, 900_000, False),        # The data folder is on another computer, which has run for longer.
])
def test_a_restart_or_a_changed_clock_never_ends_a_hold_early(files, wall, running, over):
    ref = _add("clip.mp4", _mp4(1))
    held = files.delete.delete(ref, A)
    files.clocks.wall += wall
    files.clocks.running += running
    _restarted(files)
    files.delete.resume()
    assert (files.delete.find(held["hold_id"]) is None) is over
    if not over:
        files.clocks.running += 600  # Whatever the date says, this run has now seen it for ten minutes.
        files.delete.finish_due()
        assert files.delete.find(held["hold_id"]) is None


def test_a_hold_that_cant_be_read_is_kept_and_an_end_cut_short_is_finished(files, monkeypatch):
    kept, ending = _add("a.mp4", _mp4(1)), _add("b.mp4", _mp4(2))
    first, second = files.delete.delete(kept, A), files.delete.delete(ending, A)
    (files.media / A / "held" / first["hold_id"] / "hold.json").write_text("{not json")
    path = files.media / A / "held" / second["hold_id"] / "hold.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "state": "ending"}))

    _restarted(files)
    files.clocks.passes(100_000)
    assert files.delete.resume() == 2
    assert [name for name in _on_disk(files.media) if name.endswith(".bin")] == [
        str(files.media.joinpath(A, "held", first["hold_id"], f"attachment_{kept.rpartition(':')[2]}.bin")
            .relative_to(files.media))]


def test_a_file_that_cant_be_removed_yet_is_tried_again(files, monkeypatch):
    held = files.delete.delete(_add("a.mp4", _mp4(1)), A)
    [stored] = (files.media / A / "held" / held["hold_id"]).glob("*.bin")
    waits: list[float] = []
    monkeypatch.setattr(files.delete, "_schedule", waits.append)
    files.clocks.passes(600)
    real = type(stored).unlink
    monkeypatch.setattr(type(stored), "unlink", lambda self, missing_ok=False: (_ for _ in ()).throw(
        PermissionError(32, "in use")) if self.suffix == ".bin" else real(self, missing_ok))
    files.delete.finish_due()
    assert stored.exists() and waits and waits[0] <= 60
    with pytest.raises(files.delete.DeleteError):  # Its time is over: Undo doesn't bring back half of it.
        files.delete.undo(held["hold_id"], A)
    monkeypatch.setattr(type(stored), "unlink", real)
    files.delete.finish_due()
    assert not stored.exists()


def test_the_next_look_is_at_the_soonest_hold_and_is_never_put_off(files, monkeypatch):
    import threading

    asked: list[float] = []

    class Timer:
        def __init__(self, delay, _run) -> None:
            self.delay = delay

        def start(self) -> None:
            asked.append(self.delay)

        def is_alive(self) -> bool:
            return True

        def cancel(self) -> None:
            asked.append(-self.delay)

    monkeypatch.setattr(files.delete, "threading", SimpleNamespace(Timer=Timer, Lock=threading.Lock))
    monkeypatch.setattr(files.delete, "_TIMER", None)
    for delay in (600, 599, 700):
        files.schedule(delay)
    assert asked == [600.5, -600.5, 599.5]


def test_deleting_the_chat_takes_its_holds_with_it_at_once(files):
    from row_bot.thread_cleanup import _purge_thread_files

    held = files.delete.delete(_add("a.mp4", _mp4(1)), A)
    _purge_thread_files(A)
    assert not (files.media / A).exists() and files.delete.find(held["hold_id"]) is None
    files.delete.finish_due()
    assert not (files.media / A).exists()


def test_a_backup_and_a_copied_chat_leave_deleted_files_out(files):
    from row_bot.application.attachments import AttachmentError, copy_attachment
    from row_bot.application.profile_backup import _files

    ref, kept = _add("a.mp4", _mp4(1)), _add("b.mp4", _mp4(2))
    files.delete.delete(ref, A)
    saved = [path.name for path in _files(files.data, {}) if path.is_relative_to(files.media)]
    assert sorted(saved) == sorted(f"attachment_{kept.rpartition(':')[2]}.{kind}" for kind in ("bin", "json"))
    with pytest.raises(AttachmentError):
        copy_attachment(ref, B)


# ── In use ──────────────────────────────────────────────────────────────────


def test_what_a_video_uses_stays_and_the_refusal_names_the_video(files):
    from row_bot import video_projects

    record, refs = _recording()
    voice, spare = _add("line.wav", WAV, role="working"), _add("spare.wav", WAV + b"1", role="working")
    project = video_projects.create(A, "Sign-up in 30 seconds", [
        {"source": record.recording_id, "start": 0, "end": 2, "line": "Hello", "voice": "line.wav"}])
    video_projects.change(project, by="you", scenes=[{"card": "The end"}])  # An older version still uses them.

    for ref in (refs[2], voice):
        with pytest.raises(files.delete.DeleteError, match="The video “Sign-up in 30 seconds” uses it"):
            files.delete.delete(ref, A)
    assert files.delete.delete(spare, A)["title"] == "Spare"


def test_a_made_video_can_go_and_its_project_can_make_it_again(files):
    from row_bot import video_edits, video_projects

    made = _add("Demo.mp4", _mp4(5), role="draft", output_id="vid-x")
    project = video_projects.create(A, "Demo", [{"card": "Hello"}])
    video_edits._RECORDS["edit-00000001"] = video_edits.VideoEdit(
        edit_id="edit-00000001", conversation_id=A, kind="video", summary="", output_name="Demo", started_at=1.0,
        status="saved", media_ref=made)
    video_projects._update(project, 1, edit_id="edit-00000001")

    files.delete.delete(made, A)
    assert video_projects.get(project.project_id, A).latest.edit_id  # Undo brings it back.
    files.clocks.passes(600)
    files.delete.finish_due()
    latest = video_projects.get(project.project_id, A).latest
    assert (latest.edit_id, latest.problem) == ("", video_projects.DELETED)
    assert "made before" in video_projects.summary(video_projects.get(project.project_id, A))


def test_other_uses_are_refused_each_in_its_own_words(files, monkeypatch):
    from row_bot import media_library, threads, video_brand, video_edits
    from row_bot.application import client_queue
    from row_bot.application.attachments import inspect_attachment
    from row_bot.tools import x_posting

    def why(ref: str) -> str:
        with pytest.raises(files.delete.DeleteError) as refused:
            files.delete.delete(ref, A)
        assert str(files.media) not in str(refused.value)
        return str(refused.value)

    logo, look, post, draft, queued, edited, clip = (_add(f"{name}.png", PNG + name.encode()) for name in (
        "logo", "look", "post", "draft", "queued", "edited", "clip"))
    monkeypatch.setattr(video_brand, "load", lambda: _kit(logo))
    media_library.set_tags(look, ["character: maya"])
    monkeypatch.setattr(x_posting, "_waiting_files", lambda: [("post:1", 0, {"path": post})])
    threads.save_thread_draft(A, "Look", source="unified_client", attachments=[inspect_attachment(draft)])
    monkeypatch.setattr(client_queue, "waiting_files", lambda chat: {queued})
    video_edits._RECORDS["edit-00000002"] = video_edits.VideoEdit(
        edit_id="edit-00000002", conversation_id=A, kind="frames", summary="", output_name="", started_at=1.0,
        status="editing", reads=frozenset({edited}))

    assert why(logo) == "It’s your brand kit’s logo. Choose another logo first."
    assert "your saved character “maya”" in why(look)
    assert why(post) == "A post waiting to go out on X uses it."
    assert "the message you’re writing" in why(draft)
    assert why(queued) == "It’s attached to a message waiting to be sent."
    assert "A video is being made from it" in why(edited)
    monkeypatch.setattr(x_posting, "_waiting_files", lambda: 1 / 0)
    assert "couldn’t check" in why(clip)  # A use that can't be checked counts as one.
    assert len(_names()) == 7


def test_a_recording_still_being_saved_stays(files):
    from row_bot import recordings

    record, refs = _recording(parts=1)
    record.status, record.media_ref = "saving", ""
    with pytest.raises(files.delete.DeleteError, match="still being saved"):
        files.delete.delete(refs[0], A)
    assert recordings.get(record.recording_id) is record


def test_a_file_waiting_with_a_queued_message_is_seen(platform):  # noqa: F811
    from row_bot.application import client_queue

    assert client_queue.waiting_files(A) == set()


# ── Asked in a chat ─────────────────────────────────────────────────────────


@pytest.fixture
def asked(files, monkeypatch):
    """media_delete as the agent offers it at a level, with the person's answer; what each card said."""
    import row_bot.agent as agent
    from row_bot import approval_review, tool_outputs
    from row_bot.approval_review import ReviewVerdict
    from row_bot.tools import registry

    cards: list[dict] = []
    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: A)
    monkeypatch.setattr(approval_review, "review", lambda payload, **_: ReviewVerdict("ask", "It deletes a file."))

    def offer(level: str, answer: bool = True, inside=None):
        monkeypatch.setattr(agent, "get_approval_mode", lambda: level)
        monkeypatch.setattr("row_bot.tools.approval_gate.current_approval_mode", lambda: level)

        def interrupt(payload):
            cards.append(payload)
            if inside:
                inside()
            return answer

        monkeypatch.setattr(agent, "interrupt", interrupt)
        tool = registry.get_tool("media")
        return {item.name: item for item in agent._gate_changes(tool.as_langchain_tools(),
                                                                tool.destructive_tool_names, level)}

    return SimpleNamespace(offer=offer, cards=cards)


@pytest.mark.parametrize("level", ["approve", "auto"])
def test_the_card_says_what_goes_and_only_a_yes_deletes(files, asked, level):
    record, refs = _recording()
    declined = asked.offer(level, answer=False)["media_delete"].invoke({"ref": refs[0]})
    assert "cancelled" in declined and len(_names()) == 3

    result = asked.offer(level)["media_delete"].invoke({"ref": refs[0]})
    card = asked.cards[-1]
    assert (card["label"], card["question"]) == ("Delete file", "Delete Recording?")
    assert card["description"] == "3 parts, 1 KB. You can undo it for 10 minutes."
    assert "This frees 1 KB in 10 minutes" in result and _names() == []


def test_hands_off_deletes_with_undo_and_block_never_offers_it(files, asked):
    ref = _add("a.mp4", _mp4(1))
    assert "media_delete" not in asked.offer("block")
    assert "media_find" in asked.offer("block")
    from row_bot.application.conversation_traces import specialize_tool_result

    result = asked.offer("full")["media_delete"].invoke({"ref": ref})
    assert asked.cards == [] and _names() == []
    card = specialize_tool_result({"name": "media_delete", "content": result})
    assert (card.kind, card.display_name) == ("file_deleted", "a.mp4")
    assert files.delete.find(card.hold_id)["conversation_id"] == A


def test_nobody_is_asked_about_what_cant_be_deleted(files, asked, monkeypatch):
    from row_bot import threads, video_brand

    logo, theirs = _add("logo.png", PNG), _add("theirs.png", PNG + b"1", B)
    monkeypatch.setattr(video_brand, "load", lambda: _kit(logo))
    delete = asked.offer("approve")["media_delete"]
    said = delete.invoke({"ref": logo})
    assert said == ("“logo.png” wasn't deleted. It’s your brand kit’s logo. Choose another logo first. "
                    "Tell the person.")
    assert delete.invoke({"ref": "C:/Users/someone/secret.txt"}).startswith("Nothing was deleted.")
    threads.set_thread_incognito(B, True)
    assert delete.invoke({"ref": theirs}).startswith("Nothing was deleted.")
    assert asked.cards == [] and str(files.media) not in said


def test_another_chats_file_is_named_with_its_chat_and_what_started_since_the_card_stops_it(files, asked,
                                                                                             monkeypatch):
    from row_bot import video_brand

    theirs = _add("theirs.png", PNG, B)
    result = asked.offer("approve", inside=lambda: monkeypatch.setattr(
        video_brand, "load", lambda: _kit(theirs)))["media_delete"].invoke({"ref": theirs})
    assert "from the chat “conversation-b”" in asked.cards[0]["description"]
    assert "brand kit’s logo" in result and _names(B) == ["theirs.png"]


def test_a_read_only_profile_never_deletes():
    from row_bot.tools.profile_policy import read_only_refusal

    assert read_only_refusal("media_delete", {"ref": "x"}, source="core", parent="media").startswith("BLOCKED")


def test_media_find_tells_a_long_idle_recording_from_the_others(files):
    from row_bot.tools import media_tool

    _record, refs = _recording()
    found = media_tool._media_find(kind="video")
    assert f"generated-recording.mp4 (video, 3 parts, 1 KB, 3:42:10 long, ended when its page stopped changing) · {refs[0]}" in found
