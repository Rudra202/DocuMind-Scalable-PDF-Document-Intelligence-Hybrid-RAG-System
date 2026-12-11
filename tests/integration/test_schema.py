"""Integration: schema, constraints, foreign keys, vector dimension, migrations."""

import psycopg
import pytest

from docintel import migrate
from docintel.db import connect, vector_literal

pytestmark = pytest.mark.integration

SHA_A = "a" * 64
SHA_B = "b" * 64


def add_doc(conn, sha=SHA_A, **kw) -> int:
    cols = {"sha256": sha, "original_filename": "x.pdf", "file_size_bytes": 10, **kw}
    names = ", ".join(cols)
    marks = ", ".join(["%s"] * len(cols))
    return conn.execute(
        f"INSERT INTO documents ({names}) VALUES ({marks}) RETURNING id", list(cols.values())
    ).fetchone()["id"]


def add_page(conn, doc_id, n=1) -> int:
    return conn.execute(
        """INSERT INTO pages (document_id, page_number, text, char_count, needs_ocr, status)
           VALUES (%s, %s, 'hello', 5, false, 'extracted') RETURNING id""",
        (doc_id, n),
    ).fetchone()["id"]


def add_chunk(conn, doc_id, page_id, page_number=1, index=0, key="k" * 64) -> int:
    return conn.execute(
        """INSERT INTO chunks (chunk_key, document_id, page_id, page_number, chunk_index, text,
                               char_start, char_end, char_count)
           VALUES (%s, %s, %s, %s, %s, 'hello', 0, 5, 5) RETURNING id""",
        (key, doc_id, page_id, page_number, index),
    ).fetchone()["id"]


def test_extension_tables_and_vector_column(conn):
    ext = conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
    assert ext is not None
    tables = {r["tablename"] for r in conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()}
    assert {"documents", "document_sources", "pages", "chunks", "embeddings",
            "ingestion_jobs", "schema_migrations"} <= tables
    col = conn.execute(
        """SELECT format_type(atttypid, atttypmod) AS t FROM pg_attribute
           WHERE attrelid = 'embeddings'::regclass AND attname = 'embedding'"""
    ).fetchone()
    assert col["t"] == "vector(384)"


