"""Google Workspace through Google's own MCP servers (G2): Gmail, Calendar, Drive, Docs, Sheets and Tasks.

From 1 Feb 2027 Google's Workspace AI Tools Addendum lets an AI agent reach Workspace data only through a Google
MCP server. Row-Bot does that with the person's own Google sign-in (one sign-in, their own Personal-mode client,
kept in the keychain by ``account_tokens``), asking for the scopes of the products they chose.

Google's servers are stateless Streamable HTTP of protocol ``2026-07-28``: every request is one POST, declaring
the client and its capabilities in ``params._meta``; a reply is JSON or an event stream. A call Google wants the
person to confirm (sending to other people, trashing, sharing) comes back as ``resultType: input_required`` with
a form; it is answered, at most once and only ``ALLOW_ONCE`` or ``DENY_ONCE``, with the person's own answer (the
caller's ``confirm``), and the call is sent again unchanged with that answer. Nothing here answers for the person.

Only Google's six hosts are ever contacted; nothing else is sent anywhere.
"""
from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

PROTOCOL = "2026-07-28"
_LIMIT = 8 * 1024 * 1024  # The most of one reply read.
_OFF: set[str] = set()  # Products whose server Google last said is off in the person's project.
_G = "https://www.googleapis.com/auth/"


@dataclass(frozen=True)
class Product:
    key: str  # The Row-Bot tool group that serves it.
    name: str
    host: str
    scopes: tuple[str, ...]  # What a sign-in asks for it.
    older: tuple[str, ...] = ()  # A scope of earlier sign-ins that covers it all by itself.
    services: tuple[str, ...] = ()  # What its Google Cloud project must have turned on.

    @property
    def endpoint(self) -> str:
        return f"https://{self.host}/mcp/v1"


# In the order Settings shows them. Each product's scopes are the fewest that serve Row-Bot's tools for it.
PRODUCTS: dict[str, Product] = {product.key: product for product in (
    Product("gmail", "Gmail", "gmailmcp.googleapis.com", (_G + "gmail.readonly", _G + "gmail.compose"),
            older=("https://mail.google.com/",), services=("gmailmcp.googleapis.com", "gmail.googleapis.com")),
    Product("calendar", "Google Calendar", "calendarmcp.googleapis.com",
            (_G + "calendar.events", _G + "calendar.calendarlist.readonly"),
            older=(_G + "calendar",), services=("calendarmcp.googleapis.com", "calendar-json.googleapis.com")),
    Product("google_drive", "Google Drive", "drivemcp.googleapis.com", (_G + "drive.readonly", _G + "drive.file"),
            older=(_G + "drive",), services=("drivemcp.googleapis.com", "drive.googleapis.com")),
    Product("google_docs", "Google Docs", "docsmcp.googleapis.com", (_G + "documents",),
            services=("docsmcp.googleapis.com", "docs.googleapis.com")),
    Product("google_sheets", "Google Sheets", "sheetsmcp.googleapis.com", (_G + "spreadsheets",),
            services=("sheetsmcp.googleapis.com", "sheets.googleapis.com")),
    Product("google_tasks", "Google Tasks", "tasksmcp.googleapis.com", (_G + "tasks",),
            services=("tasksmcp.googleapis.com",)),
)}
# What a first sign-in asks for when the person chose nothing else.
DEFAULT_PRODUCTS = ("gmail", "calendar")


# Each new product's Row-Bot tools and their kind: "read"; "change" (asks by the approval level); "high"
# (reaches other people or removes something: always asks, and off until the person turns it on).
OPERATIONS: dict[str, dict[str, str]] = {
    "google_drive": {
        "drive_search_files": "read",
        "drive_read_file": "read",
        "drive_create_file": "change",
        "drive_share_file": "high",
        "drive_trash_file": "high",
    },
    "google_docs": {
        "docs_read": "read",
        "docs_append_text": "change",
        "docs_replace_text": "change",
    },
    "google_sheets": {
        "sheets_get_values": "read",
        "sheets_update_values": "change",
        "sheets_append_rows": "change",
    },
    "google_tasks": {
        "tasks_list": "read",
        "tasks_list_lists": "read",
        "tasks_create": "change",
        "tasks_complete": "change",
        "tasks_delete": "high",
    },
}
HOSTS = frozenset(product.host for product in PRODUCTS.values())


