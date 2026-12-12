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

### Text normalisation
NUL characters are removed, whitespace is tidied, and soft-hyphen line-break markers (U+FFFE from pdfium,
U+00AD) are removed so hyphenated words are re-joined ("representa\ufffetion" → "representation"; found in
25 of 26 real PDFs, B7). Documents ingested before this change keep the markers until `reprocess`.

### OCR fallback (B4)
pypdfium2 text stays the primary path. Pages with fewer than `DOCINTEL_OCR_MIN_CHARS` (20)
extracted characters are rendered (300 dpi, grayscale, very large pages scaled down) and read by
local **Tesseract 5** — native `tesseract` if on PATH, otherwise Ubuntu's inside WSL. Text PDFs
never call OCR. The longer of OCR and extracted text is kept; page metadata records chars,
seconds and dpi.

| Outcome | page `status` | document `ocr_status` |
|---|---|---|
| no page needed OCR | `extracted` | `not_needed` |
| all needed pages OCR'd | `ocr_completed` | `completed` |
| a page's OCR failed (engine error, timeout) | `failed` (error in page metadata) | `failed` |
| OCR disabled / engine unavailable / over `DOCINTEL_OCR_MAX_PAGES` (200) | `ocr_required` | `required` |

**Garbled text layers (B8):** pages that have text but a low vocabulary score (< `DOCINTEL_OCR_QUALITY_THRESHOLD`,
default 0.6) are OCR'd too; the OCR text is kept only if it scores at least `DOCINTEL_OCR_QUALITY_MARGIN` (0.1)
higher. Both scores are stored in the page metadata. Set the threshold to 0 to switch this off. The vocabulary is
the embedding model's own tokenizer (`tokenizer.json` under `models/`; with several models cached, the one whose
path contains the embedding model's name is used — fixed in B9 after a reranker model was added to the cache).

OCR problems never fail the document: its other pages are still chunked, embedded and
searchable. To OCR documents left `required` after installing Tesseract:
`python -m docintel reprocess --document-id N` (repeat the flag for several).
Measured: ~0.6 s per A4 page via WSL (0.17 s of that is `wsl.exe` start-up).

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
| `performance` (default) | 2 processes × 8 threads | 14.8 chunks/s, CPU ~64 % (embedding only); **11.25 chunks/s end to end** in the 10k benchmark |
| `light` | 1 process × 8 threads | 12.2 chunks/s, CPU ~40 % |
| custom | `--workers N --threads T` | — |

Ctrl+C / SIGTERM / SIGBREAK: each worker finishes its current document, returns unstarted
claimed jobs, and exits. A **second** Ctrl+C quits immediately (running jobs are recovered
when their 30-minute lease expires). Progress (queue counts, chunks/s) is logged every 15 s as JSON.

## Capacity — measured at 10,000 PDFs (synthetic corpus)

Full results and method: [BENCHMARK_RESULTS.md](BENCHMARK_RESULTS.md).

| | Measured |
|---|---|
| 10,000 PDFs (24,122 pages, 50 scanned) | 10,000 completed, 0 failed; 45,830 chunks, 45,830 real embeddings; 125/125 scanned pages OCR'd |
| Processing time | 4,709 s (two segments; ≈ 68 min projected for an uninterrupted all-AC run) |
| Throughput, `performance` profile, AC | 2.46 docs/s · 5.92 pages/s · **11.25 chunks/s** (CPU ≈ 80–87 %) |
| Same, on battery | 1.38 docs/s · 6.36 chunks/s (CPU throttled to ≈ 50 %) — benchmark on AC |
| Memory | all worker processes ≤ 778 MB private in total; PostgreSQL VM ≤ 2.9 GB. **Real long documents: batch 64 → 5.1 GB, batch 16 → 1.7 GB** for both workers together, and batch 16 was ~10 % faster (B8, AC, 28 real PDFs: 894 s vs 995 s) → default `DOCINTEL_EMBEDDING_BATCH_SIZE=16` |
| Resume after a real interruption | 0 files re-registered, 2 expired leases recovered, only the 13 missing vectors computed |

Embedding dominates (≈ 0.55 s per 4.7-chunk document on AC; extraction ≈ 0.01–0.06 s; OCR ≈ 0.6 s
per page). Rule of thumb for planning (**estimate**): chunks ÷ 11 ≈ seconds on this laptop.
The 14.8 chunks/s in the table above was a pure-embedding microbenchmark; end to end it is ~11.

For capacity tests without the model cost, `DOCINTEL_EMBEDDER=fake` stores deterministic
random vectors flagged `is_real = false` (AD-10) — never use them for quality results.
The 10k benchmark used the real model throughout (0 fake vectors).
