# Search API

Local HTTP API over the ingested PDFs: hybrid retrieval = PostgreSQL full-text search +
pgvector similarity, fused with Reciprocal Rank Fusion (RRF). No external services.

```powershell
# database running first (docs/RUNBOOK_INTEGRATION.md steps 0-1), then:
$env:PYTHONPATH = "src"
python -m docintel serve                      # http://127.0.0.1:8000  (loopback only)
# interactive docs: http://127.0.0.1:8000/docs   OpenAPI: /openapi.json
python -m docintel search "attention heads" --top-k 5          # same search from the terminal
python -m docintel search "attention heads" --mode fts --json   # API-identical JSON
python -m docintel search "attention heads" --rerank           # + local cross-encoder reranking (opt-in, B9)
```

`serve` refuses non-loopback hosts while `DOCINTEL_LOCAL_ONLY=true`, loads the embedding model
at startup (~1 s) and opens a small connection pool (`DOCINTEL_API_POOL_MIN/MAX`, default 1/4).
The optional reranker (`DOCINTEL_SEARCH_RERANK`) is preloaded only when it is on by default; otherwise it is
loaded on the first request that asks for it.

## Endpoints

### `GET /health`
`200` with `status: "ok"`; `status: "degraded"` (still 200) when the embedding model could not be
loaded — full-text search keeps working; `503` with `status: "unavailable"` when the database is
unreachable.
```json
{"status":"ok","version":"0.1.0",
 "database":{"ok":true,"pgvector":"0.8.7","migrations":2,"documents":1,"chunks":52,"embeddings":52},
 "embedder":{"model":"BAAI/bge-small-en-v1.5","loaded":true,"error":null},
 "reranker":{"model":"Xenova/ms-marco-MiniLM-L-6-v2","enabled_by_default":false,"loaded":false,"error":null}}
```

### `POST /search` (JSON body) and `GET /search` (query string, `q=` instead of `query`)
| Field | Type | Default | Rules |
|---|---|---|---|
| `query` | string | — (required) | 1–1000 chars after whitespace is collapsed; not blank |
| `top_k` | int | 10 | 1–50 |
| `mode` | `hybrid` \| `fts` \| `vector` | `hybrid` | |
| `candidates` | int | `max(20, 4·top_k)` capped at 200 | `top_k` ≤ candidates ≤ 200; list length per retriever before fusion |
| `rrf_k` | int | 60 | 1–1000 |
| `rerank` | bool \| null | `null` = `DOCINTEL_SEARCH_RERANK` (default off) | `true`: rerank the top `DOCINTEL_SEARCH_RERANK_CANDIDATES` (30) fused chunks with the local cross-encoder |

Unknown fields are rejected (`422`).

Response (abridged; real output on arXiv 1706.03762v7):
```json
{"query":"attention heads","mode":"hybrid","top_k":3,"candidates":20,"rrf_k":60,
 "model":"BAAI/bge-small-en-v1.5","fts_match":"all_terms","result_count":3,
 "results":[
  {"rank":1,"chunk_id":17,"document_id":1,"document_uid":"10e7889a-…","filename":"1706.03762v7.pdf",
   "source_path":"C:\\…\\data\\inbox\\arxiv\\1706.03762v7.pdf","sha256":"bdfaa68d…df697",
   "page_number":5,"chunk_index":16,"char_start":0,"char_end":911,
   "text":"output values. These are concatenated and once again projected …",
   "rrf_score":0.032522,"fts_rank":1,"fts_score":0.4516,"vector_rank":2,
   "vector_distance":0.2876,"vector_similarity":0.7124}, …],
 "warnings":[],
 "timings_ms":{"embed_ms":13.97,"fts_ms":3.89,"vector_ms":7.46,"fetch_ms":1.82,"total_ms":27.4}}
```

* `page_number` + `char_start/char_end` locate the chunk exactly: `pages.text[char_start:char_end] == text`.
* `fts_rank` / `vector_rank` are 1-based positions in each retriever's list (`null` if that
  retriever did not return the chunk); `rrf_score = Σ 1/(rrf_k + rank)`.
