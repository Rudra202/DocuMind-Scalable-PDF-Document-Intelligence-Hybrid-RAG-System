-- 0001: documents, sources, pages, chunks, embeddings, ingestion jobs.
-- Runs inside one transaction (see docintel/migrate.py).

CREATE EXTENSION IF NOT EXISTS vector;

-- Keeps updated_at current on every UPDATE.
CREATE FUNCTION docintel_touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END $$;

-- One row per distinct PDF content (SHA-256). Duplicate files point at the same row.
CREATE TABLE documents (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_uid      uuid        NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    sha256            char(64)    NOT NULL UNIQUE CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    original_filename text        NOT NULL CHECK (original_filename <> ''),
    storage_path      text,                      -- copy under data/originals, if kept
    file_size_bytes   bigint      NOT NULL CHECK (file_size_bytes >= 0),
    mime_type         text        NOT NULL DEFAULT 'application/pdf',
    page_count        integer     CHECK (page_count >= 0),
    status            text        NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
    extraction_status text        NOT NULL DEFAULT 'pending'
        CHECK (extraction_status IN ('pending', 'completed', 'failed')),
    ocr_status        text        NOT NULL DEFAULT 'unknown'
        CHECK (ocr_status IN ('unknown', 'not_needed', 'required', 'completed', 'failed')),
    ocr_page_count    integer     NOT NULL DEFAULT 0 CHECK (ocr_page_count >= 0),
    chunk_count       integer     NOT NULL DEFAULT 0 CHECK (chunk_count >= 0),
    metadata          jsonb       NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    error_code        text,
    error_message     text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    processed_at      timestamptz,
    CHECK (status <> 'failed' OR error_code IS NOT NULL)
);
CREATE INDEX documents_status_idx ON documents (status) WHERE status <> 'completed';
CREATE TRIGGER documents_touch BEFORE UPDATE ON documents
    FOR EACH ROW EXECUTE FUNCTION docintel_touch_updated_at();

-- Provenance: every (path, document) pair ever seen, duplicates included. History is kept:
-- when the file at a path changes, the old pair is marked superseded instead of being moved,
-- so the old document keeps its provenance. A document whose pairs are all superseded is
-- stale (B3 search should exclude it). Also lets a resumed bulk run skip re-hashing.
-- path_hash: btree entries are limited to ~2.7 KB, so very long paths are indexed by md5.
CREATE TABLE document_sources (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id     bigint      NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    source_path     text        NOT NULL,
    path_hash       text        GENERATED ALWAYS AS (md5(source_path)) STORED,
    file_size_bytes bigint      NOT NULL CHECK (file_size_bytes >= 0),
    file_mtime      timestamptz,
    first_seen_at   timestamptz NOT NULL DEFAULT now(),
    last_seen_at    timestamptz NOT NULL DEFAULT now(),
    superseded_at   timestamptz,               -- set when the path later held other content
    UNIQUE (path_hash, document_id)
);
CREATE INDEX document_sources_document_idx ON document_sources (document_id);
-- At most one current (not superseded) document per path.
CREATE UNIQUE INDEX document_sources_current_idx
    ON document_sources (path_hash) WHERE superseded_at IS NULL;

CREATE TABLE pages (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint      NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    page_number integer     NOT NULL CHECK (page_number >= 1),
    text        text        NOT NULL,
    char_count  integer     NOT NULL CHECK (char_count >= 0),
    needs_ocr   boolean     NOT NULL,
    status      text        NOT NULL
        CHECK (status IN ('extracted', 'ocr_required', 'ocr_completed', 'failed')),
    metadata    jsonb       NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, page_number),
    UNIQUE (id, document_id, page_number)   -- target of the chunks consistency FK
);

-- A chunk belongs to exactly one page (AD-22). The composite FK guarantees that
-- chunk.document_id and chunk.page_number agree with the referenced page.
CREATE TABLE chunks (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    chunk_key   char(64)    NOT NULL UNIQUE,  -- stable id: sha256(doc sha, page, offsets, params)
    document_id bigint      NOT NULL,
    page_id     bigint      NOT NULL,
    page_number integer     NOT NULL,
    chunk_index integer     NOT NULL CHECK (chunk_index >= 0),
    text        text        NOT NULL CHECK (text <> ''),
    char_start  integer     NOT NULL CHECK (char_start >= 0),
    char_end    integer     NOT NULL,
    char_count  integer     NOT NULL CHECK (char_count > 0),
    metadata    jsonb       NOT NULL DEFAULT '{}'::jsonb,
    tsv         tsvector    GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    created_at  timestamptz NOT NULL DEFAULT now(),
    CHECK (char_end > char_start),
    UNIQUE (document_id, chunk_index),
    FOREIGN KEY (document_id) REFERENCES documents (id) ON DELETE CASCADE,
    FOREIGN KEY (page_id, document_id, page_number)
        REFERENCES pages (id, document_id, page_number) ON DELETE CASCADE
);
CREATE INDEX chunks_page_idx ON chunks (page_id);
-- Full-text search (used by B3).
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);

-- One vector per (chunk, model). vector(384) rejects any other dimension.
-- is_real = false marks FakeEmbedder vectors (simulation only, AD-10/AD-11).
CREATE TABLE embeddings (
    chunk_id   bigint      NOT NULL REFERENCES chunks (id) ON DELETE CASCADE,
    model_name text        NOT NULL,
    embedding  vector(384) NOT NULL,
    is_real    boolean     NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chunk_id, model_name)
);

-- PostgreSQL-backed queue (AD-20). Claimed with FOR UPDATE SKIP LOCKED.
CREATE TABLE ingestion_jobs (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_type         text        NOT NULL DEFAULT 'ingest_document'
        CHECK (job_type IN ('ingest_document')),
    document_id      bigint      NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    status           text        NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    priority         integer     NOT NULL DEFAULT 0,
    attempts         integer     NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts     integer     NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    available_at     timestamptz NOT NULL DEFAULT now(),
    locked_by        text,
    locked_at        timestamptz,
    lease_expires_at timestamptz,
    started_at       timestamptz,
    completed_at     timestamptz,
    last_error       text,
    error_code       text,
    error_history    jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(error_history) = 'array'),
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CHECK (attempts <= max_attempts),
    CHECK (status <> 'running' OR (locked_by IS NOT NULL AND lease_expires_at IS NOT NULL))
);
-- At most one live job per document and type: no duplicate execution from re-registration.
CREATE UNIQUE INDEX ingestion_jobs_one_active_idx
    ON ingestion_jobs (document_id, job_type) WHERE status IN ('queued', 'running');
-- Claim order for queued jobs.
CREATE INDEX ingestion_jobs_claim_idx
    ON ingestion_jobs (priority DESC, available_at, id) WHERE status = 'queued';
-- Lease-expiry recovery scan.
CREATE INDEX ingestion_jobs_lease_idx
    ON ingestion_jobs (lease_expires_at) WHERE status = 'running';
CREATE INDEX ingestion_jobs_document_idx ON ingestion_jobs (document_id);
CREATE INDEX ingestion_jobs_failed_idx ON ingestion_jobs (completed_at) WHERE status = 'failed';
CREATE TRIGGER ingestion_jobs_touch BEFORE UPDATE ON ingestion_jobs
    FOR EACH ROW EXECUTE FUNCTION docintel_touch_updated_at();
