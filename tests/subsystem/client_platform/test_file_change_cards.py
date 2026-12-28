"""A card for a file shows what it would change, and only while it waits.

Each case is a real turn of the platform with a scripted model and the real file tools: the card is read as the app
reads it, answered as the app answers it, and the file is read back. The text is in the card's view and nowhere else.
These are approval-gate tests: they stay in the pull request lane.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform, submit  # noqa: F401
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says
from tests.helpers.stored_text import files_holding

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

SECRET = "zebra-kumquat-7714"  # In the person's file only: no tool call ever holds it.
NOTES = f"Milk\nEggs\n{SECRET}\nBread\n"


@pytest.fixture
def ask(platform, tmp_path, monkeypatch):  # noqa: F811
    """Start a turn that calls the file tools, and answer its cards."""
    from row_bot import agent, waiting_changes
    from row_bot.tools import filesystem_tool

    waiting_changes._WAITING.clear()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "notes.txt").write_bytes(NOTES.encode())
    monkeypatch.setattr("row_bot.application.client_platform._denied_reply", lambda *_args: "")
    monkeypatch.setattr(filesystem_tool, "_render_pdf", lambda content, out: (out.write_bytes(b"%PDF new"), "Saved")[1])
    files = filesystem_tool.FileSystemTool()
    monkeypatch.setattr(files, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(files, "_get_selected_operations", lambda: list(filesystem_tool.ALL_OPERATIONS))
    model = ScriptedModel(responses=[], seen=[])

    def cards() -> list[str]:
        from row_bot.tasks import _get_conn

        for handle in platform.registry.active("conversation-a"):
            assert handle.producer_done.wait(20)
        with _get_conn() as conn:
            return [str(row[0]) for row in conn.execute("SELECT id FROM approval_requests WHERE status = 'pending' "
                                                        "AND source_thread_id = 'conversation-a'")]

    def start(*calls: tuple[str, dict]) -> str:
        model.responses = [asks(*(call(name, f"c{number}", **args) for number, (name, args) in enumerate(calls))),
                           says("Done."), says("Done.")]
        AgentTurns(monkeypatch, model, files.as_langchain_tools(), thread_id="conversation-a")
        submit(platform, SimpleNamespace(stream=agent.stream_agent, resume=agent.resume_stream_agent))
        [card] = cards()
        return card

    def answer(card: str, decision: str) -> list[str]:
        platform._resolve_approval(card, {"decision": decision})
        return cards()

    return SimpleNamespace(start=start, answer=answer, workspace=workspace, notes=workspace / "notes.txt",
                           view=lambda card: platform.get_approval(card, whole=True),
                           card=platform.get_approval, model=model, data=Path(tmp_path))


def _told(ask) -> str:
    return " ".join(str(message.content) for message in ask.model.seen[-1] if message.type == "tool")


EDIT = ("workspace_edit_file", {"file_path": "notes.txt", "edits": [{"old_text": "Eggs", "new_text": "Six eggs"}]})
REPLACE = ("workspace_write_file", {"file_path": "notes.txt", "text": "Milk\nTea\n"})
ADD = ("workspace_write_file", {"file_path": "notes.txt", "text": "Jam\n", "append": True})
NEW = ("workspace_write_file", {"file_path": "plan.txt", "text": "First\nSecond\n"})


@pytest.mark.parametrize(("asked", "question", "first", "rows", "after"), [
    (EDIT, "Edit notes.txt in the workspace?", "Changes notes.txt (+1 −1)", ["-Eggs", "+Six eggs"],
     NOTES.replace("Eggs", "Six eggs")),
    (REPLACE, "Replace notes.txt in the workspace?", "Changes notes.txt (+1 −3)",
     ["-Eggs", f"-{SECRET}", "-Bread", "+Tea"], "Milk\nTea\n"),
    (ADD, "Add to notes.txt in the workspace?", "Changes notes.txt (+1)", ["+Jam"], NOTES + "Jam\n"),
    (NEW, "Save plan.txt in the workspace?", "Creates plan.txt (+2)", ["+First", "+Second"], "First\nSecond\n"),
], ids=["edit", "replace", "add", "new"])
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_the_card_shows_the_change_and_the_answer_is_for_that(ask, asked, question, first, rows, after, decision):
    target = ask.workspace / asked[1]["file_path"]
    before = target.read_bytes() if target.exists() else None

    card = ask.start(asked)
    view = ask.view(card)

    assert view["question"] == question
    [change] = view["changes"]
    lines = change.split("\n")
    assert lines[0] == first
    assert [line for line in lines[1:] if line[0] in "+-"] == rows
    assert "\n" not in view["reason"] and not any(row[1:] in view["reason"] for row in rows)
    assert (target.read_bytes() if target.exists() else None) == before, "nothing is written while it waits"

    assert ask.answer(card, decision) == []
    if decision == "approve":
        assert target.read_text(encoding="utf-8") == after
    else:
        assert (target.read_bytes() if target.exists() else None) == before


def test_the_files_text_is_stored_nowhere(ask, platform, caplog):  # noqa: F811
    from row_bot import waiting_changes

    caplog.set_level("DEBUG")
    card = ask.start(REPLACE)
    assert SECRET in ask.view(card)["changes"][0]

    def kept() -> list[str]:
        return [name for name in files_holding(SECRET.encode(), ask.data) if name != "notes.txt"]

    assert kept() == []
    assert SECRET not in json.dumps(platform.snapshot("conversation-a"), default=str)
    ask.answer(card, "reject")
    assert kept() == [] and SECRET not in caplog.text and SECRET not in _told(ask)
    assert not waiting_changes._WAITING, "nor in memory once it's answered"


def test_a_deleted_chat_takes_its_waiting_text_along():
    from row_bot import waiting_changes

    waiting_changes.keep("one:c1", "binding-1", ["Changes a.txt"], conversation="one")
    waiting_changes.keep("two:c1", "binding-2", ["Changes b.txt"], conversation="two")
    waiting_changes.end_chat("one")

    assert waiting_changes.words_of("binding-1") is None and waiting_changes.words_of("binding-2")
    waiting_changes.end_chat("two")


def test_a_file_that_changed_since_is_asked_again_with_what_would_change_now(ask):
    card = ask.start(REPLACE)
    ask.notes.write_text("Milk\nA line I just typed\n", encoding="utf-8")

    [again] = ask.answer(card, "approve")

    assert ask.notes.read_text(encoding="utf-8") == "Milk\nA line I just typed\n"
    view = ask.view(again)
    assert view["changed"] is True
    assert "-A line I just typed" in view["changes"][0] and SECRET not in view["changes"][0]
    assert ask.answer(again, "approve") == []
    assert ask.notes.read_text(encoding="utf-8") == "Milk\nTea\n"


def test_an_edit_keeps_what_was_typed_elsewhere_meanwhile(ask):
    card = ask.start(EDIT)
    ask.notes.write_text(NOTES + "Typed below\n", encoding="utf-8")
    assert ask.answer(card, "approve") == []
    assert ask.notes.read_text(encoding="utf-8") == NOTES.replace("Eggs", "Six eggs") + "Typed below\n"


def test_an_edit_whose_own_line_changed_is_asked_again(ask):
    card = ask.start(EDIT)
    ask.notes.write_text(NOTES.replace("Eggs", "Eggs, brown"), encoding="utf-8")
    [again] = ask.answer(card, "approve")
    assert "-Eggs, brown\n+Six eggs, brown" in ask.view(again)["changes"][0]
    assert ask.answer(again, "reject") == [] and "Eggs, brown" in ask.notes.read_text(encoding="utf-8")


def test_one_card_for_several_files_shows_each_change_and_two_edits_of_one_file_need_one_yes(ask):
    other = ("workspace_edit_file", {"file_path": "notes.txt", "edits": [{"old_text": "Bread", "new_text": "Rye"}]})

    card = ask.start(EDIT, other, NEW)
    changes = ask.view(card)["changes"]

    assert len(changes) == 3 and "+Six eggs" in changes[0] and "+Rye" in changes[1] and "+First" in changes[2]
    assert ask.answer(card, "approve") == []
    assert ask.notes.read_text(encoding="utf-8") == f"Milk\nSix eggs\n{SECRET}\nRye\n"
    assert (ask.workspace / "plan.txt").exists()


def test_a_write_right_after_the_yes_is_not_lost(ask, monkeypatch):
    """The file changes between the gate's last look and the write itself: nothing is written over."""
    from row_bot.tools import filesystem_tool

    card = ask.start(REPLACE)
    decided = filesystem_tool._decided_on_its_card

    def typed_now() -> bool:
        ask.notes.write_text("Typed at the last moment\n", encoding="utf-8")
        return decided()

    monkeypatch.setattr(filesystem_tool, "_decided_on_its_card", typed_now)
    assert ask.answer(card, "approve") == []

    assert ask.notes.read_text(encoding="utf-8") == "Typed at the last moment\n"
    assert "nothing was written: notes.txt changed while this was being approved" in _told(ask)


