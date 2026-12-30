"""Remember and recall off means off: nothing is recalled or saved by itself, on any path.

The switch used to take only the memory tools away: a saved memory still reached the chat, and chats, documents
and Dream Cycle still made new ones, while Settings said "nothing new is saved or recalled". ``PATHS`` runs every
path once with memory on (it does its work) and once with it off (it does none). A module that starts using
memories and isn't listed fails ``test_every_module_that_uses_memories_is_accounted_for``.
"""
from __future__ import annotations

import ast
import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tests.helpers.agent_requests import AgentConversation

pytestmark = pytest.mark.subsystem

QUESTION = "Which theme do I use for app recordings?"
THEME = "Recordings of the app are made in dark theme."


@pytest.fixture
def world(reload_for_data_dir, tmp_path, monkeypatch):
    """A profile with one memory, a fake search that finds it, and fake models."""
    data = tmp_path / "data"
    threads, kg, extraction, policy, documents = reload_for_data_dir(
        data, "row_bot.threads", "row_bot.knowledge_graph", "row_bot.memory_extraction", "row_bot.memory_policy",
        "row_bot.document_extraction")
    import row_bot.tools.memory_tool  # noqa: F401 - registers the switch
    from row_bot import models
    from row_bot.providers import background
    from row_bot.tools import registry

    monkeypatch.setattr(kg, "_skip_reindex", True)
    monkeypatch.setattr(kg, "repair_projections", lambda **_kwargs: {
        "complete": True, "failures": [], "pending": {"semantic": 0, "wiki": 0}, "wiki_enabled": False})
    monkeypatch.setattr(models, "get_current_model", lambda: "model:openai:gpt-5")
    monkeypatch.setattr(threads, "get_workflow_thread_ids", lambda: set())
    theme = kg.save_entity("preference", "App recordings theme", THEME, source="test",
                           properties={"renewal": (datetime.now() + timedelta(days=1)).date().isoformat()})

    def semantic_search(_query, top_k=5, threshold=0.5, *, accept=None, stats=None, **_kwargs):
        if stats is not None:
            stats["mean"] = 0.37
        return list(filter(accept, [{**kg.get_entity(theme["id"]), "score": 0.8}]))[:top_k]

    monkeypatch.setattr(kg, "semantic_search", semantic_search)
    # Saving asks a model how a new fact stands to the saved ones: here, always something new.
    monkeypatch.setattr(background, "invoke_background", lambda *_a, **_k: json.dumps({"decisions": [
        {"fact": 1, "action": "add", "memory_id": "", "subject": "", "text": ""}]}))
    registry.set_enabled("memory", True)
    return SimpleNamespace(data=data, tmp=tmp_path, threads=threads, kg=kg, extraction=extraction, policy=policy,
                           documents=documents, registry=registry, theme=theme, monkeypatch=monkeypatch,
                           reload=reload_for_data_dir, switch=lambda on: registry.set_enabled("memory", on))


def _subjects(world) -> set[str]:
    return {entity["subject"] for entity in world.kg.list_entities(limit=1000)}


def _chat(world, thread_id: str, *turns: tuple[str, datetime | None]) -> None:
    """A chat's turns: what the person said and when each turn began (None: it kept no time)."""
    if thread_id not in {row[0] for row in world.threads._list_threads()}:
        world.threads.create_thread(thread_id, thread_id=thread_id, seed_default_skills=False)
    held = len(world.threads.get_latest_checkpoint_messages(thread_id))
    messages = []
    for index, (said, began) in enumerate(turns, start=held):
        messages.append(HumanMessage(id=f"{thread_id}-h{index}", content=said))
        if began is not None:
            messages.append(HumanMessage(id=f"{thread_id}-c{index}", content="[context]", additional_kwargs={
                "row_bot_turn_context": {"turn_id": f"{thread_id}-{index}", "at": began.isoformat()}}))
        messages.append(AIMessage(id=f"{thread_id}-a{index}", content="All right."))
    assert world.threads.append_checkpoint_messages(thread_id, messages)


