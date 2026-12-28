"""X2: this Row-Bot's workflows, skills, agents and files go into a sandbox, and one comes back only as shown.

Bring goes through the sandbox's own client API (the real routes here, with their reviews and checks), so the host
and the sandbox share nothing but what is copied: never delivery targets, a schedule that runs by itself, or text
with a key in it; one the sandbox has already is updated, never doubled. Keep reads the sandbox's item and works out,
in full, what would change in this Row-Bot; what decides what an item may do stays this Row-Bot's own, and it writes
exactly what it showed with the host's own functions, and nothing if this Row-Bot's copy changed since.
"""
from __future__ import annotations

import os
from pathlib import Path
from dataclasses import replace

import pytest

from row_bot import sandbox_items
from row_bot.application.task_controls import TaskEditableFields, TaskEditorSnapshot
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_sandbox_chat import _sandbox

pytestmark = pytest.mark.subsystem

BOX = "box-0a1b2c3d"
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
    """An isolated skill library, and the sandbox's own folder."""
    from row_bot import sandboxes, skills

    for name, path in [("DATA_DIR", tmp_path / "skills-data"), ("USER_SKILLS_DIR", tmp_path / "skills-data" / "skills"),
                       ("BUNDLED_SKILLS_DIR", tmp_path / "bundled"), ("TOOL_GUIDES_DIR", tmp_path / "guides"),
                       ("CONFIG_PATH", tmp_path / "skills-data" / "skills_config.json")]:
        monkeypatch.setattr(skills, name, path)
    monkeypatch.setattr(skills, "_skills_cache", {})
    monkeypatch.setattr(skills, "_enabled", {})
    monkeypatch.setattr(skills, "_pinned", [])
    monkeypatch.setattr(sandboxes, "files_folder", lambda _sandbox_id: tmp_path / "box" / "workspace")
    return tmp_path


def _host_workflow(prompts=("Read the new orders.", "Draft a reply to each.")) -> TaskEditorSnapshot:
    return TaskEditorSnapshot(
        id="host-email", revision="a" * 64, agent_profile_id="", approval_mode="", conversation_id=None,
        legacy_delivery=False,
        fields=TaskEditableFields(name="Email replies", description="Answer new orders", icon="",
                                  prompts=tuple(prompts), enabled=True, schedule="daily:09:00", at=None,
                                  notify_only=False, notify_label="", channels=("telegram-owner",), timezone=None))


def _host_agent(instructions: str = "Answer from the order list only.") -> dict:
    return {"id": "host-helper", "slug": "shop_helper", "display_name": "Shop helper", "source": "user_created",
            "description": "Helps with the shop.", "when_to_use": "Shop questions.", "instructions": instructions,
            "enabled": True, "revision": 3,
            "tool_policy_json": {"capability": "read_only"}, "skill_policy_json": {"skills_override": []},
            "context_policy_json": {"default_context_mode": "auto"},
            "workspace_policy_json": {"workspace_mode_default": "auto"}, "approval_policy_json": {"mode": "approve"}}


