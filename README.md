# DocuMind — scalable PDF document intelligence and hybrid retrieval

DocuMind turns a folder of PDFs — born-digital or scanned — into a searchable knowledge base **entirely on one
machine**. It extracts text page by page (with local Tesseract OCR for scanned pages), stores pages, chunks and
384-dimensional embeddings in PostgreSQL + pgvector, and answers queries with **hybrid retrieval** (full-text +
vector search fused with Reciprocal Rank Fusion), optionally reranked by a local cross-encoder. Every result
points back to a document, a page and character offsets. No paid or external APIs: PDFs never leave the laptop.

> **Naming:** the project is called DocuMind; its Python package and command-line tool are named `docintel`
> (`python -m docintel …`, settings `DOCINTEL_*`, database `docintel`).

Documentation: [Demo guide](docs/DEMO_GUIDE.md) · [Project showcase](docs/PROJECT_SHOWCASE.md) ·
[Codebase walkthrough](docs/CODEBASE_WALKTHROUGH.md) · [Architecture](docs/ARCHITECTURE.md) · [API](docs/API.md) ·
[Database](docs/DATABASE.md) · [Ingestion](docs/INGESTION.md) · [10k benchmark](docs/BENCHMARK_RESULTS.md) ·
[Real-world validation](docs/REALWORLD_VALIDATION.md) · [Interview preparation](docs/INTERVIEW_PREPARATION.md) ·
progress log: [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md)

## Problem statement

Organisations keep knowledge in large PDF collections: reports, papers, forms, standards, old scans. Finding
"the page that says X" means opening files one by one. Cloud RAG services solve search but require uploading
documents and paying per call, which is not acceptable for private material. The goal of this project:
**ingest thousands of PDFs reliably on a laptop, keep exact page-level provenance, and retrieve the right page
for both keyword and natural-language questions — locally, and with measured (not assumed) quality.**

## Key features

* **Robust ingestion** — recursive discovery, header/size validation, streamed SHA-256 identity (duplicates
  stored once), content-addressed copy of each original, resumable bulk registration (known files are not
  re-hashed).
* **Reliable processing** — PostgreSQL job queue (`FOR UPDATE SKIP LOCKED`), leases with fencing, retries with
  exponential backoff, recovery of crashed workers, graceful shutdown; multi-process workers.
* **Text extraction + OCR fallback** — pypdfium2 per-page text; pages with too little text, or with a garbled
  text layer, are OCR'd with Tesseract (local or in WSL); soft-hyphen repair.
* **Page-aware chunking** — 1,000-character chunks with 150 overlap that never cross a page, each with exact
  offsets into its page.
* **Local embeddings** — fastembed (ONNX) `BAAI/bge-small-en-v1.5`, 384 dimensions, CPU only, batch 16.
* **Hybrid retrieval** — PostgreSQL full-text (`tsvector` + GIN) and pgvector cosine search (HNSW), fused with
  Reciprocal Rank Fusion; optional local cross-encoder reranking (off by default).
* **Interfaces** — CLI (`python -m docintel …`), a FastAPI HTTP API on 127.0.0.1 (`/health`, `/search`,
  document library, upload and original-PDF endpoints) and a **local web application** (Next.js): dashboard,
  drag-and-drop PDF upload with real processing status, document library, and search results that open the
  original PDF at the matching page ([docs/FRONTEND.md](docs/FRONTEND.md)).
* **Measured** — 10,000-PDF synthetic benchmark, 157-question hand-judged real-world evaluation, 313 automated
  tests (+6 benchmark checks).

## Architecture

```mermaid
flowchart LR
    subgraph Ingestion
        A[PDF folder] --> B[register<br/>validate · SHA-256 · dedupe<br/>copy original]
        B -->|documents +<br/>ingestion_jobs| DB[(PostgreSQL 17<br/>+ pgvector 0.8.7<br/>127.0.0.1:5435)]
        DB -->|claim job<br/>FOR UPDATE SKIP LOCKED| W[worker processes<br/>2 × 8 ONNX threads]
        W --> X[pypdfium2<br/>page text]
        X -->|little / garbled text| O[Tesseract OCR]
        X --> C[page-bound chunks]
        O --> C
        C --> E[fastembed<br/>bge-small-en-v1.5<br/>384-d]
        E -->|pages · chunks · embeddings| DB
    end
    subgraph Retrieval
        Q[query<br/>CLI or FastAPI] --> F[full-text<br/>websearch_to_tsquery<br/>GIN]
        Q --> V[embed query<br/>cosine · HNSW]
        F --> R[Reciprocal Rank Fusion<br/>k = 60]
        V --> R
        R -->|optional| K[cross-encoder<br/>rerank top 30]
        R --> OUT[top-k results<br/>document · page · offsets]
        K --> OUT
    end
    DB -.-> F
    DB -.-> V
```

