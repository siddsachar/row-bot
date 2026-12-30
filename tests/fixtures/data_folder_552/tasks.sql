-- tasks.db as Row-Bot 5.5.2 made it: its own set-up code (tag v5.5.2) on an empty data folder, with one synthetic
-- task, chat and memory (tests/subsystem/data/test_import_opens_nothing.py). Left out: the client instance row and
-- the memory search index (entities_fts), which Row-Bot rebuilds.
BEGIN TRANSACTION;
CREATE TABLE approval_channel_refs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            approval_id     TEXT NOT NULL,
            channel         TEXT NOT NULL,
            message_ref     TEXT NOT NULL,
            FOREIGN KEY (approval_id) REFERENCES approval_requests(id) ON DELETE CASCADE
        );
CREATE TABLE approval_requests (
            id              TEXT PRIMARY KEY,
            run_id          TEXT NOT NULL,
            task_id         TEXT NOT NULL,
            step_id         TEXT NOT NULL,
            resume_token    TEXT UNIQUE NOT NULL,
            message         TEXT,
            channel         TEXT,
            status          TEXT DEFAULT 'pending',
            requested_at    TEXT DEFAULT (datetime('now')),
            responded_at    TEXT,
            timeout_at      TEXT,
            response_note   TEXT,
            agent_run_id    TEXT DEFAULT '',
            resume_kind     TEXT DEFAULT '',
            source_label    TEXT DEFAULT '',
            source_thread_id TEXT DEFAULT '',
            parent_thread_id TEXT DEFAULT '',
            approval_payload_json TEXT DEFAULT '{}'
        );
CREATE TABLE channel_conversations (
            channel          TEXT NOT NULL,
            conversation_key TEXT NOT NULL,
            thread_id        TEXT NOT NULL,
            updated_at       TEXT NOT NULL,
            PRIMARY KEY (channel, conversation_key)
        );
CREATE TABLE channel_thread_notifications (
            key              TEXT PRIMARY KEY,
            thread_id        TEXT NOT NULL,
            channel          TEXT NOT NULL,
            target           TEXT NOT NULL,
            kind             TEXT NOT NULL,
            text             TEXT NOT NULL,
            payload_json     TEXT DEFAULT '{}',
            status           TEXT NOT NULL DEFAULT 'pending',
            attempts         INTEGER DEFAULT 0,
            last_error       TEXT DEFAULT '',
            created_at       TEXT NOT NULL,
            updated_at       TEXT NOT NULL,
            delivered_at     TEXT DEFAULT ''
        );
CREATE TABLE channel_thread_refs (
            thread_id        TEXT PRIMARY KEY,
            channel          TEXT NOT NULL,
            target           TEXT NOT NULL,
            external_conversation_id TEXT DEFAULT '',
            updated_at       TEXT NOT NULL,
            shared           INTEGER NOT NULL DEFAULT 0
        );
CREATE TABLE client_commands (
                    owner_id TEXT NOT NULL, key TEXT NOT NULL, command_id TEXT NOT NULL,
                    target TEXT NOT NULL, type TEXT NOT NULL, verifier TEXT NOT NULL,
                    status TEXT NOT NULL, result_json TEXT NOT NULL DEFAULT '{}', owner_pid INTEGER NOT NULL DEFAULT 0, owner_birth REAL NOT NULL DEFAULT 0, cut_short TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(owner_id,key), UNIQUE(owner_id,command_id));
CREATE TABLE client_instance (
                    id INTEGER PRIMARY KEY CHECK(id=1), instance_id TEXT NOT NULL, secret TEXT NOT NULL);
CREATE TABLE conversation_deletion_receipts (
                    conversation_id TEXT PRIMARY KEY, outcome TEXT NOT NULL);
CREATE TABLE conversation_lifecycle (
                    conversation_id TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT 'active',
                    next_sequence INTEGER NOT NULL DEFAULT 0);
CREATE TABLE generation_passes (
                    pass_id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL,
                    submission_id TEXT NOT NULL UNIQUE, generation_id TEXT NOT NULL,
                    admission_sequence INTEGER NOT NULL, state TEXT NOT NULL,
                    checkpoint_revision TEXT NOT NULL DEFAULT '', execution_id TEXT NOT NULL DEFAULT '',
                    lease_epoch TEXT NOT NULL DEFAULT '', terminal_status TEXT NOT NULL DEFAULT '', command_id TEXT NOT NULL DEFAULT '', owner_pid INTEGER NOT NULL DEFAULT 0, owner_birth REAL NOT NULL DEFAULT 0, queue_state TEXT NOT NULL DEFAULT '', queue_revision INTEGER NOT NULL DEFAULT 0, queue_source_generation_id TEXT NOT NULL DEFAULT '', queue_epoch TEXT NOT NULL DEFAULT '', queue_checkpoint_revision TEXT NOT NULL DEFAULT '', failure_reason TEXT NOT NULL DEFAULT '',
                    UNIQUE(conversation_id,admission_sequence));
