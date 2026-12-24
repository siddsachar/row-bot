"""Compare the app directory with what vendors publish today, and write a drift report.

    python scripts/catalog_health.py --output <folder>      report.md, findings.json and baseline.json

The weekly "Catalog health" workflow runs it. For every hosted way in the directory it sends one
unauthenticated ``initialize`` and reads the sign-in metadata the server publishes; for every package and
repository it asks npm, PyPI and GitHub whether it is deprecated, yanked, archived or gone; and it reads the
MCP Registry's changes since the last accepted run. It never signs in, calls a tool or installs anything.
GITHUB_TOKEN is used for GitHub's own API alone (the workflow's token, which can only read).

``scripts/catalog_health_baseline.json`` holds what the last accepted run saw, so a change is reported once
and then settled by merging the new baseline. A person checks the report first
(docs/INTEGRATION_SOURCES.md, "Catalog review"). Nothing here edits the directory.

Everything read is untrusted: it is shown as short code spans, never as prose, links or mentions.
"""
from __future__ import annotations

import argparse
import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
BASELINE = Path(__file__).with_name("catalog_health_baseline.json")
SCHEMA = 1
AT_ONCE = 8
WAY_SECONDS = 60
#: More than this share of the hosted ways unread means the run saw too little to trust.
BLIND = 0.5
ACT, LOOK, UNREAD = "act", "look", "unread"
_ENDED = {"deprecated", "archived"}


@dataclass(frozen=True)
class Finding:
    level: str
    app: str
    what: str
    link: str = ""  # Only ever an address from the directory, or one built here.


def code(value: object, limit: int = 120) -> str:
    """Someone else's words as an inert code span: one line, no backticks, table bars or markup."""
    text = re.sub(r"[^\x20-\x7e\u00a0-\u024f]", " ", str(value))
    text = re.sub(r"\s+", " ", text.replace("`", "'").replace("|", "/")).strip()
    return f"`{text[:limit].rstrip() + ('…' if len(text) > limit else '') or '(empty)'}`"


def plain(value: object) -> str:
    """The directory's own words, kept inside one table cell."""
    return re.sub(r"\s+", " ", str(value)).replace("|", "/").strip()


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


def hosted(found: Iterable[tuple]) -> dict[str, tuple]:
    """Every address the hosted ways answer at -> (app, way); one with a part the person fills in has none to check."""
    return {url: (app, way) for app, way in found if way.kind == "hosted" for url in way.addresses() if "{" not in url}


def packages(found: Iterable[tuple]) -> dict[str, tuple]:
    """Every npm and PyPI package a way runs -> (app, way)."""
    return {way.package: (app, way) for app, way in found if way.package.startswith(("npm:", "pypi:"))}


# ---- Reading ---------------------------------------------------------------------------------------------------


async def look_at(url: str) -> dict:
    """How a hosted server answers someone who is not signed in, and what it publishes about signing in."""
    import httpx
    from mcp.client.auth import utils
    from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
    from row_bot.mcp_client import auth
    version = "2025-11-25"
    body = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
        "protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "Row-Bot", "version": "1"}}}
    auth.public_endpoint(url)
    async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False, transport=auth.PublicTransport()) as client:
        # Only the status and WWW-Authenticate matter; the body, possibly an endless stream, is never read.
        async with client.stream("POST", url, json=body, headers={
                "MCP-Protocol-Version": version, "Accept": "application/json, text/event-stream"}) as response:
            seen: dict = {"status": response.status_code, "issuer": "", "cimd": False, "dcr": False, "scopes": []}
            resource = utils.extract_resource_metadata_from_www_auth(response)
        if seen["status"] not in {401, 403}:
            return seen
        protected = None
        for candidate in utils.build_protected_resource_metadata_discovery_urls(resource, url):
            if content := await auth._metadata(client, candidate):
                try:
                    protected = ProtectedResourceMetadata.model_validate_json(content)
                    break
                except ValueError:
                    continue
        if protected is None or not protected.authorization_servers:
            return seen
        seen["issuer"], scopes = str(protected.authorization_servers[0]), protected.scopes_supported or []
        for candidate in utils.build_oauth_authorization_server_metadata_discovery_urls(seen["issuer"], url):
            if content := await auth._metadata(client, candidate):
                try:
                    metadata = OAuthMetadata.model_validate_json(content)
                except ValueError:
                    continue
                seen.update(issuer=str(metadata.issuer), cimd=metadata.client_id_metadata_document_supported is True,
                            dcr=bool(metadata.registration_endpoint), metadata=True)
                scopes = scopes or metadata.scopes_supported or []
                break
        seen["scopes"] = sorted({str(scope)[:200] for scope in scopes})[:500]
        return seen


