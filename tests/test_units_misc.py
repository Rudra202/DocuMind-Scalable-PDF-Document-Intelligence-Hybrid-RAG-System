"""Unit tests (offline): helpers that need no database."""

import random

import numpy as np
import pytest

from docintel.db import vector_literal
from docintel.extraction import PDFValidationError, extract_pdf, validate_pdf
from docintel.hashing import sha256_file
from docintel.jobs import backoff_seconds
from docintel.migrate import load_migrations
from docintel.registration import RegistrationStats, discover_pdfs
from docintel.storage import LocalFileStore


# --- vector text format -------------------------------------------------------------

def test_vector_literal_format_and_round_trip():
    v = np.array([0.5, -1.25, 3e-9], dtype=np.float32)
    lit = vector_literal(v)
    assert lit.startswith("[") and lit.endswith("]")
    assert np.allclose(np.array([float(x) for x in lit[1:-1].split(",")]), v)


@pytest.mark.parametrize("bad", [[float("nan"), 1.0], [float("inf")]])
def test_vector_literal_rejects_non_finite(bad):
    with pytest.raises(ValueError):
        vector_literal(bad)


def test_vector_literal_rejects_matrix():
    with pytest.raises(ValueError):
        vector_literal(np.zeros((2, 2)))


# --- retry backoff --------------------------------------------------------------------

def test_backoff_grows_exponentially_and_is_capped():
    rng = random.Random(1)
    delays = [backoff_seconds(a, 30, 3600, rng) for a in range(1, 10)]
    assert 24 <= delays[0] <= 36  # 30s +-20%
    assert 48 <= delays[1] <= 72
    assert 96 <= delays[2] <= 144
    assert max(delays) <= 3600
    assert delays[-1] >= 3600 * 0.8


# --- migrations on disk -----------------------------------------------------------------

def test_migrations_are_ordered_and_reversible():
    ms = load_migrations()
    assert [m.version for m in ms] == [1, 2]
    assert all(m.down_sql for m in ms)
    assert all(len(m.checksum) == 64 for m in ms)
    assert "vector(384)" in ms[0].up_sql
    assert "USING hnsw" in ms[1].up_sql


# --- error codes for bad PDFs -------------------------------------------------------------

def _encrypted_pdf(path):
    from reportlab.lib import pdfencrypt
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), encrypt=pdfencrypt.StandardEncryption("user-secret"))
    c.drawString(50, 800, "secret text")
    c.showPage()
    c.save()
    return path


def test_error_codes(tmp_path, corrupt_pdf, not_a_pdf, empty_file, multipage_pdf):
    cases = {
        "encrypted": _encrypted_pdf(tmp_path / "locked.pdf"),
        "corrupt": corrupt_pdf,
        "not_pdf": not_a_pdf,
        "empty": empty_file,
        "not_found": tmp_path / "missing.pdf",
    }
    for code, path in cases.items():
        with pytest.raises(PDFValidationError) as ei:
            extract_pdf(path)
        assert ei.value.code == code, path
    with pytest.raises(PDFValidationError) as ei:
        validate_pdf(multipage_pdf, max_bytes=10)
    assert ei.value.code == "too_large"


# --- local original-PDF store ---------------------------------------------------------------

def test_store_is_content_addressed_and_idempotent(tmp_path, multipage_pdf):
    store = LocalFileStore(tmp_path / "originals")
    sha = sha256_file(multipage_pdf)
    p1 = store.put(multipage_pdf, sha)
    p2 = store.put(multipage_pdf, sha)
    assert p1 == p2 == tmp_path / "originals" / sha[:2] / f"{sha}.pdf"
    assert sha256_file(p1) == sha
    assert not list((tmp_path / "originals").rglob("*.tmp"))


def test_store_rejects_wrong_hash_and_leaves_no_temp_file(tmp_path, multipage_pdf):
    store = LocalFileStore(tmp_path / "o")
    with pytest.raises(OSError, match="hash mismatch"):
        store.put(multipage_pdf, "0" * 64)
    assert not (tmp_path / "o" / "00" / f"{'0' * 64}.pdf").exists()
    assert not list((tmp_path / "o").rglob("*.tmp"))


def test_store_rejects_bad_sha():
    with pytest.raises(ValueError):
        LocalFileStore("x").path_for("../../etc/passwd")


# --- discovery ----------------------------------------------------------------------------

def test_discovery_is_recursive_sorted_and_case_insensitive(tmp_path):
    for rel in ["b/2.pdf", "a/1.PDF", "a/deep/3.pdf", "a/notes.txt", "top.pdf"]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"%PDF-1.4")
    stats = RegistrationStats()
    found = [p.relative_to(tmp_path).as_posix() for p in discover_pdfs(tmp_path, stats)]
    assert found == ["top.pdf", "a/1.PDF", "a/deep/3.pdf", "b/2.pdf"]
    assert stats.skipped_non_pdf == 1


def test_discovery_is_lazy(tmp_path, pdf_maker):
    for i in range(5):
        pdf_maker(tmp_path / f"{i}.pdf", [["x"]])
    gen = discover_pdfs(tmp_path)
    assert next(gen).name == "0.pdf"  # a generator, not a pre-built list


def test_discovery_single_file_and_missing_root(tmp_path, multipage_pdf):
    assert list(discover_pdfs(multipage_pdf)) == [multipage_pdf]
    with pytest.raises(FileNotFoundError):
        list(discover_pdfs(tmp_path / "nope"))
