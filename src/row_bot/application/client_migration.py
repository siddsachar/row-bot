"""Explicit local-owner preview of the existing selective migration planner."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import UUID, uuid4

from row_bot import file_replace
from row_bot.application.client_platform import ClientPlatformError
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.migration import (
    MigrationApplyOptions, MigrationPlan, MigrationStatus,
    apply_migration_plan, build_migration_plan, delete_kept_key, kept_keys, replaced_key_is_kept,
    restore_replaced_key,
)
from row_bot.migration.redaction import REDACTED, redact_value

_LOCK = RLock()
_PLANS: dict[str, dict[str, Any]] = {}
# By command: a preview is its window's, but an import and what it left (a key to put back, memories to review)
# are the person's. A reload, another window and a restarted Row-Bot all find it.
_RECEIPTS: dict[str, dict[str, Any]] = {}
_ACTIVE: set[str] = set()
MAX_KEPT_KEYS = 256


def _journal_path(command_id: str) -> Path:
    try:
        if str(UUID(command_id)) != command_id:
            raise ValueError
    except ValueError:
        raise ClientPlatformError("invalid_migration_command") from None
    return get_row_bot_data_dir(create=False) / "migration-commands" / f"{command_id}.json"


def _interrupted_receipt(command_id: str) -> dict[str, Any]:
    return {
        "schema_version": 1, "command_id": command_id, "status": "interrupted",
        "summary": dict.fromkeys(("total", "selected", "ready", "migrated", "conflicts", "sensitive", "archive_only", "skipped", "blocked", "errors"), 0),
        "report": "", "warnings": ["The import was interrupted. Inspect the target and backups, then scan again."],
        "failed_items": [], "memory_review": None, "replaced_keys": [],
    }


def _read_journal(command_id: str) -> dict[str, Any] | None:
    path = _journal_path(command_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("command_id") == command_id:
            return data
    except (OSError, ValueError):
        pass
    return {"command_id": command_id, "receipt": _interrupted_receipt(command_id)}


def _reserve_journal(command_id: str, plan_id: str, digest: str) -> dict[str, Any] | None:
    path = _journal_path(command_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _read_journal(command_id)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        json.dump({"command_id": command_id, "plan_id": plan_id, "review_digest": digest,
                   "receipt": _interrupted_receipt(command_id)}, output)
        output.flush()
        os.fsync(output.fileno())
    return None


def _finish_journal(command_id: str, plan_id: str, digest: str, receipt: dict[str, Any],
                    kept: dict[str, Any] | None = None) -> None:
    """*kept* is what only the server reads: the target folder and the key backups' names."""
    path = _journal_path(command_id)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as output:
        json.dump({"command_id": command_id, "plan_id": plan_id, "review_digest": digest,
                   "receipt": receipt, **(kept or {})}, output)
        output.flush()
        os.fsync(output.fileno())
    file_replace.replace(temporary, path)


_OPENCLAW_FOLDERS = (".openclaw", ".clawdbot", ".moltbot")


def _usual_place(provider: str) -> tuple[Path, str] | None:
    """The old app's folder in its usual place, when it really is that app, with that place in words."""
    from row_bot.migration import detection

    if provider == "hermes":
        return detection.find_hermes_home()
    for name in _OPENCLAW_FOLDERS:
        folder = Path.home() / name
        if folder.is_dir() and not folder.is_symlink() and detection._looks_like_openclaw(folder):
            return folder, f"~/{name}"
    return None


def _usual_folder(provider: str) -> Path | None:
    found = _usual_place(provider)
    return found[0] if found else None


def detect_sources() -> dict[str, Any]:
    """Which old apps are in their usual folders (the place in words only, never the path)."""
    sources = []
    for provider, label in (("hermes", "Hermes Agent"), ("openclaw", "OpenClaw")):
        found = _usual_place(provider)
        sources.append({"provider": provider, "label": label, "found": found is not None,
                        "place": found[1] if found is not None else None})
    return {"sources": sources, "kept_keys": read_kept_keys()}


def read_kept_keys(names: set[str] | None = None) -> list[dict[str, Any]]:
    """The person's old keys that imports replaced in this Row-Bot, for as long as their backups are kept:
    all of them, or only those of *names*. Never a value."""
    kept = kept_keys(get_row_bot_data_dir(create=False))
    return [key for key in kept if names is None or key["name"] in names][:MAX_KEPT_KEYS]