def test_a_new_file_elsewhere_never_replaces_one_made_meanwhile(ask, tmp_path, monkeypatch):
    from row_bot.tools import filesystem_tool

    target = tmp_path / "elsewhere.txt"
    card = ask.start(("workspace_write_file", {"file_path": str(target), "text": "new\n"}))
    decided = filesystem_tool._decided_on_its_card
    monkeypatch.setattr(filesystem_tool, "_decided_on_its_card",
                        lambda: bool(target.write_text("theirs\n", encoding="utf-8")) and decided())

    assert ask.answer(card, "approve") == []

    assert target.read_text(encoding="utf-8") == "theirs\n" and "appeared while saving" in _told(ask)


def test_after_a_restart_the_card_says_so_and_a_yes_writes_nothing(ask):
    from row_bot import waiting_changes
    from row_bot.application.approval_projection import CHANGE_GONE

    card = ask.start(REPLACE)
    waiting_changes._WAITING.clear()  # What a restart leaves of it.
    assert ask.view(card)["changes"] == [CHANGE_GONE]

    ask.answer(card, "approve")

    assert ask.notes.read_text(encoding="utf-8") == NOTES
    assert "Row-Bot restarted while the person was being asked" in _told(ask)


def test_a_card_says_there_is_more_and_only_its_review_has_the_change(ask):
    card = ask.start(("workspace_write_file", {"file_path": "long.txt",
                                               "text": "".join(f"line {n}\n" for n in range(1, 501))}))

    shown, review = ask.card(card), ask.view(card)

    assert shown["cut"] and "changes" not in shown
    assert "cut" not in review and review["changes"][0].endswith("\n+line 500")


