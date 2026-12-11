"""One safe path for catalog traffic, display links, short-lived previews and files."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
import ipaddress
import os
from pathlib import Path
import socket
import stat
import threading
import time
from typing import Any
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import httpx

_REDIRECTS = {301, 302, 303, 307, 308}
_CREDENTIALS = {"authorization", "cookie", "proxy-authorization"}
# IPv6 forms that carry an IPv4 address: NAT64 and the deprecated IPv4-compatible block.
_EMBEDDED = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("::/96"))
# A cloud host service on an otherwise global address: Azure's wire server. The other metadata services
# (169.254.169.254, fd00:ec2::254, 100.100.100.200, ...) are link-local, private or shared, so not global.
_HOST_SERVICES = frozenset({ipaddress.ip_address("168.63.129.16")})
# The check of the work a fetch belongs to (a plan step): its stop or a sign-out ends the download.
_CHECK: ContextVar[Callable[[], None] | None] = ContextVar("row_bot_fetch_check", default=None)


class Refused(ValueError):
    """A fetch refused by one of the rules: ``str()`` is still the caller's code; ``reason`` names the rule for
    a log line (``not_https``, ``fragment``, ``port``, ``redirect_budget``, ``content_encoding``, ``too_large``...)."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(code)
        self.reason = reason


def _url_refusal(parts: Any, allowed: frozenset[str] | None, reviewed: bool) -> str:
    """The rule a hop's link breaks; '' when it may be fetched."""
    if parts.scheme != "https":
        return "not_https"
    if not parts.hostname:
        return "no_host"
    if parts.username or parts.password:
        return "credentials"
    if parts.fragment:
        return "fragment"
    if parts.port not in {None, 443}:
        return "port"
    if allowed is not None and not reviewed and parts.hostname not in allowed:
        return "unreviewed_host"
    return ""


@contextmanager
def checked(check: Callable[[], None]) -> Iterator[None]:
    """Every fetch inside (however deep in a catalog adapter) calls ``check`` per hop and while it
    reads, so stopping a plan or signing out stops a download that is already running."""
    token = _CHECK.set(check)
    try:
        yield
    finally:
        _CHECK.reset(token)


def public_url(value: object, *, limit: int = 2048) -> str:
    """A credential-free https link that is safe to display, otherwise ''."""
    text = str(value or "").strip()
    try:
        parts = urlsplit(text)
        valid = (parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
                 and len(text) <= limit and not any(ord(c) < 33 for c in text))
    except ValueError:
        valid = False
    return text if valid else ""


