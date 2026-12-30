"""You.com web search tool (opt-in).

Off until the person switches it on in Settings › Tools. With a You.com API key (``YDC_API_KEY``) it calls the
Search API; without one it calls You.com's keyless MCP endpoint. Nothing here runs unless the tool is enabled.

A key that is refused, or saved but unreadable, ends the search: the words never go to the keyless service instead,
nor to another provider. Stop ends a request at once, a redirect is never followed (so the key stays with You.com's
own address), and an answer is read only up to ``_MAX_BYTES``.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable
from urllib.parse import urlsplit

from row_bot.tools.base import BaseTool
from row_bot.tools import registry

logger = logging.getLogger(__name__)

YOUCOM_SEARCH_URL = "https://ydc-index.io/v1/search"
YOUCOM_MCP_URL = "https://api.you.com/mcp/free"
YOUCOM_KEY_ENV = "YDC_API_KEY"
_MAX_RESULTS = 8
_TIMEOUT_SECONDS = 20
_ANSWER_SECONDS = 40  # The whole answer: one that trickles in never outlasts it.
_MAX_BYTES = 2_000_000
_TITLE_CHARS = 300
_SNIPPET_CHARS = 1_500
_URL_CHARS = 2_048

# What the model reads when You.com can't answer: a next step, not a stack trace.
SEARCH_FAILED = (
    "Web search couldn't get results just now: You.com didn't answer ({reason}). "
    "Try different words in a minute, or read a page you know with read_url."
)
# The key itself is the trouble: only the person can put it right.
KEY_FAILED = (
    "Web search couldn't run: You.com can't be asked, because {reason}. The search went nowhere else. Tell the person "
    "to replace the You.com key, or remove it, in [Settings › Tools](/settings/tools#search-tools). A page you know "
    "still opens with read_url."
)


class YouComSearchError(Exception):
    """You.com was asked and didn't give usable results."""


class YouComKeyError(YouComSearchError):
    """The saved key can't be used, so nothing was searched."""


class _Stopped(Exception):
    """The person stopped the turn while You.com was asked."""


# The fingerprint of the key You.com refused last, for Settings. This process only; a search it answers clears it.
_refused = ""


def key_refused(fingerprint: str) -> bool:
    """Whether You.com refused the key with this fingerprint the last time it was used."""
    return bool(fingerprint) and fingerprint == _refused


class YouComSearchTool(BaseTool):

    @property
    def name(self) -> str:
        return "youcom_search"

    @property
    def display_name(self) -> str:
        return "🔍 You.com Search"

    @property
    def description(self) -> str:
        return (
            "Search the live web with You.com. "
            "Use this for current events, news, real-time data, prices, weather, "
            "product info, recent developments, or anything that may have changed "
            "since other knowledge sources were last updated."
        )

    @property
    def enabled_by_default(self) -> bool:
        return False

    @property
    def required_api_keys(self) -> dict[str, str]:
        # Optional: without a key the keyless MCP endpoint answers.
        return {"You.com API Key": YOUCOM_KEY_ENV}

    @property
    def untrusted_tool_names(self) -> set[str]:
        return {self.name}

    def execute(self, query: str) -> str:
        try:
            results = search(query, api_key=_saved_key())
        except _Stopped:
            return "The web search was stopped."
        except YouComKeyError as exc:
            logger.info("You.com search failed: %s", exc)
            return KEY_FAILED.format(reason=exc)
        except YouComSearchError as exc:
            logger.info("You.com search failed: %s", exc)
            return SEARCH_FAILED.format(reason=exc)
        if not results:
            return f"No results found for: {query}"
        return format_results(results)


def _saved_key() -> str:
    """The person's You.com key, or "" when they have none. One that is saved but can't be read or sent is an error:
    the keyless service is for someone without a key, never a stand-in for theirs."""
    from row_bot.api_keys import get_key, key_status

    key = get_key(YOUCOM_KEY_ENV)
    if not key:
        if key_status(YOUCOM_KEY_ENV).get("configured"):
            raise YouComKeyError("its saved key can't be read from this computer's key store")
        return ""
    if not (key.isascii() and key.isprintable()) or " " in key:
        raise YouComKeyError("the saved text isn't a key")
    return key


def search(query: str, *, api_key: str = "") -> list[dict[str, str]]:
    """Search You.com: the keyed Search API when ``api_key`` is set, else the keyless MCP endpoint.

    Returns up to eight ``{"title", "snippet", "url"}`` dicts. Raises ``YouComSearchError``.
    """
    query = str(query).encode("utf-8", "replace").decode("utf-8")
    if api_key:
        return _search_keyed(query, api_key)
    return _search_keyless(query)


def format_results(results: list[dict[str, str]]) -> str:
    parts = []
    for i, r in enumerate(results, 1):
        parts.append(f"[Result {i}] {r['title']}\n{r['snippet']}\nSOURCE_URL: {r['url']}")
    return "\n\n---\n\n".join(parts)


def _line(value: Any, limit: int) -> str:
    """One line of a result, so a page's words can't pass for the next result or its address."""
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _web_link(value: Any) -> str:
    """An http(s) address without a sign-in in it, or ""."""
    if (not isinstance(value, str) or not 0 < len(value) <= _URL_CHARS
            or any(ord(c) < 33 or ord(c) == 127 for c in value)):
        return ""
    try:
        parts = urlsplit(value)
        valid = parts.scheme in {"http", "https"} and parts.hostname and not parts.username and not parts.password
    except ValueError:
        return ""
    return value if valid else ""


