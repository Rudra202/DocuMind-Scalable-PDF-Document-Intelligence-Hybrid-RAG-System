# Demo guide

A reliable local demonstration of DocuMind (package and CLI: `docintel`): ingest PDFs (including a scanned one), then search them with
full-text, vector, hybrid and reranked retrieval — from the CLI and the HTTP API.

Every command below was run on 2026-12-12 against the current code (commit `fc8fb77`); the outputs shown are
the real outputs from that run (long lines shortened with `…`). The demo uses its **own database,
`docintel_demo`**, so the application database and the benchmark databases are never touched.

Machine used: Windows 11, PowerShell 5.1, Intel Core Ultra 9 185H, 32 GB RAM, on AC power.

---

## 1. Prerequisites

| Requirement | Check |
|---|---|
| WSL 2 with **Ubuntu-24.04** and **Docker Engine installed inside Ubuntu** (not Docker Desktop) | `wsl -l -v` lists `Ubuntu-24.04` |
| Python 3.12 virtual environment `.venv` in the project root, with the pinned dependencies | `.\.venv\Scripts\python.exe --version` → `Python 3.12.x` |
| `.env` in the project root (copied from `.env.example`, with `DOCINTEL_DB_PASSWORD` set) | `Test-Path .env` → `True` |
| Embedding model in `models/` (~65 MB) | downloaded once, see below |
| Reranker model in `models/` (~80 MB) — only for the reranking step | downloaded once, see below |
| Tesseract inside Ubuntu — only for the OCR step | `wsl -d Ubuntu-24.04 -u root -- tesseract --version` |
| Sample PDFs (public documents from B7) | `data\realworld\pdfs\research\arxiv_2005.11401_rag.pdf`, `data\realworld\pdfs\scanned_imageonly\naca_tr1135_p1-12_imageonly.pdf` |

The sample PDFs are git-ignored (not in the repository). On another machine any text PDF and any scanned PDF work;
the sources are listed in `benchmarks/realworld_sources.tsv`.

**First-time-only steps** (already done on this laptop — skip them during a demo):

```powershell
# Dependencies (exact pins from pyproject.toml)
python -m pip install pypdfium2==5.15.2 pydantic-settings==2.16.4 fastembed==0.9.1 "psycopg[binary]==3.3.10" `
    psycopg-pool==3.3.4 fastapi==0.167.0 uvicorn==0.56.0 pytest==9.2.0 reportlab==5.1.3 httpx==0.29.0

# Models: allow one download, then go back to local-only
$env:DOCINTEL_LOCAL_ONLY = "false"
python -m docintel search "warm up" --mode vector          # downloads bge-small-en-v1.5 into models/
python -m docintel search "warm up" --rerank               # downloads the MiniLM reranker into models/
Remove-Item Env:DOCINTEL_LOCAL_ONLY

# OCR engine inside Ubuntu
wsl -d Ubuntu-24.04 -u root -- apt-get install -y tesseract-ocr
```

(The two `search` commands need the database from step 3; they only exist to fetch the models.)

---

## 2. Start WSL and Docker Engine

Open PowerShell **in the project root** (every command assumes it; relative paths such as `.env`, `models\`
and `data\` resolve against it).

```powershell
cd DocuMind-Scalable-PDF-Document-Intelligence-Hybrid-RAG-System      # your clone of the repository

# Helper: Ubuntu's own docker, run as root, in the current folder = the project root (never the Windows `docker`: it is Docker Desktop's CLI)
function dk { wsl -d Ubuntu-24.04 -u root --cd "$PWD" -- docker @args }

# Keep Ubuntu running: WSL stops an idle distro, and the database with it
$keep = Start-Process wsl.exe -ArgumentList '-d','Ubuntu-24.04','-u','root','--','sleep','infinity' -WindowStyle Hidden -PassThru

