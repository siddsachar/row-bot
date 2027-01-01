"""Typed owner facts and status v2: one projection over skills, MCP servers and packages.

Owners stay authoritative and are read, never bypassed. Static facts are indexed
and reused until an owner's stored state changes; live runtime state, local
requirements and unfinished changes are applied on every read, and unfinished
changes are reconciled there (observed and settled, never repeated).
"""
from __future__ import annotations

from collections.abc import Callable
import copy
import hashlib
import os
import re
import threading
from urllib.parse import urlsplit

from row_bot.integrations import apps, upkeep
from row_bot.integrations.safe import public_url

# Blocking code -> (readiness, next action). Order is precedence.
BLOCKING = {
    "configuration_recovery": ("attention", "retry"),
    "change_unconfirmed": ("attention", "retry"),
    "checking_files": ("working", "none"),
    "connecting": ("working", "none"),
    "change_in_progress": ("working", "none"),
    "auth_unsupported": ("needs_setup", "fix"),
    "sign_in_required": ("needs_sign_in", "sign_in"),
    "expired": ("needs_sign_in", "sign_in"),
    "key_required": ("needs_key", "add_key"),
    "key_refused": ("needs_key", "add_key"),
    "inputs_required": ("needs_setup", "continue_setup"),
    "tools_changed": ("attention", "fix"),
    "start_stopped": ("attention", "fix"),
    "start_failed": ("attention", "fix"),
    "connection_failed": ("attention", "fix"),
    "cleanup_incomplete": ("attention", "retry"),
    "source_removed": ("attention", "fix"),
    "source_blocked": ("attention", "fix"),
    "package_unreadable": ("attention", "fix"),
    "package_failed": ("attention", "fix"),
    "included_attention": ("attention", "fix"),
    "missing_runtime": ("needs_runtime", "install_runtime"),
    "package_preparation": ("needs_runtime", "continue_setup"),
    "tools_not_accepted": ("needs_setup", "continue_setup"),
    "package_setup": ("needs_setup", "continue_setup"),
    "included_needs_setup": ("needs_setup", "continue_setup"),
    "not_connected": ("needs_setup", "continue_setup"),
    "unsupported": (None, "none"),
}
LABELS = {"connect": "Connect", "add": "Add", "install": "Add", "set_up": "Set up", "continue_setup": "Continue setup",
          "sign_in": "Sign in", "add_key": "Add key", "install_runtime": "Continue setup", "turn_on": "Turn on",
          "fix": "Fix", "retry": "Retry", "try": "Try it", "delete_data": "Delete saved data", "turn_off": "Turn off",
          "remove": "Remove", "update": "Update", "none": ""}
_MESSAGES = {
    "configuration_recovery": "Row-Bot couldn't confirm your last change. Retry to check it again.",
    "change_unconfirmed": "Row-Bot couldn't confirm your last change. Retry to check it again.",
    "change_in_progress": "Finishing your last change.",
    "auth_unsupported": "This authentication method is not supported. Review the publisher setup requirements.",
    "sign_in_required": "Connect the account for this connection before testing its tools.",
    "expired": "The saved sign-in no longer works. Sign in again.",
    "key_refused": "The saved key isn't accepted. Add a new one.",
    "key_required": "Connect the account for this connection before testing its tools.",
    "inputs_required": "Add the settings this connection needs.",
    "connection_failed": "The connection failed or its cleanup needs attention.",
    "connection_lost": "Its connection was lost. Row-Bot connects again when it's next used.",
    "cleanup_incomplete": "The connection failed or its cleanup needs attention.",
    "missing_runtime": "Finish the required runtime setup.",
    "package_preparation": "Finish the required runtime setup.",
    "tools_not_accepted": "Test the connection and accept its tools.",
    "not_connected": "Connect using the accepted tools.",
    "connecting": "Row-Bot is connecting to it.",
    "package_setup": "Finish this package's setup and checks.",
    "package_failed": "This package failed to load or its checks failed.",
    "source_removed": "The publisher withdrew this package. Your data is kept.",
}
# Why an app didn't start, when Row-Bot knows (the runtime's START_PROBLEMS), and what to do about it.
START_PROBLEMS = {
    "files_changed": "Its files aren't the ones you added, so Row-Bot didn't start it. Remove it, then add it again.",
    "files_unreadable": "Row-Bot couldn't read one of its files to check it, so it didn't start it. Try again.",
    "check_too_long": "Checking its files took more than 10 minutes, so Row-Bot stopped. Nothing is wrong with it: try "
                      "again when less is running.",
    "check_stopped": "You stopped it before it started.",
    "no_answer": "It didn't answer in time. Try again.",
    "settings_left_out": "One of its settings is empty, as after restoring a backup, so Row-Bot didn't start it. Remove it, "
                         "then add it again.",
}
_FAILED = {"failed", "error", "sdk_missing", "cleanup_incomplete"}
_LOCK = threading.RLock()
_INDEX: dict = {}


def blocker(code: str, message: str = "", *, subject: str = "") -> dict:
    return {"code": code, "severity": "blocking" if code in BLOCKING else "info",
            "message": (message or _MESSAGES.get(code, ""))[:512], "subject": subject[:256]}


