from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from row_bot.agent_budget import new_execution_budget


def _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir):

    (kg,) = reload_for_data_dir(tmp_path / "data", "row_bot.knowledge_graph")
    (mem,) = reload_for_data_dir(tmp_path / "data", "row_bot.memory")
    (policy,) = reload_for_data_dir(tmp_path / "data", "row_bot.memory_policy")
    (extraction,) = reload_for_data_dir(tmp_path / "data", "row_bot.memory_extraction")
    kg._skip_reindex = True
    monkeypatch.setattr(kg, "semantic_search", lambda *args, **kwargs: [])
    return kg, mem, policy, extraction


def _props(entity: dict) -> dict:
    raw = entity.get("properties", "{}")
    return json.loads(raw or "{}") if isinstance(raw, str) else dict(raw or {})


def test_candidate_retrieval_is_no_touch_and_keyword_fallback_finds_exact_subject(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, _policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)

    target = kg.save_entity("fact", "Rosebud Code", "The user's code word is rosebud.", source="test")
    kg.save_entity("fact", "Unrelated", "The user likes green tea.", source="test")

    candidates = kg.retrieve_memory_candidates(
        "what is my Rosebud Code",
        threshold=0.99,
        include_keyword=True,
    )

    assert [c["id"] for c in candidates][:1] == [target["id"]]
    assert "keyword" in candidates[0]["retrieval_debug"]["sources"]
    assert kg.recall_stamps() == {}

    kg.touch_recalled([target["id"]])
    assert set(kg.recall_stamps()) == {target["id"]}


