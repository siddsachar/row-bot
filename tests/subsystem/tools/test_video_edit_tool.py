"""edit_video (F3): an edit runs as a background job through the process manager and is saved to
the chat's files; reading and writing stay inside the chat's files and the workspace.

The tracked-process owner is a fake that "runs ffmpeg" by writing the file its arguments name,
so the real job manager, process manager and file owner are exercised with nothing started.
"""

from __future__ import annotations

import io
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 200


def _jpeg() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (64, 36), (200, 40, 40)).save(output, format="JPEG")
    return output.getvalue()


class _Tracked:
    def __init__(self, on_quiesced, on_output):
        self.on_quiesced, self.on_output = on_quiesced, on_output
        self.process = SimpleNamespace(pid=None)
        self.child_pid = None
        self.done = threading.Event()
        self.stop_requested = False
        self.code = ""
        self.exit_code = None

    def exit(self, code: int) -> None:
        if not self.done.is_set():
            self.exit_code = code
            self.on_quiesced(self)
            self.done.set()


@pytest.fixture
def studio(tmp_path, monkeypatch, reload_for_data_dir):
    """A chat with a video in its files, a workspace folder, a fake ffmpeg and a fake process owner."""
    (threads,) = reload_for_data_dir(tmp_path / "data", "row_bot.threads")
    from row_bot import background_processes, ffmpeg_runtime, video_edits
    from row_bot.application.attachments import register_attachment
    from row_bot.developer import runtime
    from row_bot.tools import approval_gate, registry
    from row_bot.tools import video_editing_tool as video_tool
    from row_bot.tools import vision_tool
    from row_bot.video_editing import VideoInfo

    chat = threads.create_thread("Demo", seed_default_skills=False)
    other = threads.create_thread("Other", seed_default_skills=False)
    register_attachment(chat, "demo.mp4", MP4)
    workspace = tmp_path / "workspace"
    (workspace / "clips").mkdir(parents=True)
    (workspace / "clips" / "intro.mp4").write_bytes(MP4)
    registry.set_tool_config("filesystem", "workspace_root", str(workspace))
    state = SimpleNamespace(chat=chat, other=other, workspace=workspace, started=[], hold=False, fail="",
                            asked=[], answer=True, mode="approve", tracked=[], data=tmp_path / "data")

    def launch(root, argv, command, *, on_quiesced=None, on_output=None, **_kw):
        tracked = _Tracked(on_quiesced, on_output)
        state.started.append({"argv": list(argv), "command": command, "folder": Path(root),
                              "graph": (Path(root) / "graph.txt").read_text(encoding="utf-8")
                              if (Path(root) / "graph.txt").exists() else "", "tracked": tracked})
        state.tracked.append(tracked)
        if state.hold:
            return tracked
        finish(tracked, Path(root), argv)
        return tracked

    def finish(tracked, root, argv):
        if state.fail:
            tracked.on_output("stderr", f"[out#0] {state.fail}\n")
            tracked.exit(1)
            return
        for arg in argv:
            if arg.startswith("file:") and argv[argv.index(arg) - 1] != "-i":
                name = arg[len("file:"):]
                if "%02d" in name:  # One read that picks a still at each time (stills_arguments).
                    for number in range(1, " ".join(argv).count("gte(t,") + 1):
                        (root / (name % number)).write_bytes(_jpeg())
                    continue
                (root / name).write_bytes(_jpeg() if name.endswith(".jpg") else MP4)
        tracked.on_output("stdout", "out_time_us=3000000\nprogress=end\n")
        tracked.exit(0)

    def stop(tracked):
        tracked.stop_requested = True
        tracked.exit(130)

    monkeypatch.setattr(runtime, "launch_tracked_process", launch)
    monkeypatch.setattr(runtime, "stop_tracked_process", stop)
    monkeypatch.setattr(runtime, "retire_tracked_process", lambda _state: True)
    fake = ffmpeg_runtime.Ffmpeg(executable="ffmpeg", source="row_bot", version="7.1",
                                 licence="GPL version 3 or later")
    state.ffmpeg = fake
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: fake)
    infos = {"input-1.mp4": VideoInfo(6.0, 640, 360, 30.0, True),
             "output.mp4": VideoInfo(3.0, 640, 360, 30.0, True)}
    monkeypatch.setattr(video_edits, "probe_video",
                        lambda _ffmpeg, path, _folder: infos.get(path, VideoInfo(4.0, 320, 240, 25.0, False)))
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: state.chat)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state.mode)
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: state.asked.append(payload) or state.answer)
    state.cannot_see = ""  # Why Vision can't look at pictures; empty when it can.
    monkeypatch.setattr(vision_tool, "_get_vision_service",
                        lambda: SimpleNamespace(cannot_see=lambda: state.cannot_see))
    state.finish = finish
    state.edit = lambda **kwargs: video_tool._edit_video(**kwargs)
    state.edits = video_edits
    yield state
    video_edits.stop_all(timeout=2)
    background_processes.stop_all(timeout=1)


