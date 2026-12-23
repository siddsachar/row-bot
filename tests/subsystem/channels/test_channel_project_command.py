"""``/project`` in a channel chat (5.6 Projects P7): it shows the chat's project, moves the chat into one by name and
out with ``/project none``; ``/new`` keeps the project. Adapters run with their sending faked: nothing is sent."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from tests.subsystem.channels.test_channel_conversations import PHONE, _text_sms, sms, store  # noqa: F401

pytestmark = pytest.mark.subsystem


def _listed(reply: str, before: str, after: str = ".") -> set[str]:
    """The project names a reply lists between *before* and *after* (most recently used first, so any order)."""
    assert reply.startswith(before) and reply.endswith(after), reply
    return set(reply[len(before):len(reply) - len(after)].split(", "))


@pytest.fixture
def chat(tmp_path, reload_for_data_dir):
    tasks, threads, commands = reload_for_data_dir(
        tmp_path / "data", "row_bot.tasks", "row_bot.threads", "row_bot.channels.commands")
    from row_bot import chat_projects

    threads.create_thread("Telegram chat", thread_id="tg-1", seed_default_skills=False)
    tasks.record_thread_channel_ref("tg-1", channel="telegram", target="1", external_conversation_id="1")
    return SimpleNamespace(tasks=tasks, threads=threads, commands=commands, projects=chat_projects)


def test_project_shows_sets_by_name_and_clears(chat):
    writing = chat.projects.create_project("Writing", instructions="British English.")
    chat.projects.create_project("Garden")
    say = lambda text: chat.commands.dispatch("telegram", text, thread_id="tg-1")  # noqa: E731

    assert chat.commands.is_thread_scoped_command("/project Writing")
    assert _listed(say("/project"), "This chat isn't in a project. Move it into one with `/project <name>`: ") == {
        "**Garden**", "**Writing**"}

    assert say("/project writ") == "This chat is in **Writing** now: its instructions apply from your next message."
    assert chat.projects.project_of("tg-1") == writing["id"]
    assert say("/project").startswith("This chat is in the **Writing** project. `/project none` takes it out.")
    assert say("/project Writing") == "This chat is already in **Writing**."

    assert say("/project none") == "This chat is out of **Writing** now. Its instructions no longer apply here."
    assert chat.projects.project_of("tg-1") == ""
    assert say("/project none") == "This chat isn't in a project."


def test_project_says_what_it_could_not_do_and_changes_nothing(chat):
    chat.projects.create_project("Writing")
    chat.projects.create_project("Write-ups")
    old = chat.projects.create_project("Old notes")
    chat.projects.update_project(old["id"], expected_revision=old["revision"], archived=True)
    say = lambda text: chat.commands.dispatch("telegram", text, thread_id="tg-1")  # noqa: E731

    assert _listed(say("/project Writ"), 'More than one project matches "Writ": ', ". Use its full name.") == {
        "**Write-ups**", "**Writing**"}
    assert _listed(say("/project Taxes"), 'No project is called "Taxes". Your projects: ') == {
        "**Write-ups**", "**Writing**"}
    assert say("/project old notes") == ("**Old notes** is archived. Unarchive it in the Row-Bot app to move "
                                         "chats into it.")
    assert chat.projects.project_of("tg-1") == ""
    assert "could not identify" in chat.commands.dispatch("telegram", "/project Writing")


def test_a_shared_chat_can_show_or_leave_its_project_but_never_move_in(chat):
    writing = chat.projects.create_project("Writing")
    chat.projects.create_project("Health")
    chat.threads.create_thread("Group", thread_id="tg-group", seed_default_skills=False)
    chat.tasks.record_thread_channel_ref("tg-group", channel="telegram", target="-5",
                                         external_conversation_id="-5", shared=True)
    say = lambda text: chat.commands.dispatch("telegram", text, thread_id="tg-group")  # noqa: E731
    refused = "Move a shared chat into a project in the Row-Bot app."

    # Anyone in the group could guess a name: moving in is the app's, and no reply confirms a project.
    assert say("/project") == f"This chat isn't in a project. {refused}"
    for guess in ("/project Writing", "/project wri", "/project Taxes"):
        assert say(guess) == refused
    assert chat.projects.project_of("tg-group") == ""

    chat.projects.move_conversations(["tg-group"], writing["id"])  # Moved in from the app.
    assert say("/project") == "This chat is in the **Writing** project. `/project none` takes it out."
    assert say("/project Health") == refused
    assert chat.projects.project_of("tg-group") == writing["id"]
    assert say("/project none") == "This chat is out of **Writing** now. Its instructions no longer apply here."
    assert chat.projects.project_of("tg-group") == ""


def test_a_chat_whose_channel_is_unknown_counts_as_shared(chat):
    chat.projects.create_project("Writing")
    chat.threads.create_thread("Somewhere", thread_id="no-ref", seed_default_skills=False)

    assert chat.commands.dispatch("telegram", "/project Writing", thread_id="no-ref") == (
        "Move a shared chat into a project in the Row-Bot app.")
    assert chat.projects.project_of("no-ref") == ""


def test_a_failure_is_told_plainly_without_its_details(chat, monkeypatch):
    chat.projects.create_project("Writing")

    def broken(*_args, **_kwargs):
        raise RuntimeError("database is locked at D:/private/threads.db")

    monkeypatch.setattr(chat.projects, "move_conversations", broken)
    assert chat.commands.dispatch("telegram", "/project Writing", thread_id="tg-1") == (
        "Couldn't change this chat's project; try again in the Row-Bot app.")


def test_with_no_projects_it_says_where_to_make_one(chat):
    assert chat.commands.dispatch("telegram", "/project", thread_id="tg-1") == (
        "This chat isn't in a project. Make one in the Row-Bot app, then use `/project <name>` here.")


def test_new_keeps_the_project_over_sms(sms, store):  # noqa: F811
    from row_bot import chat_projects

    writing = chat_projects.create_project("Writing")
    _text_sms(sms, "hello", "sid-1")
    _text_sms(sms, "/project Writing", "sid-2")
    _text_sms(sms, "/new", "sid-3")
    _text_sms(sms, "hello again", "sid-4")

    first, second = sms.turns
    assert sms.replies[1] == "This chat is in **Writing** now: its instructions apply from your next message."
    assert second != first
    assert chat_projects.project_of(first) == writing["id"]
    assert chat_projects.project_of(second) == writing["id"]

    _text_sms(sms, "/project none", "sid-5")
    _text_sms(sms, "/new", "sid-6")
    _text_sms(sms, "and again", "sid-7")
    assert chat_projects.project_of(sms.turns[-1]) == ""


def test_telegram_new_keeps_the_project(store, monkeypatch):  # noqa: F811
    from row_bot import chat_projects
    from row_bot.channels import telegram

    replies: list[str] = []

    async def reply_text(text: str, **_kwargs) -> None:
        replies.append(text)

    monkeypatch.setattr(telegram, "_is_authorised", lambda _update: True)
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=42),
                             message=SimpleNamespace(text="/project Writing", reply_text=reply_text))
    context = SimpleNamespace(chat_data={})
    writing = chat_projects.create_project("Writing")

    asyncio.run(telegram._cmd_project(update, context))
    earlier = context.chat_data["thread_config"]["configurable"]["thread_id"]
    asyncio.run(telegram._cmd_newthread(update, context))
    later = context.chat_data["thread_config"]["configurable"]["thread_id"]

    assert replies[0] == "This chat is in **Writing** now: its instructions apply from your next message."
    assert later != earlier
    assert chat_projects.project_of(earlier) == chat_projects.project_of(later) == writing["id"]
