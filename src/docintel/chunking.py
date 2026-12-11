"""Split page text into overlapping chunks that remember their page.

Design choice: a chunk never crosses a page boundary, so every search result
can cite exactly one page number.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from docintel.extraction import PageText

# Preferred places to cut, best first: paragraph, line, sentence, word.
_SEPARATORS = ("\n\n", "\n", ". ", " ")


@dataclass(frozen=True)
class Chunk:
    chunk_index: int  # position within the whole document, 0-based
    page_number: int
    text: str
    char_start: int  # offsets into that page's text: page.text[char_start:char_end] == text
    char_end: int


def split_text(text: str, chunk_size: int, overlap: int) -> Iterator[tuple[int, int]]:
    """Yield (start, end) spans of at most chunk_size characters, overlapping by ~overlap."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be > 0")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must be >= 0 and < chunk_size")

    n = len(text)
    start = 0
    while start < n:
        end = min(start + chunk_size, n)
        if end < n:
            # Cut at a natural boundary in the second half of the window, if there is one.
            lower = start + chunk_size // 2
            for sep in _SEPARATORS:
                idx = text.rfind(sep, lower, end)
                if idx != -1:
                    end = idx + len(sep)
                    break

        piece = text[start:end]
        s = start + (len(piece) - len(piece.lstrip()))
        e = end - (len(piece) - len(piece.rstrip()))
        if s < e:
            yield s, e
        if end >= n:
            break

        next_start = end - overlap
        if next_start <= start:  # always move forward
            next_start = end
        # Don't start the next chunk in the middle of a word.
        while next_start < end and not text[next_start - 1].isspace():
            next_start += 1
        start = next_start


def chunk_pages(pages: Iterable[PageText], chunk_size: int, overlap: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for page in pages:
        for s, e in split_text(page.text, chunk_size, overlap):
            chunks.append(
                Chunk(
                    chunk_index=len(chunks),
                    page_number=page.page_number,
                    text=page.text[s:e],
                    char_start=s,
                    char_end=e,
                )
            )
    return chunks
