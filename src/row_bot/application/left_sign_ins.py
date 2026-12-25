"""Sign-ins and pasted keys of apps that were replaced but stayed in the keychain: Row-Bot stopped before it deleted the
old one, or the keychain refused. Each one's own record names its entry, so only entries Row-Bot recorded for an app are
looked at, and one that any connection's settings still name is never deleted."""
from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path

from row_bot import profile_restore, secret_store
from row_bot.mcp_client import auth, config, targets
from row_bot.runtime import admissions

logger = logging.getLogger(__name__)
_REF = re.compile(r"[a-f0-9]{32}")
_COPY_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class _Recorded:
    owner_id: str
    key: str
    receipt: dict
    ref: str
    server_id: str
    target: dict | None
    order: int  # Later records are higher.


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
                                   targets.normalize(private.get("target")), row["order"]))
    return found


def _removals() -> tuple[set[str], set[str], dict[str, int]]:
    """What the person chose when removing apps: the sign-ins they kept; the apps whose record doesn't say; and the apps
    whose latest Remove was to delete everything saved for them, with that Remove's place among the records."""
    refs, unknown, emptied = set(), set(), {}
    for row in admissions.read_completed_commands("mcp.configuration.save"):
        private = row["result"].get("_mcp_configuration")
        if type(private) is not dict or private.get("operation") != "delete":
            continue
        apps = [str(server_id) for server_id in private.get("server_ids") or []]
        if private.get("delete_credentials") is True:
            emptied.update(dict.fromkeys(apps, row["order"]))
            continue
        for server_id in apps:
            emptied.pop(server_id, None)
        if type(private.get("credential_refs")) is list:
            refs.update(map(str, private["credential_refs"]))
        else:
            unknown.update(apps)
    return refs, unknown, emptied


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


def _inside(folder: Path, *starts: str) -> list[Path]:
    """What a folder holds, by how names start; nothing when there is no such folder. One that can't be opened raises."""
    try:
        return [path for path in folder.iterdir() if not starts or path.name.startswith(starts)]
    except (FileNotFoundError, NotADirectoryError):
        return []


def _named_by_copies() -> set[str] | None:
    """Every sign-in that something besides the settings in use still names: the profile a restore set aside, a restore
    waiting for the next start, a kept copy of the settings, a setup the person hasn't finished. The person can go back
    to each. None when one can't be read: then nothing may be deleted."""
    from row_bot.plugins import state
    settings = ("mcp_servers", "plugin_state")
    found: set[str] = set()
    try:
        for text in admissions.read_unfinished_results():
            found.update(_REF.findall(text))
        for data in {config.CONFIG_PATH.parent, state._STATE_PATH.parent}:
            copies = []
            for profile in (data, data / profile_restore.PENDING_DIR / "files", *_inside(data, profile_restore.ASIDE_PREFIX)):
                copies += _inside(profile, *settings)
                for change in _inside(profile / ".row-bot-edit-recovery"):  # What a save of the settings replaced.
                    copies += _inside(change)
            for backup in _inside(data / "migration-backups"):  # What an import from another assistant replaced.
                copies += _inside(backup, *settings)
            for path in copies:
                if path.is_dir():
                    continue
                if path.stat().st_size > _COPY_BYTES:
                    return None
                found.update(_REF.findall(path.read_bytes().decode("utf-8", "replace")))
    except (OSError, admissions.AdmissionError):
        return None
    return found


