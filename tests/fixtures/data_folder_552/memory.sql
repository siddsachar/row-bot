-- memory.db as Row-Bot 5.5.2 made it: its own set-up code (tag v5.5.2) on an empty data folder, with one synthetic
-- task, chat and memory (tests/subsystem/data/test_import_opens_nothing.py). Left out: the client instance row and
-- the memory search index (entities_fts), which Row-Bot rebuilds.
BEGIN TRANSACTION;
CREATE TABLE entities (
            id            TEXT PRIMARY KEY,
            entity_type   TEXT NOT NULL,
            subject       TEXT NOT NULL,
            description   TEXT NOT NULL DEFAULT '',
            aliases       TEXT NOT NULL DEFAULT '',
            tags          TEXT NOT NULL DEFAULT '',
            properties    TEXT NOT NULL DEFAULT '{}',
            source        TEXT NOT NULL DEFAULT 'live',
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL
        );
INSERT INTO "entities" VALUES('memory-552','fact','Tea','The person drinks green tea','','','{}','live','2026-12-24T03:03:25.043754','2026-12-24T03:03:25.043754');
CREATE TABLE knowledge_projection_state (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        revision INTEGER NOT NULL DEFAULT 0,
        generation TEXT,
        vector_revision INTEGER NOT NULL DEFAULT -1,
        vector_error TEXT,
        lexical_error TEXT
    );
INSERT INTO "knowledge_projection_state" VALUES(1,1,NULL,-1,'upsert_incomplete',NULL);
CREATE TABLE knowledge_projection_work (
        entity_id TEXT PRIMARY KEY,
        revision INTEGER NOT NULL,
        semantic_pending INTEGER NOT NULL DEFAULT 1,
        wiki_pending INTEGER NOT NULL DEFAULT 1,
        deleted_type TEXT,
        deleted_source TEXT
    );
INSERT INTO "knowledge_projection_work" VALUES('memory-552',1,1,1,NULL,NULL);
CREATE TABLE knowledge_recall_stamps (
            entity_id   TEXT PRIMARY KEY REFERENCES entities(id) ON DELETE CASCADE,
            recalled_at TEXT NOT NULL
        );
CREATE TABLE knowledge_vector_generations (
        generation TEXT PRIMARY KEY,
        previous_generation TEXT,
        manifest_hash TEXT,
        retiring INTEGER NOT NULL DEFAULT 0,
        validated_segments INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0,
        base_generation TEXT
    );
CREATE TABLE relations (
            id              TEXT PRIMARY KEY,
            source_id       TEXT NOT NULL,
            target_id       TEXT NOT NULL,
            relation_type   TEXT NOT NULL,
            confidence      REAL NOT NULL DEFAULT 1.0,
            properties      TEXT NOT NULL DEFAULT '{}',
            source          TEXT NOT NULL DEFAULT 'live',
            created_at      TEXT NOT NULL,
            updated_at      TEXT NOT NULL,
            FOREIGN KEY (source_id) REFERENCES entities(id) ON DELETE CASCADE,
            FOREIGN KEY (target_id) REFERENCES entities(id) ON DELETE CASCADE
        );
CREATE INDEX idx_entities_type ON entities(entity_type);
CREATE INDEX idx_entities_subject ON entities(subject);
CREATE INDEX idx_relations_source ON relations(source_id);
CREATE INDEX idx_relations_target ON relations(target_id);
CREATE INDEX idx_relations_type ON relations(relation_type);
CREATE UNIQUE INDEX idx_relations_unique
        ON relations(source_id, target_id, relation_type)
    ;
CREATE TRIGGER knowledge_entity_insert
            AFTER INSERT ON entities BEGIN
            UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
            INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending,deleted_type,deleted_source)
            VALUES(NEW.id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),1,1,NULL,NULL)
            ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,
                semantic_pending=1,wiki_pending=1,deleted_type=excluded.deleted_type,deleted_source=excluded.deleted_source;
            END;
CREATE TRIGGER knowledge_relation_insert
            AFTER INSERT ON relations BEGIN
            UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
            INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
                    VALUES(NEW.source_id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1)
                    ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
                    VALUES(NEW.target_id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1)
                    ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
 END;
CREATE TRIGGER knowledge_entity_update
            AFTER UPDATE ON entities BEGIN
            UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
            INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending,deleted_type,deleted_source)
            VALUES(NEW.id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),1,1,NULL,NULL)
            ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,
                semantic_pending=1,wiki_pending=1,deleted_type=excluded.deleted_type,deleted_source=excluded.deleted_source;
            END;
CREATE TRIGGER knowledge_relation_update
            AFTER UPDATE ON relations BEGIN
            UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
            INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
                    VALUES(OLD.source_id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1)
                    ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
                    VALUES(OLD.target_id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1)
                    ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
                    VALUES(NEW.source_id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1)
                    ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
                    VALUES(NEW.target_id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1)
                    ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
 END;
CREATE TRIGGER knowledge_entity_delete
            AFTER DELETE ON entities BEGIN
            UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
            INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending,deleted_type,deleted_source)
            VALUES(OLD.id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),1,1,OLD.entity_type,OLD.source)
            ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,
                semantic_pending=1,wiki_pending=1,deleted_type=excluded.deleted_type,deleted_source=excluded.deleted_source;
            END;
CREATE TRIGGER knowledge_relation_delete
            AFTER DELETE ON relations BEGIN
            UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
            INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
                    VALUES(OLD.source_id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1)
                    ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
                    VALUES(OLD.target_id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1)
                    ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
 END;
CREATE TRIGGER knowledge_entity_rename
        AFTER UPDATE OF subject ON entities WHEN OLD.subject IS NOT NEW.subject BEGIN
        UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
        INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
            SELECT CASE WHEN source_id=NEW.id THEN target_id ELSE source_id END,
                (SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1
            FROM relations WHERE source_id=NEW.id OR target_id=NEW.id
            ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
        END;
COMMIT;
