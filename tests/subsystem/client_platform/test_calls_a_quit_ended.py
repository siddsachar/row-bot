"""A call that Row-Bot's own Quit ends, with an app's real connection and a real command (U201): the chat and the model
read that it may have gone through, or that it never left. ``test_calls_cut_off`` has the rest."""

from __future__ import annotations

import asyncio
import sys
import time

import pytest
from langchain_core.tools import tool

from row_bot.cancellation import CancellationScope
from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401
from tests.helpers.learning_turns import call
from tests.helpers.turn_workers import wait_until
from tests.subsystem.client_platform import test_calls_cut_off as cut_off
from tests.subsystem.client_platform.test_calls_cut_off import MAY_HAVE, chat, made  # noqa: F401
from tests.subsystem.client_platform.test_quit_while_answering import _quit, _start_again

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]
NOT_MADE = "so it wasn't made"


@tool
def send_by_app(to: str) -> str:
    """Send a parcel through an app."""
    from row_bot.mcp_client import runtime

    return runtime._call_tool_sync("Post office", "send_parcel", {"to": to})


@tool
def run_script(command: str) -> str:
    """Run a command."""
    from row_bot.tools.shell_tool import ShellSession

    return ShellSession().run_command(command, timeout=60)["output"]


@pytest.fixture
def app(monkeypatch):
    """An app that takes each parcel at once and never answers."""
    from row_bot.mcp_client import runtime

    class Session:
        async def call_tool(self, _name, arguments):
            made.append(arguments["to"])
            await asyncio.sleep(60)

    connection = runtime.McpServerRuntime("Post office", {"tool_timeout": 60})
    connection.session = Session()
    monkeypatch.setattr(runtime, "_connected", lambda _name: connection)
    monkeypatch.setattr(cut_off, "TOOLS", [send_by_app, run_script])


def _quit_and_resume(platform, chat, turn) -> list[str]:  # noqa: F811
    _quit(platform)
    chat.ended(turn)
    _start_again(platform)
    shown = [status for status, _ in chat.steps()]
    assert chat.go_on("resume") == "completed"
    return shown


def test_an_apps_call_may_have_gone_through_and_the_one_behind_it_never_left(platform, chat, app):  # noqa: F811
    turn = chat.asked(call("send_by_app", "c1", to="Rome"), call("send_by_app", "c2", to="Paris"))
    assert wait_until(lambda: made)

    shown = _quit_and_resume(platform, chat, turn)

    [went] = made
    first, second = chat.told() if went == "Rome" else reversed(chat.told())
    assert MAY_HAVE in first and NOT_MADE in second
    assert sorted(shown) == ["cancelled", "uncertain"]


def test_a_call_that_waits_its_turn_never_leaves_once_row_bot_quits(platform, chat, app, monkeypatch):  # noqa: F811
    """Ending the first call makes room for the second before the second is ended itself."""
    ends = CancellationScope._run_callback

    def one_by_one(scope, callback, label):
        ends(scope, callback, label)
        time.sleep(0.2)
    monkeypatch.setattr(CancellationScope, "_run_callback", one_by_one)
    turn = chat.asked(call("send_by_app", "c1", to="Rome"), call("send_by_app", "c2", to="Paris"))
    assert wait_until(lambda: made)

    assert sorted(_quit_and_resume(platform, chat, turn)) == ["cancelled", "uncertain"]
    assert len(made) == 1


@pytest.mark.slow
def test_a_command_may_have_done_its_part(platform, chat, app, tmp_path):  # noqa: F811
    begun = tmp_path / "begun.txt"
    sleeps = "Start-Sleep 60" if sys.platform == "win32" else "sleep 60"
    turn = chat.asked(call("run_script", "c1", command=f"echo one > '{begun}'; {sleeps}"))
    assert wait_until(begun.exists)

    assert _quit_and_resume(platform, chat, turn) == ["uncertain"]
    assert MAY_HAVE in chat.told()[0]


def test_a_call_the_quit_came_before_wasnt_made(platform, chat, app, monkeypatch):  # noqa: F811
    from row_bot import cut_calls

    monkeypatch.setattr(cut_calls, "wait_until_saved", lambda _config: platform.registry.shutdown())
    turn = chat.asked(call("send_by_app", "c1", to="Rome"))
    chat.ended(turn)
    _start_again(platform)

    assert made == [] and [status for status, _ in chat.steps()] == ["cancelled"]
    [saved] = chat.saved()
    assert NOT_MADE in saved and cut_calls.own_words(saved)
