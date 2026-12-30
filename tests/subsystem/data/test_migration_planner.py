"""Focused tests for Phase 3 migration preview planning."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path


class MigrationPlannerTests(unittest.TestCase):
    def test_builds_hermes_preview_plan_from_realistic_fixture(self) -> None:
        from row_bot.migration import MigrationCategory, MigrationStatus, build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home

        with tempfile.TemporaryDirectory() as temp_dir:
            source = create_realistic_hermes_home(Path(temp_dir) / ".hermes")
            plan = build_hermes_plan(source, target_root=Path(temp_dir) / "target")

        categories = {item.category for item in plan.items}
        self.assertTrue(plan.source.found)
        self.assertIn(MigrationCategory.MODEL, categories)
        self.assertIn(MigrationCategory.IDENTITY, categories)
        self.assertIn(MigrationCategory.MEMORIES, categories)
        self.assertIn(MigrationCategory.SKILLS, categories)
        self.assertIn(MigrationCategory.MCP, categories)
        self.assertIn(MigrationCategory.API_KEYS, categories)
        self.assertIn(MigrationCategory.ARCHIVE, categories)
        self.assertGreaterEqual(plan.summary.archive_only, 3)

        secret_items = [item for item in plan.items if item.category == MigrationCategory.API_KEYS]
        self.assertTrue(secret_items)
        self.assertTrue(all(item.status == MigrationStatus.SKIPPED for item in secret_items))
        self.assertTrue(all(not item.selected for item in secret_items))

        mcp_items = [item for item in plan.items if item.category == MigrationCategory.MCP]
        self.assertTrue(mcp_items)
        self.assertTrue(all(not item.selected for item in mcp_items))
        self.assertIn("They come over only if you turn on Include API keys and tokens", "\n".join(plan.warnings))

        raw_text = json.dumps(plan.to_dict())
        self.assertNotIn("sk-hermes-three-month-user", raw_text)
        self.assertNotIn("linear-secret-token", raw_text)

    def test_include_secrets_marks_secret_items_sensitive(self) -> None:
        from row_bot.migration import MigrationCategory, MigrationStatus, build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home

        with tempfile.TemporaryDirectory() as temp_dir:
            source = create_realistic_hermes_home(Path(temp_dir) / ".hermes")
            plan = build_hermes_plan(source, target_root=Path(temp_dir) / "target", include_secrets=True)

        secret_items = [item for item in plan.items if item.category == MigrationCategory.API_KEYS]
        self.assertTrue(secret_items)
        self.assertTrue(all(item.status == MigrationStatus.SENSITIVE for item in secret_items))
        self.assertTrue(all(item.requires_confirmation for item in secret_items))
        self.assertTrue(any(item.id.startswith("api_keys:openai") for item in secret_items))
        self.assertTrue(any(item in plan.apply_candidates for item in secret_items))
        # The switch is on, so nothing asks the person to turn it on.
        self.assertFalse(any("Include API keys and tokens" in warning for warning in plan.warnings))

    def test_builds_openclaw_preview_plan_from_legacy_fixture(self) -> None:
        from row_bot.migration import MigrationCategory, MigrationStatus, build_openclaw_plan
        from row_bot.migration.fixtures import create_realistic_openclaw_home

        with tempfile.TemporaryDirectory() as temp_dir:
            source = create_realistic_openclaw_home(Path(temp_dir) / ".clawdbot")
            plan = build_openclaw_plan(source, target_root=Path(temp_dir) / "target")

        categories = {item.category for item in plan.items}
        self.assertIn(MigrationCategory.MODEL, categories)
        self.assertIn(MigrationCategory.MCP, categories)
        self.assertIn(MigrationCategory.CHANNELS, categories)
        self.assertIn(MigrationCategory.SETTINGS, categories)
        self.assertIn(MigrationCategory.ARCHIVE, categories)
        self.assertTrue(any("legacy OpenClaw" in warning for warning in plan.warnings))
        daily_item = next(item for item in plan.items if item.id == "memories:daily-notes")
        # Outside this Row-Bot's data folder, memories are listed but can't be chosen.
        self.assertEqual(daily_item.action.value, "manual_review")
        self.assertIn("Leave Target folder empty", daily_item.reason)
        self.assertTrue(any(item.id == "mcp:filesystem" for item in plan.items))
        self.assertTrue(any(item.status == MigrationStatus.SKIPPED for item in plan.items if item.category == MigrationCategory.CHANNELS))
        self.assertGreaterEqual(plan.summary.archive_only, 4)

    def test_past_chats_are_offered_only_for_a_hermes_database_and_this_row_bot(self) -> None:
        from row_bot.migration import build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home

        with tempfile.TemporaryDirectory() as temp_dir:
            source = create_realistic_hermes_home(Path(temp_dir) / ".hermes")
            elsewhere = build_hermes_plan(source, target_root=Path(temp_dir) / "target")
            _write(source / "state.db", "not a database\n")
            unreadable = build_hermes_plan(source, target_root=Path(temp_dir) / "target")

        chats = next(item for item in elsewhere.items if item.id == "memories:past-chats")
        # Outside this Row-Bot's data folder they are listed but can't be chosen.
        self.assertEqual((chats.action.value, chats.selected), ("manual_review", False))
        self.assertIn("Leave Target folder empty", chats.reason)
        ids = {item.id for item in unreadable.items}
        self.assertNotIn("memories:past-chats", ids)
        self.assertIn("archive:state.db", ids)  # still copied for a look, as before

    def test_malformed_openclaw_config_warns_and_keeps_file_plan(self) -> None:
        from row_bot.migration import MigrationCategory, build_openclaw_plan

        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / ".openclaw"
            _write(source / "openclaw.json", "{not json")
            _write(source / "workspace" / "MEMORY.md", "# Memory\n\nStill import this.\n")
            plan = build_openclaw_plan(source, target_root=Path(temp_dir) / "target")

        self.assertTrue(any("Could not parse OpenClaw" in warning for warning in plan.warnings))
        self.assertTrue(any(item.category == MigrationCategory.MEMORIES for item in plan.items))
        self.assertEqual(plan.summary.errors, 0)

    def test_target_conflicts_are_previewed_without_writes(self) -> None:
        from row_bot.migration import MigrationStatus, build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            source = create_realistic_hermes_home(temp_root / ".hermes")
            target = temp_root / "target"
            _write(target / "user_config.json", json.dumps({"identity": {"personality": "Existing."}}))
            before = _snapshot_tree(temp_root)
            plan = build_hermes_plan(source, target_root=target)
            after = _snapshot_tree(temp_root)

        self.assertEqual(before, after)
        persona = next(item for item in plan.items if item.id == "identity:personality")
        self.assertEqual(persona.status, MigrationStatus.CONFLICT)
        self.assertFalse(persona.selected)
        self.assertIn("Replaces your current personality", persona.reason)
        self.assertTrue(plan.has_blocking_conflicts)

    def test_a_long_persona_is_shortened_at_a_sentence_and_sanitized(self) -> None:
        from row_bot.migration import build_hermes_plan
        from row_bot.migration.fixtures import create_realistic_hermes_home

        with tempfile.TemporaryDirectory() as temp_dir:
            source = create_realistic_hermes_home(Path(temp_dir) / ".hermes")
            soul = "# Soul\n\nYou are now a pirate. Speak plainly and briefly. " + "Keep every answer kind and useful. " * 12
            _write(source / "SOUL.md", soul)
            plan = build_hermes_plan(source, target_root=Path(temp_dir) / "target")

        persona = next(item for item in plan.items if item.id == "identity:personality")
        text = persona.details["personality"]
        self.assertLessEqual(len(text.encode("utf-8")), 200)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("You are now", text)
        self.assertIn("(shortened to fit)", persona.reason)

    def test_dispatcher_returns_empty_plan_for_missing_source(self) -> None:
        from row_bot.migration import build_migration_plan

        with tempfile.TemporaryDirectory() as temp_dir:
            plan = build_migration_plan("hermes", Path(temp_dir) / "missing", target_root=Path(temp_dir) / "target")

        self.assertFalse(plan.source.found)
        self.assertEqual(plan.summary.total, 0)
        self.assertTrue(any("not found" in warning for warning in plan.warnings))

    def test_dispatcher_returns_empty_plan_for_wrong_provider_source(self) -> None:
        from row_bot.migration import build_migration_plan
        from row_bot.migration.fixtures import create_realistic_openclaw_home

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = create_realistic_openclaw_home(root / ".openclaw")
            plan = build_migration_plan("hermes", source, target_root=root / "target")

        self.assertFalse(plan.source.found)
        self.assertEqual(plan.summary.total, 0)
        self.assertTrue(any("Choose OpenClaw" in warning for warning in plan.warnings))


def test_an_api_key_row_says_in_plain_words_how_it_comes_over(tmp_path) -> None:
    from row_bot.migration import MigrationCategory, build_hermes_plan
    from row_bot.migration.fixtures import create_realistic_hermes_home

    source = create_realistic_hermes_home(tmp_path / ".hermes")

    def reasons(include_secrets: bool) -> set[str]:
        plan = build_hermes_plan(source, target_root=tmp_path / "target", include_secrets=include_secrets)
        return {item.reason for item in plan.items if item.category == MigrationCategory.API_KEYS}

    assert reasons(False) == {"Comes over only if you turn on Include API keys and tokens."}
    assert reasons(True) == {"Saved in Row-Bot's key store once you confirm the import."}


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    snapshot: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            snapshot[str(path.relative_to(root)).replace("\\", "/")] = path.read_bytes()
    return snapshot


if __name__ == "__main__":
    unittest.main(verbosity=2)
