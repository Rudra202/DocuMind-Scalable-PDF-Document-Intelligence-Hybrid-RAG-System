# Interview preparation — docintel

75 questions with answers, grouped by topic. Important answers have four parts:

* **Simple** — how to explain it to anyone.
* **Technical** — what an engineer expects to hear.
* **In our code** — where it lives (file and symbol names verified against the repository at commit `fc8fb77`).
* **Example** — something concrete from this project.

All paths are relative to the repository root; source modules are in `src/docintel/`.

---

## A. Project architecture

### A1. Why did we build this system?
**Simple:** To find the exact page in a big pile of PDFs that answers a question, without uploading private
documents anywhere.
**Technical:** A local-first retrieval system (the "R" of RAG) for PDF collections: robust bulk ingestion with
OCR, page-level provenance, and hybrid retrieval, with measured quality and throughput on commodity hardware.
**In our code:** problem statement in `PROJECT_PROGRESS.md` §2; overview in `README.md`.
**Example:** asking "What does RAG use as its non-parametric memory?" returns page 1 of the RAG paper with the
sentence "…a dense vector index of Wikipedia" (with the reranker on; see `docs/DEMO_GUIDE.md` step 12).

### A2. How does the entire pipeline work, end to end?
**Simple:** Register files → queue a job per new file → workers read, OCR if needed, cut into pieces, turn pieces
into vectors → store everything in PostgreSQL → search with keywords and vectors together.
**Technical:** `register` (validate, SHA-256, dedupe, insert `documents`/`document_sources`/`ingestion_jobs`) →
workers claim jobs with `FOR UPDATE SKIP LOCKED` → pypdfium2 extraction, Tesseract fallback, page-bound chunking,
fastembed embeddings → `pages`, `chunks` (generated `tsvector`), `embeddings` (`vector(384)`) → search runs
full-text (GIN) and vector (HNSW) retrievers, fuses with RRF, optionally reranks.
**In our code:** `registration.register_paths` → `jobs.claim` → `processing.process_job`
(`_extract_stage`, `_embed_stage`) → `search.SearchService.search`.
**Example:** the 19-page RAG paper: 1 job, 19 pages, 91 chunks, 91 embeddings in ~9 s.

### A3. What are the main components?
CLI (`cli.py`), configuration (`config.py`), registration (`registration.py`), job queue (`jobs.py`), workers
(`worker.py`), per-document processing (`processing.py`), extraction/OCR/chunking/embeddings (`extraction.py`,
`ocr.py`, `chunking.py`, `embeddings.py`), search (`search.py`, `rerank.py`), HTTP API (`api.py`), and the
database schema (`migrations/*.sql`, applied by `migrate.py`).

### A4. Why FastAPI?
**Simple:** It makes a web API with automatic input checking and free interactive documentation.
**Technical:** Pydantic models validate requests (types, ranges, `extra="forbid"`), errors become 422
automatically, OpenAPI docs are generated at `/docs`, and the lifespan hook lets us load the model and open the
connection pool once at start-up.
**In our code:** `api.create_app`, `SearchRequest` (e.g. `top_k: int = Field(10, ge=1, le=50)`), `lifespan`.
**Example:** `{"query":"x","top_k":500}` returns HTTP 422 without our code doing anything.

### A5. Why PostgreSQL?
**Simple:** One reliable database holds the documents, the search indexes and the to-do list for the workers.
**Technical:** ACID transactions, mature full-text search (`tsvector`, GIN), the pgvector extension, row locking
with `SKIP LOCKED` for a job queue, constraints and foreign keys that keep data consistent. One system to run,
back up and reason about.
**In our code:** `src/docintel/migrations/0001_initial_schema.up.sql`; `docker-compose.yml` (PostgreSQL 17,
127.0.0.1:5435).
**Example:** a chunk and its embedding are deleted automatically when a document is reprocessed
(`ON DELETE CASCADE`), so stale vectors cannot be returned.

### A6. Why pgvector instead of a separate vector database?
**Simple:** Vectors live next to the text they describe, so we never have to keep two databases in sync.
**Technical:** Joins between `embeddings`, `chunks` and `documents` in one query (e.g. the eligibility filter
`d.status = 'completed'`), transactional writes, HNSW index with cosine distance. At 45,830 vectors the HNSW
index is 89.5 MB and hybrid p50 is 28.5 ms — a dedicated vector DB adds operational cost without a measured need.
**In our code:** `0002_vector_hnsw_index.up.sql`; `search.vector_search`.
**Example:** `ORDER BY e.embedding <=> %(v)s::vector` with `WHERE e.model_name = %(m)s AND d.status = 'completed'`.

### A7. Why "local-first", and how is it enforced?
**Simple:** Documents never leave the laptop and nothing costs money per query.
**Technical:** `local_only=True` by default: the database must be loopback, ports 5432–5434 are refused, the API
binds only to loopback, Hugging Face is set offline, models load with `local_files_only`.
**In our code:** `config.check_db_target`, `config._is_loopback`, `FORBIDDEN_DB_PORTS`, `cli._enforce_local_only`,
`cli.cmd_serve` (refuses non-loopback hosts).
**Example:** setting `DOCINTEL_DB_PORT=5433` produces "port 5433 belongs to another project's PostgreSQL".

