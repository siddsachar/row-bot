"""Backup, report, and guarded apply engine for migration plans."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from row_bot.migration import stores
from row_bot.migration.core import (
    MigrationAction,
    MigrationCategory,
    MigrationItem,
    MigrationPlan,
    MigrationStatus,
    PlanSummary,
)
from row_bot.migration.redaction import REDACTED, redact_mapping, redact_value

# A ticked archive row is copied into the report within these bounds; what is left out is named there.
ARCHIVE_MAX_FILES = 2000
ARCHIVE_MAX_FILE_BYTES = 5 * 1024 * 1024
ARCHIVE_MAX_BYTES = 100 * 1024 * 1024


@dataclass(frozen=True)
class MigrationApplyOptions:
    backup_root: Path | str | None = None
    report_root: Path | str | None = None
    require_backup: bool = True
    allow_without_backup: bool = False
    overwrite: bool = False
    # Memory files (and past chats) go to Import memories to be reviewed: given the files, this opens
    # a batch with them and returns its view (``batch_id``, ``found``, ``conversations``). Without it,
    # memory items are not applied.
    stage_memories: Callable[[list[Path]], dict[str, Any]] | None = None


@dataclass(frozen=True)
class MigrationApplyResult:
    source_plan: MigrationPlan
    items: tuple[MigrationItem, ...]
    backup_dir: Path | None = None
    report_dir: Path | None = None
    warnings: tuple[str, ...] = ()
    started_at: str = ""
    finished_at: str = ""
    backup_manifest: tuple[dict[str, str], ...] = field(default_factory=tuple)
    memory_review: dict[str, Any] | None = None

    @property
    def summary(self) -> PlanSummary:
        return MigrationPlan(source=self.source_plan.source, items=self.items).summary

    def to_dict(self, *, redact: bool = True) -> dict[str, Any]:
        backup_manifest = [dict(entry) for entry in self.backup_manifest]
        if redact:
            backup_manifest = [redact_mapping(entry) for entry in backup_manifest]
        return {
            "source": self.source_plan.source.to_dict(),
            "summary": self.summary.to_dict(),
            "warnings": list(self.warnings),
            "backup_dir": str(self.backup_dir) if self.backup_dir else "",
            "report_dir": str(self.report_dir) if self.report_dir else "",
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "backup_manifest": backup_manifest,
            "memory_review": dict(self.memory_review) if self.memory_review else None,
            "items": [item.to_dict(redact=redact) for item in self.items],
        }


def apply_migration_plan(
    plan: MigrationPlan,
    options: MigrationApplyOptions | None = None,
) -> MigrationApplyResult:
    """Apply selected items from a migration plan with backups and redacted reports."""
    opts = options or MigrationApplyOptions()
    if not opts.require_backup and not opts.allow_without_backup:
        raise ValueError("Disabling migration backups requires allow_without_backup=True.")

    started_at = _timestamp()
    target_root = _target_root(plan)
    report_dir = _unique_dir(_root_or_default(opts.report_root, target_root / "migration-reports") / started_at)
    backup_dir = None
    if opts.require_backup:
        backup_dir = _unique_dir(_root_or_default(opts.backup_root, target_root / "migration-backups") / started_at)

    report_dir.mkdir(parents=True, exist_ok=True)
    if backup_dir is not None:
        backup_dir.mkdir(parents=True, exist_ok=True)

    result_items: list[MigrationItem] = []
    backup_manifest: list[dict[str, str]] = []
    backed_up_targets: set[Path] = set()
    warnings = list(plan.warnings)

    _write_json(report_dir / "plan.json", plan.to_dict(redact=True))
    memories: list[MigrationItem] = []
    for item in plan.items:
        if item.is_archive_only:
            # Copied into the report only when the person ticked it.
            result_items.append(_archive_to_report(item, report_dir) if item.selected
                                else item.with_status(MigrationStatus.SKIPPED, "not ticked"))
            continue
        if not _should_apply(item, overwrite=opts.overwrite):
            result_items.append(item.with_status(MigrationStatus.SKIPPED, item.reason or "not selected for apply"))
            continue
        if item.status == MigrationStatus.CONFLICT and not opts.overwrite:
            result_items.append(item.with_status(MigrationStatus.BLOCKED, "target conflict requires overwrite"))
            continue
        if item.details.get("store") == stores.MEMORY_REVIEW:
            memories.append(item)  # staged together once the rest is applied
            continue
        try:
            backups = _apply_item(
                item,
                target_root,
                backup_dir,
                overwrite=opts.overwrite,
                backed_up_targets=backed_up_targets,
            )
            backup_manifest.extend(backups)
            details = dict(item.details)
            if backups:
                details["backup_count"] = len(backups)
            kept = next((entry for entry in backups if "kept_as" in entry), {})
            kept_as = kept.get("kept_as", "")
            if kept_as:
                details["kept_as"] = kept_as
                details["kept_key"] = kept["key"]
            reason = f"applied; your earlier key is kept as {kept_as}" if kept_as else "applied"
            result_items.append(_replace_item(item, status=MigrationStatus.MIGRATED, reason=reason, details=details))
        except Exception as exc:
            result_items.append(item.with_status(MigrationStatus.ERROR, str(exc)))
    memory_review = None
    if memories:
        staged, memory_review = _stage_memories(memories, plan.source.root, target_root, opts.stage_memories)
        result_items.extend(staged)

    finished_at = _timestamp()
    result = MigrationApplyResult(
        source_plan=plan,
        items=tuple(result_items),
        backup_dir=backup_dir,
        report_dir=report_dir,
        warnings=tuple(dict.fromkeys(warnings)),
        started_at=started_at,
        finished_at=finished_at,
        backup_manifest=tuple(backup_manifest),
        memory_review=memory_review,
    )
    _write_json(report_dir / "result.json", result.to_dict(redact=True))
    _write_json(report_dir / "backup_manifest.json", {"entries": backup_manifest})
    _write_summary(report_dir / "summary.md", result)
    return result


def _apply_item(
    item: MigrationItem,
    target_root: Path,
    backup_dir: Path | None,
    *,
    overwrite: bool,
    backed_up_targets: set[Path],
) -> list[dict[str, str]]:
    if item.category == MigrationCategory.API_KEYS:
        return _apply_secret_item(item, target_root, backup_dir, overwrite=overwrite, backed_up_targets=backed_up_targets)
    store = item.details.get("store")
    if store is not None:
        return _apply_store_item(item, str(store), target_root, backup_dir, backed_up_targets=backed_up_targets)
    if item.action == MigrationAction.COPY:
        return _copy_file_item(item, target_root, backup_dir, overwrite=overwrite, backed_up_targets=backed_up_targets)
    raise ValueError(f"unsupported migration action for apply: {item.action.value}")


def _copy_file_item(
    item: MigrationItem,
    target_root: Path,
    backup_dir: Path | None,
    *,
    overwrite: bool,
    backed_up_targets: set[Path],
) -> list[dict[str, str]]:
    source = _require_source(item)
    target, _fragment = _target_file_and_fragment(item)
    if target.exists() and not overwrite and item.status == MigrationStatus.CONFLICT:
        raise FileExistsError(str(target))
    backups = _backup_existing(target, backup_dir, target_root, backed_up_targets)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return backups


def _apply_store_item(
    item: MigrationItem,
    store: str,
    target_root: Path,
    backup_dir: Path | None,
    *,
    backed_up_targets: set[Path],
) -> list[dict[str, str]]:
    """Write one item into the Row-Bot store it names, backing up that store's file first."""
    target, fragment = _target_file_and_fragment(item)
    backups = _backup_existing(target, backup_dir, target_root, backed_up_targets)
    details = item.details
    if store == stores.PERSONALITY:
        stores.write_personality(target_root, str(details["personality"]))
    elif store == stores.INSTRUCTIONS_SKILL:
        source = _require_source(item)
        text = stores.instructions_skill(source.read_text(encoding="utf-8-sig"), str(details["app"]),
                                         str(details["app_label"]), source.name)
        if not text:
            raise ValueError("the instructions file is empty now")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    elif store == stores.MCP_SERVER:
        stores.add_mcp_server(target_root, fragment, dict(details["server"]))
    elif store == stores.DEFAULT_MODEL:
        stores.write_default_model(target_root, str(details["model"]))
    elif store == stores.CUSTOM_ENDPOINT:
        stores.add_custom_endpoint(target_root, dict(details["endpoint"]))
    else:
        raise ValueError(f"unsupported migration store: {store}")
    return backups


