"""SearchApi web search tool (opt-in): its Google search, at https://www.searchapi.io.

Off until the person switches it on in Settings › Tools, and it needs their key (``SEARCHAPI_API_KEY``). A failure
ends the search and says why: the words never go to another provider instead. Stop ends a request at once, a redirect
is never followed (so the key stays with SearchApi's own address), and an answer is read only up to ``_MAX_BYTES``.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any
from urllib.parse import urlsplit

from row_bot import refused_keys
from row_bot.tools.base import BaseTool
from row_bot.tools import registry
from row_bot.tools.youcom_search_tool import _line, _web_link

logger = logging.getLogger(__name__)

SEARCHAPI_URL = "https://www.searchapi.io/api/v1/search"
SEARCHAPI_KEY_ENV = "SEARCHAPI_API_KEY"
_MAX_RESULTS = 8
_TIMEOUT_SECONDS = 30
_ANSWER_SECONDS = 40  # The whole answer: one that trickles in never outlasts it.
_MAX_BYTES = 5_000_000  # The answer carries inline images, which are dropped here.
_TITLE_CHARS = 300
_SNIPPET_CHARS = 1_500
_SHORT_CHARS = 100
_NO_RESULTS = "Google didn't return any results."

# What the model reads when SearchApi can't answer: a next step, not a stack trace.
SEARCH_FAILED = (
    "Web search couldn't get results just now: SearchApi didn't answer ({reason}). "
    "Try different words in a minute, or read a page you know with read_url."
)
# The key itself is the trouble: only the person can put it right.
KEY_FAILED = (
    "Web search couldn't run: SearchApi can't be asked, because {reason}. The search went nowhere else. Tell the "
    "person to add or replace the SearchApi key, or turn SearchApi search off, in "
    "[Settings › Tools](/settings/tools#search-tools). A page you know still opens with read_url."
)


class SearchApiError(Exception):
    """SearchApi was asked and didn't give usable results."""


class SearchApiKeyError(SearchApiError):
    """There is no key that can be used, so nothing was searched."""


class _Stopped(Exception):
    """The person stopped the turn while SearchApi was asked."""


class SearchApiSearchTool(BaseTool):

    @property
    def name(self) -> str:
        return "searchapi_search"

    @property
    def display_name(self) -> str:
        return "🔍 SearchApi Search"

    @property
    def description(self) -> str:
        return (
            "Search the live web with SearchApi. "
            "Use this for current events, news, real-time data, prices, weather, "
            "product info, recent developments, or anything that may have changed "
            "since other knowledge sources were last updated."
        )

    @property
    def enabled_by_default(self) -> bool:
        return False

    @property
    def required_api_keys(self) -> dict[str, str]:
        return {"SearchApi API Key": SEARCHAPI_KEY_ENV}

    @property
    def untrusted_tool_names(self) -> set[str]:
        return {self.name}

    def execute(self, query: str) -> str:
        try:
            results = search(query, api_key=_saved_key())
        except _Stopped:
            return "The web search was stopped."
        except SearchApiKeyError as exc:
            logger.info("SearchApi search failed: %s", exc)
            return KEY_FAILED.format(reason=exc)
        except SearchApiError as exc:
            logger.info("SearchApi search failed: %s", exc)
            return SEARCH_FAILED.format(reason=exc)
        if not results:
            return f"No results found for: {query}"
        return "\n\n---\n\n".join(
            f"[Result {i}] {r['title']}\n{r['snippet']}\nSOURCE_URL: {r['url']}" for i, r in enumerate(results, 1))


def _saved_key() -> str:
    from row_bot.api_keys import get_key, key_status

    key = get_key(SEARCHAPI_KEY_ENV)
    if not key:
        if key_status(SEARCHAPI_KEY_ENV).get("configured"):
            raise SearchApiKeyError("its saved key can't be read from this computer's key store")
        raise SearchApiKeyError("it has no saved key")
    if not (key.isascii() and key.isprintable()) or " " in key:
        raise SearchApiKeyError("the saved text isn't a key")
    return key


