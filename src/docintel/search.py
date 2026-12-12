"""Hybrid retrieval (B3): PostgreSQL full-text search + pgvector similarity, fused with RRF.

Retrievers
* Full-text: `chunks.tsv` (generated `to_tsvector('english', text)`, GIN index) matched with
  `websearch_to_tsquery('english', q)` - user input can never cause a tsquery syntax error.
  All terms must match; if that finds nothing, a fallback matches ANY term. Ranked by
  `ts_rank_cd` (cover density), ties broken by chunk id.
* Vector: cosine distance `<=>` on `embeddings.embedding` (HNSW, vector_cosine_ops) for the
  query embedder's model only. `hnsw.ef_search` is raised to at least 2x the candidate count and
  `hnsw.iterative_scan = strict_order` (pgvector >= 0.8) keeps filtered queries returning enough rows.

Fusion: Reciprocal Rank Fusion, score(d) = sum over lists of 1 / (k + rank_in_list(d)), k = 60
by default. A chunk found by both retrievers appears once. Ties: higher score, then found by
full-text, then better best-rank, then lower chunk id (deterministic).

Eligibility (both retrievers): document status 'completed' and at least one current
(not superseded) source path, so stale content and half-processed documents are not returned.
"""

import logging
import re
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Literal

import psycopg

from docintel.config import Settings
from docintel.db import vector_literal
from docintel.rerank import RerankerUnavailable, rerank_order

Mode = Literal["hybrid", "fts", "vector"]
log = logging.getLogger(__name__)

_ELIGIBLE = """
    d.status = 'completed'
    AND EXISTS (SELECT 1 FROM document_sources s
                WHERE s.document_id = d.id AND s.superseded_at IS NULL)
"""
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


class EmbedderUnavailable(RuntimeError):
    """The query embedding model could not be loaded (e.g. not in models/ in local-only mode)."""


class SearchValidationError(ValueError):
    """The search request is invalid (empty query, bad top_k, ...)."""


@dataclass(frozen=True)
class FtsHit:
    chunk_id: int
    score: float


@dataclass(frozen=True)
class VectorHit:
    chunk_id: int
    distance: float


@dataclass
class Fused:
    chunk_id: int
    rrf_score: float
    ranks: dict[str, int]  # retriever name -> 1-based rank in that retriever's list


@dataclass
class SearchResult:
    rank: int
    chunk_id: int
    document_id: int
    document_uid: str
    filename: str
    source_path: str | None
    sha256: str
    page_number: int
    chunk_index: int
    char_start: int
    char_end: int
    text: str
    rrf_score: float
    fts_rank: int | None = None
    fts_score: float | None = None
    vector_rank: int | None = None
    vector_distance: float | None = None
    rerank_score: float | None = None  # cross-encoder score when reranked (B9)
    rank_before_rerank: int | None = None

    @property
    def vector_similarity(self) -> float | None:
        return None if self.vector_distance is None else 1.0 - self.vector_distance


@dataclass
class SearchResponse:
    query: str
    mode: Mode
    top_k: int
    candidates: int
    rrf_k: int
    model: str | None
    fts_match: str  # "all_terms" | "any_term" | "none" | "not_run"
    results: list[SearchResult]
    warnings: list[str] = field(default_factory=list)
    timings_ms: dict[str, float] = field(default_factory=dict)
    reranked: bool = False
    rerank_model: str | None = None


# ---------------------------------------------------------------- pure helpers (unit-tested)

def normalize_query(query: str | None, max_chars: int) -> str:
    if query is None:
        raise SearchValidationError("query is required")
    q = " ".join(query.split())  # collapse whitespace, strip
    if not q:
        raise SearchValidationError("query must not be empty")
    if len(q) > max_chars:
        raise SearchValidationError(f"query is longer than {max_chars} characters")
    if "\x00" in q:
        raise SearchValidationError("query contains a NUL character")
    return q


