# docintel — local PDF extraction and retrieval

Extracts text from many PDFs, stores it page by page in PostgreSQL + pgvector with local
embeddings, and prepares it for search (search API = batch B3, not built yet).
Everything runs on this machine: no paid or external APIs, PDFs never leave the laptop.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/DATABASE.md](docs/DATABASE.md) ·
[docs/INGESTION.md](docs/INGESTION.md) · progress log: [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md)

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
(`fastembed`; `fake` is for capacity simulations only and is flagged `is_real = false`).

## Testing

```powershell
python -m pytest                       # everything available
python -m pytest -m "not integration"  # offline only (no database needed)
python -m pytest -m integration -rs    # database tests (separate database docintel_test)
```

Integration tests run in their own database `docintel_test` on the project server and are
reported as **SKIPPED with reason "BLOCKED"** when the database is not reachable — never as passed.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `configuration error: DOCINTEL_DB_PASSWORD is not set` | Create `.env` from `.env.example`. |
| `port 5433 belongs to another project's PostgreSQL` | `.env` points at the wrong port; use 5435. |
| `connection refused` on 5435 | `dk compose up -d`, then `dk compose ps` until healthy. |
| Password changed in `.env` but login fails | The password is set only when the volume is first created; change it with `ALTER USER` (docs/DATABASE.md). |
| Model load fails with local-only error | Model not in `models/`. Run once with `DOCINTEL_LOCAL_ONLY=false` (downloads ~65 MB), then switch back. |
| `could not resize shared memory segment` during index build | `shm_size` in docker-compose.yml too small. |
| Jobs stay `running` after a crash | They are recovered automatically after `DOCINTEL_JOB_LEASE_S` (30 min). |

## Known limitations

See "Known limitations" in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
