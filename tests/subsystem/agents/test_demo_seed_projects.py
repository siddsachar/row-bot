"""The docs and demo capture seed their projects through the app's own project API (5.6)."""
from __future__ import annotations

from pathlib import Path

import pytest

from scripts.docs import seed_real_app_demo_data as seeder

pytestmark = pytest.mark.subsystem


def test_the_demo_seed_creates_its_projects(tmp_path: Path, reload_for_data_dir) -> None:
    _threads, chat_projects = reload_for_data_dir(tmp_path / "data", "row_bot.threads", "row_bot.chat_projects")
    state: dict = {}

    seeder._seed_chat_projects(state)

    open_names = {project["name"] for project in chat_projects.list_projects()}
    assert open_names == {"Community Workshop", "Balcony Garden", "Book Club"}
    every = {project["id"]: project for project in chat_projects.list_projects(include_archived=True)}
    assert every["docs-demo-project-rides"]["archived"] is True
    workshop = chat_projects.get_project(seeder.WORKSHOP_PROJECT)
    assert workshop["defaults"] == {"approval_mode": "auto"}
    members = set(chat_projects.chats_in(seeder.WORKSHOP_PROJECT))
    assert {"docs-demo-workshop-agenda", "docs-demo-workshop-coordinator"} <= members
    assert len(members) == 5
    assert chat_projects.coordinated_by("docs-demo-workshop-coordinator") == seeder.WORKSHOP_PROJECT
    assert chat_projects.coordinated_by("docs-demo-workshop-agenda") == ""
    assert [item["id"] for item in state["projects"]][0] == seeder.WORKSHOP_PROJECT
