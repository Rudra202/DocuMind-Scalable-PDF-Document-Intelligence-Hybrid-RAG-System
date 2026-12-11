# Architecture (B2)

```
 PDF folder ──► register (CLI, 1 process)                 PostgreSQL 17 + pgvector (Docker, 127.0.0.1:5435)
   discover *.pdf recursively (lazy)                        documents ─┬─ document_sources (every path seen)
   validate header/size ─► SHA-256 (streamed)               │          ├─ pages ── chunks ── embeddings (vector(384), HNSW)
   copy to data/originals/<sha>.pdf                         │          └─ ingestion_jobs  (queue)
   batch INSERT … ON CONFLICT (sha256)  ───────────────────►│
                                                            │
 workers (N OS processes × T ONNX threads)  ◄── claim ──────┘  SELECT … FOR UPDATE SKIP LOCKED
   pypdfium2 page text ─► B1 chunker (never crosses pages)
   ─► fastembed bge-small-en-v1.5 (local, 384-d) ─► INSERT in batches
```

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
| `cli.py` | `python -m docintel …` |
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
* **One connection per process** (no pool library): with ≤ 3 processes a pool adds nothing.
  The B3 HTTP API should add `psycopg_pool`.
* **Plain SQL + psycopg 3** (AD-26), server-side parameters everywhere.

## Scale design

| Concern | Approach |
|---|---|
| Memory | Lazy discovery; registration in batches of 200; per-document processing; embeddings in batches of 256 chunks |
| Transactions | One per registration batch, one per document extraction, one per embedding batch — never one for the corpus |
| N+1 queries | Batch `unnest(...)` inserts, `COPY` for chunks, `= ANY(array)` lookups |
| Re-runs | Path+size+mtime skip (no re-hash), `ON CONFLICT` everywhere, missing-embedding resume |
| Indexes | Partial claim index, lease index, GIN on chunk `tsvector`, HNSW (cosine) on vectors |
| Disk (estimate, not measured) | 10k PDFs × ~40 chunks ≈ 400k chunks ≈ 2–5 GB incl. indexes |
| 100k+ | Same design; untested. Expect to tune HNSW build (`maintenance_work_mem`), partition-free up to a few million rows. **Not claimed until benchmarked.** |

## Known limitations

* Database integration tests have **not run yet** (Docker Desktop licence W-4 unconfirmed);
  schema and SQL are verified only by offline review until then.
* OCR is not implemented (B4): image-only pages are stored with `status = 'ocr_required'`,
  the document gets `ocr_status = 'required'` and contributes no chunks for those pages.
* Re-processing a document deletes and recomputes its embeddings even if chunks are unchanged.
* Completion is checked per embedding model name: documents completed with the fake embedder
  are not re-embedded automatically when switching to the real model (needs a future `reembed`).
* Documents whose pages are all image-only complete with 0 chunks (`ocr_status = 'required'`)
  and are not searchable until OCR (B4).
* Relative paths (`.env`, `data/`, `models/`) resolve against the folder a command starts in:
  run every command from the project root.
* A document whose source path later held different content stays `completed`; it is marked
  stale only through `document_sources.superseded_at` (B3 must filter on it).
* `token_count` is not stored (character counts only); bge truncates input at 512 tokens —
  1,000-character chunks stay well below that for English text.
* Single database role (the container's owner role) for app and migrations; acceptable for a
  loopback-only dev database, should be split for any shared deployment.
* Worker processes are started by the CLI; there is no service manager / auto-restart.
* Search (FTS, vector, hybrid, API) is B3.