dk info --format "{{.OperatingSystem}} | {{.ServerVersion}}"
```

Output:

```
Ubuntu 24.04.5 LTS | 29.10.2
```

If it says "Docker Desktop", stop: Docker Desktop is not used by this project.

## 3. Start PostgreSQL on 127.0.0.1:5435

```powershell
dk compose up -d          # no-op if already running
dk compose ps             # wait until STATUS shows "healthy"
dk port docintel-db
```

Output:

```
docintel-db   pgvector/pgvector:0.8.7-pg17-trixie@sha256:8994…   "docker-entrypoint.s…"   db   …   Up … (healthy)   127.0.0.1:5435->5432/tcp
5432/tcp -> 127.0.0.1:5435
```

The database listens on the loopback address only. Ports 5432–5434 belong to other projects; the application
refuses to connect to them (`FORBIDDEN_DB_PORTS` in `src/docintel/config.py`).

## 4. Activate the Python environment

```powershell
.\.venv\Scripts\Activate.ps1
$env:PYTHONPATH = "src"          # the code is imported straight from src/ (no packaging step)
```

## 5. Verify database health

```powershell
python -m docintel check
```

Output (application database):

```json
{
  "database": "docintel",
  "user": "docintel",
  "server_version": "17.12 (Debian 17.12-1.pgdg13+1)",
  "pgvector": "0.8.7",
  "container_port": 5432,
  "db_target": "127.0.0.1:5435/docintel",
  "migrations": [
    {"version": 1, "name": "initial_schema", "applied": true, "checksum_ok": true},
    {"version": 2, "name": "vector_hnsw_index", "applied": true, "checksum_ok": true}
  ],
  "embedding_column": "vector(384)",
  "expected_dimensions": 384,
  "ok": true
}
```

Exit code 0 means: pgvector is installed, every migration is applied with an unchanged checksum, and the
embedding column has the dimension the model produces.

### Create the separate demo database (once)

```powershell
python -c "from docintel.config import get_settings; from docintel.db import connect; c = connect(get_settings()); c.execute('SELECT 1 FROM pg_database WHERE datname = %s', ('docintel_demo',)).fetchone() or c.execute('CREATE DATABASE docintel_demo'); print('docintel_demo ready')"

$env:DOCINTEL_DB_NAME = "docintel_demo"     # this PowerShell window now uses the demo database
python -m docintel migrate up               # {"applied": [1, 2]} the first time, {"applied": []} afterwards
python -m docintel check                    # "database": "docintel_demo", "ok": true
```

An environment variable overrides `.env`, so only this window points at `docintel_demo`. Every following
command in the guide runs in this window.

## 6. Start the FastAPI server

In a **second** PowerShell window (same setup: `cd`, `Activate.ps1`, `$env:PYTHONPATH = "src"`,
`$env:DOCINTEL_DB_NAME = "docintel_demo"`):

```powershell
python -m docintel serve        # http://127.0.0.1:8000 — interactive docs at http://127.0.0.1:8000/docs
```

Back in the first window:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health | ConvertTo-Json -Depth 5
```

Output (after step 7 has ingested two PDFs):

```json
{
    "status":  "ok",
    "version":  "0.1.0",
    "database":  {"ok": true, "pgvector": "0.8.7", "migrations": 2, "documents": 2, "chunks": 127, "embeddings": 127},
    "embedder":  {"model": "BAAI/bge-small-en-v1.5", "loaded": true, "error": null},
    "reranker":  {"model": "Xenova/ms-marco-MiniLM-L-6-v2", "enabled_by_default": false, "loaded": false, "error": null}
}
```

The embedding model loads at startup (so the first query is not slow); the reranker loads only on its first use.
`/health` returns HTTP 503 if the database is unreachable and `"status": "degraded"` if the embedding model is
missing (full-text search still works then).

## 7. Ingest a sample PDF

```powershell
python -m docintel --log-level WARNING ingest data\realworld\pdfs\research\arxiv_2005.11401_rag.pdf --profile light
```

Output (19-page research paper, 8.8 s including model load):

