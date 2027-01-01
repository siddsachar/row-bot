"""Install plans: what it takes to make one entry usable, computed and run by the server.

A plan is a list of typed steps. Every step type is part of the contract now; a
step the owners cannot perform yet is ``unsupported`` with its reason, and such
a plan cannot start. Starting needs the consent token issued with the plan,
bound to its digest, so nothing runs before consent and a changed plan needs a
new one.

The runner drives the existing owner commands, whose admissions, idempotency
keys and revision checks are unchanged. Each owner command is recorded before it
is sent, so running a step again re-sends that same command and the owner can
only replay or reconcile it. A new command is sent only with a review computed
in the same run from the consented plan.

A plan pauses only for a browser sign-in, a missing input, access to newly
discovered tools, a changed plan, or ``resume`` (a background owner step has
finished, or a step stopped before sending anything). Reading a plan observes
owner receipts; it never sends a command. Over HTTP a plan runs in the
background and reports each step as it goes; a pause left for ``EXPIRES``
seconds expires, keeping what was done.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
import copy
import hashlib
import ipaddress
import json
import logging
import re
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from row_bot.application.live_updates import publish as _publish_live
from row_bot.hosting import on_server, where_row_bot_runs
from row_bot.integrations import apps, facts, inputs, permissions, presets, safe, sources, upkeep
from row_bot.integrations.safe import public_url as public_link
from row_bot.mcp_client.safety import saved_schema_digest

logger = logging.getLogger(__name__)
_LOCK = threading.RLock()  # Guards the sets below; held only briefly.
_PLAN_LOCKS: dict[str, threading.RLock] = {}
_RUNNING: set[str] = set()
_CANCELLED: set[str] = set()
_STOP_WAIT = 8.0  # Seconds a Stop waits for the step under way to end.
# What a server that failed to start wrote, by plan: (step id, masked lines). Only in memory, never in a plan's
# record, and shown only to the owner at this computer (F22).
_LOGS: dict[str, tuple[str, list[str]]] = {}
EXPIRES = 30 * 60
INTENTS = ("connect", "add", "turn_on", "fix", "access", "settings", "sign_in", "turn_off", "remove", "update", "switch")
_KEEPS_STATE = ("settings", "sign_in")  # Changes how it connects, then checks it again: never turns anything on.
_DONE = {"turn_off": "Turned off.", "remove": "Removed.", "update": "Updated."}
_MESSAGES = {
    "plan_changed": "Something changed since you agreed. Review it again.",
    "plan_cancelled": "Stopped. Anything already done is kept.",
    "plan_expired": "This setup waited too long, so Row-Bot stopped it. Anything already done is kept.",
    "sign_in_expired": "The sign-in wasn't finished in time. Anything already done is kept.",
    "revision_conflict": "The settings changed while setting up. Start again.",
    "mcp_connection_failed": "The connection test failed. Check the details and try again.",
    "change_unconfirmed": "Row-Bot couldn't confirm your last change. Retry to check it again.",
    "mcp_configuration_recovery_required": "Another app is still being set up or signed in to. Finish or stop that, "
                                           "then try again.",
    "service_timeout": "A service this step checks didn't answer in time. Try again in a moment.",
    "skill_preview_expired": "The skill check expired. Start again.",
    "package_preview_expired": "The package check expired. Start again.",
    "tools_unreadable": "Row-Bot couldn't read the list of what this app can do, so it can't ask you about it. "
                        "Retry; if it happens again, the app's list is larger or differently shaped than Row-Bot accepts.",
}
# What a step was doing, for a failure no message above explains: it says what failed, never only that
# something did (B398).
_DOING = {"consent": "add {name}", "inputs": "save {name}'s settings", "runtime": "prepare {name}",
          "local_app_check": "check that {name} is open", "sign_in": "sign in to {name}",
          "allow_changes": "let {name} make changes", "test": "check {name}'s connection",
          "access": "save what {name} can do", "enable": "turn on {name}"}
# Why, in words, for the problems an owner reports that a person can act on.
_WHY = {
    "registry_recipe_changed": "its listing in the MCP Registry changed since you opened it. Start again to see it "
                               "as it is now.",
    "registry_entry_removed": "it's no longer listed in the MCP Registry.",
    "registry_recipe_unsupported": "its listing asks for setup Row-Bot can't do safely.",
    "registry_identity_missing": "its listing doesn't say which server it is.",
    "source_unreachable": "Row-Bot couldn't reach the MCP Registry to check its listing. Check your connection, "
                          "then retry.",
    "mcp_inputs_required": "a setting it needs is empty. Open its settings and fill it in.",
    "input_invalid": "one of its settings isn't a value it accepts. Open its settings and check them.",
}
_UNEXPECTED = "something unexpected went wrong. Retry; if it happens again, Row-Bot's log has the details."
# A package command that ended without confirming its change (A2): what failed. It is never sent again; Try again
# starts a fresh plan, which sends a fresh one.
_UNCONFIRMED = {"plugin.enable": "Couldn't turn on {name}: it didn't start.",
                "plugin.disable": "Couldn't turn off {name}.",
                "plugin.test": "{name}'s check didn't finish."}


def _failure(record: dict, step: dict | None, code: object) -> str:
    """A failed step's message when nothing more specific explains it: what failed, and why if known."""
    doing = _DOING.get(step["type"], "finish this step") if step else "finish setting it up"
    return f"Couldn't {doing.format(name=record['name'])}: {_WHY.get(str(code).split(':')[0], _UNEXPECTED)}"


# A Python server built for an older MCP SDK fails at import with one of these (F22).
_OLD_SDK = re.compile(r"\b(ImportError|ModuleNotFoundError|AttributeError)\b")
_CHATS_OFF = "Connected. To use it in chats, turn on Use apps in Apps › Advanced."


class PlanError(ValueError):
    def __init__(self, code: str, message: str = "", log: list[str] | None = None) -> None:
        super().__init__(code)
        self.code, self.message, self.log = code, message, log or []


@dataclass
class Context:
    """Who runs a plan, the request's inputs, and the owner services a route supplies."""
    owner_id: str
    mcp_owner_id: str
    validate: Callable[[], None]
    # Where a sign-in's browser returns by itself: this computer's loopback address for the desktop app here;
    # for another device (``remote``), Row-Bot's one public HTTPS address, or "" without one.
    redirect_uri: str = ""
    remote: bool = False  # The request came from another device: a phone, a remote browser, a paired computer.
    runtimes: Any = None
    read_policy: Callable[[str], dict] | None = None
    inputs: dict = field(default_factory=dict)
    tools_digest: str = ""
    review_digest: str = ""  # What the person reviewed in place (a package lock): a step continues only on it.


def _now() -> float:
    return time.time()


def _step(kind: str, state: str = "pending", title: str = "", message: str = "", **detail) -> dict:
    return {"id": kind, "type": kind, "state": state, "title": title, "message": message[:512], **detail}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


# --- Plan computation --------------------------------------------------------

def _before(cfg: dict, *, accepted: bool, keeps: bool = True) -> dict:
    """A plan's access before its tools are read: what the app may do now, and that it keeps that."""
    tools = cfg.get("tools") or {}
    kept = keeps and _has_access(tools)
    return {"preset": presets.current(tools) if accepted else presets.DEFAULT, "tools": [], "tools_digest": "", "note": "",
            **({"keeps": _keeps(tools)} if kept else {})}


def _has_access(tools: dict) -> bool:
    """Whether the person has already said what this app may do: checking it again asks that of nothing it had."""
    return bool(tools.get("accepted_names") and tools.get("catalog"))


def _keeps(tools: dict, new: list[tuple[dict, str]] = ()) -> str:
    """What an app that keeps its access may do, from its tools as they are, never from a choice; and which of its
    tools are ``new`` or changed, each with what it will do."""
    names = tools["accepted_names"]
    states = {name: presets.actual(tools, name) for name in names}
    now = {"read_only": "Read only", "ask": "Ask before changes", "full": "Full access"}.get(presets.current(tools))
    if now is None:
        free = sum(state in {"use", "first"} and not _looks_up(tools["catalog"].get(name) or {}) for name, state in states.items())
        now = (f"{sum(state != 'off' for state in states.values())} of {len(names)} actions on, {free or 'none'} that "
               f"{'make' if free > 1 else 'makes'} changes without asking")
    said = f"Keeps the access you gave it: {now}."
    if new:
        words = [_words(tool["name"]) for tool, _ in new]
        words = [word if len(word) <= 32 else word[:31] + "…" for word in words]
        listed = ", ".join(words[:3]) + (f" and {len(words) - 3} more" if len(words) > 3 else "")
        said += f" New or changed: {listed}."
        does = {state for tool, state in new if not _looks_up(tool)}
        if does:
            said += (" Those that make changes are off." if does == {"off"} else
                     " Those that make changes need approval, or are off." if "off" in does else " Changes need approval.")
    return said


def _looks_up(tool: dict) -> bool:
    return tool.get("effect") == "read_only" and not presets.spends(tool) and not presets.locked(tool)


def _within(tools: dict, limited: bool) -> str:
    """What new tools of an app that keeps its access start from: they ask before a change, or are off when nothing
    it has may change anything."""
    changes = any(presets.actual(tools, name) != "off" and not _looks_up(tools["catalog"].get(name) or {})
                  for name in tools["accepted_names"])
    return presets.DEFAULT if changes and not limited else "read_only"


def _mcp_steps(row: dict, cfg: dict, intent: str) -> tuple[list[dict], dict, dict]:
    name = (row["app"] or {}).get("name") or row["name"]
    requirements = facts._requirements(cfg)
    setup = facts.mcp_setup({"requirements": requirements}, cfg)
    codes = {b["code"] for b in row.get("blockers", [])}
    signed_in = setup["credential_configured"] and not codes & {"expired", "key_refused"}
    hosted = cfg.get("transport", "stdio") != "stdio"
    app = apps.match(facts._mcp_refs(cfg))
    steps = [_step("consent", title="Before you connect")]
    from row_bot.mcp_client import packages
    package = packages.kind(cfg) if not hosted else None
    for requirement in [] if hosted else requirements:
        if requirement["available"]:
            continue
        supported = requirement["id"] in {"node", "uv"} and requirement["installable"]
        where = (" in Settings › System › Browser and computer use" if requirement["id"] == "playwright-chrome" else "")
        steps.append(_step("runtime", "pending" if supported else "unsupported", f"Get ready to run {name}",
                           f"Row-Bot sets up {requirement['label']} for its own use." if supported
                           else f"Install {requirement['label']}{where}, then try again.",
                           runtime={"id": requirement["id"], "label": requirement["label"]}))
    if setup["package_required"]:
        found = {"npm": ("npm_package", "npm package"), "pypi": ("pypi_package", "Python package"), "oci": ("oci_image", "container image"),
                 "mcpb": ("mcpb", "bundle")}
        steps.append(_step("runtime", title=f"Install what {name} needs",
                           runtime={"id": found[package][0], "label": found[package][1]}))
    for index, step in enumerate(s for s in steps if s["type"] == "runtime"):
        step["id"] = f"runtime{index or ''}"
    fields = _fields(cfg, setup, app)  # After anything to install, so its review comes before any key is typed.
    if intent == "settings":
        # Every declared setting, optional ones too; a saved key is kept unless a new one is typed. Then the
        # connection is checked again, new tools wait for acceptance, and it reconnects only if it was on.
        steps = [steps[0], _step("inputs", title="Change settings", inputs=fields, plain_http=plain_http(cfg, fields)),
                 _step("test", title="Check the connection"),
                 _step("access", title=f"Choose what {name} can do", access=_before(cfg, accepted=True)),
                 _step("enable", title="Save settings")]
        return steps, {"destinations": [], "runs_locally": not hosted, "downloads": [], "access_preset": presets.DEFAULT,
                       "turns_on_mcp": False, "cleanup": False}, {"settings": [f["key"] for f in fields]}
    if fields:
        done = (not (setup["auth_mode"] == "api_key" and not signed_in) and not setup["inputs_missing"]
                and (signed_in or not inputs.places(cfg)))
        if done and not signed_in and any(f["secret"] for f in fields) and (row["lifecycle"] == "available"
                                                                            or intent == "fix" and _unseen(cfg, setup)):
            done = False  # A key it can do without is still offered once, while connecting.
        steps.append(_step("inputs", "done" if done else "pending",
                           "Add your key" if all(f["secret"] and not inputs.an_address(f) for f in fields)
                           else "Add your settings", inputs=fields,
                           plain_http=plain_http(cfg, fields)))
    steps += _local_app_step(app or apps.catalog()[0].get((row["app"] or {}).get("id", "")))
    method = "oauth_client" if (cfg.get("source") or {}).get("oauth_client") == "required" else "oauth_dcr"
    if intent == "sign_in":
        # Asks the service once more, so the person can allow what they didn't: the working sign-in stays until the
        # new one is saved. Tools accepted before stay as they are, and new ones wait for the person.
        steps = [steps[0], _step("sign_in", title="Sign in to " + name, sign_in={"method": method, "authorization_url": None}),
                 _step("test", title="Check the connection"),
                 _step("access", title=f"Choose what {name} can do", access=_before(cfg, accepted=True)),
                 _step("enable", title="Finish signing in")]
        return steps, {"destinations": [], "runs_locally": False, "downloads": [], "access_preset": presets.DEFAULT,
                       "turns_on_mcp": False, "cleanup": False}, {"sign_in": (cfg.get("auth") or {}).get("credential_ref")}
    if setup["auth_mode"] == "oauth":
        steps.append(_step("sign_in", "done" if signed_in else "pending", "Sign in to " + name,
                           sign_in={"method": method, "authorization_url": None}))
    elif setup["auth_mode"] == "unsupported":
        steps.append(_step("sign_in", "unsupported", "Sign in to " + name, "Row-Bot can't sign in to this app yet.",
                           sign_in={"method": method, "authorization_url": None}))
    elif hosted and setup["auth_mode"] == "unknown" and not signed_in:
        # Whether it asks for a sign-in is found out when its connection is first checked.
        asks = bool((cfg.get("source") or {}).get("requires_auth"))
        steps.append(_step("sign_in", "pending" if asks else "skipped", "Sign in to " + name,
                           "" if asks else f"Only if {name} asks you to sign in.",
                           sign_in={"method": method, "authorization_url": None}))
    installed = row["lifecycle"] != "available"
    accepted = setup["catalog_accepted"] and "tools_not_accepted" not in codes
    retest = bool(codes & {"connection_failed", "tools_changed", "expired", "key_refused", "tools_not_accepted",
                           "sign_in_required", "key_required"})
    checked = installed and accepted and not (intent == "fix" and retest)
    steps.append(_step("test", "done" if checked or intent == "access" else "pending", "Check the connection"))
    steps.append(_step("access", "done" if checked and intent != "access" else "pending", f"Choose what {name} can do",
                       access=_before(cfg, accepted=accepted, keeps=intent != "access")))
    steps.append(_step("enable", "pending" if intent == "access" else "done" if row["lifecycle"] == "installed"
                       and row["readiness"] == "ready" else "pending", "Save access" if intent == "access" else "Turn on " + name))
    if intent == "access":  # Saving access changes access only; setup still to do needs its own consent.
        unfinished = any(s["state"] == "pending" for s in steps if s["type"] not in {"consent", "test", "access", "enable"})
        steps = [s for s in steps if s["type"] in {"consent", "test", "access", "enable"}]
        if unfinished:
            steps[2].update(state="unsupported", message=f"Finish setting up {name} first.")
        elif setup["auth_mode"] == "oauth" and (cfg.get("auth") or {}).get("read_only"):
            # Skips itself unless the choice allows changes that its sign-in, made to look things up, can't make.
            steps.insert(1, _step("allow_changes", "pending", f"Allow {name} to make changes",
                                  sign_in={"method": method, "authorization_url": None}))
    # Signed in already, and not set up yet: what to allow was chosen then, so the sheet shows it and offers nothing to tick.
    signed = any(s["type"] == "sign_in" and s["state"] == "done" for s in steps)
    choosing = intent != "access" and setup["auth_mode"] in {"oauth", "unknown"} and not signed
    # Turning a connection on also turns on MCP when it is off, which can wake other connections.
    standalone = row.get("target") in (None, {"kind": "standalone"})
    consent = {"destinations": [setup["destination"]] if hosted else [], "runs_locally": not hosted,
               "downloads": [_DOWNLOADS.get(s["runtime"]["id"], s["runtime"]["label"]) for s in steps
                             if s["type"] == "runtime" and s["state"] == "pending"],
               "access_preset": presets.DEFAULT, "turns_on_mcp": intent != "access" and standalone and not _mcp_on(),
               # Connecting an app is asking to use it: chats can, unless the person later turns that off (B308).
               "turns_on_chats": intent != "access" and standalone and not _chats_on(), "cleanup": False,
               # What its sign-in can allow, in the reviewed way's words: agreed to before signing in.
               "permissions": permissions.offered(cfg) if choosing else [],
               "makes": intent != "access" and not signed and permissions.makes(cfg)}
    if choosing and (cfg.get("auth") or {}).get("mode") == "oauth" and cfg["auth"].get("credential_ref"):
        asked = permissions.asked_reads_only(cfg)
        consent["signed_before"] = {"reads_only": cfg["auth"].get("read_only") is True if asked is None else asked,
                                    "spends": [item["name"] for item in consent["permissions"] if item["name"] in permissions.ticked(cfg)]}
    if setup["package_required"] and any(s["type"] == "runtime" and s["state"] == "pending" for s in steps):
        # Fetched while the package is checked, before its own review: so it is said here, before anything starts.
        if python := packages.python_download(cfg):
            consent["downloads"][-1] += f", and {python}"  # Said with the package that needs it.
    if signed and any(s["type"] == "access" and s["state"] == "pending" for s in steps):
        consent["signed_in"] = {"allowed": (permissions.view(cfg) or {}).get("allowed", [])[:200],
                                "limited": (cfg.get("auth") or {}).get("read_only") is True}
    declaration = {"transport": cfg.get("transport"), "url": cfg.get("url", ""), "command": cfg.get("command", ""),
                   "args": cfg.get("args", []), "headers": sorted(cfg.get("headers") or {}), "env": sorted(cfg.get("env") or {}),
                   "auth": setup["auth_mode"], "bindings": setup["bindings"], "source": cfg.get("source") or {}}
    return steps, consent, declaration


