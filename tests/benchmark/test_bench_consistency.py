"""Benchmark consistency (B6): the finished 10k benchmark database vs the generator manifest.

    python -m pytest -m benchmark -rs

Read-only (the session is set to default_transaction_read_only). Excluded from the default run
(pyproject addopts "-m 'not benchmark'"). SKIPPED as BLOCKED if the benchmark database or the
generated corpus is not available. Override the names with DOCINTEL_BENCH_DB /
DOCINTEL_BENCH_PDF_DIR.
"""

import hashlib
import json
import os
import random
from pathlib import Path

import pytest

from docintel.config import Settings
from docintel.db import connect

pytestmark = pytest.mark.benchmark

ROOT = Path(__file__).resolve().parents[2]
PDF_DIR = Path(os.environ.get("DOCINTEL_BENCH_PDF_DIR", ROOT / "data" / "bench" / "pdfs"))
DB_NAME = os.environ.get("DOCINTEL_BENCH_DB", "docintel_bench")


@pytest.fixture(scope="module")
def manifest() -> list[dict]:
    path = PDF_DIR / "manifest.jsonl"
    if not path.exists():
        pytest.skip(f"BLOCKED: benchmark corpus not found at {PDF_DIR}")
    return [json.loads(line) for line in open(path, encoding="utf-8")]


@pytest.fixture(scope="module")
def bench():
    base = Settings()
    if base.database_url is not None or base.db_port != 5435:
        pytest.skip("BLOCKED: benchmark checks only run against DOCINTEL_DB_* on port 5435")
    assert DB_NAME.endswith("_bench") and DB_NAME != base.db_name
    try:
        conn = connect(base.model_copy(update={"db_name": DB_NAME}))
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"BLOCKED: benchmark database {DB_NAME} not reachable: {type(e).__name__}")
    with conn:
        conn.execute("SET default_transaction_read_only = on")
        assert conn.execute("SELECT current_database() AS d").fetchone()["d"] == DB_NAME
        yield conn


def test_every_manifest_pdf_is_one_completed_document(bench, manifest):
    docs = {r["sha256"]: r for r in bench.execute(
        "SELECT sha256, status, page_count FROM documents").fetchall()}
    assert len(docs) == len(manifest) == len({m["sha256"] for m in manifest})
    assert set(docs) == {m["sha256"] for m in manifest}
    assert all(d["status"] == "completed" for d in docs.values())
    assert [m["file"] for m in manifest if docs[m["sha256"]]["page_count"] != m["pages"]] == []


def test_every_job_is_terminal_and_one_per_document(bench, manifest):
    rows = bench.execute("SELECT status, count(*) AS n, count(DISTINCT document_id) AS docs "
                         "FROM ingestion_jobs GROUP BY status").fetchall()
    assert {r["status"]: r["n"] for r in rows} == {"succeeded": len(manifest)}
    assert rows[0]["docs"] == len(manifest)


def test_pages_chunks_and_real_embeddings_are_consistent(bench, manifest):
    r = bench.execute("""
        SELECT (SELECT count(*) FROM pages) AS pages,
               (SELECT sum(page_count) FROM documents) AS doc_pages,
               (SELECT count(*) FROM chunks) AS chunks,
               (SELECT sum(chunk_count) FROM documents) AS doc_chunks,
               (SELECT count(*) FROM embeddings) AS emb,
               (SELECT count(*) FROM embeddings WHERE NOT is_real) AS fake,
               (SELECT count(DISTINCT model_name) FROM embeddings) AS models,
               (SELECT min(vector_dims(embedding)) FROM embeddings) AS lo,
               (SELECT max(vector_dims(embedding)) FROM embeddings) AS hi,
               (SELECT count(*) FROM chunks c WHERE NOT EXISTS
                    (SELECT 1 FROM embeddings e WHERE e.chunk_id = c.id)) AS no_emb""").fetchone()
    assert r["pages"] == r["doc_pages"] == sum(m["pages"] for m in manifest)
    assert r["chunks"] == r["doc_chunks"] == r["emb"] and r["no_emb"] == 0
    assert (r["fake"], r["models"], r["lo"], r["hi"]) == (0, 1, 384, 384)


def test_scanned_documents_were_ocrd_and_text_documents_were_not(bench, manifest):
    ocr = {r["sha256"]: r["ocr_status"] for r in bench.execute("SELECT sha256, ocr_status FROM documents")}
    scanned = {m["sha256"] for m in manifest if m["scanned"]}
    assert scanned and all(ocr[s] == "completed" for s in scanned)
    assert all(v == "not_needed" for k, v in ocr.items() if k not in scanned)


def test_search_indexes_exist(bench):
    names = {r["indexname"] for r in bench.execute("SELECT indexname FROM pg_indexes")}
    assert {"embeddings_hnsw_cosine_idx", "chunks_tsv_idx"} <= names


def test_sampled_source_files_still_match_their_hashes(manifest):
    for m in random.Random(0).sample(manifest, 200):
        assert hashlib.sha256((PDF_DIR / m["file"]).read_bytes()).hexdigest() == m["sha256"], m["file"]
