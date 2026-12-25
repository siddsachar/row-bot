"""You.com web search tool (opt-in).

Off until the person switches it on in Settings › Tools. With a You.com API key (``YDC_API_KEY``) it calls the
Search API; without one it calls You.com's keyless MCP endpoint. Nothing here runs unless the tool is enabled.
"""

from __future__ import annotations

import json
import logging

from row_bot.tools.base import BaseTool
from row_bot.tools import registry

logger = logging.getLogger(__name__)

YOUCOM_SEARCH_URL = "https://ydc-index.io/v1/search"
YOUCOM_MCP_URL = "https://api.you.com/mcp/free"
YOUCOM_KEY_ENV = "YDC_API_KEY"
_MAX_RESULTS = 8
_TIMEOUT_SECONDS = 20
_USER_AGENT = "row-bot-youcom-search"

# What the model reads when You.com can't answer: a next step, not a stack trace.
SEARCH_FAILED = (
    "Web search couldn't get results just now: You.com didn't answer ({reason}). "
    "Try different words in a minute, or read a page you know with read_url."
)


class YouComSearchError(Exception):
    """You.com was asked and didn't give usable results."""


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
        from row_bot.api_keys import get_key

        try:
            results = search(query, api_key=get_key(YOUCOM_KEY_ENV))
        except YouComSearchError as exc:
            logger.info("You.com search failed: %s", exc)
            return SEARCH_FAILED.format(reason=exc)
        if not results:
            return f"No results found for: {query}"
        return format_results(results)


def search(query: str, *, api_key: str = "") -> list[dict[str, str]]:
    """Search You.com: the keyed Search API when ``api_key`` is set, else the keyless MCP endpoint.

    Returns up to eight ``{"title", "snippet", "url"}`` dicts. Raises ``YouComSearchError``.
    """
    if api_key:
        return _search_keyed(query, api_key)
    return _search_keyless(query)


def format_results(results: list[dict[str, str]]) -> str:
    parts = []
    for i, r in enumerate(results, 1):
        parts.append(f"[Result {i}] {r['title']}\n{r['snippet']}\nSOURCE_URL: {r['url'] or 'Unknown'}")
    return "\n\n---\n\n".join(parts)


def _hits(data) -> list[dict[str, str]]:
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, dict):
        return []
    # Web hits first; news hits only fill in when there are fewer web hits than the cap.
    items = [item for section in ("web", "news") for item in (results.get(section) or []) if isinstance(item, dict)]
    hits = []
    for item in items:
        snippets = item.get("snippets")
        snippet = item.get("description") or (
            " ".join(s for s in snippets if isinstance(s, str)) if isinstance(snippets, list) else ""
        )
        hits.append({
            "title": str(item.get("title") or ""),
            "snippet": str(snippet or ""),
            "url": str(item.get("url") or ""),
        })
    return hits[:_MAX_RESULTS]


def _search_keyed(query: str, api_key: str) -> list[dict[str, str]]:
    import requests

    try:
        response = requests.get(
            YOUCOM_SEARCH_URL,
            headers={"X-API-Key": api_key, "User-Agent": _USER_AGENT},
            params={"query": query, "count": _MAX_RESULTS},
            timeout=_TIMEOUT_SECONDS,
        )
    except requests.exceptions.Timeout as exc:
        raise YouComSearchError("it timed out") from exc
    except requests.exceptions.RequestException as exc:
        raise YouComSearchError("it couldn't be reached") from exc
    if response.status_code in (401, 403):
        raise YouComSearchError("its API key was refused")
    if response.status_code == 429:
        raise YouComSearchError("its usage limit is reached")
    if response.status_code >= 400:
        raise YouComSearchError(f"HTTP {response.status_code}")
    try:
        return _hits(response.json())
    except ValueError as exc:
        raise YouComSearchError("it sent an unreadable answer") from exc


def _search_keyless(query: str) -> list[dict[str, str]]:
    import requests

    request_id = 1
    payload = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": {"name": "you-search", "arguments": {"query": query, "count": _MAX_RESULTS}},
    }
    try:
        response = requests.post(
            YOUCOM_MCP_URL,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "User-Agent": _USER_AGENT,
            },
            json=payload,
            timeout=_TIMEOUT_SECONDS,
        )
    except requests.exceptions.Timeout as exc:
        raise YouComSearchError("it timed out") from exc
    except requests.exceptions.RequestException as exc:
        raise YouComSearchError("it couldn't be reached") from exc
    if response.status_code == 429:
        raise YouComSearchError("its usage limit is reached")
    if response.status_code >= 400:
        raise YouComSearchError(f"HTTP {response.status_code}")

    message = _mcp_message(response.text, request_id)
    if message.get("error"):
        raise YouComSearchError("it returned an error")
    result = message.get("result")
    if not isinstance(result, dict):
        raise YouComSearchError("it sent an unreadable answer")
    if result.get("isError"):
        blocks = result.get("content")
        text = " ".join(
            str(b.get("text") or "") for b in blocks if isinstance(b, dict)
        ) if isinstance(blocks, list) else ""
        if "rate limit" in text.lower():
            raise YouComSearchError("its usage limit is reached")
        raise YouComSearchError("it returned an error")
    data = result.get("structuredContent")
    if not isinstance(data, dict):
        blocks = result.get("content")
        text = next(
            (b.get("text") for b in blocks if isinstance(b, dict) and b.get("type") == "text"), None
        ) if isinstance(blocks, list) else None
        try:
            data = json.loads(text) if isinstance(text, str) else None
        except ValueError:
            data = None
    if not isinstance(data, dict):
        raise YouComSearchError("it sent an unreadable answer")
    return _hits(data)


def _mcp_message(body: str, request_id: int) -> dict:
    """The JSON-RPC response for ``request_id`` from a JSON or SSE (``text/event-stream``) body."""
    stripped = body.strip()
    if stripped.startswith("{"):
        candidates = [stripped]
    else:
        # An SSE event can carry its payload over several data: lines, joined by newlines.
        candidates, data_lines = [], []
        for line in body.splitlines() + [""]:
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif not line.strip() and data_lines:
                candidates.append("\n".join(data_lines))
                data_lines = []
    for raw in candidates:
        try:
            message = json.loads(raw)
        except ValueError:
            continue
        # Server notifications (no id) can arrive before the response.
        if (
            isinstance(message, dict)
            and message.get("id") == request_id
            and ("result" in message or "error" in message)
        ):
            return message
    raise YouComSearchError("it sent an unreadable answer")


registry.register(YouComSearchTool())
