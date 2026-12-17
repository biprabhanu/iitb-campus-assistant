"""OCR for scanned PDFs (roadmap C2): parsing, indexing, search hits, evidence, settings."""

from __future__ import annotations

import pymupdf
import pytest

from campuspilot import config
from campuspilot.ingestion import db, ocr, pipeline
from campuspilot.ingestion.fetcher import FetchResult
from campuspilot.ingestion.ocr import (
    SCAN_NOTE,
    OcrError,
    clean_ocr_text,
    default_ocr,
    is_scan_parser,
    tesseract_ocr,
)
from campuspilot.ingestion.parsing import parse_pdf
from campuspilot.ingestion.pipeline import reindex, store_document
from campuspilot.retrieval.tools import search_campus_docs
from campuspilot.schemas.tools import SearchCampusDocsInput
from campuspilot.tools.evidence import EvidenceStore, from_search
from tests.data_helpers import add_pdf, add_source, make_pdf, make_source

SCANNED_TEXT = "Guests must register at the security desk"


def make_scanned_pdf(pages: list[str]) -> bytes:
    """A PDF whose pages are images of text only (no text layer), like a scan."""
    src = pymupdf.open()
    out = pymupdf.open()
    for text in pages:
        page = src.new_page()
        page.insert_text((72, 120), text, fontsize=22)
        pix = page.get_pixmap(dpi=150)
        out.new_page().insert_image(page.rect, pixmap=pix)
    data = out.tobytes()
    src.close()
    out.close()
    return data


class FakeOcr:
    """Stands in for Tesseract: returns fixed text and counts calls."""

    def __init__(self, text: str = SCANNED_TEXT, fail: bool = False) -> None:
        self.text, self.fail, self.calls = text, fail, 0

    def __call__(self, png: bytes) -> str:
        self.calls += 1
        assert png[:8] == b"\x89PNG\r\n\x1a\n"  # the page is handed over as a PNG
        if self.fail:
            raise OcrError("boom")
        return self.text


def test_clean_ocr_text_fixes_bullets_form_feeds_and_blank_runs() -> None:
    raw = "Rules\n\n\n\ne Ragging is prohibited.\n¢ Guests must register.  \n\fend"
    assert clean_ocr_text(raw) == (
        "Rules\n\n• Ragging is prohibited.\n• Guests must register.\n\nend"
    )
    # A real lowercase word at the start of a line is not a bullet.
    assert clean_ocr_text("e mail is fine") == "e mail is fine"


def test_scanned_page_is_read_by_ocr_and_marked() -> None:
    fake = FakeOcr()
    doc = parse_pdf(make_scanned_pdf(["page one"]), "Hostel Rules", ocr=fake)
    assert fake.calls == 1
    assert doc.parser == "pymupdf+ocr" and is_scan_parser(doc.parser)
    assert [(s.page, s.text) for s in doc.sections] == [(1, SCANNED_TEXT)]


def test_pages_with_a_text_layer_are_never_ocrd() -> None:
    fake = FakeOcr()
    doc = parse_pdf(make_pdf(["Typed page text"]), "Typed", ocr=fake)
    assert fake.calls == 0 and doc.parser == "pymupdf"
    assert doc.sections[0].text == "Typed page text"


def test_blank_pages_are_not_sent_to_ocr() -> None:
    fake = FakeOcr()
    doc = parse_pdf(make_pdf([""]), "Blank", ocr=fake)
    assert fake.calls == 0 and doc.sections == [] and doc.parser == "pymupdf"


def test_without_ocr_a_scan_has_no_text_as_before() -> None:
    doc = parse_pdf(make_scanned_pdf(["page one"]), "Hostel Rules")
    assert doc.sections == [] and doc.parser == "pymupdf"


def test_ocr_failure_or_empty_result_skips_the_page() -> None:
    failed = parse_pdf(make_scanned_pdf(["a", "b"]), "X", ocr=FakeOcr(fail=True))
    empty = parse_pdf(make_scanned_pdf(["a"]), "X", ocr=FakeOcr(text="  "))
    for doc in (failed, empty):
        assert doc.sections == [] and doc.parser == "pymupdf"


