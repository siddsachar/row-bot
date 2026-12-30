"""Framework-neutral conversation trace semantics stay bounded and stable."""

from __future__ import annotations

from dataclasses import asdict
import json

import pytest

from row_bot.application.conversation_traces import (
    MAX_AGENT_REFERENCES,
    MAX_SUMMARY_CHARS,
    TRACE_STATUSES,
    bounded_safe_summary,
    build_trace_item,
    canonical_group,
    canonical_tool_name,
    classify_tool_result,
    group_trace_items,
    project_assistant_row_traces,
    safe_tool_call_args,
    safe_tool_input,
    specialize_tool_result,
)


pytestmark = pytest.mark.subsystem


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"content": "still running"}, "succeeded"),
        ({"content": {"ok": False}}, "failed"),
        ({"content": '{"status":"blocked"}'}, "blocked"),
        ({"content": '{"status":"cancelled"}'}, "cancelled"),
        ({"content": '{"status":"uncertain"}'}, "uncertain"),
        ({"content": "Error: synthetic failure"}, "failed"),
        ({"content": "ordinary public result"}, "succeeded"),
        # A denied approval is a refusal, not a completed action.
        ({"content": "Action cancelled by user."}, "cancelled"),
        ({"content": "Command cancelled by user."}, "cancelled"),
        # An approval-gated result leads with its approval line (B235); the
        # rest of the result still decides how it went.
        ({"content": "Approval: asked; denied by you — did not run\nCommand cancelled by user."}, "cancelled"),
        ({"content": "Approval: asked; approved by you\n$ New-Item notes.txt"}, "succeeded"),
        ({"content": "Approval: not needed (Auto approval mode)\nError: synthetic failure"}, "failed"),
        # A turn that ended early answers its open calls (B234).
        ({"content": "Cancelled: stopped before it finished."}, "cancelled"),
        ({"content": "Error: the turn ended before it finished."}, "failed"),
        # No model could look: nothing was watched, whatever the step's own words.
        ({"content": "Couldn't watch the video: Row-Bot can't tell if the chat model sees images."}, "failed"),
        ({"content": "Couldn't look at the images: Vision is disabled."}, "failed"),
    ],
)
def test_result_classification_is_closed_and_truthful(value, expected):
    assert classify_tool_result(value) == expected
    assert expected in TRACE_STATUSES


def test_pending_and_external_uncertainty_are_explicit_not_text_inferences():
    assert classify_tool_result(None, pending=True) == "pending"
    assert (
        classify_tool_result(
            {"content": "apparently successful"}, external_outcome="uncertain"
        )
        == "uncertain"
    )


@pytest.mark.parametrize(
    ("name", "canonical", "group"),
    [
        ("browser_click", "Browser Click", ("Browser activity", "browser")),
        ("Browser Snapshot", "Browser Snapshot", ("Browser activity", "browser")),
        ("computer_use", "Computer activity", ("Computer activity", "computer")),
        ("workspace_read_file", "workspace_read_file", ("workspace_read_file", "generic")),
    ],
)
def test_canonical_grouping_is_shared_and_bounded(name, canonical, group):
    assert canonical_tool_name(name) == canonical
    assert canonical_group(name) == group
    assert len(canonical_tool_name("x" * 1000)) == 180


def _item(
    item_id: str,
    group_id: str,
    call_id: str,
    call_order: int,
    group_order: int,
    tool_name: str,
    result: object = "ok",
):
    return build_trace_item(
        item_id=item_id,
        group_id=group_id,
        call_id=call_id,
        result_message_id=f"result-{call_id}",
        call_order=call_order,
        group_order=group_order,
        tool_name=tool_name,
        result={"name": tool_name, "content": result},
        content_ref=f"result-{call_id}",
    )


