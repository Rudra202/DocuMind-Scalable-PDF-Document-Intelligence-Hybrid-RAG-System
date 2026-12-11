# PROJECT_PROGRESS.md — Scalable PDF Extraction & Retrieval System

_Last updated: 2026-12-11_

## 1. Current Position

| Item | Value |
|---|---|
| Current phase | Implementation (mentor-aligned MVP, 14–24 h deadline) |
| Last completed | **Batch B1 — Foundation (extraction, chunking, embeddings)** ✅ verified |
| Next | B0 (WSL2 + Docker + pgvector on 5435) — **awaiting approval**; then B2 |
| Overall completion | ~20% |

Batches: B0 infra · **B1 foundation ✅** · B2 schema + ingestion + job queue · B3 search + API · B4 OCR · B5 datasets + benchmarks · B6 results write-up.

## 2. Problem Statement (mentor — primary scope, do not expand)

> "Work on multiple PDFs. Extract their content and save it inside a database or vector database in a structured way so that we can query and retrieve it efficiently. Design the solution so that it remains scalable as the data grows to multiple thousands of documents."

- **Target now:** 10,000 PDFs (capacity test). **Later:** architecture ready for 100,000+ — not claimed until benchmarked.
- Priorities: ingestion → real extraction → structured storage → real local embeddings → search (FTS, vector, hybrid, Top-K) → end-to-end validation → 10k capacity test.
- Every result must return document identity, page number and text.
- LLM / chatbot answer generation is an **optional extension** only.
- Constraints: zero spending, local-first, confidential PDFs stay local, existing PostgreSQL on 5432–5434 untouched, our DB on 5435, no ForgeOS PDF, licences verified, no installs/changes without approval.

## 3. Completed Work

### Task 0.1 — Inspect the Environment ✅ (details in §4)
Workspace, tools, hardware, conflicts and missing requirements inspected. Read-only.

### Task 0.2 — Understand the Problem — superseded
Learning sequence replaced by the mentor problem statement (2026-12-11). Subtask 0.2.1 (what RAG is) was explained; its understanding questions were not answered. Concepts are now explained briefly as each batch is built.

### Batch B1 — Foundation ✅ (2026-12-11)
| Item | Result |
|---|---|
| Git | `git init -b main` (no commits yet) |
| Virtual env | `.venv` with Python 3.12.10 |
| Licences | All 42 packages checked before install (§6). No copyleft code in the Windows binaries. |
| Code | config, hashing, extraction, chunking, embeddings (§8) |
| Tests | **26/26 passed** (§9) |
| Real-PDF pipeline | Public arXiv paper (15 pages): extract → chunk → embed → correct pages retrieved (§9) |
| Embedding model | `BAAI/bge-small-en-v1.5` (fastembed source: `Qdrant/bge-small-en-v1.5-onnx-Q`, quantized ONNX, 65 MB in `models/`) |

## 4. Environment Findings (Task 0.1)

| Item | Value | Impact |
|---|---|---|
| CPU | Intel Core Ultra 9 185H, 16 cores / 22 threads | ~108 GFLOPS measured (numpy, on battery) |
| RAM | 31.4 GB | Ample |
| GPU | Intel Arc integrated, no NVIDIA/CUDA | Embeddings run on CPU (possible OpenVINO option, §12) |
| Disk | C: ~226 GB free, D: ~597 GB free | Fine |
| Python / git / Node | 3.12.10 / 2.56.0 / v24.21.0 | |
| WSL / Docker | **Not installed** | Blocks B2+ (pgvector) |
| Tesseract | Not installed | Blocks B4 |
| MSVC build tools | Not installed | Wheel-only packages locally |
| Windows long paths | Disabled | Keep paths short |
| Windows symlinks | Not available (no Developer Mode) | HF model cache stores copies; harmless warning |
| Power | Laptop on battery, "Best power efficiency" overlay | Slows CPU-heavy work; benchmarks should run on AC |

**Existing services — DO NOT TOUCH:** PostgreSQL 19 (5432), 14 (5433), 15 (5434).

**Port plan:** PostgreSQL + pgvector **5435** · FastAPI 8000. (Redis/MinIO/Flower/Ollama/Next.js ports no longer needed for the MVP.)

