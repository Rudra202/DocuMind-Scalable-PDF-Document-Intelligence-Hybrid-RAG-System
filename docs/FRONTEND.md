# DocuMind web application (B11)

A local Next.js dashboard on top of the existing FastAPI + PostgreSQL/pgvector backend. It adds
no second pipeline: uploads go through the same registration → job queue → worker path as
`python -m docintel ingest`, and search calls the existing hybrid `/search` endpoint.

```
Browser (localhost:3000)                FastAPI (127.0.0.1:8000)             PostgreSQL 17 + pgvector (127.0.0.1:5435)
 Next.js App Router UI  ── fetch/XHR ──▶  /documents/upload ─▶ registration.register_paths ─▶ documents, document_sources,
 (no secrets, only the                    /documents, /stats, /documents/{id}               ingestion_jobs (queued)
  public API base URL)                    /documents/{id}/file  ◀── originals store (data/originals/<sha[:2]>/<sha>.pdf)
                                          /search (unchanged hybrid search, optional reranker)
                                                                       ▲
                       python -m docintel worker  ── claims jobs (SKIP LOCKED) ── extract / OCR / chunk / embed
```

## Start the full application locally (Windows, PowerShell)

Everything runs from **Windows** (not inside WSL): the project virtual environment `.venv` (Python 3.12) runs
the API and the worker, Node.js runs the frontend. WSL Ubuntu is used only to host the PostgreSQL container.

### One-time setup

```powershell
cd C:\path\to\doc-intelligence-rag

# Python: the project venv. Dependencies are the exact pins in pyproject.toml (no packaging step).
py -3.12 -m venv .venv                                   # skip if .venv already exists
# Same pinned list as pyproject.toml / README "Installation" (only needed for a new or incomplete venv):
.\.venv\Scripts\python.exe -m pip install pypdfium2==5.15.2 pydantic-settings==2.16.4 fastembed==0.9.1 `
    "psycopg[binary]==3.3.10" psycopg-pool==3.3.4 fastapi==0.167.0 uvicorn==0.56.0 `
    pytest==9.2.0 reportlab==5.1.3 httpx==0.29.0
.\.venv\Scripts\python.exe -m pip check                  # expect: No broken requirements found.

# pnpm: provided by Node's Corepack at the version pinned in frontend/package.json (pnpm@12.26.0).
# Installs the pnpm shim into %APPDATA%\npm, which is already on the user PATH (no admin rights needed).
corepack enable --install-directory "$env:APPDATA\npm" pnpm
pnpm --version                                           # run inside frontend\ -> 12.26.0 (open a new window if not found)

cd frontend
pnpm install --frozen-lockfile                           # exact versions from pnpm-lock.yaml
cd ..
```

