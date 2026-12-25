"""A judged watch's check works in the project its chat is in now (5.6 Projects): the project's documents, memories
and instructions, never another project's or all of Knowledge.

Real watches, stores and ``documents`` searches; only the check's model turn is faked, and it reads what a real one
would in the check's own thread.
"""
# ruff: noqa: F811 -- imported pytest fixtures are requested by name.
from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401
from tests.subsystem.agents.test_linked_conversations import linked  # noqa: F401
from tests.subsystem.agents.test_watches import CHAT, Recording, _only, _set, _tick, waits  # noqa: F401
from tests.subsystem.client_protocol.test_project_documents import Knowledge, _search

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def world(waits, platform, tmp_path, monkeypatch):
    from row_bot import chat_project_prompt, chat_projects, project_documents, project_memory

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    knowledge = Knowledge(tmp_path, monkeypatch)
    knowledge.read("doc-garden", "Garden notes.txt", ["Water the tomato beds at dawn."])
    knowledge.read("doc-acme", "Acme contract.pdf", ["Each invoice is due in 30 days."])
    garden = chat_projects.create_project("Garden", instructions="Answer in metric units.")["id"]
    acme = chat_projects.create_project("Acme", instructions="Quote the clause number.")["id"]
    project_documents.add(garden, ["doc-garden"])
    project_documents.add(acme, ["doc-acme"])
    memory = {"properties": {"chat_project_id": acme}, "subject": "Raj", "source": "live"}
    platform.stream_factory = Recording().stream
    checks: list[SimpleNamespace] = []

    def invoke(_text, _tools, config):
        thread = config["configurable"]["thread_id"]
        checks.append(SimpleNamespace(
            thread=thread, found=_search(thread, "tomato invoice"),
            instructions=chat_project_prompt.block_for(thread, context_window=200_000).text,
            recalls_acme=not project_memory.Scopes().left_out(memory, project_memory.chat_project(thread))))
        return "Nothing new.\nNO_CHANGE"

    monkeypatch.setattr(waits, "_invoke_check", invoke)
    chat_projects.move_conversations([CHAT], garden)
    _set(kind="watch", label="the beds", question="Do the beds need water?", every_minutes=15)
    due = _only(waits)["next_at"]

    def check(number: int) -> SimpleNamespace:
        """The watch's check *number*, from 0; what it could read."""
        assert _tick(waits, platform, due + 900 * number) == 0
        assert len(checks) == number + 1
        return checks[-1]

    return SimpleNamespace(check=check, checks=checks, garden=garden, acme=acme, projects=chat_projects, due=due)


def test_each_check_reads_what_its_chats_project_holds_now(world) -> None:
    first = world.check(0)
    assert "tomato beds" in first.found and "invoice is due" not in first.found
    assert "Answer in metric units." in first.instructions and not first.recalls_acme

    world.projects.move_conversations([CHAT], world.acme)
    second = world.check(1)
    assert second.thread == first.thread
    assert "invoice is due" in second.found and "tomato beds" not in second.found
    assert "Quote the clause number." in second.instructions and second.recalls_acme

    world.projects.move_conversations([CHAT], "")
    third = world.check(2)
    assert "tomato beds" in third.found and "invoice is due" in third.found, "outside a project it searches everything"
    assert third.instructions == ""


def test_the_chats_own_chosen_documents_come_before_its_projects_at_each_check(world, monkeypatch) -> None:
    from row_bot import conversation_documents

    conversation_documents.point_at(CHAT, ["doc-acme"])
    first = world.check(0)
    assert "invoice is due" in first.found and "tomato beds" not in first.found
    assert "Answer in metric units." in first.instructions, "it is still in its project"

    conversation_documents.point_at(CHAT, [], all_documents=True)
    second = world.check(1)
    assert "tomato beds" in second.found and "invoice is due" in second.found

    # None chosen any more: the project's again, not all of Knowledge.
    conversation_documents.point_at(CHAT, [])
    third = world.check(2)
    assert "tomato beds" in third.found and "invoice is due" not in third.found

    def unreadable(*_args):
        raise OSError("disk error")

    with monkeypatch.context() as broken:
        broken.setattr(conversation_documents, "copy_picks", unreadable)
        fourth = world.check(3)
    assert "tomato beds" not in fourth.found and "invoice is due" not in fourth.found
    assert "tomato beds" in world.check(4).found, "readable again at the next check"


def test_a_watch_from_before_the_update_is_in_its_project_from_its_next_check(world) -> None:
    from row_bot import threads

    thread = world.check(0).thread
    with threads.sqlite3.connect(threads.DB_PATH) as conn:  # As a build before this one left it.
        conn.execute("UPDATE thread_meta SET chat_project_id = '' WHERE thread_id = ?", (thread,))

    later = world.check(1)
    assert later.thread == thread and "invoice is due" not in later.found


def test_a_chats_archived_project_still_holds_its_checks(world) -> None:
    project = world.projects.get_project(world.garden)
    world.projects.update_project(world.garden, archived=True, expected_revision=project["revision"])

    assert "invoice is due" not in world.check(0).found


def test_no_check_runs_while_its_chats_project_cant_be_read(world, waits, platform, monkeypatch) -> None:
    thread = world.check(0).thread

    def unreadable(*_args, **_kwargs):
        raise world.projects.sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as broken:
        broken.setattr(world.projects, "_connect", unreadable)
        assert _tick(waits, platform, world.due + 900) == 0
    assert len(world.checks) == 1, "it never reads more than its project instead"
    card = waits.view(_only(waits))["watch"]
    assert card["result"] == "Couldn't check: this chat's project couldn't be read"

    # Readable again: the next check goes on.
    _tick(waits, platform, world.due + 1800)
    assert world.checks[-1].thread == thread and "invoice is due" not in world.checks[-1].found


def test_the_check_thread_never_counts_as_a_chat_of_the_project(world, platform) -> None:
    thread = world.check(0).thread

    assert world.projects.get_project(world.garden)["chat_count"] == 1
    assert world.projects.chats_in(world.garden) == [CHAT]
    listed = platform.list_conversations(project=world.garden)["items"]
    assert [item["id"] for item in listed] == [CHAT]
    # Deleting the project with its chats asks for, and counts, the person's chat only.
    assert world.projects.hold_deletion(world.garden) == [CHAT]
    assert thread not in world.projects.restore_held(world.garden)
