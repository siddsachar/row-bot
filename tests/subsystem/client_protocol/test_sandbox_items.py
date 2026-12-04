"""X2: this Row-Bot's workflows, skills, agents and files go into a sandbox, and one comes back only as shown.

Bring goes through the sandbox's own client API (the real routes here, with their reviews and checks), so the host
and the sandbox share nothing but what is copied: never delivery targets or a schedule that runs by itself. Keep
reads the sandbox's item and works out what would change in this Row-Bot; it writes exactly that with the host's own
functions, and nothing if this Row-Bot's copy changed since.
"""
from __future__ import annotations

import pytest

from row_bot import sandbox_items
from row_bot.application.task_controls import TaskEditableFields, TaskEditorSnapshot
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_sandbox_chat import _sandbox

pytestmark = pytest.mark.subsystem

SKILL = """---
name: order_notes
display_name: Order notes
icon: "\U0001f4dd"
description: Notes on each new order.
---

Write one line per new order: who, what, when.
"""


@pytest.fixture
def library(tmp_path, monkeypatch):
    """An isolated skill library and workspace."""
    from row_bot import skills

    for name, path in [("DATA_DIR", tmp_path / "skills-data"), ("USER_SKILLS_DIR", tmp_path / "skills-data" / "skills"),
                       ("BUNDLED_SKILLS_DIR", tmp_path / "bundled"), ("TOOL_GUIDES_DIR", tmp_path / "guides"),
                       ("CONFIG_PATH", tmp_path / "skills-data" / "skills_config.json")]:
        monkeypatch.setattr(skills, name, path)
    monkeypatch.setattr(skills, "_skills_cache", {})
    monkeypatch.setattr(skills, "_enabled", {})
    monkeypatch.setattr(skills, "_pinned", [])
    return tmp_path


def _host_workflow() -> TaskEditorSnapshot:
    return TaskEditorSnapshot(
        id="host-email", revision="a" * 64, agent_profile_id="", approval_mode="", conversation_id=None,
        legacy_delivery=False,
        fields=TaskEditableFields(name="Email replies", description="Answer new orders", icon="",
                                  prompts=("Read the new orders.", "Draft a reply to each."), enabled=True,
                                  schedule="daily:09:00", at=None, notify_only=False, notify_label="",
                                  channels=("telegram-owner",), timezone=None))


def _host_agent() -> dict:
    return {"id": "host-helper", "slug": "shop_helper", "display_name": "Shop helper", "source": "user_created",
            "description": "Helps with the shop.", "when_to_use": "Shop questions.",
            "instructions": "Answer from the order list only.", "enabled": True, "revision": 3,
            "tool_policy_json": {"capability": "read_only"}, "skill_policy_json": {"skills_override": []},
            "context_policy_json": {"default_context_mode": "auto"},
            "workspace_policy_json": {"workspace_mode_default": "auto"}, "approval_policy_json": {"mode": "approve"}}


def test_bring_makes_each_item_there_through_its_own_commands_never_its_delivery_or_a_running_schedule(
        service, library, monkeypatch):  # noqa: F811
    """The host and this sandbox share one test database, so the host's own items are read from fakes here."""
    from row_bot import agent_profiles, skills, tasks
    from row_bot.application.task_controls import get_task_editor

    skill_folder = library / "host-skill"
    skill_folder.mkdir()
    (skill_folder / "SKILL.md").write_text(SKILL, encoding="utf-8")
    host_skill = skills._parse_skill_md(skill_folder / "SKILL.md")
    host_skill.path = skill_folder
    monkeypatch.setattr(sandbox_items, "_host_workflow", lambda name: _host_workflow())
    monkeypatch.setattr(sandbox_items, "_host_skill", lambda name: host_skill)
    monkeypatch.setattr(sandbox_items, "_host_agent", lambda name: _host_agent())
    with _client(service) as client:
        box = _sandbox(client)
        refs = ["workflow:Email replies", "skill:order_notes", "agent:shop_helper", "plugin:mailer"]
        said = sandbox_items.bring("box-0a1b2c3d", refs, lambda _id, act: act(box))
        assert said == [
            'Brought workflow "Email replies" (paused there; send "run it now" to try it).',
            'Brought skill "Order notes".',
            'Brought agent "Shop helper".',
            'plugin:mailer: "plugin:mailer" isn\'t one of: workflow:<name>, skill:<name>, agent:<name>, '
            "file:<path>.",
        ]
        [made] = tasks.list_tasks()
        fields = get_task_editor(made["id"]).fields
        assert fields.prompts == ("Read the new orders.", "Draft a reply to each.")
        assert fields.schedule == "daily:09:00" and fields.enabled is False, "paused: it never runs there by itself"
        assert fields.channels is None, "none of this Row-Bot's delivery targets"
        skills.load_skills()
        assert skills.get_skill("order_notes").instructions.strip() == "Write one line per new order: who, what, when."
        agent = agent_profiles.get_agent_profile("shop_helper", enabled_only=False)
        assert agent["instructions"] == "Answer from the order list only."
        assert agent["approval_policy_json"]["mode"] == "approve"

        again = sandbox_items.bring("box-0a1b2c3d", refs[:3], lambda _id, act: act(box))
        assert again == ['Workflow "Email replies" is there already.', 'Skill "Order notes" is there already.',
                         'Agent "Shop helper" is there already.']
        assert len(tasks.list_tasks()) == 1