def _global(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if not address.is_global or address in _HOST_SERVICES:
        return False
    if address.version == 6:
        embedded = address.ipv4_mapped
        if embedded is None and any(address in network for network in _EMBEDDED):
            embedded = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        if embedded is not None and (not embedded.is_global or embedded in _HOST_SERVICES):
            return False
    return True


def _public_addresses(host: str, refused: str) -> list[str]:
    """Resolve once; a name reaching loopback, private or link-local space is refused."""
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise Refused(refused, "local_name")
    try:
        found = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ConnectionError("source_unreachable") from exc
    addresses = [ipaddress.ip_address(item[4][0].split("%", 1)[0]) for item in found]
    if not addresses or not all(_global(address) for address in addresses):
        raise Refused(refused, "private_address")
    return list(dict.fromkeys(str(address) for address in addresses))


def proxy_for(host: str) -> str | None:
    """The system or environment proxy for a reviewed host, or None to connect directly.

    Reads the environment, the Windows registry or macOS settings through the
    standard library; only http(s) proxies are used, and PAC scripts are not run."""
    import urllib.request
    try:
        proxies = urllib.request.getproxies()
        if not proxies or urllib.request.proxy_bypass(host):
            return None
    except (OSError, ValueError, TypeError):
        return None
    proxy = proxies.get("https") or proxies.get("all") or ""
    proxy = proxy if "://" in proxy or not proxy else "http://" + proxy  # HTTPS_PROXY=proxy.corp:8080
    try:
        parts = urlsplit(proxy)
        parts.port  # A malformed port raises here.
    except ValueError:
        return None
    return proxy if parts.scheme in {"http", "https"} and parts.hostname else None


# Addresses that couldn't be connected to lately go last, so a dead one costs one wait, not one per fetch.
_UNREACHABLE: dict[str, float] = {}
_UNREACHABLE_FOR = 600.0
_UNREACHABLE_LOCK = threading.Lock()
_PROBE = 5.0  # Seconds to connect while another address could answer instead.


class _Pinned(httpx.HTTPTransport):
    """Connect to a checked address while TLS and Host keep the reviewed name. One that can't be connected
    to (found live: one of a host's four addresses never answered) gives way to the next, until the fetch's
    deadline; nothing was sent to it, so nothing is repeated."""

    def __init__(self, host: str, addresses: list[str], deadline: float) -> None:
        super().__init__()
        self.host, self.addresses, self.deadline = host, addresses, deadline

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != self.host:
            raise httpx.ConnectError("unreviewed host")
        with _UNREACHABLE_LOCK:
            now = time.monotonic()
            for address, failed in list(_UNREACHABLE.items()):
                if now - failed >= _UNREACHABLE_FOR:
                    del _UNREACHABLE[address]
            addresses = sorted(self.addresses, key=lambda address: address in _UNREACHABLE)
        for number, address in enumerate(addresses):
            extensions = {**request.extensions, "sni_hostname": self.host}
            if number < len(addresses) - 1 and isinstance(extensions.get("timeout"), dict):
                # Another address waits: this one gets a short while to connect; the last gets it all.
                extensions["timeout"] = {**extensions["timeout"],
                                         "connect": min(extensions["timeout"].get("connect") or _PROBE, _PROBE)}
            pinned = httpx.Request(request.method, request.url.copy_with(host=address), headers=request.headers,
                stream=request.stream, extensions=extensions)
            try:
                return super().handle_request(pinned)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                with _UNREACHABLE_LOCK:
                    _UNREACHABLE[address] = time.monotonic()
                if number == len(addresses) - 1 or time.monotonic() > self.deadline:
                    raise
        raise httpx.ConnectError("no address")


def fetch(url: str, *, hosts: Iterable[str] | None, max_bytes: int, timeout: float = 20,
          headers: Mapping[str, str] | None = None, redirects: int = 0,
          exact_redirects: Mapping[str, str] | None = None, meta: dict | None = None,
          refused: str = "package_source_not_supported", too_large: str = "package_download_too_large",
          method: str = "GET", check: Callable[[], None] | None = None,
          duration: float | None = None,
          progress: Callable[[int, int | None], None] | None = None) -> bytes:
    """Bounded https GET without automatic redirects.

    ``hosts`` is a reviewed allow-list; ``None`` admits any public name. A direct
    connection is made only to a checked global address. A reviewed host (and only
    a reviewed host) goes through the system or environment proxy when one is set:
    the proxy then resolves the name, so the address check cannot apply there and
    the allow-list is the guard. Each redirect hop is checked again, its proxy is
    chosen again, and credentials never cross to another host. An exact
    ``source -> destination`` pair allows one reviewed migration off the list.
    Bodies are never decompressed, so ``max_bytes`` bounds what is held, and the
    whole fetch has one deadline (``duration``, six times ``timeout`` unless given) as well
    as the per-read ``timeout``. ``meta``
    receives the final response's status and headers. ``check`` (or the one set by
    ``checked``) runs before each hop and about four times a second while reading,
    and stops the fetch by raising. ``progress`` is told the bytes read so far and
    the length the final response announced (None when it announced none) as often,
    and once at the end. ``HEAD`` returns no body.
    """
    check = check or _CHECK.get() or (lambda: None)
    if method not in {"GET", "HEAD"}:
        raise Refused(refused, "method")
    allowed = None if hosts is None else frozenset(hosts)
    pairs, budget, sent, previous, reviewed = dict(exact_redirects or {}), redirects, dict(headers or {}), "", False
    deadline = time.monotonic() + (timeout * 6 if duration is None else duration)
    while True:
        check()
        parts = urlsplit(url)
        rule = _url_refusal(parts, allowed, reviewed)
        if rule:
            raise Refused(refused, rule)
        if previous and urlsplit(previous).hostname != parts.hostname:
            sent = {key: value for key, value in sent.items() if key.lower() not in _CREDENTIALS}
        options: dict[str, Any] = {"timeout": timeout, "follow_redirects": False, "trust_env": False}
        proxy = proxy_for(parts.hostname) if allowed is not None else None
        if proxy:
            options["proxy"] = proxy
        else:
            options["transport"] = _Pinned(parts.hostname, _public_addresses(parts.hostname, refused), deadline)
        # A fresh client per hop: no cookie or connection state crosses origins.
        with httpx.Client(**options) as client:
            with client.stream(method, url, headers={"User-Agent": "Row-Bot", **sent, "Accept-Encoding": "identity"}) as response:
                if response.status_code in _REDIRECTS:
                    location = response.headers.get("location", "")
                    reviewed = pairs.pop(url, None) == location
                    if not reviewed and (budget < 1 or not location):
                        raise Refused(refused, "redirect_budget" if location else "redirect_without_location")
                    budget -= 0 if reviewed else 1
                    previous, url = url, location if reviewed else urljoin(url, location)
                    continue
                response.raise_for_status()
                if meta is not None:
                    meta.update(status=response.status_code, headers={k.lower(): v for k, v in response.headers.items()})
                if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                    raise Refused(refused, "content_encoding")
                announced = response.headers.get("content-length", "").strip()
                total = int(announced) if announced.isdigit() else None
                data, checked_at = bytearray(), time.monotonic()
                for chunk in response.iter_bytes() if method == "GET" else ():  # Identity only: nothing is decompressed.
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise Refused(too_large, "too_large")
                    if time.monotonic() > deadline:
                        raise TimeoutError("source_timeout")
                    if time.monotonic() - checked_at >= 0.25:
                        check()
                        if progress is not None:
                            progress(len(data), total)
                        checked_at = time.monotonic()
                check()
                if progress is not None:
                    progress(len(data), total)
                return bytes(data)


def _reviewed(host: str, allowed: frozenset[str]) -> bool:
    """An exact reviewed name, or a subdomain of a reviewed ``.suffix`` (a download's CDN)."""
    host = host.lower().rstrip(".")
    return host in allowed or any(entry.startswith(".") and host.endswith(entry) for entry in allowed)


@contextmanager
def open_stream(url: str, *, hosts: Iterable[str], timeout: float = 30, headers: Mapping[str, str] | None = None,
                redirects: int = 3, refused: str = "download_source_refused",
                check: Callable[[], None] | None = None) -> Iterator[httpx.Response]:
    """A reviewed https GET whose body the caller reads in chunks (large downloads that resume).

    The same rules as :func:`fetch`, without holding the body: ``hosts`` is the reviewed list
    (exact names, or ``.example.org`` for its subdomains, as a download's CDN needs); a direct
    connection goes only to a checked global address, a reviewed host may go through the
    system or environment proxy; each redirect hop is checked again and nothing but the
    reviewed headers (a ``Range``, say) is ever sent, so no credential crosses a host. Yields
    the final response (2xx); ``timeout`` bounds each read, not the whole download.
    """
    check = check or _CHECK.get() or (lambda: None)
    allowed = frozenset(item.lower() for item in hosts)
    sent = {key: value for key, value in dict(headers or {}).items() if key.lower() not in _CREDENTIALS}
    budget = redirects
    while True:
        check()
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.fragment or parts.port not in {None, 443} or not _reviewed(parts.hostname, allowed)):
            raise ValueError(refused)
        options: dict[str, Any] = {"timeout": timeout, "follow_redirects": False, "trust_env": False}
        proxy = proxy_for(parts.hostname)
        if proxy:
            options["proxy"] = proxy
        else:
            options["transport"] = _Pinned(parts.hostname, _public_addresses(parts.hostname, refused),
                                           time.monotonic() + timeout * 6)
        with httpx.Client(**options) as client:
            with client.stream("GET", url, headers={"User-Agent": "Row-Bot", **sent,
                                                    "Accept-Encoding": "identity"}) as response:
                if response.status_code in _REDIRECTS:
                    location = response.headers.get("location", "")
                    if budget < 1 or not location:
                        raise ValueError(refused)
                    budget -= 1
                    url = urljoin(url, location)
                    continue
                response.raise_for_status()
                if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                    raise ValueError(refused)
                yield response
                return