def test_what_has_no_text_to_show_says_so_with_its_size(ask):
    (ask.workspace / "photo.png").write_bytes(b"\x89PNG\0" * 300)
    (ask.workspace / "report.pdf").write_bytes(b"%PDF old!")
    big = "x" * 1_200_000

    card = ask.start(("workspace_copy_file", {"source_path": "photo.png", "destination_path": "notes.txt"}),
                     ("export_to_pdf", {"content": "# Hi", "filename": "report"}),
                     ("workspace_write_file", {"file_path": "big.txt", "text": big}),
                     ("workspace_write_file", {"file_path": "photo.png", "text": "Now words\n"}))
    copy, pdf, huge, picture = ask.view(card)["changes"]

    assert copy == (f"Changes notes.txt ({len(NOTES)} bytes → 1.5 KB)\n"
                    "It's a copy of photo.png: what's in it isn't shown here.")
    assert pdf == "Changes report.pdf (9 bytes now)\nIt's a new PDF: what's in it isn't shown here."
    assert huge == "Creates big.txt (1.2 MB)\nIt's too large to show here."
    assert picture.startswith("Changes photo.png (1.5 KB → 10 bytes)\nWhat's there now isn't text, so it can't be shown "
                              "here.\n") and picture.endswith("+Now words")
    ask.answer(card, "reject")


def test_a_copy_whose_source_changed_is_asked_again(ask):
    (ask.workspace / "a.txt").write_text("one\n", encoding="utf-8")
    card = ask.start(("workspace_copy_file", {"source_path": "a.txt", "destination_path": "notes.txt"}))
    (ask.workspace / "a.txt").write_text("another\n", encoding="utf-8")

    [again] = ask.answer(card, "approve")

    assert ask.notes.read_text(encoding="utf-8") == NOTES
    assert ask.answer(again, "approve") == [] and ask.notes.read_text(encoding="utf-8") == "another\n"


