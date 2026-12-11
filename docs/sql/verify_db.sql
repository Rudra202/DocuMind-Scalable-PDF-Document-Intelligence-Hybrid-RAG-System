SELECT current_database(), current_user, current_setting('server_version') AS pg;
SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
SELECT version, name, left(checksum, 16) AS checksum FROM schema_migrations ORDER BY version;
SELECT format_type(atttypid, atttypmod) AS embedding_type FROM pg_attribute
 WHERE attrelid = 'embeddings'::regclass AND attname = 'embedding';
SELECT indexname FROM pg_indexes WHERE schemaname = 'public' ORDER BY indexname;
SELECT name, setting, unit FROM pg_settings
 WHERE name IN ('shared_buffers','maintenance_work_mem','work_mem','max_connections') ORDER BY name;
SELECT datname FROM pg_database WHERE NOT datistemplate ORDER BY datname;
SELECT (SELECT count(*) FROM documents) AS documents, (SELECT count(*) FROM ingestion_jobs) AS jobs;