def _stage_memories(
    items: list[MigrationItem],
    source_root: Path,
    target_root: Path,
    stage: Callable[[list[Path]], dict[str, Any]] | None,
) -> tuple[list[MigrationItem], dict[str, Any] | None]:
    """Every chosen memory file in one Import memories batch, to be reviewed there."""
    try:
        if stage is None or not stores.is_live_data_dir(target_root):
            raise ValueError("Memories are reviewed only into this Row-Bot's own memory.")
        files = [source_root / relative for item in items for relative in item.details.get("files", [])]
        for path in files:
            if not path.resolve().is_relative_to(source_root.resolve()) or not path.is_file():
                raise FileNotFoundError(path.name)
        staged = stage(files)
        review = {"batch_id": str(staged["batch_id"]), "found": int(staged["found"]),
                  "conversations": int((staged.get("conversations") or {}).get("available") or 0)}
    except Exception as exc:
        return [item.with_status(MigrationStatus.ERROR, str(exc) or exc.__class__.__name__) for item in items], None
    reason = "ready to review in Import memories"
    return [_replace_item(item, status=MigrationStatus.MIGRATED, reason=reason,
                          details={**item.details, "review_batch": review["batch_id"]}) for item in items], review


_KEPT_AS_INFIX = "_BEFORE_IMPORT_"


