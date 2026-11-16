"""PDF and Word text extraction (pypdf, python-docx; scanned PDFs through OCR).

tests/fixtures/ocr/notice_text.pdf was made with macOS CoreText (English + Hindi lines) and
notice_scanned.pdf wraps the rendered Hindi notice as a JPEG page; both are made-up notices.
"""

import io
import shutil
import zipfile
from pathlib import Path

import pytest
from apiutil import MOD, drain_worker, event_id_for
from docx import Document
from fastapi.testclient import TestClient

from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.extraction.documents import clean_pdf_text, extract_docx, extract_pdf
from cheqworld.main import create_app

FIX = PROJECT_ROOT / "tests" / "fixtures" / "ocr"
needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None,
                                     reason="Tesseract is not installed")


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def test_pdf_text_layer_is_read_and_hindi_cleaned():
    result = extract_pdf(FIX / "notice_text.pdf", settings())
    assert (result.status, result.method) == ("ok", "pdf_text")
    assert "Badrinath highway closed near Joshimath due to landslide." in result.text
    assert "District Disaster Management Office" in result.text      # "ﬁ" ligature fixed
    assert "जिला" in result.text and "भूस्खलन" in result.text          # Hindi usable


def test_hindi_pdf_cleanup_rules():
    assert clean_pdf_text("जोशीमठ क े  पास") == "जोशीमठ के पास"
    assert clean_pdf_text("िजला") == "जिला"
    assert clean_pdf_text("Ofﬁce") == "Office"


@needs_tesseract
def test_scanned_pdf_goes_through_ocr():
    result = extract_pdf(FIX / "notice_scanned.pdf", settings(ocr_enabled=True))
    assert (result.status, result.method) == ("ok", "pdf_ocr")
    assert "जोशीमठ के पास भूस्खलन" in result.text and result.confidence > 0.85


def test_scanned_pdf_with_ocr_off_says_so():
    result = extract_pdf(FIX / "notice_scanned.pdf", settings(ocr_enabled=False))
    assert result.status == "not_configured"


def test_broken_pdf_is_reported_not_raised(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4\nnot really a pdf")
    assert extract_pdf(bad, settings()).status == "failed"


def word_file(path: Path) -> Path:
    doc = Document()
    doc.add_paragraph("Notice: road to Auli closed due to snowfall.")
    doc.add_paragraph("औली मार्ग बर्फबारी के कारण बंद।")
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "District"
    table.rows[0].cells[1].text = "Chamoli"
    doc.save(str(path))
    return path


def test_word_paragraphs_and_tables_are_read(tmp_path):
    result = extract_docx(word_file(tmp_path / "n.docx"))
    assert result.status == "ok" and result.method == "docx_text"
    assert result.text.splitlines() == ["Notice: road to Auli closed due to snowfall.",
                                        "औली मार्ग बर्फबारी के कारण बंद।", "District | Chamoli"]


def test_zip_bomb_and_non_word_files_are_refused(tmp_path):
    bomb = tmp_path / "bomb.docx"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"\0" * (101 * 1024 * 1024))
    assert "unusual size" in extract_docx(bomb).message
    fake = tmp_path / "fake.docx"
    fake.write_bytes(b"PK\x03\x04 not a real zip")
    assert extract_docx(fake).status == "failed"


def test_word_report_text_reaches_the_rules(settings_db):
    s = settings_db
    buf = io.BytesIO()
    doc = Document()
    doc.add_paragraph("Landslide near Gaurikund, Kedarnath route closed.")
    doc.save(buf)
    with TestClient(create_app(s)) as client:
        rid = client.post("/v1/reports", data={"report_type": "document"},
                          files={"file": ("notice.docx", buf.getvalue(),
                                          "application/vnd.openxmlformats-officedocument."
                                          "wordprocessingml.document")}).json()["report_id"]
        drain_worker(s)
        event = client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()["event"]
    assert "Gaurikund" in event["text"]["analysis_text"]
    assert {"landslide", "road_blockage"} <= {c["label"] for c in event["categories"]}


@pytest.fixture
def settings_db(settings):
    return settings