def search(query: str, *, api_key: str) -> list[dict[str, str]]:
    """Search Google through SearchApi: up to eight ``{"title", "snippet", "url"}``. Raises ``SearchApiError``."""
    query = str(query).encode("utf-8", "replace").decode("utf-8")
    try:
        body = _ask({"engine": "google", "q": query}, api_key)
    except SearchApiKeyError:
        refused_keys.note(SEARCHAPI_KEY_ENV, api_key, refused=True)
        raise
    refused_keys.note(SEARCHAPI_KEY_ENV, api_key, refused=False)
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise SearchApiError("it sent an unreadable answer")
    error = data.get("error")
    if error == _NO_RESULTS:
        return []
    if error:
        raise SearchApiError("it returned an error")
    metadata = data.get("search_metadata")
    if not isinstance(metadata, dict) or metadata.get("status") != "Success":
        raise SearchApiError("the search didn't finish")
    rows = data.get("organic_results")
    if rows is None or rows == []:
        return []  # Google found nothing.
    hits = _hits(rows) if isinstance(rows, list) else []
    if not hits:
        raise SearchApiError("it sent an unreadable answer")
    return hits


def _hits(rows: list[Any]) -> list[dict[str, str]]:
    """The words and address of each result. Nothing else is passed on: rows also carry base64 images."""
    hits = []
    for row in rows:
        url = _web_link(row.get("link")) if isinstance(row, dict) else ""
        if not url:
            continue  # Nothing to open or cite.
        title = _line(row.get("title"), _TITLE_CHARS) or url
        site = _line(row.get("domain"), _SHORT_CHARS)
        if site and _is_google_redirect(url):
            title = f"{title} ({site})"  # The address hides the site, so the title names it.
        date, snippet = _line(row.get("date"), _SHORT_CHARS), _line(row.get("snippet"), _SNIPPET_CHARS)
        hits.append({"title": title, "snippet": f"{date}: {snippet}" if date and snippet else date or snippet,
                     "url": url})
        if len(hits) == _MAX_RESULTS:
            break
    return hits


def _is_google_redirect(url: str) -> bool:
    parts = urlsplit(url)
    return parts.hostname in {"google.com", "www.google.com"} and parts.path in {"/goto", "/url"}


def _ask(params: dict[str, str], api_key: str) -> bytes:
    """SearchApi's answer, up to ``_MAX_BYTES``.

    Once Stop is pressed the search was stopped, however the closed connection then ends. No failure keeps the error
    it came from: one about a header names the key in it.
    """
    import httpx

    from row_bot.cancellation import current_cancellation_scope
    from row_bot.providers.transports.cancellable_http import RequestStopped, cancellable_http_client

    scope = current_cancellation_scope()

    def stopped() -> bool:
        return scope is not None and scope.is_cancelled()

    ends = time.monotonic() + _ANSWER_SECONDS
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json", "User-Agent": "Row-Bot"}
    try:
        with cancellable_http_client(timeout=_TIMEOUT_SECONDS, follow_redirects=False) as client:
            with client.stream("GET", SEARCHAPI_URL, headers=headers, params=params) as response:
                if response.status_code == 401:
                    raise SearchApiKeyError("it refused the saved key")
                if response.status_code == 429:
                    raise SearchApiError("its usage limit is reached")
                if response.status_code != 200:
                    raise SearchApiError(f"HTTP {response.status_code}")
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > _MAX_BYTES:
                        raise SearchApiError("its answer was too long")
                    if stopped():
                        raise _Stopped()
                    if time.monotonic() > ends:
                        raise SearchApiError("it timed out")
        if stopped():
            raise _Stopped()
        return bytes(body)
    except Exception as exc:
        if stopped() or isinstance(exc, RequestStopped):
            raise _Stopped() from None
        if not isinstance(exc, (httpx.HTTPError, httpx.StreamError)):
            raise
        slow = isinstance(exc, httpx.TimeoutException)
        raise SearchApiError("it timed out" if slow else "it couldn't be reached") from None


registry.register(SearchApiSearchTool())