def _local_app_step(app: apps.App | None) -> list[dict]:
    """For an app that works with a desktop app on this computer: check that it is open (a loopback port
    or a process name, never anything off this computer), with "Open it, then check again" until it is."""
    if app is None or not app.local_check:
        return []
    return [_step("local_app_check", title="Open " + app.name,
                  local_app={"label": app.local_app or app.name, "help_url": app.docs_url})]


def local_app_open(check: dict) -> bool:
    """Whether the app is open: something listens on its loopback port, or a process has its exact name."""
    import socket
    if "port" in check:
        try:
            with socket.create_connection(("127.0.0.1", int(check["port"])), timeout=1):
                return True
        except OSError:
            return False
    import psutil
    wanted = str(check.get("process", "")).lower()
    for process in psutil.process_iter(["name"]):
        if str(process.info.get("name") or "").lower().removesuffix(".exe") == wanted:
            return True
    return False


def _local_app(ctx: Context, record: dict, step: dict) -> str:
    app = apps.catalog()[0].get(record.get("app_id", ""))
    if app is None or not app.local_check or local_app_open(dict(app.local_check)):
        step["message"] = ""
        return "done"
    step["message"] = f"Open {step['local_app']['label']}, then check again."[:512]
    return "resume"


def _fields(cfg: dict, setup: dict, app: apps.App | None) -> list[dict]:
    """What the inputs step asks for: a recipe's keys (header or variable bindings) and its declared
    inputs, with "Where do I get this?" for keys when the app's catalog entry knows where."""
    saved = cfg.get("input_values") or {}
    help_url = app.key_url if app else ""
    keep = (app.name,) if app else ()
    stored = key_saved(cfg, setup)
    found = [{"key": b["key"], "label": "API key" if b["key"] in {"api_key", "token"} else inputs.label(b["name"], keep),
              "secret": True, "required": True, "target": b["kind"], "name": b["name"], "template": b.get("prefix", "") + "{value}",
              "default": "", "choices": [], "help_url": help_url, "description": "", "format": "string", "saved": stored}
             for b in setup["bindings"] if b["kind"] != "input"]
    for item in setup["inputs"]:
        label, description = _shown(item, keep)
        found.append({"key": item["key"], "label": label, "secret": item["secret"],
                      "required": item["required"], "target": item["target"], "name": item["name"], "template": "",
                      "choices": item["choices"], "choice_labels": item.get("choice_labels") or [], "default": "" if item["secret"] else str(saved.get(item["key"]) or item["default"]),
                      "help_url": item.get("help_url") or (help_url if item["secret"] else ""),
                      "description": description, "format": item.get("format", "string"),
                      "saved": item["secret"] and stored})
    return found[:32]


def key_saved(cfg: dict, setup: dict) -> bool:
    """Whether its key is on this computer: a restored connection names one that stayed behind."""
    from row_bot.mcp_client.auth import credentials_missing
    return (bool(setup.get("credential_configured")) and setup.get("auth_mode") == "api_key"
            and not credentials_missing(str((cfg.get("auth") or {}).get("credential_ref") or "")))


def _unseen(cfg: dict, setup: dict) -> bool:
    """Whether an earlier setup stopped before its settings were ever saved: Redis would then use this computer's own
    address, which nobody was shown."""
    return (not cfg.get("input_values") and not setup["catalog_accepted"]
            and any(not item["secret"] for item in setup["inputs"]))


def _shown(item: dict, keep: tuple[str, ...]) -> tuple[str, str]:
    """A declared input's name and hint as the person reads them: what Row-Bot recognises it as, else its own."""
    known = inputs.recognised(item)
    return (known.get("label") or inputs.label(item["label"], keep),
            known.get("description") or sources.plain_text(item.get("description", ""), 512))


def settings(row: dict, cfg: dict) -> list[dict]:
    """A connection's declared settings and keys as they are now (keys only as saved or not), for its page."""
    if row["kind"] != "mcp" or row["lifecycle"] == "available" or not cfg:
        return []
    return _fields(cfg, facts.mcp_setup({"requirements": []}, cfg), apps.match(facts._mcp_refs(cfg)))


def plain_http(cfg: dict, fields: list[dict]) -> bool:
    """Whether a key among FIELDS would go unencrypted across the network: a connection to a plain http:// address
    that isn't this computer or its network, which anyone on the way (a proxy too) could read."""
    if cfg.get("transport", "stdio") == "stdio" or not any(field_["secret"] for field_ in fields):
        return False
    try:
        parts = urlsplit(_address(cfg))
        host = parts.hostname or ""
    except (ValueError, inputs.InputError):
        return False
    if parts.scheme != "http" or not host or host == "localhost" or host.endswith((".local", ".localhost")):
        return False
    try:
        return safe._global(ipaddress.ip_address(host))
    except ValueError:
        return True  # A name: the public internet, as far as Row-Bot can tell.


def _hub_record(row: dict):
    from row_bot.skills_hub.provenance import get_record
    return get_record(row["owner_ref"]) if row["kind"] == "skill" and row["parent_id"] is None else None


def changeable(row: dict, intent: str) -> bool:
    """Whether an installed item supports Turn off, Remove or Check for updates."""
    if row["lifecycle"] == "available" or row["kind"] == "builtin":  # A built-in way changes in its own page.
        return False
    if intent == "turn_off":
        return row["lifecycle"] == "installed" and (row["parent_id"] is None or row["kind"] == "mcp")
    if intent == "remove":
        return row["parent_id"] is None and (row["kind"] != "skill" or row["source"] == "user" or _hub_record(row) is not None)
    record = _hub_record(row)
    return row["lifecycle"] != "data_retained" and (record is not None and record.source != "upload" if row["kind"] == "skill"
                                                     else row["kind"] == "plugin" and row["source_url"].startswith("https://github.com/"))


def _checkable(row: dict) -> bool:
    """An added package whose settings are complete: its local check and turning it on can run as one plan."""
    from row_bot.application.plugin_commands import read_plugin_detail
    try:
        capabilities = read_plugin_detail(row["owner_ref"], validate=lambda: None)["capabilities"]
    except Exception:
        return False
    return row["parent_id"] is None and bool((capabilities.get("test") or {}).get("available"))


def compute(row: dict, reference: dict, *, intent: str = "", cleanup: bool = False,
            remote: bool = False, replaces: dict | None = None) -> dict | None:
    """The plan for one entry and intent, or None when nothing needs doing.

    ``reference`` carries what the owners need: ``cfg`` (an installed MCP
    configuration), ``entry`` (a catalog MCP record), or a skill or package
    catalog reference. ``cleanup`` (Remove only) also deletes saved keys and data. ``remote``: the
    request comes from another device, so its words say where Row-Bot runs (U7). ``replaces`` (Switch only): the
    connection this entry takes over from, removed as the last step, once the new one is connected.
    """
    kind, available, action = row["kind"], row["lifecycle"] == "available", row["next_action"]["kind"]
    if kind == "builtin":
        return None  # Set up in its own page, scoped to it; Row-Bot's owners run no plan for it.
    intent = intent or ("connect" if available and kind == "mcp" else "add" if available else
                        "turn_on" if action == "turn_on" else "fix" if action not in {"try", "none", "delete_data"} else "")
    if (not intent or intent not in INTENTS or (intent in {"access", *_KEEPS_STATE} and (kind != "mcp" or available))
            or (intent in _DONE and not changeable(row, intent))
            or (intent == "switch") != (replaces is not None) or (replaces and (kind != "mcp" or not available))):
        return None
    name = row["name"] if kind == "skill" else (row["app"] or {}).get("name") or row["name"]
    consent = {"destinations": [], "runs_locally": True, "downloads": [], "access_preset": presets.DEFAULT,
               "turns_on_mcp": False, "cleanup": False}
    declaration: dict = {}
    if intent in _DONE:
        title = {"turn_off": "Turn off ", "remove": "Remove ", "update": "Update "}[intent] + name
        steps = [_step("consent", title=title), _step("enable", title=title)]
        if intent == "update":
            steps.insert(1, _step("test", title="Check for a newer version"))
            consent["downloads"] = [row["source_url"] or name]
        # Removing what a package left behind is deleting its data, so that is what is agreed.
        consent["cleanup"] = intent == "remove" and (bool(cleanup) or row["lifecycle"] == "data_retained")
        declaration = {"revision": row["revision"], "lifecycle": row["lifecycle"]}
    elif kind == "mcp" and (reference.get("kind") == "hermes_mcp" or registry_bundle(reference)):
        # A Hermes recipe is read at its pin once agreed, shown in place, and only then saved; a Registry bundle is
        # downloaded once agreed, used only if it matches its record's checksum, and saved. Their own steps follow.
        steps = [_step("consent", title="Before you connect"), _step("test", title="Check the connection"),
                 _step("access", title=f"Choose what {name} can do", access={"preset": presets.DEFAULT, "tools": [],
                                                                            "tools_digest": "", "note": ""}),
                 _step("enable", title="Turn on " + name)]
        bundle = registry_bundle(reference)
        if bundle:
            consent["downloads"] = [f"{name} from {urlsplit(bundle['url']).hostname}, checked against its Registry checksum"]
            declaration = {"bundle": bundle}
        else:
            consent["downloads"] = [f"the {name} recipe from Hermes"]
            declaration = {"recipe": reference.get("name"), "pin": reference.get("pin")}
    elif kind == "mcp":
        from row_bot.mcp_client.marketplace import MarketplaceEntry, entry_to_server_config
        entry = reference.get("entry")
        try:
            cfg = reference.get("cfg") or entry_to_server_config(entry if not isinstance(entry, dict) else MarketplaceEntry(**entry))
            steps, consent, declaration = _mcp_steps(row, cfg, intent)
            if intent == "settings" and not declaration["settings"]:
                return None  # Nothing it declares can be changed.
            if intent == "sign_in" and not (declaration["sign_in"] and facts.mcp_setup({}, cfg)["auth_mode"] == "oauth"):
                return None  # Not signed in: setting it up signs in.
        except (ValueError, TypeError):  # No launch recipe Row-Bot can express.
            steps = [_step("consent", title="Before you connect"), _step("enable", "unsupported", "Turn on " + name,
                     "Row-Bot can't connect to this one yet.")]
    elif available:
        what = "skill" if kind == "skill" else "package"
        steps = [_step("consent", title="Before you add " + name), _step("test", title=f"Check the {what}"),
                 _step("enable", title="Add and turn on" if kind == "skill" else "Add " + name)]
        if kind == "plugin":  # A package for a desktop app (Blender): its program is open before it is turned on.
            steps[-1:-1] = _local_app_step(apps.catalog()[0].get((row["app"] or {}).get("id", "")))
            if intent == "add":
                # Added, then its own check and turned on, as Finish setting up does: Add ends Ready, not
                # "Setup stopped before it finished" (G33).
                steps += [{**_step("test", title="Check it " + on_server(remote=remote)), "id": "check"},
                          {**_step("enable", title="Turn on " + name), "id": "turn_on"}]
        # A picked file is already on this computer: nothing is downloaded.
        consent["downloads"] = [] if reference.get("upload") else [row["source_url"] or name]
        declaration = {key: reference.get(key) for key in ("reference", "pin", "identity", "revision", "entry_id", "install_ref",
                                                            "link", "upload")}
    elif intent == "fix" and kind == "plugin" and _checkable(row):
        steps = [_step("consent", title="Finish setting up " + name), _step("test", title="Check it " + on_server(remote=remote)),
                 _step("enable", title="Turn on " + name)]
    else:
        steps = [_step("consent", title="Turn on " + name), _step("enable", title="Turn on " + name)]
        if intent == "fix":
            unreadable = next((b["message"] for b in row["blockers"] if b["code"] == "package_unreadable"), "")
            steps[1].update(state="unsupported", title="Fix " + name,
                            message=unreadable or "Finish it in its advanced settings for now.")
    if replaces:
        consent["replaces"] = replaces["name"]
        consent["access_preset"] = _carried(replaces, signs_in=any(s["type"] == "sign_in" for s in steps))
        declaration = {**declaration, "replaces": [replaces["id"], replaces["revision"]]}
        steps.append({**_step("enable", title=f"Remove the old {replaces['name']}"), "id": "replace"})
    if available and upkeep.ended(row):
        consent["warning"] = row["upkeep"]["note"] or "Its publisher no longer keeps it up."
    listed = next((b["message"] for b in row["blockers"] if b["code"] == "unsupported"), "")
    if available and listed and all(s["state"] != "unsupported" for s in steps):
        steps[-1].update(state="unsupported", message=listed[:512])
    unsupported = next((s for s in steps if s["state"] == "unsupported"), None)
    plan = {"schema_version": 1, "plan_id": None, "item_id": row["id"], "app_id": (row["app"] or {}).get("id", ""),
            "installed_id": "", "kind": kind, "name": name, "intent": intent,
            "state": "ready", "pause": None, "message": "", "steps": steps, "consent": consent,
            "supported": unsupported is None, "unsupported_reason": unsupported["message"] if unsupported else ""}
    plan["digest"] = _digest({"item_id": row["id"], "intent": intent, "declaration": declaration, "consent": consent,
                              "steps": [(s["id"], s["state"]) for s in steps]})
    plan["current_step"] = next((s["id"] for s in steps if s["state"] not in {"done", "skipped"}), None)
    return plan


def _carried(old: dict, *, signs_in: bool) -> str:
    """What the connection replacing ``old`` starts from: changes only when the old one may make them, and they
    ask first. One never finished says nothing, so it is as for any new app."""
    access = current_access(old)
    if not access or not access["tools"]:
        return "read_only" if signs_in else presets.DEFAULT
    changes = any(tool["effect"] != "read_only" and tool["state"] != "off" for tool in access["tools"])
    return presets.DEFAULT if changes and not access["limited"] else "read_only"


def next_action(plan: dict) -> dict:
    state, pause = plan["state"], plan.get("pause")
    if not plan.get("supported", True):
        kind = "none"
    elif state == "ready":
        kind = ("connect" if plan["intent"] == "switch" else plan["intent"]
                if plan["intent"] in {"connect", "add", "turn_on", *_DONE} else "continue_setup")
    elif state == "paused":
        kind = {"inputs": "add_key", "access": "continue_setup", "digest_changed": "continue_setup", "resume": "continue_setup"}.get(
            pause, "none")
    else:
        kind = "retry" if state in {"failed", "uncertain"} else "try" if state == "completed" and plan["intent"] not in _DONE else "none"
    own_client = pause == "inputs" and any(s["type"] == "sign_in" and s["state"] == "waiting" and s.get("inputs")
                                           for s in plan["steps"])
    return {"kind": kind, "label": "Allow" if pause == "access" else "Add your OAuth app" if own_client else facts.LABELS[kind]}


def view(plan: dict) -> dict:
    """The public plan; owner command records and references stay private."""
    value = {key: copy.deepcopy(item) for key, item in plan.items()
             if not key.startswith("_") and key not in {"reference", "owner", "target", "server_id", "preset", "overrides", "app_id"}}
    for step in value["steps"]:
        sign_in = step.get("sign_in")
        if sign_in is not None:  # How long its link or code still works, by this computer's clock, never the device's.
            ends = sign_in.pop("expires_at", None)
            sign_in["expires_in"] = max(0, min(3600, int(ends - _now()))) if ends and step["state"] == "waiting" else None
        if plan["state"] != "running" or step["state"] != "running" or plan.get("kind") != "mcp":
            continue
        # Installing a package or checking an app's files can take a while: it can be stopped, and says how far it is.
        if step["type"] == "runtime" and (step.get("runtime") or {}).get("id") in PACKAGES:
            # What it said before was the question the person has just answered.
            step.update(message="Installing it. A large app can take a minute." if step.get("review") else "", can_stop=True)
        elif plan.get("server_id") and step["type"] in {"test", "enable"}:
            from row_bot.application.capability_runtime_controls import checking
            progress = checking(plan["server_id"])
            if progress is not None:
                step.update(message=facts.checking(progress), can_stop=True)
    value["next_action"] = next_action(plan)
    value["consent_token"] = ""
    return value


