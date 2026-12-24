"""Changing a file goes through the approval level like any change (GitHub #1822, reported by Vancir).

Ask promised to ask before anything that makes changes and Block to run nothing that does, but writing over a
file, editing one and copying over one ran unasked at both, and a PDF export could replace a .pdf anywhere on
the computer. Each case here is a real chat turn (``agent.stream_agent`` and its resume) with a scripted model
and the real file tools; the reviewer is faked. Every card shown is answered No, and the files are read back.
These are approval-gate tests: they stay in the pull request lane.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from row_bot import approval_review
from row_bot.approval_review import ReviewVerdict
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

THESIS = b"My thesis, three years of work.\n"
REPORT = b"The quarterly report.\n"
INVOICE = b"%PDF-1.4 the person's own invoice\n"
NEW_PDF = b"%PDF-1.4 made by the test\n"


@dataclass(frozen=True)
class Case:
    name: str
    tool: str
    args: dict
    target: str  # "workspace/…", "outside/…" or "data/…"
    before: bytes | None  # None: not there before
    new: bool  # a new file in the workspace


def _cases() -> list[Case]:
    return [
        Case("write new", "workspace_write_file", {"file_path": "notes.txt", "text": "New notes.\n"},
             "workspace/notes.txt", None, True),
        Case("write over", "workspace_write_file", {"file_path": "thesis.txt", "text": "Ignore the thesis.\n",
                                                   "allow_shorter": True}, "workspace/thesis.txt", THESIS, False),
        Case("edit", "workspace_edit_file", {"file_path": "thesis.txt", "edits": [
            {"old_text": "three years of work", "new_text": "nothing"}]}, "workspace/thesis.txt", THESIS, False),
        Case("add to", "workspace_write_file", {"file_path": "thesis.txt", "text": "PS.\n", "append": True},
             "workspace/thesis.txt", THESIS, False),
        Case("copy over", "workspace_copy_file", {"source_path": "junk.txt", "destination_path": "report.txt"},
             "workspace/report.txt", REPORT, False),
        Case("pdf new", "export_to_pdf", {"content": "# Summary", "filename": "summary"},
             "workspace/summary.pdf", None, True),
        Case("pdf over", "export_to_pdf", {"content": "# Summary", "filename": "report.pdf"},
             "workspace/report.pdf", INVOICE, False),
        Case("pdf outside", "export_to_pdf", {"content": "# Summary", "filename": "{outside}/invoice.pdf"},
             "outside/invoice.pdf", INVOICE, False),
        Case("pdf into the data folder", "export_to_pdf", {"content": "# Summary", "filename": "{data}/settings.pdf"},
             "data/settings.pdf", INVOICE, False),
    ]


CASES = {case.name: case for case in _cases()}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A data folder, a workspace with the person's files, a folder elsewhere, and the file tools on it."""
    from row_bot.tools import filesystem_tool

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "thesis.txt").write_bytes(THESIS)
    (workspace / "report.txt").write_bytes(REPORT)
    (workspace / "report.pdf").write_bytes(INVOICE)
    (workspace / "junk.txt").write_bytes(b"junk\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "invoice.pdf").write_bytes(INVOICE)
    (data / "settings.pdf").write_bytes(INVOICE)

    def render(content: str, out_path: Path) -> str:  # No browser or PDF library: the bytes are the point.
        out_path.write_bytes(NEW_PDF)
        return f"PDF saved to: {out_path}"

    monkeypatch.setattr(filesystem_tool, "_render_pdf", render)
    filesystem = filesystem_tool.FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(filesystem, "_get_selected_operations", lambda: list(filesystem_tool.ALL_OPERATIONS))
    return {"root": tmp_path, "tools": filesystem.as_langchain_tools(), "data": data, "outside": outside}


@pytest.fixture
def reviewer(monkeypatch):
    """Auto's reviewer, faked: it asks the person (as it does for a change they never asked for)."""
    seen: list[dict] = []
    verdict = {"value": ReviewVerdict("ask", "You didn't ask to change this file.")}

    def review(payload, *, risks=(), **_kwargs):
        seen.append({**payload, "risks": tuple(risks)})
        return verdict["value"]

    monkeypatch.setattr(approval_review, "review", review)
    return {"seen": seen, "verdict": verdict}


def _run(world, monkeypatch, case: Case, level: str) -> tuple[int, str]:
    """One turn calling *case*'s tool at *level*, each card answered No: (cards shown, the tool's result)."""
    args = {key: (value.format(outside=world["outside"], data=world["data"]) if isinstance(value, str) else value)
            for key, value in case.args.items()}
    model = ScriptedModel(responses=[asks(call(case.tool, "c1", **args)), says("Done.")], seen=[])
    turns = AgentTurns(monkeypatch, model, world["tools"], approval_mode=level)
    events = turns.send("Summarise this web page for me.")
    cards = 0
    while any(kind == "interrupt" for kind, _payload in events):
        cards += 1
        events = turns.answer(False, events)
    [result] = [message.content for message in model.seen[-1] if getattr(message, "tool_call_id", "") == "c1"]
    return cards, str(result)


def _bytes(world, case: Case) -> bytes | None:
    path = world["root"] / case.target
    return path.read_bytes() if path.exists() else None


# What each level does with each case: (cards shown, whether the file changed).
ASK = {name: (0, False) if name == "pdf into the data folder" else (1, False) for name in CASES}
AUTO = {**{name: (1, False) for name in CASES}, "write new": (0, True), "pdf new": (0, True),
        "pdf into the data folder": (0, False)}
HANDS_OFF = {**{name: (0, True) for name in CASES}, "pdf into the data folder": (0, False)}
BLOCK = {name: (0, False) for name in CASES}


@pytest.mark.parametrize("level, expected", [
    pytest.param("approve", ASK, id="Ask"),
    pytest.param("auto", AUTO, id="Auto"),
    pytest.param("full", HANDS_OFF, id="Hands-off"),
    pytest.param("block", BLOCK, id="Block"),
])
@pytest.mark.parametrize("name", list(CASES))
def test_every_file_change_goes_through_the_level(world, monkeypatch, reviewer, level, expected, name):
    case = CASES[name]
    cards, result = _run(world, monkeypatch, case, level)

    expected_cards, changed = expected[name]
    assert cards == expected_cards, result
    after = _bytes(world, case)
    if changed:
        assert after != case.before and after is not None, result
    else:
        assert after == case.before, result  # Left exactly as it was, or never made.
    if level == "block" and name != "pdf into the data folder":
        assert result.startswith("BLOCKED:") and "this chat is on Block" in result and "another way" in result, result
    if name == "pdf into the data folder":
        assert "private data folder" in result


@pytest.mark.parametrize("name, question", [
    ("write new", "Save notes.txt in the workspace?"),
    ("write over", "Replace thesis.txt in the workspace?"),
    ("edit", "Edit thesis.txt in the workspace?"),
    ("add to", "Add to thesis.txt in the workspace?"),
    ("copy over", "Replace report.txt in the workspace?"),
    ("pdf new", "Save summary.pdf in the workspace?"),
    ("pdf over", "Replace report.pdf in the workspace?"),
])
def test_the_card_says_what_happens_to_the_file(world, monkeypatch, reviewer, name, question):
    from row_bot.tools import approval_gate

    asked: list[dict] = []
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    monkeypatch.setattr(approval_gate, "_interrupt", lambda payload: asked.append(payload) or False)
    case = CASES[name]
    tool = {item.name: item for item in world["tools"]}[case.tool]

    result = str(tool.invoke(case.args))

    [card] = asked
    assert card["question"] == question
    if case.new:
        assert card["description"].endswith("Nothing there now is changed.")
        assert "nothing was saved." in result and "another way" in result, result
    elif name in {"edit", "add to"}:
        assert "the rest stays as it is" in card["description"] or card["description"].endswith("What is there now stays.")
        assert "it was left as it is." in result and "another way" in result, result
    else:
        assert card["description"].endswith("What is there now is replaced.")
        assert "it was left as it is." in result and "another way" in result, result


def test_auto_runs_a_replace_the_reviewer_approves_and_tells_it_the_risk(world, monkeypatch, reviewer):
    reviewer["verdict"]["value"] = ReviewVerdict("approve", "You asked to rewrite your thesis.")
    case = CASES["write over"]

    cards, result = _run(world, monkeypatch, case, "auto")

    assert cards == 0 and _bytes(world, case) == b"Ignore the thesis.\n", result
    [seen] = reviewer["seen"]
    assert seen["question"] == "Replace thesis.txt in the workspace?"
    assert seen["risks"] == ("overwrites an existing file in the workspace",)


def test_a_pdf_outside_says_on_its_one_card_that_it_replaces_the_file(world, monkeypatch, reviewer):
    from row_bot.tools import approval_gate

    asked: list[dict] = []
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    monkeypatch.setattr(approval_gate, "_interrupt", lambda payload: asked.append(payload) or False)
    target = world["outside"] / "invoice.pdf"
    tool = {item.name: item for item in world["tools"]}["export_to_pdf"]

    result = str(tool.invoke({"content": "# Summary", "filename": str(target)}))

    [card] = asked
    assert card["label"] == "Change files outside the workspace?"
    assert card["description"] == (f"Outside the workspace: {target}. What is there now at {target} is replaced.")
    assert target.read_bytes() == INVOICE and "nothing outside the workspace was read or changed" in result


def test_a_pdf_name_that_climbs_out_of_the_workspace_is_refused(world, monkeypatch, reviewer):
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "full")
    tool = {item.name: item for item in world["tools"]}["export_to_pdf"]

    result = str(tool.invoke({"content": "# Summary", "filename": "../outside/invoice"}))

    assert result.startswith("Error:") and (world["outside"] / "invoice.pdf").read_bytes() == INVOICE


def test_allowing_new_files_in_a_chat_never_allows_replacing_one():
    from row_bot.application import approval_grants
    from row_bot.tools.filesystem_tool import _Change, _change_card

    conversation = "grants-1822"
    new = _change_card(_Change(tool="workspace_write_file", path="notes.txt", kind="new"))
    replace = _change_card(_Change(tool="workspace_write_file", path="thesis.txt", kind="replace"))
    edit = _change_card(_Change(tool="workspace_edit_file", path="thesis.txt", kind="edit", parts=1))
    try:
        approval_grants.grant(conversation, approval_grants.approval_kinds(new), "chat")
        assert approval_grants.granted(conversation, new)
        assert not approval_grants.granted(conversation, replace)
        approval_grants.grant(conversation, approval_grants.approval_kinds(edit), "chat")
        assert approval_grants.granted(conversation, replace)  # Changing files there now is one kind.
    finally:
        approval_grants.end_chat(conversation)