def status(kind: str, lifecycle: str, blockers: list[dict]) -> dict:
    """Status v2: lifecycle, readiness, every blocker, and exactly one next action."""
    blocking = sorted((b for b in blockers if b["severity"] == "blocking"), key=lambda b: list(BLOCKING).index(b["code"]))
    if blocking:
        readiness, action = BLOCKING[blocking[0]["code"]]
    elif lifecycle == "available":
        readiness, action = None, {"mcp": "connect", "skill": "add", "builtin": "set_up"}.get(kind, "install")
    elif lifecycle == "data_retained":
        readiness, action = None, "delete_data"
    else:
        readiness, action = "ready", "turn_on" if lifecycle == "off" else "try"
    label = {"expired": "Sign in again", "key_refused": "Change key",
             "start_failed": "Try again", "start_stopped": "Try again"}.get(
        blocking[0]["code"] if blocking else "", LABELS[action])
    return {"lifecycle": lifecycle, "readiness": readiness, "blockers": blocking + [b for b in blockers if b not in blocking],
            "next_action": {"kind": action, "label": label}}


def entry(kind: str, owner_ref: str, name: str, **fields) -> dict:
    """The one internal record; typed responses are views of it."""
    row = {"id": kind + ":" + owner_ref, "kind": kind, "owner_ref": owner_ref, "name": str(name)[:256],
        "description": "", "parent_id": None, "source": "local", "publisher": "", "source_url": "", "version": "", "pin": "",
        "license": "", "compatibility": "supported", "installed": True, "enabled": False, "revision": "", "account_label": "",
        "account_unchecked": False,  # A saved sign-in or token the service hasn't said yes to yet.
        "children": [], "target": None, "attributions": [], "evidence_stage": "listed", "tested_with_row_bot": False,
        "auth_requirement": "unknown", "canonical_identity": "", "app": None, "lifecycle": "installed", "blockers": [],
        # Catalog ranking and dedup: vendor verification, setup tier (0 best), freshness, source signals.
        "verified": False, "featured_rank": None, "setup_tier": 0, "updated_at": 0, "popularity": 0, "signals": None, "identities": [],
        # Search: other names it is known by, whether it needs an account or key, and the quality facts.
        "keywords": [], "sign_in": "unknown", "has_icon": False, "pushed_at": 0, "archived": False, "fork": False,
        "first_published": 0, "fork_parent": "", "forks": 0, "icon": apps.letter(name),
        # A community listing named after a vendor it doesn't belong to: that vendor's app id.
        "not_made_by": "",
        # Whether it is still kept up (``upkeep``): archived, deprecated, moved or in early access; None says nothing.
        "upkeep": None}
    row.update(fields)
    return row


# Words that say nothing about which server a listing is ("Reddit MCP server" is "reddit").
_FILLER = {"mcp", "server", "servers", "the", "for", "a", "an", "and", "of", "model", "context", "protocol"}
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
NEAR_IDENTICAL = 0.9  # Two listings by one owner whose words overlap this much are one listing.


def words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


def repository(url: str) -> str:
    """A source repository, normalised: ``host/owner/repo``, whatever URL a listing gives for it."""
    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return ""
    path = [part for part in parts.path.split("/") if part][:2]
    if parts.scheme not in {"https", "http"} or not parts.hostname or len(path) < 2:
        return ""
    host = parts.hostname.lower().removeprefix("www.")
    return f"{host}/{path[0].lower()}/{path[1].lower().removesuffix('.git')}"


def merge_keys(install: dict | None, source_url: str, name: str) -> list[str]:
    """Keys beyond a deployment's own identity that prove two listings are one server: the same package
    run the same way (any version, from any registry), or the same repository under the same name and
    run the same way (hosted or here). A repository alone is not enough: one often holds many servers."""
    install, keys = install or {}, []
    refs = apps.recipe_refs(install)
    if refs and not install.get("url"):
        package = refs[0].partition(":")[2]
        rest = [arg for arg in map(str, install.get("args") or []) if not arg.startswith("-") and not _PLACEHOLDER.search(arg)
                and re.sub(r"(?<=.)[@=].*$", "", arg).lower() != package]
        keys.append("package:" + refs[0] + "".join(" " + arg for arg in rest))
    named = sorted(words(name) - _FILLER)
    if repository(source_url) and named:
        keys.append("repo:" + repository(source_url) + "#" + " ".join(named) + ("@hosted" if install.get("url") else "@local"))
    return keys


def near_identical(one: dict, other: dict) -> bool:
    """Two MCP listings by the same owner, under the same name, run the same way (hosted or here), whose
    descriptions share nearly every word. (Package pins and skills have their own identities.)"""
    if (one["kind"] != "mcp" or other["kind"] != "mcp" or not one["publisher"]
            or one["publisher"].casefold() != other["publisher"].casefold()
            or words(one["name"]) - _FILLER != words(other["name"]) - _FILLER
            or one["canonical_identity"].startswith("mcp:endpoint:") != other["canonical_identity"].startswith("mcp:endpoint:")):
        return False
    a, b = words(one["description"]), words(other["description"])
    return bool(a | b) and len(a & b) / len(a | b) >= NEAR_IDENTICAL


def finish(row: dict) -> dict:
    """Derive status v2 from lifecycle and blockers."""
    row.update(status(row["kind"], row["lifecycle"], row["blockers"]))
    if row["app"]:
        row["verified"] = row["verified"] or row["app"]["verified"]
        row["icon"] = row["app"]["icon"] if row["icon"].startswith("letter:") else row["icon"]
        row["has_icon"] = row["has_icon"] or not row["app"]["icon"].startswith("letter:")
    if row["lifecycle"] == "available" and row["next_action"]["kind"] != "none" and upkeep.ended(row):
        row["next_action"]["label"] = "Install anyway"
    return row