def chosen(products: Iterable[str]) -> list[str]:
    """The known products of ``products``, in Settings' order, each once."""
    wanted = set(products)
    return [key for key in PRODUCTS if key in wanted]


def scopes_for(products: Iterable[str]) -> list[str]:
    """What one sign-in for these products asks Google for: the union of their scopes."""
    return list(dict.fromkeys(scope for key in chosen(products) for scope in PRODUCTS[key].scopes))


def covered(granted: Iterable[str], key: str) -> bool:
    """Whether a grant of ``granted`` scopes serves a product: all its own scopes, or an older one covering it."""
    product, granted = PRODUCTS[key], set(granted)
    return set(product.scopes) <= granted or any(scope in granted for scope in product.older)


def granted_products(granted: Iterable[str]) -> list[str]:
    granted = list(granted)
    return [key for key in PRODUCTS if covered(granted, key)]


def enable_link(products: Iterable[str]) -> str:
    """Google Cloud's page that turns on the services these products need in the person's own project."""
    services = list(dict.fromkeys(service for key in chosen(products) for service in PRODUCTS[key].services))
    return "https://console.cloud.google.com/flows/enableapi?apiid=" + ",".join(services)


class GoogleError(RuntimeError):
    """A call that didn't happen, in words for the person and the model. ``code``: ``signed_out`` (sign in again),
    ``refused`` (Google refused Row-Bot's access to the product), ``off`` (its server is off in the person's Google
    project), ``quota`` (Google's daily allowance is used up),
    ``unreachable``, ``denied`` (the person said no), ``blocked`` (their admin blocks it) or ``failed``."""

    def __init__(self, code: str, words: str):
        self.code, self.words = code, words
        super().__init__(words)


@dataclass(frozen=True)
class Confirmation:
    """Google asking the person to confirm one call: its question and Google's own Markdown message."""
    product: str
    tool: str
    question: str
    message: str


def _words(code: str, product: Product) -> str:
    if code == "signed_out":
        return (f"Google didn't accept Row-Bot's sign-in for {product.name}. Sign in to Google again in "
                "Settings › Apps › Google.")
    if code == "refused":
        return (f"Google refused Row-Bot's access to {product.name}. Since Row-Bot 5.6 it goes through Google's own "
                f"{product.name} server, which needs three things in your Google project: its services turned on "
                f"({enable_link([product.key])}), a client made for an AI agent (Quick setup, in Settings › Apps › "
                f"Google), and a sign-in that allowed {product.name}. Sign in again to Google there to fix it.")
    if code == "off":
        return (f"Google's {product.name} server is off in your Google project. Turn it on ({enable_link([product.key])}"
                "), then try again: nothing was changed.")
    if code == "quota":
        return (f"Google's daily allowance for {product.name} in your Google project is used up (about 5,000 "
                "requests a day on Google's free tier). It comes back tomorrow; nothing was changed.")
    return f"Google's {product.name} server couldn't be reached. Try again in a moment."


def _client(host: str):
    """The HTTP client for one of Google's hosts (a test stands in here): no redirects, and the system's or the
    environment's proxy for it, honouring NO_PROXY, as Google's sign-in and every app sign-in use."""
    import httpx

    from row_bot.integrations.safe import proxy_for

    # trust_env=False keeps .netrc logins and SSL_CERT_* overrides away from Google's tokens; only the proxy is taken.
    return httpx.Client(timeout=httpx.Timeout(60, connect=15), trust_env=False, follow_redirects=False,
                        proxy=proxy_for(host))


def _token(product: Product, slot: str) -> str:
    from row_bot import account_tokens

    try:
        return str(account_tokens.google_credentials(slot).token or "")
    except account_tokens.AccountTokenError:
        raise GoogleError("signed_out", _words("signed_out", product)) from None
    except Exception as exc:
        if "invalid_grant" in str(exc).lower() or "revoked" in str(exc).lower():
            account_tokens.record_check(slot, "expired")  # Known not to work: watchers pause (H1).
            raise GoogleError("signed_out", _words("signed_out", product)) from None
        raise GoogleError("unreachable", _words("unreachable", product)) from None