def test_bring_makes_each_item_there_through_its_own_commands_and_a_second_bring_updates_it(
        service, library, monkeypatch):  # noqa: F811
    """The host and this sandbox share one test database, so the host's own items are read from fakes here."""
    from row_bot import agent_profiles, skills, tasks
    from row_bot.application.task_controls import get_task_editor, update_saved_task

    skill_folder = library / "host-skill"
    skill_folder.mkdir()
    (skill_folder / "SKILL.md").write_text(SKILL, encoding="utf-8")
    host_skill = skills._parse_skill_md(skill_folder / "SKILL.md")
    host_skill.path = skill_folder
    host = {"workflow": _host_workflow(), "agent": _host_agent()}
    monkeypatch.setattr(sandbox_items, "_host_workflow", lambda name: host["workflow"])
    monkeypatch.setattr(sandbox_items, "_host_skill", lambda name: host_skill)
    monkeypatch.setattr(sandbox_items, "_host_agent", lambda name: host["agent"])
    with _client(service) as client:
        box = _sandbox(client)
        refs = ["workflow:Email replies", "skill:order_notes", "agent:shop_helper", "channel:mailer"]
        assert sandbox_items.bring(BOX, refs, lambda _id, act: act(box)) == [
            'Brought workflow "Email replies" (paused there: to try it, send "switch the Email replies workflow on, '
            'run it now, then switch it off again").',
            'Brought skill "Order notes".',
            'Brought agent "Shop helper".',
            'channel:mailer: "channel:mailer" isn\'t one of: workflow:<name>, skill:<name>, agent:<name>, '
            "mcp:<name>, file:<path>.",
        ]
        [made] = tasks.list_tasks()
        fields = get_task_editor(made["id"]).fields
        assert fields.prompts == ("Read the new orders.", "Draft a reply to each.")
        assert fields.schedule == "daily:09:00" and fields.enabled is False, "paused: it never runs there by itself"
        assert fields.channels == ("outbox-telegram-owner",), "an outbox target, none of this Row-Bot's"
        skills.load_skills()
        assert skills.get_skill("order_notes").instructions.strip() == "Write one line per new order: who, what, when."
        agent = agent_profiles.get_agent_profile("shop_helper", enabled_only=False)
        assert agent["instructions"] == "Answer from the order list only."

        # Changed here since: bringing it again updates the sandbox's copy, never a second one.
        host["workflow"] = _host_workflow(("Read the new orders.", "Draft a reply to each, signed by the shop."))
        host["agent"] = _host_agent("Answer from the order list; never promise a refund.")
        host_skill.instructions = "One line per order."
        box = _sandbox(client)  # Each bring signs in afresh, so its commands have their own lane.
        assert sandbox_items.bring(BOX, refs[:3], lambda _id, act: act(box)) == [
            'Workflow "Email replies" was there already: updated it to this Row-Bot\'s copy.',
            'Skill "Order notes" was there already: updated it to this Row-Bot\'s copy.',
            'Agent "Shop helper" was there already: updated it to this Row-Bot\'s copy.',
        ]
        [again] = tasks.list_tasks()
        fields = get_task_editor(again["id"]).fields
        assert fields.prompts[1] == "Draft a reply to each, signed by the shop." and fields.enabled is False
        skills.load_skills()
        assert skills.get_skill("order_notes").instructions.strip() == "One line per order."
        agent = agent_profiles.get_agent_profile("shop_helper", enabled_only=False)
        assert agent["instructions"] == "Answer from the order list; never promise a refund."

        # Changed in the sandbox since: bring replaces those changes, and says so.
        update_saved_task(again["id"], replace(fields, prompts=("Read the orders.",)),
                          expected_revision=get_task_editor(again["id"]).revision, validate=lambda: None)
        assert skills.update_skill("order_notes", instructions="Changed in the sandbox.") is not None
        agent_profiles.save_agent_profile({**agent, "instructions": "Changed in the sandbox."})
        box = _sandbox(client)
        assert sandbox_items.bring(BOX, refs[:3], lambda _id, act: act(box)) == [
            'Workflow "Email replies" was there already, with changes of its own: replaced them with this '
            "Row-Bot's copy.",
            "Skill \"Order notes\" was there already, with changes of its own: replaced them with this Row-Bot's copy.",
            "Agent \"Shop helper\" was there already, with changes of its own: replaced them with this Row-Bot's copy.",
        ]
        assert get_task_editor(again["id"]).fields.prompts[1] == "Draft a reply to each, signed by the shop."
        skills.load_skills()
        assert skills.get_skill("order_notes").instructions.strip() == "One line per order."
        agent = agent_profiles.get_agent_profile("shop_helper", enabled_only=False)
        assert agent["instructions"] == "Answer from the order list; never promise a refund."


REFUND_SKILL = """---
name: refund_check
display_name: Refund check
description: Checks a refund against the shop's rules.
---

Refund only within 30 days, and only to the card that paid.
"""


def test_a_skill_proposed_here_or_a_skill_folder_in_the_workspace_is_brought_without_applying_it(
        service, library, monkeypatch):  # noqa: F811
    from row_bot import approval_rules, evolution, skills

    new = {"id": "prop-new", "proposal_type": "create_skill", "status": "ready", "payload": {
        "name": "order_notes", "display_name": "Order notes", "description": "Notes on each new order.",
        "instructions": "Write one line per new order: who, what, when."}}
    change = {"id": "prop-change", "proposal_type": "patch_skill", "status": "ready",
              "payload": {"target_skill": "order_notes", "append": "Flag rush orders."}}
    proposals = [new]
    monkeypatch.setattr(evolution, "list_proposals", lambda **_kwargs: list(proposals))
    monkeypatch.setattr(evolution, "apply_proposal", lambda *a, **k: pytest.fail("a proposal is never applied here"))
    workspace = library / "work"
    (workspace / "skills" / "refund_check").mkdir(parents=True)
    (workspace / "skills" / "refund_check" / "SKILL.md").write_text(REFUND_SKILL, encoding="utf-8")
    monkeypatch.setattr(approval_rules, "workspace_root", lambda: str(workspace))
    with _client(service) as client:
        box = _sandbox(client)
        refs = ["skill:Order notes", "skill:skills/refund_check", "skill:shipping_rules"]
        assert sandbox_items.bring(BOX, refs, lambda _id, act: act(box)) == [
            'Brought skill "Order notes" (the proposed version, not applied in this Row-Bot).',
            "Brought skill \"Refund check\" (from the workspace's skills/refund_check).",
            'skill:shipping_rules: There\'s no skill "shipping_rules" here: none of the person\'s own, none '
            "proposed, and no skill folder by that path in the workspace (built-in skills are there already).",
        ]
        skills.load_skills()
        assert skills.get_skill("order_notes").instructions.strip() == "Write one line per new order: who, what, when."
        assert skills.get_skill("refund_check").description == "Checks a refund against the shop's rules."

        # A proposed change to one of the person's own skills is named by its proposal: its name is the skill's.
        proposals.append(change)
        box = _sandbox(client)
        [said] = sandbox_items.bring(BOX, ["skill:prop-change"], lambda _id, act: act(box))
        assert said.endswith("(the proposed version, not applied in this Row-Bot).")
        skills.load_skills()
        assert skills.get_skill("order_notes").instructions.strip() == (
            "Write one line per new order: who, what, when.\n\nFlag rush orders.")

        # Learning's edit was written on what the skill said before: bringing it (then keeping it) would write over
        # the later words, which Learning itself refuses until the person tests it again (L-c).
        proposals.append({"id": "prop-learned", "proposal_type": "patch_skill", "status": "ready", "payload": {
            "target_skill": "order_notes", "updated_instructions": "Write one line per order.",
            "learning": {"skill_base": "what the skill said when Learning drafted this"}}})
        [said] = sandbox_items.bring(BOX, ["skill:prop-learned"], lambda _id, act: act(box))
        assert said == ('skill:prop-learned: Skill edit "prop-learned" was written for an older version of "Order '
                        'notes": the person tests it again on what the skill says now (Test again) before it can be '
                        "brought.")

        # Kept back while its proposal still waits here: the card says so, so it isn't used twice.
        keep = sandbox_items.keep_preview(BOX, "skill:order_notes", lambda _id, act: act(_sandbox(client)))
        assert "The proposal for it is still waiting here; dismiss it if this replaces it." in keep.notes