### A8. What is RAG, and which part does this project implement?
RAG (retrieval-augmented generation) = retrieve relevant passages, then let a language model write an answer
grounded in them. This project implements the **retrieval** part (ingestion, indexing, ranking, citations). It
does **not** generate answers; that is listed as a future improvement.

---

## B. Python and backend

### B1. How is the Python project structured?
**Simple:** Code in `src/docintel`, tests in `tests`, measurement scripts in `benchmarks`, explanations in `docs`.
**Technical:** "src layout" package `docintel` with one module per responsibility; `__main__.py` makes
`python -m docintel` work; tests import from `src` via `pythonpath = ["src"]` in `pyproject.toml`.
**In our code:** `src/docintel/__main__.py` calls `cli.main`; `docs/CODEBASE_WALKTHROUGH.md` explains each module.

### B2. Where are dependencies declared — requirements.txt or pyproject.toml?
**Simple:** In `pyproject.toml`, with exact versions.
**Technical:** There is no `requirements.txt`. `[project].dependencies` pins runtime packages
(`pypdfium2==5.15.2`, `fastembed==0.9.1`, `psycopg[binary]==3.3.10`, `psycopg-pool`, `fastapi`, `uvicorn`,
`pydantic-settings`); `[project.optional-dependencies].dev` pins `pytest`, `reportlab`, `httpx`. Exact pins
make results reproducible and let each licence be checked (comments next to each pin). `pip check` reports no
broken requirements.
**In our code:** `pyproject.toml`; licence review in `PROJECT_PROGRESS.md` §6–7.

### B3. Why a virtual environment?
**Simple:** It keeps this project's packages separate from every other Python project on the machine.
**Technical:** `.venv` isolates interpreter and site-packages, so pinned versions do not clash with global ones
and the environment can be recreated. Activated with `.\.venv\Scripts\Activate.ps1`.
**Example:** `python -m pip check` inside `.venv` → "No broken requirements found."

### B4. How is configuration handled?
**Simple:** Settings come from environment variables or a `.env` file, and are checked when the program starts.
**Technical:** `pydantic-settings` `Settings` class with prefix `DOCINTEL_`; types are enforced; a
`model_validator` checks ranges and cross-field rules (overlap < chunk size, rerank candidates ≤ max candidates,
loopback API host). The password is a `SecretStr` and never logged; `safe_db_label()` prints host/port/db only.
**In our code:** `config.Settings`, `Settings._check`, `get_settings` (cached), `.env.example`.

### B5. Which API endpoints exist?
**Simple:** One to check health, one to search (as POST or GET).
**Technical:** `GET /health` (database, pgvector version, counts, embedder and reranker status), `POST /search`
(JSON body `SearchRequest`), `GET /search?q=…` (same parameters as query string). Interactive docs at `/docs`.
**In our code:** `api.create_app` → `health`, `search_post`, `search_get`; reference in `docs/API.md`.

### B6. Which HTTP status codes does the API return, and why?
| Code | When | Code location |
|---|---|---|
| 200 | Successful health check or search | default |
| 422 | Invalid request: blank query, `top_k` outside 1–50, unknown field, wrong type | Pydantic validation; `HTTPException(422)` in `_run` for `SearchValidationError` |
| 503 | Database unreachable (`psycopg.OperationalError`, pool timeout); `mode=vector` without an embedding model; `/health` when the DB is down | `_db_down`, `_pool_timeout`, `_run` |
| 500 | Other database errors; response contains only `"search failed"` and a short reference id | `_db_error` |

**Example:** verified in the demo: blank query → 422; `top_k = 500` → 422.

### B7. Are the endpoints async or synchronous? Why?
**Simple:** The search handlers are normal (synchronous) functions; FastAPI runs them in a thread pool.
**Technical:** `health`, `search_post` and `search_get` are `def`, not `async def`, because psycopg (sync API) and
ONNX inference are blocking calls; FastAPI executes sync endpoints in a worker thread pool so the event loop is
not blocked. Only the `lifespan` context manager is `async`. Shared ONNX sessions are protected by
`threading.Lock` (`_embed_lock`, `_rerank_lock`) because concurrent calls on one session are serialised
deliberately. The server runs with `workers=1`.
**In our code:** `api.py` handlers; `search.SearchService.__init__`.
**Trade-off:** an async driver would help with many concurrent I/O-bound requests; here CPU inference dominates,
so it would not change throughput much.

### B8. How does the API avoid leaking internal details in errors?
Exception handlers map database errors to generic messages (`"database unavailable"`, `"search failed"` + a
12-character reference id that also appears in the server log). Connection strings, SQL and stack traces are never
returned. Logs are JSON lines with ids, counts and timings — never document text or passwords
(`logging_setup.JsonFormatter`).

### B9. How is the CLI built?
`argparse` with subcommands (`check`, `migrate`, `register`, `ingest`, `worker`, `status`, `search`, `serve`,
`failed`, `retry-failed`, `reprocess`); each maps to a `cmd_*` function via `set_defaults(fn=…)`.
`search --rerank/--no-rerank` uses `argparse.BooleanOptionalAction` so "not given" (None = use the default
setting) is different from "explicitly off". Exit codes: 0 OK, 2 invalid input/configuration, 3 vector retrieval
unavailable. **In our code:** `cli.build_parser`, `cli.main`.

