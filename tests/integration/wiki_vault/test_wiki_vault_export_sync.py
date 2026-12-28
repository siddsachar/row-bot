from __future__ import annotations

import json
import os
import pathlib
import time
from typing import Any

import pytest

from tests.fixtures.memory_stack import chat_turn


pytestmark = [pytest.mark.integration, pytest.mark.subsystem]


def _entity(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": "entity-1",
        "entity_type": "person",
        "subject": "Bob",
        "description": "Bob has enough deterministic content to become a wiki article.",
        "aliases": "Bobby, Robert",
        "tags": "family, friend",
        "properties": json.dumps({"status": "active", "confidence": 0.9}),
        "source": "test",
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-02T00:00:00",
    }
    base.update(overrides)
    return base


def test_wiki_vault_filename_frontmatter_and_markdown_rendering(wiki_stack: dict[str, Any]) -> None:
    wiki_vault = wiki_stack["wiki_vault"]
    wiki_vault.set_enabled(True)

    assert wiki_vault._safe_filename("Hello World") == "Hello World"
    assert wiki_vault._safe_filename('A<B>C:D"E') == "A_B_C_D_E"
    assert wiki_vault._safe_filename("   spaces   ") == "spaces"
    assert wiki_vault._safe_filename("") == "unnamed"
    assert len(wiki_vault._safe_filename("x" * 200)) <= 120

    entity = _entity()
    assert wiki_vault._entity_md_path(entity).name == "Bob.md"
    assert "person" in str(wiki_vault._entity_md_path(entity))

    frontmatter = wiki_vault._render_frontmatter(entity)
    assert frontmatter.startswith("---")
    assert frontmatter.endswith("---")
    assert 'id: "entity-1"' in frontmatter
    assert 'type: person' in frontmatter
    assert 'subject: "Bob"' in frontmatter
    assert "Bobby" in frontmatter
    assert "family" in frontmatter
    assert "confidence" in frontmatter

    markdown = wiki_vault.render_entity_md(entity)
    assert "<!-- Auto-generated" in markdown
    assert "sync back" in markdown
    assert "# Bob" in markdown
    assert "Bob has enough deterministic content" in markdown


def test_wiki_vault_frontmatter_preserves_json_like_ids(wiki_stack: dict[str, Any]) -> None:
    wiki_vault = wiki_stack["wiki_vault"]
    wiki_vault.set_enabled(True)

    for entity_id in ("25e872019289", "123456789012"):
        entity = _entity(id=entity_id, subject=f"Entity {entity_id}")
        md_path = wiki_vault.export_entity(entity)
        assert md_path is not None

        exported = md_path.read_text(encoding="utf-8")
        assert f'id: "{entity_id}"' in exported
        assert wiki_vault.parse_entity_md(md_path)["id"] == entity_id

        legacy_unquoted = exported.replace(f'id: "{entity_id}"', f"id: {entity_id}")
        md_path.write_text(legacy_unquoted, encoding="utf-8")
        assert wiki_vault.parse_entity_md(md_path)["id"] == entity_id


def test_wiki_vault_config_export_search_read_delete_and_stats(wiki_stack: dict[str, Any]) -> None:
    wiki_vault = wiki_stack["wiki_vault"]
    vault = wiki_stack["vault"]

    assert wiki_vault.is_enabled() is False
    assert wiki_vault.export_entity(_entity()) is None

    wiki_vault.set_enabled(True)
    assert wiki_vault.is_enabled() is True
    assert wiki_vault.get_vault_path() == vault.resolve()

    entity = _entity()
    wiki_stack["kg"].restore_entities([entity])  # Row-Bot reads only the articles of memories it has.
    md_path = wiki_vault.export_entity(entity)
    assert md_path is not None
    assert md_path.exists()
    assert md_path.read_text(encoding="utf-8").startswith("<!-- Auto-generated")

    sparse = _entity(id="entity-sparse", subject="Tiny", description="Short")
    assert wiki_vault.export_entity(sparse) is None
    assert not wiki_vault._entity_md_path(sparse).exists()

    hits = wiki_vault.search_vault("Bob")
    assert hits
    assert hits[0]["title"] == "Bob"
    assert hits[0]["entity_id"] == "entity-1"
    assert wiki_vault.search_vault("zzzz-no-hit") == []

    article = wiki_vault.read_article("Bob")
    assert article is not None
    assert "# Bob" in article

    conv_path = wiki_vault.export_conversation(
        "thread-1",
        [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi there"},
        ],
        "Test Chat",
    )
    assert conv_path is not None
    conv_text = conv_path.read_text(encoding="utf-8")
    assert "**You:** Hello" in conv_text
    assert "**Row-Bot:** Hi there" in conv_text

    stats = wiki_vault.get_vault_stats()
    assert stats["articles"] >= 1
    assert stats["conversations"] == 1
    assert stats["enabled"] is True

    wiki_vault.delete_entity_md(entity)
    assert not md_path.exists()


