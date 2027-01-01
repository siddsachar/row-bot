"""Connection-scoped protected credentials and MCP SDK OAuth transport auth.

No browser, provider request or secure-store probe occurs on a settings read.
"""
from __future__ import annotations

import base64
import asyncio
import copy
import hashlib
import ipaddress
import json
import logging
import functools
import re
import socket
import threading
import time
from collections.abc import Collection, Mapping
from types import MappingProxyType
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import httpx

from row_bot import secret_store
from row_bot.integrations.safe import _global, proxy_for

_NAMESPACE = "mcp_connections"
# Row-Bot's OAuth client identity for servers that accept Client ID Metadata Documents: a static file
# published with the docs site (docs-site/static/oauth/client-metadata.json). It holds no secret.
CLIENT_METADATA_URL = "https://row-bot.ai/oauth/client-metadata.json"
_DOCUMENT_PORTS = (None, 80, 8080)  # The loopback redirects that document lists exactly (8080: Row-Bot's own port).


def document_redirect(callback_uri: str) -> str:
    """How Row-Bot's client ID metadata document covers a sign-in's callback: "listed" (an address it lists
    exactly), "loopback" (127.0.0.1 on another port, as when 8080 was taken: only its portless entry covers it,
    and RFC 8252 asks a server to accept any port there, which not every server does), or "" (not at all)."""
    parts = urlsplit(callback_uri)
    if parts.hostname != "127.0.0.1" or parts.path != CALLBACK_PATH:
        return ""
    return "listed" if parts.port in _DOCUMENT_PORTS else "loopback"
CALLBACK_PATH = "/api/v1/settings/mcp/auth/callback"
# Where a sign-in finished on another device (a phone, a remote browser) sends that device's browser: an address
# that doesn't load there, which the person pastes back into Row-Bot. Portless loopback, so the published client
# metadata lists it exactly, a registered client records it, and a person's own OAuth app can list one address
# that works from this computer too (RFC 8252 lets loopback take any port).
PASTE_CALLBACK = "http://127.0.0.1" + CALLBACK_PATH
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
# Who is asking, as catalog downloads say it too: some services (Algolia) refuse the HTTP library's own name.
AGENT = {"User-Agent": "Row-Bot"}
# The one unauthenticated request a look at a server's sign-in makes to it.
OPENING = {**AGENT, "MCP-Protocol-Version": "2025-11-25", "Accept": "application/json, text/event-stream"}
INITIALIZE = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
    "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "Row-Bot", "version": "1"}}}
_REF = re.compile(r"[a-f0-9]{32}")
_LIMIT = 64 * 1024
_STORE_LOCK = threading.RLock()


def _serialized(function):
    @functools.wraps(function)
    def guarded(*args, **kwargs):
        with _STORE_LOCK:
            return function(*args, **kwargs)
    return guarded


class McpAuthError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def origin(url: str) -> str:
    p = urlsplit(url)
    if p.scheme not in {"https", "http"} or not p.hostname or p.username or p.password or p.fragment:
        raise McpAuthError("mcp_auth_endpoint_invalid")
    return f"{p.scheme}://{p.netloc.lower()}"


def public_endpoint(url: str, *, resolve: bool = False) -> str:
    """OAuth discovery cannot reach loopback, private networks or HTTP origins."""
    value = origin(url)
    p = urlsplit(url)
    if p.scheme != "https" or p.port not in {None, 443} or p.hostname == "localhost" or p.hostname.endswith((".local", ".localhost")):
        raise McpAuthError("mcp_auth_endpoint_invalid")
    try:
        literal = ipaddress.ip_address(p.hostname)
    except ValueError:
        literal = None
    if literal is not None and not _global(literal):
        raise McpAuthError("mcp_auth_endpoint_invalid")
    if resolve:
        addresses = socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)
        if not addresses or any(not _global(ipaddress.ip_address(item[4][0])) for item in addresses):
            raise McpAuthError("mcp_auth_endpoint_invalid")
    return value