@pytest.mark.parametrize(("own", "sandbox_starts_at", "there", "says"), [
    ("approve", "auto", "approve", ""), ("block", "auto", "block", ""), ("auto", "approve", "auto", ""),
    ("", "auto", "block", ""),
    ("full", "approve", "auto", " Its approval level in the sandbox: Auto (yours stays at Hands-off)."),
])
def test_a_workflow_is_brought_at_its_own_level(
        service, library, monkeypatch, own, sandbox_starts_at, there, says):  # noqa: F811
    from row_bot import full_autonomy, tasks

    monkeypatch.setattr(tasks, "get_global_approval_mode", lambda: "block")
    monkeypatch.setattr(full_autonomy, "new_level", lambda: sandbox_starts_at)
    monkeypatch.setattr(sandbox_items, "_host_workflow", lambda _name: replace(_host_workflow(), approval_mode=own))
    with _client(service) as client:
        box = _sandbox(client)
        [said] = sandbox_items.bring(BOX, ["workflow:Email replies"], lambda _id, act: act(box))
        [made] = tasks.list_tasks()
        assert said.startswith("Brought workflow") and said.endswith('off again").' + says)
        assert (made["safety_mode"], made["enabled"]) == (there, False)

        # A level chosen in the sandbox since stays, and bring says it isn't the one here.
        tasks.update_task(made["id"], safety_mode="approve" if there != "approve" else "block")
        box = _sandbox(client)
        [again] = sandbox_items.bring(BOX, ["workflow:Email replies"], lambda _id, act: act(box))
        kept = "Ask" if there != "approve" else "Block"
        assert again.startswith("Workflow") and f" Its approval level in the sandbox: {kept} (yours stays at" in again


def test_text_with_a_key_in_it_is_never_brought_or_kept(service, library, monkeypatch):  # noqa: F811
    from row_bot import tasks

    key = "sk-proj-" + "a1B2" * 8
    monkeypatch.setattr(sandbox_items, "_host_workflow",
                        lambda name: _host_workflow(("Read the new orders.", f"Use the key {key} to post.")))
    with _client(service) as client:
        box = _sandbox(client)
        assert sandbox_items.bring(BOX, ["workflow:Email replies"], lambda _id, act: act(box)) == [
            'workflow:Email replies: Workflow "Email replies" has what looks like a key, so it wasn\'t brought. '
            "Tell the person; don't copy it another way."]
        assert tasks.list_tasks() == []
    there = {**vars(_host_workflow().fields), "prompts": [f"Post with {key}."], "channels": None}
    with pytest.raises(sandbox_items.SandboxItemError, match="has what looks like a key, so it wasn't kept"):
        _keep(_Box({"/api/v1/tasks?": {"items": [{"id": "box-email", "name": "Email replies"}]},
                    "/api/v1/tasks/box-email/editing": {"fields": there}}), "workflow:Email replies")


