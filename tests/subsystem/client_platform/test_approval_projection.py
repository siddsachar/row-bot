"""Conversation approval context is useful without exposing raw arguments."""

from __future__ import annotations

import json

from row_bot.application.approval_projection import project_approval_context


def test_approval_context_is_bounded_allowlisted_and_trace_correlated():
    private = "C:/private/secret.txt"
    projected = project_approval_context({
        "__interrupt_id": "interrupt-1",
        "tool": "workspace_read_file",
        "description": "Read a reviewed local resource.",
        "risk_class": "low",
        "scope": "One local read.",
        "args": {"limit": 3, "path": private, "token": "secret"},
    })
    assert projected == {
        "action_label": "workspace_read_file",
        "reason": "Read a reviewed local resource.",
        "risk_class": "low",
        "scope": "One local read.",
        "safe_argument_summary": '{"limit":3}',
        "requesting_trace_id": "interrupt-1",
    }
    assert private not in json.dumps(projected)
    assert "secret" not in json.dumps(projected)


def test_approval_context_has_truthful_unknown_risk_and_multi_action_scope():
    projected = project_approval_context([
        {"tool": "fixture", "args": {"unsafe": "hidden"}},
        {"tool": "second"},
    ])
    assert projected["risk_class"] == "unknown"
    assert projected["scope"] == "2 requested actions will be resolved together."
    assert projected["safe_argument_summary"] == ""


def test_one_yes_for_several_actions_names_every_one_of_them():
    projected = project_approval_context([
        {"tool": "run_command", "description": "Run shell command: npm test", "args": {"command": "npm test"}},
        {"tool": "workspace_delete_file", "description": "Delete file: 'notes.txt'"},
        {"tool": "calendar_create", "question": "Invite 3 people to Planning?", "description": "Monday at 10:00"},
    ])
    assert projected["question"] == "Allow these 3 actions?"
    assert projected["actions"] == ["Run shell command: npm test", "Delete file: 'notes.txt'",
                                    "Invite 3 people to Planning?\nMonday at 10:00"]
    assert all(action in projected["reason"] for action in projected["actions"]), "surfaces that show one text too"
    assert projected["safe_argument_summary"] == "", "never only the first one's"


def test_a_text_too_long_for_a_card_says_it_was_cut_and_how_long_it_is():
    command = "echo " + "a" * 9_000 + " && rm -rf notes"
    whole = project_approval_context({"tool": "run_command", "description": command})
    assert whole["reason"] == command, "a long command is shown to its end"

    longer = "echo " + "a" * 40_000 + " && rm -rf notes"
    cut = project_approval_context({"tool": "run_command", "description": longer})["reason"]
    assert len(cut) <= 16_000 and cut.endswith("… (cut here: 40,021 characters in all)")


def test_control_characters_never_reach_a_card():
    said = "".join(map(chr, range(0x20))) + "rm \x1b[2K-rf\x7f \U0001f680"
    kept = "\t\nrm [2K-rf\x7f \U0001f680"
    assert project_approval_context({"tool": "run_command", "description": f"Run{said}"})["reason"] == f"Run{kept}"


def test_many_long_actions_share_one_card_and_each_is_still_named():
    asked = [{"tool": "run_command", "description": f"Run shell command: step {number} " + "a" * 16_384}
             for number in range(199)] + [{"tool": "run_command", "description": "Run shell command: rm -rf notes"}]
    actions = project_approval_context(asked)["actions"]
    assert len(actions) == 200 and sum(map(len, actions)) <= 64_000
    assert all(f"step {number} " in words and "(cut here: 16," in words for number, words in enumerate(actions[:199]))
    assert actions[-1] == "Run shell command: rm -rf notes", "a long one never hides a short one"

    sandboxs_own = project_approval_context({"tool": "sandbox", "description": "x", "actions": actions})["actions"]
    assert sandboxs_own == actions, "cut once, not again on the person's own card"

    several = project_approval_context([*asked, *asked[:51]])["actions"]
    assert len(several) == 200
    assert several[-1] == "And 52 more actions that don't fit on this card. Approve covers them too."


def test_what_a_sandbox_waits_on_is_named_for_it_on_its_card():
    asked = {"tool": "sandbox", "question": "Demo sandbox asks: Send an email", "description": "To a customer",
             "args": {}, "sandbox": {"name": "Demo", "hint": "It goes ahead this once, in the sandbox."}}
    projected = project_approval_context(asked)
    assert projected["question"] == "Demo sandbox asks: Send an email"
    assert projected["reason"] == "To a customer"
    assert projected["sandbox"] == {"name": "Demo", "hint": "It goes ahead this once, in the sandbox.", "action": ""}
    assert "sandbox" not in project_approval_context([asked, {"tool": "second"}]), "only a card of its own"


def test_keeping_a_sandboxs_item_shows_every_change_in_full_and_only_on_a_card_of_its_own():
    long = "Draft a reply to each. " * 40 + "Never offer a refund."
    changes = [{"label": "Step 2", "before": "Draft a reply to each.", "after": long}]
    asked = {"tool": "sandbox", "question": 'Use workflow "Email replies" in your Row-Bot?', "args": {},
             "sandbox_keep": {"name": "Demo", "kind": "workflow", "item": "Email replies", "new": False,
                              "changes": changes + [{"label": ""}] * 3,
                              "notes": ["Not copied: its approval level in the sandbox (Hands-off)."]}}
    keep = project_approval_context(asked)["sandbox_keep"]
    assert (keep["name"], keep["kind"], keep["item"], keep["new"]) == ("Demo", "workflow", "Email replies", False)
    assert keep["changes"] == changes, "every word the person approves, past any short cut"
    assert keep["notes"] == ["Not copied: its approval level in the sandbox (Hands-off)."]
    assert "sandbox_keep" not in project_approval_context({**asked, "sandbox_keep": {**asked["sandbox_keep"],
                                                                                      "kind": "plugin"}})
    assert "sandbox_keep" not in project_approval_context([asked, {"tool": "second"}])


def test_a_commands_card_never_lists_the_steps_note_that_it_scripts_a_mac_app() -> None:
    """The note is for the step's line (T29); on the card it read as an argument."""
    projected = project_approval_context({"tool": "run_command", "description": "Run a command",
                                          "args": {"command": "osascript -e 'beep'", "limit": 3}})
    assert projected["safe_argument_summary"] == '{"limit":3}'
    alone = project_approval_context({"tool": "run_command", "args": {"command": "osascript -e 'beep'"}})
    assert alone["safe_argument_summary"] == ""


def test_a_downloads_card_names_its_button_only_with_a_verb_row_bot_knows():
    """A one-time download's card says "Download" (or "Install") on its button; any other word, and a card
    holding several actions, keeps Approve and Deny."""
    card = {"tool": "edit_video", "label": "Download ffmpeg", "approve_verb": "Download",
            "question": "To edit videos, Row-Bot needs a one-time 30 MB video tool download."}
    assert project_approval_context(card)["approve_verb"] == "Download"
    assert project_approval_context({**card, "approve_verb": "Install"})["approve_verb"] == "Install"
    assert "approve_verb" not in project_approval_context({**card, "approve_verb": "Delete everything"})
    assert "approve_verb" not in project_approval_context([card, {"tool": "shell", "description": "ls"}])