def test_fts_search_and_rebuild_are_no_touch(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, _policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    target = kg.save_entity("fact", "Cerulean Pin", "The user's studio door code is cerulean.", source="test")

    kg._clear_fts_index()
    assert kg.fts_search_entities("Cerulean Pin") == []
    assert kg.rebuild_fts_index() == 1

    hits = kg.fts_search_entities("Cerulean Pin")

    assert [hit["id"] for hit in hits] == [target["id"]]
    assert kg.recall_stamps() == {}


def test_lexical_seed_expands_graph_without_semantic_seed(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, _policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    project = kg.save_entity("project", "Atlas Project", "The user is building Atlas.", source="test")
    deadline = kg.save_entity("event", "Atlas Review", "Atlas review is on Friday.", source="test")
    kg.add_relation(project["id"], deadline["id"], "has_deadline", confidence=0.9, source="test")

    candidates = kg.retrieve_memory_candidates(
        "Atlas Project",
        threshold=0.99,
        max_results=5,
        include_keyword=True,
    )

    assert any(c["id"] == project["id"] for c in candidates)
    graph_hit = next(c for c in candidates if c["id"] == deadline["id"])
    assert "graph" in graph_hit["retrieval_debug"]["sources"]
    assert kg.recall_stamps() == {}


def test_punctuated_exact_subject_outranks_shorter_parent_subject(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, _policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    parent = kg.save_entity("concept", "Telegram", "The messaging service.", source="test")
    target = kg.save_entity("concept", "Telegram streaming", "Streaming responses through Telegram.", source="test")

    candidates = kg.retrieve_memory_candidates(
        "What do you remember about Telegram streaming?",
        threshold=0.99,
        max_results=5,
        include_keyword=True,
    )

    assert candidates[0]["id"] == target["id"]
    assert candidates[0]["score"] > next(c["score"] for c in candidates if c["id"] == parent["id"])


def test_alias_phrase_with_question_punctuation_outranks_tag_match(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, _policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    tag_match = kg.save_entity("concept", "CLI Overview", "General CLI notes.", tags="secure CLI bridge", source="test")
    target = kg.save_entity(
        "concept",
        "Agent-Native CLI Bridge",
        "Controlled CLI mediation layer.",
        aliases="secure CLI bridge, controlled run_agent_cli interface",
        source="test",
    )

    candidates = kg.retrieve_memory_candidates(
        "What do you remember about secure CLI bridge?",
        threshold=0.99,
        max_results=5,
        include_keyword=True,
    )

    assert candidates[0]["id"] == target["id"]
    assert candidates[0]["score"] > next(c["score"] for c in candidates if c["id"] == tag_match["id"])


def test_graph_enhanced_recall_preserves_touching_wrapper_behavior(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, _policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    target = kg.save_entity("fact", "Alias Target", "Important keyword alpha.", aliases="Secret Alias", source="test")

    results = kg.graph_enhanced_recall("Secret Alias", threshold=0.99, max_results=5)

    assert any(r["id"] == target["id"] for r in results)
    assert target["id"] in kg.recall_stamps()


def test_explicit_memory_search_touches_only_filtered_results(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, _policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    shown = kg.save_entity("fact", "Rosebud Code", "The user's code word is rosebud.", source="test")
    kg.save_entity("person", "Rosebud Person", "A person with the same keyword.", source="test")

    import row_bot.tools.memory_tool as memory_tool

    result = memory_tool._search_memory("Rosebud", category="fact")

    assert "Rosebud Code" in result
    assert "Rosebud Person" not in result
    assert set(kg.recall_stamps()) == {shown["id"]}


def test_memory_policy_selects_concrete_memory_and_rejects_resource_without_anchor(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    target = kg.save_entity("fact", "Rosebud Code", "The user's code word is rosebud.", source="test")
    resource = kg.save_entity(
        "media",
        "Travel Notes",
        "A document about Lisbon cafes.",
        source="document:travel-notes.pdf",
    )

    decision = policy.build_auto_recall(
        "What is my Rosebud Code?",
        [],
        thread_id="thread-1",
        runtime_surface="agent",
        context_window=32_000,
    )

    assert decision.allowed is True
    assert decision.selected[0]["id"] == target["id"]
    assert decision.trace["selected_count"] >= 1
    assert kg.recall_stamps() == {}

    monkeypatch.setattr(kg, "retrieve_memory_candidates", lambda *args, **kwargs: [
        {**kg.get_entity(resource["id"]), "score": 0.99, "lexical_score": 0.99, "decay_multiplier": 1.0, "via": "keyword", "relations": []}
    ])
    resource_decision = policy.build_auto_recall(
        "What do I like?",
        [],
        thread_id="thread-1",
        runtime_surface="agent",
        context_window=32_000,
    )

    assert resource_decision.allowed is False
    assert resource_decision.reason == "no_valid_candidates"
    assert resource_decision.trace["rejected"][0]["reason"] == "resource_not_anchored"


def test_memory_policy_skips_greetings_and_runtime_status(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    kg.save_entity("fact", "Rosebud Code", "The user's code word is rosebud.", source="test")

    greeting = policy.build_auto_recall(
        "hi",
        [],
        thread_id="thread-1",
        generation_id="gen-1",
        runtime_surface="agent",
        provider_id="codex",
        model_ref="model:codex:gpt-5.5",
    )
    runtime = policy.build_auto_recall("what model are you using?", [], runtime_surface="agent")

    assert greeting.allowed is False
    assert greeting.reason == "greeting_only"
    assert greeting.trace["thread_id"] == "thread-1"
    assert greeting.trace["generation_id"] == "gen-1"
    assert greeting.trace["provider_id"] == "codex"
    assert greeting.trace["model_ref"] == "model:codex:gpt-5.5"
    assert greeting.trace["memory_recall.query_build_ms"] >= 0
    assert greeting.trace["memory_recall.gating_ms"] >= 0
    assert greeting.trace["memory_recall.total_ms"] >= 0
    assert greeting.trace["memory_recall.retrieve_ms"] == 0
    assert runtime.allowed is False
    assert runtime.reason == "runtime_status_request"


def test_memory_policy_publishes_clear_fallback_warning_with_next_action(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    kg.save_entity("fact", "Atlas", "The user is building Atlas.", source="test")
    notifications = []

    def _fallback_candidates(*_args, diagnostics=None, **_kwargs):
        diagnostics.update({
            "semantic_status": "fallback",
            "semantic_fallback_code": "local_model_missing",
            "semantic_fallback_detail": "The selected model is not cached.",
            "semantic_wait_ms": 2,
        })
        return []

    monkeypatch.setattr(kg, "retrieve_memory_candidates", _fallback_candidates)
    monkeypatch.setattr(
        "row_bot.notifications.notify",
        lambda *args, **kwargs: notifications.append((args, kwargs)),
    )

    decision = policy.build_auto_recall(
        "What do you remember about Atlas?",
        [],
        thread_id="thread-1",
        generation_id="gen-fallback",
        runtime_surface="workflow",
    )
    notices = policy.consume_recall_fallback_notices("gen-fallback")

    assert decision.trace["semantic_status"] == "fallback"
    assert decision.trace["semantic_fallback_code"] == "local_model_missing"
    assert notices[0]["title"] == "Memory search is limited"
    assert "continued" in notices[0]["message"]
    assert not {"lexical", "semantic", "fallback"} & set(" ".join(notifications[0][0]).lower().split())
    assert notices[0]["action"] == "To fix it, open Settings › Documents › Advanced, then under Search model files choose Download."
    assert notifications[0][1]["toast_type"] == "warning"
    assert notifications[0][1]["sound"] == "none"


@pytest.mark.parametrize("cause", ["memory_index_missing", "memory_index_pending"])
def test_a_recall_fallback_is_shown_once_with_the_cause_to_fix_first(
    tmp_path, monkeypatch, reload_for_data_dir, cause,
):
    """Found live (a laptop without the search model): every reply showed the notice again, and it advised
    rebuilding the memory index, or waiting for it, which can't work until the model is downloaded."""
    kg, _mem, policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    kg.save_entity("fact", "Atlas", "The user is building Atlas.", source="test")
    notifications, status = [], {"semantic": "fallback"}

    def _candidates(*_args, diagnostics=None, **_kwargs):
        diagnostics.update({"semantic_status": status["semantic"], "semantic_fallback_code": cause,
                            "semantic_fallback_detail": "Memory search needs its index built."})
        return []

    monkeypatch.setattr(kg, "retrieve_memory_candidates", _candidates)
    monkeypatch.setattr("row_bot.notifications.notify", lambda *args, **kwargs: notifications.append(args))
    monkeypatch.setattr("row_bot.embedding_providers.get_local_embedding_status", lambda **_: {"state": "missing"})

    def reply(generation):
        policy.build_auto_recall("What do you remember about Atlas?", [], thread_id="thread-1",
                                 generation_id=generation, runtime_surface="chat")
        return policy.consume_recall_fallback_notices(generation)

    first, second = reply("gen-1"), reply("gen-2")
    assert len(notifications) == 1  # Shown once, not on every reply,
    assert [n["code"] for n in first + second] == ["local_model_missing"] * 2  # though each reply still records it,
    assert first[0]["action"].endswith("under Search model files choose Download.")  # naming the model first.
    status["semantic"] = "used"
    reply("gen-3")  # Working again,
    status["semantic"] = "fallback"
    reply("gen-4")
    assert len(notifications) == 2  # so a later failure is shown again.


def test_agent_pre_model_trim_injects_policy_block_and_touches_only_selected(tmp_path, monkeypatch, reload_for_data_dir):
    import row_bot.agent as agent
    (agent,) = reload_for_data_dir(tmp_path / "data", "row_bot.agent")

    selected = [{
        "id": "mem123",
        "entity_type": "fact",
        "subject": "Rosebud Code",
        "description": "The user's code word is rosebud.",
        "score": 0.9,
    }]
    touched = []

    Decision = SimpleNamespace(
        allowed=True,
        reason="selected",
        query="what is my code",
        candidates_seen=2,
        trace={"selected_count": 1},
        selected=selected,
    )

    monkeypatch.setattr(agent, "get_context_size", lambda: 32_000)
    monkeypatch.setattr(agent, "_keep_browser_snapshots", lambda: 2)
    monkeypatch.setattr(agent, "is_background_workflow", lambda: False)
    monkeypatch.setattr(agent, "get_current_model", lambda: "gpt-4o")
    monkeypatch.setattr(agent, "is_cloud_model", lambda model: True)
    monkeypatch.setattr(agent, "get_cloud_provider", lambda model: "openai")
    monkeypatch.setattr("row_bot.memory_policy.build_auto_recall", lambda *args, **kwargs: Decision)
    monkeypatch.setattr("row_bot.memory_policy.touch_selected_memories", lambda decision: touched.extend(m["id"] for m in decision.selected))
    monkeypatch.setattr("row_bot.memory_policy.record_recall_trace", lambda decision, **kwargs: None)

    messages = [
        SystemMessage(content="Root system"),
        HumanMessage(content="What is my code?"),
    ]
    result = agent._pre_model_trim({
        "execution_budget": new_execution_budget("memory-recall-trim"),
        "messages": messages,
    })["llm_input_messages"]

    # Recall travels in the turn's context, after (and inside the user turn of) the person's message.
    human = next(msg for msg in result if msg.type == "human")
    question, _, context = str(human.content).partition("<row_bot_turn_context>")
    assert question.strip() == "What is my code?"
    assert "Relevant long-term memory" in context and "[id=mem123]" in context
    assert not any("Relevant long-term memory" in str(msg.content) for msg in result if msg.type == "system")
    assert touched == ["mem123"]


def test_extraction_reads_checkpoint_messages_without_agent_graph(tmp_path, monkeypatch, reload_for_data_dir):
    _kg, _mem, _policy, extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)

    def _boom():
        raise AssertionError("get_agent_graph should not be called")

    fake_agent = SimpleNamespace(get_agent_graph=_boom)
    monkeypatch.setitem(sys.modules, "agent", fake_agent)
    monkeypatch.setitem(sys.modules, "row_bot.agent", fake_agent)
    import row_bot.threads as threads

    monkeypatch.setattr(threads, "get_latest_checkpoint_messages", lambda thread_id: [
        HumanMessage(content="My project is Atlas."),
        AIMessage(content="Got it."),
    ])

    messages = extraction._get_thread_messages("thread-1")

    assert messages == [
        {"role": "user", "content": "My project is Atlas."},
        {"role": "assistant", "content": "Got it.", "trusted": True},
    ]


def test_extracted_memory_stores_source_context_properties(tmp_path, monkeypatch, reload_for_data_dir):
    kg, _mem, _policy, extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)

    saved = extraction._dedup_and_save(
        [{"category": "project", "subject": "Atlas", "content": "User is building Atlas."}],
        source="extraction",
        source_context={"thread_id": "thread-abc", "thread_name": "Atlas chat"},
    )

    assert saved == 1
    found = kg.find_by_subject(None, "Atlas")
    props = _props(found)
    assert props["source_thread_id"] == "thread-abc"
    assert props["source_thread_name"] == "Atlas chat"
    assert props["extraction_method"] == "extraction"


def test_memory_policy_records_compact_recall_trace(tmp_path, monkeypatch, reload_for_data_dir):
    _kg, _mem, policy, _extraction = _fresh_memory_modules(tmp_path, monkeypatch, reload_for_data_dir)
    trace_path = tmp_path / "trace.json"
    monkeypatch.setattr(policy, "_RECALL_TRACE_FILE", trace_path)
    decision = policy.MemoryRecallDecision(
        True,
        "selected",
        "What is my code?",
        [{"id": "mem1"}],
        3,
        {
            "thread_id": "thread-1",
            "generation_id": "gen-1",
            "runtime_surface": "agent",
            "provider_id": "openai",
            "model_ref": "model:openai:gpt-4o",
            "memory_recall.total_pipeline_ms": 12.5,
            "memory_recall.format_ms": 1.5,
            "memory_recall.touch_ms": 0.25,
            "timings_ms": {"query_build": 0.1, "gating": 0.2},
            "top_scores": [{"id": "mem1", "sources": ["keyword"], "final": 0.9}],
        },
    )

    policy.record_recall_trace(decision, block_chars=120)

    rows = json.loads(trace_path.read_text(encoding="utf-8"))
    assert rows[-1]["selected_ids"] == ["mem1"]
    assert rows[-1]["block_chars"] == 120
    assert rows[-1]["generation_id"] == "gen-1"
    assert rows[-1]["provider_id"] == "openai"
    assert rows[-1]["model_ref"] == "model:openai:gpt-4o"
    assert rows[-1]["total_pipeline_ms"] == 12.5
    assert rows[-1]["timings_ms"]["gating"] == 0.2
    assert rows[-1]["top_scores"][0]["sources"] == ["keyword"]


def test_a_long_personal_record_shows_only_what_the_turn_is_about_and_no_contact_details():
    """R11 (12 Nov): the person's own record, 33,000 characters, filled every turn's recall with emails, an account
    number and family, even in a video edit."""
    from row_bot.memory_policy import RECALLED_MEMORY_CHARS, format_recall_block

    about = ("User's name is Alex Fixture. Lives in Leeds. Email addresses: alex@example.test and a.f@example.test. "
             "Phone +44 7700 900123. Married to Sam. Birthday is 2 March. "
             + "User likes long walks. " * 300
             + "User wants launch videos full screen, with no captions. ")
    block = format_recall_block([{"id": "me", "entity_type": "person", "subject": "User", "description": about}],
                                context_window=200_000, query="Make the launch video full screen")
    line = block.split("\n- ", 1)[1]

    assert "launch videos full screen" in line
    assert "@" not in block and "7700" not in block
    assert "Married" not in line and "long walks" not in line, "only what the turn is about"
    assert len(line) <= len("[id=me] [person] User: ") + RECALLED_MEMORY_CHARS + 2

    short = format_recall_block([{"id": "m2", "entity_type": "fact", "subject": "Rosebud Code",
                                  "description": "The user's code word is rosebud."}], query="what is my code")
    assert short.endswith("[id=m2] [fact] Rosebud Code: The user's code word is rosebud."), "a short memory as it is"
