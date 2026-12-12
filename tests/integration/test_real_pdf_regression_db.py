"""Real-PDF regression (B6): the public arXiv paper 1706.03762v7 through the full pipeline.

Ingested into docintel_test (never the application database) with the real local model; the
expected values are the ones recorded for the application database in B2/B3
(PROJECT_PROGRESS.md "Real-PDF test"): 15 pages, 52 chunks, 52 real 384-d embeddings, and the
B3 queries landing on the recorded pages. The PDF is git-ignored; without it the test is
SKIPPED as BLOCKED. The original is copied to a temporary folder first and only read.
"""

import shutil
from pathlib import Path

import pytest

from docintel import search as S
from docintel.db import connection
from docintel.hashing import sha256_file
from docintel.registration import register_paths
from docintel.worker import Worker

pytestmark = [pytest.mark.integration, pytest.mark.model]

PDF = Path(__file__).resolve().parents[2] / "data" / "inbox" / "arxiv" / "1706.03762v7.pdf"
SHA256 = "bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697"


@pytest.fixture
def real_pdf(tmp_path) -> Path:
    if not PDF.exists():
        pytest.skip(f"BLOCKED: real PDF not present at {PDF} (git-ignored public arXiv paper)")
    copy = tmp_path / PDF.name
    shutil.copyfile(PDF, copy)
    return copy


def test_arxiv_attention_paper_end_to_end(conn, db_settings, real_pdf, real_embedder):
    assert sha256_file(real_pdf) == SHA256
    settings = db_settings.model_copy(update={"embedder": "fastembed"})
    register_paths(conn, [real_pdf], settings, None)
    stats = Worker(settings, worker_id="t", embedder=real_embedder).run(exit_when_empty=True)
    assert stats.failed == 0

    doc = conn.execute("SELECT sha256, status, page_count, chunk_count, ocr_status FROM documents").fetchone()
    assert doc == {"sha256": SHA256, "status": "completed", "page_count": 15, "chunk_count": 52,
                   "ocr_status": "not_needed"}
    row = conn.execute("""SELECT (SELECT count(*) FROM pages) AS pages, (SELECT count(*) FROM chunks) AS chunks,
                                 count(*) AS emb, count(*) FILTER (WHERE is_real) AS real,
                                 min(vector_dims(embedding)) AS lo, max(vector_dims(embedding)) AS hi
                          FROM embeddings""").fetchone()
    assert row == {"pages": 15, "chunks": 52, "emb": 52, "real": 52, "lo": 384, "hi": 384}

    svc = S.SearchService(settings, lambda: connection(settings), lambda: real_embedder)
    for query, page in [("attention heads", 5), ("label smoothing", 8), ("BLEU English-to-German", 8)]:
        resp = svc.search(query, top_k=5)
        assert resp.mode == "hybrid" and resp.results, query
        assert resp.results[0].page_number == page, (query, [r.page_number for r in resp.results])


def test_arxiv_paper_with_local_reranker(conn, db_settings, real_pdf, real_embedder):
    """B9: hybrid + local cross-encoder keeps document ids, pages and offsets, and still finds the pages."""
    from docintel.rerank import FastEmbedReranker

    model_dir = Path(__file__).resolve().parents[2] / "models"
    if not any(model_dir.glob("models--Xenova--ms-marco-MiniLM-L-6-v2")):
        pytest.skip("BLOCKED: reranker model not in models/ (download once with DOCINTEL_LOCAL_ONLY=false)")
    settings = db_settings.model_copy(update={"embedder": "fastembed"})
    register_paths(conn, [real_pdf], settings, None)
    assert Worker(settings, worker_id="t", embedder=real_embedder).run(exit_when_empty=True).failed == 0
    reranker = FastEmbedReranker("Xenova/ms-marco-MiniLM-L-6-v2", model_dir, local_files_only=True, threads=2)
    svc = S.SearchService(settings, lambda: connection(settings), lambda: real_embedder, lambda: reranker)
    for query, page in [("attention heads", 5), ("label smoothing", 8), ("BLEU English-to-German", 8)]:
        plain = svc.search(query, top_k=5)
        resp = svc.search(query, top_k=5, rerank=True)
        assert resp.reranked and resp.rerank_model == "Xenova/ms-marco-MiniLM-L-6-v2"
        assert resp.results[0].page_number == page, (query, [r.page_number for r in resp.results])
        scores = [r.rerank_score for r in resp.results]
        assert scores == sorted(scores, reverse=True) and all(r.rank_before_rerank for r in resp.results)
        by_chunk = {r.chunk_id: r for r in plain.results}
        for r in resp.results:  # same chunk -> same document, page and offsets as without reranking
            if r.chunk_id in by_chunk:
                p = by_chunk[r.chunk_id]
                assert (r.document_id, r.page_number, r.char_start, r.char_end) == \
                       (p.document_id, p.page_number, p.char_start, p.char_end)
