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
            "Search the user's personal uploaded documents and files. "
            "Use this tool whenever the user asks about their own notes, reports, "
            "manuals, or any content they have previously uploaded. "
            "Always check here first if the question could relate to the user's own materials."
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

        try:
            return super().execute(query)
        except (DocumentSearchUnavailable, LocalEmbeddingUnavailable, SearchModelError) as exc:
            # "No results found" would be wrong, and the person can fix it. Facts only: the model takes "tell the
            # person …" in a tool's result for somebody else's instruction.
            return ("Error: Row-Bot couldn't search the saved documents, so what they say isn't known. "
                    f"{exc.detail} {fallback_next_action(exc.code)}").strip()

    def get_retriever(self, **kwargs):
        import row_bot.documents as documents
        retriever = documents.get_vector_store().as_retriever(search_kwargs={"k": 5})
        return retriever


registry.register(DocumentsTool())
