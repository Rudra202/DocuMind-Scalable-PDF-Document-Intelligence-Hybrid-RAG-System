"""Integration (B3): full-text, vector and hybrid search against the real schema.

Documents are created through the normal B2 pipeline (register -> worker) in docintel_test.
The FakeEmbedder is deterministic: a query whose text equals a chunk's text gets exactly that
chunk's vector, which makes vector-ranking assertions exact. One test uses the real model.
"""

import contextlib
import shutil

import pytest
from fastapi.testclient import TestClient

from docintel import search as S
from docintel.api import create_app
from docintel.db import connect, connection
from docintel.embeddings import FakeEmbedder
from docintel.registration import register_paths
from docintel.worker import Worker

pytestmark = pytest.mark.integration


def ingest(conn, settings, paths, embedder=None):
    register_paths(conn, list(paths), settings, None)
    ws = Worker(settings, worker_id="t", embedder=embedder or FakeEmbedder(384)).run(exit_when_empty=True)
    assert ws.failed == 0
    return ws


def service(settings, embedder=None, error=None):
    def provider():
        if error:
            raise S.EmbedderUnavailable(error)
        return embedder or FakeEmbedder(384)

    return S.SearchService(settings, lambda: connection(settings), provider)


@pytest.fixture
def corpus(conn, db_settings, multipage_pdf, tmp_path, pdf_maker):
    other = pdf_maker(tmp_path / "manual.pdf", [
        ["Installation manual for the pump.", "Attach the hose before switching on."],
        ["Maintenance: replace the filter every six months."],
    ])
    ingest(conn, db_settings, [multipage_pdf, other])
    return {"contract": multipage_pdf, "manual": other}


def chunk_text(conn, filename, page):
    return conn.execute(
        """SELECT c.text FROM chunks c JOIN documents d ON d.id = c.document_id
           WHERE d.original_filename = %s AND c.page_number = %s ORDER BY c.chunk_index LIMIT 1""",
        (filename, page),
    ).fetchone()["text"]


# ---------------------------------------------------------------- full-text

def test_fts_finds_the_right_page(conn, db_settings, corpus):
    resp = service(db_settings).search("late delivery penalty", mode="fts", top_k=5)
    assert resp.fts_match == "all_terms"
    top = resp.results[0]
    assert (top.filename, top.page_number, top.fts_rank) == ("contract.pdf", 2, 1)
    assert top.vector_rank is None and top.fts_score > 0
    assert all(r.filename == "contract.pdf" for r in resp.results)  # only docs containing all terms


@pytest.mark.parametrize("strategy,kind", [("all_then_any", "any_term"), ("all_else_coverage", "coverage"),
                                           ("all_then_coverage", "coverage")])
def test_fts_any_term_fallback(conn, db_settings, corpus, strategy, kind):
    s = db_settings.model_copy(update={"search_fts_strategy": strategy})
    resp = service(s).search("penalty unicorns", mode="fts")
    assert resp.fts_match == kind
    assert resp.results[0].page_number == 2


def test_coverage_prefers_chunks_with_more_query_terms(conn, db_settings, tmp_path, pdf_maker):
    many = pdf_maker(tmp_path / "repeat.pdf", [["Turbine turbine turbine turbine turbine turbine maintenance."]])
    both = pdf_maker(tmp_path / "both.pdf", [["The turbine blade inspection interval is described here."]])
    ingest(conn, db_settings, [many, both])
    s = db_settings.model_copy(update={"search_fts_strategy": "all_else_coverage"})
    resp = service(s).search("turbine blade warranty", mode="fts")  # no chunk has all three words
    assert resp.fts_match == "coverage"
    assert resp.results[0].filename == "both.pdf"  # 2 of 3 query words beats 1 word repeated


def test_all_else_coverage_equals_old_behaviour_when_all_terms_match(conn, db_settings, corpus):
    old = service(db_settings.model_copy(update={"search_fts_strategy": "all_then_any"}))
    new = service(db_settings.model_copy(update={"search_fts_strategy": "all_else_coverage"}))
    for q in ("late delivery penalty", "filter months"):
        a, b = old.search(q, mode="fts"), new.search(q, mode="fts")
        assert a.fts_match == b.fts_match == "all_terms"
        assert [r.chunk_id for r in a.results] == [r.chunk_id for r in b.results]


@pytest.mark.parametrize("q", ["zzqqxx", "the and of", "late & !delivery | (penalty", "\"unterminated", "a:* <-> b"])
@pytest.mark.parametrize("strategy", ["all_then_any", "all_else_coverage", "all_then_coverage"])
def test_fts_odd_queries_never_error(conn, db_settings, corpus, q, strategy):
    resp = service(db_settings.model_copy(update={"search_fts_strategy": strategy})).search(q, mode="fts")
    assert isinstance(resp.results, list)