# --- Persistence -------------------------------------------------------------

def _save(record: dict, *, terminal: bool = False) -> None:
    from row_bot.runtime import admissions
    record["_saved_at"], record["_save_id"] = _now(), uuid4().hex  # The id tells saves apart within one clock tick.
    value = {"command_id": record["plan_id"], "status": "completed" if terminal else "admitting", "plan": record}
    if terminal:
        admissions.complete_command(record["owner"], record["plan_id"], value)
    else:
        admissions.command_progress(record["owner"], record["plan_id"], value)


def _plan_lock(plan_id: str) -> threading.RLock:
    """One plan's lock: a slow read of one plan never holds up another plan."""
    with _LOCK:
        return _PLAN_LOCKS.setdefault(plan_id, threading.RLock())


def _target(ctx: Context, item_id: str) -> str:
    owner = hashlib.sha256(ctx.owner_id.encode()).hexdigest()[:32]
    return f"integrations:plan:{owner}:{item_id}"


def _load(owner_id: str, plan_id: str) -> tuple[dict, bool]:
    from row_bot.runtime import admissions
    metadata = admissions.read_command_metadata(owner_id, plan_id)
    saved = admissions.receipt(owner_id, plan_id) if metadata and metadata["type"] == "integrations.plan" else None
    if not saved or not isinstance(saved.get("plan"), dict):
        raise PlanError("not_found")
    return saved["plan"], metadata["status"] != "completed"


def _overrides(value: dict | None) -> dict:
    value = value or {}
    if len(value) > 256 or any(not isinstance(k, str) or v not in presets.STATES for k, v in value.items()):
        raise PlanError("invalid_access_preset")
    return dict(value)


# --- Runner ------------------------------------------------------------------

def start(ctx: Context, row: dict, reference: dict, *, digest: str, intent: str = "", preset: str = "",
          plan_id: str = "", overrides: dict | None = None, spends: list[str] | None = None, cleanup: bool = False,
          background: bool = False, replaces: dict | None = None) -> dict:
    """Admit one consented plan and run it (in the background when asked) to its first pause."""
    from row_bot.runtime import admissions
    open_plan(ctx, row["id"])  # An abandoned pause on this item expires here, freeing it.
    plan = compute(row, reference, intent=intent, cleanup=cleanup, remote=ctx.remote, replaces=replaces)
    if plan is None or plan["digest"] != digest:
        raise PlanError("plan_changed")
    if not plan["supported"]:
        raise PlanError("plan_unsupported")
    if preset and preset not in presets.PRESETS:
        raise PlanError("invalid_access_preset")
    offered = {item["name"] for item in plan["consent"].get("permissions") or [] if item["kind"] == "spends"}
    if set(spends or ()) - offered:
        raise PlanError("plan_changed")  # Only a permission the sheet offered can be ticked.
    installed = row["lifecycle"] != "available"
    target = row.get("target") if installed else None
    reference = dict(reference)
    if "entry" in reference and not isinstance(reference["entry"], dict):
        reference["entry"] = asdict(reference["entry"])
    if plan["intent"] in _DONE:
        reference.update(source_url=row["source_url"], pin=row["pin"], lifecycle=row["lifecycle"],
                         identity=row["canonical_identity"])
    plan_id, chosen = plan_id or str(uuid4()), preset
    keeps, within = False, ""
    if installed and row["kind"] == "mcp" and plan["intent"] not in {"access", *_DONE}:
        # Its tools stay as they are: this is for new ones, within what it may do and what its sign-in was made for.
        owned = {"target": target, "server_id": row["owner_ref"]}
        saved = _saved(target, row["owner_ref"])[1].get("tools") or {}
        limited, keeps = _limited(owned), _has_access(saved)
        within = _within(saved, limited) if keeps else "read_only" if limited and plan["intent"] in _KEEPS_STATE else ""
    if not preset and (plan["consent"].get("signed_in") or {}).get("limited"):
        preset = "read_only"  # Chosen when signing in: more than that couldn't be accepted with this sign-in.
    elif replaces and not preset:
        preset = plan["consent"]["access_preset"]
    record = {**plan, "plan_id": plan_id, "owner": ctx.owner_id, "state": "running", "preset": preset or within or presets.DEFAULT,
              "_keep_off": plan["intent"] in _KEEPS_STATE and row["lifecycle"] != "installed",
              "_chose": bool(chosen), "_spends": sorted(set(spends or ())), "overrides": _overrides(overrides), "reference": {k: v for k, v in reference.items() if k != "cfg"},
              "target": None if target in (None, {"kind": "standalone"}) else target,
              "server_id": row["owner_ref"] if row["kind"] == "mcp" and installed else None, "_commands": {},
              "_replaces": {"server_id": replaces["owner_ref"], "name": replaces["name"]} if replaces else None,
              # Agreed to let chats use apps (half of "Use apps"): only while its settings stay as they were (B308).
              "_chats": _chats_revision() if plan["consent"].get("turns_on_chats") else None}
    if plan["intent"] not in _KEEPS_STATE and preset:  # A Read only setting the app declares (Supabase's) follows the choice.
        for field_ in (f for s in record["steps"] if s["type"] == "inputs" for f in s.get("inputs") or []):
            if field_["key"] == "read_only" and field_["format"] == "boolean":
                field_["default"] = "true" if preset == "read_only" else "false"
    if record["server_id"] and plan["intent"] not in _DONE:
        record["_recipe"] = _recipe(record)
    for other in (open_plan(ctx, row["id"]), open_plan_of(ctx, row)) if plan["intent"] == "remove" else ():
        if other is not None and gives_way(other, "remove"):
            cancel(ctx, other["plan_id"])  # Agreed to only now: closing the Remove sheet leaves the setup waiting.
    command = {"command_id": plan_id, "type": "integrations.plan", "item_id": row["id"], "intent": plan["intent"], "digest": digest}
    try:
        prior = admissions.claim_command(ctx.owner_id, plan_id, command, _target(ctx, row["id"]), exclusive_target=True,
                                         initial_result={"command_id": plan_id, "status": "admitting", "plan": record})
    except admissions.AdmissionError as error:
        first = open_plan(ctx, row["id"]) if str(error) == "operation_pending" else None
        if first is not None and (first["intent"], first["digest"]) == (plan["intent"], digest):
            return first  # The same start twice (two clicks, two pages): the first one's progress (B309).
        raise PlanError(str(error)) from None
    if prior is not None:  # This exact plan already finished: report it, never run it again.
        return view(prior["plan"])
    return _launch(ctx, record, background)


def resume(ctx: Context, plan_id: str, *, preset: str = "", overrides: dict | None = None, background: bool = False) -> dict:
    """Continue from the current step: after a sign-in, an input, access, or a finished background step."""
    record, open_ = _load(ctx.owner_id, plan_id)
    if open_ and _stale(record) and plan_id not in _RUNNING:
        _stop(ctx, record, "expired", _MESSAGES["plan_expired"])
        open_ = False
    if not open_:
        raise PlanError("plan_not_resumable")
    if preset:
        if preset not in presets.PRESETS:
            raise PlanError("invalid_access_preset")
        record["preset"], record["_picked"] = preset, True
    if overrides is not None:
        record["overrides"] = _overrides(overrides)
    return _launch(ctx, record, background)


def _stale(record: dict) -> bool:
    """A pause nobody continued within ``EXPIRES``; running and uncertain plans never expire."""
    return record["state"] == "paused" and _now() - record.get("_saved_at", _now()) > EXPIRES


def _stop(ctx: Context, record: dict, state: str, message: str) -> None:
    for key in [key for key in record if key.startswith("_auth") and record[key]]:
        from row_bot.application.client_mcp_auth import cancel_auth
        try:
            cancel_auth(owner_id=ctx.owner_id, command_id=record[key], validate=ctx.validate)
        except Exception:
            pass  # A finished or expired sign-in has nothing left to cancel.
    record.update(state=state, pause=None, message=message)
    _save(record, terminal=True)


def _stop_starting(ctx: Context, record: dict) -> None:
    """End the test or connection this plan sent that isn't up yet: its files are being checked, say."""
    from row_bot.application.capability_runtime_controls import stop_command
    for name in ("test:probe", "enable:connect"):
        command = record["_commands"].get(name)
        if command and command.get("command_id"):
            stop_command(ctx.mcp_owner_id, command["command_id"], validate=ctx.validate)


def cancel(ctx: Context, plan_id: str) -> dict:
    """Stop a plan. A pending sign-in is cancelled, and so is a connection still starting; finished steps are kept,
    never undone. A step under way ends at its next safe point, waited for here for a few seconds."""
    until = time.monotonic() + _STOP_WAIT
    while True:
        record, open_ = _load(ctx.owner_id, plan_id)
        if not open_:
            return view(record)
        with _plan_lock(plan_id), _LOCK:
            running = plan_id in _RUNNING
            (_CANCELLED if running else _RUNNING).add(plan_id)  # No run starts while the plan is being cancelled.
        if not running:
            break
        _stop_starting(ctx, record)
        if time.monotonic() > until:
            raise PlanError("operation_pending")
        time.sleep(0.05)
    try:
        record, open_ = _load(ctx.owner_id, plan_id)
        if open_:
            _stop_starting(ctx, record)
            _stop(ctx, record, "cancelled", _MESSAGES["plan_cancelled"])
    finally:
        with _LOCK:
            _RUNNING.discard(plan_id)
    return view(record)


def read_plan(ctx: Context, plan_id: str) -> dict:
    """The plan's state, reconciled from owner receipts. Reading never sends a command."""
    with _plan_lock(plan_id):  # Observing never interleaves with this plan's runner, a cancel or another reader.
        found = _read(ctx, plan_id)
    with _LOCK:
        log = _LOGS.get(plan_id)
    if log is not None:
        for step in found["steps"]:
            if step["id"] == log[0]:
                step["log"] = list(log[1])
    if found.get("state") in {"completed", "failed", "cancelled", "expired"}:
        with _LOCK:  # Nothing runs a finished plan again: its lock need not outlive it.
            if plan_id not in _RUNNING:
                _PLAN_LOCKS.pop(plan_id, None)
    return found


def _read(ctx: Context, plan_id: str) -> dict:
    record, open_ = _load(ctx.owner_id, plan_id)
    if open_ and plan_id not in _RUNNING and _stale(record):
        _stop(ctx, record, "expired", _MESSAGES["plan_expired"])
    elif open_ and plan_id not in _RUNNING and record["state"] in {"running", "paused", "uncertain"}:
        before, save_id = json.dumps(record, sort_keys=True), record.get("_save_id")
        step = next((s for s in record["steps"] if s["id"] == record.get("current_step")), None)
        seen = ""
        if step is not None:
            try:
                seen = _OBSERVERS.get(step["type"], _observe_commands)(ctx, record, step)
            except Exception:
                seen = "uncertain"
        if seen == "resume":
            # What the step started has finished; it carries on when continued. It is no longer running (G25).
            if step is not None and step["state"] == "running":
                step["state"] = "waiting"
            record.update(state="paused", pause="resume", message="")
        elif seen == "failed":
            step["state"] = "failed"
            record.update(state="failed", pause=None, message=step["message"] or "This step could not finish.")
        elif seen == "expired":
            step["state"] = "failed"
            record.update(state="expired", pause=None, message=_MESSAGES["sign_in_expired"])
        elif seen == "completed":
            step["state"] = "done"
            record.update(state="completed", pause=None, current_step=None,
                          message=record.get("_done_message") or _DONE.get(record["intent"], "Ready to use."))
            _supersede(ctx, record)
        elif seen == "uncertain" and record["state"] != "uncertain":
            record.update(state="uncertain", pause=None, message=_MESSAGES["change_unconfirmed"])
        if seen in {"failed", "expired", "completed"} or json.dumps(record, sort_keys=True) != before:
            latest = _load(ctx.owner_id, plan_id)[0]
            if latest.get("_save_id") != save_id:  # The plan moved on meanwhile: report that, never overwrite it.
                return view(latest)
            _save(record, terminal=seen in {"failed", "expired", "completed"})
    return view(record)


def open_plan(ctx: Context, item_id: str) -> dict | None:
    """This owner's unfinished plan for an item, so a client can always find, continue or cancel it."""
    from row_bot.runtime import admissions
    pending = admissions.read_unfinished_target_commands(_target(ctx, item_id))
    mine = next((command for command in pending["items"] if command["owner_id"] == ctx.owner_id), None)
    found = read_plan(ctx, mine["command_id"]) if mine else None
    return None if found is None or found["state"] == "expired" else found


def open_plan_of(ctx: Context, row: dict) -> dict | None:
    """This owner's unfinished plan that set up an installed connection. A setup begun from the directory keeps the
    directory's item, but once the app is added its page is the connection's: that page finds it here (U46)."""
    from row_bot.mcp_client import targets
    from row_bot.runtime import admissions
    if row["kind"] != "mcp" or row["lifecycle"] == "available":
        return None
    try:
        pending = admissions.read_unfinished_commands(prefixes=(_target(ctx, ""),), limit=32)
    except admissions.AdmissionError:
        return None
    for command in pending["items"]:
        if command["owner_id"] != ctx.owner_id or command["type"] != "integrations.plan":
            continue
        record = _load(ctx.owner_id, command["command_id"])[0]
        if (record.get("server_id") == row["owner_ref"]
                and targets.normalize(record.get("target")) == targets.normalize(row["target"])):
            found = read_plan(ctx, command["command_id"])
            if found["state"] not in {"completed", "failed", "cancelled", "expired"}:
                return found
    return None


def gives_way(plan: dict, intent: str) -> bool:
    """Whether an app's unfinished plan stands back for this one: Remove takes the place of a setup that waits for the
    person, or whose end can't be told. One still running is stopped first."""
    return intent == "remove" and plan["intent"] != "remove" and plan["state"] in {"paused", "uncertain"}


def being_set_up() -> set[str]:
    """The ids of the directory's apps someone is setting up now, from the saved plans alone (nothing is checked)."""
    from row_bot.runtime import admissions
    found = set()
    try:
        for command in admissions.read_unfinished_commands(prefixes=("integrations:plan:",), limit=32)["items"]:
            if command["type"] == "integrations.plan":
                record = _load(command["owner_id"], command["command_id"])[0]
                found.add("" if _stale(record) else str(record.get("app_id") or ""))  # Left long ago: not under way.
    except (admissions.AdmissionError, PlanError):
        logger.debug("Setups in progress are unavailable", exc_info=True)
    return found - {""}


def left_behind(ctx: Context, exists: Callable[[str], bool]) -> list[tuple[dict, dict]]:
    """This owner's unfinished plans on items that are gone (a Remove that deleted the app but couldn't
    finish, then a restart), each as a row and its plan, so the person can still find, finish or stop it.
    Reading one settles what its owners can prove (a Remove's saved keys are deleted then)."""
    from row_bot.integrations import apps
    from row_bot.runtime import admissions
    prefix = _target(ctx, "")
    try:
        pending = admissions.read_unfinished_commands(prefixes=(prefix,), limit=32)
    except admissions.AdmissionError:
        return []
    found = []
    for command in pending["items"]:
        item_id = command["target"][len(prefix):]
        if command["owner_id"] != ctx.owner_id or command["type"] != "integrations.plan" or exists(item_id):
            continue
        current = open_plan(ctx, item_id)
        if current is None:
            continue
        app = apps.catalog()[0].get(_load(ctx.owner_id, current["plan_id"])[0].get("app_id") or "")
        kind, _, ref = item_id.partition(":")
        found.append((facts.finish(facts.entry(kind, ref, current["name"], app=app.ref() if app else None, blockers=[
            facts.blocker("change_unconfirmed", "Its last change didn't finish. Open it to finish or stop it.")])), current))
    return found


def _spawn(work: Callable[[], None]) -> None:
    """The background seam; tests replace it to run a plan at a chosen moment."""
    threading.Thread(target=work, daemon=True, name="integration-plan").start()


def _launch(ctx: Context, record: dict, background: bool) -> dict:
    """Reserve the plan, then run it here or on a background thread; the client polls ``read_plan``."""
    from row_bot.runtime import admissions
    plan_id = record["plan_id"]
    with _plan_lock(plan_id), _LOCK:
        if plan_id in _RUNNING:
            raise PlanError("operation_pending")
        _RUNNING.add(plan_id)
    if not background:
        return admissions.work(_run, ctx, record)
    record.update(state="running", pause=None, message="")
    try:
        _save(record)
    except Exception:
        with _LOCK:
            _RUNNING.discard(plan_id)
        raise

    def work() -> None:
        try:
            admissions.work(_run, ctx, record)
        except PlanError as error:  # Cancelled or finished meanwhile; its record says so.
            logger.debug("Integration plan %s stopped: %s", plan_id, error.code)
    _spawn(work)
    return read_plan(ctx, plan_id)