def test_caller_identities_and_explicit_orders_survive_grouping():
    items = [
        _item("item-b", "group-b", "call-b", 2, 1, "workspace_read_file"),
        _item("item-a2", "group-a", "call-a2", 3, 0, "browser_click"),
        _item("item-a1", "group-a", "call-a1", 0, 0, "browser_navigate"),
    ]

    groups = group_trace_items(items)

    assert [group.group_id for group in groups] == ["group-a", "group-b"]
    assert [item.item_id for item in groups[0].items] == ["item-a1", "item-a2"]
    assert [item.call_order for item in groups[0].items] == [0, 3]
    assert groups[0].name == "Browser activity"
    assert groups[0].kind == "browser"
    assert groups[0].status == "succeeded"
    assert groups[0].counts["succeeded"] == 2


@pytest.mark.parametrize(
    "changed,code",
    [
        (("item_id", "item-a1"), "duplicate_trace_item_id"),
        (("call_id", "call-a1"), "duplicate_trace_call_id"),
        (("call_order", 0), "duplicate_trace_call_order"),
    ],
)
def test_duplicate_caller_identity_or_order_is_rejected(changed, code):
    first = _item("item-a1", "group-a", "call-a1", 0, 0, "browser_click")
    values = {
        "item_id": "item-a2",
        "group_id": "group-a",
        "call_id": "call-a2",
        "call_order": 1,
        "group_order": 0,
        "tool_name": "browser_navigate",
    }
    values[changed[0]] = changed[1]
    second = _item(**values)
    with pytest.raises(ValueError, match=code):
        group_trace_items([first, second])


def test_group_status_never_calls_attention_or_pending_work_done():
    groups = group_trace_items(
        [
            _item("ok", "group", "ok", 0, 0, "fixture", "ok"),
            _item(
                "blocked",
                "group",
                "blocked",
                1,
                0,
                "fixture",
                '{"status":"blocked"}',
            ),
        ]
    )
    assert groups[0].status == "blocked"
    assert groups[0].counts == {
        "pending": 0,
        "succeeded": 1,
        "failed": 0,
        "blocked": 1,
        "cancelled": 0,
        "uncertain": 0,
    }


def test_safe_summary_prefers_bounded_display_summary_and_excludes_private_json():
    private = "private@example.test / hidden/file.txt"
    summary, truncated = bounded_safe_summary(
        json.dumps(
            {
                "display_summary": "S" * (MAX_SUMMARY_CHARS + 50),
                "private": private,
            }
        )
    )
    assert len(summary) == MAX_SUMMARY_CHARS
    assert truncated is True
    assert private not in summary

    summary, truncated = bounded_safe_summary(
        json.dumps({"private": private, "arguments": {"token": "secret"}})
    )
    assert (summary, truncated) == ("", False)


def test_safe_tool_input_is_allowlisted_bounded_and_stable():
    private = "C:/private/secret.txt"
    args = {
        "limit": 3,
        "statuses": ["running", "completed"],
        "path": private,
        "token": "secret",
    }
    assert safe_tool_call_args(args) == {
        "limit": 3,
        "statuses": ["running", "completed"],
    }
    assert safe_tool_input(args) == '{"limit":3,"statuses":["running","completed"]}'
    assert private not in safe_tool_input(args)


def test_oversized_structured_payload_is_not_parsed_or_echoed_as_a_summary():
    private = "secret-value"
    value = '{"display_summary":"' + ("x" * 40000) + private + '"}'
    assert bounded_safe_summary(value) == ("", False)