### B10. How is dependency management kept safe?
Exact pins, a licence check before adding a package, no new dependency for the reranker (fastembed already ships
`TextCrossEncoder`), `pip check` in the final verification, and model files kept out of Git (`models/` is
git-ignored).

### B11. How do you test a FastAPI app without a running server?
`fastapi.testclient.TestClient` (needs `httpx`) calls the app in-process. `create_app` accepts a stub `service`,
a fake `embedder` or a `reranker`, so unit tests run without a database while integration tests use the real one.
**In our code:** `tests/test_api_units.py` (`StubService`), `tests/integration/test_search_db.py::test_api_end_to_end`.

---

## C. Database

### C1. What tables are there and how are they related?
**Simple:** A document has many pages; a page has many chunks; each chunk has an embedding; each document has
jobs and the paths where it was found.
**Technical:** `documents` (1 row per distinct content, `sha256 UNIQUE`) → `document_sources` (every path seen,
history via `superseded_at`), `pages` (`UNIQUE (document_id, page_number)`), `chunks` (FK to page and document),
`embeddings` (PK `(chunk_id, model_name)`), `ingestion_jobs` (queue). Plus `schema_migrations` (applied versions
and checksums).
**In our code:** `migrations/0001_initial_schema.up.sql`; ER diagram in `README.md`.

### C2. Primary and foreign keys — how are they used?
**Simple:** A primary key identifies a row; a foreign key says "this row belongs to that row" and the database
enforces it.
**Technical:** `bigint GENERATED ALWAYS AS IDENTITY` primary keys; FKs with `ON DELETE CASCADE` so deleting a
page removes its chunks and embeddings. A **composite FK** `chunks(page_id, document_id, page_number) →
pages(id, document_id, page_number)` guarantees a chunk's page number always agrees with its page.
`embeddings` uses a composite primary key `(chunk_id, model_name)`: one vector per chunk per model.
**Example:** inserting a chunk that claims page 5 while pointing at page 4's row is rejected by the database.

### C3. Which indexes exist and why?
| Index | Type | Purpose |
|---|---|---|
| `chunks_tsv_idx` | GIN on `tsv` | Full-text search |
| `embeddings_hnsw_cosine_idx` | HNSW, `vector_cosine_ops`, m=16, ef_construction=64 | Approximate nearest-neighbour search |
| `ingestion_jobs_claim_idx` | partial btree `(priority DESC, available_at, id) WHERE status='queued'` | Fast claim of the next job |
| `ingestion_jobs_lease_idx` | partial `WHERE status='running'` | Fast lease-expiry recovery |
| `ingestion_jobs_one_active_idx` | partial **unique** `(document_id, job_type) WHERE status IN ('queued','running')` | At most one live job per document |
| `document_sources_current_idx` | partial unique on `path_hash WHERE superseded_at IS NULL` | One current document per path |
| `documents_status_idx` | partial `WHERE status <> 'completed'` | Find unfinished documents |

Integration tests check the planner actually uses GIN and HNSW (`test_fts_query_uses_gin_index`,
`test_vector_query_uses_hnsw_index` in `tests/integration/test_search_db.py`).

### C4. What is a GIN index?
**Simple:** Like the index at the back of a book: for each word, the list of chunks that contain it.
**Technical:** Generalized Inverted Index: maps each lexeme in a `tsvector` to the rows containing it, so
`tsv @@ tsquery` does not scan every row. Our `chunks.tsv` is a generated column
`to_tsvector('english', text) STORED`, so it is always in sync with the text.
**Example:** 10k benchmark: full-text p50 2.8 ms over 45,830 chunks; GIN index 15.2 MB.

### C5. What is HNSW?
**Simple:** A "map of shortcuts" between similar vectors, so finding the nearest ones doesn't require comparing
against all of them.
**Technical:** Hierarchical Navigable Small World graph: layered proximity graphs; search greedily walks from a
top-layer entry point down to the nearest neighbours. Approximate (may miss a true neighbour), fast, needs no
training step, and supports incremental inserts — unlike IVFFlat, which must be trained on representative data.
Search breadth is `hnsw.ef_search`; we set it to `max(40, min(1000, 2 × candidates))` per query and use
`hnsw.iterative_scan = strict_order` (pgvector ≥ 0.8) so filtered queries still return enough rows.
**In our code:** `0002_vector_hnsw_index.up.sql` (comment explains HNSW vs IVFFlat); `search.vector_search`.

### C6. How are transactions used?
**Simple:** A transaction is "all or nothing": either every change in it is saved, or none.
**Technical:** Connections are autocommit by default; multi-statement work uses `with conn.transaction():`.
One transaction per registration batch, one for a document's pages + chunks, one per embedding batch, one for the
final "completed + succeeded". Never one transaction for the whole corpus (locks and memory would grow).
**In our code:** `db.connect` (autocommit), `registration._register_batch`, `processing._extract_stage`,
`processing._embed_stage`, end of `processing.process_job`.
**Example:** if the worker dies after 3 of 5 embedding batches, those 3 stay committed and the retry embeds only
the rest (`test_partial_failure_keeps_work_and_resumes_without_recompute`).

