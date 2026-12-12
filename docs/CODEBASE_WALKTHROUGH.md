# Codebase walkthrough — DocuMind

A guided tour of the repository at commit `fc8fb77`, followed by two end-to-end traces through the real code:
one search request and one PDF. Symbol names are the actual function and class names.

## 1. Root folder

```
DocuMind-Scalable-PDF-Document-Intelligence-Hybrid-RAG-System/
├── src/docintel/            application package (all runtime code)
│   └── migrations/          versioned plain-SQL schema migrations
├── tests/                   offline unit tests
│   ├── integration/         tests against PostgreSQL (separate database docintel_test), OCR, real model
│   └── benchmark/           opt-in read-only checks of the 10k benchmark database
├── benchmarks/              10k synthetic benchmark + real-world evaluation scripts and question sets
├── docs/                    documentation (this file, API, architecture, results, demo, interview prep)
├── docker/postgres/initdb/  SQL run once when the database volume is created (CREATE EXTENSION vector)
├── docker-compose.yml       PostgreSQL 17 + pgvector 0.8.7 on 127.0.0.1:5435, volume docintel_pgdata
├── pyproject.toml           pinned dependencies and pytest configuration
├── .env.example             every DOCINTEL_* setting with its default (copy to .env; .env is git-ignored)
├── README.md                overview, setup, results
└── PROJECT_PROGRESS.md      chronological engineering log (B0–B10), decisions, measurements
```

Git-ignored local folders: `.venv/` (Python environment), `models/` (embedding and reranker models),
`data/` (original PDFs stored by hash, benchmark corpora, logs), `benchmarks/results/` (generated measurements).

## 2. `src/docintel/` — modules by responsibility

### Entry points

| Module | Role | Key symbols |
|---|---|---|
| `__main__.py` | Makes `python -m docintel` call the CLI | — |
| `cli.py` | 11 subcommands built with argparse | `build_parser`, `main`, `cmd_check`, `cmd_ingest`, `cmd_search`, `cmd_serve`, `reprocess_documents` |
| `api.py` | FastAPI app factory: `/health`, `POST /search`, `GET /search` | `create_app`, `SearchRequest`, `SearchHitOut`, `SearchResponseOut`, `to_out`, `_LazyEmbedder`, `_make_pool` |

### Configuration and infrastructure

| Module | Role | Key symbols |
|---|---|---|
| `config.py` | All settings (`DOCINTEL_*` / `.env`), validation, safety rules | `Settings`, `Settings._check`, `get_settings`, `check_db_target`, `FORBIDDEN_DB_PORTS`, `WORKER_PROFILES`, `ConfigError` |
| `db.py` | Connections (autocommit, `dict_row`), worker reconnect, vector text format | `connect`, `connection`, `ReconnectingConnection`, `vector_literal` |
| `migrate.py` | Applies `migrations/*.sql` with checksums under an advisory lock | `load_migrations`, `status`, `migrate_up`, `migrate_down`, `Migration` |
| `logging_setup.py` | JSON-lines logs on stderr (no document text, no secrets) | `JsonFormatter`, `setup_logging` |

### Ingestion