def test_an_exported_conversation_replaces_only_its_own_earlier_export(wiki_stack: dict[str, Any]) -> None:
    wiki_vault = wiki_stack["wiki_vault"]
    wiki_vault.set_enabled(True)
    first = [{"role": "user", "content": "Hello"}]
    more = [*first, {"role": "assistant", "content": "Hi there"}]

    path = wiki_vault.export_conversation("thread-1", first, "Plans")
    assert wiki_vault.export_conversation("thread-1", more, "Plans") == path
    assert "Hi there" in path.read_text(encoding="utf-8")

    # Another conversation of the same name.
    other = wiki_vault.export_conversation("thread-2", first, "Plans")
    assert other.name == "Plans (2).md" and "thread-1" in path.read_text(encoding="utf-8")

    # A page of the person's own, and an export they wrote in.
    page = path.with_name("Garden.md")
    page.write_text("My own notes", encoding="utf-8")
    assert wiki_vault.export_conversation("thread-1", first, "Garden").name == "Garden (2).md"
    assert page.read_text(encoding="utf-8") == "My own notes"
    path.write_text(path.read_text(encoding="utf-8") + "\nMy remark", encoding="utf-8")
    kept = path.read_text(encoding="utf-8")
    assert wiki_vault.export_conversation("thread-1", more, "Plans").name == "Plans (3).md"
    assert path.read_text(encoding="utf-8") == kept

    # An export with messages the chat no longer has.
    assert wiki_vault.export_conversation("thread-1", first, "Plans").name == "Plans (4).md"
    assert "Hi there" in path.with_name("Plans (3).md").read_text(encoding="utf-8")
    assert not list(path.parent.glob("*.part"))


def test_wiki_vault_indexes_rebuild_and_orphan_cleanup(wiki_stack: dict[str, Any]) -> None:
    kg = wiki_stack["kg"]
    wiki_vault = wiki_stack["wiki_vault"]
    wiki_vault.set_enabled(True)

    bob = kg.save_entity("person", "Bob", "Bob has enough content for a full article.", source="test")
    tiny = kg.save_entity("person", "Tiny", "Short", source="test")
    ada = kg.save_entity("concept", "Ada", "Ada concept has enough content for a full article.", source="test")

    type_index = wiki_vault._render_type_index("person", [bob, tiny])
    assert "# Person" in type_index
    assert "[[Bob]]" in type_index
    assert "## Quick Notes" in type_index
    assert "**Tiny**" in type_index

    master_index = wiki_vault._render_master_index([bob, tiny, ada])
    assert "# Row-Bot Knowledge Base" in master_index
    assert "3 entities" in master_index

    orphan = wiki_stack["vault"] / "wiki" / "person" / "Orphan.md"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_text("# Orphan\n", encoding="utf-8")

    stats = wiki_vault.rebuild_vault()

    assert stats["total"] == 3
    assert stats["exported"] == 2
    assert stats["sparse"] == 1
    assert stats["types"] == 2
    assert stats["orphans_removed"] == 0
    assert orphan.read_text(encoding="utf-8") == "# Orphan\n"
    assert (wiki_stack["vault"] / "wiki" / "person" / "_index.md").exists()
    assert (wiki_stack["vault"] / "wiki" / "index.md").exists()


