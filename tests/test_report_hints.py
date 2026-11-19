"""Report form topic and title hints (Part A, Omar 19 Nov 2026). The topic is a hint for the
moderator and for the public topic when nothing else was found; it never changes categories."""

from apiutil import MOD, drain_worker, event_id_for
from fastapi.testclient import TestClient

from cheqworld.main import create_app


def _post(s, **extra):
    data = {"report_type": "text", "text": "Landslide near Joshimath, road blocked",
            "lat": "30.55", "lon": "79.56"}
    data.update(extra)
    with TestClient(create_app(s)) as client:
        return client.post("/v1/reports", data=data)


def _event(s, rid):
    drain_worker(s)
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()["event"]


def test_topic_and_title_are_kept_for_the_moderator(settings):
    res = _post(settings, topic="land", title="Malba on road")
    assert res.status_code == 202, res.text
    event = _event(settings, res.json()["report_id"])
    assert event["extra"]["reporter_hint"] == {"topic": "land", "title": "Malba on road"}


def test_only_given_hints_are_stored(settings):
    res = _post(settings, topic="traffic")
    event = _event(settings, res.json()["report_id"])
    assert event["extra"]["reporter_hint"] == {"topic": "traffic"}


def test_no_hints_no_key(settings):
    event = _event(settings, _post(settings).json()["report_id"])
    assert "reporter_hint" not in event["extra"]


def test_hint_never_changes_categories(settings):
    hinted = _event(settings, _post(settings, topic="fire", text="Landslide near Gauchar")
                    .json()["report_id"])
    labels = [c["label"] for c in hinted["categories"]]
    assert "landslide" in labels and "fire" not in labels


def test_unknown_topic_refused(settings):
    assert _post(settings, topic="space").status_code == 422


def test_title_too_long_refused(settings):
    assert _post(settings, title="x" * 121).status_code == 422
    assert _post(settings, title="x" * 120).status_code == 202