## Technology stack

| Layer | Choice | Why |
|---|---|---|
| Language | Python 3.12 | Ecosystem for PDF, ML and web |
| PDF text | pypdfium2 5.15.2 (PDFium) | Fast, accurate, permissive licence (BSD/Apache) |
| OCR | Tesseract (native or in WSL Ubuntu) | Local, free, Apache-2.0 |
| Embeddings | fastembed 0.9.1 (ONNX Runtime), `BAAI/bge-small-en-v1.5` | Small (65 MB), CPU-friendly, 384-d |
| Reranker (optional) | fastembed `TextCrossEncoder`, `Xenova/ms-marco-MiniLM-L-6-v2` | Local cross-encoder, no new dependency |
| Database | PostgreSQL 17 + pgvector 0.8.7 (Docker Engine in WSL Ubuntu) | One store for metadata, full-text, vectors and the job queue |
| DB driver | psycopg 3.3 + psycopg-pool | Server-side parameters, `COPY`, connection pool for the API |
| API | FastAPI 0.167 + uvicorn | Typed request validation, OpenAPI docs |
| Config | pydantic-settings | `DOCINTEL_*` variables / `.env`, validated at start-up |
| Tests | pytest 9.2, reportlab (test PDFs), httpx (API client) | Unit, integration, OCR, model and benchmark suites |

## Ingestion workflow

1. **Discover** `*.pdf` recursively and lazily (`registration.discover_pdfs`).
2. **Skip known files** whose path, size and modification time are already recorded (resume without re-hashing).
3. **Validate** (exists, non-empty, size limit, `%PDF-` header) and **hash** with streamed SHA-256.
4. **Copy** the original to `data/originals/<sha[0:2]>/<sha>.pdf` (atomic, verified).
5. **Register** in batches of 200 in one transaction each: `documents` row (`ON CONFLICT (sha256)` = duplicate),
   `document_sources` row (every path seen), one queued `ingestion_jobs` row per new document.
6. **Workers claim** jobs with `FOR UPDATE SKIP LOCKED` and a 30-minute lease.
7. **Extract** each page with pypdfium2; pages with < 20 characters, or whose words are mostly not real words
   (quality score < 0.6), are rendered at 300 dpi and OCR'd; OCR text replaces garbled text only if clearly better.
8. **Chunk** each page (1,000 characters, 150 overlap, cut at paragraph/line/sentence/word boundaries).
9. **Store** pages and chunks in one transaction; **embed** missing chunks 256 per transaction (resumable).
10. **Complete**: document `completed` and job `succeeded` in one transaction. Bad PDFs fail permanently with a
    reason code; other errors retry with backoff (3 attempts).

Details: [docs/INGESTION.md](docs/INGESTION.md).

## Retrieval workflow

1. **Validate** the query (non-empty, ≤ 1,000 characters, `top_k` 1–50) — Pydantic in the API, `normalize_query`
   in `SearchService`.
2. **Embed** the query (bge query instruction prefix) — skipped for `mode=fts`.
3. **Full-text candidates**: `websearch_to_tsquery('english', q)` against the GIN-indexed `chunks.tsv`, ranked
   by `ts_rank_cd`; if no chunk contains all terms, chunks are ranked by how many query terms they contain.
4. **Vector candidates**: cosine distance `<=>` over the HNSW index, same model only.
5. **Fuse** with Reciprocal Rank Fusion: `score = Σ 1 / (60 + rank)`; ties prefer the full-text match.
6. **Optional rerank**: a cross-encoder scores (query, chunk) pairs for the top 30 and reorders them.
7. **Return** top-k with document id/uid, SHA-256, filename, path, page number, chunk offsets, text, every
   retriever's rank and score, and per-stage timings.

Only `completed` documents with a current source path are searchable.