def mcp_setup(server: dict, cfg: dict) -> dict:
    """Setup requirements, never secret values or unreviewed executable recipes."""
    from row_bot.integrations import inputs
    from row_bot.mcp_client.auth import McpAuthError, validate_metadata
    auth, source = cfg.get("auth") or {}, cfg.get("source") or {}
    local = cfg.get("transport", "stdio") == "stdio"
    mode = auth.get("mode") if auth.get("mode") in {"oauth", "api_key"} else source.get("auth_mode", "unknown")
    if mode not in {"none", "oauth", "api_key", "unsupported"}:
        mode = "none" if auth.get("mode") == "none" and not auth.get("operation_id") and not source.get("requires_auth") else "unknown"
    # Disconnect records mode=none; it cannot erase a declared account requirement.
    try:
        declared = inputs.check(cfg.get("inputs"))
        # A declared secret is saved like any key: one keychain credential, filled into its templates at use.
        secrets = [{"kind": "input", "name": item["key"], "key": item["key"]} for item in declared if item["secret"]]
        bindings = validate_metadata({"mode": "api_key", "bindings": (auth.get("bindings") if auth.get("mode") == "api_key"
                                      else None) or [*(source.get("auth_bindings") or []), *secrets]})["bindings"]
        if any(binding["kind"] != "input" and (binding["kind"] == "env") != local for binding in bindings):
            raise McpAuthError("invalid_mcp_auth")
    except (McpAuthError, inputs.InputError):
        declared, bindings, mode = [], [], "unsupported"
    if any(item["secret"] for item in declared):
        # A declared secret is kept as a key, whatever the source called its sign-in (a plugin's mcp.json says
        # nothing). A sign-in's tokens would replace that key in the one credential: not supported together.
        # One it can do without (a Redis with no password) is offered, never waited for.
        needed = any(item["secret"] and item["required"] for item in declared)
        mode = "unsupported" if mode == "oauth" else "api_key" if mode in {"unknown", "none"} and needed else mode
    if not local and mode in {"oauth", "unknown"} and not cfg.get("headers") and apps.cannot_sign_in(str(cfg.get("url") or "")):
        mode = "unsupported"  # Said before anything starts; a key or header of the person's own still connects.
    destination = "Local process"
    if not local:
        try:
            # The person's own choice (a region, a tenant) once made; before that "*.example.com", never a template.
            chosen = cfg.get("input_values") or {}
            address = _PLACEHOLDER.sub(lambda found: str(chosen.get(found.group(0)[1:-1]) or "*"), str(cfg.get("url", "")))
            url = urlsplit(address)  # Never its path: a link's path can hold a key.
            destination = f"{url.scheme}://{url.hostname or ''}" + (f":{url.port}" if url.port else "")
            if url.hostname == "*":  # A choice between whole hosts, not made yet: each vendor domain it can be.
                destination = f"{url.scheme}://" + " or ".join(inputs.domains(cfg))
        except ValueError:
            destination = "Invalid connection destination"
    return {"auth_mode": mode, "execution": "local" if local else "hosted", "destination": destination[:2048],
        "bindings": bindings, "credential_configured": bool(auth.get("credential_ref")), "inputs": declared,
        "inputs_missing": inputs.missing(cfg), "catalog_accepted": isinstance((cfg.get("tools") or {}).get("catalog"), dict),
        "requirements": list(server.get("requirements") or []),
        "package_required": local and _locked_package(cfg) and not cfg.get("managed_launch")}


def _locked_package(cfg: dict) -> bool:
    """Whether its launch needs a reviewed package: an npx recipe (as before), or any package a catalog
    recipe runs (its minimal environment is what makes the runtime use the reviewed folder). A connection
    the person wrote themselves that runs uvx or docker keeps running as they wrote it."""
    from row_bot.mcp_client.packages import kind
    found = kind(cfg)
    return found == "npm" or (found is not None and cfg.get("environment_mode") == "minimal")


def checking(progress: tuple[int, int]) -> str:
    """What an app does while its files are checked, with how far it is once that is known."""
    done, total = progress
    return "Checking its files before it starts" + (f" ({done:,} of {total:,})" if total else "")


def mcp_blockers(setup: dict, runtime: dict, *, enabled: bool) -> list[dict]:
    """What stands between a saved MCP connection and use, from typed facts only."""
    found = []
    state = runtime.get("status")
    if setup["auth_mode"] == "unsupported":
        found.append(blocker("auth_unsupported"))
    elif setup["auth_mode"] in {"oauth", "api_key"} and not setup["credential_configured"]:
        from row_bot.integrations import inputs
        secret = [item for item in setup["inputs"] if item["secret"] and item["required"]]
        address = len(secret) == len(setup["bindings"]) and any(map(inputs.an_address, secret))
        found.append(blocker("sign_in_required" if setup["auth_mode"] == "oauth" else
                             "inputs_required" if address else "key_required"))
    elif setup["credential_configured"] and state in _FAILED | {"disconnected"} and runtime.get("sign_in_failed"):
        found.append(blocker("key_refused" if setup["auth_mode"] == "api_key" else "expired"))
    if setup.get("inputs_missing") and not any(b["code"] == "inputs_required" for b in found):
        found.append(blocker("inputs_required"))
    if state == "connecting" and runtime.get("checking") is not None:
        found.append(blocker("checking_files", checking(runtime["checking"])))
    problem = START_PROBLEMS.get(runtime.get("start_problem") or "", "")
    if not enabled and setup["catalog_accepted"] and state != "cleanup_incomplete":
        pass  # Turned off: how its last connection ended is over. Turning it on connects again, and says so if it can't.
    elif state == "error" and runtime.get("tools_changed"):
        found.append(blocker("tools_changed", _tools_changed(runtime["tools_changed"])))
    elif state in {"failed", "stopped"} and runtime.get("reconnects"):
        found.append(blocker("connection_lost"))  # Nothing to act on: chats go on offering it.
    elif state in _FAILED and not runtime.get("sign_in_failed"):
        found.append(blocker("cleanup_incomplete") if state == "cleanup_incomplete" else
                     blocker({"files_changed": "connection_failed", "settings_left_out": "connection_failed",
                              "check_stopped": "start_stopped"}.get(runtime["start_problem"], "start_failed") if problem else "connection_failed", problem))
    if state == "dependency_missing" or any(not r["available"] for r in setup["requirements"]):
        found.append(blocker("missing_runtime"))
    if setup["package_required"]:
        found.append(blocker("package_preparation"))
    if not setup["catalog_accepted"]:
        found.append(blocker("tools_not_accepted"))
    elif enabled and state != "connected" and not found:
        # Under way by itself, as when Row-Bot opens: nothing to finish, and nothing to do but wait.
        found.append(blocker("connecting" if state == "connecting" else "not_connected"))
    return found


