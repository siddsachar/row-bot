"""A helper started from a chat in a project works in that project (5.6 P1), as a goal's agents do."""
from __future__ import annotations

import pytest

from tests.subsystem.agents.test_agent_runner import _fresh_agent_runner_modules

pytestmark = pytest.mark.subsystem


def test_a_helper_starts_in_the_project_of_the_chat_that_started_it(tmp_path, monkeypatch, reload_for_data_dir):
    agent_runner, _runs, _profiles, _context, threads = _fresh_agent_runner_modules(
        tmp_path, monkeypatch, reload_for_data_dir)
    from row_bot import chat_projects

    writing = chat_projects.create_project("Writing")
    parent = threads.create_thread("Parent", model_override="model:test", chat_project_id=writing["id"])
    loose = threads.create_thread("Loose", model_override="model:test")
    monkeypatch.setattr(agent_runner, "_invoke_agent",
                        lambda prompt, enabled_tool_names, config, *, stop_event: "done")

    inside = agent_runner.spawn_agent_run("Look into it.", parent_thread_id=parent, wait=True)
    outside = agent_runner.spawn_agent_run("Look into it.", parent_thread_id=loose, wait=True)

    assert chat_projects.project_of(inside["thread_id"]) == writing["id"]
    assert chat_projects.project_of(outside["thread_id"]) == ""