def remote_proxy(url: str) -> str | None:
    """The proxy for a remote connection without a sign-in (one with a key, or none), as for a sign-in: the system's
    or the environment's, honouring NO_PROXY. Such a connection may be the person's own server on this computer or
    their network, so a loopback, private or local address never goes through it: it connects directly, as before."""
    host = urlsplit(url).hostname or ""
    if not host or host == "localhost" or host.endswith((".local", ".localhost")):
        return None
    try:
        if not _global(ipaddress.ip_address(host)):
            return None
    except ValueError:
        pass
    return proxy_for(host)


class PublicTransport(httpx.AsyncBaseTransport):
    """Resolve once and connect to that public IP, preserving TLS/Host identity. When the system or the
    environment names a proxy for the host (HTTPS_PROXY, honouring NO_PROXY, as account sign-ins do), the
    request goes through it instead. A name that resolves here must still reach only public addresses; one
    that resolves only beyond the proxy (an office network) is left to the proxy."""
    def __init__(self):
        self.transports = {}

    async def handle_async_request(self, request):
        authority = public_endpoint(str(request.url))
        proxy = proxy_for(request.url.host)
        try:
            addresses = await asyncio.to_thread(socket.getaddrinfo, request.url.host, 443, type=socket.SOCK_STREAM)
        except OSError:
            if not proxy:
                raise
            addresses = []
        if (not addresses and not proxy) or any(not _global(ipaddress.ip_address(item[4][0])) for item in addresses):
            raise McpAuthError("mcp_auth_endpoint_invalid")
        if proxy:
            transport = self.transports.get(("proxy", proxy))
            if transport is None:
                transport = self.transports[("proxy", proxy)] = httpx.AsyncHTTPTransport(proxy=proxy)
            return await transport.handle_async_request(request)
        address = addresses[0][4][0]
        transport = self.transports.get(authority)
        if transport is None:
            transport = self.transports[authority] = httpx.AsyncHTTPTransport()
        pinned = httpx.Request(request.method, request.url.copy_with(host=address), headers=request.headers,
            stream=request.stream, extensions={**request.extensions, "sni_hostname": request.url.host})
        return await transport.handle_async_request(pinned)

    async def aclose(self):
        for transport in self.transports.values():
            await transport.aclose()