def _meta() -> dict[str, Any]:
    from row_bot.version import __version__

    return {"io.modelcontextprotocol/protocolVersion": PROTOCOL,
            "io.modelcontextprotocol/clientInfo": {"name": "Row-Bot", "version": str(__version__)},
            "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}}}


def _message(body: bytes, kind: str, request_id: int) -> dict[str, Any]:
    """The JSON-RPC answer to ``request_id`` in a reply: plain JSON, or the matching event of an event stream."""
    if "text/event-stream" in kind:
        for block in body.decode("utf-8", "replace").replace("\r\n", "\n").split("\n\n"):
            data = "\n".join(line[5:].lstrip() for line in block.split("\n") if line.startswith("data:"))
            if not data:
                continue
            try:
                found = json.loads(data)
            except ValueError:
                continue
            if isinstance(found, dict) and found.get("id") == request_id:
                return found
        raise ValueError("no answer in the event stream")
    found = json.loads(body)
    if not isinstance(found, dict):
        raise ValueError("not a JSON-RPC message")
    return found


def _header_value(value: str) -> str:
    """A body value as an MCP header: as it is when it is plain printable ASCII, else Base64 in MCP's wrapper."""
    if value and value == value.strip() and all(" " <= char <= "~" for char in value):
        return value
    return "=?base64?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="


def _post(product: Product, method: str, params: dict[str, Any], request_id: int,
          slot: str = "google") -> dict[str, Any]:
    """One request to the product's server; its JSON-RPC ``result``. Raises GoogleError in words."""
    import httpx

    from row_bot import account_tokens

    headers = {"Authorization": f"Bearer {_token(product, slot)}", "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL,
               "Mcp-Method": method}
    if "name" in params:  # tools/call: the server checks the tool's name in the header against the body's.
        headers["Mcp-Name"] = _header_value(str(params["name"]))
    payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": {**params, "_meta": _meta()}}
    try:
        with _client(product.host) as http, http.stream("POST", product.endpoint, headers=headers, json=payload) as reply:
            status, kind = reply.status_code, reply.headers.get("content-type", "")
            body = bytearray()
            for chunk in reply.iter_bytes():
                body += chunk
                if len(body) > _LIMIT:
                    raise GoogleError("failed", f"Google's {product.name} server sent more than Row-Bot reads.")
    except httpx.HTTPError:
        raise GoogleError("unreachable", _words("unreachable", product)) from None
    text = bytes(body).decode("utf-8", "replace")
    if status == 401:
        account_tokens.record_check(slot, "expired")  # Google refuses this sign-in: it needs signing in again.
        raise GoogleError("signed_out", _words("signed_out", product))
    if status == 429 or "RESOURCE_EXHAUSTED" in text or (status == 403 and "quota" in text.lower()):
        raise GoogleError("quota", _words("quota", product))
    if status == 403 and ("SERVICE_DISABLED" in text or "has not been used in project" in text):
        _OFF.add(product.key)  # Settings › Apps shows it on the product's row, with the page that turns it on.
        raise GoogleError("off", _words("off", product))
    if status == 403:
        raise GoogleError("refused", _words("refused", product))
    if status >= 500:
        raise GoogleError("unreachable", _words("unreachable", product))
    try:
        answer = _message(bytes(body), kind, request_id)
    except ValueError:
        raise GoogleError("failed", f"Google's {product.name} server sent an answer Row-Bot couldn't read.") from None
    error = answer.get("error")
    if isinstance(error, dict):
        said = str(error.get("message") or "")
        if "quota" in said.lower() or "RESOURCE_EXHAUSTED" in said:
            raise GoogleError("quota", _words("quota", product))
        raise GoogleError("failed", f"Google's {product.name} server refused the request: {said[:300]}".rstrip(": "))
    if status >= 400 or not isinstance(answer.get("result"), dict):
        raise GoogleError("failed", f"Google's {product.name} server refused the request (HTTP {status}).")
    _OFF.discard(product.key)
    return answer["result"]


def servers_off() -> set[str]:
    """The products whose server Google last said is off in the person's project (until one answers again)."""
    return set(_OFF)


def check_servers(products: Iterable[str]) -> None:
    """Ask each product's server for its tools, so Settings knows which are off; any other failure says nothing."""
    for key in chosen(products):
        try:
            list_tools(key)
        except GoogleError:
            pass


def _approval_request(result: dict[str, Any]) -> dict[str, Any] | None:
    requests = result.get("inputRequests")
    asked = requests.get("approval_choice") if isinstance(requests, dict) else None
    return asked.get("params") if isinstance(asked, dict) and isinstance(asked.get("params"), dict) else None


def _outcome(product: Product, result: dict[str, Any]) -> Any:
    """A finished call's result: its structured content, else its text (JSON when it is JSON)."""
    texts = [str(item.get("text") or "") for item in result.get("content") or []
             if isinstance(item, dict) and item.get("type") == "text"]
    if result.get("isError"):
        said = " ".join(texts).strip()
        reason = json.dumps(((result.get("_meta") or {}).get("google.com/error") or {}))
        if "UserDeniedAction" in reason or "declined the confirmation" in said:
            raise GoogleError("denied", f"Not done: the confirmation for {product.name} was declined.")
        if "AdminPolicyBlock" in reason or "administrator has blocked" in said:
            raise GoogleError("blocked", f"Your Google administrator doesn't let assistants do this in {product.name}.")
        if "UNAVAILABLE" in reason or "currently unavailable" in said.lower():  # Seen live: passes on a retry.
            raise GoogleError("unreachable", _words("unreachable", product))
        raise GoogleError("failed", said[:1000] or f"Google's {product.name} server couldn't do it.")
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    text = "\n".join(texts)
    try:
        return json.loads(text) if text.strip() else {}
    except ValueError:
        return text


def call(product_key: str, tool: str, arguments: dict[str, Any], *,
         confirm: Callable[[Confirmation], bool] | None = None, slot: str = "google") -> Any:
    """Call one of Google's tools for a product with a saved Google sign-in (the default account's unless ``slot``
    names another, ``google_accounts``); its result (a dict, or text).

    ``confirm``: asked when Google wants the person to confirm this call; True only for the person's own yes to
    exactly this call. Without it, or on a no, Google is told DENY_ONCE and nothing is done.
    """
    product = PRODUCTS[product_key]
    params = {"name": tool, "arguments": arguments}
    result = _post(product, "tools/call", params, 1, slot)
    if result.get("resultType") == "input_required":
        asked = _approval_request(result)
        if asked is None or not isinstance(result.get("requestState"), str):
            raise GoogleError("failed", f"Google's {product.name} server asked for something Row-Bot can't answer.")
        schema = ((asked.get("requestedSchema") or {}).get("properties") or {}).get("approval_choice") or {}
        question = Confirmation(product.key, tool, str(schema.get("title") or f"Allow Row-Bot to use {tool}?")[:300],
                                str(asked.get("message") or "")[:2000])
        allowed = bool(confirm and confirm(question)) and "ALLOW_ONCE" in (schema.get("enum") or ["ALLOW_ONCE"])
        choice = "ALLOW_ONCE" if allowed else "DENY_ONCE"
        result = _post(product, "tools/call", {**params, "requestState": result["requestState"], "inputResponses": {
            "approval_choice": {"action": "accept", "content": {"approval_choice": choice}}}}, 2, slot)
        if result.get("resultType") == "input_required":
            raise GoogleError("failed", f"Google's {product.name} server asked again; nothing was done.")
        if not allowed:
            # Google has its DENY_ONCE; whatever it answered, the call didn't happen as far as Row-Bot is told.
            raise GoogleError("denied", f"Not done: you didn't confirm it for {product.name}.")
    return _outcome(product, result)


def list_tools(product_key: str) -> list[dict[str, Any]]:
    """The tools Google's server for a product lists (name, description, inputSchema)."""
    product = PRODUCTS[product_key]
    tools = _post(product, "tools/list", {}, 1).get("tools")
    return [tool for tool in tools or [] if isinstance(tool, dict)]
