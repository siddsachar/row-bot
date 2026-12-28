from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.helpers.stopped_clock import stop_clock


@pytest.fixture()
def evolution_env(tmp_path, reload_for_data_dir):
    data_dir = tmp_path / "row-bot-data"

    import row_bot.skills as skills
    import row_bot.insights as insights
    import row_bot.threads as threads
    import row_bot.evolution as evolution
    import row_bot.tools.row_bot_status_tool as status_tool

    (skills,) = reload_for_data_dir(data_dir, "row_bot.skills")
    (insights,) = reload_for_data_dir(data_dir, "row_bot.insights")
    (threads,) = reload_for_data_dir(data_dir, "row_bot.threads")
    (evolution,) = reload_for_data_dir(data_dir, "row_bot.evolution")
    (status_tool,) = reload_for_data_dir(data_dir, "row_bot.tools.row_bot_status_tool")
    skills.load_skills()

    return SimpleNamespace(
        data_dir=data_dir,
        skills=skills,
        insights=insights,
        threads=threads,
        evolution=evolution,
        status_tool=status_tool,
    )


def test_a_save_that_stops_halfway_leaves_the_store_as_it_was(evolution_env, monkeypatch):
    """The store is written beside itself and swapped in whole: a read meanwhile, or after a write that
    stopped, sees the old store, never a part of the new one (an empty store, a 500 in the client)."""
    ev = evolution_env.evolution
    proposal = ev.create_proposal(
        insight_ids=["ins_test"], proposal_type="investigate", title="Investigate a flaky workflow",
        rationale="Needs diagnosis.", risk="low", confidence=0.8, payload={"prompt": "Look into this"},
        preview={"draft_prompt": "Look into this"}, verification_plan="Open a draft and review.",
    )
    real_write = Path.write_text

    def stops_halfway(self, text, *args, **kwargs):
        real_write(self, text[: len(text) // 2], *args, **kwargs)
        raise OSError("disk went away")

    with monkeypatch.context() as patch, pytest.raises(OSError):
        patch.setattr(Path, "write_text", stops_halfway)
        ev.update_proposal_status(proposal["id"], "approved")

    assert ev.get_proposal(proposal["id"])["status"] == "ready"
    assert [path.name for path in ev._store_path().parent.iterdir() if path.name.endswith(".part")] == []


def test_proposal_persistence_status_transitions_and_category_mapping(evolution_env):
    ev = evolution_env.evolution

    expected = {
        "error_pattern": ["investigate", "send_feedback"],
        "skill_proposal": ["investigate"],
        "tool_config": ["investigate", "send_feedback"],
        "knowledge_quality": ["investigate"],
        "usage_pattern": ["investigate"],
        "system_health": ["send_feedback", "investigate"],
    }
    for category, proposal_types in expected.items():
        assert ev.proposal_types_for_insight({"category": category}) == proposal_types

    skill_insight = {
        "category": "skill_proposal",
        "title": "Repeated export review",
        "body": "The user repeatedly asks for export review before sharing.",
        "suggestion": "Create a reusable export-review workflow.",
        "skill_draft": {
            "name": "export_review",
            "display_name": "Export Review",
            "description": "Review generated exports before sharing.",
            "instructions": "When reviewing an export, check audience, destination, private data, formatting, and user intent before sharing.",
        },
    }
    assert ev.proposal_types_for_insight(skill_insight) == ["create_skill", "patch_skill"]

    proposal = ev.create_proposal(
        insight_ids=["ins_test"],
        proposal_type="investigate",
        title="Investigate a flaky workflow",
        rationale="Needs diagnosis before mutation.",
        risk="low",
        confidence=0.8,
        payload={"prompt": "Look into this"},
        preview={"draft_prompt": "Look into this"},
        verification_plan="Open a draft and review.",
    )

    assert proposal["status"] == "ready"
    assert ev.get_proposal(proposal["id"])["title"] == "Investigate a flaky workflow"
    assert ev.update_proposal_status(proposal["id"], "approved")
    assert ev.get_proposal(proposal["id"])["status"] == "approved"
    ev.reject_proposal(proposal["id"], "Too vague")
    assert ev.get_proposal(proposal["id"])["status"] == "rejected"
    assert ev.list_rejected_proposals(limit=1)[0]["reason"] == "Too vague"


def test_investigate_creates_thread_with_durable_draft(evolution_env):
    insights = evolution_env.insights
    threads = evolution_env.threads
    ev = evolution_env.evolution

    insight = insights.add_insight(
        category="system_health",
        severity="warning",
        title="Status panel failed to refresh",
        body="The panel did not update after a background run.",
        suggestion="Investigate the refresh path.",
    )

    created = ev.create_investigation_thread_from_insight(insight)
    draft = threads.load_thread_draft(created["thread_id"])

    assert draft is not None
    assert "Status panel failed to refresh" in draft["text"]
    assert draft["source"] == "insight_investigate"


def test_ensure_proposals_does_not_regenerate_after_terminal_actions(evolution_env):
    insights = evolution_env.insights
    ev = evolution_env.evolution

    insight = insights.add_insight(
        category="system_health",
        severity="warning",
        title="Provider discovery failed",
        body="The provider catalog failed to list models.",
        suggestion="Investigate and prepare feedback.",
    )

    proposals = ev.ensure_proposals_for_insight(insight)
    original_ids = {proposal["id"] for proposal in proposals}
    assert {proposal["proposal_type"] for proposal in proposals} == {"send_feedback", "investigate"}

    for proposal in list(proposals):
        result = ev.apply_proposal(
            proposal["id"],
            require_approval=False,
            approved_by_user=True,
        )
        assert result["ok"] is True

    after = ev.ensure_proposals_for_insight(insight)
    assert {proposal["id"] for proposal in after} == original_ids
    assert {proposal["status"] for proposal in after} == {"applied"}


def test_display_proposals_collapse_old_ready_duplicates_after_apply(evolution_env):
    ev = evolution_env.evolution

    insight = {
        "id": "ins_duplicate_display",
        "category": "system_health",
        "severity": "warning",
        "title": "xAI provider cannot list models",
        "body": "Provider model discovery fails with HTTP 403.",
        "suggestion": "Verify API key permissions.",
        "confidence": 0.7,
    }
    proposals = ev.map_insight_to_proposals(insight)
    investigate = next(item for item in proposals if item["proposal_type"] == "investigate")
    feedback = next(item for item in proposals if item["proposal_type"] == "send_feedback")
    ev.apply_proposal(investigate["id"], require_approval=False, approved_by_user=True)
    ev.apply_proposal(feedback["id"], require_approval=False, approved_by_user=True)
    ev.map_insight_to_proposals(insight, only_types={"investigate", "send_feedback"})

    display = ev.list_display_proposals_for_insight(insight)

    assert len(display) == 2
    assert {proposal["proposal_type"] for proposal in display} == {"send_feedback", "investigate"}
    assert {proposal["status"] for proposal in display} == {"applied"}


def test_legacy_system_skill_proposal_is_hidden_and_does_not_block_safe_generation(evolution_env):
    ev = evolution_env.evolution

    stale_tasks = {
        "id": "ins_legacy_stale_tasks",
        "category": "skill_proposal",
        "severity": "warning",
        "title": "Enabled tasks appear stale or duplicated",
        "body": "Several enabled tasks have not run recently, have never run, or appear duplicated test tasks.",
        "suggestion": "Run a task hygiene pass and verify schedules for enabled tasks.",
        "skill_draft": {
            "name": "enabled_tasks_appear_stale_or_duplicated",
            "display_name": "Enabled tasks appear stale or duplicated",
            "description": "Review stale enabled tasks.",
            "instructions": "Run a task hygiene pass: disable or archive old test automations, rename duplicates, and verify schedules for enabled tasks that have not run in over 30 days.",
        },
        "confidence": 0.72,
    }
    stale_skill = ev.create_proposal(
        insight_ids=[stale_tasks["id"]],
        proposal_type="create_skill",
        title="Create skill: Enabled tasks appear stale or duplicated",
        rationale="Legacy bad proposal.",
        risk="low",
        confidence=0.72,
        payload={
            "name": "enabled_tasks_appear_stale_or_duplicated",
            "display_name": "Enabled tasks appear stale or duplicated",
            "icon": "sparkles",
            "description": "Several enabled tasks have not run recently.",
            "instructions": "Run a task hygiene pass: disable or archive old test automations, rename duplicates, and verify schedules for enabled tasks that have not run in over 30 days.",
            "tags": ["self-improvement"],
            "enabled": True,
            "version": "1.0",
        },
        preview={},
        verification_plan="Legacy.",
    )

    assert ev.list_display_proposals_for_insight(stale_tasks) == []
    result = ev.apply_proposal(stale_skill["id"], require_approval=False, approved_by_user=True)
    assert result["ok"] is False
    assert "obsolete" in result["message"]

    regenerated = ev.ensure_proposals_for_insight(stale_tasks)

    assert {proposal["proposal_type"] for proposal in regenerated} == {"send_feedback", "investigate"}
    assert "create_skill" not in {proposal["proposal_type"] for proposal in regenerated}


def test_system_maintenance_insight_does_not_become_skill_proposal(evolution_env):
    insights = evolution_env.insights
    ev = evolution_env.evolution

    stale_tasks = {
        "category": "skill_proposal",
        "severity": "warning",
        "title": "Enabled tasks appear stale or duplicated",
        "body": "Several enabled tasks have not run recently, have never run, or appear duplicated test tasks.",
        "suggestion": "Run a task hygiene pass and verify schedules for enabled tasks.",
        "skill_draft": {
            "name": "enabled_tasks_appear_stale_or_duplicated",
            "display_name": "Enabled tasks appear stale or duplicated",
            "description": "Review stale enabled tasks.",
            "instructions": "Run a task hygiene pass: disable or archive old test automations, rename duplicates, and verify schedules for enabled tasks that have not run in over 30 days.",
        },
    }

    normalized = ev.normalize_insight_for_evolution(stale_tasks)
    assert normalized["category"] == "system_health"
    assert normalized["skill_draft"] is None
    assert ev.proposal_types_for_insight(stale_tasks) == ["send_feedback", "investigate"]

    added = insights.add_insight(**stale_tasks)
    assert added["category"] == "system_health"
    assert added["skill_draft"] is None
    linked = ev.list_proposals_for_insight(added["id"], include_terminal=True)
    assert {proposal["proposal_type"] for proposal in linked} == {"send_feedback", "investigate"}


def test_a_user_workflow_is_not_taken_for_system_maintenance_by_a_word_inside_another(evolution_env):
    """#632: the blocked terms matched inside words, so "log" stopped a blog workflow and "model" a data model one.
    Whole words and phrases about Row-Bot's own parts still block."""
    ev = evolution_env.evolution

    def insight(title: str, body: str) -> dict:
        return {
            "category": "skill_proposal", "severity": "info", "title": title,
            "body": f"The user repeatedly asks for this workflow. {body}",
            "suggestion": "Save the steps as a skill.",
            "skill_draft": {"name": "weekly_blog_digest", "display_name": title, "description": body,
                            "instructions": "Gather the week's notes, draft the post in the person's voice, list "
                                            "three headline options and a short summary for sharing."},
        }

    blog = insight("Weekly blog digest", "Drafts the weekly blog post and its dialogue-style summary.")
    data = insight("Customer data modelling notes", "Turns workshop notes into a technology brief.")
    for kept in (blog, data):
        assert ev.is_skill_evolution_candidate(kept), kept["title"]
        assert "create_skill" in ev.proposal_types_for_insight(kept)
    for phrase in ("keyring", "status-bar", "model picker", "knowledge graph"):
        blocked = insight("Weekly blog digest", f"Check the {phrase} before drafting.")
        assert not ev.is_skill_evolution_candidate(blocked), phrase


def _workflow_insight(category: str, title: str, body: str, instructions: str, evidence: tuple[str, ...] = ()) -> dict:
    return {
        "category": category, "severity": "info", "title": title, "body": body, "evidence": list(evidence),
        "suggestion": "Save the steps as a skill.",
        "skill_draft": {"name": "proposed_skill", "display_name": title, "description": body,
                        "instructions": instructions},
    }


@pytest.mark.parametrize("category", ["skill_proposal", "usage_pattern"])
@pytest.mark.parametrize(("title", "body", "instructions"), [
    ("Microsoft 365 device inventory",
     "The user repeatedly asks for a Microsoft 365 device inventory through the admin tool and its integration.",
     "Query Microsoft Graph for managed devices and flag any that failed compliance. Retry once after an error."),
    ("Endpoint tooling rollout",
     "The user often prepares endpoint tooling rollouts: packages, configuration profiles and a pilot group.",
     "List the tools in scope, check each configuration, and draft the rollout plan and the rollback steps."),
    ("Scheduled task audit on servers",
     "The user repeatedly asks which scheduled tasks on their servers have not run or failed.",
     "List scheduled tasks that have never run in the last 30 days and draft a summary for the workflow's owner."),
    ("Weekly automation report",
     "The user repeatedly asks for a report of their company's automations, failures by system and provider.",
     "Read the run logs, count errors and timeouts, and draft the weekly summary with the slow jobs first."),
    ("Unused licence check",
     "The user often asks for unused licences, read through their Microsoft 365 MCP server.",
     "List users and licences. If the MCP server times out, use the portal's export. Draft the reclaim list."),
])
def test_it_and_automation_workflows_become_skill_proposals(evolution_env, category, title, body, instructions):
    """#632: the everyday words of IT and automation work don't make a workflow Row-Bot's own maintenance."""
    ev = evolution_env.evolution
    insight = _workflow_insight(category, title, body, instructions)

    assert "create_skill" in ev.proposal_types_for_insight(insight)
    assert ev.normalize_insight_for_evolution(insight)["skill_draft"] is not None


@pytest.mark.parametrize("category", ["skill_proposal", "usage_pattern"])
@pytest.mark.parametrize(("title", "body", "evidence"), [
    ("xAI provider cannot list models", "Provider model discovery fails with HTTP 403.", ()),
    ("OpenRouter provider returns errors", "Calls to the OpenRouter provider fail while drafting.", ()),
    ("MCP server keeps disconnecting", "The filesystem MCP server disconnects during research.", ()),
    ("Shell tool times out", "Commands in the user's review workflow stop after 120 s.", ()),
    ("Home status-bar refresh is slow", "The refresh takes 900 ms on every update.", ()),
    ("Keyring access fails", "Saved keys can't be read at launch.", ()),
    ("Knowledge graph has stale entities", "Many entities have no relations.", ()),
    ("Startup takes 14 seconds", "The app is slow to open during the user's morning planning.",
     ("[2026-12-10T08:00] WARNING: startup took 14.2s",)),
    ("Database is locked", "Saving a chat stops now and then in this workflow.",
     ("[2026-12-10T08:00] [memory] ERROR: database is locked",)),
    ("Duplicated automations", "Two of the user's automations look the same, seen while planning.",
     ("Weekly digest: enabled=True, last_run=never, status=never_run",)),
])
def test_row_bots_own_maintenance_never_becomes_a_skill_proposal(evolution_env, category, title, body, evidence):
    """#632: however it is filed, and even with a whole skill drafted, Row-Bot's own upkeep is held back."""
    ev = evolution_env.evolution
    insight = _workflow_insight(
        category, title, body,
        "Follow this workflow each time: check the state, fix what is wrong, verify it and report the result.",
        evidence)

    assert ev.proposal_types_for_insight(insight) == ["send_feedback", "investigate"]
    normalized = ev.normalize_insight_for_evolution(insight)
    assert (normalized["category"], normalized["skill_draft"]) == ("system_health", None)


def test_create_skill_proposal_requires_apply_before_mutation(evolution_env):
    ev = evolution_env.evolution
    skills = evolution_env.skills

    proposal = ev.build_create_skill_proposal(
        {
            "name": "controlled_alpha_workflow",
            "display_name": "Controlled Alpha Workflow",
            "icon": "sparkles",
            "description": "A test workflow created through proposals.",
            "instructions": "When asked for alpha workflow, gather inputs and summarize next steps.",
            "tags": ["test"],
        },
        rationale="Test proposal path.",
    )

    assert skills.get_skill("controlled_alpha_workflow") is None
    result = ev.apply_proposal(
        proposal["id"],
        require_approval=False,
        approved_by_user=True,
    )

    assert result["ok"] is True
    assert skills.get_skill("controlled_alpha_workflow") is not None
    run = ev.list_action_runs(proposal_id=proposal["id"])[0]
    assert run["approved_by_user"] is True
    assert run["result"] == "success"


def test_a_skill_drafted_in_chat_that_names_its_tools_is_saved(evolution_env):
    ev = evolution_env.evolution
    skills = evolution_env.skills

    # The skill guidance asks for the tools a workflow uses; naming them, or what to do when a step failed,
    # doesn't make a person's own workflow "system maintenance".
    proposal = ev.build_create_skill_proposal(
        {
            "name": "weekly_bread_order",
            "display_name": "Weekly bread order",
            "icon": "sparkles",
            "description": "Send the weekly bread order to the bakery.",
            "instructions": (
                "Use the mail tool to send the order to the bakery's order address. "
                "If sending failed, say so and offer to try again; never report it as sent."
            ),
            "tags": ["orders"],
        },
        rationale="Requested through row_bot_create_skill.",
    )

    result = ev.apply_proposal(proposal["id"], require_approval=False, approved_by_user=True)

    assert result["ok"] is True, result["message"]
    assert skills.get_skill("weekly_bread_order") is not None


def test_a_review_only_proposal_is_never_marked_applied(evolution_env):
    """B124: a kind Row-Bot can't carry out (here the skill-overlap review)
    stays a proposal: applying it changes nothing and says so."""
    ev = evolution_env.evolution
    proposal = ev.create_proposal(
        insight_ids=[],
        proposal_type="consolidate_skills",
        title="Review overlap: Alpha and Beta",
        rationale="Two manual skills overlap.",
        payload={"skill_names": ["alpha_skill", "beta_skill"], "score": 0.8},
    )

    result = ev.apply_proposal(proposal["id"], require_approval=False, approved_by_user=True)

    assert result["ok"] is False and result["draft_only"] is True
    assert ev.get_proposal(proposal["id"])["status"] == proposal["status"]
    assert ev.list_action_runs(proposal_id=proposal["id"]) == []


def test_insights_remember_the_model_they_were_found_with(evolution_env):
    """B124: an insight keeps the chat model in use when it was found (and
    last seen again), so Insights can say when it may be out of date."""
    insights = evolution_env.insights
    first = insights.add_insight(
        category="system_health", title="Context fills after one message",
        body="The default model has a small context.", found_with_model="qwen3.8:27b",
    )
    assert first["found_with_model"] == "qwen3.8:27b"
    again = insights.add_insight(
        category="system_health", title="Context fills after one message",
        body="Seen again.", found_with_model="gpt-5.6-sol",
    )
    saved = insights.get_insight_by_id(first["id"])
    assert again["id"] == first["id"]
    assert saved["found_with_model"] == "gpt-5.6-sol"
    assert saved["seen_at"] >= saved["created"]


def test_patch_skill_proposal_uses_bounded_diff_backup_and_rollback_ref(evolution_env):
    ev = evolution_env.evolution
    skills = evolution_env.skills

    skills.create_skill(
        name="patchable_controlled_skill",
        display_name="Patchable Controlled Skill",
        icon="wrench",
        description="Patch target.",
        instructions="Step 1: Do the original thing.",
        enabled=True,
    )

    proposal = ev.build_patch_skill_proposal(
        target_skill="patchable_controlled_skill",
        updated_instructions="Step 1: Do the original thing.\nStep 2: Record the validation result.",
        reason="Add validation guidance.",
    )

    assert proposal["preview"]["bounded"] is True
    assert "Step 2" in proposal["preview"]["diff"]

    result = ev.apply_proposal(
        proposal["id"],
        require_approval=False,
        approved_by_user=True,
    )

    assert result["ok"] is True
    run = ev.list_action_runs(proposal_id=proposal["id"])[0]
    assert run["rollback_ref"]
    assert "Step 2" in skills.get_skill("patchable_controlled_skill").instructions


@pytest.mark.parametrize("saved_by_older_version", [False, True])
@pytest.mark.parametrize("edited", ["before the card", "while the card waits"])
def test_a_skill_patch_written_before_a_hand_edit_changes_nothing(evolution_env, monkeypatch, edited,
                                                                 saved_by_older_version):
    ev, skills = evolution_env.evolution, evolution_env.skills
    skills.create_skill(name="edited_skill", display_name="Edited skill", icon="wrench", description="Target.",
                        instructions="Step 1: Do it.", enabled=True)
    proposal = ev.build_patch_skill_proposal(target_skill="edited_skill", reason="Add a check.",
                                             updated_instructions="Step 1: Do it.\nStep 2: Check it.")
    if saved_by_older_version:
        store = ev._load_store()
        for item in store["proposals"]:
            item["payload"].pop("written_for")
        ev._save_store(store)
    cards = []

    def edit():
        skills.update_skill("edited_skill", instructions="Step 1: Do it by hand.")

    def approve(card, **_):
        cards.append(card)
        edit()

    monkeypatch.setattr(ev, "gate_action", approve)
    if edited == "before the card":
        edit()

    result = ev.apply_proposal(proposal["id"])

    assert len(cards) == (edited == "while the card waits")
    assert result["ok"] is False and "was edited after this change was written" in result["message"]
    assert skills.get_skill("edited_skill").instructions.strip() == "Step 1: Do it by hand."


def test_send_feedback_redacts_and_saves_local_markdown(evolution_env):
    ev = evolution_env.evolution
    from row_bot.brand import APP_SUPPORT_URL

    draft = ev.build_feedback_draft(
        title="Token leaked in D:\\Users\\Alice\\project",
        summary="Failure used token=sk-abcdefghijklmnopqrstuvwxyz and alice@example.com",
    )

    assert "sk-" not in draft["body"]
    assert "alice@example.com" not in draft["body"]
    assert "D:\\Users\\Alice" not in draft["title"]

    built = ev.build_send_feedback_proposal(title="Plain feedback", summary="Prepare a report.")
    assert built["risk"] == "low"

    proposal = ev.create_proposal(
        insight_ids=[],
        proposal_type="send_feedback",
        title=f"Send feedback: {draft['title']}",
        rationale="Test feedback fallback.",
        risk="medium",
        confidence=0.7,
        payload={"feedback_draft": draft},
        preview={"feedback_draft": draft},
        verification_plan="Review redaction, then save local markdown.",
    )
    result = ev.apply_proposal(
        proposal["id"],
        require_approval=False,
        approved_by_user=True,
    )

    assert result["ok"] is True
    refs = result["action_run"]["result_refs"]
    report_path = refs[0]
    assert refs[1] == APP_SUPPORT_URL
    assert report_path.endswith(".md")
    assert "feedback_reports" in report_path
    assert "sk-" not in open(report_path, encoding="utf-8").read()


def test_two_feedback_reports_with_one_title_in_the_same_second_are_both_kept(evolution_env, monkeypatch):
    ev = evolution_env.evolution
    stop_clock(monkeypatch, ev)

    reports = [Path(ev.write_local_feedback_report({"title": "Export fails", "body": body}))
               for body in ("It stops at page 2.", "It stops at page 9.")]

    assert [report.suffix for report in reports] == [".md", ".md"]
    assert "page 2" in reports[0].read_text(encoding="utf-8") and "page 9" in reports[1].read_text(encoding="utf-8")


def test_send_feedback_ignores_stale_github_payload_and_returns_contact_url(evolution_env):
    ev = evolution_env.evolution
    from row_bot.brand import APP_SUPPORT_URL

    draft = ev.build_feedback_draft(
        title="Contact page smoke",
        summary="Prepare a redacted feedback report from a controlled proposal.",
    )
    proposal = ev.create_proposal(
        insight_ids=[],
        proposal_type="send_feedback",
        title=f"Send feedback: {draft['title']}",
        rationale="Test send feedback path.",
        risk="medium",
        confidence=0.7,
        payload={"feedback_draft": draft, "github": True},
        preview={"feedback_draft": draft},
        verification_plan="Review redaction, then save locally or open the contact page.",
    )

    result = ev.apply_proposal(
        proposal["id"],
        require_approval=False,
        approved_by_user=True,
    )

    assert result["ok"] is True
    refs = result["action_run"]["result_refs"]
    assert refs[0].endswith(".md")
    assert refs[1] == APP_SUPPORT_URL
    assert "github.com" not in "\n".join(refs)


def test_legacy_report_issue_records_load_as_send_feedback(evolution_env):
    ev = evolution_env.evolution
    from row_bot.brand import APP_SUPPORT_URL

    store_path = evolution_env.data_dir / "controlled_evolution.json"
    draft = {"title": "Legacy report", "body": "A redacted legacy body."}
    store_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.write_text(
        json.dumps(
            {
                "proposals": [
                    {
                        "id": "proposal_legacy_feedback",
                        "insight_ids": [],
                        "proposal_type": "report_issue",
                        "title": "Report issue: Legacy report",
                        "rationale": "Legacy record.",
                        "risk": "medium",
                        "confidence": 0.7,
                        "payload": {"issue_draft": draft, "github": True},
                        "preview": {"issue_draft": draft, "github": True},
                        "verification_plan": "Legacy plan.",
                        "status": "ready",
                        "created_at": "2026-01-01T00:00:00+00:00",
                        "updated_at": "2026-01-01T00:00:00+00:00",
                    }
                ],
                "action_runs": [],
                "rejected_proposals": [],
                "outcomes": [],
                "curator_reports": [],
                "meta": {"schema_version": 1},
            }
        ),
        encoding="utf-8",
    )

    proposal = ev.get_proposal("proposal_legacy_feedback")
    assert proposal["proposal_type"] == "send_feedback"
    assert proposal["title"] == "Send feedback: Legacy report"
    assert proposal["payload"] == {"feedback_draft": draft}
    assert proposal["preview"]["contact_url"] == APP_SUPPORT_URL
    result = ev.apply_proposal(
        proposal["id"],
        require_approval=False,
        approved_by_user=True,
    )
    assert result["ok"] is True
    assert result["action_run"]["result_refs"][1] == APP_SUPPORT_URL


def test_rejection_memory_influences_future_similar_proposals(evolution_env):
    ev = evolution_env.evolution

    first = ev.create_proposal(
        insight_ids=["ins_repeat"],
        proposal_type="create_skill",
        title="Create skill: Repeated Export Cleanup",
        rationale="Seems reusable.",
        risk="low",
        confidence=0.8,
        payload={
            "name": "repeated_export_cleanup",
            "display_name": "Repeated Export Cleanup",
            "icon": "sparkles",
            "description": "Export cleanup.",
            "instructions": "Clean exports consistently.",
            "tags": [],
            "enabled": True,
            "version": "1.0",
        },
        preview={},
        verification_plan="Validate metadata.",
    )
    ev.reject_proposal(first["id"], "Too specific for a reusable skill")

    second = ev.create_proposal(
        insight_ids=["ins_repeat"],
        proposal_type="create_skill",
        title="Create skill: Repeated Export Cleanup",
        rationale="Seems reusable again.",
        risk="low",
        confidence=0.8,
        payload={
            "name": "repeated_export_cleanup_v2",
            "display_name": "Repeated Export Cleanup",
            "icon": "sparkles",
            "description": "Export cleanup.",
            "instructions": "Clean exports consistently with a broader scope.",
            "tags": [],
            "enabled": True,
            "version": "1.0",
        },
        preview={},
        verification_plan="Validate metadata.",
        dedupe=False,
    )

    assert second["confidence"] <= 0.45
    assert second["preview"]["previous_rejection"]["reason"] == "Too specific for a reusable skill"
    assert "Previous similar proposal was rejected" in second["rationale"]


def test_curator_dry_run_generates_report_and_does_not_mutate_skills(evolution_env):
    ev = evolution_env.evolution
    skills = evolution_env.skills

    before_names = {skill.name for skill in skills.get_all_skills()}
    skills.create_skill(
        name="curator_overlap_one",
        display_name="Curator Overlap One",
        icon="one",
        description="Review pull request checklists.",
        instructions="Review pull request checklists, tests, risks, and release notes.",
        enabled=True,
    )
    skills.create_skill(
        name="curator_overlap_two",
        display_name="Curator Overlap Two",
        icon="two",
        description="Review pull request checklists.",
        instructions="Review pull request checklists, tests, risks, and release notes before merge.",
        enabled=True,
    )
    after_create_names = {skill.name for skill in skills.get_all_skills()}

    report = ev.review_skill_library_dry_run(create_proposals=True)

    assert report["mutated_skills"] == []
    assert report["summary"]["manual_skill_count"] >= 2
    assert {skill.name for skill in skills.get_all_skills()} == after_create_names
    assert before_names < after_create_names
    assert ev.list_curator_reports(limit=1)[0]["id"] == report["id"]


def test_row_bot_status_exposes_evolution_and_proposal_tools(evolution_env):
    status = evolution_env.status_tool
    skills = evolution_env.skills

    output = status._create_skill(
        name="status_tool_proposed_skill",
        display_name="Status Tool Proposed Skill",
        icon="sparkles",
        description="Created as a proposal.",
        instructions="Use proposals before skill mutation.",
        tags="test",
    )
    assert "Skill creation proposal created:" in output
    assert skills.get_skill("status_tool_proposed_skill") is None
    assert "**Controlled Self-Evolution**" in status._query_evolution()

    tool_names = {tool.name for tool in status.RowBotStatusTool().as_langchain_tools()}
    assert {"row_bot_proposal", "row_bot_send_feedback", "row_bot_review_skill_library"} <= tool_names


def test_applying_a_skill_in_chat_asks_with_the_approval_card(evolution_env, monkeypatch):
    # In Ask, applying a proposal pauses the run for the person's approval (a LangGraph interrupt). The tool must
    # let that pause through, not answer "Failed to apply proposal", or the card never shows and nothing is saved.
    from langgraph.errors import GraphInterrupt

    status = evolution_env.status_tool
    output = status._create_skill(
        name="weekly_bread_order",
        display_name="Weekly bread order",
        icon="sparkles",
        description="Send the weekly bread order to the bakery.",
        instructions="Use the mail tool to send the order to the bakery's order address.",
    )
    proposal_id = output.split("Skill creation proposal created: ", 1)[1].split()[0]
    asked = []

    def ask(payload, **_kwargs):
        asked.append(payload)
        raise GraphInterrupt(())

    monkeypatch.setattr(evolution_env.evolution, "gate_action", ask)
    apply_tool = next(tool for tool in status.RowBotStatusTool().as_langchain_tools()
                      if tool.name == "row_bot_proposal")

    with pytest.raises(GraphInterrupt):
        apply_tool.func(action="apply", proposal_id=proposal_id)

    assert asked and asked[0]["tool"] == "row_bot_apply_proposal"
    # The card reads as words, never as the proposal's data (F10).
    assert asked[0]["description"] == (
        "Adds the skill “Weekly bread order”: Send the weekly bread order to the bakery.\n"
        "It's turned on as soon as it's added.\n\n"
        "Its instructions:\nUse the mail tool to send the order to the bakery's order address.")
    assert evolution_env.skills.get_skill("weekly_bread_order") is None  # saved only once the person says yes


def test_applying_a_long_skill_that_overlaps_says_so_and_that_its_instructions_are_cut(evolution_env, monkeypatch):
    """F10: what a reviewer weighs before adding a skill stays on the card: what it duplicates, that it starts
    at once, and that the instructions shown are the first part only."""
    from langgraph.errors import GraphInterrupt

    evolution_env.skills.create_skill(
        name="bakery_orders", display_name="Bakery orders", icon="sparkles",
        description="Send the weekly bread order to the bakery.", instructions="Send the bread order.")
    status = evolution_env.status_tool
    output = status._create_skill(
        name="weekly_bread_order", display_name="Weekly bread order", icon="sparkles",
        description="Send the weekly bread order to the bakery.",
        instructions="Use the mail tool to send the order to the bakery's order address. " * 30)
    proposal_id = output.split("Skill creation proposal created: ", 1)[1].split()[0]
    asked = []

    def ask(payload, **_kwargs):
        asked.append(payload)
        raise GraphInterrupt(())

    monkeypatch.setattr(evolution_env.evolution, "gate_action", ask)
    apply_tool = next(tool for tool in status.RowBotStatusTool().as_langchain_tools()
                      if tool.name == "row_bot_proposal")
    with pytest.raises(GraphInterrupt):
        apply_tool.func(action="apply", proposal_id=proposal_id)

    lines = asked[0]["description"].split("\n")
    assert lines[1:3] == ["It overlaps: Bakery orders.", "It's turned on as soon as it's added."]
    assert lines[-1].endswith("tokens in all)") and "… (the first 1,200 characters; about " in lines[-1]