def _apply_secret_item(
    item: MigrationItem,
    target_root: Path,
    backup_dir: Path | None,
    *,
    overwrite: bool,
    backed_up_targets: set[Path],
) -> list[dict[str, str]]:
    env_path = _require_source(item)
    env_var = str(item.details.get("env_var") or _target_file_and_fragment(item)[1] or "").strip()
    if not env_var:
        raise ValueError("secret item is missing env_var metadata")
    env = _parse_env(env_path)
    if env_var not in env:
        raise KeyError(f"{env_var} was not found in source env file")
    target, fragment = _target_file_and_fragment(item)
    name = fragment or env_var
    from row_bot.api_keys import get_key_for_data_dir, set_key_for_data_dir

    # The person's own key is never replaced unless they chose to, and then it is kept as a backup
    # key in the same secret store (never in a file or the report).
    own = get_key_for_data_dir(target_root, name)
    if own and not overwrite:
        raise FileExistsError(f"{name} is already saved; your key was kept")
    backups = _backup_existing(target, backup_dir, target_root, backed_up_targets)
    if own and own != env[env_var]:
        if backup_dir is None:
            raise RuntimeError("backup is required before replacing a saved key")
        kept_as = f"{name}{_KEPT_AS_INFIX}{backup_dir.name}"
        set_key_for_data_dir(target_root, kept_as, own)
        if get_key_for_data_dir(target_root, kept_as) != own:
            raise RuntimeError(f"could not keep a backup of {name}")
        backups.append({"source": f"{target}#{name}", "backup": f"key store: {kept_as}", "key": name,
                        "kept_as": kept_as})
    set_key_for_data_dir(target_root, name, env[env_var])
    _reload_live_keys(target_root)
    return backups


