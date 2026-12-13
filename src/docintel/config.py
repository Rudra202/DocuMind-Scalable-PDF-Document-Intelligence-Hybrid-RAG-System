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

    # --- OCR fallback (B4): only pages with < ocr_min_chars extracted characters ---
    ocr_enabled: bool = True
    ocr_command: str = ""  # empty = native `tesseract` on PATH, else WSL Ubuntu's tesseract
    ocr_lang: str = "eng"
    ocr_dpi: int = 300
    ocr_timeout_s: float = 120.0  # per page
    ocr_max_pages: int = 200  # per document; further pages stay 'ocr_required'
    # B8: also OCR pages whose text layer looks garbled (textquality score below the threshold) and keep
    # the OCR text only if it scores at least ocr_quality_margin higher; 0 = off. Measured: real corpus
    # 47 pages checked, 17 replaced (all archive scans, 0 born-digital), q35 missed -> rank 1;
    # synthetic 10k: 0 pages flagged.
    ocr_quality_threshold: float = 0.6
    ocr_quality_margin: float = 0.1

    # --- Embeddings ---
    embedder: Literal["fastembed", "fake"] = "fastembed"  # "fake": simulation only (AD-10)
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimensions: int = 384  # must match the vector(384) column
    # Texts per model call. 16, not 64: on real long documents (B7) a 64-text batch raised one worker's
    # peak memory to ~2.3 GB (16: ~0.8 GB) at the same measured speed (5.8-5.9 chunks/s per process).
    embedding_batch_size: int = 16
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

    # --- Search (B3) ---
    search_default_top_k: int = 10
    search_max_top_k: int = 50
    search_rrf_k: int = 60  # Reciprocal Rank Fusion constant (Cormack et al. 2009 default)
    search_max_candidates: int = 200  # per-retriever list length cap before fusion
    search_max_query_chars: int = 1000
    # Full-text candidate strategy and RRF weight of the vector list (B8; full-text weight is 1).
    # all_else_coverage: all terms; if none match, rank any-term matches by how many query terms they
    # contain. B8: real-world full-text MRR@10 0.578 -> 0.733 (12 better / 2 worse of 38, p=0.013),
    # hybrid 0.667 -> 0.705 (not significant); synthetic 10k unchanged. Vector weight 1: weighting
    # was not confirmed. all_then_coverage regressed the synthetic run (hybrid R@1 1.00 -> 0.19).
    search_fts_strategy: Literal["all_then_any", "all_then_coverage", "all_else_coverage"] = "all_else_coverage"
    search_vector_weight: float = 1.0
    # Optional cross-encoder reranking of the top hybrid candidates (B9). Off by default; see docs.
    search_rerank: bool = False
    search_rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    search_rerank_candidates: int = 30

    # --- HTTP API (B3) ---
    api_host: str = "127.0.0.1"  # loopback only unless local_only is switched off
    api_port: int = 8000
    api_pool_min: int = 1
    api_pool_max: int = 4  # DB connections for the API process
    api_embedding_threads: int = 2  # ONNX threads for query embeddings (queries are tiny)
    # B11 web app: browser origins allowed to call the API (comma-separated; the Next.js dev/prod server).
    api_cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    # B11 uploads: largest PDF accepted by POST /documents/upload (never above max_file_size_mb).
    upload_max_size_mb: int = 100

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
            "upload_max_size_mb": self.upload_max_size_mb,
        }
        for name, value in positive.items():
            if value <= 0:
                raise ValueError(f"{name} must be > 0")
        if self.job_retry_base_s < 0 or self.job_retry_max_s < self.job_retry_base_s:
            raise ValueError("need 0 <= job_retry_base_s <= job_retry_max_s")
        if self.max_pages <= 0:
            raise ValueError("max_pages must be > 0")
        if not 72 <= self.ocr_dpi <= 600 or self.ocr_timeout_s <= 0 or self.ocr_max_pages < 0:
            raise ValueError("need 72 <= ocr_dpi <= 600, ocr_timeout_s > 0, ocr_max_pages >= 0")
        if not 0 <= self.ocr_quality_threshold <= 1 or not 0 <= self.ocr_quality_margin <= 1:
            raise ValueError("ocr_quality_threshold and ocr_quality_margin must be between 0 and 1")
        if not 1 <= self.search_default_top_k <= self.search_max_top_k <= self.search_max_candidates:
            raise ValueError("need 1 <= search_default_top_k <= search_max_top_k <= search_max_candidates")
        if self.search_rrf_k < 1 or self.search_max_query_chars < 1:
            raise ValueError("search_rrf_k and search_max_query_chars must be >= 1")
        if not 1 <= self.search_rerank_candidates <= self.search_max_candidates:
            raise ValueError("search_rerank_candidates must be between 1 and search_max_candidates")
        if not 0.1 <= self.search_vector_weight <= 10:
            raise ValueError("search_vector_weight must be between 0.1 and 10")
        if not 1 <= self.api_pool_min <= self.api_pool_max:
            raise ValueError("need 1 <= api_pool_min <= api_pool_max")
        if self.api_embedding_threads < 1 or not 1 <= self.api_port <= 65535:
            raise ValueError("invalid api_embedding_threads or api_port")
        if self.upload_max_size_mb > self.max_file_size_mb:
            raise ValueError("upload_max_size_mb must be <= max_file_size_mb (larger files would be registered as too_large)")
        for origin in self.cors_origins:
            if not origin.startswith(("http://", "https://")) or origin.endswith("/"):
                raise ValueError(f"api_cors_origins entry {origin!r} must look like http://host:port (no trailing slash)")
        if self.api_port in FORBIDDEN_DB_PORTS or self.api_port == self.db_port:
            raise ValueError(f"api_port {self.api_port} collides with a PostgreSQL port")
        if self.local_only and not _is_loopback(self.api_host):
            raise ValueError(f"api_host {self.api_host!r} is not loopback; local_only allows 127.0.0.1/localhost/::1")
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

    @property
    def uploads_dir(self) -> Path:
        """Browser uploads land here (B11) before registration; git-ignored like all of data/."""
        return self.data_dir / "uploads"

    @property
    def upload_max_size_bytes(self) -> int:
        return self.upload_max_size_mb * 1024 * 1024

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.api_cors_origins.split(",") if o.strip()]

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
