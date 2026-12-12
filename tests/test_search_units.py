"""Unit tests (offline) for B3 search: RRF, query handling, service orchestration."""

import contextlib

import numpy as np
import pytest

from docintel import search as S
from docintel.config import Settings
from docintel.embeddings import FakeEmbedder


def make_settings(**kw) -> Settings:
    return Settings(_env_file=None, db_password="x", embedder="fake", **kw)


# ---------------------------------------------------------------- RRF

def test_rrf_scores_and_order():
    fused = S.rrf_fuse({"fts": [10, 20, 30], "vector": [20, 40]}, k=60)
    by = {f.chunk_id: f for f in fused}
    assert by[20].rrf_score == pytest.approx(1 / 62 + 1 / 61)  # in both lists
    assert by[10].rrf_score == pytest.approx(1 / 61)
    assert by[40].rrf_score == pytest.approx(1 / 62)
    assert [f.chunk_id for f in fused] == [20, 10, 40, 30]
    assert by[20].ranks == {"fts": 2, "vector": 1}


def test_weighted_rrf_scales_each_list():
    fused = S.rrf_fuse({"fts": [1, 2], "vector": [2, 1]}, k=60, weights={"vector": 2.0})
    score = {f.chunk_id: f.rrf_score for f in fused}
    assert score[1] == pytest.approx(1 / 61 + 2 / 62)
    assert score[2] == pytest.approx(1 / 62 + 2 / 61)
    assert [f.chunk_id for f in fused] == [2, 1]
    # default weights reproduce plain RRF
    assert [f.rrf_score for f in S.rrf_fuse({"fts": [1, 2]}, 60, {})] == [1 / 61, 1 / 62]


@pytest.mark.parametrize("w", [0.0, -1.0])
def test_weighted_rrf_rejects_non_positive_weights(w):
    with pytest.raises(ValueError):
        S.rrf_fuse({"fts": [1]}, 60, {"fts": w})


def test_fts_search_rejects_unknown_strategy():
    with pytest.raises(ValueError, match="strategy"):
        S.fts_search(None, "q", 10, "bm25")


def test_coverage_sql_uses_only_generated_parameter_names():
    sql = S._coverage_sql(3)
    assert "%(l0)s" in sql and "%(l2)s" in sql and "%(l3)s" not in sql
    assert sql.count("quote_literal(") == 3


def test_rrf_deduplicates_within_and_across_lists():
    fused = S.rrf_fuse({"fts": [1, 1, 2, 1], "vector": [2, 2]}, k=60)
    assert sorted(f.chunk_id for f in fused) == [1, 2]
    by = {f.chunk_id: f for f in fused}
    assert by[1].ranks == {"fts": 1}  # repeated ids count once, at their best position
    assert by[2].ranks == {"fts": 2, "vector": 1}


def test_rrf_ties_are_deterministic_and_prefer_full_text():
    # 5 is rank 1 in vector, 7 is rank 1 in fts: equal scores -> the full-text match wins,
    # whatever the dict order or chunk ids (changed after the B5 pilot measurement).
    a = S.rrf_fuse({"fts": [7], "vector": [5]}, k=60)
    b = S.rrf_fuse({"vector": [5], "fts": [7]}, k=60)
    assert [f.chunk_id for f in a] == [f.chunk_id for f in b] == [7, 5]


def test_rrf_exact_identifier_regression_b5_pilot():
    # Pilot failure pattern: full-text finds only the chunk containing the unique reference code
    # (id 900); vector search ranks other near-identical template sentences first and misses it.
    fused = S.rrf_fuse({"fts": [900], "vector": [12, 13, 14, 15]}, k=60)
    assert fused[0].chunk_id == 900 and fused[0].rrf_score == fused[1].rrf_score
    # exact tie (1/61 + 1/62 each, best rank 1 each) -> lower chunk id first, in any list order
    c = S.rrf_fuse({"fts": [8, 4], "vector": [4, 8]}, k=60)
    assert c[0].rrf_score == c[1].rrf_score and [f.chunk_id for f in c] == [4, 8]
    # higher score always beats a better single rank: 3 = 1/61+1/63 (0.03227) > 4 = 2/62 (0.03226)
    d = S.rrf_fuse({"fts": [3, 4], "vector": [9, 4, 3]}, k=60)
    by = {f.chunk_id: f.rrf_score for f in d}
    assert by[3] > by[4] and [f.chunk_id for f in d][:2] == [3, 4]


def test_rrf_empty_and_single_list():
    assert S.rrf_fuse({"fts": [], "vector": []}) == []
    single = S.rrf_fuse({"vector": [3, 1, 2]})
    assert [f.chunk_id for f in single] == [3, 1, 2]


def test_rrf_k_changes_weighting_and_is_validated():
    low = S.rrf_fuse({"a": [1, 2], "b": [2]}, k=1)
    assert low[0].chunk_id == 2  # 1/3 + 1/2 > 1/2
    with pytest.raises(ValueError):
        S.rrf_fuse({"a": [1]}, k=0)


