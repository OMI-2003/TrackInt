"""Picture understanding for photos and videos (Omar 15 Dec 2026): a photo or video of just the
scene (a landslide, heavy rain) must be recognised, so the report is not held as "no hazard" and
can show as UNVERIFIED. SigLIP 2 compares the picture with descriptions in
config/picture_model.yaml; a hazard counts only when it wins with at least `sure_threshold`.
Help only: never verifies. These tests use a stand-in model (no 1.5 GB download needed)."""

import io

import pytest

pytest.importorskip("PIL")
from apiutil import MOD, drain_worker, event_id_for  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from cheqworld.config import Settings  # noqa: E402
from cheqworld.config_files import load_taxonomy  # noqa: E402
from cheqworld.extraction import pictures as pic  # noqa: E402
from cheqworld.main import create_app  # noqa: E402

CFG = pic.load_picture_config(Settings(_env_file=None).config_dir)


def test_config_labels_are_categories_and_the_sure_level_is_measured():
    taxonomy = load_taxonomy(Settings(_env_file=None).config_dir)
    ids = {c.id for c in taxonomy.categories}
    assert set(CFG.prompts) - {CFG.normal_label} <= ids
    assert CFG.normal_label in CFG.prompts
    assert all(len(p) >= 2 for p in CFG.prompts.values())
    assert (CFG.sure_threshold, CFG.max_frames) == (0.7, 8)


def test_each_labels_descriptions_are_added_up():
    got = pic.class_scores([0.1, 0.2, 0.3, 0.4], ["a", "a", "b", "normal"])
    assert got == pytest.approx({"a": 0.3, "b": 0.3, "normal": 0.4})


def test_a_clear_landslide_photo_is_sure():
    r = pic.decide([{"landslide": 0.86, "flood": 0.04, "normal": 0.10}], CFG)
    assert (r["label"], r["sure"], r["frames"]) == ("landslide", True, 1)
    assert r["score"] == pytest.approx(0.86) and r["top"][0] == {"label": "landslide",
                                                                  "score": 0.86}


def test_an_unclear_photo_is_not_sure():
    r = pic.decide([{"flood": 0.55, "heavy_rain": 0.35, "normal": 0.10}], CFG)
    assert (r["label"], r["sure"]) == ("flood", False)


def test_a_normal_photo_is_never_a_hazard():
    r = pic.decide([{"landslide": 0.15, "normal": 0.85}], CFG)
    assert (r["label"], r["sure"]) == ("normal", False)


def test_video_frames_vote():
    frames = [{"landslide": 0.9, "normal": 0.1}, {"landslide": 0.8, "normal": 0.2},
              {"landslide": 0.3, "normal": 0.7}]
    r = pic.decide(frames, CFG)
    assert (r["label"], r["sure"], r["frames"]) == ("landslide", True, 3)
    assert r["score"] == pytest.approx(0.85)      # mean over the frames it won


def test_frames_are_spread_evenly():
    idx = pic.frame_indices(100, 8)
    assert len(idx) == 8 and idx == sorted(set(idx)) and idx[0] >= 0 and idx[-1] < 100
    assert idx[-1] - idx[0] >= 75                   # covers the whole clip
    assert pic.frame_indices(3, 8) == [0, 1, 2] and pic.frame_indices(0, 8) == []


def _clip(path, frames=40):
    import av
    import numpy as np
    out = av.open(str(path), "w")
    v = out.add_stream("mpeg4", rate=10)
    v.width, v.height, v.pix_fmt = 64, 48, "yuv420p"
    for i in range(frames):
        pixels = np.full((48, 64, 3), (i * 5) % 256, np.uint8)
        f = av.VideoFrame.from_ndarray(pixels, format="rgb24")
        f.pts = i
        for p in v.encode(f):
            out.mux(p)
    for p in v.encode(None):
        out.mux(p)
    out.close()


def test_frames_are_taken_from_a_real_video(tmp_path):
    clip = tmp_path / "clip.mp4"
    _clip(clip)
    images = pic.video_frames(clip, 8)
    assert len(images) == 8 and all(im.size == (64, 48) for im in images)


def test_switched_off_or_missing_model_does_nothing(tmp_path):
    assert pic.get_picture_model(Settings(_env_file=None, picture_model_enabled=False)) is None
    missing = Settings(_env_file=None, picture_model_enabled=True,
                       picture_model_dir=tmp_path / "nothing")
    assert pic.get_picture_model(missing) is None


class FakePictures:
    def __init__(self, scores):
        self.calls = 0
        self._scores = scores

    def scores(self, images):
        self.calls += len(images)
        return [dict(self._scores) for _ in images]


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 24), (120, 90, 60)).save(buf, format="PNG")
    return buf.getvalue()


def _send_photo(s, monkeypatch, scores, text=None, timing="LIVE"):
    fake = FakePictures(scores)
    monkeypatch.setattr(pic, "get_picture_model", lambda _s: fake)
    data = {"report_type": "photo", "lat": "30.5", "lon": "79.5"}
    data.update({"timing_hint": timing} if timing else {})
    data.update({"text": text} if text else {})
    with TestClient(create_app(s)) as client:
        rid = client.post("/v1/reports", data=data,
                          files={"file": ("scene.png", _png(), "image/png")}).json()["report_id"]
        drain_worker(s)
        detail = client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()
    return detail["event"], fake


