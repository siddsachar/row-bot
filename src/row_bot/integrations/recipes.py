"""Setup recipes written by the app catalog itself. A way of ``apps.json`` that names a ``recipe`` no one wrote by
hand in ``recommended_servers.json`` gets it here, from its own reviewed address, sign-in and settings, so each
address is kept in one place. Hand-written recipes stay for what a way can't say (a tested sign-in, tool limits)."""
from __future__ import annotations

from collections.abc import Iterable
import re
from typing import Any
from urllib.parse import urlsplit

from row_bot.integrations import apps, inputs

_LISTED = {"productivity": "Productivity", "developer": "Developer", "data": "Data & Research", "design": "Design",
           "communication": "Communication", "finance": "Finance", "local_tools": "Reference / Advanced"}


def region_address(way: apps.Way) -> tuple[str, dict]:
    """One address for all of a way's regions, and the choice that fills it: under the vendor's own domain where the
    regions share one (``{region}.elevenlabs.io``), otherwise between whole reviewed hosts (Datadog's .com and .eu)."""
    parts = [urlsplit(region.endpoint) for region in way.regions]
    hosts, rests = [part.netloc for part in parts], {part.path + ("?" + part.query if part.query else "") for part in parts}
    if len(rests) != 1:
        raise ValueError("regions_differ")
    shared: list[str] = []
    for labels in zip(*(reversed(host.split(".")) for host in hosts)):
        if len(set(labels)) != 1:
            break
        shared.insert(0, labels[0])
    suffix = ".".join(shared)
    suffix = "" if len(shared) < 2 or suffix in hosts or inputs.public_suffix(suffix) else "." + suffix
    found = inputs.declaration("region", target="url_variable", name="region", label="Where your account is",
                               description="Each region is a separate address with its own accounts.", required=True,
                               default=hosts[0].removesuffix(suffix), choices=[host.removesuffix(suffix) for host in hosts],
                               choice_labels=[region.label for region in way.regions])
    return "https://{region}" + suffix + rests.pop(), found


def _install(app: apps.App, way: apps.Way) -> dict[str, Any]:
    declared = [inputs.declaration(**item) for item in way.inputs]
    install: dict[str, Any]
    if way.kind == "hosted":
        address = way.endpoint
        if way.regions:
            address, region = region_address(way)
            declared.insert(0, region)
        install = {"transport": way.transport or "streamable_http", "url": address}
        fields, target = "headers", "header"
    else:
        install = {"transport": "stdio", "command": way.command[0], "args": list(way.command[1:])}
        fields, target = "env", "env"
    known = {item["key"] for item in declared}
    for name, value in way.fields:
        for key in re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", value):
            if key not in known:  # A header or variable's own blank is a key, kept in the keychain.
                known.add(key)
                declared.append(inputs.declaration(key, target=target, name=name, secret=True, required=True,
                    label="API key" if key == "api_key" else inputs.label(key, (app.name,)), help_url=app.key_url))
    return {**install, **({fields: dict(way.fields)} if way.fields else {}), **({"inputs": declared} if declared else {})}


def _pinned(way: apps.Way) -> str:
    """The version a local way's command names (``@vendor/server@1.2.3``)."""
    name = way.package.partition(":")[2]
    found = next((arg.lower().removeprefix(name) for arg in way.command if name and arg.lower().startswith(name)), "")
    return found.lstrip("@=:")


def _notes(app: apps.App, way: apps.Way) -> list[str]:
    key = f"Uses a {app.name} key, kept in your system keychain." if way.auth == "api_key" else ""
    sends = (f"Requests and the data you choose go to {app.publisher} under its terms." if way.kind == "hosted" else
             f"Runs on this computer and talks to {app.publisher} with what you give it." if way.auth != "none" else "")
    return [note for note in (way.note, key, sends) if note]


def written(known: Iterable[str]) -> list[dict[str, Any]]:
    """A recipe for every way that still works and names one nobody wrote by hand (``known``)."""
    known, found = set(known), []
    for app in apps.catalog()[0].values():
        for way in app.ways:
            if not way.recipe or way.recipe in known or way.lifecycle in apps.ENDED:
                continue
            reads = way.effect == "reads"
            found.append({
                "id": way.recipe, "name": way.name or app.name, "description": way.summary or app.summary, "source": "curated",
                "url": way.docs_url or app.docs_url, "publisher": app.publisher, "classification": "official",
                "category": _LISTED[app.category], "trust_tier": "official_vendor",
                "risk_level": "high" if way.effect == "money" else "low" if reads else "medium",
                "action_scope": "read_only" if reads else "destructive_possible" if way.effect == "money" else "read_write",
                "transport": "stdio" if way.kind == "local" else way.transport or "streamable_http",
                "requires_auth": way.auth != "none", "recommended": False, "capabilities": list(way.tools), "overlaps_native": [],
                "last_reviewed": way.reviewed, "notes": _notes(app, way), "install": _install(app, way),
                "metadata": {"auth_mode": way.auth, "license": "Hosted service terms apply" if way.kind == "hosted" else "",
                             "version": _pinned(way),
                             "version_policy": "Vendor-managed HTTPS endpoint; re-test and accept tools after changes."
                             if way.kind == "hosted" else "Runs the version its recipe names.",
                             "evidence": f"Vendor documentation reviewed {way.reviewed}; live account untested.",
                             **({"oauth_client": "required", "oauth_client_url": way.client_url or app.docs_url}
                                if way.client == "own_app" else {})}})
    return found
