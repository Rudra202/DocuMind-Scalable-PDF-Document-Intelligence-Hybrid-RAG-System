# Architecture

```
 PDF folder ──► register (CLI, 1 process)                 PostgreSQL 17 + pgvector (Docker, 127.0.0.1:5435)
   discover *.pdf recursively (lazy)                        documents ─┬─ document_sources (every path seen)
   validate header/size ─► SHA-256 (streamed)               │          ├─ pages ── chunks ── embeddings (vector(384), HNSW)
   copy to data/originals/<sha>.pdf                         │          └─ ingestion_jobs  (queue)
   batch INSERT … ON CONFLICT (sha256)  ───────────────────►│
                                                            │
 workers (N OS processes × T ONNX threads)  ◄── claim ──────┘  SELECT … FOR UPDATE SKIP LOCKED
   pypdfium2 page text ─► pages with < 20 chars, or a garbled text layer ─► Tesseract OCR (300 dpi, local/WSL)
   ─► B1 chunker (never crosses pages) ─► fastembed bge-small-en-v1.5 (local, 384-d) ─► INSERT in batches

 search (CLI `search` / FastAPI `serve` on 127.0.0.1:8000)
   query ─┬─ full-text: websearch_to_tsquery ─► chunks.tsv (GIN) ─┐
          └─ vector: embed query ─► embeddings (HNSW, cosine) ────┴─► RRF (k=60) ─┬─► top_k with page + offsets
                                                                                    └─ optional: local cross-encoder
                                                                                       reranks top 30 ─► top_k
```

B11 adds a local web application on top, without a second pipeline:

```
 Next.js UI (localhost:3000) ─ HTTP + CORS ─► FastAPI (127.0.0.1:8000)
   Upload ─ raw application/pdf ─► POST /documents/upload ─ stream to temp + SHA-256 ─ checks ─┬─ duplicate? report, write nothing
                                                                                              └─ registration.register_paths ─► queued job
   Library / Overview ─────────────► GET /documents, /documents/batch, /documents/{id}, /stats  (read-only SQL)
   Search ─────────────────────────► POST /search (unchanged)
   Open / Download ────────────────► GET /documents/{id}/file  (DB id ─► store path, SHA-256 verified, Range)
 workers (unchanged) process the queued upload exactly like a CLI-registered file.
```
Details: [FRONTEND.md](FRONTEND.md).

Measured at 10,000 PDFs (synthetic): see [BENCHMARK_RESULTS.md](BENCHMARK_RESULTS.md).

## Modules (`src/docintel/`)

| Module | Role |
|---|---|
| `config.py` | All `DOCINTEL_*` settings, validation, DB-target safety (port 5435 only, loopback only), worker profiles |
| `hashing.py`, `extraction.py`, `chunking.py`, `embeddings.py` | B1 building blocks (unchanged behaviour; B2 added error codes, offline model loading, embedder factory) |
| `db.py` | One connection per process, reconnect, pgvector text literal |
| `migrate.py`, `migrations/*.sql` | Versioned, checksummed, reversible plain-SQL migrations |
| `storage.py` | Content-addressed local store for original PDFs (AD-23) |
| `registration.py` | Discovery, validation, hashing, duplicate detection, batched registration, resume |
| `jobs.py` | PostgreSQL job queue: enqueue, claim, fence/lease, retry/backoff, recovery |
| `processing.py` | One job: extract → pages/chunks → embeddings → completed |
| `worker.py` | Worker loop, graceful shutdown, multi-process runner with progress |
| `ocr.py` | B4: Tesseract (native or WSL) behind an `OcrEngine` interface; page rendering with pixel cap |
| `textquality.py` | B8: vocabulary-based text-quality score that flags garbled text layers for OCR |
| `rerank.py` | B9: optional local cross-encoder reranking (fastembed ONNX), lazy loading, RRF fallback |
| `search.py` | B3: full-text (GIN) + vector (HNSW) retrievers, RRF fusion, eligibility filter, `SearchService` |
| `api.py` | B3: FastAPI app (`/health`, `/search`), psycopg_pool, shared query embedder, safe error mapping. B11: CORS, `/stats`, `/documents…` routes, upload and file serving |
| `library.py` | B11: document listing/details/stage derivation, stats, verified original-file resolution, upload spooling, filename sanitising, hand-off of uploads to `registration.register_paths` |
| `cli.py` | `python -m docintel …` (incl. `search`, `serve`) |
| `logging_setup.py` | JSON-lines logs (ids, counts, timings; never document text or secrets) |

