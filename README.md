# docintel — local PDF extraction and retrieval

Extracts text from many PDFs (with local Tesseract OCR for scanned pages), stores it page by
page in PostgreSQL + pgvector with local
embeddings, and searches it with hybrid retrieval (full-text + vector, fused with RRF) through
a CLI command and a local HTTP API (FastAPI).
Everything runs on this machine: no paid or external APIs, PDFs never leave the laptop.

More detail: [docs/BENCHMARK_RESULTS.md](docs/BENCHMARK_RESULTS.md) · [docs/REALWORLD_VALIDATION.md](docs/REALWORLD_VALIDATION.md) · [docs/API.md](docs/API.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/DATABASE.md](docs/DATABASE.md) ·
[docs/INGESTION.md](docs/INGESTION.md) · progress log: [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md)

## Measured at 10,000 PDFs (synthetic corpus, one laptop, 2026-12-12)

| | |
|---|---|
| Ingestion | **10,000 / 10,000 PDFs completed, 0 failed** — 24,122 pages, 45,830 chunks, 45,830 real 384-d embeddings; 50/50 scanned PDFs (125 pages) OCR'd |
| Speed (AC power, 2 × 8 threads) | **2.46 PDFs/s · 11.25 chunks/s**; 4,709 s processing in total (one interruption, resumed without loss); battery ≈ 1.8× slower |
| Database | 342.7 MB for 10k PDFs incl. HNSW + GIN indexes |
| Search (300 queries/mode, right page required) | hybrid Recall@1 **1.00**, MRR@10 **1.00**, p50 **28.5 ms** / p95 **40.8 ms**; full-text p50 2.8 ms; vector-only Recall@10 0.04 on this identifier-heavy corpus |

Intel Core Ultra 9 185H, 32 GB RAM, Windows 11 + PostgreSQL in WSL2. These are synthetic, short, clean
documents — not a production guarantee, and 100k+ is **not** tested. Method, AC-vs-battery,
resources, limitations and how to reproduce: [docs/BENCHMARK_RESULTS.md](docs/BENCHMARK_RESULTS.md).

## Real-world check (26 public PDFs, 157 hand-judged questions, 2026-12-12)

Research papers, NIST/NASA reports (up to 492 pages), IRS forms and tables, legal text, an RFC and 1940s NACA
scans: **28/28 documents ingested, 0 failed**, duplicate merged. On 147 answerable judged questions (plus 10
unanswerable), default hybrid search reaches **Recall@1 0.585, Recall@5 0.816, Recall@10 0.891, MRR@10 0.687**,
p50 71 ms / p95 187 ms on AC — much harder than the synthetic corpus. An **opt-in local reranker** (cross-encoder,
`--rerank` / `"rerank": true`) raises this to 0.653 / 0.878 / 0.932 / 0.739 (confirmed) but takes ~1.5–2 s per query
and ~1 GB more RAM, so it is off by default. Fixed along the way: words split by PDF soft-hyphen markers, embedding
memory on long documents (batch 16: ~1.7 GB vs 5.1 GB, ~10 % faster), full-text matching for natural questions, and
re-OCR of garbled scan text layers.
Details and limitations: [docs/REALWORLD_VALIDATION.md](docs/REALWORLD_VALIDATION.md).

## Local setup (Windows, PowerShell)

```powershell
cd C:\Users\user\Desktop\doc-intelligence-rag
.\.venv\Scripts\Activate.ps1          # Python 3.12 venv with pinned dependencies
$env:PYTHONPATH = "src"               # no packaging step yet
Copy-Item .env.example .env           # then set DOCINTEL_DB_PASSWORD (long random value)
```

> **Runtime:** standalone Docker Engine inside WSL Ubuntu-24.04 (not Docker Desktop, licence W-4).
> In PowerShell first define `function dk { wsl -d Ubuntu-24.04 -u root --cd /mnt/c/Users/user/Desktop/doc-intelligence-rag -- docker @args }`
> and keep Ubuntu running while the database is in use (see docs/RUNBOOK_INTEGRATION.md, step 0).
> Never use the Windows `docker` command for this project: it is Docker Desktop's CLI.

```powershell
dk compose up -d                  # PostgreSQL 17 + pgvector 0.8.7 on 127.0.0.1:5435 only
dk compose ps                     # wait for "healthy"
python -m docintel migrate up         # create / update the schema
python -m docintel check              # verifies pgvector, migrations, vector(384); exit 0 = OK
```

Ports 5432–5434 belong to other projects; the app refuses to connect to them.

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
| Counts | `python -m docintel status` |
| Failed jobs and why | `python -m docintel failed` |
| Retry failed jobs | `python -m docintel retry-failed [--job-id N]` |
| Re-extract a document | `python -m docintel reprocess --document-id N` |
| Stop / start the database | `dk compose stop` / `dk compose start` |

Interrupted? Run the same `ingest` command again: known files are skipped without
re-hashing, queued jobs continue, jobs of a crashed worker are recovered when their lease expires.

## Environment variables

All settings are `DOCINTEL_*` variables, read from the environment or `.env`; every one is
listed with its default in [.env.example](.env.example) and `src/docintel/config.py`.
The most important: `DOCINTEL_DB_PASSWORD` (required), `DOCINTEL_WORKER_PROFILE`
(`performance` = 2 processes × 8 threads, `light` = 1 × 8, `custom`), `DOCINTEL_LOCAL_ONLY`
(default `true`: database must be local, model never downloaded), `DOCINTEL_EMBEDDER`
(`fastembed`; `fake` is for capacity simulations only and is flagged `is_real = false`),
`DOCINTEL_SEARCH_RERANK` (default `false`; the reranker model must be in `models/` — download it once with
`DOCINTEL_LOCAL_ONLY=false`).

## Testing

```powershell
python -m pytest                       # default suite (benchmark checks are opt-in, see below)
python -m pytest -m "not integration"  # offline only (no database needed)
python -m pytest -m integration -rs    # database tests (separate database docintel_test)
python -m pytest -m benchmark -rs      # read-only checks of the 10k benchmark database (opt-in)
```

Latest run (2026-12-12, after B9): **313 passed, 0 failed, 0 skipped** by default (197 offline + 116 database,
OCR, real-model, reranker and API end-to-end, incl. a real arXiv PDF regression), plus 6 benchmark checks passed.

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

## Known limitations

See "Known limitations" in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
