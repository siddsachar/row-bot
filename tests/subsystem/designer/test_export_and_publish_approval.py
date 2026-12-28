"""Exporting and publishing a design from a chat go through the approval level, like every tool that saves a file.

Each case is a real chat turn (``agent.stream_agent`` and its resume) with a scripted model and the real Designer
tools; the reviewer is faked, and so is what turns a page into a picture. These are approval-gate tests: they stay
in the pull request lane.
"""

from __future__ import annotations

import pytest

from row_bot import approval_review
from row_bot.approval_review import ReviewVerdict
from row_bot.designer import export, publish, tool
from row_bot.designer.state import DesignerPage, DesignerProject
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = pytest.mark.subsystem

MINE = b"the person's own file\n"
FORMATS = {"html": ({"format": "html"}, "Deck two.html"), "pdf": ({"format": "pdf"}, "Deck two.pdf"),
           "png": ({"format": "png"}, "Deck two_pages.zip"), "png one page": ({"format": "png", "pages": "1"}, "Deck two.png"),
           "pptx": ({"format": "pptx"}, "Deck two.pptx"),
           "pptx editable": ({"format": "pptx", "mode": "structured"}, "Deck two_editable.pptx")}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A design of two pages, the person's workspace, and a reviewer that asks the person."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr("row_bot.data_paths.workspace_folder", lambda **_: workspace)
    monkeypatch.setattr(publish, "PUBLISHED_DIR", tmp_path / "published")
    monkeypatch.setattr(publish, "_save_link", lambda project, url: None)
    monkeypatch.setattr(publish, "resolve_publish_base_url", lambda **_: ("https://deck.example.invalid", True))
    monkeypatch.setattr(publish, "opens_publicly", lambda: True)
    project = DesignerProject(id="deck", name="Deck two", pages=[
        DesignerPage(html=f"<html><body><h1>{title}</h1></body></html>", title=title) for title in ("One", "Two")])
    monkeypatch.setattr(tool, "get_active_project", lambda: project)

    def made(kind, **fixed):
        def run(project, pages=None, directory=None):
            path = export.describe_export_destination(project, kind, pages, directory=directory, **fixed)
            return export._save_bytes(path, b"made by the test", kind)
        return run

    for name, kind, fixed in (("export_pdf", "pdf", {}), ("export_png", "png", {}),
                              ("export_pptx_screenshot", "pptx", {}),
                              ("export_pptx_structured", "pptx", {"mode": "structured"})):
        monkeypatch.setattr(export, name, made(kind, **fixed))
    verdict = {"value": ReviewVerdict("ask", "You didn't ask for this.")}
    monkeypatch.setattr(approval_review, "review", lambda payload, **_: verdict["value"])
    return {"workspace": workspace, "published": tmp_path / "published" / "deck.html", "verdict": verdict,
            "tools": tool.DesignerTool().as_langchain_tools()}


def _turn(world, monkeypatch, level: str, name: str, args: dict, *, answer: bool = False) -> tuple[list[dict], str]:
    """One turn calling *name* at *level*: the cards shown, each answered *answer*, and the tool's result."""
    model = ScriptedModel(responses=[asks(call(name, "c1", **args)), says("Done.")], seen=[])
    turns = AgentTurns(monkeypatch, model, world["tools"], approval_mode=level)
    events, cards = turns.send("Is the deck finished?"), []
    while found := [payload for kind, payload in events if kind == "interrupt"]:
        cards += found[0]
        events = turns.answer(answer, events)
    [result] = [message.content for message in model.seen[-1] if getattr(message, "tool_call_id", "") == "c1"]
    return cards, str(result)


@pytest.mark.parametrize("there", [False, True], ids=["new", "replacing"])
@pytest.mark.parametrize("format", FORMATS)
@pytest.mark.parametrize("level", ["approve", "block"])
def test_an_export_is_asked_about_at_ask_and_refused_at_block(world, monkeypatch, level, format, there):
    args, name = FORMATS[format]
    target = world["workspace"] / name
    if there:
        target.write_bytes(MINE)

    cards, result = _turn(world, monkeypatch, level, "designer_export", args)

    if level == "block":
        assert cards == [] and result.startswith("BLOCKED:")
    else:
        [card] = cards
        assert card["question"] == f"{'Replace' if there else 'Save'} {name} in the workspace?"
        assert card["description"].endswith("What is there now is replaced." if there
                                            else "Nothing there now is changed.")
        assert "didn't allow" in result
    assert [path.name for path in world["workspace"].iterdir()] == ([name] if there else [])
    assert not there or target.read_bytes() == MINE