def _reader(world, reply: list[dict] | None = None, during: Callable[[], None] = lambda: None) -> list[str]:
    """The model that reads chats for facts: what it was sent. *during* happens while it answers."""
    sent: list[str] = []

    def extract(text, **_kwargs):
        sent.append(text)
        during()
        return [dict(entry) for entry in reply or []]

    world.monkeypatch.setattr(world.extraction, "_extract_from_conversation", extract)
    return sent


# ── Every path, on and off ───────────────────────────────────────────────────
# Each returns what it recalled or saved: something with memory on, nothing with it off. *flip* sets the switch.


def _recall_in(surface: str):
    """What the model is sent at the start of a turn there, when it holds the saved memory."""

    def path(world, flip):
        from row_bot import agent, memory_policy

        recall, begin = memory_policy.build_auto_recall, agent._set_active_runtime_context
        turn = AgentConversation(agent, world.monkeypatch)
        world.monkeypatch.setattr(memory_policy, "build_auto_recall", recall)
        world.monkeypatch.setattr(agent, "_set_active_runtime_context",
                                  lambda **kwargs: begin(**{**kwargs, "runtime_surface": surface}))
        world.monkeypatch.setattr(agent, "is_background_workflow", lambda: surface == "workflow")
        turn.say(QUESTION)
        flip()
        return [THEME] * any(THEME in str(message.content) for message in turn.request())

    return path


def _recall_in_live_voice(world, flip):
    from row_bot.application import client_voice

    flip()
    return client_voice._recalled([QUESTION], "")


def _search_from_an_editor(world, flip):
    from row_bot.editors import service

    flip()
    return THEME in service.search_memory({"query": QUESTION}).text


def _live_page(world, flip):
    from row_bot.application import surface_sources

    flip()
    try:
        return surface_sources._memory({"query": "App recordings theme"})
    except surface_sources.SourceProblem:
        return []


def _tools_a_running_turn_holds(world, flip):
    """A turn or workflow that began with memory on still holds the tools when it goes off."""
    from row_bot.tools.registry import get_tool

    tools = {tool.name: tool for tool in get_tool("memory").as_langchain_tools()}
    before = _subjects(world)
    flip()
    found = tools["search_memory"].invoke({"query": QUESTION, "category": "preference"}) + tools["list_memories"].invoke({})
    tools["save_memory"].invoke({"category": "fact", "subject": "Kettle", "content": "The kettle is red."})
    return [THEME] * (THEME in found) + sorted(_subjects(world) - before)


def _wiki_articles(world, flip):
    (wiki,) = world.reload(None, "row_bot.wiki_vault")
    wiki.set_vault_path(str(world.tmp / "vault"))
    wiki.set_enabled(True)
    wiki.export_entity(world.kg.update_entity(world.theme["id"], THEME + " " + "The titles stay on screen. " * 12))
    from row_bot.tools import wiki_tool

    flip()
    return [text for text in (wiki_tool._read_article("App recordings theme"), wiki_tool._search_wiki("dark theme"))
            if "dark theme" in text and "No wiki articles" not in text]


def _dates_proactive_reads(world, flip):
    from row_bot.proactive.dates import DatesWatcher

    flip()
    found, _cursor = DatesWatcher().scan({}, datetime.now().timestamp())
    return found


def _a_date_waiting_to_be_brought_up(world, flip):
    from row_bot.proactive.dates import DatesWatcher

    [found], _cursor = DatesWatcher().scan({}, datetime.now().timestamp())
    flip()
    moment = {"evidence": [{"id": world.theme["id"], "seen": found.evidence[0].seen}], "dedupe_key": found.key}
    return DatesWatcher().recheck(moment, datetime.now().timestamp())


def _reading_chats(world, flip):
    """The two-hourly timer and the look after start-up both come here."""
    sent = _reader(world, [{"category": "person", "subject": "Miso", "content": "Miso is the user's cat."}])
    world.monkeypatch.setattr(world.extraction, "is_app_idle", lambda: True)
    _chat(world, "pets", ("I adopted a cat called Miso.", datetime.now(timezone.utc)))
    before = _subjects(world)
    flip()
    world.extraction.run_extraction_if_idle()
    return sent + sorted(_subjects(world) - before)


