"""Part E Task 2 (Omar 20 Nov 2026): "Behind the scenes" - for any report, the steps the backend
took and what came out of each, built only from what is already stored. Moderator login."""

import pytest
from apiutil import MOD
from fastapi.testclient import TestClient
from test_fast_alert_gate import report

from cheqworld.main import create_app


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False})


def trace(s, rid, headers=MOD):
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/reports/{rid}/trace", headers=headers)


def steps(s, rid):
    res = trace(s, rid)
    assert res.status_code == 200, res.text
    return {st["key"]: st for st in res.json()["steps"]}, res.json()


def test_clean_report_trace(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    by_key, body = steps(ug, rid)
    assert body["processing"] is False and body["event_id"]
    assert list(by_key) == ["saved", "language", "timing", "hazard", "place", "filter",
                            "duplicate", "severity", "shown", "push"]
    assert by_key["hazard"]["ok"] is True and "landslide" in by_key["hazard"]["detail"]
    assert by_key["filter"]["ok"] is True and "passed" in by_key["filter"]["detail"]
    assert by_key["shown"]["ok"] is True and "UNVERIFIED" in by_key["shown"]["detail"]
    assert by_key["push"]["ok"] is False and "switched off" in by_key["push"]["detail"]
    assert by_key["place"]["ok"] is True and "inside Uttarakhand" in by_key["place"]["detail"]


def test_held_report_trace_names_the_word(ug):
    rid = report(ug, "Flash flood in the river, chutiya prashasan")
    by_key, _ = steps(ug, rid)
    assert by_key["filter"]["ok"] is False and "chutiya" in by_key["filter"]["detail"]
    assert by_key["shown"]["ok"] is False and "held" in by_key["shown"]["detail"]


def test_second_report_joins_the_group(ug):
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    rid = report(ug, "Landslide here, boulders on the road", lat=30.501, ip="10.0.0.2")
    by_key, _ = steps(ug, rid)
    assert "same event" in by_key["duplicate"]["detail"]
    assert "2 reports" in by_key["shown"]["detail"]


def test_outside_uttarakhand(ug):
    rid = report(ug, "Flood in the colony, water everywhere", lat=28.5, lon=77.5)
    by_key, _ = steps(ug, rid)
    assert by_key["place"]["ok"] is False and "outside" in by_key["place"]["detail"]


def test_document_report_shows_file_reading(ug):
    with TestClient(create_app(ug)) as client:
        res = client.post("/v1/reports", data={"report_type": "document", "lat": "30.5",
                                                "lon": "79.5", "accuracy_m": "20"},
                          files={"file": ("note.txt", b"Landslide near Gauchar, road blocked",
                                          "text/plain")},
                          headers={"X-Forwarded-For": "10.0.0.5"})
        assert res.status_code == 202, res.text
    from apiutil import drain_worker
    drain_worker(ug)
    by_key, _ = steps(ug, res.json()["report_id"])
    assert by_key["files_read"]["ok"] is True and "document" in by_key["files_read"]["detail"]


def test_not_processed_yet(ug):
    with TestClient(create_app(ug)) as client:
        rid = client.post("/v1/reports", data={"report_type": "text",
                                               "text": "Landslide near the village"},
                          headers={"X-Forwarded-For": "10.0.0.6"}).json()["report_id"]
    by_key, body = steps(ug, rid)
    assert body["processing"] is True and list(by_key) == ["saved"]


def test_reporter_text_is_returned_as_plain_data(ug):
    rid = report(ug, "Landslide <img src=x onerror=alert(1)> road blocked")
    res = trace(ug, rid)
    assert res.status_code == 200 and res.headers["content-type"].startswith("application/json")


def test_needs_login_and_known_id(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    assert trace(ug, rid, headers={}).status_code == 401
    assert trace(ug, "nope").status_code == 404


def test_ai_agreement_wording(ug, monkeypatch):
    """Review (re-graded): a low AI score was shown as 'AI agrees 0.4'."""
    from conftest import AgreeingModel
    rid = report(ug, "Landslide near the village, road blocked")
    assert "AI agrees 0.95" in steps(ug, rid)[0]["hazard"]["detail"]
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda _s: AgreeingModel(score=0.4))
    rid2 = report(ug, "Landslide near the bridge, debris", lat=30.9, lon=79.9, ip="10.0.0.9")
    detail = steps(ug, rid2)[0]["hazard"]["detail"]
    assert "AI not sure (0.40)" in detail and "AI agrees 0.40" not in detail


def test_trace_speaks_plain_english(ug):
    """Omar 23 Nov: the trace showed internal words ('script heuristic', 'timestamps: ...',
    'group of 1 reports', UTC). It is shown to the team, so it must read plainly."""
    rid = report(ug, "Landslide near the village, road blocked")
    by_key, _ = steps(ug, rid)
    assert "IST" in by_key["saved"]["detail"] and "UTC" not in by_key["saved"]["detail"]
    assert by_key["language"]["detail"] == "English"
    assert "the reporter chose 'happening now'" in by_key["timing"]["detail"]
    assert "timestamps:" not in by_key["timing"]["detail"]
    assert by_key["place"]["detail"].startswith("phone GPS")
    assert "(1 report)" in by_key["shown"]["detail"]