> **Always use the venv's Python.** The global `python` on PATH has none of the project packages and fails with
> `ModuleNotFoundError: No module named 'psycopg'`. Either call `.\.venv\Scripts\python.exe` (as below) or
> activate the venv first with `.\.venv\Scripts\Activate.ps1` (then `python` means the venv's Python).

### Every time (four PowerShell windows, each starting in the project root)

```powershell
# Window 1: database (existing container and volume docintel_pgdata, 127.0.0.1:5435)
function dk { wsl -d Ubuntu-24.04 -u root --cd "$PWD" -- docker @args }
$keep = Start-Process wsl.exe -ArgumentList '-d','Ubuntu-24.04','-u','root','--','sleep','infinity' -WindowStyle Hidden -PassThru
dk compose up -d
dk compose ps                                            # wait until STATUS shows (healthy)
$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m docintel check   # "ok": true

# Window 2: FastAPI backend -> http://127.0.0.1:8000  (Swagger UI: /docs)
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m docintel serve

# Window 3: worker (processes uploaded PDFs; keeps polling; Ctrl+C stops gracefully)
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m docintel worker                     # 2 processes x 8 threads
# lighter on a laptop in use:  .\.venv\Scripts\python.exe -m docintel worker --profile light

# Window 4: Next.js frontend -> http://localhost:3000  (scripts bind to localhost only)
cd frontend
pnpm dev                                                 # development, hot reload
# or production:  pnpm build; pnpm start
```

Open **http://localhost:3000**. Stop the API, worker and frontend with Ctrl+C. Stop the database with
`dk compose stop` (never `down -v`), then `Stop-Process -Id $keep.Id` in window 1.

Troubleshooting setup:

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError: No module named 'psycopg'` (or `docintel`) | Use `.\.venv\Scripts\python.exe` and set `$env:PYTHONPATH = "src"` in that window |
| `pnpm : The term 'pnpm' is not recognized` | `corepack enable --install-directory "$env:APPDATA\npm" pnpm`, then open a new PowerShell window. One-off alternative: `corepack pnpm dev` |
| `Activate.ps1 cannot be loaded because running scripts is disabled` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or call `.\.venv\Scripts\python.exe` directly without activating |
| `connection refused` on 5435 | Database not running: window 1 commands; keep the `$keep` WSL session open |
| UI shows "Cannot reach the DocuMind API" | Window 2 not running, or the UI runs on an origin missing from `DOCINTEL_API_CORS_ORIGINS` |
| Uploads stay "Queued" | Window 3 (worker) not running |

Configuration:

| Where | Variable | Default | Purpose |
|---|---|---|---|
| `frontend/.env.local` | `NEXT_PUBLIC_API_BASE_URL` | `http://127.0.0.1:8000` | API address used by the browser. Public by design: **never put secrets in `NEXT_PUBLIC_*`** |
| root `.env` | `DOCINTEL_API_CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Browser origins allowed by CORS (change if the frontend runs on another port) |
| root `.env` | `DOCINTEL_UPLOAD_MAX_SIZE_MB` | `100` | Upload limit (must be ≤ `DOCINTEL_MAX_FILE_SIZE_MB`, 200) |

The frontend never sees database credentials: it only talks HTTP to the API.

## Frontend architecture

`frontend/` — Next.js 16.5 (App Router, Turbopack, Cache Components), React 19, TypeScript, Tailwind CSS 4,
shadcn/ui (Radix base), Lucide icons, Sonner toasts. Package manager: pnpm.

```
frontend/
├── .env.example                 NEXT_PUBLIC_API_BASE_URL only
├── components.json              shadcn/ui config
├── vitest.config.mts            unit/component tests (jsdom)
└── src/
    ├── app/
    │   ├── layout.tsx           shell: sidebar, health provider, toasts
    │   ├── page.tsx             /           Overview
    │   ├── upload/page.tsx      /upload     Upload Documents
    │   ├── documents/page.tsx   /documents  Document Library
    │   ├── search/page.tsx      /search     Search (inside <Suspense>: reads ?q=)
    │   ├── not-found.tsx
    │   └── globals.css          theme tokens (light default; brand blue primary)
    ├── components/
    │   ├── app-shell.tsx        responsive sidebar (drawer on mobile) + backend status
    │   ├── health-provider.tsx  polls GET /health every 30 s (status, model, reranker, upload limit)
    │   ├── common.tsx           PageHeader, StageBadge, Pill, ErrorState, EmptyState
    │   ├── overview/overview-dashboard.tsx
    │   ├── upload/upload-manager.tsx
    │   ├── library/document-library.tsx
    │   ├── search/search-view.tsx
    │   ├── components.test.tsx  upload + search UI behaviour
    │   └── ui/                  shadcn/ui primitives (button, card, table, select, …)
    └── lib/
        ├── api.ts               typed client, ApiError, XHR upload with real progress, file URLs
        ├── types.ts             mirrors the FastAPI responses
        ├── upload.ts            client-side checks, queue/poll helpers (pure, tested)
        ├── status.ts            stage labels and tones
        ├── highlight.ts         display-only highlighting of query words in snippets
        ├── format.ts            bytes, numbers, dates
        └── lib.test.ts
```

All data is fetched in the browser from the local API (client components); pages are prerendered as static
shells. Nothing is cached by Next.js; every request uses `cache: "no-store"`. Failures are normalised into
`ApiError` (`status 0` = API unreachable, with the command to start it), and every view has loading, empty,
error and retry states. No page uses mock or hardcoded data.

## API integration

New endpoints (all in `src/docintel/api.py`, logic in `src/docintel/library.py`); `/health` and `/search` are
unchanged except an additive `upload.max_size_mb` field in `/health`. Details and examples: [API.md](API.md).

| Method & path | Used by |
|---|---|
| `GET /health` | sidebar status, system card, upload limit, reranker toggle |
| `GET /stats` | Overview cards and queue panel |
| `GET /documents?q=&status=&sort=&limit=&offset=` | Library, Overview “recent documents” |
| `GET /documents/batch?ids=1,2` | upload status polling |
| `GET /documents/{id}` | details incl. `embedded_chunks` |
| `POST /documents/upload?filename=…` (raw `application/pdf` body) | Upload page |
| `GET /documents/{id}/file[?download=true]` | Open / Download buttons, search results |
| `POST /search` | Search page |

## Upload lifecycle

1. **Select** (drag-and-drop or *Browse files*, multiple). The browser lists name and size and pre-checks
   extension, MIME type, emptiness and the size limit from `/health`. Rejected files stay listed with the
   reason; any file can be removed before upload.
2. **Upload**: files are sent one at a time with `XMLHttpRequest` as the raw request body, so the percentage
   shown while *Uploading* is the browser's real bytes-sent count. Uploads can be cancelled.
3. **Server checks** (`POST /documents/upload`), never trusting the browser:
   filename → last path component only, control/unsafe characters removed, must end in `.pdf` (415);
   `Content-Type` must be `application/pdf` (415); `Content-Length` and the streamed byte count are both
   capped (413); body streamed to `data/uploads/.incoming/upload-*.part` (private temp file) while computing
   SHA-256; then the existing `validate_pdf` rejects empty (400) or non-`%PDF-` content (415). Temp files are
   deleted on every rejection or error.
4. **Duplicate check**: if a document with the same SHA-256 exists, the response is `200` with
   `duplicate: true` and that document. Nothing is written: no document, no source row, no job.
5. **Registration**: otherwise the temp file is moved to `data/uploads/<random>/<safe name>.pdf` and passed to
   the existing `registration.register_paths` (same code as the CLI): `documents` row, `document_sources` row,
   copy into the originals store, exactly one `ingestion_jobs` row (`queued`). With
   `DOCINTEL_STORE_ORIGINALS=true` (default) the upload copy is then removed: the store holds the original.
   Response `201` with `document_id`, `job_id` and the document's state.
6. Malformed PDFs that do start with `%PDF-` are registered and then fail in the worker with a clear
   `error_code` (for example `corrupt`). They show as *Failed* with the message, the same way as CLI-ingested
   files.

## Processing status lifecycle

The backend derives a `stage` from stored state only; the UI never shows invented percentages.

| `stage` | Derived from | Shown as |
|---|---|---|
| `queued` | document `pending`, job `queued`, 0 attempts | Queued |
| `retry_scheduled` | job `queued` again after a transient failure | Retry scheduled (+ last error) |
| `extracting` | document `processing`, `extraction_status = pending` | Extracting text |
| `embedding` | document `processing`, extraction completed | Embedding, with **real** “N of M chunks embedded” (count of stored embeddings) |
| `completed` | document `completed` | Completed (pages, chunks, open/search links) |
| `failed` | document `failed` | Failed + `error_code: error_message` (paths scrubbed) |

The upload page polls `GET /documents/batch` every 2.5 s only while some uploaded document is not
`completed`/`failed`, and stops automatically. On request failures it backs off exponentially (5 s, 10 s, … max
30 s) and says so. The Overview shows a warning when due jobs have been waiting > 45 s with none running,
the usual sign that no worker was started.

## Document library

`/documents` shows filename, document id, SHA-256 prefix, OCR page count, stage badge, pages, chunks, size,
registration date and Open / Download actions; failed rows show the error. Filename filter (debounced,
case-insensitive, `%`/`_` matched literally), status filter (Queued/Processing/Completed/Failed), sort
(newest, oldest, name, largest), 20 per page with Previous/Next, manual refresh and automatic refresh every 5 s
while any visible document is still processing.

## Search flow

`/search?q=…&mode=…&k=…&rerank=…`: the URL holds the executed search (shareable, back button works; Enter or
the button submits). Controls map 1:1 to the existing API: mode (Hybrid / Keyword = `fts` / Semantic =
`vector`), result count (5/10/20/50) and, when the backend reports a reranker, the opt-in rerank checkbox
(default from `DOCINTEL_SEARCH_RERANK`). Each result shows the rank, document name, **page number**, which
retrievers matched it (keyword #n, semantic #n), the RRF score (or rerank score when reranked), the passage
with query words highlighted (display only) and *Open PDF at page N* / *Download*. Backend warnings (e.g.
“full-text only” when the embedding model is unavailable) are displayed.

## PDF page navigation

*Open PDF at page N* opens `http://127.0.0.1:8000/documents/{document_id}/file#page={page_number}` in a new
tab, using the `page_number` returned by search. The fragment is never sent to the server; the browser's PDF
viewer (Edge/Chrome PDFium viewer, Firefox pdf.js) jumps to that page.

The file endpoint resolves the document id in the database, then tries only database-derived locations (the
recorded store path, the store path for its SHA-256, its recorded source paths), and serves a file only if its
bytes hash to the document's SHA-256 (verified once per file version, then cached in memory, so the viewer's
many Range requests stay cheap). It returns `application/pdf` with `Content-Disposition: inline` (or
`attachment` with `?download=true`, RFC 5987 encoded filename), `X-Content-Type-Options: nosniff`, and
answers HTTP Range requests with `206 Partial Content`. Unknown ids → 404 `document not found`; missing or
altered files → 404 `original PDF is not available on this machine`. No filesystem path is ever returned.