def test_skill_specialization_exposes_only_reviewed_bounded_metadata():
    private = "C:/private/reference/instructions.md"
    result = {
        "name": "skill_load",
        "content": json.dumps(
            {
                "ok": True,
                "kind": "skill_loaded",
                "skill_id": "plugin:demo:alpha",
                "display_name": "Alpha",
                "source": "plugin:demo",
                "newly_active": True,
                "evicted_skill_id": "older",
                "root": private,
                "instructions": private,
                "arguments": {"secret": private},
            }
        ),
    }

    specialized = specialize_tool_result(result)

    assert specialized is not None
    assert asdict(specialized) == {
        "kind": "skill_load",
        "skill_id": "plugin:demo:alpha",
        "display_name": "Alpha",
        "source": "plugin:demo",
        "newly_active": True,
        "evicted_skill_id": "older",
        "agent_runs": (),
        "media_kind": "",
        "media": (),
        "error_code": "",
        "resource_kind": "",
        "resource_id": "",
        "binding_id": "",
        "setup_target": "",
        "settings_page": "",
        "apps": (),
        "process_id": "",
        "recording_id": "",
        "hold_id": "",
        "edit_id": "",
        "delivery_id": "",
        "job_id": "",
        "outcome": "",
        "answers": (),
        "page_id": "",
        "link_id": "",
        "project_id": "",
        "setting_change": None,
        "pin_id": "",
        "sandbox_id": "",
        "reply": "",
        "memory_id": "",
        "memory_action": "",
    }
    assert private not in repr(specialized)


@pytest.mark.parametrize(("heading", "action"), [
    ("Memory saved successfully.", "added"),
    ("Approval: asked; approved by you\nMemory saved successfully.", "added"),
    ("Memory updated (merged with an existing one).", "updated"),
    ("Memory saved. It replaces an older memory, kept as history: Diet: eats fish", "replaced"),
    ("Already saved: nothing changed.", "unchanged"),
])
def test_a_saved_memory_is_a_remembered_chip_with_what_the_save_did(heading, action):
    """G1: the chip names the memory by its id and subject, and says whether it was new (only then Undo)."""
    content = f"{heading}\nID: 3f2a9c1b7d4e\nCategory: preference\nSubject: Vegetarian\nContent: No meat."

    specialized = specialize_tool_result({"name": "save_memory", "content": content})

    assert specialized is not None
    assert (specialized.kind, specialized.memory_id, specialized.display_name, specialized.memory_action) == (
        "memory_saved", "3f2a9c1b7d4e", "Vegetarian", action)
    # The memory's words stay out of the chip: it re-reads the memory by id.
    assert "No meat" not in repr(specialized)


@pytest.mark.parametrize("content, named", [
    ("Memory updated successfully.\nID: 3f2a9c1b7d4e\nSubject: Alex\nType: person\nNew content: Lives in London.", True),
    # Held for review: its name stays out of the chat.
    ("Memory updated successfully.\nIt stays held for review.\nID: 3f2a9c1b7d4e", False),
    ("Memory not changed yet: this chat hasn't been shown all of it.\nID: 3f2a9c1b7d4e\nSubject: Alex", False),
])
def test_an_updated_memory_is_named_by_its_id_for_the_line_about_it(content, named):
    """U92: what the update changed unasked is read by the memory's id, never taken from the step."""
    specialized = specialize_tool_result({"name": "update_memory", "content": content})

    if not named:
        assert specialized is None or specialized.kind != "memory_updated"
        return
    assert (specialized.kind, specialized.memory_id, specialized.display_name) == ("memory_updated", "3f2a9c1b7d4e", "Alex")
    assert "London" not in repr(specialized)


@pytest.mark.parametrize("content", [
    "Not saved: this chat is incognito, and the person chose not to save this to memory.",
    "Error: the memory store is unavailable",
    "Memory saved successfully.\nCategory: preference",
])
def test_a_save_that_saved_nothing_has_no_chip(content):
    assert specialize_tool_result({"name": "save_memory", "content": content}) is None


def test_save_result_lines_from_another_tool_make_no_chip():
    content = "Memory saved successfully.\nID: 3f2a9c1b7d4e\nSubject: Vegetarian"

    assert specialize_tool_result({"name": "read_url", "content": content}) is None