def _tools_changed(counts: dict) -> str:
    """Why a connected app waits for review: its tools changed since they were accepted (B349)."""
    words = {"added": "new", "changed": "changed", "removed": "removed"}
    parts = [f"{counts[key]} {word}" for key, word in words.items() if counts.get(key)]
    return f"Its tools changed since you set it up ({', '.join(parts)}). Review them to keep using it."


def _requirements(cfg: dict) -> list[dict]:
    from row_bot.application.capability_configuration_controls import requirement_summaries
    return list(requirement_summaries(cfg))


def _record_refs(source: dict) -> list[str]:
    """What names the app of the catalog record a connection says it was added from."""
    if source.get("marketplace") == "official":  # The Registry checks who owns a namespace, not where a record points.
        return apps.registry_refs(str(source.get("registry_name") or ""))
    return ["curated:" + str(source["id"]).lower()] if source.get("marketplace") == "curated" and source.get("id") else []


def _at_its_record(cfg: dict) -> bool:
    """Whether a connection still reaches, or runs, what the catalog record it says it was added from does. Its saved
    word for that record is only text: an edited address, or an edited record, is no longer that app's. The record may
    have moved since; an address the directory gives the same app is as good."""
    from row_bot.integrations import index
    from row_bot.mcp_client import marketplace
    source = cfg.get("source") or {}
    app = apps.match(_record_refs(source))
    if app is not None and app in (apps.match(apps.recipe_refs(cfg)), (apps.way_of({**cfg, "source": {}}) or (None,))[0]):
        return True
    if source.get("marketplace") == "official":
        try:
            record = index.record(str(source.get("registry_name") or ""))
        except index.UNREADABLE:
            record = None  # The local copy of the Registry can't be read: what it says is unknown.
    else:
        name = str(source.get("id") or "").lower()
        record = next((entry for entry in marketplace.CURATED_STARTER_CATALOG if entry.id.lower() == name), None)
    install = (record.install if record else None) or {}
    if cfg.get("url") or install.get("url"):
        return cfg.get("url") == install.get("url")
    if cfg.get("bundle") or install.get("bundle"):  # A bundle is the record's by its file, checksum included.
        one, other = ([(given.get("bundle") or {}).get(key) for key in ("url", "sha256")] for given in (cfg, install))
        return all(one) and one == other and any("{bundle}/" in str(part) for part in (cfg.get("command"), *(cfg.get("args") or [])))
    runs = apps.recipe_refs(cfg)
    return bool(runs) and runs == apps.recipe_refs(install)


def _in_use(cfg: dict) -> dict:
    """A connection with only the address it reaches or the command it runs: the other, if one is saved too, is
    never used, so it says nothing about what the connection is."""
    from row_bot.mcp_client import config
    local = config._normalize_transport(cfg.get("transport") or ("streamable_http" if cfg.get("url") else "stdio")) == "stdio"
    return {key: item for key, item in cfg.items() if key not in ({"url"} if local else {"command", "args", "bundle"})}


def _mcp_refs(cfg: dict) -> list[str]:
    """What says which app a connection is: its own address or package, and the catalog record it was added from
    while it is still at that record's address."""
    named = _record_refs(cfg.get("source") or {})
    if named and named[0].startswith("registry:") and apps.match(named) is None:
        return named  # Another publisher's record at a vendor's address isn't the vendor's.
    if named and (named[0].startswith("curated:") and apps.customers_own(cfg) or not _at_its_record(cfg)):
        named = []
    return named if named and named[0].startswith("registry:") else [*named, *apps.recipe_refs(cfg)]


def _host(cfg: dict) -> str:
    try:
        return (urlsplit(str(cfg.get("url") or "")).hostname or "").lower()
    except ValueError:
        return ""


def _own_name(name: str, cfg: dict, title: str, taken: set[str]) -> str:
    """What a connection added by link is called when no directory app has its address: the name its server
    gives itself, and its address only as a last resort. A name the person gave is kept, and so is the
    address where the server's name says an app it isn't, or another connection's."""
    if name.lower() != _host(cfg) or not title or apps.plain(title) in taken or apps.says_an_app(title):
        return name
    return title


def _fingerprint() -> tuple:
    """Changes whenever an owner's stored state changes; cheap to compute."""
    from row_bot import skills
    from row_bot.data_paths import get_row_bot_data_dir
    from row_bot.integrations import index
    from row_bot.mcp_client import config
    from row_bot.application.plugin_commands import _failed_to_load
    from row_bot.skills_hub.provenance import lockfile_path
    root = get_row_bot_data_dir(create=False)

    def digest(path) -> str:
        try:
            return hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return ""
    packages = []
    try:
        with os.scandir(root / "installed_plugins") as stream:
            packages = sorted((e.name, e.stat(follow_symlinks=False).st_mtime_ns) for e in stream)
    except OSError:
        pass
    return (str(root), skills._client_library_fingerprint(), digest(config.CONFIG_PATH), digest(root / "plugin_state.json"),
            digest(lockfile_path(create=False)), digest(root / "marketplace_cache.json"),
            digest(index.pointer_file()), tuple(packages),  # Which address a Registry record gives.
            tuple(sorted(_failed_to_load())))


