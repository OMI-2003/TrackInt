"""Report filter in the pipeline (approved by Omar 19 Nov 2026): a held report is never shown at
once and never pushed, but stays in the moderator queue with its reason and priority."""

from types import SimpleNamespace

import pytest
from apiutil import MOD, drain_worker, event_id_for
from conftest import HAZARDS
from fastapi.testclient import TestClient
from test_fast_alert_followup import decide, kinds
from test_fast_alert_gate import alerts, report, task_of

from cheqworld.config import PROJECT_ROOT
from cheqworld.extraction import speech
from cheqworld.main import create_app


class FakeModel:
    """Agrees with hazard words (like AgreeingModel) and answers the safety questions with the
    scores the test chooses."""

    def __init__(self, answers=None, fail=False):
        self.answers, self.fail = answers or {}, fail

    def scores(self, text):
        low = text.lower()
        return {h: (0.95 if h in low else 0.05) for h in HAZARDS}

    def ask(self, text, questions):
        if self.fail:
            raise RuntimeError("model broke")
        return {k: self.answers.get(k, 0.05) for k in questions}


def use_model(monkeypatch, model):
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model", lambda _s: model)


@pytest.fixture
def ug(fa, monkeypatch):
    use_model(monkeypatch, FakeModel())
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": True})


def reasons(s, rid):
    """Task reasons without the matched word (held_abuse:chutiya -> held_abuse, 20 Nov)."""
    return [r.split(":")[0] for r in task_of(s, rid)["reasons"]]


def test_abusive_report_is_held_not_shown_not_pushed(ug):
    rid = report(ug, "Flash flood in the river, chutiya log kuch nahi kar rahe")
    assert "held_abuse" in reasons(ug, rid)
    assert alerts(ug) == [] and kinds(ug) == []


def test_clean_report_still_shown(ug):
    report(ug, "Landslide near the village, road blocked")
    assert len(alerts(ug)) == 1


def test_rude_real_emergency_keeps_high_priority(ug):
    """Review Focus 1: held, but still at the top of the moderator's queue."""
    rid = report(ug, "bc landslide aa gaya, road band, log fanse")
    task = task_of(ug, rid)
    assert "held_abuse:bc" in task["reasons"] and task["priority"] in ("high", "urgent")
    assert alerts(ug) == []


def test_hello_is_nonsense_and_no_hazard(ug):
    rid = report(ug, "hello")
    assert {"held_nonsense", "held_no_hazard"} <= set(reasons(ug, rid))


def test_short_rain_report_shows_as_unverified(ug):
    """Omar 14 Dec 2026: his 'Heavy Barish' report was held (too short, no hazard) and never
    reached the map. Now it names heavy rain and shows as UNVERIFIED at once."""
    rid = report(ug, "Heavy Barish")
    assert not [r for r in reasons(ug, rid) if r.startswith("held_")]
    assert len(alerts(ug)) == 1


def test_report_from_a_searched_place_shows_but_is_never_pushed(ug):
    """Omar 14 Dec 2026: the /demo place search sends the place with accuracy 1500 m and its
    name. It shows as UNVERIFIED like any report, but never counts as phone GPS (no push)."""
    report(ug, "Flash flood in the river near the ghat", acc=1500,
           extra={"place_text": "Har Ki Pauri, Haridwar"})
    shown = alerts(ug)
    assert len(shown) == 1 and shown[0]["pushed"] is False
    assert kinds(ug) == []


def test_no_hazard_found(ug):
    rid = report(ug, "Something strange happened near the market today evening")
    assert reasons(ug, rid).count("held_no_hazard") == 1 and alerts(ug) == []


def test_model_question_levels(ug, monkeypatch):
    """20 Nov: a model score flags or holds; a report naming a clear hazard is only flagged."""
    use_model(monkeypatch, FakeModel({"hate": 0.95}))
    rid = report(ug, "Landslide happened because those people cut the trees, everyone knows")
    assert "flag_model_hate" in reasons(ug, rid) and "held_model_hate" not in reasons(ug, rid)
    use_model(monkeypatch, FakeModel({"hate": 0.95}))
    rid2 = report(ug, "Power cut in the whole colony, those people are dirty animals",
                  lat=30.9, lon=79.9, ip="10.0.0.9")
    assert "held_model_hate" in reasons(ug, rid2)
    use_model(monkeypatch, FakeModel({"hate": 0.84, "abusive": 0.79}))
    rid3 = report(ug, "Landslide near the bridge, road blocked", lat=30.7, lon=79.7,
                  ip="10.0.0.8")
    assert not [r for r in reasons(ug, rid3) if r.startswith(("held_", "flag_"))]


def test_flagged_report_is_shown_not_pushed(ug):
    rid = report(ug, "Sikh yatri phanse, landslide on the road near Gauchar")
    assert "flag_sensitive" in reasons(ug, rid)
    [group] = alerts(ug)
    assert group["pushed"] is False and kinds(ug) == []


def test_model_off_word_rules_still_hold(ug, monkeypatch):
    """Review Focus 5: no model -> no crash, no model reasons, word lists still work."""
    use_model(monkeypatch, None)
    rid = report(ug, "Landslide near the village, madarchod contractor")
    rs = reasons(ug, rid)
    assert "held_abuse" in rs and not [r for r in rs if r.startswith("held_model_")]


