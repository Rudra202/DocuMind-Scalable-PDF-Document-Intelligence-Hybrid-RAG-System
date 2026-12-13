# PROJECT_PROGRESS.md — DocuMind: Scalable PDF Extraction & Retrieval System

_Last updated: 2026-12-13 (B11)_

## 1. Current Position

| Item | Value |
|---|---|
| Current phase | Implementation (mentor-aligned MVP, 14–24 h deadline) |
| Last completed | **B0–B6 ✅ (2026-12-12; B3–B6 uncommitted on top of `f0be975`).** B4 OCR (Tesseract 5.3.4 in WSL). **B5: 10,000-PDF benchmark complete — 10,000/10,000 completed, 0 failed**, 24,122 pages, 45,830 chunks, 45,830 real embeddings, 50/50 scanned PDFs OCR'd; 2.46 PDFs/s · 11.25 chunks/s on AC; hybrid Recall@1 = MRR@10 = 1.00, p50 28.5 / p95 40.8 ms. B6: docs/BENCHMARK_RESULTS.md + docs updated. Tests **275 passed (default) + 6 benchmark, 0 failed, 0 skipped**. App DB unchanged |
| Blocker | None. |
| B11 (2026-12-13) | **Web application:** Next.js 16.5 + React 19 + TypeScript + Tailwind 4 + shadcn/ui dashboard in `frontend/` (Overview, Upload, Library, Search). New API: `POST /documents/upload` (raw PDF body → existing `register_paths`, SHA-256 dedupe before any write), `GET /documents`, `/documents/batch`, `/documents/{id}`, `/documents/{id}/file` (SHA-256-verified, Range, inline/attachment), `/stats`; CORS; no migration. Tests: backend **360 passed** + 6 benchmark deselected; frontend 28 passed (incl. 5 sidebar navigation regression tests; QA report of dead sidebar links not reproducible in Edge dev/prod), tsc/eslint/build clean; browser e2e in Edge (upload → queued → worker → completed → library → search → open at page 3 of 4 → identical download → duplicate). App DB unchanged (1 doc, 52 chunks); e2e used `docintel_test` + scratch data dir |
| B10 (2026-12-12) | **Launch readiness (docs only, no new features):** B3–B9 committed as `fc8fb77`. New docs: DEMO_GUIDE (every command re-run in an isolated `docintel_demo` database), PROJECT_SHOWCASE, CAREER_MATERIAL, INTERVIEW_PREPARATION (75 Q&A, code references verified), CODEBASE_WALKTHROUGH; README restructured (Mermaid architecture + ER diagrams, workflows, trade-offs). Verification: **313 passed** + 6 benchmark, compileall and pip check clean; demo ingestion 2/2 completed (19-page paper 8.8 s, 12-page image-only scan with OCR 30.1 s); API health, full-text, vector, hybrid and reranked search verified |
| B9 (2026-12-12) | **Evaluation + reranker:** qrels v3 = 157 questions (38 v2 unchanged + 119 new, all visually verified; 10 unanswerable). Default hybrid on 147 answerable: R@1 0.585 · R@5 0.816 · R@10 0.891 · MRR 0.687, p50 71 ms. Opt-in local reranker (MiniLM-L-6, Apache-2.0): 0.653 · 0.878 · 0.932 · 0.739 (p=0.04) but p50 1.5–2.1 s, +~1 GB RAM → **not default**. Tests **313 passed** + 6 benchmark. All DBs intact |
| B8 (2026-12-12) | **Tuning:** batch 16 vs 64 on AC: 894 s vs 995 s, 11.28 vs 10.14 chunks/s, peak worker RAM 1,670 vs 5,095 MB, 0 failures → default 16 (also set in local `.env`, backup kept). Full-text `all_else_coverage` (FTS MRR 0.578 → 0.733, p = 0.013) + quality-based re-OCR (17 garbled scan pages replaced, q35 fixed). Final hybrid R@1 0.632 · R@5 0.895 · R@10 0.974 · MRR@10 0.731 (B7 0.553 / 0.816 / 0.868 / 0.667); synthetic 10k unchanged. Tests **304 passed** + 6 benchmark. App DB and 10k DB unchanged |
| B7 (2026-12-12) | **Real-world validation:** 26 public PDFs (+duplicate, +2 image-only scan extracts) → 28/28 completed, 0 failed; hybrid Recall@1 0.553 · Recall@5 0.816 · MRR@10 0.667 on 38 hand-judged questions; 2 defects fixed (U+FFFE soft hyphens, embedding memory). Tests **276 passed** + 6 benchmark. App DB and 10k DB unchanged. See docs/REALWORLD_VALIDATION.md |
| Next | (1) User reviews the B9 report and the proposed commit breakdown; commit only after approval. (2) Second judge / more questions; cheaper reranking (page-level fusion, shorter passages, int8); abstention signal. |
| Overall completion | MVP scope complete (B0–B6); 100k+ scale and real-document quality are explicitly *not* proven |

Batches: **B0 infra ✅** · **B1 foundation ✅** · **B2 schema + ingestion + job queue ✅** · **B3 search + API ✅** · **B4 OCR ✅** · **B5 10k benchmark ✅** · **B6 results write-up ✅** · **B7 real-world validation ✅** · **B8 tuning ✅** · **B9 evaluation + reranker ✅** · **B10 launch docs ✅** · **B11 web application ✅**.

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
| Git | `git init -b main`; B1 committed as `2564ffa` |
| Virtual env | `.venv` with Python 3.12.10 |
| Licences | All 42 packages checked before install (§6). No copyleft code in the Windows binaries. |
| Code | config, hashing, extraction, chunking, embeddings (§8) |
| Tests | **26/26 passed** (§9) |
| Real-PDF pipeline | Public arXiv paper (15 pages): extract → chunk → embed → correct pages retrieved (§9) |
| Embedding model | `BAAI/bge-small-en-v1.5` (fastembed source: `Qdrant/bge-small-en-v1.5-onnx-Q`, quantized ONNX, 65 MB in `models/`) |

