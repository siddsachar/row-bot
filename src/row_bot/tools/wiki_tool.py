"""Wiki Vault tool — search, read, rebuild, and manage the Obsidian-compatible vault.

Exposes sub-tools so the agent can interact with the exported wiki:
search articles, read specific entries, trigger a full rebuild,
export conversations, and report vault statistics.
"""

from __future__ import annotations

from pathlib import PurePath

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from row_bot.tools.base import BaseTool
from row_bot.tools import registry


# ── Pydantic schemas ─────────────────────────────────────────────────────────

class _SearchWikiInput(BaseModel):
    query: str = Field(
        description="Search query — matched against all wiki article contents."
    )
    max_results: int = Field(
        default=10,
        description="Maximum number of results to return.",
    )


class _ReadArticleInput(BaseModel):
    subject: str = Field(
        description="Entity subject/name to look up (e.g. 'Mom', 'Python 3.13')."
    )


class _ExportConversationInput(BaseModel):
    title: str = Field(
        default="",
        description="Optional title for the exported conversation.",
    )


# ── Tool functions ───────────────────────────────────────────────────────────

_ARTICLE_CHARS = 40_000
# The vault's own lists of every memory, by file name: they name and quote other projects' memories.
_LISTS = frozenset({"index", "_index"})


class _ChatReader:
    """What the wiki shows the chat this runs in: in a project's chat, articles about other projects' memories
    stay out, as those memories do (P5), and in every chat those held for the person's review. The person's own notes
    in the vault are everyone's."""

    def __init__(self) -> None:
        from row_bot import knowledge_graph, memory_switch, project_memory
        from row_bot.tool_outputs import current_thread_id

        self.project_id = project_memory.chat_project(current_thread_id() or "")
        self.memory_off = memory_switch.off_this_turn()  # Off: no memory's article, only the person's own notes.
        self.memory_on = not self.memory_off
        self._scopes = project_memory.Scopes()
        self.held = self.memory_on and bool(knowledge_graph.held_for_review(accept=self._scopes.accept(self.project_id)))
        self.everything = self.memory_on and self.project_id == "" and not self.held

    def recallable(self, entity: dict) -> bool:
        from row_bot.memory_evolution import on_hold

        return self.memory_on and not on_hold(entity) and not self._scopes.left_out(entity, self.project_id)

    def not_found(self, text: str) -> str:
        """What to answer when nothing was found: with memory off, also why a memory's article wasn't looked at."""
        if self.held:
            from row_bot.memory_evolution import HELD_LEFT_OUT

            return f"{text} {HELD_LEFT_OUT}"
        return text if self.memory_on else f"{text} Only the person's own notes were looked at. {self.memory_off}"

    def may_show(self, entity_id: str) -> bool:
        """Whether an article may be shown: one that is about no memory, or about one this chat may recall. A memory
        that's gone can't be placed, so its article is left out."""
        import row_bot.knowledge_graph as kg

        if self.everything or not entity_id:
            return True
        entity = kg.get_entity(entity_id)
        if entity is None:  # Outside projects there is nothing to place it by.
            return self.memory_on and self.project_id == ""
        return self.recallable(entity)

    def _left_out_links(self, entity_id: str) -> set[str]:
        import row_bot.knowledge_graph as kg

        if self.everything or not entity_id:
            return set()
        return {str(link["peer_subject"]) for link in kg.get_relations(entity_id)
                if not self.recallable(kg.get_entity(link["peer_id"]) or {})}

    def without_left_out_links(self, text: str, entity_id: str) -> str:
        """The article without the connections that name a memory this chat leaves out."""
        names = self._left_out_links(entity_id)
        head, heading, links = text.partition("\n## Connections\n")
        if not names or not heading:
            return text
        return head + heading + "".join(line for line in links.splitlines(keepends=True)
                                        if "→" not in line or not any(name in line for name in names))

    def snippet(self, result: dict) -> str:
        """The words around the match, or nothing when they name a memory this chat leaves out."""
        names = self._left_out_links(result.get("entity_id", ""))
        return "" if any(name in result["snippet"] for name in names) else result["snippet"]


def _article_id(text: str) -> str:
    """The memory an article is about, from its front matter; empty for the person's own note."""
    if "---" not in text:
        return ""
    for line in text.partition("---")[2].partition("---")[0].splitlines():
        if line.startswith("id: "):
            return line[4:].strip().strip('"')
    return ""


def _search_wiki(query: str, max_results: int = 10) -> str:
    """Search wiki vault articles."""
    import row_bot.wiki_vault as wiki_vault

    if not wiki_vault.is_enabled():
        return "Wiki vault is not enabled. Turn on Keep a Markdown copy in Settings › Memory & documents."
    if wiki_vault.folder_is_away():
        return wiki_vault.FOLDER_AWAY

    reader = _ChatReader()
    if reader.everything:
        results = wiki_vault.search_vault(query, max_results=max_results)
    else:
        results = [found for found in wiki_vault.search_vault(query, max_results=100_000)
                   if PurePath(found["path"]).stem not in _LISTS and reader.may_show(found["entity_id"])][:max_results]
    if not results:
        return reader.not_found(f"No wiki articles found matching '{query}'."
                                + (" Short memories have no article; memory search finds them."
                                   if reader.memory_on else ""))

    lines = [f"Found {len(results)} result(s):\n"]
    for r in results:
        lines.append(f"**{r['title']}** ({r['path']})")
        if snippet := reader.snippet(r):
            lines.append(f"  …{snippet}…")
        lines.append("")
    return "\n".join(lines)


