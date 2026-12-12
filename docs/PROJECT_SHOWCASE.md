# Project showcase — DocuMind

## In one paragraph

DocuMind is a local-first PDF document-intelligence and retrieval system. It ingests thousands of PDFs —
including scanned ones, via an OCR fallback — into PostgreSQL with pgvector, using a PostgreSQL-backed job queue
and multi-process workers that compute embeddings locally on the CPU. It answers queries with hybrid retrieval
(full-text + vector search fused with Reciprocal Rank Fusion) and an optional local cross-encoder reranker, and
every result cites its document, page and character offsets. It was benchmarked on 10,000 synthetic PDFs and
evaluated on 157 hand-judged questions over 26 real public documents. No cloud services or paid APIs are used.

## Technical overview

| Area | What was built | Where |
|---|---|---|
| Registration | Lazy recursive discovery, validation, streamed SHA-256, content-addressed original store, batched inserts with `ON CONFLICT`, resume by path + size + mtime | `registration.py`, `hashing.py`, `storage.py` |
| Job queue | `ingestion_jobs` table; claim with `FOR UPDATE SKIP LOCKED`; leases + fencing; exponential backoff with jitter; permanent vs transient errors; lease-expiry recovery | `jobs.py`, migration `0001` |
| Workers | N spawned OS processes × T ONNX threads, one DB connection each with reconnect; graceful shutdown on Ctrl+C / SIGTERM / SIGBREAK | `worker.py`, `db.py` |
| Extraction | pypdfium2 page text, normalisation (NUL removal, soft-hyphen repair), error codes for bad PDFs | `extraction.py` |
| OCR | Tesseract (native or WSL) behind an `OcrEngine` protocol; 300 dpi rendering with a pixel cap; per-document page cap; vocabulary-based detection of garbled text layers | `ocr.py`, `textquality.py`, `processing.py` |
| Chunking | Page-bound chunks (1,000 chars, 150 overlap) at natural boundaries with exact offsets; stable `chunk_key` | `chunking.py`, `processing.chunk_key` |
| Embeddings | fastembed `bge-small-en-v1.5` (384-d), batch 16, stored as `vector(384)` with HNSW cosine index | `embeddings.py`, migration `0002` |
| Retrieval | Full-text (`websearch_to_tsquery`, GIN, coverage fallback), vector (`<=>`, HNSW, iterative scan), weighted RRF, eligibility filter, optional reranking | `search.py`, `rerank.py` |
| Interfaces | CLI with 11 commands; FastAPI app with `/health`, `POST /search`, `GET /search`, connection pool, safe error mapping | `cli.py`, `api.py` |
| Quality and evaluation | 313 default tests + 6 benchmark checks; 10k benchmark tooling; real-world qrels v1–v3 with page-verified ground truth; paired sign tests | `tests/`, `benchmarks/` |

## Engineering challenges solved

1. **Processing 10,000 PDFs without losing work.** The run was interrupted at 6,295 documents. Because every
   stage commits separately and registration skips known files, the resumed run recovered 2 expired leases,
   embedded only the missing vectors and finished with 0 duplicates and 0 failures.
2. **A shutdown hang that would have hit every ingest.** In the first integration run the parent process blocked
   forever in `multiprocessing.Event.set()`: a worker that exited while waiting on the event stayed counted as a
   waiter. Fixed by polling `is_set()` (`worker.watch_shared_stop`), with a regression test that spawns real
   processes.
3. **Words split in half by the PDF engine.** pdfium marks a hyphenated line break with U+FFFE
   (`representa￾tion`). This broke 7,066 words in 25 of 26 real PDFs (36 % of chunks). `normalize_text`
   re-joins them; full-text Recall@10 rose from 0.684 to 0.711 and vector Recall@10 from 0.816 to 0.842.
4. **Memory blow-up on long documents.** Real documents raised one worker to 5.1 GB. Embedding batch 16 instead
   of 64 cut peak worker memory to 1.7 GB and was ~10 % faster (894 s vs 995 s for the same 28 PDFs).
5. **Full-text search failing on natural questions.** `websearch_to_tsquery` requires every word; long
   questions often match nothing. The `all_else_coverage` strategy ranks partial matches by how many distinct
   query terms they contain, safely (each lexeme is a bound parameter). Full-text MRR@10 0.578 → 0.733
   (12 better / 2 worse on 38 questions, p = 0.013) with the synthetic benchmark unchanged; a variant that
   regressed the synthetic run (Recall@1 1.00 → 0.19) was rejected.