def _delete(entries: Iterable[_Recorded], *, command_id: str = "", kept: Collection[str] = (),
            bindings: Collection[str] = (), at_start: bool = False) -> int:
    """Delete these entries, but one kept on purpose, or a key a person pasted, only when it belongs to ``bindings``.
    Settings are read again before each: the first doubt ends it. ``at_start``, when nobody asked just now, one that a
    copy still names stays too, and a keychain that isn't open ends it."""
    deleted = 0
    for entry in entries:
        settings = _settings(command_id)
        if settings is None or settings[1 if entry.target else 0] is None:
            break
        if entry.ref in json.dumps(settings):
            continue
        if at_start:
            copies = _named_by_copies()
            if copies is None or not secret_store.opens_without_asking():
                break
            if entry.ref in copies:
                continue
        try:
            outcome = auth.delete_replaced(entry.ref, only=bindings if entry.ref in kept else None, keys_of=bindings)
        except auth.McpAuthError:
            continue  # Unreadable: nothing says what it is.
        deleted += outcome == "deleted"
        # The keychain isn't asked again about one that is gone, nor at a start about a pasted key.
        mark = "cleared" if outcome in {"deleted", "absent"} else "pasted" if outcome == "key" else ""
        if mark:
            admissions.complete_command(entry.owner_id, entry.key,
                {**entry.receipt, "_mcp_auth": {**entry.receipt["_mcp_auth"], mark: True}})
    return deleted


def delete_for_removed_app(*, command_id: str, server_id: str = "", plugin_id: str = "",
                           bindings: Collection[str] = ()) -> None:
    """The person removed an app and chose to delete its saved keys: every earlier sign-in to it goes too, and every
    earlier key pasted for it at the address it had (``bindings``). Raises ``SecretStoreError`` when the keychain
    refuses, so the Remove stays unfinished and Retry tries again."""
    try:
        entries = [entry for entry in _recorded() if (entry.target["plugin_id"] == plugin_id if entry.target
                                                      else bool(server_id) and entry.server_id == server_id)]
        kept = _removals()[0] if entries else ()
    except (admissions.AdmissionError, ValueError):
        return
    _delete(entries, command_id=command_id, kept=kept, bindings=bindings)


def clear_replaced() -> int:
    """Delete the replaced sign-ins (never a pasted key) left in the keychain by apps that are still set up, or whose
    Remove was to delete them: how many. One that a restore or a kept copy of the settings still names stays while that is
    there; anything in doubt, and a keychain that isn't open or refuses, is left for the next start."""
    from row_bot.application.capability_configuration_controls import _server_id
    entries = [entry for entry in _recorded() if not entry.receipt["_mcp_auth"].get("pasted")]
    settings = _settings() if entries else None
    if settings is None:
        return 0
    servers, plugins = settings
    kept, unknown, emptied = _removals()
    named = json.dumps(settings)
    apps = {_server_id(name) for name in servers or {}} - unknown
    parts = {(plugin_id, key) for plugin_id, record in (plugins or {}).items() for key in record.get("mcp", {})
             if not record.get("package", {}).get("removed")}
    purged = {plugin_id for plugin_id, record in (plugins or {}).items() if record.get("package", {}).get("purged")}

    def may_go(entry: _Recorded) -> bool:
        if entry.ref in kept or entry.ref in named:
            return False
        if entry.target:
            return entry.target["plugin_id"] in purged or (entry.target["plugin_id"], entry.target["server_key"]) in parts
        # Set up now, or signed in to before the Remove that was to delete it.
        return entry.server_id in apps or entry.server_id not in unknown and entry.order < emptied.get(entry.server_id, 0)
    left = [entry for entry in entries if may_go(entry)]
    try:
        return _delete(left, at_start=True)
    except secret_store.SecretStoreError:
        return 0


def clear_replaced_in_background() -> threading.Thread:
    """After start-up, on a thread of its own: nothing waits for it, closing Row-Bot included."""
    def clear() -> None:
        try:
            deleted = clear_replaced()
        except Exception as error:
            logger.warning("Replaced app sign-ins were not cleared (%s)", type(error).__name__)
            return
        if deleted:
            logger.info("Deleted %d replaced app sign-in(s) from the keychain", deleted)
    thread = threading.Thread(target=clear, daemon=True, name="replaced-sign-ins")
    thread.start()
    return thread
