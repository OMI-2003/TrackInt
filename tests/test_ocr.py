"""OCR (Tesseract): TSV parsing, failure handling, real Hindi/English notices, full report flow.

The two images in tests/fixtures/ocr were rendered on 16 Nov 2026 from known sentences (made-up
notices, not real ones), so the expected text is exact.
"""

import shutil
import subprocess
from pathlib import Path

import pytest
from apiutil import MOD, drain_worker, event_id_for
from fastapi.testclient import TestClient

from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.core.enums import ReportType
from cheqworld.extraction import ocr
from cheqworld.extraction.extractors import extract_text
from cheqworld.main import create_app
from cheqworld.schemas.records import MediaRef

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "ocr"
HINDI = "सूचना: जोशीमठ के पास भूस्खलन के कारण बद्रीनाथ राजमार्ग बंद है। यात्री सावधान रहें।"
ENGLISH = ("NOTICE: Road closed near Joshimath due to landslide. Badrinath highway blocked "
           "until further orders.")
HEADER = "\t".join(["level", "page_num", "block_num", "par_num", "line_num", "word_num", "left",
                    "top", "width", "height", "conf", "text"])
needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None,
                                     reason="Tesseract is not installed")


def tsv(*words: tuple[str, str, float]) -> str:
    """(line_num, word, conf) -> Tesseract TSV with a page row that must be ignored."""
    rows = [HEADER, "1\t1\t0\t0\t0\t0\t0\t0\t100\t100\t-1\t"]
    rows += [f"5\t1\t1\t1\t{line}\t{i}\t0\t0\t10\t10\t{conf}\t{word}"
             for i, (line, word, conf) in enumerate(words)]
    return "\n".join(rows) + "\n"


def ocr_settings(**changes) -> Settings:
    return Settings(_env_file=None, ocr_enabled=True, **changes)


def fake_run(stdout="", returncode=0, stderr="", exc=None):
    def run(*args, **kwargs):
        if exc:
            raise exc
        return subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr=stderr)
    return run


def test_tsv_words_become_lines_with_mean_confidence():
    text, conf = ocr._words_to_text(tsv(("1", "Road", 90), ("1", "closed", 80),
                                        ("2", "Joshimath", 70), ("2", " ", 95)))
    assert text == "Road closed\nJoshimath"
    assert conf == pytest.approx(0.8)
    assert ocr._words_to_text(HEADER + "\n") == ("", None)


def test_low_confidence_text_is_kept_for_moderators_only(monkeypatch, tmp_path):
    img = tmp_path / "x.png"
    img.write_bytes(b"\x89PNG")
    monkeypatch.setattr(ocr.subprocess, "run", fake_run(tsv(("1", "R0ad", 30), ("1", "c1", 40))))
    result = ocr.ocr_image(img, ocr_settings())
    assert result.status == "low_confidence" and result.text == "R0ad c1"
    assert "not used by the rules" in result.message


@pytest.mark.parametrize("run, expected", [
    (fake_run(exc=FileNotFoundError()), "not installed"),
    (fake_run(exc=subprocess.TimeoutExpired("tesseract", 60)), "longer than 60 s"),
    (fake_run(returncode=1, stderr="Error, could not read image\n"), "could not read image"),
])
def test_ocr_problems_are_reported_not_raised(monkeypatch, tmp_path, run, expected):
    img = tmp_path / "x.jpg"
    img.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(ocr.subprocess, "run", run)
    result = ocr.ocr_image(img, ocr_settings())
    assert result.status == "failed" and expected in result.message


def test_heic_and_switched_off_ocr(tmp_path):
    heic = MediaRef(kind=ReportType.PHOTO, stored_path="a.heic", sha256="0" * 64, size_bytes=1)
    (tmp_path / "a.heic").write_bytes(b"x")
    # 15 Dec 2026: .heic photos are read (tests/test_media_fixes.py); a broken one is "failed"
    result = extract_text(heic, tmp_path, ocr_settings())
    assert result.status == "failed" and ".heic" in result.message
    jpg = heic.model_copy(update={"stored_path": "a.jpg"})
    assert extract_text(jpg, tmp_path, Settings(_env_file=None, ocr_enabled=False)).status \
        == "not_configured"


@needs_tesseract
@pytest.mark.parametrize("name, expected", [("hindi.png", HINDI), ("english.png", ENGLISH)])
def test_real_notices_are_read_exactly(name, expected):
    result = ocr.ocr_image(FIXTURES / name, ocr_settings())
    assert result.status == "ok", result.message
    assert " ".join(result.text.split()) == expected
    assert result.confidence > 0.85 and result.method == "ocr_tesseract"


@needs_tesseract
def test_photo_report_text_reaches_the_rules(settings):
    s = settings.model_copy(update={"ocr_enabled": True})
    with TestClient(create_app(s)) as client:
        rid = client.post("/v1/reports", data={"report_type": "photo"},
                          files={"file": ("notice.png", Path(FIXTURES / "hindi.png").read_bytes(),
                                          "image/png")}).json()["report_id"]
        drain_worker(s)
        detail = client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()
    event, raw = detail["event"], detail["raw_item"]
    [media] = raw["media"]
    assert media["extraction"]["status"] == "ok"
    assert "भूस्खलन" in event["text"]["analysis_text"]          # OCR text was analysed
    assert "landslide" in {c["label"] for c in event["categories"]}
    assert event["review"]["required"] is True                  # still a community report