| Module | Role | Key symbols |
|---|---|---|
| `registration.py` | Discover, validate, hash, dedupe, batch-insert, enqueue; resume | `discover_pdfs`, `register_paths`, `_register_batch`, `RegistrationStats` |
| `hashing.py` | Streamed SHA-256 (1 MB blocks) | `sha256_file` |
| `storage.py` | Content-addressed copy of originals (`<sha[0:2]>/<sha>.pdf`, atomic) | `LocalFileStore.put`, `LocalFileStore.path_for` |
| `jobs.py` | PostgreSQL job queue | `enqueue`, `claim`, `fence`, `mark_succeeded`, `record_failure`, `backoff_seconds`, `release`, `recover_expired`, `requeue_failed_ids`, `LeaseLost`, `Job` |
| `worker.py` | Worker loop and multi-process runner | `Worker.run`, `Worker.run_one`, `run_workers`, `watch_shared_stop`, `_install_stop_handlers` |
| `processing.py` | One job: extract → OCR → chunk → store → embed → complete | `process_job`, `_extract_stage`, `_embed_stage`, `merge_ocr`, `low_quality_pages`, `apply_quality_ocr`, `chunk_key`, `_source_file`, `fail_permanently` |
| `extraction.py` | PDF validation and per-page text with pypdfium2 | `validate_pdf`, `extract_pdf`, `normalize_text`, `PageText`, `ExtractedDocument`, `PDFValidationError` |
| `ocr.py` | Tesseract engine (native or WSL), page rendering | `TesseractEngine`, `resolve_command`, `create_ocr_engine`, `render_png`, `ocr_pages`, `OcrUnavailable` |
| `textquality.py` | Garbled-text score from the model's vocabulary | `load_vocabulary`, `text_quality` |
| `chunking.py` | Page-bound overlapping chunks with offsets | `split_text`, `chunk_pages`, `Chunk` |
| `embeddings.py` | Local embedding model (and a fake one for capacity simulations) | `FastEmbedEmbedder`, `FakeEmbedder`, `create_embedder` |

### Retrieval

| Module | Role | Key symbols |
|---|---|---|
| `search.py` | Retrievers, fusion, orchestration | `SearchService.search`, `fts_search`, `_coverage_sql`, `vector_search`, `rrf_fuse`, `fetch_chunks`, `normalize_query`, `default_candidates`, `SearchResult`, `SearchResponse` |
| `rerank.py` | Optional cross-encoder reranking | `FastEmbedReranker`, `LazyReranker`, `rerank_order`, `RerankerUnavailable` |

## 3. Configuration files

* **`.env.example`** — documented defaults for every setting; `.env` (git-ignored) holds the real password and
  is read by both the application and `docker-compose.yml`.
* **`docker-compose.yml`** — pinned image digest; port `127.0.0.1:5435:5432`; named volume `docintel_pgdata`;
  `shm_size: 1g` for parallel HNSW builds; memory settings sized for the WSL VM; health check with `pg_isready`.
* **`pyproject.toml`** — exact dependency pins with licence notes; pytest `pythonpath = ["src"]`, markers
  `model`, `integration`, `ocr`, `benchmark`; `addopts = "-m 'not benchmark'"`.

## 4. Database migrations

* **`0001_initial_schema.up.sql`** — tables `documents`, `document_sources`, `pages`, `chunks`, `embeddings`,
  `ingestion_jobs`; trigger `docintel_touch_updated_at`; `chunks.tsv` generated column with GIN index; partial
  indexes for claiming, lease recovery and "one live job per document"; check constraints for every status column.
* **`0002_vector_hnsw_index.up.sql`** — `embeddings_hnsw_cosine_idx` (HNSW, `vector_cosine_ops`, m = 16,
  ef_construction = 64), with the reasoning for HNSW over IVFFlat in the file header.
* Each has a `.down.sql`. Applied migrations are immutable (checksum recorded in `schema_migrations`).

## 5. Tests