* `vector_similarity = 1 − cosine distance`.
* `fts_match`: `all_terms` (every word matched), `coverage` (no chunk had all words: chunks ranked by
  how many query words they contain — default since B8), `any_term` (B3 strategy), `none`, or `not_run`.
* With reranking: `reranked: true`, `rerank_model`, per result `rerank_score` (cross-encoder score, higher =
  more relevant) and `rank_before_rerank` (position in the RRF order); `timings_ms.rerank_ms`. If the
  reranker cannot be loaded or fails, `reranked: false` and a warning — the RRF order is returned.
* `warnings` explains degraded results, e.g. "vector retrieval unavailable, full-text only" or
  "no embeddings stored for model …".

### Errors
| Status | When | Body |
|---|---|---|
| 422 | invalid request (empty query, out-of-range numbers, unknown field) | FastAPI validation detail |
| 503 | database unreachable / pool timeout | `{"detail":"database unavailable"}` |
| 503 | `mode=vector` but the embedding model is unavailable | `{"detail":"vector retrieval unavailable: …"}` |
| 500 | any other database error | `{"detail":"search failed","ref":"<12 hex>"}` — details only in the server log under that `ref` |

Connection strings, SQL and stack traces are never returned to clients.

## Examples

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/search -Method Post -ContentType application/json `
  -Body '{"query":"BLEU English-to-German","top_k":3}'
Invoke-RestMethod "http://127.0.0.1:8000/search?q=label%20smoothing&mode=fts&top_k=5"
Invoke-RestMethod "http://127.0.0.1:8000/search?q=How%20many%20rounds%20does%20AES-256%20use&rerank=true"
```
```bash
curl -s -X POST http://127.0.0.1:8000/search -H 'Content-Type: application/json' \
     -d '{"query":"attention heads","top_k":3}'
```

## How retrieval works

1. **Full-text**: `websearch_to_tsquery('english', query)` against `chunks.tsv` (GIN index
   `chunks_tsv_idx`), ranked by `ts_rank_cd`. User input cannot produce a tsquery syntax error.
   If no chunk contains all words, chunks containing any of the words are ranked by how many distinct query
   words they contain, then `ts_rank_cd` (B8 default `all_else_coverage`; `all_then_any` = B3 behaviour).
   Fusion weight of the vector list: `DOCINTEL_SEARCH_VECTOR_WEIGHT` (default 1.0).
2. **Vector**: the query is embedded with the same local model as ingestion (bge-small-en-v1.5
   with its query instruction prefix) and matched by cosine distance on the HNSW index
   `embeddings_hnsw_cosine_idx`, restricted to that model's vectors. `hnsw.ef_search` is set to
   ≥ 2 × candidates and `hnsw.iterative_scan = strict_order` per query.
3. **Fusion**: RRF over the two candidate lists; a chunk found by both is listed once with both
   ranks. Ties: higher score → found by full-text → better best-rank → lower chunk id
   (deterministic). Preferring the full-text match on exact ties fixed a measured failure in the
   B5 pilot (see docs/BENCHMARK_RESULTS.md).
4. **Eligibility**: only documents with `status = 'completed'` and at least one current
   (not superseded) source path are searched — stale versions and documents being reprocessed
   are never returned.
5. Metadata for the final `top_k` is fetched in one query.

## Optional reranking (B9)

6. **Rerank (opt-in)**: the top 30 fused chunks are scored by a local cross-encoder
   (`Xenova/ms-marco-MiniLM-L-6-v2`, Apache-2.0, ~80 MB, ONNX on CPU via fastembed) reading the query together
   with each chunk's text, and reordered by that score. Document ids, pages and offsets are unchanged.