def test_agent_specialization_is_deduped_bounded_and_private_field_free():
    private = "private child output"
    runs = [
        {
            "id": f"run-{index}",
            "display_name": f"Agent {index}",
            "status": "completed",
            "summary": private,
            "private": private,
        }
        for index in range(MAX_AGENT_REFERENCES + 4)
    ]
    result = {
        "name": "agent_status",
        "content": json.dumps({"runs": [runs[0], *runs]}),
    }

    specialized = specialize_tool_result(result)

    assert specialized is not None and specialized.kind == "delegated_agent"
    assert len(specialized.agent_runs) == MAX_AGENT_REFERENCES
    assert len({run.run_id for run in specialized.agent_runs}) == MAX_AGENT_REFERENCES
    assert private not in repr(specialized)


def test_started_agents_keep_their_profile_with_the_turn():
    """B240/B241: the turn's agent stubs pick the same icon as Agents."""
    run = {
        "id": "run-1",
        "display_name": "Pricing scan",
        "status": "queued",
        "profile": {"id": "profile-7", "slug": "researcher", "display_name": "Researcher"},
    }
    records = [
        {
            "row": {"id": "assistant:checkpoint:parent", "message_id": "parent", "role": "assistant", "blocks": []},
            "tool_calls": [{"id": "call-start", "name": "delegate_work"}],
        },
        {
            "row": {
                "id": "tool:checkpoint:result",
                "message_id": "result",
                "role": "tool",
                "tool_call_id": "call-start",
                "blocks": [{"type": "text", "text": json.dumps({"ok": True, "run": run})}],
            }
        },
    ]

    parent = project_assistant_row_traces(records)[0]
    item = parent["traces"][0]["items"][0]

    assert item["specialization"]["agent_runs"] == [
        {"run_id": "run-1", "display_name": "Pricing scan", "status": "queued", "profile_id": "profile-7"}
    ]


def test_media_specialization_keeps_references_without_marker_or_inline_data():
    private_image = "a" * 20000
    result = {
        "name": "image_gen",
        "content": f"__IMAGE__:{private_image}\n\nGenerated",
        "media": [
            {
                "type": "media.available",
                "payload": {
                    "media_ref": "conversation:attachment:synthetic",
                    "mime_type": "image/png",
                    "private": private_image,
                },
            }
        ],
    }

    specialized = specialize_tool_result(result)

    assert specialized is not None and specialized.kind == "media"
    assert specialized.media_kind == "image"
    assert [asdict(item) for item in specialized.media] == [
        {
            "media_ref": "conversation:attachment:synthetic",
            "mime_type": "image/png",
            "prompt": "",
            "role": "",
            "name": "",
        }
    ]
    assert private_image not in repr(specialized)


def test_ordered_public_rows_project_stable_grouped_assistant_traces():
    records = [
        {
            "row": {
                "id": "assistant:checkpoint:parent",
                "message_id": "parent",
                "role": "assistant",
                "blocks": [],
            },
            "tool_calls": [
                {"id": "call-browser-1", "name": "browser_navigate"},
                {
                    "id": "call-generic",
                    "name": "workspace_read_file",
                    "args": {"limit": 3, "path": "private/file.txt"},
                },
                {"id": "call-browser-2", "name": "browser_click"},
                {"id": "call-pending", "name": "fixture_pending"},
            ],
        },
        {
            "row": {
                "id": "tool:checkpoint:result-browser-2",
                "message_id": "result-browser-2",
                "role": "tool",
                "tool_call_id": "call-browser-2",
                "blocks": [{"type": "text", "text": "Clicked"}],
            }
        },
        {
            "row": {
                "id": "tool:checkpoint:result-generic",
                "message_id": "result-generic",
                "role": "tool",
                "tool_call_id": "call-generic",
                "blocks": [
                    {
                        "type": "text",
                        "text": '{"status":"blocked","display_summary":"Read blocked safely."}',
                    }
                ],
            }
        },
        {
            "row": {
                "id": "tool:checkpoint:result-browser-1",
                "message_id": "result-browser-1",
                "role": "tool",
                "tool_call_id": "call-browser-1",
                "blocks": [{"type": "text", "text": "Navigated"}],
            }
        },
    ]

    rows = project_assistant_row_traces(records)

    traces = rows[0]["traces"]
    assert [group["name"] for group in traces] == [
        "Browser activity",
        "workspace_read_file",
        "fixture_pending",
    ]
    assert traces[0]["group_id"] == "call-browser-1"
    assert [item["item_id"] for item in traces[0]["items"]] == [
        "call-browser-1",
        "call-browser-2",
    ]
    assert [item["call_order"] for item in traces[0]["items"]] == [0, 2]
    assert traces[1]["status"] == "blocked"
    assert traces[1]["items"][0]["safe_summary"] == "Read blocked safely."
    assert traces[1]["items"][0]["safe_input"] == '{"limit":3}'
    assert traces[2]["status"] == "pending"
    assert traces[2]["items"][0]["result_message_id"] == ""
    assert [row.get("trace_parent_id") for row in rows[1:]] == [
        "assistant:checkpoint:parent",
        "assistant:checkpoint:parent",
        "assistant:checkpoint:parent",
    ]