def change_kept_key(*, kept_as: str, operation: str) -> dict[str, Any]:
    """Put an old key back from its backup, or delete that backup for good. The page names the backup, which
    must be one of this Row-Bot's; no value leaves the secret store."""
    data_dir = get_row_bot_data_dir(create=False)
    with _LOCK:
        if _ACTIVE:
            raise ClientPlatformError("migration_apply_busy")
        _ACTIVE.add(kept_as)
    try:
        key = next((key for key in kept_keys(data_dir) if key["kept_as"] == kept_as), None)
        if key is None:
            raise ClientPlatformError("migration_key_backup_missing")
        if operation == "delete":
            try:
                delete_kept_key(data_dir, kept_as)
            except RuntimeError:
                raise ClientPlatformError("migration_key_delete_failed") from None
        else:
            _put_back(data_dir, key["name"], kept_as)
    finally:
        with _LOCK:
            _ACTIVE.discard(kept_as)
    return {"kept_keys": read_kept_keys()}


def _put_back(target: Path, name: str, kept_as: str) -> None:
    try:
        restore_replaced_key(target, name, kept_as)
    except (LookupError, ValueError):
        raise ClientPlatformError("migration_key_backup_missing") from None
    except RuntimeError:  # the key store didn't answer or didn't keep the write; the backup is untouched
        raise ClientPlatformError("migration_key_restore_failed") from None


def _roots(provider: str, source: str, target: str) -> tuple[Path, Path]:
    if provider not in {"hermes", "openclaw"} or len(source) > 2048 or len(target) > 2048:
        raise ClientPlatformError("invalid_migration_selection")
    if not source:
        # No folder given: the one found in its usual place.
        usual = _usual_folder(provider)
        if usual is None:
            raise ClientPlatformError("migration_source_not_found")
        source = str(usual)
    source_root = Path(source).expanduser()
    target_root = Path(target).expanduser() if target else get_row_bot_data_dir(create=False)
    if not source_root.is_absolute() or not target_root.is_absolute():
        raise ClientPlatformError("invalid_migration_selection")
    source_root = source_root.resolve()
    target_root = target_root.resolve()
    if not source_root.is_dir() or source_root == target_root or source_root.is_relative_to(target_root) or target_root.is_relative_to(source_root):
        raise ClientPlatformError("invalid_migration_selection")
    return source_root, target_root


def _fingerprint(plan: MigrationPlan) -> str:
    """Fence a preview to source/target file metadata and the dry-run plan."""
    paths: set[Path] = {plan.source.root}
    for item in plan.items:
        if item.source:
            paths.add(Path(str(item.source).split("#", 1)[0]))
        if item.target:
            paths.add(Path(str(item.target).split("#", 1)[0]))
    if len(paths) > 4096:
        raise ClientPlatformError("migration_plan_too_large")
    stamps = []
    for path in sorted(paths, key=str):
        try:
            stat = path.stat()
            stamps.append((str(path), stat.st_size, stat.st_mtime_ns, stat.st_mode))
        except OSError:
            stamps.append((str(path), None))
    payload = {"plan": plan.to_dict(redact=True), "stamps": stamps}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _target_label(target: str | Path | None, root: Path) -> str:
    if not target:
        return ""
    raw, separator, fragment = str(target).partition("#")
    try:
        relative = Path(raw).resolve().relative_to(root)
    except ValueError:
        return "Outside target folder"
    return str(relative) + (f"#{fragment}" if separator else "")


def _safe_note(value: str, source: Path, target: Path) -> str:
    """A note for the page: no folder paths, and every word that looks like a key masked (the rest of
    the sentence stays readable)."""
    text = str(value)
    for root in (source, target):
        text = text.replace(str(root), "[folder]")
    words, masked, hide_next = text.split(" "), [], False
    for word in words:
        hidden = hide_next or redact_value(word) == REDACTED
        masked.append(REDACTED if hidden else word)
        hide_next = word.lower() in {"bearer", "basic"}
    return " ".join(masked)[:512]


