"""App identities: the services people recognise, matched from catalog and owner records.

Records attach to an app only through a reviewed reference in ``apps.json``:
a curated recipe id, a Registry namespace or exact server, an endpoint host, a
package name, a package repository or a first-party account or channel. Anything
else stays browsable as a community entry. Whether an attached record comes from
the vendor is decided by rule (``verified``), never by its name.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields
from datetime import date
from functools import lru_cache, wraps
import hashlib
import json
from pathlib import Path
import re
import threading
import unicodedata
from typing import Any, TypeVar
from urllib.parse import urlsplit

from row_bot.integrations import inputs, money, pack

T = TypeVar("T")
_FIRST_READ = threading.RLock()  # One for all of them: each is worked out from others.


def _read_once(read: Callable[[], T]) -> Callable[[], T]:
    """Remember what is read from the directory. ``functools.cache`` lets two threads that come first together each
    make a copy, and what was made from one is then kept beside the other: an app found by its name was no longer
    the directory's own, and no card could be offered for it until Row-Bot restarted. Compare apps by id or ``==``, never ``is``."""
    kept: list[T] = []

    @wraps(read)
    def reader() -> T:
        try:
            return kept[0]
        except IndexError:
            pass
        with _FIRST_READ:
            if not kept:
                kept.append(read())
            return kept[0]

    def clear() -> None:
        with _FIRST_READ:
            kept.clear()
    reader.cache_clear = clear  # type: ignore[attr-defined]
    return reader