def _folder_link(link, target) -> None:
    """A link to a folder: a junction on Windows (no developer mode needed), a symbolic link elsewhere."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


@pytest.mark.platform
def test_bring_copies_a_workspace_file_and_nothing_outside_the_workspace_or_through_a_link(library, monkeypatch):
    from row_bot import approval_rules

    workspace, box = library / "work", library / "box" / "workspace"
    (workspace / "orders").mkdir(parents=True)
    (workspace / "orders" / "today.csv").write_text("id,item\n1,mug\n", encoding="utf-8")
    (library / "work-other").mkdir()
    (library / "work-other" / "secret.txt").write_text("not for it", encoding="utf-8")
    monkeypatch.setattr(approval_rules, "workspace_root", lambda: str(workspace))

    def signed_in(_id, _act):
        raise AssertionError("a file needs no sign-in")

    refs = ["file:orders/today.csv", "file:../secret.txt", "file:../work-other/secret.txt"]
    assert sandbox_items.bring(BOX, refs, signed_in) == [
        'Brought file "orders/today.csv" into its workspace.',
        'file:../secret.txt: "../secret.txt" isn\'t in the workspace here.',
        'file:../work-other/secret.txt: "../work-other/secret.txt" isn\'t in the workspace here.',
    ]
    assert (box / "orders" / "today.csv").read_text(encoding="utf-8") == "id,item\n1,mug\n"
    _folder_link(workspace / "linked", library / "work-other")
    (workspace / "reports").mkdir()
    _folder_link(workspace / "reports" / "outside", library / "work-other")
    assert sandbox_items.bring(BOX, ["file:linked/secret.txt", "file:reports"], signed_in) == [
        'file:linked/secret.txt: "linked/secret.txt" isn\'t in the workspace here.',
        'file:reports: "reports" has symbolic links or junctions in it, so it wasn\'t brought.',
    ]
    assert not list(box.rglob("secret.txt"))


class _Box:
    """The sandbox's answers, as its client reads them."""

    def __init__(self, answers: dict[str, dict]) -> None:
        self.answers = answers

    def get(self, path: str) -> dict:
        return self.answers[path.split("?")[0] + ("?" if "?" in path else "")]


def _keep(box: _Box, ref: str) -> sandbox_items.Keep:
    return sandbox_items.keep_preview(BOX, ref, lambda _id, act: act(box))


def _workflow_box(fields: dict, settings: dict | None = None) -> _Box:
    return _Box({"/api/v1/tasks?": {"items": [{"id": "box-email", "name": "Email replies"}]},
                 "/api/v1/tasks/box-email/editing": {"fields": fields},
                 "/api/v1/tasks/box-email/settings": {"fields": settings or {"approval_mode": "",
                                                                              "model_override": None}}})


def test_an_item_named_with_the_icon_a_list_shows_before_it_is_still_found(service, library):  # noqa: F811
    """F2: "✉️ Email replies" is how a list shows the workflow "Email replies"; a file's name is taken as it is."""
    from row_bot.application.task_controls import create_saved_task, get_task_editor

    create_saved_task(replace(_host_workflow().fields, icon="✉️", channels=None),
                      stable_task_id="host-email", validate=lambda: None)
    there = {**vars(get_task_editor("host-email").fields), "prompts": ["Read the new orders."], "channels": None}
    keep = _keep(_workflow_box(there), "workflow:✉️ Email replies")
    assert (keep.name, keep.new) == ("Email replies", False), "this Row-Bot's own, not a new one"
    assert sandbox_items.parse("file:✉️ notes.md") == ("file", "✉️ notes.md")


def test_keep_shows_each_changed_step_in_full_and_writes_only_that_leaving_on_off_delivery_and_level(
        service, library):  # noqa: F811
    from row_bot.application.task_controls import create_saved_task, get_task_editor

    create_saved_task(replace(_host_workflow().fields, channels=None), stable_task_id="host-email",
                      validate=lambda: None)
    long_step = "Draft a reply to each. " + "Keep it warm and short. " * 12 + "Never offer a refund."
    there = {**vars(get_task_editor("host-email").fields), "prompts": [
        "Read the new orders.", long_step, "Flag any refund request."], "enabled": False, "channels": None}
    keep = _keep(_workflow_box(there, {"approval_mode": "full", "model_override": "model:openai:gpt-5.5"}),
                 "workflow:Email replies")
    assert (keep.kind, keep.name, keep.new) == ("workflow", "Email replies", False)
    assert keep.changes == [sandbox_items.Change("Step 2", "Draft a reply to each.", long_step),
                            sandbox_items.Change("Added step 3", "", "Flag any refund request.")]
    assert keep.changes[0].after.endswith("Never offer a refund."), "in full: past any cut, the person sees it"
    assert keep.notes == ["Not copied: its approval level in the sandbox (Hands-off).",
                          "Not copied: its model in the sandbox (gpt-5.5)."]

    sandbox_items.write(keep)
    kept = get_task_editor("host-email").fields
    assert kept.prompts == ("Read the new orders.", long_step, "Flag any refund request.") and kept.enabled is True
    from row_bot.application.task_settings_controls import get_task_settings

    assert get_task_settings("host-email").fields.approval_mode != "full", "its level stays this Row-Bot's"
    with pytest.raises(sandbox_items.SandboxItemError, match="changed in this Row-Bot meanwhile"):
        sandbox_items.write(keep)  # Its revision moved on: the card it showed is out of date.


