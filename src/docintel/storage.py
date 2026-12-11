"""Original-PDF storage on local disk, keyed by SHA-256 (AD-23).

Layout: <root>/<sha[0:2]>/<sha>.pdf - the two-character fan-out keeps directories small
at 100k+ files. Writes go to a temp file and are renamed into place, so a crash never
leaves a half-written PDF under its final name. Content-addressed: storing the same
bytes twice is a no-op.
"""

import os
import shutil
import tempfile
from pathlib import Path
from typing import Protocol

from docintel.hashing import sha256_file


class DocumentStore(Protocol):
    def put(self, src: Path, sha256: str) -> Path: ...

    def path_for(self, sha256: str) -> Path: ...


class LocalFileStore:
    def __init__(self, root: str | Path) -> None:
        # Absolute, so the path stored in documents.storage_path does not depend on the
        # working directory of whichever process later reads it.
        self.root = Path(root).resolve()

    def path_for(self, sha256: str) -> Path:
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise ValueError("sha256 must be 64 lowercase hex characters")
        return self.root / sha256[:2] / f"{sha256}.pdf"

    def put(self, src: Path, sha256: str) -> Path:
        dest = self.path_for(sha256)
        if dest.is_file() and dest.stat().st_size == Path(src).stat().st_size:
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".incoming-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
                shutil.copyfileobj(inp, out, length=1024 * 1024)
            # The file may have changed between hashing and copying: verify.
            if sha256_file(tmp) != sha256:
                raise OSError(f"{src} changed while being stored (hash mismatch)")
            os.replace(tmp, dest)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return dest
