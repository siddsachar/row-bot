"""Stage a validated backup and apply it when Row-Bot next starts (decision 21).

Plain file moves, nothing that opens the profile: the server applies a pending
restore at the very top of ``row_bot.app``, before anything opens a database. The current profile is
kept aside in ``before-restore-<time>`` inside the data folder; what a backup
never holds (secrets, runtimes, caches and logs) stays where it is, so a
restore on the same computer keeps working sign-ins and downloaded runtimes.
What sits in the data folder without being the profile (``outside_profile``)
stays where it is too. A restore is only ever staged by an explicit,
confirmed command.

What SQLite keeps beside a database (``-wal``, ``-shm``, ``-journal``) goes where
the database goes: its last writes are only there, and left behind they would be
played into the restored database.

Every step is one rename, and the marker says which phase the restore is in, so
a start after a stop in the middle (power loss, the process ended) goes on from
there. A file another program holds fails the rename, with nothing copied or
half deleted, and what was moved goes back. What a program wrote into the data
folder after such a stop never blocks the way on or back: it is set aside, under
its own name, in the ``before-restore`` folder's ``IN_BETWEEN`` folder. On the way
back only what is unchanged since the backup was unpacked goes with the staged files.
"""
from __future__ import annotations

import contextlib
import hashlib
import itertools
import json
import logging
import os
import re
import shutil
import stat
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Iterable

from row_bot import file_replace

logger = logging.getLogger(__name__)

PENDING_DIR = ".restore-pending"
# An archive sent from another device waits here to be checked and staged.
UPLOADS_DIR = ".restore-uploads"
PENDING_MARKER = "restore-pending.json"
RESULT_FILE = "restore-result.json"
ASIDE_PREFIX = "before-restore-"
CHECK_FILE = "restored_data_check.json"  # What row_bot.restored_data found.
# A folder that isn't the profile waits here while a restore swaps the profile.
PARKED_PREFIX = ".restore-kept-"
# In the folder of the profile set aside: what a program wrote between a stop in the middle and the next start.
IN_BETWEEN = "written-in-between"

# Never in a backup: secrets and sign-ins that only work on this computer.
SECRET_ENTRIES = frozenset({
    "api_keys.json", "plugin_secrets.json", "secure-secrets", "whatsapp_session",
    "browser_profile", "mobile.db", "gmail", "calendar", "x", "runtime",
    "tailscale_serve_ownership.json",
    # The installation count's ID and deletion secret belong to this installation (N6).
    "install_count.json",
    # The key a container made for its secure-secrets (secret_store.DATA_VOLUME_KEY_DIR_NAME, H2): never
    # beside the records in a backup, and a restore leaves it with them.
    "secret-store-key",
})
# Rebuildable or machine-local: caches, runtimes, logs and earlier backups. Learning's
# ``learning_models`` holds re-downloadable or re-trainable bulk (starting-model weights,
# training checkpoints, exported model files); ``learning.db``, its blobs and the audit
# vault are the person's data and stay in backups (O39). ``local_models`` holds the model
# files Run on this computer downloaded (E1: gigabytes that download again); ``ffmpeg`` the
# managed ffmpeg, which downloads again; ``catalogs`` the Apps & Skills catalogs, fetched again;
# ``plugin_worker_runs`` the folders of package runs, each gone with its program (``plugins.worker_runs``).
LOCAL_ENTRIES = frozenset({
    "cache", "font_cache", "vector_store", "memory_vectors", "document_index", "node", "ffmpeg", "catalogs",
    "runtimes", "learning_models", "local_models", "piper", "kokoro", "logs", "plugin_logs", "crashes", "feedback_reports",
    "recovery", "evolution_backups", "migration-backups", "migration_reports", "backups",
    "doc_staging", "stale_plugins", "document_ingestion", "document_removals", ".checkpoint-locks", PENDING_DIR, UPLOADS_DIR,
    "memory_import", "memory_review", "plugin_worker_runs", "kept_copies_first_days.json", "earlier_memory_texts.json",
    "backup_state.json", RESULT_FILE, CHECK_FILE, "launcher_state.json",
    # Where this computer keeps its downloads, and the old copies there still to delete: another computer's paths.
    "downloads_location.json", "downloads_leftovers.json",
})
LOCAL_NAMES = re.compile(
    r"(.*_cache\.json|.*\.log|.*\.log\.prev|.*\.lock|launcher-.*|tmp.*|.*-wal|.*-shm"
    # A search index set aside beside the live one, by a removal or a rebuild: it holds the documents' text.
    r"|(vector_store|document_index)\..+"
    r"|mobile\.db\..*|memory\.db\.pre-.*|.*-backup-\d{8}-\d{6}\.json|\.skills_activation\..+\.json|"
    + re.escape(ASIDE_PREFIX) + r".*|" + re.escape(PARKED_PREFIX) + r".*)",
    re.IGNORECASE,
)
# Anywhere in the tree: files that hold credentials.
SECRET_NAMES = re.compile(
    r"(token.*\.json|credentials.*\.json|.*\.pem|.*\.key|.*\.p12|.*secret.*|\.env|.*\.env)",
    re.IGNORECASE,
)


