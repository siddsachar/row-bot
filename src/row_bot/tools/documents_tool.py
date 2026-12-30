"""Document retrieval tool — searches the local document index."""

from __future__ import annotations

import logging
from typing import Any, Literal

from langchain_core.tools import StructuredTool
from pydantic import Field, model_validator

from row_bot.tools import registry
from row_bot.tools.base import BaseTool, NullMeansUnset

logger = logging.getLogger(__name__)


class DocumentsInput(NullMeansUnset):
    query: str
    mode: Literal["search", "outline", "deep_read"] = "search"
    document: str = Field(default="", description="its name")

    @model_validator(mode="before")
    @classmethod
    def _an_outline_asks_nothing(cls, values: Any) -> Any:
        # Required of the model, so that a search always has one; an outline without it is no mistake.
        if isinstance(values, dict) and values.get("mode") == "outline" and values.get("query") is None:
            return {**values, "query": ""}
        return values


class DocumentsTool(BaseTool):

    @property
    def name(self) -> str:
        return "documents"

    @property
    def display_name(self) -> str:
        return "📄 Documents"

    @property
    def description(self) -> str:
        return (
            "Search the person's uploaded documents and files: their notes, reports, manuals. "
            "Check here first when a question could be about their own materials. outline: a document's summary "
            "and sections; deep_read: reads all of one to answer query. "
            "Cite a passage you use by its SOURCE link."
        )

    @property
    def enabled_by_default(self) -> bool:
        return True

    @property
    def required_api_keys(self) -> dict[str, str]:
        return {}

    @property
    def untrusted_tool_names(self) -> set[str]:
        # Uploaded files hold whatever their authors wrote.
        return {self.name}

    def as_langchain_tool(self) -> StructuredTool:
        def _run(query: str = "", mode: str = "search", document: str = "") -> str:
            from langgraph.errors import GraphBubbleUp

            try:
                return self.execute(query, mode=mode, document=document)
            except GraphBubbleUp:
                raise  # The question a cloud deep read asks.
            except Exception as exc:
                logger.error("Tool '%s' execute error: %s", self.name, exc, exc_info=True)
                return f"Error in {self.display_name}: {exc}"

        return StructuredTool.from_function(func=_run, name=self.name, description=self.description,
                                            args_schema=DocumentsInput)

    def execute(self, query: str, mode: str = "search", document: str = "") -> str:
        from row_bot.document_citations import cited
        from row_bot.document_index import DocumentSearchUnavailable
        from row_bot.embedding_providers import LocalEmbeddingUnavailable, SearchModelError
        from row_bot.memory_policy import fallback_next_action

        scope = _project_scope()
        document_ids = scope.ids
        if document_ids is not None and not document_ids:
            # Never a wider search than the project's (5.6 P4) or the chat's own pick (H3): nothing of it can be
            # searched now.
            whose, only = (("the documents this chat is about",
                            "This chat searches only those until the person removes them from it.")
                           if scope.of == "chat" else
                           ("this project's documents",
                            "Every chat in the project searches only its own documents."))
            if not scope.unread:
                return f"Nothing was searched: {whose} are no longer in Knowledge, or couldn't be read. {only}"
            return f"Nothing was searched, so what {whose} say isn't known. {_unread(scope.unread)} {only}"
        if mode in {"outline", "deep_read"}:
            from row_bot import document_reading
            from row_bot.chat_project_prompt import current_conversation_id

            found = document_reading.find(document, document_ids)
            if found.document is None:
                # The one asked for may be here and not read yet: say so, as a search does.
                unread = f" {_unread(scope.unread)}" if scope.unread else ""
                return document_reading.names_line(found, asked=document) + unread
            if mode == "outline":
                return document_reading.outline(found.document)
            if not query.strip():
                return "Nothing was read: deep_read needs the question as its query."
            return document_reading.deep_read(query, found.document, thread_id=current_conversation_id())
        try:
            docs = self.post_process(self.get_retriever(document_ids=document_ids).invoke(query))
        except (DocumentSearchUnavailable, LocalEmbeddingUnavailable, SearchModelError) as exc:
            # "No results found" would be wrong, and the person can fix it. Facts only: the model takes "tell the
            # person …" in a tool's result for somebody else's instruction.
            return ("Error: Row-Bot couldn't search the saved documents, so what they say isn't known. "
                    f"{exc.detail} {fallback_next_action(exc.code)}").strip()
        # A project chat searches only its project's documents (5.6 P4), and the result says so.
        whose = "the {} document{} this chat is about" if scope.of == "chat" else "this project's {} document{}"
        unread = f"\n\nNot searched: {_unread(scope.unread)}" if scope.unread else ""
        scope = whose.format(len(document_ids), "" if len(document_ids) == 1 else "s") if document_ids is not None else ""
        if not docs:
            return f"Nothing in {scope} matched: {query}{unread}" if scope else f"No results found for: {query}"
        parts = []
        for i, doc in enumerate(docs, 1):
            name, source = cited(doc.metadata or {})
            parts.append(f"[Result {i}: {name}]\n{doc.page_content}\nSOURCE_URL: {source}")
        found = "\n\n---\n\n".join(parts)
        return f"Searched {scope} only.\n\n{found}{unread}" if scope else found

    def get_retriever(self, **kwargs):
        import row_bot.documents as documents
        search = {"k": 8}
        if kwargs.get("document_ids") is not None:
            search["document_ids"] = kwargs["document_ids"]
        retriever = documents.get_vector_store().as_retriever(search_kwargs=search)
        return retriever


_NAMED = 5
_UNREAD = {
    "waiting": "already in Knowledge but not read yet; the person presses Start reading beside it, under Being "
               "added in Home › Knowledge › Documents, and Row-Bot has none of the text until then",
    "reading": "still being read",
    "failed": "couldn't be read; Home › Knowledge › Documents says why",
}
_WAITING_MEMORY_OFF = (
    "already in Knowledge but not searchable yet; memory is off, so the person presses Make searchable beside it, under "
    "Being added in Home › Knowledge › Documents, and Row-Bot has none of the text until then. Make searchable is "
    "enough: turning memory on doesn't read it")


def _unread(documents: tuple[tuple[str, str], ...]) -> str:
    """Which documents couldn't be searched, by name, and why: without the names a model looks for the files.
    A file's name is somebody else's text, so it is cleaned as it is in the prompt."""
    from row_bot import memory_switch
    from row_bot.chat_project_prompt import _document_name

    parts = []
    for state, words in _UNREAD.items():
        names = [_document_name(name) for name, each in documents if each == state]
        if names:
            if state == "waiting" and not memory_switch.memory_on():
                words = _WAITING_MEMORY_OFF
            more = f" and {len(names) - _NAMED} more" if len(names) > _NAMED else ""
            parts.append(", ".join(f'"{name}"' for name in names[:_NAMED]) + f"{more}: {words}.")
    # A model told only that one isn't read goes looking for the file itself.
    parts.append("Row-Bot keeps these inside Knowledge, not as files in the workspace.")
    return " ".join(parts)


def _project_scope():
    """The documents this chat, or its project, limits the search to (``project_documents.SearchScope``)."""
    from row_bot import project_documents
    from row_bot.chat_project_prompt import current_conversation_id

    try:
        return project_documents.search_scope(current_conversation_id())
    except Exception:
        # Never a wider search than the project's by mistake: a project that can't be read searches nothing.
        return project_documents.SearchScope(frozenset())


registry.register(DocumentsTool())