# ---------------------------------------------------------------- query handling

@pytest.mark.parametrize("q", [None, "", "   ", "\n\t "])
def test_empty_queries_rejected(q):
    with pytest.raises(S.SearchValidationError):
        S.normalize_query(q, 100)


def test_query_normalized_and_limited():
    assert S.normalize_query("  attention \n heads  ", 100) == "attention heads"
    with pytest.raises(S.SearchValidationError, match="longer"):
        S.normalize_query("x" * 101, 100)
    with pytest.raises(S.SearchValidationError, match="NUL"):
        S.normalize_query("a\x00b", 100)


def test_any_term_query_strips_tsquery_syntax():
    assert S.any_term_tsquery_text("BLEU English-to-German") == "bleu | english | to | german"
    # operators, quotes and punctuation can never reach to_tsquery
    assert S.any_term_tsquery_text("a & !b | 'c' <-> (d):*") == "a | b | c | d"
    assert S.any_term_tsquery_text("!!! ::: ") is None
    assert S.any_term_tsquery_text("x_y") == "x | y"


def test_default_candidates():
    assert S.default_candidates(10, 200) == 40
    assert S.default_candidates(1, 200) == 20
    assert S.default_candidates(50, 200) == 200
    assert S.default_candidates(50, 100) == 100


@pytest.mark.parametrize("kw", [
    {"search_default_top_k": 0}, {"search_max_top_k": 300}, {"search_rrf_k": 0},
    {"api_host": "0.0.0.0"}, {"api_port": 5433}, {"api_port": 5435}, {"api_pool_min": 5, "api_pool_max": 2},
])
def test_search_and_api_settings_validated(kw):
    with pytest.raises(ValueError):
        make_settings(**kw)


def test_api_host_allowed_off_loopback_only_when_local_only_disabled():
    assert make_settings(api_host="0.0.0.0", local_only=False).api_host == "0.0.0.0"


# ---------------------------------------------------------------- service orchestration (SQL stubbed)

def _meta(cid, page):
    return {"chunk_id": cid, "document_id": 1, "document_uid": "u-1", "filename": "a.pdf",
            "source_path": "C:/x/a.pdf", "sha256": "a" * 64, "page_number": page,
            "chunk_index": cid, "char_start": 0, "char_end": 5, "text": f"chunk {cid}"}


@pytest.fixture
def stubbed(monkeypatch):
    calls = {}

    def fts(conn, q, limit, strategy="all_then_any"):
        calls["fts"] = (q, limit)
        return [S.FtsHit(1, 0.9), S.FtsHit(2, 0.5)], "all_terms"

    def vec(conn, v, model, limit):
        calls["vector"] = (len(v), model, limit)
        return [S.VectorHit(2, 0.1), S.VectorHit(3, 0.2)]

    def fetch(conn, ids):
        calls["fetch"] = list(ids)
        return {i: _meta(i, i) for i in ids if i != 3}  # chunk 3 vanished (concurrent reprocess)

    monkeypatch.setattr(S, "fts_search", fts)
    monkeypatch.setattr(S, "vector_search", vec)
    monkeypatch.setattr(S, "fetch_chunks", fetch)
    monkeypatch.setattr(S, "model_has_embeddings", lambda conn, m: True)
    return calls


def _service(settings, embedder=None, error=None):
    def provider():
        if error:
            raise S.EmbedderUnavailable(error)
        return embedder or FakeEmbedder(384)

    return S.SearchService(settings, lambda: contextlib.nullcontext(object()), provider)


def test_hybrid_fuses_both_lists_and_maps_metadata(stubbed):
    resp = _service(make_settings()).search("  late   delivery ", top_k=3)
    assert resp.query == "late delivery" and resp.mode == "hybrid" and resp.fts_match == "all_terms"
    assert stubbed["fts"] == ("late delivery", 20) and stubbed["vector"] == (384, "fake-hash-384", 20)
    assert [r.chunk_id for r in resp.results] == [2, 1]  # 3 skipped: metadata gone
    top = resp.results[0]
    assert (top.rank, top.fts_rank, top.vector_rank) == (1, 2, 1)
    assert top.vector_similarity == pytest.approx(0.9) and top.fts_score == 0.5
    assert set(resp.timings_ms) >= {"embed_ms", "fts_ms", "vector_ms", "fetch_ms", "total_ms"}


def test_fts_mode_never_embeds(stubbed):
    resp = _service(make_settings(), error="must not be called").search("x", mode="fts")
    assert "vector" not in stubbed and resp.model is None and not resp.warnings
    assert [r.chunk_id for r in resp.results] == [1, 2]


def test_hybrid_degrades_to_fts_when_embedder_missing(stubbed):
    resp = _service(make_settings(), error="model not in models/").search("x")
    assert "vector" not in stubbed
    assert resp.warnings and "full-text only" in resp.warnings[0]
    assert [r.vector_rank for r in resp.results] == [None, None]


