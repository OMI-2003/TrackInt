"""Four media fixes (Omar 15 Dec 2026: "fix everything u feels should be fixed"):
1. voice notes and video sound: up to 10 minutes are transcribed (was 2);
2. Whisper gets a list of hazard words (Hindi / English), so "बादल फटा" is not heard as "फता";
3. iPhone .heic photos are read (text in the photo and the picture model);
4. the photo's own GPS and time: location from the photo when the reporter sent none; a hint
   when it was taken far away or days before the report (an old forwarded photo); a photo-only
   report with an old photo waits for the moderator. Help only: never decides by itself."""

import io
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("PIL")
from apiutil import MOD, drain_worker, event_id_for  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from cheqworld.config import PROJECT_ROOT, Settings  # noqa: E402
from cheqworld.core.enums import ReportType  # noqa: E402
from cheqworld.extraction import ocr, photo_meta, pictures, speech  # noqa: E402
from cheqworld.main import create_app  # noqa: E402
from cheqworld.schemas.records import MediaRef  # noqa: E402

VOICE = PROJECT_ROOT / "tests" / "fixtures" / "voice"


# ------------------------------------------------------------------ 1 + 2: speech
def test_recordings_up_to_ten_minutes_are_transcribed():
    assert Settings(_env_file=None).stt_max_seconds == 600


class WordListModel:
    def __init__(self, lang):
        self.lang, self.prompts = lang, []

    def detect_language(self, audio):
        return self.lang, 0.9, [(self.lang, 0.9)]

    def transcribe(self, audio, **kw):
        self.prompts.append(kw.get("initial_prompt") or "")
        return iter([SimpleNamespace(text=" कुछ शब्द ", avg_logprob=-0.1)]), None


@pytest.mark.parametrize(("lang", "word"), [("hi", "बादल फटा"), ("en", "cloudburst")])
def test_whisper_gets_the_hazard_word_list(monkeypatch, lang, word):
    model = WordListModel(lang)
    monkeypatch.setattr(speech, "_model", lambda s: model)
    speech.transcribe(VOICE / "hindi_landslide.m4a", Settings(_env_file=None, stt_enabled=True))
    assert word in model.prompts[0]


# ------------------------------------------------------------------ 3: .heic photos
def _heic(path, colour=(120, 90, 60)):
    pillow_heif = pytest.importorskip("pillow_heif")
    pillow_heif.register_heif_opener()
    Image.new("RGB", (40, 30), colour).save(path, format="HEIF")


def test_heic_photo_reaches_the_picture_model(tmp_path):
    _heic(tmp_path / "scene.heic")
    cfg = pictures.load_picture_config(Settings(_env_file=None).config_dir)
    media = MediaRef(kind=ReportType.PHOTO, stored_path="scene.heic", sha256="-", size_bytes=1)
    [image] = pictures.images_for(media, tmp_path, cfg)
    assert image.size == (40, 30)


def test_heic_photo_text_is_read(tmp_path, monkeypatch):
    _heic(tmp_path / "notice.heic")
    seen = []

    def run(cmd, **kw):
        seen.append(cmd[1])
        assert open(cmd[1], "rb").read(4) == b"\x89PNG"      # tesseract gets a real PNG
        tsv = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\t"
               "height\tconf\ttext\n5\t1\t1\t1\t1\t1\t0\t0\t1\t1\t91\tभूस्खलन\n")
        return SimpleNamespace(returncode=0, stdout=tsv, stderr="")
    monkeypatch.setattr(ocr.subprocess, "run", run)
    result = ocr.ocr_image(tmp_path / "notice.heic",
                           Settings(_env_file=None, ocr_enabled=True))
    assert result.status == "ok" and result.text == "भूस्खलन" and seen[0].endswith(".png")


# ------------------------------------------------------------------ 4: photo GPS and time
def _jpeg(lat=None, lon=None, taken: datetime | None = None, colour=(120, 90, 60)) -> bytes:
    im, exif = Image.new("RGB", (40, 30), colour), Image.Exif()

    def dms(x):
        d = int(x)
        m = int((x - d) * 60)
        return (float(d), float(m), round((x - d - m / 60) * 3600, 2))
    if lat is not None:
        exif.get_ifd(0x8825).update({1: "N", 2: dms(lat), 3: "E", 4: dms(lon)})
    if taken is not None:
        ist = taken.astimezone(UTC) + timedelta(hours=5, minutes=30)
        exif.get_ifd(0x8769).update({36867: ist.strftime("%Y:%m:%d %H:%M:%S"),
                                     36881: "+05:30"})
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def test_photo_gps_and_time_are_read(tmp_path):
    taken = datetime(2026, 12, 10, 4, 0, tzinfo=UTC)
    (tmp_path / "p.jpg").write_bytes(_jpeg(30.555, 79.5643, taken))
    meta = photo_meta.read_photo_meta(tmp_path / "p.jpg")
    assert meta["lat"] == pytest.approx(30.555, abs=1e-3)
    assert meta["lon"] == pytest.approx(79.5643, abs=1e-3)
    assert meta["taken_at"] == "2026-12-10T04:00:00+00:00"


def test_photo_without_gps_or_time(tmp_path):
    (tmp_path / "p.jpg").write_bytes(_jpeg())
    assert photo_meta.read_photo_meta(tmp_path / "p.jpg") is None
    (tmp_path / "bad.jpg").write_bytes(b"not a photo")
    assert photo_meta.read_photo_meta(tmp_path / "bad.jpg") is None