## Database design

```mermaid
erDiagram
    documents ||--o{ document_sources : "seen at paths"
    documents ||--o{ pages : has
    documents ||--o{ ingestion_jobs : "processed by"
    pages ||--o{ chunks : "split into"
    chunks ||--o{ embeddings : "one per model"
    documents {
        bigint id PK
        uuid document_uid UK
        char64 sha256 UK
        text status
        text ocr_status
        int page_count
    }
    document_sources {
        bigint id PK
        bigint document_id FK
        text source_path
        timestamptz superseded_at
    }
    pages {
        bigint id PK
        bigint document_id FK
        int page_number
        text text
        text status
    }
    chunks {
        bigint id PK
        char64 chunk_key UK
        bigint page_id FK
        int page_number
        int char_start
        int char_end
        tsvector tsv "GIN index"
    }
    embeddings {
        bigint chunk_id PK
        text model_name PK
        vector384 embedding "HNSW cosine"
        bool is_real
    }
    ingestion_jobs {
        bigint id PK
        bigint document_id FK
        text status
        int attempts
        timestamptz lease_expires_at
    }
```

Schema in plain SQL migrations (`src/docintel/migrations/`), applied with checksums under an advisory lock.
A composite foreign key guarantees a chunk's page number agrees with its page; a partial unique index allows at
most one live job per document. Details: [docs/DATABASE.md](docs/DATABASE.md).

## API examples

```powershell
python -m docintel serve                                   # http://127.0.0.1:8000/docs
Invoke-RestMethod http://127.0.0.1:8000/health
$body = @{ query = "What does RAG use as its non-parametric memory?"; top_k = 3 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/search -ContentType "application/json" -Body $body
Invoke-RestMethod "http://127.0.0.1:8000/search?q=attention%20heads&top_k=5&mode=fts"
Invoke-RestMethod "http://127.0.0.1:8000/search?q=attention%20heads&top_k=5&rerank=true"
```

Response (shortened):

```json
{
  "query": "What does RAG use as its non-parametric memory?", "mode": "hybrid", "top_k": 3, "fts_match": "all_terms",
  "results": [
    {"rank": 1, "document_id": 1, "filename": "arxiv_2005.11401_rag.pdf", "page_number": 7, "chunk_index": 36,
     "char_start": 3233, "char_end": 4149, "text": "…", "rrf_score": 0.0315, "fts_rank": 2, "vector_rank": 5,
     "vector_similarity": 0.73, "rerank_score": null, "rank_before_rerank": null}
  ],
  "timings_ms": {"embed_ms": 11.28, "fts_ms": 3.3, "vector_ms": 4.3, "fetch_ms": 1.56, "total_ms": 20.65},
  "reranked": false, "warnings": []
}
```

Web-app endpoints (B11): `POST /documents/upload?filename=x.pdf` (raw `application/pdf` body; 201 queued,
200 duplicate, 400/413/415 rejected), `GET /documents`, `GET /documents/batch?ids=`, `GET /documents/{id}`,
`GET /documents/{id}/file[?download=true]` (Range supported; open at a page with `#page=N`), `GET /stats`.

Status codes: 200 OK · 422 invalid request · 503 database or (for `mode=vector`) embedding model unavailable ·
500 database error (with a reference id; no SQL or stack trace is returned). Full reference: [docs/API.md](docs/API.md).

## Installation and local setup (Windows, PowerShell)

```powershell
git clone https://github.com/Rudra202/DocuMind-Scalable-PDF-Document-Intelligence-Hybrid-RAG-System.git
cd DocuMind-Scalable-PDF-Document-Intelligence-Hybrid-RAG-System
py -3.12 -m venv .venv                       # once
.\.venv\Scripts\Activate.ps1
python -m pip install pypdfium2==5.15.2 pydantic-settings==2.16.4 fastembed==0.9.1 "psycopg[binary]==3.3.10" `
    psycopg-pool==3.3.4 fastapi==0.167.0 uvicorn==0.56.0 pytest==9.2.0 reportlab==5.1.3 httpx==0.29.0
