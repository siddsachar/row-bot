"""Payments off are inert: starting the app's sweeps, a Settings read and a real chat turn with an approval load no
payments module and create no payments file, with the preview unset, the person's switch off, or paused. Only with the
preview on, a turn reads the switch itself (``row_bot.payments``, which loads nothing else): Row-Bot offers to pause
Payments while they are on."""

from __future__ import annotations

import os
import sys
from datetime import datetime

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _payments_modules() -> list[str]:
    return sorted(name for name in sys.modules if name == "row_bot.payments" or name.startswith("row_bot.payments."))


def _payments_files(root) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*")
                  if path.name.startswith(("payments.db", "payments_config")))


@pytest.fixture(params=["preview_unset", "switched_off", "paused"])
def off(request, tmp_path, monkeypatch):
    """A data folder with Payments off in each way, and no payments module loaded yet."""

    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folder))
    expected: list[str] = []
    if request.param == "preview_unset":
        monkeypatch.delenv("ROW_BOT_PAYMENTS_PREVIEW", raising=False)
    else:
        import row_bot.payments as payments

        monkeypatch.setenv(payments.PREVIEW_ENV, "1")
        payments.save_settings(payments.Settings(enabled=request.param == "paused",
                                                 paused=request.param == "paused"))
        expected = [payments.SETTINGS_FILE]  # The person's own choice, nothing else.
    for name in _payments_modules():
        monkeypatch.delitem(sys.modules, name)
    return folder, expected


def test_start_up_and_a_settings_read_touch_nothing_of_payments(off, reload_for_data_dir):
    folder, expected = off
    fresh_threads, cleanup = reload_for_data_dir(
        folder, "row_bot.tasks", "row_bot.threads", "row_bot.thread_cleanup", "row_bot.agent_runs",
        "row_bot.designer.storage", "row_bot.designer.history", "row_bot.designer.publish",
        "row_bot.developer.storage", "row_bot.developer.todos", "row_bot.developer.sandbox_runtime",
    )[1:3]
    from row_bot.application.settings_snapshot import read_settings_snapshot

    fresh_threads.create_thread("A chat", thread_id="startup-chat", seed_default_skills=False)
    cleanup.sweep_data_dir_leftovers(folder)
    cleanup.sweep_orphaned_thread_artifacts(now=datetime.now())
    read_settings_snapshot()

    assert _payments_files(folder) == expected
    assert _payments_modules() == []


def test_a_chat_turn_with_an_approval_touches_nothing_of_payments(off, monkeypatch):
    from langchain_core.tools import tool

    from row_bot import agent
    from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

    folder, expected = off
    agent.clear_agent_cache()  # As the first turn after a start: tools kept from an earlier one read nothing again.

    @tool
    def delete_file(path: str) -> str:
        """Delete a file (asks first)."""
        from row_bot.tools import approval_gate

        return approval_gate.gate_action({"tool": "delete_file", "label": "Delete", "description": path}) or "Deleted."

    model = ScriptedModel(responses=[asks(call("delete_file", "d1", path="old.txt")), says("Done.")], seen=[])
    turns = AgentTurns(monkeypatch, model, [delete_file])

    first = turns.send("Delete old.txt")
    assert [kind for kind, _ in first if kind == "interrupt"]
    assert ("done", "Done.") in turns.answer(True, first)

    assert _payments_files(folder) == expected
    switch = {"row_bot.payments"} if os.environ.get("ROW_BOT_PAYMENTS_PREVIEW") == "1" else set()
    assert set(_payments_modules()) <= switch
