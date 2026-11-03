"""Text extraction from attachments (flowchart: "Extract text if needed: speech-to-text or OCR").

Implemented now (standard library only): plain-text documents.
Disabled until approved: OCR (Tesseract), PDF/DOCX parsing (pypdf / python-docx),
speech-to-text (faster-whisper), video frame/audio sampling. Disabled extractors return
status="not_configured" so moderators know to inspect the original file.
"""

from pathlib import Path

from cheqworld.core.enums import ReportType
from cheqworld.schemas.records import ExtractionResult, MediaRef
from cheqworld.storage.local import resolve_media_path

MAX_EXTRACTED_CHARS = 100_000

_NOT_CONFIGURED = {
    ReportType.PHOTO: "OCR / image analysis not configured (Tesseract pending approval).",
    ReportType.VOICE: "Speech-to-text not configured (model pending approval).",
    ReportType.VIDEO: "Video frame / audio processing not configured (pending approval).",
}


def extract_text(media: MediaRef, media_root: Path) -> ExtractionResult:
    suffix = Path(media.stored_path).suffix.lower()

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
            return ExtractionResult(status="not_configured",
                                    message="PDF/DOCX parsing not configured (pending approval).")
        return ExtractionResult(status="not_configured",
                                message="OCR for scanned documents not configured.")

    message = _NOT_CONFIGURED.get(media.kind)
    if message:
        return ExtractionResult(status="not_configured", message=message)
    return ExtractionResult(status="unsupported", message=f"No extractor for {media.kind}.")
