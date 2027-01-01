"""Back up the local profile and prepare a restore (Settings › Data, decision 21).

A backup is one zip of the profile without caches, logs, runtimes or
secrets. Secrets never enter an archive: API keys, sign-in tokens, the
browser profile, the WhatsApp session, device access and launch secrets are
left out (``profile_restore.SECRET_ENTRIES``), credential-looking files are
skipped anywhere in the tree, MCP header and environment values are blanked
in the archived copy and webhook secrets are removed from the archived
workflows. The manifest lists what will need signing in again.

A restore validates the archive (a Row-Bot backup, not newer than this app,
safe paths, no secrets) before anything is staged, and only a confirmed
command stages it; it is applied on the next start with the current profile
kept aside (``profile_restore.apply_pending``). An archive sent from another
device is validated the same way, from a staging file in the kept-in-place
``profile_restore.UPLOADS_DIR`` that no backup holds and no restore touches.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Iterable

from row_bot import file_replace, kept_copies, profile_restore
from row_bot.chat_file_delete import HELD
from row_bot.profile_restore import (SECRET_ENTRIES, SECRET_NAMES, beside_a_database, is_outside, kept_by_a_save,
                                     kept_in_place, outside_profile)

if TYPE_CHECKING:
    from row_bot.disk_space import Shortfall

FORMAT = "row-bot-backup"
FORMAT_VERSION = 1
MANIFEST = "row-bot-backup.json"
STATE_FILE = "backup_state.json"
MAX_ENTRIES = 500_000
MAX_BYTES = 256 * 1024 ** 3
# An attachment upload's staging file while it is kept for retries (attachments.py: a Windows TemporaryFile
# named upload_ plus 8 random characters, no extension). It is never user data, and on Windows it can't be
# read while open.
_UPLOAD_STAGING = re.compile(r"upload_[a-z0-9_]{8}")
# A running reply's text as it streams (live_content): rewritten every moment, and the finished message is
# saved with the chat, so a backup never holds it (U11).
_LIVE_PIECE = re.compile(r"live_[a-z0-9_]{8}")
_REMOVAL = re.compile(r"[0-9a-f]{32}")
# A video project's drawn scene clips, music and effects (video_projects.scene_cache): working renders,
# keyed by what made them, that the next make draws again. The finished videos are in media.
_SCENE_RENDERS = re.compile(r".+-scenes")
SKIPPED_SHOWN = 20
logger = logging.getLogger(__name__)
LEFT_OUT = (
    "API keys, sign-in tokens and passwords",
    "Browser, WhatsApp and device sessions",
    "Caches, logs and downloaded runtimes",
)
# Learning (preview, O39): named only when the profile has personal-model files.
LEFT_OUT_PERSONAL_MODEL = "Personal model files (they download or train again)"
# Their files and search index stay with the computer (``profile_restore.LOCAL_ENTRIES``); named only when there are some.
LEFT_OUT_DOCUMENTS = "Documents you added to Knowledge (keep your original files)"


class BackupError(Exception):
    """A backup or restore refusal with a public code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _version(value: str) -> tuple[int, ...]:
    parts = []
    for part in str(value or "").split(".")[:4]:
        digits = "".join(ch for ch in part if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _app_version() -> str:
    from row_bot.version import __version__

    return __version__


def _removed_from_vault(parts: tuple[str, ...]) -> bool:
    """A removed document's copy in the wiki vault (``raw/.row-bot-retired/<removal>``): what the person asked to be
    rid of never goes into a backup, as ``document_ingestion`` doesn't."""
    return any(part == ".row-bot-retired" and _REMOVAL.fullmatch(parts[at + 1])
               for at, part in enumerate(parts[:-1]))


def _files(data_dir: Path, outside: dict) -> list[Path]:
    """Every file a backup holds, in a stable order."""
    chosen: list[Path] = []
    for entry in sorted(data_dir.iterdir(), key=lambda item: item.name):
        if kept_in_place(entry.name) or entry.is_symlink() or is_outside((entry.name,), outside):
            continue
        if entry.is_file():
            if not SECRET_NAMES.fullmatch(entry.name) and not beside_a_database(entry.name):
                chosen.append(entry)
            continue
        for path in sorted(entry.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(data_dir)
            if any(SECRET_NAMES.fullmatch(part) for part in relative.parts) or kept_by_a_save(relative.parts):
                continue
            if is_outside(relative.parts, outside):
                continue  # the workspace and this backup's own folder, when they sit in the data folder
            if any(part.endswith(("-wal", "-shm")) for part in relative.parts) or beside_a_database(path.name):
                continue
            # What the person removed (5.6 F2): its 30-day copy is only for Undo, and a backup that kept it
            # would outlive the 30 days.
            if relative.parts[0] in kept_copies.FOLDERS:
                continue
            # A chat's deleted files, kept ten minutes for Undo.
            if relative.parts[0] == "media" and len(relative.parts) > 3 and relative.parts[2] == HELD:
                continue
            if relative.parts[0] == "media" and (_UPLOAD_STAGING.fullmatch(path.name)
                                                 or _LIVE_PIECE.fullmatch(path.name)):
                continue
            if (relative.parts[0] == "video-projects" and len(relative.parts) > 3
                    and _SCENE_RENDERS.fullmatch(relative.parts[2])):
                continue
            if _removed_from_vault(relative.parts):
                continue
            chosen.append(path)
    return chosen


def _by_name(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _removed_documents(data_dir: Path) -> tuple[set[str], dict[str, tuple[Path, bytes]]]:
    """Copies of removed documents that stayed in the wiki vault (``documents.vault_copies_for_a_backup``): what the
    backup leaves out, and for each file it keeps marked, where its details go and what they say."""
    if not (data_dir / "document_ingestion" / "jobs.db").is_file():
        return set(), {}
    from row_bot import documents, wiki_vault

    if _by_name(documents.DATA_DIR) != _by_name(data_dir):
        return set(), {}
    try:
        left_out, marked = documents.vault_copies_for_a_backup(wiki_vault.raw_folders(data_dir))
    except (OSError, ValueError, sqlite3.Error):
        logger.warning("Which vault copies are of removed documents couldn't be told for the backup", exc_info=True)
        return set(), {}
    return ({_by_name(path) for path in left_out},
            {_by_name(path): (path.parent / ".metadata" / f"{path.name}.json", details)
             for path, details in marked.items()})


def _sqlite_copy(source: Path, target: Path) -> None:
    """A consistent copy of a live database (its WAL included)."""
    with closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as live,             closing(sqlite3.connect(target)) as copy:
        live.backup(copy)


def _scrub_workflows(database: Path) -> int:
    """Remove webhook secrets from the archived copy of the workflows."""
    scrubbed = 0
    with closing(sqlite3.connect(database)) as conn, conn:
        try:
            rows = conn.execute("SELECT id, trigger FROM tasks WHERE trigger IS NOT NULL").fetchall()
        except sqlite3.Error:
            return 0
        for task_id, trigger in rows:
            try:
                value = json.loads(trigger)
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict) and value.get("secret"):
                value["secret"] = ""
                conn.execute("UPDATE tasks SET trigger=? WHERE id=?", (json.dumps(value), task_id))
                scrubbed += 1
    return scrubbed


def _without_keys(servers: object, *, own: bool = True) -> list[str]:
    """Take the keys out of these apps' settings, in place (``archived_settings``); the apps that had one. An app whose
    settings can't be taken apart keeps only its name: it never stops the backup, and is never copied as it is. *own*:
    these are whole apps, not what was set for a plugin's."""
    from row_bot.mcp_client.archived_settings import asked_again, without_keys
    from row_bot.mcp_client.recipe_values import accepted_recipe

    touched = []
    if servers is None:
        return touched
    if not isinstance(servers, dict):
        raise ValueError("unexpected shape")
    for name, server in servers.items():
        try:
            kept, had = without_keys(server, lambda server=server: accepted_recipe(server))
            if had and own:
                with contextlib.suppress(ValueError, TypeError, KeyError, AttributeError):  # It is cleaned already.
                    kept = asked_again(str(name), kept, server)
            servers[name] = kept
        except Exception as error:
            logger.warning("Backup holds only the name of an app whose settings couldn't be read: %s", type(error).__name__)
            servers[name], had = {"enabled": False}, True
        if had:
            touched.append(str(name))
    return touched


def _scrub_mcp(text: str) -> tuple[str, list[str]]:
    """The apps' settings without their keys, and the apps that had one."""
    document = json.loads(text)
    if not isinstance(document, dict):
        raise ValueError("unexpected shape")
    touched = _without_keys(document.get("servers"))
    return json.dumps(document, indent=2), touched


def _leave_to_the_package(plugin_id: str, children: object) -> None:
    """Drop what was saved for a plugin's apps exactly as the plugin itself has it: it is filled in from there."""
    from row_bot.mcp_client.recipe_values import accepted_recipe

    for key, child in children.items() if isinstance(children, dict) else ():
        fields = [field for field in ("env", "headers") if isinstance(child, dict) and isinstance(child.get(field), dict)]
        recipe = accepted_recipe({"source": {"kind": "plugin", "plugin_id": plugin_id, "server_id": key}}) if fields else {}
        for field in fields:
            said = recipe.get(field) or {}
            child[field] = {name: value for name, value in child[field].items() if name not in said or said[name] != value}


def _scrub_plugins(text: str) -> tuple[str, list[str]]:
    """The plugins' settings, the same way: a plugin's apps keep what the person set for them there."""
    document = json.loads(text)
    if not isinstance(document, dict):
        raise ValueError("unexpected shape")
    touched: list[str] = []
    for plugin_id, record in document.items():
        if isinstance(record, dict):
            _leave_to_the_package(plugin_id, record.get("mcp"))
            touched += _without_keys(record.get("mcp"), own=False)
    return json.dumps(document, indent=2), touched


_APP_SETTINGS = {"mcp_servers.json": _scrub_mcp, "plugin_state.json": _scrub_plugins}


def _sign_in_again(data_dir: Path, mcp: list[str], webhooks: int) -> list[dict]:
    """What will need signing in again after restoring (names only)."""
    items: list[dict] = []
    try:
        providers = json.loads((data_dir / "providers.json").read_text(encoding="utf-8")).get("providers", {})
    except (OSError, ValueError, AttributeError):
        providers = {}
    for provider_id, config in sorted(providers.items()) if isinstance(providers, dict) else []:
        if isinstance(config, dict) and any(key.endswith("_ref") and value for key, value in config.items()):
            items.append({"kind": "provider", "name": str(provider_id)})
    # A saved sign-in, never an app's folder (its tool makes that whenever Row-Bot loads it).
    from row_bot import account_tokens

    try:
        accounts = account_tokens.saved_sign_ins()
    except Exception:
        logger.debug("Could not read which accounts are signed in", exc_info=True)
        accounts = []
    # A sign-in from before the keychain, not copied there yet, is still its old token file.
    for name, old_file in (("Gmail", "gmail/token.json"), ("Google Calendar", "calendar/token.json"),
                           ("X", "x/token.json")):
        if name not in accounts and (data_dir / old_file).is_file():
            accounts.append(name)
    order = ("Gmail", "Google Calendar", "X", "Outlook")
    items.extend({"kind": "account", "name": name} for name in sorted(accounts, key=order.index))
    if (data_dir / "whatsapp_session").exists():
        items.append({"kind": "channel", "name": "WhatsApp"})
    items.extend({"kind": "mcp", "name": name} for name in mcp)
    if webhooks:
        items.append({"kind": "webhooks", "name": f"{webhooks} webhook workflow{'s' if webhooks != 1 else ''}"})
    return items


def backup_state(data_dir: Path) -> dict:
    try:
        value = json.loads((data_dir / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def room(data_dir: Path, destination: Path, *, outside: Iterable[Path] = ()) -> Shortfall | None:
    """None when the disk holding *destination* has room for a backup of the profile now, else the
    ``disk_space.Shortfall``: at most the profile's own size, since the archive is compressed, plus the margin."""
    from row_bot import disk_space

    kept = outside_profile(data_dir, (destination, *outside))
    return disk_space.shortfall(destination, sum(_size(path) for path in _files(data_dir, kept)))


def create_backup(data_dir: Path, destination: Path, *, now: datetime | None = None,
                  outside: Iterable[Path] = ()) -> dict:
    """Write one archive of the profile into ``destination`` and return its facts.

    ``outside`` names folders that are not the profile (the workspace). When
    one of them, or ``destination`` itself, sits in the data folder it is
    left out, so a backup never holds itself or an earlier backup.
    """
    moment = now or datetime.now()
    destination.mkdir(parents=True, exist_ok=True)
    kept = outside_profile(data_dir, (destination, *outside))
    stem = f"Row-Bot backup {moment:%Y-%m-%d %H%M}"
    target = destination / f"{stem}.zip"
    counter = 2
    while target.exists():
        target = destination / f"{stem} {counter}.zip"
        counter += 1
    partial = target.with_suffix(".zip.partial")
    left_out, marked = _removed_documents(data_dir)
    chosen = [path for path in _files(data_dir, kept) if _by_name(path) not in left_out]
    details = {_by_name(marked[name][0]): marked[name] for path in chosen if (name := _by_name(path)) in marked}
    chosen = [path for path in chosen if _by_name(path) not in details]
    # Room first (S6), as ``room`` says: nothing is written when it isn't there.
    if room(data_dir, destination, outside=outside) is not None:
        raise BackupError("backup_storage_full")
    files = 0
    total = 0
    mcp: list[str] = []
    skipped: list[str] = []
    webhooks = 0
    from row_bot.application.settings_snapshot import has_documents

    documents = has_documents(data_dir)
    try:
        with tempfile.TemporaryDirectory() as scratch, zipfile.ZipFile(
            partial, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
        ) as archive:
            for path in chosen:
                arcname = path.relative_to(data_dir).as_posix()
                if path.suffix in {".db", ".sqlite", ".sqlite3"}:
                    copy = Path(scratch) / f"{files}.db"
                    _sqlite_copy(path, copy)
                    if arcname == "tasks.db":
                        webhooks += _scrub_workflows(copy)
                    archive.write(copy, arcname)
                    total += copy.stat().st_size
                    copy.unlink()
                elif arcname in _APP_SETTINGS:
                    try:
                        text, touched = _APP_SETTINGS[arcname](path.read_text(encoding="utf-8"))
                    except (OSError, ValueError, RecursionError) as error:
                        # What it holds can't be told, so it isn't copied as it is.
                        logger.warning("Backup left out %s: %s", arcname, type(error).__name__)
                        skipped.append(arcname)
                        continue
                    mcp += [name for name in touched if name not in mcp]
                    archive.writestr(arcname, text)
                    total += len(text.encode())
                else:
                    try:
                        archive.write(path, arcname)
                    except OSError as error:
                        # One unreadable file (locked or vanished) is named, not a failed backup.
                        logger.warning("Backup left out %s: %s", arcname, error)
                        skipped.append(arcname)
                        continue
                    total += path.stat().st_size
                files += 1
            for path, said in details.values():
                archive.writestr(PurePosixPath(*Path(os.path.relpath(path, data_dir)).parts).as_posix(), said)
                files, total = files + 1, total + len(said)
            manifest = {
                "format": FORMAT,
                "format_version": FORMAT_VERSION,
                "app_version": _app_version(),
                "created_at": moment.astimezone().isoformat(timespec="seconds"),  # Read on a computer in any zone.
                "files": files,
                "bytes": total,
                "left_out": [*LEFT_OUT, *((LEFT_OUT_DOCUMENTS,) if documents else ()),
                             *((LEFT_OUT_PERSONAL_MODEL,) if (data_dir / "learning_models").is_dir() else ())],
                "documents_left_out": documents,
                "sign_in_again": _sign_in_again(data_dir, mcp, webhooks),
                "skipped": skipped,
                "asks_again": True,
            }
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
        file_replace.replace(partial, target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    size = target.stat().st_size
    state = {"last_backup_at": manifest["created_at"], "name": target.name, "bytes": size}
    (data_dir / STATE_FILE).write_text(json.dumps(state, indent=2), encoding="utf-8")
    return {**manifest, "name": target.name, "path": str(target), "size_bytes": size}


def _safe_member(name: str) -> bool:
    if not name or name.startswith(("/", "\\")) or "\\" in name or ":" in name:
        return False
    parts = PurePosixPath(name).parts
    return bool(parts) and ".." not in parts and "." not in parts


def inspect_backup(archive: Path, *, app_version: str | None = None) -> dict:
    """Validate an archive; nothing is changed. Raises ``BackupError``."""
    if not archive.is_file() or not zipfile.is_zipfile(archive):
        raise BackupError("backup_not_row_bot")
    running = app_version or _app_version()
    try:
        with zipfile.ZipFile(archive) as bundle:
            members = bundle.infolist()
            if len(members) > MAX_ENTRIES:
                raise BackupError("backup_too_large")
            try:
                manifest = json.loads(bundle.read(MANIFEST).decode("utf-8"))
            except (KeyError, ValueError, UnicodeDecodeError):
                raise BackupError("backup_not_row_bot") from None
            if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
                raise BackupError("backup_not_row_bot")
            if (type(manifest.get("format_version")) is not int
                    or manifest["format_version"] > FORMAT_VERSION
                    or _version(manifest.get("app_version", "")) > _version(running)):
                raise BackupError("backup_newer")
            size = 0
            for member in members:
                name = member.filename
                if member.is_dir():
                    continue
                if not _safe_member(name):
                    raise BackupError("backup_invalid")
                if (member.external_attr >> 16) & 0o170000 == 0o120000:
                    raise BackupError("backup_invalid")  # a symbolic link
                if name == MANIFEST:
                    continue
                parts = PurePosixPath(name).parts
                # A backup never holds credentials: one that does is refused.
                if parts[0] in SECRET_ENTRIES or any(SECRET_NAMES.fullmatch(part) for part in parts):
                    raise BackupError("backup_invalid")
                # Machine-local files (caches, logs, locks) that another version
                # still wrote are skipped, never restored (B181).
                if kept_in_place(parts[0]) or kept_by_a_save(parts):
                    continue
                size += member.file_size
            if size > MAX_BYTES:
                raise BackupError("backup_too_large")
    except zipfile.BadZipFile:
        raise BackupError("backup_not_row_bot") from None
    return {
        "created_at": str(manifest.get("created_at", "")),
        "app_version": str(manifest.get("app_version", "")),
        "files": int(manifest.get("files", 0) or 0),
        "bytes": size,
        "left_out": [str(item) for item in manifest.get("left_out", [])][:10],
        "documents_left_out": manifest.get("documents_left_out") is True,  # A backup before 5.6 doesn't say.
        "sign_in_again": [
            {"kind": str(item.get("kind", "")), "name": str(item.get("name", ""))}
            for item in manifest.get("sign_in_again", [])
            if isinstance(item, dict)
        ][:100],
    }


def saved_tool_settings(archive: Path) -> bytes | None:
    """The tool settings a validated archive restores, as saved; None when it holds none."""
    from row_bot.tool_configuration import BYTE_LIMIT

    with zipfile.ZipFile(archive) as bundle:
        try:
            with bundle.open("tools_config.json") as member:
                return member.read(BYTE_LIMIT + 1)  # Cut short past the limit: unreadable, as it is once restored.
        except KeyError:
            return None


def _ask_again(settings: Path, names: set[str]) -> None:
    """An older backup left the values of these apps empty without saying that they have to be typed again."""
    from row_bot.mcp_client.archived_settings import asked_again

    try:
        document = json.loads(settings.read_text(encoding="utf-8"))
        servers = document["servers"]
        for name in names & servers.keys():
            try:
                servers[name] = asked_again(name, servers[name])
            except (ValueError, TypeError, KeyError, AttributeError) as error:
                logger.warning("An app of an older backup stays as it was saved: %s", type(error).__name__)
        settings.write_text(json.dumps(document, indent=2), encoding="utf-8")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        logger.warning("The apps of an older backup stay as they were saved: %s", type(error).__name__)


def stage_restore(archive: Path, data_dir: Path, *, source_name: str,
                  app_version: str | None = None, outside: Iterable[Path] = ()) -> dict:
    """Unpack a validated archive for the next start; the profile is untouched.

    What isn't the profile (``outside``: the workspace and the backups folder,
    and a container home's hidden files) is recorded so the restore leaves it
    where it is, and is never unpacked from an older archive that held it.
    """
    info = inspect_backup(archive, app_version=app_version)
    kept = outside_profile(data_dir, outside)
    profile_restore.cancel(data_dir)
    staged = data_dir / profile_restore.PENDING_DIR / "files"
    staged.mkdir(parents=True)
    try:
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                if member.is_dir() or member.filename == MANIFEST:
                    continue
                if kept_in_place(PurePosixPath(member.filename).parts[0]):
                    continue  # machine-local: never restored (B181)
                if kept_by_a_save(PurePosixPath(member.filename).parts):
                    continue  # an older backup that held it
                if beside_a_database(PurePosixPath(member.filename).name):
                    continue  # an older backup's journal of a write in progress: its databases are whole without it
                if is_outside(PurePosixPath(member.filename).parts, kept):
                    continue  # not the profile: an older backup that held it
                target = staged.joinpath(*PurePosixPath(member.filename).parts)
                if not target.resolve().is_relative_to(staged.resolve()):
                    raise BackupError("backup_invalid")
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(member) as source, open(target, "wb") as sink:
                    shutil.copyfileobj(source, sink)
            if json.loads(bundle.read(MANIFEST)).get("asks_again") is not True:
                _ask_again(staged / "mcp_servers.json", {item["name"] for item in info["sign_in_again"] if item["kind"] == "mcp"})
    except BaseException:
        profile_restore.cancel(data_dir)
        raise
    marker = {
        "staged_at": datetime.now().isoformat(timespec="seconds"),
        "created_at": info["created_at"],
        "source_name": source_name[:200],
        "sign_in_again": info["sign_in_again"],
        "documents_left_out": info["documents_left_out"],
        "outside_profile": kept,
    }
    (data_dir / profile_restore.PENDING_MARKER).write_text(json.dumps(marker, indent=2), encoding="utf-8")
    return {**info, "staged": True}