def _preview(plan_id: str, plan: MigrationPlan, target_root: Path, revision: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "plan_id": plan_id,
        "revision": revision,
        "provider": plan.source.provider.value,
        "source_found": plan.source.found,
        "source_label": plan.source.label[:128],
        "summary": plan.summary.to_dict(),
        "warnings": [_safe_note(value, plan.source.root, target_root) for value in plan.warnings[:64]],
        "items": [
            {
                "id": item.id[:128],
                "category": item.category.value,
                "action": item.action.value,
                "status": item.status.value,
                "label": item.label[:256],
                "reason": _safe_note(item.reason, plan.source.root, target_root),
                "target": str(item.details.get("place") or _target_label(item.target, target_root))[:256],
                "sensitivity": item.sensitivity.value,
                "selected": item.selected,
                "requires_confirmation": item.requires_confirmation,
            }
            for item in plan.items[:4096]
        ],
    }


def scan_migration(
    *, owner_id: str, provider: str, source: str, target: str = "", include_secrets: bool = False,
    same_source_as: str | None = None,
) -> dict[str, Any]:
    """Build a read-only plan only after the owner requests a scan."""
    if same_source_as is not None:
        # A rescan with other choices reuses the folder of this owner's last preview.
        with _LOCK:
            saved = _PLANS.get(same_source_as)
        if saved is None or saved["owner_id"] != owner_id:
            raise ClientPlatformError("migration_plan_missing")
        source = str(saved["source"])
    source_root, target_root = _roots(provider, source, target)
    plan = build_migration_plan(provider, source_root, target_root=target_root, include_secrets=include_secrets)
    if len(plan.items) > 4096:
        raise ClientPlatformError("migration_plan_too_large")
    revision = _fingerprint(plan)
    plan_id = str(uuid4())
    with _LOCK:
        if len(_PLANS) >= 16:
            _PLANS.pop(next(iter(_PLANS)))
        _PLANS[plan_id] = {
            "owner_id": owner_id,
            "source": source_root,
            "target": target_root,
            "include_secrets": include_secrets,
            "revision": revision,
            "plan": plan,
        }
    return _preview(plan_id, plan, target_root, revision)


def _selected_plan(
    *, owner_id: str, plan_id: str, revision: str,
    selected_ids: list[str], overwrite: bool,
) -> tuple[MigrationPlan, dict[str, Any]]:
    with _LOCK:
        saved = _PLANS.get(plan_id)
        if not saved or saved["owner_id"] != owner_id:
            raise ClientPlatformError("migration_plan_missing")
    if revision != saved["revision"] or len(selected_ids) > 4096 or len(set(selected_ids)) != len(selected_ids):
        raise ClientPlatformError("migration_changed")
    plan = build_migration_plan(
        saved["plan"].source.provider,
        saved["source"],
        target_root=saved["target"],
        include_secrets=saved["include_secrets"],
    )
    if _fingerprint(plan) != revision:
        raise ClientPlatformError("migration_changed")
    selected = set(selected_ids)
    choices = {item.id: item for item in plan.items}
    if len(choices) != len(plan.items) or not selected.issubset(choices):
        raise ClientPlatformError("invalid_migration_selection")
    for item_id in selected:
        item = choices[item_id]
        # An archive row ticked is copied into the import's report.
        if item.action.value == "manual_review" or item.status not in (
            {MigrationStatus.PLANNED, MigrationStatus.SENSITIVE, MigrationStatus.ARCHIVE_ONLY, MigrationStatus.CONFLICT}
            if overwrite else {MigrationStatus.PLANNED, MigrationStatus.SENSITIVE, MigrationStatus.ARCHIVE_ONLY}
        ):
            raise ClientPlatformError("invalid_migration_selection")
    for item in plan.items:
        if item.source:
            try:
                Path(str(item.source).split("#", 1)[0]).resolve().relative_to(saved["source"])
            except ValueError:
                raise ClientPlatformError("migration_path_escaped") from None
        if item.target:
            try:
                Path(str(item.target).split("#", 1)[0]).resolve().relative_to(saved["target"])
            except ValueError:
                raise ClientPlatformError("migration_path_escaped") from None
    if not selected:
        raise ClientPlatformError("invalid_migration_selection")
    chosen = MigrationPlan(
        source=plan.source,
        # Only the exact rows the owner chose.
        items=tuple(item.with_selection(True) for item in plan.items if item.id in selected),
        warnings=plan.warnings,
        metadata=dict(plan.metadata),
    )
    return chosen, saved