def _edit_id(result: str) -> str:
    import re

    return re.search(r"Video edit (edit-[0-9a-f]{8}): ", result).group(1)


def test_an_edit_runs_ffmpeg_in_the_background_manager_and_saves_a_new_video_to_the_chat(studio):
    from row_bot import background_processes
    from row_bot.application.attachments import read_attachment

    result = studio.edit(inputs=["demo.mp4"], steps=[{"op": "trim", "start": 1, "end": 4}], name="cut")

    assert result.startswith("Video edit edit-") and result.splitlines()[0].endswith(
        ': Output "cut" v1 (working) · cut.mp4')
    assert "Saved 0:03 of video (1 KB) to this chat's files: present shows it to the person. Trimmed." in result
    assert studio.asked == []  # A new file in the chat's files replaces nothing: no approval.
    edit = studio.edits.get(_edit_id(result))
    view = studio.edits.view(edit)
    assert (view["status"], view["mime_type"], view["progress"]) == ("saved", "video/mp4", 1.0)
    assert view["ffmpeg"] == "ffmpeg 7.1 (GPL version 3 or later), downloaded from PyPI"
    assert read_attachment(view["media_ref"])[1] == MP4
    from row_bot.application.attachments import attachment_lineage

    lineage = attachment_lineage(view["media_ref"])  # A working file of its own edit, made from its source.
    assert (lineage["role"], lineage["output_id"], lineage["made_from"]) == ("working", edit.edit_id, ["demo.mp4"])
    [run] = studio.started
    assert run["argv"][0] == "ffmpeg" and "-/filter_complex" in run["argv"]
    assert run["argv"][run["argv"].index("-ss"):run["argv"].index("-ss") + 4] == ["-ss", "1", "-t", "3"]
    assert run["folder"] == studio.edits.working_folder(edit)
    assert not run["folder"].exists()  # The working folder goes once it is saved.
    [process] = background_processes.list_processes(studio.chat)
    assert process.name == "Video edit" and process.status == "finished"


def test_a_video_projects_render_is_a_draft_version_of_its_project(studio):
    from row_bot.application.attachments import attachment_lineage
    from row_bot.media_sources import resolve
    from row_bot.video_editing import parse_steps

    edit = studio.edits.start(studio.edits.Request(
        conversation_id=studio.chat, kind="video", sources=resolve("demo.mp4", studio.chat),
        steps=parse_steps([{"op": "trim", "start": 1, "end": 4}]), output_name="Launch demo v2.mp4",
        role="draft", output_id="vid-1a2b3c4d", version=2))
    studio.edits.wait(edit, 10)

    lineage = attachment_lineage(studio.edits.get(edit.edit_id).media_ref)
    assert (lineage["role"], lineage["output_id"], lineage["version"]) == ("draft", "vid-1a2b3c4d", 2)


def test_a_long_edit_carries_on_with_progress_and_stops_with_nothing_saved(studio, monkeypatch):
    from row_bot.application.attachments import list_conversation_files
    from row_bot.tools import video_editing_tool as video_tool

    monkeypatch.setattr(video_tool, "INLINE_SECONDS", 0.05)
    studio.hold = True

    result = studio.edit(inputs=["demo.mp4"], steps=[{"op": "speed", "factor": 2}])
    edit = studio.edits.get(_edit_id(result))
    assert "carries on in the background and the chat shows its progress with Stop" in result
    for _ in range(500):  # The job records its process just after the process starts.
        if studio.tracked and edit.status == "editing":
            break
        threading.Event().wait(0.01)
    studio.tracked[0].on_output("stdout", "out_time_us=1500000\n")
    view = studio.edits.view(edit)
    assert (view["status"], view["progress"], view["duration_seconds"]) == ("editing", 0.5, 3.0)

    studio.edits.stop(edit.edit_id, by="you")
    assert studio.edits.wait(edit, 5)
    assert (edit.status, edit.stopped_by) == ("stopped", "you")
    assert [item["name"] for item in list_conversation_files(studio.chat)] == ["demo.mp4"]
    assert studio.edits.summary(edit).endswith("stopped by the person; nothing was saved.")


