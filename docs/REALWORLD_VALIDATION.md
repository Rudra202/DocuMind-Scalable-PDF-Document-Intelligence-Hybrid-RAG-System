# Real-world validation (B7), tuning (B8), expanded evaluation and reranker (B9)

> **B9 update (2026-12-12, AC power):** the judged set grew to **157 questions** (147 answerable + 10
> unanswerable, qrels v3; the 38-question v2 set is unchanged). Default hybrid search on the 147:
> **Recall@1 0.585 · Recall@5 0.816 · Recall@10 0.891 · MRR@10 0.687**, p50 71 ms. An optional local
> cross-encoder reranker raises this to **0.653 · 0.878 · 0.932 · 0.739** (confirmed, p = 0.04) but costs
> ~1.5–2.1 s per query and ~1 GB RAM on this CPU, so it is **opt-in, not the default**. See
> [B9](#b9--157-question-evaluation-and-local-reranker-2026-12-12).

> **B8 update (2026-12-12, AC power):** final defaults give hybrid **Recall@1 0.632 · Recall@5 0.895 · Recall@10
> 0.974 · MRR@10 0.731** (B7: 0.553 / 0.816 / 0.868 / 0.667), p50 72 ms / p95 193 ms; ingestion with batch 16 is
> ~10 % faster than 64 and uses ~3× less memory. See [B8 — tuning and performance](#b8--tuning-and-performance-2026-12-12).
> Sections below that say B7 keep the original measurements.

_Run: 2026-12-12, laptop **on battery** for every timing below (Windows Kernel-Power: AC off since
14:40). All numbers are measured; raw output is git-ignored under `benchmarks/results/realworld/`._

**What this is:** a small, honest check of the unchanged pipeline on real documents of different
kinds, with relevance judged by hand. **What it is not:** a production guarantee. 26 documents and
38 questions are far too few for tight confidence intervals (one question = 2.6 points of recall).

## Summary

| | Result |
|---|---|
| Ingestion | **28 / 28 documents completed, 0 failed** (29 files: 1 byte-identical duplicate correctly merged) |
| Content | 2,683 pages · 10,081 chunks · 10,081 real 384-d embeddings · 32 pages OCR'd |
| Defects found and fixed | (1) pdfium soft-hyphen markers (U+FFFE) split **7,066 words** in 25 of 26 PDFs (36 % of chunks) → fixed in `normalize_text`; (2) embedding memory grew to ~5.2 GB with 2 workers on long documents → default model batch 64 → 16 (same measured speed) |
| Search, 38 questions (right document **and** page), **B7** | hybrid **Recall@1 0.553 · Recall@5 0.816 · Recall@10 0.868 · MRR@10 0.667**; vector 0.605 / 0.763 / 0.868 / 0.684; full-text 0.526 / 0.632 / 0.711 / 0.578 |
| Latency (in-process, warm, battery), **B7** | hybrid **p50 102 ms / p95 249 ms**; vector 55 / 70 ms; full-text 46 / 198 ms. HTTP API hybrid 117 / 275 ms |
| OCR spot check (18 hand-transcribed lines) | our Tesseract: 15 exact lines, 0.988 word recall; the archive's embedded OCR: 10 exact, 0.968 |
| Existing databases | Application DB and 10k benchmark DB **unchanged** (counts + chunk, embedding and SHA-256 checksums identical before/after) |

Compared with the synthetic 10k benchmark (hybrid Recall@1 = 1.00, p50 28.5 ms on AC), real documents
are much harder: retrieval quality is good for "which page?" in the top 5 but far from perfect at rank 1,
and long documents slow full-text and hybrid search down.

## Corpus

26 free public PDFs downloaded on 2026-12-12 into git-ignored `data/realworld/raw/` (list, URLs and licence
notes: `benchmarks/realworld_sources.tsv`), plus 3 derived test files built by `benchmarks/realworld_prepare.py`
(originals are never modified):

| Category | Documents | Pages | Notes |
|---|---|---|---|
| Research papers (arXiv) | 8: Transformer, BERT, RAG, Sentence-BERT, ColBERT, HNSW, C-Pack/BGE, RAG survey | 114 | two-column layouts, equations, tables |
| Technical / long reports | 6: NIST SP 800-53r5 (492 p), SP 800-63B, AI RMF, CSF 2.0; NASA SE Handbook (356 p), NASA/AIAA paper | 1,027 | long, repetitive structure |
| Tables / forms | 4: FIPS 197 (AES), FIPS 180-4 (SHA), IRS Form W-4 (2026), IRS Pub 15-T (2027) | 159 | dense tables, forms |
| Mixed layout | 3: US Constitution (GPO), Economic Report of the President 2024 (487 p), CHIPS Act (394 p) | 966 | charts, legal text, multi-column |
| Plain text | 1: RFC 9110 | 194 | monospace |
| Scanned (1945–1953) | 4 NACA reports (NASA NTRS) | 205 | **already carry the archive's OCR text layer** |
| Derived: duplicate | byte-identical copy of the Transformer paper under another name | 15 | duplicate detection |
| Derived: image-only | 12 pages of NACA Report 1135 + 6 pages of NACA TN 1592, rendered at 300 dpi **without a text layer** | 18 | forces our OCR fallback on real scan imagery |

Not obtainable by automated download that day (blocked or 404): CDC MMWR, RFC 8446 PDF, a Federal Reserve
report, a BLS release. Total: 29 files, 28 distinct SHA-256, 2,698 pages in files, 62 MB of originals.

## Ingestion (normal CLI pipeline, real model, OCR on, isolated database `docintel_real_bench`)

`benchmarks/realworld_eval.py ingest` → `python -m docintel ingest data/realworld/pdfs --profile performance`.

| | |
|---|---|
| Registration | 29 discovered, **28 registered, 1 duplicate** (one document with 2 source paths, no second job or embedding), 0 invalid, 1.5 s |
| Processing | 28 / 28 completed, 0 failed, 0 retries; 829.9 s; **12.2 chunks/s** (battery) |
| Extraction | 83 s in total (slowest document 39.6 s, incl. OCR); 2,683 pages, 7.5 M characters |
| OCR | 32 pages: all 18 image-only pages, 13 near-empty chart/blank pages of the Economic Report, 1 NACA page. 12 Economic-Report chart pages still have < 20 characters (figures are not searchable) |
| Database | 8.6 MB → 84.3 MB (10,088 chunks before the fix, 10,081 after) |
| Resources (79 samples) | system CPU avg 62 % (p95 73 %); worker Python private memory avg 4,979 MB, **max 5,207 MB**; PostgreSQL VM max 2,307 MB |

Re-processing all 28 documents after the fix: 811 s, 12.4 chunks/s, 0 failed.

## Extraction quality — what real PDFs exposed

1. **Words split by soft-hyphen markers (fixed).** pdfium returns U+FFFE where a word was hyphenated at a
   line end (`representa￾tion`). The pipeline stored it, so full-text search saw two fragments and the
   embedding model a broken word: 7,066 occurrences in 25 of 26 originals, 3,673 of 10,088 chunks (36 %).
   The synthetic corpus never hyphenates, so B1–B6 could not see it. `normalize_text` now removes U+FFFE /
   U+00AD and a following line break (unit test added); after re-processing, 0 chunks contain U+FFFE.
   Measured effect on this question set (same qrels v1): full-text Recall@10 0.684 → 0.711, vector Recall@10
   0.816 → 0.842; Recall@1/@5 unchanged. Documents ingested before the fix keep the markers until re-processed
   (the application and 10k databases were deliberately left untouched).
2. **Lost ligatures (not fixed).** Some fonts have no text mapping for ligature glyphs: ColBERT's text reads
   "eectiveness" (ff) and "is highlights" (Th). Needs OCR or a font-aware extractor.
3. **Tables are flattened column by column.** FIPS 197 Table 3 becomes "AES-128 AES-192 AES-256 4 6 8 128 192
   256 … 10 12 14": the cells survive, their row association does not. Search still found the page
   (q18 hybrid rank 1) because the same fact is also stated in prose.
4. **Embedded OCR text is trusted as-is.** The four NACA scans arrive with the archive's OCR layer, so our OCR
   (which only runs on pages with < 20 characters) never touched them. Quality varies: NACA TN 1716's title
   page reads "TABLESOFIIYI?ERGEOMETRIC FUNCTIONSFORUSEIN … ByVeraHuckel" — neither "hypergeometric" nor
   "Huckel" exists as a word (q35 is found only by vector search at rank 10).
5. **OCR spot check** (`benchmarks/realworld_ocr_check.py`): 18 lines transcribed by hand from 3 rendered scan
   pages, compared with the archive's embedded OCR (original PDF) and with our Tesseract 5.3.4 output at 300 dpi
   (image-only copy of the same page). Exact line found: **Tesseract 15 / 18, embedded 10 / 18**; mean word
   recall 0.988 vs 0.968. Tiny sample — indicative only, but it suggests re-OCRing pages with a low-quality text
   layer would help.

## Memory — a risk the synthetic run hid (fixed by configuration)

Worker memory reached **5.2 GB** here vs ≤ 0.78 GB on the synthetic 10k run. Cause, measured in a separate
process embedding 256 long real chunks (`embed_documents`, 8 threads):

| Model batch (`DOCINTEL_EMBEDDING_BATCH_SIZE`) | Peak working set | Peak private | Speed (2 runs, battery) |
|---|---|---|---|
| 5 (≈ one synthetic document) | 417 MB | 1,140 MB | — |
| 16 | 819 MB | 1,610 MB | 5.8 / 5.9 chunks/s |
| 64 (old default) | **2,315 MB** | **3,601 MB** | 5.9 / 5.8 chunks/s |

Synthetic documents (~5 chunks) never filled a 64-text batch; real long documents always do. The default is now
**16** (same speed, ~2.8× less peak memory per worker). A `.env` that sets `DOCINTEL_EMBEDDING_BATCH_SIZE`
explicitly still overrides it. Not yet re-measured: end-to-end throughput of a full ingestion at batch 16.

## Search evaluation

**Ground truth** (`benchmarks/realworld_qrels.jsonl`): 38 questions over all 26 source documents (34
keyword-style, 4 paraphrased), written from the documents **before any search was run**. For each question the
answer was confirmed on the rendered page image (scanned pages are judged visually only), and every page of the
document was scanned for the answer pattern so that all pages that answer it count as relevant (e.g. a result
stated in the abstract and in a table). Each line carries an evidence quote. One correction after a later visual
check: q33 also has the answer on page 2 (v2 file; v1 kept as `realworld_qrels_v1.jsonl`). A hit = a result
with the right document SHA-256 **and** a relevant page. MRR@10 = mean 1/rank of the first hit (0 if none).
Answers in the image-only copies count for q32–q34.

**Method:** `benchmarks/realworld_eval.py evaluate` — in-process `SearchService`, warm model, top_k = 10, each
query timed 3 times; `api` — the same queries through `POST /search` of `python -m docintel serve` on
127.0.0.1:8010.

| Mode (38 questions, final qrels v2) | Recall@1 | Recall@5 | Recall@10 | MRR@10 | p50 | p95 |
|---|---|---|---|---|---|---|
| Full-text | 0.526 | 0.632 | 0.711 | 0.578 | 46.3 ms | 198.0 ms |
| Vector | **0.605** | 0.763 | **0.868** | **0.684** | 55.4 ms | 70.4 ms |
| **Hybrid (default)** | 0.553 | **0.816** | **0.868** | 0.667 | 102.4 ms | 248.5 ms |
| Hybrid via HTTP API (client round trip) | 0.553 | 0.816 | — | 0.667 | 116.9 ms | 275.5 ms |

Before the soft-hyphen fix (qrels v1): full-text 0.526 / 0.632 / 0.684 / 0.575, vector 0.605 / 0.763 / 0.816 /
0.681, hybrid 0.553 / 0.816 / 0.868 / 0.667 (R@1 / R@5 / R@10 / MRR). The API returned exactly the in-process
results (identical recall/MRR in all modes); invalid requests (empty query, `top_k=0`, unknown mode) → 422;
server bound to 127.0.0.1 only and stopped afterwards.

| By category (hybrid) | n | Recall@1 | Recall@5 | MRR@10 |
|---|---|---|---|---|
| Research papers | 11 | 0.818 | 1.000 | 0.909 |
| Tables / forms | 6 | 0.667 | 0.833 | 0.750 |
| Scanned | 5 | 0.600 | 0.600 | 0.600 |
| Plain text (RFC) | 2 | 0.500 | 1.000 | 0.750 |
| Mixed layout | 5 | 0.400 | 0.800 | 0.587 |
| Technical / long reports | 9 | 0.222 | 0.667 | 0.379 |

Keyword-style questions (34), Recall@5: full-text 0.647, vector 0.735, **hybrid 0.853**. Paraphrased (4):
full-text 0.50, **vector 1.00**, hybrid 0.50 — too few to generalise, but consistent with the failure analysis.

### Failure analysis

* **Full-text needs every query word in one chunk.** Natural questions contain words the answer page does not
  ("minimum", "U.S.", "upper chamber"); then no chunk matches all terms and the any-term fallback ranks pages
  with frequent common words (q38 ranked IRS Pub 15-T pages first). Full-text misses 11 of 38 questions entirely.
* **Hybrid Recall@1 is below vector's:** when full-text returns weak candidates, RRF gives them equal weight and
  they push the right vector hit down (q17: vector rank 1, hybrid rank 8; q25: 4 vs 10). Hybrid still has the
  best Recall@5.
* **Long, repetitive standards** (SP 800-53, CHIPS Act, NASA handbook) contain many near-identical passages;
  the right document is usually found, the exact page less often (technical Recall@1 0.22).
* **Garbled embedded OCR** (q35) and **figures without text** cannot be found by any mode.
* **q38** (CSF 2.0 GOVERN function) is missed by every mode: vector finds the right document's overview pages
  (2, 5), which mention governance but do not define the function — a genuine miss, not a judging error.
* **Latency** is 3–4× the synthetic run's: chunks are longer, the any-term fallback scores many matches
  (full-text p95 ≈ 200 ms) and everything ran on battery (which halved ingestion speed in B5). The battery
  effect on search latency was not separated.

## Limitations

* 26 documents / 38 questions, one judge (the author of the questions), one laptop, on battery.
* English only; no handwriting; scans are clean typewritten/typeset 1940s–50s reports.
* Ground truth is page-level; partial answers spread across pages are counted as hits on any relevant page.
* No reranker, no query rewriting; full-text uses `websearch_to_tsquery('english')` with all-terms semantics.
* Table structure, figure text and ligature repair are not implemented. Re-OCR of low-quality text layers exists
  since B8 (threshold rule above); its score is a vocabulary heuristic that cannot judge numeric tables.

## Recommended next steps

B7's first three recommendations were done in B8; B9 grew the judged set to 157 questions and tested a local reranker.
Still open:

1. A second judge for the 157 questions, and more questions per document, to narrow confidence intervals.
2. Make reranking cheaper: rerank fewer, shorter passages (e.g. the best sentence window per chunk), int8 model, or
   page-level fusion before reranking — the page-vs-document gap (95.9 % vs 58.5 %) is the main target.
3. An abstention signal (e.g. a calibrated reranker-score threshold) validated on held-out questions.
4. Repeat the batch-size comparison a few times to measure run-to-run variance.

## B8 — tuning and performance (2026-12-12)

All measurements below use the **same 29 files and the same 38 questions (qrels v2)**; nothing in the ground
truth was changed. Every variant that was tried is listed, not only the chosen one.

### Ingestion: embedding batch 16 vs 64 (AC power, back to back)

Identical workload (29 files → 28 documents, 2,683 pages, 10,091 chunks, 49 OCR'd pages), same code, same
`performance` profile (2 processes × 8 threads), fresh databases `docintel_real_ac16_bench` /
`docintel_real_ac64_bench`; only `DOCINTEL_EMBEDDING_BATCH_SIZE` differs. AC on since 19:11:25 (Kernel-Power
event 105); runs 19:15–19:30 and 19:30–19:46 IST.

| Metric | Batch 16 | Batch 64 |
|---|---|---|
| Processing time | **894.4 s** | 995.0 s |
| PDFs/sec (avg. 96 pages per PDF) | **0.0313** | 0.0281 |
| Pages/sec | **3.00** | 2.70 |
| Chunks/sec (= embeddings/s) | **11.28** | 10.14 |
| Peak RAM, all worker Python processes (private) | **1,670 MB** | 5,095 MB |
| Average RAM, same | 1,611 MB | 4,461 MB |
| PostgreSQL VM peak | 2,065 MB | 2,171 MB |
| System CPU avg / p95 (22 logical CPUs) | 61 % / 84 % | 59 % / 77 % |
| Failures | 0 | 0 |

**Recommended default: 16** (now the default and in the local `.env`). It was faster in this run and uses about
**3× less memory**, which matters because memory pressure stopped the B5 run once. One run per setting: the
~10 % speed difference may partly be run-to-run variation; the memory difference is large and matches a
single-process probe (peak working set 0.8 GB vs 2.3 GB per process). B7's 5.2 GB was batch 64 on battery.

### Retrieval: what was tried

Two knobs, both new settings: `DOCINTEL_SEARCH_FTS_STRATEGY` and `DOCINTEL_SEARCH_VECTOR_WEIGHT` (weighted RRF:
`1/(k+r_fts) + w/(k+r_vec)`). Measured on `docintel_real_bench` (battery), in-process, 3 timings per query:

| Variant | Hybrid R@1 | R@5 | R@10 | MRR@10 | p50 | Full-text MRR@10 |
|---|---|---|---|---|---|---|
| Baseline (B7 code after the soft-hyphen fix) | 0.553 | 0.816 | 0.868 | 0.667 | 98 ms | 0.578 |
| Vector weight 1.5 | 0.579 | 0.816 | 0.868 | 0.680 | 97 ms | — |
| Vector weight 2 | 0.605 | 0.842 | 0.868 | 0.690 | 101 ms | — |
| Vector weight 3 | 0.605 | 0.842 | 0.895 | 0.693 | 102 ms | — |
| `all_then_coverage` (always fill with partial matches), w = 0.5 / 0.75 / 1 / 1.5 / 2 / 3 | 0.579–0.632 | 0.816–0.895 | 0.947 | 0.684–0.723 | 147–195 ms | 0.738 |
| **`all_else_coverage`** (partial matches ranked by number of query words, only when no chunk has all words), w = 1 | **0.605** | **0.868** | **0.947** | **0.705** | 152 ms | **0.733** |

* **Full-text matching was the real problem.** With `all_else_coverage`, full-text improves on 12 questions and
  gets worse on 2 (paired, sign test **p = 0.013**): MRR@10 0.578 → 0.733, Recall@5 0.632 → 0.816.
* **Vector weighting alone is not confirmed:** w = 2 changes 7 questions for the better and 4 for the worse
  (p = 0.55). The weight stays **1.0**; picking the best of several weights on these 38 questions would fit noise.
* **Hybrid with `all_else_coverage`** is better on every metric (10 questions better, 4 worse) but **p = 0.18 —
  not statistically confirmed** with 38 questions.
* **`all_then_coverage` was rejected** although it scored well here: on the synthetic 10k evaluation (300 queries,
  used as an independent regression check) it dropped hybrid Recall@1 from **1.00 to 0.19** and raised hybrid
  p50 to 390 ms (battery; 72–75 ms for the other strategies under the same conditions), because partial matches crowd out the single exact match in rank fusion.
  `all_else_coverage` leaves the synthetic results **identical** (all 1.00) with the same latency (same-power
  comparison: hybrid p50 72 vs 75 ms), since it only changes the case where nothing matches all words.
* First coverage implementation (unnesting every candidate's terms) took 1.3–4.5 s per query; rewritten as a sum of
  per-term `tsv @@ 'lexeme'` checks (bound parameters, `quote_literal`) — identical results, 30–180 ms.

### OCR fallback for garbled text layers (evidence first)

`benchmarks/realworld_textquality.py`: page text quality = share of words found in the embedding model's own
vocabulary (on disk; nothing installed). Born-digital pages: median 0.93 (13 of 2,437 below 0.6 — tables of hex
values, title pages). Archive-OCR scan pages: median 0.75, 34 of 166 below 0.6. Re-OCRing **all** 205 scan pages
with our Tesseract was a wash (83 pages better, 82 worse; 3.5 s/page on battery) — so a blanket re-OCR is not
justified. Per document it is very uneven: NACA TN 1716 median 0.20 (embedded) vs 0.75 (Tesseract).

Implemented (`textquality.py`, `processing.py`): pages with enough text but a score below
`DOCINTEL_OCR_QUALITY_THRESHOLD` (default **0.6**) are OCR'd too; the OCR text replaces the page text **only if it
scores at least `DOCINTEL_OCR_QUALITY_MARGIN` (0.1) higher**; both scores are recorded in page metadata. Measured:

| | Result |
|---|---|
| Pages checked / replaced | 47 / **17** — all on archive scans (TN 1716: 9, Report 1135: 5, TN 972: 2, TN 1592: 1); **0 of 13 born-digital pages replaced** |
| Extra OCR time | 167 s for 11 documents (battery) |
| Retrieval (same 38 questions) | q35 (garbled TN 1716 title page): **not found → rank 1** in all modes; only other change vector q34 rank 6 → 7. Hybrid 0.605 / 0.868 / 0.947 / 0.705 → **0.632 / 0.895 / 0.974 / 0.731** |
| Synthetic 10k corpus | 0 of 23,997 judgeable pages would be flagged (no cost) |
| Embedding check | re-embedding unchanged chunks at batch 16 gave cosine 1.000000 to the batch-64 vectors (no confound) |

One question is too few for a statistical claim; the mechanism (garbled layer → re-OCR → found) is shown
directly and by an end-to-end test with real Tesseract. The threshold 0.6 was chosen as the middle of 0.5/0.6/0.7,
which behaved alike in simulation.

### Final result (fresh ingestion with all defaults, AC power)

`docintel_real_ac16_bench`, evaluated on AC right after ingestion; old search strategy on the same database for comparison:

| Mode | Recall@1 | Recall@5 | Recall@10 | MRR@10 | p50 | p95 |
|---|---|---|---|---|---|---|
| Full-text (new) | **0.684** | 0.842 | 0.895 | **0.759** | 33.5 ms | 125.5 ms |
| Vector | 0.632 | 0.789 | 0.868 | 0.707 | 32.0 ms | 37.5 ms |
| **Hybrid (new defaults)** | **0.632** | **0.895** | **0.974** | **0.731** | **71.6 ms** | **193.2 ms** |
| Hybrid, old full-text strategy | 0.579 | 0.842 | 0.895 | 0.693 | 62.9 ms | 178.8 ms |
| Hybrid via HTTP API (round trip) | 0.632 | 0.895 | — | 0.731 | 65.4 ms | 129.0 ms |

From B7 to B8 (hybrid, same questions): Recall@1 0.553 → 0.632, Recall@5 0.816 → 0.895, Recall@10 0.868 → 0.974,
MRR@10 0.667 → 0.731. Contributions measured step by step: soft-hyphen fix (Recall@10 of full-text/vector),
coverage full-text (+0.038 MRR), quality OCR (+0.026 MRR, q35). Hybrid Recall@1 is still below full-text-only
Recall@1 (0.684) on this set; vector candidates that are close but on the wrong page still win some fusions.
The only question no mode finds: q38.

## B9 — 157-question evaluation and local reranker (2026-12-12)

### Expanded evaluation set (qrels v3)

`benchmarks/realworld_qrels_v3.jsonl`: the 38 v2 questions (first 38 lines byte-identical) + **119 new = 157**.
Questions were written from page excerpts of the original PDFs and from what each document covers, **before any
search**. `benchmarks/realworld_qrels_build.py` scans every page of the original PDFs for each question's answer
pattern (all matching pages are relevant; garbled scan pages confirmed visually), renders the answer region of every
question from the page image into contact sheets, and checks that unanswerable questions' key terms occur nowhere in
the corpus. **All 109 new answerable questions were checked on the rendered page** (108 crops + 1 full scan page);
every secondary match was reviewed in context. Verification changed the ground truth before any search (4 questions corrected, 5 pages excluded):
n072/n073 (an employee's Form W-4 vs the asked payee's Form W-4P), n091 (the same sentence exists for 1xx responses),
n083 reworded, 5 matching pages excluded because they do not answer the question.

| Category | Questions | | Kind | Questions |
|---|---|---|---|---|
| Research papers | 38 | | Factual / keyword | 122 (88 + 34) |
| Technical / long standards | 40 | | Semantic / paraphrased | 14 (10 + 4) |
| Tables / forms | 21 | | Natural (conversational) | 6 |
| Mixed layout | 21 | | Similar information in several documents | 5 |
| Scanned | 15 | | Unanswerable | 10 |
| Plain text (RFC) | 7 | | | |
| Several documents | 5 | | With > 1 relevant page / > 1 relevant document | 65 / 13 |
| Unanswerable | 10 | | | |

The multi-document questions about benchmarks (MS MARCO, GLUE) have lenient relevance sets (any page mentioning the
benchmark).

### Local reranker

`src/docintel/rerank.py`: after hybrid retrieval and RRF, the top `DOCINTEL_SEARCH_RERANK_CANDIDATES` (30) chunks are
scored by a local cross-encoder (query + chunk text) and reordered; results keep their document id, page, offsets and
text and gain `rerank_score` / `rank_before_rerank`. Runs on CPU through fastembed's ONNX `TextCrossEncoder`
(already a dependency — nothing new installed), from `models/` only in local-only mode. **Off by default**
(`DOCINTEL_SEARCH_RERANK=false`); per request `"rerank": true` (API) or `--rerank` (CLI). If the model is missing or
scoring fails, the RRF order is returned with a warning.

Models considered (fastembed catalogue, licence and size from the package metadata): **Xenova/ms-marco-MiniLM-L-6-v2**
(Apache-2.0, 0.08 GB — default), **jinaai/jina-reranker-v1-tiny-en** (Apache-2.0, 0.13 GB). Not downloaded:
bge-reranker-base (1.04 GB) and bge-reranker-v2-m3 (2.27 GB) as unnecessarily large; jina-reranker-v2 because its
licence is CC-BY-NC-4.0 (non-commercial). The rerank depth 30 was fixed before the evaluation; 10 and 50 are reported
only as sensitivity checks.

### Results (147 answerable questions, `docintel_real_ac16_bench`, AC power, 3 timings per query)

Page-level accuracy@1 = Recall@1 (the top result is a relevant page); document accuracy@1 = the top result is from a
relevant document (any page).

| Configuration | Recall@1 (page acc.@1) | Recall@5 | Recall@10 | MRR@10 | Doc acc.@1 | p50 | p95 |
|---|---|---|---|---|---|---|---|
| Full-text | 0.565 | 0.769 | 0.809 | 0.656 | 0.932 | 36 ms | 128 ms |
| Vector | 0.537 | 0.755 | 0.864 | 0.633 | 0.932 | 31 ms | 38 ms |
| **Hybrid (default)** | 0.585 | 0.816 | 0.891 | 0.687 | 0.959 | **71 ms** | **187 ms** |
| **Hybrid + MiniLM-L-6, top 30** | **0.653** | **0.878** | **0.932** | **0.739** | 0.952 | 2,118 ms | 3,024 ms |
| … same, 8 ONNX threads (1 timing per query) | 0.653 | 0.878 | 0.932 | 0.739 | 0.952 | 1,458 ms | 2,080 ms |
| Hybrid + jina-tiny, top 30 | 0.585 | 0.871 | 0.912 | 0.710 | 0.973 | 1,512 ms | 2,564 ms |
| Hybrid + MiniLM-L-6, top 10 (sensitivity) | 0.633 | 0.857 | 0.891 | 0.718 | 0.946 | 709 ms | 1,060 ms |
| Hybrid + MiniLM-L-6, top 50 (sensitivity) | 0.653 | 0.878 | 0.932 | 0.738 | 0.946 | 3,320 ms | 5,181 ms |

Paired comparison with default hybrid (questions whose reciprocal rank changed): MiniLM top 30 **35 better / 19 worse,
sign test p = 0.040 (confirmed)**; jina-tiny 33 / 26, p = 0.44 (not confirmed); MiniLM top 10 30 / 17, p = 0.08.
MiniLM gains are largest for paraphrased/semantic questions (4 paraphrased: MRR 0.59 → 0.83; 10 semantic: 0.48 → 0.58 —
small groups), mixed layouts (21: Recall@1 0.67 → 0.81) and research papers (38: 0.66 → 0.76); none for scanned
documents (15: 0.40 → 0.40). The rewritten evaluator reproduces the B8
numbers exactly on the 38 v2 questions (hybrid 0.632 / 0.895 / 0.974 / 0.731).

**Page vs document:** default hybrid puts the right *document* first for 95.9 % of the questions but the right *page*
for only 58.5 % — the remaining errors are mostly within the right document.

### Resources (`benchmarks/rerank_resources.py`, fresh process per configuration, 50 queries, depth 30)

| Configuration | Model load (+ warm-up) | Peak working set | Peak private | 50 queries |
|---|---|---|---|---|
| Embedder only (default search) | 0.87 s | 254 MB | 904 MB | 0.5 s |
| + MiniLM-L-6, 2 threads | +0.15 s | 1,292 MB | 2,101 MB | 79.2 s |
| + MiniLM-L-6, 8 threads | +0.14 s | 1,299 MB | 2,108 MB | 53.4 s |
| + jina-tiny, 2 threads | +0.36 s | 1,012 MB | 1,732 MB | 65.3 s |

Load times are with the model files already in the OS file cache.

### Decision

The reranker gives a **confirmed** quality gain (Recall@1 +0.068, MRR@10 +0.052) but makes a query **20–30× slower**
(p50 1.5–2.1 s vs 71 ms) and adds ~1 GB of peak memory on this CPU. It is therefore **not the default**; the existing
hybrid search stays the default and the fallback. Enable it (`DOCINTEL_SEARCH_RERANK=true`, or per request) where
answer quality matters more than latency, e.g. a single user looking up a specific page.

### Unanswerable questions

Every unanswerable question still returns 10 results — the system has no abstention. Illustrative only (threshold
chosen on this same data, not a feature): the cross-encoder's top-1 score is lower for unanswerable questions
(median −8.13) than for answerable ones (median 5.69); a cut-off at 0 would flag 8 of 10 unanswerable and 6 of 147
answerable questions.

## Reproduce

```powershell
# downloads (public URLs in benchmarks/realworld_sources.tsv) into data/realworld/raw/<category>/, then:
python benchmarks/realworld_prepare.py --raw data/realworld/raw --out data/realworld/pdfs
python benchmarks/realworld_profile.py data/realworld/pdfs > data/realworld/profile.json
python benchmarks/realworld_eval.py ingest   --pdf-dir data/realworld/pdfs --db-name docintel_real_bench --data-dir data/realworld/data --results benchmarks/results/realworld
python benchmarks/realworld_eval.py stats    --pdf-dir data/realworld/pdfs --db-name docintel_real_bench --results benchmarks/results/realworld
python benchmarks/realworld_eval.py evaluate --pdf-dir data/realworld/pdfs --db-name docintel_real_bench --results benchmarks/results/realworld
python benchmarks/realworld_textquality.py   --pdf-dir data/realworld/pdfs --db-name docintel_real_bench --results benchmarks/results/realworld --ocr-docs scanned/naca_hypergeometric_tables.pdf
# B8 variants: evaluate ... --fts-strategy all_then_any|all_then_coverage|all_else_coverage --vector-weight W --out NAME.json
# B9: build qrels v3 from the original PDFs (+ contact sheets), evaluate, reranker, resources
python benchmarks/realworld_qrels_build.py   --raw data/realworld/raw --sheets benchmarks/results/realworld/qrels_v3_sheets
python benchmarks/realworld_eval.py evaluate --pdf-dir data/realworld/pdfs --db-name docintel_real_ac16_bench --results benchmarks/results/realworld_b9 --qrels benchmarks/realworld_qrels_v3.jsonl [--rerank --rerank-candidates 30 --rerank-threads 8]
python benchmarks/rerank_resources.py         --db-name docintel_real_ac16_bench --out benchmarks/results/realworld_b9/resources.json
python benchmarks/realworld_ocr_check.py     --pdf-dir data/realworld/pdfs --db-name docintel_real_bench --results benchmarks/results/realworld
# API: $env:DOCINTEL_DB_NAME="docintel_real_bench"; python -m docintel serve --port 8010   (other window)
python benchmarks/realworld_eval.py api      --pdf-dir data/realworld/pdfs --db-name docintel_real_bench --results benchmarks/results/realworld --url http://127.0.0.1:8010
```
