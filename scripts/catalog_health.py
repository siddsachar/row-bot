"""Compare the app directory with what vendors publish today, and write a drift report.

    python scripts/catalog_health.py --output <folder>      report.md, findings.json and catalog-drift.patch
    python scripts/catalog_health.py --check                the committed baseline is well formed (no network)

The weekly "Catalog health" workflow runs it. For every hosted way in the directory it sends one
unauthenticated ``initialize`` and reads the sign-in metadata the server publishes; for every package and
repository it asks npm, PyPI and GitHub whether it is deprecated, yanked, archived or gone; and it reads the
MCP Registry's changes since the last accepted run. It never signs in, calls a tool or installs anything.
GITHUB_TOKEN is used for GitHub's own API alone (the workflow's token, which can only read).

``scripts/catalog_health_baseline.json`` holds what the last accepted run saw, so a change is reported once
and then settled by merging the patch, which changes that file alone. A person checks the report first
(docs/INTEGRATION_SOURCES.md, "Catalog review"). Nothing here edits the directory.

The run fails only for what needs a person soon: an Official way that is gone, moved, archived or no longer
lets Row-Bot sign in, one that could not be checked two weeks running, or a review past its age gate.

Everything read is untrusted: it is shown as short code spans, never as prose, links or mentions.
"""
from __future__ import annotations

import argparse
import asyncio
import difflib
import html
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote, urljoin, urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
BASELINE_NAME = "catalog_health_baseline.json"
BASELINE = Path(__file__).with_name(BASELINE_NAME)
SCHEMA = 1
AT_ONCE = 8
WAY_SECONDS = 40
#: How long to wait before the second look at an address whose first answer may have been a passing fault.
AGAIN_SECONDS = 30
#: More than this share of the hosted ways unread means the run saw too little to trust.
BLIND = 0.5
#: Worst first. ACT alone fails the run.
ACT, CHANGE, LOOK, UNREAD, BY_HAND = "act", "change", "look", "unread", "by_hand"
#: A way that could not be checked counts once this many weekly runs in a row missed it.
MISSES = 2
#: Read as a whole, not per app; counted like any other miss.
SERVICES = ("GitHub", "The MCP Registry")
SHOWN = 100  # Rows a section of the report lists.
MAX_BASELINE = 2 * 1024 * 1024
_ENDED = {"deprecated", "archived"}


@dataclass(frozen=True)
class Finding:
    level: str
    app: str
    what: str
    link: str = ""  # Only ever an address from the directory, or one built here.


def code(value: object, limit: int = 120) -> str:
    """Someone else's words as an inert code span: one line, no backticks, table bars, tags or markup."""
    text = re.sub(r"[^\x20-\x7e\u00a0-\u024f]", " ", str(value))
    text = re.sub(r"\s+", " ", text.translate(str.maketrans("`|<>", "'/()"))).strip()
    return f"`{text[:limit].rstrip() + ('…' if len(text) > limit else '') or '(empty)'}`"


def plain(value: object) -> str:
    """The directory's own words, kept inside one table cell."""
    return html.escape(re.sub(r"\s+", " ", str(value)).replace("|", "/").replace("[", "(").replace("]", ")").strip()[:200], quote=False)


# ---- What there is to check ------------------------------------------------------------------------------------


def ways(apps: Iterable, recipes: Iterable) -> list[tuple]:
    """Every live way to check, as (app, way): the directory's own, then each reviewed recipe no way describes."""
    from row_bot.integrations import apps as directory
    known = list(apps)
    found = [(app, way) for app in known for way in app.ways]
    said = {way.recipe for _app, way in found if way.recipe}
    for entry in recipes:
        app = directory.match(["curated:" + entry.id.lower(), *directory.recipe_refs(entry.install)])
        if app is None or entry.id in said:
            continue
        address, metadata = str((entry.install or {}).get("url") or ""), entry.metadata or {}
        package = next((ref for ref in directory.recipe_refs(entry.install) if ref.startswith(("npm:", "pypi:"))), "")
        if address or package:
            mode = metadata.get("auth_mode") or app.auth
            found.append((app, directory.Way(kind="hosted" if address else "local", endpoint=address, package=package,
                                             recipe=entry.id, auth=mode if mode in {"oauth", "api_key", "none"} else "")))
    return [(app, way) for app, way in found if way.lifecycle not in _ENDED]