def _run(ctx: Context, record: dict) -> dict:
    """Run a reserved plan from its current step until it pauses, finishes or fails."""
    plan_id = record["plan_id"]
    try:
        still_open = _load(record["owner"], plan_id)[1]  # A cancel may have finished since this record was read.
    except PlanError:
        still_open = False
    if not still_open:
        with _LOCK:
            _RUNNING.discard(plan_id)
        raise PlanError("plan_not_resumable")
    base = ctx.validate

    def validate() -> None:
        base()
        if plan_id in _CANCELLED:
            raise PlanError("plan_cancelled")
    ctx = Context(**{**ctx.__dict__, "validate": validate})
    try:
        record.update(state="running", pause=None, message="")
        if record.get("_recipe") and _recipe(record) != record["_recipe"]:
            raise PlanError("plan_changed")
        # The first step still to do, each time: a step may switch an earlier one on (a sign-in found at test).
        while (step := next((s for s in record["steps"] if s["state"] not in {"done", "skipped"}), None)) is not None:
            record["current_step"] = step["id"]
            step["state"] = "running"
            _save(record)
            with safe.checked(ctx.validate):  # Stopping or signing out ends a download the step started.
                outcome = _HANDLERS[(record["kind"], step["type"])](ctx, record, step)
            if outcome in {"done", "skipped"}:
                step["state"] = outcome
                continue
            if outcome == "again":
                continue
            if outcome != "running":
                step["state"] = "waiting"
                record.update(state="paused", pause=outcome)
            _save(record)
            return view(record)
        record.update(state="completed", current_step=None,
                      message=record.get("_done_message") or _DONE.get(record["intent"], "Ready to use."))
        _supersede(ctx, record)  # Before the plan reads as finished: its page reads the app again then.
        _save(record, terminal=True)
    except Exception as error:
        # A read that timed out (the MCP Registry, a vendor's metadata) says so instead of "could not finish".
        timed_out = isinstance(error, TimeoutError) or type(error).__name__.endswith("Timeout")
        code = "service_timeout" if timed_out else getattr(error, "code", str(error))
        step = next((s for s in record["steps"] if s["id"] == record.get("current_step")), None)
        if step is not None and code != "plan_cancelled" and _unsettled(ctx, record, step):
            # An owner command may have taken effect: reads reconcile it; it is never re-sent blindly.
            record.update(state="uncertain", pause=None, message=_MESSAGES["change_unconfirmed"])
            _save(record)
        else:
            if plan_id in _CANCELLED:  # Whatever the step says of itself, it ended because the person stopped it.
                error = PlanError("plan_cancelled")
                code = error.code
            message = getattr(error, "message", "") or _MESSAGES.get(code) or _failure(record, step, code)
            held = _held_by(record) if code == "mcp_configuration_recovery_required" else None
            if held:  # Which app, and the way to it: "another app" leaves the person looking for it.
                record["blocked_by"] = held
                message = f"{held['name']} is still being set up or signed in to. Finish or stop that, then try again."
            if code != "plan_cancelled":  # The code only (never a value): what support needs when the message is general.
                logger.warning("A %s step stopped: %s", step["type"] if step else "plan", str(code)[:80],
                               exc_info=not isinstance(error, PlanError))
            if step is not None:
                step.update(state="failed", message=message[:512])
                if getattr(error, "log", None):
                    with _LOCK:
                        _LOGS[plan_id] = (step["id"], error.log)
                        while len(_LOGS) > 16:
                            _LOGS.pop(next(iter(_LOGS)))
            record.update(state="cancelled" if code == "plan_cancelled" else "failed", pause=None, message=message[:512])
            _save(record, terminal=True)
    finally:
        with _LOCK:
            _RUNNING.discard(plan_id)
            _CANCELLED.discard(plan_id)
        facts.invalidate()
        _publish_live("monitor")  # What this app needs from the person may have changed: Home reads it again now.
    return view(record)


def _held_by(record: dict) -> dict | None:
    """The app whose unfinished change stopped this plan, when Row-Bot can tell."""
    try:
        return facts.holding(record.get("target"), record.get("server_id") or "")
    except Exception:  # The general message still says what to do.
        logger.warning("The app being set up could not be named", exc_info=True)
        return None


def _supersede(ctx: Context, record: dict) -> None:
    """The connection was set up and works: its earlier changes that never confirmed how they ended are over."""
    if record["kind"] != "mcp" or record["intent"] in _DONE or not record.get("server_id"):
        return
    try:
        facts.supersede(record["target"], record["server_id"], ctx.owner_id, ctx.mcp_owner_id, ctx.validate)
    except Exception:  # The setup itself is done and saved; the next read checks what is left again.
        logger.warning("An earlier unfinished change could not be settled", exc_info=True)


# --- Observation (reads) -----------------------------------------------------

def _unsettled(ctx: Context, record: dict, step: dict) -> bool:
    """Whether this step sent an owner command that is admitted but not finished."""
    from row_bot.runtime import admissions
    for name, command in record["_commands"].items():
        if name.split(":", 1)[0] != step["id"] or not command.get("command_id"):
            continue
        for owner in {ctx.mcp_owner_id, ctx.owner_id}:
            metadata = admissions.read_command_metadata(owner, command["command_id"])
            if metadata is not None and metadata["status"] not in {"completed", "rejected"}:
                return True
    key = _auth_key(step)
    metadata = (admissions.read_command_metadata(ctx.owner_id, record[key])
                if step["type"] in {"sign_in", "allow_changes"} and record.get(key) else None)
    return metadata is not None and metadata["status"] not in {"completed", "rejected"}


def _observe_commands(ctx: Context, record: dict, step: dict) -> str:
    """A step stopped mid-run: resume once its owner command is settled, never repeat it."""
    from row_bot.runtime import admissions
    if record["state"] != "running" and record["state"] != "uncertain":
        return ""
    sent = [c for name, c in record["_commands"].items() if name.split(":", 1)[0] == step["id"] and c.get("command_id")]
    if not sent:
        return "resume"  # Nothing was sent; running the step again sends its first command.
    command_id = sent[-1]["command_id"]
    for owner in (ctx.mcp_owner_id, ctx.owner_id):
        metadata = admissions.read_command_metadata(owner, command_id)
        if metadata is None:
            continue
        if metadata["status"] in {"completed", "rejected"}:
            return "resume"
        try:
            checked = facts.reconcile_command(owner, command_id, facts.command_kind(metadata["type"]), ctx.validate)
        except Exception:
            return "uncertain"
        return "resume" if checked["settled"] else "" if checked.get("running") else "uncertain"
    return "resume"  # Recorded but never admitted: nothing happened yet.


def _show_sign_in(step: dict, result: dict) -> None:
    """What a sign-in step shows while it waits: its link or code, how its answer comes back, until when."""
    step["sign_in"].update(authorization_url=result.get("authorization_url"),
                           delivery=result.get("delivery") or step["sign_in"].get("delivery") or "this_computer",
                           expires_at=result.get("expires_at"), received=bool(result.get("received")),
                           device=result.get("device"))


def finish_sign_in(ctx: Context, plan_id: str, address: str) -> dict:
    """The person pasted the address their browser ended on, on another device, after signing in: it finishes
    this plan's own waiting sign-in, checked as the callback route checks one. Each refusal is a code the
    client words plainly (not the address, another sign-in's, already used, expired)."""
    from row_bot.application.client_mcp_auth import accept_pasted_callback, auth_status
    from row_bot.mcp_client.auth import McpAuthError
    with _plan_lock(plan_id):
        record, open_ = _load(ctx.owner_id, plan_id)
        signing = [s for s in record["steps"] if s["type"] in {"sign_in", "allow_changes"} and record.get(_auth_key(s))]
        step = next((s for s in signing if s["id"] == record.get("current_step")), None)
        if not open_ or step is None or record["state"] != "paused" or record.get("pause") != "sign_in":
            # Not waiting for a sign-in any more: it got its answer (the address was used), or it ended.
            def signed_in(item: dict) -> bool:
                try:
                    status = auth_status(owner_id=ctx.owner_id, command_id=record[_auth_key(item)], validate=ctx.validate)
                    return status["state"] == "signed_in" or bool(status.get("received"))
                except McpAuthError:
                    return False
            used = any(s["state"] == "done" or signed_in(s) for s in signing)
            raise McpAuthError("mcp_auth_address_used" if used else "mcp_auth_address_expired")
        command_id = record[_auth_key(step)]
    accept_pasted_callback(owner_id=ctx.owner_id, command_id=command_id, address=address, validate=ctx.validate)
    return read_plan(ctx, plan_id)


def _observe_sign_in(ctx: Context, record: dict, step: dict) -> str:
    from row_bot.application.client_mcp_auth import _settle_recovered, auth_status
    from row_bot.runtime import admissions
    key = _auth_key(step)
    if not record.get(key):
        return _observe_commands(ctx, record, step)
    metadata = admissions.read_command_metadata(ctx.owner_id, record[key])
    if metadata is None or metadata["status"] == "rejected":
        step["message"] = "Sign-in didn't start. Try again."
        return "failed"
    result = auth_status(owner_id=ctx.owner_id, command_id=record[key], validate=ctx.validate)
    _show_sign_in(step, result)
    if result["state"] == "signed_in":
        if metadata["status"] != "completed":
            # Its end was never recorded (a restart, or saving it failed), but the saved connection shows it worked.
            # Closed here (nothing is sent): the next step is a change too, and an open one would refuse it.
            _settle_recovered(ctx.owner_id, record[key], result)
        return "resume"
    if result["state"] == "expired":
        # Left past its time, or a restart ended it: it can never finish. Ending it here (nothing is sent) keeps it
        # from holding up every other change, so connecting again can sign in afresh (B338).
        from row_bot.application.client_mcp_auth import cancel_auth
        cancel_auth(owner_id=ctx.owner_id, command_id=record[key], validate=ctx.validate)
        _show_sign_in(step, {"delivery": step["sign_in"].get("delivery")})
        step["message"] = "Not finished in time."
        return "expired"
    if result["state"] in {"failed", "cancelled", "disconnected"}:
        step["message"] = result["message"][:512]
        return "failed"
    return ""


PACKAGES = {"npm_package", "pypi_package", "oci_image", "mcpb"}
# What a runtime step downloads, as the sheet's one sentence says it ("Downloads the uv installer and a Python package.").
_DOWNLOADS = {"uv": "the uv installer", "npm_package": "an npm package", "pypi_package": "a Python package",
              "oci_image": "a container image", "mcpb": "a bundle"}


def _package_problem(code: str, remote: bool = False) -> str:
    """A package that can't be prepared, in plain words."""
    return {"mcp_package_node_required": "Set up Node.js first.", "mcp_package_uv_required": "Set up uv first.",
            "mcp_package_docker_required": f"Docker Desktop isn't running {on_server(remote=remote)}. Open it, then try again.",
            "mcp_package_docker_credentials": ("Docker couldn't use its sign-in helper to get this image. Open Docker "
                                               "Desktop (and sign in there if the image is private), then try again."),
            "mcp_package_integrity_changed": "The package changed since you checked it. Try again to review the new version.",
            "mcp_package_unreadable": "Row-Bot couldn't read one of its files to check it. Try again.",
            "mcp_package_version_required": "It doesn't name an exact version to review.",
            "mcp_package_container_access_unsupported": (f"It asks Docker for access to {where_row_bot_runs(remote=remote)} "
                                                         "that Row-Bot doesn't grant."),
            "mcp_bundle_unavailable": "The bundle file is no longer here. Add it from the file again.",
            }.get(code.split(":", 1)[0], "The package couldn't be prepared. Try again, or check it in advanced settings.")


def _observe_runtime(ctx: Context, record: dict, step: dict) -> str:
    stage = next((s for s in ("install", "resolve") if (step["id"] + ":" + s) in record["_commands"]), None)
    if step["runtime"]["id"] in PACKAGES or stage is None or ctx.runtimes is None:
        return _observe_commands(ctx, record, step)
    receipt = _runtime_receipt(ctx, record, step, stage)
    return "resume" if receipt["status"] in {"completed", "rejected"} or receipt.get("installation", {}).get("quiesced") else ""


def _observe_enable(ctx: Context, record: dict, step: dict) -> str:
    """Turned on and connected while nobody watched: when that was the last step, the setup is over, with nothing
    left to continue (U71)."""
    from row_bot.runtime import admissions
    seen = _observe_commands(ctx, record, step)
    sent = record["_commands"].get("enable:connect")
    if (seen != "resume" or not sent or step["id"] != "enable"
            or any(s["state"] not in {"done", "skipped"} for s in record["steps"] if s is not step)):
        return seen
    ended = admissions.receipt(ctx.mcp_owner_id, sent["command_id"]) or {}
    return "completed" if (ended.get("mcp_runtime") or {}).get("state") == "connected" else seen


_OBSERVERS = {"sign_in": _observe_sign_in, "allow_changes": _observe_sign_in, "runtime": _observe_runtime,
              "enable": _observe_enable}


# --- Owner commands ----------------------------------------------------------

def _bound(expected: dict | None) -> Callable[[dict], None]:
    """Only a review computed in this run, from the consented plan, may execute."""
    def check(review: dict) -> None:
        if expected is None or review.get("action_digest") != expected.get("action_digest"):
            raise PlanError("plan_changed")
    return check


def _once(record: dict, name: str, build: Callable[[], tuple[dict, dict]]) -> tuple[dict, dict | None]:
    """The owner command for one sub-step, recorded before it is sent."""
    saved = record["_commands"].get(name)
    if saved is not None:
        return saved, None
    command, review = build()
    record["_commands"][name] = command
    _save(record)
    return command, review


def _revision(ctx: Context, record: dict) -> str:
    from row_bot.application.capability_configuration_controls import read_mcp_configuration
    return read_mcp_configuration(validate=ctx.validate, target=record["target"]).revision or ""


def _completed(result: dict) -> None:
    if result.get("status") != "completed":
        raise PlanError("change_unconfirmed")


def _mcp_command(kind: str, **payload) -> dict:
    return {"command_id": str(uuid4()), "type": kind, "expected_revision": "0", "payload": payload}


def _hermes_recipe(ctx: Context, record: dict, step: dict) -> str | None:
    """A Hermes recipe is read at its pin now, after consent; what it connects to or runs is shown in place
    before anything is saved, and only that exact recipe is saved."""
    from row_bot.plugins import hermes_mcp
    reference = record["reference"]
    found = record.get("_hermes")
    if found is None:
        try:
            found = hermes_mcp.read_recipe(reference["name"], reference["pin"])
        except Exception as error:
            raise PlanError("recipe_unsupported", "Row-Bot can't use this recipe: it needs setup Row-Bot doesn't do.") from error
        record["_hermes"] = found
    cfg = next(iter(json.loads(found["import_json"])["mcpServers"].values()))
    lines = ([f"Connects to {cfg['url']}."] if cfg.get("url") else
             [f"Runs {' '.join([cfg['command'], *cfg.get('args', [])])[:200]} {on_server(remote=ctx.remote)}."])
    lines += [f"Asks for {', '.join(i['name'] for i in cfg.get('inputs', []))}, {_kept_secret(ctx.remote)}."] if cfg.get("inputs") else []
    fixed = [name for name, value in (cfg.get("env") or {}).items() if "{" not in value]
    lines += [f"Sets {', '.join(fixed)} for it."] if fixed else []
    step["review"] = {"summary": f"{record['name']} recipe at {reference['pin'][:12]}", "lines": [line[:256] for line in lines],
                      "items": [], "digest": "sha256:" + hashlib.sha256(found["import_json"].encode()).hexdigest()}
    if ctx.review_digest != step["review"]["digest"]:
        step["message"] = "Check what this recipe does, then continue."
        return "digest_changed"
    step["message"] = ""
    return None


def registry_bundle(reference: dict) -> dict | None:
    """The Registry bundle (its address and SHA-256) a catalog entry downloads, if it is one."""
    entry = reference.get("entry")
    install = (entry.get("install") if isinstance(entry, dict) else getattr(entry, "install", None)) or {}
    bundle = install.get("bundle") or {}
    return dict(bundle) if bundle.get("url") and str(bundle.get("sha256", "")).startswith("sha256:") else None