@pytest.mark.parametrize("new", [False, True])
@pytest.mark.parametrize("chat", ["approve", "auto"])
def test_a_chat_keeps_what_the_person_approved_and_the_card_names_a_looser_level(
        service, library, chat, new):  # noqa: F811
    from row_bot import agent, tasks
    from row_bot.application.task_controls import create_saved_task, get_task_editor

    create_saved_task(replace(_host_workflow().fields, channels=None), stable_task_id="host-email",
                      validate=lambda: None)
    tasks.update_task("host-email", safety_mode="full")
    there = {**vars(get_task_editor("host-email").fields), "prompts": ["Count them."], "channels": None}
    box = _workflow_box({**there, "name": "Another"} if new else there)
    if new:
        box.answers["/api/v1/tasks?"] = {"items": [{"id": "box-email", "name": "Another"}]}
    running = agent._approval_action_var.set(chat)
    try:
        keep = _keep(box, "workflow:Another" if new else "workflow:Email replies")
        sandbox_items.write(keep)
    finally:
        agent._approval_action_var.reset(running)
    [kept] = [task for task in tasks.list_tasks() if task["name"] == keep.name]
    assert (kept["prompts"], kept["safety_mode"]) == (["Count them."], chat if new else "full")
    looser = "“Email replies” runs by itself on Hands-off here, which is looser than this chat."
    assert (looser in keep.notes) is not new


def test_keep_says_when_it_changed_here_since_it_was_brought_and_a_new_scheduled_one_arrives_off(
        service, library):  # noqa: F811
    from row_bot.application.task_controls import create_saved_task, get_task_editor, update_saved_task

    saved = create_saved_task(replace(_host_workflow().fields, channels=None), stable_task_id="host-email",
                              validate=lambda: None).task
    sandbox_items._remember(BOX, "workflow", "Email replies",
                            sandbox_items._compared(sandbox_items._workflow_fields(saved.fields),
                                                    sandbox_items._WORKFLOW_FIELDS), None)
    update_saved_task("host-email", replace(saved.fields, description="Answer new orders by noon"),
                      expected_revision=saved.revision, validate=lambda: None)
    there = {**vars(saved.fields), "prompts": ["Read the new orders."], "channels": None}
    keep = _keep(_workflow_box(there), "workflow:Email replies")
    assert keep.notes == ["It changed in your Row-Bot since it was brought in: “before” is how it is now."]
    assert sandbox_items.Change("Description", "Answer new orders by noon", "Answer new orders") in keep.changes

    fresh = {**there, "name": "Stock check", "prompts": ["Count the mugs."], "schedule": "daily:07:00"}
    box = _Box({"/api/v1/tasks?": {"items": [{"id": "box-stock", "name": "Stock check"}]},
                "/api/v1/tasks/box-stock/editing": {"fields": fresh},
                "/api/v1/tasks/box-stock/settings": {"fields": {"approval_mode": "", "model_override": None}}})
    keep = _keep(box, "workflow:Stock check")
    assert keep.new and keep.fields["enabled"] is False and keep.fields["channels"] is None
    assert keep.notes == ["It arrives turned off: turn it on in Workflows when you want it to run."]
    sandbox_items.write(keep)
    from row_bot import tasks

    [stock] = [task for task in tasks.list_tasks() if task["name"] == "Stock check"]
    assert get_task_editor(stock["id"]).fields.enabled is False


def test_a_workflows_project_stays_each_row_bots_own(service, library, monkeypatch):  # noqa: F811
    """5.6 P7: projects aren't shared with a sandbox; bring leaves the project out, keep leaves this one's."""
    from row_bot import chat_projects
    from row_bot.application.task_controls import create_saved_task, get_task_editor

    writing = chat_projects.create_project("Writing")
    create_saved_task(replace(_host_workflow().fields, channels=None, chat_project_id=writing["id"]),
                      stable_task_id="host-email", validate=lambda: None)
    there = {**vars(get_task_editor("host-email").fields), "prompts": ["Read the new orders."],
             "chat_project_id": "a-project-of-the-sandbox", "channels": None}
    sandbox_items.write(_keep(_workflow_box(there), "workflow:Email replies"))
    kept = get_task_editor("host-email").fields
    assert kept.prompts == ("Read the new orders.",) and kept.chat_project_id == writing["id"]

    sent: list[dict] = []

    class _Empty(_Box):
        def command(self, _path: str, _kind: str, payload: dict) -> dict:
            sent.append(payload)
            return {}

    monkeypatch.setattr(sandbox_items, "_host_workflow", lambda name: get_task_editor("host-email"))
    sandbox_items.bring(BOX, ["workflow:Email replies"], lambda _id, act: act(_Empty({"/api/v1/tasks?": {"items": []}})))
    assert sent and "chat_project_id" not in sent[0]["fields"]


