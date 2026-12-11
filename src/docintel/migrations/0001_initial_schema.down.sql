-- Reverses 0001. DESTROYS ALL INGESTED DATA in this database. The vector extension is kept.
DROP TABLE IF EXISTS ingestion_jobs;
DROP TABLE IF EXISTS embeddings;
DROP TABLE IF EXISTS chunks;
DROP TABLE IF EXISTS pages;
DROP TABLE IF EXISTS document_sources;
DROP TABLE IF EXISTS documents;
DROP FUNCTION IF EXISTS docintel_touch_updated_at();
