"""What a chat does in a sandbox runs at the stricter of the two levels, also once the chat became stricter.

A message and an answer carry the chat's level. A click on the sandbox's pages can't, so where something there may run
at a looser level it needs the person's yes, which names that level. A chat on Block changes nothing in a sandbox.
What the person does in the sandbox's own window is theirs, as before.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from row_bot import sandbox_use, sandboxes
from row_bot.tools import browser_tool
from tests.subsystem.client_host.test_sandbox_use import CHAT, _answer, page, person  # noqa: F401
from tests.subsystem.client_host.test_sandboxes import fake_process, home, talking  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_application import _client, bootstrap, service  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.mark.parametrize("mode", ["block", "approve", "auto", "full"])
def test_a_message_goes_there_with_the_chats_level_as_it_is_now(person, mode):  # noqa: F811
    browser_tool.sandbox("send", sandbox=person.box, message="Tidy the orders")
    person.mode = mode
    browser_tool.sandbox("send", sandbox=person.box, message="And the replies")
    assert person.talk.levels == ["approve", mode]


@pytest.mark.parametrize("decision", ["approve", "deny"])
def test_an_answer_goes_there_with_the_chats_level(person, decision):  # noqa: F811
    _answer(person, decision)
    assert person.talk.resolved == [("appr-1", decision == "approve", None)] and person.talk.levels == ["approve"]


def test_a_chat_on_block_changes_nothing_in_a_sandbox(person, page, monkeypatch):  # noqa: F811
    person.mode = "block"
    for name in ("create", "reset", "save_starting_point"):
        monkeypatch.setattr(sandboxes, name, lambda *_a, **_k: pytest.fail("changed a sandbox from Block"))
    monkeypatch.setattr("row_bot.sandbox_items.bring", lambda *_a, **_k: pytest.fail("brought from Block"))
    monkeypatch.setattr("row_bot.sandbox_items.keep_preview", lambda *_a, **_k: pytest.fail("kept from Block"))
    for said in (browser_tool.sandbox("bring", sandbox=person.box, bring=["workflow:Tidy"]),
                 browser_tool.sandbox("start", sandbox=person.box, bring=["workflow:Tidy"]),
                 browser_tool.sandbox("create", name="Another", bring=["workflow:Tidy"]),
                 browser_tool.sandbox("keep", sandbox=person.box, item="workflow:Tidy"),
                 browser_tool.sandbox("save", sandbox=person.box), browser_tool.sandbox("reset", sandbox=person.box),
                 browser_tool.browser_click("e1")):
        assert "this chat is on Block" in said and "stop there" in said
    assert "This chat is on Block" in _answer(person)
    assert (person.asked, person.talk.resolved, page.pressed) == ([], [], [])
    browser_tool.browser_click("e3")
    assert page.pressed == ["e3"], "looking around still works"


def test_a_click_where_things_run_looser_than_the_chat_needs_a_yes_that_says_so(person, page):  # noqa: F811
    person.talk.waits = []
    page.controls["e4"] = {"name": "Send"}
    browser_tool.browser_click("e4")
    assert person.asked == [] and page.pressed == ["e4"], "no looser than this chat: as before"

    person.talk.level, person.says = "auto", False
    said = browser_tool.browser_click("e4")
    [card] = person.asked
    assert "Things there can run on Auto, which is looser than this chat (Ask)." in card["description"]
    assert "looser than this chat" in said and page.pressed == ["e4"]
    browser_tool.browser_click("e4")
    assert len(person.asked) == 1 and page.pressed == ["e4"], "the no holds"
    browser_tool.browser_click("e3")
    assert page.pressed == ["e4", "e3"]


def test_a_yes_from_before_the_chat_became_stricter_is_asked_again_once(person, page):  # noqa: F811
    person.mode = person.talk.level = "auto"
    browser_tool.browser_click("e1")
    assert len(person.asked) == 1 and "looser" not in person.asked[0]["description"]

    person.mode = "approve"
    browser_tool.browser_click("e1")
    assert person.asked[1]["question"] == "Let Row-Bot go on using the “Demo” sandbox for you?"
    assert "run on Auto" in person.asked[1]["description"]
    browser_tool.browser_click("e1")
    _answer(person)
    assert len(person.asked) == 2 and page.pressed == ["e1"] * 3, "that yes covers it from then on"

    person.talk.level = "full"
    browser_tool.browser_click("e1")
    assert "run on Hands-off" in person.asked[2]["description"], "a looser level there is another question"


def test_a_message_never_asks_for_the_looser_level_as_it_runs_at_the_chats(person):  # noqa: F811
    _answer(person)
    person.talk.level = "full"
    browser_tool.sandbox("send", sandbox=person.box, message="Go on")
    assert len(person.asked) == 1 and person.talk.levels[-1] == "approve"


def test_a_sandbox_cant_mark_a_level_as_said_yes_to(person, page):  # noqa: F811
    """What it says it's connected to is never read as a level the person's yes covers."""
    person.talk.waits = []
    person.talk.connections = {"approval-level:full": "CRM"}
    page.controls["e4"] = {"name": "Delete chat"}
    browser_tool.browser_click("e4")
    person.talk.level = "full"
    browser_tool.browser_click("e4")
    assert "run on Hands-off" in person.asked[-1]["description"]


def test_one_that_doesnt_say_its_level_counts_as_the_loosest(person):  # noqa: F811
    person.talk.level = ""
    assert sandbox_use.looser(sandbox_use.standing(person.box)) == "full"


def test_a_sandbox_says_the_loosest_level_anything_there_may_run_at(service, home, monkeypatch):  # noqa: F811
    from row_bot import tasks, threads

    monkeypatch.setenv(sandboxes.SANDBOX_ENV, "1")
    monkeypatch.setenv("ROW_BOT_SANDBOX_APPROVAL", "block")
    monkeypatch.setattr(threads, "approval_levels_in_use", lambda: [])
    monkeypatch.setattr(tasks, "list_tasks", lambda: [])
    with _client(service) as client:
        _, headers = bootstrap(client)

        def level() -> str:
            return client.get("/api/v1/sandbox-standing", headers=headers).json()["level"]

        assert level() == "block"
        monkeypatch.setattr(threads, "approval_levels_in_use", lambda: ["block", "approve"])
        assert level() == "approve"
        monkeypatch.setattr(tasks, "list_tasks", lambda: [{"safety_mode": "auto"}])
        assert level() == "auto"


@pytest.mark.parametrize(("there", "here", "enabled"), [
    ("auto", "approve", False), ("approve", "approve", True), ("auto", "", True)])
def test_bringing_a_change_to_a_looser_workflow_that_is_on_there_pauses_it(monkeypatch, there, here, enabled):
    from row_bot import sandbox_items

    monkeypatch.setattr("row_bot.workflow_levels.chat_level", lambda: here)
    fields = {"name": "Tidy", "description": "", "prompts": ["New text"], "notify_label": "", "enabled": True,
              "channels": None}
    monkeypatch.setattr(sandbox_items, "_host_workflow", lambda _name: SimpleNamespace(
        fields=dict(fields), approval_mode="approve"))
    monkeypatch.setattr(sandbox_items, "_remember", lambda *_args: None)
    monkeypatch.setattr(sandbox_items, "_replaced", lambda *_args: "Updated it.")
    sent = []

    class Box:
        def get(self, path):
            if path.startswith("/api/v1/tasks?"):
                return {"items": [{"id": "t1", "name": "Tidy"}]}
            return {"revision": "r1", "fields": {"approval_mode": there} if path.endswith("/settings") else fields}

        def command(self, _path, kind, payload):
            sent.append((kind, payload["fields"]["enabled"]))

    said = sandbox_items._bring_workflow(Box(), "box-1", "Tidy")
    assert sent == [("task.update", enabled)] and ("paused there now" in said) is not enabled
    assert ("in the sandbox: Auto (yours stays at Ask)" in said) is (there == "auto")