### C7. What is connection pooling and where is it used?
**Simple:** Keeping a few database connections open and lending them to requests, instead of opening a new one
each time.
**Technical:** The API uses `psycopg_pool.ConnectionPool` (min 1, max 4, `autocommit`, `dict_row`), opened at
start-up with `open(wait=False)` so the app starts even if the DB is down. Workers and CLI commands don't need a
pool: each process holds one connection (`db.ReconnectingConnection`), so total connections stay ≤ processes + 1,
far below `max_connections=50`.
**In our code:** `api._make_pool`, `db.ReconnectingConnection`.

### C8. What does `FOR UPDATE SKIP LOCKED` do?
**Simple:** Each worker grabs a job and "locks" it; other workers skip locked jobs instead of waiting, so no two
workers get the same job.
**Technical:** In `jobs.claim`, a CTE selects due queued jobs `ORDER BY priority DESC, available_at, id LIMIT n
FOR UPDATE SKIP LOCKED`, then updates them to `running` with `attempts + 1`, `locked_by` and a lease, returning
the claimed rows — atomically, in one statement.
**In our code:** `jobs.claim`; test `test_concurrent_workers_never_share_a_job`.
**Example:** 2 worker processes drained the 10k queue without a single duplicate job.

### C9. How do job leases and retry recovery work?
**Simple:** A worker "borrows" a job for 30 minutes. If it disappears, the job goes back on the list. Failed
jobs are retried later, waiting a bit longer each time.
**Technical:**
* `lease_expires_at = now() + 1800 s` at claim; every write first calls `jobs.fence`, which extends the lease
  **only if** `id`, `locked_by` and `status='running'` still match — otherwise `LeaseLost` is raised and the
  write is abandoned (a slow worker cannot overwrite a newer owner's work).
* `jobs.recover_expired` (each worker calls it at most every 60 s, `RECOVER_EVERY_S`) requeues running jobs whose
  lease expired, or fails them if out of attempts.
* `jobs.record_failure`: permanent errors (`PDFValidationError`: corrupt, encrypted, not a PDF…) fail
  immediately; others are requeued with `available_at = now() + backoff`, backoff = 30 s × 2^(attempt−1),
  capped at 3,600 s, ±20 % jitter (`jobs.backoff_seconds`), up to 3 attempts. Every failure is appended to
  `error_history`.
* `jobs.release` hands back claimed-but-unstarted jobs on graceful shutdown without spending an attempt.
**Example:** the interrupted 10k run recovered 2 expired leases on resume.

### C10. How do migrations work?
Plain SQL files `NNNN_name.up.sql` / `.down.sql`. `migrate.migrate_up` takes a PostgreSQL advisory lock (so two
processes can't migrate at once), applies each pending migration in its own transaction and records its SHA-256
checksum in `schema_migrations`; `docintel check` fails if an applied file was edited. Down migrations need
`--to N --yes`. **In our code:** `migrate.py`, `cli.cmd_migrate`.

### C11. How is SQL injection prevented?
All values are server-side parameters (`%s` / `%(name)s`), never string-formatted. User queries go through
`websearch_to_tsquery`, which never raises a syntax error. In the coverage fallback each lexeme is a bound
parameter turned into a single-term tsquery with `quote_literal(...)::tsquery`; only the parameter *names* are
generated (`search._coverage_sql`; test `test_coverage_sql_uses_only_generated_parameter_names`).

### C12. How is "duplicate PDF" handled in the database?
`documents.sha256` is `UNIQUE`; registration inserts with `ON CONFLICT (sha256) DO NOTHING`. A duplicate file gets
only a new `document_sources` row (provenance) — no second document, job, chunk or embedding.
**Example:** in the real-world set, `attention_is_all_you_need_COPY.pdf` was merged with the original.

---

## D. AI and RAG

### D1. What are embeddings?
**Simple:** A list of numbers that captures what a piece of text means; texts with similar meaning get similar
numbers.
**Technical:** A neural encoder maps text to a dense vector. We use `BAAI/bge-small-en-v1.5` (384 dimensions,
max 512 tokens) via fastembed's ONNX runtime on CPU. Document chunks are embedded as-is; queries get the bge
instruction prefix "Represent this sentence for searching relevant passages: ".
**In our code:** `embeddings.FastEmbedEmbedder`, `embeddings.create_embedder`, `Settings.query_prefix`.
**Example:** "look up facts in Wikipedia" is close to the abstract about "non-parametric memory" although the two
share almost no words.

### D2. What is vector search?
**Simple:** Turn the question into numbers, then find the stored chunks whose numbers are closest.
**Technical:** k-nearest-neighbour search over embeddings by a distance (cosine here), accelerated by an
approximate index (HNSW).
**In our code:** `search.vector_search` — `ORDER BY e.embedding <=> %(v)s::vector LIMIT n`.

### D3. What is cosine similarity?
**Simple:** How much two arrows point in the same direction: 1 = same direction, 0 = unrelated.
**Technical:** cos(a, b) = (a·b) / (‖a‖‖b‖). pgvector's `<=>` returns cosine **distance** = 1 − cosine
similarity. bge vectors are normalised, so cosine and inner product rank identically.
**In our code:** `SearchResult.vector_similarity` returns `1.0 - vector_distance`; shown as `sim=0.762` in the CLI.

### D4. What is semantic search?
Search by meaning rather than by exact words — in this project, the vector retriever. It handles paraphrases and
synonyms but is weaker on exact identifiers.

### D5. What is full-text search?
**Simple:** Keyword search that understands word forms ("generation" also matches "generated").
**Technical:** PostgreSQL converts text to a `tsvector` of stemmed lexemes (English config, stop words removed)
and queries to a `tsquery`; `@@` matches; `ts_rank_cd` (cover density) ranks. We use
`websearch_to_tsquery('english', q)`, which accepts any user input (quotes, `-`, `or`) safely.
**In our code:** `search.fts_search`; generated column `chunks.tsv`.

### D6. What does the full-text "coverage" strategy do?
`websearch_to_tsquery` requires **all** terms; a long natural question often matches no chunk. Default strategy
`all_else_coverage`: if the all-terms query finds anything, use it; otherwise rank chunks that match **any** term
by the number of distinct query lexemes they contain, then `ts_rank_cd`. `fts_match` in the response says which
path was used (`all_terms`, `coverage`, `none`). Measured: full-text MRR@10 0.578 → 0.733 on 38 questions
(p = 0.013), synthetic benchmark unchanged. **In our code:** `search.fts_search`, `search._coverage_sql`,
`Settings.search_fts_strategy`.

### D7. Why hybrid retrieval?
**Simple:** Keyword search is great at exact names and codes; vector search is great at meaning. Using both
covers each other's blind spots.
**Technical:** Lexical and dense retrievers fail on different queries. Fusing their rankings is robust without
query-type detection.
**Example (measured):** 10k synthetic corpus (identifier-style queries): vector-only Recall@10 0.04, full-text
1.00, hybrid 1.00. Real corpus (147 questions): Recall@1 full-text 0.565, vector 0.537, hybrid 0.585.

### D8. What is Reciprocal Rank Fusion?
**Simple:** Each list "votes" for its results; being near the top of a list gives more points; points are added.
**Technical:** score(d) = Σ over lists of w / (k + rank(d)), k = 60 (Cormack et al. 2009), w = 1 by default. It
uses ranks, not raw scores, so BM25-like and cosine scores never have to be calibrated against each other. A chunk
found by both lists appears once. Ties: higher score, then found by full-text, then better best rank, then lower
chunk id (deterministic).
**In our code:** `search.rrf_fuse`; tests `test_rrf_scores_and_order`, `test_rrf_ties_are_deterministic_and_prefer_full_text`.
**Example:** a chunk ranked fts#2 and vec#3 scores 1/62 + 1/63 = 0.0320 and beats one ranked vec#1 only (1/61 = 0.0164).

### D9. What is a cross-encoder, and how is it different from the embedding model?
**Simple:** The embedding model reads the question and the passage **separately**; a cross-encoder reads them
**together** and judges how well the passage answers the question.
**Technical:** Bi-encoder: query and document are encoded independently, so document vectors are precomputed and
compared by cosine — fast, scalable. Cross-encoder: one transformer pass over the concatenated (query, passage)
pair outputs a relevance score — more accurate (full attention between query and passage tokens) but nothing can
be precomputed. We use `Xenova/ms-marco-MiniLM-L-6-v2` (trained on MS MARCO passage ranking) through fastembed's
`TextCrossEncoder`.
**In our code:** `rerank.FastEmbedReranker`, `rerank.LazyReranker`, `rerank.rerank_order`; called in
`SearchService.search` when `rerank` is true.

### D10. Why is reranking slower?
**Simple:** The cross-encoder has to read all 30 candidate passages again for every question.
**Technical:** Vector search costs one query embedding (~11 ms) plus an index lookup; reranking costs 30
transformer forward passes over (query + passage) sequences of up to ~1,000 characters each, on CPU.
**Example (measured):** hybrid p50 71 ms vs reranked p50 2,118 ms (1,458 ms with 8 threads); in the demo
`rerank_ms` ≈ 1,000–1,200 ms while all other stages took ~20 ms together.

### D11. Why rerank only the top 30?
Cost grows linearly with candidates. Measured on 147 questions: top 10 → p50 709 ms, gain not significant
(p = 0.079); top 30 → Recall@1 0.653, significant (p = 0.040); top 50 → same quality as 30 at p50 3,320 ms.
30 was fixed before the evaluation (`Settings.search_rerank_candidates`).

### D12. What are Recall@1, Recall@5 and Recall@10?
**Simple:** The share of questions whose correct page appears in the first 1, 5 or 10 results.
**Technical:** For each question, hit@k = 1 if any of the top k results is a relevant (document SHA-256, page)
pair, else 0; Recall@k = mean over questions. Here Recall@1 equals page accuracy@1. "Document accuracy@1" relaxes
the condition to the right document.
**In our code:** `benchmarks/realworld_eval.py` (`first_hit`, `score`, `cmd_evaluate`).
**Example:** hybrid Recall@1 0.585, Recall@5 0.816, Recall@10 0.891.

### D13. What is MRR@10?
**Simple:** Rewards finding the right page near the top: 1 point at rank 1, ½ at rank 2, ⅓ at rank 3…, 0 if not in
the top 10; averaged over questions.
**Technical:** MRR@10 = mean of 1/rank of the first relevant result (0 if beyond 10). Hybrid 0.687, reranked 0.739.

### D14. How do you know an improvement is real and not noise?
Same fixed question set for every configuration, ground truth written before any search, and a **paired sign
test** on per-question reciprocal-rank changes. Reranker: 35 questions better, 19 worse → p = 0.040. A second
reranker (jina-tiny) gave 33/26, p = 0.435 → not adopted. Vector weighting in RRF was not confirmed → weight stays 1.

### D15. How was the ground truth built without bias?
157 questions (147 answerable + 10 unanswerable) written from the documents; each answer page located by an exact
text pattern over the original PDFs and checked visually on rendered page crops with highlighted evidence;
unanswerable questions checked by a corpus-wide scan; no ground truth decided from search results. The original 38
questions were kept unchanged. **In our code:** `benchmarks/realworld_qrels_v3_spec.py`,
`benchmarks/realworld_qrels_build.py`, output `benchmarks/realworld_qrels_v3.jsonl`.

### D16. What happens with a question the documents cannot answer?
The system still returns the top 10 results — there is no abstention yet. In B9 the reranker's top score separated
them in this data (median −8.1 for unanswerable vs 5.7 for answerable), but that threshold is not validated and not
used as a feature.

---

## E. PDF processing

### E1. Text-based vs scanned PDFs — what's the difference?
**Simple:** A text PDF contains the actual letters; a scanned PDF is just pictures of pages.
**Technical:** Born-digital PDFs have a text layer pypdfium2 can read; image-only scans have none (or a poor OCR
layer). We flag a page for OCR when its extracted text has fewer than `ocr_min_chars` = 20 characters.
**In our code:** `extraction.extract_pdf` sets `PageText.needs_ocr`; `ExtractedDocument.ocr_page_numbers`.

### E2. How does the OCR fallback work?
**Simple:** For pages without text, we take a picture of the page and let Tesseract read it.
**Technical:** `ocr.render_png` renders the page in grayscale at 300 dpi (lowered for very large pages, cap
40 M pixels); `TesseractEngine.image_to_text` pipes the PNG to `tesseract stdin stdout -l eng --dpi 300 --psm 3`.
The command is native `tesseract` if on PATH, else `wsl.exe -d Ubuntu-24.04 -u root -- tesseract`
(`ocr.resolve_command`). Max 200 OCR pages per document. An OCR failure never fails the document: the page is
marked `failed` or `ocr_required` and `processing.merge_ocr` computes the document's `ocr_status`.
**Example:** the 12 image-only NACA pages → 12 `ocr_completed` pages, 36 chunks, searchable (~30 s).

### E3. How are garbled text layers detected?
`textquality.text_quality` = share of a page's alphabetic words (≥ 3 letters) that are whole words in the
embedding model's tokenizer vocabulary; pages with < 10 words are not judged. Pages below 0.6 are OCR'd; OCR text
replaces them only if it scores ≥ 0.1 higher (`processing.low_quality_pages`, `processing.apply_quality_ocr`).
Real corpus: 47 pages checked, 17 replaced, all archive scans; 0 pages flagged in the 10k corpus.

### E4. What is chunking and why is it needed?
**Simple:** Cutting long pages into paragraph-sized pieces so search can point to a precise passage.
**Technical:** Embedding models have an input limit (bge: 512 tokens) and one vector per long page blurs meaning.
We cut at most 1,000 characters with 150 overlap, preferring paragraph, line, sentence, then word boundaries
in the second half of the window; never mid-word; never across pages.
**In our code:** `chunking.split_text`, `chunking.chunk_pages`, `Chunk` (with `char_start`/`char_end`).

### E5. How are page references preserved?
Chunks are created per page, so each chunk has exactly one `page_number` and offsets with
`page.text[char_start:char_end] == chunk.text`. The composite FK keeps chunk and page consistent; search returns
`page_number`, `char_start`, `char_end` (`test_result_metadata_points_back_to_page_text`).

### E6. How does SHA-256 deduplication work?
`hashing.sha256_file` reads 1 MB blocks (constant memory) and returns the hex digest; it is the document
identity (`documents.sha256 UNIQUE`). Originals are stored at `data/originals/<sha[0:2]>/<sha>.pdf`
(`storage.LocalFileStore.put`: temp file, re-hash, atomic rename). Before processing, the worker re-verifies the
file's hash (`processing._source_file`) so a changed file is never ingested under the wrong identity.

### E7. What is a stable `chunk_key` for?
`processing.chunk_key` = SHA-256 of (document hash, chunker version, chunk size, overlap, page, offsets). The same
bytes with the same parameters always produce the same key, so reprocessing is idempotent and keys are comparable
across runs (`test_reprocess_is_idempotent_with_stable_chunk_keys`).

### E8. Why pypdfium2?
**Simple:** It is Google Chrome's PDF engine — fast, accurate and free to use.
**Technical:** Python bindings for PDFium; per-page text extraction and rendering (also used for OCR) in one
library; BSD-3/Apache-2.0 licence (unlike AGPL-licensed PyMuPDF); distinguishes encrypted from corrupt files
(error code 4 → `encrypted`).
**In our code:** `extraction.extract_pdf`, `ocr.render_png`.

### E9. What are the extraction limitations?
Tables are flattened (read column by column); some fonts lose ligatures ("eectiveness"); chart-only pages have no
text; OCR is English-only by default and weak on handwriting and poor scans; noise in OCR of old scans (scanned
category Recall@1 0.40). pdfium's U+FFFE soft-hyphen markers are repaired by `extraction.normalize_text`.

### E10. How are bad files handled?
`extraction.validate_pdf` and `extract_pdf` raise `PDFValidationError` with a code: `not_found`, `empty`,
`too_large` (200 MB), `not_pdf` (no `%PDF-` header), `encrypted`, `corrupt`, `no_pages`, `too_many_pages`
(5,000). Invalid files are registered as `failed` without a job; failures during processing are permanent
(`processing.fail_permanently`) — retrying the same bytes cannot succeed.

---

## F. Scalability and reliability

### F1. How did we process 10,000 PDFs?
**Simple:** Two worker processes pulled jobs from the database queue until it was empty, each using 8 CPU threads
for embeddings.
**Technical:** Synthetic corpus (`benchmarks/generate_pdfs.py`, includes 50 scanned PDFs), registration in batches
of 200, `performance` profile (2 processes × 8 ONNX threads), embedding batch 16, 256 chunks per transaction.
Result: 10,000/10,000 completed, 0 failed, 24,122 pages, 45,830 chunks/embeddings, 2.46 PDFs/s, 11.25 chunks/s
on AC, 342.7 MB database. Tooling: `benchmarks/run_benchmark.py`, report in `docs/BENCHMARK_RESULTS.md`.

### F2. How are failed jobs recovered?
Transient errors: automatic retry with exponential backoff (3 attempts). Crashed worker: lease expiry → requeued
by `jobs.recover_expired`. After the last attempt: `failed`, inspectable with `docintel failed` (error code, message,
full `error_history`) and requeued with `docintel retry-failed` (`jobs.requeue_failed_ids` only revives a
document's newest job). `docintel reprocess` re-extracts specific documents.

### F3. How is memory controlled?
Lazy file discovery; registration batches of 200; one document at a time per worker; streamed hashing (1 MB);
embedding batch 16 texts per model call and 256 chunks per DB transaction; page/size caps (5,000 pages, 200 MB);
OCR one page at a time with a pixel cap; progress queries never scan the embeddings table. Measured: batch 16 →
peak worker 1.7 GB vs 5.1 GB at batch 64.

### F4. What would need to change for 100,000 PDFs?
**Honest answer: not tested.** The design has no corpus-wide transaction or in-memory list, so it should extend,
but I would expect to tune: HNSW build (`maintenance_work_mem`, possibly drop-load-rebuild for a first load), the
WSL VM memory cap (~6 GB), autovacuum after bulk inserts, disk for originals, and more worker machines (the queue
already supports workers on several machines). A linear projection from the 10k run is ≈ 11 h of embedding and
≈ 3.3 GB of database for similar short documents — a projection, not a measurement.

### F5. What happens when multiple workers run at the same time?
`SKIP LOCKED` gives each job to exactly one worker; the partial unique index prevents two live jobs for one
document; fencing prevents a worker whose lease expired from writing; registration writes rows in sorted order so
two concurrent registrations cannot deadlock; reprocessing locks job rows before the document row, the same order
as the worker. Tests: `test_concurrent_workers_never_share_a_job`, `test_lease_lost_worker_cannot_write`.

### F6. How does graceful shutdown work?
Ctrl+C / SIGTERM / SIGBREAK set a stop flag; the current job finishes; claimed-but-unstarted jobs are released
without spending an attempt; a second Ctrl+C exits immediately (`os._exit(130)`) and leases recover the job later.
The parent relays stop to children through a `multiprocessing.Event` that children **poll** (`watch_shared_stop`).
**In our code:** `worker._install_stop_handlers`, `worker.watch_shared_stop`, `Worker._release_all`.

### F7. What if the database restarts during ingestion?
Workers catch `psycopg.OperationalError`, close the connection and retry with backoff (up to 10 consecutive
failures, ~10 min) via `db.ReconnectingConnection`. Work in flight is safe: every write is its own transaction, and
the job resumes after lease expiry.

### F8. What are the current system limitations?
One laptop; synthetic 10k corpus; 100k and concurrent users untested; page-level precision (59 % right page first)
is the main quality gap; no abstention or answer generation; reranker slow on CPU; one judge for the question set;
API without authentication (loopback only); WSL idle shutdown stops the database unless kept alive; workers have no
service manager. Full list: `docs/ARCHITECTURE.md` "Known limitations".

---

## G. Debugging and engineering decisions

### G1. Why local embeddings instead of an embedding API?
Privacy (documents never leave the machine), zero per-call cost, no rate limits, reproducible results (fixed model
files in `models/`). bge-small is 65 MB and embeds ~11 chunks/s per laptop with 2 × 8 threads — enough for 10k
documents in about 80 minutes of processing.

### G2. Why batch size 16?
**Simple:** Smaller batches used a third of the memory and were even a little faster.
**Technical:** On real long documents a 64-text batch pads every text to the longest one and holds big activation
tensors. Measured on AC with the same 28 PDFs: batch 16 — 894 s, 11.28 chunks/s, peak worker RAM 1,670 MB;
batch 64 — 995 s, 10.14 chunks/s, 5,095 MB.
**In our code:** `Settings.embedding_batch_size = 16`, passed to `FastEmbedEmbedder`.

### G3. Why is reranking optional and not the default?
Quality gain confirmed (Recall@1 +0.068, p = 0.04) but latency ×20–30 and ~1 GB more RAM on CPU. A default should
be fast and predictable; users who prefer quality enable it per request (`"rerank": true`, `--rerank`) or globally
(`DOCINTEL_SEARCH_RERANK=true`). If the model is missing or fails, search falls back to RRF order with a warning.

### G4. Why processes instead of threads for workers?
ONNX inference is CPU-bound and each process gets its own model and thread pool; fastembed's built-in `parallel=`
mode stalled on Windows (measured). 2 × 8 threads gave 14.8 chunks/s vs 12.2 for 1 × 8 in the embedding benchmark.
Processes are started with the `spawn` context (`worker.run_workers`).

### G5. Which bugs did we discover and fix?
| Bug | Impact | Fix | Regression test |
|---|---|---|---|
| Parent blocked forever in `multiprocessing.Event.set()` at the end of a run | Every `ingest` would hang | Children poll `is_set()` (`worker.watch_shared_stop`) | `tests/test_worker_stop_regression.py` |
| pdfium U+FFFE soft-hyphen markers split words | 7,066 broken words in 25/26 PDFs | `extraction.normalize_text` re-joins them | `test_normalize_text_rejoins_words_split_by_soft_hyphen_markers` |
| Worker memory 5.1 GB on long documents | Risk of OOM in the 6 GB WSL VM | Default embedding batch 16 | config test |
| RRF score ties ranked vector-only matches above exact identifier matches | Pilot hybrid Recall@1 0.59 | Tie-break prefers full-text | `test_rrf_exact_identifier_regression_b5_pilot` |
| Cold first API request 1.19 s | Slow first search | Model loaded at start-up | `test_api_loads_embedder_at_startup` |
| Vocabulary loader took the first `tokenizer.json` found | Would use the reranker's vocabulary once both models are cached | Prefer the embedding model's tokenizer | `test_load_vocabulary_prefers_the_embedding_models_tokenizer` |
| A reranker scoring exception would surface as HTTP 500 | Search outage for an optional feature | Catch, keep RRF order, add a warning | `tests/test_search_units.py` |
| First coverage SQL took 1.3–4.5 s | Slow full-text fallback | Per-lexeme `@@` checks (30–180 ms, identical results) | `test_coverage_prefers_chunks_with_more_query_terms` |

### G6. What did you try that did not work?
`all_then_coverage` full-text (synthetic hybrid Recall@1 fell from 1.00 to 0.19 — rejected); vector-weighted RRF
(no confirmed gain — weight stays 1.0); jina-reranker-v1-tiny (p = 0.435 — not adopted); fastembed `parallel=`
mode (stalled on Windows).

### G7. How did you debug the shutdown hang?
The integration run stopped after all jobs succeeded. A `faulthandler` stack dump showed the parent inside
`multiprocessing/synchronize.py` `notify` during `Event.set()`. Reasoning: a child that exits while blocked in
`Event.wait()` stays counted as a sleeper, so `set()` waits for it forever. A control experiment reproduced it with
the old pattern and showed the polling fix does not block.

### G8. How do you make sure tests never touch real data?
Integration tests run in a separate database `docintel_test`, refuse a `DOCINTEL_DATABASE_URL` override and any
port other than 5435, and are reported as SKIPPED "BLOCKED" when the database is unreachable — never as passed
(`tests/integration/conftest.py`). Benchmark databases must end in `_bench`; benchmark checks are opt-in
(`-m benchmark`) and read-only.

### G9. How would you explain the difference between document accuracy and page accuracy?
Document accuracy@1 = the first result is from the right PDF (≈ 0.96 for hybrid); page accuracy@1 = it is also
the right page (0.585). The gap shows the retrievers find the right document but long documents contain many
similar pages — the main target for future work (page-level aggregation, passage reranking).

### G10. What would you do next with two more weeks?
1. Page-level ranking (aggregate chunk scores per page, rerank shorter passages). 2. A validated abstention signal.
3. Grounded answer generation with a local LLM citing pages. 4. A 100k benchmark. 5. A second judge for the
evaluation set.

---

## Quick-reference numbers

| Fact | Value |
|---|---|
| Embedding model / dimensions | `BAAI/bge-small-en-v1.5` / 384 |
| Chunk size / overlap | 1,000 / 150 characters |
| RRF k / rerank candidates | 60 / 30 |
| Lease / attempts / backoff | 1,800 s / 3 / 30 s × 2^(n−1), cap 3,600 s, ±20 % |
| Worker profile | `performance` 2 × 8, `light` 1 × 8 |
| 10k ingestion | 0 failed, 2.46 PDFs/s, 11.25 chunks/s, 342.7 MB |
| 10k hybrid search | Recall@1 1.00, p50 28.5 ms |
| Real-world hybrid (147 Q) | R@1 0.585, R@5 0.816, R@10 0.891, MRR@10 0.687, p50 71 ms |
| Real-world + reranker | R@1 0.653, R@5 0.878, R@10 0.932, MRR@10 0.739, p50 2,118 ms |
| Tests | 313 default + 6 benchmark |