def official(app, way) -> bool:
    """Whether the way is the vendor's own: one the directory describes, or an address of the vendor's."""
    from row_bot.integrations import apps as directory
    host = (urlsplit(way.endpoint).hostname or "").lower()
    return way in app.ways or bool(host) and directory.verified(app, ["endpoint:" + host])


def only_listed(app, way) -> bool:
    """Whether the directory describes a way it offers nobody, such as a vendor that accepts only the apps on its own
    list: neither a recipe nor the way the app opens with."""
    return way in app.ways and not way.recipe and not way.lead


def broken_level(app, way, key: str) -> str:
    """How much it matters that this address or package stopped working: soon, when it is one people are sent to and
    the vendor's own. An address Row-Bot only recognises (``also``) leaves the way itself working."""
    return ACT if official(app, way) and key not in way.also and not only_listed(app, way) else CHANGE


def hosted(found: Iterable[tuple]) -> dict[str, tuple]:
    """Every address the hosted ways answer at -> (app, way); one with a part the person fills in has none to check."""
    return {url: (app, way) for app, way in found if way.kind == "hosted" for url in way.addresses() if "{" not in url}


def by_hand(found: Iterable[tuple]) -> list[Finding]:
    """The addresses with a part the person fills in: nobody's own can be guessed, so a person checks them."""
    return [Finding(BY_HAND, app.name, code(url), app.docs_url)
            for app, way in found if way.kind == "hosted" for url in way.addresses() if "{" in url]


def packages(found: Iterable[tuple]) -> dict[str, tuple]:
    """Every npm and PyPI package a way runs -> (app, way)."""
    return {way.package: (app, way) for app, way in found if way.package.startswith(("npm:", "pypi:"))}


# ---- Reading ---------------------------------------------------------------------------------------------------


async def look_at(url: str) -> dict:
    """How a hosted server answers someone who is not signed in, and what it publishes about signing in: asked and
    judged as Row-Bot's own sign-in does it, so ``stops`` says why that one could not start."""
    from mcp.client.auth import utils
    from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
    from row_bot.integrations import apps as directory
    from row_bot.mcp_client import auth
    auth.public_endpoint(url)
    async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False, transport=auth.PublicTransport()) as client:
        # Only the status and WWW-Authenticate matter; the body, possibly an endless stream, is never read.
        async with client.stream("POST", url, json=auth.INITIALIZE, headers=auth.OPENING) as response:
            seen: dict = {"status": response.status_code, "issuer": "", "cimd": False, "dcr": False, "scopes": []}
            resource = utils.extract_resource_metadata_from_www_auth(response)
            if 300 <= response.status_code < 400:
                seen["moved_to"] = urljoin(url, response.headers.get("location", ""))[:500]
        openly = seen["status"] == 200 and directory.signs_in_at(url)
        if seen["status"] not in {401, 403} and not openly:
            return seen
        protected = None
        if openly:
            resource = None
        for candidate in utils.build_protected_resource_metadata_discovery_urls(resource, url):
            if content := await auth._metadata(client, candidate):
                try:
                    protected = ProtectedResourceMetadata.model_validate_json(content)
                    break
                except ValueError:
                    continue
        if protected is not None and not auth.names_resource(protected, url):
            return {**seen, "stops": f"its sign-in metadata is about {code(protected.resource)}"}
        if protected is None and seen["status"] != 401:  # Only a server that asks may sign in the older way, below.
            return {**seen, "stops": "it publishes no sign-in metadata"} if openly else seen
        named = str(protected.authorization_servers[0]) if protected else None
        seen["issuer"], scopes = (named or "")[:500], (protected.scopes_supported if protected else None) or []
        for candidate in utils.build_oauth_authorization_server_metadata_discovery_urls(named, url):
            if content := await auth._metadata(client, candidate):
                try:
                    metadata = OAuthMetadata.model_validate_json(content)
                except ValueError:
                    continue
                seen.update(issuer=str(metadata.issuer)[:500], cimd=metadata.client_id_metadata_document_supported is True,
                            dcr=bool(metadata.registration_endpoint), metadata=True)
                scopes = scopes or metadata.scopes_supported or []
                if not utils.issuers_match(str(metadata.issuer), named or auth.origin(url)):
                    seen["stops"] = f"its sign-in service calls itself {code(metadata.issuer)}, not {code(named or auth.origin(url))}"
                break
        seen["scopes"] = sorted({str(scope)[:200] for scope in scopes})[:500]
        return seen