def _bundle_recipe(ctx: Context, record: dict) -> None:
    """Download a Registry bundle now, after consent, and keep it only if its SHA-256 is the one its record
    declares; then read it as a picked file is read (manifest, contained paths, signature)."""
    if record.get("_bundle_entry"):
        return
    import httpx

    from row_bot.integrations import uploads
    from row_bot.integrations.safe import fetch
    from row_bot.mcp_client import bundles
    from row_bot.mcp_client.marketplace import MarketplaceEntry
    from row_bot.mcp_client.packages import bundle_install
    from row_bot.mcp_client.registry_snapshot import revalidate_entry
    listed = MarketplaceEntry(**record["reference"]["entry"])
    bundle = registry_bundle(record["reference"])
    try:
        revalidate_entry(listed)  # The record still names exactly the file (and checksum) agreed to.
    except ValueError as error:
        raise PlanError("plan_changed") from error
    try:
        data = fetch(bundle["url"], hosts=None, max_bytes=bundles.MAX_BYTES, timeout=60, redirects=4, check=ctx.validate,
                     refused="bundle_download_refused", too_large="bundle_too_large")
    except (ValueError, ConnectionError, TimeoutError, httpx.HTTPError) as error:
        raise PlanError("bundle_unavailable", "Row-Bot couldn't download this bundle. Try again later.") from error
    if "sha256:" + hashlib.sha256(data).hexdigest() != bundle["sha256"]:
        raise PlanError("bundle_checksum", "The bundle didn't match the checksum its Registry record gives, so Row-Bot "
                                           "didn't use it.")
    try:
        staged = uploads.stage(data, (listed.name or "bundle")[:96] + ".mcpb")
        install = bundle_install(staged["upload"], staged["bundle"])
        install["bundle"]["url"] = bundle["url"]  # Where it came from, so its record can be checked again.
    except (ValueError, OSError) as error:
        raise PlanError("bundle_unsupported", f"Row-Bot can't run this bundle {on_server(remote=ctx.remote)}.") from error
    record["_bundle_entry"] = {**record["reference"]["entry"], "install": install, "transport": "stdio"}
    _save(record)


def _mcp_consent(ctx: Context, record: dict, step: dict) -> str:
    """For a catalog entry, agreeing saves the connection, switched off."""
    if record.get("server_id"):
        return "done"
    from row_bot.application import capability_configuration_controls as configuration
    from row_bot.mcp_client.marketplace import MarketplaceEntry, entry_to_server_config
    recipe = record["reference"].get("kind") == "hermes_mcp"
    bundled = registry_bundle(record["reference"]) is not None
    if recipe and "consent:save" not in record["_commands"]:
        paused = _hermes_recipe(ctx, record, step)
        if paused:
            return paused
    if bundled and "consent:save" not in record["_commands"]:
        _bundle_recipe(ctx, record)

    def build():
        if recipe:
            revision = _revision(ctx, record)
            intent = {"operation": "import", "import_json": record["_hermes"]["import_json"]}
            review = configuration.review_mcp_configuration_command(revision, intent, validate=ctx.validate, own_install=True)
            return _mcp_command("mcp.configuration.save", configuration_revision=revision, intent=intent), review
        listed = MarketplaceEntry(**(record.get("_bundle_entry") or record["reference"]["entry"]))
        entry = listed
        if entry.source == "official" and not bundled:  # A bundle was checked against its record when downloaded.
            from row_bot.mcp_client.registry_snapshot import revalidate_entry
            entry = revalidate_entry(entry)
        if entry_to_server_config(entry) != entry_to_server_config(listed):
            raise PlanError("plan_changed")
        revision = _revision(ctx, record)
        # The new one can't take the name of the one it replaces, which stays until the new one works. One added by link
        # is named after its address, which another may have.
        taken = _saved_names() if record.get("_replaces") or entry.source == "link" else frozenset()
        intent = {"operation": "import", "import_json": sources.import_json(entry, taken)}
        review = configuration.review_mcp_configuration_command(revision, intent, validate=ctx.validate, own_install=True)
        return _mcp_command("mcp.configuration.save", configuration_revision=revision, intent=intent), review
    command, review = _once(record, "consent:save", build)
    result = configuration.execute_mcp_configuration_command(owner_id=ctx.mcp_owner_id, key=command["command_id"],
        command=command, validate=ctx.validate, validate_review=_bound(review), own_install=True)
    _completed(result)
    record["server_id"] = result["mcp_configuration"]["server_ids"][0]
    record["installed_id"] = "mcp:" + record["server_id"]  # Where the saved connection lives from now on.
    record["_recipe"] = _recipe(record)
    if recipe or bundled:  # The steps this recipe needs (keys, a package, a sign-in), now that it is known and saved.
        row = {"app": None, "name": record["name"], "blockers": [], "lifecycle": "available", "readiness": None,
               "target": None}
        steps = _mcp_steps(row, _saved(None, record["server_id"])[1], record["intent"])[0][1:]
        for index, later in enumerate(s for s in steps if s["type"] == "runtime"):
            later["id"] = f"runtime{index or ''}"
        # Known only now, after the consent: what it runs with is asked for before it is downloaded.
        record["_asks"] = [later["id"] for later in steps if later["type"] == "runtime" and later["runtime"]["id"] not in PACKAGES]
        record["steps"] = [step, *steps, *(s for s in record["steps"] if s["id"] == "replace")]  # Switch's last step stays.
    return "done"


def _policy(ctx: Context, record: dict, name: str, intent: dict) -> None:
    from row_bot.application import capability_policy_controls as policy

    def build():
        revision = _revision(ctx, record)
        review = policy.review_mcp_policy_command(revision, intent, validate=ctx.validate, target=record["target"])
        return _mcp_command("mcp.configuration.control", configuration_revision=revision, intent=intent), review
    command, review = _once(record, name, build)
    _completed(policy.execute_mcp_policy_command(owner_id=ctx.mcp_owner_id, key=command["command_id"], command=command,
        validate=ctx.validate, validate_review=_bound(review), target=record["target"]))


def _connection(ctx: Context, record: dict, name: str, operation: str, live: Any = None) -> dict:
    """Test, connect, or (given the ``live`` runtime state) disconnect, recorded before it is sent."""
    from row_bot.application.capability_runtime_controls import execute_mcp_runtime_command, review_mcp_runtime_command

    def build():
        revision = live.cleanup_revision if live is not None else _revision(ctx, record)
        runtime_id = live.runtime_id if live is not None else None
        review = review_mcp_runtime_command(revision, record["server_id"], operation, runtime_id, validate=ctx.validate,
                                            target=record["target"])
        return _mcp_command("mcp.runtime.control", resource_revision=revision, server_id=record["server_id"],
                            operation=operation, expected_runtime_id=runtime_id), review
    command, review = _once(record, name, build)
    result = execute_mcp_runtime_command(owner_id=ctx.mcp_owner_id, key=command["command_id"], command=command,
        validate=ctx.validate, validate_review=_bound(review), observe_seconds=5, target=record["target"])
    return {**(result.get("mcp_runtime") or {}), "command_id": command["command_id"], "status": result.get("status")}


def _mcp_inputs(ctx: Context, record: dict, step: dict) -> str:
    outcome = _save_inputs(ctx, record, step)
    if outcome == "done":
        step["message"] = ""  # Saved: what it asked for ("Add … to continue.") is past.
    return outcome


def _save_inputs(ctx: Context, record: dict, step: dict) -> str:
    """Save what the person entered: plain settings in the connection's configuration, keys in the
    keychain. Each is one owner command recorded before it is sent; running the step again never
    re-sends a key, it reads how the first attempt ended."""
    from row_bot.application import capability_configuration_controls as configuration
    from row_bot.application.client_mcp_auth import auth_status, execute_auth, review_auth
    saved = record["_commands"].get("inputs:key")
    if saved is not None:
        state = auth_status(owner_id=ctx.owner_id, command_id=saved["command_id"], validate=ctx.validate)["state"]
        if state in {"starting", "uncertain"}:
            raise PlanError("change_unconfirmed")
        if state == "signed_in":
            return "done"
        del record["_commands"]["inputs:key"]
        return "inputs"
    cfg = _saved(record["target"], record["server_id"])[1]
    setup = facts.mcp_setup({}, cfg)
    declared = setup["inputs"]
    given = {key: str(value) for key, value in ctx.inputs.items()}
    legacy = [b for b in setup["bindings"] if b["kind"] != "input"]
    keys = {b["key"]: given.get(b["key"], "").strip() for b in legacy}
    # Changing settings later: a saved key left blank is kept; typing any key replaces them all.
    keeping = (record["intent"] == "settings" and key_saved(cfg, setup)
               and not any(keys.values()) and not any(given.get(i["key"], "").strip() for i in declared if i["secret"]))
    if keeping:
        declared = [dict(item, required=False) if item["secret"] else item for item in declared]
    unmade = next((item for item in inputs.places(cfg) if not given.get(item["key"], "").strip()), None)
    if unmade is not None:
        step["message"] = f"Choose {_shown(unmade, ())[0][:1].lower() + _shown(unmade, ())[0][1:]} to continue."[:512]
        return "inputs"
    try:
        plain, secret = inputs.values(declared, {**(cfg.get("input_values") or {}), **given})
    except inputs.InputError as error:
        key = str(error).partition(":")[2]
        item = next((item for item in declared if item["key"] == key), None)
        app = apps.match(facts._mcp_refs(cfg))
        label = _shown(item, (app.name,) if app else ())[0] if item else "a setting"
        problem = inputs.recognised(item or {}).get("problem") or "it isn't a value this app accepts."
        step["message"] = (f"Add {label} to continue." if str(error).startswith("input_required") else
                           f"Check {label}: {problem}")[:512]
        return "inputs"
    if not keeping and (not all(keys.values()) or (setup["auth_mode"] == "api_key" and not (keys or secret)
                                                    and not setup["credential_configured"])):
        step["message"] = "Paste your key to continue." if record["intent"] != "settings" else "Enter each key again to replace them."
        return "inputs"
    if (record["intent"] == "connect" or record["intent"] == "fix" and _unseen(cfg, setup)) and not given and not record.get("_offered"):
        # Defaults would do (a Redis on this computer with no password), but only the person knows whether they are right.
        record["_offered"] = True
        step["message"] = "Check these settings, then continue."
        return "inputs"
    if plain != (cfg.get("input_values") or {}):
        def build():
            revision = _revision(ctx, record)
            intent = {"operation": "edit", "server_id": record["server_id"], "fields": {"input_values": plain}}
            review = configuration.review_mcp_configuration_command(revision, intent, validate=ctx.validate,
                                                                    target=record["target"])
            return _mcp_command("mcp.configuration.save", configuration_revision=revision, intent=intent), review
        # Keyed by the values: settings corrected after a refused key are a new change, never a replay.
        command, review = _once(record, "inputs:values:" + _digest(plain)[:16], build)
        _completed(configuration.execute_mcp_configuration_command(owner_id=ctx.mcp_owner_id, key=command["command_id"],
            command=command, validate=ctx.validate, validate_review=_bound(review), target=record["target"]))
    if keeping or not (keys or secret):
        return "done"
    bindings = [{"kind": b["kind"], "name": b["name"], "key": b["key"], "prefix": b.get("prefix", "")} for b in legacy]
    bindings += [{"kind": "input", "name": key, "key": key, "prefix": ""} for key in secret]
    revision = _revision(ctx, record)
    review = review_auth(server_id=record["server_id"], configuration_revision=revision, action="start", mode="api_key",
                         label=record["name"], bindings=bindings, validate=ctx.validate, target=record["target"])
    record["_commands"]["inputs:key"] = {"command_id": str(uuid4())}
    _save(record)
    result = execute_auth(owner_id=ctx.owner_id, command_id=record["_commands"]["inputs:key"]["command_id"],
        server_id=record["server_id"], configuration_revision=revision, action="start", mode="api_key", label=record["name"],
        bindings=bindings, values={**keys, **secret}, validate=ctx.validate, validate_review=_bound(review),
        target=record["target"])
    if result["state"] != "signed_in":
        raise PlanError("key_refused", "The key couldn't be saved. Check it and try again.")
    return "done"


def _auth_key(step: dict) -> str:
    """Each sign-in step's own command: signing in, and allowing changes later."""
    return "_auth" if step["type"] == "sign_in" else "_auth_" + step["id"]


def _limited(record: dict) -> bool:
    """Whether its sign-in was made to look things up only."""
    return (_saved(record["target"], record["server_id"])[1].get("auth") or {}).get("read_only") is True


def _reads_why(cfg: dict, name: str) -> str:
    """Why a sign-in only reads: that was all Row-Bot asked for, or all it was given."""
    if permissions.asked_reads_only(cfg) is False:
        return (f"{name} allowed looking things up and using credits only." if permissions.paid(cfg)
                else f"{name} allowed read access only.")
    return (f"{name} was asked for what you ticked only." if permissions.ticked(cfg)
            else f"{name} was asked for read access only.")


def _wants_changes(record: dict) -> bool:
    cfg = _saved(record["target"], record["server_id"])[1]
    catalog = (cfg.get("tools") or {}).get("catalog") or {}
    return record["preset"] != "read_only" or any(
        state != "off" and _beyond_sign_in(cfg, name, catalog.get(name) or {})
        for name, state in (record.get("overrides") or {}).items())


def _beyond_sign_in(cfg: dict, name: str, tool: dict) -> bool:
    """Whether a tool needs more than a sign-in made to look things up: a change, or using credits the person
    didn't allow when signing in."""
    if presets.spends(tool):
        return not permissions.may_spend(cfg, name)
    return tool.get("effect") != "read_only" and (bool(tool.get("destructive")) or not permissions.may_spend(cfg, name))


def _mcp_sign_in(ctx: Context, record: dict, step: dict) -> str:
    from row_bot.application.client_mcp_auth import execute_auth, review_auth
    key = _auth_key(step)
    if record.get(key):
        seen = _observe_sign_in(ctx, record, step)
        if seen == "expired":
            raise PlanError("sign_in_expired")
        if seen == "failed":
            raise PlanError("sign_in_failed", step["message"] or "Sign-in didn't finish. Try again.")
        if seen == "resume" and step["type"] == "allow_changes":
            # Signed in to make changes: check the connection with it, then what it can do now.
            next(s for s in record["steps"] if s["type"] == "test")["state"] = "pending"
        return "done" if seen == "resume" else "sign_in"
    if step["type"] == "allow_changes" and not _wants_changes(record):
        return "skipped"
    if not ctx.redirect_uri and not ctx.remote:
        raise PlanError("mcp_auth_callback_unavailable", "Signing in needs Row-Bot open on this computer.")
    chosen = _sign_in_client(ctx, record, step)
    if chosen is False:
        return "inputs"
    client, callback, delivery = chosen
    revision = _revision(ctx, record)
    review = review_auth(server_id=record["server_id"], configuration_revision=revision, action="start", mode="oauth",
                         label=record["name"], validate=ctx.validate, target=record["target"])
    # Reads only when the person chose to look things up before signing in, or its last sign-in did. Signing in
    # again asks for what that one asked for, never less: it may have been given less, or be set to look things up.
    cfg = _saved(record["target"], record["server_id"])[1]
    again = record["intent"] == "sign_in" or not record.get("_chose") and _has_access(cfg.get("tools") or {})
    asked = permissions.asked_reads_only(cfg) if again else None
    read_only = step["type"] == "sign_in" and (
        asked if asked is not None else record["preset"] == "read_only" or not record.get("_chose") and _limited(record))
    # Permissions that use credits: those ticked now; with nothing chosen now, those its last sign-in had.
    also = tuple(sorted({*record.get("_spends", []), *([] if record.get("_chose") else permissions.ticked(
        _saved(record["target"], record["server_id"])[1]))})) if read_only else ()
    record[key] = str(uuid4())
    _save(record)
    result = execute_auth(owner_id=ctx.owner_id, command_id=record[key], server_id=record["server_id"],
        configuration_revision=revision, action="start", mode="oauth", label=record["name"], redirect_uri=callback,
        client=client, metadata_document=step["sign_in"].get("method") == "oauth_cimd", read_only=read_only, also=also,
        validate=ctx.validate, validate_review=_bound(review), target=record["target"], delivery=delivery)
    _show_sign_in(step, result)
    return "sign_in"