def _denied_call_records(*later_roles: str) -> list[dict]:
    """A call with no result (a denial recorded before B234), then later rows."""
    records = [{
        "row": {"id": "assistant:checkpoint:ask", "message_id": "ask", "role": "assistant", "blocks": []},
        "tool_calls": [{"id": "call-delete", "name": "run_command"}],
    }]
    for index, role in enumerate(later_roles):
        records.append({"row": {
            "id": f"{role}:checkpoint:later-{index}", "message_id": f"later-{index}", "role": role,
            "blocks": [{"type": "text", "text": "The requested action was denied."}],
        }})
    return records


_INVALID_ARGUMENTS = (
    "Error invoking tool 'ask_person' with kwargs {'questions': [{'options': ['Tea'], 'text': 'Which?'}]} "
    "with error:\n questions.0.header: Field required\n Please fix the error and try again."
)


@pytest.mark.parametrize("result", [
    _INVALID_ARGUMENTS,
    '{"ok": false, "error": "Each question needs a header. Fix the questions and call ask_person again."}',
    "Error: ask_persn is not a valid tool, try one of [ask_person, web_search].",
    "There is no tool named ask_persn, and nothing ran. Did you mean ask_person(questions)?",
])
def test_a_call_the_model_must_send_again_is_public_as_a_quiet_correction_never_its_error(result):
    """U11: the step list showed "Error invoking tool 'ask_person' with kwargs …" and red steps."""
    rows = project_assistant_row_traces([
        {"row": {"id": "assistant:checkpoint:ask", "message_id": "ask", "role": "assistant", "blocks": []},
         "tool_calls": [{"id": "call-ask", "name": "ask_person", "args": {"questions": []}}]},
        {"row": {"id": "tool:checkpoint:ask", "message_id": "ask-result", "role": "tool",
                 "tool_call_id": "call-ask", "blocks": [{"type": "text", "text": result}]}},
    ])

    item = rows[0]["traces"][0]["items"][0]
    assert item["specialization"]["kind"] == "request_corrected"
    assert item["status"] == "failed"
    # Nothing of the error reaches a person: no summary to preview, no result body to open.
    assert item["safe_summary"] == "" and item["content_ref"] == ""
    public = json.dumps(rows[0]["traces"])
    assert "kwargs" not in public and "Field required" not in public and "Fix the questions" not in public