def test_a_scene_photo_becomes_a_hazard_report(settings, monkeypatch):
    s = settings.model_copy(update={"picture_model_enabled": True})
    event, fake = _send_photo(s, monkeypatch, {"landslide": 0.9, "normal": 0.1})
    with TestClient(create_app(s)) as client:      # the moderator's card shows a chip
        [task] = client.get("/v1/review/tasks", headers=MOD).json()
    assert task["picture_pick"] == {"label": "landslide", "score": 0.9, "sure": True, "frames": 1}
    assert fake.calls == 1
    cats = {c["label"]: c for c in event["categories"]}
    assert cats["landslide"]["method"] == "picture_model"
    assert not [r for r in event["review"]["reasons"] if r.startswith("held_")]
    # Omar 15 Dec 2026 ("Careful"): photo only -> shown, but flagged: never pushes on its own
    assert "flag_picture_only" in event["review"]["reasons"]
    assert event["extra"]["picture_model"]["sure"] is True
    assert event["processing"]["model_versions"]["picture"] == pic.MODEL_NAME


def test_an_unclear_scene_photo_stays_held_for_the_moderator(settings, monkeypatch):
    s = settings.model_copy(update={"picture_model_enabled": True})
    event, _ = _send_photo(s, monkeypatch, {"flood": 0.55, "normal": 0.45})
    with TestClient(create_app(s)) as client:
        [task] = client.get("/v1/review/tasks", headers=MOD).json()
    assert task["picture_pick"]["sure"] is False and task["picture_pick"]["label"] == "flood"
    assert "flood" not in {c["label"] for c in event["categories"]}
    assert "held_no_hazard" in event["review"]["reasons"]
    assert event["extra"]["picture_model"]["sure"] is False      # shown as a chip only


def test_switched_off_the_photo_is_handled_as_before(settings, monkeypatch):
    s = settings.model_copy(update={"picture_model_enabled": False})
    event, fake = _send_photo(s, monkeypatch, {"landslide": 0.9, "normal": 0.1})
    assert fake.calls == 0 and "picture_model" not in event["extra"]
    assert "held_no_hazard" in event["review"]["reasons"]


def test_measurement_counts_right_found_and_false_alarms():
    rows = [("landslide", "landslide", 0.9), ("flood", "heavy_rain", 0.8),
            ("normal", "landslide", 0.75), ("normal", "normal", 0.9), ("fire", "fire", 0.6)]
    got = pic.evaluate(rows, [0.7], "normal")
    assert got["photos"] == 5 and got["top1_correct"] == 3
    t = got["thresholds"]["0.7"]
    assert (t["flagged"], t["right"], t["hazards_found"], t["hazards"], t["normal_flagged"]) == (
        3, 1, 1, 3, 1)
    assert t["precision"] == pytest.approx(1 / 3, abs=1e-3)
    assert got["per_label"]["landslide"] == {"photos": 1, "top1_correct": 1}


def test_a_photo_only_report_without_a_time_waits_for_the_moderator(settings, monkeypatch):
    """Omar 15 Dec 2026 ("Careful"): an old forwarded disaster photo must not show as current;
    a photo-only report is shown only when the reporter said Happening now or Expected."""
    s = settings.model_copy(update={"picture_model_enabled": True})
    event, _ = _send_photo(s, monkeypatch, {"landslide": 0.9, "normal": 0.1}, timing=None)
    assert "landslide" in {c["label"] for c in event["categories"]}
    assert "held_picture_time" in event["review"]["reasons"]


def test_photo_with_hazard_words_is_not_photo_only(settings, monkeypatch):
    s = settings.model_copy(update={"picture_model_enabled": True})
    event, _ = _send_photo(s, monkeypatch, {"flood": 0.9, "normal": 0.1},
                           text="Landslide near the village, road blocked", timing=None)
    reasons = event["review"]["reasons"]
    assert "flag_picture_only" not in reasons and "held_picture_time" not in reasons


class ThreatModel:
    """Text model: no hazard in the words, but the filter question 'violence' answers 0.95."""

    def scores(self, text):
        return {"landslide": 0.05, "flood": 0.05}

    def ask(self, text, questions):
        return {k: (0.95 if k == "violence" else 0.05) for k in questions}


def test_a_picture_never_softens_the_filter_for_the_words(settings, monkeypatch):
    """Review C2: the filter's hazard exemption is for hazard WORDS; a threat typed under a
    landslide photo must still be held, never shown at once."""
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda _s: ThreatModel())
    s = settings.model_copy(update={"picture_model_enabled": True})
    event, _ = _send_photo(s, monkeypatch, {"landslide": 0.9, "normal": 0.1},
                           text="tonight we finish all of them")
    assert "held_model_violence" in event["review"]["reasons"]


def test_a_broken_picture_model_never_stops_a_report(settings, monkeypatch, tmp_path):
    """Review I3: a model that fails to load is skipped (logged once); reports go on as before."""
    (tmp_path / "model.safetensors").write_bytes(b"not a model")
    s = settings.model_copy(update={"picture_model_enabled": True, "picture_model_dir": tmp_path})

    def broken(*a, **kw):
        raise RuntimeError("corrupt model")
    monkeypatch.setattr(pic, "SiglipPictures", broken)
    pic._cache.clear()
    assert pic.get_picture_model(s) is None and pic.get_picture_model(s) is None
    with TestClient(create_app(s)) as client:
        rid = client.post("/v1/reports", data={"report_type": "photo", "timing_hint": "LIVE"},
                          files={"file": ("scene.png", _png(), "image/png")}).json()["report_id"]
        drain_worker(s)
        detail = client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()
    assert "picture_model" not in detail["event"]["extra"]
    pic._cache.clear()


def test_video_frames_are_converted_only_when_chosen(tmp_path, monkeypatch):
    """Review C1: a long video must never be turned into thousands of pictures in memory."""
    clip = tmp_path / "long.mp4"
    _clip(clip, frames=200)
    calls = []
    real = pic._to_image
    monkeypatch.setattr(pic, "_to_image", lambda f: calls.append(1) or real(f))
    images = pic.video_frames(clip, 8)
    assert len(images) == 8 and len(calls) == 8