def _sign_in_client(ctx: Context, record: dict, step: dict) -> tuple[dict | None, str, str] | bool:
    """How Row-Bot signs in, where the service sends the browser after, and how that answer comes back.

    The client: the person's own OAuth app when the app needs one (or the person gave one before); otherwise
    Row-Bot's published client metadata (CIMD) or a client registered for this connection (DCR), whichever the
    server's sign-in service supports. ``False``: the person's own app is needed, so the step waits for its
    client ID and secret, which go only to the keychain.

    The answer (``client_mcp_auth.DELIVERIES``): the desktop app here signs in through this computer's browser
    and loopback address, as before. Another device signs in through its own browser: to Row-Bot's public HTTPS
    address when there is one and Row-Bot registers its own client there (only a registered client can list
    it); otherwise its browser ends on ``auth.PASTE_CALLBACK``, which the person pastes back, or the service
    gives a code to enter on its own page where it offers one (RFC 8628).

    Returns ``(client, callback, delivery)``.
    """
    from row_bot.mcp_client import auth
    cfg = _saved(record["target"], record["server_id"])[1]
    source = cfg.get("source") or {}
    required = source.get("oauth_client") == "required"
    public = ctx.redirect_uri if ctx.remote else ""

    def found() -> dict:
        if record.get("_signs_in") is None:
            try:
                record["_signs_in"] = auth.discover_sign_in(_address(cfg), reviewed=_reviewed_sign_in(cfg))
            except auth.McpAuthError:
                record["_signs_in"] = {"required": True}  # Unreachable now; the SDK's own discovery reports it when signing in.
        return record["_signs_in"]

    ref = (cfg.get("auth") or {}).get("credential_ref")
    if ref:
        try:
            saved = auth.read_credentials(ref)
        except auth.McpAuthError:
            saved = {}
        if saved.get("client_source") == "own" and saved.get("client"):
            step["sign_in"]["method"] = "oauth_client"  # Signing in again keeps the person's own app.
            client = saved["client"]
            if not ctx.remote:
                return client, ctx.redirect_uri, "this_computer"
            if public and public in (client.get("redirect_uris") or []):  # Set up from another device before 5.3.
                return client, public, "public"
            return client, auth.PASTE_CALLBACK, "device" if found().get("device") else "paste"
    signs_in = found() if ctx.remote or not required else None
    if not ctx.remote:
        callback = ctx.redirect_uri
    elif public and signs_in.get("dcr") and not required:
        callback = public  # Row-Bot registers itself with its public address: the browser comes back by itself.
    else:
        callback = auth.PASTE_CALLBACK
    cimd, dcr = bool(signs_in and signs_in.get("cimd")), bool(signs_in and signs_in.get("dcr"))
    device = callback == auth.PASTE_CALLBACK and ctx.remote and bool(signs_in and signs_in.get("device"))
    # The document where it lists this exact address; on another port, a server that registers clients records the
    # exact address instead, and one that only takes the document gets its portless loopback entry. A code needs a
    # registered client: the published document doesn't list that grant.
    covered = auth.document_redirect(callback)
    document = cimd and (covered == "listed" or covered == "loopback" and not dcr) and not (device and dcr)
    own = required or bool(signs_in and signs_in.get("metadata") is not None and not dcr and not document)
    delivery = ("this_computer" if not ctx.remote else "public" if callback == public
                else "device" if device and (own or dcr) else "paste")
    if not own:
        step["sign_in"]["method"] = "oauth_cimd" if document else "oauth_dcr"
        return None, callback, delivery
    step["sign_in"]["method"] = "oauth_client"
    # One callback address for the person's own app, whichever device signs in: this computer's browser reaches
    # it (any port), and another device's browser ends there for the address to be pasted back.
    step["inputs"] = [
        {"key": "client_id", "label": "Client ID", "secret": False, "required": True, "target": "header", "name": "client_id",
         "template": "", "default": "", "choices": [], "format": "string",
         "help_url": public_link(source.get("oauth_client_url")) or getattr(apps.match(facts._mcp_refs(cfg)), "docs_url", ""),
         "description": f"From an OAuth app you create for Row-Bot. Use {auth.PASTE_CALLBACK} as its callback URL."[:512]},
        {"key": "client_secret", "label": "Client secret", "secret": True, "required": False, "target": "header",
         "name": "client_secret", "template": "", "default": "", "choices": [], "format": "string", "help_url": "",
         "description": "Kept only in your system keychain."}]
    client_id, secret = str(ctx.inputs.get("client_id") or "").strip(), str(ctx.inputs.get("client_secret") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._~:/+=-]{1,256}", client_id) or len(secret) > 512 or any(c in secret for c in "\r\n\0"):
        step["message"] = f"{record['name']} needs your own OAuth app to sign in. Add its client ID to continue."
        return False
    step["message"] = ""
    return {"client_id": client_id, **({"client_secret": secret} if secret else {}), "redirect_uris": [callback],
            "token_endpoint_auth_method": "client_secret_post" if secret else "none",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}, callback, delivery


def _runtime_receipt(ctx: Context, record: dict, step: dict, stage: str) -> dict:
    command = record["_commands"][step["id"] + ":" + stage]
    return ctx.runtimes.receipt(owner_id=ctx.owner_id, runtime_id=step["runtime"]["id"], command_id=command["command_id"],
                                validate=ctx.validate)


def _mcp_runtime(ctx: Context, record: dict, step: dict) -> str:
    if step["runtime"]["id"] in PACKAGES:
        from row_bot.application.mcp_runtime_installation import inspect_mcp_package, prepare_mcp_package
        from row_bot.mcp_client import packages
        lock = record.setdefault("_locks", {}).get(step["id"])
        if lock is None:  # Exact versions and checksums, from the registry; nothing is installed or run.
            try:
                lock = packages.resolve(_saved(record["target"], record["server_id"])[1], check=ctx.validate)
            except (ValueError, OSError, TimeoutError) as error:
                raise PlanError("package_unresolved", _package_problem(str(error), ctx.remote)) from None
            record["_locks"][step["id"]] = lock
        step["review"] = packages.review(lock, remote=ctx.remote)
        if ctx.review_digest != lock["digest"] and step["id"] + ":package" not in record["_commands"]:
            step["message"] = "Check what will be installed, then continue."
            return "digest_changed"  # The person sees exactly what will be installed before it is.
        step["message"] = ""

        def build():
            revision = _revision(ctx, record)
            try:
                inspected = inspect_mcp_package(owner_id=ctx.owner_id, server_id=record["server_id"], configuration_revision=revision,
                                                target=record["target"], validate=ctx.validate, lock=lock)
            except ValueError as error:
                raise PlanError("package_unavailable", _package_problem(str(error), ctx.remote)) from None
            return {"command_id": str(uuid4()), "revision": revision, "preview_id": inspected["preview_id"],
                    "digest": inspected["digest"], "action_digest": inspected["action_digest"]}, inspected
        saved, review = _once(record, step["id"] + ":package", build)
        _completed(prepare_mcp_package(owner_id=ctx.owner_id, command_id=saved["command_id"], server_id=record["server_id"],
            configuration_revision=saved["revision"], preview_id=saved["preview_id"], digest=saved["digest"],
            target=record["target"], validate=ctx.validate, validate_review=_bound(review)))
        return "done"
    if ctx.runtimes is None or ctx.read_policy is None:
        raise PlanError("runtime_unavailable", "Setting up " + step["runtime"]["label"] + " needs Row-Bot open on this computer.")
    from row_bot.mcp_client import requirements
    runtime = step["runtime"]["id"]
    for stage in ("install", "resolve"):
        if step["id"] + ":" + stage not in record["_commands"]:
            continue
        receipt = _runtime_receipt(ctx, record, step, stage)
        if receipt["status"] != "completed":
            if receipt["status"] == "rejected" or receipt.get("installation", {}).get("quiesced"):
                raise PlanError("runtime_failed", "Setting up " + step["runtime"]["label"] + " didn't finish. Try again.")
            return "running"
        if stage == "install":
            return "done"
        break
    stage = "install" if step["id"] + ":resolve" in record["_commands"] else "resolve"
    if stage == "resolve" and step["id"] in record.get("_asks", ()):
        what = _DOWNLOADS.get(runtime, step["runtime"]["label"])
        step["review"] = {"summary": step["title"], "lines": [f"It needs {what}. Row-Bot downloads that and keeps it for its own "
                                                              "use."], "items": [], "digest": "sha256:" + _digest(["runtime", runtime])}
        if ctx.review_digest != step["review"]["digest"]:
            step["message"] = "Check what will be downloaded, then continue."
            return "digest_changed"
        step["message"] = ""
    source = record["_commands"][step["id"] + ":resolve"]["command_id"] if stage == "install" else None
    review = ctx.runtimes.review(owner_id=ctx.owner_id, runtime_id=runtime, operation=stage,
        resource_revision=requirements.runtime_install_revision(runtime), source_command_id=source,
        validate=ctx.validate, read_policy=ctx.read_policy)
    command = {"command_id": str(uuid4()), "type": "mcp.runtime." + stage, "payload": {"runtime_id": runtime,
               "source_command_id": source, "resource_revision": review.resource_revision, "action_digest": review.action_digest}}
    record["_commands"][step["id"] + ":" + stage] = command
    _save(record)
    ctx.runtimes.execute(command, owner_id=ctx.owner_id, key=command["command_id"], validate=ctx.validate,
        read_policy=ctx.read_policy,
        validate_review=lambda value: _bound({"action_digest": review.action_digest})({"action_digest": value.action_digest}))
    return "running"


def _address(cfg: dict) -> str:
    """The connection's address with the person's own values (a tenant) filled in."""
    return inputs.resolve(cfg, {}, partial=True)["url"] if cfg.get("inputs") else cfg.get("url", "")


def _reviewed_sign_in(cfg: dict) -> bool:
    """Whether the directory says this connection's app signs in, and the person gave it no header of their own."""
    return not cfg.get("headers") and apps.signs_in_at(_address(cfg))


def _stepped_up(record: dict) -> bool:
    """Whether this plan signed in again to make changes."""
    return any(s["type"] == "allow_changes" and s["state"] == "done" for s in record["steps"])


def _mcp_test(ctx: Context, record: dict, step: dict) -> str:
    # Once the check is sent, what is live is the check itself: continued early (from a second tab), it is left to end.
    if "test:probe" not in record["_commands"] and _disconnect(ctx, record, "test:disconnect") == "running":
        # A live session holds the app's connection, so a check beside it is refused (B350), and it may still use
        # old settings or an old sign-in. It ends before the check; the last step connects it again.
        return "running"
    sign_in = next((s for s in record["steps"] if s["type"] == "sign_in"), None)
    if sign_in is not None and sign_in["state"] == "skipped" and "_signs_in" not in record:
        # One unauthenticated request shows whether the app asks for a sign-in; if it does, sign in first.
        from row_bot.mcp_client.auth import McpAuthError, discover_sign_in
        try:
            cfg = _saved(record["target"], record["server_id"])[1]
            record["_signs_in"] = discover_sign_in(_address(cfg), reviewed=_reviewed_sign_in(cfg))
        except McpAuthError:
            record["_signs_in"] = {"required": False}  # Unreachable: the connection check says why.
        if record["_signs_in"]["required"]:
            sign_in.update(state="pending", message="")
            step["state"] = "pending"
            return "again"
        if record["_signs_in"].get("unpublished"):
            from row_bot.application.client_mcp_auth import PROBLEMS
            del record["_signs_in"]  # Trying again asks again.
            raise PlanError("sign_in_failed", PROBLEMS["mcp_sign_in_not_published"])
    outcome = _connection(ctx, record, "test:probe", "test")
    if outcome.get("state") == "tested":
        record["_test"] = outcome["command_id"]
        return "done"
    if outcome.get("state") == "failed" or outcome.get("code") == "mcp_connection_failed":
        raise _connection_failed(record)
    return "running"


def _saved(target: dict | None, server_id: str) -> tuple[str, dict]:
    from row_bot.application.capability_configuration_controls import _server_id
    from row_bot.mcp_client import config, targets
    saved = config.read_saved_configuration(targets.normalize(target))
    return next(((n, c) for n, c in saved.document.get("servers", {}).items() if _server_id(n) == server_id), ("", {}))


def _saved_names() -> frozenset[str]:
    from row_bot.mcp_client import config
    return frozenset(config.read_saved_configuration().document.get("servers", {}))


def _mcp_on() -> bool:
    from row_bot.mcp_client import config
    return config.read_saved_configuration(None).document.get("enabled") is True


def _connection_failed(record: dict) -> PlanError:
    """The connection failed: with what its program last wrote, when it wrote anything (F22)."""
    import sys
    from row_bot.application.capability_configuration_controls import _server_id
    runtime = sys.modules.get("row_bot.mcp_client.runtime")
    tails = runtime.stderr_tails() if runtime is not None else {}
    log = next((lines for name, lines in tails.items() if _server_id(name) == record["server_id"]), [])
    if any(_OLD_SDK.search(line) for line in log):
        return PlanError("mcp_connection_failed", "It didn't start: it looks like a Python server made for an older "
                         "version of the mcp package. Pin its mcp dependency to an earlier version, or ask its maker "
                         "for an update.", log)
    name = _saved(record["target"], record["server_id"])[0]
    status = runtime.get_passive_server_statuses((name,)).get(name, {}) if runtime is not None and name else {}
    problem = facts.START_PROBLEMS.get(status.get("start_problem") or "")
    if problem:
        return PlanError("mcp_connection_failed", problem + (" What it wrote says more." if log else ""), log)
    if status.get("sign_in_failed"):
        if any(s["type"] == "sign_in" for s in record["steps"]):
            return PlanError("mcp_connection_failed", f"{record['name']} didn't accept the sign-in. Close this, then sign "
                             "in again.")
        return PlanError("mcp_connection_failed", f"{record['name']} didn't accept the key. Check it and what it may "
                         "reach, then close this and add it again.")
    if unasked := _never_asked(record):
        return PlanError("mcp_connection_failed", f"{record['name']} needs its {unasked}, which its setup didn't ask for "
                         "when you added it. Remove it, then connect it again.", log)
    return PlanError("mcp_connection_failed", "It didn't start. What it wrote says why." if log else "", log)


def _never_asked(record: dict) -> str:
    """What the directory's recipe asks for now that this connection was added without: DBHub's database address,
    before its recipe declared it. "" for one that has it, or that the person starts their own way."""
    from row_bot.mcp_client.marketplace import CURATED_STARTER_CATALOG
    cfg = _saved(record["target"], record["server_id"])[1]
    source = cfg.get("source") or {}
    install = next((entry.install for entry in CURATED_STARTER_CATALOG
                    if source.get("marketplace") == "curated" and entry.id == source.get("id")), None) or {}
    if cfg.get("inputs") or (cfg.get("command"), cfg.get("args")) != (install.get("command"), install.get("args")):
        return ""
    lacking = [item["label"] for item in install.get("inputs") or []
               if item["required"] and item["target"] == "env" and not (cfg.get("env") or {}).get(item["name"])]
    return " and ".join(label[:1].lower() + label[1:] for label in lacking)


def _chats_on() -> bool:
    """Whether chats are offered connected apps' tools (half of the "Use apps" switch)."""
    from row_bot.application.native_mcp_controls import read_native_mcp_state
    return read_native_mcp_state().saved_enabled is True


def _chats_revision() -> str | None:
    from row_bot.application.native_mcp_controls import read_native_mcp_state
    return read_native_mcp_state().resource_revision


def _chats(ctx: Context, record: dict) -> None:
    """Let chats use apps, as the consent said: the same reviewed command "Use apps" sends."""
    from row_bot.application import native_mcp_controls as native

    def build():
        revision = native.read_native_mcp_state(validate=ctx.validate).resource_revision or ""
        review = native.review_native_mcp_command(revision, True, validate=ctx.validate)
        return _mcp_command("mcp.facade.control", resource_revision=revision, enabled=True), review
    command, review = _once(record, "enable:chats", build)
    _completed(native.execute_native_mcp_command(owner_id=ctx.mcp_owner_id, key=command["command_id"], command=command,
        validate=ctx.validate, validate_review=_bound(review)))


def _recipe(record: dict) -> str:
    """What runs and where it connects. Signing in moves an app between its full address and the one it keeps for
    looking things up: both are the same reviewed way."""
    cfg = _saved(record["target"], record["server_id"])[1]
    if apps.reads_only_at(cfg):
        cfg = {**cfg, "url": apps.way_of(cfg)[1].endpoint}
    defaults = {"transport": "stdio", "url": "", "command": "", "args": []}  # A saved configuration may spell these out.
    return _digest({key: cfg.get(key) or default for key, default in defaults.items()})


_LISTED = 256  # As many tools as Access lists (PlanStep's access).


def _listed(tools: list[dict]) -> list[dict]:
    """The tools Access lists. Past the limit, those that only look things up are left out first: what the person
    agrees to always shows the tools that change things or use credits."""
    if len(tools) <= _LISTED:
        return tools
    looks_up = [tool["effect"] == "read_only" and not presets.spends(tool) and not presets.locked(tool) for tool in tools]
    kept = sorted(range(len(tools)), key=lambda n: (looks_up[n], n))[:_LISTED]
    return [tools[n] for n in sorted(kept)]


def _note(target: dict | None, server_id: str, name: str, tools: list[dict]) -> str:
    from row_bot.mcp_client.conflicts import overlap_note
    saved = _saved(target, server_id)
    shown = name if len(name) <= 40 else name[:39] + "…"  # So the first two sentences always fit together.
    more, reads = _more_note(saved[0], shown, tools), ""
    if (saved[1].get("auth") or {}).get("read_only") is True:
        why, beyond = _reads_why(saved[1], shown), permissions.beyond(saved[1])
        allow = f"Allowing more asks {shown if len(shown) <= 28 else 'the app'} for your OK once more."
        cannot = f"It can't {beyond} yet. " if beyond else ""
        reads = f"{why} {cannot if len(more) + len(why) + len(cannot) + len(allow) < 254 else ''}{allow}"
    said = ""
    for note in (more, reads, overlap_note(*saved)):
        if note and len(said) + len(note) < 256:  # Whole sentences only: a note is never cut short.
            said = f"{said} {note}".strip()
    return said


