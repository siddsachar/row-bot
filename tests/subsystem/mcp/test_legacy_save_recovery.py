"""Interrupted standalone settings writes, using isolated files and admissions."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from uuid import uuid4

from row_bot.developer.edits import file_edit_metadata_digest
from row_bot.integrations import facts
from row_bot.mcp_client import config
from row_bot.runtime import admissions

try:
    import pytest
except ImportError:  # Also runnable with unittest alone.
    pass
else:
    pytestmark = pytest.mark.platform

OWNER = "mcp:legacy-settings"


class LegacySaveTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        database = folder / "tasks.db"

        def connect():
            conn = sqlite3.connect(database)
            conn.row_factory = sqlite3.Row
            return conn

        tasks = types.SimpleNamespace(_get_conn=connect, _DB_PATH=database)
        self.enterContext(patch.object(admissions, "_RUNNING", {}))
        self.enterContext(patch.dict(sys.modules, {"row_bot.tasks": tasks}))
        self.enterContext(patch.multiple(config, DATA_DIR=folder, CONFIG_PATH=folder / "mcp_servers.json",
                                         _config_cache=None))

    def checkpoint(self, owner, key, path):
        marker = {"owner_id": owner, "key": key, "command_id": key}
        path.write_text(json.dumps({"servers": {}, "_client_publication": marker}), encoding="utf-8")
        saved = config.read_saved_document(path)
        root = config.CONFIG_PATH.parent.stat()
        return {
            "command_id": key, "relative_path": config.CONFIG_PATH.name,
            "root_identity": f"{root.st_dev}:{root.st_ino}", "before_digest": "missing",
            "original_identity": "", "candidate_identity": saved.identity,
            "after_digest": saved.digest, "metadata_digest": file_edit_metadata_digest(path),
        }

    def interrupt(self, *, early=False, close=True):
        self.command = str(uuid4())
        command = {"type": "mcp.configuration.legacy_save", "command_id": self.command}
        admissions.claim_command(OWNER, self.command, command, "settings:mcp")
        path = config.CONFIG_PATH
        if early:
            path = path.parent / ".row-bot-edit-recovery" / self.command / "candidate"
            path.parent.mkdir(parents=True)
        proof = self.checkpoint(OWNER, self.command, path)
        admissions.command_progress(OWNER, self.command, {
            "command_id": self.command, "status": "admitting",
            "_mcp_configuration": {"publication": proof, "server_ids": []},
        })
        if close:
            with admissions.transaction() as conn:
                conn.execute("UPDATE client_commands SET owner_pid=0,owner_birth=0")
            admissions.close_leftovers()
            self.assertFalse(config.configuration_recovery_required())

    def check(self):
        return facts.reconcile_command(OWNER, self.command, "mcp", lambda: None)

    def blockers(self):
        row = {"kind": "mcp", "target": {"kind": "standalone"}, "owner_ref": "example"}
        return facts._reconcile(row, lambda: None, facts._unfinished())

    def replace(self):
        # A distinct completed control writes the current standalone file.
        owner, key = "example", str(uuid4())
        command = {"type": "mcp.configuration.control", "command_id": key}
        admissions.claim_command(owner, key, command, "settings:mcp")
        prior = self.checkpoint(owner, str(uuid4()), config.CONFIG_PATH.with_suffix(".previous"))
        proof = self.checkpoint(owner, key, config.CONFIG_PATH)
        proof.update(before_digest=prior["after_digest"], original_identity=prior["candidate_identity"])
        admissions.complete_command(owner, key, {
            "command_id": key, "status": "completed", "mcp_configuration": {"status": "saved"},
            "_mcp_configuration": {"target": None, "publication": proof},
        })

    def test_published(self):
        self.interrupt()
        before = config.CONFIG_PATH.read_bytes()
        self.assertTrue(self.check()["settled"])
        self.assertTrue(self.check()["settled"])
        self.assertEqual(config.CONFIG_PATH.read_bytes(), before)
        self.assertEqual(self.blockers(), [])

    def test_writer_not_closed(self):
        self.interrupt(close=False)
        self.assertFalse(self.check()["settled"])
        self.assertTrue(self.blockers())

    def test_checkpoint_without_publication(self):
        self.interrupt(early=True)
        self.assertFalse(self.check()["settled"])
        self.assertFalse(config.CONFIG_PATH.exists())
        self.assertTrue(self.blockers())

    def test_unproven_replacement(self):
        self.interrupt(early=True)
        self.checkpoint(OWNER, str(uuid4()), config.CONFIG_PATH)
        self.assertTrue(self.blockers())

    def test_replacement_does_not_complete_first_save(self):
        self.interrupt(early=True)
        receipt = admissions.read_command_receipt(OWNER, self.command)
        self.replace()
        self.assertFalse(self.check()["settled"])
        self.assertTrue(self.check()["superseded"])
        self.assertEqual(self.blockers(), [])
        self.assertEqual(admissions.read_command_receipt(OWNER, self.command), receipt)
        path = config.CONFIG_PATH
        path.rename(path.with_suffix(".old"))
        path.write_bytes(path.with_suffix(".old").read_bytes())
        self.assertTrue(self.blockers())

    def test_missing_candidate(self):
        self.interrupt(early=True)
        self.replace()
        candidate = config.CONFIG_PATH.parent / ".row-bot-edit-recovery" / self.command / "candidate"
        candidate.rename(candidate.with_suffix(".old"))
        self.assertTrue(self.blockers())

    def test_late_rejection_wins(self):
        self.interrupt()
        original = admissions.complete_closed_checkpoint

        def race(*args):
            admissions.reject_command(OWNER, self.command, "change_superseded")
            return original(*args)

        with patch.object(admissions, "complete_closed_checkpoint", race):
            self.assertFalse(self.check()["settled"])
        self.assertEqual(admissions.read_command_metadata(OWNER, self.command)["status"], "rejected")

    def test_replacement_predating_checkpoint(self):
        self.replace()
        self.interrupt(early=True)
        self.assertTrue(self.blockers())

    def test_damaged_checkpoint(self):
        self.interrupt()
        admissions.command_progress(OWNER, self.command, {"status": "completed"})
        self.assertFalse(self.check()["settled"])
        self.assertTrue(self.blockers())

    def test_another_owners_unresolved_command_is_not_hidden(self):
        self.interrupt(early=True)
        self.replace()
        command = {"type": "mcp.configuration.save", "command_id": self.command}
        admissions.claim_command("z-other", self.command, command, "settings:mcp")
        with admissions.transaction() as conn:
            conn.execute("UPDATE client_commands SET owner_pid=0,owner_birth=0 WHERE owner_id='z-other'")
        admissions.close_leftovers()
        self.assertTrue(self.check().get("superseded"))
        self.assertTrue(self.blockers())

    def test_legacy_receipt_cannot_narrow_its_own_scope(self):
        self.interrupt()
        receipt = admissions.read_command_receipt(OWNER, self.command)
        receipt["_mcp_configuration"]["server_ids"] = ["other"]
        admissions.command_progress(OWNER, self.command, receipt)
        row = {"kind": "mcp", "target": {"kind": "standalone"}, "owner_ref": "example"}
        pending = facts._unfinished()
        pending["known"].add("other")
        self.assertTrue(facts._reconcile(row, lambda: None, pending))

    def test_incomplete_or_ambiguous_replacement(self):
        self.interrupt(early=True)
        self.replace()
        with admissions.transaction() as conn:
            raw = conn.execute("SELECT result_json FROM client_commands WHERE owner_id='example'").fetchone()[0]
        missing = json.loads(raw)
        del missing["command_id"]
        damaged = json.loads(raw)
        damaged["_mcp_configuration"]["publication"]["before_digest"] = ""
        for invalid in (json.dumps(missing), '{"status":"partial",' + raw[1:], json.dumps(damaged)):
            with self.subTest(case=invalid[:20]):
                with admissions.transaction() as conn:
                    conn.execute("UPDATE client_commands SET result_json=? WHERE owner_id='example'", (invalid,))
                self.assertTrue(self.blockers())
