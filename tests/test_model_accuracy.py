"""The AI model categorizes every report first, so its accuracy can be checked (Omar 1 Dec 2026).

At intake the backend keeps the model's own 3 best labels (all labels, no threshold, keywords
ignored). Cards show its pick and confidence. The health page compares the model's first pick
with the moderator's final categories, over confirmed reports only."""

import asyncio

from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_fast_alert_gate import alerts, report

from cheqworld.db import tables as t
from cheqworld.main import create_app


class UnsureModel:
    """Says 'fire' 0.60, 'flood' 0.30, 'landslide' 0.20, the rest 0.01, for every text."""

    def scores(self, text):
        base = {"flood": 0.30, "landslide": 0.20, "cloudburst": 0.01, "fire": 0.60,
                "accident": 0.01}
        return dict(base)


def _ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False})


def call(s, method, path, json=None, params=None):
    with TestClient(create_app(s)) as client:
        return client.request(method, path, json=json, params=params, headers=MOD)


def _extra(s) -> list[dict]:
    async def go(conn):
        return [r[0] for r in await conn.execute(select(t.events.c.extra))]
    return asyncio.run(run(s, go))


def _accuracy(s) -> dict:
    from cheqworld.config_files import load_alert_rules
    from cheqworld.core.timeutil import utcnow
    from cheqworld.monitoring.service import snapshot
    rules = load_alert_rules(s.config_dir)
    assert rules  # loaded from the same config the API uses

    async def go(conn):
        return (await snapshot(conn, s, {}, "24h", utcnow()))["category_accuracy"]
    return asyncio.run(run(s, go))


def test_intake_keeps_the_models_top_three(fa, monkeypatch):
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda _s: UnsureModel())
    s = _ug(fa)
    report(s, "Landslide near the village, road blocked")
    [extra] = _extra(s)
    assert extra["category_model_top"] == [
        {"label": "fire", "score": 0.6}, {"label": "flood", "score": 0.3},
        {"label": "landslide", "score": 0.2}]


def test_model_pick_on_cards(fa, monkeypatch):
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda _s: UnsureModel())
    s = _ug(fa)
    report(s, "Landslide near the village, road blocked")
    [task] = call(s, "GET", "/v1/review/tasks").json()
    assert task["model_pick"] == {"label": "fire", "score": 0.6, "sure": False,
                                  "ticked": False}
    [g] = call(s, "GET", "/v1/review/unverified").json()
    assert g["model_pick"]["label"] == "fire"
    assert g["reports"][0]["model_pick"]["label"] == "fire"
    # the pre-ticks stay what the backend suggested: the unsure model label is not among them
    assert "fire" not in task["categories"]


def test_sure_model_pick_is_ticked(fa):
    s = _ug(fa)                      # AgreeingModel: 0.95 for hazard words in the text
    report(s, "Landslide near the village, road blocked")
    [task] = call(s, "GET", "/v1/review/tasks").json()
    assert task["model_pick"] == {"label": "landslide", "score": 0.95, "sure": True,
                                  "ticked": True}


def test_no_model_opinion_no_pick(fa, monkeypatch):
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model", lambda _s: None)
    s = _ug(fa)
    report(s, "Landslide near the village, road blocked")
    [task] = call(s, "GET", "/v1/review/tasks").json()
    assert task["model_pick"] is None


def test_accuracy_counts_only_confirmed_reports_with_a_model_opinion(fa, monkeypatch):
    s = _ug(fa)
    # 1: model right (landslide), confirmed as landslide + road blocked
    report(s, "Landslide near the village, road blocked", ip="10.0.0.1")
    # 2: model unsure and wrong (fire), confirmed as flood
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda _s: UnsureModel())
    report(s, "Water everywhere near the bridge, flood", lat=30.8, ip="10.0.0.2")
    # 3: rejected (does not count)
    report(s, "Forest fire behind the school", lat=30.3, lon=79.9, ip="10.0.0.3")
    # 4: from before the change: no model opinion stored (does not count)
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model", lambda _s: None)
    report(s, "Accident on the highway, bus fell", lat=30.95, lon=78.3, ip="10.0.0.4")
    groups = {tuple(g["categories"]): g for g in alerts(s)}
    by_first = {k[0]: g for k, g in groups.items()}
    ok = lambda r: r.status_code == 200 or print(r.text)  # noqa: E731
    assert ok(call(s, "POST", f"/v1/review/unverified/{by_first['landslide']['id']}/confirm",
                   {"basis": "called_officials", "categories": ["landslide", "road_blockage"]}))
    assert ok(call(s, "POST", f"/v1/review/unverified/{by_first['flood']['id']}/confirm",
                   {"basis": "called_officials", "categories": ["flood"]}))
    assert ok(call(s, "POST", f"/v1/review/unverified/{by_first['fire']['id']}/reject",
                   {"reason": "nothing there"}))
    assert ok(call(s, "POST", f"/v1/review/unverified/{by_first['accident']['id']}/confirm",
                   {"basis": "called_officials", "categories": ["accident"]}))
    acc = _accuracy(s)
    assert acc == {"decided": 2, "first_pick_leading": 1, "first_pick_any": 1,
                   "keywords_leading": 2, "unsure": 1}


def test_monitor_page_shows_the_accuracy_box(settings):
    with TestClient(create_app(settings)) as client:
        page = client.get("/monitor").text
    assert 'id="accuracy"' in page and "Category model vs your decisions" in page


def test_monitor_api_has_the_accuracy(fa):
    from apiutil import ADMIN_KEY
    with TestClient(create_app(fa)) as client:
        body = client.get("/v1/admin/monitor", headers={"X-API-Key": ADMIN_KEY}).json()
    assert body["category_accuracy"]["decided"] == 0


def test_old_reports_keep_working(fa):
    s = _ug(fa)
    report(s, "Landslide near the village, road blocked")

    async def drop(conn):
        await conn.execute(text("UPDATE events SET extra = extra - 'category_model_top'"))
    asyncio.run(run(s, drop))
    [task] = call(s, "GET", "/v1/review/tasks").json()
    assert task["model_pick"] is None
