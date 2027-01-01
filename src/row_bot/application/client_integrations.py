"""Apps & Skills over the existing owners: the typed /integrations API. No second runtime."""
from __future__ import annotations

from collections.abc import Callable
import concurrent.futures
from itertools import islice
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
import copy
import threading
import time
from urllib.parse import urlsplit, urlunsplit

from row_bot.application.client_platform import ClientPlatformError
from row_bot.integrations import facts, permissions, plans, upkeep
from row_bot.integrations import sources as catalog
from row_bot.integrations.plans import _digest
from row_bot.integrations.safe import TtlCache

if TYPE_CHECKING:
    from row_bot.integrations.apps import App

_SEARCHES = TtlCache(1200, 64)
_SEARCH_SLOTS = threading.BoundedSemaphore(4)
SOURCE_DEADLINE = 8.0
# "app" is everything that is not a skill: connections and the packages that bring them.
_KINDS = {"all": {"skill", "mcp", "plugin", "builtin"}, "app": {"mcp", "plugin", "builtin"}, "skill": {"skill"},
          "mcp": {"mcp"}, "plugin": {"plugin"}, "builtin": {"builtin"}}


def entry(row: dict) -> dict:
    """The typed /integrations shape of one entry."""
    from row_bot.integrations import apps
    claimed = apps.catalog()[0].get(row["not_made_by"]) if row.get("not_made_by") else None
    return {"id": row["id"], "kind": row["kind"], "parent_id": row["parent_id"], "name": row["name"],
            "description": row["description"], "app": copy.deepcopy(row["app"]), "icon": row["icon"], "verified": row["verified"],
            "signals": copy.deepcopy(row["signals"]), "source": row["source"], "method": catalog.method(row),
            "label": row.get("label") or catalog.label(row), "match": row.get("match"), "forks": row.get("forks", 0),
            "publisher": row["publisher"], "not_made_by": claimed.name if claimed else "", "upkeep": copy.deepcopy(row["upkeep"]),
            "version": row["version"], "installed": row["installed"], "enabled": row["enabled"],
            "required": row.get("required", True), "account_label": row["account_label"],
            "account_unchecked": row.get("account_unchecked", False), "compatibility": row["compatibility"],
            "evidence": row["evidence_stage"], "tested_with_row_bot": row["tested_with_row_bot"], "lifecycle": row["lifecycle"],
            "readiness": row["readiness"], "blockers": copy.deepcopy(row["blockers"][:64]), "next_action": dict(row["next_action"]),
            "attributions": copy.deepcopy(row["attributions"]), "children": [entry(child) for child in row["children"]]}


def _exists(item_id: str, validate: Callable[[], None]) -> bool:
    from row_bot.integrations import builtin
    return (facts.read(item_id, validate) or builtin.read(item_id, validate) or catalog.catalog_entry(item_id)) is not None


def _installed(*, owner_id: str, query: str, kind: str, cursor: str | None, limit: int, validate: Callable[[], None]) -> dict:
    validate()
    if kind not in _KINDS or len(query) > 256 or not 1 <= limit <= 50:
        raise ClientPlatformError("invalid_integration_query")
    rows, errors = facts.inventory(validate)
    from row_bot.integrations import builtin
    rows = rows + [row for row in builtin.rows(validate) if row["lifecycle"] != "available"]  # Set up: one of your apps.
    # A change left unfinished on an app that is gone stays one of your apps until it is finished or stopped.
    rows += [row for row, _ in plans.left_behind(plans.Context(owner_id, owner_id, validate), lambda i: _exists(i, validate))]
    rows = [entry(row) for row in sorted(rows, key=lambda item: (item["name"].casefold(), item["id"]))
            if (row["kind"] in _KINDS[kind] or any(c["kind"] in _KINDS[kind] for c in row["children"]))
            and catalog.matches(query, row["name"], row["description"], (row["app"] or {}).get("name", ""))]
    revision = _digest([rows, errors, query, kind])
    offset = 0
    if cursor:
        try:
            retained, raw = cursor.split(":")
            offset = int(raw)
            if retained != revision or not 0 <= offset < len(rows):
                raise ValueError
        except ValueError:
            raise ClientPlatformError("cursor_expired") from None
    return {"schema_version": 1, "revision": revision, "items": rows[offset:offset + limit], "total": len(rows),
        "next_cursor": f"{revision}:{offset + limit}" if offset + limit < len(rows) else None, "sources": errors}