def test_an_export_the_person_allows_is_saved(world, monkeypatch):
    target = world["workspace"] / "Deck two.html"
    target.write_bytes(MINE)

    cards, result = _turn(world, monkeypatch, "approve", "designer_export", {"format": "html"}, answer=True)

    assert len(cards) == 1 and "File saved to" in result
    assert target.read_bytes().startswith(b"<!DOCTYPE html>")


@pytest.mark.parametrize("level, there, verdict, cards, saved", [
    ("auto", False, "ask", 0, True),  # A new file loses nothing, as for every file tool.
    ("auto", True, "ask", 1, False),
    ("auto", True, "approve", 0, True),
    ("full", True, "ask", 0, True),
])
def test_the_reviewer_judges_a_replacement_at_auto_and_hands_off_runs_it(world, monkeypatch, level, there, verdict,
                                                                        cards, saved):
    target = world["workspace"] / "Deck two.html"
    if there:
        target.write_bytes(MINE)
    world["verdict"]["value"] = ReviewVerdict(verdict, "As the test says.")

    shown, result = _turn(world, monkeypatch, level, "designer_export", {"format": "html"})

    assert len(shown) == cards, result
    assert (target.read_bytes() != MINE) is saved


@pytest.mark.parametrize("level, verdict, cards, published", [
    ("approve", "ask", 1, False), ("block", "ask", 0, False), ("auto", "ask", 1, False), ("auto", "approve", 0, True),
    ("full", "ask", 0, True),
])
def test_publishing_goes_through_the_level(world, monkeypatch, level, verdict, cards, published):
    world["verdict"]["value"] = ReviewVerdict(verdict, "As the test says.")

    shown, result = _turn(world, monkeypatch, level, "designer_publish_link", {})

    assert len(shown) == cards, result
    assert world["published"].exists() is published
    assert ("deck.example.invalid" in result) is published
    assert result.startswith("BLOCKED:") is (level == "block")


@pytest.mark.parametrize("public, before, pages, says_so", [
    (True, False, None, "all 2 pages of “Deck two” as a web page. Anyone who has the link can open it while Row-Bot "
                        "is running."),
    (False, True, "2", "1 of 2 pages of “Deck two” as a web page. Only this computer can open the link. What is at "
                       "the link now is replaced."),
    (True, True, "1", "1 of 2 pages of “Deck two” as a web page. Anyone who has the link can open it while Row-Bot is "
                      "running. What people with the link see now is replaced."),
])
def test_the_card_says_who_can_open_the_link_and_what_it_replaces(world, monkeypatch, public, before, pages, says_so):
    monkeypatch.setattr(publish, "opens_publicly", lambda: public)
    if before:
        world["published"].parent.mkdir()
        world["published"].write_bytes(MINE)

    [card], _result = _turn(world, monkeypatch, "approve", "designer_publish_link", {"pages": pages} if pages else {})

    assert card["question"] == "Publish “Deck two” as a link?"
    assert card["description"] == f"Row-Bot will publish {says_so}"
    assert not before or world["published"].read_bytes() == MINE


@pytest.mark.parametrize("change, asked", [("text", 2), ("published", 2), ("other page", 1)])
def test_a_yes_to_publishing_holds_only_for_what_the_card_was_about(world, monkeypatch, change, asked):
    project = tool.get_active_project()
    model = ScriptedModel(responses=[asks(call("designer_publish_link", "c1", pages="1")), says("Done.")], seen=[])
    turns = AgentTurns(monkeypatch, model, world["tools"], approval_mode="approve")
    events, cards = turns.send("Put it online."), 0

    while [payload for kind, payload in events if kind == "interrupt"]:
        cards += 1
        if cards == 1:  # While the first card waits.
            if change == "published":
                world["published"].parent.mkdir(exist_ok=True)
                world["published"].write_bytes(MINE)
            else:
                page = project.pages[0 if change == "text" else 1]
                page.html = page.html.replace("</h1>", ", changed by hand</h1>")
        else:
            assert not world["published"].exists() or world["published"].read_bytes() == MINE
        events = turns.answer(True, events)

    assert cards == asked
    assert (b"changed by hand" in world["published"].read_bytes()) is (change == "text")


@pytest.mark.parametrize("name, args", [("designer_export", {"format": "html"}), ("designer_publish_link", {})])
def test_page_numbers_that_cant_be_read_are_refused_before_any_card(world, monkeypatch, name, args):
    cards, result = _turn(world, monkeypatch, "approve", name, {**args, "pages": "first"})

    assert cards == [] and result.startswith("Error: pages must be")