def binding(name: str, cfg: dict) -> str:
    # An endpoint/argv change cannot adopt credentials from another service; neither can another value of
    # the address's own variables (another tenant of the same service).
    places = {item.get("key") for item in cfg.get("inputs") or [] if isinstance(item, dict) and item.get("target") == "url_variable"}
    values = {key: value for key, value in (cfg.get("input_values") or {}).items() if key in places}
    data = [name, cfg.get("source", {}), cfg.get("transport"), cfg.get("url", ""),
        cfg.get("command", ""), cfg.get("args", [])] + ([values] if values else [])
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def validate_metadata(raw: dict | None) -> dict:
    if raw is None:
        return {}
    allowed = {"mode", "credential_ref", "binding", "label", "bindings", "callback_uri", "operation_id", "read_only"}
    if (type(raw) is not dict or set(raw) - allowed or raw.get("mode") not in {"none", "oauth", "api_key"}
            or raw.get("read_only", True) is not True):
        raise McpAuthError("invalid_mcp_auth")
    for key in ("credential_ref", "operation_id"):
        if raw.get(key) and (type(raw[key]) is not str or not _REF.fullmatch(raw[key].replace("-", ""))):
            raise McpAuthError("invalid_mcp_auth")
    if type(raw.get("label", "")) is not str or len(raw.get("label", "")) > 128:
        raise McpAuthError("invalid_mcp_auth")
    if raw.get("binding") and not re.fullmatch(r"[a-f0-9]{64}", raw["binding"]):
        raise McpAuthError("invalid_mcp_auth")
    bindings = raw.get("bindings", [])
    if type(bindings) is not list or len(bindings) > 16:
        raise McpAuthError("invalid_mcp_auth")
    for value in bindings:
        if (type(value) is not dict or set(value) - {"kind", "name", "key", "prefix"}
                or value.get("kind") not in {"header", "env", "input"}
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,127}", str(value.get("name", "")))
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", str(value.get("key", "")))
                or value.get("prefix", "") not in {"", "Bearer ", "Basic "}):
            raise McpAuthError("invalid_mcp_auth")
        if value["kind"] == "env" and value["name"].upper() in {"PATH", "PYTHONPATH", "PYTHONHOME", "NODE_OPTIONS", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES"}:
            raise McpAuthError("invalid_mcp_auth")
    return copy.deepcopy(raw)


def _index(ref: str) -> dict | None:
    if not _REF.fullmatch(ref):
        raise McpAuthError("invalid_credential_reference")
    raw = secret_store.get_secret(ref, namespace=_NAMESPACE)
    if raw is None:
        return None
    try:
        value = json.loads(raw)
        if not _REF.fullmatch(value["generation"]) or type(value["count"]) is not int or not 1 <= value["count"] <= 100:
            raise ValueError
        return value
    except (ValueError, KeyError, TypeError):
        raise McpAuthError("mcp_credentials_unavailable") from None


def credentials_missing(ref: str) -> bool:
    """Whether nothing is saved for *ref* here, as after a restore on another computer. False when that can't be told."""
    try:
        return _index(ref) is None
    except (McpAuthError, secret_store.SecretStoreError):
        return False


@_serialized
def read_credentials(ref: str) -> dict:
    value = _index(ref)
    if value is None or value.get("cleanup_binding"):
        raise McpAuthError("mcp_sign_in_required")
    pieces = [secret_store.get_secret(f"{ref}:{value['generation']}:{i}", namespace=_NAMESPACE) for i in range(value["count"])]
    try:
        raw = base64.b64decode("".join(pieces), validate=True)
        if len(raw) > _LIMIT or hashlib.sha256(raw).hexdigest() != value["digest"]:
            raise ValueError
        result = json.loads(raw)
        if type(result) is not dict:
            raise ValueError
        return result
    except (TypeError, ValueError):
        raise McpAuthError("mcp_credentials_unavailable") from None


def _delete_parts(ref: str, index: dict | None) -> None:
    if index:
        for i in range(index["count"]):
            secret_store.delete_secret(f"{ref}:{index['generation']}:{i}", namespace=_NAMESPACE)


@_serialized
def write_credentials(ref: str, data: dict) -> None:
    """Chunk below Windows Credential Manager limits; publish its pointer last."""
    before = _index(ref)
    raw = json.dumps(data, ensure_ascii=True, allow_nan=False).encode()
    if len(raw) > _LIMIT:
        raise McpAuthError("mcp_credentials_too_large")
    encoded = base64.b64encode(raw).decode()
    chunks = [encoded[i:i + 900] for i in range(0, len(encoded), 900)]
    generation = uuid4().hex
    index = {"generation": generation, "count": len(chunks), "digest": hashlib.sha256(raw).hexdigest()}
    try:
        for i, part in enumerate(chunks):
            stored = secret_store.set_secret(f"{ref}:{generation}:{i}", part, namespace=_NAMESPACE)
            if stored not in {"keyring", "encrypted_file"}:
                raise McpAuthError("mcp_durable_storage_required")
        stored = secret_store.set_secret(ref, json.dumps(index), namespace=_NAMESPACE)
        if stored not in {"keyring", "encrypted_file"}:
            raise McpAuthError("mcp_durable_storage_required")
    except Exception:
        # A store can raise after accepting the pointer. Never destroy a
        # generation that may already be the active account.
        if _index(ref) != index:
            _delete_parts(ref, index)
        raise
    try:
        _delete_parts(ref, before)
    except secret_store.SecretStoreError:
        logging.getLogger(__name__).warning("Previous MCP credential generation needs cleanup")


@_serialized
def delete_credentials(ref: str) -> None:
    before = _index(ref)
    # The reference is first made unusable, even if a backend cleanup fails.
    secret_store.delete_secret(ref, namespace=_NAMESPACE)
    _delete_parts(ref, before)


@_serialized
def delete_bound_credentials(ref: str, expected_binding: str) -> bool:
    """Clear only this connection's binding; never delete a borrowed reference."""
    before = _index(ref)
    if before is None:
        return True
    if before.get("cleanup_binding"):
        if before["cleanup_binding"] != expected_binding:
            return False
    else:
        if read_credentials(ref).get("binding") != expected_binding:
            return False
        # A protected tombstone withdraws access before removing chunks and
        # retains their generation for restart-safe cleanup after a store error.
        before = {**before, "cleanup_binding": expected_binding}
        stored = secret_store.set_secret(ref, json.dumps(before), namespace=_NAMESPACE)
        if stored not in {"keyring", "encrypted_file"}:
            raise McpAuthError("mcp_durable_storage_required")
    _delete_parts(ref, before)
    secret_store.delete_secret(ref, namespace=_NAMESPACE)
    return True


@_serialized
def delete_replaced(ref: str, *, only: Collection[str] | None = None, keys_of: Collection[str] = ()) -> str:
    """Delete the entry of a replaced sign-in: "deleted", or "absent". One whose connection isn't in ``only`` is left
    ("kept"), and so is a key a person pasted for any connection but ``keys_of`` ("key"). An entry whose deletion had
    already begun is finished."""
    index = _index(ref)
    if index is None:
        return "absent"
    bound = index.get("cleanup_binding")
    if not bound:
        data = read_credentials(ref)
        bound = data.get("binding")
        if ("values" in data or not data.get("tokens")) and bound not in keys_of:
            return "key"
    if only is not None and bound not in only:
        return "kept"
    return "deleted" if delete_bound_credentials(ref, bound) else "kept"



def _session_end(method: str, address: str, endpoint: str) -> bool:
    """While a connection stops, the one request still sent is the MCP library's DELETE that ends the
    session at the connection's own address; refusing it left every hosted session "cleanup unconfirmed"."""
    return method == "DELETE" and urlsplit(address)[:3] == urlsplit(endpoint)[:3]


_READS = {"read", "readonly", "search", "view", "list", "get", "history"}
# Any of these anywhere in a scope's name and it can change something ("read_write", "view_and_edit:files").
_CHANGES = {"write", "edit", "manage", "admin", "delete", "create", "update"}
_ACCOUNT = {"openid", "profile", "email", "offline_access", "refresh_token"}  # Signing in only: they let an app read nothing.


def reads_only(name: str, declared: Mapping[str, bool]) -> bool:
    """Whether a scope only reads: as its reviewed way says, else by its name."""
    if name in declared:
        return declared[name]
    words = re.split(r"[:./_-]", name.lower())
    return name.lower() in _ACCOUNT or (bool({words[0], words[-1]} & _READS) and not _CHANGES & set(words))


def read_scope(scope: str, declared: Mapping[str, bool] = MappingProxyType({})) -> str:
    """The reads in a scope list ("read:jira", "search:confluence", "Mail.Read", "gmail.readonly", plus the
    account's own), or "" when it doesn't split: nothing to leave out, or nothing but the account left. A
    scope Row-Bot can't place counts as a change, so looking things up never asks for it. ``declared``: whether
    each scope the connection's reviewed way describes only reads, whatever the scope is called."""
    names = scope.split()
    reads = [name for name in names if reads_only(name, declared)]
    useful = any(name.lower() not in _ACCOUNT for name in reads)
    return " ".join(reads) if useful and len(reads) < len(names) else ""


def limited(listed: str, granted: str, declared: Mapping[str, bool] = MappingProxyType({})) -> bool:
    """Whether a sign-in can only look things up although the server lists changes too."""
    return (bool(read_scope(listed, declared)) and bool(granted.split())
            and all(reads_only(name, declared) for name in granted.split()))


class TokenStorage:
    """SDK TokenStorage, staging sign-in separately from a working account."""
    def __init__(self, ref: str, expected_binding: str, *, validate=lambda: None, staged: bool = False, data: dict | None = None):
        self.ref, self.binding, self.validate, self.staged = ref, expected_binding, validate, staged
        self.data = copy.deepcopy(data) if data is not None else ({"binding": expected_binding} if staged else read_credentials(ref))
        if self.data.get("binding") != expected_binding:
            raise McpAuthError("mcp_credentials_endpoint_changed")

    async def get_tokens(self):
        from mcp.shared.auth import OAuthToken
        raw = self.data.get("tokens")
        if not raw:
            return None
        raw = dict(raw)
        if self.data.get("expires_at"):
            raw["expires_in"] = max(0, int(self.data["expires_at"] - time.time()))
        return OAuthToken.model_validate(raw)

    async def set_tokens(self, tokens):
        self.validate()
        self.data["tokens"] = tokens.model_dump(mode="json")
        self.data["expires_at"] = time.time() + tokens.expires_in if tokens.expires_in is not None else None
        if not self.staged:
            from row_bot.mcp_client.config import configuration_transaction
            with configuration_transaction():
                self.validate()
                write_credentials(self.ref, self.data)

    async def get_client_info(self):
        from mcp.shared.auth import OAuthClientInformationFull
        raw = self.data.get("client")
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def set_client_info(self, info):
        self.validate()
        if info.client_secret and info.token_endpoint_auth_method in (None, "none"):
            # Issued a secret without saying how to send it (Supabase): the way its metadata lists, else
            # RFC 8414's default. Set in place: the library keeps this same object for the code exchange.
            listed = (self.data.get("metadata") or {}).get("token_endpoint_auth_methods_supported") or []
            info.token_endpoint_auth_method = "client_secret_post" if "client_secret_post" in listed else "client_secret_basic"
        self.data["client"] = info.model_dump(mode="json")
        if not self.staged:
            from row_bot.mcp_client.config import configuration_transaction
            with configuration_transaction():
                self.validate()
                write_credentials(self.ref, self.data)


class _SafeSdkLog(logging.Filter):
    def filter(self, record):
        record.msg, record.args, record.exc_info, record.exc_text = "MCP authorization step failed; sign in again from Integrations.", (), None, None
        return True


def metadata_hop(request: httpx.Request, response: httpx.Response) -> httpx.Request | None:
    """The one redirect a sign-in follows: a read of published metadata (``/.well-known/``) that its own site serves
    at another path (Semgrep). HTTPS, the same host and port, and nothing sent along: no credentials, no cookies.
    Its caller follows it once. What the document says is still checked against the address first asked, never this one."""
    if request.method != "GET" or "/.well-known/" not in request.url.path or response.status_code not in {301, 302, 303, 307, 308}:
        return None
    try:
        target = str(request.url.join(response.headers.get("location", "")))
        if public_endpoint(target) != origin(str(request.url)):
            return None
    except (ValueError, httpx.InvalidURL):  # Not an address, or not a public HTTPS one.
        return None
    kept = {name: request.headers[name] for name in ("accept", "accept-encoding", "mcp-protocol-version", "user-agent") if name in request.headers}
    return httpx.Request("GET", target, headers=kept, extensions=request.extensions)


def names_resource(document, url: str) -> bool:
    """Whether protected resource metadata is about the connection's own address (RFC 9728 section 3.3)."""
    from mcp.shared.auth_utils import check_resource_allowed, resource_url_from_server_url
    return check_resource_allowed(requested_resource=resource_url_from_server_url(url), configured_resource=str(document.resource))


async def answers_openly(http: httpx.AsyncClient, url: str) -> bool:
    """Whether a server answers the opening request without asking for a sign-in. Only the status is looked at."""
    public_endpoint(url)
    async with http.stream("POST", url, json=INITIALIZE, headers=OPENING) as response:
        return response.status_code == 200


def oauth_provider(url: str, callback_uri: str, storage: TokenStorage, *, redirect=None, callback=None,
                   client_metadata_url: str | None = None, scope: str = "", read_only: bool = False,
                   declared: Mapping[str, bool] = MappingProxyType({}), begin: bool = False):
    """``scope``: what a reviewed recipe asks for instead of everything the server lists (GitHub lists
    write and admin scopes a read-mostly connection never needs). ``read_only``: otherwise only the reads
    of what it lists (``declared``: see ``read_scope``). A sign-in notes on ``storage`` what was listed and asked, to tell if it was limited.
    ``begin``: the server answers without asking for a sign-in (``answers_openly``), so this one begins as if it had
    asked. Only for a sign-in the person started at an address the directory says signs in (``apps.signs_in_at``),
    with no token yet; the server must publish how to sign in, and every later check is the same."""
    from mcp.client.auth import OAuthClientProvider, utils
    from mcp.shared.auth import OAuthClientMetadata, OAuthMetadata
    public_endpoint(url)
    if scope and redirect is not None:
        if not re.fullmatch(r"[\x21\x23-\x5B\x5D-\x7E]+( [\x21\x23-\x5B\x5D-\x7E]+)*", scope) or len(scope) > 512:
            raise McpAuthError("mcp_auth_scope_invalid")
    if redirect is not None:
        ask = redirect

        async def redirect(address: str) -> None:
            if begin and provider.context.oauth_metadata is None:
                raise McpAuthError("mcp_sign_in_not_published")
            parts = urlsplit(address)
            query = parse_qsl(parts.query, keep_blank_values=True)
            storage.listed = next((value for key, value in query if key == "scope"), "")
            storage.asked = scope or (read_only and read_scope(storage.listed, declared)) or storage.listed
            query = [(k, v) for k, v in query if k != "scope"] + ([("scope", storage.asked)] if storage.asked else [])
            await ask(urlunsplit(parts._replace(query=urlencode(query))))
    sdk_logger = logging.getLogger("mcp.client.auth.oauth2")
    if not any(isinstance(value, _SafeSdkLog) for value in sdk_logger.filters):
        sdk_logger.addFilter(_SafeSdkLog())

    begin = begin and redirect is not None and not storage.data.get("tokens")
    described = set(utils.build_protected_resource_metadata_discovery_urls(None, url))

    class BoundOAuth(OAuthClientProvider):
        async def async_auth_flow(self, request):
            flow = super().async_auth_flow(request)
            asked = not begin
            try:
                outgoing = await anext(flow)
                while True:
                    try:
                        storage.validate()
                    except asyncio.CancelledError:
                        if not _session_end(request.method, str(request.url), url):
                            raise
                        if not _session_end(outgoing.method, str(outgoing.url), url):
                            # Never renew a sign-in just to end a session: an ordinary error, which the
                            # library's session ending absorbs, so closing still completes.
                            raise McpAuthError("mcp_runtime_stopping") from None
                    public_endpoint(str(outgoing.url))
                    metadata = self.context.oauth_metadata
                    if metadata is not None:
                        expected = self.context.auth_server_url or origin(url)
                        if str(metadata.issuer).rstrip("/") != str(expected).rstrip("/"):
                            raise McpAuthError("mcp_auth_issuer_mismatch")
                        for endpoint in (metadata.authorization_endpoint, metadata.token_endpoint, metadata.registration_endpoint):
                            if endpoint:
                                public_endpoint(str(endpoint))
                        storage.data["issuer"] = expected
                        storage.data["metadata"] = metadata.model_dump(mode="json")
                    if outgoing.headers.get("authorization", "").startswith("Bearer ") and origin(str(outgoing.url)) != origin(url):
                        raise McpAuthError("mcp_auth_origin_mismatch")
                    if "accept" not in outgoing.headers:  # Some token endpoints (GitHub's) answer JSON only when asked.
                        outgoing.headers["Accept"] = "application/json"
                    if "user-agent" not in outgoing.headers:
                        outgoing.headers.update(AGENT)
                    if asked and begin and outgoing is not request:
                        # Nothing is guessed: without its published metadata, naming this address, there is no sign-in.
                        if self.context.protected_resource_metadata is None and str(outgoing.url) not in described:
                            raise McpAuthError("mcp_sign_in_not_published")
                        if outgoing.method != "GET" and metadata is None:
                            raise McpAuthError("mcp_sign_in_not_published")
                    if not asked:
                        asked, response = True, httpx.Response(401, request=request)
                    else:
                        response = yield outgoing
                    hop = metadata_hop(outgoing, response) if outgoing is not request else None
                    if hop is not None:
                        response = yield hop
                    if 300 <= response.status_code < 400:
                        raise McpAuthError("mcp_auth_redirect_refused")
                    try:
                        outgoing = await flow.asend(response)
                    except StopAsyncIteration:
                        break
            finally:
                await flow.aclose()

    provider = BoundOAuth(url, OAuthClientMetadata(client_name="Row-Bot", redirect_uris=[callback_uri],
        grant_types=["authorization_code", "refresh_token"], response_types=["code"], token_endpoint_auth_method="none"),
        storage, redirect_handler=redirect, callback_handler=callback, timeout=300, client_metadata_url=client_metadata_url)
    if storage.data.get("metadata"):
        provider.context.oauth_metadata = OAuthMetadata.model_validate(storage.data["metadata"])
        provider.context.auth_server_url = storage.data["issuer"]
    # SDK 1.29 initializes saved tokens but not their expiry timestamp.
    provider.context.token_expiry_time = storage.data.get("expires_at")
    return provider


_DISCOVERY_LIMIT = 65536


async def _metadata(client: httpx.AsyncClient, url: str) -> bytes | None:
    """A published metadata document, read only up to its size cap; None when absent or too large. One redirect
    on the document's own site is followed (``metadata_hop``)."""
    public_endpoint(url)
    # Uncompressed only, counted as it arrives: a small compressed reply can't grow past the cap in memory.
    request = client.build_request("GET", url, headers={**AGENT, "MCP-Protocol-Version": "2025-11-25", "Accept-Encoding": "identity"})
    answer = await client.send(request, stream=True, follow_redirects=False)
    try:
        hop = metadata_hop(request, answer)
        if hop is not None:
            await answer.aclose()
            answer = await client.send(hop, stream=True, follow_redirects=False)
        if answer.status_code != 200 or answer.headers.get("content-encoding", "identity").strip().lower() not in {"", "identity"}:
            return None
        body = bytearray()
        async for chunk in answer.aiter_bytes():  # Identity only (checked above): nothing is unpacked.
            body += chunk
            if len(body) > _DISCOVERY_LIMIT:
                return None
        return bytes(body)
    finally:
        await answer.aclose()


def device_endpoint(document: bytes | str) -> str:
    """The device authorization endpoint (RFC 8628) an authorization server's metadata offers: only when it lists
    the device grant too and the endpoint is public HTTPS; otherwise ""."""
    try:
        raw = json.loads(document)
        endpoint, grants = raw.get("device_authorization_endpoint"), raw.get("grant_types_supported")
        if not isinstance(endpoint, str) or not isinstance(grants, list) or DEVICE_GRANT not in grants:
            return ""
        public_endpoint(endpoint)
        return endpoint
    except (ValueError, AttributeError):  # Not JSON, not an object, or not a public HTTPS address.
        return ""


async def _discover(url: str, reviewed: bool = False) -> dict:
    from mcp.client.auth import utils
    from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
    public_endpoint(url)
    async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False, transport=PublicTransport()) as client:
        # Only the status and WWW-Authenticate matter; the body (possibly an endless event stream) is never read.
        async with client.stream("POST", url, headers=OPENING, json=INITIALIZE) as response:
            openly = reviewed and response.status_code == 200
            if response.status_code not in {401, 403} and not openly:
                return {"required": False}
            resource = None if openly else utils.extract_resource_metadata_from_www_auth(response)
        found: dict = {"required": True, "issuer": "", "cimd": False, "dcr": False}
        protected = None
        for candidate in utils.build_protected_resource_metadata_discovery_urls(resource, url):
            content = await _metadata(client, candidate)
            if content is not None:
                try:
                    protected = ProtectedResourceMetadata.model_validate_json(content)
                    break
                except ValueError:
                    continue
        if openly and (protected is None or not protected.authorization_servers or not names_resource(protected, url)):
            return {"required": False, "unpublished": True}  # It should sign in, and doesn't say how: never a guess.
        if protected is None or not protected.authorization_servers:
            return {**found, "required": response.status_code == 401}  # A key, not a sign-in, or no metadata at all.
        server = str(protected.authorization_servers[0])
        for candidate in utils.build_oauth_authorization_server_metadata_discovery_urls(server, url):
            content = await _metadata(client, candidate)
            if content is not None:
                try:
                    metadata = OAuthMetadata.model_validate_json(content)
                except ValueError:
                    continue
                return {**found, "issuer": str(metadata.issuer), "cimd": metadata.client_id_metadata_document_supported is True,
                        "dcr": bool(metadata.registration_endpoint), "metadata": True, "device": device_endpoint(content) != ""}
        return {**found, "issuer": server, "metadata": False}