@pytest.mark.parametrize("source", ["../outside.mp4", "clips/../../outside.mp4", ".git/x.mp4"])
def test_paths_outside_the_workspace_are_refused(studio, source):
    (studio.workspace.parent / "outside.mp4").write_bytes(MP4)

    result = studio.edit(inputs=[source])

    assert result == f"{source} isn't a file in the workspace (paths can't leave it or go through links)."
    assert studio.started == [] and studio.edits.list_edits() == []


def test_a_video_outside_the_workspace_is_read_in_place_once_allowed(studio):
    """5.3.1 A1: a full path elsewhere asks by the approval level; Row-Bot's data never opens."""
    outside = studio.workspace.parent / "trip.mp4"
    outside.write_bytes(MP4)
    private = studio.data / "media" / "secret.mp4"
    private.write_bytes(MP4)

    studio.answer = False
    assert "nothing outside the workspace was read" in studio.edit(inputs=[str(outside)])
    assert studio.started == []

    studio.answer = True
    assert "Joined 2 videos" in studio.edit(inputs=[str(outside), "clips/intro.mp4"])
    assert f"file:{outside.resolve()}" in studio.started[0]["argv"]
    assert [asked["description"] for asked in studio.asked] == [f"Outside the workspace: {outside.resolve()}"] * 2

    asked = len(studio.asked)
    assert studio.edit(inputs=[str(private)]) == (
        "That path is inside Row-Bot's private data folder, which tools can't read.")
    assert len(studio.asked) == asked
    assert studio.edit(inputs=["missing.mp4"]).startswith("Couldn't find missing.mp4 in this chat's files or the "
                                                          "workspace.")


def test_a_link_out_of_the_workspace_is_refused(studio):
    outside = studio.workspace.parent / "outside.mp4"
    outside.write_bytes(MP4)
    try:
        os.symlink(outside, studio.workspace / "clips" / "linked.mp4")
    except (OSError, NotImplementedError):
        pytest.skip("This computer can't make symbolic links here.")

    assert studio.edit(inputs=["clips/linked.mp4"]) == (
        "clips/linked.mp4 isn't a file in the workspace (paths can't leave it or go through links).")
    assert studio.started == []


def test_workspace_videos_are_read_in_place_and_joined(studio):
    result = studio.edit(inputs=["demo.mp4", "clips/intro.mp4"])

    assert "Joined 2 videos" in result
    [run] = studio.started
    assert f"file:{studio.workspace / 'clips' / 'intro.mp4'}" in run["argv"]
    assert "file:input-1.mp4" in run["argv"]  # A chat file is copied in (checked) first.


def test_a_recording_or_edit_from_another_chat_is_refused(studio, monkeypatch):
    first = studio.edit(inputs=["demo.mp4"])
    edit_id = _edit_id(first)
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: studio.other)

    assert studio.edit(inputs=[edit_id]) == f"{edit_id} isn't a video edit in this chat."
    assert studio.edit(inputs=["rec-0000abcd"]) == "rec-0000abcd isn't a recording in this chat."
    assert studio.edit(action="status", edit_id=edit_id) == f"{edit_id} isn't a video edit in this chat."
    assert studio.edit(action="save", edit_id=edit_id, path="x.mp4") == f"{edit_id} isn't a video edit in this chat."


def test_an_earlier_edit_can_be_edited_again_without_replacing_it(studio):
    from row_bot.application.attachments import list_conversation_files

    first = _edit_id(studio.edit(inputs=["demo.mp4"], name="demo"))
    second = studio.edit(inputs=[first], steps=[{"op": "text", "text": "v2"}], name="demo")

    assert second.splitlines()[0].endswith(" · demo-3.mp4")  # Each output in a chat has its own name.
    names = [item["name"] for item in list_conversation_files(studio.chat)]
    assert sorted(names) == ["demo-2.mp4", "demo-3.mp4", "demo.mp4"]  # None replaced; each has its own name.