def _review_digest(plan_id: str, revision: str, selected_ids: list[str], overwrite: bool) -> str:
    return hashlib.sha256(json.dumps({
        "plan_id": plan_id, "revision": revision,
        "selected_ids": sorted(selected_ids), "overwrite": overwrite,
    }, sort_keys=True).encode()).hexdigest()


def review_migration_apply(
    *, owner_id: str, plan_id: str, revision: str,
    selected_ids: list[str], overwrite: bool,
) -> dict[str, Any]:
    """Rebuild the exact plan and disclose what a later apply will change."""
    plan, _saved = _selected_plan(
        owner_id=owner_id, plan_id=plan_id, revision=revision,
        selected_ids=selected_ids, overwrite=overwrite,
    )
    selected = [item for item in plan.items if item.selected]
    return {
        "schema_version": 1,
        "plan_id": plan_id,
        "revision": revision,
        "review_digest": _review_digest(plan_id, revision, selected_ids, overwrite),
        "selected": len(selected),
        "conflicts": sum(item.status == MigrationStatus.CONFLICT for item in selected),
        "sensitive": sum(item.requires_confirmation for item in selected),
        "overwrite": overwrite,
        "backup_required": True,
    }


def apply_selected_migration(
    *, owner_id: str, command_id: str, plan_id: str, revision: str,
    review_digest: str, selected_ids: list[str], overwrite: bool,
    confirmed: bool,
) -> dict[str, Any]:
    """Apply one reviewed selection with mandatory backups and a redacted result."""
    try:
        if str(UUID(command_id)) != command_id:
            raise ValueError
    except ValueError:
        raise ClientPlatformError("invalid_migration_command") from None
    digest = _review_digest(plan_id, revision, selected_ids, overwrite)
    with _LOCK:
        prior = _RECEIPTS.get(command_id)
        if prior:
            if prior["review_digest"] != digest or prior["plan_id"] != plan_id:
                raise ClientPlatformError("migration_command_conflict")
            return prior["receipt"]
        if _ACTIVE:
            raise ClientPlatformError("migration_apply_busy")
        if not confirmed or review_digest != digest:
            raise ClientPlatformError("migration_confirmation_required")
        _ACTIVE.add(command_id)
    try:
        plan, saved = _selected_plan(
            owner_id=owner_id, plan_id=plan_id, revision=revision,
            selected_ids=selected_ids, overwrite=overwrite,
        )
        journal = _reserve_journal(command_id, plan_id, digest)
        if journal:
            if journal.get("plan_id") != plan_id or journal.get("review_digest") != digest:
                raise ClientPlatformError("migration_command_conflict")
            return journal["receipt"]
        from row_bot.application import memory_import

        result = apply_migration_plan(
            plan,
            MigrationApplyOptions(
                require_backup=True, overwrite=overwrite,
                # Memories wait in Import memories for this owner to review.
                stage_memories=lambda files: memory_import.stage_local(owner_id, files),
            ),
        )
        report_root = saved["target"]
        report = ""
        if result.report_dir:
            try:
                report = str(result.report_dir.resolve().relative_to(report_root))[:256]
            except ValueError:
                report = "Import report"
        receipt = {
            "schema_version": 1,
            "command_id": command_id,
            "status": "completed" if result.summary.errors == 0 else "partial",
            "summary": result.summary.to_dict(),
            "report": report,
            "warnings": [_safe_note(value, saved["source"], saved["target"]) for value in result.warnings[:64]],
            "failed_items": [
                {"id": item.id[:128], "status": item.status.value,
                 "reason": _safe_note(item.reason, saved["source"], saved["target"])}
                for item in result.items if item.status in {MigrationStatus.ERROR, MigrationStatus.BLOCKED}
            ][:4096],
            "memory_review": result.memory_review,
        }
        # Keys of the person's that this import replaced: each can be put back from its backup.
        replaced = [item for item in result.items
                    if item.status == MigrationStatus.MIGRATED and item.details.get("kept_as")][:4096]
        receipt["replaced_keys"] = [{"id": item.id[:128], "name": str(item.details.get("kept_key") or "")[:128],
                                     "restored": False, "available": True} for item in replaced]
        kept = {"target": str(saved["target"]),
                "backups": {item.id[:128]: str(item.details["kept_as"]) for item in replaced}}
        with _LOCK:
            if len(_RECEIPTS) >= 32:
                _RECEIPTS.pop(next(iter(_RECEIPTS)))
            _RECEIPTS[command_id] = {"plan_id": plan_id, "review_digest": digest, "receipt": receipt, **kept}
        _finish_journal(command_id, plan_id, digest, receipt, kept)
        return receipt
    finally:
        with _LOCK:
            _ACTIVE.discard(command_id)


