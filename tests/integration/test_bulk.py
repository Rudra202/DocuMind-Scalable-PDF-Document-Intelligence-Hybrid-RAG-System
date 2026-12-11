"""Integration: bulk ingestion - recursive discovery, batching, resume, multi-process workers."""

import shutil

import pytest

from docintel import jobs, registration
from docintel.registration import RegistrationStats, discover_pdfs, register_paths
from docintel.storage import LocalFileStore
from docintel.worker import run_workers

pytestmark = pytest.mark.integration


@pytest.fixture
def corpus(tmp_path, pdf_maker):
    """10 distinct PDFs in nested folders + 2 duplicate copies + 1 non-PDF file."""
    root = tmp_path / "corpus"
    for i in range(10):
        folder = root / f"group{i % 3}" / ("sub" if i % 2 else "")
        folder.mkdir(parents=True, exist_ok=True)
        pdf_maker(folder / f"doc{i}.pdf", [[f"Document {i} page one."], [f"Document {i} page two."]])
    shutil.copy(root / "group0" / "doc0.pdf", root / "dup_of_0.pdf")
    shutil.copy(root / "group1" / "sub" / "doc1.pdf", root / "group2" / "dup_of_1.PDF")
    (root / "readme.txt").write_text("not a pdf")
    return root


def test_recursive_discovery_with_duplicate_counting(conn, db_settings, corpus):
    stats = RegistrationStats()
    register_paths(conn, discover_pdfs(corpus, stats), db_settings,
                   LocalFileStore(db_settings.originals_dir), stats)
    assert stats.discovered == 12 and stats.skipped_non_pdf == 1
    assert (stats.registered, stats.duplicates, stats.jobs_created) == (10, 2, 10)
    assert conn.execute("SELECT count(*) AS n FROM document_sources").fetchone()["n"] == 12


def test_registration_runs_in_bounded_batches(conn, db_settings, corpus, monkeypatch):
    sizes = []
    real = registration._register_batch

    def spy(conn_, batch, *a):
        sizes.append(len(batch))
        return real(conn_, batch, *a)

    monkeypatch.setattr(registration, "_register_batch", spy)
    settings = db_settings.model_copy(update={"register_batch_size": 5})
    register_paths(conn, discover_pdfs(corpus), settings, None)
    assert sizes == [5, 5, 2]


def test_limit_and_resume_after_interruption(conn, db_settings, corpus):
    first = register_paths(conn, discover_pdfs(corpus), db_settings, None, limit=5)
    assert first.discovered == 5
    # "Interrupted" here; the next run picks up the rest without re-hashing the first 5.
    second = register_paths(conn, discover_pdfs(corpus), db_settings, None)
    assert second.already_known == 5
    assert first.registered + first.duplicates + second.registered + second.duplicates == 12
    assert conn.execute("SELECT count(*) AS n FROM documents").fetchone()["n"] == 10
    assert jobs.queue_counts(conn)["queued"] == 10


def test_changed_file_at_same_path_is_registered_again(conn, db_settings, tmp_path, pdf_maker):
    p = pdf_maker(tmp_path / "x.pdf", [["version one"]])
    register_paths(conn, [p], db_settings, None)
    pdf_maker(p, [["version two, different bytes"]])
    stats = register_paths(conn, [p], db_settings, None)
    assert stats.registered == 1
    assert conn.execute("SELECT count(*) AS n FROM documents").fetchone()["n"] == 2
    # Provenance history is kept: the old document still records the path, marked superseded.
    rows = conn.execute(
        "SELECT document_id, superseded_at IS NOT NULL AS old FROM document_sources ORDER BY document_id"
    ).fetchall()
    assert [(r["document_id"], r["old"]) for r in rows] == [(1, True), (2, False)]


def test_two_worker_processes_drain_the_queue(conn, db_settings, corpus):
    register_paths(conn, discover_pdfs(corpus), db_settings, None)
    summary = run_workers(db_settings, processes=2, threads=1, exit_when_empty=True,
                          log_level="WARNING", progress_every_s=60)
    assert summary["exit_codes"] == [0, 0]
    counts = jobs.queue_counts(conn)
    assert counts["succeeded"] == 10 and counts["queued"] == counts["running"] == counts["failed"] == 0
    workers = conn.execute(
        "SELECT count(DISTINCT error_history) AS n FROM ingestion_jobs").fetchone()
    assert workers["n"] == 1  # no errors recorded anywhere
    assert conn.execute("SELECT count(*) AS n FROM documents WHERE status = 'completed'").fetchone()["n"] == 10
    assert conn.execute("SELECT count(*) AS n FROM embeddings").fetchone()["n"] == 20  # 10 docs x 2 pages