def test_saving_into_the_workspace_writes_a_new_file_and_replacing_one_asks(studio):
    edit_id = _edit_id(studio.edit(inputs=["demo.mp4"], name="demo"))
    target = studio.workspace / "videos" / "demo.mp4"

    assert studio.edit(action="save", edit_id=edit_id, path="videos/demo.mp4") == \
        "Saved videos/demo.mp4 in the workspace."
    assert target.read_bytes() == MP4
    [asked] = studio.asked  # On Ask, as every tool's new file.
    assert (asked["tool"], asked["question"]) == ("edit_video", "Save videos/demo.mp4 in the workspace?")
    studio.asked.clear()

    target.write_bytes(b"the person's own video")
    studio.answer = False
    refused = studio.edit(action="save", edit_id=edit_id, path="videos/demo.mp4")
    [asked] = studio.asked
    assert asked["question"] == "Replace videos/demo.mp4 in the workspace?"
    assert "nothing was saved" in refused and target.read_bytes() == b"the person's own video"

    studio.answer = True
    assert studio.edit(action="save", edit_id=edit_id, path="videos/demo.mp4") == (
        "Approval: asked; approved by you\nSaved videos/demo.mp4 in the workspace.")
    assert target.read_bytes() == MP4

    studio.mode = "block"
    target.write_bytes(b"again")
    assert studio.edit(action="save", edit_id=edit_id, path="videos/demo.mp4").startswith("BLOCKED: Replacing")
    assert target.read_bytes() == b"again"
    assert studio.edit(action="save", edit_id=edit_id, path="../escape.mp4") == (
        "../escape.mp4 isn't a path Row-Bot can write in the workspace (paths can't leave it).")
    outside = studio.workspace.parent / "escape.mp4"
    assert studio.edit(action="save", edit_id=edit_id, path=str(outside)) == (
        f"{outside} is outside the workspace; this uses files in it. Copy the file with workspace_copy_file, "
        "which asks first.")
    assert not outside.exists()


def test_the_card_for_a_saved_video_or_stills_says_what_is_in_them_isnt_shown(studio, monkeypatch):
    from row_bot import waiting_changes
    from row_bot.tools import file_change_text

    shown = []

    def interrupt(card):
        shown.append(waiting_changes.words_of(card["binding"]))
        return False

    monkeypatch.setattr("langgraph.types.interrupt", interrupt)
    video = _edit_id(studio.edit(inputs=["demo.mp4"], name="demo"))
    stills = _edit_id(studio.edit(action="frames", inputs=["demo.mp4"], count=2))
    one = _edit_id(studio.edit(action="frames", inputs=["demo.mp4"], count=1))
    names = [f"{Path(studio.edits.get(edit).output_name).stem}-{at:02d}.jpg" for edit, at in
             ((stills, 1), (stills, 2), (one, 1))]
    there = studio.workspace / "there"
    there.mkdir()
    (there / "demo.mp4").write_bytes(b"theirs")
    (there / names[0]).write_bytes(b"theirs")

    for edit, path in ((video, "new/demo.mp4"), (video, "there/demo.mp4"), (stills, "new"), (stills, "there"),
                       (one, "new")):
        studio.edit(action="save", edit_id=edit, path=path)

    new, replaced, pictures, some, picture = ("".join(words).splitlines() for words in shown)
    size, still = file_change_text.size(len(MP4)), file_change_text.size(len(_jpeg()))
    assert new == [f"Creates new/demo.mp4 ({size})", "It's a new video: what's in it isn't shown here."]
    assert replaced == [f"Changes there/demo.mp4 (6 bytes → {size})", new[1]]
    assert pictures == ["Creates 2 files", f"Creates new/{names[0]} ({still})", f"Creates new/{names[1]} ({still})",
                        "They're new pictures: what's in them isn't shown here."]
    assert some == ["Changes 1 file and creates 1", f"Changes there/{names[0]} (6 bytes → {still})",
                    f"Creates there/{names[1]} ({still})", pictures[-1]]
    assert picture == [f"Creates new/{names[2]} ({still})", "It's a new picture: what's in it isn't shown here."]
    assert not waiting_changes._WAITING and not (studio.workspace / "new").exists()


def test_a_file_there_that_cant_be_read_is_left_and_nothing_asks(studio, monkeypatch):
    from row_bot.tools import file_change_text

    edit_id = _edit_id(studio.edit(inputs=["demo.mp4"], name="demo"))
    (studio.workspace / "demo.mp4").write_bytes(b"theirs")

    def locked(_path):
        raise PermissionError("in use")

    monkeypatch.setattr(file_change_text, "mark", locked)

    assert studio.edit(action="save", edit_id=edit_id, path="demo.mp4") == (
        "demo.mp4 can't be read, so nothing was saved. Choose a new name.")
    assert studio.asked == [] and (studio.workspace / "demo.mp4").read_bytes() == b"theirs"