def test_wiki_cleanup_preserves_raw_and_conversations(
    wiki_stack: dict[str, Any],
) -> None:
    wiki_vault = wiki_stack["wiki_vault"]
    wiki_vault.set_enabled(True)
    vault = wiki_stack["vault"]

    (vault / "wiki" / "person").mkdir(parents=True, exist_ok=True)
    (vault / "wiki" / "person" / "Alice.md").write_text("test", encoding="utf-8")
    (vault / "wiki" / "concept").mkdir(parents=True, exist_ok=True)
    (vault / "wiki" / "concept" / "AI.md").write_text("test", encoding="utf-8")
    (vault / "wiki" / "index.md").write_text("master", encoding="utf-8")
    (vault / "raw").mkdir(parents=True, exist_ok=True)
    (vault / "raw" / "upload.pdf").write_text("fake pdf", encoding="utf-8")
    (vault / "conversations").mkdir(parents=True, exist_ok=True)
    (vault / "conversations" / "chat.md").write_text("conversation", encoding="utf-8")

    assert wiki_vault.clear_wiki_folder() == 0
    assert (vault / "wiki" / "person" / "Alice.md").read_text(encoding="utf-8") == "test"
    assert (vault / "wiki" / "concept" / "AI.md").read_text(encoding="utf-8") == "test"
    assert (vault / "wiki" / "index.md").read_text(encoding="utf-8") == "master"
    assert (vault / "raw" / "upload.pdf").exists()
    assert (vault / "conversations" / "chat.md").exists()


def test_wiki_vault_parse_check_sync_and_import(wiki_stack: dict[str, Any]) -> None:
    kg = wiki_stack["kg"]
    memory = wiki_stack["memory"]
    wiki_vault = wiki_stack["wiki_vault"]
    wiki_vault.set_enabled(True)

    result = memory.save_memory(
        "person",
        "VaultAlice",
        "VaultAlice is a deterministic vault sync integration test person.",
        tags="vault",
    )
    entity_id = result["id"]
    entity = kg.get_entity(entity_id)
    md_path = wiki_vault.export_entity(entity)
    assert md_path is not None

    parsed = wiki_vault.parse_entity_md(md_path)
    assert parsed is not None
    assert parsed["id"] == entity_id
    assert parsed["entity_type"] == "person"
    assert parsed["subject"] == "VaultAlice"
    assert "vault sync" in parsed["description"]

    original_text = md_path.read_text(encoding="utf-8")
    edited_text = original_text.replace(
        "deterministic vault sync integration test person",
        "deterministic vault sync integration test person EDITED IN VAULT",
    )
    md_path.write_text(edited_text, encoding="utf-8")
    future = time.time() + 10
    os.utime(md_path, (future, future))

    out_of_sync = wiki_vault.check_vault_sync()
    assert any(item["entity_id"] == entity_id for item in out_of_sync)

    assert wiki_vault.import_from_vault(entity_id, md_path) is True
    imported = kg.get_entity(entity_id)
    assert "EDITED IN VAULT" in imported["description"]
    props = imported["properties"]
    if isinstance(props, str):
        props = json.loads(props)
    assert props["status"] == "active"


