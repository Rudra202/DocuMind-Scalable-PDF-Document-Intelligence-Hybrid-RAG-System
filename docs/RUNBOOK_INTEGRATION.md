# Runbook — first database integration run (E + B2)

**Runtime: standalone Docker Engine (Apache-2.0) inside WSL Ubuntu-24.04** (decision 2026-12-11,
route C of W-4). Docker Desktop is **not** used: keep it closed, and never run the Windows
`docker` command for this project — on Windows `docker.exe` is Docker Desktop's CLI. Every Docker
command below goes through the `dk` helper, which runs Ubuntu's own `docker` as root.

All commands: **Windows PowerShell 5.1, from the project root**. Ports 5432–5434 belong to
other projects and must not change; this run only uses 127.0.0.1:5435 (inside WSL, forwarded to
Windows 127.0.0.1:5435 by WSL's localhost relay — IPv4 only, verified 2026-12-11).

## 0. Session setup and baseline

```powershell
cd C:\Users\user\Desktop\doc-intelligence-rag
.\.venv\Scripts\Activate.ps1
$env:PYTHONPATH = "src"
Remove-Item Env:DOCINTEL_DATABASE_URL -ErrorAction SilentlyContinue   # tests refuse a URL override
Test-Path .env                                                           # must be True (has DOCINTEL_DB_PASSWORD)

# Docker Desktop must not be running (its WSL integration would shadow Ubuntu's docker)
Get-Process "Docker Desktop","com.docker.backend" -ErrorAction SilentlyContinue   # expect nothing

# Helper: Ubuntu's standalone Docker Engine, working directory = this project
function dk { wsl -d Ubuntu-24.04 -u root --cd /mnt/c/Users/user/Desktop/doc-intelligence-rag -- docker @args }

# Keep Ubuntu (and dockerd) running: WSL stops an idle distro after ~15-60 s
$keep = Start-Process wsl.exe -ArgumentList '-d','Ubuntu-24.04','-u','root','--','sleep','infinity' -WindowStyle Hidden -PassThru

dk info --format "{{.OperatingSystem}} | {{.ServerVersion}}"   # expect: Ubuntu 24.04.5 LTS | 29.10.2 (NOT "Docker Desktop")

# Baseline: other projects' PostgreSQL (record the PIDs) and 5435 free
Get-NetTCPConnection -State Listen -LocalPort 5432,5433,5434,5435 -ErrorAction SilentlyContinue |
  Select-Object LocalAddress,LocalPort,OwningProcess | Sort-Object LocalPort
python -m pytest -q -m "not integration"                                 # expect 102 passed
```

## 1. Start PostgreSQL + pgvector

```powershell
dk compose config --quiet                 # validates docker-compose.yml + .env (no output = OK)
dk compose up -d                          # first run pulls the digest-pinned image (~0.5 GB) from Docker Hub
do { Start-Sleep -Seconds 3; $h = (dk inspect -f "{{.State.Health.Status}}" docintel-db); $h } until ($h -eq "healthy")
dk compose ps
dk port docintel-db                       # expect exactly: 5432/tcp -> 127.0.0.1:5435
Get-NetTCPConnection -State Listen -LocalPort 5435 | Select-Object LocalAddress,LocalPort,OwningProcess   # 127.0.0.1 (wslrelay)
Get-NetTCPConnection -State Listen -LocalPort 5432,5433,5434 | Select-Object LocalPort,OwningProcess -Unique  # PIDs unchanged
```

## 2. Migrate and check

```powershell
python -m docintel migrate status         # 0001, 0002 not applied
python -m docintel migrate up             # {"applied": [1, 2]}
python -m docintel check; $LASTEXITCODE   # "ok": true and 0; pgvector 0.8.7; embedding_column vector(384)
python -m docintel migrate up             # second run: {"applied": []}  (idempotent)
```

From this moment migration 0001/0002 are **immutable** (checksums recorded); schema changes
need a new migration file.

### Database verification queries

PowerShell does not forward piped stdin through `wsl.exe` to `docker exec` (the query is
silently empty), so SQL files are redirected **inside Ubuntu**:

```powershell
function dksql($file, $db = "docintel") { wsl -d Ubuntu-24.04 -u root --cd /mnt/c/Users/user/Desktop/doc-intelligence-rag -- bash -c "docker compose exec -T db psql -U docintel -d $db -v ON_ERROR_STOP=1 -P pager=off < $file" }
dksql docs/sql/verify_db.sql
```
Expected: PostgreSQL 17.x, vector 0.8.7, versions 1 and 2, `vector(384)`, indexes including
`embeddings_hnsw_cosine_idx`, `chunks_tsv_idx`, `ingestion_jobs_claim_idx`,
`ingestion_jobs_one_active_idx`, `document_sources_current_idx`.

## 3. Integration tests (separate database `docintel_test`)

```powershell
python -m pytest -m integration -rs -v -o faulthandler_timeout=120 2>&1 | Tee-Object data\integration_run.log
```
Expected: **61 passed, 0 skipped** (first run 2026-12-11: 61 passed in 13 s). Any `SKIPPED ... BLOCKED` means the database was not
reachable — that is not a pass. The tests create `docintel_test` once, revert and re-apply all
migrations there, and truncate only that database (guarded by `current_database()`).

Real-model integration test only: `python -m pytest -m "integration and model" -rs`.

## 4. Full regression

```powershell
python -m pytest -rs                      # expect 165 passed, 0 skipped
python -m docintel status                 # the application DB is still empty (tests used docintel_test)
```

## 5. Real-PDF check (arXiv 1706.03762) — see "Real-PDF test plan" below

## 6. Persistence check (step F) and safe shutdown

```powershell
dk compose down                           # removes container, KEEPS volume docintel_pgdata
dk compose up -d                          # wait for healthy as in step 1
python -m docintel status                 # same counts as before
wsl --shutdown                            # (optional, F) restart WSL entirely; then re-create $keep and dk compose up -d
dk compose stop                           # safe shutdown: stop PostgreSQL cleanly FIRST (data kept)
Stop-Process -Id $keep.Id                 # then release the keep-alive; Ubuntu idles and stops
```
Never `dk compose down -v`, never delete `docintel_pgdata`, never touch the old Docker VMM disk.

## If something fails

* Keep the log (`data\integration_run.log`), `dk compose logs db > data\db.log`.
* Do not weaken tests; fix the code, re-run the failing file: `python -m pytest tests\integration\<file>.py -rs -x`.
* Start over on the test database only: `dk compose exec db dropdb -U docintel docintel_test`
  (the fixtures recreate it). Never drop `docintel`.

---

## Real-PDF test plan (arXiv 1706.03762, "Attention Is All You Need")

**Status:** the B1 copy no longer exists on this machine (it was kept outside the project in a
temporary folder), and its version and SHA-256 were not recorded. Re-fetching it is a network
download and **needs explicit approval**. It is a public paper; nothing confidential leaves the laptop.

### Step A — obtain (after approval), pin version, record hash
```powershell
New-Item -ItemType Directory -Force data\inbox\arxiv | Out-Null       # data/ is git-ignored
Invoke-WebRequest https://arxiv.org/pdf/1706.03762v7 -OutFile data\inbox\arxiv\1706.03762v7.pdf
(Get-FileHash data\inbox\arxiv\1706.03762v7.pdf -Algorithm SHA256).Hash.ToLower()   # record in PROJECT_PROGRESS.md
```

### Step B — ingest with the real local model
Capture logs with `cmd /c "... 2> data\real_pdf_ingest.log"` or from Git Bash: Windows
PowerShell 5.1's own `2>` wraps a native program's stderr lines (~100 chars), which breaks
the JSON-lines log format (the program output itself is fine).
```powershell
python -m docintel ingest data\inbox\arxiv --profile light
python -m docintel status
```

### Step C — verify in the database
```powershell
dksql docs/sql/real_pdf_check.sql
```

### Step D — retrieval check (vector nearest neighbour, local model, no search API yet)
```powershell
@'
from docintel.config import get_settings
from docintel.db import connection, vector_literal
from docintel.embeddings import create_embedder
s = get_settings(); e = create_embedder(s)
for q in ["How many attention heads are used?", "BLEU score on English-to-German translation"]:
    with connection(s) as c:
        rows = c.execute("""SELECT c.page_number, left(c.text, 80) AS t
                            FROM embeddings e JOIN chunks c ON c.id = e.chunk_id
                            ORDER BY e.embedding <=> %s::vector LIMIT 3""",
                         (vector_literal(e.embed_query(q)),)).fetchall()
    print(q, "->", [(r["page_number"], r["t"]) for r in rows])
'@ | python -
```

### Pass criteria
| Check | Expected |
|---|---|
| SHA-256 | `documents.sha256` = `Get-FileHash` value (lower-case) |
| Registration | 1 document, `completed`; job `succeeded`, attempts 1; `storage_path` absolute and the file exists |
| Pages | `page_count` = pages rows = 15 (B1 measurement; a different arXiv version may differ — then record the new value) |
| Chunks | ≈ 52 (B1: 52 at 1000/150 chars); `chunks_crossing_pages` = 0 |
| Embeddings | embeddings = chunks = real_embeddings; dims `384-384`; model `BAAI/bge-small-en-v1.5` |
| Retrieval | "attention heads" top hit on page 5; "BLEU English-to-German" on page 8 (B1 results) |
| Idempotency | re-run Step B → `already_known: 1`, no new job, counts unchanged |