def test_a_yes_to_replacing_a_video_is_to_the_one_that_was_there(studio):
    edit_id = _edit_id(studio.edit(inputs=["demo.mp4"], name="demo"))
    target = studio.workspace / "demo.mp4"
    studio.answer = False

    for content in (b"theirs", b"theirs", b"changed meanwhile"):
        target.write_bytes(content)
        studio.edit(action="save", edit_id=edit_id, path="demo.mp4")

    first, same, changed = (card["binding"] for card in studio.asked)
    assert first == same != changed


def test_a_new_file_in_the_workspace_follows_the_approval_level(studio):
    video = _edit_id(studio.edit(inputs=["demo.mp4"], name="demo"))
    stills = _edit_id(studio.edit(action="frames", inputs=["demo.mp4"], count=3))
    studio.answer = False

    assert "didn't allow saving videos/demo.mp4" in studio.edit(action="save", edit_id=video, path="videos/demo.mp4")
    studio.edit(action="save", edit_id=stills, path="stills")
    assert studio.asked[-1]["question"] == "Save stills (3 pictures) in the workspace?"
    studio.mode = "block"
    assert studio.edit(action="save", edit_id=video, path="videos/demo.mp4").startswith("BLOCKED: ")
    assert not (studio.workspace / "videos" / "demo.mp4").exists() and not list(studio.workspace.glob("stills/*"))

    asked = len(studio.asked)
    for mode in ("auto", "full"):
        studio.mode = mode
        assert studio.edit(action="save", edit_id=video, path=f"videos/{mode}.mp4") == \
            f"Saved videos/{mode}.mp4 in the workspace."
    assert len(studio.asked) == asked


def test_frames_are_saved_as_stills_with_one_contact_sheet(studio):
    from row_bot.application.attachments import list_conversation_files

    result = studio.edit(action="frames", inputs=["demo.mp4"], count=3)

    assert ": saved 3 frames (at 0:01, 0:03, 0:05)" in result
    assert "files=['edit-" in result
    # R4: a contact sheet can't show UI text; the result names the full-size stills to read it from.
    assert "full-size still (frame-01.jpg to frame-03.jpg, or edit-" in result
    files = list_conversation_files(studio.chat)
    assert sorted(item["name"] for item in files if item["name"].startswith("frame")) == [
        "frame-01.jpg", "frame-02.jpg", "frame-03.jpg"]
    edit = studio.edits.get(_edit_id(result))
    view = studio.edits.view(edit)
    assert (view["kind"], view["frame_count"], view["mime_type"]) == ("frames", 3, "image/jpeg")
    # Stills and their sheet are working files the person doesn't see unless they're presented.
    assert "as working files (the person doesn't see them)" in result
    assert {item["role"] for item in files if item["name"].startswith(("frame", "generated-frame"))} == {"working"}


def test_a_second_edits_stills_are_named_as_saved_and_read_by_name_or_by_their_edit(studio):
    """S3 (18 Nov): a second frames edit's stills were saved as frame-08-2.jpg and so on, but its result still
    said "frame-01.jpg to frame-08.jpg"; the model asked for frame-08.jpg and read the first edit's frame."""
    from row_bot import media_sources

    first = _edit_id(studio.edit(action="frames", inputs=["demo.mp4"], count=3))
    result = studio.edit(action="frames", inputs=["demo.mp4"], count=3)
    second = _edit_id(result)
    theirs, mine = studio.edits.get(first), studio.edits.get(second)

    assert f"full-size still ({mine.frame_names[0]} to {mine.frame_names[-1]}, or {second}/" in result
    assert "frame-01.jpg to" not in result, "never the first edit's names"
    for name in (mine.frame_names[-1], f"{second}/frame-03.jpg", f"{second}/{mine.frame_names[-1]}", f"{second}/3"):
        [frame] = media_sources.resolve(name, studio.chat)
        assert frame.ref == mine.frame_refs[2], name
    [frame] = media_sources.resolve(f"{first}/frame-03.jpg", studio.chat)
    assert frame.ref == theirs.frame_refs[2]
    with pytest.raises(media_sources.SourceError, match="has 3 frames"):
        media_sources.resolve(f"{second}/frame-09.jpg", studio.chat)


def test_frames_nobody_can_look_at_are_not_offered_to_analyze_image(studio):
    studio.cannot_see = "Vision is disabled. Enable it in Settings › Models."

    result = studio.edit(action="frames", inputs=["demo.mp4"], count=3)

    assert ": saved 3 frames (at 0:01, 0:03, 0:05)" in result and "frame-01.jpg to frame-03.jpg" in result
    assert "analyze_image" not in result
    assert "Nobody has seen what they show" in result


