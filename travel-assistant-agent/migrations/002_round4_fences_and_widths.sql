-- Round 4 forward migration (PostgreSQL). Repeatable.
-- Runtime app.migrate performs the same idempotent expansions.

ALTER TABLE device_settings
    ADD COLUMN IF NOT EXISTS delete_epoch INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS worker_heartbeats (
    worker_id VARCHAR(160) NOT NULL,
    mode VARCHAR(24) NOT NULL,
    pid INTEGER NOT NULL,
    started_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    last_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (worker_id)
);
CREATE INDEX IF NOT EXISTS ix_worker_heartbeats_last_seen_at
    ON worker_heartbeats (last_seen_at);

ALTER TABLE trip_brief_versions
    ALTER COLUMN request_hash TYPE VARCHAR(80);
ALTER TABLE tasks
    ALTER COLUMN request_hash TYPE VARCHAR(80);
ALTER TABLE idempotency_keys
    ALTER COLUMN request_hash TYPE VARCHAR(80),
    ALTER COLUMN resource_id TYPE VARCHAR(200);
ALTER TABLE evidence_items
    ALTER COLUMN title TYPE VARCHAR(300);

ALTER TABLE rag_chunks
    DROP CONSTRAINT IF EXISTS rag_chunks_document_id_fkey;
ALTER TABLE rag_documents
    ALTER COLUMN document_id TYPE VARCHAR(160),
    ALTER COLUMN title TYPE VARCHAR(300);
ALTER TABLE rag_chunks
    ALTER COLUMN document_id TYPE VARCHAR(160);
ALTER TABLE rag_chunks
    ADD CONSTRAINT rag_chunks_document_id_fkey
    FOREIGN KEY (document_id) REFERENCES rag_documents (document_id) ON DELETE CASCADE;

INSERT INTO schema_migrations (version, applied_at)
VALUES ('002_round4_fences_and_widths', CURRENT_TIMESTAMP)
ON CONFLICT (version) DO NOTHING;