async def look_at_all(urls: Iterable[str], look: Callable[[str], Awaitable[dict]] = look_at) -> dict[str, dict]:
    """Every address, a few at a time; ``{"error": ...}`` for one that could not be read."""
    gate = asyncio.Semaphore(AT_ONCE)

    async def one(url: str) -> dict:
        async with gate:
            try:
                return await asyncio.wait_for(look(url), WAY_SECONDS)
            except Exception as exc:  # One vendor's trouble never ends the run.
                return {"error": type(exc).__name__}
    urls = list(urls)
    return dict(zip(urls, await asyncio.gather(*map(one, urls)), strict=True))


def read_package(ref: str, get: Callable[[str], bytes]) -> dict:
    """What a package's registry says about its newest version."""
    import httpx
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
        return {"version": str(data.get("version", "")), "deprecated": str(data.get("deprecated") or ""),
                "repository": str((source.get("url") if isinstance(source, dict) else source) or "")}
    info = data.get("info") or {}
    links = [str(link) for link in (info.get("project_urls") or {}).values()]
    return {"version": str(info.get("version", "")),
            "deprecated": str(info.get("yanked_reason") or "yanked") if info.get("yanked") else "",
            "repository": next((link for link in links if urlsplit(link).hostname == "github.com"), "")}


def repository_of(package: Mapping) -> str:
    """A package's GitHub repository, normalised (``github.com/owner/repo``), or ""."""
    from row_bot.integrations import facts
    url = re.sub(r"^git\+", "", str(package.get("repository", ""))).replace("git://", "https://")
    url = re.sub(r"^(ssh://)?git@github\.com[:/]", "https://github.com/", url)
    found = facts.repository(url)
    return found if found.startswith("github.com/") else ""


# ---- Comparing -------------------------------------------------------------------------------------------------


