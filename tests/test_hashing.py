import hashlib

from docintel.hashing import sha256_bytes, sha256_file


def test_same_content_same_hash(tmp_path):
    a, b = tmp_path / "a.pdf", tmp_path / "copy_with_other_name.pdf"
    a.write_bytes(b"%PDF-1.7 identical bytes")
    b.write_bytes(b"%PDF-1.7 identical bytes")
    assert sha256_file(a) == sha256_file(b)


def test_one_byte_changes_hash(tmp_path):
    a, b = tmp_path / "a.pdf", tmp_path / "b.pdf"
    a.write_bytes(b"%PDF-1.7 content A")
    b.write_bytes(b"%PDF-1.7 content B")
    assert sha256_file(a) != sha256_file(b)


def test_matches_hashlib_on_file_larger_than_read_block(tmp_path):
    data = b"x" * (3 * 1024 * 1024 + 17)  # > 1 MB block size, not a multiple of it
    p = tmp_path / "big.bin"
    p.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    assert sha256_file(p) == expected
    assert sha256_bytes(data) == expected
    assert len(expected) == 64
