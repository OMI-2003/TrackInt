"""Text extraction from attachments (flowchart: "Extract text if needed: speech-to-text or OCR").

Implemented: plain-text documents; OCR for photos and scanned-page images (Tesseract, approved
16 Nov 2026, on when OCR_ENABLED=true); PDF (text layer, or OCR of scanned JPEG pages) and Word
.docx (documents.py); speech-to-text for voice notes and the sound of videos (speech.py, on
when STT_ENABLED=true). What photos and video pictures SHOW is recognised by the picture
model (extraction/pictures.py, 15 Dec 2026), not here.
Disabled extractors return status="not_configured" so moderators know to inspect the original.
"""

from pathlib import Path

from cheqworld.config import Settings
from cheqworld.core.enums import ReportType
from cheqworld.extraction.documents import extract_docx, extract_pdf
from cheqworld.extraction.ocr import OCR_SUFFIXES, ocr_image
from cheqworld.extraction.speech import transcribe
from cheqworld.schemas.records import ExtractionResult, MediaRef
from cheqworld.storage.local import resolve_media_path

MAX_EXTRACTED_CHARS = 100_000

_NOT_CONFIGURED = {
    ReportType.PHOTO: "OCR is switched off (OCR_ENABLED=false).",
    ReportType.VOICE: "Speech-to-text is switched off (STT_ENABLED=false).",
    ReportType.VIDEO: "Speech-to-text for video sound is switched off (STT_ENABLED=false).",
}


def extract_text(media: MediaRef, media_root: Path,
                 settings: Settings | None = None) -> ExtractionResult:
    suffix = Path(media.stored_path).suffix.lower()
    is_image = suffix in OCR_SUFFIXES or suffix == ".heic"
    if settings is not None and settings.ocr_enabled and is_image and media.kind in {
            ReportType.PHOTO, ReportType.DOCUMENT}:
        return ocr_image(resolve_media_path(media_root, media.stored_path), settings)

    if media.kind == ReportType.DOCUMENT:
        if suffix == ".txt":
            try:
                raw = resolve_media_path(media_root, media.stored_path).read_bytes()
                text = raw.decode("utf-8", errors="replace")[:MAX_EXTRACTED_CHARS]
                return ExtractionResult(status="ok", method="plain_text", text=text,
                                        confidence=1.0)
            except OSError as exc:
                return ExtractionResult(status="failed", method="plain_text", message=str(exc))
        if suffix in {".pdf", ".docx"}:
            path = resolve_media_path(media_root, media.stored_path)
            if suffix == ".docx":
                return extract_docx(path)
            return extract_pdf(path, settings or Settings(_env_file=None))
        return ExtractionResult(status="not_configured",
                                message="OCR for scanned documents not configured.")

    if (settings is not None and settings.stt_enabled
            and media.kind in {ReportType.VOICE, ReportType.VIDEO}):
        return transcribe(resolve_media_path(media_root, media.stored_path), settings)

    message = _NOT_CONFIGURED.get(media.kind)
    if message:
        return ExtractionResult(status="not_configured", message=message)
    return ExtractionResult(status="unsupported", message=f"No extractor for {media.kind}.")