def compare_way(url: str, app, way, seen: Mapping, before: Mapping | None) -> list[Finding]:
    """One hosted address against its reviewed way, then against the last accepted run."""
    at = f"{code(url)} "
    link = app.docs_url

    def say(level: str, what: str) -> Finding:
        return Finding(level, app.name, at + what, link)
    if "error" in seen:
        return [say(UNREAD, f"could not be read ({code(seen['error'], 40)})")]
    status, found = seen["status"], []
    if status in {404, 405, 410} or 300 <= status < 400:
        return [say(ACT, f"answered {status}: the address has moved or closed")]
    if status == 429 or status >= 500 or status == 403 and not seen["issuer"]:
        return [say(UNREAD, f"answered {status}")]
    needs = way.auth in {"oauth", "api_key"}
    if status == 401 and way.auth == "none":
        found.append(say(ACT, "now asks for a sign-in; the directory says it needs none"))
    elif needs and status not in {400, 401, 403}:
        found.append(say(LOOK, f"answered {status} without a sign-in"))
    if way.auth == "oauth" and status in {401, 403}:
        if not seen["issuer"]:
            found.append(say(ACT, "publishes no sign-in metadata any more" if (before or {}).get("issuer")
                             else "publishes no sign-in metadata"))
        elif not seen.get("metadata"):
            found.append(say(UNREAD, "has a sign-in server whose metadata could not be read"))
        else:
            if way.client == "cimd" and not seen["cimd"]:
                found.append(say(ACT, "no longer accepts Row-Bot's published client metadata (CIMD)"
                                 + (", but still allows registration" if seen["dcr"] else "")))
            elif way.client == "dcr" and not seen["dcr"]:
                found.append(say(ACT, "no longer lets a client register itself" + (", but accepts CIMD" if seen["cimd"] else "")))
            missing = [scope.name for scope in way.scopes if scope.name not in seen["scopes"]]
            if seen["scopes"] and missing:
                found.append(say(ACT, "no longer offers " + ", ".join(code(name) for name in missing[:20])))
    if before and "error" not in before:
        if before.get("issuer") and seen["issuer"] and before["issuer"] != seen["issuer"]:
            found.append(say(ACT, f"signs in at {code(seen['issuer'])}, not {code(before['issuer'])}"))
        for key, name in (("cimd", "CIMD"), ("dcr", "client registration")):
            if seen[key] and not before.get(key):
                found.append(say(LOOK, f"now supports {name}"))
        known = {*before.get("scopes", ()), *(scope.name for scope in way.scopes)}
        if new := [name for name in seen["scopes"] if name not in known]:
            found.append(say(LOOK, "has new permissions: " + ", ".join(code(name) for name in new[:20])
                             + (f" and {len(new) - 20} more" if len(new) > 20 else "")))
    return found


def compare_package(ref: str, app, seen: Mapping, before: Mapping | None, repositories: Mapping[str, dict]) -> list[Finding]:
    kind, _, name = ref.partition(":")
    link = f"https://www.npmjs.com/package/{quote(name, safe='@/')}" if kind == "npm" else f"https://pypi.org/project/{quote(name, safe='')}/"
    at = f"{code(ref)} "
    if "error" in seen:
        return [Finding(UNREAD, app.name, at + f"could not be read ({code(seen['error'], 40)})", link)]
    if seen.get("gone"):
        return [Finding(ACT, app.name, at + "is no longer published", link)]
    found = []
    if seen["deprecated"]:
        found.append(Finding(ACT, app.name, at + f"is deprecated: {code(seen['deprecated'], 200)}", link))
    repository = repository_of(seen)
    state = repositories.get(repository, {})
    if state.get("archived"):
        found.append(Finding(ACT, app.name, at + f"comes from {code(repository)}, which is archived", "https://" + repository))
    elif state.get("gone"):
        found.append(Finding(LOOK, app.name, at + f"names a repository that is gone: {code(repository)}", link))
    if before and before.get("version") and seen["version"] != before["version"]:
        found.append(Finding(LOOK, app.name, at + f"is now {code(seen['version'], 40)} (was {code(before['version'], 40)})", link))
    return found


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
                found.append(Finding(ACT, app.name, f"Registry record {code(name)} is {code(status, 40)}", link))
            continue
        vendor = next((known for known in apps_by_id.values() if directory.verified(known, refs)), None)
        if vendor is not None and status == "active":
            found.append(Finding(LOOK, vendor.name, f"has a Registry record the directory doesn't name: {code(name)}", link))
    for name in deleted:
        app = directory.match(directory.registry_refs(name))
        if app is not None:
            found.append(Finding(ACT, app.name, f"Registry record {code(name)} was deleted"))
    return found


def next_baseline(before: Mapping, seen: Mapping, watermark: str) -> dict:
    """What this run saw; anything it could not read keeps what the last accepted run saw."""
    def kept(group: str) -> dict:
        old = before.get(group, {})
        return {key: (old[key] if "error" in value and key in old else value)
                for key, value in sorted(seen[group].items()) if "error" not in value or key in old}
    return {"schema_version": SCHEMA, "registry_watermark": watermark or before.get("registry_watermark", ""),
            "ways": kept("ways"), "packages": kept("packages")}