def _reading_a_document(world, flip):
    documents = world.documents
    source = world.tmp / "atlas.txt"
    source.write_text("Atlas is a survey of the northern coast. " * 40, encoding="utf-8")
    asked: list[str] = []
    copied: list[str] = []
    world.monkeypatch.setattr(documents, "_copy_to_vault_raw", lambda *_a, **_k: copied.append("copy"))
    world.monkeypatch.setattr(documents, "_map_summarize_window",
                              lambda text, *_a, **_k: asked.append("read") or "A summary of the coast survey.")
    world.monkeypatch.setattr(documents, "_reduce_summaries", lambda *_a: "An article about the coast survey. " * 5)
    world.monkeypatch.setattr(documents, "_extract_from_summary", lambda *_a: [
        {"category": "concept", "subject": "Coast survey", "content": "The survey covers the northern coast."}])
    before = _subjects(world)
    flip()
    assert documents.extract_from_document(str(source), "atlas.txt")["status"] == "completed"
    assert copied  # The vault's copy of the person's document is theirs, not a memory.
    return asked + sorted(_subjects(world) - before)


def _dream_cycle(world, flip):
    """A night: two memories of one thing, which it compares, merges and links."""
    (dream,) = world.reload(None, "row_bot.dream_cycle")
    from row_bot import insights

    twin = world.kg.save_entity("preference", "Theme for app recordings", "App recordings use a dark theme.")
    world.monkeypatch.setattr(world.kg, "semantic_search", lambda *_a, accept=None, **_k: [
        {**entity, "score": 0.97} for entity in world.kg.list_entities(limit=10)])
    world.monkeypatch.setattr(insights, "auto_prune", lambda: 0)
    world.monkeypatch.setattr(insights, "set_last_analysis", lambda: None)
    world.monkeypatch.setattr(dream, "_prepare_tomorrow", lambda *_a: None)
    dream._save_config({**dream._load_config(), "min_entities": 2})
    asked: list[str] = []

    def model(prompt, **_kwargs):
        if "self-analysis engine" in prompt:
            return '{"insights": []}'  # Row-Bot's own health: not memory, it goes on.
        asked.append(prompt[:40])
        if "read alike" in prompt:
            return json.dumps({"decisions": [{"pair": 1, "decision": "same", "reason": "fixture"}]})
        return json.dumps({"description": THEME + " App recordings use it."})

    world.monkeypatch.setattr(dream, "_llm_call", model)
    flip()
    summary = dream.run_dream_cycle()
    gone = [entity for entity in (world.theme, twin) if world.kg.get_entity(entity["id"]) is None]
    assert bool(gone) == bool(summary["merges"])
    return asked + gone


PATHS: dict[str, Callable] = {
    "recall in a chat": _recall_in("normal_chat"),
    "recall in a channel": _recall_in("channel"),
    "recall in a workflow": _recall_in("workflow"),
    "recall in a helper agent": _recall_in("agent_child"),
    "recall in a goal": _recall_in("goal"),
    "recall in live voice": _recall_in_live_voice,
    "search from a connected editor": _search_from_an_editor,
    "memories on a live page": _live_page,
    "memory tools a running turn holds": _tools_a_running_turn_holds,
    "wiki articles the agent reads": _wiki_articles,
    "dates Proactive reads": _dates_proactive_reads,
    "a date Proactive is about to bring up": _a_date_waiting_to_be_brought_up,
    "reading chats for facts": _reading_chats,
    "taking memories from a document": _reading_a_document,
    "Dream Cycle": _dream_cycle,
}


@pytest.mark.parametrize("path", PATHS)
def test_with_memory_on_it_works_and_with_memory_off_it_does_nothing(world, path) -> None:
    pass_ = PATHS[path]
    if path in {"Dream Cycle", "reading chats for facts", "taking memories from a document"}:
        # These change the profile: the off run comes first and must leave everything for the on run.
        assert not pass_(world, lambda: world.switch(False))
        return
    assert pass_(world, lambda: None)
    assert not pass_(world, lambda: world.switch(False))