def _static(validate: Callable[[], None]) -> tuple[list[dict], list[dict]]:
    """Owner facts that change only when owners publish; reused between reads."""
    from row_bot import skills
    from row_bot.application import plugin_commands
    from row_bot.integrations.sources import added_featured_skill, featured_attribution, skill_app
    from row_bot.mcp_client import config
    from row_bot.skills_hub.provenance import load_records
    rows, errors = [], []
    try:
        snapshot = skills.read_client_skills()
        records = load_records()
        for item in snapshot["items"].values():
            skill = item["skill"]
            if skills.is_tool_guide(skill) or skill.source == "plugin":
                continue
            record = records.get(skill.name)
            blocked = str((record.metadata if record else {}).get("source_blocked") or "")[:512]
            available = snapshot["enabled"].get(skill.name, False)
            # Added from a featured skill made for an app: it says which app it works with, as its card did.
            refs = [record.install_ref, str(record.metadata.get("hub_entry_ref") or "")] if record else []
            app = skill_app(refs) if record else None
            # Reviewed in the catalog (a featured skill) stays Reviewed, by its publisher, once added (G29).
            featured = added_featured_skill(refs) if record else None
            rows.append(entry("skill", skill.name, skill.display_name, description=skill.description[:2048],
                source=record.source if record else skill.source, version=str(getattr(skill, "version", "") or "")[:128],
                revision=item.get("revision", ""), enabled=available, lifecycle="installed" if available else "off",
                blockers=[blocker("source_blocked", blocked)] if blocked else [], app=app,
                **({"attributions": [featured_attribution(featured)], "publisher": featured["publisher"]} if featured else {})))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        errors.append({"source": "skills", "status": "error", "message": "Row-Bot couldn't read your skills, so they aren't listed.", "fetched_at": None})
    try:
        for plugin in plugin_commands.read_integration_packages(validate=validate):
            if plugin["installed"] or plugin.get("retained"):
                rows.append(_package(plugin, validate))
    except (OSError, ValueError, KeyError, TypeError):
        errors.append({"source": "plugins", "status": "error", "message": "Row-Bot couldn't read your packages, so they aren't listed.", "fetched_at": None})
    try:
        from row_bot.application.capability_configuration_controls import _revision, _server_id
        saved = config.read_saved_configuration()
        named = {apps.plain(name) for name in saved.document.get("servers", {})}
        for name, cfg in saved.document.get("servers", {}).items():
            source = cfg.get("source") or {}
            origin = str(source.get("marketplace") or "custom")[:80]
            if origin == "curated" and not _at_its_record(_in_use(cfg)):
                origin = "custom"  # Reviewed is the recipe, not wherever this connection goes now.
            rows.append(entry("mcp", _server_id(name), name, source=origin,
                description="Tools from an external MCP server.", enabled=cfg.get("enabled") is True, revision=_revision(saved),
                target={"kind": "standalone"}, source_url=public_url(source.get("url")),
                app=identity(cfg), upkeep=upkeep.saved(cfg),
                _mcp={"name": name, "cfg": cfg, "active": saved.document.get("enabled") is True, "taken": named}))
    except (OSError, ValueError, KeyError, TypeError):
        errors.append({"source": "mcp", "status": "error", "message": "Row-Bot couldn't read your connections, so they aren't listed.", "fetched_at": None})
    return rows, errors


def identity(cfg: dict) -> dict | None:
    """The small public identity of the directory app a connection is; None for any other. Only an address the
    directory lists (each region is one) or a reviewed reference makes it that app: another host of the vendor's
    domain may be any customer's ("x.execute-api.us-east-1.api.aws"). Where each customer has a host of their own,
    only the reviewed template, path included, is the vendor's."""
    cfg = _in_use(cfg)
    if not cfg.get("url") and not cfg.get("command"):
        return None
    refs, reviewed = _mcp_refs(cfg), apps.way_of(cfg)
    app = apps.match(refs) or (reviewed[0] if reviewed else None)
    if app is None:
        return None
    if reviewed and reviewed[1].made_by:  # Known, but someone else's: whatever record it says it was added from.
        return app.ref()
    return app.ref(verified=bool(reviewed and reviewed[0] == app) or apps.verified(app, [ref for ref in refs if "{" not in ref]))


def _app(refs: list[str]) -> dict | None:
    app = apps.match(refs)
    return app.ref(verified=apps.verified(app, refs)) if app else None