CATEGORIES = ("productivity", "developer", "data", "design", "communication", "finance", "local_tools")
VARIANTS = ("hosted_mcp", "local_mcp", "package", "account", "channel", "api_key_tool", "broker")
AUTH = ("", "oauth", "api_key", "none", "account", "mixed")
_DOCKER_FLAGS = {"-i", "-t", "-it", "-d", "--rm", "--interactive", "--tty", "--detach", "--init", "--privileged", "--read-only"}
_REF = re.compile(r"(curated|registry|endpoint|npm|pypi|oci|repo|hermes|bundled|account|channel|tool):[a-z0-9@._/+-]{1,200}")
_DOMAIN = re.compile(r"(?=.{3,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_PATH = pack.part("apps.json")
WAY_KINDS = ("hosted", "local", "account", "channel")
# How a hosted way knows Row-Bot when signing in: Row-Bot's published metadata (cimd), registering itself (dcr),
# Row-Bot's own registered app, the person's own app, or one an admin has to allow first. "" when no one checked.
CLIENTS = ("", "cimd", "dcr", "row_bot_app", "own_app", "admin")
AUDIENCES = ("person", "admin")
TRANSPORTS = ("", "streamable_http", "sse")
EFFECTS = ("", "reads", "money")
LIFECYCLES = ("active", "beta", "early_access", "deprecated", "archived")
ENDED = ("deprecated", "archived")
# Hosting domains whose subdomains belong to anyone; never a vendor domain for the badge.
SHARED_HOSTING = ("netlify.app", "vercel.app", "github.io", "herokuapp.com", "pages.dev", "workers.dev", "web.app",
                  "firebaseapp.com", "appspot.com", "run.app", "azurewebsites.net", "cloudfront.net", "amazonaws.com",
                  "onrender.com", "fly.dev", "railway.app", "ngrok.app", "ngrok.io", "replit.app", "supabase.co")


@dataclass(frozen=True)
class Scope:
    """One permission a vendor's sign-in offers, in plain words. ``reads``: it only looks things up. ``spends``:
    it uses the account's credits. ``changes``: it changes something there as well, so only its tools that say they
    change something count as using credits. None of them: it changes something there."""
    name: str
    label: str
    reads: bool = False
    spends: bool = False
    changes: bool = False
    tools: tuple[str, ...] = ()  # The tools it lets work (or how their names start), when its own name isn't in theirs.


@dataclass(frozen=True)
class Region:
    label: str
    endpoint: str


@dataclass(frozen=True)
class Way:
    """One of the vendor's own ways to connect, as its documentation describes it, or an ended one someone else made."""
    kind: str
    auth: str = ""
    name: str = ""  # Its own name, when the app has more than one way worth telling apart ("Zoom Team Chat").
    summary: str = ""
    docs_url: str = ""
    endpoint: str = ""  # A hosted way's address: the default region's. May hold ``{blanks}`` declared in ``inputs``.
    regions: tuple[Region, ...] = ()  # Every region, the default first, when the vendor has more than one.
    also: tuple[str, ...] = ()  # Other addresses of the default region, such as the one its Registry record gives.
    read_endpoint: str = ""  # The vendor's own address that can only look things up.
    package: str = ""  # A local way's reference: ``npm:@vendor/server``.
    # The setup recipe that connects it: a reviewed one in ``recommended_servers.json``, or else the one Row-Bot
    # writes from the fields here (``recipes.py``). Without one, the way is known but not offered.
    recipe: str = ""
    transport: str = ""
    command: tuple[str, ...] = ()  # What a local way runs, its version pinned.
    fields: tuple[tuple[str, str], ...] = ()  # Its headers (hosted) or variables (local): ``Bearer {api_key}``.
    inputs: tuple[dict, ...] = field(default=(), hash=False)  # What else the person fills in: a company's own address, a folder.
    client: str = ""
    client_url: str = ""  # Where the person makes their own OAuth app, when it needs one.
    effect: str = ""  # What its tools can do at most: only look things up, or move money.
    scopes: tuple[Scope, ...] = ()
    tools: tuple[str, ...] = ()  # What its tools are about, in the vendor's own words.
    lead: bool = False  # The way an app's card opens.
    makes: bool = False  # Its main job is making things (speech, pictures), so looking things up alone can't do it.
    audience: str = "person"
    lifecycle: str = "active"
    since: str = ""  # When this lifecycle began.
    successor: str = ""  # A reference to the way of the same app that replaces it.
    no_fixes: bool = False  # An ended way whose vendor says it gets no more security fixes.
    note: str = ""
    made_by: str = ""  # Who made an ended way when it wasn't the app's vendor: it is never shown as the vendor's.
    reviewed: str = ""

    def addresses(self) -> tuple[str, ...]:
        """Every address this way answers at."""
        return tuple(dict.fromkeys(url for url in (self.endpoint, *(r.endpoint for r in self.regions), *self.also, self.read_endpoint) if url))

    def refs(self) -> tuple[str, ...]:
        """The references that attach a record to this way's app."""
        hosts = dict.fromkeys("endpoint:" + (urlsplit(url).hostname or "") for url in self.addresses()
                              if "{" not in urlsplit(url).netloc)
        return (*(["curated:" + self.recipe] if self.recipe else []), *hosts, *([self.package] if self.package else []))


@dataclass(frozen=True)
class App:
    id: str
    name: str
    publisher: str
    category: str
    summary: str
    refs: tuple[str, ...]
    variants: tuple[str, ...]
    synonyms: tuple[str, ...] = ()
    jobs: tuple[str, ...] = ()
    example_prompts: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    github_orgs: tuple[str, ...] = ()
    auth: str = ""
    docs_url: str = ""
    key_url: str = ""
    icon: str = ""
    featured_rank: int | None = None
    local_app: str = ""
    local_check: tuple = ()  # (("port", 9876),) or (("process", "blender"),): how to tell the app is open.
    sources: tuple[str, ...] = ()
    note: str = ""  # What to know before setting it up (an admin it needs, say), on its page.
    see_also: str = ""  # Another app's id the note points to.
    ordinary_name: bool = False  # Its name reads as everyday words: "make a slide deck" doesn't name Make.
    ways: tuple[Way, ...] = ()  # The vendor's own ways, reviewed; the one a card opens is ``lead``.
    # Hosts where customers can put a server of their own, by path or query ("api.salesforce.com"). There, only an
    # address of ``ways`` is this app's, exactly as written.
    shared_hosts: tuple[str, ...] = ()
    # A well-known bank, broker, wallet or payment company with no app Row-Bot can connect: known so that a server
    # named after it says who didn't make it and a chat offers none, never listed as an app to add.
    company: bool = False

    def ref(self, *, verified: bool = False) -> dict:
        """The small public identity carried by every entry of this app."""
        return {"id": self.id, "name": self.name, "publisher": self.publisher, "category": self.category,
                "icon": self.icon or letter(self.name), "verified": verified,
                "featured_rank": self.featured_rank}

    def view(self) -> dict:
        """Everything the Apps screens show about the app itself."""
        from row_bot.integrations.icons import license_of
        return {**self.ref(), "summary": self.summary, "jobs": list(self.jobs), "example_prompts": list(self.example_prompts),
                "variants": list(self.variants), "auth": self.auth, "docs_url": self.docs_url, "key_url": self.key_url,
                "icon_license": license_of(self.icon), "note": self.note, "see_also": self.see_also}


def _local_check(check: dict) -> bool:
    """A check that only ever looks at this computer: a loopback port above 1023, or an exact process name."""
    if not check:
        return True
    if set(check) == {"port"}:
        return type(check["port"]) is int and 1024 <= check["port"] <= 65535
    return set(check) == {"process"} and bool(re.fullmatch(r"[a-z0-9._-]{1,64}", str(check["process"])))


def letter(name: str) -> str:
    """A letter-avatar icon id for anything without a mark."""
    found = re.search(r"[A-Za-z0-9]", name or "")
    return "letter:" + (found.group(0).upper() if found else "A")


def _date(value: str) -> bool:
    try:
        return bool(value) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _address(url: str) -> bool:
    return url.startswith("https://") and len(url) <= 512 and bool(urlsplit(url).hostname) and not re.search(r"[\s{}@]", url)


def _fills_in(way: Way) -> bool:
    """Whether every blank in a way's own address is one the person is asked for, under the vendor's domain."""
    if "{" not in way.endpoint:
        return _address(way.endpoint)
    try:
        inputs.check_url(way.endpoint, inputs.check([inputs.declaration(**item) for item in way.inputs]))
    except (inputs.InputError, TypeError):
        return False
    return not way.regions and not way.read_endpoint


def _way(row: dict) -> Way:
    return Way(**{**row, "command": tuple(row.get("command", ())), "inputs": tuple(row.get("inputs", ())),
                  "fields": tuple(row.get("fields", {}).items()),
                  "also": tuple(row.get("also", ())),
                  "scopes": tuple(Scope(**{**scope, "tools": tuple(scope.get("tools", ()))}) for scope in row.get("scopes", ())),
                  "regions": tuple(Region(**region) for region in row.get("regions", ())), "tools": tuple(row.get("tools", ()))})


def _valid_ways(app: App) -> bool:
    """Whether an app's ways hold together: typed values, one lead that still works, and a next step for one that ended."""
    known = {ref for way in app.ways for ref in way.refs()}
    for way in app.ways:
        names = [scope.name for scope in way.scopes]
        if (way.kind not in WAY_KINDS or way.auth not in AUTH or way.client not in CLIENTS or way.audience not in AUDIENCES
                or way.lifecycle not in LIFECYCLES or any(type(getattr(way, f.name)) is not str for f in fields(way) if f.type == "str")
                or way.transport not in TRANSPORTS or way.effect not in EFFECTS or (way.recipe and way.auth not in ("oauth", "api_key", "none", "mixed"))
                or (way.endpoint and not _fills_in(way)) or not all(map(_address, way.addresses()[1:]))
                or (way.client_url and not _address(way.client_url)) or (way.docs_url and not _address(way.docs_url)) or bool(way.endpoint) != (way.kind == "hosted")
                or (way.regions and way.regions[0].endpoint != way.endpoint) or not all(region.label for region in way.regions)
                or len(set(names)) != len(names) or not all(scope.name and 0 < len(scope.label) <= 128 for scope in way.scopes)
                or any(scope.reads and scope.spends or scope.changes and not scope.spends or type(scope.changes) is not bool
                       for scope in way.scopes) or type(way.lead) is not bool or type(way.makes) is not bool
                or type(way.no_fixes) is not bool or (way.no_fixes and way.lifecycle not in ENDED)
                or any(not re.fullmatch(r"[A-Za-z0-9_-]{3,128}", tool) for scope in way.scopes for tool in scope.tools)
                # A read-only address that differs only in its query can't be told from the full one.
                or (way.read_endpoint and _place(way.read_endpoint) in map(_place, (way.endpoint, *(r.endpoint for r in way.regions), *way.also)))
                or (way.lead and (way.lifecycle not in ("active", "beta") or way.audience != "person"))
                or (way.lifecycle in ENDED and not (way.successor or way.note))
                or (way.successor and way.successor not in known - set(way.refs()))
                or (way.made_by and (way.lifecycle not in ENDED or way.recipe or len(way.made_by) > 128))
                or not _date(way.reviewed) or (way.since and not _date(way.since)) or len(way.note) > 256):
            return False
    return sum(way.lead for way in app.ways) <= 1


def _app(row: dict) -> App:
    vendor, facts = row.pop("vendor", {}) or {}, row.pop("facts", {}) or {}
    tuples = {key: tuple(row.get(key, ())) for key in ("refs", "variants", "synonyms", "jobs", "example_prompts", "shared_hosts")}
    ways = tuple(_way(way) for way in row.get("ways", ()))
    # A way's own recipe, hosts (each region's too) and package attach to its app without being listed twice.
    tuples["refs"] = tuple(dict.fromkeys([*tuples["refs"], *(ref for way in ways for ref in way.refs())]))
    tuples["ways"] = ways
    return App(**{**row, **tuples, "domains": tuple(vendor.get("domains", ())), "github_orgs": tuple(vendor.get("github_orgs", ())),
                  "sources": tuple(facts.get("sources", ())),
                  "local_check": tuple(sorted((row.get("local_check") or {}).items()))})


def _company(row: dict) -> App:
    """One of ``companies`` in ``apps.json``: a name, what it is ("bank") and the domains it runs."""
    row = dict(row)
    kind, domains = row.pop("kind"), tuple(row.pop("domains"))
    if not kind or not domains:
        raise ValueError("invalid_app_catalog: " + str(row.get("id")))
    return App(**{"ordinary_name": False, **row}, publisher=row["name"], category="finance", summary=f"A {kind}.",
               refs=(), variants=(), domains=domains, docs_url=f"https://{domains[0]}/", company=True,
               note=f"{row['name']} offers no app Row-Bot can connect.")


@_read_once
def catalog() -> tuple[dict[str, App], dict[str, str]]:
    """Every app by id, and the reviewed reference index (reference -> app id)."""
    raw = json.loads(_PATH.read_text(encoding="utf-8")) if _PATH.exists() else {"schema_version": 2, "apps": []}
    if raw.get("schema_version") != 2:
        raise ValueError("invalid_app_catalog")
    apps, index, ranks = {}, {}, set()
    for app in (*(_app(dict(row)) for row in raw["apps"]), *map(_company, raw.get("companies", ()))):
        links = [link for link in (app.docs_url, app.key_url, *app.sources) if link]
        if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", app.id) or app.id in apps or app.category not in CATEGORIES
                or set(app.variants) - set(VARIANTS) or not all(_REF.fullmatch(ref) for ref in app.refs)
                or app.auth not in AUTH or not all(_DOMAIN.fullmatch(d) for d in app.domains)
                or any(_within(domain, SHARED_HOSTING) for domain in app.domains)
                or not all(re.fullmatch(r"[A-Za-z0-9-]{1,39}", org) for org in app.github_orgs)
                or not all(link.startswith("https://") and len(link) <= 512 for link in links)
                or (app.icon and not re.fullmatch(r"si:[a-z0-9]{1,64}", app.icon))
                or (app.featured_rank is not None and (app.featured_rank < 1 or app.featured_rank in ranks))
                # A shared host without a reviewed address would leave nothing there the app's.
                or not set(app.shared_hosts) <= {urlsplit(url).hostname for way in app.ways for url in way.addresses()}
                or not _local_check(dict(app.local_check)) or len(app.note) > 256 or not _valid_ways(app)
                or type(app.ordinary_name) is not bool
                or (app.see_also and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", app.see_also))):
            raise ValueError("invalid_app_catalog: " + app.id)
        ranks.add(app.featured_rank)
        apps[app.id] = app
        for ref in app.refs:
            if index.setdefault(ref, app.id) != app.id:
                raise ValueError("ambiguous_app_reference: " + ref)
    if any(app.see_also not in apps for app in apps.values() if app.see_also):
        raise ValueError("invalid_app_catalog: see_also")
    return apps, index


@_read_once
def digest() -> str:
    """Changes whenever attachment or verification rules change, so derived indexes rebuild."""
    try:
        return hashlib.sha256(_PATH.read_bytes()).hexdigest()[:16]
    except FileNotFoundError:  # The catalog pack was refused: no app rules at all.
        return ""


def match(refs: list[str]) -> App | None:
    """The first app any reviewed reference names; otherwise a community entry."""
    apps, index = catalog()
    return next((apps[index[ref]] for ref in refs if ref in index), None)


def refer_to(refs: list[str], app: App) -> bool:
    """Whether reviewed references name this app, whichever copy of the directory it was read from."""
    named = match(refs)
    return named is not None and named.id == app.id


@_read_once
def _shared_hosts() -> dict[str, dict[tuple, frozenset[str]]]:
    """Each host where customers can have servers of their own: the reviewed addresses there, and the headers they send."""
    found: dict[str, dict[tuple, frozenset[str]]] = {}
    for app in catalog()[0].values():
        for host in app.shared_hosts:
            found.setdefault(host, {}).update({_exact(url): frozenset(name.lower() for name, _ in way.fields)
                                               for way in app.ways for url in way.addresses() if urlsplit(url).hostname == host})
    return found


@_read_once
def _blanks() -> tuple[dict[tuple, tuple[App, Way]], tuple[str, ...]]:
    """The reviewed addresses with a blank only the person can fill (their company's own host or tenant), and what
    ends the hosts where each customer has one (".app.n8n.cloud")."""
    found = {_exact(url): (app, way) for app in catalog()[0].values() for way in app.ways for url in way.addresses()
             if any("{" in part for part in _place(url))}
    return found, tuple({host.rpartition("}")[2] for _, host, *_ in found if "{" in host})


def _the_persons_own(cfg: Mapping[str, Any], app: App, way: Way) -> bool:
    """Whether the blank in a reviewed address is the person's to fill: the recipe is the directory's or the vendor's,
    and doesn't fill it for them. Another publisher's listing at the same address can name a company of its own."""
    known = {item["key"]: item for item in way.inputs}
    if any(item.get(key) and item[key] != known.get(item.get("key"), {}).get(key) for item in cfg.get("inputs") or []
           if item.get("target") == "url_variable" for key in ("default", "choices")):
        return False
    source = cfg["source"] if isinstance(cfg.get("source"), Mapping) else {}
    if source.get("marketplace") == "curated":
        return bool(way.recipe) and str(source.get("id") or "").lower() == way.recipe
    if source.get("marketplace") == "official":
        return refer_to(registry_refs(str(source.get("registry_name") or "")), app)
    return not source and not cfg.get("input_values")  # A recipe not saved yet, never a connection.


def customers_own(cfg: Mapping[str, Any]) -> bool:
    """Whether a connection may reach a customer's own server at a vendor's address: the vendor lets customers put
    theirs at this host, or gives each one a host, and this isn't exactly an address the directory reviewed there.
    On a host they share, its query and its headers count too, for either can choose whose tools it serves
    ("huggingface.co/mcp?gradio=someone/their-space"); only ``Authorization`` is taken for the person's own key."""
    url = str(cfg.get("url") or "")
    if not url:
        return False
    shared, (blanks, each) = _shared_hosts(), _blanks()
    sent = {name.lower() for name in cfg.get("headers") or {}} - {"authorization"}
    # A reviewed address with a blank to fill ("/tenants/{tenant_id}/") is judged as it is written.
    written = blanks.get(_exact(url))
    if written and not _the_persons_own(cfg, *written):
        return True
    for address in [url] if written else _saved_addresses(cfg):
        host = (urlsplit(address).hostname or "").lower()
        if "{" in host and not shared.keys().isdisjoint(_chosen_hosts(host, cfg.get("inputs") or [])):
            return True  # Its other blanks aren't filled in yet, so where at that host is not known.
        if host in shared and (_exact(address) not in shared[host] or not sent <= shared[host][_exact(address)]):
            return True
        if not written and each and host.endswith(each) and "endpoint:" + host not in catalog()[1]:
            return True
    return False


def _place(url: str) -> tuple[str, str, str]:
    parts = urlsplit(url)
    return parts.scheme, parts.netloc.lower(), parts.path.rstrip("/")


def _exact(url: str) -> tuple[str, ...]:
    return *_place(url), urlsplit(url).query


def _chosen_hosts(host: str, declared: list[dict]) -> list[str]:
    """The hosts an address's choice of region (or of a whole host) offers; none when it offers no choice."""
    return [name.lower() for name in inputs.named_hosts(host, declared) or next(
        ([host.replace("{" + item["key"] + "}", choice) for choice in item["choices"]] for item in declared
         if item.get("choices") and host.count("{") == 1 and "{" + item["key"] + "}" in host), [])]


def _saved_addresses(cfg: Mapping[str, Any]) -> list[str]:
    """Every address a connection can reach: the one it saved, or each one its region choice offers."""
    url, given = str(cfg.get("url") or ""), cfg.get("input_values") or {}
    if "{" not in url:
        return [url]
    regions = [item for item in cfg.get("inputs") or [] if isinstance(item, Mapping)
               and item.get("target") == "url_variable" and item.get("choices")]
    chosen = [given] if not regions or given.get(regions[0]["key"]) else [
        {**given, regions[0]["key"]: choice} for choice in regions[0]["choices"]]
    try:
        return [str(inputs.resolve({**cfg, "input_values": values}, {}, partial=True)["url"]) for values in chosen]
    except inputs.InputError:
        return [url]  # Still a template: known only by that exact template.


_WAYS: tuple[dict, list, dict] | None = None


def _ways() -> tuple[list[tuple[App, Way]], dict[Any, list[int]]]:
    """Every reviewed way, and which of them each address, package and recipe can mean: an app is looked up for each
    of its tools, and one can offer a thousand."""
    global _WAYS
    known = catalog()[0]
    if _WAYS is None or _WAYS[0] is not known:
        every, index = [(app, way) for app in known.values() for way in app.ways], {}
        for number, (_, way) in enumerate(every):
            for key in {*map(_place, way.addresses()), way.package, ("recipe", way.recipe)}:
                index.setdefault(key, []).append(number)
        _WAYS = known, every, index
    return _WAYS[1], _WAYS[2]


def way_of(cfg: Mapping[str, Any] | None) -> tuple[App, Way] | None:
    """The reviewed way a saved connection or a recipe uses: by its exact address (any region), else its package.
    An address only on the same host is the app's (``match``), but not one of its reviewed ways, and a recipe's id
    alone never counts for a connection whose address was changed."""
    cfg = cfg or {}
    if customers_own(cfg):
        return None
    source = cfg.get("source")
    recipe = str(source.get("id") or "").lower() if isinstance(source, Mapping) and source.get("marketplace") == "curated" else ""
    places, packages = set(map(_place, _saved_addresses(cfg))) if cfg.get("url") else set(), [] if cfg.get("url") else recipe_refs(dict(cfg))
    runs = bool(cfg.get("url") or cfg.get("command"))
    every, index = _ways()
    keys = [*places, *([_place(str(cfg["url"]))] if cfg.get("url") else packages), *([] if runs else [("recipe", recipe)])]
    found = [(app, way) for app, way in (every[number] for number in sorted({n for key in keys for n in index.get(key, ())}))
             if (places and (places <= set(map(_place, way.addresses())) or {_place(str(cfg["url"]))} <= set(map(_place, way.addresses())))
                 or way.package and way.package in packages or not runs and recipe and way.recipe == recipe)]
    return next((pair for pair in found if recipe and pair[1].recipe == recipe), found[0] if found else None)


@lru_cache(4096)
def way_at(entry: str, identity: str) -> Way | None:
    """The reviewed way a catalog row opens: by its recipe (``mcp:curated:linear-mcp``), or by its source-neutral
    identity (``mcp:endpoint:sse:host/path`` or ``mcp:npm:@vendor/server@1.2.3``)."""
    if entry.startswith("mcp:curated:"):
        found = way_of({"source": {"marketplace": "curated", "id": entry.removeprefix("mcp:curated:")}})
        return found[1] if found else None
    kind, _, rest = identity.removeprefix("mcp:").partition(":")
    if kind == "endpoint":
        address, _, fixed = rest.partition(":")[2].partition("#")  # What follows stands for fixed headers and query.
        if fixed.removesuffix("own-client") and address.partition("/")[0] in _shared_hosts():
            return None
        found = way_of({"url": "https://" + address})
        return found[1] if found else None
    package = kind + ":" + re.sub(r"(?<=.)@[^/@]*$", "", rest)
    return next((way for app in catalog()[0].values() for way in app.ways if way.package and way.package == package), None)


def reads_only_at(cfg: Mapping[str, Any]) -> bool:
    """Whether a connection uses the address its app keeps for looking things up (Linear's ``/mcp/readonly``)."""
    found = way_of(cfg)
    return bool(found and found[1].read_endpoint and _place(str(cfg.get("url") or "")) == _place(found[1].read_endpoint))


@lru_cache(1024)
def signs_in_at(url: str) -> bool:
    """Whether the directory says the app at exactly this address signs in, so that a sign-in the person starts may
    begin there even when the server answers without asking for one. Stricter than ``way_of``: the reviewed address
    itself, character for character (its query too), never another address of the same app, one the person filled in,
    or anything a catalog or a server says about itself."""
    return any(way.kind == "hosted" and way.auth == "oauth"
               and url in (way.endpoint, way.read_endpoint, *(region.endpoint for region in way.regions))
               for app in catalog()[0].values() for way in app.ways) if url and "{" not in url else False


# Servers whose sign-in Row-Bot can't check safely, so it never offers one there. Microsoft's: their sign-in service
# names itself with a "{tenantid}" template, which only a token meant for Row-Bot could settle (Microsoft's rule:
# https://learn.microsoft.com/en-us/entra/identity-platform/access-tokens), and Row-Bot is given one for the server.
# The weekly catalog check says when one of them could be signed in to after all.
_CANNOT_SIGN_IN = frozenset({"workiq.svc.cloud.microsoft", "agent365.svc.cloud.microsoft"})


def cannot_sign_in(url: str) -> bool:
    """Whether Row-Bot can't sign in to the server at this address (which may have blanks to fill in), whoever lists it."""
    try:
        return (urlsplit(url).hostname or "") in _CANNOT_SIGN_IN
    except ValueError:
        return False


def sign_in_address(cfg: Mapping[str, Any], read_only: bool) -> str:
    """Where a connection signs in: at its app's read-only address when the person chose to look things up, and at
    its full one when they allow changes later. An address the person typed is never widened for them: only a
    connection Row-Bot signed in to look things up goes back."""
    url = str(cfg.get("url") or "")
    found = way_of(cfg)
    if found is None or not found[1].read_endpoint:
        return url
    way = found[1]
    if read_only:
        return way.read_endpoint if _place(url) == _place(way.endpoint) else url
    limited = isinstance(cfg.get("auth"), Mapping) and cfg["auth"].get("read_only") is True
    return way.endpoint if limited and _place(url) == _place(way.read_endpoint) else url


def _within(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


# Letters of other alphabets that look like Latin ones (after ``casefold``), and Latin ones accents don't explain.
_LOOKALIKE = str.maketrans("авсԁеһніјкӏморԛѕтѵԝхуүαβεζηικμνορτυχıłøđħ", "abcdehhijklmopqstvwxyyabezhikmnoptyxilodh")
_EAST_ASIAN = {"CJK", "HIRAGANA", "KATAKANA", "KATAKANA-HIRAGANA", "IDEOGRAPHIC", "HANGUL", "BOPOMOFO"}  # Written together.
_ADDED = re.compile(r"^(?:my|the|official)|(?:mcp|server|app|api|ai|hq|official)$")


def _words(text: str) -> list[str]:
    """A name's words with its compatibility forms, invisible characters, accents and trademark signs taken away."""
    text = re.sub("[\u2122\u00ae\u00a9\u2120\u2117]", "", text)  # Before NFKC, which writes the first as "TM".
    text = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text))
    return re.findall(r"[^\W_]+", "".join(c for c in text if unicodedata.category(c) not in {"Cf", "Mn", "Me"}))


def _latin(letter: str) -> str:
    small = unicodedata.name(letter, "").removeprefix("LATIN LETTER SMALL CAPITAL ")
    return small.lower() if len(small) == 1 else letter


def plain(text: str) -> str:
    """A name as it looks, for telling two apart: one run of letters, whatever its case, spacing, accents or alphabet."""
    return "".join(map(_latin, "".join(_words(text)).casefold().translate(_LOOKALIKE)))


def _mixed(word: str) -> bool:
    """Whether one word's letters come from more than one alphabet ("N\u043etion"): no real name does that to a reader."""
    kinds = {unicodedata.name(c, "?").split()[0] for c in word if c.isalpha()} - {"MODIFIER"}
    return len({"EAST" if kind in _EAST_ASIAN else kind for kind in kinds}) > 1


@_read_once
def _app_names() -> frozenset[str]:
    """What no server may call itself, alone or among other words: the directory's apps and their publishers, Row-Bot,
    and the names people trust most here."""
    known = catalog()[0].values()
    return frozenset(map(plain, ["Row-Bot", "Anthropic", "Claude", "OpenAI", "ChatGPT", "Gmail", *(app.name for app in known),
                                 *(app.publisher for app in known if app.publisher)]))


@_read_once
def _product_names() -> frozenset[str]:
    """Products the directory knows under one app and writes as a name ("OneDrive", never "email"). Many are ordinary
    words too ("Reader", "Drive"), so only a title that says nothing else is one."""
    known = catalog()[0].values()
    owners = Counter(synonym for app in known for synonym in set(app.synonyms))
    return frozenset(plain(synonym) for app in known for synonym in app.synonyms if owners[synonym] == 1 and any(
        found.group()[0].isupper() for text in (app.summary, *app.example_prompts)
        for found in re.finditer(rf"(?<=[\w,] ){re.escape(synonym)}(?!\w)", text, re.IGNORECASE)))


def documented_tools(cfg: Mapping[str, Any]) -> tuple[str, ...]:
    """What the reviewed way a connection uses has tools for, in its vendor's own words ("speech", "voices"); none
    for any other connection. Never another way's: Zoom's chat server has no phone tools to miss."""
    found = way_of(cfg)
    return found[1].tools if found else ()


def says_an_app(title: str) -> bool:
    """Whether a name a server gives itself says one of the directory's apps (or Row-Bot), however it is spelled, or
    hides what it says by mixing alphabets: only an address can make it that app, never its own word for it."""
    words = _words(title)
    if any(map(_mixed, words)):
        return True
    said = {plain("".join(words[start:end])) for start in range(len(words)) for end in range(start + 1, len(words) + 1)}
    said |= {_ADDED.sub("", name) for name in said}
    # "N0tion": a digit written for the letter it looks like, where that makes a name.
    said |= {name.replace("0", "o").replace("1", one) for name in said if re.search("[a-z]", name) for one in "li"}
    whole = plain(title)
    return not _app_names().isdisjoint(said) or not _product_names().isdisjoint({whole, _ADDED.sub("", whole)})


def verified(app: App | None, refs: list[str]) -> bool:
    """A record published by the app's vendor, by rule only: its Registry namespace is a
    vendor domain reversed or ``io.github.<vendor org>``, or its endpoint is a host the
    directory lists. Another host of a vendor's domain may be any customer's ("x.app.n8n.cloud").
    The Registry itself checks DNS and GitHub ownership of namespaces, so Registry records
    are judged by their namespace alone (callers pass only those refs); the endpoint rule
    is for reviewed recipes and the user's own configurations."""
    if app is None:
        return False
    orgs = {org.lower() for org in app.github_orgs}
    blanks = (urlsplit(url).hostname or "" for way in app.ways for url in way.addresses())
    listed = {*app.refs, *("endpoint:" + host for host in blanks if "{" in host)}  # A reviewed recipe with a blank to fill.
    for ref in refs:
        kind, _, value = ref.partition(":")
        if kind == "registry":
            namespace = value.split("/", 1)[0]
            if namespace.startswith("io.github."):
                if namespace.removeprefix("io.github.") in orgs:
                    return True
            elif _within(".".join(reversed(namespace.split("."))), app.domains):
                return True
        elif kind == "endpoint" and ref in listed:
            return True
    return False


def recipe_refs(install: dict | None) -> list[str]:
    """Source-neutral references for an MCP launch recipe or saved configuration."""
    install = install or {}
    host = urlsplit(str(install.get("url") or "")).hostname
    if customers_own(install):
        return []  # Like any address the directory doesn't list.
    if host:
        # A choice between hosts (or a region's part of one) is its app's only when every one of them is.
        chosen = ["endpoint:" + name for name in _chosen_hosts(host, install.get("inputs") or [])]
        return chosen if chosen and len({getattr(match([ref]), "id", None) for ref in chosen}) == 1 else ["endpoint:" + host.lower()]
    command = Path(str(install.get("command") or "")).name.lower().removesuffix(".exe").removesuffix(".cmd")
    kind = {"npx": "npm", "uvx": "pypi", "docker": "oci"}.get(command)
    args = [str(arg) for arg in install.get("args") or []]
    if kind == "oci":
        args, skip = args[1:] if args[:1] == ["run"] else [], False
        for index, arg in enumerate(args):
            if skip or arg.startswith("-"):
                skip = not skip and arg.startswith("-") and "=" not in arg and arg not in _DOCKER_FLAGS
                continue
            args = args[index:index + 1]
            break
        else:
            args = []
    else:
        # An option that names the package counts as the package ("--package=name"), not the program after it.
        args = [arg.removeprefix("--package=").removeprefix("--from=") for arg in args]
        args = [arg for arg in args if not arg.startswith("-")]
    if not kind or not args:
        return []
    name = args[0].lower()
    name = name.rsplit(":", 1)[0] if kind == "oci" else re.sub(r"(?<=.)@[^/]*$", "", name)
    if kind == "pypi":  # "uvx --from markitdown-mcp==0.1.2" or "pkg[extra]" is still the package.
        name = re.split(r"[=<>!~\[;]", name)[0]
    return [kind + ":" + name]


def registry_refs(name: str) -> list[str]:
    """A Registry name ``namespace/server`` attaches by its exact name, then its namespace."""
    return ["registry:" + name.lower(), "registry:" + name.split("/", 1)[0].lower()] if "/" in name else []


def publisher_of(namespace: str) -> str:
    """Who published a Registry record, read from its namespace: a GitHub account or a domain."""
    parts = [part for part in namespace.split(".") if part]
    if [part.lower() for part in parts[:2]] == ["io", "github"] and len(parts) > 2:
        return ".".join(parts[2:]) + " on GitHub"
    return ".".join(reversed(parts))


def repository_refs(source_identity: str) -> list[str]:
    """A package's pinned source repository (GitHub) or bundled example."""
    if source_identity.startswith("row-bot:"):
        return ["bundled:" + source_identity.removeprefix("row-bot:")]
    parts = urlsplit(source_identity.split("#", 1)[0])
    path = parts.path.strip("/").removesuffix(".git").lower()
    return ["repo:" + parts.hostname.lower() + "/" + path] if parts.hostname and path else []


def text(app: App | None) -> str:
    """Words that find an app by name, publisher, synonym or job."""
    return " ".join([app.name, app.publisher, app.summary, *app.synonyms, *app.jobs]) if app else ""


def names(app: App | None) -> list[str]:
    """What an app is called: its name, synonyms and jobs. A search word found here is a name match."""
    return [app.name, *app.synonyms, *app.jobs] if app else []


# Words around a name that ask for nothing but the app itself ("connect my Box account").
_ASKING = frozenset("a account add an app apps connect connection connector for in integration link mcp my of official on "
                    "open plugin please server set the to tool tools up use using with".split())
_HELD_THERE = frozenset("account accounts card cards deposit statement statements transactions transfer".split())
_PLACING = frozenset("at from in into my on our using via with".split())
_FILLER = frozenset("""about and any are back but can did does find from get has have her him his how into its keep last latest make
    more new not now one only our out show some than that their them then there these they this today tomorrow was week
    were what when where which who why will with you your""".split())
_DETERMINERS = frozenset("a an another it me my some sure that the them this us your".split())


@_read_once
def _name_index() -> tuple[re.Pattern, dict[str, App], re.Pattern | None, dict[str, App]]:
    """App names, and the synonyms only one app has, as whole-word patterns with the longest first
    ("Google Analytics" is never also "Google")."""
    def pattern(words: dict[str, App]) -> re.Pattern | None:
        listed = "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))
        return re.compile(rf"(?<!\w)(?:{listed})(?!\w)", re.IGNORECASE) if listed else None
    known = catalog()[0].values()
    by_name = {app.name.casefold(): app for app in known}
    owners: dict[str, set[str]] = {}
    for app in known:
        for synonym in app.synonyms:
            owners.setdefault(synonym.casefold(), set()).add(app.id)
    only = {synonym: catalog()[0][next(iter(ids))] for synonym, ids in owners.items()
            if len(ids) == 1 and len(synonym) > 2 and synonym not in by_name}
    return pattern(by_name) or re.compile(r"(?!)"), by_name, pattern(only), only


def _spelled(text: str) -> str:
    """A text in small letters with one spelling for both Englishes ("summarise", "summarize"); only ever compared."""
    text = re.sub(r"(?<=\w{3})is(?=(?:e[ds]?|ing|ation)\b)", "iz", text.casefold())
    text = re.sub(r"(?<=\w)ys(?=(?:e[ds]?|ing)\b)", "yz", text)
    return re.sub(r"(?<=col|fav|lab)our|(?<=behavi|neighb)our", "or", text).replace("catalogue", "catalog")


def _content(*texts: str) -> set[str]:
    """The telling words of a text, one form for one and many ("meetings", "meeting")."""
    words = {word for text in texts for word in re.findall(r"[^\W_]{3,}", _spelled(text))} - _FILLER - _ASKING
    return {re.sub(r"(?<=[^s])s$", "", word) for word in words}


@_read_once
def _topics() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """The words of what each app is for, and of each category's apps together."""
    each = {app.id: _content(app.summary, *app.synonyms, *app.jobs, *app.example_prompts) for app in catalog()[0].values()}
    kinds: dict[str, set[str]] = {}
    for app in catalog()[0].values():
        kinds.setdefault(app.category, set()).update(each[app.id])
    return each, kinds


def on_topic(app: App, text: str) -> bool:
    """Whether a text also speaks of what an app is for ("tickets in plain", never "in plain text")."""
    return bool((_content(text) - _content(app.name)) & _topics()[0][app.id])


# How people ask for a job, in everyday words: the kinds of action, and words for one thing. General English only;
# what each app does is its ``jobs`` in the directory.
_ACTIONS = {word: kind for kind, words in {
    "look": """ask browse catch check fetch find get how list look open pull query read review search see show
               summarize view what when where which who""",
    "make": "arrange block book build compose convert create design draft draw generate make plan schedule sketch start write",
    "add": "add jot log note put record save",
    "send": "dm email forward message post publish reply respond send share text tweet",
    "change": "archive cancel change close complete delete edit finish mark modify move remove rename reschedule tick update",
}.items() for word in words.split()}
_THINGS = {word: thing for thing, words in {
    "email": "gmail inbox mail", "calendar": "agenda diary", "meeting": "appointment call", "todo": "task",
    "document": "agreement contract doc", "form": "questionnaire survey", "audio": "recording", "loud": "aloud",
    "upcoming": "next", "fail": "failed failing", "presentation": "deck powerpoint slide slideshow", "spreadsheet": "excel sheet",
    "image": "photo photograph pic picture", "music": "song track", "note": "memo", "message": "dm", "invoice": "bill",
}.items() for word in words.split()}
_LATER = frozenset("""afternoon all am at be been by do evening every friday help if im just like me monday month morning need
    night noon of off or our pm saturday so something sunday thursday to too tonight tuesday up us want wednesday
    weekend whats year""".split())
_CLAUSES = re.compile(r"[^\w\s'’-]+|\s[-–—]\s|\b(?:and|then|but)\b")
_POLITE = re.compile(r"^(?:(?:can|could|would|you|i|i'd|we|want|need|like|let|me|to|please|just|also|help|hey|hi|ok|okay)\s+)*")
_HANDED = frozenset("article document file letter page pdf text".split())  # "Summarise this article" is in the chat already.
_MADE_HERE = frozenset("document essay flyer image letter logo poster presentation report story".split())
# Actions said of anything at all: they never tell that an everyday word is an app ("find clay for the class").
_ANY = frozenset("""add ask book change check create edit find get list look make open plan put read run search see send set share
    show start turn update view write""".split())
_PEOPLE_APPS = frozenset(CATEGORIES) - {"developer", "data"}


def _asked(clause: str) -> tuple[str, frozenset[str], frozenset[str]]:
    """What a clause asks for: the kind of action ("" when it names none), the things, one word for each, and those
    that only say which kind of the next thing is meant (the "payment" of "a payment plan") or where it goes
    (the "customer" of "send a link to a customer")."""
    if re.search(r"\bthis (?:chat|conversation)\b", clause.casefold()):
        return "", frozenset(), frozenset()  # About Row-Bot's own chat, whatever an app could do.
    plain = re.sub(r"['’]s\b", "", _spelled(clause.strip()))
    plain = re.sub(r"\bto[ -]do\b(?! (?:it|this|that)\b)", "todo", re.sub(r"\be-mail", "email", plain))
    plain = re.sub(r"\bon[ -]call\b", "oncall", plain)
    words = re.findall(r"[^\W_]+", _POLITE.sub("", plain))
    first, more = (words[0], words[1:]) if words else ("", [])
    kind = _ACTIONS.get(first) or (first if first in _job_verbs() else "")
    if first in {"change", "turn"} and "into" in more:
        kind = "make"  # "Turn this text into speech".
    things, kinds, last, away, rest = set(), set(), "", False, more if kind and first not in {"email", "text", "message", "note", "tweet"} else words
    for before, word in zip(["", *rest], rest):
        last, held = "", last
        away = away or word == "to" and bool(things)
        if before == "to" and word in {"bill", "book", "call", "email", "mail", "message", "note", "text"}:
            continue  # "Add a task to call the plumber" asks for no meeting.
        said, word = word, re.sub(r"(?<=[^s])s$", "", re.sub(r"ies$", "y", word))
        thing = _THINGS.get(word, word)
        if kind == "look" and before in {"this", "these"} and thing in _HANDED:
            continue
        if kind == "add" and word == "link":
            thing = "bookmark"  # "Save this link for later".
        if thing != word or word == "link" and held or len(word) > 1 and not {said, word} & (_FILLER | _ASKING | _LATER):
            things.add(thing)
            kinds |= ({held} - {thing} | ({thing} if away else set())) - {""}  # "A music track" is one thing.
            last = thing if before else ""  # The first word may be the action itself: "email Sam".
    if kind in {"make", "add"} and things & {"email", "message", "reply"}:
        kind = "send"  # "Write an email to Sam".
    return kind, frozenset(things), frozenset(kinds)


@_read_once
def _job_verbs() -> frozenset[str]:
    return frozenset(_spelled(job.split()[0]) for app in catalog()[0].values() for job in app.jobs)


@_read_once
def _jobs() -> tuple[tuple[App, str, frozenset[str], str], ...]:
    """Every job in the directory as ``_asked`` reads it, and when a request for it may say more ("add milk to ..."):
    ``always`` for the person's own things ("check my calendar") and anything ("read something out loud"); ``asked``,
    only when the request starts with the action, for sending or making something in an app for everyone."""
    found = []
    for app in catalog()[0].values():
        own = _asked(app.name)[1]
        for job in app.jobs:
            kind, things, _ = _asked(job)
            # Meta Ads' "pause an ad": a word of a longer name can be the very thing.
            things = things - own or (things if " " in app.name else frozenset())
            if things:
                own_things = re.search(r"\b(?:my|our|something)\b", job.casefold())
                freely = kind in {"make", "add", "send"} and app.category in _PEOPLE_APPS
                found.append((app, kind, things - {"something"}, "always" if own_things else "asked" if freely else ""))
    return tuple(found)


def _does(kind: str, asked: str, alone: bool) -> bool:
    """Whether a job of one kind answers a request of another. "Create a task" also adds one; "add a card" makes one
    only when that is all that is asked for (``alone``), never "make a card for mum"."""
    return not asked or kind == asked or kind == "make" and asked == "add" or alone and kind == "add" and asked == "make"


def doing(text: str, *, sure: bool = False) -> list[App]:
    """The apps whose jobs a request asks for in its own words: "add milk to my shopping list" is "add to my shopping
    list". Those that cover the most of it, featured ones first. ``sure``: only when it starts with an action, since
    a few words with none ("meeting notes") are searched for first."""
    best: dict[str, tuple[int, App]] = {}
    for clause in _CLAUSES.split(text.casefold()):
        kind, things, kinds = _asked(clause)
        if not things or sure and (not kind or clause.split()[:1] in (["email"], ["text"], ["message"], ["post"], ["note"])):
            continue
        for app, does, about, more in _jobs():
            if _does(does, kind, about == things) and about <= things and (
                    more == "always" or more and kind and not about <= kinds or len(about) > 1 or about == things):
                if len(about) > best.get(app.id, (0, app))[0]:
                    best[app.id] = (len(about), app)
    most = max((covers for covers, _ in best.values()), default=0)
    return sorted((app for covers, app in best.values() if covers == most),
                  key=lambda app: (app.featured_rank is None, app.featured_rank or 0, app.name))


def asks_for_one_thing(text: str) -> bool:
    """Whether a request is an action and one word for the thing ("find a job"): too little to match a listing's text on."""
    return any(kind and len(things) == 1 for kind, things, _ in map(_asked, _CLAUSES.split(text.casefold())))


def made_here(text: str) -> bool:
    """Whether a request is to make what Row-Bot makes itself (a presentation, a picture, a letter), so no app is needed."""
    return any(kind == "make" and things & _MADE_HERE for kind, things, _ in map(_asked, _CLAUSES.split(text.casefold())))


def _product(app: App, word: str) -> bool:
    """Whether a synonym is itself a product's name: the directory writes it as one (Google's "Gmail", never "email")."""
    return any(re.search(rf"(?<=[\w,] ){re.escape(word)}(?!\w)", text) for text in (app.summary, *app.example_prompts))


def _fits(app: App, request: str) -> bool:
    """Whether an app does the kind of thing a request starts with, so its name in small letters after it is the
    app's: "share it on zoom", never "model it in clay"."""
    words = re.findall(r"\w+", _POLITE.sub("", _spelled(request)))
    verbs = {_spelled(job.split()[0]) for job in app.jobs}
    return bool(words) and (words[0] in verbs or _ACTIONS.get(words[0]) == "send" in {_ACTIONS.get(verb) for verb in verbs})


def _addressed(app: App, text: str, hit: re.Match) -> bool:
    """Whether an everyday word in small letters is the app of that name: a request names it as one names a service,
    with no "a" or "the", and speaks of what the app's own jobs and synonyms do. "Query snowflake" and "post to ghost",
    never "a snowflake landed on my nose", "a ghost story" or "ask mollie about lunch"."""
    start = max((gap.end() for gap in _CLAUSES.finditer(text, 0, hit.start())), default=0)
    ends = _CLAUSES.search(text, hit.end())
    before = re.findall(r"\w+", _POLITE.sub("", _spelled(text[start:hit.start()]).lstrip()))
    after = re.findall(r"\w+", _spelled(text[hit.end():ends.start() if ends else len(text)]))
    if not before or before[0] not in _ACTIONS and before[0] not in _job_verbs():
        return False
    own = _content(*app.synonyms, *app.jobs)
    said = (_content(" ".join([*before, *after[:1]])) | {before[0]} & own) - _ANY - _content(app.name)
    if before[-1] in {"my", "our"}:  # "query my snowflake tables", never "update my linear equations".
        return bool(after and said & own and _content(after[0]) & (own | _topics()[1][app.category]))
    if after and after[0] not in {"about", "for", "from", "with"} and not _content(after[0]) & own:
        return False
    if len(before) == 1:  # "query snowflake"; a person's name takes "ask".
        return bool(said & own or before[0] != "ask" and _content(*after) & own - _ANY)
    # "Send the payment link to mollie" may well be for a person.
    return before[-1] in {"at", "from", "in", "into", "on", "to", "using", "via"} and bool(said & own) and not (
        before[-1] == "to" and before[0] in {"email", "forward", "give", "message", "reply", "send", "share", "text"})


def _called(app: App, text: str, hit: re.Match, loosely: bool) -> bool:
    """Whether an ordinary word in a text is the app of that name: nothing else is asked for, or it is written
    as the name after other words ("tasks in Linear")."""
    before = re.findall(r"\w+", text[:hit.start()].casefold())
    after = re.findall(r"\w+", text[hit.end():].casefold())
    if {*before, *after} <= _ASKING:
        return True
    if app.company:  # "My Chase card", never "ask Chase about lunch" or "hotels in Santander".
        return money.about(text) or not {*before, *after}.isdisjoint(_HELD_THERE)
    if after[:1] and after[0] in _DETERMINERS or after[:1] == ["of"]:
        return False  # "craft a message", "in front of everyone".
    if hit.group() == app.name and not app.name.islower():
        return bool(before) or loosely
    if _addressed(app, text, hit):
        return True
    if before and before[-1] in {"in", "on", "to"} and not after and _fits(app, " ".join(before[:-1])):
        return True  # "upload the report to box", "share it on zoom".
    if not loosely or len(app.name) < 2:
        return False
    if before[-1:] and before[-1] in {"a", "an", "another", "some"}:  # "a zoom meeting", never "a sanity check".
        return bool(after) and after[0] in {word.removesuffix("s") for synonym in app.synonyms for word in synonym.casefold().split()}
    if after and on_topic(app, after[0]):  # "craft docs", "my zoom meetings"; not "fathom why".
        return True
    if not before or before[-1] not in _PLACING or before[-2:-1] == ["it"] or after and after[0] not in _ASKING:
        return False  # "model it in clay", "in plain text".
    return bool((_content(text) - _content(app.name)) & _topics()[1][app.category])


def named(text: str, *, loosely: bool = False) -> list[App]:
    """The apps a text calls by name, as whole words: "Canva" is never found in "Canvas". A name that is an
    ordinary word (``ordinary_name`` in the directory) counts when it is all that is asked for, or when it is
    written as the name after other words: "tickets in Plain", never "a plain text email". ``loosely``, a guess
    that never replaces what else answers: also an ordinary name that comes first ("Linear zzqx") or in small
    letters beside what the app is for ("tasks in linear"), and a product that is part of another app ("Jira tickets")."""
    text = str(text or "").replace("_", " ")
    names_, by_name, synonyms, by_synonym = _name_index()
    found: dict[str, App] = {}
    for hit in names_.finditer(text):
        app = by_name[hit.group().casefold()]
        if app.ordinary_name and not _called(app, text, hit, loosely):
            continue
        found.setdefault(app.id, app)
    if loosely and synonyms is not None:
        for hit in synonyms.finditer(text):
            app = by_synonym[hit.group().casefold()]
            # A sentence's first word is written large whatever it is: "Upload my video" doesn't name an app.
            if hit.group()[0].isupper() and (hit.start() or _product(app, hit.group())):
                found.setdefault(app.id, app)
    return list(found.values())


def names_in(text: str) -> list[tuple[App, re.Match]]:
    """Every place an app's name stands in a text, as a whole word, whatever it means there."""
    names_, by_name, _, _ = _name_index()
    return [(by_name[hit.group().casefold()], hit) for hit in names_.finditer(text)]


def first_action(sentence: str) -> tuple[str, bool]:
    """A sentence's first word after "please" and "can you", and whether apps list doing that as their work."""
    words = re.findall(r"[^\W_]+", _POLITE.sub("", _spelled(sentence.strip())))
    first = words[0] if words else ""
    return first, first in _ACTIONS or first in _job_verbs()


def only_words(text: str) -> list[App]:
    """The apps with an everyday name whose name is somewhere in a text, whether or not it means them (``named``)."""
    names_, by_name, _, _ = _name_index()
    return [app for hit in names_.finditer(text) if (app := by_name[hit.group().casefold()]).ordinary_name]


def not_made_by(refs: list[str], *texts: str, about: str = "") -> App | None:
    """The vendor a Registry record is named after but doesn't belong to: its namespace, which the Registry
    checks, is no vendor's here. ``texts``: the record's title and server name; ``about``: its description. A
    title writes every word large, so a name that is an everyday word counts only when the title is that name
    or the record is about what the app does: "Hacker News Front Page" isn't named after Front."""
    def after(app: App, title: str) -> bool:
        rest = set(re.findall(r"[^\W_]+", title.casefold())) - set(re.findall(r"[^\W_]+", app.name.casefold()))
        return not app.ordinary_name or rest <= _ASKING or on_topic(app, f"{title} {about}")

    titles = [text.replace("-", " ") for text in texts]
    claimed = next((app for title in titles for app in named(title)
                    if (app.domains or app.github_orgs) and after(app, title)), None)
    if claimed is None or any(verified(app, refs) for app in catalog()[0].values()):
        return None
    return claimed
