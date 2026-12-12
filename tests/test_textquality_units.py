"""B8: text-quality score and the quality-based OCR fallback (pure functions, no database)."""

import json

import pytest

from docintel.config import Settings
from docintel.extraction import PageText
from docintel.ocr import OcrPageResult
from docintel.processing import PagePlan, apply_quality_ocr, low_quality_pages
from docintel.textquality import load_vocabulary, text_quality

VOCAB = frozenset("the report presents tables functions for use compressible flow theory pressure ratio "
                  "specific heats taken values mach number".split())
CLEAN = "The report presents tables of functions for use in compressible flow theory and the pressure ratio."
GARBLED = "TABLESOFIIYI ERGEOMETRIC FUNCTIONSFORUSEIN COMPRESSIBLEFLOWTHEORY ByVeraHuckel LangleyAeronautical " \
          "Lalmatory LangleyField Washington Octoberxyz cmiCn abcdef"


def test_text_quality_separates_clean_and_garbled_text():
    assert text_quality(CLEAN, VOCAB) > 0.6
    assert text_quality(GARBLED, VOCAB) < 0.2
    assert text_quality("0.5 1.2 3.4 AES 128", VOCAB) is None  # too few words to judge


def test_load_vocabulary_reads_tokenizer_and_handles_missing(tmp_path):
    assert load_vocabulary(str(tmp_path / "nothing")) is None
    d = tmp_path / "m" / "snap"
    d.mkdir(parents=True)
    (d / "tokenizer.json").write_text(json.dumps({"model": {"vocab": {"the": 1, "##ing": 2, "ab": 3, "flow": 4, "x1y": 5}}}))
    assert load_vocabulary(str(tmp_path / "m")) == frozenset({"the", "flow"})


def test_load_vocabulary_prefers_the_embedding_models_tokenizer(tmp_path):
    for name, words in (("models--Aaa--reranker", {"alpha": 1, "beta": 2}), ("models--Q--bge-small-en-v1.5-onnx", {"flow": 1})):
        d = tmp_path / name / "snap"
        d.mkdir(parents=True)
        (d / "tokenizer.json").write_text(json.dumps({"model": {"vocab": words}}))
    assert load_vocabulary(str(tmp_path), "BAAI/bge-small-en-v1.5") == frozenset({"flow"})


def _page(n, text):
    return PageText(n, text, needs_ocr=len(text) < 20)


def test_low_quality_pages_flags_only_judgeable_low_scoring_text_pages():
    pages = [_page(1, CLEAN), _page(2, GARBLED), _page(3, ""), _page(4, "1 2 3 4 5 6 7 8 9 10 11 12")]
    low = low_quality_pages(pages, 0.6, VOCAB)
    assert list(low) == [2]  # empty page 3 is regular OCR; page 4 has no words to judge
    assert low_quality_pages(pages, 0.0, VOCAB) == {}  # disabled
    assert low_quality_pages(pages, 0.6, None) == {}  # no vocabulary -> feature off


def _plans(pages):
    return [PagePlan(p, "extracted", {}) for p in pages]


def test_apply_quality_ocr_replaces_only_when_clearly_better():
    pages = [_page(1, CLEAN), _page(2, GARBLED)]
    plans = _plans(pages)
    low = low_quality_pages(pages, 0.6, VOCAB)
    ocr = [OcrPageResult(2, CLEAN, 1.0, 300)]
    assert apply_quality_ocr(plans, low, ocr, VOCAB, 0.1) == 1
    assert plans[1].status == "ocr_completed" and plans[1].page.text == CLEAN
    assert plans[1].metadata["ocr"]["replaced"] is True and plans[1].page.needs_ocr is False
    assert plans[0].status == "extracted" and plans[0].page.text == CLEAN  # untouched


def test_apply_quality_ocr_keeps_text_when_ocr_is_not_better_or_fails():
    pages = [_page(2, GARBLED)]
    for ocr, why in ([OcrPageResult(2, GARBLED + " more", 1.0, 300)], "ocr not better"), \
                    ([OcrPageResult(2, "", 1.0, 300, error="timeout")], "ocr error: timeout"), \
                    (None, "ocr not run"):
        plans = _plans(pages)
        assert apply_quality_ocr(plans, low_quality_pages(pages, 0.6, VOCAB), ocr, VOCAB, 0.1) == 0
        assert plans[0].page.text == GARBLED and plans[0].status == "extracted"
        assert plans[0].metadata["ocr_quality_check"]["kept"] == why


def test_quality_ocr_settings_defaults_and_bounds():
    s = Settings(_env_file=None)
    assert s.ocr_quality_threshold == 0.6 and s.ocr_quality_margin == 0.1
    for bad in ({"ocr_quality_threshold": 1.5}, {"ocr_quality_margin": -0.1}):
        with pytest.raises(ValueError):
            Settings(_env_file=None, **bad)