| Folder / file | What it covers |
|---|---|
| `tests/test_chunking.py`, `test_extraction.py`, `test_hashing.py`, `test_embeddings.py` | Building blocks: chunk boundaries and offsets, page-correct extraction, normalisation (soft hyphens), hashing |
| `tests/test_config.py` | Defaults, validation, port/loopback safety, reranker settings |
| `tests/test_search_units.py` | RRF maths and ties, query normalisation, tsquery safety, service behaviour with stubs, reranking and fallbacks |
| `tests/test_api_units.py` | API with a stub service: validation (422), parameter pass-through, response fields |
| `tests/test_ocr_units.py`, `test_textquality_units.py` | OCR command resolution, merge rules, quality scoring and replacement rules |
| `tests/test_worker_stop_regression.py` | The shutdown-hang regression with real spawned processes |
| `tests/test_review_regressions.py`, `test_audit_regressions.py`, `test_units_misc.py`, `test_pipeline.py` | Regressions from code audits and small helpers |
| `tests/integration/test_schema.py` | Constraints, foreign keys, migrations up/down |
| `tests/integration/test_jobs.py` | Claiming, concurrency, backoff, permanent failure, lease recovery, fencing |
| `tests/integration/test_ingestion.py`, `test_bulk.py` | End-to-end ingestion, duplicates, invalid files, partial failure and resume, reprocess, real model |
| `tests/integration/test_ocr_db.py` | OCR fallback paths, page cap, garbled-layer re-OCR with real Tesseract |
| `tests/integration/test_search_db.py` | Retrievers on a real database, index usage, eligibility, degraded modes, API end-to-end |
| `tests/integration/test_real_pdf_regression_db.py` | A real arXiv PDF ingested and searched, with and without the reranker |
| `tests/benchmark/test_bench_consistency.py` | Read-only consistency checks of the 10k benchmark database (opt-in) |

Fixtures in `tests/conftest.py` generate PDFs with reportlab (multi-page, blank page, corrupt, encrypted, scanned
images). `tests/integration/conftest.py` creates and migrates `docintel_test` and skips with "BLOCKED" if the
database is unreachable.

## 6. Benchmark scripts

| Script | Purpose |
|---|---|
| `benchmarks/generate_pdfs.py` | Deterministic synthetic corpus (text PDFs + scanned image PDFs) with a manifest of facts to query |
| `benchmarks/run_benchmark.py` | Runs ingestion in a `_bench` database with CPU/RAM samplers, integrity checks and the search benchmark (`search_bench`, `evaluate_only`) |
| `benchmarks/reconcile.py`, `report.py`, `vector_diagnostic.py` | Reconciling counts, writing the report, explaining vector-only results |
| `benchmarks/realworld_sources.tsv`, `realworld_prepare.py`, `realworld_profile.py` | Real-world PDF sources, preparation and profiling |
| `benchmarks/realworld_qrels_v3_spec.py`, `realworld_qrels_build.py` | Question specification and the builder that locates answer pages in the original PDFs and renders verification sheets |
| `benchmarks/realworld_qrels.jsonl`, `_v1`, `_v3` | Question sets (v3 = 157 questions; first 38 lines identical to v2) |
| `benchmarks/realworld_eval.py` | Ingests into a bench database and evaluates modes (`cmd_evaluate`: Recall@k, MRR@10, latency, per-category) |
| `benchmarks/realworld_ocr_check.py`, `realworld_textquality.py` | OCR and text-quality investigations |
| `benchmarks/rerank_resources.py` | Model load time and peak memory per configuration, each in a fresh subprocess |

## 7. Documentation

`docs/DEMO_GUIDE.md` (runnable demo), `API.md`, `ARCHITECTURE.md` (diagram, decisions, limitations),
`DATABASE.md` (schema, backup/restore), `INGESTION.md`, `BENCHMARK_RESULTS.md` (10k), `REALWORLD_VALIDATION.md`
(B7–B9), `RUNBOOK_INTEGRATION.md` (first database run), `PROJECT_SHOWCASE.md`, `CAREER_MATERIAL.md`,
`INTERVIEW_PREPARATION.md`, this file, and `docs/sql/` (verification queries).

---

## 8. Trace 1 — one search request

Request: `POST /search` with `{"query": "What does RAG use as its non-parametric memory?", "top_k": 3}`.

1. **Server start-up** (`api.create_app` → `lifespan`): opens a `psycopg_pool.ConnectionPool` (1–4 connections,
   autocommit) with `pool.open(wait=False)`; builds `_LazyEmbedder` and `LazyReranker`; creates
   `SearchService(settings, conn_factory, lazy, lazy_rr)`; calls `lazy()` to load the embedding model once
   (failure is recorded, `/health` then says `degraded`). The reranker is loaded only if
   `DOCINTEL_SEARCH_RERANK=true`.
