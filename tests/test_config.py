"""Unit tests (offline): configuration validation and database-target safety rules."""

import pytest

from docintel.config import ConfigError, Settings


def make(**kw) -> Settings:
    # _env_file=None: ignore the developer's real .env so tests are reproducible.
    return Settings(_env_file=None, **kw)


@pytest.mark.parametrize("port", [5432, 5433, 5434])
def test_other_projects_ports_are_refused(port):
    with pytest.raises(ConfigError, match="another project"):
        make(db_port=port, db_password="x").dsn()


def test_url_override_is_checked_too():
    with pytest.raises(ConfigError):
        make(database_url="postgresql://u:p@127.0.0.1:5433/other").dsn()


def test_remote_host_refused_in_local_only_mode():
    with pytest.raises(ConfigError, match="not on this machine"):
        make(db_host="10.1.2.3", db_password="x").dsn()


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_loopback_hosts_allowed(host):
    assert f":5435/" in make(db_host=host, db_password="x").dsn()


def test_remote_host_allowed_only_when_local_only_disabled():
    assert "10.1.2.3:5435" in make(db_host="10.1.2.3", db_password="x", local_only=False).dsn()


def test_missing_password_gives_clear_error():
    with pytest.raises(ConfigError, match="DOCINTEL_DB_PASSWORD"):
        make().dsn()


def test_password_is_url_quoted_and_never_in_label():
    s = make(db_password="p@ss:w/rd%")
    assert "p%40ss%3Aw%2Frd%25" in s.dsn()
    assert "p@ss" not in s.safe_db_label()
    assert "p@ss" not in repr(s)  # SecretStr hides it


def test_settings_survive_pickling_for_worker_processes():
    import pickle

    s = make(db_password="x", embedder="fake", worker_profile="light")
    s2 = pickle.loads(pickle.dumps(s))
    assert s2.dsn() == s.dsn() and s2.embedder == "fake" and s2.worker_layout() == (1, 8)


def test_worker_profiles():
    assert make(worker_profile="performance").worker_layout() == (2, 8)
    assert make(worker_profile="light").worker_layout() == (1, 8)
    assert make(worker_profile="custom", worker_count=3, embedding_threads=4).worker_layout() == (3, 4)


@pytest.mark.parametrize(
    "kw",
    [
        {"job_max_attempts": 0},
        {"register_batch_size": 0},
        {"embed_store_batch": -1},
        {"job_retry_base_s": 10, "job_retry_max_s": 5},
        {"chunk_size": 100, "chunk_overlap": 100},
    ],
)
def test_invalid_settings_rejected(kw):
    with pytest.raises(ValueError):
        make(**kw)


def test_search_defaults_and_bounds():
    s = make()
    assert s.search_fts_strategy == "all_else_coverage" and s.search_vector_weight == 1.0
    for bad in (0.0, 0.05, 11.0):
        with pytest.raises((ValueError, ConfigError)):
            make(search_vector_weight=bad)
    with pytest.raises((ValueError, ConfigError)):
        make(search_fts_strategy="bm25")


def test_rerank_defaults_off_and_bounded():
    s = make()
    assert s.search_rerank is False and s.search_rerank_model == "Xenova/ms-marco-MiniLM-L-6-v2"
    assert s.search_rerank_candidates == 30
    for bad in (0, 201):
        with pytest.raises((ValueError, ConfigError)):
            make(search_rerank_candidates=bad)