def test_fts_query_uses_gin_index(conn, corpus):
    conn.execute("SET enable_seqscan = off")
    plan = "\n".join(r["QUERY PLAN"] for r in conn.execute(
        "EXPLAIN SELECT id FROM chunks WHERE tsv @@ websearch_to_tsquery('english', 'late delivery')").fetchall())
    conn.execute("RESET enable_seqscan")
    assert "chunks_tsv_idx" in plan


# ---------------------------------------------------------------- vector

def test_vector_exact_match_ranks_first(conn, db_settings, corpus):
    target = chunk_text(conn, "manual.pdf", 2)
    assert "\n" not in target  # exact-text premise of the fake embedder (see hybrid test)
    resp = service(db_settings).search(target, mode="vector", top_k=3)
    top = resp.results[0]
    assert (top.filename, top.page_number, top.vector_rank) == ("manual.pdf", 2, 1)
    assert top.vector_distance == pytest.approx(0.0, abs=1e-5) and top.fts_rank is None
    assert [r.vector_rank for r in resp.results] == [1, 2, 3]
    assert resp.model == "fake-hash-384"


def test_vector_query_uses_hnsw_index(conn, corpus):
    from docintel.db import vector_literal

    conn.execute("SET enable_seqscan = off")
    plan = "\n".join(r["QUERY PLAN"] for r in conn.execute(
        "EXPLAIN SELECT chunk_id FROM embeddings ORDER BY embedding <=> %s::vector LIMIT 5",
        (vector_literal(FakeEmbedder(384).embed_query("x")),)).fetchall())
    conn.execute("RESET enable_seqscan")
    assert "embeddings_hnsw_cosine_idx" in plan


# ---------------------------------------------------------------- hybrid / RRF

def test_hybrid_is_rrf_of_the_two_retrievers_without_duplicates(conn, db_settings, corpus):
    # Single-line chunk: the service collapses whitespace in queries, and the fake embedder
    # hashes exact text, so only a chunk without newlines gets an exact (rank 1) vector match.
    target = chunk_text(conn, "manual.pdf", 2)
    assert "\n" not in target
    svc = service(db_settings)
    resp = svc.search(target, top_k=10, candidates=20)
    ids = [r.chunk_id for r in resp.results]
    assert len(ids) == len(set(ids))  # a chunk found by both retrievers appears once
    # Recompute independently from the two raw retrievers and compare the fused order.
    with connection(db_settings) as c:
        fts, _ = S.fts_search(c, resp.query, 20)
        vec = S.vector_search(c, FakeEmbedder(384).embed_query(resp.query), "fake-hash-384", 20)
    expected = S.rrf_fuse({"fts": [h.chunk_id for h in fts], "vector": [h.chunk_id for h in vec]}, 60)
    assert ids == [f.chunk_id for f in expected][:10]
    top = resp.results[0]
    assert (top.filename, top.page_number) == ("manual.pdf", 2)
    assert top.vector_rank == 1 and top.fts_rank == 1  # found by both retrievers, listed once
    assert top.rrf_score == pytest.approx(1 / (60 + top.fts_rank) + 1 / (60 + top.vector_rank))
    assert [r.rank for r in resp.results] == list(range(1, len(ids) + 1))


def test_result_metadata_points_back_to_page_text(conn, db_settings, corpus):
    resp = service(db_settings).search("governing law England", top_k=3)
    top = resp.results[0]
    page = conn.execute("SELECT text FROM pages WHERE document_id = %s AND page_number = %s",
                        (top.document_id, top.page_number)).fetchone()["text"]
    assert page[top.char_start:top.char_end] == top.text
    doc = conn.execute("SELECT sha256, document_uid::text AS u FROM documents WHERE id = %s",
                       (top.document_id,)).fetchone()
    assert (top.sha256, top.document_uid) == (doc["sha256"], doc["u"])
    assert top.source_path and top.source_path.endswith("contract.pdf") and top.page_number == 3


def test_top_k_and_candidates_respected(conn, db_settings, corpus):
    resp = service(db_settings).search("the", top_k=2, candidates=2, mode="vector")
    assert len(resp.results) == 2 and resp.candidates == 2


# ---------------------------------------------------------------- eligibility and degraded modes

def test_stale_and_unfinished_documents_are_excluded(conn, db_settings, corpus):
    q = chunk_text(conn, "manual.pdf", 1)
    svc = service(db_settings)
    assert any(r.filename == "manual.pdf" for r in svc.search(q).results)
    conn.execute("""UPDATE document_sources SET superseded_at = now() WHERE document_id =
                    (SELECT id FROM documents WHERE original_filename = 'manual.pdf')""")
    assert not any(r.filename == "manual.pdf" for r in svc.search(q).results)  # stale: superseded path
    conn.execute("UPDATE document_sources SET superseded_at = NULL")
    conn.execute("UPDATE documents SET status = 'processing' WHERE original_filename = 'manual.pdf'")
    assert not any(r.filename == "manual.pdf" for r in svc.search(q).results)  # being reprocessed