def test_many_frames_are_picked_in_one_read_of_the_video(studio):
    """R5: 18 to 34 times opened the video once each and failed ("no details"); past a few, one read picks them."""
    from row_bot.application.attachments import list_conversation_files

    result = studio.edit(action="frames", inputs=["demo.mp4"], times=[0.25 * step for step in range(1, 21)])

    assert ": saved 20 frames" in result
    argv = studio.started[-1]["argv"]
    assert argv.count("-i") == 1, "the video is read once"
    names = sorted(item["name"] for item in list_conversation_files(studio.chat) if item["name"].startswith("frame-"))
    assert names[0] == "frame-01.jpg" and names[-1] == "frame-20.jpg" and len(names) == 20


def test_a_failed_edit_says_what_ffmpeg_said(studio):
    studio.fail = "Error opening output file output.mp4: Permission denied"

    result = studio.edit(inputs=["demo.mp4"])

    assert result.endswith("failed. ffmpeg couldn't make it: [out#0] Error opening output file output.mp4: "
                           "Permission denied")
    edit = studio.edits.get(_edit_id(result))
    assert (edit.status, edit.problem) == ("failed", "edit_failed")


def test_a_result_too_large_for_the_chat_says_how_to_make_it_smaller(studio, monkeypatch):
    monkeypatch.setattr("row_bot.application.attachments.MAX_ATTACHMENT_BYTES", 100)

    result = studio.edit(inputs=["clips/intro.mp4"])

    assert "more than a chat can hold" in result
    assert studio.edits.get(_edit_id(result)).problem == "too_large"


def test_without_ffmpeg_the_edit_asks_to_download_it_first_and_shows_the_download(studio, monkeypatch):
    from row_bot import ffmpeg_runtime
    from row_bot.application.conversation_traces import specialize_tool_result
    from row_bot.tools import video_editing_tool as video_tool

    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: None)
    wheel = ffmpeg_runtime.WHEELS["windows-x86_64"]
    monkeypatch.setattr(ffmpeg_runtime, "current_wheel", lambda *_a, **_k: wheel)
    monkeypatch.setattr(video_tool, "INLINE_SECONDS", 0.05)
    release = threading.Event()
    # The download so far (the fake below reports nothing new until it is released).
    monkeypatch.setattr(ffmpeg_runtime, "_STATE", ffmpeg_runtime.DownloadState(
        status="downloading", received=12 * 1024 * 1024, total=wheel.size))

    def install(*, check):
        while not release.wait(0.01):
            check()
        return studio.ffmpeg

    monkeypatch.setattr(ffmpeg_runtime, "install", install)

    result = studio.edit(inputs=["demo.mp4"], steps=[{"op": "trim", "end": 3}])

    [asked] = studio.asked
    assert asked["question"] == "To edit videos, Row-Bot needs a one-time 30 MB video tool download."
    assert result.startswith("Approval: asked; approved by you\nVideo edit edit-")
    assert "getting ffmpeg, 12 MB of 30 MB" in result
    edit = studio.edits.get(_edit_id(result))
    view = studio.edits.view(edit)
    assert (view["status"], view["download_received"], view["download_total"]) == (
        "getting_ffmpeg", 12 * 1024 * 1024, wheel.size)
    trace = specialize_tool_result({"name": "edit_video", "content": result})
    assert (trace.kind, trace.edit_id) == ("video_edit", edit.edit_id)

    release.set()
    assert studio.edits.wait(edit, 5) and edit.status == "saved"


def test_a_denied_download_starts_nothing(studio, monkeypatch):
    from row_bot import ffmpeg_runtime

    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: None)
    monkeypatch.setattr(ffmpeg_runtime, "current_wheel", lambda *_a, **_k: ffmpeg_runtime.WHEELS["linux-x86_64"])
    studio.answer = False

    result = studio.edit(inputs=["demo.mp4"])

    assert result == ("Approval: asked; denied by you — did not run\n"
                      "The person didn't allow downloading ffmpeg; nothing was downloaded or edited.")
    assert studio.edits.list_edits() == []


