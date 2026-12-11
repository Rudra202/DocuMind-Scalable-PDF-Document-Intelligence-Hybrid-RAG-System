"""Unit regression tests (offline) for findings of the independent B2 review."""

import logging
import random
import threading
import time

import psycopg
import pytest

from docintel import worker as worker_mod
from docintel.chunking import split_text
from docintel.config import ConfigError, Settings
from docintel.embeddings import FakeEmbedder
from docintel.extraction import normalize_text
from docintel.jobs import Job
from docintel.registration import mtime_utc, register_paths


def make(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


# R2: libpq query parameters and multi-host URLs must not bypass the port/host guard.
@pytest.mark.parametrize(
    "url,match",
    [
        ("postgresql://u:p@127.0.0.1:5435/db?port=5432", "another project"),
        ("postgresql://u:p@127.0.0.1:5435/db?host=10.1.2.3", "not on this machine"),
        ("postgresql://u:p@127.0.0.1:5435/db?hostaddr=10.1.2.3", "not on this machine"),
        ("postgresql://u:p@h1:5435,h2:5435/db", "multi-host"),
        ("postgresql://u:p@/db?host=/var/run/postgresql&port=5435", "Unix-socket"),
        ("host=127.0.0.1 port=5433 dbname=x", "another project"),
    ],
)
def test_url_tricks_are_refused(url, match):
    with pytest.raises(ConfigError, match=match):
        make(database_url=url).dsn()


def test_valid_url_accepted_and_label_has_no_password():
    s = make(database_url="postgresql://u:secret@127.0.0.1:5435/appdb")
    assert s.dsn().endswith("/appdb")
    assert "secret" not in s.safe_db_label()
    assert s.effective_db_name() == "appdb"


def test_effective_db_name_follows_url_over_db_name():
    # The integration fixture relies on this to avoid touching the application database.
    s = make(database_url="postgresql://u:p@127.0.0.1:5435/app", db_name="app_test")
    assert s.effective_db_name() == "app"


def test_invalid_url_error_does_not_echo_password():
    with pytest.raises(ConfigError) as ei:
        make(database_url="postgresql://u:topsecret@127.0.0.1:5435/db?bogus_option=1").dsn()
    assert "topsecret" not in str(ei.value)


# R3: mtimes before 1970 must not crash registration on Windows.
def test_mtime_before_1970():
    assert mtime_utc(-10 * 365 * 86400).year == 1960
    assert mtime_utc(0).year == 1970


# R4: files that cannot be registered are always logged, not only counted.
def test_unreadable_files_are_logged(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger="docintel.registration")
    s = make(db_password="x")
    stats = register_paths(None, [tmp_path / "gone1.pdf", tmp_path / "gone2.pdf"], s, None)
    assert stats.unreadable == 2
    logged = [r.path for r in caplog.records if r.getMessage() == "file not registered"]
    assert len(logged) == 2


# R1: the destructive-setup guard checks the database actually connected to.
class _Conn:
    def __init__(self, name):
        self.name = name

    def execute(self, *_):
        name = self.name

        class R:
            def fetchone(self_inner):
                return {"d": name}

        return R()


def test_integration_guard_refuses_non_test_database():
    from integration.conftest import assert_is_test_database

    assert_is_test_database(_Conn("docintel_test"), "docintel_test")
    with pytest.raises(RuntimeError, match="refusing"):
        assert_is_test_database(_Conn("docintel"), "docintel_test")


# R7: lost connection vs deadlock inside a job.
class _Db:
    def __init__(self, usable):
        self.usable, self.closed = usable, 0

    def get(self):
        return object()

    def is_usable(self):
        return self.usable

    def close(self):
        self.closed += 1


def _job():
    return Job(id=1, document_id=1, job_type="ingest_document", attempts=1, max_attempts=3,
               locked_by="t")


def test_lost_connection_during_job_does_not_kill_worker(monkeypatch):
    w = worker_mod.Worker(make(db_password="x", embedder="fake"), worker_id="t",
                          embedder=FakeEmbedder(384))
    w._db = _Db(usable=False)

    def boom(*a):
        raise psycopg.OperationalError("server closed the connection")

    monkeypatch.setattr(worker_mod, "process_job", boom)
    w.run_one(_job())  # must not raise
    assert w.stats.lease_lost == 1 and w._db.closed == 1


def test_deadlock_during_job_is_retried_not_left_to_lease(monkeypatch):
    w = worker_mod.Worker(make(db_password="x", embedder="fake"), worker_id="t",
                          embedder=FakeEmbedder(384))
    w._db = _Db(usable=True)
    recorded = []

    def deadlock(*a):
        raise psycopg.errors.DeadlockDetected("deadlock detected")

    monkeypatch.setattr(worker_mod, "process_job", deadlock)
    monkeypatch.setattr(worker_mod, "_record", lambda c, job, code, msg, s: recorded.append(code) or "queued")
    w.run_one(_job())
    assert recorded == ["DeadlockDetected"] and w.stats.retried == 1 and w._db.closed == 0


def test_get_failure_inside_run_one_is_contained(monkeypatch):
    w = worker_mod.Worker(make(db_password="x", embedder="fake"), worker_id="t",
                          embedder=FakeEmbedder(384))

    class Down(_Db):
        def get(self):
            raise psycopg.OperationalError("connection refused")

    w._db = Down(usable=False)
    w.run_one(_job())
    assert w.stats.lease_lost == 1


def test_release_failure_is_contained():
    w = worker_mod.Worker(make(db_password="x", embedder="fake"), worker_id="t",
                          embedder=FakeEmbedder(384))

    class Down(_Db):
        def get(self):
            raise psycopg.OperationalError("connection refused")

    w._db = Down(usable=False)
    w._release_all([_job()])  # must not raise
    assert w._db.closed == 1


# R11: waits are sliced (stop is noticed quickly) and a second signal force-quits.
def test_sleep_returns_soon_after_stop():
    w = worker_mod.Worker(make(db_password="x", embedder="fake"), worker_id="t",
                          embedder=FakeEmbedder(384))
    threading.Timer(0.2, w.stop_event.set).start()
    t0 = time.monotonic()
    w._sleep(30)
    assert time.monotonic() - t0 < 2


def test_second_signal_forces_exit(monkeypatch):
    import signal

    exits = []
    monkeypatch.setattr(worker_mod.os, "_exit", exits.append)
    stop = threading.Event()
    previous = worker_mod._install_stop_handlers(stop)
    try:
        handler = signal.getsignal(signal.SIGINT)
        handler(signal.SIGINT, None)
        assert stop.is_set() and exits == []
        handler(signal.SIGINT, None)
        assert exits == [130]
    finally:
        worker_mod._restore_handlers(previous)


# R18 (property check): chunk spans are unique, ordered and non-empty for normalised text,
# so chunk_key (doc, page, start, end) can never collide inside one page.
@pytest.mark.parametrize("seed", range(20))
def test_chunk_spans_unique_for_normalised_text(seed):
    rng = random.Random(seed)
    words = ["alpha", "beta.", "gamma\n", "delta\n\n", "x" * 30, "eps", "zeta."]
    text = normalize_text(" ".join(rng.choice(words) for _ in range(rng.randint(50, 600))))
    size = rng.randint(40, 400)
    overlap = rng.randint(0, size - 1)
    spans = list(split_text(text, size, overlap))
    assert len(spans) == len(set(spans))
    assert all(s < e for s, e in spans)
    assert [s for s, _ in spans] == sorted({s for s, _ in spans})  # strictly increasing starts