def restore_replaced_key(target_root: Path, name: str, kept_as: str) -> None:
    """Put the key an import replaced back under its own name, from the backup that import kept.

    The backup stays, so nothing is lost either way; the value never leaves the secret store.
    """
    if not name or not kept_as.startswith(f"{name}{_KEPT_AS_INFIX}"):
        raise ValueError("not a backup of this key")
    from row_bot.api_keys import get_key_for_data_dir, set_key_for_data_dir

    old = get_key_for_data_dir(target_root, kept_as)
    if not old:
        if replaced_key_is_kept(target_root, name, kept_as):
            raise RuntimeError("the key store can't be read just now")
        raise LookupError("the backup is not in the key store")
    set_key_for_data_dir(target_root, name, old)
    if get_key_for_data_dir(target_root, name) != old:
        raise RuntimeError(f"could not restore {name}")
    _reload_live_keys(target_root)
    provider_id = _provider_with_its_own_key(target_root, name)
    if provider_id:
        # A key saved in Settings since then is what this provider uses: it gives way, as any replaced key does.
        from row_bot.providers.credential_controls import save_api_key

        save_api_key(provider_id, old)


def _provider_with_its_own_key(target_root: Path, name: str) -> str | None:
    """The provider of this Row-Bot that reads *name*'s key from where Settings saves it, if one does."""
    if not stores.is_live_data_dir(target_root):
        return None
    from row_bot.providers.auth_store import PROVIDER_API_KEY_ENV, saved_in_settings

    return next((provider_id for provider_id, env_var in PROVIDER_API_KEY_ENV.items()
                 if env_var == name and saved_in_settings(provider_id)), None)


def kept_keys(data_dir: Path) -> list[dict[str, Any]]:
    """The keys of the person's that imports replaced and whose backups are still kept in *data_dir*'s key
    store: names and times, never a value."""
    from row_bot.api_keys import get_key_for_data_dir, saved_key_times_for_data_dir

    kept = []
    for kept_as, saved_at in sorted(saved_key_times_for_data_dir(data_dir).items(), reverse=True):
        name, infix, _ = kept_as.partition(_KEPT_AS_INFIX)
        if not name or not infix:
            continue
        old = get_key_for_data_dir(data_dir, kept_as)
        kept.append({"kept_as": kept_as, "name": name, "kept_at": saved_at,
                     "in_use": bool(old) and old == _key_in_use(data_dir, name)})
    return kept


def _key_in_use(data_dir: Path, name: str) -> str:
    from row_bot.api_keys import get_key_for_data_dir

    provider_id = _provider_with_its_own_key(data_dir, name)
    if provider_id:
        from row_bot.providers.auth_store import get_provider_secret

        return get_provider_secret(provider_id, "api_key")
    return get_key_for_data_dir(data_dir, name)


def delete_kept_key(data_dir: Path, kept_as: str) -> None:
    """Delete one backup of a replaced key for good; the key in use stays."""
    from row_bot import secret_store
    from row_bot.api_keys import forget_key_for_data_dir

    name, infix, _ = kept_as.partition(_KEPT_AS_INFIX)
    if not name or not infix:
        raise ValueError("not a backup of a key")
    try:
        forget_key_for_data_dir(data_dir, kept_as)
    except secret_store.SecretStoreError:
        raise RuntimeError("the key store can't delete it just now") from None


def replaced_key_is_kept(target_root: Path, name: str, kept_as: str) -> bool:
    """Whether an import's backup of a key can still be put back. A key store that can't be read just now
    says nothing about it, so it counts as kept."""
    if not name or not kept_as.startswith(f"{name}{_KEPT_AS_INFIX}"):
        return False
    from row_bot import secret_store
    from row_bot.api_keys import get_key_for_data_dir

    if get_key_for_data_dir(target_root, kept_as):
        return True
    try:
        return bool(secret_store.get_secret(kept_as, service=secret_store.service_name_for(target_root)))
    except secret_store.SecretStoreError:
        return True


def _reload_live_keys(target_root: Path) -> None:
    """This Row-Bot reads its saved keys once: after a key in its own data folder changes, read them again."""
    if stores.is_live_data_dir(target_root):
        from row_bot.api_keys import apply_keys

        apply_keys()