Measured on 147 judged real-world questions (AC power; details in
[REALWORLD_VALIDATION.md](REALWORLD_VALIDATION.md#b9--157-question-evaluation-and-local-reranker-2026-12-12)):

| | Recall@1 | Recall@5 | MRR@10 | p50 | p95 | peak RAM (query process) |
|---|---|---|---|---|---|---|
| hybrid (default) | 0.585 | 0.816 | 0.687 | 71 ms | 187 ms | ~250 MB working set |
| hybrid + reranker (2 threads) | 0.653 | 0.878 | 0.739 | 2,118 ms | 3,024 ms | ~1,300 MB |
| hybrid + reranker (8 threads) | 0.653 | 0.878 | 0.739 | 1,458 ms | 2,080 ms | ~1,300 MB |

Confirmed better (35 questions better, 19 worse, p = 0.04) but 20–30× slower — therefore off by default.

## Measured latency (2026-12-12, 1 document / 52 chunks, laptop, warm server, 50 requests per mode)
| Mode | server p50 | server p95 | client round-trip p50 |
|---|---|---|---|
| fts | 2.0 ms | 4.0 ms | 4.3 ms |
| vector | 19.0 ms | 21.4 ms | 22.7 ms |
| hybrid | 20.3 ms | 23.0 ms | 24.2 ms |

Query embedding (~14 ms on CPU) dominates.

## Measured latency at 10,000 PDFs (2026-12-12, 45,830 chunks, in-process `SearchService`, warm, AC, 300 queries per case, top_k=10)

| Mode | p50 | p95 | max | Recall@10 (right document **and** page) | MRR@10 |
|---|---|---|---|---|---|
| fts (`REF-T0YD8P3`) | 2.76 ms | 4.18 ms | 7.62 ms | 1.000 | 1.000 |
| hybrid (natural-language question) | 28.53 ms | 40.79 ms | 52.75 ms | 1.000 | 1.000 |
| hybrid (`project reference REF-…`) | 26.27 ms | 35.46 ms | 45.78 ms | 1.000 | 1.000 |
| vector (natural-language question) | 24.79 ms | 39.24 ms | 48.41 ms | 0.043 | 0.012 |

Server-side times; add ~2–4 ms for HTTP (see the 52-chunk table). One sequential client —
concurrent load is not measured. Vector-only recall is low on this synthetic corpus because the
queries hinge on invented identifiers; the HNSW index matches exact search (96.4 % top-10 overlap).
Details: [BENCHMARK_RESULTS.md](BENCHMARK_RESULTS.md#search-evaluation).

## Measured on real documents (B7: 26 public PDFs, 10,081 chunks, 38 judged questions, on battery)

| Mode | in-process p50 / p95 | HTTP round trip p50 / p95 | Recall@1 | Recall@5 | MRR@10 |
|---|---|---|---|---|---|
| fts | 46.3 / 198.0 ms | 53.1 / 221.5 ms | 0.526 | 0.632 | 0.578 |
| vector | 55.4 / 70.4 ms | 78.1 / 89.6 ms | 0.605 | 0.763 | 0.684 |
| hybrid | 102.4 / 248.5 ms | 116.9 / 275.5 ms | 0.553 | 0.816 | 0.667 |

**After B8 (final defaults, fresh ingestion, AC power):**

| Mode | in-process p50 / p95 | HTTP round trip p50 / p95 | Recall@1 | Recall@5 | MRR@10 |
|---|---|---|---|---|---|
| fts | 33.5 / 125.5 ms | 36.4 / 106.6 ms | 0.684 | 0.842 | 0.759 |
| vector | 32.0 / 37.5 ms | 37.8 / 51.6 ms | 0.632 | 0.789 | 0.707 |
| hybrid | 71.6 / 193.2 ms | 65.4 / 129.0 ms | 0.632 | 0.895 | 0.731 |

The B7 table above was measured on battery with the B3 full-text strategy. The HTTP API returned exactly the in-process results; invalid requests returned 422. Real documents are slower
(longer chunks, the full-text any-term fallback) and much harder than the synthetic corpus — see
[REALWORLD_VALIDATION.md](REALWORLD_VALIDATION.md).
