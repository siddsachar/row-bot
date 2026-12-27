"""Changing part of a file, and a whole-file write that can't quietly cut one (GitHub #1495).

A model asked to change four lines of a 2,003-line file wrote the file again with its first 25 lines, and the tool
answered "Saved". The file tools now replace exact text in place, and a write that would drop most of a long file
stops and leaves it alone.
"""
from __future__ import annotations

import codecs
import os
import threading
from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def files(tmp_path, monkeypatch):
    """The file tools on a workspace, under an approval level whose cards are recorded and answered."""
    from row_bot.tools import approval_gate
    from row_bot.tools.filesystem_tool import FileSystemTool

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    level = SimpleNamespace(value="approve", answer=True, asked=[])
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: level.value)
    monkeypatch.setattr(approval_gate, "_interrupt", lambda payload: level.asked.append(payload) or level.answer)
    filesystem = FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(workspace))
    selected = ["read_file", "write_file"]
    monkeypatch.setattr(filesystem, "_get_selected_operations", lambda: selected)

    def call(name: str, **arguments) -> str:
        tools = {tool.name: tool for tool in filesystem.as_langchain_tools()}
        return str(tools[name].invoke(arguments))

    return SimpleNamespace(
        workspace=workspace, level=level, selected=selected, elsewhere=tmp_path / "elsewhere",
        names=lambda: {tool.name for tool in filesystem.as_langchain_tools()},
        edit=lambda path, *edits: call("workspace_edit_file", file_path=str(path), edits=[
            {"old_text": edit[0], "new_text": edit[1], **({"replace_all": True} if edit[2:] else {})} for edit in edits]),
        write=lambda path, text, **extra: call("workspace_write_file", file_path=str(path), text=text, **extra),
        read=lambda path: call("workspace_read_file", file_path=str(path)),
    )


def _policy(newline: str = "\n") -> bytes:
    lines = ["# Policies", "META|schema=v1"]
    lines += [f"POLICY-{n:04d}|{'pending|owner=unset' if n in (1, 7, 15, 22) else 'active|owner=sre'}"
              for n in range(1, 2001)]
    return (newline.join([*lines, "FOOTER|keep"]) + newline).encode()


# ── Editing in place ─────────────────────────────────────────────────────────


def test_the_lines_asked_for_change_and_every_other_byte_stays(files):
    target = files.workspace / "policy.md"
    target.write_bytes(_policy())

    result = files.edit(
        "policy.md",
        *[(f"POLICY-{n:04d}|pending|owner=unset", f"POLICY-{n:04d}|active|owner=platform") for n in (1, 7, 15, 22)],
        ("FOOTER|keep\n", "FOOTER|keep\nPOLICY-META|synced\n"),
    )

    assert target.read_bytes() == _policy().replace(b"pending|owner=unset", b"active|owner=platform") + b"POLICY-META|synced\n"
    assert result.startswith("Edited policy.md in the workspace (")
    assert result.endswith("Lines changed: 3, 9, 17, 24, 2003-2004. It had 2,003 lines and now has 2,004.")
    # Under Ask, editing a file there asks first, even in the workspace (#1822).
    assert [card["question"] for card in files.level.asked] == ["Edit policy.md in the workspace?"]
    assert [path.name for path in files.workspace.iterdir()] == ["policy.md"]  # no temporary file left


@pytest.mark.parametrize("original", [
    pytest.param(b"one\r\ntwo\r\nthree\r\n", id="crlf"),
    pytest.param(b"one\ntwo\nthree", id="no-final-newline"),
    pytest.param(codecs.BOM_UTF8 + "one\r\ntwo\r\nthrée\r\n".encode(), id="utf8-bom"),
    pytest.param(codecs.BOM_UTF16_LE + "one\r\ntwo\r\nthrée\r\n".encode("utf-16-le"), id="utf16"),
    pytest.param(b"one\r\ntwo\r\nthr\xe9e\r\n", id="windows-1252"),
    pytest.param(b"one\r\ntwo\nthree\r\n", id="mixed-endings"),
])
def test_encoding_byte_order_mark_and_line_endings_stay(files, original):
    target = files.workspace / "notes.txt"
    target.write_bytes(original)
    wide = b"\x00" if original.startswith(codecs.BOM_UTF16_LE) else b""

    result = files.edit("notes.txt", ("one\ntwo", "one\n2"))

    assert "Lines changed: 1-2. It still has 3 lines." in result
    assert target.read_bytes() == original.replace(wide.join([b"t", b"w", b"o"]) + wide, b"2" + wide)


def test_an_added_line_takes_the_files_own_line_ending(files):
    target = files.workspace / "notes.txt"
    target.write_bytes(b"one\r\ntwo\r\n")

    files.edit("notes.txt", ("two", "two\nthree"))

    assert target.read_bytes() == b"one\r\ntwo\r\nthree\r\n"