@pytest.mark.parametrize(("result", "line"), [
    ('Open windows:\n- Notepad.exe: "notes.txt"\n- claude.exe: "Claude"\n- SnippingTool.exe: "Snipping Tool"\n'
     'Use one with app="…" (the app\'s name, or words from its window\'s title).', "Looked at the open apps"),
    ('Clicked at 412,88 (Edit).\nNotepad.exe · "notes.txt - Notepad" · screenshot 1280×800\nControls: [1] Edit …',
     'Clicked "Edit" in Notepad'),
    ('Paused 3 s while the person used the computer. Pressed Ctrl+A.\nNotepad.exe · "notes.txt" · screenshot 9×9',
     "Paused 3 s while the person used the computer. Pressed Ctrl+A in Notepad"),
    ("Approval: allowed by your rule: Notepad\nTyped 12 characters.\nNotepad.exe · \"notes.txt\" · screenshot 9×9",
     "Approval: allowed by your rule: Notepad\nTyped 12 characters in Notepad"),
    ("Paused 4 s while the person used the computer. Nothing was done for this call; this is the window now: take "
     "your next step from it, not from your last picture.\nNotepad.exe · \"notes.txt\" · screenshot 9×9",
     "Paused 4 s while the person used the computer. Nothing was done for this call;"),
    ("Opened Notepad.\nNotepad.exe · \"Untitled\" · screenshot 9×9\nControls: none listed; aim by the picture.",
     "Opened Notepad"),
    ("They are still using it, so nothing was done for this call. Call computer again to go on once they stop.",
     "They are still using it, so nothing was done for this call"),
])
def test_a_computer_step_reads_as_what_row_bot_did_never_what_it_read_off_the_screen(result, line):
    step = build_trace_item(item_id="call", group_id="call", call_id="call", call_order=0, group_order=0,
                            tool_name="computer", result={"name": "computer", "content": result})
    assert step.safe_summary == line
    assert ".exe" not in step.safe_summary and "Controls" not in step.safe_summary


def test_an_answered_question_and_an_ordinary_failure_are_not_corrections():
    answered = specialize_tool_result({"name": "ask_person", "content": json.dumps(
        {"ok": True, "kind": "question_answered", "outcome": "answered",
         "answers": [{"header": "Colour", "answer": "Green"}]})})
    failed = build_trace_item(item_id="call", group_id="call", call_id="call", call_order=0, group_order=0,
                              tool_name="read_file", result={"name": "read_file", "content": "Error: no such file"})

    assert answered is not None and answered.kind == "question_answered"
    assert failed.specialization is None and failed.safe_summary == "Error: no such file"


def test_a_call_the_conversation_moved_past_without_a_result_reads_cancelled_not_running():
    # Histories written before B234 have a denied call with no result, followed by
    # the denial reply: the step never ran, so it must not spin forever.
    after_reply = project_assistant_row_traces(_denied_call_records("assistant"))
    after_next_message = project_assistant_row_traces(_denied_call_records("user"))

    assert after_reply[0]["traces"][0]["status"] == "cancelled"
    assert after_next_message[0]["traces"][0]["status"] == "cancelled"


def test_a_call_at_the_end_of_the_transcript_stays_pending():
    rows = project_assistant_row_traces(_denied_call_records())

    assert rows[0]["traces"][0]["status"] == "pending"


def test_trace_adapter_copies_rows_and_leaves_orphan_results_unattached():
    source_row = {
        "id": "tool:checkpoint:orphan",
        "message_id": "orphan",
        "role": "tool",
        "tool_call_id": "missing-call",
        "blocks": [{"type": "text", "text": "Orphan"}],
    }
    rows = project_assistant_row_traces([{"row": source_row}])
    assert rows == [source_row]
    assert rows[0] is not source_row
    assert "trace_parent_id" not in source_row


def test_trace_adapter_accepts_caller_group_and_item_ids_without_rewriting():
    rows = project_assistant_row_traces(
        [
            {
                "row": {
                    "id": "assistant:checkpoint:parent",
                    "role": "assistant",
                    "blocks": [],
                },
                "tool_calls": [
                    {
                        "id": "call-1",
                        "name": "browser_click",
                        "item_id": "stable-item-1",
                        "group_id": "stable-group",
                    },
                    {
                        "id": "call-2",
                        "name": "browser_scroll",
                        "item_id": "stable-item-2",
                        "group_id": "stable-group",
                    },
                ],
            }
        ]
    )
    group = rows[0]["traces"][0]
    assert group["group_id"] == "stable-group"
    assert [item["item_id"] for item in group["items"]] == [
        "stable-item-1",
        "stable-item-2",
    ]