def test_the_sync_check_rehashes_only_files_whose_size_or_time_moved(wiki_stack: dict[str, Any], monkeypatch) -> None:
    kg = wiki_stack["kg"]
    wiki_vault = wiki_stack["wiki_vault"]
    wiki_vault.set_enabled(True)
    first = kg.save_entity("person", "HashCarol", "HashCarol has enough deterministic content for an article.")
    kg.save_entity("person", "HashDave", "HashDave has enough deterministic content for an article too.")
    wiki_vault.rebuild_vault()
    md_path = wiki_vault.export_entity(kg.get_entity(first["id"]))
    read: list[str] = []
    real_read_bytes = pathlib.Path.read_bytes

    def reading(path: pathlib.Path) -> bytes:
        if path.suffix == ".md":
            read.append(path.name)
        return real_read_bytes(path)

    monkeypatch.setattr(pathlib.Path, "read_bytes", reading)

    assert wiki_vault.check_vault_sync() == []
    assert {"HashCarol.md", "HashDave.md"} <= set(read), "the first check reads every exported file"
    read.clear()
    assert wiki_vault.check_vault_sync() == []
    assert read == [], "an unchanged vault is not read again"

    text = md_path.read_text(encoding="utf-8")
    md_path.write_text(text.replace("HashCarol has", "HashCarol had"), encoding="utf-8")  # the same size
    future = time.time() + 10
    os.utime(md_path, (future, future))

    edited = wiki_vault.check_vault_sync()
    assert [item["entity_id"] for item in edited] == [first["id"]], "the hash is still the truth"
    assert read == ["HashCarol.md"], "only the edited file is read again"


@pytest.mark.parametrize("order", [sorted, lambda paths: sorted(paths, reverse=True),
                                   lambda paths: sorted(paths, key=lambda path: path.name[::-1])],
                         ids=["listed", "backwards", "mixed"])
def test_search_puts_the_named_article_first_whatever_order_the_disk_lists(
    wiki_stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch, order: Any,
) -> None:
    wiki_vault, kg = wiki_stack["wiki_vault"], wiki_stack["kg"]
    wiki_vault.set_enabled(True)
    entities = [_entity(id="bob"), _entity(id="boat", subject="A boat of Bob's", aliases="")]
    entities += [_entity(id=f"friend-{number:02}", subject=f"Aaron {number:02}", aliases="",
                         description=f"Aaron {number:02} met Bob at the harbour and they still write.")
                 for number in range(12)]
    # A heading in the text is not the article's title.
    entities.append(_entity(id="notes", subject="Zoe", aliases="", description=(
        "Zoe wrote this down about the harbour.\n\n# Bob\n\nMet him there, more than once.")))
    kg.restore_entities(entities)
    wiki_vault.rebuild_vault()
    wiki = wiki_stack["vault"] / "wiki"
    assert "Bob" in (wiki / "person" / "_index.md").read_text(encoding="utf-8")
    own = wiki / "Boats"
    own.mkdir()
    (own / "_index.md").write_text("# My boats\n\nBob mends them.\n", encoding="utf-8")  # The person's own page.

    listed = pathlib.Path.rglob
    monkeypatch.setattr(pathlib.Path, "rglob", lambda path, pattern: iter(order(list(listed(path, pattern)))))

    everything = [hit["title"] for hit in wiki_vault.search_vault("Bob", max_results=100)]
    friends = [f"Aaron {number:02}" for number in range(12)]
    assert everything == ["Bob", "A boat of Bob's", *friends, "My boats", "Zoe"]
    assert [hit["title"] for hit in wiki_vault.search_vault("Bob")] == everything[:10]
    assert [hit["entity_id"] for hit in wiki_vault.search_vault("Bob", max_results=1)] == ["bob"]
    assert wiki_vault.search_vault("Knowledge Base") == []  # Only the list of everything says so.


def test_wiki_tool_contract_and_removed_search_tool(wiki_stack: dict[str, Any]) -> None:
    kg = wiki_stack["kg"]
    wiki_vault = wiki_stack["wiki_vault"]
    wiki_vault.set_enabled(True)
    kg.save_entity("person", "WikiToolBob", "WikiToolBob has enough content for a wiki article.")
    wiki_vault.rebuild_vault()

    from row_bot.tools.wiki_tool import WikiTool

    tool = WikiTool()
    langchain_tools = tool.as_langchain_tools()
    names = {t.name for t in langchain_tools}

    # Rebuilding the vault and its numbers are in Settings › Memory & documents and row_bot_status 'memory' (D7).
    assert names == {"wiki_read", "wiki_export_conversation"}
    assert "wiki_search" not in names
    assert "Found" in tool.execute("WikiToolBob")
    assert "memory search finds them" in tool.execute("zzzz-no-hit")  # Not "nothing is saved".

    read_tool = next(t for t in langchain_tools if t.name == "wiki_read")
    assert "# WikiToolBob" in read_tool.invoke({"subject": "WikiToolBob"})

    from row_bot.tools.row_bot_status_tool import _row_bot_status

    assert "- Wiki vault: " in _row_bot_status("memory") and "(rebuilt from Settings › Memory & documents)" in \
        _row_bot_status("memory")


