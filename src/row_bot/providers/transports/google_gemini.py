"""Google's Gemini chat model with tool schemas Gemini accepts, whose requests Stop ends."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Sequence

from pydantic import model_validator

from row_bot.providers.tool_schema import gemini_tools
from row_bot.providers.transports.cancellable_http import cancellable_http_client, stop_ends_retry_waits


@lru_cache(maxsize=4)
def _gemini_class(base: type) -> type:
    class ChatGemini(base):  # type: ignore[misc, valid-type]
        """``ChatGoogleGenerativeAI`` whose requests Stop ends, as every cloud chat model's, and that binds tools
        without empty choices (Gemini refuses them)."""

        def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> Any:
            return super().bind_tools(gemini_tools(tools), **kwargs)

        @model_validator(mode="after")
        def validate_environment(self) -> Any:
            # LangChain's own builds the client. A class with a client of its own replaces this whole step, so that
            # client is left as it is (``captured_chat_model``: its HTTP client is guarded).
            super().validate_environment()
            _let_stop_end_requests(self.client)
            return self

    ChatGemini.__name__ = ChatGemini.__qualname__ = base.__name__
    return ChatGemini


def _let_stop_end_requests(client: Any) -> None:
    """Send this Google SDK client's requests through Row-Bot's HTTP client, and let Stop end its retry waits."""
    from tenacity import nap  # Google's SDK waits with tenacity

    # LangChain builds the SDK client and takes no HTTP client for it.
    requests = client._api_client
    requests._httpx_client.close()
    requests._httpx_client = cancellable_http_client(follow_redirects=True)
    stop_ends_retry_waits(nap)


def chat_gemini() -> type:
    """The Gemini chat class, built on the ``langchain_google_genai`` loaded now."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    return _gemini_class(ChatGoogleGenerativeAI)
