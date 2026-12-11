import pytest

from docintel.chunking import chunk_pages, split_text
from docintel.extraction import PageText

LONG_TEXT = " ".join(f"Sentence number {i} talks about invoices and contracts." for i in range(200))


def pages(*texts):
    return [PageText(page_number=i + 1, text=t, needs_ocr=False) for i, t in enumerate(texts)]


def test_chunks_respect_size_and_point_back_to_page_text():
    p = pages(LONG_TEXT)
    chunks = chunk_pages(p, chunk_size=300, overlap=50)
    assert len(chunks) > 1
    for c in chunks:
        assert 0 < len(c.text) <= 300
        assert p[0].text[c.char_start:c.char_end] == c.text


def test_consecutive_chunks_overlap():
    chunks = chunk_pages(pages(LONG_TEXT), chunk_size=300, overlap=50)
    for a, b in zip(chunks, chunks[1:]):
        assert b.char_start < a.char_end  # next chunk starts before previous one ends


def test_whole_text_is_covered():
    text = LONG_TEXT
    spans = list(split_text(text, 300, 50))
    covered = set()
    for s, e in spans:
        covered.update(range(s, e))
    non_space = {i for i, ch in enumerate(text) if not ch.isspace()}
    assert non_space <= covered


def test_chunks_never_cross_pages_and_keep_page_numbers():
    chunks = chunk_pages(pages("Page one text.", "", "Page three text."), chunk_size=1000, overlap=100)
    assert [(c.page_number, c.text) for c in chunks] == [(1, "Page one text."), (3, "Page three text.")]
    assert [c.chunk_index for c in chunks] == [0, 1]  # empty page produces no chunk


def test_prefers_sentence_boundaries():
    chunks = chunk_pages(pages(LONG_TEXT), chunk_size=300, overlap=50)
    assert all(c.text.endswith(".") for c in chunks[:-1])


def test_deterministic():
    a = chunk_pages(pages(LONG_TEXT, LONG_TEXT), 400, 80)
    b = chunk_pages(pages(LONG_TEXT, LONG_TEXT), 400, 80)
    assert a == b


def test_text_without_spaces_still_terminates():
    chunks = chunk_pages(pages("x" * 2500), chunk_size=1000, overlap=100)
    assert all(len(c.text) <= 1000 for c in chunks)
    assert chunks[-1].char_end == 2500


@pytest.mark.parametrize("size,overlap", [(0, 0), (100, 100), (100, -1)])
def test_invalid_parameters_rejected(size, overlap):
    with pytest.raises(ValueError):
        list(split_text("some text", size, overlap))