def doubtful(seen: Mapping) -> bool:
    """Whether an answer may be a passing fault: no answer, a closed address, or a sign-in with nothing published.
    A server that refuses strangers says the same twice, so it isn't asked again."""
    if missed(seen):
        return seen.get("status") != 403
    return seen["status"] in {404, 405, 410} or bool(seen.get("stops")) or seen["status"] == 401 and not seen.get("metadata")


async def look_at_all(urls: Iterable[str], look: Callable[[str], Awaitable[dict]] = look_at,
                      wait: Callable[[float], Awaitable[None]] = asyncio.sleep) -> dict[str, dict]:
    """Every address, a few at a time, and the doubtful ones once more; ``{"error": ...}`` for one that could not be read."""
    gate = asyncio.Semaphore(AT_ONCE)

    async def one(url: str) -> dict:
        async with gate:
            try:
                return await asyncio.wait_for(look(url), WAY_SECONDS)
            except Exception as exc:  # One vendor's trouble never ends the run.
                return {"error": type(exc).__name__}
    async def every(some: list[str]) -> dict[str, dict]:
        return dict(zip(some, await asyncio.gather(*map(one, some)), strict=True))
    seen = await every(list(urls))
    if again := [url for url, answer in seen.items() if doubtful(answer)]:
        await wait(AGAIN_SECONDS)
        for url, answer in (await every(again)).items():
            if not missed(answer) or seen[url].get("status") != 401:  # A sign-in seen once stays seen.
                seen[url] = answer
    return seen


def read_package(ref: str, get: Callable[[str], bytes]) -> dict:
    """What a package's registry says about its newest version."""
    kind, _, name = ref.partition(":")
    url = (f"https://registry.npmjs.org/{quote(name, safe='@')}/latest" if kind == "npm"
           else f"https://pypi.org/pypi/{quote(name, safe='')}/json")
    try:
        data = json.loads(get(url))
    except httpx.HTTPStatusError as exc:
        return {"gone": True} if exc.response.status_code in {404, 410} else {"error": f"HTTP {exc.response.status_code}"}
    except Exception as exc:
        return {"error": type(exc).__name__}
    if kind == "npm":
        source = data.get("repository") or {}
        return {"version": str(data.get("version", ""))[:100], "deprecated": str(data.get("deprecated") or "")[:500],
                "repository": str((source.get("url") if isinstance(source, dict) else source) or "")[:500]}
    info = data.get("info") or {}
    links = [str(link) for link in (info.get("project_urls") or {}).values()]
    return {"version": str(info.get("version", ""))[:100],
            "deprecated": str(info.get("yanked_reason") or "yanked")[:500] if info.get("yanked") else "",
            "repository": next((link[:500] for link in links if re.match(r"https?://(www\.)?github\.com/", link)), "")}


def repository_of(package: Mapping) -> str:
    """A package's GitHub repository, normalised (``github.com/owner/repo``), or ""."""
    from row_bot.integrations import facts
    url = re.sub(r"^git\+", "", str(package.get("repository", ""))).replace("git://", "https://")
    url = re.sub(r"^(ssh://)?git@github\.com[:/]", "https://github.com/", url)
    found = facts.repository(url)
    return found if re.fullmatch(r"github\.com/[a-z0-9-]{1,39}/[a-z0-9._-]{1,100}", found) else ""


# ---- Comparing -------------------------------------------------------------------------------------------------


def cannot_start(url: str, app, way, seen: Mapping) -> str:
    """Why Row-Bot's own sign-in can't start at a way that signs in, or "". What the person would meet: a Connect
    that ends in an error, so it is told every week until the directory or Row-Bot changes, whatever was accepted."""
    if way.auth != "oauth" or seen["status"] not in {200, 401} or only_listed(app, way):
        return ""
    if seen["status"] == 200 and way not in app.ways:  # See ``apps.signs_in_at``.
        return "it answers without asking for one, and the directory has no reviewed way that signs in at this address"
    return seen.get("stops", "") or ("" if seen["issuer"] else "it publishes no sign-in metadata")


