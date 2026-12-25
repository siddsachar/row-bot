"""A project's coordinator chat (5.6 P9): the chats it starts join the project, it sees every chat in the project,
and nothing about a project loosens what a started chat may do.

Real admission, checkpoints and turns; the model is scripted, so nothing calls a provider.
"""
from __future__ import annotations

import sqlite3

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.subsystem.agents.test_linked_conversations import linked, settle  # noqa: F401
from tests.subsystem.workflows.test_workflow_runs_as_chat import Recording, reply

pytestmark = pytest.mark.subsystem
HERE = "conversation-a"


def _level(chat: str, level: str) -> None:
    from row_bot import threads

    with sqlite3.connect(threads.DB_PATH) as connection:
        connection.execute("UPDATE thread_meta SET approval_mode=? WHERE thread_id=?", (level, chat))


def _project(*chats: str, **fields) -> dict:
    from row_bot import chat_projects

    project = chat_projects.create_project("Writing", **fields)
    if chats:
        chat_projects.move_conversations(list(chats), project["id"])
    return project


def _coordinate(project: dict, chat: str) -> dict:
    from row_bot import chat_projects

    chat_projects.make_coordinator(project["id"], chat)
    return chat_projects.get_project(project["id"])


def test_a_chat_started_in_a_project_joins_it_and_keeps_its_starters_model_and_switched_off_apps(
        linked, platform):  # noqa: F811
    from row_bot import chat_project_prompt, chat_projects, threads

    threads.set_thread_app(HERE, "app:gmail", False)
    writing = _project(HERE, instructions="Answer in British English.",
                       defaults={"model_ref": "model:ollama:other", "provider_id": "ollama"})
    platform.stream_factory = Recording(reply("On it.")).stream

    target = linked.start("Section 1", "Draft section 1.", report=False)["conversation_id"]
    settle(platform, target)

    assert chat_projects.project_of(target) == writing["id"]
    assert "Answer in British English." in chat_project_prompt.block_for(target, context_window=200_000).text
    assert threads._get_thread_model_override(target) == "fixture/model", "the starter's model, not the default"
    assert threads.get_thread_apps_off(target) == ["app:gmail"]

    outside = "conversation-b"
    linked.current["origin"] = linked.Origin(outside, "turn-b", outside)
    elsewhere = linked.start("Notes", "Take notes.", report=False)["conversation_id"]
    settle(platform, elsewhere)
    assert chat_projects.project_of(elsewhere) == "", "a chat outside a project starts outside one"


def test_a_chat_started_from_one_about_chosen_documents_is_about_them_too(linked, platform):  # noqa: F811
    from row_bot import conversation_documents

    conversation_documents.point_at(HERE, [], all_documents=True)
    platform.stream_factory = Recording(reply("On it.")).stream

    target = linked.start("Section 1", "Draft section 1.", report=False)["conversation_id"]
    settle(platform, target)

    assert conversation_documents.view(target)["all"] is True


@pytest.mark.parametrize(("starter", "project_default", "started"), [
    ("auto", "approve", "approve"),   # The project's default is stricter: it holds.
    ("approve", "auto", "approve"),   # The starter's is stricter: it holds.
    # Hands-off is the person's, per chat: a project can't default to it, and one an earlier build stored
    # starts the chat at Auto.
    ("full", "full", "auto"),
    ("full", "", "auto"),
])
def test_a_started_chat_in_a_project_is_never_looser_than_its_starter_or_the_projects_default(
        linked, platform, starter, project_default, started):  # noqa: F811
    from row_bot import chat_projects, threads

    _level(HERE, starter)
    if project_default == "full":
        with pytest.raises(chat_projects.ChatProjectError, match="project_default_hands_off"):
            _project(HERE, defaults={"approval_mode": "full"})
        project = _project(HERE)
        with sqlite3.connect(threads.DB_PATH) as connection:
            connection.execute("UPDATE chat_projects SET defaults_json=? WHERE id=?",
                               ('{"approval_mode": "full"}', project["id"]))
        assert chat_projects.get_project(project["id"])["defaults"]["approval_mode"] == "full", "it still loads"
    else:
        _project(HERE, defaults={"approval_mode": project_default} if project_default else {})

    proposal = linked.start("Post it", "Post the thread.", propose=True)

    assert linked._get(proposal["link_id"])["approval_mode"] == started


def test_a_chat_a_coordinator_started_starts_none_until_the_person_writes_there(linked, platform):  # noqa: F811
    writing = _project(HERE)
    _coordinate(writing, HERE)
    platform.stream_factory = Recording(reply("On it.")).stream
    target = linked.start("Section 1", "Draft section 1.", report=False)["conversation_id"]
    settle(platform, target)

    linked.current["origin"] = linked.Origin(target, "turn-t", target)
    with pytest.raises(linked.LinkError, match="starts none of its own"):
        linked.start("Section 1a", "Split it.")


def test_a_coordinator_lists_every_chat_in_its_project_and_none_outside_it(linked, platform):  # noqa: F811
    from row_bot import chat_projects, threads

    draft = threads.create_thread("Draft", seed_default_skills=False)
    notes = threads.create_thread("Notes", seed_default_skills=False)
    outside = threads.create_thread("Holiday", seed_default_skills=False)
    writing = _project(HERE, draft, notes)
    assert linked.links(HERE) == [], "a chat in a project that doesn't coordinate it sees only its own"

    assert _coordinate(writing, HERE)["coordinator_id"] == HERE
    listed = {card["title"]: card for card in linked.links(HERE)}
    assert set(listed) == {"Draft", "Notes"}, "every other chat in the project, never itself or one outside"
    assert {card["state"] for card in listed.values()} == {"done"}
    assert not any(card["started"] or card["proposed"] for card in listed.values())
    assert outside not in {card["conversation_id"] for card in listed.values()}

    chat_projects.move_conversations([HERE], "")
    assert linked.links(HERE) == [], "moved out, it coordinates nothing"
    assert chat_projects.get_project(writing["id"])["coordinator_id"] is None


def test_a_project_has_one_coordinator_and_only_a_chat_in_it(linked):  # noqa: F811
    from row_bot import chat_projects, threads

    outside = threads.create_thread("Holiday", seed_default_skills=False)
    other = threads.create_thread("Draft", seed_default_skills=False)
    writing = _project(HERE, other)
    with pytest.raises(chat_projects.ChatProjectError, match="invalid_command"):
        _coordinate(writing, outside)
    assert _coordinate(writing, HERE)["coordinator_id"] == HERE
    assert chat_projects.make_coordinator(writing["id"], other) == HERE, "one per project"


def test_the_coordinator_is_told_it_runs_the_project_and_on_a_small_window_to_run_two_at_once(linked):  # noqa: F811
    from row_bot import chat_project_prompt, threads

    other = threads.create_thread("Draft", seed_default_skills=False)
    writing = _project(HERE, other)
    _coordinate(writing, HERE)

    large = chat_project_prompt.block_for(HERE, context_window=200_000).text
    small = chat_project_prompt.block_for(HERE, context_window=32_768).text
    assert "You coordinate this project" in large and "skill_load('coordinate_chats')" in large
    assert "at most two chats at once" in small and "at most two chats at once" not in large
    assert "You coordinate" not in chat_project_prompt.block_for(other, context_window=200_000).text
    assert "You coordinate" not in chat_project_prompt.block_for(HERE, context_window=200_000, tools=False).text