def _kept_backup(entry: dict[str, Any], row: dict[str, Any]) -> tuple[Path, str]:
    """The import's folder and the name its backup of *row*'s key was kept under.

    Only a backup this import wrote: named in its receipt and, while its report is there, in the
    report's backup manifest too.
    """
    kept_as = str((entry.get("backups") or {}).get(row.get("id")) or "")
    if not kept_as or not entry.get("target"):
        raise ClientPlatformError("invalid_migration_selection")
    target = Path(str(entry["target"])).resolve()
    report = (target / str(entry["receipt"].get("report") or "")).resolve()
    if report == target or not report.is_relative_to(target):
        raise ClientPlatformError("migration_path_escaped")
    manifest_path = report / "backup_manifest.json"
    if manifest_path.exists():  # a deleted report doesn't take the key with it
        try:
            entries = json.loads(manifest_path.read_text(encoding="utf-8")).get("entries") or []
        except (OSError, ValueError, AttributeError):
            raise ClientPlatformError("invalid_migration_selection") from None
        if not any(isinstance(backup, dict) and backup.get("kept_as") == kept_as and backup.get("key") == row["name"]
                   for backup in entries):
            raise ClientPlatformError("invalid_migration_selection")
    return target, kept_as


def _still_restorable(entry: dict[str, Any], row: dict[str, Any]) -> bool:
    try:
        target, kept_as = _kept_backup(entry, row)
    except ClientPlatformError:
        return False
    return replaced_key_is_kept(target, str(row["name"]), kept_as)


def _as_it_is_now(entry: dict[str, Any]) -> dict[str, Any]:
    """An import's receipt with only what can still be done after it: a key whose backup is gone can't be
    put back, and memories already reviewed, let go or expired don't wait any more."""
    receipt = dict(entry["receipt"])
    receipt["replaced_keys"] = [{**row, "available": _still_restorable(entry, row)}
                                for row in receipt.get("replaced_keys") or []]
    if receipt.get("memory_review"):
        from row_bot.application import memory_import

        if not memory_import.is_waiting(str(receipt["memory_review"].get("batch_id") or "")):
            receipt["memory_review"] = None
    return receipt


def restore_migration_key(*, command_id: str, item_id: str) -> dict[str, Any]:
    """Put back a key of the person's that this import replaced, from the backup the import kept.

    It works for as long as the backup is there, from any of the person's windows and after a restart.
    The client names the row, never a key; no value leaves the secret store.
    """
    _journal_path(command_id)  # a command id, or refused
    with _LOCK:
        if _ACTIVE:
            raise ClientPlatformError("migration_apply_busy")
        _ACTIVE.add(command_id)
        entry = _RECEIPTS.get(command_id)
    try:
        if entry is None:
            entry = _read_journal(command_id)
            if not entry:
                raise ClientPlatformError("migration_receipt_missing")
        receipt = entry["receipt"]
        row = next((row for row in receipt.get("replaced_keys") or [] if row.get("id") == item_id), None)
        if row is None:
            raise ClientPlatformError("invalid_migration_selection")
        target, kept_as = _kept_backup(entry, row)
        _put_back(target, str(row["name"]), kept_as)
        row["restored"] = True
        with _LOCK:
            if command_id in _RECEIPTS:
                _RECEIPTS[command_id]["receipt"] = receipt
        _finish_journal(command_id, str(entry.get("plan_id") or ""), str(entry.get("review_digest") or ""), receipt,
                        {name: entry[name] for name in ("target", "backups") if name in entry})
        return _as_it_is_now(entry)
    finally:
        with _LOCK:
            _ACTIVE.discard(command_id)


def read_migration_receipt(*, command_id: str) -> dict[str, Any]:
    """An import's receipt, as it is now, for any of the person's windows."""
    with _LOCK:
        entry = _RECEIPTS.get(command_id)
        if entry is None and command_id in _ACTIVE:
            raise ClientPlatformError("migration_apply_busy")
    entry = entry or _read_journal(command_id)
    if entry:
        return _as_it_is_now(entry)
    raise ClientPlatformError("migration_receipt_missing")