def compare_way(url: str, app, way, seen: Mapping, before: Mapping | None) -> list[Finding]:
    """One hosted address against its reviewed way, then against the last accepted run."""
    from row_bot.integrations import apps as directory
    at, broken = f"{code(url)} ", broken_level(app, way, url)
    link = app.docs_url

    def say(level: str, what: str) -> Finding:
        return Finding(level, app.name, at + what, link)
    if missed(seen):
        return []  # compare_misses tells it.
    status, found = seen["status"], []
    if 300 <= status < 400:
        target = str(seen.get("moved_to", ""))
        try:
            same = status in {307, 308} and urlsplit(target)[:2] == urlsplit(url)[:2] and target != url
        except ValueError:
            same = False
        # The MCP client follows only a redirect that keeps the message and the origin (next_request_within_origin).
        return [say(CHANGE if same else broken, f"now redirects to {code(target)}")]
    if status in {404, 405, 410}:
        return [say(broken, f"answered {status}: the address has moved or closed"
                    + (" (Row-Bot only recognises it; the app connects at another)" if url in way.also else ""))]
    settled = before if before and "error" not in before else {}  # Accepted once, so not told again every week.
    if status == 401 and way.auth == "none":
        found.append(say(CHANGE, "now asks for a sign-in; the directory says it needs none"))
    elif way.auth == "api_key" and status not in {400, 401, 403} and settled.get("status") != status:
        found.append(say(LOOK, f"answered {status} without a key"))
    if status == 200 and way.auth == "oauth" and url in way.also:  # Nobody is offered a Connect here, so none can fail.
        return found if settled.get("status") == status else [*found, say(
            LOOK, "answered 200 without a sign-in (Row-Bot only recognises it; the app connects at another)")]
    stops = cannot_start(url, app, way, seen)
    if directory.cannot_sign_in(url):  # Settled: Row-Bot offers no sign-in there. News only when it could.
        if not stops and seen.get("metadata"):
            found.append(say(LOOK, "could be signed in to now; Row-Bot still says it can't (apps.cannot_sign_in)"))
        return found
    if stops:
        return [*found, say(broken, f"can't be signed in to with Row-Bot: {stops}")]
    if way.auth == "oauth" and status in {200, 401, 403}:
        if not seen.get("metadata"):
            found.append(say(UNREAD, "has a sign-in server whose metadata could not be read"))
        else:
            if way.client == "cimd" and not seen["cimd"]:
                found.append(say(broken, "no longer accepts Row-Bot's published client metadata (CIMD)"
                                 + (", but still allows registration" if seen["dcr"] else "")))
            elif way.client == "dcr" and not seen["dcr"]:
                found.append(say(broken, "no longer lets a client register itself" + (", but accepts CIMD" if seen["cimd"] else "")))
            wanted = [scope for scope in way.scopes if url != way.read_endpoint or scope.reads]
            missing = [scope.name for scope in wanted if scope.name not in seen["scopes"]]
            if seen["scopes"] and missing:
                found.append(say(CHANGE, "no longer offers " + ", ".join(code(name) for name in missing[:20])))
    if settled:
        if before.get("issuer") and seen["issuer"] and before["issuer"] != seen["issuer"]:
            found.append(say(broken, f"signs in at {code(seen['issuer'])}, not {code(before['issuer'])}"))
        for key, name in (("cimd", "CIMD"), ("dcr", "client registration")):
            if seen[key] and not before.get(key):
                found.append(say(LOOK, f"now supports {name}"))
        known = {*before.get("scopes", ()), *(scope.name for scope in way.scopes)}
        if new := [name for name in seen["scopes"] if name not in known]:
            found.append(say(LOOK, "has new permissions: " + ", ".join(code(name) for name in new[:20])
                             + (f" and {len(new) - 20} more" if len(new) > 20 else "")))
    return found