**Verified in a browser (2026-12-13):** headless Microsoft Edge via Playwright opened the result link
`…/documents/2/file#page=3` and the viewer showed page **3 of 4** with the matching passage.

## Tests

```powershell
cd frontend
pnpm typecheck      # tsc --noEmit
pnpm lint           # eslint (next core-web-vitals + typescript)
pnpm test           # vitest: 23 tests (API client errors, upload XHR, validation, polling, search UI)
pnpm build          # production build
pnpm check          # all four
```

Backend tests for the new endpoints: `tests/test_library_units.py` (offline: validation, sanitising, CORS,
stage derivation) and `tests/integration/test_library_api_db.py` (docintel_test: upload → queue → worker →
library/stats → search → open/download/Range, duplicates, malformed PDF, missing/tampered file, path traversal,
filter escaping).

## Limitations

- Single-user, local-only. There is no authentication; the API must stay on loopback (enforced while
  `DOCINTEL_LOCAL_ONLY=true`).
- Uploads are sequential (one request per file). Upload percentage is real; backend processing shows stages
  and the real embedded-chunk count, not a time estimate.
- Re-uploading identical content is reported as a duplicate even if the earlier document failed; retry failed
  documents with `python -m docintel retry-failed` / `reprocess`.
- The existing `/search` response still contains `source_path` (unchanged for compatibility with the CLI and
  benchmark tooling); the web UI does not display it.
- Page jumps depend on the browser's PDF viewer honouring `#page=N` (Edge, Chrome and Firefox do).
- Light theme only (dark tokens exist but no toggle).
