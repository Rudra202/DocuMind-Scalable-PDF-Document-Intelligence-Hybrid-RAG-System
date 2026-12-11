-- 0002: approximate nearest-neighbour index on embeddings.
--
-- Why HNSW (pgvector) and not IVFFlat:
--   * IVFFlat must be built AFTER representative data exists (its k-means lists are trained
--     on the rows present at build time); built on an empty table it gives poor recall.
--   * HNSW needs no training step, can be created on an empty table and stays correct as
--     rows are added incrementally - which is how our workers write.
--   * Better speed/recall trade-off; cost is slower inserts and a larger index
--     (~0.7-1 GB estimated for 400k x 384-dim vectors).
-- Why cosine: bge-small-en-v1.5 is trained for cosine similarity (vectors are
-- normalised, so cosine and inner product rank identically).
-- m = 16, ef_construction = 64 are pgvector's defaults - a sound start for <= ~1M vectors.
-- For a large first load it can be faster to drop this index, load, then rebuild it
-- (docs/DATABASE.md). Building needs maintenance_work_mem (1GB in docker-compose.yml).
CREATE INDEX embeddings_hnsw_cosine_idx
    ON embeddings USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