def test_knowledge_editability_and_hybrid_search(wiki_stack: dict[str, Any]) -> None:
    kg = wiki_stack["kg"]
    memory = wiki_stack["memory"]
    memory_tool = wiki_stack["memory_tool"]

    result = memory.save_memory(
        "concept",
        "HybridKeywordNeedle",
        "HybridKeywordNeedle tests SQL keyword fallback retrieval.",
        tags="hybrid",
    )
    entity_id = result["id"]

    updated = kg.update_entity(
        entity_id,
        "HybridKeywordNeedle has an updated description.",
        subject="HybridKeywordNeedleRenamed",
        entity_type="skill",
        aliases="NeedleAlias",
        tags="hybrid,tool",
    )
    assert updated is not None
    assert updated["subject"] == "HybridKeywordNeedleRenamed"
    assert updated["entity_type"] == "skill"
    assert "NeedleAlias" in updated["aliases"]

    sql_hits = kg.search_entities("HybridKeywordNeedleRenamed")
    assert entity_id in {hit["id"] for hit in sql_hits}

    recall_hits = kg.graph_enhanced_recall("NeedleAlias", top_k=10, threshold=0.0)
    assert any(hit["id"] == entity_id for hit in recall_hits)

    with chat_turn(memory_tool._search_memory("HybridKeywordNeedleRenamed")):
        update_result = memory_tool._update_memory(
            entity_id,
            "HybridKeywordNeedle updated via memory tool.",
            subject="HybridKeywordNeedleTooled",
            entity_type="concept",
            aliases="ToolAlias",
            tags="tool_tag",
        )
    assert "updated successfully" in update_result.lower()
    after_tool = kg.get_entity(entity_id)
    assert after_tool["subject"] == "HybridKeywordNeedleTooled"
    assert after_tool["entity_type"] == "concept"
    assert "ToolAlias" in after_tool["aliases"]
    assert "tool_tag" in after_tool["tags"]

    search_result = memory_tool._search_memory("HybridKeywordNeedleTooled")
    parsed_results = json.loads(search_result)
    assert parsed_results[0]["id"] == entity_id
    assert {"id", "category", "subject", "content"} <= set(parsed_results[0])

    from row_bot.tools.memory_tool import _UpdateMemoryInput

    assert set(_UpdateMemoryInput.model_fields) == {
        "memory_id",
        "content",
        "subject",
        "entity_type",
        "aliases",
        "tags",
    }


def test_a_manifest_replace_refused_for_a_moment_by_windows_still_lands(
    wiki_stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses a replace while a scan holds the new file (seen in a full run, B256)."""
    wiki_vault = wiki_stack["wiki_vault"]
    kg = wiki_stack["kg"]
    wiki_vault.set_enabled(True)
    kg.save_entity("person", "Ada", "A saved memory long enough for an article.")
    replace = os.replace
    refused = []

    def busy_once(source, target, *args, **kwargs):
        if str(target).endswith(".row-bot-ownership.json") and not refused:
            refused.append(target)
            error = PermissionError(13, "Access is denied")
            error.winerror = 5
            raise error
        return replace(source, target, *args, **kwargs)

    monkeypatch.setattr(wiki_vault.os, "replace", busy_once)
    wiki_vault.rebuild_vault()
    assert refused
    manifest = wiki_stack["vault"] / "wiki" / ".row-bot-ownership.json"
    assert json.loads(manifest.read_text(encoding="utf-8"))["files"]
