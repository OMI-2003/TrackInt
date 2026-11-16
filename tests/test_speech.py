"""Speech-to-text (Whisper large-v3-turbo) for voice notes and video sound.

Fixtures were spoken by the macOS voices Lekha (Hindi) and Rishi (Indian English) on
16 Nov 2026 from made-up reports; real phone recordings are noisier.
"""

from types import SimpleNamespace

import pytest
from apiutil import MOD, drain_worker, event_id_for
from fastapi.testclient import TestClient

from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.core.enums import ReportType
from cheqworld.extraction import speech
from cheqworld.extraction.extractors import extract_text
from cheqworld.main import create_app
from cheqworld.schemas.records import MediaRef

VOICE = PROJECT_ROOT / "tests" / "fixtures" / "voice"
needs_model = pytest.mark.skipif(
    not (Settings(_env_file=None).stt_model_path / "model.bin").exists(),
    reason="speech model not downloaded")


def stt(**kw) -> Settings:
    return Settings(_env_file=None, stt_enabled=True, **kw)


@needs_model
def test_hindi_voice_note():
    result = speech.transcribe(VOICE / "hindi_landslide.m4a", stt())
    assert result.status == "ok" and result.method == "stt_whisper"
    assert "भूस्खलन" in result.text and "राजमार्ग" in result.text   # landslide, highway
    assert "Hindi" in result.message and result.confidence > 0.7


@needs_model
def test_english_voice_note():
    result = speech.transcribe(VOICE / "english_landslide.m4a", stt())
    assert result.status == "ok" and "English" in result.message
    for word in ("Landslide", "Joshimath", "Badrinath", "blocked"):
        assert word.lower() in result.text.lower()


class FakeModel:
    def __init__(self, logprob):
        self.logprob = logprob

    def detect_language(self, audio):
        return "hi", 0.9, [("hi", 0.7), ("ur", 0.2), ("en", 0.1)]

    def transcribe(self, audio, **kw):
        assert kw["language"] == "hi"  # Urdu counts towards Hindi
        return iter([SimpleNamespace(text=" कुछ शब्द ", avg_logprob=self.logprob)]), None


def test_low_confidence_transcript_is_kept_for_moderators_only(monkeypatch):
    monkeypatch.setattr(speech, "_model", lambda s: FakeModel(-2.0))
    result = speech.transcribe(VOICE / "hindi_landslide.m4a", stt())
    assert result.status == "low_confidence" and result.text == "कुछ शब्द"
    assert "not used by the rules" in result.message


def test_long_recordings_are_cut(monkeypatch):
    monkeypatch.setattr(speech, "_model", lambda s: FakeModel(-0.1))
    result = speech.transcribe(VOICE / "hindi_landslide.m4a", stt(stt_max_seconds=1))
    assert result.status == "ok" and "Only the first 1 s" in result.message


def test_unreadable_audio_and_switched_off(tmp_path):
    bad = tmp_path / "bad.m4a"
    bad.write_bytes(b"\x00\x00\x00\x20ftypM4A not audio")
    assert speech.transcribe(bad, stt()).status == "failed"
    ref = MediaRef(kind=ReportType.VOICE, stored_path="bad.m4a", sha256="0" * 64, size_bytes=1)
    assert extract_text(ref, tmp_path, Settings(_env_file=None)).status == "not_configured"


@needs_model
def test_video_sound_reaches_the_rules(settings, tmp_path):
    s = settings.model_copy(update={"stt_enabled": True})
    clip = (VOICE / "hindi_cloudburst_video.mp4").read_bytes()
    with TestClient(create_app(s)) as client:
        rid = client.post("/v1/reports", data={"report_type": "video"},
                          files={"file": ("clip.mp4", clip, "video/mp4")}).json()["report_id"]
        drain_worker(s)
        detail = client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()
    [media] = detail["raw_item"]["media"]
    assert media["extraction"]["status"] == "ok"
    event = detail["event"]
    assert "बादल" in event["text"]["analysis_text"]                 # "cloud(burst)"
    assert "cloudburst" in {c["label"] for c in event["categories"]}
    assert event["review"]["required"] is True


def test_fixture_files_exist():
    assert {p.name for p in VOICE.iterdir()} >= {"hindi_landslide.m4a", "english_landslide.m4a",
                                                 "hindi_cloudburst_video.mp4"}