$env:PYTHONPATH = "src"                      # no packaging step: code is imported from src/
Copy-Item .env.example .env                  # then set DOCINTEL_DB_PASSWORD (long random value)
```

> **Runtime:** standalone Docker Engine inside WSL Ubuntu-24.04 (not Docker Desktop, licence W-4).
> In PowerShell first define `function dk { wsl -d Ubuntu-24.04 -u root --cd "$PWD" -- docker @args }`
> (run it from the project root: `$PWD` becomes the folder Docker Compose works in)
> and keep Ubuntu running while the database is in use (see docs/RUNBOOK_INTEGRATION.md, step 0).
> Never use the Windows `docker` command for this project: it is Docker Desktop's CLI.

```powershell
dk compose up -d                  # PostgreSQL 17 + pgvector 0.8.7 on 127.0.0.1:5435 only
dk compose ps                     # wait for "healthy"
python -m docintel migrate up         # create / update the schema
python -m docintel check              # verifies pgvector, migrations, vector(384); exit 0 = OK
```

Models are downloaded once into `models/` (run one command with `DOCINTEL_LOCAL_ONLY=false`, see
[docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md)); afterwards everything runs offline. OCR needs Tesseract
(`wsl -d Ubuntu-24.04 -u root -- apt-get install -y tesseract-ocr`).

Ports 5432–5434 belong to other projects; the app refuses to connect to them.

### Web application (B11)

Needs Node.js 20+ and pnpm via Corepack (`corepack enable --install-directory "$env:APPDATA\npm" pnpm`, once).
Three terminals from the project root, database running. Use the venv's Python: the global `python` lacks the
project packages (`No module named 'psycopg'`).

```powershell
$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m docintel serve    # 1. API    → http://127.0.0.1:8000
$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m docintel worker   # 2. worker (--profile light for 1 process)
cd frontend; pnpm install --frozen-lockfile; pnpm dev                     # 3. UI     → http://localhost:3000
```

`frontend/.env.example` holds the only frontend setting, `NEXT_PUBLIC_API_BASE_URL` (default
`http://127.0.0.1:8000`); copy it to `frontend/.env.local` only to change it. Backend settings
`DOCINTEL_API_CORS_ORIGINS` and `DOCINTEL_UPLOAD_MAX_SIZE_MB` are in `.env.example`. Details, upload and status
lifecycle, and page navigation: [docs/FRONTEND.md](docs/FRONTEND.md).

## Everyday use

| Task | Command |
|---|---|
| Ingest a folder (register + process until done) | `python -m docintel ingest D:\pdfs` |
| … gentler on a laptop in use | `python -m docintel ingest D:\pdfs --profile light` |
| … only the first N files | `python -m docintel ingest D:\pdfs --limit 500` |
| Only register / queue | `python -m docintel register D:\pdfs` |
| Run workers that keep polling | `python -m docintel worker` (Ctrl+C stops gracefully) |
| Search from the terminal | `python -m docintel search "attention heads" --top-k 5` (`--mode fts\|vector`, `--json`, `--rerank`) |
| Run the search API | `python -m docintel serve` → http://127.0.0.1:8000/docs (see docs/API.md) |
| Web app (API + worker running) | `cd frontend; pnpm start` → http://localhost:3000 (see docs/FRONTEND.md) |
| Counts | `python -m docintel status` |
| Failed jobs and why | `python -m docintel failed` |
| Retry failed jobs | `python -m docintel retry-failed [--job-id N]` |
| Re-extract a document | `python -m docintel reprocess --document-id N` |
| Stop / start the database | `dk compose stop` / `dk compose start` |

Interrupted? Run the same `ingest` command again: known files are skipped without
re-hashing, queued jobs continue, jobs of a crashed worker are recovered when their lease expires.

## Benchmark results — 10,000 PDFs (synthetic corpus, one laptop, 2026-12-12)

| | |
|---|---|
| Ingestion | **10,000 / 10,000 PDFs completed, 0 failed** — 24,122 pages, 45,830 chunks, 45,830 real 384-d embeddings; 50/50 scanned PDFs (125 pages) OCR'd |
| Speed (AC power, 2 × 8 threads) | **2.46 PDFs/s · 11.25 chunks/s**; 4,709 s processing in total (one interruption, resumed without loss); battery ≈ 1.8× slower |
| Database | 342.7 MB for 10k PDFs incl. HNSW + GIN indexes |
| Search (300 queries/mode, right page required) | hybrid Recall@1 **1.00**, MRR@10 **1.00**, p50 **28.5 ms** / p95 **40.8 ms**; full-text p50 2.8 ms; vector-only Recall@10 0.04 on this identifier-heavy corpus |

