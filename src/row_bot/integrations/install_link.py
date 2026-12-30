"""Install links (EC-M1): ``row-bot://add-app?url=…`` from a web page opens Add from link or file.

A link only fills in the address: the person still presses Continue to look it up and reviews the plan before
anything is added. So a link carries an https address and, at most, what kind of thing it is. It never carries a
command, a key or anything else to run, and anything else in it refuses the whole link. The launcher, the
launcher that owns the data folder and the window each parse it again; none trusts the one before.

Standard library only: the app window's process imports it.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

SCHEME = "row-bot"
ACTION = "add-app"
KINDS = ("", "mcp", "skill", "plugin")
MAX_LINK = 4096
MAX_URL = 2048
# What a refused link opens: Add from link or file, empty, saying the link was not one Row-Bot opens.
APPS_PAGE = "settings/apps"
REFUSED_PAGE = APPS_PAGE + "?add_refused=1"
# A query word that names a secret: a link that carries one is refused, whatever its value.
_SECRET_WORDS = frozenset({
    "accesstoken", "apikey", "apitoken", "auth", "authorization", "bearer", "code", "credential",
    "credentials", "jwt", "key", "passwd", "password", "pwd", "secret", "session", "sessionid", "sig",
    "signature", "token",
})
_UNSAFE = re.compile(r"[\x00-\x20\x7f\\]")


class InstallLinkRefused(ValueError):
    """The link isn't one Row-Bot opens. ``code`` says why, for the log; the person sees one plain line."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class InstallLink:
    """What an install link may ask: to look up *url* as *kind* ("" lets Row-Bot tell)."""

    url: str
    kind: str = ""

    def page(self) -> str:
        """The client page that opens Add from link or file with this address filled in."""
        query = {"add": self.url, **({"kind": self.kind} if self.kind else {})}
        return APPS_PAGE + "?" + urlencode(query)


def install_link(url: object, kind: object = "") -> InstallLink:
    """The link's fields, checked: an https address with a host, no sign-in or key in it, and a known kind."""
    if not isinstance(url, str) or not isinstance(kind, str):
        raise InstallLinkRefused("not_text")
    if not url or len(url) > MAX_URL or _UNSAFE.search(url):
        raise InstallLinkRefused("bad_url")
    if kind not in KINDS:
        raise InstallLinkRefused("unknown_kind")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise InstallLinkRefused("bad_url") from None
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise InstallLinkRefused("not_https")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise InstallLinkRefused("carries_sign_in")
    if port == 0:
        raise InstallLinkRefused("bad_url")
    for name, _value in parse_qsl(parts.query, keep_blank_values=True):
        if _names_a_secret(name):
            raise InstallLinkRefused("carries_key")
    if parts.fragment and any(_names_a_secret(name) for name, _ in parse_qsl(parts.fragment, keep_blank_values=True)):
        raise InstallLinkRefused("carries_key")
    return InstallLink(url, kind)


def valid_install_page(page: object) -> bool:
    """Whether *page* is one an install link opens (:meth:`InstallLink.page`, or :data:`REFUSED_PAGE`). The
    window checks it again: its control port asks without a key."""
    if page == REFUSED_PAGE:
        return True
    if not isinstance(page, str) or not page.startswith(APPS_PAGE + "?") or len(page) > MAX_LINK:
        return False
    try:
        fields = parse_qsl(page[len(APPS_PAGE) + 1:], strict_parsing=True, max_num_fields=2)
    except ValueError:
        return False
    values = dict(fields)
    if len(values) != len(fields) or not set(values) <= {"add", "kind"} or "add" not in values:
        return False
    try:
        return install_link(values["add"], values.get("kind", "")).page() == page
    except InstallLinkRefused:
        return False


def parse_install_link(link: object) -> InstallLink:
    """A ``row-bot://add-app?url=…[&kind=…]`` link, checked; :class:`InstallLinkRefused` for anything else."""
    if not isinstance(link, str):
        raise InstallLinkRefused("not_text")
    if not link or len(link) > MAX_LINK or _UNSAFE.search(link):
        raise InstallLinkRefused("bad_link")
    try:
        parts = urlsplit(link)
    except ValueError:
        raise InstallLinkRefused("bad_link") from None
    if parts.scheme.lower() != SCHEME:
        raise InstallLinkRefused("not_row_bot")
    if parts.netloc.lower() != ACTION or parts.path not in {"", "/"} or parts.fragment:
        raise InstallLinkRefused("unknown_action")
    try:
        fields = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
    except ValueError:
        raise InstallLinkRefused("bad_query") from None
    names = [name for name, _ in fields]
    if len(set(names)) != len(names) or not set(names) <= {"url", "kind"} or "url" not in names:
        raise InstallLinkRefused("bad_query")
    values = dict(fields)
    return install_link(values["url"], values.get("kind", ""))


def _names_a_secret(name: str) -> bool:
    words = re.split(r"[^a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1_\2", name).lower())
    return any(word in _SECRET_WORDS for word in words) or re.sub(r"[^a-z0-9]", "", name.lower()) in _SECRET_WORDS