def test_missing_embeddings_fall_back_to_full_text(conn, db_settings, corpus):
    conn.execute("DELETE FROM embeddings")
    resp = service(db_settings).search("late delivery penalty")
    assert any("no embeddings stored" in w for w in resp.warnings)
    assert resp.results and resp.results[0].page_number == 2 and resp.results[0].vector_rank is None


def test_embedder_unavailable_degrades_hybrid(conn, db_settings, corpus):
    resp = service(db_settings, error="model missing").search("late delivery penalty")
    assert resp.results[0].page_number == 2 and "full-text only" in resp.warnings[0]


def test_search_on_empty_database(conn, db_settings):
    resp = service(db_settings).search("anything at all")
    assert resp.results == [] and resp.fts_match == "none"


def test_search_does_not_write(conn, db_settings, corpus):
    before = conn.execute("SELECT (SELECT count(*) FROM chunks) c, (SELECT count(*) FROM embeddings) e, "
                          "(SELECT max(updated_at) FROM documents) u").fetchone()
    for mode in ("hybrid", "fts", "vector"):
        service(db_settings).search("late delivery", mode=mode)
    after = conn.execute("SELECT (SELECT count(*) FROM chunks) c, (SELECT count(*) FROM embeddings) e, "
                         "(SELECT max(updated_at) FROM documents) u").fetchone()
    assert before == after


# ---------------------------------------------------------------- HTTP API against the test DB

def test_api_end_to_end(conn, db_settings, corpus):
    app = create_app(db_settings, embedder=FakeEmbedder(384))
    with TestClient(app) as c:
        h = c.get("/health")
        r = c.post("/search", json={"query": "late delivery penalty", "top_k": 3})
        g = c.get("/search", params={"q": "replace the filter", "mode": "fts", "top_k": 1})
    assert h.status_code == 200 and h.json()["status"] == "ok"
    assert h.json()["database"]["ok"] and h.json()["database"]["pgvector"] == "0.8.7"
    assert h.json()["database"]["documents"] == 2
    body = r.json()
    assert r.status_code == 200 and body["results"][0]["page_number"] == 2
    assert body["results"][0]["filename"] == "contract.pdf" and body["model"] == "fake-hash-384"
    assert g.status_code == 200 and g.json()["results"][0]["filename"] == "manual.pdf"


def test_api_reports_database_unavailable(db_settings):
    # Nothing listens on 5436 (loopback, not a forbidden port): the pool cannot connect.
    down = db_settings.model_copy(update={"db_port": 5436, "db_connect_timeout_s": 2})
    with TestClient(create_app(down, embedder=FakeEmbedder(384))) as c:
        h = c.get("/health")
        r = c.post("/search", json={"query": "x", "mode": "fts"})
    assert h.status_code == 503 and h.json()["status"] == "unavailable"
    assert r.status_code == 503 and r.json() == {"detail": "database unavailable"}


def test_api_starts_degraded_when_model_missing(conn, db_settings, corpus, tmp_path):
    # Real embedder configured, but an empty model folder and local_only: the model cannot load.
    broken = db_settings.model_copy(update={"embedder": "fastembed", "local_only": True,
                                            "model_cache_dir": tmp_path / "no-models"})
    with TestClient(create_app(broken)) as c:
        h = c.get("/health").json()
        hybrid = c.post("/search", json={"query": "late delivery penalty"})
        vector = c.post("/search", json={"query": "late delivery penalty", "mode": "vector"})
    assert h["status"] == "degraded" and h["embedder"]["loaded"] is False and h["embedder"]["error"]
    assert hybrid.status_code == 200 and hybrid.json()["results"][0]["page_number"] == 2
    assert "full-text only" in hybrid.json()["warnings"][0]
    assert vector.status_code == 503


def test_api_loads_embedder_at_startup(conn, db_settings, corpus):
    with TestClient(create_app(db_settings, embedder=None)) as c:  # fake embedder via settings
        assert c.get("/health").json()["embedder"]["loaded"] is True


@pytest.mark.model
def test_real_model_hybrid_search(conn, db_settings, multipage_pdf, real_embedder):
    ingest(conn, db_settings, [multipage_pdf], embedder=real_embedder)
    resp = service(db_settings, embedder=real_embedder).search("What is the fine for delivering goods late?")
    top = resp.results[0]
    assert top.page_number == 2 and top.vector_rank == 1
    assert resp.model == "BAAI/bge-small-en-v1.5"
