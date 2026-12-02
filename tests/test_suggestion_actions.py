"""The moderator's control over API suggestions (Omar 2 Dec 2026): a list of them with why one is
not on the map, and three actions - Confirm (a Verified alert replaces it), Take down (off the
map at once, with a reason) and Update (title, description, severity, categories; it stays a
suggestion). News never gets its article's words back."""

import asyncio

from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_api_suggestions import feed, ingest_items, news, sg  # noqa: F401 - fixture
from test_risk import firms_fire

from cheqworld.db import tables as t
from cheqworld.main import create_app


def call(s, method, path, json=None, headers=MOD):
    with TestClient(create_app(s)) as client:
        return client.request(method, path, json=json, headers=headers)


def rows(s, query) -> list[dict]:
    async def go(conn):
        return [dict(r) for r in (await conn.execute(query)).mappings()]
    return asyncio.run(run(s, go))


def test_list_shows_every_suggestion_with_why_not(sg):  # noqa: F811
    ingest_items(sg, [firms_fire(30.5, 79.5), news("n1", "Landslide near Gauchar"),
                      news("n2", "Landslide between Gauchar and Joshimath")])
    res = call(sg, "GET", "/v1/review/suggestions")
    assert res.status_code == 200, res.text
    items = res.json()
    shown = [x for x in items if x["shown"]]
    assert sorted(x["source_kind"] for x in shown) == ["news", "satellite_fire"]
    assert items[0]["shown"] is True                       # shown first
    hidden = [x for x in items if not x["shown"]]
    assert len(hidden) == 1 and "one clear" in hidden[0]["why_not"]
    for x in shown:
        assert {"event_id", "task_id", "title", "categories", "model_pick", "severity",
                "ends_at", "updated_by_moderator", "place_name"} <= set(x)


def test_confirm_makes_a_verified_incident(sg):  # noqa: F811
    ingest_items(sg, [news("n3", "Landslide near Gauchar")])
    [item] = feed(sg)
    res = call(sg, "POST", f"/v1/review/suggestions/{item['id']}/confirm",
               {"basis": "called_officials", "timing": "LIVE", "categories": ["landslide"]})
    assert res.status_code == 200, res.text
    [pin] = feed(sg)
    assert pin["kind"] == "moderated_incident" and pin["categories"] == ["landslide"]


def test_take_down_removes_it_at_once(sg):  # noqa: F811
    ingest_items(sg, [firms_fire(30.5, 79.5)])
    [item] = feed(sg)
    bad = call(sg, "POST", f"/v1/review/suggestions/{item['id']}/take-down", {"reason": "x"})
    assert bad.status_code == 422
    res = call(sg, "POST", f"/v1/review/suggestions/{item['id']}/take-down",
               {"reason": "Crop burning, checked with forest office"})
    assert res.status_code == 200, res.text
    assert feed(sg) == []
    [task] = rows(sg, select(t.review_tasks).where(t.review_tasks.c.event_id == item["id"]))
    assert (task["status"], task["decision"]) == ("done", "reject")
    assert rows(sg, select(t.audit_log).where(t.audit_log.c.action == "suggestion.taken_down"))


def test_take_down_without_a_review_task(sg):  # noqa: F811
    ingest_items(sg, [news("n4", "Landslide near Gauchar")])
    [item] = feed(sg)

    async def drop(conn):
        await conn.execute(text("DELETE FROM review_tasks WHERE event_id = :e"), {"e": item["id"]})
    asyncio.run(run(sg, drop))
    res = call(sg, "POST", f"/v1/review/suggestions/{item['id']}/take-down",
               {"reason": "Old story, not current"})
    assert res.status_code == 200, res.text
    assert feed(sg) == []


def test_update_changes_the_pin_and_keeps_it_a_suggestion(sg):  # noqa: F811
    ingest_items(sg, [news("n5", "Landslide near Gauchar, houses damaged")])
    [item] = feed(sg)
    bad = call(sg, "POST", f"/v1/review/suggestions/{item['id']}/update",
               {"categories": ["tsunami"]})
    assert bad.status_code == 422
    res = call(sg, "POST", f"/v1/review/suggestions/{item['id']}/update",
               {"title": "Road damaged near Gauchar", "summary": "PWD team on site.",
                "severity": "high", "categories": ["road_blockage", "landslide"]})
    assert res.status_code == 200, res.text
    [pin] = feed(sg)
    assert (pin["kind"], pin["title"], pin["summary"]) == (
        "api_suggestion", "Road damaged near Gauchar", "PWD team on site.")
    assert pin["categories"] == ["landslide", "road_blockage"]
    assert pin["updated_by_moderator"] is True and "houses damaged" not in str(pin)
    assert rows(sg, select(t.audit_log).where(t.audit_log.c.action == "suggestion.updated"))


def test_actions_need_a_moderator(sg):  # noqa: F811
    ingest_items(sg, [firms_fire(30.5, 79.5)])
    [item] = feed(sg)
    assert call(sg, "GET", "/v1/review/suggestions", headers={}).status_code == 401
    assert call(sg, "POST", f"/v1/review/suggestions/{item['id']}/take-down",
                {"reason": "nothing there"}, headers={}).status_code == 401


def test_actions_on_an_unknown_or_hidden_item_refused(sg):  # noqa: F811
    assert call(sg, "POST", "/v1/review/suggestions/nope/update",
                {"title": "x y z"}).status_code == 404
    ingest_items(sg, [firms_fire(28.5, 77.5)])               # outside Uttarakhand
    async def eid(conn):
        return (await conn.execute(select(t.events.c.id))).scalar_one()
    outside = asyncio.run(run(sg, eid))
    assert call(sg, "POST", f"/v1/review/suggestions/{outside}/update",
                {"title": "x y z"}).status_code == 409


def test_list_has_the_current_official_warning(sg):  # noqa: F811
    """Review I2: a CAP Update flagged as a near-copy of the warning it replaces is the live
    warning on the map, so it must be in the moderator's list too."""
    from datetime import UTC, datetime, timedelta

    from test_cap import T0, ref
    from test_cap import cap_xml as cx
    from test_feed_part_a import ingest_items as ingest

    from cheqworld.connectors.sachet import cap_to_raw_item, parse_cap
    raws = [cap_to_raw_item(parse_cap(x), x, datetime.now(UTC), is_mock=False)
            for x in (cx("A1"), cx("U1", "Update", T0 + timedelta(hours=1), ref("A1")))]
    ingest(sg, raws)

    async def mark(conn):
        await conn.execute(text(
            "UPDATE events SET duplicate_of = (SELECT id FROM events WHERE raw_item_id = :a), "
            "duplicate_method = 'near_text' WHERE raw_item_id = :u"),
            {"a": raws[0].id, "u": raws[1].id})
    asyncio.run(run(sg, mark))
    [on_map] = feed(sg)
    listed = {x["event_id"]: x for x in call(sg, "GET", "/v1/review/suggestions").json()}
    assert on_map["id"] in listed and listed[on_map["id"]]["shown"] is True