class Sure:
    def scores(self, images):
        return [{"landslide": 0.9, "normal": 0.1} for _ in images]


def _send(s, photo: bytes, monkeypatch, **form):
    monkeypatch.setattr(pictures, "get_picture_model", lambda _s: Sure())
    data = {"report_type": "photo", "timing_hint": "LIVE", **form}
    with TestClient(create_app(s)) as client:
        rid = client.post("/v1/reports", data=data,
                          files={"file": ("p.jpg", photo, "image/jpeg")}).json()["report_id"]
        drain_worker(s)
        return client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()["event"]


def test_location_comes_from_the_photo_when_none_was_sent(settings, monkeypatch):
    event = _send(settings, _jpeg(30.555, 79.5643, datetime.now(UTC)), monkeypatch)
    lon, lat = event["location"]["point"]["coordinates"]
    assert (lat, lon) == pytest.approx((30.555, 79.5643), abs=1e-3)
    assert event["extra"]["photo_meta"]["location_used"] is True
    assert "location_from_photo" in {s["code"] for s in event["quality"]["signals"]}
    # review I1: shown, but never a witness, never in "N people", never a push on its own
    assert "flag_photo_location" in event["review"]["reasons"]


@pytest.mark.parametrize("taken", [None, "old", "future"])
def test_only_a_fresh_photo_gives_the_location(settings, monkeypatch, taken):
    """Review I1: an old or undated photo's GPS (a forwarded photo, someone else's place) is never
    used as the report's place; it stays a hint for the moderator."""
    when = {None: None, "old": datetime.now(UTC) - timedelta(days=5),
            "future": datetime.now(UTC) + timedelta(days=1)}[taken]
    event = _send(settings, _jpeg(30.555, 79.5643, when), monkeypatch)
    assert event["location"]["point"] is None
    assert not event["extra"]["photo_meta"].get("location_used")


def test_photo_taken_far_away_is_a_hint(settings, monkeypatch):
    # sent from Dehradun, photo GPS in Joshimath (~170 km)
    event = _send(settings, _jpeg(30.555, 79.5643, datetime.now(UTC)), monkeypatch,
                  lat="30.3165", lon="78.0322")
    assert "photo_taken_far" in event["review"]["reasons"]
    lon, lat = event["location"]["point"]["coordinates"]
    assert lat == pytest.approx(30.3165, abs=1e-3)          # the reporter's place is kept


def test_old_photo_is_a_hint_and_a_photo_only_report_waits(settings, monkeypatch):
    s = settings.model_copy(update={"picture_model_enabled": True})
    old = datetime.now(UTC) - timedelta(days=5)
    event = _send(s, _jpeg(30.555, 79.5643, old), monkeypatch, lat="30.555", lon="79.5643")
    reasons = event["review"]["reasons"]
    assert "photo_old" in reasons
    assert "held_picture_old" in reasons and "flag_picture_only" not in reasons


def test_new_photo_photo_only_report_is_shown_flagged(settings, monkeypatch):
    s = settings.model_copy(update={"picture_model_enabled": True})
    event = _send(s, _jpeg(30.555, 79.5643, datetime.now(UTC)), monkeypatch,
                  lat="30.555", lon="79.5643")
    reasons = event["review"]["reasons"]
    assert "flag_picture_only" in reasons and "photo_old" not in reasons
    assert "photo_taken_far" not in reasons


class EchoModel:
    """Whisper copying its word list back on near-silent or noisy audio (known behaviour)."""

    def detect_language(self, audio):
        return "en", 0.9, [("en", 0.9)]

    def transcribe(self, audio, **kw):
        return iter([SimpleNamespace(text=" " + kw["initial_prompt"], avg_logprob=-0.05)]), None


def test_a_copied_word_list_is_never_used_by_the_rules(monkeypatch):
    """Review I2: an echoed word list ("cloudburst, landslide, road blocked, flood...") must not
    turn silence into a hazard report: shown to the moderator, not used by the rules."""
    monkeypatch.setattr(speech, "_model", lambda s: EchoModel())
    result = speech.transcribe(VOICE / "english_landslide.m4a",
                               Settings(_env_file=None, stt_enabled=True))
    assert result.status == "low_confidence" and "word list" in result.message


def test_word_list_has_no_header_and_no_place_names():
    """Review I2 + minor 5: no sentence to copy back; no place names to pull similar names."""
    import yaml
    words = yaml.safe_load((Settings(_env_file=None).config_dir / "speech_words.yaml")
                           .read_text("utf-8"))
    for lang in ("hi", "en"):
        assert ":" not in words[lang]
        for place in ("Dehradun", "Joshimath", "देहरादून", "जोशीमठ"):
            assert place not in words[lang]


def test_partial_photo_settings_never_break_a_report():
    """Review minor 2: a photo_checks block without a key uses the defaults."""
    from cheqworld.ingestion.pipeline import photo_check_reasons
    rules = SimpleNamespace(raw={"photo_checks": {"far_km": 5}})
    raw = SimpleNamespace(submitted_location=None, timestamps=SimpleNamespace(
        received_at=datetime.now(UTC)))
    old = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    assert photo_check_reasons({"lat": None, "lon": None, "taken_at": old}, raw, rules) == [
        "photo_old"]