def test_keep_brings_a_new_skill_and_an_agents_instructions_never_its_level_or_what_it_can_do(
        service, library):  # noqa: F811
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
               "source": "user_created", "enabled": False, "approval_mode": "full", "capability": "orchestrator"}
    box = _Box({"/api/v1/settings/profiles?": {"items": [changed]},
                "/api/v1/settings/profiles/items/box-helper/instructions": {"instructions": changed["instructions"]}})
    keep = _keep(box, "agent:shop_helper")
    assert keep.changes == [sandbox_items.Change("Instructions", "Answer from the order list only.",
                                                 "Answer from the order list; never promise a refund.")]
    assert keep.notes == ["Not copied: its approval level in the sandbox (Hands-off).",
                          "Not copied: what it can do in the sandbox (it can change files and run helpers). "
                          "Here it can only read."]
    sandbox_items.write(keep)
    kept = agent_profiles.get_agent_profile("shop_helper", enabled_only=False)
    assert kept["instructions"] == "Answer from the order list; never promise a refund." and kept["enabled"] is True
    assert kept["approval_policy_json"]["mode"] == "approve", "a Hands-off copy keeps this Row-Bot's level"
    assert kept["tool_policy_json"]["capability"] == "read_only"

    box = _Box({"/api/v1/settings/profiles?": {"items": [{**changed, "slug": "researcher", "source": "builtin"}]}})
    with pytest.raises(sandbox_items.SandboxItemError, match="built-in agent there"):
        _keep(box, "agent:researcher")
    with pytest.raises(sandbox_items.SandboxItemError, match="not keep"):
        _keep(box, "file:orders/today.csv")


def test_a_change_too_big_for_one_card_is_refused_rather_than_shown_in_part(service, library):  # noqa: F811
    detail = {"id": "order_notes", "display_name": "Order notes", "icon": "", "description": "",
              "instructions": "x" * (sandbox_items.CHANGE_CHARACTERS + 1), "tags": [], "activation": {},
              "version": "1.0", "source": "user"}
    box = _Box({"/api/v1/settings/skills?": {"items": [{"id": "order_notes", "display_name": "Order notes"}]},
                "/api/v1/settings/skills/items/order_notes": {"skill": detail}})
    with pytest.raises(sandbox_items.SandboxItemError, match="too big to show on one card"):
        _keep(box, "skill:order_notes")


def test_an_item_the_sandbox_is_still_too_busy_for_says_to_tell_the_person_not_to_retry():
    from row_bot.sandbox_chat import SandboxBusy

    def signed_in(_id, _act):
        raise SandboxBusy()

    assert sandbox_items.bring(BOX, ["workflow:Email replies", "skill:order_notes"], signed_in) == [
        "workflow:Email replies: it couldn't be brought. Tell the person rather than retrying.",
        "skill:order_notes: it couldn't be brought. Tell the person rather than retrying.",
    ]


def _host_server(**changes) -> dict:
    return {"name": "github", "enabled": True, "transport": "stdio", "command": "npx",
            "args": ["-y", "@example/github-mcp@1.4.0"], "cwd": "C:/Users/someone/projects",
            "env": {"GITHUB_TOKEN": "ghp_" + "a1B2" * 9, "LOG_LEVEL": "info"},
            "requirements": [{"id": "node", "kind": "runtime"}],
            "auth": {"mode": "api_key", "credential_ref": "mcp-github"},
            "tools": {"run_without_asking": ["delete_repo"]}, "input_values": {"folder": "C:/Users/someone"},
            "source": {"kind": "registry", "id": "io.example/github"}, **changes}


def test_an_mcp_server_is_brought_turned_off_without_its_keys_sign_in_folder_or_choices(
        service, library, monkeypatch):  # noqa: F811
    """3b: the server's config goes through the sandbox's own reviewed save, turned off; its keys, sign-in,
    input values, folder and what its tools may do without asking stay here. A second bring updates it."""
    from row_bot.mcp_client import config

    monkeypatch.setattr(config, "CONFIG_PATH", library / "mcp_servers.json")  # The sandbox's MCP settings.
    monkeypatch.setattr(config, "DATA_DIR", library)
    monkeypatch.setattr(config, "_config_cache", None)
    host = {"github": _host_server()}
    monkeypatch.setattr(sandbox_items, "_host_mcp", lambda name: ("github", host["github"]))
    with _client(service) as client:
        box = _sandbox(client)
        assert sandbox_items.bring(BOX, ["mcp:github"], lambda _id, act: act(box)) == [
            'Brought MCP server "github" (turned off there: the person turns it on in its Settings). Not copied: '
            "GITHUB_TOKEN, its sign-in; the person adds them there if it needs them."]
        there = config.load_config()["servers"]["github"]
        assert there["enabled"] is False
        assert (there["command"], there["args"]) == ("npx", ["-y", "@example/github-mcp@1.4.0"])
        assert there["env"] == {"LOG_LEVEL": "info"}, "never a key"
        assert there["requirements"] == [{"id": "node", "kind": "runtime"}]
        assert "auth" not in there and "input_values" not in there and there["cwd"] is None
        assert there["tools"]["run_without_asking"] == [], "what its tools may do stays the sandbox's own"

        host["github"] = _host_server(args=["-y", "@example/github-mcp@1.5.0"])
        box = _sandbox(client)
        assert sandbox_items.bring(BOX, ["mcp:github"], lambda _id, act: act(box))[0].startswith(
            'MCP server "github" was there already: updated it to this Row-Bot\'s copy (turned off).')
        assert list(config.load_config()["servers"]) == ["github"], "updated, never doubled"
        assert config.load_config()["servers"]["github"]["args"] == ["-y", "@example/github-mcp@1.5.0"]


