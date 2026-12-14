"""Category model (zero-shot, multi-label, advisory): merge rule, pipeline wiring, real model.

The real-model tests load the local files in Local-Tools/models (about 2 s); they guard the
measured quality on the held-out test set so a wording or code change cannot silently make
it worse.
"""

import pytest
from apiutil import MOD, drain_worker, event_id_for
from fastapi.testclient import TestClient

from cheqworld.classification import zero_shot
from cheqworld.classification.evaluate import evaluate, load_rows
from cheqworld.classification.keywords import suggest_categories
from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.config_files import load_taxonomy
from cheqworld.main import create_app

TAXONOMY = load_taxonomy(PROJECT_ROOT / "config")
EVAL = PROJECT_ROOT / "tests" / "fixtures" / "eval"
MODEL_DIR = Settings(_env_file=None).category_model_path
needs_model = pytest.mark.skipif(not (MODEL_DIR / "model.safetensors").exists(),
                                 reason="category model files not downloaded")


def kw(text):
    return suggest_categories(text, TAXONOMY)


def test_model_top_label_is_added_only_above_threshold():
    cats = kw("Big rocks keep rolling onto the Gangotri road")  # no keyword -> "other"
    assert [c.label for c in cats] == ["other"]
    merged = zero_shot.merge_model_suggestion(cats, {"landslide": 0.95, "flood": 0.92},
                                              TAXONOMY, 0.9)
    [only] = merged  # one model label replaces "other"; only the single best is added
    assert (only.label, only.method, only.score) == ("landslide", "model", 0.95)
    assert only.model_version == zero_shot.MODEL_NAME and only.group is not None
    assert zero_shot.merge_model_suggestion(cats, {"landslide": 0.89}, TAXONOMY, 0.9) == cats


def test_model_never_duplicates_or_removes_keyword_labels():
    cats = kw("Landslide blocks the highway")
    labels = {c.label for c in cats}
    assert zero_shot.merge_model_suggestion(cats, {"landslide": 0.99}, TAXONOMY, 0.9) == cats
    merged = zero_shot.merge_model_suggestion(cats, {"heavy_rain": 0.97}, TAXONOMY, 0.9)
    assert {c.label for c in merged} == labels | {"heavy_rain"}
    assert [c.method for c in merged][-1] == "model"


def test_every_category_has_a_question():
    """Except the categories listed as not_asked (IMD hazards, 14 Dec 2026: questions for them
    made the model worse; they come from IMD's codes and keywords)."""
    import yaml

    _, descriptions = zero_shot.load_hypotheses(PROJECT_ROOT / "config")
    data = yaml.safe_load((PROJECT_ROOT / "config" / "zero_shot.yaml").read_text("utf-8"))
    not_asked = set(data["not_asked"])
    assert not_asked == {"cold_wave", "frost", "heat_wave", "hailstorm", "strong_wind",
                         "heavy_snow"}
    ids = {c.id for c in TAXONOMY.categories} - {TAXONOMY.fallback}
    assert set(descriptions) == ids - not_asked and not set(descriptions) & not_asked


class FakeModel:
    def scores(self, text):
        return {"landslide": 0.97, "medical_emergency": 0.2}


def test_pipeline_shows_model_label_but_rules_ignore_it(settings, monkeypatch):
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda s: FakeModel())
    with TestClient(create_app(settings)) as client:
        rid = client.post("/v1/reports", data={
            "report_type": "text",
            "text": "The hill came down on the road near Tharali"}).json()["report_id"]
        drain_worker(settings)
        event = client.get(f"/v1/events/{event_id_for(settings, rid)}",
                           headers=MOD).json()["event"]
    [cat] = event["categories"]
    assert (cat["label"], cat["method"]) == ("landslide", "model")
    assert event["processing"]["model_versions"] == {
        "category_suggestion": zero_shot.MODEL_NAME}
    # landslide is "high impact", but a model label must not change the review rules:
    assert not event["quality"]["high_impact"]
    assert event["review"]["required"] is True  # community report, as always


@needs_model
def test_real_model_scores_every_category():
    model = zero_shot.get_category_model(Settings(_env_file=None, category_model_enabled=True))
    assert model is not None
    scores = model.scores("Earthquake tremors felt in Uttarkashi, people ran out of houses")
    assert max(scores, key=scores.get) == "earthquake" and scores["earthquake"] > 0.9


@needs_model
def test_measured_quality_on_the_held_out_set_does_not_drop():
    """Keywords + model top-1 >= 0.9 on the held-out set, 16 Nov 2026: first 0.95 / 0.50 /
    F1 0.66; after the Hinglish + plural keyword fixes (taxonomy r3) precision 0.93, recall 0.66,
    F1 0.77 vs keywords alone F1 0.61; no false alarms on the 4 non-hazard sentences."""
    settings = Settings(_env_file=None, category_model_enabled=True)
    model = zero_shot.get_category_model(settings)
    rows = load_rows(EVAL / "category_eval_v2_holdout.jsonl")
    preds = []
    for row in rows:
        merged = zero_shot.merge_model_suggestion(kw(row["text"]), model.scores(row["text"]),
                                                  TAXONOMY, 0.9)
        preds.append({c.label for c in merged} - {"other"})
    from cheqworld.classification.evaluate import score
    result = score(rows, preds)
    assert result["f1"] >= 0.72 and result["precision"] >= 0.9
    assert result["false_alarms"] == "0/4"
    baseline = evaluate(rows, TAXONOMY, None, [])["keywords"]
    assert result["f1"] > baseline["f1"] + 0.1


class FloodModel:
    def scores(self, text):
        return {"flood": 0.951, "landslide": 0.2, "fire": 0.97}


def _event_for(settings, text):
    with TestClient(create_app(settings)) as client:
        rid = client.post("/v1/reports", data={"report_type": "text", "text": text}
                          ).json()["report_id"]
        drain_worker(settings)
        return client.get(f"/v1/events/{event_id_for(settings, rid)}",
                          headers=MOD).json()["event"]


def test_model_scores_kept_for_keyword_labels(settings, monkeypatch):
    """The fast-alert gate needs the model's score for each keyword label ("do they agree?")."""
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda s: FloodModel())
    event = _event_for(settings, "Flash flood near the river")
    # flood (keywords) + fire (model's best label, added) - never labels nobody found
    assert event["extra"]["category_model_scores"] == {"flood": 0.951, "fire": 0.97}


def test_no_model_scores_when_the_model_is_off(settings):
    event = _event_for(settings, "Flash flood near the river")
    assert "category_model_scores" not in event["extra"]