## Key decisions

* **Queue in PostgreSQL** (AD-20): no Redis/Celery. `SKIP LOCKED` lets any number of worker
  processes on this or another machine share one queue.
* **Processes, not threads, for embeddings**: each worker process loads its own ONNX model
  with a fixed thread count. Measured on this laptop: 2 × 8 threads = 14.8 chunks/s (best),
  1 × 8 = 12.2 chunks/s at ~40 % CPU. fastembed's own `parallel=` mode stalls on Windows.
* **Leases + fencing** instead of long-held row locks: a claimed job has a lease (30 min,
  extended at every write); every write re-checks ownership, so a stalled worker can never
  overwrite the work of the worker that took over its job.
* **Two committed stages per document**: extraction (pages + chunks) and embedding batches
  commit separately. A failure keeps what was done; the retry continues from there.
* **Content-addressed identity**: SHA-256 is the document identity. Duplicate files add a
  `document_sources` row (provenance) but no second document, job or embedding.
* **One connection per worker process** (no pool library): with ≤ 3 processes a pool adds
  nothing. The HTTP API uses `psycopg_pool` (1–4 connections).
* **Reranking is opt-in** (B9): a local cross-encoder improved real-world Recall@1 from 0.585 to 0.653
  (confirmed on 147 judged questions) but made queries 20–30× slower (p50 ~1.5–2.1 s) and added ~1 GB RAM on
  this laptop, so the default stays hybrid + RRF, which is also the fallback when the reranker is missing.
* **Hybrid retrieval with RRF**: full-text and vector results are fused by rank, not score.
  The 10k benchmark shows why: on identifier-style queries full-text reached Recall@10 = 1.00
  while vector-only reached 0.04; hybrid kept 1.00.
* **Plain SQL + psycopg 3** (AD-26), server-side parameters everywhere.
* **Web uploads reuse registration** (B11): an upload is streamed to a private temp file, checked
  (extension, Content-Type, size, `%PDF-` signature), de-duplicated by SHA-256 *before* anything is written, then
  handed to the same `register_paths` the CLI uses. Raw `application/pdf` bodies instead of multipart: true
  streaming with a byte cap, real browser progress, and no extra dependency (`python-multipart`).
* **Files are served by id, never by path** (B11): the file endpoint derives candidate locations from the
  database and serves one only if it hashes to the document's SHA-256 (cached per file version), so Range
  requests from PDF viewers stay cheap and a swapped file is never served. `#page=N` is handled by the browser.
* **No schema change for B11**: listing, stages and stats are read from the existing tables
  (`documents`, `ingestion_jobs`, `chunks`, `embeddings`, `pages`).

## Scale design

