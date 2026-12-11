"""Settings read from environment variables (prefix DOCINTEL_) or a .env file (AD-08)."""

from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOCINTEL_", env_file=".env", extra="ignore")

    # Isolated PostgreSQL + pgvector on 5435 (AD-07). Dev-only default credentials.
    database_url: str = "postgresql://docintel:change-me@localhost:5435/docintel"
    data_dir: Path = Path("data")

    chunk_size: int = 1000
    chunk_overlap: int = 150
    ocr_min_chars: int = 20
    max_file_size_mb: int = 200

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_batch_size: int = 64
    model_cache_dir: Path = Path("models")
    # Instruction prefix recommended by the bge model card for retrieval queries
    # (applied to queries only, never to document chunks). Empty string disables it.
    query_prefix: str = "Represent this sentence for searching relevant passages: "

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        if self.chunk_size <= 0:
            raise ValueError("chunk_size must be > 0")
        if not 0 <= self.chunk_overlap < self.chunk_size:
            raise ValueError("chunk_overlap must be >= 0 and < chunk_size")
        if self.embedding_batch_size <= 0:
            raise ValueError("embedding_batch_size must be > 0")
        return self

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
