from __future__ import annotations

import json
import sys
from types import ModuleType

import pytest

from tests.fixtures.memory_stack import chat_turn, fresh_memory_stack


pytestmark = pytest.mark.subsystem


def test_memory_tool_exposes_expected_subtools_and_delete_is_destructive(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    tool = stack["memory_tool"].MemoryTool()

    subtools = {subtool.name for subtool in tool.as_langchain_tools()}

    assert subtools == {
        "save_memory",
        "search_memory",
        "list_memories",
        "update_memory",
        "delete_memory",
        "link_memories",
        "explore_connections",
    }
    assert tool.enabled_by_default is True
    assert tool.required_api_keys == {}
    assert tool.destructive_tool_names == {"delete_memory"}
    assert "save_memory" in tool.execute("anything")


def test_the_question_before_a_memory_is_deleted_says_which_memory(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    from row_bot import agent

    saved = stack["memory"].save_memory("fact", "Blue teapot", "The blue teapot\nholds nine cups.")
    question = agent._enrich_description("delete_memory", "Delete memory", repr(saved["id"]), {"memory_id": saved["id"]})
    gone = agent._enrich_description("delete_memory", "Delete memory", "'gone'", {"memory_id": "gone"})

    assert question == ("Delete memory: Blue teapot: The blue teapot holds nine cups.\n"
                        "Messages in this chat that mention it stay until you delete the chat.")
    assert gone == "Delete memory: 'gone'"


def test_an_id_that_is_no_memory_is_refused_before_anyone_is_asked(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    """A chat gave delete_memory a link's ID, and the card showed only that number (U140)."""
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    from row_bot import agent

    asked = []
    monkeypatch.setattr(agent, "interrupt", lambda payload: asked.append(payload["description"]) or True)
    monkeypatch.setattr(agent, "get_approval_mode", lambda: "approve")
    kg = stack["kg"]
    ada, sea = (stack["memory"].save_memory("fact", name, f"{name} is by the sea all year.")["id"] for name in ("Ada", "Harbour"))
    link = kg.add_relation(ada, sea, "lives_in")["id"]
    delete = next(tool for tool in stack["memory_tool"].MemoryTool().as_langchain_tools() if tool.name == "delete_memory")
    agent._gate_changes([delete], {"delete_memory"}, "approve")

    of_link, of_nothing = (delete.invoke({"memory_id": given}) for given in (link, "f586db8a8b71"))

    assert asked == []
    assert "link between two memories" in of_link and "search_memory" in of_nothing
    assert of_link.startswith("Nothing was deleted") and of_nothing.startswith("Nothing was deleted")
    assert kg.get_entity(ada) and kg.get_entity(sea) and kg.is_relation(link)

    assert "deleted" in delete.invoke({"memory_id": ada})
    assert len(asked) == 1 and asked[0].startswith("Delete memory: Ada: Ada is by the sea")
    assert kg.get_entity(ada) is None


def test_optional_tool_import_failure_drops_only_what_it_left_broken(monkeypatch, request) -> None:
    """A failed optional tool drops its orphans, never a module another thread imported meanwhile (RM4)."""
    import row_bot.tools as tools_pkg

    meanwhile, orphan = "row_bot.tools.imported_meanwhile", "rm4_failed_optional_dependency.part"
    request.addfinalizer(lambda: [sys.modules.pop(name, None) for name in (meanwhile, orphan)])

    def fail_import(_module_name: str) -> None:
        sys.modules[meanwhile] = ModuleType(meanwhile)  # Its package is loaded: another thread's import.
        sys.modules[orphan] = ModuleType(orphan)  # Its package failed with the optional tool.
        raise RuntimeError("optional dependency exploded")

    monkeypatch.setattr(tools_pkg.importlib, "import_module", fail_import)

    tools_pkg._import_tool_module("row_bot.tools.optional_broken", optional=True)
    assert meanwhile in sys.modules
    assert orphan not in sys.modules
    with pytest.raises(RuntimeError, match="optional dependency exploded"):
        tools_pkg._import_tool_module("row_bot.tools.required_broken", optional=False)


def test_memory_tool_save_list_update_delete_uses_isolated_memory_store(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    memory_tool = stack["memory_tool"]
    monkeypatch.setattr(memory_tool, "_check_contradiction", lambda *_args, **_kwargs: None)

    saved = memory_tool._save_memory("project", "Atlas Tool", "Atlas has a timeline.", "atlas,work")
    updated = memory_tool._save_memory("project", "Atlas Tool", "Atlas has a timeline and launch plan.", "atlas")
    listed = json.loads(memory_tool._list_memories("project"))
    memory_id = listed[0]["id"]
    with chat_turn(memory_tool._list_memories("project")):
        update_result = memory_tool._update_memory(
            memory_id,
            "Atlas launch plan moved to Friday.",
            subject="Atlas Launch Tool",
            entity_type="project",
            aliases="Launch Atlas",
            tags="launch,atlas",
        )

    assert "Memory saved successfully" in saved
    assert "Memory updated (merged with an existing one)" in updated
    assert listed[0]["content"] == "Atlas has a timeline and launch plan."
    assert listed[0]["subject"] == "Atlas Tool"
    assert listed[0]["category"] == "project"
    assert "Memory updated successfully" in update_result
    assert "Atlas Launch Tool" in update_result
    assert stack["memory"].find_by_subject(None, "Launch Atlas")["id"] == memory_id
    assert memory_tool._delete_memory(memory_id) == (
        f"Memory '{memory_id}' deleted. Messages in this chat that mention it stay until you delete the chat.")
    assert f"no memory has the ID '{memory_id}'" in memory_tool._delete_memory(memory_id)
    assert memory_tool._list_memories("project") == "No memories in category 'project'."


@pytest.mark.parametrize("name, given, optional, answers", [
    ("save_memory", {"category": "fact", "subject": "Teapot", "content": "The teapot is blue."}, ["tags"], "Content: The teapot"),
    ("search_memory", {"query": "Alice"}, ["category"], '"Alice"'),
    ("list_memories", {}, ["category"], '"Alice"'),
    ("update_memory", {"content": "Alice paints."}, ["subject", "entity_type", "aliases", "tags"], "Subject: Alice\nType: person"),
    ("explore_connections", {"entity_id": "Alice"}, ["hops"], "Bob"),
])
def test_a_memory_tool_takes_null_for_an_optional_value_as_left_out(
        name, given, optional, answers, tmp_path, monkeypatch, reload_for_data_dir) -> None:
    """qwen3.8:27b sends null for a category it doesn't want: a search failed on it."""
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    kg, memory_tool = stack["kg"], stack["memory_tool"]
    alice = kg.save_entity("person", "Alice", "Alice sails.", aliases="Al", tags="friend")
    kg.add_relation(alice["id"], kg.save_entity("person", "Bob", "Bob cooks.")["id"], "knows")
    if name == "update_memory":
        given = {"memory_id": alice["id"], **given}
    tool = next(tool for tool in memory_tool.MemoryTool().as_langchain_tools() if tool.name == name)

    left_out, null = tool.invoke(given), tool.invoke({**given, **dict.fromkeys(optional)})
    assert answers in left_out and answers in null
    if name == "update_memory":
        kept = kg.get_entity(alice["id"])
        assert (kept["aliases"], kept["tags"]) == ("Al", "friend")


def test_memory_tool_saves_without_a_local_search_model_and_indexes_later(
    tmp_path, monkeypatch, reload_for_data_dir
) -> None:
    from huggingface_hub.errors import LocalEntryNotFoundError

    # embedding_providers copies the settings functions when it is imported: before the patches below, or it keeps them.
    from row_bot import embedding_config, embedding_providers  # noqa: F401

    kg, memory, _evolution, memory_tool, wiki_vault = reload_for_data_dir(
        tmp_path / "row-bot-data",
        "row_bot.knowledge_graph",
        "row_bot.memory",
        "row_bot.memory_evolution",
        "row_bot.tools.memory_tool",
        "row_bot.wiki_vault",
    )
    monkeypatch.setattr(kg, "_skip_reindex", False)
    monkeypatch.setattr(wiki_vault, "is_enabled", lambda: False)
    monkeypatch.setattr(memory_tool, "_check_contradiction", lambda *_args, **_kwargs: None)
    fingerprint = {"version": 1, "provider": "fake", "model": "absent-v1", "dimension": 3, "normalize": True}
    monkeypatch.setattr(embedding_config, "get_embedding_config", lambda: {"batch_size": 32})
    monkeypatch.setattr(embedding_config, "active_embedding_metadata", lambda *_a, **_kw: dict(fingerprint))

    def model_not_downloaded(**_kwargs):
        # What a cache-only load raises when the model was never downloaded.
        raise LocalEntryNotFoundError("Cannot find an appropriate cached snapshot folder on the local disk.")

    monkeypatch.setattr(kg, "_get_embedding_model", model_not_downloaded)

    saved = memory_tool._save_memory("preference", "Tea Tool", "The user prefers oolong tea.")
    memory_id = memory.find_by_subject("preference", "Tea Tool")["id"]
    from row_bot.providers import background

    # The turn's model decides how the saved memory reads now; matching by meaning is unavailable.
    monkeypatch.setattr(background, "invoke_background", lambda *_a, **_kw: json.dumps({"decisions": [{
        "fact": 1, "action": "update", "memory_id": memory_id,
        "text": "The user prefers oolong tea, brewed at 90 degrees."}]}))
    merged = memory_tool._save_memory("preference", "Tea Tool", "The user brews it at 90 degrees.")
    with chat_turn(merged):
        updated = memory_tool._update_memory(memory_id, "The user prefers oolong tea brewed at 90 degrees.")

    assert saved.startswith("Memory saved successfully")
    assert merged.startswith("Memory updated (merged with an existing one)")
    assert updated.startswith("Memory updated successfully")
    assert [row["id"] for row in memory.list_memories()] == [memory_id]
    assert not kg.memory_vector_status()["ready"]
    diagnostics: dict = {}
    assert [row["id"] for row in kg.retrieve_memory_candidates("oolong", diagnostics=diagnostics)] == [memory_id]
    assert diagnostics["semantic_status"] == "fallback"

    class DownloadedModel:
        def embed_documents(self, texts):
            return [[float(len(text)), 1.0, 2.0] for text in texts]

        def embed_query(self, text):
            return [float(len(text)), 1.0, 2.0]

    monkeypatch.setattr(kg, "_get_embedding_model", lambda **_kwargs: DownloadedModel())
    assert kg.repair_projections()["complete"]
    assert kg.memory_vector_status()["ready"]
    diagnostics = {}
    assert [row["id"] for row in kg.retrieve_memory_candidates("oolong", diagnostics=diagnostics)] == [memory_id]
    assert diagnostics["semantic_status"] == "used"


def test_a_failed_search_by_meaning_is_said_only_where_it_can_have_missed_a_memory(
        tmp_path, monkeypatch, reload_for_data_dir) -> None:
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    memory_tool, kg = stack["memory_tool"], stack["kg"]
    pet = kg.save_entity("person", "Biscuit", "The user's dog.", source="test")
    kg.save_entity("project", "Quote", "The client's quote.", source="test",
                   properties={"chat_project_id": "client"})

    def by_words(_query, *, diagnostics=None, wanted=None, **_kwargs):
        diagnostics.update(semantic_status="fallback", semantic_fallback_code="local_model_missing",
                           semantic_fallback_detail="The search model isn't downloaded yet.")
        return list(filter(wanted, [{**kg.get_entity(pet["id"]), "score": 0.9}]))

    monkeypatch.setattr(memory_tool.kg, "retrieve_memory_candidates", by_words)
    nothing = "No memories found matching that query."
    # Only Biscuit has the word. No place is saved, so none was missed; a project is, and may have been.
    assert memory_tool._search_memory("Biscuit", category="place") == nothing
    missed = memory_tool._search_memory("Biscuit", category="Project")
    assert missed.startswith("Error: Row-Bot couldn't search the saved memories by meaning")
    assert "The search model isn't downloaded yet." in missed
    # In another project's chat that one is left out of the search, and nothing hints at it.
    monkeypatch.setattr(memory_tool, "_chat_project", lambda: "writing")
    assert memory_tool._search_memory("Biscuit", category="project") == nothing


def test_memory_tool_search_formats_properties_and_graph_context(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    memory_tool = stack["memory_tool"]
    touched: list[list[str]] = []

    monkeypatch.setattr(
        memory_tool.kg,
        "retrieve_memory_candidates",
        lambda _query, *, wanted, **_kwargs: [memory for memory in (
            {
                "id": "person-1",
                "category": "person",
                "subject": "Ada Tool",
                "content": "Ada enjoys deterministic tests.",
                "tags": "testing",
                "score": 0.92,
                "source": "live",
                "properties": json.dumps(
                    {
                        "status": "active",
                        "confidence": 0.88,
                        "memory_tier": "core",
                        "review_reason": "",
                    }
                ),
                "updated_at": "2026-06-23T10:11:12",
                "via": "graph",
                "relations": [{"from": "Ada Tool", "type": "works_on", "to": "Row-Bot"}],
            },
            {
                "id": "fact-1",
                "category": "fact",
                "subject": "Skipped Tool",
                "content": "Wrong category.",
                "properties": "{not-json",
            },
        ) if wanted(memory)],
    )
    monkeypatch.setattr(memory_tool.kg, "touch_recalled", lambda ids: touched.append(ids))

    result = memory_tool._search_memory("Ada", category="person")
    payload = json.loads(result)

    assert touched == [["person-1"]]
    # Compact, with empty fields and the default "active" status left out.
    assert "\n" not in result
    assert payload == [
        {
            "id": "person-1",
            "category": "person",
            "subject": "Ada Tool",
            "content": "Ada enjoys deterministic tests.",
            "tags": "testing",
            "relevance": 0.92,
            "source": "live",
            "confidence": 0.88,
            "tier": "core",
            "updated": "2026-06-23T10:11",
            "connected_via": "Ada Tool \u2192 works_on \u2192 Row-Bot",
        }
    ]


def test_memory_tool_links_and_explores_connections_by_subject(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    memory_tool = stack["memory_tool"]
    monkeypatch.setattr(memory_tool, "_check_contradiction", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        memory_tool.kg,
        "to_mermaid",
        lambda *_args, **_kwargs: "graph TD\n  A[User] --> B[Project]\n  B --> C[Coverage]",
    )

    memory_tool._save_memory("person", "Ada Link Tool", "Ada works on Row-Bot.")
    memory_tool._save_memory("project", "Row-Bot Link Tool", "Row-Bot has tools.")

    link_result = memory_tool._link_memories("Ada Link Tool", "Row-Bot Link Tool", "works_on")
    explore_result = memory_tool._explore_connections("Ada Link Tool", hops=99)

    assert "Relationship created successfully" in link_result
    assert "works_on" in link_result
    assert "**Ada Link Tool**" in explore_result
    assert "Relationships (1):" in explore_result
    assert "Row-Bot Link Tool" in explore_result
    assert "```mermaid" in explore_result


def test_memory_tool_missing_link_endpoint_is_reported_without_raising(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    memory_tool = stack["memory_tool"]
    monkeypatch.setattr("time.sleep", lambda _seconds: None)

    assert memory_tool._link_memories("missing", "also missing", "related_to").startswith("Error: source entity")
    assert memory_tool._explore_connections("missing").startswith("Entity 'missing' not found")


def test_linking_to_the_user_links_to_the_persons_own_entity_made_once(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    """M15: in a plain chat 3 of 4 link_memories calls failed with "target entity 'User' not found": nothing had
    made the person's own entity yet. "User" (or "me") is the person: the first link makes their entity, and
    later links, under either name, reach the same one."""
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    memory_tool = stack["memory_tool"]
    monkeypatch.setattr(memory_tool, "_check_contradiction", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    memory_tool._save_memory("person", "Dana", "Dana is starting a new job at a design studio.")
    memory_tool._save_memory("event", "Multnomah Falls hike", "Hiked at Multnomah Falls last Friday.")

    friend = memory_tool._link_memories("User", "Dana", "friend_of")
    hike = memory_tool._link_memories("Multnomah Falls hike", "me", "attended_by")

    assert friend.startswith("Relationship created successfully") and "User --[friend_of]--> Dana" in friend
    assert hike.startswith("Relationship created successfully") and "--> User" in hike
    users = [entity for entity in json.loads(memory_tool._list_memories("person")) if entity["subject"] == "User"]
    assert len(users) == 1
    assert "Relationships (2):" in memory_tool._explore_connections("User")
    # Anyone else who isn't saved is still reported, never made up.
    assert memory_tool._link_memories("User", "Sam", "knows").startswith("Error: target entity 'Sam' not found")
