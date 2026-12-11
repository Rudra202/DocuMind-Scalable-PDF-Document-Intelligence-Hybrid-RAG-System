-- Persistence fingerprint (read-only). Compare the output before/after container
-- recreation and WSL restart: everything except server_started must be identical.
SELECT 'system_identifier' AS k, system_identifier::text AS v FROM pg_control_system()
UNION ALL SELECT 'server_started', pg_postmaster_start_time()::text
UNION ALL SELECT 'migrations', string_agg(version || ':' || left(checksum, 16), ',' ORDER BY version) FROM schema_migrations
UNION ALL SELECT 'documents', count(*)::text FROM documents
UNION ALL SELECT 'pages', count(*)::text FROM pages
UNION ALL SELECT 'chunks', count(*)::text FROM chunks
UNION ALL SELECT 'embeddings', count(*)::text FROM embeddings
UNION ALL SELECT 'jobs', count(*)::text FROM ingestion_jobs
UNION ALL SELECT 'sources', count(*)::text FROM document_sources
UNION ALL SELECT 'doc_sha256', string_agg(sha256 || ' ' || status, ',' ORDER BY id) FROM documents
UNION ALL SELECT 'pages_md5', md5(string_agg(page_number || ':' || md5(text), ',' ORDER BY document_id, page_number)) FROM pages
UNION ALL SELECT 'chunks_md5', md5(string_agg(chunk_key || ':' || md5(text), ',' ORDER BY document_id, chunk_index)) FROM chunks
UNION ALL SELECT 'embeddings_md5', md5(string_agg(e.model_name || ':' || md5(e.embedding::text), ',' ORDER BY c.document_id, c.chunk_index))
          FROM embeddings e JOIN chunks c ON c.id = e.chunk_id
UNION ALL SELECT 'embedding_dims', min(vector_dims(embedding)) || '-' || max(vector_dims(embedding)) FROM embeddings
UNION ALL SELECT 'index_hnsw_valid', (SELECT indisvalid::text FROM pg_index WHERE indexrelid = 'embeddings_hnsw_cosine_idx'::regclass);
