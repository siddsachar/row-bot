"""Google's Gemini chat model with tool schemas Gemini accepts, whose requests Stop ends."""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Any, Sequence

import httpx
from pydantic import model_validator

from row_bot.providers.tool_schema import gemini_tools
from row_bot.providers.transports.cancellable_http import BUSY_STATUSES, cancellable_http_client, stop_ends_retry_waits

# Google's SDK gives its requests no limit, so one on a dead connection would never end. A model may think for minutes
# before it answers: the limit is on silence, not on the answer, as OpenAI's and Anthropic's SDKs have it.
GOOGLE_TIMEOUT = httpx.Timeout(600, connect=5.0)


class GoogleUnanswered(ConnectionError):
    """Google got a request and sent no answer: nothing for as long as ``GOOGLE_TIMEOUT`` allows, or the connection was
    lost. Google's SDK doesn't ask again after it."""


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
            if self.vertexai is False:
                self.client = with_the_gemini_api(self.client, self.google_api_key, self.api_version)
            _let_stop_end_requests(self.client)
            return self

    ChatGemini.__name__ = ChatGemini.__qualname__ = base.__name__
    return ChatGemini


def _limit_silence(request: httpx.Request) -> None:
    # The SDK sends each request with no limit, whatever its client's is. Its own setting (``http_options.timeout``)
    # would also tell Google to give up then (``X-Server-Timeout``).
    limits: Mapping[str, Any] = request.extensions.get("timeout") or {}
    if all(limit is None for limit in limits.values()):
        request.extensions["timeout"] = GOOGLE_TIMEOUT.as_dict()


def google_http_client(**kwargs: Any) -> httpx.Client:
    """The HTTP client for a Google SDK client (its ``http_options`` take it as ``httpx_client``): Stop ends its
    requests at once, and one Google leaves silent ends after ``GOOGLE_TIMEOUT``."""
    return cancellable_http_client(unanswered=GoogleUnanswered, **{
        "follow_redirects": True, "timeout": GOOGLE_TIMEOUT, "event_hooks": {"request": [_limit_silence]}, **kwargs})


def google_media_client(api_key: str, *, http_options: Mapping[str, Any] | None = None, busy_retries: int = 3,
                        **kwargs: Any) -> Any:
    """Google's SDK client for pictures and videos. Each answer may be paid for, so it asks once; only an interaction
    (Gemini Omni, watching a video) Google was too busy for is asked for again, up to *busy_retries* times."""
    from google import genai
    from google.genai._gaos.utils import retries

    from row_bot.providers.own_address import provider_address

    stop_ends_retry_waits(retries)
    client = genai.Client(api_key=api_key, http_options={
        "base_url": provider_address("google"), "httpx_client": google_http_client(),
        "retry_options": {"attempts": 1}, **(http_options or {})}, **{"vertexai": False, **kwargs})
    # The SDK's other calls took ``attempts`` above as all their tries. Its interactions read these later, and
    # ``attempts`` as the tries after the first.
    options = client._api_client._http_options.retry_options
    options.attempts, options.http_status_codes = busy_retries, list(BUSY_STATUSES)
    return client


def with_the_gemini_api(client: Any, api_key: Any, api_version: str | None = None) -> Any:
    """LangChain's SDK client for a Google AI key. LangChain doesn't tell the SDK it isn't for Vertex AI, so a switch
    on this computer (``GOOGLE_GENAI_USE_VERTEXAI``) decides; such a client is built again for the Gemini API."""
    if not client._api_client.vertexai:
        return client
    from google import genai

    options = client._api_client._http_options.model_copy(update={"api_version": api_version})
    client.close()
    return genai.Client(api_key=api_key.get_secret_value(), vertexai=False, http_options=options)


def _let_stop_end_requests(client: Any) -> None:
    """Send this Google SDK client's requests through Row-Bot's HTTP client, and let Stop end its retry waits."""
    from tenacity import nap  # Google's SDK waits with tenacity

    # LangChain builds the SDK client and takes no HTTP client for it.
    requests = client._api_client
    requests._httpx_client.close()
    requests._httpx_client = google_http_client()
    stop_ends_retry_waits(nap)


def chat_gemini() -> type:
    """The Gemini chat class, built on the ``langchain_google_genai`` loaded now."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    return _gemini_class(ChatGoogleGenerativeAI)