def _package(plugin: dict, validate: Callable[[], None]) -> dict:
    from row_bot.application.capability_configuration_controls import read_mcp_configuration
    from row_bot.mcp_client import config
    from row_bot.plugins.mcp import PluginAppEntryError
    from row_bot.plugins.state import get_mcp_child_overrides
    identity = "plugin:" + plugin["plugin_id"]
    app = _app(apps.repository_refs(plugin.get("source_identity", "")))
    blockers = []
    for item in plugin.get("diagnostics", [])[:16]:
        code = {"source": "source_removed", "unreadable": "package_unreadable"}.get(str(item.get("component")), "diagnostic")
        blockers.append(blocker(code, str(item.get("message", item.get("reason", "Unsupported component")))))
    if plugin.get("capabilities", {}).get("enable", {}).get("code") == "package_source_removed":
        blockers.append(blocker("source_removed"))
    if plugin.get("publication_pending"):
        blockers.append(blocker("change_unconfirmed", "Check the interrupted package operation before making another change."))
    if any(item["code"] == "package_unreadable" for item in blockers):
        pass  # It says what to do; "failed to load" would add nothing.
    elif plugin.get("health") in {"failed", "error", "load_failed"}:
        blockers.append(blocker("package_failed"))
    elif plugin["installed"] and (not plugin.get("setup_complete") or plugin.get("health") != "passed"):
        blockers.append(blocker("package_setup"))
    children = []
    for child in plugin["children"]:
        row = entry(child["kind"], child["owner_ref"], child["name"], parent_id=identity, source="package", app=app,
            id=identity + ":" + child["kind"] + ":" + child["owner_ref"], enabled=plugin["enabled"],
            lifecycle="installed" if plugin["enabled"] else "off", required=child.get("optional") is not True)
        if child["kind"] == "mcp":
            target = {"kind": "plugin", "plugin_id": plugin["plugin_id"], "server_key": child["server_key"]}
            row.update(target=target)
            try:
                saved = config.read_saved_configuration(target)
                name, cfg = next(iter(saved.document["servers"].items()))
                revision = read_mcp_configuration(validate=validate, target=target).revision or ""
                excluded = get_mcp_child_overrides(plugin["plugin_id"], child["server_key"]).get("enabled") is False
                row.update(revision=revision, enabled=plugin["enabled"] and cfg.get("enabled") is True, upkeep=upkeep.saved(cfg),
                    _mcp={"name": name, "cfg": cfg, "active": plugin["enabled"], "excluded": excluded})
            except PluginAppEntryError:
                row.update(blockers=[blocker("included_attention", "Its entry in this package is badly written, so Row-Bot "
                                             "left it out. The package's publisher needs to fix it.")])
            except (OSError, ValueError, KeyError, TypeError, StopIteration):
                row.update(blockers=[blocker("included_attention", "This included connection is unavailable. Review its setup.")])
        children.append(row)
    return entry("plugin", plugin["plugin_id"], plugin["name"], description=plugin["description"][:2048],
        source="portable" if plugin["package_format"] != "row-bot-v2" else "native", publisher=plugin.get("publisher", "")[:160],
        license=plugin.get("license", "")[:256], source_url=public_url(plugin.get("source_url")), version=plugin["version"][:128],
        pin=plugin.get("pin", ""), enabled=plugin["enabled"], installed=plugin["installed"], revision=plugin.get("manifest_revision") or "",
        compatibility="partial" if plugin.get("diagnostics") else "supported", children=children, app=app,
        canonical_identity="plugin:" + str(plugin.get("source_identity", "")) + "@" + str(plugin.get("pin", "")),
        lifecycle="data_retained" if plugin.get("retained") else "installed" if plugin["enabled"] else "off", blockers=blockers)


def _index(validate: Callable[[], None]) -> tuple[dict, list[dict]]:
    key = _fingerprint()
    with _LOCK:
        if _INDEX.get("key") == key:
            return _INDEX["rows"], _INDEX["errors"]
    rows, errors = _static(validate)
    indexed = {row["id"]: row for row in rows}
    with _LOCK:
        _INDEX.update(key=key, rows=indexed, errors=errors)
    return indexed, errors


def _pending_targets(row: dict) -> list[str]:
    from row_bot.mcp_client import targets
    if row["kind"] == "skill":
        return ["settings:skill:" + row["owner_ref"]]
    if row["kind"] == "plugin":
        return ["settings:plugin:lifecycle:" + row["owner_ref"]]
    return [targets.admission_target(targets.normalize(row["target"])), "settings:mcp-runtime:" + row["owner_ref"]]


def reconcile_command(owner_id: str, command_id: str, kind: str, validate: Callable[[], None], *,
                      explicit: bool = False) -> dict:
    """Observe one unfinished owner command and settle it when its outcome is proven.
    Only an ``explicit`` check also settles a skill command whose outcome stays unknown."""
    from row_bot.runtime import admissions
    if kind == "plugin":
        from row_bot.application.client_plugin_lifecycle import reconcile_plugin_operation
        return reconcile_plugin_operation(owner_id=owner_id, command_id=command_id, validate=validate)
    if kind == "skill":
        from row_bot.application.client_skill_hub import reconcile_skill_hub_operation
        return reconcile_skill_hub_operation(owner_id=owner_id, command_id=command_id, validate=validate,
                                             proven_only=not explicit)
    metadata = admissions.read_command_metadata(owner_id, command_id) or {}
    if metadata.get("type") == "mcp.runtime.control":
        from row_bot.application.capability_runtime_controls import reconcile_mcp_runtime_operation
        return reconcile_mcp_runtime_operation(owner_id=owner_id, command_id=command_id, validate=validate)
    if str(metadata.get("type", "")).startswith("mcp.auth."):
        from row_bot.application.client_mcp_auth import _settle_recovered, auth_status, cancel_auth
        result = auth_status(owner_id=owner_id, command_id=command_id, validate=validate)
        if result["state"] in {"starting", "waiting"}:
            return {"command_id": command_id, "settled": False, "running": True, "message": result["message"]}
        if explicit and result["state"] == "expired":
            # A sign-in a restart interrupted (or one left past its time) can never finish: Retry ends it, as its
            # own message asks (or its app connecting does). Nothing was saved and nothing is sent again.
            result = cancel_auth(owner_id=owner_id, command_id=command_id, validate=validate)
        else:
            _settle_recovered(owner_id, command_id, result)
        return {"command_id": command_id, "settled": result["state"] in {"signed_in", "disconnected", "cancelled"},
                "message": result["message"]}
    if str(metadata.get("type", "")).startswith("integrations.plan"):
        from row_bot.integrations import plans
        plan = plans.read_plan(plans.Context(owner_id, owner_id, validate), command_id)
        return {"command_id": command_id, "settled": plan["state"] not in {"running", "uncertain"}, "message": ""}
    from row_bot.application.capability_configuration_controls import reconcile_mcp_configuration_operation
    return reconcile_mcp_configuration_operation(owner_id=owner_id, command_id=command_id, validate=validate)