# What SQLite keeps beside a database, by the database's name.
_BESIDE = re.compile(r"(.+)-(?:wal|shm|journal)", re.IGNORECASE)
_DATABASE_FILES = ("", "-wal", "-shm", "-journal")
_BESIDE_DATABASE = re.compile(r".+\.(?:db|sqlite3?)-(?:wal|shm|journal)", re.IGNORECASE)
# The marker's phases: the current profile moves aside, then the staged files move in. Undoing the second is a
# start of the first, so a stop while undoing is one of these two as well.
_MOVING_ASIDE = "moving_aside"
_MOVING_IN = "moving_in"
_UNFINISHED = ("Row-Bot didn't start: a restore from a backup isn't finished, because a file in its data folder can't be "
               "moved. Nothing was deleted. Close other programs that use the folder, then start Row-Bot again.")


def kept_in_place(name: str) -> bool:
    """A top-level entry a backup never holds and a restore never touches, but for the files SQLite keeps beside a
    database: a backup never holds them, and a restore moves them with their database (``_stays``)."""
    return name in SECRET_ENTRIES or name in LOCAL_ENTRIES or bool(LOCAL_NAMES.fullmatch(name))


def kept_by_a_save(parts: tuple[str, ...]) -> bool:
    """What a save of a file replaced or was about to write, kept beside it at any depth in case the save is cut off
    (``file_publication``, ``developer.edits``). It is only of use where the save ran: a backup never holds it, and
    an older one that does is restored without it."""
    return ".row-bot-edit-recovery" in parts


def beside_a_database(name: str) -> bool:
    """A file SQLite keeps beside a database. An archive's databases are whole copies, so it needs none."""
    return bool(_BESIDE_DATABASE.fullmatch(name))


def _stays(name: str) -> bool:
    """Whether a restore leaves this top-level entry where it is; a database's own files do as the database does."""
    # The launcher may be writing one of its files right now, by way of a .tmp beside it.
    return name.startswith(PENDING_MARKER) or kept_in_place(_database_of(name.removesuffix(".tmp")))


def _database_of(name: str) -> str:
    """The database a file belongs to by its name; any other name is its own."""
    beside = _BESIDE.fullmatch(name)
    return beside[1] if beside else name


def claude_code_files() -> list[Path]:
    """Claude Code's own files: its sign-in and settings, and its native install.

    They are the person's Claude Code, not Row-Bot's profile. In the container
    image the home is the data folder, so they sit beside the profile; a backup
    never reads them (not even Claude's credential file, to copy it) and a
    restore never moves them.
    """
    home = Path.home()
    files = [home / ".claude", home / ".claude.json", home / ".claude.json.backup",
             home / ".local" / "share" / "claude", home / ".local" / "bin" / "claude",
             home / ".local" / "bin" / "claude.exe", home / ".config" / "anthropic"]
    configured = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    if configured:
        files.append(Path(configured).expanduser())
    return files


