"""Text-quality score for extracted page text (B8): flags garbled text layers for OCR.

score = share of a page's alphabetic words (>= 3 letters) that are whole words in the local
embedding model's WordPiece vocabulary (its tokenizer.json, already on disk; nothing downloaded).
Clean English prose scores ~0.9; garbled archive OCR ("TABLESOFIIYI?ERGEOMETRIC") scores ~0.2.
Pages with fewer than MIN_WORDS words are not judged (None): tables of numbers, title pages.
"""

import json
import re
from functools import lru_cache
from pathlib import Path

MIN_WORDS = 10
_ALPHA = re.compile(r"[A-Za-z]{3,}")


@lru_cache(maxsize=8)
def load_vocabulary(model_cache_dir: str, model_name: str = "") -> frozenset[str] | None:
    """Whole words (letters only, >= 3) of the embedding model's tokenizer.json, or None.

    The cache may hold several models (e.g. a reranker), so the tokenizer whose path contains the
    model's short name (e.g. 'bge-small-en-v1.5') is preferred; otherwise the first one found."""
    root = Path(model_cache_dir)
    toks = sorted(root.rglob("tokenizer.json")) if root.exists() else []
    if not toks:
        return None
    short = model_name.rsplit("/", 1)[-1].lower()
    tok = next((t for t in toks if short and short in str(t).lower()), toks[0])
    try:
        vocab = json.loads(tok.read_text(encoding="utf-8"))["model"]["vocab"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    words = frozenset(w for w in vocab if isinstance(w, str) and w.isalpha() and len(w) >= 3)
    return words or None


def text_quality(text: str, vocabulary: frozenset[str]) -> float | None:
    words = _ALPHA.findall(text)
    if len(words) < MIN_WORDS:
        return None
    return sum(w.lower() in vocabulary for w in words) / len(words)