@pytest.mark.parametrize("path", ["Dream Cycle", "reading chats for facts", "taking memories from a document"])
def test_the_paths_that_save_do_save_while_memory_is_on(world, path) -> None:
    assert PATHS[path](world, lambda: None)


# ── Nothing new may forget to ask ────────────────────────────────────────────

_USES_MEMORIES = {
    "save_entity", "update_entity", "add_relation", "save_memory", "update_memory", "_dedup_and_save",
    "build_auto_recall", "retrieve_memory_candidates", "search_entities", "find_by_subject", "list_entities",
    "iter_entities_snapshot", "list_entity_summaries", "search_vault", "read_article", "graph_enhanced_recall",
}
# Row-Bot's own paths, which ask whether memory is on: run in PATHS, or in the test named.
_ASKS = {
    "agent.py", "application/client_voice.py", "memory_policy.py", "editors/service.py",
    "application/surface_sources.py", "tools/memory_tool.py", "tools/wiki_tool.py", "proactive/sources.py",
    "memory_extraction.py", "memory_reconcile.py", "document_extraction.py", "dream_cycle.py",
    "learning/changes.py",  # test_learning_changes.py: a lesson used by itself waits while memory is off
    "learning/diagnosis.py",  # test_learning_diagnosis.py: the lessons it is told about
}
# What only stores memories, or runs because the person asked for it: these work with memory off too.
_DOES_NOT_ASK = {
    "knowledge_graph.py": "the store itself",
    "memory.py": "the store's older names",
    "memory_evolution.py": "the store's records of a change",
    "memory_traces.py": "takes a deleted memory's words out of Row-Bot's other files",
    "project_memory.py": "whose a memory is, and letting a deleted project's go",
    "wiki_vault.py": "writes the vault, and brings back what the person edited in it",
    "documents.py": "removes a document's memories with it",
    "application/knowledge_commands.py": "editing in Knowledge",
    "application/knowledge_relations.py": "linking in Knowledge",
    "application/memory_import.py": "an import the person started",
    "application/memory_review.py": "clean-up suggestions the person opened and chose",
    "application/used_memories.py": "undoing a change from the chat",
    "earlier_texts.py": "adding back what an earlier copy says, sentence by sentence, in Knowledge",
    "unasked_changes.py": "putting back what an update changed, by the person's press",
    "application/client_learning.py": "lists lessons on Learning's page",
    "learning/eval_worker.py": "a throwaway profile a test runs in",
}


def test_every_module_that_uses_memories_is_accounted_for() -> None:
    import row_bot

    root = Path(row_bot.__file__).parent
    using = set()
    for path in root.rglob("*.py"):
        called = {getattr(node.func, "attr", getattr(node.func, "id", "")) for node in ast.walk(
            ast.parse(path.read_text(encoding="utf-8"))) if isinstance(node, ast.Call)}
        if called & _USES_MEMORIES:
            using.add(path.relative_to(root).as_posix())
    unlisted = using - _ASKS - set(_DOES_NOT_ASK)
    assert not unlisted, (f"{sorted(unlisted)} recall or save memories. If Row-Bot does it by itself, ask "
                          "memory_switch.memory_on() first and add the path to PATHS; if only the person does, say so "
                          "in _DOES_NOT_ASK.")


# ── Switched off part-way ────────────────────────────────────────────────────

def test_a_chat_being_read_when_memory_goes_off_saves_nothing_and_is_read_again_once_on(world) -> None:
    fact = [{"category": "person", "subject": "Miso", "content": "Miso is the user's cat."}]
    sent = _reader(world, fact, during=lambda: world.switch(False))
    for name in ("one", "two"):
        _chat(world, name, (f"I adopted a cat called Miso ({name}).", datetime.now(timezone.utc) - timedelta(minutes=1)))

    assert world.extraction.run_extraction() == 0

    assert len(sent) == 1 and "Miso" not in _subjects(world)
    world.switch(True)
    sent = _reader(world, fact)
    world.extraction.run_extraction()
    assert len(sent) == 2 and "Miso" in _subjects(world)  # Said before it went off: still read.