def outside_profile(data_dir: Path, folders: Iterable[Path] = ()) -> dict:
    """What sits in the data folder without being the profile.

    A container's home is its data folder, so the workspace (with its Backups
    folder) and the home's own hidden files (tool settings, SSH keys, Claude
    Code's sign-in and install) sit beside the profile there. A backup never
    holds them and a restore never moves them. ``folders`` are the workspace
    and the backups folder; only those inside the data folder count, as do
    Claude Code's files (``claude_code_files``).
    """
    root = data_dir.resolve()
    found: list[tuple[str, ...]] = []
    for folder in (*folders, *claude_code_files()):
        try:
            parts = Path(folder).resolve().relative_to(root).parts
        except (OSError, ValueError):
            continue
        if parts:
            found.append(parts)
    # A folder inside another one moves with it.
    paths = sorted({
        "/".join(parts) for parts in found
        if not any(other != parts and parts[:len(other)] == other for other in found)
    })
    try:
        home_hidden = Path.home().resolve() == root
    except (OSError, RuntimeError):
        home_hidden = False
    return {"paths": paths, "home_hidden": home_hidden}


def is_outside(parts: tuple[str, ...], outside: dict) -> bool:
    """Whether a path (its parts inside the data folder) is not the profile."""
    if not parts:
        return False
    if outside.get("home_hidden") and parts[0].startswith("."):
        return True
    for path in outside.get("paths", ()):
        kept = tuple(PurePosixPath(path).parts)
        if parts[:len(kept)] == kept:
            return True
    return False


def _recorded_outside(marker: dict) -> dict:
    """The marker's record, keeping only safe relative paths."""
    value = marker.get("outside_profile")
    if not isinstance(value, dict):
        return {"paths": [], "home_hidden": False}
    paths = [
        path for path in value.get("paths", []) if isinstance(path, str) and path
        and not path.startswith(("/", "\\")) and "\\" not in path and ":" not in path
        and all(part not in {"", ".", ".."} for part in path.split("/"))
    ] if isinstance(value.get("paths"), list) else []
    return {"paths": paths, "home_hidden": value.get("home_hidden") is True}


def pending(data_dir: Path) -> dict | None:
    marker = data_dir / PENDING_MARKER
    if not marker.is_file():
        return None
    try:
        value = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def cancel(data_dir: Path) -> bool:
    """Drop a staged restore; the current profile is untouched."""
    had = (data_dir / PENDING_MARKER).exists() or (data_dir / PENDING_DIR).exists()
    for name in (f"{PENDING_MARKER}.partial", PENDING_MARKER):
        with contextlib.suppress(FileNotFoundError):
            file_replace.unlink(data_dir / name)
    shutil.rmtree(data_dir / PENDING_DIR, ignore_errors=True)
    return had


def result(data_dir: Path) -> dict | None:
    path = data_dir / RESULT_FILE
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def dismiss_result(data_dir: Path) -> None:
    (data_dir / RESULT_FILE).unlink(missing_ok=True)


def _write_result(data_dir: Path, value: dict) -> None:
    (data_dir / RESULT_FILE).write_text(json.dumps(value, indent=2), encoding="utf-8")


def _record(data_dir: Path, marker: dict) -> dict:
    """Save the marker whole and on the disk before the moves it speaks of."""
    partial = data_dir / f"{PENDING_MARKER}.partial"
    with open(partial, "w", encoding="utf-8") as sink:
        sink.write(json.dumps(marker, indent=2))
        sink.flush()
        os.fsync(sink.fileno())
    file_replace.replace(partial, data_dir / PENDING_MARKER)
    return marker


def _families(names: Iterable[str]) -> list[list[str]]:
    """The names by what moves together, a database first and then the files beside it."""
    found: dict[str, list[str]] = {}
    for name in sorted(names):
        found.setdefault(_database_of(name), []).append(name)
    return [found[key] for key in sorted(found)]


def _there(folder: Path, names: Iterable[str]) -> list[str]:
    return [name for name in names if os.path.lexists(folder / name)]


def _state(entry: Path) -> str:
    """What an entry is by its files' names, sizes and times, which a move keeps; "" when that can't be told."""
    found = hashlib.sha256()

    def add(path: Path, name: str) -> None:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode):
            found.update(f"{name}\0{info.st_size}\0{info.st_mtime_ns}\0".encode("utf-8", "surrogatepass"))
            return
        if path.is_junction():
            raise OSError(f"{name} leads elsewhere")
        found.update(f"{name}/\0".encode("utf-8", "surrogatepass"))
        for child in sorted(os.listdir(path)):
            add(path / child, f"{name}/{child}")

    try:
        add(entry, entry.name)
    except (OSError, RecursionError):
        return ""
    return found.hexdigest()