## 5. Architecture Decisions

| # | Decision | Status |
|---|---|---|
| AD-01 | Dedicated project folder, own venv and git repo | Active |
| AD-02 | ~~1,000 PDFs first~~ → **10,000 PDFs** initial target; design for 100k+, claim only what is benchmarked | **Revised 2026-12-11** (mentor scope) |
| AD-03 | Pipeline steps are plain functions taking `document_id`; workers only call them | Active |
| AD-04 | Async ingestion: upload returns `202` + `job_id` | Active |
| AD-05 | ~~Redis + Celery + object storage after Phase 1~~ → **removed from MVP** | **Revised** — replaced by AD-20, AD-23 |
| AD-06 | ~~Docker for Postgres, Redis, storage and Linux workers~~ → **Docker Engine in WSL2 only for PostgreSQL + pgvector**; app and workers run on Windows | **Revised** |
| AD-07 | Own PostgreSQL + pgvector on 5435; existing services untouched | Active |
| AD-08 | All settings via environment variables (`DOCINTEL_*`) | Active, implemented |
| AD-09 | Zero-cost, local only; no paid providers | Active |
| AD-10 | Fake embeddings **only** for large-scale performance simulation; real embeddings for all quality tests | Active, implemented (`FakeEmbedder`, `is_real=False`) |
| AD-11 | Actual and simulated results reported separately | Active |
| AD-12 | Storage, extraction, embedding, search behind replaceable interfaces | Active |
| AD-13 | SHA-256 dedup, idempotent processing, retries with backoff, batching | Active (hashing done) |
| AD-14 | Embeddings record model name + dimensions | Active, implemented |
| AD-15 | Confidential PDFs never leave the machine without authorization | Active |
| AD-16 | PDFs, data, models, `.env` git-ignored from the start | Active, verified |
| AD-17 | `ForgeOS_Project_Overview.pdf` not used | Active |
| AD-18 | ~~Unstructured in Linux worker container~~ → **removed**; OCR via Tesseract | **Revised** |
| AD-19 | Only wheel-installable packages locally | Active |
| AD-20 | **Job queue in PostgreSQL** (`ingestion_jobs`, `SELECT … FOR UPDATE SKIP LOCKED`, retry count, status, error tracking) | **New** (approved) |
| AD-21 | **pypdfium2** for extraction and page rendering (not PyMuPDF/AGPL) | **New** (approved, licences verified) |
| AD-22 | **Chunks never cross page boundaries**: each chunk cites exactly one page. Defaults: 1,000 chars, 150 overlap, cut at paragraph > line > sentence > word | **New** (implementation choice, B1) |
| AD-23 | Original PDFs stored on local disk under their SHA-256, behind a storage interface | **New** (approved) |
| AD-24 | bge query prefix ("Represent this sentence for searching relevant passages: ") added to **queries only**, configurable | **New** (per model card; fastembed doesn't add it) |
| AD-25 | Testing: 20–50 real public PDFs for function/quality (real embeddings); 10,000 synthetic PDFs for capacity | **New** (approved) |
| AD-26 | Plain SQL schema + psycopg 3 (no ORM / Alembic) for the MVP | **New** (approved with plan) |

## 6. Dependencies

### Installed (project `.venv`, exact versions)
| Package | Version | Licence |
|---|---|---|
| pypdfium2 | 5.15.2 | BSD-3-Clause / Apache-2.0; bundled PDFium build licences all permissive. GPL text appears only for ICU build scripts (Autoconf exception) and a Linux-musl runtime **not** in the Windows wheel |
| pydantic-settings | 2.16.4 | MIT |
| fastembed | 0.9.1 | Apache-2.0 |
| reportlab (dev) | 5.1.3 | BSD |
| pytest (dev) | 9.2.0 | MIT |

Transitive (37): onnxruntime 1.32.0 (MIT), numpy 2.5.5 (BSD/MIT/Zlib/CC0), tokenizers (Apache-2.0), huggingface_hub (Apache-2.0), py_rust_stemmers 0.1.8 (MIT — verified from wheel LICENSE), pillow (MIT-CMU), certifi (MPL-2.0), tqdm (MPL-2.0 AND MIT), pydantic (MIT), others MIT/BSD/Apache/PSF. **No GPL/AGPL.** `pip check`: no broken requirements.

### Models
| Model | Size | Licence |
|---|---|---|
| BAAI/bge-small-en-v1.5 via `Qdrant/bge-small-en-v1.5-onnx-Q` | 65 MB, 384 dims, 512-token limit | MIT per fastembed registry; converted repo ships no licence file → see W-5 |

### Planned (each needs approval)
| Item | Batch | Licence |
|---|---|---|
| WSL2 + Ubuntu, Docker Engine + Compose, `pgvector/pgvector` image | B0 | Free / Apache-2.0 / PostgreSQL |
| psycopg 3 (binary), pgvector-python | B2 | LGPL-3.0 (psycopg — library use is fine; verify) / MIT |
| FastAPI, Uvicorn, python-multipart, httpx | B3 | MIT/BSD |
| Tesseract (Windows installer) + pytesseract | B4 | Apache-2.0 |

## 7. Licence & Cost Warnings

| # | Warning | Status |
|---|---|---|
| W-1 | PyMuPDF is AGPL-3.0 | **Resolved** — not used (AD-21) |
| W-2 | MinIO community edition changes | **Not applicable** — MinIO removed (AD-23) |
| W-3 | Eval libraries default to paid OpenAI judges; Unstructured sells hosted API | Still relevant: own evaluation script, local only |
| W-4 | Docker Desktop paid for larger companies | Active — use Docker Engine in WSL2 |
| W-5 | Quantized model conversion `Qdrant/bge-small-en-v1.5-onnx-Q` has no licence file; original BAAI model is MIT | **Open** — confirm on the Hugging Face model card |
| W-6 | psycopg 3 is LGPL-3.0 | Check at B2 (normally fine for unmodified library use) |

## 8. Files Created / Modified

| File | Action | Purpose |
|---|---|---|
| `PROJECT_PROGRESS.md` | Created, updated after B1 | Progress tracking |
| `.gitignore` | Created (B1) | Excludes data, PDFs, models, `.env`, venv |
| `.env.example` | Created (B1) | Documented settings, no secrets |
| `pyproject.toml` | Created (B1) | Pinned deps, pytest config (`pythonpath = src`) |
| `src/docintel/config.py` | Created (B1) | Settings + validation |
| `src/docintel/hashing.py` | Created (B1) | Streaming SHA-256 |
| `src/docintel/extraction.py` | Created (B1) | PDF validation, per-page text, metadata, OCR flag, NUL removal |
| `src/docintel/chunking.py` | Created (B1) | Page-aware overlapping chunks with offsets |
| `src/docintel/embeddings.py` | Created (B1) | Real (fastembed) + fake embedders |
| `tests/conftest.py`, `tests/test_*.py` (5 files) | Created (B1) | 26 tests; test PDFs generated on the fly |

## 9. Tests Performed

### B1 unit tests — actual results
`pytest -v`: **26 passed** in 14.0 s (12.9 s = first model load). Offline subset (`-m "not model"`): 23 passed in 1.5 s.
- hashing (3): identical bytes → same hash; 1 byte differs → different; >1 MB file matches hashlib.
- extraction (9): text on correct page; Title/Author metadata; blank page flagged for OCR; corrupt, non-PDF, empty, missing, oversize files rejected; NUL/whitespace normalised.
- chunking (10): size limit; offsets map back to page text; overlap; full coverage; never crosses pages; empty page → no chunk; sentence boundaries; deterministic; no-space text terminates; invalid params rejected.
- embeddings (3): 384-dim float32; meaning test (late-delivery query closer to penalty clause than canteen text); fake embedder deterministic and marked fake.
- pipeline (1): generated 3-page contract → best match for "penalty for late delivery" is page 2.

### Real public PDF — actual result (arXiv 1706.03762, kept outside the project)
| Metric | Value |
|---|---|
| Pages / OCR-flagged | 15 / none |
| Characters / chunks | 39,588 / 52 (avg 865, max 999 chars) |
| Timing | hash 0.006 s · extract 0.20 s · chunk <0.001 s · model load 1.4 s · embed 4.3 s |
| Retrieval spot-check | "attention heads" → p.5 ✅ · "BLEU English-to-German" → p.8 ✅ · "optimizer / LR schedule" → p.7 (hardware section; optimizer text is the adjacent chunk) ⚠️ |

### Embedding throughput — actual measurements (on battery, browser running)
| Run | Chunks/s |
|---|---|
| Real-PDF run, batch 64 | 12 |
| Thread/batch sweep (none/8/16 threads × batch 16/64/256) | 8.7 – 14.7 |
| Re-run under heavier background load | 3.6 – 6.3 (incl. 6-process parallel) |

Diagnosis: compute-bound, not a bug. ~1,000-char chunk ≈ 250 tokens × 12 layers ≈ 10+ GFLOP per chunk; CPU measured ~108 GFLOPS → ~10 chunks/s expected. Threads/batch size barely matter.
**Projection (not measured):** 10,000 PDFs × ~40 chunks ≈ 400k chunks → **~9 h at 12 chunks/s**.

## 10. Important Concepts Learned

- **Virtual environment:** isolated, reproducible dependencies.
- **Git history is permanent:** ignore confidential files before the first commit.
- **Synthetic vs real testing:** synthetic data tests capacity, not retrieval quality.
- **Port isolation:** our own DB on 5435 instead of sharing other projects' services.
- **Chunking:** splitting pages into small overlapping pieces so search returns a precise passage; overlap keeps sentences that sit on a cut from being lost.
- **Embedding cost scales with tokens:** a model's speed in "sentences/sec" depends on text length; long chunks are many times slower than short benchmark sentences.
- **Job queue in PostgreSQL (`SKIP LOCKED`):** each worker grabs the next unclaimed job; no two workers get the same one — no Redis needed at this scale.

## 11. Pending Work

1. **B0** — WSL2 + Ubuntu, Docker Engine, pgvector container on 5435 (admin + reboot; approval pending).
2. **B2** — schema (documents, pages, chunks, embeddings, ingestion_jobs) + indexes; ingestion pipeline; job queue + workers + retries; bulk-folder ingest command.
3. **B3** — FTS, vector, hybrid (RRF) search, Top-K, pagination; FastAPI endpoints.
4. **B4** — OCR fallback (Tesseract).
5. **B5** — collect 20–50 public PDFs; generate 10,000 synthetic PDFs; benchmarks; FTS vs vector vs hybrid comparison.
6. **B6** — README with results.

## 12. Open Questions

| # | Question | Needed by |
|---|---|---|
| Q-1 | Which public source for the 20–50 real PDFs (e.g. arXiv, government reports)? | B5 (sooner helps B2 testing) |
| Q-3 | ~~MinIO status~~ | Closed (MinIO removed) |
| Q-4 | Duplicate detection needs the DB → covered by B2 schema | Closed |
| Q-6 | **Embedding throughput for 10k:** choose one or more — (a) re-benchmark on AC power / "Best performance"; (b) keep synthetic PDFs short (fewer chunks); (c) faster model, e.g. all-MiniLM-L6-v2 (6 layers, ~2× faster, lower quality); (d) Intel iGPU via OpenVINO (new dependency); (e) real embeddings for real PDFs + a measured 10k subset, fake embeddings for the full 10k capacity run (allowed by AD-10) | Before B5 |
| Q-7 | Confirm W-5 (licence of the quantized model conversion) | Before any external distribution |
| Q-8 | Commit B1 to git now? | Next step |

## 13. Known Issues

| Issue | Impact | Plan |
|---|---|---|
| WSL2 / Docker not installed | Blocks B2+ | B0, with approval |
| Embedding ~5–15 chunks/s on battery | Full real-embedding 10k run ≈ 9 h+ | Q-6 |
| On battery, power-efficiency mode | Unstable benchmark numbers | Run benchmarks on AC |
| HF cache symlink warning on Windows | Harmless (files copied, not linked) | Ignore or set `HF_HUB_DISABLE_SYMLINKS_WARNING=1` |
| Tesseract not installed | Blocks B4 | Approval at B4 |
| No MSVC build tools | Wheel-only packages locally | AD-19 |
