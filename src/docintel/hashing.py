"""SHA-256 content fingerprints, used for duplicate detection (AD-13)."""

import hashlib
from pathlib import Path

_BLOCK = 1024 * 1024  # read 1 MB at a time so large PDFs never sit fully in memory


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(_BLOCK):
            h.update(block)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