def _archive_to_report(item: MigrationItem, report_dir: Path) -> MigrationItem:
    try:
        source = _require_source(item)
        archive_relative = str(item.details.get("relative_path") or source.name).replace("\\", "/")
        archive_root = report_dir / "archive"
        target = archive_root / archive_relative
        if not target.resolve().is_relative_to(archive_root.resolve()):
            raise ValueError("archive path leaves the report folder")
        target.parent.mkdir(parents=True, exist_ok=True)
        copied, left_out = _copy_archive_path(source, target)
        details = dict(item.details)
        details["archived_to"] = str(target)
        details["archived_files"] = copied
        reason = "copied into the report"
        if left_out:
            listing = target / _LEFT_OUT_NAME if source.is_dir() else target.with_name(f"{target.name}-{_LEFT_OUT_NAME}")
            listing.parent.mkdir(parents=True, exist_ok=True)
            listing.write_text("\n".join(left_out) + "\n", encoding="utf-8")
            details["left_out"] = len(left_out)
            reason += f"; {len(left_out)} left out (listed in {listing.name})"
        return _replace_item(item, status=MigrationStatus.MIGRATED, reason=reason, details=details, target=target)
    except Exception as exc:
        return item.with_status(MigrationStatus.ERROR, str(exc))


def _should_apply(item: MigrationItem, *, overwrite: bool) -> bool:
    if not item.selected:
        return False
    if item.status in {MigrationStatus.PLANNED, MigrationStatus.SENSITIVE}:
        return True
    return overwrite and item.status == MigrationStatus.CONFLICT


_LEFT_OUT_NAME = "LEFT-OUT.txt"


def _copy_archive_path(source: Path, target: Path) -> tuple[int, list[str]]:
    """Copy *source* (a file or a folder) redacted into *target*; return the count copied and what was left out.

    Links are never followed; a file over ARCHIVE_MAX_FILE_BYTES, and anything past ARCHIVE_MAX_FILES or
    ARCHIVE_MAX_BYTES in all, is left out and named instead.
    """
    if source.is_symlink():
        return 0, [f"{source.name} (a link, not followed)"]
    files: list[Path] = [source]
    if source.is_dir():
        files = []
        for folder, folders, names in os.walk(source):  # links to folders are listed, never entered
            here = Path(folder)
            folders.sort()
            links = [name for name in folders if (here / name).is_symlink()]
            files.extend(here / name for name in sorted([*names, *links]))
    copied, total, left_out = 0, 0, []
    for child in files:
        relative = child.relative_to(source).as_posix() if source.is_dir() else child.name
        if child.is_symlink() or not child.is_file():
            left_out.append(f"{relative} (a link or special file, not followed)")
            continue
        size = child.stat().st_size
        if size > ARCHIVE_MAX_FILE_BYTES:
            left_out.append(f"{relative} (too large: {size} bytes)")
            continue
        if copied >= ARCHIVE_MAX_FILES or total + size > ARCHIVE_MAX_BYTES:
            left_out.append(f"{relative} (past the report's limit)")
            continue
        _copy_archive_file(child, target / relative if source.is_dir() else target)
        copied += 1
        total += size
    return copied, left_out


def _copy_archive_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    redacted = _redacted_archive_text(source)
    if redacted is not None:
        target.write_text(redacted, encoding="utf-8")
        return
    target.write_text(
        "[Binary or unsupported archive file omitted from migration report. Review the original source file manually.]\n",
        encoding="utf-8",
    )


def _redacted_archive_text(source: Path) -> str | None:
    try:
        text = source.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None
    except OSError:
        return None
    suffix = source.suffix.lower()
    if suffix == ".jsonl":
        return "".join(_redacted_json_line(line) for line in text.splitlines(keepends=True))
    if suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return _redact_key_value_lines(text)
        redacted = redact_value(data)
        return json.dumps(redacted, indent=2, sort_keys=True) + "\n"
    return _redact_key_value_lines(text)


def _redacted_json_line(line: str) -> str:
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return _redact_key_value_lines(line)
    return json.dumps(redact_value(data), sort_keys=True) + ("\n" if line.endswith("\n") else "")


