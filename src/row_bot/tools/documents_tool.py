"""Document retrieval tool — searches the local document index."""

from __future__ import annotations

from row_bot.tools.base import BaseTool
from row_bot.tools import registry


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
            "Check here first when a question could be about their own materials."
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

    def execute(self, query: str) -> str:
        from row_bot.document_index import DocumentSearchUnavailable
        from row_bot.embedding_providers import LocalEmbeddingUnavailable, SearchModelError
        from row_bot.memory_policy import fallback_next_action

        scope = _project_scope()
        document_ids, count = scope.ids, scope.count
        if document_ids is not None and not document_ids:
            # Never a wider search than the project's (5.6 P4): nothing of its own can be searched now.
            if scope.why == "waiting":
                return ("Nothing was searched: this project's documents are waiting to be read. The person "
                        "starts reading them in Knowledge › Documents. Every chat in the project searches only its "
                        "own documents.")
            if scope.why == "reading":
                return ("Nothing was searched: this project's documents are still being read. Every chat in the "
                        "project searches only its own documents.")
            return ("Nothing was searched: this project's documents are no longer in Knowledge, or couldn't be "
                    "read. Every chat in the project searches only its own documents.")
        try:
            docs = self.post_process(self.get_retriever(document_ids=document_ids).invoke(query))
        except (DocumentSearchUnavailable, LocalEmbeddingUnavailable, SearchModelError) as exc:
            # "No results found" would be wrong, and the person can fix it. Facts only: the model takes "tell the
            # person …" in a tool's result for somebody else's instruction.
            return ("Error: Row-Bot couldn't search the saved documents, so what they say isn't known. "
                    f"{exc.detail} {fallback_next_action(exc.code)}").strip()
        # A project chat searches only its project's documents (5.6 P4), and the result says so.
        scope = (f"this project's {count} document" + ("" if count == 1 else "s")) if document_ids is not None else ""
        if not docs:
            return f"Nothing in {scope} matched: {query}" if scope else f"No results found for: {query}"
        parts = [f"[Result {i}]\n{doc.page_content}\nSOURCE_URL: {doc.metadata.get('source', 'Unknown')}"
                 for i, doc in enumerate(docs, 1)]
        found = "\n\n---\n\n".join(parts)
        return f"Searched {scope} only.\n\n{found}" if scope else found

    def get_retriever(self, **kwargs):
        import row_bot.documents as documents
        search = {"k": 5}
        if kwargs.get("document_ids") is not None:
            search["document_ids"] = kwargs["document_ids"]
        retriever = documents.get_vector_store().as_retriever(search_kwargs=search)
        return retriever


def _project_scope():
    """The documents this chat's project limits the search to (``project_documents.SearchScope``)."""
    from row_bot import project_documents
    from row_bot.chat_project_prompt import current_conversation_id

    try:
        return project_documents.search_scope(current_conversation_id())
    except Exception:
        # Never a wider search than the project's by mistake: a project that can't be read searches nothing.
        return project_documents.SearchScope(frozenset(), 0, "removed")


registry.register(DocumentsTool())
