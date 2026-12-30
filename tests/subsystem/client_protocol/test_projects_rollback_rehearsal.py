"""The Projects rollback rehearsal (``scripts/dev/rehearse_projects_rollback.py``) judges what 5.6 writes for a
project beyond its chats: an intact round trip passes, and each way a 5.5.x build or the trip back could lose it
fails the check that names it."""
from __future__ import annotations

import copy

import pytest

from scripts.dev import rehearse_projects_rollback as rehearsal

pytestmark = pytest.mark.subsystem

PROJECT = "p-writing"
MADE = {
    "project": PROJECT,
    "documents": [{"document_id": "d1", "always_include": True, "added_at": "t"},
                  {"document_id": "d2", "always_include": False, "added_at": "t"}],
    "memories": {"m1": "Sourdough starter", "m2": "Lisbon trip"},
    "workflow": "w1",
    "goal": {"conversation": "c1", "id": "g1", "status": "paused"},
}


def _seen() -> dict:
    return {
        "documents": copy.deepcopy(MADE["documents"]),
        "memories": {memory: {"found": True, "recalled": True, "project": PROJECT} for memory in MADE["memories"]},
        "workflow": {"found": True, "name": "Weekly writing notes", "project": PROJECT},
        "goal": {"id": "g1", "status": "paused", "old_limit_reached": False},
    }


def _failed(old: dict, after: dict, old_workflows: list[str] | None = None) -> list[str]:
    checks = rehearsal._project_data_checks(MADE, old, after, ["w0", "w1"] if old_workflows is None else old_workflows)
    return [name for name, ok in checks.items() if not ok]


def test_an_intact_round_trip_passes_every_project_data_check():
    after = _seen()
    del after["goal"]["old_limit_reached"]  # only the old build has turn and time limits to report

    assert _failed(_seen(), after) == []


@pytest.mark.parametrize(("phase", "change", "check"), [
    ("old", lambda seen: seen["memories"]["m2"].update(recalled=False),
     "old reads the project's memories and recalls them"),
    ("old", lambda seen: seen["goal"].update(old_limit_reached=True),
     "old sees the paused Keep going run, with no limit reached"),
    ("old", lambda seen: seen["goal"].update(status="active"),
     "old sees the paused Keep going run, with no limit reached"),
    ("old", lambda seen: seen["workflow"].update(found=False), "old reads the project's workflow"),
    ("after", lambda seen: seen["memories"]["m1"].update(project=""),
     "memories keep their project after the round trip"),
    ("after", lambda seen: seen["workflow"].update(project=""), "workflow keeps its project after the round trip"),
    ("after", lambda seen: seen["goal"].update(status="blocked"), "paused run intact after the round trip"),
    ("after", lambda seen: seen["documents"][0].update(always_include=False),
     "document links intact after the round trip"),
    ("after", lambda seen: seen["documents"].pop(), "document links intact after the round trip"),
])
def test_each_loss_fails_the_check_that_names_it(phase, change, check):
    old, after = _seen(), _seen()
    del after["goal"]["old_limit_reached"]
    change(old if phase == "old" else after)

    assert _failed(old, after) == [check]


def test_a_workflow_the_old_build_does_not_list_fails():
    after = _seen()
    del after["goal"]["old_limit_reached"]

    assert _failed(_seen(), after, old_workflows=["w0"]) == ["old reads the project's workflow"]


def test_a_build_without_project_documents_is_not_judged_on_them():
    made = {key: value for key, value in MADE.items() if key != "documents"}
    after = _seen()
    del after["goal"]["old_limit_reached"]

    checks = rehearsal._project_data_checks(made, _seen(), after, ["w1"])

    assert "document links intact after the round trip" not in checks
    assert all(checks.values())