def _read_article(subject: str) -> str:
    """Read a specific wiki article by entity name."""
    import row_bot.wiki_vault as wiki_vault

    if not wiki_vault.is_enabled():
        return "Wiki vault is not enabled. Turn on Keep a Markdown copy in Settings › Memory & documents."
    if wiki_vault.folder_is_away():
        return wiki_vault.FOLDER_AWAY

    reader = _ChatReader()
    if reader.everything:
        content = wiki_vault.read_article(subject)
    else:
        import row_bot.knowledge_graph as kg

        # Two projects can each have a memory of this name: read the one this chat may recall.
        entity = kg.find_by_subject(None, subject, accept=reader.recallable)
        content = None if subject.strip().casefold() in _LISTS else wiki_vault.read_article(entity["id"] if entity else subject)
        entity_id = _article_id(content or "")
        content = reader.without_left_out_links(content, entity_id) if content and reader.may_show(entity_id) else None
    if content is None:
        return reader.not_found(f"No wiki article found for '{subject}'."
                                + (" The entity may not exist or may be too sparse for a full article."
                                   if reader.memory_on else ""))
    from row_bot.tool_outputs import bounded

    # A very long article keeps its head and tail here; the rest stays readable by handle.
    return bounded(content, tool_name="wiki_read", max_chars=_ARTICLE_CHARS)


def _export_conversation(title: str = "") -> str:
    """Export the current conversation to the wiki vault."""
    import row_bot.wiki_vault as wiki_vault

    if not wiki_vault.is_enabled():
        return "Wiki vault is not enabled. Turn on Keep a Markdown copy in Settings › Memory & documents."
    if wiki_vault.folder_is_away():
        return wiki_vault.FOLDER_AWAY

    # Access the current thread from the agent's context
    try:
        from row_bot.agent import _current_thread_id_var
        thread_id = _current_thread_id_var.get()
    except Exception:
        thread_id = None

    if not thread_id:
        return "No active conversation to export."

    try:
        from row_bot.threads import _list_threads
        from langchain_core.messages import HumanMessage, AIMessage

        # Load messages from the LangGraph checkpointer
        from row_bot.agent import get_agent_graph
        graph = get_agent_graph()
        config = {"configurable": {"thread_id": thread_id}}
        state = graph.get_state(config)
        messages = state.values.get("messages", []) if state and state.values else []

        if not messages:
            return "Current conversation has no messages to export."

        from row_bot.turn_context import is_hidden_message

        msg_dicts = []
        for m in messages:
            if is_hidden_message(m):
                continue  # Row-Bot's note to the model, not part of the conversation
            role = getattr(m, "type", "unknown")
            content = m.content if isinstance(m.content, str) else str(m.content)
            if content.strip():
                msg_dicts.append({"role": role, "content": content})

        conv_title = title or thread_id
        # Try to get thread name from DB
        try:
            threads = _list_threads()
            for t in threads:
                if t.get("id") == thread_id or t.get("thread_id") == thread_id:
                    conv_title = title or t.get("name", thread_id)
                    break
        except Exception:
            pass

        path = wiki_vault.export_conversation(thread_id, msg_dicts, title=conv_title)
        if path:
            return f"Conversation exported to: {path}"
        return "Failed to export conversation."
    except Exception as exc:
        return f"Failed to export conversation: {exc}"


# ── Tool class ───────────────────────────────────────────────────────────────

class WikiTool(BaseTool):
    @property
    def name(self) -> str:
        return "wiki"

    @property
    def display_name(self) -> str:
        return "📚 Wiki Vault"

    @property
    def description(self) -> str:
        return (
            "Search and read the Obsidian-compatible wiki vault — an exported "
            "knowledge base of all memories and documents as inter-linked "
            "markdown files. Read an article or export a conversation."
        )

    @property
    def enabled_by_default(self) -> bool:
        return True

    @property
    def required_api_keys(self) -> dict[str, str]:
        return {}

    def as_langchain_tools(self) -> list:
        return [
            StructuredTool.from_function(
                func=_read_article,
                name="wiki_read",
                description=(
                    "Read the full wiki article for a specific entity by name. "
                    "Returns the markdown content including frontmatter, "
                    "description, and connections."
                ),
                args_schema=_ReadArticleInput,
            ),
            StructuredTool.from_function(
                func=_export_conversation,
                name="wiki_export_conversation",
                description=(
                    "Export the current conversation to the wiki vault as a "
                    "markdown file. Optionally provide a title."
                ),
                args_schema=_ExportConversationInput,
            ),
        ]

    def execute(self, query: str) -> str:
        return _search_wiki(query)


registry.register(WikiTool())
