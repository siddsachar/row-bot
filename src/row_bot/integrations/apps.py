"""App identities: the services people recognise, matched from catalog and owner records.

Records attach to an app only through a reviewed reference in ``apps.json``:
a curated recipe id, a Registry namespace or exact server, an endpoint host, a
package name, a package repository or a first-party account or channel. Anything
else stays browsable as a community entry. Whether an attached record comes from
the vendor is decided by rule (``verified``), never by its name.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import date
from functools import cache, lru_cache
import hashlib
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit

from row_bot.integrations import inputs, pack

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
LIFECYCLES = ("active", "beta", "early_access", "deprecated", "archived")
_ENDED = ("deprecated", "archived")
# Hosting domains whose subdomains belong to anyone; never a vendor domain for the badge.
SHARED_HOSTING = ("netlify.app", "vercel.app", "github.io", "herokuapp.com", "pages.dev", "workers.dev", "web.app",
                  "firebaseapp.com", "appspot.com", "run.app", "azurewebsites.net", "cloudfront.net", "amazonaws.com",
                  "onrender.com", "fly.dev", "railway.app", "ngrok.app", "ngrok.io", "replit.app", "supabase.co")


@dataclass(frozen=True)
class Scope:
    """One permission a vendor's sign-in offers, in plain words. ``reads``: it only looks things up. ``spends``:
    it uses the account's credits. Neither: it changes something there."""
    name: str
    label: str
    reads: bool = False
    spends: bool = False
    tools: tuple[str, ...] = ()  # The tools it lets work (or how their names start), when its own name isn't in theirs.


@dataclass(frozen=True)
class Region:
    label: str
    endpoint: str


@dataclass(frozen=True)
class Way:
    """One of the vendor's own ways to connect, as its documentation describes it."""
    kind: str
    auth: str = ""
    endpoint: str = ""  # A hosted way's address: the default region's.
    regions: tuple[Region, ...] = ()  # Every region, the default first, when the vendor has more than one.
    also: tuple[str, ...] = ()  # Other addresses of the default region, such as the one its Registry record gives.
    read_endpoint: str = ""  # The vendor's own address that can only look things up.
    package: str = ""  # A local way's reference: ``npm:@vendor/server``.
    recipe: str = ""  # The reviewed setup recipe (``recommended_servers.json``) that connects it.
    client: str = ""
    scopes: tuple[Scope, ...] = ()
    tools: tuple[str, ...] = ()  # What its tools are about, in the vendor's own words.
    lead: bool = False  # The way an app's card opens.
    makes: bool = False  # Its main job is making things (speech, pictures), so looking things up alone can't do it.
    audience: str = "person"
    lifecycle: str = "active"
    since: str = ""  # When this lifecycle began.
    successor: str = ""  # A reference to the way of the same app that replaces it.
    note: str = ""
    reviewed: str = ""

    def addresses(self) -> tuple[str, ...]:
        """Every address this way answers at."""
        return tuple(dict.fromkeys(url for url in (self.endpoint, *(r.endpoint for r in self.regions), *self.also, self.read_endpoint) if url))

    def refs(self) -> tuple[str, ...]:
        """The references that attach a record to this way's app."""
        hosts = dict.fromkeys("endpoint:" + (urlsplit(url).hostname or "") for url in self.addresses())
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
    ways: tuple[Way, ...] = ()  # The vendor's own ways, reviewed; the one a card opens is ``lead``.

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


def _way(row: dict) -> Way:
    return Way(**{**row, "also": tuple(row.get("also", ())),
                  "scopes": tuple(Scope(**{**scope, "tools": tuple(scope.get("tools", ()))}) for scope in row.get("scopes", ())),
                  "regions": tuple(Region(**region) for region in row.get("regions", ())), "tools": tuple(row.get("tools", ()))})


def _valid_ways(app: App) -> bool:
    """Whether an app's ways hold together: typed values, one lead that still works, and a next step for one that ended."""
    known = {ref for way in app.ways for ref in way.refs()}
    for way in app.ways:
        names = [scope.name for scope in way.scopes]
        if (way.kind not in WAY_KINDS or way.auth not in AUTH or way.client not in CLIENTS or way.audience not in AUDIENCES
                or way.lifecycle not in LIFECYCLES or any(type(getattr(way, f.name)) is not str for f in fields(way) if f.type == "str")
                or not all(map(_address, way.addresses())) or bool(way.endpoint) != (way.kind == "hosted")
                or (way.regions and way.regions[0].endpoint != way.endpoint) or not all(region.label for region in way.regions)
                or len(set(names)) != len(names) or not all(scope.name and 0 < len(scope.label) <= 128 for scope in way.scopes)
                or any(scope.reads and scope.spends for scope in way.scopes) or type(way.lead) is not bool or type(way.makes) is not bool
                or any(not re.fullmatch(r"[A-Za-z0-9_-]{3,128}", tool) for scope in way.scopes for tool in scope.tools)
                or (way.lead and (way.lifecycle not in ("active", "beta") or way.audience != "person"))
                or (way.lifecycle in _ENDED and not (way.successor or way.note))
                or (way.successor and way.successor not in known - set(way.refs()))
                or not _date(way.reviewed) or (way.since and not _date(way.since)) or len(way.note) > 256):
            return False
    return sum(way.lead for way in app.ways) <= 1