def test_edits_stop_with_their_conversation_and_a_crash_s_leftover_is_marked(studio, monkeypatch):
    from row_bot.tools import video_editing_tool as video_tool

    monkeypatch.setattr(video_tool, "INLINE_SECONDS", 0.05)
    studio.hold = True
    edit = studio.edits.get(_edit_id(studio.edit(inputs=["demo.mp4"])))

    assert studio.edits.stop_conversation(studio.chat) == 1
    assert (edit.status, edit.stopped_by) == ("stopped", "conversation")

    edit.status, edit.stopped_by = "editing", ""  # As if Row-Bot closed while it ran.
    studio.edits._save(edit)
    assert studio.edits.sweep_leftovers() == 1
    swept = studio.edits.get(edit.edit_id)
    assert (swept.status, swept.problem, swept.detail) == (
        "failed", "not_saved", "Row-Bot closed before the edit finished.")
    assert studio.edits.delete_conversation(studio.chat) == 1
    assert studio.edits.get(edit.edit_id) is None


def test_the_tool_waits_for_and_stops_an_edit_by_its_id(studio, monkeypatch):
    from row_bot.tools import video_editing_tool as video_tool

    monkeypatch.setattr(video_tool, "INLINE_SECONDS", 0.05)
    monkeypatch.setattr(video_tool, "STATUS_WAIT_SECONDS", 0.05)
    studio.hold = True
    edit_id = _edit_id(studio.edit(inputs=["demo.mp4"]))

    assert "carries on in the background" in studio.edit(action="status", edit_id=edit_id)
    assert studio.edit(action="stop", edit_id=edit_id).endswith("stopped by you; nothing was saved.")


def test_a_result_name_keeps_its_apostrophe_and_drops_what_files_cant_hold():
    """U28: "Mountain's" stays "Mountain's", never "Mountain-s"; a curly apostrophe becomes a plain one."""
    from row_bot.tools.video_editing_tool import output_name

    assert output_name("Find a Mountain's Height on Wikipedia v3", default="video") == (
        "Find a Mountain's Height on Wikipedia v3.mp4")
    assert output_name("Ana’s demo: take 2?", default="video") == "Ana's demo- take 2.mp4"
    assert output_name("'quoted'", default="video") == "quoted.mp4"


def test_a_cut_with_nothing_to_hear_says_it_has_no_sound(studio, monkeypatch):
    """A demo cut only from screen recordings (which have no sound) went out to X silent twice, with nothing in
    the result to say so (3 Nov). The result now says it, and the edit remembers it."""
    from row_bot import sound

    heard = {"value": False}
    monkeypatch.setattr(sound, "has_sound", lambda _path: heard["value"])

    silent = studio.edit(inputs=["demo.mp4"], steps=[{"op": "speed", "start": 1, "end": 3, "factor": 4}],
                         name="demo cut")
    assert "It has no sound: whoever watches it hears nothing." in silent
    edit = studio.edits.get(_edit_id(silent))
    assert edit.silent and studio.edits._load(studio.edits._record_path(edit)).silent, "kept with the edit"

    heard["value"] = True
    assert "no sound" not in studio.edit(inputs=["demo.mp4"], name="narrated")


# ── Real footage (C4) ───────────────────────────────────────────────────────

SPEECH = ((0.8, 1.0, "So,"), (1.1, 1.4, "um,"), (1.5, 1.9, "today"), (1.9, 2.1, "we"), (2.1, 2.4, "open"),
          (2.4, 2.5, "the"), (2.5, 2.9, "box."), (4.0, 4.3, "And"), (4.3, 4.6, "here"), (4.6, 4.8, "it"),
          (4.8, 5.2, "is."))


@pytest.fixture
def hearing(studio, monkeypatch):
    """The local speech model is here and hears SPEECH in any clip; each time it's asked is counted."""
    from row_bot import sound, voice

    asked: list[str] = []

    def transcribe(path, start=0.0, end=None):
        asked.append(Path(path).name)
        return [sound.Segment(0.8, 5.2, "So, um, today we open the box. And here it is.", SPEECH)], "en"

    monkeypatch.setattr(sound, "transcribe", transcribe)
    monkeypatch.setattr(voice, "get_voice_service", lambda: SimpleNamespace(
        whisper_size="small", whisper_model_available=lambda: True))
    return asked


