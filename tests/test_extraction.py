import pytest

from docintel.extraction import PDFValidationError, extract_pdf, normalize_text, validate_pdf


def test_text_lands_on_the_correct_page(multipage_pdf):
    doc = extract_pdf(multipage_pdf)
    assert doc.page_count == 3
    assert [p.page_number for p in doc.pages] == [1, 2, 3]
    assert "Supplier X" in doc.pages[0].text
    assert "0.5% of order value per day" in doc.pages[1].text
    assert "Late delivery" not in doc.pages[0].text
    assert "laws of England" in doc.pages[2].text


def test_metadata_is_extracted(multipage_pdf):
    doc = extract_pdf(multipage_pdf)
    assert doc.metadata.get("Title") == "Supply Agreement"
    assert doc.metadata.get("Author") == "Legal Team"


def test_blank_page_is_flagged_for_ocr(pdf_with_blank_page):
    doc = extract_pdf(pdf_with_blank_page, ocr_min_chars=20)
    assert doc.page_count == 3
    assert doc.ocr_page_numbers == [2]
    assert doc.pages[1].text == ""
    assert not doc.pages[0].needs_ocr


@pytest.mark.parametrize("fixture_name", ["corrupt_pdf", "not_a_pdf", "empty_file"])
def test_invalid_files_are_rejected(request, fixture_name):
    with pytest.raises(PDFValidationError):
        extract_pdf(request.getfixturevalue(fixture_name))


def test_missing_file_is_rejected(tmp_path):
    with pytest.raises(PDFValidationError, match="not found"):
        validate_pdf(tmp_path / "does_not_exist.pdf")


def test_size_limit_is_enforced(multipage_pdf):
    with pytest.raises(PDFValidationError, match="limit"):
        validate_pdf(multipage_pdf, max_bytes=100)


def test_normalize_text_removes_nul_and_messy_whitespace():
    raw = "Hello\x00   world\r\n\r\n\r\n\r\nNext\t\tline   "
    assert normalize_text(raw) == "Hello world\n\nNext line"


def test_normalize_text_rejoins_words_split_by_soft_hyphen_markers():
    # pdfium returns U+FFFE where a word was hyphenated at a line end (seen in real arXiv/NIST PDFs)
    assert normalize_text("language representa\ufffetion model") == "language representation model"
    assert normalize_text("pre\ufffe\r\ntrain deep") == "pretrain deep"
    assert normalize_text("re\u00ad\n  sult") == "result"
    assert normalize_text("a real hyphen-\nbreak stays") == "a real hyphen-\nbreak stays"