| Concern | Approach |
|---|---|
| Memory | Lazy discovery; registration in batches of 200; per-document processing; embeddings in batches of 256 chunks |
| Transactions | One per registration batch, one per document extraction, one per embedding batch — never one for the corpus |
| N+1 queries | Batch `unnest(...)` inserts, `COPY` for chunks, `= ANY(array)` lookups |
| Re-runs | Path+size+mtime skip (no re-hash), `ON CONFLICT` everywhere, missing-embedding resume |
| Indexes | Partial claim index, lease index, GIN on chunk `tsvector`, HNSW (cosine) on vectors |
| Disk (**measured**, 10k synthetic PDFs) | 24,122 pages / 45,830 chunks → database 342.7 MB incl. indexes (HNSW 89.5 MB, GIN 15.2 MB) ≈ 7.3 KB per chunk; stored originals = corpus size |
| Throughput (**measured**) | 2.46 docs/s · 11.25 chunks/s on AC with 2 × 8 threads; CPU embedding is the bottleneck |
| Crash recovery (**exercised**) | A real interruption at 6,295/10,000: resume skipped known files, recovered 2 expired leases, embedded only missing vectors; 0 duplicates, 0 failures |
| 100k+ | Same design; **untested**. Expect to tune HNSW build (`maintenance_work_mem`), the 6 GB WSL cap and autovacuum. Projection only: ≈ 11 h of embedding and ≈ 3.3 GB DB for similar documents. **Not claimed until benchmarked.** |

## Known limitations

* Benchmarked only on a **synthetic** 10k corpus (short, clean, templated PDFs) on one laptop;
  real-document throughput and quality, concurrency and 100k+ scale are not measured.
* Vector-only retrieval is weak on identifier-style queries (made-up codes and names); hybrid
  search compensates. An optional local reranker exists (B9) but is off by default.
* Real documents ([REALWORLD_VALIDATION.md](REALWORLD_VALIDATION.md)): on 147 judged answerable questions
  (B9), default hybrid Recall@1 0.585 / Recall@5 0.816 / MRR@10 0.687; with the opt-in reranker 0.653 / 0.878 /
  0.739. The right document is first for 96 % of questions, the right page for 59 %. No abstention: questions
  the corpus cannot answer still get 10 results. Full-text ranks partial matches by
  the number of query words when no chunk has all of them (`DOCINTEL_SEARCH_FTS_STRATEGY`); pages with a garbled
  text layer are re-OCR'd and replaced only if clearly better (`DOCINTEL_OCR_QUALITY_THRESHOLD`, vocabulary
  heuristic). Still: tables are flattened column by column; some fonts lose ligatures ("eectiveness"); chart-only
  pages are not searchable; rank-1 precision on long, repetitive documents is limited (the reranker helps
  but is slow on CPU).
* PostgreSQL runs in WSL: an idle WSL VM shuts down and takes the database with it — keep
  Ubuntu running while ingesting.
* OCR (B4) is English-only by default (`DOCINTEL_OCR_LANG`); handwriting and very poor scans
  give weak text; OCR runs inside the worker (~0.6 s/page via WSL), capped at 200 pages per document.
* Re-processing a document deletes and recomputes its embeddings even if chunks are unchanged.
* Completion is checked per embedding model name: documents completed with the fake embedder
  are not re-embedded automatically when switching to the real model (needs a future `reembed`).
* If OCR is disabled or Tesseract is unavailable, image-only documents complete with 0 chunks
  (`ocr_status = 'required'`) and are not searchable until `reprocess` after installing it.
* Relative paths (`.env`, `data/`, `models/`) resolve against the folder a command starts in:
  run every command from the project root.
* A document whose source path later held different content stays `completed`; it is marked
  stale only through `document_sources.superseded_at`; search excludes documents without a
  current source path.
* `token_count` is not stored (character counts only); bge truncates input at 512 tokens —
  1,000-character chunks stay well below that for English text.
* Single database role (the container's owner role) for app and migrations; acceptable for a
  loopback-only dev database, should be split for any shared deployment.
* Worker processes are started by the CLI; there is no service manager / auto-restart.
* Search: no LLM answer generation (optional extension; reranking is opt-in since B9); no query-term
  highlighting; the full-text config is fixed to `english` (non-English text gets weaker
  full-text matching, vector search still works); filters (by document, date) are not exposed yet;
  API has no authentication — acceptable only because it binds to 127.0.0.1;
  latency measured with one sequential client (10k PDFs: hybrid p50 28.5 / p95 40.8 ms).