def _more_note(server: str, name: str, tools: list[dict]) -> str:
    """Said, never silent: the app offers more tools than Row-Bot reads (runtime._list_pages' bounds) or lists here."""
    import sys
    runtime = sys.modules.get("row_bot.mcp_client.runtime")  # Not loaded: nothing connected to say so.
    read = runtime.get_passive_server_statuses((server,)).get(server, {}).get("tools_more") if runtime and server else 0
    if read:
        listed = f", and this list shows {_LISTED}" if len(tools) > _LISTED else ""
        return f"{name} offers more tools than Row-Bot can use: it has the first {read}{listed}."
    return f"This list shows {_LISTED} of {len(tools)} tools; the rest follow this access." if len(tools) > _LISTED else ""


def _marked(record: dict) -> tuple[str, dict]:
    """A saved connection, with the tools its reviewed way says use credits marked as the runtime treats them."""
    name, cfg = _saved(record["target"], record["server_id"])
    cfg = copy.deepcopy(cfg)
    permissions.mark_spending(cfg)
    return name, cfg


def _tools(ctx: Context | None, record: dict) -> list[dict]:
    """The tools to choose access for, with the safety recorded for each: tested ones while
    connecting, otherwise the ones already accepted."""
    if not record.get("_test"):
        catalog = (_marked(record)[1].get("tools") or {}).get("catalog") or {}
        return [{"name": n, "description": str(r.get("description") or ""), "effect": r.get("effect", "unknown"),
                 "destructive": bool(r.get("destructive")), "requires_approval": bool(r.get("requires_approval")),
                 **({"spends": True} if presets.pays(r) else {})}
                for n, r in sorted(catalog.items()) if isinstance(r, dict)]
    from row_bot.application.capability_catalog_controls import tested_tools
    try:
        return tested_tools(owner_id=ctx.mcp_owner_id, server_id=record["server_id"], test_command_id=record["_test"],
                            target=record["target"])
    except Exception as error:
        # A list Row-Bot couldn't keep is not a change since agreeing: say which it is.
        raise PlanError("tools_unreadable" if getattr(error, "code", "") == "mcp_catalog_unavailable"
                        else "plan_changed") from None


def _words(name: str) -> str:
    """A tool's name in words as chats say it ("createJiraIssue" -> "Create jira issue"), never squashed into one word."""
    words = " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).replace("_", " ").replace("-", " ").split())
    return words[:1].upper() + words[1:].lower()


def _tool_view(tool: dict, state: str, cfg: dict) -> dict:
    return {"name": tool["name"][:256], "title": _words(tool["name"])[:128],
            "description": sources.plain_text(tool.get("description", ""), 512),
            "effect": "spends" if presets.spends(tool) else tool["effect"], "state": state,
            "uses_credits": presets.pays(tool), "beyond_sign_in": _beyond_sign_in(cfg, tool["name"], tool),
            "always_asks": presets.locked(tool), "view": bool(tool.get("view")), "view_only": tool.get("view_only") is True}


def saved_connection(row: dict) -> dict:
    """An installed connection's saved settings, as they are."""
    return _saved(row.get("target"), row["owner_ref"])[1]


def current_access(row: dict) -> dict | None:
    """What an installed connection may do now, read from its saved settings only."""
    if row["kind"] != "mcp" or row["lifecycle"] == "available":
        return None
    record = {"target": row.get("target"), "server_id": row["owner_ref"]}
    cfg = _marked(record)[1]
    saved = cfg.get("tools") or {}
    tools = _tools(None, record)
    return {"preset": presets.current(saved) if saved.get("catalog") else presets.DEFAULT, "tools_digest": _digest(tools),
            "tools": [_tool_view(t, presets.actual(saved, t["name"]), cfg) for t in _listed(tools)],
            "note": _note(record["target"], record["server_id"], (row.get("app") or {}).get("name") or row["name"], tools),
            "limited": _limited(record)}


_STRICTEST = ("off", "ask", "first", "use")


def _mcp_access(ctx: Context, record: dict, step: dict) -> str:
    tools = _tools(ctx, record)
    digest, chosen = _digest(tools), record.get("overrides") or {}
    # An app that has its access keeps it: tools exactly as accepted stay as they are, and a new or changed one does no
    # more than ask. A choice that was made is followed for all of them, but gives none more than it had.
    cfg = _marked(record)[1]
    saved = (cfg.get("tools") or {}) if record.get("_test") else {}
    kept, limited = set(saved.get("accepted_names") or []), _limited(record)
    keeps = record["intent"] != "access" and _has_access(saved)
    picked = bool(record.get("_chose") or record.get("_picked"))

    def unchanged(tool: dict) -> bool:  # Accepted before, exactly as it is now.
        old = (saved.get("catalog") or {}).get(tool["name"])
        return (tool["name"] in kept and isinstance(old, dict) and old.get("description") == tool.get("description")
                and old.get("effect") == tool.get("effect") and presets.pays(old) == presets.pays(tool)
                and saved_schema_digest(old) == saved_schema_digest(tool))

    def state(tool: dict) -> str:
        if tool["name"] in chosen:
            return chosen[tool["name"]]
        if tool["name"] in kept:
            had = presets.actual(saved, tool["name"])
            if not keeps or unchanged(tool) and not picked:
                return had
            most = presets.tool_state(record["preset"], tool)
            if not unchanged(tool) and most in {"use", "first"} and not _looks_up(tool):
                most = "ask"
            return min(had, most, key=_STRICTEST.index)
        if ticked(tool):
            return "ask"
        new = presets.tool_state(record["preset"], tool)
        return "ask" if keeps and new in {"use", "first"} and not _looks_up(tool) else new

    def ticked(tool: dict) -> bool:
        """Looking things up, with this use of credits ticked (now, or for the sign-in it has): it asks, every time
        when it also changes something or Row-Bot can't tell what it does. One that deletes or shares stays off."""
        if (record["preset"] != "read_only" or tool["name"] in kept or tool.get("destructive") or tool.get("runs_code")
                or tool["effect"] == "read_only" and not presets.spends(tool)):
            return False
        if permissions.saved(cfg) is None:  # The service names no permissions: only the tick says so.
            return permissions.uses(cfg, tool["name"], record.get("_spends") or [])
        return permissions.may_spend(cfg, tool["name"]) and (
            limited or permissions.uses(cfg, tool["name"], record.get("_spends") or []))
    step["access"] = {"preset": record["preset"], "tools_digest": digest, "tools": [_tool_view(t, state(t), cfg) for t in _listed(tools)],
                      "note": _note(record["target"], record["server_id"], record["name"], tools), "limited": limited}
    fresh = [tool for tool in tools if not unchanged(tool)]
    if keeps and not picked:
        step["access"]["keeps"] = _keeps(saved, [(tool, state(tool)) for tool in fresh])
    # Checked again (new settings, or a sign-in that allows changes): tools exactly as accepted need no new review.
    if ctx.tools_digest == digest or (
            (keeps or record["intent"] in {"access", *_KEEPS_STATE}) and record.get("_test") and not fresh):
        if limited and record["intent"] != "access" and _wants_changes(record):
            # Its sign-in can't make changes: allowing them is its own sign-in, from its Access later.
            why = _reads_why(_saved(record["target"], record["server_id"])[1], record["name"])
            step["message"] = f"{why} Choose Read only for now."[:512]
            return "access"
        if any(map(ticked, tools)):  # Accepted with that choice, as if made tool by tool.
            record["overrides"] = {**{t["name"]: "ask" for t in tools if ticked(t)}, **chosen}
        if keeps:  # Accepting them again leaves earlier tools alone: what each does now, as shown, is said for it.
            record["overrides"] = {**{t["name"]: state(t) for t in tools if picked or not unchanged(t)}, **chosen}
        step["message"] = ""
        return "done"
    step["message"] = "The tools changed. Review them again." if ctx.tools_digest else "Review what this app can do, then allow it."
    return "access"


def _mcp_change(ctx: Context, record: dict, step: dict) -> str:
    """Turn a connection off, or remove a standalone one (with its saved key when cleanup was chosen)."""
    if record["intent"] == "turn_off":
        _policy(ctx, record, "enable:off", {"operation": "server_enabled", "server_id": record["server_id"], "enabled": False})
        return _disconnect(ctx, record)
    return _delete(ctx, record, record["server_id"], "enable:remove", cleanup=record["consent"]["cleanup"])


def _replace(ctx: Context, record: dict) -> str:
    """Switch's last step: remove the old connection and its saved key, only while the new one is connected and
    brings tools chats can use."""
    from row_bot.application.capability_runtime_controls import read_mcp_runtime_state
    old = record["_replaces"]
    if "replace:remove" not in record["_commands"]:
        if old["name"] not in _saved_names():
            return "done"  # Removed meanwhile.
        if read_mcp_runtime_state(record["server_id"], validate=ctx.validate, target=None).state != "connected":
            raise PlanError("switch_kept_old", f"The new {record['name']} isn't connected yet, so the old one is still here. "
                                               "Open the new one to finish it, then remove the old one.")
        tools = _saved(record["target"], record["server_id"])[1].get("tools") or {}
        if all(presets.actual(tools, name) == "off" for name in tools.get("catalog") or {}):
            raise PlanError("switch_kept_old", f"The new {record['name']} has no tools chats can use, so the old one is still "
                                               "here. Open the new one to see what it can do, or remove it and keep the old one.")
    _delete(ctx, record, old["server_id"], "replace:remove", cleanup=True)
    record["_done_message"] = "Switched. The old connection is removed."
    return "done"


def _delete(ctx: Context, record: dict, server_id: str, name: str, *, cleanup: bool) -> str:
    from row_bot.application import capability_configuration_controls as configuration
    if name not in record["_commands"]:
        _end_own_sign_ins(ctx, record, server_id)
        launch = _saved(record["target"], server_id)[1].get("managed_launch") or {}
        record["_package_folder"] = str(launch.get("id") or "")  # Saved with the command below: read before it's gone.

    def build():
        revision = _revision(ctx, record)
        intent = {"operation": "delete", "server_id": server_id, "delete_credentials": cleanup}
        review = configuration.review_mcp_configuration_command(revision, intent, validate=ctx.validate)
        return _mcp_command("mcp.configuration.save", configuration_revision=revision, intent=intent), review
    command, review = _once(record, name, build)
    _completed(configuration.execute_mcp_configuration_command(owner_id=ctx.mcp_owner_id, key=command["command_id"],
        command=command, validate=ctx.validate, validate_review=_bound(review)))
    if record.get("_package_folder"):
        from row_bot.mcp_client import config, packages
        packages.forget(record["_package_folder"], config.read_saved_configuration(None).document.get("servers", {}).values())
    from row_bot import storage_areas
    from row_bot.mcp_client import package_leftovers
    package_leftovers.clear_caches()  # With the last app of its kind, what npm or uv kept goes too.
    storage_areas.forget_sizes()
    return "done"


def _end_own_sign_ins(ctx: Context, record: dict, server_id: str) -> None:
    """Removing an app ends its own unfinished sign-in first: otherwise that sign-in, which can only ever save to
    the app being removed, holds up the removal as if another app were being set up (B338). Nothing is sent;
    a sign-in that may already have saved its account is recorded as such, and any other app's change still
    refuses the removal."""
    from row_bot.application.client_mcp_auth import cancel_auth
    from row_bot.mcp_client import targets
    from row_bot.mcp_client.auth import McpAuthError
    from row_bot.runtime import admissions
    pending = admissions.read_unfinished_target_commands(targets.admission_target(record["target"]))
    for command in pending["items"]:
        if command["type"] != "mcp.auth.start" or not facts.own(command["owner_id"], ctx.owner_id, ctx.mcp_owner_id):
            continue
        receipt = admissions.read_command_receipt(command["owner_id"], command["command_id"]) or {}
        if receipt.get("server_id") != server_id:
            continue
        try:
            cancel_auth(owner_id=command["owner_id"], command_id=command["command_id"], validate=ctx.validate)
        except McpAuthError:
            pass  # Unreadable: it stays unfinished, and the removal says another change must finish first.


def _disconnect(ctx: Context, record: dict, name: str = "enable:disconnect") -> str:
    """Turning off also stops a live session, so the connection really stops and can be checked again later."""
    from row_bot.application.capability_runtime_controls import read_mcp_runtime_state
    live = None
    if name not in record["_commands"]:
        live = read_mcp_runtime_state(record["server_id"], validate=ctx.validate, target=record["target"])
        if live.runtime_id is None or live.state in {"stopping", "stopped", "missing"}:
            return "done"
    outcome = _connection(ctx, record, name, "disconnect", live)
    return "done" if outcome.get("state") in {"stopped", "missing"} or outcome.get("status") == "completed" else "running"


def _mcp_enable(ctx: Context, record: dict, step: dict) -> str:
    from row_bot.application import capability_catalog_controls as catalog
    from row_bot.application.capability_policy_controls import read_mcp_policy
    if step["id"] == "replace":
        return _replace(ctx, record)
    if record["intent"] in _DONE:
        return _mcp_change(ctx, record, step)
    if (record["intent"] not in {"access", *_KEEPS_STATE} and record["target"] is None and not record["consent"].get("turns_on_mcp")
            and not _mcp_on()):
        raise PlanError("plan_changed")  # Turning MCP on was not part of this consent.
    chosen = record.get("overrides") or {}
    if record.get("_test"):
        def build():
            revision = _revision(ctx, record)
            review = catalog.review_mcp_catalog_command(owner_id=ctx.mcp_owner_id, configuration_revision=revision,
                server_id=record["server_id"], test_command_id=record["_test"], validate=ctx.validate,
                target=record["target"], preset=record["preset"], overrides=chosen or None)
            return _mcp_command("mcp.catalog.accept", configuration_revision=revision, server_id=record["server_id"],
                                test_command_id=record["_test"], preset=record["preset"],
                                **({"overrides": chosen} if chosen else {})), review
        command, review = _once(record, "enable:accept", build)
        _completed(catalog.execute_mcp_catalog_command(owner_id=ctx.mcp_owner_id, key=command["command_id"], command=command,
            validate=ctx.validate, validate_review=_bound(review), target=record["target"]))
    if record["intent"] in _KEEPS_STATE:
        # Saving settings, or signing in again, never turns anything on: an app that was off stays off, and so does
        # MCP if it was switched off meanwhile. (Saving a setting pauses the app itself; it is switched back on below.)
        saved = "Settings saved." if record["intent"] == "settings" else "Signed in again."
        if record.get("_keep_off") or (record["target"] is None and not _mcp_on()):
            record["_done_message"] = saved + " It stays off until you turn it on."
            return "done"
        record["_done_message"] = saved
    elif record["intent"] == "access":
        _policy(ctx, record, "enable:preset", {"operation": "preset", "server_id": record["server_id"], "preset": record["preset"],
                                               **({"overrides": chosen} if chosen else {})})
        # Signed in again to make changes: it reconnects with that sign-in below, or when an app that's off is turned on.
        if not _stepped_up(record) or (record["target"] is None and not _mcp_on()) or read_mcp_policy(
                server_id=record["server_id"], validate=ctx.validate, target=record["target"]).server_enabled is not True:
            return "done"
    state = read_mcp_policy(server_id=record["server_id"], validate=ctx.validate, target=record["target"])
    if state.server_enabled is not True:
        _policy(ctx, record, "enable:server", {"operation": "server_enabled", "server_id": record["server_id"], "enabled": True})
    if record["target"] is None and state.global_enabled is not True:
        _policy(ctx, record, "enable:global", {"operation": "global_enabled", "enabled": True})
    if (record["intent"] not in _KEEPS_STATE and record["target"] is None and "enable:chats" not in record["_commands"]
            and not _chats_on()):
        if record["consent"].get("turns_on_chats") and record.get("_chats") == _chats_revision():
            from row_bot.application.native_mcp_controls import NativeMcpError
            try:
                _chats(ctx, record)
            except NativeMcpError:
                if "enable:chats" in record["_commands"]:
                    raise  # Sent: its outcome is settled like any other owner command's.
        if not _chats_on():  # Not agreed, or it couldn't be turned on now: the person can, with one switch.
            record["_done_message"] = _CHATS_OFF
    if record["target"] is not None:
        from row_bot.plugins.state import is_plugin_enabled
        if not is_plugin_enabled(record["target"]["plugin_id"]):
            return "done"  # Turning the package on connects it.
    from row_bot.application.capability_runtime_controls import read_mcp_runtime_state
    if "enable:connect" not in record["_commands"] and read_mcp_runtime_state(
            record["server_id"], validate=ctx.validate, target=record["target"]).state == "connected":
        return "done"
    outcome = _connection(ctx, record, "enable:connect", "connect")
    if outcome.get("state") == "connected":
        return "done"
    if outcome.get("code") == "mcp_connection_failed" or outcome.get("state") in {"failed", "dependency_missing", "stopped"}:
        raise _connection_failed(record)
    return "running"


