-- PostgreSQL 1.0 baseline DDL.
-- Repeatable: every table/index uses IF NOT EXISTS.
-- Runtime migrations are executed idempotently by `python -m app.migrate`.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version VARCHAR(64) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (version)
);

CREATE TABLE IF NOT EXISTS device_settings (
    device_id VARCHAR(64) NOT NULL,
    memory_enabled BOOLEAN NOT NULL,
    installation_id VARCHAR(64),
    device_credential_hash VARCHAR(64),
    consent_status VARCHAR(24) NOT NULL,
    consent_version INTEGER NOT NULL,
    policy_version VARCHAR(64) NOT NULL,
    consent_categories_json JSON NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    consent_updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    cleared_at TIMESTAMP WITHOUT TIME ZONE,
    delete_epoch INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id)
);
CREATE INDEX IF NOT EXISTS ix_device_settings_device_credential_hash
    ON device_settings (device_credential_hash);
CREATE INDEX IF NOT EXISTS ix_device_settings_installation_id
    ON device_settings (installation_id);

CREATE TABLE IF NOT EXISTS sessions (
    session_id VARCHAR(64) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    token_hash VARCHAR(64) NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    last_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    revoked_at TIMESTAMP WITHOUT TIME ZONE,
    cleared_at TIMESTAMP WITHOUT TIME ZONE,
    memory_enabled BOOLEAN NOT NULL,
    PRIMARY KEY (session_id),
    UNIQUE (token_hash)
);
CREATE INDEX IF NOT EXISTS ix_sessions_device_id ON sessions (device_id);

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

CREATE TABLE IF NOT EXISTS idempotency_keys (
    id SERIAL NOT NULL,
    session_id VARCHAR(64) NOT NULL,
    route VARCHAR(128) NOT NULL,
    key VARCHAR(128) NOT NULL,
    request_hash VARCHAR(80) NOT NULL,
    resource_type VARCHAR(32) NOT NULL,
    resource_id VARCHAR(200) NOT NULL,
    response_json JSON NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT uq_idempotency_scope UNIQUE (session_id, route, key)
);
CREATE INDEX IF NOT EXISTS ix_idempotency_keys_session_id
    ON idempotency_keys (session_id);