def test_text_that_isnt_there_or_is_there_twice_changes_nothing_and_says_which(files):
    target = files.workspace / "list.txt"
    target.write_bytes(b"a = 1\nb = 2\na = 1\n")

    result = files.edit("list.txt", ("b = 2", "b = 3"), ("c = 9", "c = 8"), ("a = 1", "a = 5"))

    assert target.read_bytes() == b"a = 1\nb = 2\na = 1\n"
    assert result.startswith("Error: nothing was changed in list.txt.")
    assert "Edit 2: its old_text isn't in the file." in result
    assert "Edit 3: its old_text is in the file 2 times (lines 1, 3)." in result
    assert "Edit 1" not in result


def test_replace_all_changes_every_match(files):
    target = files.workspace / "list.txt"
    target.write_bytes(b"a = 1\nb = 2\na = 1\n")

    result = files.edit("list.txt", ("a = 1", "a = 5", True))

    assert target.read_bytes() == b"a = 5\nb = 2\na = 5\n"
    assert "Lines changed: 1, 3." in result


def test_a_match_that_overlaps_itself_is_not_unique(files):
    target = files.workspace / "x.txt"
    target.write_bytes(b"aaa")

    assert "2 times" in files.edit("x.txt", ("aa", "b"))
    assert target.read_bytes() == b"aaa"


def test_edits_read_the_file_as_it_was_and_may_not_overlap(files):
    target = files.workspace / "swap.txt"
    target.write_bytes(b"left right\n")

    files.edit("swap.txt", ("left", "right"), ("right", "left"))
    assert target.read_bytes() == b"right left\n"

    refused = files.edit("swap.txt", ("right left", "x"), ("left", "y"))
    assert "Edits 1 and 2 change the same text" in refused
    assert target.read_bytes() == b"right left\n"


@pytest.mark.parametrize(("content", "edit", "says"), [
    (b"one\n", ("", "two"), "old_text is empty"),
    (b"one\n", ("one", "one"), "are the same"),
    (b"PK\x03\x04\x00\x00one", ("one", "two"), "isn't a text file"),
    (b"caf\xe9 one\n", ("one", "th\u00e9"), "isn't saved as UTF-8"),
])
def test_an_edit_that_cant_be_made_safely_leaves_the_file(files, content, edit, says):
    target = files.workspace / "file.bin"
    target.write_bytes(content)

    result = files.edit("file.bin", edit)

    assert result.startswith("Error: nothing was changed") and says in result
    assert target.read_bytes() == content


def test_editing_a_file_that_isnt_there_makes_nothing(files):
    result = files.edit("new-folder/missing.txt", ("a", "b"))

    assert result.startswith("Error: file not found: new-folder/missing.txt")
    assert list(files.workspace.iterdir()) == []


def test_a_save_that_fails_leaves_the_file_whole(files, monkeypatch):
    target = files.workspace / "notes.txt"
    target.write_bytes(b"one\n")

    def fail(*_args):
        raise OSError("the disk is full")

    monkeypatch.setattr(os, "replace", fail)
    result = files.edit("notes.txt", ("one", "two"))

    assert result.startswith("Error: nothing was changed") and "the disk is full" in result
    assert target.read_bytes() == b"one\n"
    assert [path.name for path in files.workspace.iterdir()] == ["notes.txt"]