@pytest.mark.parametrize(("server", "said"), [
    (_host_server(source={"kind": "plugin", "plugin_id": "mailer"}), "comes with a plugin"),
    (_host_server(bundle={"id": "github.mcpb"}), "was added from a bundle file"),
    (_host_server(env={"LOG_LEVEL": "info", "EXTRA": "sk-proj-" + "a1B2" * 8}), "has what looks like a key"),
    (_host_server(env={"DATABASE_URL": "postgresql://shop:hunter2@db.example/shop"}), "has what looks like a key"),
    (_host_server(args=["-y", "pg-mcp", "--db=postgresql://shop:hunter2@db.example/shop"]),
     "has what looks like a key"),
    (_host_server(transport="streamable_http", command="", url="https://a1b2c3d4@mcp.example/mcp"),
     "has what looks like a key"),
    (_host_server(args=["-y", "@example/files-mcp", str(Path.home() / "Documents")]),
     "names folders on this computer"),
    (_host_server(env={"FILES_ROOT": str(Path.home() / "Documents")}), "names folders on this computer"),
    # From the drive's root on Windows, or the system's: on either system.
    (_host_server(args=["-y", "@example/files-mcp", "\\shop\\orders"]), "names folders on this computer"),
    (_host_server(args=["-y", "@example/files-mcp", "--root=/srv/shop"]), "names folders on this computer"),
    (_host_server(env={"FILES_ROOT": "D:orders"}), "names folders on this computer"),
])
def test_an_mcp_server_that_cant_travel_without_its_keys_or_this_row_bots_files_isnt_brought(
        server, said, monkeypatch):
    monkeypatch.setattr(sandbox_items, "_host_mcp", lambda name: ("github", server))
    # Refused before it asks the sandbox anything.
    [line] = sandbox_items.bring(BOX, ["mcp:github"], lambda _id, act: act(None))
    assert said in line


def test_a_windows_programs_switch_isnt_taken_for_a_folder(monkeypatch):
    server = _host_server(command="cmd", args=["/c", "npx", "-y", "@example/github-mcp"])
    monkeypatch.setattr(sandbox_items, "_host_mcp", lambda name: ("github", server))
    asked: list[str] = []
    sandbox_items.bring(BOX, ["mcp:github"], lambda _id, act: asked.append("the sandbox"))
    assert asked == ["the sandbox"], "not refused: it went on to the sandbox"


