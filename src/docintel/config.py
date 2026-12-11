"""Settings read from environment variables (prefix DOCINTEL_) or a .env file (AD-08).

The same .env file feeds docker-compose.yml, so the database name, user and password
are defined once. No credentials live in source code.
"""

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# PostgreSQL servers of other projects on this machine: never connect to them (AD-07).
FORBIDDEN_DB_PORTS = frozenset({5432, 5433, 5434})

# Worker presets measured on this laptop (PROJECT_PROGRESS.md section 9, AC benchmark).
WORKER_PROFILES: dict[str, tuple[int, int]] = {
    "performance": (2, 8),  # 2 processes x 8 threads: 14.8 chunks/s, CPU ~64%
    "light": (1, 8),  # 1 process x 8 threads: 12.2 chunks/s, CPU ~40% (laptop in use)
}


class ConfigError(ValueError):
    """Missing or unsafe configuration, explained in plain words."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOCINTEL_", env_file=".env", extra="ignore")

    # --- Database: our own isolated PostgreSQL + pgvector on 127.0.0.1:5435 (AD-07) ---
    db_host: str = "127.0.0.1"
    db_port: int = 5435
    db_name: str = "docintel"
    db_user: str = "docintel"
    db_password: SecretStr | None = None  # required to connect; set in .env (git-ignored)
    database_url: SecretStr | None = None  # optional full URL; overrides the db_* fields
    db_connect_timeout_s: int = 10
    db_application_name: str = "docintel"

    # --- Safety ---
    local_only: bool = True  # database must be on this machine; model never downloaded

    # --- Storage ---
    data_dir: Path = Path("data")
    store_originals: bool = True  # copy each PDF to data/originals/<sha256>.pdf (AD-23)

    # --- Extraction / chunking ---
    chunk_size: int = 1000
    chunk_overlap: int = 150
    ocr_min_chars: int = 20
    max_file_size_mb: int = 200
    max_pages: int = 5000  # larger PDFs are rejected (code too_many_pages): bounds work per job

    # --- Embeddings ---
    embedder: Literal["fastembed", "fake"] = "fastembed"  # "fake": simulation only (AD-10)
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimensions: int = 384  # must match the vector(384) column
    embedding_batch_size: int = 64
    model_cache_dir: Path = Path("models")
    # Instruction prefix recommended by the bge model card for retrieval queries
    # (applied to queries only, never to document chunks). Empty string disables it.
    query_prefix: str = "Represent this sentence for searching relevant passages: "

    # --- Workers and job queue ---
    worker_profile: Literal["performance", "light", "custom"] = "performance"
    worker_count: int = 2  # used when worker_profile = custom
    embedding_threads: int = 8  # per worker process; used when worker_profile = custom
    job_claim_batch: int = 1  # jobs claimed per round trip
    job_max_attempts: int = 3
    job_lease_s: int = 1800  # a running job whose lease expires is recovered
    job_retry_base_s: float = 30.0  # backoff: base * 2^(attempt-1), capped, +-20% jitter
    job_retry_max_s: float = 3600.0
    worker_poll_s: float = 2.0
    embed_store_batch: int = 256  # chunks embedded and committed per transaction

    # --- Bulk registration ---
    register_batch_size: int = 200  # files hashed and inserted per transaction

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        if self.chunk_size <= 0:
            raise ValueError("chunk_size must be > 0")
        if not 0 <= self.chunk_overlap < self.chunk_size:
            raise ValueError("chunk_overlap must be >= 0 and < chunk_size")
        positive = {
            "embedding_batch_size": self.embedding_batch_size,
            "embedding_dimensions": self.embedding_dimensions,
            "worker_count": self.worker_count,
            "embedding_threads": self.embedding_threads,
            "job_claim_batch": self.job_claim_batch,
            "job_max_attempts": self.job_max_attempts,
            "job_lease_s": self.job_lease_s,
            "embed_store_batch": self.embed_store_batch,
            "register_batch_size": self.register_batch_size,
            "max_file_size_mb": self.max_file_size_mb,
        }
        for name, value in positive.items():
            if value <= 0:
                raise ValueError(f"{name} must be > 0")
        if self.job_retry_base_s < 0 or self.job_retry_max_s < self.job_retry_base_s:
            raise ValueError("need 0 <= job_retry_base_s <= job_retry_max_s")
        if self.max_pages <= 0:
            raise ValueError("max_pages must be > 0")
        # Fix relative paths once, against the directory the program was started in, so every
        # worker process (and every stored path) agrees regardless of later directory changes.
        self.data_dir = self.data_dir.resolve()
        self.model_cache_dir = self.model_cache_dir.resolve()
        return self

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def originals_dir(self) -> Path:
        return self.data_dir / "originals"

    def worker_layout(self) -> tuple[int, int]:
        """(processes, threads per process) for the selected profile."""
        if self.worker_profile == "custom":
            return self.worker_count, self.embedding_threads
        return WORKER_PROFILES[self.worker_profile]

    def dsn(self) -> str:
        """Connection string, after the safety checks. Never log the result: it holds the password."""
        if self.database_url is not None:
            url = self.database_url.get_secret_value()
            # Parse exactly as libpq will: query parameters (?host=..&port=..) override the
            # URL authority, and comma-separated multi-host lists are allowed - check them all.
            from psycopg.conninfo import conninfo_to_dict

            try:
                params = conninfo_to_dict(url)
            except Exception as e:  # noqa: BLE001 - invalid string; never echo it (password)
                raise ConfigError(f"DOCINTEL_DATABASE_URL is not a valid connection string ({type(e).__name__})") from None
            for key in ("host", "hostaddr", "port"):
                if "," in str(params.get(key, "")):
                    raise ConfigError("multi-host database URLs are not allowed")
            port_text = str(params.get("port") or "5432")
            if not port_text.isdigit():
                raise ConfigError("database port must be a number")
            port = int(port_text)
            for host in {str(params.get("host") or "localhost"), str(params.get("hostaddr") or "127.0.0.1")}:
                if host.startswith("/"):
                    raise ConfigError("Unix-socket connections are not used by this project")
                check_db_target(host, port, self.local_only)
            return url
        else:
            if self.db_password is None or not self.db_password.get_secret_value():
                raise ConfigError(
                    "DOCINTEL_DB_PASSWORD is not set. Copy .env.example to .env and set a password "
                    "(the same .env is used by docker-compose.yml)."
                )
            host, port = self.db_host, self.db_port
            url = (
                f"postgresql://{quote(self.db_user, safe='')}:"
                f"{quote(self.db_password.get_secret_value(), safe='')}"
                f"@{host}:{port}/{quote(self.db_name, safe='')}"
            )
        check_db_target(host, port, self.local_only)
        return url

    def safe_db_label(self) -> str:
        """Host:port/db without credentials, for logs and messages."""
        if self.database_url is not None:
            from psycopg.conninfo import conninfo_to_dict

            try:
                p = conninfo_to_dict(self.database_url.get_secret_value())
            except Exception:  # noqa: BLE001
                return "<invalid DOCINTEL_DATABASE_URL>"
            return f"{p.get('host', 'localhost')}:{p.get('port', 5432)}/{p.get('dbname', '')}"
        return f"{self.db_host}:{self.db_port}/{self.db_name}"

    def effective_db_name(self) -> str:
        """The database name a connection will actually use (URL wins over db_name)."""
        if self.database_url is not None:
            from psycopg.conninfo import conninfo_to_dict

            return str(conninfo_to_dict(self.database_url.get_secret_value()).get("dbname", ""))
        return self.db_name


def check_db_target(host: str, port: int, local_only: bool) -> None:
    if port in FORBIDDEN_DB_PORTS:
        raise ConfigError(
            f"port {port} belongs to another project's PostgreSQL; this project uses 5435 only"
        )
    if local_only and not _is_loopback(host):
        raise ConfigError(
            f"database host {host!r} is not on this machine; local_only mode allows only "
            "localhost / 127.0.0.1 / ::1 (set DOCINTEL_LOCAL_ONLY=false to override deliberately)"
        )


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


@lru_cache
def get_settings() -> Settings:
    return Settings()