def _error_status(exc: Exception) -> str:
    code = getattr(exc, "code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if code in {401, 403}:
        return "auth_required"
    if code == 429:
        return "rate_limited"
    if isinstance(exc, TimeoutError):
        return "timeout"
    return "malformed" if isinstance(exc, (ValueError, TypeError, KeyError, AttributeError)) else "error"


def _search_source(source: str, *, owner_id: str, query: str, refresh: bool, everything: bool,
                   cancelled: Callable[[], bool], validate: Callable[[], None], filters: dict) -> tuple[list, list, dict, int]:
    """One source adapter's results; a failing source never hides the others."""
    adapter = catalog.SOURCES[source]
    try:
        found = adapter.search(catalog.Search(owner_id, query, refresh, cancelled, validate, everything, **filters))
    except Exception as exc:
        return [], [adapter.status(status=_error_status(exc), message="This source is unavailable. Other results remain available.")], {}, 0
    return found.rows, found.statuses, found.references, found.hidden


def _remember(owner_id: str, key: str, items: list[dict], statuses: list[dict], references: dict, hidden: int = 0) -> dict:
    """Keep one owner's result list, so its entries can be opened and set up from it, with its best match
    and how many results each label has."""
    revision = _digest([key, [entry(row) for row in items], list(references)])
    references = {item["id"]: references[item["id"]] for item in items if item["id"] in references}
    counts = dict.fromkeys(catalog.LABELS, 0)
    for row in items:
        counts[row.get("label") or catalog.label(row)] += 1
    page = {"schema_version": 1, "revision": revision, "items": items, "total": len(items), "sources": statuses,
            "hidden": hidden, "best_match_id": catalog.best_match(items), "label_counts": counts}
    _SEARCHES.put((owner_id, revision), (key, page, references))
    return page


def _search(*, owner_id: str, query: str, sources: list[str] | None, kind: str, refresh: bool,
            include_incompatible: bool, cursor: str | None, limit: int, cancelled: Callable[[], bool],
            validate: Callable[[], None], labels: list[str] | None = None, runs: str = "anywhere",
            no_sign_in: bool = False) -> tuple[dict, int]:
    """One bounded fan-out; immutable owner-bound pagination and late-result suppression.
    ``include_incompatible`` ("Show all results") also keeps unsupported, placeholder and duplicate records.
    The filters (``labels``, where it ``runs``, ``no_sign_in``) apply before ranking, so counts stay true."""
    registry = catalog.SOURCES
    validate()
    if (kind not in _KINDS or len(query) > 256 or not 1 <= limit <= 96 or runs not in {"anywhere", "hosted", "local"}
            or (labels is not None and set(labels) - set(catalog.LABELS))):
        raise ClientPlatformError("invalid_integration_query")
    allowed = frozenset(labels) if labels is not None else None
    selected = sorted(set(sources if sources is not None else [s for s, a in registry.items()
        if a.eligibility == "eligible" and a.kind in _KINDS[kind]]))
    if len(selected) > len(registry) or set(selected) - registry.keys():
        raise ClientPlatformError("invalid_integration_query")
    selected = [s for s in selected if registry[s].kind in _KINDS[kind]]
    key = _digest([query, selected, kind, include_incompatible, sorted(allowed or catalog.LABELS), runs, no_sign_in])
    if cursor:
        try:
            revision, raw_offset = cursor.split(":")
            offset = int(raw_offset)
            saved = _SEARCHES.get((owner_id, revision))
            if saved is None or saved[0] != key or not 0 <= offset < len(saved[1]["items"]):
                raise ValueError
        except ValueError:
            raise ClientPlatformError("cursor_expired") from None
        validate()
        return saved[1], offset
    stopped = threading.Event()

    def check_cancelled() -> bool:
        return stopped.is_set() or cancelled()
    items, statuses, references, pending, hidden = [], [], {}, {}, 0

    def start(source: str) -> concurrent.futures.Future:
        deadline = time.monotonic() + SOURCE_DEADLINE
        future = concurrent.futures.Future()

        def run() -> None:
            if not _SEARCH_SLOTS.acquire(timeout=SOURCE_DEADLINE):
                future.set_result(([], [registry[source].status(status="busy", message="Catalog search capacity reached; retry shortly.")], {}, 0))
                return
            try:
                if not check_cancelled() and time.monotonic() < deadline:
                    future.set_result(_search_source(source, owner_id=owner_id, query=query, refresh=refresh,
                        everything=include_incompatible, cancelled=lambda: check_cancelled() or time.monotonic() >= deadline,
                        validate=validate, filters={"labels": allowed, "runs": runs, "no_sign_in": no_sign_in}))
            except BaseException as exc:
                future.set_exception(exc)
            finally:
                _SEARCH_SLOTS.release()
        threading.Thread(target=run, daemon=True, name="integration-catalog-" + source).start()
        return future
    for source in selected:
        if registry[source].eligibility not in {"eligible", "explicit_only"}:
            statuses.append(registry[source].status())
        else:
            pending[start(source)] = (source, time.monotonic() + SOURCE_DEADLINE)
    try:
        while pending:
            if cancelled():
                raise ClientPlatformError("integration_search_cancelled")
            done, _ = concurrent.futures.wait(pending, timeout=0.05, return_when=concurrent.futures.FIRST_COMPLETED)
            for future in list(pending):
                source, deadline = pending[future]
                if future not in done and time.monotonic() < deadline:
                    continue
                del pending[future]
                if future not in done:
                    statuses.append(registry[source].status(status="timeout", message="Catalog deadline reached; other results remain available."))
                    continue
                rows, states, refs, left_out = future.result()
                hidden += left_out
                for row in rows:
                    row["attributions"] = [{"source": source, "item_id": row["id"], "url": row["source_url"],
                        "publisher": row["publisher"], "version": row["version"], "pin": row["pin"]}]
                items.extend(rows)
                statuses.extend(states)
                references.update(refs)
        validate()
        if cancelled():
            raise ClientPlatformError("integration_search_cancelled")
        # Unsupported entries appear only when searched for, with their reason.
        shown = [r for r in items if include_incompatible or query.strip() or r["compatibility"] != "unsupported"]
        statuses.sort(key=lambda status: status["source"])
        ranked = catalog.rank(shown, query, catalog.wanted(allowed, runs, no_sign_in))
        return _remember(owner_id, key, ranked, statuses, references, hidden), 0
    finally:
        stopped.set()


def _page(page: dict, offset: int, limit: int) -> dict:
    return {k: copy.deepcopy(v) for k, v in page.items() if k != "items"} | {
        "items": [entry(row) for row in page["items"][offset:offset + limit]],
        "next_cursor": f"{page['revision']}:{offset + limit}" if offset + limit < page["total"] else None}


def list_sources() -> dict:
    from row_bot.integrations import catalogs
    states = catalogs.states()
    return {"schema_version": 1, "items": [{**source.view(), "catalog": states.get(source.id)}
                                           for source in catalog.SOURCES.values() if source.listed()]}


def update_source(source_id: str) -> dict:
    """Start the explicit update of one catalog; the client polls the source list."""
    from row_bot.integrations import catalogs
    try:
        catalogs.update(source_id)
    except ValueError as exc:
        raise ClientPlatformError("not_found") from exc
    return next(item for item in list_sources()["items"] if item["id"] == source_id)


def workflow_templates() -> dict:
    """Workflow templates that use apps, with whether each app is connected; local data only."""
    from row_bot.integrations import workflow_templates as templates
    return {"schema_version": 1, "items": templates.listing()}


def use_workflow_template(template_id: str) -> dict:
    from row_bot.integrations import workflow_templates as templates
    try:
        return templates.use(template_id)
    except ValueError as exc:
        if str(exc) not in {"not_found", "app_not_connected"}:
            raise  # Creating the workflow failed: its own error, not a missing template.
        raise ClientPlatformError(str(exc)) from exc


def set_source_opt_in(source_id: str, on: bool) -> dict:
    """The person turns a broker catalog on (after its disclosure) or off; its search and ways follow."""
    from row_bot.integrations import brokers
    try:
        brokers.set_on(source_id, on)
    except ValueError as exc:
        raise ClientPlatformError("not_found") from exc
    return next(item for item in list_sources()["items"] if item["id"] == source_id)


def catalog_schedule(change: dict | None = None) -> dict:
    """The optional update schedule (off by default); ``change`` saves the user's choice."""
    from row_bot.integrations import catalogs
    try:
        return catalogs.set_schedule(**change) if change is not None else catalogs.schedule()
    except ValueError as exc:
        raise ClientPlatformError("invalid_integration_query") from exc


def list_apps(query: str = "") -> dict:
    """App identities, featured first, or those a query names by name, synonym or job; local data only."""
    from row_bot.integrations import apps
    if len(query) > 256:
        raise ClientPlatformError("invalid_integration_query")
    wanted = query.casefold().strip()
    known = sorted((app for app in apps.catalog()[0].values()
                    if not app.company and catalog.matches(query, apps.text(app))),
                   key=lambda app: (wanted != app.name.casefold(), app.featured_rank or 1_000_000, app.name.casefold()))
    return {"schema_version": 1, "items": [app.view() for app in known]}


def read_icons(icon_ids: list[str]) -> dict:
    """Icons from bundled marks, letter avatars or the update-time cache, in one answer; never fetched here."""
    from row_bot.integrations import icons
    return {"schema_version": 1, "items": icons.batch(icon_ids)}


def read_items(*, owner_id: str, query: str = "", kind: str = "all", scope: str = "installed", cursor: str | None = None,
               limit: int = 50, everything: bool = False, labels: list[str] | None = None, runs: str = "anywhere",
               no_sign_in: bool = False, validate: Callable[[], None] = lambda: None) -> dict:
    """Installed items, or the local catalogs (``everything``: placeholder and duplicate records too; the
    search filters as in ``search_items``). Neither contacts a source."""
    if scope == "installed":
        return _installed(owner_id=owner_id, query=query, kind=kind, cursor=cursor, limit=limit, validate=validate)
    if scope != "catalog":
        raise ClientPlatformError("invalid_integration_query")
    page, offset = _search(owner_id=owner_id, query=query, sources=None, kind=kind, refresh=False, include_incompatible=everything,
        cursor=cursor, limit=limit, cancelled=lambda: False, validate=validate, labels=labels, runs=runs, no_sign_in=no_sign_in)
    return _page(page, offset, limit)


def search_items(*, owner_id: str, cancelled: Callable[[], bool] = lambda: False, validate: Callable[[], None] = lambda: None,
                 **fields: Any) -> dict:
    """An explicit catalog search; only this, and catalog refresh, contacts sources."""
    page, offset = _search(owner_id=owner_id, cancelled=cancelled, validate=validate, **fields)
    return _page(page, offset, fields["limit"])


def _added(owner_id: str, kind: str, name: str, reference: dict, *, description: str, source_url: str = "",
           unsupported: str = "", install: dict | None = None) -> dict:
    """An entry for something the person brought themselves; it opens like a catalog entry. An address the
    directory lists says which app it is."""
    from row_bot.integrations import apps
    app = facts.identity(install) if install else None
    ref = "link:" + _digest([kind, reference])[:32]
    row = facts.finish(facts.entry(kind, ref, name, installed=False, lifecycle="available", source="link",
        description=description, source_url=source_url, compatibility="unsupported" if unsupported else "not_inspected",
        app=app, icon=apps.letter(name), canonical_identity=catalog.mcp_identity(install) if install else "",
        blockers=[facts.blocker("unsupported", unsupported)] if unsupported else []))
    return _page(_remember(owner_id, _digest(["added", row["id"]]), [row], [], {row["id"]: reference}), 0, 1)


def resolve_reference(*, owner_id: str, reference: str, kind: str = "", validate: Callable[[], None] = lambda: None) -> dict:
    """What a pasted link is (a hosted app, a skill or a package), read locally; nothing is fetched until consent."""
    from row_bot.skills_hub.input_detection import detect_source_input
    validate()
    link = reference.strip()
    parts = urlsplit(link)
    if len(link) > 2048 or kind not in {"", "mcp", "skill", "plugin"} or parts.scheme != "https" or not parts.hostname \
            or parts.username or parts.password:
        raise ClientPlatformError("integration_link_unsupported")
    detected = detect_source_input(link).kind
    skill_path = parts.path.endswith("SKILL.md") or "/skills/" in parts.path
    guess = kind or ("skill" if detected in {"marketplace_url", "direct_skill_url", "well_known_index_url"} or (
        detected == "github_url" and skill_path) else "plugin" if detected == "github_url" else "mcp")
    name = PurePosixPath(parts.path.rstrip("/")).name or parts.hostname
    if guess == "mcp" and (parts.query or parts.fragment):
        raise ClientPlatformError("integration_link_unsupported")  # Keys belong in the keychain, never in a saved address.
    link = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    if guess == "mcp":
        from row_bot.integrations import inputs
        from row_bot.mcp_client.marketplace import MarketplaceEntry
        # A key inside the address (".../s/<key>/mcp") is never saved as part of it: it becomes a
        # secret the person enters, kept in the keychain and put back only when connecting.
        segments, declared = parts.path.split("/"), []
        for index, segment in enumerate(segments):
            if inputs.secret_segment(segment):
                key = "link_key" + (f"_{len(declared) + 1}" if declared else "")
                declared.append(inputs.declaration(key, target="url_variable", name=key, label="Key from your link",
                    description="The part of the link that works like a password. Paste it again here.", secret=True,
                    required=True))
                segments[index] = "{" + key + "}"
        link = urlunsplit((parts.scheme, parts.netloc, "/".join(segments), "", ""))
        if not declared and (added := _added_by_link(link)) is not None:
            return _page(_remember(owner_id, _digest(["added", added["id"]]), [added], [], {}), 0, 1)
        install = {"transport": "streamable_http", "url": link, **({"inputs": declared} if declared else {})}
        entry_ = MarketplaceEntry(id="link-" + _digest(link)[:12], name=parts.hostname, description="A connection you added by link.",
            source="link", url=link if not declared else "", transport="streamable_http", install=install, publisher=parts.hostname,
            metadata={"auth_mode": "api_key"} if declared else None)
        return _added(owner_id, "mcp", parts.hostname, {"kind": "mcp", "entry": entry_}, install=install,
                      description="A connection you added by link. Row-Bot checks it after you agree.")
    if guess == "plugin":
        return _added(owner_id, "plugin", name, {"kind": "plugin", "reference": link}, source_url=link,
                      description="A package you added by link. Row-Bot checks it after you agree.")
    return _added(owner_id, "skill", name, {"kind": "skill", "link": link}, source_url=link,
                  description="A skill you added by link. Row-Bot checks it after you agree.")


def upload_file(*, owner_id: str, data: bytes, filename: str, validate: Callable[[], None] = lambda: None) -> dict:
    """A file the person picked: kept privately, recognised, and opened like a catalog entry."""
    from row_bot.integrations import uploads
    validate()
    try:
        staged = uploads.stage(data, filename)
    except (ValueError, OSError) as exc:
        code = str(exc)
        raise ClientPlatformError(code if code in {"unsupported_upload", "upload_too_large", "unsafe_upload",
                                                   "bundle_signature_invalid"}
                                  else "upload_too_large" if code == "bundle_too_large" else "unsafe_upload"
                                  if code == "bundle_unsafe_path" else "bundle_unsupported" if code.startswith("bundle_")
                                  and code != "bundle_invalid"
                                  else "invalid_upload") from None
    if staged["kind"] == "mcpb":  # A checked bundle connects like any app that runs on this computer.
        from row_bot.mcp_client.marketplace import MarketplaceEntry
        from row_bot.mcp_client.packages import bundle_install
        bundle = staged["bundle"]
        try:
            install = bundle_install(staged["upload"], bundle)
        except ValueError:
            raise ClientPlatformError("bundle_unsupported") from None
        entry_ = MarketplaceEntry(id="mcpb-" + bundle.sha256[:16], name=staged["name"], description=bundle.description[:800],
            source="mcpb", transport="stdio", install=install, publisher=bundle.author[:160],
            metadata={"version": bundle.version, **({"auth_mode": "api_key"} if any(i["secret"] for i in bundle.inputs) else {})})
        return _added(owner_id, "mcp", staged["name"], {"kind": "mcp", "entry": entry_}, install=install,
                      description=bundle.description[:2048] or "A bundle added from a file on this device.")
    kind = staged["kind"]
    reference = {"kind": kind, "upload": staged["upload"]} if kind != "plugin" else {
        "kind": "plugin", "upload": str(uploads.path(staged["upload"])), "reference": ""}
    return _added(owner_id, kind, staged["name"], reference, description="Added from a file on this device.")


def _resolve(owner_id: str, item_id: str, revision: str, validate: Callable[[], None]) -> tuple[dict, dict]:
    """An installed item, an entry from this owner's search, or a local catalog entry, with what owners need."""
    from row_bot.integrations import builtin
    row = facts.read(item_id, validate) or builtin.read(item_id, validate)
    if row is not None:
        return row, {"cfg": plans._saved(row["target"], row["owner_ref"])[1]} if row["kind"] == "mcp" else {}
    saved = _SEARCHES.get((owner_id, revision)) if revision else None
    found = next((r for r in saved[1]["items"] if r["id"] == item_id), None) if saved else None
    listed = ((copy.deepcopy(found), saved[2][item_id]) if found is not None and item_id in saved[2]
              else catalog.catalog_entry(item_id))
    if listed is None:
        raise ClientPlatformError("not_found")
    added = _already_added(listed[0])
    if added is None and listed[0]["kind"] == "mcp" and listed[0]["source"] == "link":
        install = listed[1]["entry"].install
        added = (_added_from_file(install["bundle"]["sha256"]) if install.get("bundle") else
                 None if install.get("inputs") else _added_by_link(install["url"]))
    # Already added from this entry (a setup that stopped part way, or its catalog card): carry on with that
    # one; adding it again would collide with it.
    return (added, {"cfg": plans._saved(added["target"], added["owner_ref"])[1]}) if added else listed


def _added_from_file(sha256: str) -> dict | None:
    """The app added from this very file (an MCP bundle), if there is one."""
    for item in facts.inventory()[0]:
        if item["kind"] == "mcp" and item["lifecycle"] != "available" and item["target"] in (None, {"kind": "standalone"}):
            if (plans._saved(item["target"], item["owner_ref"])[1].get("bundle") or {}).get("sha256") == sha256:
                return item
    return None


def _added_by_link(link: str) -> dict | None:
    """The app added from this very link, if there is one. Another link at its address is another app, and so may be
    one with a key in it, which isn't looked at here."""
    def plain(url: str) -> tuple:
        parts = urlsplit(url)
        return parts.netloc.lower(), parts.path or "/"
    for item in facts.inventory()[0]:
        if item["kind"] == "mcp" and item["source"] == "link" and item["target"] in (None, {"kind": "standalone"}):
            cfg = plans._saved(item["target"], item["owner_ref"])[1]
            if not cfg.get("inputs") and plain(str(cfg.get("url") or "")) == plain(link):
                return item
    return None


def _already_added(row: dict, installed: list[dict] | None = None) -> dict | None:
    """The connection saved from this catalog entry (any version of a Registry entry), or one that already uses the
    same reviewed hosted way whatever listing it came from (ElevenLabs from the Registry) or was added from another
    Registry record that sets up exactly the same (one this release leaves out), if there is one.
    ``installed``: what is set up here, when the caller has already read it."""
    if row["kind"] != "mcp" or row["lifecycle"] != "available":
        return None
    from row_bot.integrations import apps, index, registry_rules
    way, same, record = apps.way_at(row["id"], row["canonical_identity"]), None, None
    source, _, entry_id = row["id"].removeprefix("mcp:").partition(":")
    name = entry_id.rpartition("@")[0] if source == "official" else ""
    for item in facts.inventory()[0] if installed is None else installed:
        if item["kind"] == "mcp" and item["lifecycle"] != "available" and item["target"] in (None, {"kind": "standalone"}):
            cfg = plans._saved(item["target"], item["owner_ref"])[1]
            saved = cfg.get("source") or {}
            if row["app"] and (item["app"] or {}).get("id") != row["app"]["id"]:
                continue  # Added from an app's record, perhaps, and no longer that app's.
            if saved.get("marketplace") == source and (saved.get("id") == entry_id or name and saved.get("registry_name") == name):
                return item
            # Two recipes at one address (a token, a sign-in) stay two ways.
            if same is None and way is not None and way.kind == "hosted" and not source == saved.get("marketplace") == "curated" and (apps.way_of(cfg) or (None, None))[1] == way:
                same = item
            if same is None and source == saved.get("marketplace") == "official":
                record = record or index.lookup(entry_id)
                if record is not None and registry_rules.connected_as(cfg, record):
                    same = item
    return same


def _yours(row: dict, installed: list[dict]) -> str:
    """The item a catalog way was already set up as here (a connection saved from it, or the package
    added from its pin), so the way opens that one; otherwise its own id."""
    added = _already_added(row, installed)
    if added is None and row["kind"] == "plugin" and row["canonical_identity"]:
        added = next((item for item in installed if item["kind"] == "plugin"
                      and item["canonical_identity"] == row["canonical_identity"]), None)
    return added["id"] if added is not None else row["id"]


def _ways(row: dict) -> list[dict]:
    """Every way to connect this item's app, from local catalogs only: vendor-published first, then
    the ones Row-Bot can set up completely, hosted before local. A way already set up here is listed as
    the item it was set up as (a built-in way is the same item either way)."""
    from row_bot.integrations import apps
    app = apps.catalog()[0].get((row["app"] or {}).get("id", ""))
    return [] if app is None or row["kind"] == "skill" else app_ways(app)


def app_ways(app: App) -> list[dict]:
    """Every way to connect one app, best first; the first is the one its card opens."""
    from row_bot.integrations import apps, index
    from row_bot.mcp_client.marketplace import CURATED_STARTER_CATALOG
    sources = catalog.SOURCES
    rows = [sources["recommended"].row(e)[0] for e in CURATED_STARTER_CATALOG
            if apps.refer_to(["curated:" + e.id.lower(), *apps.recipe_refs(e.install)], app)]
    rows += [sources["official"].row(e)[0] for e in index.by_app(app.id)]
    from row_bot.integrations import builtin
    rows += builtin.app_ways(app)
    rows += sources["composio"].app_ways(app)
    try:
        from row_bot.plugins import hermes_catalog
        rows += [sources["hermes"].row(e)[0] for e in hermes_catalog.read_catalog()["entries"]
                 if apps.refer_to(["hermes:" + e["id"].removeprefix("hermes:"), *apps.repository_refs(e["url"])], app)]
    except (OSError, ValueError, KeyError):
        pass
    installed = [item for item in facts.inventory()[0] if item["lifecycle"] != "available"]
    found, seen = [], set()
    for row in sorted((facts.finish(r) for r in rows), key=lambda r: catalog.way_order(r, app)):
        way = entry(row)
        # One server listed twice (a recipe and the Registry's record of one of its addresses) is one way.
        known = {row["canonical_identity"] or way["id"], *(i for i in row["identities"] if i.startswith("mcp:endpoint:"))}
        opens = _yours(row, installed)
        if known & seen or opens in seen:
            continue
        seen.update((*known, opens))
        found.append({"id": opens, "name": way["name"], "method": way["method"], "verified": way["verified"],
                      "label": way["label"], "publisher": way["publisher"], "supported": way["compatibility"] != "unsupported", "upkeep": way["upkeep"]})
    for index_, way in enumerate(found[:24]):
        way["recommended"] = index_ == 0 and way["supported"] and not upkeep.ended(way)
    return found[:24]


def _successor(row: dict, cfg: dict | None) -> tuple[dict, dict] | None:
    """What replaces this item's ended way: the connection already set up from it, else its catalog entry (with what
    a plan needs). None when nothing Row-Bot can set up does."""
    from row_bot.integrations import apps, index
    if row["kind"] != "mcp" or row["parent_id"] or not upkeep.ended(row):
        return None  # A package's own server is replaced by updating its package.
    way = apps.way_at(row["id"], row["canonical_identity"]) if row["lifecycle"] == "available" else (apps.way_of(cfg) or (None, None))[1]
    app = next((app for app in apps.catalog()[0].values() if way in app.ways), None)
    after = upkeep.successor(app, way) if app else None
    if after is None:
        return None
    ids = [f"mcp:curated:{after.recipe}"] if after.recipe else [f"mcp:official:{e.id}" for e in index.by_app(app.id)]
    listed = next((found for found in map(catalog.catalog_entry, ids) if found is not None
                   and apps.way_at(found[0]["id"], found[0]["canonical_identity"]) == after), None)
    if listed is None or listed[0]["compatibility"] == "unsupported":
        return None
    added = _already_added(listed[0])
    return (added, {}) if added and added["id"] != row["id"] else None if added else listed


def _switch(row: dict, reference: dict, intent: str) -> tuple[dict, dict, dict | None]:
    """What a plan is about. Switch, asked for on an old connection, plans its successor's, which then replaces it."""
    if intent != "switch":
        return row, reference, None
    after = _successor(row, reference.get("cfg")) if row["lifecycle"] != "available" else None
    if after is None or after[0]["lifecycle"] != "available":
        raise ClientPlatformError("plan_unsupported")
    return *after, row


def _about(row: dict, validate: Callable[[], None], plan: dict | None, cfg: dict | None = None) -> dict:
    """What the detail page shows beyond the card: settings, access, source facts and, for skills, what's inside."""
    setup, local = row.get("setup") or {}, row["kind"] == "skill"
    about = {"license": row["license"], "source_url": row["source_url"], "pin": row["pin"], "identifier": row["id"],
             "destination": setup.get("destination", "") if setup.get("execution") == "hosted" else "",
             "runs_locally": setup.get("execution", "local") == "local" and row["kind"] != "skill",
             "saved_key": bool(setup.get("credential_configured")) and setup.get("auth_mode") == "api_key",
             "signs_in": setup.get("auth_mode") == "oauth", "signed_in": bool(setup.get("credential_configured")),
             "requirements": [{"label": r["label"][:96], "available": bool(r["available"])} for r in setup.get("requirements", [])][:16],
             "access": plans.current_access(row), "package": "", "files": [], "profiles": [], "ways": _ways(row),
             "actions": [intent for intent in ("turn_off", "update", "remove") if plans.changeable(row, intent)],
             "settings": plans.settings(row, cfg or {}), "views": None,
             "permissions": None, "successor": None}
    after = _successor(row, cfg)
    if after is not None:
        about["successor"] = {"id": after[0]["id"], "name": (after[0]["app"] or {}).get("name") or after[0]["name"],
                              "method": catalog.method(after[0]), "installed": after[0]["lifecycle"] != "available",
                              "ready": after[0]["readiness"] == "ready"}
    if cfg and row["lifecycle"] != "available":
        about["permissions"] = permissions.view(cfg, changes=any(
            tool["state"] != "off" and tool["effect"] != "read_only" for tool in (about["access"] or {}).get("tools", ())))
    about["plain_http"] = plans.plain_http(cfg or {}, about["settings"])
    if row["kind"] == "mcp" and row["lifecycle"] != "available":
        from row_bot.integrations import views
        about["views"] = views.about(row)
    if plan is not None and row["lifecycle"] == "available":  # Not set up yet: say what the plan would do.
        about.update(destination=next(iter(plan["consent"]["destinations"]), ""),
                     runs_locally=plan["consent"]["runs_locally"] and row["kind"] != "skill")
    if row["parent_id"]:
        parent = facts.read(row["parent_id"], validate)
        about["package"] = parent["name"] if parent else ""
    if local and row["lifecycle"] != "available":
        from row_bot import skills
        from row_bot.agent_profiles import list_agent_profiles
        from row_bot.skills_hub.scanner import EXECUTABLE_EXTENSIONS
        skill = (skills.read_client_skills()["items"].get(row["owner_ref"]) or {}).get("skill")
        root = getattr(skill, "path", None)
        if root is not None and root.is_dir():
            # Bounded: a skill that vendors thousands of files still opens quickly.
            paths = sorted(islice((p for p in root.rglob("*") if p.is_file() and not p.name.startswith(".row-bot")), 1000))[:100]
            about["files"] = [{"path": p.relative_to(root).as_posix()[:256], "size_bytes": p.stat().st_size,
                               "executable": p.suffix.lower() in EXECUTABLE_EXTENSIONS} for p in paths]
        about["profiles"] = [str(p.get("display_name") or p.get("slug"))[:80] for p in list_agent_profiles()
                             if row["owner_ref"] in ((p.get("skill_policy_json") or {}).get("skills_override") or [])][:32]
    return about


def read_item(*, owner_id: str, item_id: str, revision: str = "", intent: str = "", cleanup: bool = False,
              validate: Callable[[], None] = lambda: None, context: plans.Context | None = None) -> tuple[dict, dict | None]:
    """One entry with its unfinished plan, or the plan for its next action (or a requested
    intent). The second value is the plan still to consent to; reading never sends a command."""
    validate()
    context = context or plans.Context(owner_id, owner_id, validate)
    # Its open plan is read first: reading settles what the owners can prove (a sign-in left past its time ends,
    # B338), so the item then reads as it now is.
    current = plans.open_plan(context, item_id)
    try:
        row, reference = _resolve(owner_id, item_id, revision, validate)
    except ClientPlatformError as error:
        # Gone, but with a change of this owner's left unfinished on it: the page shows that change.
        left = next((found for found in plans.left_behind(context, lambda i: i != item_id) if found[0]["id"] == item_id),
                    None)
        if error.code != "not_found" or left is None:
            raise
        about = {"license": "", "source_url": "", "pin": "", "identifier": item_id, "destination": "", "runs_locally": False,
                 "saved_key": False, "signs_in": False, "signed_in": False, "requirements": [], "access": None, "package": "",
                 "files": [], "profiles": [], "ways": [], "actions": [], "settings": [], "views": None}
        return {"entry": entry(left[0]), "plan": left[1], "about": about}, None
    if row["id"] != item_id:  # A catalog entry already set up here: its saved connection's plan.
        current = plans.open_plan(context, row["id"])
    if current is None and (current := plans.open_plan_of(context, row)) is not None:
        row, reference = _resolve(owner_id, item_id, revision, validate)  # Reading it may have settled something.
    if current is not None and not plans.gives_way(current, intent):
        return {"entry": entry(row), "plan": current, "about": _about(row, validate, current, reference.get("cfg"))}, None
    subject, wanted, replaces = _switch(row, reference, intent)
    plan = plans.compute(subject, wanted, intent=intent, cleanup=cleanup, remote=context.remote, replaces=replaces)
    validate()
    return {"entry": entry(row), "plan": plans.view(plan) if plan else None,
            "about": _about(row, validate, plan, reference.get("cfg"))}, plan


def settle_item(ctx: plans.Context, *, item_id: str) -> dict:
    """The Retry on an unfinished change: check it again explicitly, then read the item."""
    ctx.validate()
    row = facts.read(item_id, ctx.validate)
    if row is None:  # Gone: reading a change left unfinished on it settles what it can (not_found otherwise).
        return read_item(owner_id=ctx.owner_id, item_id=item_id, validate=ctx.validate, context=ctx)[0]
    facts.settle(row, ctx.owner_id, ctx.mcp_owner_id, ctx.validate)
    return read_item(owner_id=ctx.owner_id, item_id=item_id, validate=ctx.validate, context=ctx)[0]


def stop_item(ctx: plans.Context, *, item_id: str) -> dict:
    """Stop an app that is starting, as when Row-Bot itself opened, then read it. One already connected stays so."""
    from row_bot.application.capability_runtime_controls import stop_start
    ctx.validate()
    row = facts.read(item_id, ctx.validate)
    if row is not None and row["kind"] == "mcp":
        stop_start(row["owner_ref"], validate=ctx.validate)
    return read_item(owner_id=ctx.owner_id, item_id=item_id, validate=ctx.validate, context=ctx)[0]


def start_plan(ctx: plans.Context, *, plan_id: str, item_id: str, revision: str = "", intent: str = "", digest: str,
               preset: str = "", overrides: dict | None = None, spends: list[str] | None = None, cleanup: bool = False,
               background: bool = False) -> dict:
    ctx.validate()
    row, reference, replaces = _switch(*_resolve(ctx.owner_id, item_id, revision, ctx.validate), intent)
    return plans.start(ctx, row, reference, replaces=replaces, digest=digest, intent=intent, preset=preset, plan_id=plan_id,
                       overrides=overrides, spends=spends, cleanup=cleanup, background=background)


def existing_plan(ctx: plans.Context, plan_id: str) -> dict | None:
    """A retried start returns the plan it already admitted, without asking for consent again."""
    try:
        return plans.read_plan(ctx, plan_id)
    except plans.PlanError:
        return None