def _redact_key_value_lines(text: str) -> str:
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        separator = "=" if "=" in stripped else ":" if ":" in stripped else ""
        if not stripped or stripped.startswith("#") or not separator:
            lines.append(line)
            continue
        prefix, value = line.split(separator, 1)
        redacted = redact_value(value.strip().strip('"').strip("'"), key=prefix.strip())
        if redacted == REDACTED:
            lines.append(f"{prefix}{separator} {REDACTED}")
        else:
            lines.append(line)
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


def _backup_existing(
    target: Path,
    backup_dir: Path | None,
    target_root: Path,
    backed_up_targets: set[Path],
) -> list[dict[str, str]]:
    target_key = target.resolve()
    if target_key in backed_up_targets:
        return []
    if not target.exists():
        backed_up_targets.add(target_key)
        return []
    if backup_dir is None:
        raise RuntimeError("backup is required before overwriting an existing migration target")
    relative = _relative_to_root(target, target_root)
    destination = backup_dir / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    if target.is_dir():
        shutil.copytree(target, destination, dirs_exist_ok=True)
    else:
        shutil.copy2(target, destination)
    backed_up_targets.add(target_key)
    return [{"source": str(target), "backup": str(destination)}]


def _require_source(item: MigrationItem) -> Path:
    if item.source is None:
        raise FileNotFoundError(f"{item.id} has no source path")
    source = Path(item.source)
    if not source.exists():
        raise FileNotFoundError(str(source))
    return source


def _target_file_and_fragment(item: MigrationItem) -> tuple[Path, str]:
    if item.target is None:
        raise ValueError(f"{item.id} has no target path")
    raw = str(item.target)
    file_part, fragment = raw.split("#", 1) if "#" in raw else (raw, "")
    return Path(file_part), fragment


def _parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _replace_item(
    item: MigrationItem,
    *,
    status: MigrationStatus,
    reason: str,
    details: dict[str, Any] | None = None,
    target: Path | str | None = None,
) -> MigrationItem:
    return MigrationItem(
        id=item.id,
        category=item.category,
        action=item.action,
        status=status,
        source=item.source,
        target=item.target if target is None else target,
        label=item.label,
        reason=reason,
        details=dict(item.details if details is None else details),
        sensitivity=item.sensitivity,
        conflict_policy=item.conflict_policy,
        selected=item.selected,
        requires_confirmation=item.requires_confirmation,
    )


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _write_summary(path: Path, result: MigrationApplyResult) -> None:
    summary = result.summary
    lines = [
        "# Migration Apply Report",
        "",
        f"Provider: {result.source_plan.source.provider.value}",
        f"Source: {result.source_plan.source.root}",
        f"Started: {result.started_at}",
        f"Finished: {result.finished_at}",
        f"Migrated: {summary.migrated}",
        f"Skipped: {summary.skipped}",
        f"Blocked: {summary.blocked}",
        f"Errors: {summary.errors}",
        "",
        "## Items",
    ]
    for item in result.items:
        kept = (f" (your earlier key is kept as {item.details['kept_as']}; Restore my old key in Settings › Data)"
                if item.details.get("kept_as") else "")
        lines.append(f"- {item.status.value}: {item.id} - {item.label or item.reason}{kept}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _root_or_default(value: Path | str | None, default: Path) -> Path:
    return Path(value).expanduser() if value is not None else default


def _target_root(plan: MigrationPlan) -> Path:
    raw = plan.metadata.get("target_root")
    return Path(str(raw)).expanduser() if raw else Path.cwd() / "migration-target"


def _unique_dir(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(2, 1000):
        candidate = path.with_name(f"{path.name}-{index}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"could not allocate unique migration directory below {path.parent}")


def _relative_to_root(path: Path, root: Path) -> Path:
    try:
        return path.relative_to(root)
    except ValueError:
        safe = str(path).replace(":", "").replace("\\", "/").strip("/")
        return Path("external") / safe


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
