"""Unit regression tests (offline) for bugs found in the B2 pre-integration audit."""

import os
import threading

import numpy as np
import psycopg
import pytest

from docintel import worker as worker_mod
from docintel.config import Settings
from docintel.db import vector_literal
from docintel.embeddings import FakeEmbedder
from docintel.extraction import PDFValidationError, extract_pdf
from docintel.hashing import sha256_file
from docintel.storage import LocalFileStore


# F1: stored paths must not depend on the working directory of the process that reads them.
def test_store_paths_are_absolute(tmp_path, multipage_pdf, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = LocalFileStore("data/originals")  # relative on purpose
    stored = store.put(multipage_pdf, sha256_file(multipage_pdf))
    assert stored.is_absolute()
    os.chdir(multipage_pdf.anchor)  # elsewhere entirely
    assert stored.is_file()


def test_settings_resolve_relative_dirs_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Settings(_env_file=None, data_dir="data", model_cache_dir="models")
    assert s.data_dir == tmp_path / "data" and s.data_dir.is_absolute()
    assert s.model_cache_dir == tmp_path / "models"
    assert s.originals_dir.is_absolute()


# F9: page-count limit bounds the work of one document.
def test_too_many_pages_rejected(multipage_pdf):
    assert extract_pdf(multipage_pdf, max_pages=3).page_count == 3
    with pytest.raises(PDFValidationError) as ei:
        extract_pdf(multipage_pdf, max_pages=2)
    assert ei.value.code == "too_many_pages"


def test_max_pages_setting_validated():
    with pytest.raises(ValueError):
        Settings(_env_file=None, max_pages=0)


# F10: vectors must round-trip float32 exactly through the text format.
def test_vector_literal_is_exact_for_float32():
    v = np.random.default_rng(7).standard_normal(384).astype(np.float32)
    back = np.array(vector_literal(v)[1:-1].split(","), dtype=np.float32)
    assert np.array_equal(back, v)


# F4: a temporary database outage must not kill the worker process.
class _InstantEvent(threading.Event):
    def wait(self, timeout=None):  # never sleep in tests
        return self.is_set()


class _FlakyDb:
    def __init__(self, failures):
        self.failures, self.closed_count = failures, 0

    def get(self):
        if self.failures:
            self.failures -= 1
            raise psycopg.OperationalError("connection refused")
        return object()

    def close(self):
        self.closed_count += 1


def test_worker_survives_temporary_db_outage(monkeypatch):
    s = Settings(_env_file=None, db_password="x", embedder="fake")
    w = worker_mod.Worker(s, worker_id="t", embedder=FakeEmbedder(384), stop_event=_InstantEvent())
    sleeps = []
    w._sleep = sleeps.append  # record backoff instead of waiting in real time
    flaky = _FlakyDb(failures=3)
    w._db = flaky
    monkeypatch.setattr(worker_mod.jobs, "recover_expired", lambda c: [])
    monkeypatch.setattr(worker_mod.jobs, "claim", lambda *a: [])
    monkeypatch.setattr(worker_mod.jobs, "has_pending_work", lambda c: False)
    w.run(exit_when_empty=True)  # must return normally after the outage
    assert flaky.failures == 0 and flaky.closed_count >= 3
    assert sleeps == [2.0, 4.0, 8.0]  # exponential backoff between reconnect attempts


def test_worker_gives_up_after_persistent_outage(monkeypatch):
    s = Settings(_env_file=None, db_password="x", embedder="fake")
    w = worker_mod.Worker(s, worker_id="t", embedder=FakeEmbedder(384), stop_event=_InstantEvent())
    sleeps = []
    w._sleep = sleeps.append  # record backoff instead of waiting in real time
    w._db = _FlakyDb(failures=10**6)
    with pytest.raises(psycopg.OperationalError):
        w.run(exit_when_empty=True)