def test_a_document_being_read_when_memory_goes_off_stops_there(world) -> None:
    read: list[str] = []
    documents, patch = world.documents, world.monkeypatch
    source = world.tmp / "long.txt"
    source.write_text("text", encoding="utf-8")
    patch.setattr(documents, "_copy_to_vault_raw", lambda *_a, **_k: None)
    patch.setattr(documents, "iter_extraction_windows", lambda _pages, **_k: iter(["first", "second", "third"]))
    patch.setattr(documents, "_map_summarize_window",
                  lambda text, *_a, **_k: read.append(text) or world.switch(False) or "A summary.")
    before = _subjects(world)

    result = documents.extract_from_document(str(source), "long.txt")

    assert (result["status"], result["entities_saved"]) == ("completed", 0)
    assert read == ["first"] and _subjects(world) == before


def test_a_long_documents_summaries_are_not_combined_further_once_memory_is_off(world) -> None:
    combined: list[int] = []
    documents, patch = world.documents, world.monkeypatch
    sections = [f"section {number}" for number in range(documents.REDUCTION_GROUP_SIZE * 2)]
    source = world.tmp / "long.txt"
    source.write_text("text", encoding="utf-8")
    patch.setattr(documents, "_copy_to_vault_raw", lambda *_a, **_k: None)
    patch.setattr(documents, "iter_extraction_windows", lambda _pages, **_k: iter(sections))
    patch.setattr(documents, "_map_summarize_window", lambda *_a, **_k: "A summary.")
    patch.setattr(documents, "_reduce_summaries",
                  lambda _title, group: combined.append(len(group)) or world.switch(False) or "An article." * 20)
    before = _subjects(world)

    result = documents.extract_from_document(str(source), "long.txt")

    assert (result["status"], result["entities_saved"]) == ("completed", 0)
    assert len(combined) == 1 and _subjects(world) == before


# ── What was said while it was off ───────────────────────────────────────────

def test_what_is_said_while_memory_is_off_is_never_read_and_what_came_before_and_after_is(world, monkeypatch) -> None:
    from row_bot import memory_switch

    start = datetime.now(timezone.utc) - timedelta(hours=10)
    at = lambda hours: start + timedelta(hours=hours)  # noqa: E731
    clock = iter([at(2), at(4)])
    monkeypatch.setattr(memory_switch, "_now", lambda: next(clock))
    world.switch(False)
    world.switch(True)
    _chat(world, "long", ("BEFORE it went off.", at(1)), ("WHILE it was off.", at(3)), ("AFTER it came back.", at(5)))
    sent = _reader(world)

    world.extraction.run_extraction()
    world.extraction.run_extraction()

    read = "\n".join(sent)  # A window holds one day, so this may be two.
    assert "BEFORE" in read and "AFTER" in read and "WHILE" not in read


def _switched_on(world, _switch) -> None:
    world.switch(True)


def _settled(world, switch) -> None:
    """An older Row-Bot turned it on in the file, without noting when."""
    path = world.data / "tools_config.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["tools"]["memory"] = True
    path.write_text(json.dumps(document), encoding="utf-8")
    world.registry.reload_saved_config()
    switch.settle()


def _reset(world, switch) -> None:
    path = world.data / "tools_config.json"
    path.write_text(json.dumps(switch.off_before_reset()), encoding="utf-8")
    world.registry.reload_saved_config()


@pytest.mark.parametrize("comes_on", [_switched_on, _settled, _reset])
def test_a_turn_begun_in_the_very_second_memory_came_on_counts_as_said_before(world, monkeypatch, comes_on) -> None:
    """Both times are kept in whole seconds, so which came first isn't known: it isn't read."""
    from row_bot import memory_switch

    second = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
    monkeypatch.setattr(memory_switch, "_now", lambda: second)
    world.switch(False)
    comes_on(world, memory_switch)

    off = memory_switch.off_periods()
    assert memory_switch.memory_on() and off.covers(second)
    assert not off.covers(second + timedelta(seconds=1))