def _hits(data: Any) -> list[dict[str, str]]:
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, dict):
        return []
    hits = []
    # Web hits first; news hits only fill in when there are fewer web hits than the cap.
    for section in ("web", "news"):
        found = results.get(section)
        for item in found if isinstance(found, list) else ():
            url = _web_link(item.get("url")) if isinstance(item, dict) else ""
            if not url:
                continue  # Nothing to open or cite.
            snippets = item.get("snippets")
            snippet = _line(item.get("description"), _SNIPPET_CHARS) or (
                _line(" ".join(s for s in snippets if isinstance(s, str)), _SNIPPET_CHARS)
                if isinstance(snippets, list) else "")
            hits.append({"title": _line(item.get("title"), _TITLE_CHARS), "snippet": snippet, "url": url})
            if len(hits) == _MAX_RESULTS:
                return hits
    return hits


def _ask(method: str, url: str, *, headers: dict[str, str] | None = None,
         complete: Callable[[bytes], bool] = lambda body: False, **request: Any) -> bytes:
    """One request to You.com and its answer, up to ``_MAX_BYTES``; ``complete`` says when enough has arrived.

    Once Stop is pressed the search was stopped, however the closed connection then ends: with an error, a status or
    half an answer (Linux). No failure keeps the error it came from: one about a header names the key in it.
    """
    import httpx

    from row_bot.cancellation import current_cancellation_scope
    from row_bot.providers.transports.cancellable_http import RequestStopped, cancellable_http_client

    scope = current_cancellation_scope()

    def stopped() -> bool:
        return scope is not None and scope.is_cancelled()

    ends = time.monotonic() + _ANSWER_SECONDS
    sent = {"User-Agent": "Row-Bot", "Accept-Encoding": "identity", **(headers or {})}
    try:
        with cancellable_http_client(timeout=_TIMEOUT_SECONDS, follow_redirects=False) as client:
            with client.stream(method, url, headers=sent, **request) as response:
                status = response.status_code
                if status == 429:
                    raise YouComSearchError("its usage limit is reached")
                if status in (401, 403) and "X-API-Key" in sent:
                    raise YouComKeyError("it refused the saved key")
                if status != 200:
                    raise YouComSearchError(f"HTTP {status}")
                if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                    raise YouComSearchError("it sent an unreadable answer")
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > _MAX_BYTES:
                        raise YouComSearchError("its answer was too long")
                    if complete(body):
                        break
                    if stopped():
                        raise _Stopped()
                    if time.monotonic() > ends:
                        raise YouComSearchError("it timed out")
        if stopped():
            raise _Stopped()
        return bytes(body)
    except Exception as exc:
        if stopped() or isinstance(exc, RequestStopped):
            raise _Stopped() from None
        if not isinstance(exc, (httpx.HTTPError, httpx.StreamError)):
            raise
        slow = isinstance(exc, httpx.TimeoutException)
        raise YouComSearchError("it timed out" if slow else "it couldn't be reached") from None


def _loads(raw: str | bytes) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return None


def _search_keyed(query: str, api_key: str) -> list[dict[str, str]]:
    global _refused
    from row_bot.secret_store import fingerprint

    try:
        body = _ask("GET", YOUCOM_SEARCH_URL, headers={"X-API-Key": api_key, "Accept": "application/json"},
                    params={"query": query, "count": _MAX_RESULTS})
    except YouComKeyError:
        _refused = fingerprint(api_key)
        raise
    _refused = ""
    data = _loads(body)
    if not isinstance(data, dict):
        raise YouComSearchError("it sent an unreadable answer")
    return _hits(data)


def _search_keyless(query: str) -> list[dict[str, str]]:
    request_id = 1
    payload = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": {"name": "you-search", "arguments": {"query": query, "count": _MAX_RESULTS}},
    }

    def answered(body: bytes) -> bool:
        # A server may keep an event stream open after its answer.
        return body.endswith((b"\n\n", b"\r\n\r\n")) and _mcp_message(body, request_id) is not None

    message = _mcp_message(_ask("POST", YOUCOM_MCP_URL, headers={"Accept": "application/json, text/event-stream"},
                                json=payload, complete=answered), request_id)
    if message is None:
        raise YouComSearchError("it sent an unreadable answer")
    if message.get("error"):
        raise YouComSearchError("it returned an error")
    result = message.get("result")
    if not isinstance(result, dict):
        raise YouComSearchError("it sent an unreadable answer")
    blocks = result.get("content")
    texts = [block["text"] for block in blocks if isinstance(block, dict) and isinstance(block.get("text"), str)
             ] if isinstance(blocks, list) else []
    if result.get("isError"):
        if "rate limit" in " ".join(texts).lower():
            raise YouComSearchError("its usage limit is reached")
        raise YouComSearchError("it returned an error")
    data = result.get("structuredContent")
    if not isinstance(data, dict):
        data = _loads(texts[0]) if texts else None
    if not isinstance(data, dict):
        raise YouComSearchError("it sent an unreadable answer")
    return _hits(data)


def _mcp_message(body: bytes, request_id: int) -> dict | None:
    """The JSON-RPC response for ``request_id`` from a JSON or SSE (``text/event-stream``) body, or None."""
    text = bytes(body).decode("utf-8", "replace").strip()
    if text.startswith("{"):
        candidates = [text]
    else:
        # An SSE event can carry its payload over several data: lines, joined by newlines.
        candidates, data_lines = [], []
        for line in text.replace("\r\n", "\n").split("\n") + [""]:
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif not line.strip() and data_lines:
                candidates.append("\n".join(data_lines))
                data_lines = []
    for raw in candidates:
        message = _loads(raw)
        # Server notifications (no id) can arrive before the response.
        if (
            isinstance(message, dict)
            and message.get("id") == request_id
            and ("result" in message or "error" in message)
        ):
            return message
    return None


registry.register(YouComSearchTool())
