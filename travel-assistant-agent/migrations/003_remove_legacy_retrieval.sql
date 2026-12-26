-- Remove legacy retrieval tables and cache rows from databases created by v1.0.
-- Safe to run repeatedly. Current v1.2 models do not create or reference these tables.

DELETE FROM tool_cache
WHERE provider LIKE 'rag:%';

DROP TABLE IF EXISTS rag_chunks;
DROP TABLE IF EXISTS rag_ingestions;
DROP TABLE IF EXISTS rag_documents;

INSERT INTO schema_migrations (version, applied_at)
VALUES ('003_remove_legacy_retrieval', CURRENT_TIMESTAMP)
ON CONFLICT (version) DO NOTHING;