### Batch B0 — Infrastructure (in progress) — log
| Step | Result |
|---|---|
| Prep: psycopg 3.3.10 | ✅ installed after licence check |
| Prep: AC embedding benchmark | ✅ measured (§9); committed `bee7375` |
| C: `%USERPROFILE%\.wslconfig` | ✅ created (memory=6GB, processors=8) |
| A: `wsl --install --no-distribution` (2026-12-11) | ❌ **Failed, no system change.** Exit code 1, message "The Windows Subsystem for Linux is not installed. You can install by running 'wsl.exe --install'." No admin prompt. Cause: only the **inbox WSL launcher** exists (`wsl.exe` 10.0.26100.8737, no WSL app package); it supports only `--install` (no options), `--update`, `--status`, `--help`. Plain `--install` would also install the default distribution — not approved. |
| A, Option 1 step 1: `wsl --update` (2026-12-11) | ❌ **Failed, no system change.** Same exit code 1 and same "not installed… run 'wsl.exe --install'" message; no admin prompt. Stopped as instructed (unexpected behaviour). The inbox launcher accepts only plain `--install`. |
| Read-only check | winget v1.30.320 available; Microsoft Store present; WSL app package absent; Windows 11 Home 26H2 build 26300.10248 |
| A, Option A step 1: `winget install --id Microsoft.WSL -e --source winget` (2026-12-11) | Pre-check ✅ ID `Microsoft.WSL`, source winget, publisher Microsoft Corp., v3.0.5, MIT, installer = MSIX bundle from `github.com/microsoft/WSL/releases/download/3.0.5/`, SHA256 `98cb1219…` verified by winget. ❌ **Install failed, nothing installed:** `0x80073d28` "administrator privileges are required"; winget did not self-elevate, no admin prompt shown. |
| A, WSL package — installed manually by user in admin Windows Terminal (2026-12-11) | ✅ Verified by Claude (read-only): `wsl --version` → WSL 3.0.5.0, kernel 6.18.58.1-1, WSLg 1.0.79, MSRDC 1.2.7391, Direct3D 1.611.1-81528511, DXCore 10.0.26100.1-240331-1435.ge-release, Windows 10.0.26300.10248. Appx `MicrosoftCorporationII.WindowsSubsystemForLinux` 3.0.5.0, publisher CN=Microsoft Corporation. `WSLService` running (Automatic). `wsl --list -v`: no distributions installed ✅. User's installer output not received in chat. |
| `wsl --status` | Default Version 2. "WSL2 is unable to start since virtualization is not enabled… ensure the 'Virtual Machine Platform' optional component is enabled and virtualization is turned on in firmware. Enable 'Virtual Machine Platform' by running: `wsl.exe --install --no-distribution`." WSL1 also unavailable (optional component off) — not needed. |
| PostgreSQL check after install | Unchanged: 5432 (PID 6060), 5433 (PID 6020), 5434 (PID 6108); 5435 free |
| A (next) | `wsl --install --no-distribution` to enable Virtual Machine Platform → **awaiting user approval**; then manual reboot. If WSL2 still won't start after reboot, check CPU virtualization (Intel VT-x) in firmware/BIOS. |
| Reboot | Not done. Windows also has pending update reboot. |
| WSL re-verify after reboot (2026-12-11) | ✅ `wsl --version` → WSL 3.0.5.0, kernel 6.18.58.1-1, WSLg 1.0.79, Windows 10.0.26300.10251. `wsl --status` → Default Version 2; the earlier "virtualization not enabled" error is gone (WSL1 still unavailable — not needed). No distributions before B. |
| B: `wsl --list --online` (2026-12-11) | ✅ `Ubuntu-24.04` ("Ubuntu 24.04 LTS") listed |
| B: `wsl --install -d Ubuntu-24.04 --no-launch` (2026-12-11) | ✅ Exit 0, "Distribution successfully installed". `--no-launch` used because the first launch asks for the Linux username/password interactively, and the user does that step. No reboot, no admin prompt. |
| B: verify `wsl --list --verbose` | ✅ `* Ubuntu-24.04  Stopped  2`, so **WSL version 2** and the default distro. State is Stopped because it has not been launched yet; it will show Running after the user's first launch. `wsl --status` → Default Distribution: Ubuntu-24.04 |
| Checks after B | PostgreSQL still listening: 5432 (PID 5152), 5433 (PID 6832), 5434 (PID 7240) — new PIDs are from the reboot, not this step; 5435 free. `.wslconfig` unchanged (memory=6GB, processors=8, last written 12:47). No Docker/PostgreSQL installed; no project config changed. |
| B (user, next) | Run `wsl -d Ubuntu-24.04` and create the Linux username/password, then `wsl -l -v` should show Running, 2 |
| D (revised): tool choice | User selected **Docker Desktop with the WSL2 backend** in place of Docker Engine inside Ubuntu (AD-06 revised). Read-only pre-install check (2026-12-11): compatible, no conflicting Docker/Rancher/Podman, Virtual Machine Platform enabled, hypervisor running, 5435 free. Licence flagged: Docker Desktop is proprietary (free only for personal/education/non-commercial OSS/small business < 250 staff and < $10M revenue). The user has not stated in chat whether the organisation qualifies. |
| D: Docker Desktop install (user, 2026-12-11 ~17:38) | ✅ User installed it and ran `docker run hello-world` successfully. Claude verified (read-only): **Docker Desktop 4.102.0, per-user install** in `%LOCALAPPDATA%\Programs\DockerDesktop` (HKCU uninstall entry; no `docker-users` group, no services). Docker client and server 29.10.1, linux/amd64. Context `desktop-linux` (active). Licence terms accepted in the app (`LicenseTermsVersion 2`). AutoStart = false. User PATH has `…\DockerDesktop\resources\bin` (Claude's shell predates it, so `docker` needed the full path). |
| D: resource inspection (read-only, 2026-12-11) | ⚠️ **Backend is Docker VMM, not WSL2.** `settings-store.json` and `install-settings.json` → `EngineTypeWindows: "docker-vmm"`; install log: feature flag `DockerVMMv2ByDefault: True` → "Selected backend mode: docker-vmm". `wsl -l -v --all` shows only Ubuntu-24.04, with no `docker-desktop` distro. **`docker info`: MemTotal 2,053,890,048 B = 1.913 GiB, NCPU 22**, kernel 7.0.14-linuxkit, overlayfs, cgroup v2. So `.wslconfig` (6 GB / 8 CPUs) does **not** apply to Docker; Docker VMM memory is set in Docker Desktop settings. Disk image `%LOCALAPPDATA%\Docker\vm-data\DockerDesktop.raw` has a logical size of about 354 GiB (sparse; real usage is far smaller). Containers: 1 (exited hello-world). Images: hello-world. Volumes: 0. Host RAM free 17.3 / 31.4 GB; C: 218.3 GB free. `.wslconfig` unchanged. PostgreSQL 5432 (5152), 5433 (6832), 5434 (7240) untouched; **5435 free and reserved**. |
| D: backend decision | User decided: **Docker Desktop with the WSL 2 based engine**. The user switched it in the Docker Desktop GUI; Claude made no change. |
| D: verify WSL 2 backend (read-only, 2026-12-11) | ✅ `settings-store.json` → `EngineTypeWindows: "wsl2"` (`install-settings.json` still records the installer's original `docker-vmm`; the saved setting overrides it). No admin policy locks the setting. `wsl -l -v --all`: `Ubuntu-24.04` Stopped, **WSL 2** (default) · `docker-desktop` Running, **WSL 2**. `docker info`: **NCPU 8, MemTotal 6,215,585,792 B ≈ 5.79 GiB**, kernel 6.18.58.1-microsoft-standard-WSL2. This matches `.wslconfig` (memory=6GB, processors=8; unchanged). With the WSL 2 engine, limits come only from `.wslconfig` and are shared with Ubuntu-24.04; Docker's Resources sliders do not apply. WSL 2 engine: 0 containers, 0 images, 0 volumes. |
| D: old Docker VMM disk | Kept, **not deleted**: `%LOCALAPPDATA%\Docker\vm-data\DockerDesktop.raw` (sparse; logical ≈ 354 GiB) holds only the earlier hello-world image and container. It is separate from the WSL 2 engine's disk (`%LOCALAPPDATA%\Docker\wsl`); per Docker docs, images, containers and volumes do not move between VMMs. Deleting it needs separate approval. |
| D: ports | PostgreSQL 5432 (PID 5152), 5433 (6832), 5434 (7240) untouched. **5435 free, reserved** for the project's isolated PostgreSQL + pgvector. |
| D: licence | **W-4 unresolved — NOT cleared** (§7). |
| E: Compose setup (2026-12-11) | ✅ **Written, not started.** `docker-compose.yml`: `pgvector/pgvector:0.8.7-pg17-trixie@sha256:89947206…` (tag and digest from Docker Hub, 2026-12-11; 1.0.0 skipped because it was 3 days old), ports `127.0.0.1:5435:5432` only, named volume `docintel_pgdata`, `pg_isready` healthcheck, `restart: unless-stopped`, credentials from `.env`, `shm_size 1g`, tuned for ≈5.8 GiB (shared_buffers 1GB, maintenance_work_mem 1GB). Static check (YAML parse) ✅. `.env` created with a random password (never printed; git-ignored ✅). |
| E: start + verify | ⛔ **BLOCKED by W-4**: the user answered "No / not sure yet" to licence eligibility, so Docker was **not used** for the project. No image pulled; no container, volume or database created. |
| F | Not started (depends on E) |

### Batch B2 — Schema, ingestion, job queue, bulk ingestion (2026-12-11) — code complete, DB verification BLOCKED
Baseline before changes: branch `main` @ `bee7375`; Docker engine WSL 2 (8 CPUs, 5.79 GiB), Compose v5.8.1, 0 containers, images or volumes; 5435 free; B1 tests 26/26.

| Area | What was built (details in docs/) |
|---|---|
| Schema (migrations 0001, 0002) | `documents` (sha256 UNIQUE, statuses, OCR status, JSONB metadata, error fields), `document_sources` (provenance per path), `pages`, `chunks` (stable `chunk_key`, composite FK so a chunk can't point at another document's page, generated `tsvector` + GIN), `embeddings` (`vector(384)`, `is_real`), `ingestion_jobs` (attempts, max_attempts, available_at, lease, error_history, one-active-job partial UNIQUE). HNSW cosine index (m=16, ef_construction=64). Migrations are checksummed, reversible, and run under an advisory lock. |
| Ingestion | discover (recursive, lazy) → validate → SHA-256 → dedupe → store original → register (batched `unnest` + `ON CONFLICT`) → job → extract (pypdfium2) → pages → chunks (B1, never cross pages) → local embeddings (batches of 256) → completed. Invalid files are registered as `failed` with an `error_code`, not dropped. |
| Queue + workers | `FOR UPDATE SKIP LOCKED` claim; lease (30 min) with fencing on every write; exponential backoff (30 s × 2^n, ±20 %, max 1 h); 3 attempts; permanent failure for bad PDFs; lease-expiry recovery; graceful Ctrl+C (unstarted jobs released); profiles performance 2×8 / light 1×8; JSON logs; progress every 15 s. |
| Bulk | `python -m docintel ingest DIR [--limit N] [--profile light]`: bounded batches, resume without re-hashing (path + size + mtime), counts for registered / duplicates / already_known / invalid / unreadable. |
| Config + security | Central `Settings`. Refuses ports 5432–5434 and non-loopback hosts (local_only). Password required from `.env` (no hard-coded default). Model loaded offline (`local_files_only`, `HF_HUB_OFFLINE`). Parameterised SQL only. Explicit transactions. |
| B1 changes | `PDFValidationError.code` (encrypted / corrupt / empty / too_large / not_pdf / not_found / no_pages); embedder `local_files_only` and a `create_embedder` factory (fake/real, dimension check). Existing behaviour and tests unchanged. |
| Docs | README.md, docs/ARCHITECTURE.md, docs/DATABASE.md (start/stop, migrations, schema, backup/restore), docs/INGESTION.md |

**Verified offline:** unit tests; local model loads with no network; `Settings` pickles for spawned workers; Compose YAML static check.
**Not verified:** every SQL statement, migration, constraint, queue behaviour and the multi-process run against a real PostgreSQL. The 48 integration tests are written but are SKIPPED as BLOCKED.

### B2 pre-integration audit (2026-12-11) — offline only, Docker NOT started
Two passes: Claude's own review, then an independent reviewer agent given only the code and the requirements. Every reviewer finding was checked against the code before any fix.

| # | Sev. | Finding | Fix | Regression test |
|---|---|---|---|---|
| R1 | **High** | Integration fixtures could wipe the APP database: with `DOCINTEL_DATABASE_URL` set, `dsn()` ignored `db_name`, so `migrate_down(0)` + TRUNCATE would hit the real DB | Fixtures skip (BLOCKED) when the URL is set; `assert_is_test_database()` checks `current_database()` before any destructive step; `effective_db_name()` | offline ✅ |
| F1 | High | `storage_path` was relative to the working directory, so originals were unusable from another folder after the source was deleted | Store root, `data_dir` and `model_cache_dir` resolved to absolute paths; worker also checks the configured store | offline ✅ + DB ⛔ |
| R2 | Med | URL query params (`?host=`/`?port=`) or multi-host URLs bypassed the 5432–5434 and local-only guard | Parsed with libpq (`conninfo_to_dict`); every host, hostaddr and port checked; multi-host and socket refused; password never echoed | offline ✅ (6 cases) |
| F2 | Med | The source file was accepted on size only, so same-size changed bytes could be ingested under the old SHA | SHA-256 verified before extraction | DB ⛔ |
| R6/F3 | Med | `reprocess` vs worker: lost reset (stale snapshot) and jobs↔documents deadlock | `reprocess` locks job rows first (same order as the worker); worker locks the doc row while reading state and refuses to complete if extraction was reset (`ExtractionReset`, retried) | DB ⛔ ×3 |
| R5 | Med | Changed file at the same path: old document lost its provenance and looked current | `document_sources` keeps history (`superseded_at`, unique per path+document, one current per path) | DB ⛔ ×2 |
| R3 | Med | Pre-1970 mtime (Windows `OSError`) or an undecodable filename aborted the whole run | `mtime_utc()`; per-file isolation | offline ✅ |
| R4 | Med | Unreadable files were only counted, not logged | Always logged | offline ✅ |
| F4/R7 | Med | A DB outage killed workers (claim loop, `run_one`, release) | Reconnect with backoff (~10 min); lost connection mid-job → lease; deadlock → normal retry (not a lost connection) | offline ✅ ×5 |
| F9 | Med | No page limit per document | `DOCINTEL_MAX_PAGES` = 5000 (`too_many_pages`) | offline ✅ |
| R8 | Low/med | Progress ran `count(*)` on the embeddings table every 15 s | Uses `documents` (≤10k rows) | — (performance) |
| R9 | Low | `retry-failed` revived failures that a later success superseded; ignored ids were silent | Newest job per document only; ignored ids reported | DB ⛔ |
| R11 | Low | No force-quit; waits not interruptible on Windows | 2nd Ctrl+C exits (130); sliced waits | offline ✅ |
| R14 | Low | `reprocess --sha256`: bpchar/text mismatch (no index use), case-sensitive | `::bpchar[]`, input lower-cased; unknown ids reported | DB ⛔ |
| R15 | Low | `real_embedder` test fixture could download the model | `local_files_only=True` | (existing model tests) |
| R16 | Low | Two concurrent registrations could deadlock | Rows written in sorted order | — (needs concurrent DB) |
| R17 | Low | Paths > ~2.7 KB would exceed the btree limit | Unique index on `md5(path)` | DB ⛔ |
| F5–F8, F10, F11 | Low | Requeued doc left `processing`; same path twice in a batch; touched file counted as duplicate; vectors at 8 digits (now exact float32); `migrate status` had side effects | Fixed | offline ✅ / DB ⛔ |

**Checked, not bugs:**
- R18, duplicate chunk spans: a property test over 20 random configs found none.
- psycopg typing of params, arrays and `make_interval`: confirmed by the reviewer against the installed adapters.
- Multi-statement migrations: use the simple protocol (confirmed in psycopg source).
- pypdfium2 text decoding: uses `errors="ignore"`.
- Logging `extra=` keys: none collide.
- Lease fencing: every write is fenced.

**Documented, not fixed (low):**
- R10: completion is checked per model name; 0-chunk OCR documents show `completed`.
- R12: workers still running after the 30 s join on the error path.
- R13: CWD-relative `.env` and paths.
- R19: 0002 uses `CREATE INDEX`, not `CONCURRENTLY`.

**Schema note:** migration 0001 was edited in place (`document_sources`). This is safe only because it has never been applied to any database. From the first `migrate up` on, the checksum guard forbids such edits.

### B2 final pre-integration validation (2026-12-11) — offline, Docker NOT started
| Check | Result |
|---|---|
| `compileall src tests` | OK |
| `pip check` | No broken requirements |
| `pytest -rs` | **102 passed, 61 skipped (all BLOCKED integration), 0 failed** |
| Static checks | No linter installed (none added: no new dependencies). A stdlib AST unused-import scan found 1 unused import in `tests/test_review_regressions.py`, now removed |
| `git diff --check` | No whitespace errors (only Git's LF→CRLF notices); untracked files: no trailing whitespace |
| Migrations | Order 0001 → 0002, both reversible. Down order respects FKs. Up files contain no destructive statements (only `ON DELETE CASCADE` FK clauses). Downs drop only their own objects, without `CASCADE`, and keep `vector` and `schema_migrations`. Checksums are on newline-normalised text: 0001 `97e30cf0bda86645…`, 0002 `dba01fc67b271f2e…`. PG17: `gen_random_uuid`, stored generated columns (`md5`, `to_tsvector('english', …)`), `EXECUTE FUNCTION`. pgvector 0.8.7: `vector(384)`, `hnsw` + `vector_cosine_ops`. Dimension 384 is consistent across schema, config and model. 0001 is documented as immutable after first application (docs/DATABASE.md). |
| Test isolation (code inspection) | All integration connections derive from `_test_database`, which runs only if: no `DOCINTEL_DATABASE_URL` → port 5435 → `dsn()` refuses 5432–5434 and non-loopback → `effective_db_name() == <db>_test` → server `current_database()` check before `migrate_down` and before every `TRUNCATE`. Unsafe or missing config fails closed: BLOCKED skip, or an error before any connection. Destructive steps cannot reach the application DB. |
| Runbook | **docs/RUNBOOK_INTEGRATION.md**: exact PowerShell from the project root; health wait; binding and PID checks; migrate/check; SQL verification; 61-test run; full regression; persistence; safe shutdown; failure handling |
| Real-PDF plan | In the runbook. **Gap:** the B1 arXiv copy no longer exists on this machine (it was in a temporary folder), and its version and SHA-256 were never recorded. The plan pins v7, records the hash, and needs **approval to download** (public paper). Pass criteria are B1's values: 15 pages, ≈52 chunks, 384-d real vectors, top hit p.5 ("attention heads") and p.8 ("BLEU En-De"). |

**Remaining blockers:**
1. W-4 Docker Desktop licence.
2. Approval to re-download the public arXiv PDF.

No application logic was changed in this step.

### Route C — standalone Docker Engine in WSL Ubuntu-24.04 (2026-12-11)
**Decision:** the user chose route C after the official licence review. Docker Desktop's free tier was not confirmed for a mentor-assigned internship: "Developer Use" excludes use "in connection with … engagement by a company, organization, or institution … whether paid or unpaid", and the organisation's size and revenue are unknown. Docker Engine is Apache-2.0.

| Step | Result |
|---|---|
| Preflight (read-only) | Ubuntu 24.04.5 LTS (noble, amd64), kernel 6.18.58.1-microsoft-standard-WSL2, **systemd running** (`/etc/wsl.conf` `systemd=true`). No Docker of any kind in Ubuntu. **No Linux user account yet** (first-run setup pending; not needed: Engine runs as root). Docker Desktop: app was running with its engine stopped, and no WSL-integration key in settings, so integration probably defaults to Ubuntu. Ports: 5432/5433/5434 = PIDs 5152/6832/7240, 5435 free on Windows and WSL. `.env` (1,921 bytes) and `docker-compose.yml` intact. |
| Docker Desktop closed | The user's tray "Quit" did not take effect; **with the user's approval** Claude closed the app processes (graceful close, then stop). Settings, VM, disks, images and volumes untouched: `settings-store.json` last written 19:41 (before this task) with unchanged content; `DockerDesktop.raw` 18:06; `Docker\wsl\*.vhdx` 18:12; `docker-desktop` distro stayed Stopped. |
| Install (official apt repo) | Docker GPG key fingerprint `9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88` **verified** before use. Source `https://download.docker.com/linux/ubuntu noble stable` (deb822, signed-by keyring). Installed: **docker-ce 5:29.10.2-1~ubuntu.24.04~noble, docker-ce-cli 29.10.2, containerd.io 2.4.3-1, docker-compose-plugin 5.8.1-1** (all Apache-2.0). `docker` + `containerd` services **enabled and active**. No buildx, no images pulled, `hello-world` not run (it would pull an image). |
| Verification | Server `OperatingSystem=Ubuntu 24.04.5 LTS` (not "Docker Desktop"), engine/API 29.10.2/1.57, overlayfs, systemd cgroup v2, 8 CPUs / 5.79 GiB (from `.wslconfig`). CLI `/usr/bin/docker` from `docker-ce-cli`. Socket `/var/run/docker.sock` served by `dockerd -H fd://`. No `/mnt/wsl/docker-desktop`. 0 images, 0 containers, 0 volumes. `docker compose config --quiet` on the project: OK. |
| Connectivity (no container) | A temporary 25 s Python listener on WSL `127.0.0.1:5435` was **reachable from Windows** at `http://127.0.0.1:5435` and `http://localhost:5435` (HTTP 200, via `wslrelay` bound to Windows 127.0.0.1 only). `[::1]` is not forwarded, so the app uses 127.0.0.1. A first attempt failed (relay start-up timing). After the probe, 5435 was free again on both sides; 5432–5434 unchanged. |
| WSL idle stop | Ubuntu stopped by itself after ≤45 s idle, which stops `dockerd` and would stop the DB. `.wslconfig` was not changed. The runbook keeps a hidden `wsl … sleep infinity` session open while the DB is in use, and stops PostgreSQL cleanly before releasing it. |
| Docs | RUNBOOK, DATABASE.md and README now use the `dk` helper (`wsl -d Ubuntu-24.04 -u root --cd <project> -- docker …`). **Never the Windows `docker.exe`**, which is Docker Desktop's CLI. |

### First database run — E + B2 verified (2026-12-11)
Runtime: standalone Docker Engine 29.10.2 in WSL Ubuntu-24.04 via the `dk` helper. Docker Desktop stayed closed (0 processes throughout). Steps followed docs/RUNBOOK_INTEGRATION.md.

| Step | Result |
|---|---|
| 0. Baseline | No `DOCINTEL_DATABASE_URL` (environment or `.env`). Engine identity `Ubuntu 24.04.5 LTS | 29.10.2`. 0 images, containers and volumes. Ports 5432/5433/5434 = PIDs 5152/6832/7240, 5435 free. Offline suite 102 passed. Keep-alive WSL session started. |
| 1. Start | `compose config` OK. Image `pgvector/pgvector:0.8.7-pg17-trixie@sha256:89947206…` pulled (digest matches the pin). Network `docintel_default`; volume **`docintel_pgdata` created (new)**; container `docintel-db` **healthy**. **Binding: only `127.0.0.1:5435`**: PortBindings `{"5432/tcp":[{"HostIp":"127.0.0.1","HostPort":"5435"}]}`, WSL `docker-proxy` on 127.0.0.1:5435, Windows `wslrelay` on 127.0.0.1:5435. Ports 5432–5434 unchanged. No conflicts. |
| 2. Migrate | `migrate up` → applied [1, 2]; second run → []. `check` → ok (PostgreSQL **17.12**, pgvector **0.8.7**, `vector(384)`, checksums OK). Verification SQL: checksums `97e30cf0bda86645` / `dba01fc67b271f2e` (as documented), all 25 indexes present, settings shared_buffers 1 GB / maintenance_work_mem 1 GB / work_mem 32 MB / max_connections 50. **0001 and 0002 are now immutable.** |
| 3. Integration | **First attempt hung** in `test_two_worker_processes_drain_the_queue`: all 10 jobs succeeded, then the parent blocked forever in `shared_stop.set()` (faulthandler stack: `multiprocessing/synchronize.py` `notify`). **Bug B2-R20 (high):** each worker's thread was blocked in `multiprocessing.Event.wait()`; when a worker exits during that wait it stays counted as a sleeper, and `Event.set()` waits for it forever. **Every `docintel ingest` run would have hung at the end.** Fix: workers poll `is_set()` (`worker.watch_shared_stop`). Regression `tests/test_worker_stop_regression.py` (2 tests, offline, real spawned processes); control experiment: the old pattern blocks `set()` (True), the fix does not. Rerun: **61 passed, 0 failed, 0 skipped (13.2 s)**. Log: `data/integration_run.log`. |
| 4. Full regression | **165 passed, 0 failed, 0 skipped (16.3 s)** = 104 offline + 61 integration. `compileall` OK. Log: `data/full_regression.log`. |
| Isolation | The application DB `docintel` has the schema (7 tables) and **0 rows**; all test writes went to `docintel_test`. Databases: docintel, docintel_test, postgres. One volume. Nothing deleted or recreated. |
| Shutdown | `dk compose stop` → `docintel-db` **Exited (0)** (clean). Keep-alive released. 5435 free again; 5432–5434 unchanged. |
| Runbook fixes | PowerShell does not forward piped stdin through `wsl.exe` to `docker exec` (psql received nothing, silently), so SQL now lives in `docs/sql/verify_db.sql` and `docs/sql/real_pdf_check.sql`, run with `dksql` (redirect inside Ubuntu). Expected totals updated (165). Integration command adds `-o faulthandler_timeout=120`. |

### Real-PDF test — arXiv 1706.03762v7 (2026-12-11) — ACTUAL RESULTS
| Item | Value |
|---|---|
| Source | `https://arxiv.org/pdf/1706.03762v7` ("Attention Is All You Need", v7). HTTP 200, `application/pdf` |
| File | `data/inbox/arxiv/1706.03762v7.pdf` (git-ignored), **2,215,244 bytes** |
| SHA-256 | **`bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697`** (PowerShell `Get-FileHash` = Python `sha256_file` = `documents.sha256`) |
| Pre-ingest validation | `%PDF-1.5` header; `validate_pdf` OK; opens unencrypted; 15 pages; 0 OCR-flagged; 39,588 chars (same as B1, so B1 very likely used v7); producer pdfTeX-1.40.25 |
| Runtime | Standalone Docker Engine 29.10.2 (Ubuntu WSL) only. Docker Desktop 0 processes throughout. Existing container restarted on the existing volume; healthy; bound only to `127.0.0.1:5435`; `check` ok. Ports 5432–5434 unchanged |
| Ingestion | `python -m docintel ingest data\inbox\arxiv --profile light` (1 process × 8 threads, `fastembed`, local-only). Registered 1, jobs 1, succeeded 1 (attempt 1), worker exit 0. Wall 7.9 s, including ~2 s model load. Extract 0.166 s; **embed 52 chunks in 3.70 s (≈14.0 chunks/s)**; job total 4.03 s |
| Rows | documents 1 (`completed`, extraction `completed`, OCR `not_needed`); **pages 15**; **chunks 52** (52 distinct `chunk_key`s, index 0–51, 1–6 per page, 246–999 chars); **embeddings 52, all `is_real`**, model `BAAI/bge-small-en-v1.5`, **dims 384–384**, L2 norm 1.00000; `chunks_crossing_pages` = **0**; 1 current source path; original stored at `data\originals\bd\bdfaa68d….pdf` (absolute path, same size) |
| Retrieval "attention heads" | #1 **page 5**, chunk 17, cosine distance 0.2638: "3.2.3 Applications of Attention … The Transformer uses multi-head attention in three different ways". #2 p.5 ch16 (0.2876, multi-head mechanics); #3 p.3 ch12 (0.2887); #4 p.13 ch49 (0.2934, attention visualisations); #5 p.4 ch13 (0.3083, Figure 2 multi-head) |
| Retrieval "BLEU English-to-German" | #1 **page 8**, chunk 30, cosine distance 0.2758: contains "6.1 Machine Translation — On the WMT 2014 English-to-German translation task … new state-of-the-art BLEU score of 28.4". #2 p.8 ch29 (0.3276, Table 2 BLEU); #3 p.1 ch1 (0.3367, abstract); #4 p.8 ch31 (0.3491); #5 p.9 ch33 (0.3715, Table 3) |
| Agreement with B1 | Pages and chunks (15/52) and top pages (5/8) match B1. They were measured, not forced |
| Idempotency | Re-running the same ingest: `already_known` 1, registered 0, jobs 0, 0 chunks embedded; row counts unchanged (1/15/52/52, jobs 1, sources 1) |
| Regression after ingest | Full suite **165 passed, 0 failed, 0 skipped** (14.1 s); real-model tests 4/4. The application DB was untouched by the tests (still 1/52/52) |
| Shutdown | `dk compose stop` → Exited (0); volume `docintel_pgdata` preserved (74 MB, includes `docintel_test`); keep-alive released; 5435 free |
| Bugs found | **None** in ingestion or retrieval. Two non-bugs, both mine: PowerShell 5.1's `2>` wraps native stderr lines (runbook now says to capture via cmd or Bash), and an ad-hoc norm query with the wrong operator (redone with `vector_norm`) |
| Logs (git-ignored) | `data/real_pdf_ingest.json`, `data/real_pdf_ingest.log`, `data/real_pdf_reingest.log`, `data/post_ingest_regression.log` |

### Persistence and recovery (step F) — 2026-12-12 — ACTUAL RESULTS
Method: a read-only fingerprint (`docs/sql/persistence_snapshot.sql` plus a volume/container/hash script) taken three times and diffed. Saved to `data/persistence_{1_baseline,2_recreated,3_wsl_restart}.txt` (git-ignored). Standalone Engine only; Docker Desktop had 0 processes throughout.

| Check | Baseline | After container recreation | After full `wsl --shutdown` |
|---|---|---|---|
| Container | `33bfa8c27a54` (created 2026-12-11 15:05Z) | **new** `a58c97584be2` (`docker rm` of the container only, then `compose up -d`) | same `a58c97584be2`, restarted |
| Health | healthy | healthy | healthy (Ubuntu rebooted 18:54:17Z; `docker`/`containerd` auto-started by systemd) |
| Volume | `docintel_pgdata`, created 2026-12-11T15:05:23Z, 75,868,255 B | same name and creation time, 75,835,487 B | same, 75,835,487 B |
| Cluster `system_identifier` | 7718062775833411623 | identical | identical |
| documents / pages / chunks / embeddings | 1 / 15 / 52 / 52 | identical | identical |
| jobs / sources | 1 / 1 | identical | identical |
| pages / chunks / embeddings md5 | `dbde5fe8…` / `c174c391…` / `e0a87912…` | identical | identical |
| Document SHA-256 (DB, inbox, stored copy, Windows `Get-FileHash`) | `bdfaa68d…df697` ×4 | identical | identical |
| Migrations / HNSW index valid / dims | 1:97e30cf0…, 2:dba01fc6… / true / 384–384 | identical | identical |
| `server_started` | 18:52:49Z | 18:53:19Z (restart proven) | 18:54:26Z (restart proven) |
| Binding | `{"5432/tcp":[{"HostIp":"127.0.0.1","HostPort":"5435"}]}` | identical | identical |

- Diffs of all data lines: **baseline = recreated = WSL-restart (IDENTICAL)**.
- The 32 KB volume-size change is PostgreSQL housekeeping files around a clean shutdown; table data is proven unchanged by the checksums.
- Post-restart functional check: the query plan uses `embeddings_hnsw_cosine_idx`, and "BLEU English-to-German" still returns page 8, chunk 30.
- Ports: 5432/5433/5434 = PIDs 5152/6832/7240 at every step; 5435 bound to 127.0.0.1 only (WSL `docker-proxy` and Windows `wslrelay`), free after shutdown.
- `docker compose down -v` was never used; the volume was never deleted or recreated.
- End state: `docintel-db` Exited (0), volume preserved, keep-alive released.
- **No defects found. No code changes.**

### Batch B3 — Hybrid search + FastAPI (2026-12-12) — baseline commit `f0be975`
| Area | Result |
|---|---|
| Dependencies (licences read from package metadata *before* install) | fastapi 0.167.0 (MIT), starlette 1.10.0 (BSD-3), uvicorn 0.56.0 (BSD-3, no extras), psycopg-pool 3.3.4 (LGPL-3.0-only, same as psycopg/W-6), annotated-doc 0.0.7 (MIT), **opentelemetry-api 1.46.1 (Apache-2.0)**: required by FastAPI, API package only (no SDK, no exporter, no network); `serve` also sets `OTEL_SDK_DISABLED=true`. Dev: httpx 0.29.0 (BSD-3, already present). `pip check` clean |
| `search.py` | Full-text `websearch_to_tsquery('english')` on `chunks.tsv` (GIN), `ts_rank_cd`, all-terms with any-term fallback (sanitised OR). Vector `<=>` on HNSW for the query model only, `hnsw.ef_search ≥ 2×candidates`, `hnsw.iterative_scan = strict_order`. RRF (k=60) with deterministic ties; one metadata query. Eligibility: `status='completed'` and ≥1 current source path (stale/reprocessing docs excluded). Degrades to full-text with a warning if the model is unavailable or no embeddings exist |
| `api.py` | `GET /health` (ok / degraded / 503 unavailable), `POST /search` + `GET /search`, pydantic validation (extra fields forbidden), psycopg_pool (1–4), embedder loaded at startup and shared under a lock. Errors: 422 validation, 503 DB down or vector model missing, 500 with opaque `ref` (no DSN/SQL/stack in responses) |
| CLI | `python -m docintel search "…" [--mode] [--top-k] [--json]`, `python -m docintel serve` (refuses non-loopback hosts in local_only) |
| Config | `DOCINTEL_SEARCH_*`, `DOCINTEL_API_*` with validation (top_k ≤ max ≤ candidates cap; API port cannot be 5432–5435; loopback host) |
| Offline tests | **161 passed** (104 B1/B2 + 57 new: RRF maths/ties/dedupe, query normalisation, tsquery sanitising, candidates, settings, service orchestration with stubbed SQL, API validation/structure/error mapping with a stub service) |
| Database tests (`docintel_test`) | **84 passed** (61 B2 + 23 new `test_search_db.py`: full-text right page, any-term fallback, odd/hostile queries never error, GIN and HNSW used, vector exact match, hybrid equals independent RRF recomputation with no duplicates, metadata offsets map to page text, top_k/candidates, stale and reprocessing docs excluded, missing embeddings → full-text, model missing → degraded, empty DB, search never writes, API end-to-end, API 503 on DB down, model-missing startup, real-model hybrid → page 2) |
| Full suite | **245 passed, 0 failed, 0 skipped/blocked** |
| Real data (app DB, read-only) | "attention heads" → p.5 (fts#1 + vec#2); "BLEU English-to-German" → p.8 Table 2 and p.8 "WMT 2014 English-to-German … BLEU 28.4" (exact RRF tie, broken deterministically); "label smoothing" → p.8 (fts#1 + vec#1) |
| Latency (warm API, 50 req/mode, 52 chunks) | fts p50 2.0 / p95 4.0 ms; vector 19.0 / 21.4 ms; hybrid 20.3 / 23.0 ms (server-side). Query embedding ≈14 ms dominates. Cold first request was 1.19 s → fixed by loading the model at startup. Not measured at 10k scale (B5) |
| App DB integrity | Fingerprint before vs after B3: **identical** (1/15/52/52, page/chunk/embedding md5, doc sha256, migrations, cluster id, volume, PDF hashes). Migrations untouched |
| Issues found and fixed during B3 | (a) My own test assumed exact-text fake embeddings for a multi-line chunk, but queries are whitespace-normalised; the test now uses a single-line chunk with an explicit assertion (not a code bug). (b) A vacuous RRF tie assertion was replaced with exact tie cases. (c) Cold-start latency (model loaded on the first request) → loaded at startup; tests for degraded startup added |
| Runtime hygiene | API server ran on 127.0.0.1:8000 only and was stopped afterwards; DB stopped cleanly (Exited 0); volume preserved; 5432–5434 unchanged; Docker Desktop 0 processes |

### Batch B4 — OCR fallback (Tesseract) — uncommitted
| Area | Result |
|---|---|
| Engine | Tesseract **5.3.4** from Ubuntu-24.04 (`apt-get install tesseract-ocr`, Apache-2.0) via `wsl.exe … tesseract`, or a native `tesseract` on PATH / `DOCINTEL_OCR_COMMAND`. PNG on stdin, text on stdout; nothing leaves the machine |
| `ocr.py` + `processing.py` | Only pages with < `DOCINTEL_OCR_MIN_CHARS` (20) extracted characters are rendered (300 dpi, grayscale, pixel cap) and OCR'd; longer of OCR/extracted text kept; page and document OCR status recorded; OCR failures never fail a document; cap `DOCINTEL_OCR_MAX_PAGES` (200); `reprocess` after installing Tesseract |
| Tests (counted 2026-12-12) | **28** OCR tests: 17 offline (`test_ocr_units.py`: flags, merge rules, render cap, page isolation, command resolution, settings, error mapping) + 11 database (`test_ocr_db.py`), of which **3 use real Tesseract** on generated scanned and mixed PDFs (pipeline, chunking, embedding and search) |
| Measured | ≈ 0.6 s per A4 page via WSL; 10k benchmark: 125/125 scanned pages OCR'd, 0 text pages sent to OCR |

### Batch B5 — 10,000-PDF benchmark (2026-12-12) — ACTUAL RESULTS (full detail: docs/BENCHMARK_RESULTS.md)
| Area | Result |
|---|---|
| Corpus | `benchmarks/generate_pdfs.py`, seed 20261212: 10,000 PDFs / 24,122 pages / 62.0 MB, 50 image-only (125 pages), unique needle sentence per document (manifest = ground truth). All 10,000 SHA-256 re-verified after the run |
| Database | Separate `docintel_bench` on 127.0.0.1:5435 (pilot: `docintel_pilot_bench`, 300 PDFs) |
| Outcome | **10,000 completed, 0 failed, 0 unfinished**; 10,000 distinct SHA-256 / sources / jobs (no duplicates); 24,122 pages, 45,830 chunks, 45,830 embeddings (all `is_real`, bge-small-en-v1.5, 384-d); 0 chunks without vector or crossing pages; 50/50 scanned docs OCR `completed` |
| Interruption + resume | Segment 1 (AC): 6,295 docs in 2,557 s, then stopped by **system memory pressure** (Windows free RAM 244 MB; pipeline ≤ 778 MB). Resumed 11.7 h later with `--resume`: 0 files re-registered, 2 expired leases recovered (`lease_expired`), their 2nd attempt embedded only the 13 missing vectors. Attempts: 9,998 × 1, 2 × 2 |
| Throughput | Total processing 4,709 s. **AC: 2.46 docs/s · 5.92 pages/s · 11.25 chunks/s** (7,988 docs / 3,247 s). **Battery: 1.38 docs/s · 6.36 chunks/s** (2,012 docs / 1,462 s; CPU throttled to ≈ 50 %). Projection: ≈ 68 min uninterrupted on AC |
| Resources | System CPU ≈ 79–87 % on AC; pipeline Python ≤ 778 MB private; WSL VM ≤ 2.9 GB |
| Storage | DB 8.6 → 342.7 MB (HNSW 89.5 MB, GIN 15.2 MB, embeddings table 163.4 MB, chunks 98.8 MB) |
| Search (300 queries/case, seed 7, right page required) | full-text R@1 1.00, p50 2.76 / p95 4.18 ms; **hybrid R@1 = R@10 = MRR@10 = 1.00, p50 28.53 / p95 40.79 ms**; vector-only R@10 0.043, MRR@10 0.012 |
| Vector diagnostic | HNSW recall = exact-scan recall (0.060 vs 0.060), 96.4 % top-10 overlap, self-retrieval 30/30 → low vector-only recall is the templated corpus (identifier-only differences), not the index |
| Pilot finding fixed | 300-PDF pilot: hybrid R@1 0.59 → 1.00 after the RRF exact-tie rule (prefer full-text match) |
| Issues met | (a) Memory pressure from outside the pipeline stopped segment 1 → resume used a memory guard (stop only the benchmark tree below 1.2 GB free; not triggered). (b) WSL VM idled out before the resume (connection refused, no data impact) → WSL kept alive during the run. (c) Laptop on battery for 24 min of segment 2 → reported separately |
| App DB | 1 / 15 / 52 / 52 and chunk-text, embedding and document checksums identical before and after |

### Batch B6 — Results write-up and final validation (2026-12-12)
| Area | Result |
|---|---|
| Benchmark tooling | `run_benchmark.py`: MRR@10, `--evaluate-only`, vector needle diagnostic case; `reconcile.py` (segments + AC/battery windows from logs); `vector_diagnostic.py`; `report.py` MRR column |
| New tests | `tests/integration/test_real_pdf_regression_db.py` (arXiv 1706.03762v7 end to end in `docintel_test`: SHA-256, 15/52/52, real 384-d, 3 queries → recorded pages); `tests/benchmark/test_bench_consistency.py` (6 read-only checks vs manifest; opt-in via `-m benchmark`, excluded by `addopts`) |
| Validation | compileall OK; `pip check` clean; **default suite 275 passed, 0 failed, 0 skipped** (176 offline + 99 DB/OCR/model/API); `-m integration` 94, `-m ocr` 3, `-m model` 6, `-m benchmark` 6 passed; `git diff --check` clean; secret scan: `.env` password value in 0 of 69 files, only dummy test credentials; no data/PDF/model/results files tracked |
| Docs | New docs/BENCHMARK_RESULTS.md; README, ARCHITECTURE, INGESTION, API updated with measured values and limitations |

### Batch B7 — Real-world validation (2026-12-12) — ACTUAL RESULTS (detail: docs/REALWORLD_VALIDATION.md)
| Area | Result |
|---|---|
| Corpus | 26 free public PDFs (arXiv ×8, NIST/NASA reports ×6 incl. 492- and 356-page documents, FIPS/IRS tables and forms ×4, Constitution/ERP 2024/CHIPS Act ×3, RFC 9110, NACA scans ×4), 62 MB, 2,665 pages; + a byte-identical duplicate and 2 image-only extracts (18 pages) of real scans. Sources/licences: `benchmarks/realworld_sources.tsv`; data git-ignored |
| Database | Separate `docintel_real_bench` (100 MB); app and 10k DBs fingerprinted before/after: identical |
| Ingestion (battery) | 29 files → 28 registered + 1 duplicate (2 sources, 1 document); **28/28 completed, 0 failed**; 2,683 pages, 10,081 chunks/real embeddings (after fix), 32 OCR pages; 830 s, 12.2 chunks/s |
| Ground truth | 38 questions written from the documents before any search, confirmed on rendered pages (scans visually), all answering pages included, evidence quotes; `benchmarks/realworld_qrels.jsonl` (v2; v1 kept, q33 page 2 added after visual check) |
| Search (final) | hybrid R@1 0.553 · R@5 0.816 · R@10 0.868 · MRR@10 0.667, p50 102 / p95 249 ms; vector 0.605 · 0.763 · 0.868 · 0.684, 55 / 70 ms; full-text 0.526 · 0.632 · 0.711 · 0.578, 46 / 198 ms. HTTP API identical results, hybrid 117 / 275 ms round trip; 422 on invalid input |
| Defect 1 (fixed) | pdfium U+FFFE soft-hyphen markers split 7,066 words in 25/26 PDFs (36 % of chunks) → `normalize_text` re-joins them (+ unit test); re-processed real DB: 0 affected chunks; full-text R@10 0.684 → 0.711, vector R@10 0.816 → 0.842 |
| Defect 2 (fixed by default) | Worker memory 5.2 GB on long documents (vs ≤ 0.78 GB synthetic): model batch 64 → 2.3 GB peak per process, 16 → 0.8 GB, same speed (5.8–5.9 chunks/s) → default `embedding_batch_size` = 16. Local `.env` still overrides with 64 (user's choice) |
| OCR | Archive scans already carry OCR text (trusted as-is; sometimes garbled). Spot check on 18 hand-transcribed lines: our Tesseract 15/18 exact, 0.988 word recall vs embedded OCR 10/18, 0.968 |
| Not fixed (documented) | Full-text all-terms semantics on natural questions; RRF equal weighting; lost ligatures; tables flattened column-wise; chart pages without text; q38 missed by all modes |
| New files | `benchmarks/realworld_{sources.tsv,profile.py,prepare.py,eval.py,ocr_check.py,qrels.jsonl,qrels_v1.jsonl}`, `docs/REALWORLD_VALIDATION.md`; modified `extraction.py`, `config.py`, `embeddings.py`, `.env.example`, `tests/test_extraction.py`, docs |
| Tests | compileall/pip check clean; **276 passed**, 0 failed, 0 skipped (+6 benchmark) |

### Batch B8 — Performance and retrieval tuning (2026-12-12) — ACTUAL RESULTS (detail: docs/REALWORLD_VALIDATION.md, B8)
| Area | Result |
|---|---|
| Local `.env` | Backed up to git-ignored `.env.backup-20261212-b7` (mode 600, byte-identical, not displayed); only `DOCINTEL_EMBEDDING_BATCH_SIZE` 64 → 16 changed (51 lines / all keys preserved); app loads 16 |
| Batch 16 vs 64 (AC, identical workload, fresh DBs `docintel_real_ac16_bench` / `_ac64_bench`) | 894.4 vs 995.0 s · 0.0313 vs 0.0281 PDFs/s · 11.28 vs 10.14 chunks/s · peak worker RAM 1,670 vs 5,095 MB · CPU avg 61 vs 59 % · 0 vs 0 failures → **16** (one run each) |
| Retrieval variants (same 38 questions, qrels v2; all listed in the doc) | Vector weights 1.5/2/3: hybrid MRR 0.680–0.693, not confirmed (w=2: 7 better / 4 worse, p=0.55) → weight stays 1.0. `all_then_coverage`: good here but synthetic hybrid R@1 1.00 → 0.19 → rejected. **`all_else_coverage`** (default): FTS 12 better / 2 worse (p=0.013), hybrid all metrics up (p=0.18, not significant), synthetic identical |
| OCR fallback | Evidence: archive OCR pages median vocab score 0.75 (34/166 < 0.6), blanket re-OCR a wash (83 vs 82 pages). Rule: OCR pages < 0.6, keep only if ≥ 0.1 better (default on). 47 checked → 17 replaced (all scans, 0 born-digital); q35 not found → rank 1; synthetic 10k: 0 pages flagged |
| Final (fresh AC ingestion, defaults) | hybrid R@1 0.632 · R@5 0.895 · R@10 0.974 · MRR@10 0.731, p50 71.6 / p95 193.2 ms; full-text 0.684 / 0.842 / 0.895 / 0.759; HTTP hybrid 65 / 129 ms; old full-text strategy on same DB: hybrid 0.579 / 0.842 / 0.895 / 0.693 |
| Code | `search.py` (weighted RRF, coverage strategies, injection-safe per-lexeme SQL), `textquality.py` (new), `processing.py` (quality OCR), `config.py` (4 settings, batch 16), `embeddings.py`, `.env.example` |
| Tests | New: weighted RRF, strategy validation, coverage SQL params, coverage ranking + equivalence with old behaviour (DB), hostile queries × 3 strategies, text-quality units, garbled-layer end-to-end with real Tesseract. **304 passed** default (189 offline + 115 DB/OCR/model/API) + 6 benchmark; compileall, pip check clean |
| Data safety | App DB 1/15/52/52 and 10k DB identical to pre-B7 fingerprints; new DBs only added; no data deleted |

### Batch B9 — Expanded evaluation, local reranker, release review (2026-12-12) — ACTUAL RESULTS (detail: docs/REALWORLD_VALIDATION.md, B9)
| Area | Result |
|---|---|
| Evaluation set | `benchmarks/realworld_qrels_v3.jsonl`: 157 questions = 38 v2 (byte-identical) + 119 new; categories research 38, technical 40, tables 21, mixed 21, scanned 15, plaintext 7, several-documents 5, unanswerable 10; kinds factual/keyword 122, semantic/paraphrased 14, natural 6, multidoc 5, unanswerable 10; 65 with > 1 relevant page, 13 with > 1 relevant document |
| Ground-truth method | Questions written from original-PDF excerpts before any search; `realworld_qrels_build.py` pattern-scans every page of the originals; every new answerable question verified on the rendered page (108 crops + 1 full page); unanswerable verified by corpus scan; secondary matches reviewed — 4 questions corrected, 5 pages excluded |
| Reranker | `src/docintel/rerank.py` (fastembed `TextCrossEncoder`, no new dependency), settings `search_rerank` (off), `search_rerank_model` (Xenova/ms-marco-MiniLM-L-6-v2, Apache-2.0, 0.08 GB), `search_rerank_candidates` (30, fixed a priori); API `rerank` field + `rerank_score`/`rank_before_rerank`/`reranked`; CLI `--rerank`; falls back to RRF order on missing model or any scoring error; scoring serialised like the embedder |
| Results (147 answerable, AC) | full-text 0.565/0.769/0.809/0.656; vector 0.537/0.755/0.864/0.633; **hybrid 0.585/0.816/0.891/0.687, p50 71 / p95 187 ms**; **+MiniLM top-30 0.653/0.878/0.932/0.739** (35 better/19 worse, p=0.040), p50 2,118 ms (2 threads) / 1,458 ms (8); jina-tiny 0.585/0.871/0.912/0.710 (p=0.44); top-10 0.633/0.857/0.891/0.718 (p=0.079); top-50 = top-30 quality, 3.3 s. Doc acc.@1 0.959 vs page acc.@1 0.585 |
| Resources | embedder only: load 0.87 s, peak WS 254 MB; + MiniLM: +0.15 s load, peak WS ~1,300 MB, private ~2.1 GB |
| Decision | Reranker **opt-in, not default** (confirmed gain, but 20–30× latency and ~1 GB RAM on this CPU) |
| Fixes found during B9 | Vocabulary loader picked the first `tokenizer.json` (wrong once a reranker is cached) → now the embedding model's (+ test); reranker runtime errors fall back instead of HTTP 500 (+ test) |
| Validation | compileall, pip check clean; **313 passed** default (197 offline + 116 DB/OCR/model/API) + 6 benchmark; app DB and 10k DB identical to pre-B7 fingerprints; real-world DBs intact |

### Batch B10 — Launch, portfolio, demo and interview readiness (2026-12-12)
| Area | Result |
|---|---|
| Git | B3–B9 release commit `fc8fb77` (approved), not pushed; B10 changes are documentation only, committed separately on top of it (not pushed) |
| Demo | `docs/DEMO_GUIDE.md`: all commands executed against the current code in a separate database `docintel_demo` (app DB and benchmark DBs untouched): `check`, `migrate up`, `ingest` (RAG paper: 19 pages, 91 chunks, 8.8 s; NACA image-only scan: 12 OCR pages, 36 chunks, 30.1 s), re-ingest no-op (`already_known: 1`), FTS / vector / hybrid / `--rerank` searches, API `/health`, POST and GET `/search`, 422 validation, server stopped |
| Docs | New: DEMO_GUIDE, PROJECT_SHOWCASE, CAREER_MATERIAL, INTERVIEW_PREPARATION, CODEBASE_WALKTHROUGH. README restructured without removing setup/use/troubleshooting content. ARCHITECTURE: two stale "no reranker" statements corrected |
| Validation | **313 passed, 0 failed, 0 skipped** (40 s) + **6 benchmark passed**; compileall OK; `pip check` clean; pinned dependency list verified against the venv; symbol and link check of the new docs |

### Batch B11 — Professional web application (2026-12-13) — ACTUAL RESULTS (detail: docs/FRONTEND.md)
| Area | Result |
|---|---|
| Inspection | No upload/list/file endpoint existed (only `/health`, `/search`). Reused: `registration.register_paths` (validation, SHA-256, dedupe, `LocalFileStore`, `document_sources`, `jobs.enqueue`), the existing worker, `SearchService`. Search eligibility requires a current `document_sources` row, so uploads are registered from a real path under `data/uploads/` |
| Backend | `src/docintel/library.py` (new): listing/filter/sort/pagination, stage derivation (`queued`, `retry_scheduled`, `extracting`, `embedding`, `completed`, `failed`), real `embedded_chunks`, stats, SHA-256-verified file resolution (cached per path/size/mtime), upload spool with byte cap, filename sanitising, message path scrubbing. `api.py`: CORS (configured origins only), 6 routes, upload limit in `/health`. `config.py`: `api_cors_origins`, `upload_max_size_mb` (≤ `max_file_size_mb`), `uploads_dir`. **No schema migration**; no new Python dependency (raw `application/pdf` body instead of multipart → no `python-multipart`) |
| Frontend | `frontend/` (pnpm): Next.js 16.5.1 (App Router, Cache Components), React 19.3, TypeScript 5, Tailwind 4.3, shadcn/ui 4.24 (Radix), lucide-react, sonner, `cn`; dev: Vitest 5, Testing Library, jsdom (all MIT; playwright-core used only from the scratchpad for the browser run, not a project dependency). System font stack (no Google Fonts fetch at build). Only `NEXT_PUBLIC_API_BASE_URL` configured |
| Defects found and fixed during B11 | (1) Upload list stayed empty in a real browser: the input's live `FileList` was read after `input.value = ""` (unit test with user-event did not reproduce it; caught by the Edge run) → files copied eagerly. (2) Polling timer reset by upload-progress renders → explicit poll tick. (3) Repeating an identical search did not re-run → nonce in the effect key. (4) `Date.now()` during prerender rejected by Cache Components → deferred |
| Backend tests | `tests/test_library_units.py` 40 offline (extension/MIME/empty/signature/size by header and by stream, temp cleanup, filename sanitising incl. traversal, path scrubbing, stage derivation, 422/503 mapping, CORS allow/deny, settings validation); `tests/integration/test_library_api_db.py` 7 (upload → one document/source/job → worker → detail/batch/list/stats → hybrid search page 2 → inline/attachment/Range 206; duplicate writes nothing; malformed PDF → `failed/corrupt`; unknown id 404; missing file 404; tampered file not served; traversal name stays in uploads; pagination/escaping/SQL-injection string) |
| Full suite | `python -m pytest`: **360 passed, 6 deselected (benchmark), 0 failed, 0 skipped** in 96 s |
| Frontend checks | `pnpm typecheck` clean · `pnpm lint` 0 problems · `pnpm test` **28 passed** · `pnpm build` OK (5 static routes) |
| Browser e2e (Edge, Playwright, `docintel_test`, scratch data dir, real bge-small model) | 2 files uploaded: valid PDF → 201, Document #2 / Job #2, stays *Queued* without a worker; text file named `.pdf` → 415 “missing %PDF- signature”. Worker started → job succeeded (4 pages, 4 chunks); library row *Completed* 4/4; filter 1 row; overview stats from `/stats`; search “turbine blade corrosion” → #1 `Offshore Audit Report 2026.pdf`, **page 3**, keyword #1 + semantic #1; *Open PDF at page 3* → `…/documents/2/file#page=3`, viewer shows **3 of 4**; download byte-identical, filename preserved; re-upload → *Duplicate*, nothing queued; Range → 206 `bytes 0-7/3370`; 0 unexpected console errors |
| Data safety | App DB `docintel` before/after: 1 document, 15 pages, 52 chunks, 52 embeddings, 1 succeeded job. Benchmark DBs and datasets not touched. Project `data/` not written. Docker volume, ports and compose file unchanged (DB started with the documented `compose up -d`) |

**Resuming after a reboot:** open a terminal in the project root, run `claude --continue`, and point Claude at this file. Next steps in order: verify WSL (`wsl --version`, `wsl --status`) → B: `wsl --install -d Ubuntu-24.04` (you create the Linux username/password) → D: Docker Engine inside Ubuntu via `wsl -u root` → E: `docker-compose.yml` + git-ignored `.env` (inspect before start; pinned pgvector image; bind `127.0.0.1:5435`) → F: connectivity, `CREATE EXTENSION vector`, persistence across `docker compose down/up` and `wsl --shutdown`. Never touch PostgreSQL on 5432–5434. Do not start B2 until B0 is verified.

## 4. Environment Findings (Task 0.1)

| Item | Value | Impact |
|---|---|---|
| CPU | Intel Core Ultra 9 185H, 16 cores / 22 threads | ~108 GFLOPS measured (numpy, on battery) |
| RAM | 31.4 GB | Ample |
| GPU | Intel Arc integrated, no NVIDIA/CUDA | Embeddings run on CPU (possible OpenVINO option, §12) |
| B0 pre-check (2026-12-11) | Win 11 Home build 26300; hypervisor present; 5435 free; **Windows already has a pending update reboot** | WSL reboot will also apply pending updates |
| Disk | C: ~226 GB free, D: ~597 GB free | Fine |
| Python / git / Node | 3.12.10 / 2.56.0 / v24.21.0 | |
| WSL / Docker | WSL 3.0.5 + Ubuntu 24.04 (WSL 2) ✅; **Docker Desktop 4.102.0** ✅ (engine 29.10.1) installed 2026-12-11; **backend WSL 2, ≈5.79 GiB / 8 CPUs** (from `.wslconfig`) | Enough for pgvector at 10k PDFs (estimate); limits shared with Ubuntu-24.04 |
| Tesseract | Not installed at Task 0.1 | Installed later in WSL (5.3.4, B4) |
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
| AD-06 | ~~Docker for Postgres, Redis, storage and Linux workers~~ → ~~Docker Desktop (WSL2 backend)~~ → **standalone Docker Engine 29.10.2 in WSL Ubuntu-24.04, only for PostgreSQL + pgvector**; app and workers run on Windows. Docker Desktop stays installed but unused (W-4 route C) | **Revised 2026-12-11** |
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
| AD-26 | Plain SQL schema + psycopg 3 (no ORM / Alembic) for the MVP | **New** (approved with plan) — implemented with own checksummed migration runner |
| AD-27 | Image `pgvector/pgvector:0.8.7-pg17-trixie`, pinned by digest (mature 0.8 line; 1.0.0 released 3 days earlier, skipped) | **New** (B2) |
| AD-28 | HNSW (cosine) instead of IVFFlat: no training step, works from an empty table with incremental inserts; bge vectors are cosine-trained | **New** (B2) |
| AD-29 | SHA-256 = document identity; duplicates recorded in `document_sources` (provenance), never processed twice | **New** (B2) |
| AD-30 | Job leases + fencing (owner check on every write), not long-held row locks; permanent failure for invalid PDFs, retry with backoff for everything else | **New** (B2) |
| AD-31 | Two commit stages per document (extraction, embedding batches): partial work is kept and resumed, vectors never recomputed on retry | **New** (B2) |
| AD-32 | One DB connection per process (no pool library; ≤ 3 processes). `psycopg_pool` deferred to the B3 API | **New** (B2) — avoids an unapproved dependency |
| AD-33 | No `pgvector` Python package: vectors are sent as text literals with a `::vector` cast | **New** (B2) — avoids a new dependency |
| AD-35 | Hybrid = PostgreSQL FTS (`websearch_to_tsquery`, english) + pgvector cosine (HNSW), fused with RRF k=60; no reranker or LLM | **New** (B3) |
| AD-36 | Search only `completed` documents with ≥1 current source path | **New** (B3) |
| AD-37 | API: FastAPI + psycopg_pool, loopback-only, no auth (local), opaque 500 refs | **New** (B3) |
| AD-34 | Integration tests use a separate `docintel_test` database and skip as BLOCKED, never pass, when the DB is unreachable | **New** (B2) |

## 6. Dependencies

### Installed (project `.venv`, exact versions)
| Package | Version | Licence |
|---|---|---|
| pypdfium2 | 5.15.2 | BSD-3-Clause / Apache-2.0; bundled PDFium build licences all permissive. GPL text appears only for ICU build scripts (Autoconf exception) and a Linux-musl runtime **not** in the Windows wheel |
| pydantic-settings | 2.16.4 | MIT |
| fastembed | 0.9.1 | Apache-2.0 |
| reportlab (dev) | 5.1.3 | BSD |
| pytest (dev) | 9.2.0 | MIT |

| psycopg[binary] | 3.3.10 | LGPL-3.0 (unmodified library use is fine; ship LGPL notice if distributed). Wheel bundles libpq (PostgreSQL License) + OpenSSL 3 (Apache-2.0); extra dep tzdata (Apache-2.0). Installed 2026-12-11 for B0 verification / B2 |

Transitive (37): onnxruntime 1.32.0 (MIT), numpy 2.5.5 (BSD/MIT/Zlib/CC0), tokenizers (Apache-2.0), huggingface_hub (Apache-2.0), py_rust_stemmers 0.1.8 (MIT — verified from wheel LICENSE), pillow (MIT-CMU), certifi (MPL-2.0), tqdm (MPL-2.0 AND MIT), pydantic (MIT), others MIT/BSD/Apache/PSF. **No GPL/AGPL.** `pip check`: no broken requirements.

### Models
| Model | Size | Licence |
|---|---|---|
| BAAI/bge-small-en-v1.5 via `Qdrant/bge-small-en-v1.5-onnx-Q` | 65 MB, 384 dims, 512-token limit | MIT per fastembed registry; converted repo ships no licence file → see W-5 |

### Planned (each needs approval)
| Item | Batch | Licence |
|---|---|---|
| WSL2 + Ubuntu, Docker Engine + Compose, `pgvector/pgvector` image | B0 | Free / Apache-2.0 / PostgreSQL |
| pgvector-python 0.5.1 | B2 | MIT (psycopg already installed) |
| ~~FastAPI, Uvicorn, httpx~~ | B3 | **Installed** (see §3 B3); python-multipart not needed (no uploads) |
| Tesseract (Windows installer) + pytesseract | B4 | Apache-2.0 |

## 7. Licence & Cost Warnings

| # | Warning | Status |
|---|---|---|
| W-1 | PyMuPDF is AGPL-3.0 | **Resolved** — not used (AD-21) |
| W-2 | MinIO community edition changes | **Not applicable** — MinIO removed (AD-23) |
| W-3 | Eval libraries default to paid OpenAI judges; Unstructured sells hosted API | Still relevant: own evaluation script, local only |
| W-4 | Docker Desktop paid for larger companies (≥ 250 staff or ≥ $10M revenue); its free personal tier excludes use for an employer or organisation, paid or unpaid | **Avoided (route C, 2026-12-11)** — Docker Desktop is no longer used for this project; the DB runs on the standalone Docker Engine (Apache-2.0) in WSL Ubuntu. Eligibility for Docker Desktop's free tier was **never confirmed and is NOT claimed**; if Docker Desktop is used again for this work, W-4 reopens |
| W-5 | Quantized model conversion `Qdrant/bge-small-en-v1.5-onnx-Q` has no licence file; original BAAI model is MIT | **Resolved 2026-12-11** — Hugging Face model card and tags declare `license: mit` (same as BAAI original); repo commit `aa8f8b06…` = our downloaded snapshot |
| W-6 | psycopg 3 is LGPL-3.0 | **Checked** — fine for unmodified library use; include LGPL notice if the software is ever distributed |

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
| `pyproject.toml` | Modified (B0 prep) | Added pinned `psycopg[binary]==3.3.10` |
| `%USERPROFILE%\.wslconfig` | Created (B0 prep, outside project, approved) | WSL2 limits: memory=6GB, processors=8. Delete to restore defaults |
| `docker-compose.yml`, `docker/postgres/initdb/01-extensions.sql` | Created (E) | Isolated PostgreSQL + pgvector on 127.0.0.1:5435 |
| `.env` | Created (E, git-ignored) | Random DB password; never committed |
| `.env.example` | Modified (B2) | DB_* variables, worker/queue settings; placeholder password only |
| `pyproject.toml` | Modified (B2) | `integration` marker |
| `src/docintel/config.py` | Rewritten (B2) | DB settings, safety checks, worker profiles, queue settings |
| `src/docintel/extraction.py`, `embeddings.py` | Modified (B2) | Error codes; offline model loading + factory |
| `src/docintel/db.py`, `migrate.py`, `storage.py`, `registration.py`, `jobs.py`, `processing.py`, `worker.py`, `cli.py`, `logging_setup.py`, `__main__.py` | Created (B2) | See §3 B2 |
| `src/docintel/migrations/0001_*`, `0002_*` (.up/.down.sql), `__init__.py` | Created (B2) | Schema |
| `tests/conftest.py` | Modified (B2) | `pdf_maker` fixture added |
| `tests/test_config.py`, `tests/test_units_misc.py` | Created (B2) | 31 offline unit tests |
| `tests/integration/conftest.py`, `test_schema.py`, `test_jobs.py`, `test_ingestion.py`, `test_bulk.py` | Created (B2) | 48 DB integration tests |
| `README.md`, `docs/ARCHITECTURE.md`, `docs/DATABASE.md`, `docs/INGESTION.md` | Created (B2) | Documentation |
| `src/docintel/search.py`, `api.py`, `docs/API.md`, `tests/test_search_units.py`, `tests/test_api_units.py`, `tests/integration/test_search_db.py` | Created (B3) | Hybrid search + API |
| `src/docintel/ocr.py`, `tests/test_ocr_units.py`, `tests/integration/test_ocr_db.py` | Created (B4) | OCR fallback |
| `benchmarks/generate_pdfs.py`, `run_benchmark.py`, `report.py` | Created (B5) | Corpus generator, benchmark runner, report |
| `benchmarks/reconcile.py`, `vector_diagnostic.py` | Created (B6) | Segment reconciliation, vector diagnostic |
| `benchmarks/run_benchmark.py`, `report.py` | Modified (B6) | MRR@10, `--evaluate-only`, diagnostic case |
| `tests/integration/test_real_pdf_regression_db.py`, `tests/benchmark/test_bench_consistency.py` | Created (B6) | Real-PDF regression; benchmark consistency |
| `pyproject.toml` | Modified (B6) | `addopts = "-m 'not benchmark'"` |
| `docs/BENCHMARK_RESULTS.md` | Created (B6) | Measured 10k results |
| `README.md`, `docs/ARCHITECTURE.md`, `docs/INGESTION.md`, `docs/API.md` | Modified (B6) | Measured results, limitations |
| `src/docintel/rerank.py`, `tests/...` reranker tests, `benchmarks/realworld_qrels_v3*.{jsonl,py}`, `realworld_qrels_build.py`, `rerank_resources.py` | Created (B9) | Reranker, expanded evaluation |
| `search.py`, `api.py`, `cli.py`, `config.py`, `textquality.py`, `processing.py`, `realworld_eval.py`, docs | Modified (B9) | Reranker wiring, vocabulary fix, evaluator |
| `src/docintel/library.py`, `tests/test_library_units.py`, `tests/integration/test_library_api_db.py`, `docs/FRONTEND.md`, `frontend/` | Created (B11) | Web-app backend logic, tests, docs, Next.js frontend |
| `src/docintel/api.py`, `src/docintel/config.py`, `.env.example`, `README.md`, `docs/API.md`, `docs/ARCHITECTURE.md` | Modified (B11) | New routes + CORS, settings, documentation |

## 9. Tests Performed

### B1 unit tests — actual results
`pytest -v`: **26 passed** in 14.0 s (12.9 s = first model load). Offline subset (`-m "not model"`): 23 passed in 1.5 s.
- hashing (3): identical bytes → same hash; 1 byte differs → different; >1 MB file matches hashlib.
- extraction (9): text on correct page; Title/Author metadata; blank page flagged for OCR; corrupt, non-PDF, empty, missing, oversize files rejected; NUL/whitespace normalised.
- chunking (10): size limit; offsets map back to page text; overlap; full coverage; never crosses pages; empty page → no chunk; sentence boundaries; deterministic; no-space text terminates; invalid params rejected.
- embeddings (3): 384-dim float32; meaning test (late-delivery query closer to penalty clause than canteen text); fake embedder deterministic and marked fake.
- pipeline (1): generated 3-page contract → best match for "penalty for late delivery" is page 2.

### B2 test run (2026-12-11) — actual results
`pytest`: **57 passed, 48 skipped** (4.9 s). The 57 are B1's 26 (unchanged, all pass) plus 31 new offline unit tests:
- config (19): ports 5432/5433/5434 refused (also via URL); non-loopback refused in local_only; missing password → clear error; password URL-quoted and hidden; pickling for workers; profiles; invalid settings.
- misc (12): vector literal (round trip, NaN/inf, matrix); backoff growth/cap/jitter; migration files ordered + reversible; error codes (encrypted, corrupt, not_pdf, empty, not_found, too_large); content-addressed store (idempotent, hash mismatch, no temp leftovers, bad sha); discovery (recursive, sorted, case-insensitive, lazy, single file, missing root).

**BLOCKED, not run (48):** all `tests/integration` (schema 18, jobs 11, ingestion 14, bulk 5). Reason: `OperationalError`, because nothing is listening on 5435 (W-4). They cover schema/constraints/FKs/vector dims/migrations; claim, concurrent claiming, retry, max attempts, failed jobs, lease recovery, fencing; valid/duplicate/corrupt/encrypted/empty/not-PDF/oversized/missing/blank PDFs, partial failure + resume, reprocessing; recursive bulk, batch bounds, resume, and a 2-process worker run.

**After the pre-integration audit (2026-12-11, final):**
- `compileall src tests`: OK. `pip check`: no broken requirements.
- `pytest -rs`: **102 passed, 61 skipped**, 0 failed (≈9 s).
- **All 61 skips are BLOCKED integration tests:** 48 original, 7 audit (`test_audit_regressions_db.py`), 6 review (`test_review_regressions_db.py`).
- The 102 passed are B1's 26 (unchanged) plus 76 offline unit tests: config 20, misc 12, audit 9, review 35 (including 20 chunker property cases).
- Two integration tests were updated for **intended** behaviour changes, and both are now stricter:
  - `test_changed_file_at_same_path_is_registered_again` now expects the source history to be kept;
  - the F3 reprocess test expects the new `not_found` field.

  No test was removed or weakened.

Extra offline checks: model loads with `HF_HUB_OFFLINE=1` + `local_files_only` (384-d) ✅; Compose file parsed, binding `127.0.0.1:5435:5432`, digest-pinned, named volume, no host networking ✅.
**Performance:** no new measurements (needs the DB). Throughput figures in the docs are the earlier AC benchmark.

### Real public PDF — actual result (arXiv 1706.03762, kept outside the project)
| Metric | Value |
|---|---|
| Pages / OCR-flagged | 15 / none |
| Characters / chunks | 39,588 / 52 (avg 865, max 999 chars) |
| Timing | hash 0.006 s · extract 0.20 s · chunk <0.001 s · model load 1.4 s · embed 4.3 s |
| Retrieval spot-check | "attention heads" → p.5 ✅ · "BLEU English-to-German" → p.8 ✅ · "optimizer / LR schedule" → p.7 (hardware section; optimizer text is the adjacent chunk) ⚠️ |

### Embedding throughput — first measurements (on battery, browser running; superseded)
Real-PDF run 12 chunks/s; sweep 8.7–14.7; under heavier load 3.6–6.3. The earlier "~9 h for 10k" figure was a projection, never a measurement.

### Embedding throughput — AC power benchmark (2026-12-11, 12:54–13:08) — ACTUAL
Conditions: AC power (BatteryStatus=2), power mode overlay "Best performance", browser still open (12 processes), CPU 17% busy before start. Input: real chunks from the arXiv PDF, avg 865 chars. Model: bge-small-en-v1.5 (quantized ONNX), CPU.

**Single process (threads × batch), two runs each:**
| Config | Chunks/s | Avg CPU busy | Avg CPU clock* |
|---|---|---|---|
| default threads (22), batch 32 | 10.5 / 9.9 | 82% | **75%** (throttled) |
| default threads, batch 64 | 9.1 / 8.5 | (same run window) | |
| 6 threads, batch 32 | 6.7 / 9.2 | | |
| 8 threads, batch 32 | 11.6 / 11.7 | 40% | 107% |
| 16 threads, batch 32 | 13.6 / 13.8 | | |

**Independent worker processes (our B2 design), 240 chunks per worker, common start:**
| Config | Total chunks | Wall time | Chunks/s (total) |
|---|---|---|---|
| 1 worker × 8 threads | 240 | 19.7 s | 12.2 |
| **2 workers × 8 threads** | 480 | 32.4 s | **14.8** (best) |
| 2 workers × 4 threads | 480 | 37.9 s | 12.7 |
| 3 workers × 4 threads | 720 | 52.7 s | 13.7 |
| 4 workers × 4 threads | 960 | 66.8 s | 14.4 |
Worker-run resources: avg CPU busy 64%, avg clock 85%, Python memory ≤ 3.8 GB (≈0.95 GB per worker), free RAM never below 17.0 GB. No instability.

*"CPU clock" = Windows `% Processor Performance` (100% = base frequency).

**Findings**
1. **Ceiling ≈ 12–15 chunks/s on this laptop**, regardless of threads, batch size or process count. AC power did not materially change it (battery 9–15 → AC 10–15).
2. Cause: compute-bound + CPU power/thermal limit. Using all cores drops the clock to ~75% of base, so more threads do not add speed.
3. **fastembed's built-in `parallel=` mode stalls on Windows** (workers loaded the model, then sat at ~0% CPU for 4+ min; earlier run ended in `queue.Empty`). → Do not use it; use our own independent worker processes.
4. **Recommended config:** 2 embedding workers × 8 threads (14.8 chunks/s, CPU ~64%, leaves headroom). 1 × 8 threads (12.2 chunks/s, CPU ~40%) when the laptop is in use.

**Revised 10,000-PDF projection (from the measured 14.8 chunks/s; PROJECTION, not a measurement):**
| Chunks per PDF | Example | Total chunks | Embedding time |
|---|---|---|---|
| 40 | ~20-page real-world PDFs | 400,000 | **~7.5 h** |
| 10 | ~5-page synthetic PDFs | 100,000 | ~1.9 h |
| 2 | 1-page synthetic PDFs | 20,000 | ~23 min |
| (real set) 50 PDFs × ~52 | arXiv-like papers | ~2,600 | ~3 min |
Extraction (~0.2 s per 15-page PDF) and DB writes are additional but much smaller.

## 10. Important Concepts Learned

- **Virtual environment:** isolated, reproducible dependencies.
- **Git history is permanent:** ignore confidential files before the first commit.
- **Synthetic vs real testing:** synthetic data tests capacity, not retrieval quality.
- **Port isolation:** our own DB on 5435 instead of sharing other projects' services.
- **Chunking:** splitting pages into small overlapping pieces so search returns a precise passage; overlap keeps sentences that sit on a cut from being lost.
- **Embedding cost scales with tokens:** a model's speed in "sentences/sec" depends on text length; long chunks are many times slower than short benchmark sentences.
- **Job queue in PostgreSQL (`SKIP LOCKED`):** each worker grabs the next unclaimed job; no two workers get the same one — no Redis needed at this scale.

## 11. Pending Work

1. Commit B3–B6 when the user asks (working tree reviewed; nothing committed or pushed).
2. Optional extensions (not required by the mentor scope): 20–50 real public PDFs + a judged relevance
   set (Q-1); concurrent API load test; reranker; 100k-document run on AC (projection ≈ 11 h embedding).
3. ~~W-4, E/B2 verification, B3, B4, B5, B6~~ — done (see §3).

## 12. Open Questions

| # | Question | Needed by |
|---|---|---|
| Q-1 | ~~Which public source for the 20–50 real PDFs?~~ **Closed (B7):** arXiv, NIST, NASA NTRS, IRS, GPO/govinfo, RFC Editor | — |
| Q-3 | ~~MinIO status~~ | Closed (MinIO removed) |
| Q-4 | Duplicate detection needs the DB → covered by B2 schema | Closed |
| Q-6 | ~~**Embedding throughput for 10k**~~ **Closed 2026-12-12:** real model for all 10k (short PDFs, ≈ 4.6 chunks each) took 4,709 s; 0 fake vectors. — (a) AC benchmark ✅ done: ceiling 14.8 chunks/s. Remaining options: (b) keep synthetic PDFs short (fewer chunks); (c) faster model, e.g. all-MiniLM-L6-v2 (6 layers, ~2× faster, lower quality); (d) Intel iGPU via OpenVINO (new dependency); (e) real embeddings for real PDFs + a measured subset, fake embeddings for the full 10k capacity run (allowed by AD-10) | Before B5 |
| Q-7 | ~~Confirm W-5~~ | Closed — MIT verified |
| Q-8 | ~~Commit B1?~~ | Closed — commit `2564ffa` (16 files, no data/models/secrets) |
| Q-9 | Revised Step A — Option 1 (`wsl --update`) failed; winget non-elevated failed (needs admin). Next: same winget command elevated — (i) Claude launches it via `Start-Process -Verb RunAs` (admin prompt for winget/App Installer, Microsoft Corporation), or (ii) user runs it in an "Run as administrator" terminal. Then `wsl --version`, `wsl --status`; `wsl --install --no-distribution` needs separate approval | Now |

## 13. Known Issues

| Issue | Impact | Plan |
|---|---|---|
| ~~Docker engine memory only 1.913 GiB (Docker VMM backend)~~ | — | **Resolved 2026-12-11:** WSL 2 backend, ≈5.79 GiB / 8 CPUs |
| ~~Docker Desktop licence eligibility (W-4)~~ | — | **Resolved:** Route C, standalone Docker Engine in WSL (no Docker Desktop) |
| ~~B2 SQL never executed against PostgreSQL~~ | — | **Resolved:** 94 integration tests pass; 10k benchmark |
| Audit low findings R10, R12, R13, R19 documented, not fixed | See docs/ARCHITECTURE.md limitations | Revisit in B3/B5 |
| Re-processing recomputes embeddings even if chunks are unchanged | Wasted CPU on explicit `reprocess` | Optional: reuse vectors by `chunk_key` |
| Single DB role for app and migrations | OK for a loopback-only dev DB | Split roles before any shared deployment |
| No `token_count` stored | bge truncates at 512 tokens; 1,000-char chunks are normally below that | Add if needed in B5 |
| Embedding is the bottleneck: 11.25 chunks/s end to end on AC (10k benchmark) | 100k similar PDFs ≈ 11 h (projection); real PDFs have more chunks | Faster model / iGPU / more worker machines |
| Laptop on battery halves throughput (CPU throttled) | Benchmarks must run on AC | Documented |
| Idle WSL VM shuts down → PostgreSQL unreachable | Long runs fail to connect | Keep a WSL session open during runs |
| Vector-only recall low on identifier queries (0.043 R@10 at 10k) | Exact codes/names need full-text | Hybrid is the default mode |
| ~~Benchmark corpus is synthetic~~ | — | **Partly resolved (B7):** 26 real PDFs measured; still a small sample |
| Real-document retrieval: hybrid R@1 0.585 on 147 questions (B9) | Right document first 96 %, right page 59 % | Opt-in reranker (0.653, slow); next: page-level fusion, cheaper reranking |
| No abstention | Unanswerable questions still get 10 results | Calibrated reranker-score threshold on held-out questions |
| ~~Embedded OCR text layers trusted as-is~~ | — | **Resolved (B8):** quality-based re-OCR (vocabulary heuristic; cannot judge numeric tables) |
| ~~Local `.env` sets `DOCINTEL_EMBEDDING_BATCH_SIZE=64`~~ | — | **Resolved (B8):** set to 16 at the user's request; backup kept |
| fastembed `parallel=` stalls on Windows | Built-in multiprocessing unusable | Use own worker processes (B2 design) |
| CPU throttles to ~75% clock with all cores busy | More threads ≠ more speed | Cap embedding at 2 workers × 8 threads |
| HF cache symlink warning on Windows | Harmless (files copied, not linked) | Ignore or set `HF_HUB_DISABLE_SYMLINKS_WARNING=1` |
| ~~Tesseract not installed~~ | — | **Resolved (B4):** Tesseract 5.3.4 in WSL |
| No MSVC build tools | Wheel-only packages locally | AD-19 |