def any_term_tsquery_text(query: str) -> str | None:
    """'a b-c' -> 'a | b | c' for to_tsquery (only letters/digits: no tsquery syntax injection)."""
    words = _WORD.findall(query)
    return " | ".join(dict.fromkeys(w.lower() for w in words)) or None


def default_candidates(top_k: int, max_candidates: int) -> int:
    return max(top_k, min(max_candidates, max(20, 4 * top_k)))


def rrf_fuse(ranked: dict[str, Sequence[int]], k: int = 60,
             weights: dict[str, float] | None = None) -> list[Fused]:
    """(Weighted) Reciprocal Rank Fusion over ranked lists of chunk ids (best first):
    score(d) = sum over lists of weight(list) / (k + rank_in_list(d)); weight defaults to 1.

    A chunk repeated inside one list counts once, at its best position. Lists may be empty.
    """
    if k < 1:
        raise ValueError("rrf k must be >= 1")
    weights = weights or {}
    if any(w <= 0 for w in weights.values()):
        raise ValueError("rrf weights must be > 0")
    fused: dict[int, Fused] = {}
    for name, ids in ranked.items():
        seen: set[int] = set()
        rank = 0
        for chunk_id in ids:
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            rank += 1
            f = fused.setdefault(chunk_id, Fused(chunk_id, 0.0, {}))
            f.rrf_score += weights.get(name, 1.0) / (k + rank)
            f.ranks[name] = rank
    # Exact score ties: prefer a chunk the full-text retriever found (an exact match on rare
    # terms such as IDs is stronger evidence than vector similarity of templated text - measured
    # in the B5 pilot), then the better best-rank, then the lower chunk id (deterministic).
    return sorted(fused.values(),
                  key=lambda f: (-f.rrf_score, 0 if "fts" in f.ranks else 1, min(f.ranks.values()), f.chunk_id))


# ---------------------------------------------------------------- retrievers (SQL)

_MAX_COVERAGE_TERMS = 32


def _coverage_sql(n_terms: int) -> str:
    """Any-term candidates ranked by the number of distinct query lexemes they contain.

    Each lexeme is a bound parameter turned into a single-lexeme tsquery with quote_literal, so
    user text never becomes tsquery syntax; only the parameter names are generated here."""
    coverage = " + ".join(f"(c.tsv @@ quote_literal(%(l{i})s)::tsquery)::int" for i in range(n_terms))
    return f"""
        WITH q AS (SELECT to_tsquery('english', %(any)s) AS tsq)
        SELECT c.id AS chunk_id, ({coverage}) AS coverage, ts_rank_cd(c.tsv, q.tsq) AS score
        FROM q, chunks c JOIN documents d ON d.id = c.document_id
        WHERE numnode(q.tsq) > 0 AND c.tsv @@ q.tsq AND {_ELIGIBLE}
              AND NOT (c.id = ANY(%(exclude)s::bigint[]))
        ORDER BY coverage DESC, score DESC, c.id
        LIMIT %(limit)s
    """