def compare_package(ref: str, app, way, seen: Mapping, before: Mapping | None, repositories: Mapping[str, dict]) -> list[Finding]:
    kind, _, name = ref.partition(":")
    broken = broken_level(app, way, ref)
    link = f"https://www.npmjs.com/package/{quote(name, safe='@/')}" if kind == "npm" else f"https://pypi.org/project/{quote(name, safe='')}/"
    at = f"{code(ref)} "
    if missed(seen):
        return []
    if seen.get("gone"):
        return [Finding(broken, app.name, at + "is no longer published", link)]
    found = []
    if seen["deprecated"]:
        found.append(Finding(broken, app.name, at + f"is deprecated: {code(seen['deprecated'], 200)}", link))
    repository = repository_of(seen)
    state = repositories.get(repository, {})
    if state.get("archived"):
        found.append(Finding(broken, app.name, at + f"comes from {code(repository)}, which is archived", "https://" + repository))
    elif state.get("gone"):
        found.append(Finding(LOOK, app.name, at + f"names a repository that is gone: {code(repository)}", link))
    if before and before.get("version") and seen["version"] != before["version"]:
        found.append(Finding(LOOK, app.name, at + f"is now {code(seen['version'], 40)} (was {code(before['version'], 40)})", link))
    return found


def names_already(known: Iterable, install: Mapping) -> bool:
    """Whether the directory already has what a record connects to: this exact address or this package, under another
    name. For an app without reviewed ways, which only names hosts, its host."""
    from row_bot.integrations import apps as directory
    url = str(install.get("url") or "").rstrip("/")
    refs = set(directory.recipe_refs(dict(install)))
    for app in known:
        if url and any(url == address.rstrip("/") for way in app.ways for address in way.addresses()):
            return True
        if refs & ({way.package for way in app.ways} if app.ways else set(app.refs)):
            return True
    return False


def compare_registry(apps_by_id: Mapping[str, object], entries: Iterable, deleted: Iterable[str]) -> list[Finding]:
    """Registry changes that touch a known app: ended records, and vendor servers the directory doesn't know."""
    from row_bot.integrations import apps as directory
    found = []
    for entry in entries:
        name, status = entry.metadata["canonical_name"], str(entry.metadata.get("status", ""))
        refs = directory.registry_refs(name)
        link = "https://registry.modelcontextprotocol.io/v0.1/servers?search=" + quote(name, safe="")
        app = directory.match(refs)
        if app is not None:
            if status and status != "active":
                found.append(Finding(CHANGE, app.name, f"Registry record {code(name)} is {code(status, 40)}", link))
            continue
        if names_already(apps_by_id.values(), entry.install or {}):
            continue
        vendor = next((known for known in apps_by_id.values() if directory.verified(known, refs)), None)
        if vendor is not None and status == "active":
            found.append(Finding(LOOK, vendor.name, f"has a Registry record the directory doesn't name: {code(name)}", link))
    for name in deleted:
        app = directory.match(directory.registry_refs(name))
        if app is not None:
            found.append(Finding(CHANGE, app.name, f"Registry record {code(name)} was deleted"))
    return found


# ---- Misses ----------------------------------------------------------------------------------------------------


def missed(seen: Mapping) -> bool:
    """Whether a look learned nothing: it timed out, was refused as a stranger, rate-limited, or met a server error."""
    status = seen.get("status", 0)
    return "error" in seen or status == 429 or status >= 500 or status == 403 and not seen.get("issuer")


def turned_away(seen: Mapping) -> bool:
    """A miss from a server that is there: it answered, only not to this runner."""
    return seen.get("status") in {403, 429} or seen.get("error") in {"HTTP 403", "HTTP 429"}


def count_misses(before: Mapping, seen: Mapping[str, Mapping], today: date) -> dict[str, dict]:
    """How many weekly runs in a row each address or package was missed. A second run in the same week isn't another."""
    after = {}
    for key, value in seen.items():
        if not missed(value):
            continue
        old = before.get(key, {})
        again = bool(old) and today - date.fromisoformat(old["last"]) < timedelta(days=6)
        after[key] = dict(old) if again else {"weeks": old.get("weeks", 0) + 1, "last": today.isoformat()}
    return after