def command_kind(command_type: str) -> str:
    """Which owner settles an admitted command."""
    return "plugin" if command_type.startswith("plugin.lifecycle.") else "skill" if command_type.startswith("skill.hub.") else "mcp"


def own(command_owner: str, owner_id: str, mcp_owner_id: str) -> bool:
    """Whether a command is the caller's: their own, or one a signed-in device of theirs started before every
    device became the same owner (5.1 named those ``<instance>:device:<id>``; B338)."""
    return command_owner == owner_id or command_owner.startswith(mcp_owner_id + ":device:")


def settle(row: dict, owner_id: str, mcp_owner_id: str, validate: Callable[[], None]) -> None:
    """Check one item's unfinished changes again because the person asked. Each settles only when its
    owner proves how it ended; nothing is sent again. Only the caller's own commands (and this
    instance's connection changes) are checked."""
    pending = _unfinished()
    for target in _pending_targets(row):
        for command in pending.get(target, []):
            kind = command_kind(command["type"])
            if not own(command["owner_id"], owner_id, mcp_owner_id) and not (
                    kind == "mcp" and command["owner_id"] == mcp_owner_id):
                continue
            try:
                reconcile_command(command["owner_id"], command["command_id"], kind, validate, explicit=True)
            except Exception as error:  # Still running: it settles by itself.
                if getattr(error, "code", str(error)) not in {"operation_pending", "skill_install_pending"}:
                    raise
    invalidate()


def supersede(target: dict | None, server_id: str, owner_id: str, mcp_owner_id: str, validate: Callable[[], None]) -> None:
    """This connection was just set up again and works: its earlier changes that never confirmed how they ended
    are over, so none is shown beside it. One still running, and any other app's, stays as it is."""
    from row_bot.mcp_client import targets
    from row_bot.runtime import admissions
    pending = _unfinished()
    shared = targets.admission_target(targets.normalize(target))
    for place in (shared, "settings:mcp-runtime:" + server_id):
        for command in pending.get(place, []):
            kind, owner, command_id = command_kind(command["type"]), command["owner_id"], command["command_id"]
            if kind != "mcp" or not (owner == mcp_owner_id or own(owner, owner_id, mcp_owner_id)):
                continue
            about = _servers_of(command)
            if place == shared and about is not None and server_id not in about:
                continue
            try:
                checked = reconcile_command(owner, command_id, kind, validate, explicit=True)
            except Exception:  # Not one this can judge: it stays, and the next read says so.
                continue
            if (not checked["settled"] and not checked.get("running") and command["type"] in _SAVES
                    and not admissions.being_run(owner, command_id)):
                # A save that never confirmed itself; the settings saved since then are what the app runs on.
                admissions.close_leftovers(place)  # One stopped half-way is put back first.
                admissions.reject_command(owner, command["key"], "change_superseded")


_SAVES = ("mcp.configuration.save", "mcp.configuration.control", "mcp.catalog.accept", "mcp.package.prepare")


def _servers_of(command: dict) -> list[str] | None:
    """The connections an unfinished change is about, from its own receipt; None when it doesn't say."""
    from row_bot.runtime import admissions
    receipt = admissions.read_command_receipt(command["owner_id"], command["command_id"]) or {}
    signing, saving = receipt.get("_mcp_auth"), receipt.get("_mcp_configuration")
    if isinstance(signing, dict) and signing.get("server_id"):
        return [str(signing["server_id"])]
    if isinstance(saving, dict) and isinstance(saving.get("server_ids"), list) and saving["server_ids"]:
        return [str(value) for value in saving["server_ids"]]
    return None


def holding(target: dict | None, server_id: str = "") -> dict | None:
    """The other connection whose unfinished setup or sign-in keeps the shared settings: its item and name.
    None when nothing says which, or it isn't one of the installed items (yet)."""
    from row_bot.mcp_client import targets
    place = targets.admission_target(targets.normalize(target))
    about = {ref for command in _unfinished().get(place, []) for ref in _servers_of(command) or []} - {server_id}
    if not about:
        return None
    row = next((r for r in inventory()[0] if r["kind"] == "mcp" and r["owner_ref"] in about), None)
    return row and {"item_id": row["id"], "name": str((row.get("app") or {}).get("name") or row["name"])[:128]}


def _unfinished() -> dict:
    """Unfinished owner commands by admission target, read once per listing."""
    from row_bot.runtime import admissions
    try:
        pending = admissions.read_unfinished_commands(prefixes=("settings:mcp", "settings:skill:", "settings:plugin:lifecycle:"))
    except admissions.AdmissionError:
        return {"overflow": True}
    by_target: dict = {"overflow": pending["overflow"], "settled": {}, "about": {}}
    for command in pending["items"]:
        by_target.setdefault(command["target"], []).append(command)
    return by_target