6. **Garbled text layers in old scans.** Some archive PDFs carry an OCR layer that is mostly noise. A score —
   the share of words found in the embedding model's own vocabulary — flags such pages; they are re-OCR'd and
   replaced only if the new text scores at least 0.1 higher. 17 pages were replaced, all in archive scans,
   none in born-digital documents.
7. **Exact identifiers vs semantic similarity.** On the 10k corpus vector-only Recall@10 was 0.04 because the
   queries are made-up codes; a 300-PDF pilot showed hybrid Recall@1 of only 0.59 due to RRF score ties. A
   tie-break that prefers full-text matches raised it to 1.00.
8. **Ground truth that is not biased by the system.** All 157 questions and answer pages were fixed before any
   search was run, every answer page was checked against the rendered PDF (crops with highlighted evidence),
   and unanswerable questions were verified by a corpus-wide scan.

## Important architectural decisions

| Decision | Alternatives | Reason |
|---|---|---|
| PostgreSQL as the job queue | Redis + Celery, RabbitMQ | One system to run and back up; `SKIP LOCKED` gives safe concurrent claiming; job state is transactional with the data it describes |
| pgvector in the same database | FAISS, a separate vector DB | Joins between vectors, chunks and documents; one transaction for chunks and embeddings; HNSW is enough at this scale |
| Leases + fencing instead of long-held row locks | Holding `FOR UPDATE` for the whole job | Jobs take seconds to minutes; a stalled worker must never overwrite the work of the worker that took over |
| Processes, not threads, for embedding | fastembed `parallel=` mode, threads | ONNX inference is CPU-bound; fastembed's parallel mode stalled on Windows (measured) |
| Chunks never cross pages | Fixed windows over the whole document | Every result can cite exactly one page |
| SHA-256 content identity | File name / path | Duplicates and renamed files are detected; originals stored by hash |
| Hybrid retrieval with RRF | Vector only, score blending | Rank fusion needs no score calibration and keeps exact-term strength |
| Reranker opt-in | Always on | Confirmed gain (Recall@1 +0.068) but 20–30× latency on CPU |
| Plain SQL migrations with checksums | ORM / Alembic | Full control over indexes and constraints; applied migrations cannot change silently |
| Local-only guard rails | Trusting configuration | The app refuses non-loopback databases, ports 5432–5434 and model downloads unless explicitly allowed |

## Measured results

| Measurement | Result |
|---|---|
| 10k synthetic ingestion | 10,000/10,000 completed, 0 failed; 24,122 pages, 45,830 chunks and embeddings; 2.46 PDFs/s, 11.25 chunks/s on AC (2 × 8 threads) |
| 10k database size | 342.7 MB including HNSW (89.5 MB) and GIN (15.2 MB) indexes |
| 10k search (300 queries per mode) | hybrid Recall@1 1.00, MRR@10 1.00, p50 28.5 ms / p95 40.8 ms |
| Real-world ingestion | 28/28 documents completed (26 PDFs + 2 image-only extracts), 0 failed, duplicate merged |
| Real-world retrieval (147 answerable questions) | hybrid Recall@1 0.585, Recall@5 0.816, Recall@10 0.891, MRR@10 0.687; p50 71 ms / p95 187 ms |
| With reranker | Recall@1 0.653, Recall@5 0.878, Recall@10 0.932, MRR@10 0.739; p50 2,118 ms / p95 3,024 ms |
| Resource cost of reranker | peak working set ~250 MB → ~1.3 GB; model load +0.15 s |
| Tests | 313 passed by default (0 failed, 0 skipped) + 6 benchmark checks |

Hardware: Intel Core Ultra 9 185H, 32 GB RAM, Windows 11, PostgreSQL 17 in WSL2. The 10k corpus is synthetic;
these are measurements on one laptop, not production guarantees.

## What makes it technically interesting

* **The whole RAG retrieval stack in one database.** Metadata, full-text index, vector index and job queue live
  in PostgreSQL, so ingestion state and search data are consistent by construction.
* **Failure is designed in, not bolted on.** Every write is fenced on job ownership; partial work survives
  crashes; retries never recompute finished embeddings; bad PDFs fail fast with a reason code.
* **Decisions backed by evaluation.** Each retrieval change was measured on a fixed, page-verified question set
  with paired significance tests, and changes that did not hold up (vector weighting, one coverage variant, a
  second reranker model) were not adopted.
* **Honest trade-offs.** The reranker is better and is still not the default, because the latency cost was
  measured too.
* **Traceability.** Results carry page numbers and character offsets into the stored page text, so an answer can
  always be checked against its source.