def compare_misses(misses: Mapping[str, dict], seen: Mapping[str, Mapping], live: Mapping[str, tuple],
                   accepted: Iterable[str]) -> list[Finding]:
    """What could not be checked. It counts from ``MISSES`` weekly runs in a row, unless someone already accepted that."""
    found, accepted = [], set(accepted)
    for key, miss in misses.items():
        look = seen[key]
        if key in SERVICES:  # Without these the check itself is blind, whatever the vendors do.
            late = miss["weeks"] >= MISSES
            found.append(Finding(ACT if late else UNREAD, "This check", f"{key} could not be read"
                                 + (f" {miss['weeks']} weeks running" if late else "") + f" ({code(look['error'], 60)})"))
            continue
        app, way = live[key]
        why = code(look["error"], 40) if "error" in look else f"it answered {look['status']}"
        if miss["weeks"] < MISSES or key in accepted:
            found.append(Finding(UNREAD, app.name, f"{code(key)} ({why})", app.docs_url))
            continue
        level = LOOK if turned_away(look) else broken_level(app, way, key)
        found.append(Finding(level, app.name, f"{code(key)} could not be checked {miss['weeks']} weeks running ({why}): "
                                              "try it by hand", app.docs_url))
    return found


def read_misses(path: Path) -> dict[str, dict]:
    """The misses the run before this one kept; anything malformed counts as none."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        for miss in value.values():
            date.fromisoformat(miss["last"])
            if type(miss["weeks"]) is not int or not 0 < miss["weeks"] < 10_000:
                raise ValueError("weeks")
        return {str(key): {"weeks": miss["weeks"], "last": miss["last"]} for key, miss in value.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


# ---- What is kept and said ---------------------------------------------------------------------------------------


def next_baseline(before: Mapping, seen: Mapping, watermark: str, misses: Mapping[str, dict]) -> dict:
    """What this run saw; anything it could not read keeps what the last accepted run saw."""
    def kept(group: str) -> dict:
        old = before.get(group, {})
        return {key: (old[key] if missed(value) else value)
                for key, value in sorted(seen[group].items()) if not missed(value) or key in old}
    return {"schema_version": SCHEMA, "registry_watermark": watermark or before.get("registry_watermark", ""),
            "ways": kept("ways"), "packages": kept("packages"),
            "unchecked": sorted(key for key, miss in misses.items() if miss["weeks"] >= MISSES and key not in SERVICES)}


def baseline_problem(value: object) -> str:
    """What is wrong with a baseline's shape, or "". A patch made from what strangers publish is checked by this."""
    texts = {"issuer", "moved_to", "stops", "version", "deprecated", "repository"}
    if not isinstance(value, dict) or set(value) != {"schema_version", "registry_watermark", "ways", "packages", "unchecked"}:
        return "it does not have a baseline's fields"
    if value["schema_version"] != SCHEMA or not re.fullmatch(r"(\d{4}-\d\d-\d\dT[\d:.]{8,24}Z)?", str(value["registry_watermark"])):
        return "its schema or Registry time is not valid"
    if not isinstance(value["unchecked"], list) or not all(isinstance(item, str) and len(item) <= 512 for item in value["unchecked"]):
        return "its list of unchecked addresses is not valid"
    for group, prefix in (("ways", ("https://",)), ("packages", ("npm:", "pypi:"))):
        if not isinstance(value[group], dict):
            return f"its {group} are not valid"
        for key, seen in value[group].items():
            if not key.startswith(prefix) or len(key) > 512 or not isinstance(seen, dict):
                return f"one of its {group} is not valid"
            for name, item in seen.items():
                if not (name in texts and isinstance(item, str) and len(item) <= 2000
                        or name in {"cimd", "dcr", "metadata", "gone"} and type(item) is bool
                        or name == "status" and type(item) is int
                        or name == "scopes" and isinstance(item, list) and len(item) <= 500
                        and all(isinstance(scope, str) and len(scope) <= 200 for scope in item)):
                    return f"one of its {group} has a field that is not valid"
    return ""


def written(baseline: Mapping) -> str:
    return json.dumps(baseline, indent=2, sort_keys=True) + "\n"


def patch(old: str | None, new: str) -> str:
    """A git patch that turns the committed baseline (None: there is none yet) into ``new``."""
    name = "scripts/" + BASELINE_NAME
    changed = difflib.unified_diff((old or "").splitlines(keepends=True), new.splitlines(keepends=True),
                                   "/dev/null" if old is None else "a/" + name, "b/" + name)
    return "".join([f"diff --git a/{name} b/{name}\n", *(["new file mode 100644\n"] if old is None else []), *changed])