def test_a_file_elsewhere_on_the_computer_shows_its_change_too(ask, tmp_path):
    outside = tmp_path / "elsewhere" / "list.txt"
    outside.parent.mkdir()
    outside.write_text("old\n", encoding="utf-8")

    card = ask.start(("workspace_write_file", {"file_path": str(outside), "text": "new\n"}))
    view = ask.view(card)

    assert view["reason"].startswith("Outside the workspace: ")
    assert view["changes"][0].endswith("-old\n+new")
    assert ask.answer(card, "approve") == [] and outside.read_text(encoding="utf-8") == "new\n"


def test_a_long_log_gets_its_added_text_shown_alone():
    from row_bot.tools.file_change_text import added

    log = b"".join(b"entry %d\n" % number for number in range(200_000))

    shown = added("app.log", log, b"the new entry\n").split("\n")

    assert shown[0] == "Changes app.log (+1)" and shown[1] == "@@ at the end @@"
    assert shown[-1] == "+the new entry" and shown[-2] == " entry 199999"


def _stored(card: str) -> dict:
    from row_bot.tasks import _get_conn

    with _get_conn() as conn:
        return dict(conn.execute("SELECT * FROM approval_requests WHERE id = ?", (card,)).fetchone())


def _chat_app_words(card: str) -> list:
    from row_bot.approval_messages import approval_words, helper_words, payload_from_row

    row = _stored(card)
    asked = json.loads(row["approval_payload_json"])["interrupt"]
    helpers = {**row, "approval_payload_json": json.dumps({"interrupts": asked if isinstance(asked, list) else [asked]})}
    return [approval_words(asked), helper_words(payload_from_row(helpers))]


def test_a_chat_app_gets_all_of_the_change_as_it_gets_a_whole_command(ask):
    card = ask.start(REPLACE)

    for words in _chat_app_words(card):
        assert "It adds 1 line and removes 3 lines." in words.text
        assert f"-{SECRET}" in words.text and "+Tea" in words.text
        assert words.whole, "it can be approved there"
    ask.answer(card, "reject")


def test_a_change_a_chat_app_cant_be_sent_has_no_approve_there(ask):
    from row_bot.channels.approval import approval_messages

    long = ask.start(("workspace_write_file", {"file_path": "long.txt",
                                               "text": "".join(f"a longer line {n}\n" for n in range(5_000))}))
    [words, _helper] = _chat_app_words(long)
    assert not approval_messages(words.text, words.whole, limit=4096).approve
    ask.answer(long, "reject")


def test_a_change_from_before_a_restart_has_no_approve_in_a_chat_app(ask):
    from row_bot import waiting_changes

    card = ask.start(REPLACE)
    waiting_changes._WAITING.clear()  # Row-Bot restarted.
    for words in _chat_app_words(card):
        assert not words.whole and "can't be shown here" in words.text


def test_nothing_of_an_incognito_chats_file_goes_to_a_chat_app(ask, monkeypatch):
    card = ask.start(REPLACE)
    monkeypatch.setattr("row_bot.threads.incognito_state", lambda _thread: SimpleNamespace(incognito=True))

    for words in _chat_app_words(card):
        assert SECRET not in words.text and "Tea" not in words.text and not words.whole
    assert SECRET in ask.view(card)["changes"][0], "the person still reads it in the app"


def test_a_helpers_file_stays_out_of_a_chat_app_when_the_chat_that_started_it_is_incognito(ask, monkeypatch):
    card = ask.start(REPLACE)
    assert all(SECRET in words.text for words in _chat_app_words(card)), "it is shown while neither is"
    monkeypatch.setattr("row_bot.agent_runs.get_agent_run_for_thread",
                        lambda thread: None if thread == "parent" else {"parent_thread_id": "parent"})
    monkeypatch.setattr("row_bot.threads.incognito_state",
                        lambda thread: SimpleNamespace(incognito=thread == "parent"))

    for words in _chat_app_words(card):
        assert SECRET not in words.text and "Tea" not in words.text and not words.whole