def test_a_turn_that_kept_no_time_is_read_only_when_it_can_not_be_from_then(world, monkeypatch) -> None:
    from row_bot import memory_switch

    start = datetime.now(timezone.utc) - timedelta(hours=10)
    at = lambda hours: start + timedelta(hours=hours)  # noqa: E731
    clock = iter([at(2), at(4)])
    monkeypatch.setattr(memory_switch, "_now", lambda: next(clock))
    world.switch(False)
    world.switch(True)
    _chat(world, "mixed", ("ONE, at a known time.", at(0)), ("TWO, with none.", None), ("THREE, known.", at(1)),
          ("FOUR, with none.", None), ("FIVE, known.", at(5)), ("SIX, with none.", None), ("SEVEN, known.", at(6)))
    sent = _reader(world)

    world.extraction.run_extraction()

    read = "\n".join(sent)  # A window holds one day, so this may be two.
    assert [word for word in ("ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN") if word in read] == [
        "ONE", "TWO", "THREE", "FIVE", "SIX", "SEVEN"]


def test_memory_found_off_with_no_start_kept_leaves_everything_until_now_unread(world) -> None:
    """Switched off by a Row-Bot that didn't keep when (its chats were off the record then too)."""
    path = world.data / "tools_config.json"
    path.write_text(json.dumps({"tools": {"memory": False}}), encoding="utf-8")
    world.registry.reload_saved_config()
    _chat(world, "old", ("WHILE it was off.", datetime.now(timezone.utc) - timedelta(days=3)))
    world.switch(True)
    _chat(world, "old", ("AFTER it came back.", datetime.now(timezone.utc) + timedelta(seconds=1)))
    sent = _reader(world)

    world.extraction.run_extraction()

    read = "\n".join(sent)  # A window holds one day, so this may be two.
    assert "AFTER" in read and "WHILE" not in read


# ── The switch ───────────────────────────────────────────────────────────────

def test_settings_that_can_not_be_read_count_as_off(world) -> None:
    from row_bot import memory_switch, tool_configuration

    assert memory_switch.memory_on()
    (world.data / "tools_config.json").write_text("{ not json", encoding="utf-8")

    assert not memory_switch.memory_on()
    assert not _recall_in("normal_chat")(world, lambda: None)
    assert tool_configuration.set_aside_unreadable()  # Reset: back to the defaults.
    assert memory_switch.memory_on()
    # Whether it was off is lost with the file, so nothing said until then is read.
    assert memory_switch.off_periods().covers(datetime.now(timezone.utc) - timedelta(days=30))
    assert not memory_switch.off_periods().covers(datetime.now(timezone.utc) + timedelta(seconds=1))


def test_the_settings_page_keeps_when_memory_was_off_as_the_agents_switch_does(world) -> None:
    from row_bot import memory_switch
    from row_bot.application import settings_commands

    settings_commands._write_tool_setting(world.data, "knowledge", "memory_enabled", False)
    assert not memory_switch.memory_on() and memory_switch.off_periods().covers(datetime.now(timezone.utc))
    settings_commands._write_tool_setting(world.data, "knowledge", "memory_enabled", True)

    assert memory_switch.memory_on()
    [(began, ended)] = memory_switch.off_periods().periods
    assert began is not None and ended is not None and began <= ended


def test_saving_other_tool_settings_keeps_when_memory_was_off(world) -> None:
    from row_bot import memory_switch

    world.switch(False)
    kept = memory_switch.off_periods()
    world.switch(False)  # Said twice: still the first time.
    world.registry.set_tool_config("memory", "example", "value")

    assert memory_switch.off_periods() == kept and kept


def test_what_the_person_does_themself_still_works(world) -> None:
    """An import reads and saves; forgetting deletes (its tool, in a turn that still holds it)."""
    from row_bot.tools.registry import get_tool

    delete = next(tool for tool in get_tool("memory").as_langchain_tools() if tool.name == "delete_memory")
    world.switch(False)

    saved = world.extraction._dedup_and_save(
        [{"category": "person", "subject": "Dana", "content": "Dana is the user's sister."}], source="import:notes")
    delete.func(memory_id=world.theme["id"])

    assert saved and _subjects(world) >= {"Dana"} and world.kg.get_entity(world.theme["id"]) is None