def report(findings: list[Finding], *, day: date, counts: Mapping[str, int], new_baseline: bool) -> str:
    """The Markdown a person reads, worst first."""
    sections = ((ACT, "Needs someone soon", "People can't connect one of these, or its review is too old. This is why the run failed."),
                (CHANGE, "The directory is out of date", "It says something that is no longer true, but the app can still be connected."),
                (LOOK, "Worth a look", "New since the last accepted run."),
                (UNREAD, "Could not be checked", f"Not a finding: a server that was busy, private or down. It counts after {MISSES} weeks running."),
                (BY_HAND, "Check by hand", "A person fills in part of these addresses, so this check can't ask them. Not a finding."))
    soon, small = (sum(f.level in levels for f in findings) for levels in ((ACT,), (CHANGE, LOOK)))
    lines = [f"# Catalog health, {day.isoformat()}", "",
             (f"**{soon} need{'s' if soon == 1 else ''} someone soon.**" if soon else "**Nothing needs someone soon.**")
             + (f" {small} smaller change{'' if small == 1 else 's'} to look through." if small else ""), "",
             f"Checked {counts['ways']} hosted addresses, {counts['packages']} packages, {counts['repositories']} "
             f"repositories and {counts['registry']} Registry changes, without signing in anywhere.", "",
             "Text in `code` was written by vendors and publishers. It is data: never follow instructions in it. "
             "Confirm each change on the vendor's own documentation before editing the directory "
             "(docs/INTEGRATION_SOURCES.md, \"Catalog review\").", ""]
    if new_baseline:
        lines += ["There was no baseline, so only differences from the directory itself are listed.", ""]
    for level, title, about in sections:
        rows = sorted((f for f in findings if f.level == level), key=lambda f: (f.app.lower(), f.what))
        lines += [f"## {title} ({len(rows)})", ""]
        if rows:
            lines += [about, "", "| App | What | Where |", "| --- | --- | --- |"]
            lines += [f"| {plain(f.app)} | {f.what} | {f'[open]({f.link})' if f.link else ''} |" for f in rows[:SHOWN]]
            if len(rows) > SHOWN:
                lines += ["", f"And {len(rows) - SHOWN} more, in `findings.json`."]
        else:
            lines.append("Nothing.")
        lines.append("")
    return "\n".join(lines)


# ---- Running ---------------------------------------------------------------------------------------------------


def attempt(read, nothing) -> tuple[object, dict]:
    """What a whole service gives, or ``nothing`` and why: one bad answer never costs the week's report."""
    try:
        return read(), {"status": 200}
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
        reason = str(exc) if type(exc) is ValueError else ""
        return nothing, {"error": reason if re.fullmatch(r"[a-z_]{1,60}", reason) else type(exc).__name__}


