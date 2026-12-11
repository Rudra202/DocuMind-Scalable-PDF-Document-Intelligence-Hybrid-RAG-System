# Ingestion and jobs

## Document lifecycle

1. **Discover** — `*.pdf` (any case) under the given folder, recursively, lazily, in stable
   order. Other files are counted as `skipped_non_pdf`.
2. **Resume check** — a path already in `document_sources` with the same size and mtime is
   `already_known`: not hashed again.
3. **Validate** — exists, non-empty, ≤ `DOCINTEL_MAX_FILE_SIZE_MB`, `%PDF-` header.
4. **Hash** — SHA-256, streamed in 1 MB blocks.
5. **Store** — valid PDFs copied to `data/originals/<sha[:2]>/<sha>.pdf` (temp file + rename, hash re-verified).
6. **Register** (one transaction per batch of 200) — `INSERT … ON CONFLICT (sha256) DO NOTHING`;
   every path recorded in `document_sources`; one queued job per new valid document.
   Invalid files (empty, too large, not a PDF) are registered as `failed` with `error_code` and
   **no job**; files that vanish before hashing are reported (`unreadable`) but not stored.
7. **Extract** (worker) — the PDF is read from the store (or, failing that, any recorded
   source path) only if its SHA-256 still matches; a changed file is never ingested under the
   old identity. pypdfium2 text per page → pages; B1 chunker → chunks (never cross
   pages, offsets point into the page text, stable `chunk_key`). One transaction; replaces any
   earlier attempt's pages/chunks. Encrypted/corrupt PDFs and PDFs over `DOCINTEL_MAX_PAGES`
   (5,000) fail permanently (`encrypted`, `corrupt`, `too_many_pages`).
8. **Embed** — chunks without a vector for the model, 256 per batch → local model → insert;
   one transaction per batch.
9. **Complete** — document `completed` and job `succeeded` in one transaction.

Pages with < 20 characters are `ocr_required` (OCR = B4); the document still completes.

## Job lifecycle

```
queued ─claim─► running ─ok──────────────────────────► succeeded
                   ├─ bad PDF (permanent) ───────────► failed   (no retry)
                   ├─ other error, attempts < max ───► queued   (available_at = now + backoff)
                   ├─ other error, attempts = max ───► failed
                   ├─ lease expired (crash/hang) ────► queued, or failed if attempts = max
                   └─ graceful stop before start ────► queued   (attempt not counted)
```

* Claim: `SELECT … WHERE status='queued' AND available_at <= now() … FOR UPDATE SKIP LOCKED`.
* Backoff: 30 s × 2^(attempt−1), ±20 % jitter, max 1 h; 3 attempts by default.
* Lease: 30 min, extended at every write; expired leases are recovered by any worker (checked
  every 60 s).
* Every failure appends `{attempt, at, worker, code, message}` to `error_history` and sets the
  document's `error_code` / `error_message` — nothing fails silently.
* `python -m docintel failed` lists failed jobs; `retry-failed` gives them fresh attempts.
  Re-running `ingest` on the same folder does **not** retry failed documents (they are
  already known) — use `retry-failed`.
* `reprocess` skips documents whose job is currently running (reported as `skipped_running`).
* A worker that loses its database connection retries with backoff (up to ~10 min) instead of
  exiting; a job interrupted that way is recovered when its lease expires.

## Workers

`python -m docintel ingest <folder>` = register + start workers + wait until the queue is empty.
`python -m docintel worker` keeps polling (every 2 s) until Ctrl+C.

| Profile | Layout | Measured (AC power, arXiv chunks) |
|---|---|---|
| `performance` (default) | 2 processes × 8 threads | 14.8 chunks/s, CPU ~64 % |
| `light` | 1 process × 8 threads | 12.2 chunks/s, CPU ~40 % |
| custom | `--workers N --threads T` | — |

Ctrl+C / SIGTERM / SIGBREAK: each worker finishes its current document, returns unstarted
claimed jobs, and exits. A **second** Ctrl+C quits immediately (running jobs are recovered
when their 30-minute lease expires). Progress (queue counts, chunks/s) is logged every 15 s as JSON.

## Capacity planning (projection, not measured)

At 14.8 chunks/s: 10,000 PDFs × 40 chunks ≈ 7.5 h of embedding; × 10 chunks ≈ 1.9 h.
For capacity tests without the model cost, `DOCINTEL_EMBEDDER=fake` stores deterministic
random vectors flagged `is_real = false` (AD-10) — never use them for quality results.