```json
{
  "registration": {"discovered": 1, "registered": 1, "duplicates": 0, "already_known": 0, "invalid": 0,
                   "unreadable": 0, "skipped_non_pdf": 0, "jobs_created": 1, "errors_shown": 0, "errors": []},
  "processing":   {"elapsed_s": 8.0, "queued": 0, "running": 0, "succeeded": 1, "failed": 0,
                   "documents_completed_this_run": 1, "chunks_embedded_this_run": 91, "chunks_per_s": 11.31,
                   "exit_codes": [0]}
}
```

What happened: the file was validated (`%PDF-` header, size), hashed with SHA-256, copied to
`data\originals\<sha[0:2]>\<sha>.pdf`, registered as a `documents` row with an `ingestion_jobs` row; a worker
process claimed the job, extracted 19 pages with pypdfium2, cut them into 91 page-bound chunks and stored a
384-dimensional embedding for each. `ingest` accepts a folder too (recursive); `--profile light` = 1 worker
process × 8 threads (`performance` = 2 × 8).

Running the same command again does no work — the file is recognised by path, size and modification time
(`"already_known": 1`, `"jobs_created": 0`). Interrupted runs resume the same way.

## 8. Search

```powershell
python -m docintel --log-level WARNING search "What is the non-parametric memory in RAG?" --top-k 3
```

Output (hybrid is the default mode):

```
(3 results, mode=hybrid, fts=all_terms, 682.18 ms)
 1. [arxiv_2005.11401_rag.pdf p.9] (rrf=0.0320, fts#4, vec#1 sim=0.784)  models with access to parametric and non-parametric memory. We showed that our RAG models obtain state of the art results …
 2. [arxiv_2005.11401_rag.pdf p.7] (rrf=0.0315, fts#2, vec#5 sim=0.728)  mechanism, we run ablations where we freeze the retriever during training. …
 3. [arxiv_2005.11401_rag.pdf p.1] (rrf=0.0311, fts#1, vec#8 sim=0.705)  and updating their world knowledge remain open research problems. Pretrained models with a differentiable access mechanism to explicit non-parametric memory …
```

(The summary line goes to stderr, so it may print before or after the results.)

Each line shows: rank, file and **page number**, the fused RRF score, the rank the chunk had in the full-text
list (`fts#`) and in the vector list (`vec#`, with cosine similarity), then the start of the chunk text.
The CLI timing includes loading the model (~0.7 s); the API (model already loaded) answers in ~20 ms.

Over HTTP:

```powershell
$body = @{ query = "What does RAG use as its non-parametric memory?"; top_k = 3 } | ConvertTo-Json
$r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/search -ContentType "application/json" -Body $body
$r.results | Select-Object rank, document_id, filename, page_number, chunk_index, char_start, char_end, fts_rank, vector_rank | Format-Table
$r.timings_ms | ConvertTo-Json -Compress
```

Output:

```
rank document_id filename                 page_number chunk_index char_start char_end fts_rank vector_rank
---- ----------- --------                 ----------- ----------- ---------- -------- -------- -----------
   1           1 arxiv_2005.11401_rag.pdf           7          36       3233     4149        2           5
   2           1 arxiv_2005.11401_rag.pdf           6          31       3288     4122        6           3
   3           1 arxiv_2005.11401_rag.pdf           2           7       2239     3185        5           4

{"embed_ms":11.28,"fts_ms":3.3,"vector_ms":4.3,"fetch_ms":1.56,"total_ms":20.65}
```

GET works too: `Invoke-RestMethod "http://127.0.0.1:8000/search?q=attention&top_k=3"`.
Invalid input is rejected with HTTP 422 (verified: a blank query, `top_k = 500`).

## 9. Inspect document IDs, page numbers and evidence

Every result carries `document_id`, `document_uid`, `sha256`, `filename`, `source_path`, `page_number`,
`chunk_index`, and `char_start`/`char_end` — offsets into that page's stored text, so
`page.text[char_start:char_end] == result.text`. The full JSON of one result:

```powershell
$r.results[0] | ConvertTo-Json
python -m docintel --log-level WARNING search "What is the non-parametric memory in RAG?" --top-k 1 --json   # same from the CLI
```

To show the evidence in the database itself (psql inside the container, no password needed there):

