"""A page's, a process's and a wait's follow-ups are one call away once there is something to follow up (tools
audit WP2).

page_update, page_read, check_process, stop_process, waits and wait_stop are offered on demand in a chat with
nothing of theirs; once the chat has a page, a process on record or a wait, they are bound, so "add passport to
the page", "is it done yet?" or "stop that wait" is not a tool search first. Another chat's changes nothing.
These tests build Row-Bot's real tool assembly over its default tools (the plain chat of the B1 budget test); the
process is a fake one.
"""
from __future__ import annotations

import pytest

from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401 -- shared harness
from tests.subsystem.client_protocol.test_background_process_routes import _Tracked

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

PAGE = {"page_update", "page_read"}
PROCESS = {"check_process", "stop_process"}
WAIT = {"waits", "wait_stop"}


@pytest.fixture
def chat(plain_chat, reload_for_data_dir, monkeypatch, tmp_path):  # noqa: F811 -- the B1 budget test's plain chat
    from row_bot import background_processes, threads
    from row_bot.developer import runtime

    reload_for_data_dir(None, "row_bot.tasks", "row_bot.agent_runs")
    threads.create_thread("Packing", thread_id=plain_chat.thread_id, seed_default_skills=False)
    launched: list[_Tracked] = []

    def launch(_root, _argv, _command, *, on_quiesced=None, on_output=None, **_kw):
        launched.append(_Tracked(on_quiesced, on_output))
        return launched[-1]

    monkeypatch.setattr(runtime, "launch_tracked_process", launch)
    monkeypatch.setattr(runtime, "stop_tracked_process", lambda state: state.exit(130))
    monkeypatch.setattr(runtime, "retire_tracked_process", lambda _state: True)
    plain_chat.start = lambda conversation: background_processes.start(
        conversation, ["ping"], command="ping -n 25 127.0.0.1", folder=str(tmp_path))
    plain_chat.launched = launched
    yield plain_chat
    background_processes.stop_all(timeout=1)


def test_a_pages_update_and_read_are_bound_once_this_chat_has_a_page(chat):
    from row_bot import pages

    bound, on_demand = chat.graph()
    assert PAGE <= set(on_demand) and not PAGE & set(bound)

    pages.create("another-chat", "Shopping", "<ul><li>Milk</li></ul>")
    assert PAGE <= set(chat.graph()[1])  # another chat's page changes nothing here

    pages.create(chat.thread_id, "Packing", "<ul><li>Socks</li></ul>")
    bound, on_demand = chat.graph()

    assert PAGE <= set(bound) and not PAGE & set(on_demand)
    assert not PROCESS & set(bound)  # nothing else follows


def test_a_processs_check_and_stop_are_bound_while_this_chat_has_one_on_record(chat):
    bound, on_demand = chat.graph()
    assert PROCESS <= set(on_demand) and not PROCESS & set(bound)

    chat.start("another-chat")
    assert PROCESS <= set(chat.graph()[1])  # another chat's process changes nothing here

    chat.start(chat.thread_id)
    assert PROCESS <= set(chat.graph()[0])

    chat.launched[-1].exit(0)  # it ended by itself: its output can still be read
    bound, on_demand = chat.graph()

    assert PROCESS <= set(bound) and not PROCESS & set(on_demand)
    assert not PAGE & set(bound)


def _in_half_an_hour():
    from datetime import datetime, timedelta

    return datetime.now() + timedelta(minutes=30)


def test_the_waits_list_and_stop_are_bound_while_this_chat_waits(chat):
    from row_bot import waits

    bound, on_demand = chat.graph()
    assert WAIT <= set(on_demand) and not WAIT & set(bound)

    waits.create("another-chat", "time", "a reminder", spec={}, at=_in_half_an_hour())
    assert WAIT <= set(chat.graph()[1])  # another chat's wait changes nothing here

    wait = waits.create(chat.thread_id, "time", "ask about the stretch", spec={}, at=_in_half_an_hour())
    bound, on_demand = chat.graph()
    assert WAIT <= set(bound) and not WAIT & set(on_demand)

    waits.stop(wait["id"])
    bound, on_demand = chat.graph()

    assert WAIT <= set(on_demand) and not WAIT & set(bound)  # nothing waits: back to on demand