def _set_apart(data_dir: Path, names: list[str], aside: Path) -> None:
    """Move what a program wrote after a stop in the middle out of the way, together and under its own names. A
    database goes last: should a move fail, no file of it stays behind alone, to be taken for another database's."""
    if not names:
        return
    numbered = (aside / (IN_BETWEEN if number == 1 else f"{IN_BETWEEN}-{number}") for number in itertools.count(1))
    folder = next(place for place in numbered if not _there(place, names))
    folder.mkdir(parents=True, exist_ok=True)
    for name in sorted(names, key=lambda name: (name == _database_of(name), name)):
        file_replace.rename(data_dir / name, folder / name)
    logger.warning("Written while a restore was half done, set aside in %s/%s: %s", aside.name, folder.name,
                   ", ".join(names))


def _move_out(data_dir: Path, names: Iterable[str], folder: Path, aside: Path) -> None:
    """Out of the data folder. A name *folder* has already was moved before a stop, so the one here is newer."""
    for family in _families(names):
        database = _database_of(family[0])
        newer = family if database in family and _there(folder, [database]) else _there(folder, family)
        _set_apart(data_dir, newer, aside)
        for name in family:
            if name not in newer:
                file_replace.rename(data_dir / name, folder / name)


def _move_in(folder: Path, names: Iterable[str], data_dir: Path, aside: Path, *, emptied: bool) -> None:
    """Into the data folder. What is there by such a name is newer, and so are the files beside such a database, but
    for one: when the data folder wasn't *emptied* first, a file alone there waits for its database to come back."""
    for family in _families(names):
        database = _database_of(family[0])
        whole = database in family and (emptied or bool(_there(data_dir, [database])))
        newer = [database + suffix for suffix in _DATABASE_FILES] if whole else family
        _set_apart(data_dir, _there(data_dir, newer), aside)
        for name in family:
            file_replace.rename(folder / name, data_dir / name)


def _free_aside(data_dir: Path, now: datetime | None) -> str:
    name = f"{ASIDE_PREFIX}{(now or datetime.now()).strftime('%Y%m%d-%H%M%S')}"
    return next(found for found in (name, *(f"{name}-{number}" for number in range(2, 1000)))
                if not (data_dir / found).exists())


def apply_pending(data_dir: Path, *, now: datetime | None = None) -> dict | None:
    """Apply a staged restore, or finish one that was stopped; called once at start, before any database opens.

    Everything a backup can hold is moved aside first, then the staged files
    move in. Any failure puts the kept-aside profile back and says so; an
    ``OSError`` from here means that couldn't be done yet either, and the
    marker is still there.
    """
    marker = pending(data_dir)
    if marker is None:
        return None
    staged = data_dir / PENDING_DIR / "files"
    if "phase" not in marker and not staged.is_dir():
        cancel(data_dir)
        return None
    outside = _recorded_outside(marker)
    try:
        if "phase" not in marker:
            marker = _record(data_dir, {**marker, "phase": _MOVING_ASIDE, "kept_aside": _free_aside(data_dir, now)})
        aside = data_dir / marker["kept_aside"]
        if marker["phase"] == _MOVING_ASIDE:
            aside.mkdir(exist_ok=True)
            _park(data_dir, outside, aside)
            _move_out(data_dir, _profile_names(data_dir, outside), aside, aside)
            marker = _record(data_dir, {**marker, "phase": _MOVING_IN, "unpacked": {
                name: _state(staged / name) for name in _profile_names(staged, outside)}})
        # Never let an archive replace what a backup cannot hold.
        _move_in(staged, _profile_names(staged, outside), data_dir, aside, emptied=True)
    except OSError as exc:
        logger.error("Restore could not be applied; keeping the current profile", exc_info=True)
        _put_back(data_dir, marker, outside)
        value = {"status": "failed", "reason": type(exc).__name__,
                 "source_created_at": marker.get("created_at", "")}
    else:
        _unpark(data_dir, outside, aside)
        value = {
            "status": "applied",
            "applied_at": (now or datetime.now()).isoformat(timespec="seconds"),
            "source_created_at": marker.get("created_at", ""),
            "source_name": marker.get("source_name", ""),
            "kept_aside": aside.name,
            # Before 5.6 the old last writes could stay beside a database (U108): row_bot.restored_data.
            "databases_whole": True,
            "sign_in_again": marker.get("sign_in_again", []),
            "documents_left_out": marker.get("documents_left_out") is True,
        }
        logger.info("Restored the profile from a backup; the previous one is in %s", aside.name)
    try:
        _write_result(data_dir, value)
    except OSError:  # The profile is whole either way.
        logger.error("What came of the restore couldn't be saved", exc_info=True)
    cancel(data_dir)
    return value