class TtlCache:
    """Short-lived, owner-keyed values. Full caches evict the oldest, or refuse."""

    def __init__(self, ttl: float, capacity: int, *, full: str | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl, self.capacity, self.full, self.clock = ttl, capacity, full, clock
        self._items: dict[Any, tuple[float, Any]] = {}
        self._lock = threading.RLock()

    def get(self, key: Any) -> Any:
        with self._lock:
            entry = self._items.get(key)
            if entry is not None and self.clock() - entry[0] <= self.ttl:
                return entry[1]
            self._items.pop(key, None)
            return None

    def room(self) -> None:
        """Expire old values; a refusing cache raises before any costly work."""
        with self._lock:
            now = self.clock()
            for old in [k for k, (stamp, _) in self._items.items() if now - stamp > self.ttl]:
                del self._items[old]
            if self.full and len(self._items) >= self.capacity:
                raise ValueError(self.full)

    def put(self, key: Any, value: Any) -> None:
        with self._lock:
            self._items.pop(key, None)
            self.room()
            while len(self._items) >= self.capacity:
                del self._items[next(iter(self._items))]
            self._items[key] = (self.clock(), value)

    def forget(self, match: Callable[[Any], bool]) -> list[Any]:
        """Drop the keys *match* picks (an owner's values when the owner goes); returns them."""
        with self._lock:
            gone = [key for key in self._items if match(key)]
            for key in gone:
                del self._items[key]
            return gone

    def __len__(self) -> int:
        return len(self._items)


def write_atomic(path: Path, data: bytes | str, *, cancelled: Callable[[], bool] = lambda: False) -> None:
    """Publish a whole file readable only by this account, never through a link;
    only its own temporary is removed."""
    for candidate in (path.parent, path):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise OSError("unsafe_publication_path")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data.encode("utf-8") if isinstance(data, str) else data)
            stream.flush()
            os.fsync(stream.fileno())
        if cancelled():
            raise ValueError("integration_search_cancelled")
        # Antivirus can hold a just-written file for a moment (WinError 5 or 32): try again briefly rather
        # than lose the write (a plugin's saved state, a catalog).
        for attempt in range(5):
            try:
                os.replace(temporary, path)
                break
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (5, 32) or attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