def test_trace_adapter_preserves_bounded_composite_parent_identity():
    parent_id = "assistant:checkpoint:" + ("a" * 900)
    rows = project_assistant_row_traces(
        [
            {
                "row": {"id": parent_id, "role": "assistant", "blocks": []},
                "tool_calls": [{"id": "call-1", "name": "fixture"}],
            },
            {
                "row": {
                    "id": "tool:checkpoint:result",
                    "role": "tool",
                    "tool_call_id": "call-1",
                    "blocks": [],
                }
            },
        ]
    )
    assert rows[1]["trace_parent_id"] == parent_id


def test_trace_adapter_serializes_specialization_without_raw_private_payload():
    private = "private skill instructions and filesystem path"
    rows = project_assistant_row_traces(
        [
            {
                "row": {
                    "id": "assistant:checkpoint:parent",
                    "role": "assistant",
                    "blocks": [],
                },
                "tool_calls": [{"id": "skill-call", "name": "skill_load"}],
            },
            {
                "row": {
                    "id": "tool:checkpoint:skill-result",
                    "message_id": "skill-result",
                    "role": "tool",
                    "tool_call_id": "skill-call",
                    "blocks": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "ok": True,
                                    "kind": "skill_loaded",
                                    "skill_id": "alpha",
                                    "display_name": "Alpha",
                                    "source": "manual",
                                    "newly_active": True,
                                    "instructions": private,
                                    "root": private,
                                }
                            ),
                        }
                    ],
                }
            },
        ]
    )
    encoded = json.dumps(rows[0]["traces"])
    assert '"kind": "skill_load"' in encoded
    assert '"skill_id": "alpha"' in encoded
    assert private not in encoded


def test_trace_adapter_rejects_duplicate_calls_results_and_conflicting_groups():
    parent = {
        "id": "assistant:checkpoint:parent",
        "role": "assistant",
        "blocks": [],
    }
    with pytest.raises(ValueError, match="duplicate_trace_call_id"):
        project_assistant_row_traces(
            [
                {
                    "row": parent,
                    "tool_calls": [
                        {"id": "same", "name": "first"},
                        {"id": "same", "name": "second"},
                    ],
                }
            ]
        )
    with pytest.raises(ValueError, match="trace_group_conflict"):
        project_assistant_row_traces(
            [
                {
                    "row": parent,
                    "tool_calls": [
                        {
                            "id": "first",
                            "name": "browser_click",
                            "group_id": "group-a",
                        },
                        {
                            "id": "second",
                            "name": "browser_scroll",
                            "group_id": "group-b",
                        },
                    ],
                }
            ]
        )
    records = [
        {"row": parent, "tool_calls": [{"id": "same", "name": "fixture"}]},
        {
            "row": {
                "id": "tool:checkpoint:first",
                "role": "tool",
                "tool_call_id": "same",
                "blocks": [],
            }
        },
        {
            "row": {
                "id": "tool:checkpoint:second",
                "role": "tool",
                "tool_call_id": "same",
                "blocks": [],
            }
        },
    ]
    with pytest.raises(ValueError, match="duplicate_trace_result"):
        project_assistant_row_traces(records)


def test_a_step_says_it_scripts_a_mac_app_and_never_the_command() -> None:
    """macOS may stop such a command to ask the person, so the step must be able to say so (T29)."""

    script = {"command": "osascript -e 'tell application \"System Events\" to keystroke \"secret\"'"}
    assert safe_tool_call_args(script) == {"scripts_app": True}
    assert safe_tool_input(safe_tool_call_args(script)) == '{"scripts_app":true}'  # The agent cleans it first.
    assert safe_tool_call_args({"command": "sleep 60", "scripts_app": "secret"}) == {}