CREATE TABLE generation_segments (
                    segment_id TEXT PRIMARY KEY, pass_id TEXT NOT NULL, invocation_id TEXT NOT NULL UNIQUE,
                    state TEXT NOT NULL, native_message_id TEXT NOT NULL DEFAULT '',
                    checkpoint_revision TEXT NOT NULL DEFAULT '', live_revision TEXT NOT NULL DEFAULT '',
                    canonical_version TEXT NOT NULL DEFAULT '1');
CREATE TABLE scheduler_state (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
CREATE TABLE task_runs (
            id              TEXT PRIMARY KEY,
            task_id         TEXT NOT NULL,
            thread_id       TEXT NOT NULL,
            started_at      TEXT NOT NULL,
            finished_at     TEXT,
            status          TEXT DEFAULT 'running',
            status_message  TEXT DEFAULT '',
            steps_total     INTEGER DEFAULT 0,
            steps_done      INTEGER DEFAULT 0,
            pipeline_state_id TEXT,
            task_name       TEXT DEFAULT '',
            task_icon       TEXT DEFAULT '',
            workspace_id    TEXT DEFAULT '',
            workspace_name  TEXT DEFAULT '',
            late_for        TEXT DEFAULT '',
            notice          TEXT DEFAULT '',
            fix             TEXT DEFAULT '',
            first_message_id TEXT DEFAULT '',
            actions_json    TEXT DEFAULT '[]',
            settled_at      TEXT DEFAULT '',
            FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
        );
CREATE TABLE tasks (
            id                  TEXT PRIMARY KEY,
            name                TEXT NOT NULL,
            description         TEXT DEFAULT '',
            icon                TEXT DEFAULT '⚡',
            prompts             TEXT NOT NULL,
            schedule            TEXT,
            at                  TEXT,
            notify_only         INTEGER DEFAULT 0,
            notify_label        TEXT DEFAULT '',
            enabled             INTEGER DEFAULT 1,
            last_run            TEXT,
            created_at          TEXT NOT NULL,
            sort_order          INTEGER DEFAULT 0,
            delivery_channel    TEXT,
            delivery_target     TEXT,
            model_override      TEXT,
            persistent_thread_id TEXT,
            delete_after_run    INTEGER DEFAULT 0,
            allowed_commands    TEXT DEFAULT '[]',
            allowed_recipients  TEXT DEFAULT '[]',
            skills_override     TEXT,
            steps               TEXT DEFAULT '[]',
            safety_mode         TEXT,
            concurrency_group   TEXT,
            trigger             TEXT,
            tools_override      TEXT,
            channels            TEXT,
            advanced_mode       INTEGER DEFAULT 0,
            agent_profile_id    TEXT DEFAULT '',
            profile_migration_status TEXT DEFAULT '',
            profile_migration_note TEXT DEFAULT '',
            profile_migration_snapshot_json TEXT DEFAULT '{}',
            workspace_id        TEXT DEFAULT '',
            workspace_name      TEXT DEFAULT '',
            timezone            TEXT DEFAULT '',
            missed_runs         TEXT DEFAULT 'skip',
            always_ask          TEXT DEFAULT '[]',
            send_results        TEXT DEFAULT 'every_run',
            disabled_reason     TEXT DEFAULT '',
            re_enabled_at       TEXT DEFAULT ''
        );
INSERT INTO "tasks" VALUES('26a0259fad1e','Morning brief','','⚡','["Summarise the news"]',NULL,NULL,0,'',1,NULL,'2026-12-24T03:03:24.938785',0,NULL,NULL,NULL,NULL,0,'[]','[]',NULL,'[]','auto',NULL,NULL,NULL,NULL,0,'builtin:row_bot_default','not_needed','Profile-first workflow.','{}','','','','skip','[]','every_run','','');
CREATE TABLE workflow_notes (
            task_id    TEXT PRIMARY KEY,
            text       TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
CREATE INDEX idx_task_runs_latest_by_task ON task_runs(task_id, started_at DESC, id DESC);
DELETE FROM "sqlite_sequence";
COMMIT;