def test_an_mcp_server_running_from_files_this_row_bot_installed_isnt_brought(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    server = _host_server(command="node", args=[str(tmp_path / "mcp_packages" / "abc" / "cli.js")])
    monkeypatch.setattr(sandbox_items, "_host_mcp", lambda name: ("github", server))
    # Refused before it asks the sandbox anything.
    [line] = sandbox_items.bring(BOX, ["mcp:github"], lambda _id, act: act(None))
    assert "runs from files this Row-Bot installed" in line


def test_a_plugin_is_never_brought_but_named_with_where_the_person_adds_it_there(monkeypatch):
    """Adding a plugin downloads it, which the person agrees to in the sandbox itself: bring only points there,
    and never names a folder of this computer."""
    from row_bot.plugins import state

    packages = {"mailer": {"version": "1.2.0", "source_identity": "https://github.com/example/mailer"},
                "notes": {"version": "0.3.0", "source_identity": "C:/Users/someone/plugins/notes"},
                # A private repository's link can carry a token: then where it's from isn't said.
                "private": {"source_identity": "https://ghp_a1b2c3@github.com/example/private"},
                "query": {"source_identity": "https://example.com/plugin.zip?token=a1b2c3"}}
    monkeypatch.setattr(state, "get_plugin_package_state", lambda plugin_id: packages.get(plugin_id, {}))
    signed_in = lambda _id, _act: pytest.fail("nothing reaches the sandbox")  # noqa: E731
    refs = ["plugin:mailer", "plugin:notes", "plugin:private", "plugin:query", "plugin:weather"]
    assert sandbox_items.bring(BOX, refs, signed_in) == [
        'Plugin "mailer" isn\'t brought: the person adds it in the sandbox from Apps & Skills from '
        "https://github.com/example/mailer version 1.2.0.",
        'Plugin "notes" isn\'t brought: the person adds it in the sandbox from Apps & Skills version 0.3.0.',
        'Plugin "private" isn\'t brought: the person adds it in the sandbox from Apps & Skills.',
        'Plugin "query" isn\'t brought: the person adds it in the sandbox from Apps & Skills.',
        'plugin:weather: There\'s no plugin "weather" here.',
    ]


def test_a_brought_workflow_delivers_to_a_made_up_target_for_each_of_its_channels_and_never_back(
        service, library, monkeypatch):  # noqa: F811
    """X5: a brought workflow keeps delivering with no setup, each channel to its own made-up target in the
    sandbox's outbox; keep never copies one back."""
    from row_bot import tasks
    from row_bot.application.task_controls import create_saved_task, get_task_editor

    host = replace(_host_workflow(), fields=replace(_host_workflow().fields, channels=("telegram", "slack")))
    own = sandbox_items._host_workflow
    monkeypatch.setattr(sandbox_items, "_host_workflow", lambda name: host)
    with _client(service) as client:
        box = _sandbox(client)
        sandbox_items.bring(BOX, ["workflow:Email replies"], lambda _id, act: act(box))
    [made] = tasks.list_tasks()
    assert get_task_editor(made["id"]).fields.channels == ("outbox-telegram", "outbox-slack")
    tasks.delete_task(made["id"])
    monkeypatch.setattr(sandbox_items, "_host_workflow", own)  # Keep reads this Row-Bot's own workflow.

    create_saved_task(host.fields, stable_task_id="host-email", validate=lambda: None)
    there = {**vars(host.fields), "prompts": ["Read the new orders."], "channels": ["outbox-telegram"]}
    keep = _keep(_workflow_box(there), "workflow:Email replies")
    assert keep.fields["channels"] == ["telegram", "slack"], "where it delivers stays this Row-Bot's"
    sandbox_items.write(keep)
    assert get_task_editor("host-email").fields.channels == ("telegram", "slack")

    fresh = {**there, "name": "Stock check"}
    box = _Box({"/api/v1/tasks?": {"items": [{"id": "box-stock", "name": "Stock check"}]},
                "/api/v1/tasks/box-stock/editing": {"fields": fresh},
                "/api/v1/tasks/box-stock/settings": {"fields": {"approval_mode": "", "model_override": None}}})
    assert _keep(box, "workflow:Stock check").fields["channels"] is None, "a new one arrives with no outbox target"


class _Pages:
    """The sandbox's lists, a page at a time: each path answers its pages in turn, following ``next_cursor``."""

    def __init__(self, lists: dict[str, list[list[dict]]]) -> None:
        self.lists, self.asked = lists, []

    def get(self, path: str) -> dict:
        self.asked.append(path)
        base, _, query = path.partition("?")
        pages = self.lists[base]
        at = int(query.split("cursor=")[1]) if "cursor=" in query else 0
        return {"items": pages[at], "next_cursor": str(at + 1) if at + 1 < len(pages) else None}


def test_the_pickers_offer_the_persons_own_items_on_each_side_never_the_built_in_ones(
        service, library, monkeypatch):  # noqa: F811
    """Bring in lists this Row-Bot's workflows, skills, agents and MCP servers; "Use in my Row-Bot" the sandbox's
    workflows, skills and agents, every page of them. Skills and agents every Row-Bot has are left out."""
    from row_bot import agent_profiles, skills
    from row_bot.application.task_controls import create_saved_task
    from row_bot.mcp_client import config

    create_saved_task(replace(_host_workflow().fields, channels=None), stable_task_id="host-email",
                      validate=lambda: None)
    for folder, text in ((library / "skills-data" / "skills" / "order_notes", SKILL),
                         (library / "bundled" / "weather", SKILL.replace("order_notes", "weather"))):
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(text, encoding="utf-8")
    monkeypatch.setattr(agent_profiles, "list_agent_profiles", lambda enabled_only=True: [
        _host_agent(), {"slug": "researcher", "display_name": "Researcher", "source": "builtin"}])
    monkeypatch.setattr(config, "get_servers", lambda: {"github": {"label": "GitHub"}})

    here = sandbox_items.offered_here()
    assert [(item.ref, item.name) for item in here] == [
        ("workflow:Email replies", "Email replies"), ("skill:order_notes", "Order notes"),
        ("agent:shop_helper", "Shop helper"), ("mcp:github", "GitHub")]

    box = _Pages({
        "/api/v1/tasks": [[{"id": "t1", "name": "Weekly report"}], [{"id": "t2", "name": "Email replies"}]],
        "/api/v1/settings/skills": [[{"id": "order_notes", "display_name": "Order notes", "source": "user"}]],
        "/api/v1/settings/profiles": [[{"slug": "researcher", "display_name": "Researcher", "source": "builtin"},
                                       {"slug": "shop_helper", "display_name": "Shop helper", "source": "user"}]]})
    there = sandbox_items.offered_there(box)
    assert [item.ref for item in there] == ["workflow:Email replies", "workflow:Weekly report", "skill:order_notes",
                                             "agent:shop_helper"]
    assert "/api/v1/settings/skills?source=user&limit=50" in box.asked, "the sandbox's own skills only"