def test_expected_indexes_exist(conn):
    idx = {r["indexname"]: r["indexdef"] for r in conn.execute(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'").fetchall()}
    assert "hnsw" in idx["embeddings_hnsw_cosine_idx"] and "vector_cosine_ops" in idx["embeddings_hnsw_cosine_idx"]
    assert "gin" in idx["chunks_tsv_idx"]
    assert "WHERE" in idx["ingestion_jobs_claim_idx"]
    assert "UNIQUE" in idx["ingestion_jobs_one_active_idx"]


def test_vector_dimension_enforced(conn):
    d = add_doc(conn)
    c = add_chunk(conn, d, add_page(conn, d))
    conn.execute(
        "INSERT INTO embeddings (chunk_id, model_name, embedding, is_real) VALUES (%s, 'm', %s::vector, false)",
        (c, vector_literal([0.1] * 384)),
    )
    with pytest.raises(psycopg.errors.DataException):
        conn.execute(
            "INSERT INTO embeddings (chunk_id, model_name, embedding, is_real) VALUES (%s, 'm2', %s::vector, false)",
            (c, vector_literal([0.1] * 383)),
        )


def test_duplicate_sha256_rejected(conn):
    add_doc(conn, SHA_A)
    with pytest.raises(psycopg.errors.UniqueViolation):
        add_doc(conn, SHA_A)


@pytest.mark.parametrize(
    "kw",
    [
        {"sha": "NOT-A-HASH".ljust(64, "x")},
        {"status": "weird"},
        {"file_size_bytes": -1},
        {"status": "failed"},  # failed needs an error_code
        {"metadata": "[]"},  # metadata must be a JSON object
    ],
)
def test_document_check_constraints(conn, kw):
    sha = kw.pop("sha", SHA_A)
    with pytest.raises(psycopg.errors.CheckViolation):
        add_doc(conn, sha, **kw)


def test_page_and_chunk_constraints(conn):
    d = add_doc(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        add_page(conn, d, n=0)
    p = add_page(conn, d, 1)
    with pytest.raises(psycopg.errors.UniqueViolation):
        add_page(conn, d, 1)
    add_chunk(conn, d, p, index=0, key="1" * 64)
    with pytest.raises(psycopg.errors.UniqueViolation):
        add_chunk(conn, d, p, index=0, key="2" * 64)  # same chunk_index in same document


def test_chunk_must_match_its_page(conn):
    d1, d2 = add_doc(conn, SHA_A), add_doc(conn, SHA_B)
    p1 = add_page(conn, d1, 1)
    add_page(conn, d2, 1)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        add_chunk(conn, d2, p1)  # page belongs to another document
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        add_chunk(conn, d1, p1, page_number=2)  # wrong page number for that page


def test_foreign_keys_reject_orphans(conn):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("INSERT INTO ingestion_jobs (document_id) VALUES (999999)")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute(
            "INSERT INTO embeddings (chunk_id, model_name, embedding, is_real) VALUES (999999, 'm', %s::vector, false)",
            (vector_literal([0.0] * 384),),
        )


def test_delete_document_cascades(conn):
    d = add_doc(conn)
    c = add_chunk(conn, d, add_page(conn, d))
    conn.execute("INSERT INTO embeddings VALUES (%s, 'm', %s::vector, false)", (c, vector_literal([0.2] * 384)))
    conn.execute("INSERT INTO ingestion_jobs (document_id) VALUES (%s)", (d,))
    conn.execute("INSERT INTO document_sources (document_id, source_path, file_size_bytes) VALUES (%s, '/x', 1)", (d,))
    conn.execute("DELETE FROM documents WHERE id = %s", (d,))
    for t in ("pages", "chunks", "embeddings", "ingestion_jobs", "document_sources"):
        assert conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"] == 0, t


def test_only_one_active_job_per_document(conn):
    d = add_doc(conn)
    conn.execute("INSERT INTO ingestion_jobs (document_id) VALUES (%s)", (d,))
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("INSERT INTO ingestion_jobs (document_id) VALUES (%s)", (d,))
    conn.execute("UPDATE ingestion_jobs SET status = 'succeeded'")
    conn.execute("INSERT INTO ingestion_jobs (document_id) VALUES (%s)", (d,))  # allowed now


def test_job_check_constraints(conn):
    d = add_doc(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO ingestion_jobs (document_id, status) VALUES (%s, 'running')", (d,))
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO ingestion_jobs (document_id, attempts, max_attempts) VALUES (%s, 4, 3)", (d,))


def test_fts_column_is_generated(conn):
    d = add_doc(conn)
    add_chunk(conn, d, add_page(conn, d))
    row = conn.execute("SELECT tsv::text AS t FROM chunks").fetchone()
    assert "hello" in row["t"]


def test_migrations_reversible_and_idempotent(db_settings):
    with connect(db_settings) as c:
        assert migrate.migrate_up(c) == []  # already current
        assert migrate.migrate_down(c, 1) == [2]
        assert c.execute("SELECT to_regclass('embeddings_hnsw_cosine_idx') AS r").fetchone()["r"] is None
        assert migrate.migrate_up(c) == [2]
        assert all(m["applied"] and m["checksum_ok"] for m in migrate.status(c))


def test_edited_migration_is_detected(db_settings):
    with connect(db_settings) as c:
        c.execute("UPDATE schema_migrations SET checksum = %s WHERE version = 1", ("0" * 64,))
        try:
            with pytest.raises(migrate.MigrationError, match="changed after it was applied"):
                migrate.migrate_up(c)
        finally:
            real = migrate.load_migrations()[0].checksum
            c.execute("UPDATE schema_migrations SET checksum = %s WHERE version = 1", (real,))