Intel Core Ultra 9 185H, 32 GB RAM, Windows 11 + PostgreSQL in WSL2. These are synthetic, short, clean
documents — not a production guarantee, and 100k+ is **not** tested. Method, AC-vs-battery,
resources, limitations and how to reproduce: [docs/BENCHMARK_RESULTS.md](docs/BENCHMARK_RESULTS.md).

## Real-world evaluation (26 public PDFs, 157 hand-judged questions, 2026-12-12)

Research papers, NIST/NASA reports (up to 492 pages), IRS forms and tables, legal text, an RFC and 1940s–50s NACA
scans: **28/28 documents ingested, 0 failed**, duplicate merged. 157 questions (147 answerable, 10 unanswerable),
each answer page verified against the rendered PDF before any search was run. A hit requires the right document
**and** a relevant page.

| Mode (147 answerable questions) | Recall@1 | Recall@5 | Recall@10 | MRR@10 | p50 | p95 |
|---|---|---|---|---|---|---|
| Full-text | 0.565 | 0.769 | 0.809 | 0.656 | 36 ms | 128 ms |
| Vector | 0.537 | 0.755 | 0.864 | 0.633 | 31 ms | 38 ms |
| **Hybrid (default)** | **0.585** | **0.816** | **0.891** | **0.687** | **71 ms** | **187 ms** |
| Hybrid + reranker (opt-in) | 0.653 | 0.878 | 0.932 | 0.739 | 2,118 ms | 3,024 ms |

The right **document** is ranked first for 96 % of questions; the right **page** for 59 % (65 % with reranking).
Fixed along the way: words split by PDF soft-hyphen markers, embedding memory on long documents, full-text
matching for natural questions, and re-OCR of garbled scan text layers.
Details and per-category results: [docs/REALWORLD_VALIDATION.md](docs/REALWORLD_VALIDATION.md).

## Performance trade-offs

| Decision | Gain | Cost | Choice |
|---|---|---|---|
| Cross-encoder reranking | Recall@1 0.585 → 0.653, MRR@10 0.687 → 0.739 (35 better / 19 worse, p = 0.04) | p50 71 ms → 2,118 ms (1,458 ms with 8 threads); peak RAM ~250 MB → ~1.3 GB | **Opt-in** |
| Embedding batch 16 vs 64 | Peak worker RAM 1.7 GB vs 5.1 GB; ~10 % faster (894 s vs 995 s on 28 real PDFs) | none measured | **16** |
| 2 processes × 8 threads vs 1 × 8 | 14.8 vs 12.2 chunks/s (embedding benchmark) | CPU ~64 % vs ~40 % | `performance` default, `light` for a laptop in use |
| Hybrid vs single retriever | Robust on both identifiers and paraphrases | Two queries + fusion (~2× full-text latency) | **Hybrid** |
| HNSW vs exact vector scan | Index search stays fast as data grows | Approximate; slower inserts; 89.5 MB at 45,830 vectors | **HNSW** (m = 16, ef_construction = 64) |
| Quality-based re-OCR | 17 garbled scan pages replaced on the real corpus | OCR time on flagged pages only (0 flagged on the 10k corpus) | **On** (threshold 0.6) |

## Environment variables

All settings are `DOCINTEL_*` variables, read from the environment or `.env`; every one is
listed with its default in [.env.example](.env.example) and `src/docintel/config.py`.
The most important: `DOCINTEL_DB_PASSWORD` (required), `DOCINTEL_WORKER_PROFILE`
(`performance` = 2 processes × 8 threads, `light` = 1 × 8, `custom`), `DOCINTEL_LOCAL_ONLY`
(default `true`: database must be local, model never downloaded), `DOCINTEL_EMBEDDER`
(`fastembed`; `fake` is for capacity simulations only and is flagged `is_real = false`),
`DOCINTEL_SEARCH_RERANK` (default `false`; the reranker model must be in `models/` — download it once with
`DOCINTEL_LOCAL_ONLY=false`), `DOCINTEL_API_CORS_ORIGINS` (web-app origins, default `http://localhost:3000,http://127.0.0.1:3000`)
and `DOCINTEL_UPLOAD_MAX_SIZE_MB` (default 100). The frontend reads only `NEXT_PUBLIC_API_BASE_URL`.