def test_model_failure_is_harmless(ug, monkeypatch):
    use_model(monkeypatch, FakeModel(fail=True))
    rid = report(ug, "Landslide near the village, road blocked")
    assert not [r for r in reasons(ug, rid) if r.startswith("held_")]
    assert len(alerts(ug)) == 1


def test_voice_note_counts_its_transcript(ug, monkeypatch):
    """Review Focus 4: empty caption, good transcript -> not 'too short'."""
    class Whisper:
        def detect_language(self, audio):
            return "en", 0.9, [("en", 0.9), ("hi", 0.1)]

        def transcribe(self, audio, **kw):
            text = " Landslide near Gauchar, road blocked, buses stuck "
            return iter([SimpleNamespace(text=text, avg_logprob=-0.1)]), None
    monkeypatch.setattr(speech, "_model", lambda s: Whisper())
    s = ug.model_copy(update={"stt_enabled": True})
    voice = PROJECT_ROOT / "tests" / "fixtures" / "voice" / "english_landslide.m4a"
    with TestClient(create_app(s)) as client:
        res = client.post("/v1/reports", data={"report_type": "voice", "lat": "30.5",
                                                "lon": "79.5", "accuracy_m": "20",
                                                "timing_hint": "LIVE"},
                          files={"file": ("note.m4a", voice.read_bytes(), "audio/mp4")},
                          headers={"X-Forwarded-For": "10.0.0.1"})
        assert res.status_code == 202, res.text
    drain_worker(s)
    rid = res.json()["report_id"]
    assert not [r for r in reasons(s, rid) if r.startswith("held_")]


def _reject(s, rid):
    with TestClient(create_app(s)) as client:
        decide(client, s, rid, decision="reject", notes="false", reject_reason="fake")


def test_sender_with_two_rejections_is_held(ug):
    for n in range(2):
        _reject(ug, report(ug, f"Landslide on road number {n}", lat=30.1 + n * 0.3,
                           lon=79.1, ip="10.0.0.7"))
    rid = report(ug, "Landslide near the school", lat=30.8, lon=79.8, ip="10.0.0.7")
    assert "held_sender_history" in reasons(ug, rid)


def test_one_rejection_or_acknowledge_not_enough(ug):
    _reject(ug, report(ug, "Landslide on road one", lat=30.1, lon=79.1, ip="10.0.0.8"))
    rid = report(ug, "Landslide on road two", lat=30.4, lon=79.4, ip="10.0.0.8")
    with TestClient(create_app(ug)) as client:
        decide(client, ug, rid, decision="acknowledge", notes="old")
    rid3 = report(ug, "Landslide on road three", lat=30.8, lon=79.8, ip="10.0.0.8")
    assert "held_sender_history" not in reasons(ug, rid3)


def test_switch_off_holds_nothing(ug):
    off = ug.model_copy(update={"screening_enabled": False})
    rid = report(off, "Landslide near the village, chutiya log")
    assert not [r for r in reasons(off, rid) if r.startswith("held_")]


def test_push_refused_even_with_show_at_once_off(ug):
    s = ug.model_copy(update={"unverified_display_enabled": False})
    report(s, "Flash flood in the river, chutiya log")
    assert alerts(s) == [] and kinds(s) == []


def test_queue_filter(ug):
    held = report(ug, "Landslide near the village, chutiya log", ip="10.0.0.1")
    clean = report(ug, "Landslide near the bridge, road blocked", lat=30.9, lon=79.9,
                   ip="10.0.0.2")
    with TestClient(create_app(ug)) as client:
        only = client.get("/v1/review/tasks", params={"held": "only"}, headers=MOD).json()
        none = client.get("/v1/review/tasks", params={"held": "exclude"}, headers=MOD).json()
        bad = client.get("/v1/review/tasks", params={"held": "bad"}, headers=MOD)
    held_task, clean_task = task_of(ug, held)["id"], task_of(ug, clean)["id"]
    assert [t["id"] for t in only] == [held_task]
    assert clean_task in [t["id"] for t in none] and held_task not in [t["id"] for t in none]
    assert bad.status_code == 422


def test_event_records_hold_in_audit(ug):
    rid = report(ug, "Landslide near the village, chutiya log")
    with TestClient(create_app(ug)) as client:
        rows = client.get("/v1/audit", params={"target_id": event_id_for(ug, rid)},
                          headers={"X-API-Key": "test-admin-key-456"}).json()
    assert any(r["action"] == "event.held" for r in rows)


def test_fast_alert_brake_reason_is_not_a_hold(ug):
    """'fast_alert_held_back' (a push brake) must not count as a report-filter hold."""
    import asyncio

    from apiutil import run_db as run
    from sqlalchemy import text
    rid = report(ug, "Landslide near the bridge, road blocked")
    tid = task_of(ug, rid)["id"]

    async def go(conn):
        await conn.execute(text("UPDATE review_tasks SET reasons = "
                                "array_append(reasons, 'fast_alert_held_back') WHERE id = :t"),
                           {"t": tid})
    asyncio.run(run(ug, go))
    with TestClient(create_app(ug)) as client:
        only = client.get("/v1/review/tasks", params={"held": "only"}, headers=MOD).json()
    assert tid not in [t["id"] for t in only]