def test_bring_copies_a_workspace_file_into_its_workspace_and_nothing_from_outside_it(library, monkeypatch):
    from row_bot import approval_rules, sandboxes

    workspace, box = library / "workspace", library / "box"
    (workspace / "orders").mkdir(parents=True)
    (workspace / "orders" / "today.csv").write_text("id,item\n1,mug\n", encoding="utf-8")
    (library / "secret.txt").write_text("not for it", encoding="utf-8")
    monkeypatch.setattr(approval_rules, "workspace_root", lambda: str(workspace))
    monkeypatch.setattr(sandboxes, "files_folder", lambda _sandbox_id: box)

    def signed_in(_id, _act):
        raise AssertionError("a file needs no sign-in")

    said = sandbox_items.bring("box-0a1b2c3d", ["file:orders/today.csv", "file:../secret.txt"], signed_in)
    assert said == ['Brought file "orders/today.csv" into its workspace.',
                    'file:../secret.txt: "../secret.txt" isn\'t in the workspace here.']
    assert (box / "orders" / "today.csv").read_text(encoding="utf-8") == "id,item\n1,mug\n"
    assert not (box / "secret.txt").exists()


class _Box:
    """The sandbox's answers, as its client reads them."""

    def __init__(self, answers: dict[str, dict]) -> None:
        self.answers = answers

    def get(self, path: str) -> dict:
        return self.answers[path.split("?")[0] + ("?" if "?" in path else "")]


def _keep(box: _Box, ref: str) -> sandbox_items.Keep:
    return sandbox_items.keep_preview("box-0a1b2c3d", ref, lambda _id, act: act(box))


def test_keep_shows_each_change_and_writes_exactly_that_with_its_running_and_delivery_as_they_are_here(service):  # noqa: F811
    from dataclasses import replace

    from row_bot.application.task_controls import create_saved_task, get_task_editor

    host = create_saved_task(replace(_host_workflow().fields, channels=None), stable_task_id="host-email",
                             validate=lambda: None).task
    there = {**{key: value for key, value in vars(host.fields).items()}, "prompts": [
        "Read the new orders.", "Draft a reply to each, signed by the shop."], "enabled": False, "channels": None}
    box = _Box({"/api/v1/tasks?": {"items": [{"id": "box-email", "name": "Email replies"}]},
                "/api/v1/tasks/box-email/editing": {"fields": there}})
    keep = _keep(box, "workflow:Email replies")
    assert (keep.kind, keep.name, keep.new) == ("workflow", "Email replies", False)
    assert keep.changes == [sandbox_items.Change(
        "Steps", "Read the new orders. / Draft a reply to each.",
        "Read the new orders. / Draft a reply to each, signed by the shop.")], "paused there is no change here"

    sandbox_items.write(keep)
    kept = get_task_editor("host-email").fields
    assert kept.prompts[1] == "Draft a reply to each, signed by the shop." and kept.enabled is True

    with pytest.raises(sandbox_items.SandboxItemError, match="changed in this Row-Bot meanwhile"):
        sandbox_items.write(keep)  # Its revision moved on: the card it showed is out of date.


def test_keep_brings_a_new_skill_and_an_agents_changed_instructions_here_and_refuses_a_built_in(service, library):  # noqa: F811
    from row_bot import agent_profiles, skills
    from row_bot.application.client_goal_profile_commands import _profile_payload

    detail = {"id": "order_notes", "display_name": "Order notes", "icon": "", "description": "Notes on orders.",
              "instructions": "One line per order.", "tags": [], "activation": {}, "version": "1.0", "source": "user"}
    box = _Box({"/api/v1/settings/skills?": {"items": [{"id": "order_notes", "display_name": "Order notes"}]},
                "/api/v1/settings/skills/items/order_notes": {"skill": detail}})
    keep = _keep(box, "skill:order_notes")
    assert keep.new and [change.label for change in keep.changes] == ["Name", "Description", "Instructions", "Version"]
    sandbox_items.write(keep)
    skills.load_skills()
    assert skills.get_skill("order_notes").instructions.strip() == "One line per order."

    fields = sandbox_items._agent_fields(_host_agent())
    agent_profiles.save_agent_profile(_profile_payload(None, fields))
    changed = {**fields, "instructions": "Answer from the order list; never promise a refund.", "id": "box-helper",
               "source": "user_created", "enabled": False}
    box = _Box({"/api/v1/settings/profiles?": {"items": [changed]},
                "/api/v1/settings/profiles/items/box-helper/instructions": {"instructions": changed["instructions"]}})
    keep = _keep(box, "agent:shop_helper")
    assert keep.changes == [sandbox_items.Change("Instructions", "Answer from the order list only.",
                                                 "Answer from the order list; never promise a refund.")]
    sandbox_items.write(keep)
    kept = agent_profiles.get_agent_profile("shop_helper", enabled_only=False)
    assert kept["instructions"] == "Answer from the order list; never promise a refund." and kept["enabled"] is True

    box = _Box({"/api/v1/settings/profiles?": {"items": [{**changed, "slug": "researcher", "source": "builtin"}]}})
    with pytest.raises(sandbox_items.SandboxItemError, match="built-in agent there"):
        _keep(box, "agent:researcher")
    with pytest.raises(sandbox_items.SandboxItemError, match="not keep"):
        _keep(box, "file:orders/today.csv")