def fts_search(conn: psycopg.Connection, query: str, limit: int,
               strategy: str = "all_then_any") -> tuple[list[FtsHit], str]:
    """Full-text candidates. Returns (hits, match_kind).

    all_then_any: all terms (websearch syntax); only if that finds nothing, any term by ts_rank_cd.
    all_then_coverage: all terms first, then the remaining slots are filled with chunks matching
    any term, ranked by how many distinct query terms they contain, then ts_rank_cd (B8).
    all_else_coverage: all terms; only if that finds nothing, any term ranked by coverage, then
    ts_rank_cd (B8: same as all_then_any whenever an all-terms match exists).
    """
    if strategy not in ("all_then_any", "all_then_coverage", "all_else_coverage"):
        raise ValueError(f"unknown full-text strategy {strategy!r}")
    sql = f"""
        SELECT c.id AS chunk_id, ts_rank_cd(c.tsv, q.tsq) AS score
        FROM {{tsq}} AS q(tsq), chunks c JOIN documents d ON d.id = c.document_id
        WHERE numnode(q.tsq) > 0 AND c.tsv @@ q.tsq AND {_ELIGIBLE}
        ORDER BY score DESC, c.id
        LIMIT %(limit)s
    """
    rows = conn.execute(
        sql.format(tsq="(SELECT websearch_to_tsquery('english', %(q)s))"), {"q": query, "limit": limit}
    ).fetchall()
    if strategy in ("all_then_coverage", "all_else_coverage"):
        hits = [FtsHit(r["chunk_id"], float(r["score"])) for r in rows]
        if hits and strategy == "all_else_coverage":
            return hits, "all_terms"
        any_terms = any_term_tsquery_text(query)
        lexemes: list[str] = []
        if len(hits) < limit and any_terms and " | " in any_terms:
            lexemes = conn.execute("SELECT tsvector_to_array(to_tsvector('english', %s)) AS l",
                                   (" ".join(_WORD.findall(query)),)).fetchone()["l"][:_MAX_COVERAGE_TERMS]
        if len(lexemes) >= 2:
            params = {"any": any_terms, "exclude": [h.chunk_id for h in hits], "limit": limit - len(hits),
                      **{f"l{i}": lex for i, lex in enumerate(lexemes)}}
            more = conn.execute(_coverage_sql(len(lexemes)), params).fetchall()
            if more:
                kind = "all_terms+coverage" if hits else "coverage"
                return hits + [FtsHit(r["chunk_id"], float(r["score"])) for r in more], kind
        return hits, "all_terms" if hits else "none"
    if rows:
        return [FtsHit(r["chunk_id"], float(r["score"])) for r in rows], "all_terms"
    any_terms = any_term_tsquery_text(query)
    if any_terms and " | " in any_terms:
        rows = conn.execute(
            sql.format(tsq="(SELECT to_tsquery('english', %(q)s))"), {"q": any_terms, "limit": limit}
        ).fetchall()
        if rows:
            return [FtsHit(r["chunk_id"], float(r["score"])) for r in rows], "any_term"
    return [], "none"


def vector_search(conn: psycopg.Connection, query_vector, model_name: str, limit: int) -> list[VectorHit]:
    """Nearest chunks by cosine distance, for one embedding model."""
    with conn.transaction():
        conn.execute("SELECT set_config('hnsw.ef_search', %s, true)", (str(max(40, min(1000, 2 * limit))),))
        conn.execute("SELECT set_config('hnsw.iterative_scan', 'strict_order', true)")
        rows = conn.execute(
            f"""
            SELECT e.chunk_id, (e.embedding <=> %(v)s::vector) AS distance
            FROM embeddings e
            JOIN chunks c ON c.id = e.chunk_id
            JOIN documents d ON d.id = c.document_id
            WHERE e.model_name = %(m)s AND {_ELIGIBLE}
            ORDER BY e.embedding <=> %(v)s::vector, e.chunk_id
            LIMIT %(limit)s
            """,
            {"v": vector_literal(query_vector), "m": model_name, "limit": limit},
        ).fetchall()
    return [VectorHit(r["chunk_id"], float(r["distance"])) for r in rows]


def fetch_chunks(conn: psycopg.Connection, chunk_ids: Sequence[int]) -> dict[int, dict]:
    """Metadata for the final results in one query (no N+1)."""
    if not chunk_ids:
        return {}
    rows = conn.execute(
        """
        SELECT c.id AS chunk_id, c.document_id, d.document_uid::text AS document_uid,
               d.original_filename AS filename, d.sha256,
               (SELECT s.source_path FROM document_sources s
                 WHERE s.document_id = d.id AND s.superseded_at IS NULL
                 ORDER BY s.last_seen_at DESC, s.id DESC LIMIT 1) AS source_path,
               c.page_number, c.chunk_index, c.char_start, c.char_end, c.text
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE c.id = ANY(%s::bigint[])
        """,
        (list(chunk_ids),),
    ).fetchall()
    return {r["chunk_id"]: r for r in rows}