@pytest.mark.parametrize("small_context", [False, True])
def test_the_model_is_told_that_memory_is_off_and_not_to_save(world, small_context) -> None:
    """Without it, it told a person "it's not in your memory" and offered to remember (qwen3.8:27b, 25 Dec)."""
    from row_bot import prompts

    on = prompts.get_agent_system_prompt(small_context=small_context)
    world.switch(False)
    off = prompts.get_agent_system_prompt(small_context=small_context)
    world.switch(True)

    assert "MEMORY IS OFF" in off and "MEMORY IS OFF" not in on
    assert "save_memory" not in off
    # How to turn it on again: a model that wasn't told said Row-Bot can't.
    assert "'memory:on'" in off
    assert prompts.get_agent_system_prompt(small_context=small_context) == on


def test_with_memory_off_the_model_reads_it_in_a_chats_request(world) -> None:
    from row_bot import agent

    turn = AgentConversation(agent, world.monkeypatch)
    turn.say(QUESTION)
    world.switch(False)

    assert "MEMORY IS OFF" in str(turn.request()[0].content)


def test_what_a_turn_says_of_memory_off_an_app_and_a_deleted_memory_stand_together(world, monkeypatch) -> None:
    """The note on a deleted memory stays while memory is off: it explains earlier answers and recalls nothing."""
    from row_bot import agent, memory_policy, turn_context

    recall, begin = memory_policy.build_auto_recall, agent._set_active_runtime_context

    def in_a_chat_with_the_setup_tool(**kwargs):
        begin(**{**kwargs, "enabled_tool_names": ("filesystem", "conversation_setup", "row_bot_status")})
        agent._current_effective_tool_parent_names_var.set(("filesystem", "conversation_setup", "row_bot_status"))

    monkeypatch.setattr(agent, "_set_active_runtime_context", in_a_chat_with_the_setup_tool)
    monkeypatch.setattr(agent, "_code_folder", lambda: "")
    turn = AgentConversation(agent, monkeypatch)
    monkeypatch.setattr(memory_policy, "build_auto_recall", recall)
    turn.say(QUESTION)
    assert THEME in str(turn.request())
    turn.answer("The dark one.")

    world.switch(False)
    assert world.kg.delete_entity(world.theme["id"])
    turn.say("Find my poster designs in Canva")
    system, *_earlier, last = turn.request()
    now = str(last.content)

    assert "MEMORY IS OFF" in str(system.content)
    assert "APPS THIS MESSAGE ASKS FOR, NOT CONNECTED: Canva" in now
    assert now.count(turn_context.DELETED_NOTE) == 1
    assert "(memory)" not in now  # Not also listed as a tool that's off: the system prompt says it.
    assert THEME not in str([system, *_earlier, last])

    turn.answer("Here is the card.")
    turn.say("Thanks")
    assert turn_context.DELETED_NOTE not in str(turn.request()[-1].content)  # Said once.


def test_the_wiki_says_memory_is_off_instead_of_that_nothing_is_there(world) -> None:
    from row_bot import memory_switch

    (wiki,) = world.reload(None, "row_bot.wiki_vault")
    wiki.set_vault_path(str(world.tmp / "vault"))
    wiki.set_enabled(True)
    from row_bot.tools import wiki_tool

    assert "memory search finds them" in wiki_tool._search_wiki("no such words")
    world.switch(False)
    assert "memory search" not in wiki_tool._search_wiki("no such words")
    for said in (wiki_tool._read_article("App recordings theme"), wiki_tool._search_wiki("dark theme")):
        assert memory_switch.MEMORY_OFF in said


def test_row_bot_tells_the_person_what_off_means_from_the_tools_result(world) -> None:
    from row_bot import self_settings

    said = self_settings.tool_change("memory", "Memory", False).apply()

    assert not world.registry.is_enabled("memory")
    for fact in ("recalls no memories and saves no new ones", "kept", "never read for memories later",
                 "already recalled in this chat are still in it", "/settings/knowledge"):
        assert fact in said