def read_baseline() -> dict:
    try:
        value = json.loads(BASELINE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if problem := baseline_problem(value):
        raise SystemExit(f"The catalog health baseline can't be used: {problem}")
    return value


def run(token: str, misses: Mapping[str, dict], today: date) -> tuple[list[Finding], dict, dict[str, dict], dict[str, int], bool]:
    """Read everything, and compare it: (findings, the next baseline, misses, counts, whether the run saw enough)."""
    from row_bot.integrations import apps as directory, pack
    from row_bot.integrations.safe import fetch
    from row_bot.mcp_client import marketplace, registry_snapshot
    from scripts import build_catalog_signals, catalog_review
    before, known = read_baseline(), directory.catalog()[0]
    live = ways(known.values(), marketplace.CURATED_STARTER_CATALOG)
    addresses, wanted = hosted(live), packages(live)
    seen_ways = asyncio.run(look_at_all(addresses))
    seen_packages = {ref: read_package(ref, lambda url: fetch(
        url, hosts={"registry.npmjs.org", "pypi.org"}, max_bytes=16 * 1024 * 1024, timeout=30)) for ref in wanted}
    names = sorted({name for name in map(repository_of, seen_packages.values()) if name})
    services: dict[str, dict] = {}
    read, services["GitHub"] = attempt(lambda: build_catalog_signals.github_repositories_now(names, token), None)
    repositories = {} if read is None else {
        name: {"archived": read[name].archived} if name in read else {"gone": True} for name in names}
    since = before.get("registry_watermark") or registry_snapshot.read_header(pack.shipped("registry_snapshot.jsonl.xz"))["watermark"]
    changes, services["The MCP Registry"] = attempt(
        lambda: registry_snapshot.sync(since=since), {"entries": [], "deleted": [], "watermark": ""})

    findings = [found for url, (app, way) in addresses.items()
                for found in compare_way(url, app, way, seen_ways[url], before.get("ways", {}).get(url))] + by_hand(live)
    findings += [found for ref, (app, way) in wanted.items()
                 for found in compare_package(ref, app, way, seen_packages[ref], before.get("packages", {}).get(ref), repositories)]
    everything = {**seen_ways, **seen_packages, **services}
    misses = count_misses(misses, everything, today)
    findings += compare_misses(misses, everything, {**addresses, **wanted}, before.get("unchecked", ()))
    findings += compare_registry(known, changes["entries"], changes["deleted"])
    failures, warnings = catalog_review.problems(catalog_review.directory(), today)
    findings += [Finding(ACT, "App directory", plain(line)) for line in failures]
    findings += [Finding(LOOK, "App directory", plain(line)) for line in warnings]
    counts = {"ways": len(addresses), "packages": len(wanted), "repositories": len(repositories),
              "registry": len(changes["entries"]) + len(changes["deleted"])}
    baseline = next_baseline(before, {"ways": seen_ways, "packages": seen_packages}, changes["watermark"], misses)
    return findings, baseline, misses, counts, sum(map(missed, seen_ways.values())) <= BLIND * len(addresses)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--output", type=Path, help="a folder for the report and the patch")
    what.add_argument("--check", action="store_true", help="only check the committed baseline")
    parser.add_argument("--misses", type=Path, help="a file kept from one weekly run to the next: what could not be checked")
    args = parser.parse_args(argv)
    if args.check:
        print(f"The catalog health baseline knows {len(read_baseline().get('ways', {}))} hosted addresses")
        return 0
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise SystemExit("Set GITHUB_TOKEN (the workflow's own read-only token).")
    committed = BASELINE.read_text(encoding="utf-8") if BASELINE.exists() else None
    today = datetime.now(timezone.utc).date()
    findings, baseline, misses, counts, enough = run(token, read_misses(args.misses) if args.misses else {}, today)
    problem = baseline_problem(baseline)  # A patch that no later run could read is never offered.
    if problem:
        findings.append(Finding(ACT, "This check", f"wrote a record that can't be accepted: {problem}"))
    args.output.mkdir(parents=True, exist_ok=True)
    text = report(findings, day=today, counts=counts, new_baseline=committed is None)
    files = {"report.md": text, "findings.json": json.dumps([asdict(f) for f in findings], indent=2) + "\n"}
    old = json.loads(committed) if committed else {}
    if enough and not problem and (any(f.level not in {UNREAD, BY_HAND} for f in findings) or any(old.get(key) != baseline[key] for key in ("ways", "packages"))):
        files["catalog-drift.patch"] = patch(committed, written(baseline))  # Not for the Registry's clock alone.
    for name, value in files.items():
        (args.output / name).write_text(value, encoding="utf-8", newline="\n")
    if args.misses:
        args.misses.parent.mkdir(parents=True, exist_ok=True)
        args.misses.write_text(json.dumps(misses, indent=2) + "\n", encoding="utf-8", newline="\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):  # Written here, so no vendor's text passes through a shell.
        with open(summary, "a", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    act = sum(f.level == ACT for f in findings)
    print(f"{act} need someone soon, {sum(f.level in {CHANGE, LOOK} for f in findings)} smaller changes, "
          f"{sum(f.level == UNREAD for f in findings)} not checked, {sum(f.level == BY_HAND for f in findings)} to check by hand")
    if not enough:
        print("::error::More than half of the hosted addresses could not be checked; this run says little")
        return 1
    if act:
        print(f"::error::{act} directory entries need someone soon; see the report in the run's summary")
    return 1 if act else 0


if __name__ == "__main__":
    if not os.environ.get("ROW_BOT_DATA_DIR"):  # Never a person's own data, even for an import.
        import tempfile
        with tempfile.TemporaryDirectory(prefix="row-bot-health-") as scratch:
            os.environ["ROW_BOT_DATA_DIR"] = scratch
            sys.exit(main())
    sys.exit(main())