def model_has_embeddings(conn: psycopg.Connection, model_name: str) -> bool:
    return bool(conn.execute(
        "SELECT EXISTS (SELECT 1 FROM embeddings WHERE model_name = %s) AS x", (model_name,)
    ).fetchone()["x"])


# ---------------------------------------------------------------- service

ConnFactory = Callable[[], AbstractContextManager[psycopg.Connection]]


class SearchService:
    """Runs searches. `connection()` yields a pooled connection; `embedder_provider()` returns
    the query embedder or raises EmbedderUnavailable."""

    def __init__(self, settings: Settings, connection: ConnFactory,
                 embedder_provider: Callable[[], object],
                 reranker_provider: Callable[[], object] | None = None) -> None:
        self.settings = settings
        self._connection = connection
        self._embedder_provider = embedder_provider
        self._reranker_provider = reranker_provider
        self._embed_lock = threading.Lock()  # one ONNX session shared by request threads
        self._rerank_lock = threading.Lock()  # same for the cross-encoder session

    def _embed_query(self, query: str):
        embedder = self._embedder_provider()
        with self._embed_lock:
            vec = embedder.embed_query(query)
        if len(vec) != self.settings.embedding_dimensions:
            raise EmbedderUnavailable(f"embedder returned {len(vec)} dimensions")
        return embedder.model_name, vec

    def search(self, query: str, top_k: int | None = None, mode: Mode = "hybrid",
               candidates: int | None = None, rrf_k: int | None = None,
               rerank: bool | None = None) -> SearchResponse:
        s = self.settings
        t_start = time.perf_counter()
        q = normalize_query(query, s.search_max_query_chars)
        top_k = s.search_default_top_k if top_k is None else top_k
        if not 1 <= top_k <= s.search_max_top_k:
            raise SearchValidationError(f"top_k must be between 1 and {s.search_max_top_k}")
        candidates = default_candidates(top_k, s.search_max_candidates) if candidates is None else candidates
        if not top_k <= candidates <= s.search_max_candidates:
            raise SearchValidationError(f"candidates must be between top_k and {s.search_max_candidates}")
        rrf_k = s.search_rrf_k if rrf_k is None else rrf_k
        if not 1 <= rrf_k <= 1000:
            raise SearchValidationError("rrf_k must be between 1 and 1000")
        if mode not in ("hybrid", "fts", "vector"):
            raise SearchValidationError("mode must be hybrid, fts or vector")

        warnings: list[str] = []
        timings: dict[str, float] = {}
        model_name = None
        query_vec = None
        if mode in ("hybrid", "vector"):
            t = time.perf_counter()
            try:
                model_name, query_vec = self._embed_query(q)
            except EmbedderUnavailable as e:
                if mode == "vector":
                    raise
                warnings.append(f"vector retrieval unavailable, full-text only: {e}")
            timings["embed_ms"] = _ms(t)

        fts_hits: list[FtsHit] = []
        vec_hits: list[VectorHit] = []
        fts_match = "not_run"
        with self._connection() as conn:
            if mode in ("hybrid", "fts"):
                t = time.perf_counter()
                fts_hits, fts_match = fts_search(conn, q, candidates, s.search_fts_strategy)
                timings["fts_ms"] = _ms(t)
            if query_vec is not None:
                t = time.perf_counter()
                vec_hits = vector_search(conn, query_vec, model_name, candidates)
                timings["vector_ms"] = _ms(t)
                if not vec_hits and not model_has_embeddings(conn, model_name):
                    warnings.append(f"no embeddings stored for model {model_name}; vector retrieval returned nothing")
            ranked: dict[str, list[int]] = {}
            if mode in ("hybrid", "fts"):
                ranked["fts"] = [h.chunk_id for h in fts_hits]
            if mode in ("hybrid", "vector"):
                ranked["vector"] = [h.chunk_id for h in vec_hits]
            fused_all = rrf_fuse(ranked, rrf_k, {"vector": s.search_vector_weight})
            rerank = s.search_rerank if rerank is None else rerank
            pool = fused_all[:max(top_k, s.search_rerank_candidates)] if rerank else fused_all[:top_k]
            t = time.perf_counter()
            meta = fetch_chunks(conn, [f.chunk_id for f in pool])
            timings["fetch_ms"] = _ms(t)
        fused, rerank_scores, before, rerank_model = pool[:top_k], {}, {}, None
        if rerank and pool:
            t = time.perf_counter()
            try:
                if self._reranker_provider is None:
                    raise RerankerUnavailable("no reranker configured")
                reranker = self._reranker_provider()
                ids = [f.chunk_id for f in pool if f.chunk_id in meta]
                with self._rerank_lock:
                    scores = reranker.score(q, [meta[i]["text"] for i in ids])
                order = rerank_order(ids, scores)
                by_id = {f.chunk_id: f for f in pool}
                before = {f.chunk_id: i + 1 for i, f in enumerate(pool)}
                fused = [by_id[cid] for cid, _ in order[:top_k]]
                rerank_scores = dict(order)
                rerank_model = getattr(reranker, "model_name", None)
            except RerankerUnavailable as e:
                warnings.append(f"reranking unavailable, RRF order kept: {e}")
            except Exception as e:  # noqa: BLE001 - a scoring failure must never break search
                log.error("reranking failed; RRF order kept", extra={"error_type": type(e).__name__, "error": str(e)})
                warnings.append(f"reranking failed, RRF order kept: {type(e).__name__}")
            timings["rerank_ms"] = _ms(t)

        fts_by_id = {h.chunk_id: h for h in fts_hits}
        vec_by_id = {h.chunk_id: h for h in vec_hits}
        results = []
        for f in fused:
            m = meta.get(f.chunk_id)
            if m is None:  # deleted between retrieval and fetch (concurrent reprocess): skip
                continue
            fh, vh = fts_by_id.get(f.chunk_id), vec_by_id.get(f.chunk_id)
            results.append(SearchResult(
                rank=len(results) + 1, chunk_id=f.chunk_id, document_id=m["document_id"],
                document_uid=m["document_uid"], filename=m["filename"], source_path=m["source_path"],
                sha256=m["sha256"], page_number=m["page_number"], chunk_index=m["chunk_index"],
                char_start=m["char_start"], char_end=m["char_end"], text=m["text"],
                rrf_score=f.rrf_score,
                fts_rank=f.ranks.get("fts"), fts_score=fh.score if fh else None,
                vector_rank=f.ranks.get("vector"), vector_distance=vh.distance if vh else None,
                rerank_score=rerank_scores.get(f.chunk_id), rank_before_rerank=before.get(f.chunk_id),
            ))
        timings["total_ms"] = _ms(t_start)
        return SearchResponse(query=q, mode=mode, top_k=top_k, candidates=candidates, rrf_k=rrf_k,
                              model=model_name, fts_match=fts_match, results=results,
                              warnings=warnings, timings_ms=timings,
                              reranked=rerank_model is not None, rerank_model=rerank_model)


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 2)


def iter_results_text(response: SearchResponse) -> Iterator[str]:
    """Plain-text rendering for the CLI."""
    for r in response.results:
        where = f"{r.filename} p.{r.page_number}"
        scores = [f"rrf={r.rrf_score:.4f}"]
        if r.fts_rank:
            scores.append(f"fts#{r.fts_rank}")
        if r.vector_rank:
            scores.append(f"vec#{r.vector_rank} sim={r.vector_similarity:.3f}")
        if r.rerank_score is not None:
            scores.append(f"rerank={r.rerank_score:.2f} (was #{r.rank_before_rerank})")
        yield f"{r.rank:>2}. [{where}] ({', '.join(scores)})  {' '.join(r.text.split())[:160]}"