@pytest.mark.parametrize(("args", "shown"), [
    ({"query": "Ada Lovelace", "source": "wikipedia"}, "wikipedia"),
    ({"query": "transformers", "source": "arxiv"}, "arxiv"),
    ({"query": "sourdough", "source": "youtube"}, "youtube_search"),
    ({"query": "rain in Leeds", "source": "web"}, "web_search"),
    ({"query": "rain in Leeds"}, "web_search"),
])
def test_a_search_of_one_source_reads_as_that_sources_search(args, shown):
    """Tools audit WP3: one web_search replaced four; its step still says "Searched Wikipedia" where it did."""
    assert _shown_as("web_search", args) == shown


@pytest.mark.parametrize(("args", "shown"), [
    ({"category": "docs", "query": "connect Telegram"}, "row_bot_docs"),
    ({"category": "health"}, "row_bot_status"),
])
def test_reading_the_guides_reads_as_the_guides_not_a_status_check(args, shown):
    """Tools audit WP3: row_bot_status 'docs' replaced row_bot_docs; the step says "Read the guides"."""
    assert _shown_as("row_bot_status", args) == shown


def _shown_as(name: str, args: dict) -> str:
    rows = project_assistant_row_traces([
        {"row": {"id": "assistant:checkpoint:s", "message_id": "s", "role": "assistant", "blocks": []},
         "tool_calls": [{"id": "call-s", "name": name, "args": args}]},
        {"row": {"id": "tool:checkpoint:s", "message_id": "s-result", "role": "tool",
                 "tool_call_id": "call-s", "blocks": [{"type": "text", "text": "[1] Result"}]}},
    ])
    return rows[0]["traces"][0]["items"][0]["canonical_name"]


@pytest.mark.parametrize(("args", "shown"), [
    ({"action": "create", "name": "Tiny date app"}, "create_code_folder"),
    ({"action": "use", "name": "tide-app"}, "use_code_folder"),
    ({"action": "clone", "repo_url": "https://github.com/example/demo.git"}, "clone_repository"),
])
def test_a_code_folder_step_reads_as_its_action(args, shown):
    """Tools audit WP3: code_folder replaced three tools; its step still says "Cloned a repository"."""
    assert _shown_as("code_folder", args) == shown


@pytest.mark.parametrize(("name", "args", "shown"), [
    ("weather", {"location": "Lisbon"}, "get_current_weather"),
    ("weather", {"location": "Lisbon", "days": 0}, "get_current_weather"),
    ("weather", {"location": "Lisbon", "days": 5}, "get_weather_forecast"),
    ("weather", {"location": "Lisbon", "days": "5"}, "get_weather_forecast"),
    ("search_conversations", {}, "list_conversations"),
    ("search_conversations", {"query": "  "}, "list_conversations"),
    ("search_conversations", {"query": "taxes"}, "search_conversations"),
    ("row_bot_proposal", {"action": "apply", "proposal_id": "p1"}, "row_bot_apply_proposal"),
    ("row_bot_proposal", {"action": "reject", "proposal_id": "p1"}, "row_bot_reject_proposal"),
    ("row_bot_proposal", {"action": "verify", "proposal_id": "p1"}, "row_bot_verify_proposal"),
])
def test_a_merged_tools_step_reads_as_the_step_it_replaced(name, args, shown):
    """Tools audit WP3d: a forecast still reads "Checked the forecast", a listing "Listed conversations"."""
    assert _shown_as(name, args) == shown


@pytest.mark.parametrize(("args", "shown"), [
    ({"patch": "diff", "dry_run": True}, "developer_preview_patch"),
    ({"patch": "diff"}, "developer_apply_patch"),
    ({"patch": "diff", "dry_run": "true"}, "developer_apply_patch"),
])
def test_a_patch_dry_run_reads_as_a_check_not_an_edit(args, shown):
    """Tools audit WP7: developer_apply_patch's dry run replaced developer_preview_patch; it wrote nothing."""
    assert _shown_as("developer_apply_patch", args) == shown
