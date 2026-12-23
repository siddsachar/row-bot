"""Focused tests for Phase 4 migration apply, backup, and reports."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pytest


pytestmark = pytest.mark.platform


class _FakeKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.values[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        self.values.pop((service, account), None)


def _install_fake_keyring():
    import row_bot.secret_store as secret_store
    backend = _FakeKeyring()
    secret_store._set_backend_for_tests(backend)
    return secret_store


class MigrationApplyTests(unittest.TestCase):
    def test_applies_selected_hermes_items_and_archives_report_only_state(self) -> None:
        from row_bot.migration import MigrationStatus, apply_migration_plan, build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = create_realistic_hermes_home(root / ".hermes")
            target = root / "target"
            plan = _tick_archive(build_hermes_plan(source, target_root=target))
            result = apply_migration_plan(plan)

            self.assertEqual(result.summary.errors, 0)
            config = json.loads((target / "user_config.json").read_text(encoding="utf-8"))
            self.assertIn("Calm, direct", config["identity"]["personality"])
            self.assertTrue((target / "skills" / "ship-it" / "SKILL.md").is_file())
            self.assertTrue((target / "skills" / "instructions-from-hermes" / "SKILL.md").is_file())
            self.assertEqual(json.loads((target / "model_settings.json").read_text(encoding="utf-8"))["model"],
                             "model:openai:gpt-5.4")
            # Nothing lands in side files that Row-Bot never reads.
            for dead in ("identity", "memory", "config"):
                self.assertFalse((target / dead).exists(), dead)
            self.assertFalse((target / "api_keys.json").exists())
            self.assertTrue((result.report_dir / "archive" / "logs" / "hermes.log").is_file())
            self.assertTrue((result.report_dir / "plan.json").is_file())
            self.assertTrue((result.report_dir / "result.json").is_file())
            self.assertTrue(any(item.status == MigrationStatus.MIGRATED for item in result.items))

            report_text = (result.report_dir / "result.json").read_text(encoding="utf-8")
            archive_auth_text = (result.report_dir / "archive" / "auth.json").read_text(encoding="utf-8")
            archive_token_text = (result.report_dir / "archive" / "mcp-tokens" / "linear.json").read_text(encoding="utf-8")
            self.assertNotIn("sk-hermes-three-month-user", report_text)
            self.assertNotIn("linear-secret-token", report_text)
            self.assertNotIn("sk-legacy-auth", archive_auth_text)
            self.assertNotIn("linear-secret-token", archive_token_text)
            self.assertIn("[redacted]", archive_auth_text)
            self.assertIn("[redacted]", archive_token_text)

    def test_existing_targets_are_backed_up_before_overwrite(self) -> None:
        from row_bot.migration import apply_migration_plan, build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = create_realistic_hermes_home(root / ".hermes")
            target = root / "target"
            plan = build_hermes_plan(source, target_root=target)
            existing = {"identity": {"name": "Rowan", "personality": "Existing persona."}, "theme": "dark"}
            _write(target / "user_config.json", json.dumps(existing))
            result = apply_migration_plan(plan)

            self.assertTrue(result.backup_dir)
            backup = result.backup_dir / "user_config.json"
            self.assertTrue(backup.is_file())
            self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), existing)
            saved = json.loads((target / "user_config.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["theme"], "dark")
            self.assertEqual(saved["identity"]["name"], "Rowan")
            self.assertNotEqual(saved["identity"]["personality"], "Existing persona.")
            self.assertTrue(result.backup_manifest)

    def test_secret_apply_requires_explicit_secret_plan(self) -> None:
        from row_bot.migration import apply_migration_plan, build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home
        from row_bot.api_keys import get_key_for_data_dir

        secret_store = _install_fake_keyring()

        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                source = create_realistic_hermes_home(root / ".hermes")
                target = root / "target"
                plan = build_hermes_plan(source, target_root=target, include_secrets=True)
                result = apply_migration_plan(plan)

                api_metadata = json.loads((target / "api_keys.json").read_text(encoding="utf-8"))
                self.assertEqual(get_key_for_data_dir(target, "OPENAI_API_KEY"), "sk-hermes-three-month-user")
                self.assertEqual(api_metadata["version"], 2)
                self.assertNotIn("sk-hermes-three-month-user", json.dumps(api_metadata))
                api_key_backups = [entry for entry in result.backup_manifest if entry["source"].endswith("api_keys.json")]
                self.assertEqual(api_key_backups, [])
                result_text = json.dumps(result.to_dict())
                self.assertNotIn("sk-hermes-three-month-user", result_text)
        finally:
            secret_store._set_backend_for_tests(None)

    def test_openclaw_memory_files_and_daily_notes_go_to_review_together(self) -> None:
        import os
        from unittest import mock

        from row_bot.migration import MigrationApplyOptions, MigrationStatus, apply_migration_plan, build_openclaw_plan
        from row_bot.migration.fixtures import create_realistic_openclaw_home

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = create_realistic_openclaw_home(root / ".openclaw")
            target = root / "profile"
            target.mkdir()
            staged: list[list[str]] = []
            # The target is this Row-Bot's own data folder, where memories go to be reviewed.
            with mock.patch.dict(os.environ, {"ROW_BOT_DATA_DIR": str(target)}):
                plan = build_openclaw_plan(source, target_root=target)
                memories = [item.id for item in plan.items if item.category.value == "memories"]
                result = apply_migration_plan(plan, MigrationApplyOptions(stage_memories=lambda files: (
                    staged.append(sorted(path.name for path in files)) or {"batch_id": "a" * 32, "found": 7})))

            self.assertEqual(memories, ["memories:memory.md", "memories:user.md", "memories:daily-notes"])
            self.assertEqual(staged, [["2026-02-27.md", "2026-03-19.md", "2026-04-11.md", "MEMORY.md", "USER.md"]])
            self.assertEqual(result.memory_review, {"batch_id": "a" * 32, "found": 7, "conversations": 0})
            self.assertTrue(all(item.status == MigrationStatus.MIGRATED for item in result.items
                                if item.category.value == "memories"))
            self.assertFalse((target / "memory").exists())

    def test_memories_are_not_applied_without_the_review_queue(self) -> None:
        from row_bot.migration import MigrationStatus, apply_migration_plan, build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = create_realistic_hermes_home(root / ".hermes")
            plan = build_hermes_plan(source, target_root=root / "target")
            memories = [item for item in plan.items if item.category.value == "memories"]
            # Somewhere else than this Row-Bot's data folder they are listed, never chosen.
            self.assertTrue(memories)
            self.assertTrue(all(item.action.value == "manual_review" and not item.selected for item in memories))
            chosen = plan.__class__(source=plan.source, items=tuple(item.with_selection(True) for item in memories),
                                    metadata=dict(plan.metadata))
            result = apply_migration_plan(chosen)

        self.assertTrue(all(item.status == MigrationStatus.SKIPPED for item in result.items))
        self.assertIsNone(result.memory_review)

    def test_multiple_secret_writes_backup_original_api_key_file_once(self) -> None:
        from row_bot.migration import apply_migration_plan, build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home
        from row_bot.api_keys import get_key_for_data_dir

        secret_store = _install_fake_keyring()

        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                source = create_realistic_hermes_home(root / ".hermes")
                target = root / "target"
                original_api_keys = {"OPENAI_API_KEY": "sk-existing-row-bot-fake"}
                _write(target / "api_keys.json", json.dumps(original_api_keys, indent=2) + "\n")
                plan = build_hermes_plan(source, target_root=target, include_secrets=True)
                result = apply_migration_plan(plan)

                api_metadata = json.loads((target / "api_keys.json").read_text(encoding="utf-8"))
                backup = json.loads((result.backup_dir / "api_keys.json").read_text(encoding="utf-8"))
                api_key_backups = [entry for entry in result.backup_manifest if entry["source"].endswith("api_keys.json")]

            self.assertEqual(backup, original_api_keys)
            self.assertEqual(len(api_key_backups), 1)
            self.assertEqual(api_metadata["version"], 2)
            self.assertNotIn("sk-hermes-three-month-user", json.dumps(api_metadata))
            self.assertEqual(get_key_for_data_dir(target, "ANTHROPIC_API_KEY"), "sk-ant-hermes-example")
            self.assertEqual(get_key_for_data_dir(target, "TELEGRAM_BOT_TOKEN"), "123456:hermes-demo-token")
            # The key the person already had is theirs: kept, now in secure storage like the others.
            self.assertEqual(get_key_for_data_dir(target, "OPENAI_API_KEY"), "sk-existing-row-bot-fake")
        finally:
            secret_store._set_backend_for_tests(None)

    def test_apply_requires_backup_unless_explicitly_overridden(self) -> None:
        from row_bot.migration import MigrationApplyOptions, apply_migration_plan, build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = create_realistic_hermes_home(root / ".hermes")
            plan = build_hermes_plan(source, target_root=root / "target")
            with self.assertRaises(ValueError):
                apply_migration_plan(plan, MigrationApplyOptions(require_backup=False))
            result = apply_migration_plan(plan, MigrationApplyOptions(require_backup=False, allow_without_backup=True))

        self.assertIsNone(result.backup_dir)
        self.assertTrue(result.report_dir)

    def test_item_errors_do_not_stop_report_generation(self) -> None:
        from row_bot.migration import (
            MigrationAction,
            MigrationCategory,
            MigrationItem,
            MigrationPlan,
            MigrationSource,
            MigrationStatus,
            apply_migration_plan,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = MigrationSource.from_path("hermes", root / ".hermes", found=True, confidence="high")
            good_source = root / "source.md"
            _write(good_source, "# Good\n")
            plan = MigrationPlan(
                source=source,
                items=(
                    MigrationItem(
                        id="identity:missing",
                        category=MigrationCategory.IDENTITY,
                        action=MigrationAction.COPY,
                        source=root / "missing.md",
                        target=root / "target" / "missing.md",
                    ),
                    MigrationItem(
                        id="identity:good",
                        category=MigrationCategory.IDENTITY,
                        action=MigrationAction.COPY,
                        source=good_source,
                        target=root / "target" / "good.md",
                    ),
                ),
                metadata={"target_root": str(root / "target")},
            )
            result = apply_migration_plan(plan)

            self.assertTrue((root / "target" / "good.md").is_file())
            self.assertTrue((result.report_dir / "result.json").is_file())
            self.assertTrue(any(item.status == MigrationStatus.ERROR for item in result.items))
            self.assertEqual(result.summary.errors, 1)


@pytest.fixture
def keychain():
    """Keys live in this process's memory, never the computer's keychain."""
    from row_bot import secret_store

    backend = secret_store.MemoryBackend()
    secret_store._set_backend_for_tests(backend)
    yield backend
    secret_store._set_backend_for_tests(None)


def _key_item(plan, name: str):
    from row_bot.migration import MigrationCategory

    return next(item for item in plan.items
                if item.category == MigrationCategory.API_KEYS and item.details["env_var"] == name)


def _report_text(report_dir: Path) -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in report_dir.rglob("*") if path.is_file())


def test_an_imported_key_keeps_the_persons_own_key_by_default(tmp_path, keychain) -> None:
    from row_bot.api_keys import get_key_for_data_dir, set_key_for_data_dir
    from row_bot.migration import MigrationStatus, apply_migration_plan, build_hermes_plan
    from row_bot.migration.fixtures import create_realistic_hermes_home

    source = create_realistic_hermes_home(tmp_path / ".hermes")
    target = tmp_path / "target"
    set_key_for_data_dir(target, "OPENAI_API_KEY", "sk-own-row-bot-key")

    plan = build_hermes_plan(source, target_root=target, include_secrets=True)
    own = _key_item(plan, "OPENAI_API_KEY")
    assert own.status == MigrationStatus.CONFLICT
    assert not own.selected
    assert "keeps yours" in own.reason and "kept as a backup" in own.reason
    result = apply_migration_plan(plan)

    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-own-row-bot-key"
    assert next(item for item in result.items if item.id == own.id).status == MigrationStatus.SKIPPED
    saved = json.loads((target / "api_keys.json").read_text(encoding="utf-8"))["keys"]
    assert not any("BEFORE_IMPORT" in name for name in saved)


def test_replacing_a_key_keeps_the_persons_own_as_a_backup_key(tmp_path, keychain) -> None:
    from row_bot.api_keys import get_key_for_data_dir, set_key_for_data_dir
    from row_bot.migration import (
        MigrationApplyOptions, MigrationPlan, MigrationStatus, apply_migration_plan, build_hermes_plan,
    )
    from row_bot.migration.fixtures import create_realistic_hermes_home

    source = create_realistic_hermes_home(tmp_path / ".hermes")
    target = tmp_path / "target"
    set_key_for_data_dir(target, "OPENAI_API_KEY", "sk-own-row-bot-key")
    plan = build_hermes_plan(source, target_root=target, include_secrets=True)
    chosen = _key_item(plan, "OPENAI_API_KEY").with_selection(True)
    result = apply_migration_plan(MigrationPlan(source=plan.source, items=(chosen,), metadata=dict(plan.metadata)),
                                  MigrationApplyOptions(overwrite=True))

    done = result.items[0]
    assert done.status == MigrationStatus.MIGRATED
    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-hermes-three-month-user"
    kept_as = done.details["kept_as"]
    assert kept_as.startswith("OPENAI_API_KEY_BEFORE_IMPORT_")
    assert get_key_for_data_dir(target, kept_as) == "sk-own-row-bot-key"
    # Restoring is saving the backup under the key's own name again.
    set_key_for_data_dir(target, "OPENAI_API_KEY", get_key_for_data_dir(target, kept_as))
    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-own-row-bot-key"
    # The backup is named in the report; neither key's value is written anywhere in it.
    report = _report_text(result.report_dir)
    assert kept_as in report
    assert "sk-own-row-bot-key" not in report and "sk-hermes-three-month-user" not in report
    assert "sk-own-row-bot-key" not in (target / "api_keys.json").read_text(encoding="utf-8")


def test_a_new_key_imports_as_before_beside_one_the_person_keeps(tmp_path, keychain) -> None:
    from row_bot.api_keys import get_key_for_data_dir, set_key_for_data_dir
    from row_bot.migration import MigrationStatus, apply_migration_plan, build_hermes_plan
    from row_bot.migration.fixtures import create_realistic_hermes_home

    source = create_realistic_hermes_home(tmp_path / ".hermes")
    target = tmp_path / "target"
    set_key_for_data_dir(target, "OPENAI_API_KEY", "sk-own-row-bot-key")
    plan = build_hermes_plan(source, target_root=target, include_secrets=True)
    new = _key_item(plan, "ANTHROPIC_API_KEY")
    assert new.status == MigrationStatus.SENSITIVE and new.selected
    assert _key_item(plan, "OPENAI_API_KEY").status == MigrationStatus.CONFLICT
    result = apply_migration_plan(plan)

    imported = next(item for item in result.items if item.id == new.id)
    assert imported.status == MigrationStatus.MIGRATED and "kept_as" not in imported.details
    assert get_key_for_data_dir(target, "ANTHROPIC_API_KEY") == "sk-ant-hermes-example"
    assert get_key_for_data_dir(target, "OPENAI_API_KEY") == "sk-own-row-bot-key"


def _tick_archive(plan, only: frozenset[str] | None = None):
    """The plan with its archive rows ticked (or just those named), as the person ticks them in the list."""
    from row_bot.migration import MigrationPlan

    return MigrationPlan(
        source=plan.source, warnings=plan.warnings, metadata=dict(plan.metadata),
        items=tuple(item.with_selection(True) if item.is_archive_only and (only is None or item.id in only) else item
                    for item in plan.items),
    )


def test_only_the_archive_rows_ticked_are_copied_into_the_report(tmp_path) -> None:
    from row_bot.migration import MigrationStatus, apply_migration_plan, build_hermes_plan
    from row_bot.migration.fixtures import create_realistic_hermes_home

    source = create_realistic_hermes_home(tmp_path / ".hermes")
    (source / "sessions" / "2026-05-01-keys.jsonl").write_text(
        '{"role":"user","content":"my token","api_key":"sk-session-secret-value"}\n', encoding="utf-8")
    plan = build_hermes_plan(source, target_root=tmp_path / "target")
    assert all(not item.selected for item in plan.items if item.is_archive_only)
    result = apply_migration_plan(_tick_archive(plan, frozenset({"archive:sessions", "archive:cron"})))

    archive = result.report_dir / "archive"
    assert (archive / "cron" / "jobs.json").is_file()
    assert "summarize MCP options" in (archive / "sessions" / "2026-03-18-research.jsonl").read_text(encoding="utf-8")
    keys = (archive / "sessions" / "2026-05-01-keys.jsonl").read_text(encoding="utf-8")
    assert "my token" in keys and "sk-session-secret-value" not in keys and "[redacted]" in keys
    # Rows left unticked are not copied.
    for unticked in ("logs", "mcp-tokens", "auth.json", "plugins"):
        assert not (archive / unticked).exists(), unticked
    statuses = {item.id: item.status for item in result.items}
    assert statuses["archive:sessions"] == MigrationStatus.MIGRATED
    assert statuses["archive:logs"] == MigrationStatus.SKIPPED


def test_an_archive_copy_is_bounded_and_names_what_it_left_out(tmp_path, monkeypatch) -> None:
    from row_bot.migration import MigrationStatus, apply_migration_plan, build_hermes_plan
    from row_bot.migration import apply as migration_apply
    from row_bot.migration.fixtures import create_realistic_hermes_home

    source = create_realistic_hermes_home(tmp_path / ".hermes")
    (source / "logs" / "huge.log").write_text("x" * 4096, encoding="utf-8")
    (source / "logs" / "more.log").write_text("INFO more\n", encoding="utf-8")
    monkeypatch.setattr(migration_apply, "ARCHIVE_MAX_FILE_BYTES", 1024)
    monkeypatch.setattr(migration_apply, "ARCHIVE_MAX_FILES", 1)
    plan = build_hermes_plan(source, target_root=tmp_path / "target")
    result = apply_migration_plan(_tick_archive(plan, frozenset({"archive:logs"})))

    logs = result.report_dir / "archive" / "logs"
    assert (logs / "hermes.log").is_file()
    assert not (logs / "huge.log").exists() and not (logs / "more.log").exists()
    left_out = (logs / "LEFT-OUT.txt").read_text(encoding="utf-8")
    assert "huge.log (too large" in left_out and "more.log (past the report's limit)" in left_out
    item = next(item for item in result.items if item.id == "archive:logs")
    assert item.status == MigrationStatus.MIGRATED and "2 left out" in item.reason


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