def report(findings: list[Finding], *, day: date, counts: Mapping[str, int], new_baseline: bool) -> str:
    """The Markdown a person reads."""
    sections = ((ACT, "Needs a change", "The directory says something that is no longer true."),
                (LOOK, "Worth a look", "New since the last accepted run."),
                (UNREAD, "Could not be read", "Not a finding: a server that was busy, private or down. Look again if it stays here."))
    lines = [f"# Catalog health, {day.isoformat()}", "",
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
            lines += [f"| {plain(f.app)} | {f.what} | {f'[open]({f.link})' if f.link else ''} |" for f in rows]
        else:
            lines.append("Nothing.")
        lines.append("")
    return "\n".join(lines)


# ---- Running ---------------------------------------------------------------------------------------------------


def read_baseline() -> dict:
    try:
        value = json.loads(BASELINE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if value.get("schema_version") != SCHEMA:
        raise SystemExit("The catalog health baseline has another schema")
    return value


def run(token: str) -> tuple[list[Finding], dict, dict[str, int], bool]:
    """Read everything, and compare it: (findings, the next baseline, counts, whether the run saw enough)."""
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
    read = build_catalog_signals.github_repositories_now(names, token)
    repositories = {name: {"archived": read[name].archived} if name in read else {"gone": True} for name in names}
    since = before.get("registry_watermark") or registry_snapshot.read_header(pack.shipped("registry_snapshot.jsonl.xz"))["watermark"]
    changes = registry_snapshot.sync(since=since)

    findings = [found for url, (app, way) in addresses.items()
                for found in compare_way(url, app, way, seen_ways[url], before.get("ways", {}).get(url))]
    findings += [found for ref, (app, _way) in wanted.items()
                 for found in compare_package(ref, app, seen_packages[ref], before.get("packages", {}).get(ref), repositories)]
    findings += compare_registry(known, changes["entries"], changes["deleted"])
    failures, warnings = catalog_review.problems(catalog_review.directory(), date.today())
    findings += [Finding(ACT, "App directory", plain(line)) for line in failures]
    findings += [Finding(LOOK, "App directory", plain(line)) for line in warnings]
    counts = {"ways": len(addresses), "packages": len(wanted), "repositories": len(names),
              "registry": len(changes["entries"]) + len(changes["deleted"])}
    unread = sum("error" in seen for seen in seen_ways.values())
    baseline = next_baseline(before, {"ways": seen_ways, "packages": seen_packages}, changes["watermark"])
    return findings, baseline, counts, unread <= BLIND * len(addresses)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, required=True, help="a folder for the report and the next baseline")
    args = parser.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise SystemExit("Set GITHUB_TOKEN (the workflow's own read-only token).")
    first = not BASELINE.exists()
    findings, baseline, counts, enough = run(token)
    args.output.mkdir(parents=True, exist_ok=True)
    text = report(findings, day=datetime.now(timezone.utc).date(), counts=counts, new_baseline=first)
    for name, value in (("report.md", text), ("findings.json", json.dumps([asdict(f) for f in findings], indent=2) + "\n"),
                        ("baseline.json", json.dumps(baseline, indent=2, sort_keys=True) + "\n")):
        (args.output / name).write_text(value, encoding="utf-8", newline="\n")
    act = sum(f.level == ACT for f in findings)
    print(f"{act} to change, {sum(f.level == LOOK for f in findings)} to look at, "
          f"{sum(f.level == UNREAD for f in findings)} unread")
    if not enough:
        print("::error::More than half of the hosted addresses could not be read; this run says little")
        return 1
    if act:
        print(f"::warning::{act} directory entries need a change; see the report")
    return 0


if __name__ == "__main__":
    if not os.environ.get("ROW_BOT_DATA_DIR"):  # Never a person's own data, even for an import.
        import tempfile
        with tempfile.TemporaryDirectory(prefix="row-bot-health-") as scratch:
            os.environ["ROW_BOT_DATA_DIR"] = scratch
            sys.exit(main())
    sys.exit(main())