def _index_scan(tmp_path, monkeypatch, fake: FakeOcr):
    monkeypatch.setattr(pipeline, "default_ocr", lambda: fake)
    conn = db.connect(create=True)
    src = make_source("SRC-HOSTEL-RULES", category="hostel", title="Hostel Rules")
    add_source(conn, src)
    url = "https://x.test/hostelrules.pdf"
    res = FetchResult(url, 200, make_scanned_pdf(["p1"]), "application/pdf", url)
    outcome = store_document(conn, src, res, tmp_path / "raw", title_hint="Hostel Rules")
    add_pdf(conn, src, "https://x.test/typed.pdf", ["Visitors and security desk timings"],
            tmp_path / "raw", title="Typed rules")  # fmt: skip
    conn.commit()
    return conn, outcome


def test_ocr_document_is_indexed_and_search_hits_say_from_scan(tmp_path, monkeypatch) -> None:
    conn, (outcome, _, n) = _index_scan(tmp_path, monkeypatch, FakeOcr())
    assert outcome == "indexed" and n >= 1
    parsers = [r[0] for r in conn.execute("SELECT parser FROM documents ORDER BY id")]
    assert parsers == ["pymupdf+ocr", "pymupdf"]
    conn.close()

    hits = search_campus_docs(SearchCampusDocsInput(query="security desk", k=5)).hits
    by_url = {h.url: h for h in hits}
    assert by_url["https://x.test/hostelrules.pdf"].from_scan is True
    assert by_url["https://x.test/hostelrules.pdf"].page == 1
    assert by_url["https://x.test/typed.pdf"].from_scan is False


def test_reindex_keeps_the_ocr_text_and_marker(tmp_path, monkeypatch) -> None:
    fake = FakeOcr()
    conn, _ = _index_scan(tmp_path, monkeypatch, fake)
    docs, chunks = reindex(conn, tmp_path / "raw")
    assert docs == 2 and chunks >= 2 and fake.calls == 2  # once at ingest, once at reindex
    row = conn.execute("SELECT parser FROM documents WHERE url LIKE '%hostelrules%'").fetchone()
    assert is_scan_parser(row[0])
    conn.close()


def test_evidence_and_source_card_carry_the_scan_note(tmp_path, monkeypatch) -> None:
    _index_scan(tmp_path, monkeypatch, FakeOcr())[0].close()
    output = search_campus_docs(SearchCampusDocsInput(query="security desk", k=5))
    store = EvidenceStore()
    items = store.add(from_search(output)[0])
    scan = next(e for e in items if e.url.endswith("hostelrules.pdf"))
    typed = next(e for e in items if e.url.endswith("typed.pdf"))
    assert f'note="{SCAN_NOTE}"' in scan.to_block()
    assert "note=" not in typed.to_block()
    sources = {s.url: s for s in store.sources()}
    assert sources["https://x.test/hostelrules.pdf"].from_scan is True
    assert sources["https://x.test/typed.pdf"].from_scan is False


def test_default_ocr_respects_the_setting_and_a_missing_binary(monkeypatch) -> None:
    monkeypatch.setattr(ocr, "tesseract_path", lambda: "/usr/bin/tesseract")
    assert default_ocr() is tesseract_ocr
    monkeypatch.setenv("CAMPUSPILOT_OCR", "false")
    config.get_settings.cache_clear()
    assert default_ocr() is None
    monkeypatch.delenv("CAMPUSPILOT_OCR")
    config.get_settings.cache_clear()
    monkeypatch.setattr(ocr, "tesseract_path", lambda: None)
    assert default_ocr() is None
    with pytest.raises(OcrError):
        tesseract_ocr(b"\x89PNG")


@pytest.mark.skipif(ocr.tesseract_path() is None, reason="tesseract is not installed")
def test_real_tesseract_reads_a_scanned_page() -> None:
    doc = parse_pdf(make_scanned_pdf([SCANNED_TEXT]), "Hostel Rules", ocr=tesseract_ocr)
    assert doc.parser == "pymupdf+ocr"
    text = doc.full_text.lower()
    assert "guests" in text and "security desk" in text