```powershell
dk exec docintel-db psql -U docintel -d docintel_demo -c "SELECT id, original_filename, page_count, ocr_status, ocr_page_count, chunk_count, status FROM documents ORDER BY id"
```

Output:

```
 id |        original_filename        | page_count | ocr_status | ocr_page_count | chunk_count |  status
----+---------------------------------+------------+------------+----------------+-------------+-----------
  1 | arxiv_2005.11401_rag.pdf        |         19 | not_needed |              0 |          91 | completed
  2 | naca_tr1135_p1-12_imageonly.pdf |         12 | completed  |             12 |          36 | completed
```

(`-U docintel` is the database user from `.env.example`; use yours if you changed it.)

## 10. Demonstrate OCR with a scanned PDF

`naca_tr1135_p1-12_imageonly.pdf` is 12 pages of a 1953 NACA report rendered as **images only** — there is no
text layer at all.

```powershell
python -m docintel --log-level WARNING ingest data\realworld\pdfs\scanned_imageonly\naca_tr1135_p1-12_imageonly.pdf --profile light
```

Output (30.1 s: 12 pages OCR'd by Tesseract in WSL at 300 dpi):

```
"processing": {"elapsed_s": 29.3, … "succeeded": 2, "failed": 0, "documents_completed_this_run": 1,
               "chunks_embedded_this_run": 36, "chunks_per_s": 1.23, "exit_codes": [0]}
```

Show that the pages came from OCR:

```powershell
dk exec docintel-db psql -U docintel -d docintel_demo -c "SELECT page_number, status, char_count, left(replace(text, chr(10), ' '), 60) AS text_start FROM pages WHERE document_id = 2 ORDER BY page_number LIMIT 4"
```

```
 page_number |    status     | char_count |                          text_start
-------------+---------------+------------+--------------------------------------------------------------
           1 | ocr_completed |        149 | REPORT 1135  —_———  EQUATIONS, TABLES, AND CHARTS FOR — COMP
           2 | ocr_completed |       3489 | REPORT 1135  EQUATIONS, TABLES, AND CHARTS FOR COMPRESSIBLE
           3 | ocr_completed |       3583 | wy te + eet ~ a 614 REPORT 1135—NATIONAL ADVISORY COMMITTEE
           4 | ocr_completed |       1830 | "Ez oot, Ee Ae Se 4 mp Ra ee NG Pp trace at Oh as 2 ye a2 pe
```

And search it:

```powershell
python -m docintel --log-level WARNING search "ratio of specific heats" --top-k 3
```

```
 1. [naca_tr1135_p1-12_imageonly.pdf p.4] (rrf=0.0328, fts#1, vec#1 sim=0.769)  "Ez oot, Ee Ae Se … EQUATIONS, TABLES, AND CHARTS FOR COMPRESSIBLE FLOW …
 2. [naca_tr1135_p1-12_imageonly.pdf p.2] (rrf=0.0304, fts#2, vec#10 sim=0.652)  added per unit mass gas constant Reynolds number, … internal energy per unit mass specific volum…
 3. [naca_tr1135_p1-12_imageonly.pdf p.3] (rrf=0.0161, vec#2 sim=0.692)  A caloric equation of state is an equation of the form u=u(v, T) (7) …
```

Point out honestly: OCR text of old scans contains noise ("wy te + eet"), which is why page-level accuracy on
scanned documents is the weakest category in the evaluation (Recall@1 0.40).

## 11. Demonstrate hybrid retrieval

Run one query in all three modes:

```powershell
python -m docintel --log-level WARNING search "Jeopardy question generation" --mode fts --top-k 3
python -m docintel --log-level WARNING search "how can a language model look up facts in Wikipedia before answering" --mode vector --top-k 3
python -m docintel --log-level WARNING search "how can a language model look up facts in Wikipedia before answering" --top-k 3
```

Output:

```
 1. [arxiv_2005.11401_rag.pdf p.6] (rrf=0.0164, fts#1)  … 4.3 Jeopardy Question Generation Table 2 shows …
(3 results, mode=fts, fts=all_terms, 18.49 ms)

 1. [arxiv_2005.11401_rag.pdf p.1] (rrf=0.0164, vec#1 sim=0.762)  and updating their world knowledge remain open research problems. Pretrained models with a differentiable access mechanism to explicit non-parametric memory …
(3 results, mode=vector, fts=not_run, …)

 1. [arxiv_2005.11401_rag.pdf p.5] (rrf=0.0320, fts#2, vec#3 sim=0.728)  one to assess generation factuality, …
 2. [arxiv_2005.11401_rag.pdf p.1] (rrf=0.0311, fts#8, vec#1 sim=0.762)  and updating their world knowledge …
 3. [arxiv_2005.11401_rag.pdf p.4] (rrf=0.0301, fts#7, vec#6 sim=0.718)  …
(3 results, mode=hybrid, fts=coverage, …)
```

What to explain:

* **Full-text** finds exact words fast (section heading "Jeopardy Question Generation", 18 ms) — strongest on
  names, codes and rare terms.
* **Vector** finds meaning without shared words ("look up facts in Wikipedia" → the abstract about
  "non-parametric memory").
* **Hybrid** fuses both ranked lists with Reciprocal Rank Fusion: `score = 1/(60 + fts_rank) + 1/(60 + vector_rank)`.
  A chunk ranked well by *both* wins (p.5: fts#2 + vec#3 = 0.0320). `fts=coverage` shows that no chunk contained
  every query word, so full-text ranked partial matches by how many query words they contain.
* Why it matters (measured): on the 10k synthetic benchmark (identifier-style queries) vector-only Recall@10 was
  0.04 while hybrid reached 1.00; on 147 real questions hybrid beat both single modes (Recall@1 0.585 vs 0.565
  full-text and 0.537 vector).

## 12. Enable and disable the optional reranker

Reranking is **off by default**. Turn it on per request:

```powershell
python -m docintel --log-level WARNING search "What does RAG use as its non-parametric memory?" --top-k 3 --rerank
Invoke-RestMethod "http://127.0.0.1:8000/search?q=What%20does%20RAG%20use%20as%20its%20non-parametric%20memory%3F&top_k=3&rerank=true"
```

API output (`page_number`, `rank_before_rerank`, `rerank_score`):

```
rank page_number rank_before_rerank rerank
---- ----------- ------------------ ------
   1           1                  4   6.17
   2           9                  7   5.31
   3           2                  6   4.77

reranked=True model=Xenova/ms-marco-MiniLM-L-6-v2
timings={"embed_ms":11.13,"fts_ms":1.91,"vector_ms":2.89,"fetch_ms":0.96,"rerank_ms":1197.38,"total_ms":1214.43}
```

Compare with step 8 (same query, no reranking): hybrid ranked pages 7, 6 and 2 first, and none of those chunks
contains the answer. The reranker moved the abstract chunk from #4 to #1; it contains the answer sentence
*"…the non-parametric memory is a dense vector index of Wikipedia, accessed with a pre-trained neural retriever"*.
The cost is visible in `rerank_ms`: ~1.0–1.2 s versus ~20 ms for the whole hybrid search.

This is one illustrative example; the measured effect on 147 judged questions is Recall@1 0.585 → 0.653 and
MRR@10 0.687 → 0.739 (35 questions better, 19 worse, sign test p = 0.04), with p50 latency 71 ms → 2,118 ms.

Other switches:

| Where | Enable | Disable |
|---|---|---|
| CLI | `--rerank` | `--no-rerank` (or omit) |
| API (POST body) | `"rerank": true` | `"rerank": false` (or omit) |
| API (GET) | `&rerank=true` | `&rerank=false` (or omit) |
| Default for all requests | `DOCINTEL_SEARCH_RERANK=true` in `.env` (restart the server) | `DOCINTEL_SEARCH_RERANK=false` (shipped default) |

If the reranker model is missing, the search still answers in RRF order with a warning
(`"reranking unavailable, RRF order kept: …"`) instead of failing.

## 13. Stop services safely

```powershell
# API server window: Ctrl+C
dk compose stop                    # stops PostgreSQL; data stays in the docintel_pgdata volume
Stop-Process -Id $keep.Id          # end the keep-alive WSL session started in step 2
Remove-Item Env:DOCINTEL_DB_NAME   # back to the application database in this window
```

**Never** run `dk compose down -v` (`-v` deletes the database volume). `dk compose down` without `-v` is safe
but unnecessary; `stop`/`start` is enough. Workers stop gracefully on Ctrl+C (current job finishes; a second
Ctrl+C exits immediately and the job is recovered later through its lease).

The demo database can stay; re-running the demo is safe because re-ingesting known files is a no-op.

---

## 5-minute demo script

| Time | Say | Run | Show | Concept |
|---|---|---|---|---|
| 0:00–0:30 | "docintel turns a folder of PDFs into a searchable knowledge base, entirely on this laptop: no cloud, no paid APIs. It's PostgreSQL with pgvector, local embeddings, and hybrid search." | `python -m docintel check` | `"pgvector": "0.8.7"`, both migrations applied with `checksum_ok`, `vector(384)`, `"ok": true` | Local-first architecture; versioned, checksummed migrations; config safety (port 5435, loopback only) |
| 0:30–1:15 | "Ingestion is a pipeline: validate, hash, register a job, then worker processes extract, chunk and embed." | `python -m docintel --log-level WARNING ingest data\realworld\pdfs\research\arxiv_2005.11401_rag.pdf --profile light` | `registered: 1`, `chunks_embedded_this_run: 91`, `failed: 0` | SHA-256 identity, PostgreSQL job queue with `SKIP LOCKED`, page-bound chunks, local embeddings |
| 1:15–1:30 | "Run it again — nothing is redone. That's how a 10,000-PDF run survived an interruption." | same command again | `already_known: 1`, `jobs_created: 0` | Idempotent, resumable ingestion |
| 1:30–2:15 | "This one is a 1953 scan with no text layer. Pages with almost no text go to Tesseract OCR." | `python -m docintel --log-level WARNING ingest data\realworld\pdfs\scanned_imageonly\naca_tr1135_p1-12_imageonly.pdf --profile light` then `python -m docintel --log-level WARNING search "ratio of specific heats" --top-k 3` | 36 chunks embedded; results from `naca_tr1135… p.4 / p.2 / p.3` | OCR fallback; text from images becomes searchable |
| 2:15–3:15 | "Search has two retrievers. Full-text matches words, vectors match meaning; Reciprocal Rank Fusion combines the rankings." | the three commands from step 11 | `fts#1` heading match; `vec#1` paraphrase match; hybrid lines with both `fts#` and `vec#` | Full-text (GIN, `tsvector`), vector (HNSW, cosine), RRF |
| 3:15–4:00 | "Every answer is traceable: document, page, character offsets." | API POST from step 8 (server running), then `$r.results[0] \| ConvertTo-Json` | `document_id`, `page_number`, `char_start`/`char_end`, timings ~20 ms | Evidence and citations; FastAPI with validated requests |
| 4:00–4:45 | "An optional cross-encoder reranker reads query and passage together. Here it lifts the answer from #4 to #1 — but costs about a second." | rerank GET from step 12 | `rank_before_rerank: 4 → rank 1`, `rerank_ms ≈ 1,200` | Two-stage retrieval; bi-encoder vs cross-encoder; quality/latency trade-off |
| 4:45–5:00 | "I measured this on 157 hand-checked questions: reranking raises Recall@1 from 0.585 to 0.653 but p50 latency goes from 71 ms to 2.1 s, so it's opt-in. Limits: one laptop, 100k not tested, no answer generation." | — | README results table | Evaluation-driven decisions; honest limitations |

**Before the demo:** do steps 2–6 (database healthy, demo database created, API server running), and run one
search so the OS file cache is warm. If you want to show a fresh ingestion, use a PDF that is not yet in
`docintel_demo` — the two above are already ingested there.
