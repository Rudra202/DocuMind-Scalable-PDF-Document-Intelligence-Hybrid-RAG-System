"""Unit tests (offline) for the FastAPI layer: validation, response shape, error mapping.

The search service is stubbed; no database or model is used.
"""

import psycopg
import pytest
from fastapi.testclient import TestClient

from docintel.api import create_app
from docintel.config import Settings
from docintel.search import EmbedderUnavailable, SearchResponse, SearchResult, SearchValidationError


class StubService:
    def __init__(self, raise_exc=None):
        self.raise_exc, self.calls, self.reranks = raise_exc, [], []

    def search(self, query, top_k=None, mode="hybrid", candidates=None, rrf_k=None, rerank=None):
        self.calls.append((query, top_k, mode, candidates, rrf_k))
        self.reranks.append(rerank)
        if self.raise_exc:
            raise self.raise_exc
        return SearchResponse(
            query=query, mode=mode, top_k=top_k, candidates=candidates or 40, rrf_k=rrf_k,
            model="BAAI/bge-small-en-v1.5", fts_match="all_terms",
            results=[SearchResult(1, 30, 1, "uid-1", "paper.pdf", "C:/in/paper.pdf", "b" * 64, 8, 30,
                                  851, 1832, "On the WMT 2014 English-to-German ...", 0.0325,
                                  fts_rank=1, fts_score=0.31, vector_rank=1, vector_distance=0.2758)],
            warnings=[], timings_ms={"total_ms": 12.5})


def client(service) -> TestClient:
    app = create_app(Settings(_env_file=None, db_password="x"), service=service)
    return TestClient(app)


def test_post_search_response_structure():
    svc = StubService()
    with client(svc) as c:
        r = c.post("/search", json={"query": "  BLEU   English-to-German ", "top_k": 3})
    assert r.status_code == 200
    body = r.json()
    assert svc.calls == [("BLEU English-to-German", 3, "hybrid", None, 60)]
    assert body["result_count"] == 1 and body["mode"] == "hybrid" and body["fts_match"] == "all_terms"
    hit = body["results"][0]
    for key in ("rank", "chunk_id", "document_id", "document_uid", "filename", "source_path", "sha256",
                "page_number", "chunk_index", "char_start", "char_end", "text", "rrf_score",
                "fts_rank", "fts_score", "vector_rank", "vector_distance", "vector_similarity"):
        assert key in hit, key
    assert hit["page_number"] == 8 and hit["vector_similarity"] == pytest.approx(0.7242)


def test_get_search_equivalent():
    svc = StubService()
    with client(svc) as c:
        r = c.get("/search", params={"q": "attention heads", "top_k": 5, "mode": "fts"})
    assert r.status_code == 200 and svc.calls == [("attention heads", 5, "fts", None, 60)]


@pytest.mark.parametrize("payload", [
    {}, {"query": ""}, {"query": "   "}, {"query": "x" * 1001}, {"query": "x", "top_k": 0},
    {"query": "x", "top_k": 51}, {"query": "x", "mode": "bm25"}, {"query": "x", "rrf_k": 0},
    {"query": "x", "candidates": 500}, {"query": "x", "unexpected": 1}, {"query": 123},
])
def test_post_validation_errors(payload):
    svc = StubService()
    with client(svc) as c:
        r = c.post("/search", json=payload)
    assert r.status_code == 422, payload
    assert svc.calls == []  # never reached the service


@pytest.mark.parametrize("params", [{}, {"q": ""}, {"q": "   "}, {"q": "x", "top_k": 99}, {"q": "x", "mode": "?"}])
def test_get_validation_errors(params):
    with client(StubService()) as c:
        assert c.get("/search", params=params).status_code == 422


def test_service_validation_error_is_422():
    with client(StubService(SearchValidationError("candidates must be between top_k and 200"))) as c:
        r = c.post("/search", json={"query": "x", "top_k": 50, "candidates": 20})
    assert r.status_code == 422 and "candidates" in r.json()["detail"]


def test_embedder_unavailable_is_503():
    with client(StubService(EmbedderUnavailable("model not found"))) as c:
        r = c.post("/search", json={"query": "x", "mode": "vector"})
    assert r.status_code == 503 and "vector retrieval unavailable" in r.json()["detail"]


def test_database_down_is_503_without_leaking_details():
    secret = "postgresql://docintel:hunter2@127.0.0.1:5435/docintel"
    with client(StubService(psycopg.OperationalError(f"connection failed: {secret}"))) as c:
        r = c.post("/search", json={"query": "x"})
    assert r.status_code == 503 and r.json() == {"detail": "database unavailable"}
    assert "hunter2" not in r.text


def test_other_database_error_is_500_with_reference_only():
    with client(StubService(psycopg.errors.UndefinedTable('relation "chunks" does not exist'))) as c:
        r = c.post("/search", json={"query": "x"})
    body = r.json()
    assert r.status_code == 500 and body["detail"] == "search failed" and len(body["ref"]) == 12
    assert "chunks" not in r.text


def test_health_with_stub_and_openapi():
    with client(StubService()) as c:
        h = c.get("/health")
        spec = c.get("/openapi.json").json()
    assert h.status_code == 200 and h.json()["status"] == "ok"
    assert {"/health", "/search"} <= set(spec["paths"])
    assert set(spec["paths"]["/search"]) == {"get", "post"}


def test_rerank_flag_is_passed_through_and_exposed():
    svc = StubService()
    with TestClient(create_app(service=svc)) as client:
        r = client.post("/search", json={"query": "q", "rerank": True})
        assert r.status_code == 200 and svc.reranks[-1] is True
        assert "reranked" in r.json() and "rerank_model" in r.json()
        client.get("/search", params={"q": "q", "rerank": "false"})
        assert svc.reranks[-1] is False
        client.get("/search", params={"q": "q"})
        assert svc.reranks[-1] is None  # server default (DOCINTEL_SEARCH_RERANK)
        assert client.post("/search", json={"query": "q", "rerank": "maybe"}).status_code == 422