2. **Validation** — FastAPI parses the body into `SearchRequest`: `extra="forbid"`, `query` 1–1,000 characters,
   `top_k` 1–50, `mode` ∈ {hybrid, fts, vector}, `candidates` 1–200, `rrf_k` 1–1,000. The `_not_blank` validator
   calls `search.normalize_query` (collapse whitespace, reject empty/NUL). Any failure → HTTP 422.
3. **Handler** — `search_post` (a sync `def`, run in FastAPI's thread pool) → `_run` → `SearchService.search(...)`.
4. **Service checks** — `SearchService.search` normalises again (also used by the CLI), applies defaults
   (`top_k` 10, `candidates = default_candidates(top_k, 200)` → 20 for `top_k = 3`, `rrf_k` 60) and validates
   ranges (`SearchValidationError` → 422).
5. **Embedding** — `_embed_query`: gets the model from `_LazyEmbedder`, embeds under `_embed_lock` with the bge
   query prefix, checks the vector has 384 dimensions. If the model is unavailable, hybrid continues with
   full-text only and adds a warning (`mode=vector` → `EmbedderUnavailable` → 503). Measured: `embed_ms` ≈ 11.
6. **Full-text retrieval** — `fts_search(conn, q, 20, "all_else_coverage")`: `websearch_to_tsquery('english', q)`
   against `chunks.tsv` (GIN), eligible documents only (`_ELIGIBLE`: `completed` and a current source path),
   ordered by `ts_rank_cd`. Found chunks with all terms → `fts_match = "all_terms"`; otherwise the coverage query
   (`_coverage_sql`). `fts_ms` ≈ 3.
7. **Vector retrieval** — `vector_search(conn, vec, model, 20)`: inside a transaction sets `hnsw.ef_search = 40`
   and `hnsw.iterative_scan = strict_order`, then `ORDER BY e.embedding <=> %(v)s::vector` for the same model and
   eligible documents. `vector_ms` ≈ 4.
8. **Fusion** — `rrf_fuse({"fts": [...], "vector": [...]}, 60, {"vector": 1.0})`: each chunk gets
   Σ 1/(60 + rank); sorted by score, then full-text-found, best rank, chunk id.
9. **Fetch** — `fetch_chunks` loads metadata for the selected chunks in **one** query (document uid, filename,
   SHA-256, current source path, page number, chunk index, offsets, text). `fetch_ms` ≈ 1.6.
10. **Optional rerank** (only if `rerank` is true or the setting is on): the pool is the top
    `max(top_k, 30)` fused chunks; `LazyReranker()` loads the cross-encoder on first use; scores computed under
    `_rerank_lock`; `rerank.rerank_order` sorts by score (ties keep RRF order); `rank_before_rerank` recorded.
    Any failure keeps the RRF order and adds a warning. `rerank_ms` ≈ 1,000–1,200.
11. **Response** — `SearchResult` objects (with `fts_rank`, `fts_score`, `vector_rank`, `vector_distance`,
    `rerank_score`, `rank_before_rerank`) → `SearchResponse` with `timings_ms` → `api.to_out` →
    `SearchResponseOut` (adds `vector_similarity = 1 − distance`) → JSON. Database errors are mapped by the
    exception handlers to 503/500 without internal details.

The CLI path (`python -m docintel search …`) is the same from step 4 on: `cli.cmd_search` builds a
`SearchService` with a direct connection and prints `search.iter_results_text` (or the API JSON with `--json`).

## 9. Trace 2 — one PDF

Command: `python -m docintel ingest data\realworld\pdfs\scanned_imageonly\naca_tr1135_p1-12_imageonly.pdf`.

1. **CLI** — `cli.main` → `get_settings()` (validated `Settings`; refuses forbidden ports) →
   `_enforce_local_only` (Hugging Face offline) → `cmd_ingest` → `_register(...)`, then `run_workers(...)`.
2. **Discovery** — `registration.discover_pdfs` yields the path (a folder would be walked recursively, sorted,
   without following symlinked directories).
3. **Registration batch** — `register_paths` → `_register_batch` (batches of 200):
   * stat the file; skip it as `already_known` if `document_sources` has the same path, size and mtime;
   * **validation**: `extraction.validate_pdf` (exists, non-empty, ≤ 200 MB, `%PDF-` in the first 1 KB);
   * **hashing**: `hashing.sha256_file`;
   * **store original**: `LocalFileStore.put` → `data/originals/<sha[0:2]>/<sha>.pdf` (temp file, re-hash, rename);
   * **one transaction**: `INSERT INTO documents … ON CONFLICT (sha256) DO NOTHING` (duplicate → no new row),
     mark superseded paths, upsert `document_sources`, and **job registration** with `jobs.enqueue` (one
     `ingestion_jobs` row; the partial unique index prevents a second live job). Invalid files are inserted as
     `failed` with an error code and no job.
4. **Workers** — `worker.run_workers` spawns processes (`spawn` context); each runs `_process_main` →
   `Worker.run`: load the embedding model, then loop `jobs.recover_expired` (≤ every 60 s) → `jobs.claim`
   (`FOR UPDATE SKIP LOCKED`, `attempts + 1`, 30-min lease) → `Worker.run_one` → `processing.process_job`.
5. **Start of job** — in one transaction: `jobs.fence`, lock the document row, set `status = 'processing'`.
6. **Extraction** — `_extract_stage`: `_source_file` finds a readable copy whose SHA-256 still matches;
   `extraction.extract_pdf` opens it with pypdfium2, enforces `max_pages`, reads each page's text and runs
   `normalize_text`; pages with < 20 characters get `needs_ocr = True`. Here all 12 pages are image-only.
7. **OCR fallback** — `low_quality_pages` scores the remaining text pages with `textquality.text_quality`
   (none here); `_run_ocr` OCRs needed + low-quality pages (cap 200) via `ocr.ocr_pages` → `render_png`
   (300 dpi grayscale) → `TesseractEngine.image_to_text` (WSL `tesseract … --psm 3`). `merge_ocr` builds a
   `PagePlan` per page (`ocr_completed` here) and the document `ocr_status` (`completed`); `apply_quality_ocr`
   would replace garbled pages only if OCR scores ≥ 0.1 higher.
8. **Chunking** — `chunking.chunk_pages(plans, 1000, 150)` → 36 `Chunk`s, each within one page, with offsets.
9. **Storage of pages and chunks** — one transaction: `jobs.fence`; `DELETE FROM pages` for the document
   (idempotent re-run, cascades); insert pages with `unnest(...)`; `COPY chunks …` with
   `processing.chunk_key`; update the document (`page_count`, `extraction_status = 'completed'`, `ocr_status`,
   metadata with OCR timings).
10. **Embeddings** — `_embed_stage`: loop — select up to 256 chunks without an embedding for this model →
    `FastEmbedEmbedder.embed_documents` (batch 16, 384-d) → shape check → transaction: `jobs.fence` +
    `INSERT INTO embeddings … ON CONFLICT DO NOTHING` (via `db.vector_literal`). A retry resumes with the missing
    chunks only.
11. **Completion** — one transaction: `jobs.fence`; re-check `extraction_status` (a concurrent `reprocess` raises
    `ExtractionReset`); verify no chunk lacks an embedding; document `completed` with `chunk_count`;
    `jobs.mark_succeeded`.
12. **Errors** — `PDFValidationError` → `fail_permanently` (no retry); `LeaseLost` → result discarded; lost
    connection → lease expiry recovers the job; anything else → `jobs.record_failure` with backoff.
13. **Back in the CLI** — `run_workers` polls progress (`_progress` counts documents and jobs, never embeddings),
    and `cmd_ingest` prints the registration and processing summary.

Measured in the demo: 12 pages OCR'd, 36 chunks and embeddings, 30.1 s end to end, 0 failures.