def _profile_names(folder: Path, outside: dict) -> list[str]:
    """What a restore moves: every top-level entry of the profile, with the files beside its databases."""
    return [entry.name for entry in folder.iterdir()
            if not _stays(entry.name) and not is_outside((entry.name,), outside)]


def _put_back(data_dir: Path, marker: dict, outside: dict) -> None:
    """The kept-aside profile back where it was, whichever phase the restore was in."""
    if "phase" not in marker:
        return  # Nothing was moved yet.
    aside = data_dir / marker["kept_aside"]
    if marker["phase"] == _MOVING_IN:
        # Everything of the profile was aside by then, so what is here came from the backup or was written since. The
        # staged files are deleted in the end, so only what is as it was unpacked goes back to them.
        staged = data_dir / PENDING_DIR / "files"
        staged.mkdir(parents=True, exist_ok=True)
        unpacked = marker.get("unpacked") or {}
        for family in _families(_profile_names(data_dir, outside)):
            if any(not unpacked.get(name) or _state(data_dir / name) != unpacked[name] for name in family):
                _set_apart(data_dir, family, aside)
            else:
                _move_out(data_dir, family, staged, aside)
        _record(data_dir, {**marker, "phase": _MOVING_ASIDE})
    if aside.is_dir():
        _move_in(aside, [entry.name for entry in aside.iterdir() if not entry.name.startswith(IN_BETWEEN)],
                 data_dir, aside, emptied=False)
    _unpark(data_dir, outside, aside)
    with contextlib.suppress(OSError):  # It stays while it holds what was written in between.
        aside.rmdir()


def _parked(data_dir: Path, outside: dict, aside: Path) -> list[tuple[Path, Path]]:
    """(holder, place) of each folder that isn't the profile and sits in the data folder. The holders are this
    restore's own: one an earlier restore couldn't put back is never taken for them."""
    prefix = PARKED_PREFIX + aside.name.removeprefix(ASIDE_PREFIX)
    return [(data_dir / f"{prefix}-{index}", data_dir.joinpath(*PurePosixPath(path).parts))
            for index, path in enumerate(outside["paths"]) if not kept_in_place(PurePosixPath(path).parts[0])]


def _park(data_dir: Path, outside: dict, aside: Path) -> None:
    """The workspace (and anything else that isn't the profile) waits beside the profile while it is swapped."""
    for holder, place in _parked(data_dir, outside, aside):
        if place.is_symlink() or not place.exists():
            continue  # Not there, or waiting already since a stop.
        if holder.exists():
            _set_apart(place.parent, [place.name], aside)
        else:
            file_replace.rename(place, holder)


def _unpark(data_dir: Path, outside: dict, aside: Path) -> None:
    """Put each folder that waited during a restore back where it was."""
    for holder, place in _parked(data_dir, outside, aside):
        if not holder.exists():
            continue
        try:
            place.parent.mkdir(parents=True, exist_ok=True)
            _set_apart(place.parent, _there(place.parent, [place.name]), aside)
            file_replace.rename(holder, place)
        except OSError:
            # It stays, whole, in the data folder under its holder's name.
            logger.error("A folder kept out of the restore stays in %s", holder.name, exc_info=True)


def apply_on_start() -> None:
    """The server's first step: apply a staged restore.

    A start goes on whatever comes of it, but for one case: with part of the
    profile moved and no way on or back for now, Row-Bot would make a new, empty
    profile in its place, so it doesn't start (``SystemExit``) and says why.
    """
    data_dir = None
    try:
        from row_bot.data_paths import get_row_bot_data_dir

        data_dir = get_row_bot_data_dir()
        apply_pending(data_dir)
    except Exception:  # pragma: no cover - start must go on regardless
        logger.error("Pending restore check failed", exc_info=True)
        if data_dir is not None and "phase" in (pending(data_dir) or {}):
            raise SystemExit(_UNFINISHED) from None