def test_vector_mode_requires_embedder(stubbed):
    with pytest.raises(S.EmbedderUnavailable):
        _service(make_settings(), error="missing").search("x", mode="vector")


def test_wrong_dimension_embedder_rejected(stubbed):
    with pytest.raises(S.EmbedderUnavailable, match="dimensions"):
        _service(make_settings(), embedder=FakeEmbedder(128)).search("x", mode="vector")


@pytest.mark.parametrize("kw", [{"top_k": 0}, {"top_k": 51}, {"candidates": 5, "top_k": 10},
                                {"candidates": 500}, {"rrf_k": 0}, {"mode": "bm25"}])
def test_service_validates_parameters(stubbed, kw):
    with pytest.raises(S.SearchValidationError):
        _service(make_settings()).search("x", **kw)


def test_missing_embeddings_warning(stubbed, monkeypatch):
    monkeypatch.setattr(S, "vector_search", lambda *a: [])
    monkeypatch.setattr(S, "model_has_embeddings", lambda conn, m: False)
    resp = _service(make_settings()).search("x")
    assert any("no embeddings stored" in w for w in resp.warnings)
    assert [r.chunk_id for r in resp.results] == [1, 2]  # full-text still answers


def test_text_rendering():
    resp = S.SearchResponse("q", "hybrid", 1, 20, 60, "m", "all_terms", [
        S.SearchResult(1, 7, 1, "u", "a.pdf", None, "a" * 64, 3, 0, 0, 4, "some  text", 0.03,
                       fts_rank=1, fts_score=0.2, vector_rank=2, vector_distance=0.25)])
    line = next(S.iter_results_text(resp))
    assert "a.pdf p.3" in line and "fts#1" in line and "vec#2 sim=0.750" in line


def test_fake_query_vector_is_unit_length():
    assert np.isclose(np.linalg.norm(FakeEmbedder(384).embed_query("x")), 1.0)


# ---------------------------------------------------------------- B9 reranking

from docintel.rerank import LazyReranker, RerankerUnavailable, rerank_order  # noqa: E402


def test_rerank_order_sorts_by_score_and_keeps_ties_stable():
    assert rerank_order([5, 6, 7], [0.1, 0.9, 0.1]) == [(6, 0.9), (5, 0.1), (7, 0.1)]
    assert rerank_order([], []) == []
    with pytest.raises(ValueError):
        rerank_order([1, 2], [0.5])


class _StubReranker:
    model_name = "stub-ce"

    def __init__(self, prefer):
        self.prefer, self.calls = prefer, []

    def score(self, query, texts):
        self.calls.append(list(texts))
        return [1.0 if self.prefer in t else 0.0 for t in texts]


def test_reranking_reorders_only_when_requested(stubbed):
    svc = _service(make_settings())
    rr = _StubReranker(prefer="chunk 1")
    svc._reranker_provider = lambda: rr
    plain = svc.search("q", top_k=2)
    assert not plain.reranked and rr.calls == [] and plain.results[0].rerank_score is None
    resp = svc.search("q", top_k=2, rerank=True)
    assert resp.reranked and resp.rerank_model == "stub-ce" and "rerank_ms" in resp.timings_ms
    assert resp.results[0].text == "chunk 1" and resp.results[0].rank_before_rerank == 2
    assert resp.results[1].text == "chunk 2" and resp.results[1].rank_before_rerank == 1
    assert resp.results[0].rerank_score == 1.0 and [r.rank for r in resp.results] == [1, 2]


def test_reranking_falls_back_to_rrf_order_with_a_warning(stubbed):
    svc = _service(make_settings())
    resp = svc.search("q", top_k=2, rerank=True)
    assert not resp.reranked and any("reranking unavailable" in w for w in resp.warnings)
    assert [r.rank_before_rerank for r in resp.results] == [None, None]
    assert [r.chunk_id for r in resp.results] == [2, 1]  # unchanged RRF order


def test_lazy_reranker_remembers_load_failure(monkeypatch):
    from docintel import rerank as R
    calls = []

    def boom(settings, threads=None):
        calls.append(1)
        raise OSError("model files missing")

    monkeypatch.setattr(R, "create_reranker", boom)
    lazy = LazyReranker(make_settings())
    for _ in range(2):
        with pytest.raises(RerankerUnavailable, match="model files missing"):
            lazy()
    assert calls == [1] and lazy.status()["error"].startswith("OSError")


def test_reranker_runtime_error_keeps_rrf_order(stubbed):
    class Broken:
        model_name = "broken"

        def score(self, query, texts):
            raise RuntimeError("onnx runtime failure")

    svc = _service(make_settings())
    svc._reranker_provider = lambda: Broken()
    resp = svc.search("q", top_k=2, rerank=True)
    assert not resp.reranked and any("reranking failed" in w for w in resp.warnings)
    assert [r.chunk_id for r in resp.results] == [2, 1]
