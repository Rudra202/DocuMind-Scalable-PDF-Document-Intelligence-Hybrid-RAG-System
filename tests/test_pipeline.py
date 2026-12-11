"""End-to-end without a database: PDF -> pages -> chunks -> real embeddings -> best match."""

import numpy as np
import pytest

from docintel.chunking import chunk_pages
from docintel.extraction import extract_pdf
from docintel.hashing import sha256_file


@pytest.mark.model
def test_extract_chunk_embed_and_find_right_page(multipage_pdf, real_embedder):
    doc_hash = sha256_file(multipage_pdf)
    doc = extract_pdf(multipage_pdf)
    chunks = chunk_pages(doc.pages, chunk_size=1000, overlap=150)
    vectors = real_embedder.embed_documents([c.text for c in chunks])

    assert len(doc_hash) == 64
    assert vectors.shape == (len(chunks), 384)

    query = real_embedder.embed_query("What is the penalty for late delivery?")
    scores = vectors @ query / (np.linalg.norm(vectors, axis=1) * np.linalg.norm(query))
    best = chunks[int(np.argmax(scores))]
    assert best.page_number == 2
    assert "Late delivery penalty" in best.text
