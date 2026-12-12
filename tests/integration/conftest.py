"""Integration-test fixtures: a real PostgreSQL + pgvector database.

Safety:
* Only the project server (127.0.0.1:5435) is ever used; ports 5432-5434 are refused by
  Settings.dsn() itself.
* Tests run in a SEPARATE database, `<db_name>_test` (default docintel_test), created on
  first use. The application database is never touched.
* If the server is unreachable every test here is SKIPPED with a "BLOCKED" reason - never
  reported as passed.
"""

import pytest

from docintel import migrate
from docintel.config import Settings
from docintel.db import connect

pytestmark = pytest.mark.integration

_TABLES = "ingestion_jobs, embeddings, chunks, pages, document_sources, documents"


def _base_settings() -> Settings:
    return Settings()  # reads .env (DOCINTEL_DB_*)


@pytest.fixture(scope="session")
def test_db_name() -> str:
    return _base_settings().db_name + "_test"


def assert_is_test_database(conn, test_db_name: str) -> None:
    """Last line of defence before anything destructive: ask the server where we are."""
    actual = conn.execute("SELECT current_database() AS d").fetchone()["d"]
    if actual != test_db_name or not actual.endswith("_test"):
        raise RuntimeError(f"refusing destructive test setup on database {actual!r}")


@pytest.fixture(scope="session")
def _test_database(test_db_name):
    base = _base_settings()
    if base.database_url is not None:
        # The URL would override db_name: tests could land in the application database.
        pytest.skip("BLOCKED: unset DOCINTEL_DATABASE_URL to run integration tests "
                    "(they must target <db_name>_test via DOCINTEL_DB_* settings)")
    if base.db_port != 5435:
        pytest.skip(f"BLOCKED: integration tests only run against port 5435, not {base.db_port}")
    try:
        admin = connect(base)
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"BLOCKED: project database not reachable at {base.safe_db_label()}: "
                    f"{type(e).__name__}")
    with admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (test_db_name,)
        ).fetchone()
        if not exists:
            # Identifier cannot be a bind parameter; the name is ours and validated here.
            assert test_db_name.replace("_", "").isalnum()
            admin.execute(f'CREATE DATABASE "{test_db_name}"')
    settings = base.model_copy(update={"db_name": test_db_name})
    assert settings.effective_db_name() == test_db_name
    with connect(settings) as conn:
        assert_is_test_database(conn, test_db_name)
        # Exercise the migrations every session: full revert, then full apply.
        migrate.migrate_down(conn, 0)
        migrate.migrate_up(conn)
    return settings


@pytest.fixture
def db_settings(_test_database, tmp_path) -> Settings:
    """Test-database settings with the fake embedder (fast; vectors flagged is_real=false).

    Automatic OCR is off so results never depend on whether Tesseract is installed; OCR tests
    pass their engine explicitly (Worker(ocr_engine=...)).
    """
    return _test_database.model_copy(
        update={
            "embedder": "fake",
            "ocr_enabled": False,
            "data_dir": tmp_path / "data",
            "job_retry_base_s": 0.0,
            "job_retry_max_s": 0.0,
            "worker_poll_s": 0.05,
        }
    )


@pytest.fixture
def conn(db_settings, test_db_name):
    c = connect(db_settings)
    assert_is_test_database(c, test_db_name)
    c.execute(f"TRUNCATE {_TABLES} RESTART IDENTITY CASCADE")
    yield c
    c.close()