CREATE TABLE IF NOT EXISTS trips (
    trip_id VARCHAR(64) NOT NULL,
    session_id VARCHAR(64) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    title VARCHAR(240) NOT NULL,
    status VARCHAR(32) NOT NULL,
    current_plan_version INTEGER,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (trip_id),
    FOREIGN KEY(session_id) REFERENCES sessions (session_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_trips_device_id ON trips (device_id);
CREATE INDEX IF NOT EXISTS ix_trips_session_id ON trips (session_id);

CREATE TABLE IF NOT EXISTS trip_brief_versions (
    id SERIAL NOT NULL,
    trip_id VARCHAR(64) NOT NULL,
    version INTEGER NOT NULL,
    brief_json JSON NOT NULL,
    raw_input TEXT,
    request_hash VARCHAR(80) NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_brief_trip_version UNIQUE (trip_id, version),
    FOREIGN KEY(trip_id) REFERENCES trips (trip_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_trip_brief_versions_trip_id
    ON trip_brief_versions (trip_id);

CREATE TABLE IF NOT EXISTS tasks (
    task_id VARCHAR(64) NOT NULL,
    trip_id VARCHAR(64) NOT NULL,
    proposal_id VARCHAR(64),
    session_id VARCHAR(64) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    kind VARCHAR(24) NOT NULL,
    status VARCHAR(32) NOT NULL,
    active_key VARCHAR(64),
    idempotency_key VARCHAR(128),
    request_hash VARCHAR(80) NOT NULL,
    request_payload JSON NOT NULL,
    graph_state JSON NOT NULL,
    pending_interrupt JSON,
    answer_id VARCHAR(128),
    cancellation_requested BOOLEAN NOT NULL,
    lease_owner VARCHAR(128),
    lease_expires_at TIMESTAMP WITHOUT TIME ZONE,
    attempt INTEGER NOT NULL,
    max_attempts INTEGER NOT NULL,
    status_version INTEGER NOT NULL,
    available_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    current_node VARCHAR(64),
    progress FLOAT NOT NULL,
    result_json JSON,
    error_code VARCHAR(64),
    error_message TEXT,
    metrics_json JSON NOT NULL,
    trace_id VARCHAR(64) NOT NULL,
    retry_of_task_id VARCHAR(64),
    cancel_requested_at TIMESTAMP WITHOUT TIME ZONE,
    started_at TIMESTAMP WITHOUT TIME ZONE,
    attempt_started_at TIMESTAMP WITHOUT TIME ZONE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    completed_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (task_id),
    FOREIGN KEY(trip_id) REFERENCES trips (trip_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_tasks_claim
    ON tasks (status, available_at, lease_expires_at);
CREATE UNIQUE INDEX IF NOT EXISTS ix_tasks_active_key ON tasks (active_key);
CREATE INDEX IF NOT EXISTS ix_tasks_device_status ON tasks (device_id, status);
CREATE INDEX IF NOT EXISTS ix_tasks_proposal_id ON tasks (proposal_id);
CREATE INDEX IF NOT EXISTS ix_tasks_session_id ON tasks (session_id);
CREATE INDEX IF NOT EXISTS ix_tasks_trip_id ON tasks (trip_id);

CREATE TABLE IF NOT EXISTS task_events (
    id SERIAL NOT NULL,
    task_id VARCHAR(64) NOT NULL,
    seq INTEGER NOT NULL,
    event VARCHAR(64) NOT NULL,
    node VARCHAR(64),
    ts TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    payload_json JSON NOT NULL,
    trace_id VARCHAR(64) NOT NULL,
    attempt INTEGER NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_task_event_seq UNIQUE (task_id, seq),
    FOREIGN KEY(task_id) REFERENCES tasks (task_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_task_events_task_id ON task_events (task_id);

CREATE TABLE IF NOT EXISTS change_proposals (
    proposal_id VARCHAR(64) NOT NULL,
    trip_id VARCHAR(64) NOT NULL,
    task_id VARCHAR(64) NOT NULL,
    base_version INTEGER NOT NULL,
    instruction TEXT,
    ops_json JSON,
    active_key VARCHAR(64),
    status VARCHAR(32) NOT NULL,
    candidate_json JSON,
    diff_json JSON NOT NULL,
    validation_json JSON NOT NULL,
    error_code VARCHAR(64),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (proposal_id),
    CONSTRAINT uq_proposal_active_trip UNIQUE (active_key),
    FOREIGN KEY(trip_id) REFERENCES trips (trip_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_change_proposals_task_id
    ON change_proposals (task_id);
CREATE INDEX IF NOT EXISTS ix_change_proposals_trip_id
    ON change_proposals (trip_id);
CREATE INDEX IF NOT EXISTS ix_proposals_trip_status
    ON change_proposals (trip_id, status);

CREATE TABLE IF NOT EXISTS plan_versions (
    id SERIAL NOT NULL,
    trip_id VARCHAR(64) NOT NULL,
    version INTEGER NOT NULL,
    brief_version INTEGER NOT NULL,
    snapshot_json JSON NOT NULL,
    evidence_json JSON NOT NULL,
    validation_json JSON NOT NULL,
    created_by_task_id VARCHAR(64),
    source_proposal_id VARCHAR(64),
    restored_from_version INTEGER,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_plan_trip_version UNIQUE (trip_id, version),
    FOREIGN KEY(trip_id) REFERENCES trips (trip_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_plan_versions_created_by_task_id
    ON plan_versions (created_by_task_id);
CREATE INDEX IF NOT EXISTS ix_plan_versions_source_proposal_id
    ON plan_versions (source_proposal_id);
CREATE INDEX IF NOT EXISTS ix_plan_versions_trip_id ON plan_versions (trip_id);

CREATE TABLE IF NOT EXISTS evidence_items (
    evidence_id VARCHAR(64) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    session_id VARCHAR(64) NOT NULL,
    trip_id VARCHAR(64),
    task_id VARCHAR(64),
    kind VARCHAR(32) NOT NULL,
    provider VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL,
    title VARCHAR(300) NOT NULL,
    content TEXT NOT NULL,
    source_url TEXT,
    source_record_id VARCHAR(128),
    retrieved_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    valid_until TIMESTAMP WITHOUT TIME ZONE,
    applicable_dates JSON NOT NULL,
    normalized_json JSON NOT NULL,
    content_sha256 VARCHAR(64) NOT NULL,
    confidence FLOAT,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (evidence_id)
);
CREATE INDEX IF NOT EXISTS ix_evidence_items_device_id ON evidence_items (device_id);
CREATE INDEX IF NOT EXISTS ix_evidence_items_session_id ON evidence_items (session_id);
CREATE INDEX IF NOT EXISTS ix_evidence_items_task_id ON evidence_items (task_id);
CREATE INDEX IF NOT EXISTS ix_evidence_items_trip_id ON evidence_items (trip_id);

CREATE TABLE IF NOT EXISTS memories (
    memory_id VARCHAR(64) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    session_id VARCHAR(64),
    trip_id VARCHAR(64),
    kind VARCHAR(32) NOT NULL,
    key VARCHAR(128) NOT NULL,
    content TEXT NOT NULL,
    structured_json JSON,
    source VARCHAR(128) NOT NULL,
    source_ref VARCHAR(256),
    confidence FLOAT NOT NULL,
    consent BOOLEAN NOT NULL,
    status VARCHAR(32) NOT NULL,
    metadata_json JSON NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    last_used_at TIMESTAMP WITHOUT TIME ZONE,
    expires_at TIMESTAMP WITHOUT TIME ZONE,
    valid_from TIMESTAMP WITHOUT TIME ZONE,
    valid_until TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (memory_id)
);
CREATE INDEX IF NOT EXISTS ix_memories_device_id ON memories (device_id);
CREATE INDEX IF NOT EXISTS ix_memories_device_kind_status
    ON memories (device_id, kind, status);
CREATE INDEX IF NOT EXISTS ix_memories_session_id ON memories (session_id);
CREATE INDEX IF NOT EXISTS ix_memories_trip_id ON memories (trip_id);
CREATE INDEX IF NOT EXISTS ix_memories_device_updated_id
    ON memories (device_id, updated_at, memory_id);

CREATE TABLE IF NOT EXISTS memory_vectors (
    memory_id VARCHAR(64) NOT NULL,
    terms_json JSON NOT NULL,
    vector_json JSON NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (memory_id),
    FOREIGN KEY(memory_id) REFERENCES memories (memory_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS memory_relations (
    id SERIAL NOT NULL,
    source_memory_id VARCHAR(64) NOT NULL,
    target_memory_id VARCHAR(64) NOT NULL,
    relation VARCHAR(64) NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (source_memory_id, target_memory_id, relation),
    FOREIGN KEY(source_memory_id) REFERENCES memories (memory_id) ON DELETE CASCADE,
    FOREIGN KEY(target_memory_id) REFERENCES memories (memory_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_memory_relations_source_memory_id
    ON memory_relations (source_memory_id);
CREATE INDEX IF NOT EXISTS ix_memory_relations_target_memory_id
    ON memory_relations (target_memory_id);

CREATE TABLE IF NOT EXISTS rag_documents (
    document_id VARCHAR(160) NOT NULL,
    logical_id VARCHAR(128),
    document_version INTEGER NOT NULL,
    owner_key VARCHAR(64) NOT NULL,
    device_id VARCHAR(64),
    session_id VARCHAR(64),
    title VARCHAR(300) NOT NULL,
    content TEXT NOT NULL,
    source VARCHAR(512) NOT NULL,
    tags_json JSON NOT NULL,
    version VARCHAR(64) NOT NULL,
    content_hash VARCHAR(64) NOT NULL,
    is_demo_seed BOOLEAN NOT NULL,
    provider VARCHAR(64) NOT NULL,
    language VARCHAR(24) NOT NULL,
    source_class VARCHAR(32) NOT NULL,
    license VARCHAR(160) NOT NULL,
    publisher VARCHAR(200) NOT NULL,
    authority VARCHAR(24) NOT NULL,
    retrieved_at TIMESTAMP WITHOUT TIME ZONE,
    valid_from TIMESTAMP WITHOUT TIME ZONE,
    valid_until TIMESTAMP WITHOUT TIME ZONE,
    city_codes_json JSON NOT NULL,
    region_codes_json JSON NOT NULL,
    categories_json JSON NOT NULL,
    entity_ids_json JSON NOT NULL,
    review_status VARCHAR(24) NOT NULL,
    checksum VARCHAR(80) NOT NULL,
    manifest_version VARCHAR(80) NOT NULL,
    external_ids_json JSON NOT NULL DEFAULT '[]',
    retired_at TIMESTAMP WITHOUT TIME ZONE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (document_id),
    CONSTRAINT uq_rag_owner_content UNIQUE (owner_key, content_hash)
);
CREATE INDEX IF NOT EXISTS ix_rag_documents_device_id ON rag_documents (device_id);
CREATE INDEX IF NOT EXISTS ix_rag_documents_logical_id ON rag_documents (logical_id);
CREATE INDEX IF NOT EXISTS ix_rag_documents_owner_key ON rag_documents (owner_key);
CREATE INDEX IF NOT EXISTS ix_rag_documents_session_id ON rag_documents (session_id);

CREATE TABLE IF NOT EXISTS rag_chunks (
    chunk_id VARCHAR(64) NOT NULL,
    document_id VARCHAR(160) NOT NULL,
    chunk_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    terms_json JSON NOT NULL,
    length INTEGER NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (chunk_id),
    UNIQUE (document_id, chunk_index),
    FOREIGN KEY(document_id) REFERENCES rag_documents (document_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_rag_chunks_document_id ON rag_chunks (document_id);

CREATE TABLE IF NOT EXISTS rag_ingestions (
    ingestion_id VARCHAR(64) NOT NULL,
    owner_key VARCHAR(128) NOT NULL,
    manifest_version VARCHAR(80) NOT NULL,
    status VARCHAR(24) NOT NULL,
    document_versions_json JSON NOT NULL,
    index_version VARCHAR(128),
    accepted_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    started_at TIMESTAMP WITHOUT TIME ZONE,
    finished_at TIMESTAMP WITHOUT TIME ZONE,
    error_json JSON,
    degraded BOOLEAN NOT NULL,
    PRIMARY KEY (ingestion_id)
);
CREATE INDEX IF NOT EXISTS ix_rag_ingestions_owner_key
    ON rag_ingestions (owner_key);

CREATE TABLE IF NOT EXISTS tool_cache (
    cache_key VARCHAR(64) NOT NULL,
    owner_key VARCHAR(64),
    provider VARCHAR(64) NOT NULL,
    value_json JSON NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    hits INTEGER NOT NULL,
    last_hit_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (cache_key)
);
CREATE INDEX IF NOT EXISTS ix_tool_cache_expires_at ON tool_cache (expires_at);

CREATE TABLE IF NOT EXISTS rate_limit_buckets (
    id SERIAL NOT NULL,
    rule VARCHAR(64) NOT NULL,
    subject VARCHAR(160) NOT NULL,
    window_start INTEGER NOT NULL,
    window_seconds INTEGER NOT NULL,
    count INTEGER NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_rate_limit_bucket UNIQUE (rule, subject, window_start)
);

CREATE TABLE IF NOT EXISTS deletion_audits (
    deletion_id VARCHAR(64) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    resource_type VARCHAR(32) NOT NULL,
    resource_id VARCHAR(64) NOT NULL,
    accepted_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    cleared_categories_json JSON NOT NULL,
    counts_json JSON NOT NULL,
    PRIMARY KEY (deletion_id)
);
CREATE INDEX IF NOT EXISTS ix_deletion_audits_device_id
    ON deletion_audits (device_id);

-- Forward-compatible expansion for databases created by an older baseline.
ALTER TABLE idempotency_keys
    ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS attempt_started_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE tool_cache
    ADD COLUMN IF NOT EXISTS owner_key VARCHAR(64);
ALTER TABLE rag_documents
    ADD COLUMN IF NOT EXISTS external_ids_json JSON NOT NULL DEFAULT '[]';
ALTER TABLE memories
    ADD COLUMN IF NOT EXISTS valid_from TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE memories
    ADD COLUMN IF NOT EXISTS valid_until TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE device_settings
    ADD COLUMN IF NOT EXISTS delete_epoch INTEGER NOT NULL DEFAULT 0;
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
CREATE INDEX IF NOT EXISTS ix_idempotency_keys_expires_at
    ON idempotency_keys (expires_at);
CREATE INDEX IF NOT EXISTS ix_tool_cache_owner_key ON tool_cache (owner_key);

INSERT INTO schema_migrations (version, applied_at)
VALUES ('001_initial', CURRENT_TIMESTAMP)
ON CONFLICT (version) DO NOTHING;
