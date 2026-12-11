"""Database connections.

Connection model (deliberately conservative, no extra dependency):
each process - CLI command or worker - holds ONE connection, reconnecting if it drops.
The total is therefore bounded by (worker processes + 1), far below max_connections=50.
A real pool (psycopg_pool) belongs to the B3 HTTP API, where many requests share a process.

All SQL in this project uses server-side parameters (%s placeholders), never string
formatting of values. Transactions are explicit: `with conn.transaction():`.
"""

import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import numpy as np
import psycopg
from psycopg.rows import dict_row

from docintel.config import Settings

log = logging.getLogger(__name__)


def connect(settings: Settings, *, autocommit: bool = True) -> psycopg.Connection:
    """Open a connection. autocommit=True means each statement commits on its own,
    unless it runs inside an explicit `conn.transaction()` block."""
    return psycopg.connect(
        settings.dsn(),
        autocommit=autocommit,
        connect_timeout=settings.db_connect_timeout_s,
        application_name=settings.db_application_name,
        row_factory=dict_row,
    )


@contextmanager
def connection(settings: Settings) -> Iterator[psycopg.Connection]:
    conn = connect(settings)
    try:
        yield conn
    finally:
        conn.close()


class ReconnectingConnection:
    """A single long-lived connection for a worker process that reopens itself after a drop."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._conn: psycopg.Connection | None = None

    def get(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed or self._conn.broken:
            if self._conn is not None:
                log.warning("database connection lost; reconnecting")
            self._conn = connect(self._settings)
        return self._conn

    def is_usable(self) -> bool:
        """True if the current connection is open and not broken (so an error was not a
        lost connection, e.g. a deadlock)."""
        return self._conn is not None and not self._conn.closed and not self._conn.broken

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            try:
                self._conn.close()
            except psycopg.Error:
                pass
        self._conn = None


def vector_literal(vec: Sequence[float] | np.ndarray) -> str:
    """pgvector text format: '[0.1,0.2,...]'. Used with an explicit ::vector cast."""
    arr = np.asarray(vec, dtype=np.float32)
    if arr.ndim != 1:
        raise ValueError("expected a 1-D vector")
    if not np.all(np.isfinite(arr)):
        raise ValueError("vector contains NaN or infinity")
    # 9 significant digits round-trip any float32 exactly (pgvector stores float4).
    return "[" + ",".join(f"{x:.9g}" for x in arr.tolist()) + "]"