## Testing

```powershell
python -m pytest                       # default suite (benchmark checks are opt-in, see below)
python -m pytest -m "not integration"  # offline only (no database needed)
python -m pytest -m integration -rs    # database tests (separate database docintel_test)
python -m pytest -m benchmark -rs      # read-only checks of the 10k benchmark database (opt-in)
```

Frontend (in `frontend/`): `pnpm typecheck`, `pnpm lint`, `pnpm test` (Vitest), `pnpm build`, or all with `pnpm check`.

Latest run (2026-12-13, B11): backend **360 passed, 0 failed, 0 skipped** (+6 benchmark checks deselected by
default); frontend 28 tests passed (incl. sidebar navigation), typecheck, lint and production build clean; browser end-to-end run (upload →
worker → library → search → open at page → download) passed in Microsoft Edge.

Previous run (2026-12-12, B10): **313 passed, 0 failed, 0 skipped** by default (offline units plus database, OCR,
real-model, reranker and API end-to-end tests, incl. a real arXiv PDF regression) in 40 s, plus **6 benchmark
checks passed**.

Integration tests run in their own database `docintel_test` on the project server and are
reported as **SKIPPED with reason "BLOCKED"** when the database is not reachable — never as passed.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `configuration error: DOCINTEL_DB_PASSWORD is not set` | Create `.env` from `.env.example`. |
| `port 5433 belongs to another project's PostgreSQL` | `.env` points at the wrong port; use 5435. |
| `connection refused` on 5435 | `dk compose up -d`, then `dk compose ps` until healthy. |
| Password changed in `.env` but login fails | The password is set only when the volume is first created; change it with `ALTER USER` (docs/DATABASE.md). |
| Scanned pages stay `ocr_required` | No Tesseract found: install it in WSL (`wsl -d Ubuntu-24.04 -u root -- apt-get install -y tesseract-ocr`) or set `DOCINTEL_OCR_COMMAND`, then `reprocess`. |
| Model load fails with local-only error | Model not in `models/`. Run once with `DOCINTEL_LOCAL_ONLY=false` (downloads ~65 MB), then switch back. |
| `could not resize shared memory segment` during index build | `shm_size` in docker-compose.yml too small. |
| Jobs stay `running` after a crash | They are recovered automatically after `DOCINTEL_JOB_LEASE_S` (30 min). |
| `connection refused` after a while, Ubuntu shows `Stopped` | WSL shuts an idle VM down. Keep a WSL session open during long runs, e.g. `wsl -d Ubuntu-24.04 -u root -- sleep infinity`. |
| Ingestion suddenly ~2× slower | Laptop on battery (CPU throttled). Benchmark on AC power. |
| Web app: "Cannot reach the DocuMind API" | Start `python -m docintel serve`; if the UI runs on another origin/port, add it to `DOCINTEL_API_CORS_ORIGINS`. |
| Web app: uploads stay "Queued" | No worker running: `python -m docintel worker` (the Overview shows a warning). |

## Limitations

* Benchmarked on **one laptop**; the 10k run is a **synthetic** corpus of short, clean PDFs. 100k+ documents,
  concurrent users and multi-machine workers are **not tested**. This is not a production deployment.
* Real-world quality: the right page is first for 59 % of questions (hybrid); long, repetitive documents and old
  scans are hardest (scanned Recall@1 0.40). Tables are flattened; chart-only pages are not searchable.
* No answer generation and no abstention: an unanswerable question still returns 10 results.
* The reranker improves ranking but adds ~1.5–2 s per query on CPU.
* The 157 questions were written and judged by one person.
* The API and web app have no authentication; they are safe only because the API binds to 127.0.0.1
  (single-user, local application).
* Full list: "Known limitations" in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Future improvements

* Page-level ranking: rerank shorter passages or aggregate chunk scores per page (the main quality gap).
* An abstention signal (e.g. a validated reranker-score threshold) for questions the corpus cannot answer.
* Grounded answer generation with a local LLM, citing the returned pages.
* Metadata filters (document, date, category) and query-term highlighting.
* A 100k-document benchmark with HNSW build tuning; a `reembed` command for model changes.
* Authentication and a service manager before any shared deployment; a second judge for the evaluation set.
