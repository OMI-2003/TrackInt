"""OCR with Tesseract (Apache 2.0): reads printed text in photos and scanned pages.

Runs the `tesseract` program (installed with Homebrew) with the official tessdata_best
language files for Hindi and English (Local-Tools/models/tessdata). Nothing is downloaded here.

The result is machine-read text: it is labelled as such, kept next to the original image (which
is never changed) and only adds to the text the rules look at. Text read with low confidence is
shown to moderators but not used by the rules.
"""

import csv
import io
import os
import subprocess
from pathlib import Path

from cheqworld.config import Settings
from cheqworld.schemas.records import ExtractionResult

METHOD = "ocr_tesseract"
# Formats Tesseract (Leptonica) reads directly. HEIC is not among them.
OCR_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
MAX_CHARS = 100_000


def _words_to_text(tsv: str) -> tuple[str, float | None]:
    """Tesseract TSV -> text (one line per detected line) and mean word confidence 0..1."""
    lines: dict[tuple[str, str, str], list[str]] = {}
    confs: list[float] = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        word = (row.get("text") or "").strip()
        try:
            conf = float(row.get("conf") or -1)
        except ValueError:
            continue
        if row.get("level") != "5" or not word or conf < 0:
            continue
        lines.setdefault((row["block_num"], row["par_num"], row["line_num"]), []).append(word)
        confs.append(conf)
    text = "\n".join(" ".join(words) for words in lines.values())
    return text[:MAX_CHARS], (sum(confs) / len(confs) / 100 if confs else None)


def ocr_image(path: Path, settings: Settings) -> ExtractionResult:
    if path.suffix.lower() == ".heic":
        # iPhone photos (15 Dec 2026): Tesseract cannot read HEIC, so it reads a PNG copy made
        # in a temporary folder; the original file is never changed.
        import tempfile

        try:
            from PIL import Image

            from cheqworld.extraction.pictures import open_heic_too

            open_heic_too()
            with tempfile.TemporaryDirectory() as tmp, Image.open(path) as im:
                png = Path(tmp) / "photo.png"
                im.convert("RGB").save(png)
                return ocr_image(png, settings)
        except Exception as exc:  # noqa: BLE001 - an odd file must never stop the report
            return ExtractionResult(status="failed", method=METHOD,
                                    message="Could not read the .heic photo "
                                            f"({exc.__class__.__name__}).")
    if path.suffix.lower() not in OCR_SUFFIXES:
        return ExtractionResult(status="unsupported", method=METHOD,
                                message=f"OCR cannot read {path.suffix} files yet; a moderator "
                                        "checks the original.")
    cmd = [settings.tesseract_cmd, str(path), "stdout", "-l", settings.ocr_languages,
           "--tessdata-dir", str(settings.tessdata_path),
           "-c", "tessedit_create_tsv=1"]  # TSV output (word confidences), no config file needed
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=settings.ocr_timeout_s,
                              env={**os.environ, "OMP_THREAD_LIMIT": "2"}, check=False)
    except FileNotFoundError:
        return ExtractionResult(status="failed", method=METHOD,
                                message="Tesseract is not installed on this machine.")
    except subprocess.TimeoutExpired:
        return ExtractionResult(status="failed", method=METHOD,
                                message=f"OCR took longer than {settings.ocr_timeout_s:.0f} s.")
    if done.returncode != 0:
        first = (done.stderr.strip().splitlines() or ["unknown error"])[-1][:200]
        return ExtractionResult(status="failed", method=METHOD, message=f"OCR failed: {first}")

    text, confidence = _words_to_text(done.stdout)
    if not text:
        return ExtractionResult(status="ok", method=METHOD, text="", confidence=None,
                                message="No readable text found in the image.")
    if confidence is not None and confidence < settings.ocr_min_confidence:
        return ExtractionResult(status="low_confidence", method=METHOD, text=text,
                                confidence=round(confidence, 3),
                                message="Machine-read text with low confidence: shown to "
                                        "moderators, not used by the rules.")
    return ExtractionResult(status="ok", method=METHOD, text=text,
                            confidence=round(confidence, 3) if confidence is not None else None,
                            message=f"Machine-read text (OCR, {settings.ocr_languages}). "
                                    "Check it against the original image.")