def _app(row: dict) -> App:
    vendor, facts = row.pop("vendor", {}) or {}, row.pop("facts", {}) or {}
    tuples = {key: tuple(row.get(key, ())) for key in ("refs", "variants", "synonyms", "jobs", "example_prompts")}
    ways = tuple(_way(way) for way in row.get("ways", ()))
    # A way's own recipe, hosts (each region's too) and package attach to its app without being listed twice.
    tuples["refs"] = tuple(dict.fromkeys([*tuples["refs"], *(ref for way in ways for ref in way.refs())]))
    tuples["ways"] = ways
    return App(**{**row, **tuples, "domains": tuple(vendor.get("domains", ())), "github_orgs": tuple(vendor.get("github_orgs", ())),
                  "sources": tuple(facts.get("sources", ())),
                  "local_check": tuple(sorted((row.get("local_check") or {}).items()))})


@cache
def catalog() -> tuple[dict[str, App], dict[str, str]]:
    """Every app by id, and the reviewed reference index (reference -> app id)."""
    raw = json.loads(_PATH.read_text(encoding="utf-8")) if _PATH.exists() else {"schema_version": 2, "apps": []}
    if raw.get("schema_version") != 2:
        raise ValueError("invalid_app_catalog")
    apps, index, ranks = {}, {}, set()
    for row in raw["apps"]:
        app = _app(dict(row))
        links = [link for link in (app.docs_url, app.key_url, *app.sources) if link]
        if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", app.id) or app.id in apps or app.category not in CATEGORIES
                or set(app.variants) - set(VARIANTS) or not all(_REF.fullmatch(ref) for ref in app.refs)
                or app.auth not in AUTH or not all(_DOMAIN.fullmatch(d) for d in app.domains)
                or any(_within(domain, SHARED_HOSTING) for domain in app.domains)
                or not all(re.fullmatch(r"[A-Za-z0-9-]{1,39}", org) for org in app.github_orgs)
                or not all(link.startswith("https://") and len(link) <= 512 for link in links)
                or (app.icon and not re.fullmatch(r"si:[a-z0-9]{1,64}", app.icon))
                or (app.featured_rank is not None and (app.featured_rank < 1 or app.featured_rank in ranks))
                or not _local_check(dict(app.local_check)) or len(app.note) > 256 or not _valid_ways(app)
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


@cache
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


def _place(url: str) -> tuple[str, str, str]:
    parts = urlsplit(url)
    return parts.scheme, parts.netloc.lower(), parts.path.rstrip("/")


def _saved_places(cfg: Mapping[str, Any]) -> set[tuple[str, str, str]]:
    """Every address a connection can reach: the one it saved, or each one its region choice offers."""
    url, given = str(cfg.get("url") or ""), cfg.get("input_values") or {}
    if "{" not in url:
        return {_place(url)}
    regions = [item for item in cfg.get("inputs") or [] if isinstance(item, Mapping)
               and item.get("target") == "url_variable" and item.get("choices")]
    chosen = [given] if not regions or given.get(regions[0]["key"]) else [
        {**given, regions[0]["key"]: choice} for choice in regions[0]["choices"]]
    try:
        return {_place(str(inputs.resolve({**cfg, "input_values": values}, {}, partial=True)["url"])) for values in chosen}
    except inputs.InputError:
        return {_place(url)}  # Still a template: known only by that exact template.


def way_of(cfg: Mapping[str, Any] | None) -> tuple[App, Way] | None:
    """The reviewed way a saved connection or a recipe uses: by its exact address (any region), else its package.
    An address only on the same host is the app's (``match``), but not one of its reviewed ways, and a recipe's id
    alone never counts for a connection whose address was changed."""
    cfg = cfg or {}
    source = cfg.get("source")
    recipe = str(source.get("id") or "").lower() if isinstance(source, Mapping) and source.get("marketplace") == "curated" else ""
    places, packages = _saved_places(cfg) if cfg.get("url") else set(), [] if cfg.get("url") else recipe_refs(dict(cfg))
    runs = bool(cfg.get("url") or cfg.get("command"))
    found = [(app, way) for app in catalog()[0].values() for way in app.ways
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
        found = way_of({"url": "https://" + rest.partition(":")[2].partition("#")[0]})
        return found[1] if found else None
    package = kind + ":" + re.sub(r"(?<=.)@[^/@]*$", "", rest)
    return next((way for app in catalog()[0].values() for way in app.ways if way.package and way.package == package), None)


def _within(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def verified(app: App | None, refs: list[str]) -> bool:
    """A record published by the app's vendor, by rule only: its Registry namespace is a
    vendor domain reversed or ``io.github.<vendor org>``, or its endpoint is a vendor host
    (under a vendor domain, or an endpoint the vendor's documentation names exactly).
    The Registry itself checks DNS and GitHub ownership of namespaces, so Registry records
    are judged by their namespace alone (callers pass only those refs); the endpoint rule
    is for reviewed recipes and the user's own configurations."""
    if app is None:
        return False
    orgs = {org.lower() for org in app.github_orgs}
    for ref in refs:
        kind, _, value = ref.partition(":")
        if kind == "registry":
            namespace = value.split("/", 1)[0]
            if namespace.startswith("io.github."):
                if namespace.removeprefix("io.github.") in orgs:
                    return True
            elif _within(".".join(reversed(namespace.split("."))), app.domains):
                return True
        elif kind == "endpoint" and (ref in app.refs or _within(value, app.domains)):
            return True
    return False


def recipe_refs(install: dict | None) -> list[str]:
    """Source-neutral references for an MCP launch recipe or saved configuration."""
    install = install or {}
    host = urlsplit(str(install.get("url") or "")).hostname
    if host:
        return ["endpoint:" + host.lower()]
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