def test_parallel_edits_of_one_file_all_land(files):
    target = files.workspace / "many.txt"
    target.write_text("".join(f"item-{n:02d}\n" for n in range(12)), encoding="utf-8", newline="")
    threads = [threading.Thread(target=files.edit, args=("many.txt", (f"item-{n:02d}", f"done-{n:02d}")))
               for n in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert target.read_bytes() == "".join(f"done-{n:02d}\n" for n in range(12)).encode()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_a_scripts_mode_stays(files):
    target = files.workspace / "run.sh"
    target.write_bytes(b"echo one\n")
    target.chmod(0o755)

    files.edit("run.sh", ("one", "two"))

    assert target.stat().st_mode & 0o777 == 0o755


# ── Who may edit, and where ──────────────────────────────────────────────────


def test_editing_comes_with_the_write_permission(files):
    assert {"workspace_write_file", "workspace_edit_file"} <= files.names()
    files.selected.remove("write_file")
    assert not {"workspace_write_file", "workspace_edit_file"} & files.names()


def test_an_edit_outside_the_workspace_asks_first(files):
    files.elsewhere.mkdir()
    target = files.elsewhere / "notes.txt"
    target.write_bytes(b"one\n")

    files.level.answer = False
    refused = files.edit(target, ("one", "two"))
    assert target.read_bytes() == b"one\n" and "Cancelled" in refused
    assert [(card["tool"], card["label"]) for card in files.level.asked] == [
        ("workspace_edit_file", "Change files outside the workspace?")]

    files.level.answer = True
    assert "outside the workspace" in files.edit(target, ("one", "two"))
    assert target.read_bytes() == b"two\n"

    files.level.value = "block"
    assert files.edit(target, ("two", "three")).startswith("BLOCKED")
    assert target.read_bytes() == b"two\n"


def test_row_bots_private_data_is_never_edited(files, monkeypatch):
    from row_bot import data_paths

    data = files.elsewhere / "data"
    data.mkdir(parents=True)
    (data / "settings.json").write_bytes(b"one\n")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    assert data_paths.is_private_data_path(data / "settings.json")
    files.level.value = "full"

    result = files.edit(data / "settings.json", ("one", "two"))

    assert "private data folder" in result
    assert (data / "settings.json").read_bytes() == b"one\n"


def test_an_edit_that_climbs_out_of_the_workspace_is_refused(files):
    outside = files.workspace.parent / "notes.txt"
    outside.write_bytes(b"one\n")

    assert files.edit("../notes.txt", ("one", "two")).startswith("Error")
    assert outside.read_bytes() == b"one\n"


# ── Writing a whole file ─────────────────────────────────────────────────────


def test_a_write_that_would_cut_a_long_file_stops_until_told_its_meant(files):
    target = files.workspace / "policy.md"
    target.write_bytes(_policy())
    head = "\n".join(_policy().decode().splitlines()[:25]) + "\n"

    stopped = files.write("policy.md", head)

    assert target.read_bytes() == _policy()
    assert stopped.startswith("Error: nothing was written")
    assert "2,003 lines" in stopped and "25" in stopped
    assert "workspace_edit_file" in stopped and "allow_shorter" in stopped

    allowed = files.write("policy.md", head, allow_shorter=True)
    assert target.read_bytes() == head.encode()
    assert allowed.endswith("It had 2,003 lines and now has 25.")


@pytest.mark.parametrize(("before", "after"), [
    pytest.param("line\n" * 49, "line\n", id="a-short-file"),
    pytest.param("line\n" * 300, "other\n" * 210, id="a-tighter-rewrite"),
    pytest.param("word " * 1_200, "word " * 150, id="a-letter-made-short"),
    pytest.param("line\n" * 300, "other\n" * 400, id="a-longer-rewrite"),
])
def test_short_files_and_real_rewrites_are_saved_at_once(files, before, after):
    (files.workspace / "draft.md").write_text(before, encoding="utf-8", newline="")

    result = files.write("draft.md", after)

    assert (files.workspace / "draft.md").read_bytes() == after.encode()
    assert "draft.md in the workspace" in result

@pytest.mark.parametrize(("before", "after", "refused"), [
    pytest.param("line\n" * 300, "line\n" * 200, False, id="exactly-two-thirds-lines"),
    pytest.param("line\n" * 300, "line\n" * 199, True, id="below-two-thirds-lines"),
    pytest.param("x" * 12_000, "y" * 4_000, True, id="exactly-8000-characters-lost"),
    pytest.param("x" * 12_000, "y" * 4_001, False, id="7999-characters-lost"),
])
def test_write_safety_threshold_boundaries(files, before, after, refused):
    target = files.workspace / "boundary.txt"
    target.write_text(before, encoding="utf-8", newline="")
    original = target.read_bytes()

    result = files.write("boundary.txt", after)

    if refused:
        assert result.startswith("Error: nothing was written")
        assert target.read_bytes() == original
    else:
        assert target.read_bytes() == after.encode()
        assert "boundary.txt in the workspace" in result


def test_a_long_file_of_few_lines_is_protected_by_its_size(files):
    target = files.workspace / "data.json"
    target.write_text("[" + "1234567890, " * 2_000 + "1]", encoding="utf-8")
    before = target.read_bytes()

    assert files.write("data.json", "[1]").startswith("Error: nothing was written")
    assert target.read_bytes() == before


def test_a_write_keeps_an_existing_files_line_endings_and_a_new_one_is_as_given(files):
    for name, old in (("unix.txt", b"a\nb\n"), ("windows.txt", b"a\r\nb\r\n"), ("bom.txt", codecs.BOM_UTF8 + b"a\r\n")):
        (files.workspace / name).write_bytes(old)
    for name in ("unix.txt", "windows.txt", "bom.txt", "new.txt", "new.bat"):
        files.write(name, "c\nd\n")
    files.write("windows.txt", "e\n", append=True)
    files.write("bom.txt", "e\n", append=True)

    saved = {path.name: path.read_bytes() for path in files.workspace.iterdir()}
    assert saved == {
        "unix.txt": b"c\nd\n", "windows.txt": b"c\r\nd\r\ne\r\n", "bom.txt": codecs.BOM_UTF8 + b"c\r\nd\r\ne\r\n",
        "new.txt": b"c\nd\n", "new.bat": b"c\r\nd\r\n",
    }


def test_what_a_read_shows_can_be_edited(files):
    target = files.workspace / "notes.txt"
    target.write_bytes(codecs.BOM_UTF16_LE + "one\r\ntwo\r\n".encode("utf-16-le"))

    shown = files.read("notes.txt")
    assert shown == "one\ntwo\n"
    files.edit("notes.txt", (shown, "three\n"))

    assert target.read_bytes() == codecs.BOM_UTF16_LE + "three\r\n".encode("utf-16-le")
