import numpy as np
import pytest

from docintel.embeddings import FakeEmbedder


def cos(a, b):
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


@pytest.mark.model
def test_real_model_shape_and_identity(real_embedder):
    assert real_embedder.model_name == "BAAI/bge-small-en-v1.5"
    assert real_embedder.dimensions == 384
    assert real_embedder.is_real
    vecs = real_embedder.embed_documents(["first text", "second text", "third text"])
    assert vecs.shape == (3, 384)
    assert vecs.dtype == np.float32
    assert real_embedder.embed_documents([]).shape == (0, 384)


@pytest.mark.model
def test_real_model_captures_meaning(real_embedder):
    query = real_embedder.embed_query("What is the fine for delivering goods late?")
    related, unrelated = real_embedder.embed_documents(
        [
            "The supplier pays a penalty of 0.5% per day for late delivery.",
            "The office canteen serves vegetarian lunch on Fridays.",
        ]
    )
    assert cos(query, related) > cos(query, unrelated) + 0.1


def test_fake_embedder_is_deterministic_and_marked_fake():
    fake = FakeEmbedder(384)
    a = fake.embed_documents(["hello", "world"])
    b = fake.embed_documents(["hello", "world"])
    assert a.shape == (2, 384)
    assert np.array_equal(a, b)
    assert not fake.is_real
    assert fake.model_name.startswith("fake-")
    assert abs(np.linalg.norm(a[0]) - 1.0) < 1e-5
