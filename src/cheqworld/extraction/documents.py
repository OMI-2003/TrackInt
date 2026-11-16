"""Text from PDF and Word (.docx) documents (approved by Omar 16 Nov 2026).

- PDF with a text layer: text read with pypdf (BSD-3).
- Scanned PDF (pages are pictures): the JPEG page images are read with the OCR (Tesseract)
  when OCR_ENABLED; other image formats inside PDFs are not read yet.
- Word .docx: paragraphs and table cells read with python-docx (MIT).

Uploaded files are untrusted: page/size limits apply, password-protected or broken files are
reported (never raised), and the original file is always kept for moderators.
"""

import logging
import re
import tempfile
import zipfile
from pathlib import Path

from cheqworld.config import Settings
from cheqworld.extraction.ocr import ocr_image
from cheqworld.schemas.records import ExtractionResult

MAX_PDF_PAGES = 50
MAX_OCR_IMAGES = 20
MAX_CHARS = 100_000
MAX_DOCX_UNPACKED = 100 * 1024 * 1024   # refuse "zip bombs" disguised as Word files
MIN_TEXT_CHARS = 20                     # less than this on all pages = probably scanned

logging.getLogger("pypdf").setLevel(logging.ERROR)  # font-encoding notes are not our errors

_LIGATURES = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
                            "\ufb04": "ffl"})
# Devanagari in PDFs is often stored in visual order: vowel signs split off by spaces, and the
# short "i" sign (ि) placed before its consonant. Fix the common cases; the original file is
# always available to moderators.
_SPACE_BEFORE_SIGN = re.compile(r"[ \t]+(?=[\u093A-\u094F\u0962\u0963\u0900-\u0903])")
_I_SIGN_FIRST = re.compile(r"\u093F([\u0915-\u0939\u0958-\u095F]\u093C?)")


def clean_pdf_text(text: str) -> str:
    text = text.translate(_LIGATURES)
    text = _SPACE_BEFORE_SIGN.sub("", text)
    text = _I_SIGN_FIRST.sub(lambda m: m.group(1) + "\u093F", text)
    return re.sub(r"[ \t]{2,}", " ", text)  # the reph (र् drawn above a letter) stays as is


def _jpeg_images(page) -> list[bytes]:
    """Raw JPEG streams of the images on a PDF page (no image library needed)."""
    out: list[bytes] = []
    resources = page.get("/Resources") or {}
    xobjects = resources.get("/XObject") or {}
    for ref in xobjects.values():
        obj = ref.get_object()
        if obj.get("/Subtype") != "/Image":
            continue
        filters = obj.get("/Filter")
        names = filters if isinstance(filters, list) else [filters]
        if "/DCTDecode" in [str(n) for n in names]:
            out.append(obj.get_data())
    return out


def _ocr_scanned(reader, settings: Settings) -> ExtractionResult:
    images = [img for page in reader.pages[:MAX_PDF_PAGES] for img in _jpeg_images(page)]
    if not images:
        return ExtractionResult(status="unsupported", method="pdf_ocr",
                                message="Scanned PDF without readable JPEG pages; a moderator "
                                        "checks the original.")
    texts, confidences, statuses = [], [], []
    with tempfile.TemporaryDirectory() as tmp:
        for i, data in enumerate(images[:MAX_OCR_IMAGES]):
            img = Path(tmp) / f"page-{i}.jpg"
            img.write_bytes(data)
            result = ocr_image(img, settings)
            statuses.append(result.status)
            if result.text:
                texts.append(result.text)
            if result.confidence is not None:
                confidences.append(result.confidence)
    if not texts:
        return ExtractionResult(status="failed", method="pdf_ocr",
                                message="OCR found no readable text in the scanned pages.")
    confidence = round(sum(confidences) / len(confidences), 3) if confidences else None
    low = confidence is not None and confidence < settings.ocr_min_confidence
    return ExtractionResult(
        status="low_confidence" if low else "ok", method="pdf_ocr",
        text="\n\n".join(texts)[:MAX_CHARS], confidence=confidence,
        message=f"Machine-read text from {len(texts)} scanned page image(s) "
                f"(OCR, {settings.ocr_languages}). Check it against the original.")


def extract_pdf(path: Path, settings: Settings) -> ExtractionResult:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            return ExtractionResult(status="failed", method="pdf_text",
                                    message="Password-protected PDF; a moderator checks the "
                                            "original.")
        pages = reader.pages[:MAX_PDF_PAGES]
        text = clean_pdf_text(
            "\n\n".join((p.extract_text() or "").strip() for p in pages).strip())
    except (PdfReadError, ValueError, KeyError, OSError) as exc:
        return ExtractionResult(status="failed", method="pdf_text",
                                message=f"Not a readable PDF ({exc.__class__.__name__}).")
    if len(text) >= MIN_TEXT_CHARS:
        more = len(reader.pages) - len(pages)
        note = f" Only the first {MAX_PDF_PAGES} pages were read." if more > 0 else ""
        return ExtractionResult(status="ok", method="pdf_text", text=text[:MAX_CHARS],
                                confidence=1.0,
                                message="Text read from the PDF's text layer." + note)
    if not settings.ocr_enabled:
        return ExtractionResult(status="not_configured", method="pdf_ocr",
                                message="Scanned PDF and OCR is switched off.")
    try:
        return _ocr_scanned(reader, settings)
    except Exception as exc:  # noqa: BLE001 - a broken file must not stop the worker
        return ExtractionResult(status="failed", method="pdf_ocr",
                                message=f"Could not read the scanned pages "
                                        f"({exc.__class__.__name__}).")


def extract_docx(path: Path) -> ExtractionResult:
    try:
        with zipfile.ZipFile(path) as zf:
            if sum(i.file_size for i in zf.infolist()) > MAX_DOCX_UNPACKED:
                return ExtractionResult(status="failed", method="docx_text",
                                        message="Word file unpacks to an unusual size; not read.")
        from docx import Document

        doc = Document(str(path))
        parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(dict.fromkeys(cells)))  # merged cells repeat
    except Exception as exc:  # noqa: BLE001 - bad zip, bad XML, not a Word file ...
        return ExtractionResult(status="failed", method="docx_text",
                                message=f"Not a readable Word file ({exc.__class__.__name__}).")
    text = "\n".join(parts).strip()
    if not text:
        return ExtractionResult(status="ok", method="docx_text", text="",
                                message="The Word file contains no text.")
    return ExtractionResult(status="ok", method="docx_text", text=text[:MAX_CHARS],
                            confidence=1.0, message="Text read from the Word file.")
