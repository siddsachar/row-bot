"""Sign-ins and pasted keys of apps that were replaced but stayed in the keychain: Row-Bot stopped before it deleted the
old one, or the keychain refused. Each one's own record names its entry, so only entries Row-Bot recorded for an app are
looked at, and one that any connection's settings still name is never deleted."""
from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from row_bot.mcp_client import auth, config, targets
from row_bot.runtime import admissions

_REF = re.compile(r"[a-f0-9]{32}")


@dataclass(frozen=True)
class _Recorded:
    owner_id: str
    key: str
    receipt: dict
    ref: str
    server_id: str
    target: dict | None


def _recorded() -> list[_Recorded]:
    """The keychain entry each finished sign-in (or saved key) recorded, except those already cleared."""
    found = []
    for row in admissions.read_completed_commands("mcp.auth.start"):
        private = row["result"].get("_mcp_auth")
        if type(private) is not dict or private.get("cleared"):
            continue
        ref, server_id = private.get("credential_ref"), private.get("server_id")
        if type(ref) is str and _REF.fullmatch(ref) and type(server_id) is str:
            found.append(_Recorded(row["owner_id"], row["key"], row["result"], ref, server_id,
                                   targets.normalize(private.get("target"))))
    return found


def _kept() -> tuple[set[str], set[str]]:
    """The sign-ins kept on purpose when their app was removed; and the removed apps whose record doesn't say."""
    refs, unknown = set(), set()
    for row in admissions.read_completed_commands("mcp.configuration.save"):
        private = row["result"].get("_mcp_configuration")
        if type(private) is not dict or private.get("operation") != "delete" or private.get("delete_credentials") is True:
            continue
        if type(private.get("credential_refs")) is list:
            refs.update(map(str, private["credential_refs"]))
        else:
            unknown.update(map(str, private.get("server_ids") or []))
    return refs, unknown


def _settings(command_id: str = "") -> tuple[dict | None, dict | None] | None:
    """Every connection's saved settings: Row-Bot's own, then plugins' (each None when there is no such file). None when
    any can't be read, or while a change to any of them other than ``command_id`` is unfinished: then nothing may be
    deleted."""
    from row_bot.plugins import state
    try:
        pending = admissions.read_unfinished_commands(prefixes=("settings:mcp", "settings:plugin:"))
        if pending["overflow"] or any(item["command_id"] != command_id for item in pending["items"]):
            return None
        saved, plugins = config.read_saved_configuration(), state._environment_state_document()
        children = [child for record in plugins.values() for child in record.get("mcp", {}).values()]
        for cfg in (*saved.document["servers"].values(), *children):
            auth.validate_metadata(cfg.get("auth"))
        return saved.document["servers"] if saved.exists else None, plugins or None
    except Exception:
        return None


def _delete(entries: Iterable[_Recorded], *, command_id: str = "", kept: Collection[str] = (),
            bindings: Collection[str] = ()) -> int:
    """Delete these entries, but one kept on purpose, or a key a person pasted, only when it belongs to ``bindings``.
    Settings are read again before each: the first doubt ends it."""
    deleted = 0
    for entry in entries:
        settings = _settings(command_id)
        if settings is None or settings[1 if entry.target else 0] is None:
            break
        if entry.ref in json.dumps(settings):
            continue
        try:
            outcome = auth.delete_replaced(entry.ref, only=bindings if entry.ref in kept else None, keys_of=bindings)
        except auth.McpAuthError:
            continue  # Unreadable: nothing says what it is.
        deleted += outcome == "deleted"
        if outcome in {"deleted", "absent"}:  # Gone, so the keychain isn't asked about it again.
            admissions.complete_command(entry.owner_id, entry.key,
                {**entry.receipt, "_mcp_auth": {**entry.receipt["_mcp_auth"], "cleared": True}})
    return deleted


def delete_for_removed_app(*, command_id: str, server_id: str = "", plugin_id: str = "",
                           bindings: Collection[str] = ()) -> None:
    """The person removed an app and chose to delete its saved keys: every earlier sign-in to it goes too, and every
    earlier key pasted for it at the address it had (``bindings``). Raises ``SecretStoreError`` when the keychain
    refuses, so the Remove stays unfinished and Retry tries again."""
    try:
        entries = [entry for entry in _recorded() if (entry.target["plugin_id"] == plugin_id if entry.target
                                                      else bool(server_id) and entry.server_id == server_id)]
        kept = _kept()[0] if entries else ()
    except (admissions.AdmissionError, ValueError):
        return
    _delete(entries, command_id=command_id, kept=kept, bindings=bindings)