def test_a_talking_clip_is_tidied_and_given_b_roll_at_its_words_in_one_edit_heard_once(studio, hearing):
    """C4: a tidy cuts the um and every pause down to a breath, in one pass; b-roll shows where "open the box" is
    said once the pauses are gone; what's said is heard once and kept, so the next edit of that clip hears nothing."""
    from row_bot.application.attachments import register_attachment

    register_attachment(studio.chat, "box.jpg", _jpeg())

    result = studio.edit(inputs=["demo.mp4"], name="tidy", steps=[
        {"op": "tidy"}, {"op": "cover", "source": "box.jpg", "text": "open the box"}])

    assert "Cut the pauses and fillers and added b-roll." in result, result
    [run] = studio.started
    assert "select='gte(t,0.7)*lt(t,1.1)+gte(t,1.4)*lt(t,3.05)+gte(t,3.9)*lt(t,5.35)'" in run["graph"]
    assert "enable='between(t,1.1,2.6)'" in run["graph"], "over its words, shown 1.5 s"
    looped = run["argv"].index("-loop")
    assert run["argv"][looped - 2:looped] == ["-f", "image2"] and "file:cover-1.png" in run["argv"]

    again = studio.edit(inputs=["demo.mp4"], steps=[{"op": "cut", "text": "and here it is"}])
    assert "Cut a part out." in again and hearing == ["input-1.mp4"], "heard once, then kept"
    assert "select='gte(t,0)*lt(t,4)+gte(t,5.2)*lt(t,6)'" in studio.started[-1]["graph"]


def test_words_that_are_not_said_fail_the_edit_with_how_to_find_them(studio, hearing):
    failed = studio.edit(inputs=["demo.mp4"], steps=[{"op": "trim", "text": "a dragon appears"}])

    assert "failed. Step 1 (trim): “a dragon appears” isn't heard there." in failed
    assert "edit_video action moments lists them" in failed and studio.started == []


def test_a_clips_moments_are_its_shots_and_stretches_of_speech_with_a_frame_of_each(studio, hearing, monkeypatch):
    """C4's best moments: one small read finds the shots, the words are heard once, and a frame from the middle of
    each moment is saved as working stills on one labelled sheet, for the agent to find what's shown."""
    from row_bot.application.attachments import list_conversation_files
    from row_bot.developer import runtime

    launch = runtime.launch_tracked_process

    def shots(root, argv, command, **options):  # ffmpeg's scene score finds a new shot at 3.5 s.
        if any("metadata=mode=print" in arg for arg in argv):
            (Path(root) / "cuts.txt").write_text("frame:0    pts:105     pts_time:3.5\nlavfi.scene_score=0.9\n")
        return launch(root, argv, command, **options)

    monkeypatch.setattr(runtime, "launch_tracked_process", shots)

    result = studio.edit(action="moments", inputs=["demo.mp4"])

    assert "found 2 moments in demo.mp4, each a shot or a stretch of what's said:" in result, result
    assert "\n1. 0:00–0:03.5 “So, um, today we open the box.”\n2. 0:03.5–0:06 “And here it is.”\n" in result, \
        "the shot just after the pause ends the first"
    assert "analyze_image, files=['edit-" in result and "a video scene's start and end, or edit_video trim" in result
    names = [run["argv"][-1] for run in studio.started]
    assert names == ["-", "file:frame-%02d.jpg"], "the shots in one read, then the frames in one more"
    edit = studio.edits.get(_edit_id(result))
    assert edit.kind == "frames" and len(edit.frame_refs) == 2 and edit.moments[1][2] == "And here it is."
    assert studio.edits._load(studio.edits._record_path(edit)).moments == edit.moments, "kept with the edit"
    files = list_conversation_files(studio.chat)
    assert {item["role"] for item in files if item["name"].startswith(("demo-moments", "generated-demo"))} == {
        "working"}


def test_hearing_whats_said_asks_for_the_speech_model_first_and_a_no_starts_nothing(studio, monkeypatch):
    from row_bot import voice
    from row_bot.tools import approval_gate

    monkeypatch.setattr(voice, "get_voice_service", lambda: SimpleNamespace(
        whisper_size="small", whisper_model_available=lambda: False))
    cards: list[dict] = []
    monkeypatch.setattr(approval_gate, "approval_check", lambda payload, **_: cards.append(payload) or (
        "The person didn't allow downloading the speech model; nothing was downloaded.", ""))

    for asked in ({"inputs": ["demo.mp4"], "steps": [{"op": "tidy"}]}, {"action": "moments", "inputs": ["demo.mp4"]}):
        assert studio.edit(**asked).startswith("The person didn't allow downloading the speech model")
    assert [card["tool"] for card in cards] == ["edit_video", "edit_video"] and studio.edits.list_edits() == []
    assert studio.edit(inputs=["demo.mp4"], steps=[{"op": "cut", "start": 1, "end": 2}]).startswith(
        "Video edit edit-"), "a cut by its times hears nothing, so nothing asks"