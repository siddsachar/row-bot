"""Row-Bot links to another chat: one form in every tool that names one, and only its name where nothing opens it."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from row_bot import chat_links

pytestmark = pytest.mark.subsystem


@pytest.fixture
def threads(reload_for_data_dir, tmp_path):
    return reload_for_data_dir(tmp_path / "data", "row_bot.threads", "row_bot.tasks", "row_bot.linked_conversations")[0]


def _chat(threads, name: str, **kwargs) -> str:
    return threads.create_thread(name, seed_default_skills=False, **kwargs)


def _known(ids: list[str], viewer: str) -> list[tuple[str, str]]:
    return [(chat["state"], chat["name"]) for chat in chat_links.look_up(ids, viewer=viewer)]


@pytest.mark.parametrize(("name", "words"), [
    ("Kitchen plans", "Kitchen plans"),
    ("Pay](/settings/payments) [now", "Pay)(/settings/payments) (now"),
    ("Two\nlines", "Two lines"),
    ("", "Untitled chat"),
])
def test_a_chats_name_can_never_change_where_its_link_goes(name, words) -> None:
    made = chat_links.link("a1b2", name)

    assert made == f"[{words}](/conversations/a1b2)"
    assert chat_links.linked_id(made) == "a1b2" and chat_links.linked_ids(f"See {made}.") == ["a1b2"]


@pytest.mark.parametrize("text", [
    "/conversations/a1b2?approve=1", "/conversations/a1b2/links", "/conversations/../settings", "/settings/models",
    "https://example.test/conversations/a1b2", "a1b2", "[x](/conversations/a1b2#go)",
])
def test_only_exactly_one_chats_address_names_a_chat(text) -> None:
    assert chat_links.linked_id(text) == ""


def test_a_link_gets_the_chats_name_now_and_nothing_of_one_this_chat_may_not_see(threads) -> None:
    here, kitchen = _chat(threads, "Today"), _chat(threads, "Kitchen")
    secret = _chat(threads, "Surprise party", incognito=True)
    helper = _chat(threads, "Helper's own work")
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        conn.execute("UPDATE thread_meta SET name = 'New kitchen' WHERE thread_id = ?", (kitchen,))
        conn.execute("UPDATE thread_meta SET thread_type = 'agent_child' WHERE thread_id = ?", (helper,))

    assert _known([kitchen], here) == [("present", "New kitchen")]
    # The same answer, so nothing tells an incognito chat from an id that is no chat at all.
    assert _known([secret, helper, "nosuchchat"], here) == [("unknown", "")] * 3


def test_a_chat_sees_the_incognito_chat_it_started(threads) -> None:
    from row_bot import linked_conversations

    here = _chat(threads, "Today", incognito=True)
    started = _chat(threads, "Party list", incognito=True)
    linked_conversations._insert(source_id=here, target_id=started, kind="started", status="done",
                                 title="Party list", message="Make it.")

    assert _known([started], here) == [("present", "Party list")]
    assert _known([started], _chat(threads, "Another")) == [("unknown", "")]


def test_a_deleted_chat_says_so_while_undo_is_offered_and_after(threads) -> None:
    from row_bot import thread_cleanup

    here, boat = _chat(threads, "Today"), _chat(threads, "Boat trip")
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        conn.execute("UPDATE thread_meta SET deleted_at = '2026-12-25T10:00:00+00:00' WHERE thread_id = ?", (boat,))
    assert _known([boat], here) == [("deleted", "")]

    assert thread_cleanup.delete_thread(boat).deleted
    assert _known([boat], here) == [("deleted", "")]


def test_an_export_names_the_chats_it_links_to(threads) -> None:
    here, kitchen = _chat(threads, "Today"), _chat(threads, "New kitchen")
    secret = _chat(threads, "Surprise party", incognito=True)

    text = f"See [Kitchen](/conversations/{kitchen}), [that one](/conversations/{secret}) and [docs](/docs/chat/)."

    assert chat_links.with_names(text, viewer=here) == "See New kitchen, that one and [docs](/docs/chat/)."


LINKED = "It was [Kitchen plans](/conversations/a1b2)."


def test_what_a_channel_tool_sends_names_the_chat(monkeypatch) -> None:
    from row_bot.channels import tool_factory

    sent: list[str] = []
    channel = SimpleNamespace(name="slack", display_name="Slack", is_running=lambda: True, extra_tools=lambda: [],
                              capabilities=SimpleNamespace(photo_out=False, document_out=False),
                              send_message=lambda _target, text: sent.append(text))
    monkeypatch.setattr(tool_factory, "_get_default_target", lambda _channel: "C1")

    tool_factory.create_channel_tools(channel)[0].invoke({"text": LINKED})

    assert sent == ["It was Kitchen plans."]


def test_a_workflows_result_sent_to_a_channel_names_the_chat(threads, monkeypatch) -> None:
    import row_bot.tasks as tasks

    sent: list[str] = []
    channel = SimpleNamespace(name="slack", display_name="Slack", get_default_target=lambda: "C1",
                              send_message=lambda _target, text: sent.append(text))
    monkeypatch.setattr(tasks, "get_task_channels", lambda _task: [channel])

    assert tasks._deliver_to_channels({"name": "Digest"}, LINKED)[0] == "delivered"
    assert sent == ["📋 Digest\n\nIt was Kitchen plans."]


def test_an_email_and_its_approval_card_both_name_the_chat(monkeypatch) -> None:
    from row_bot.tools import gmail_tool

    calls: list[tuple[dict, dict]] = []
    monkeypatch.setattr(gmail_tool, "for_accounts", lambda _account, *, read, run: run(SimpleNamespace(slot="google")))
    monkeypatch.setattr(gmail_tool, "google_call", lambda _app, _tool, arguments, *, card, **_kwargs:
                        calls.append((arguments, card)) or {"id": "m1"})
    message = {"to": ["amy@example.test"], "subject": "Plans", "message": LINKED}

    gmail_tool._send_gmail_message(**message)

    ((arguments, card),) = calls
    assert arguments["body"] == card["message"] == "It was Kitchen plans."


CITED = "The rent is monthly ([Lease.pdf, p. 3]({}))."


@pytest.mark.parametrize("address", [
    "/?tab=knowledge&view=documents&doc=0f8c-4b1e&page=3",
    "/app-v2/?tab=knowledge&view=documents&doc=0f8c-4b1e&page=3",
    "?tab=knowledge&view=documents&doc=0f8c-4b1e&page=3",
])
def test_a_cited_document_reads_as_its_name_and_page_where_nothing_opens_it(threads, address) -> None:
    here = _chat(threads, "Today")

    assert chat_links.as_words(CITED.format(address)) == "The rent is monthly (Lease.pdf, p. 3)."
    assert chat_links.with_names(CITED.format(address), viewer=here) == "The rent is monthly (Lease.pdf, p. 3)."
    # Somebody else's page with a tab of its own stays a link.
    outside = CITED.format("https://example.test/?tab=knowledge")
    assert chat_links.as_words(outside) == outside


def test_an_email_and_a_pdf_name_the_document_they_cite(tmp_path, monkeypatch) -> None:
    from row_bot.tools import filesystem_tool, gmail_tool

    cited = CITED.format("/?tab=knowledge&view=documents&doc=0f8c-4b1e&page=3")
    assert gmail_tool._readable({"message": cited})["message"] == "The rent is monthly (Lease.pdf, p. 3)."

    printed: list[str] = []
    monkeypatch.setattr(filesystem_tool, "ask_to_save", lambda name, *_args, **_kwargs: (tmp_path / name, ""))
    monkeypatch.setattr(filesystem_tool, "_render_pdf", lambda content, _path: printed.append(content) or "Saved.")

    filesystem_tool._make_export_to_pdf_tool(str(tmp_path)).invoke({"content": cited, "filename": "rent"})

    assert printed == ["The rent is monthly (Lease.pdf, p. 3)."]