def discover_sign_in(url: str, *, reviewed: bool = False) -> dict:
    """Whether a hosted server asks for a sign-in, and how a client may sign in there: one unauthenticated
    request to the connection's own address, then its published metadata (RFC 9728, RFC 8414). Called
    only inside a plan the person agreed to; nothing is sent but these reads. ``reviewed``: the directory says this
    address signs in (``apps.signs_in_at``), so one that answers without asking still does; ``unpublished`` when it
    then doesn't say how."""
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(1) as pool:  # A plan step may already be inside an event loop.
        try:
            return pool.submit(asyncio.run, _discover(url, reviewed)).result(timeout=60)
        except (httpx.HTTPError, OSError, McpAuthError, concurrent.futures.TimeoutError):
            raise McpAuthError("mcp_sign_in_discovery_failed") from None


def transport_options(name: str, cfg: dict, *, validate=lambda: None) -> tuple[dict, dict]:
    """Resolve explicit secret bindings at use, leaving saved configs redacted."""
    from row_bot.mcp_client.recipe_values import with_recipe_values
    effective = copy.deepcopy(with_recipe_values(cfg))
    metadata = validate_metadata(cfg.get("auth"))
    ref = metadata.get("credential_ref")
    options = {}
    secrets: dict = {}
    hidden: list[str] = []
    if ref:
        if metadata.get("binding") != binding(name, cfg):
            raise McpAuthError("mcp_credentials_endpoint_changed")
        if metadata["mode"] == "oauth":
            def current_authority():
                validate()
                from row_bot.mcp_client import config
                source = cfg.get("source", {})
                if source.get("kind") == "plugin":
                    from row_bot.plugins.mcp import read_plugin_mcp_child
                    current = read_plugin_mcp_child(source["plugin_id"], source["server_id"])
                else:
                    current = config.read_saved_configuration().document.get("servers", {}).get(name, {})
                if current.get("auth") != cfg.get("auth") or binding(name, current) != metadata["binding"]:
                    raise McpAuthError("mcp_auth_configuration_changed")
            options["auth"] = TokenStorage(ref, metadata["binding"], validate=current_authority)
        elif metadata["mode"] == "api_key":
            data = read_credentials(ref)
            if data.get("binding") != metadata["binding"]:
                raise McpAuthError("mcp_credentials_endpoint_changed")
            for item in metadata.get("bindings", []):
                value = data.get("values", {}).get(item["key"])
                if not isinstance(value, str):
                    raise McpAuthError("mcp_credentials_unavailable")
                if item["kind"] == "input":  # A declared input: filled into its templates below.
                    secrets[item["key"]] = value
                    continue
                hidden.append(value)
                effective.setdefault("headers" if item["kind"] == "header" else "env", {})[item["name"]] = item.get("prefix", "") + value
    if cfg.get("inputs"):
        from row_bot.integrations import inputs
        try:
            effective = inputs.resolve(effective, secrets)
        except inputs.InputError:
            raise McpAuthError("mcp_inputs_required") from None
    if options.get("auth"):  # Signs in to the address the person's own values complete.
        options["auth"] = oauth_provider(effective["url"], metadata["callback_uri"], options["auth"])
    if cfg.get("transport", "stdio") != "stdio":
        endpoint_origin = origin(effective["url"])

        async def request_guard(request):
            ending = _session_end(request.method, str(request.url), effective["url"])
            if ending:  # A courtesy: a server that never answers it can't hold a stopping connection for minutes.
                request.extensions["timeout"] = httpx.Timeout(3).as_dict()
            try:
                validate()
            except asyncio.CancelledError:
                if not ending:
                    raise
            if options.get("auth"):
                public_endpoint(str(request.url))
            elif origin(str(request.url)) != endpoint_origin:
                raise McpAuthError("mcp_auth_origin_mismatch")
        proxy = None if options.get("auth") else remote_proxy(effective["url"])

        def factory(headers=None, timeout=None, auth=None):
            transport = (PublicTransport() if options.get("auth")
                         else httpx.AsyncHTTPTransport(proxy=proxy) if proxy else None)
            named = httpx.Headers(headers)
            named.setdefault("User-Agent", AGENT["User-Agent"])  # The person's own header stays.
            return httpx.AsyncClient(headers=named, timeout=timeout or 30, auth=auth,
                follow_redirects=False, trust_env=False, event_hooks={"request": [request_guard]},
                transport=transport)
        options["httpx_client_factory"] = factory
    # What must never appear in an error or a log line about this connection (a key in its address too).
    effective["_redact"] = [value for value in [*hidden, *secrets.values()] if len(value) >= 4]
    return effective, options
