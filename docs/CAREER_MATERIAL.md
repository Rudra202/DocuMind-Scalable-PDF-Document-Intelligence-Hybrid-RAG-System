# Career material — DocuMind

All numbers below are measured results from this repository (see README, docs/BENCHMARK_RESULTS.md and
docs/REALWORLD_VALIDATION.md). Keep the qualifiers ("synthetic", "on one laptop", "opt-in") when you reuse them:
an interviewer will ask, and the honest version is the stronger one.

## 1. Resume bullet points

* Built a local PDF document-intelligence pipeline in Python (pypdfium2, Tesseract OCR fallback, fastembed) with a
  PostgreSQL-backed job queue (`SKIP LOCKED`, leases, retries) and multi-process workers; ingested a **10,000-PDF
  synthetic benchmark with 0 failures** (45,830 chunks embedded at 11.25 chunks/s on a laptop CPU) and resumed an
  interrupted run with no lost or duplicated work.
* Implemented hybrid retrieval in **PostgreSQL + pgvector** — full-text (GIN) and 384-dimensional vector search
  (HNSW) fused with Reciprocal Rank Fusion — served through a FastAPI API and CLI with page-level citations;
  reached Recall@10 0.891 and p50 latency 71 ms on a **157-question hand-judged evaluation** over 26 real PDFs.
* Evaluated an optional local cross-encoder reranker that raised Recall@1 from 0.585 to 0.653 (statistically
  significant, p = 0.04) but increased median latency from 71 ms to 2.1 s, and shipped it as opt-in; found and
  fixed data-quality issues (soft-hyphen word splits in 25 of 26 PDFs, garbled scan text) and cut worker memory
  from 5.1 GB to 1.7 GB.

## 2. Short project description (resume)

**DocuMind — Scalable PDF Document Intelligence & Hybrid Search** · Python, PostgreSQL, pgvector, FastAPI, ONNX
Local-first system that ingests born-digital and scanned PDFs, embeds them on the CPU and answers queries with
hybrid full-text + vector retrieval and page-level citations. Benchmarked on 10,000 synthetic PDFs and evaluated
on 157 hand-judged questions; 313 automated tests.

## 3. LinkedIn project description

**DocuMind — scalable PDF document intelligence and hybrid retrieval**

I built a system that turns a folder of PDFs into a searchable knowledge base without sending a single document
to the cloud.

How it works: files are validated, fingerprinted with SHA-256 (so duplicates are stored once) and queued in
PostgreSQL. Worker processes claim jobs safely with `SELECT … FOR UPDATE SKIP LOCKED`, extract text page by page
with pypdfium2, fall back to Tesseract OCR for scanned or garbled pages, split pages into chunks that never cross
a page boundary, and compute 384-dimensional embeddings locally with fastembed (ONNX). Everything — documents,
pages, chunks, vectors and the job queue — lives in PostgreSQL with pgvector.

Search combines two retrievers: PostgreSQL full-text search for exact words and identifiers, and HNSW vector
search for meaning. Their rankings are merged with Reciprocal Rank Fusion, and an optional local cross-encoder
can rerank the top candidates. Every result returns the document, page number and character offsets, through a
FastAPI service or a CLI.

What I measured:
• 10,000 synthetic PDFs ingested with 0 failures on one laptop (2.46 PDFs/s), including recovery from an
  interruption with no duplicate work
• 157 hand-judged questions over 26 real public PDFs (research papers, NIST/NASA reports, tax forms, 1950s scans):
  hybrid search Recall@10 0.891, median latency 71 ms
• An optional reranker improved Recall@1 from 0.585 to 0.653, but added ~2 s per query on CPU, so I kept it opt-in

What I learned: designing for failure (leases, idempotent retries), why hybrid retrieval beats either retriever
alone, and how to make retrieval decisions with a fixed evaluation set instead of intuition.

Stack: Python 3.12 · PostgreSQL 17 · pgvector · FastAPI · psycopg 3 · fastembed/ONNX Runtime · Tesseract ·
Docker (WSL) · pytest

## 4. GitHub repository description (≤ 350 characters)

Local-first PDF document intelligence: OCR fallback, local embeddings, PostgreSQL + pgvector, hybrid full-text +
vector search with RRF, optional cross-encoder reranking, FastAPI. Benchmarked on 10k synthetic PDFs, evaluated on
157 hand-judged questions.

Suggested topics: `rag` `pgvector` `postgresql` `hybrid-search` `fastapi` `pdf` `ocr` `embeddings` `python`

## 5. 30-second introduction

"I built DocuMind, a local search system for PDF collections. It extracts text from PDFs — using OCR for scanned
pages — stores pages, chunks and embeddings in PostgreSQL with pgvector, and answers questions with hybrid search
that combines keyword matching and semantic vectors. Every answer points to the exact page. I tested it on
10,000 synthetic PDFs with zero failures and evaluated it on 157 hand-checked questions over real documents,
where the right page is in the top ten about 89 % of the time. It all runs on a laptop, with no cloud APIs."

## 6. Two-minute technical explanation

"The problem: people need to find specific pages in large PDF collections, and many can't upload private
documents to a cloud service. So the constraint was: everything local, and every answer traceable to a page.

**Ingestion.** A registration step walks the folder, validates each file, computes a SHA-256 hash — that's the
document's identity, so duplicates are stored once — and inserts a document row and a job row. The queue is just
a PostgreSQL table: workers claim jobs with `SELECT … FOR UPDATE SKIP LOCKED`, so several processes never get the
same job. Each job has a lease; if a worker dies, the lease expires and another worker picks the job up. Every
write first checks the worker still owns the job, so a slow worker can't overwrite someone else's result.

**Processing.** A worker extracts text with pypdfium2 page by page. Pages with almost no text — scans — are
rendered at 300 dpi and sent to Tesseract. I also detect garbled text layers by checking what share of the words
are real vocabulary words. Pages are chunked into about 1,000 characters without crossing page boundaries, and
each chunk gets a 384-dimensional embedding from bge-small, running locally through ONNX. Extraction and each
embedding batch commit separately, so a retry continues where it stopped.

**Search.** Two retrievers run in PostgreSQL: full-text search on a GIN-indexed tsvector, and cosine similarity
on an HNSW vector index. I merge them with Reciprocal Rank Fusion — each list contributes 1/(60 + rank) — which
avoids comparing incompatible scores. Optionally, a cross-encoder reranks the top 30.

**Results.** On 10,000 synthetic PDFs ingestion completed with zero failures at about 2.5 PDFs per second, and it
survived an interruption. On 157 hand-judged questions over real PDFs, hybrid search had Recall@10 of 0.89 at
71 ms median. The reranker raised Recall@1 from 0.585 to 0.653 — statistically significant — but took about two
seconds per query on CPU, so I made it opt-in.

**Limits.** One laptop; 100k documents not tested; no answer generation yet; page-level ranking on long documents
is the main weakness, and that's what I'd improve next."

## Phrases to avoid

* "Production-ready", "scales to 100k / millions" — not measured.
* "99 % accuracy" or any number not in the docs — the real-world figures are 0.585 (Recall@1) and 0.891 (Recall@10).
* "Uses an LLM" / "ChatGPT-like answers" — the system retrieves evidence; it does not generate answers.