def _reconcile(row: dict, validate: Callable[[], None], pending: dict, *, connected: bool = False) -> list[dict]:
    """Unfinished changes on this item: settled when proven, otherwise one blocker. ``connected``: its connection
    works right now, which also ends a sign-in to it that can never finish."""
    if pending.get("overflow"):
        return [blocker("change_unconfirmed")]
    found = []
    for target in _pending_targets(row):
        for command in pending.get(target, []):
            kind = command_kind(command["type"])
            if kind == "plugin":
                # Settling package operations stays with the local owner's explicit recovery.
                found.append(blocker("change_unconfirmed"))
                continue
            if target == "settings:mcp":
                # Every connection's settings are one file: a change to another connection isn't this one's, also
                # when that one isn't there (Row-Bot closed while adding it).
                if command["command_id"] not in pending["about"]:
                    pending["about"][command["command_id"]] = _servers_of(command)
                about = pending["about"][command["command_id"]]
                if about is not None and row["owner_ref"] not in about:
                    continue
            settled = pending["settled"].get(command["command_id"])
            if command["command_id"] not in pending["settled"]:
                try:
                    checked = reconcile_command(command["owner_id"], command["command_id"], kind, validate,
                                                explicit=connected and command["type"] == "mcp.auth.start")
                    settled = None if checked.get("running") else checked["settled"]
                except Exception as error:  # An owner still running reports itself busy.
                    settled = None if getattr(error, "code", str(error)) in {"operation_pending", "skill_install_pending"} else False
                pending["settled"][command["command_id"]] = settled
            if settled is None:
                found.append(blocker("change_in_progress"))
            elif not settled:
                found.append(blocker("configuration_recovery" if target == "settings:mcp" else "change_unconfirmed"))
    return found[:1]


def _live(row: dict, statuses: dict, validate: Callable[[], None], pending: dict) -> dict:
    """Apply live runtime state, requirements and unfinished changes to static facts."""
    from row_bot.mcp_client.safety import server_title
    row = copy.deepcopy(row)
    private = row.pop("_mcp", None)
    if private is not None:
        cfg, excluded = private["cfg"], private.get("excluded", False)
        runtime = statuses.get(private["name"], {})
        setup = mcp_setup({"requirements": _requirements(cfg)}, cfg)
        enabled = cfg.get("enabled") is True and private["active"] and not excluded
        # A connection someone deliberately switched off is off, not unfinished.
        row["blockers"] = row["blockers"] + ([] if excluded else mcp_blockers(setup, runtime, enabled=enabled))
        row.update(setup=setup, account_label=str((cfg.get("auth") or {}).get("label", ""))[:128],
                   lifecycle="installed" if enabled else "off", server=private["name"])  # Where its chat tools come from.
        if row["app"] is None and row["parent_id"] is None:
            # As accepted with its tools: a later connection never renames it. Until then, as it says now.
            title = (server_title((cfg.get("tools") or {}).get("server_title")) if setup["catalog_accepted"]
                     else runtime.get("title", ""))
            row["name"] = _own_name(private["name"], cfg, title, private.get("taken", set()))
            row["icon"] = apps.letter(row["name"])
            if row["name"] != private["name"]:
                row["description"] = f"A server at {_host(cfg)}, which gives itself this name."
    if row["parent_id"] is None:
        codes = {b["code"] for b in row["blockers"]}
        connected = private is not None and enabled and runtime.get("status") == "connected" and bool(runtime.get("tool_count"))
        row["blockers"] = [b for b in _reconcile(row, validate, pending, connected=connected)
                           if b["code"] not in codes] + row["blockers"]
    row["children"] = [_live(child, statuses, validate, pending) for child in row["children"]]
    for child in row["children"]:
        reasons = [b["message"] for b in child["blockers"] if b["message"]][:16]
        clear = not any(b["severity"] == "blocking" for b in child["blockers"])
        # A switched-off package's included items are off with it, not broken.
        if clear and (child["lifecycle"] == "installed" or (row["lifecycle"] == "off" and child["lifecycle"] == "off"
                                                             and (child["kind"] == "skill" or not reasons))):
            continue
        required = child.get("required", True)
        message = child["name"] + (": " if required else " (optional): ") + (" ".join(reasons) or "Turn on this included capability.")
        code = "included" if not required else "included_attention" if child["readiness"] == "attention" else "included_needs_setup"
        row["blockers"].append(blocker(code, message, subject=child["name"]))
    return finish(row)


def _statuses(rows: list[dict]) -> dict:
    import sys
    runtime = sys.modules.get("row_bot.mcp_client.runtime")
    names = [r["_mcp"]["name"] for row in rows for r in [row, *row["children"]] if r.get("_mcp")]
    found = {}
    for start in range(0, len(names) if runtime is not None else 0, 50):
        found.update(runtime.get_passive_server_statuses(tuple(names[start:start + 50])))
    return found


def inventory(validate: Callable[[], None] = lambda: None) -> tuple[list[dict], list[dict]]:
    """Every installed item with status v2; static facts come from the index."""
    validate()
    indexed, errors = _index(validate)
    rows = list(indexed.values())
    statuses, pending = _statuses(rows), _unfinished()
    result = [_live(row, statuses, validate, pending) for row in rows]
    validate()
    return result, copy.deepcopy(errors)


def read(item_id: str, validate: Callable[[], None] = lambda: None) -> dict | None:
    """One installed item (or an included child) by id, without rebuilding others."""
    validate()
    indexed, _ = _index(validate)
    parent = indexed.get(item_id) or next((row for row in indexed.values()
        if item_id.startswith(row["id"] + ":") and any(c["id"] == item_id for c in row["children"])), None)
    if parent is None:
        return None
    row = _live(parent, _statuses([parent]), validate, _unfinished())
    validate()
    return row if row["id"] == item_id else next(c for c in row["children"] if c["id"] == item_id)


def invalidate() -> None:
    """Forget the index; the next read rebuilds it from the owners."""
    with _LOCK:
        _INDEX.clear()