def _done(*_args) -> str:
    return "done"


def _latest(record: dict, step: dict) -> str:
    """Nothing newer: skip the change and say so."""
    step["message"] = "You have the latest version."
    next(s for s in record["steps"] if s["type"] == "enable")["state"] = "skipped"
    record["_done_message"] = step["message"]
    return "done"


def _skill_test(ctx: Context, record: dict, step: dict) -> str:
    from row_bot.application import client_skill_hub as hub
    reference = record["reference"]
    if record["intent"] == "update":  # Read the newest version from its source now, after consent.
        name = record["item_id"].removeprefix("skill:")
        saved, _ = _once(record, "test:review", lambda: ({"command_id": str(uuid4()),
                                                          "revision": hub._record_revision(_hub_record_named(name))}, {}))
        result = hub.execute_public_skill_maintenance(owner_id=ctx.owner_id, command_id=saved["command_id"], name=name,
            expected_revision=saved["revision"], action="review_update", validate=ctx.validate)
        summary = result.get("update_preview")
        if summary is None:
            raise PlanError("skill_preview_expired")
        if not summary.get("changes"):
            return _latest(record, step)
        record["_skill"] = {"preview_id": summary["preview_id"], "content_hash": summary["content_hash"], "revision": saved["revision"]}
    elif reference.get("install_ref"):  # A featured skill: read its pinned folder now, after consent.
        summary = hub.preview_skill_reference(owner_id=ctx.owner_id, install_ref=reference["install_ref"], name=reference["name"],
                                              publisher=reference["publisher"])
    elif reference.get("upload"):
        summary = hub.preview_uploaded_skill(owner_id=ctx.owner_id, upload=reference["upload"])
    elif reference.get("link"):
        summary = hub.preview_skill_link(owner_id=ctx.owner_id, link=reference["link"])
    else:
        summary = hub.preview_public_skill(owner_id=ctx.owner_id, revision=reference["revision"], entry_id=reference["entry_id"])
    if summary["scan"]["blocked"]:
        raise PlanError("skill_blocked", "Row-Bot's safety check blocked this skill.")
    record.setdefault("_skill", {"preview_id": summary["preview_id"], "content_hash": summary["content_hash"]})
    files = summary.get("review_files") or []
    step["message"] = f"{len(files)} files checked." + (f" {sum(f['executable'] for f in files)} scripts; adding never runs them."
                                                       if any(f["executable"] for f in files) else "")
    return "done"


def _hub_record_named(name: str):
    from row_bot.skills_hub.provenance import get_record
    record = get_record(name)
    if record is None:
        raise PlanError("plan_changed")
    return record


_PERMISSIONS = {"network": "use the internet", "files": "read and change files", "account": "use your accounts",
                "external_send": "send messages or posts for you", "messaging": "use your messaging channels",
                "memory_documents": "read your memory and documents"}


def _kept_secret(remote: bool) -> str:
    """Where a key is kept: this computer's keychain, or encrypted on the server (U7)."""
    return f"kept encrypted {on_server(remote=True)}" if remote else "kept in your system keychain"


def _package_review(summary: dict, remote: bool) -> dict:
    """What a package declares, shown in place before it is added: the code it runs, what it starts or
    connects to, what it may do, and its skills. Only that exact package (its tree digest) is added."""
    where = on_server(remote=remote)
    lines = [f"Runs its own code {where} for: {', '.join(summary['tools'])}."] if summary["tools"] else []
    lines += [f"Connects to {server['url']}." if server["url"] else
              f"Runs {' '.join([server['command'], *server['args']])} {where}." for server in summary["servers"]]
    permissions = {**_PERMISSIONS, "shell_processes": "run programs " + where}
    lines += ["Asks to " + ", ".join(permissions.get(name, name) for name in summary["permissions"]) + "."]         if summary["permissions"] else []
    lines += ["Adds skills: " + ", ".join(skill["name"] for skill in summary["skills"]) + "."] if summary["skills"] else []
    lines += [f"Says it comes from {summary['publisher']}; Row-Bot hasn't checked that."] if summary["publisher"] else []
    return {"summary": f"{summary['name']} {summary['version']}", "lines": [line[:256] for line in lines], "items": [],
            "digest": summary["tree_digest"]}


def _package_test(ctx: Context, record: dict, step: dict) -> str:
    from row_bot.plugins.hermes_catalog import inspect_package
    reference = record["reference"]
    if record["intent"] == "fix" or step["id"] == "check":  # The package's own local check, nothing more.
        from row_bot.application.plugin_commands import read_plugin_detail
        if step["id"] == "check" and _needs_settings(read_plugin_detail(_plugin_id(record), validate=ctx.validate)):
            # Its settings come first (in its advanced settings): checking it now could only fail.
            for later in record["steps"]:
                if later["id"] in {"check", "turn_on"}:
                    later.update(state="skipped", message="")
            step["message"] = "Add its settings, then finish setting it up."
            return "skipped"
        result = _plugin_command(ctx, record, step["id"] + ":check", "plugin.test")
        if result.get("status") == "accepted":
            return "running"
        _completed(result)
        if read_plugin_detail(_plugin_id(record), validate=ctx.validate)["health"]["status"] != "passed":
            raise PlanError("package_failed", "The package's check didn't pass. Open its advanced settings to see why.")
        step["message"] = "Checks passed."
        return "done"
    summary = record.get("_inspected")  # Read once; continuing after the review never fetches it again.
    if summary is None and record["intent"] == "update":
        # A package updates from where it came: a marketplace package against the marketplace's checksum, a Hermes
        # package to the catalog's pin (never the repository's head), a package from a link from that link.
        from row_bot.plugins import hermes_catalog
        from row_bot.plugins.state import get_plugin_package_state, package_origin
        plugin_id = record["item_id"].removeprefix("plugin:")
        origin = package_origin(plugin_id)
        listed = next((e for e in hermes_catalog.read_catalog()["entries"] if reference.get("identity")
                       and "plugin:" + e["source_identity"] == reference["identity"].rsplit("@", 1)[0]), None)
        if origin == "hermes" and listed is None:
            raise PlanError("package_unlisted", "This package has left its catalog, so Row-Bot won't update it.")
        source = "marketplace:" + plugin_id if origin == "marketplace" else listed["id"] if listed else reference["source_url"]
        summary = inspect_package(owner_id=ctx.owner_id, reference=source)
        if summary["plugin_id"] != plugin_id:
            raise PlanError("plan_changed")
        if summary["tree_digest"] == get_plugin_package_state(plugin_id).get("digest"):
            return _latest(record, step)
    elif summary is None:
        if reference.get("reference", "").startswith("hermes:"):
            from row_bot.plugins import hermes_catalog
            listed = next((e for e in hermes_catalog.read_catalog()["entries"] if e["id"] == reference["reference"]), None)
            if listed is None or (listed["pin"], listed["source_identity"]) != (reference.get("pin"), reference.get("identity")):
                raise PlanError("plan_changed")  # The catalog moved since consent: never fetch another version.
        summary = inspect_package(owner_id=ctx.owner_id, reference=reference.get("upload") or reference["reference"],
                                  local=bool(reference.get("upload")))
    record["_inspected"] = summary
    record["_package"] = {"preview_id": summary["preview_id"], "plugin_id": summary["plugin_id"]}
    step["review"] = _package_review(summary, ctx.remote)
    if ctx.review_digest != summary["tree_digest"]:
        step["message"] = "Check what this package does, then continue."
        return "digest_changed"
    step["message"] = _package_contents(summary)
    return "done"


def _package_contents(summary: dict) -> str:
    """What a package adds, by kind, naming only the kinds it has."""
    counts = [(len(summary["tools"]), "tool"), (len(summary["skills"]), "skill"), (len(summary["servers"]), "connection")]
    found = [f"{count} {word}{'' if count == 1 else 's'}" for count, word in counts if count]
    if not found:
        return "It adds no tools, skills or connections."
    return "Found " + (f"{', '.join(found[:-1])} and {found[-1]}" if len(found) > 1 else found[0]) + "."


def _lifecycle(ctx: Context, record: dict, name: str, action: str, preview_id: str = "") -> dict:
    """One package lifecycle command (install, update, remove, purge), recorded before it is sent."""
    from row_bot.application.client_plugin_lifecycle import execute_plugin_lifecycle, review_plugin_lifecycle
    plugin_id = record.get("_package", {}).get("plugin_id") or record["item_id"].removeprefix("plugin:")

    def build():
        review = review_plugin_lifecycle(action, plugin_id, validate=ctx.validate, owner_id=ctx.owner_id, preview_id=preview_id)
        from row_bot.plugins.lifecycle_review import NO_CHANGES
        declared = [line for line in review.get("changes") or [] if not line.startswith("File ") and line != NO_CHANGES]
        if action == "update" and declared:  # New access is never granted by an update; it needs its own review.
            raise PlanError("update_needs_review", "This update changes what the package can do. Remove it and add it again "
                                                   "to review the changes.")
        return {"command_id": str(uuid4()), "action": action, "plugin_id": plugin_id, "preview_id": preview_id,
                "revision": review["revision"]}, review
    command, _ = _once(record, name, build)
    result = execute_plugin_lifecycle(dict(command), owner_id=ctx.owner_id, validate=ctx.validate)
    if result.get("status") == "uncertain":
        raise PlanError("change_unconfirmed")
    if result.get("status") != "completed":
        raise PlanError("package_not_changed", str(result.get("message") or "The package couldn't be changed."))
    return result


def _add(ctx: Context, record: dict, step: dict) -> str:
    if record["kind"] == "skill":
        from row_bot.application.client_skill_hub import install_previewed_skill
        saved, _ = _once(record, "enable:add", lambda: ({"command_id": str(uuid4())}, {}))
        result = install_previewed_skill(owner_id=ctx.owner_id, command_id=saved["command_id"],
            preview_id=record["_skill"]["preview_id"], content_hash=record["_skill"]["content_hash"], make_available=True,
            validate=ctx.validate)
        if not result.get("success"):
            raise PlanError("skill_not_added", str(result.get("message") or "The skill couldn't be added."))
        record["installed_id"] = "skill:" + str(result.get("skill_name") or "")
        step["message"] = "Added and turned on."
        return "done"
    _lifecycle(ctx, record, "enable:install", "install", record["_package"]["preview_id"])
    record["installed_id"] = "plugin:" + record["_package"]["plugin_id"]
    return "done"


def _switch(ctx: Context, record: dict, step: dict) -> str:
    """Switch an installed skill or package on or off through its owner command."""
    value = record["intent"] != "turn_off"
    if record["kind"] == "skill":
        from row_bot import skills
        from row_bot.application.skill_commands import execute_skill_command, review_skill_command
        payload = {"revision": skills.read_client_skills()["revision"], "name": record["item_id"].removeprefix("skill:"),
                   "preference": "availability", "value": value}
        result = _skill_command(ctx, record, "enable:skill", "skill.preference", payload, review_skill_command, execute_skill_command)
    else:
        result = _plugin_command(ctx, record, step["id"] + ":package", "plugin.enable" if value else "plugin.disable")
    if result.get("status") == "accepted":
        return "running"
    _completed(result)
    return "done"


def _plugin_command(ctx: Context, record: dict, name: str, kind: str) -> dict:
    """One package command (test, enable, disable), reviewed in this run and recorded before it is sent."""
    from row_bot.application.plugin_commands import execute_plugin_command, read_plugin_detail, review_plugin_command
    plugin_id = _plugin_id(record)

    def build():
        payload = {"plugin_id": plugin_id, "revision": read_plugin_detail(plugin_id, validate=ctx.validate)["revision"]}
        review = review_plugin_command(kind, payload, validate=ctx.validate)
        return {"command_id": str(uuid4()), "type": kind, "payload": {**payload, "action_digest": review["action_digest"]}}, review
    command, review = _once(record, name, build)
    result = execute_plugin_command(owner_id=ctx.owner_id, key=command["command_id"], command=command,
        validate=ctx.validate, validate_review=_bound(review))
    if result.get("status") == "partial":
        # Sending it again only replays this receipt. One still in flight leaves the plan uncertain (reads
        # reconcile it); one that ended says what failed.
        raise PlanError(result.get("code") or "plugin_operation_unconfirmed",
                        _UNCONFIRMED[kind].format(name=record["name"]) + " Try again; if it happens again, "
                        "Row-Bot's log has the details.")
    return result


def _skill_command(ctx: Context, record: dict, name: str, kind: str, payload: dict, review_command, execute_command) -> dict:
    def build():
        review = review_command(kind, payload, validate=ctx.validate)
        return {"command_id": str(uuid4()), "type": kind, "payload": {**payload, "review_id": "plan"}}, review
    command, review = _once(record, name, build)
    return execute_command(command, owner_id=ctx.owner_id, authority_id=ctx.owner_id, key=command["command_id"],
        validate=ctx.validate, validate_action=lambda _kind: None, validate_review=lambda _original, value: _bound(review)(value))


def _remove(ctx: Context, record: dict, step: dict) -> str:
    """Owned-only removal: a skill's own files, or a package and its parts; data stays unless cleanup was chosen."""
    if record["kind"] == "plugin":
        if record["reference"].get("lifecycle") != "data_retained":
            _lifecycle(ctx, record, "enable:remove", "remove")
        if record["consent"]["cleanup"]:
            _lifecycle(ctx, record, "enable:purge", "purge")
        return "done"
    from row_bot.application import client_skill_hub as hub
    from row_bot.skills_hub.provenance import get_record
    name = record["item_id"].removeprefix("skill:")
    if get_record(name) is not None or "enable:uninstall" in record["_commands"]:
        saved, _ = _once(record, "enable:uninstall", lambda: ({"command_id": str(uuid4()),
                                                               "revision": hub._record_revision(_hub_record_named(name))}, {}))
        result = hub.execute_public_skill_maintenance(owner_id=ctx.owner_id, command_id=saved["command_id"], name=name,
            expected_revision=saved["revision"], action="uninstall", confirmed=True, validate=ctx.validate)
        if not result.get("success"):
            raise PlanError("skill_not_removed", "The skill couldn't be removed. Try again.")
        return "done"
    from row_bot.application.skill_commands import execute_skill_command, read_skill_detail, review_skill_command
    detail = read_skill_detail(name, validate=ctx.validate)
    payload = {"revision": detail["library_revision"], "name": name, "skill_revision": detail["skill"]["revision"]}
    _completed(_skill_command(ctx, record, "enable:delete", "skill.delete", payload, review_skill_command, execute_skill_command))
    return "done"


def _update(ctx: Context, record: dict, step: dict) -> str:
    if record["kind"] == "plugin":
        _lifecycle(ctx, record, "enable:update", "update", record["_package"]["preview_id"])
        return "done"
    from row_bot.application import client_skill_hub as hub
    saved, _ = _once(record, "enable:update", lambda: ({"command_id": str(uuid4())}, {}))
    result = hub.execute_public_skill_maintenance(owner_id=ctx.owner_id, command_id=saved["command_id"],
        name=record["item_id"].removeprefix("skill:"), expected_revision=record["_skill"]["revision"], action="update",
        preview_id=record["_skill"]["preview_id"], content_hash=record["_skill"]["content_hash"], validate=ctx.validate)
    if not result.get("success"):
        raise PlanError("skill_not_updated", "The update couldn't be applied. Try again.")
    return "done"


def _plugin_id(record: dict) -> str:
    """The package a plan works on: the one it added (a link's or a catalog's), else its installed item's."""
    return record.get("_package", {}).get("plugin_id") or record["item_id"].removeprefix("plugin:")


def _needs_settings(detail: dict) -> bool:
    """Whether an installed package still needs a required setting or key before it can run."""
    return any(field["required"] and not field["configured"] for field in [*detail["settings"], *detail["secrets"]])


def _enable(ctx: Context, record: dict, step: dict) -> str:
    if step["id"] == "turn_on":  # An added package, checked: turned on, as Finish setting up turns it on.
        return _switch(ctx, record, step)
    return {"turn_on": _switch, "turn_off": _switch, "fix": _switch, "remove": _remove, "update": _update}.get(
        record["intent"], _add)(ctx, record, step)


_HANDLERS: dict[tuple[str, str], Callable[[Context, dict, dict], str]] = {
    ("mcp", "consent"): _mcp_consent, ("mcp", "inputs"): _mcp_inputs, ("mcp", "runtime"): _mcp_runtime,
    ("mcp", "sign_in"): _mcp_sign_in, ("mcp", "allow_changes"): _mcp_sign_in, ("mcp", "test"): _mcp_test,
    ("mcp", "access"): _mcp_access, ("mcp", "enable"): _mcp_enable,
    ("mcp", "local_app_check"): _local_app, ("plugin", "local_app_check"): _local_app,
    ("skill", "consent"): _done, ("skill", "test"): _skill_test, ("skill", "enable"): _enable,
    ("plugin", "consent"): _done, ("plugin", "test"): _package_test, ("plugin", "enable"): _enable,
}
