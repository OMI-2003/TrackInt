"""Verified and Non-verified alerts (Omar 16 Dec 2026): official warnings (IMD, SACHET) and
earthquakes measured by USGS / EMSC are Verified at once and never wait for the moderator;
people's reports, satellite fires, news and GDACS are UNVERIFIED until the moderator confirms
them, or until a 2nd independent feed source reports the same hazard nearby. Spec:
docs/superpowers/specs/2026-12-16-verified-alerts-design.md"""

import asyncio
from datetime import UTC, datetime, timedelta

from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from test_api_suggestions import (
    feed,
    news,
    sg,  # noqa: F401  (fixture)
)
from test_fast_alert_gate import report
from test_feed_part_a import ingest_items, official
from test_imd_warnings import live
from test_risk import firms_fire, usgs_quake

from cheqworld.alerts.verification import corroborating_sources, is_verified_source
from cheqworld.config_files import load_alert_rules
from cheqworld.connectors.usgs import parse_usgs
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.db import tables as t
from cheqworld.main import create_app
from cheqworld.schemas.common import SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

NOW_Q = datetime.now(UTC)


def tasks_of(s, source_id: str) -> int:
    async def go(conn):
        rt, e, r = t.review_tasks, t.events, t.raw_items
        return (await conn.execute(select(func.count()).select_from(
            rt.join(e, e.c.id == rt.c.event_id).join(r, r.c.id == e.c.raw_item_id))
            .where(r.c.source_id == source_id))).scalar_one()
    return asyncio.run(run(s, go))


def gdacs(key: str = "g1") -> RawItem:
    now = datetime.now(UTC)
    return RawItem(source=SourceRef(id="gdacs", name="GDACS", type=SourceType.OFFICIAL_AGENCY),
                   report_type=ReportType.FEED_ITEM, external_id=key,
                   original_text="Flood alert in Chamoli district, Uttarakhand",
                   timestamps=Timestamps(received_at=now, retrieved_at=now,
                                         event_time=now + timedelta(hours=1)),
                   content_hash=key, extra={"alert_level": "Orange"})


# ------------------------------------------------------------------ Task 1: config + pipeline
def test_verified_source_list_from_config(settings):
    rules = load_alert_rules(settings.config_dir)
    for src in ("imd_district_warning", "sachet", "usgs_earthquakes", "emsc_earthquakes"):
        assert is_verified_source(rules, src), src
    for src in ("nasa_firms", "gdelt", "gdacs", "community"):
        assert not is_verified_source(rules, src), src


def test_pipeline_makes_no_task_for_a_verified_source(sg):  # noqa: F811
    s = sg.model_copy(update={"sources_use_permitted": "sachet,imd_district_warning"})
    # an IMD issue time 6 h ahead = "from the future" (temporal_inconsistency), which used to
    # put every IMD warning in the moderator's list
    ahead = (datetime.now(UTC) + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ingest_items(s, [live(d1=("15", 3))(ahead), official("w1", "Severe")])
    assert tasks_of(s, "imd_district_warning") == 0
    assert tasks_of(s, "sachet") == 0


def test_pipeline_still_makes_a_task_for_gdacs(sg):  # noqa: F811
    s = sg.model_copy(update={"sources_use_permitted": "gdacs"})
    ingest_items(s, [gdacs()])
    assert tasks_of(s, "gdacs") == 1


# ------------------------------------------------------------------ Task 2: public items
FIRE_NEWS = "Forest fire near Joshimath, smoke over the hills"    # Joshimath 30.55, 79.56


def by_source(s, source_id: str) -> dict:
    [item] = [a for a in feed(s) if (a.get("source") or {}).get("id") == source_id]
    return item


def both(s):
    return s.model_copy(update={"sources_use_permitted": "nasa_firms,gdelt,imd_district_warning,"
                                                         "sachet,usgs_earthquakes"})


def sql(s, statement, **params):
    async def go(conn):
        await conn.execute(text(statement), params)
    asyncio.run(run(s, go))


def test_imd_item_is_verified_official(sg):  # noqa: F811
    s = sg.model_copy(update={"sources_use_permitted": "imd_district_warning"})
    ingest_items(s, [live(d1=("15", 3))("2026-12-14T10:00:00Z")])
    item = by_source(s, "imd_district_warning")
    assert (item["verification"], item["verified_by"]) == ("verified", "official_source")
    assert item["label"].startswith("VERIFIED - official warning")
    assert item["state"] == "verified"
    assert "not confirmation of damage" in item["label"]
    assert "सत्यापित" in item["label"]          # no lang = both languages
    with TestClient(create_app(s)) as client:
        hi = client.get("/v1/alerts", params={"lang": "hi"}).json()["alerts"][0]
    assert hi["label"].startswith("सत्यापित")


def test_usgs_quake_is_verified(sg):  # noqa: F811
    s = sg.model_copy(update={"sources_use_permitted": "usgs_earthquakes"})
    quake = usgs_quake(4.6, 79.3, 30.4, "q1")
    ingest_items(s, parse_usgs({"features": [quake]}, NOW_Q, is_mock=False))
    item = by_source(s, "usgs_earthquakes")
    assert (item["verification"], item["verified_by"]) == ("verified", "official_source")
    assert item["label"].startswith("VERIFIED - earthquake measured by")


def test_firms_fire_alone_is_unverified(sg):  # noqa: F811
    ingest_items(sg, [firms_fire(30.5, 79.5)])
    item = by_source(sg, "nasa_firms")
    assert (item["verification"], item["verified_by"], item["corroborated_by"]) == (
        "unverified", None, [])
    assert item["label"].startswith("UNVERIFIED - satellite fire")
    assert item["state"] == "not_verified"


def test_fire_plus_news_within_10km_is_verified_two_sources(sg):  # noqa: F811
    s = both(sg)
    ingest_items(s, [firms_fire(30.5, 79.5), news("n1", FIRE_NEWS)])
    fire, story = by_source(s, "nasa_firms"), by_source(s, "gdelt")
    assert (fire["verification"], fire["verified_by"]) == ("verified", "two_sources")
    assert fire["corroborated_by"] == ["GDELT"]
    assert fire["label"].startswith("VERIFIED - reported by 2 sources (NASA FIRMS (VIIRS), GDELT)")
    assert "not ground-confirmed" in fire["label"]
    assert (story["verified_by"], story["corroborated_by"]) == ("two_sources",
                                                                ["NASA FIRMS (VIIRS)"])


def test_two_firms_fires_do_not_verify_each_other(sg):  # noqa: F811
    ingest_items(sg, [firms_fire(30.5, 79.5), firms_fire(30.51, 79.5)])
    assert {a["verification"] for a in feed(sg)} == {"unverified"}


def test_fire_and_news_15km_apart_stay_unverified(sg):  # noqa: F811
    s = both(sg)
    ingest_items(s, [firms_fire(30.40, 79.56), news("n1", FIRE_NEWS)])
    assert by_source(s, "nasa_firms")["verification"] == "unverified"


def test_fire_and_news_30h_apart_stay_unverified(sg):  # noqa: F811
    s = both(sg)
    ingest_items(s, [firms_fire(30.5, 79.5), news("n1", FIRE_NEWS, hours_ago=30)])
    assert by_source(s, "nasa_firms")["verification"] == "unverified"


def test_news_about_another_hazard_does_not_verify_a_fire(sg):  # noqa: F811
    s = both(sg)
    ingest_items(s, [firms_fire(30.5, 79.5), news("n1", "Landslide near Joshimath, road shut")])
    assert by_source(s, "nasa_firms")["verification"] == "unverified"


def test_rejected_item_does_not_corroborate(sg):  # noqa: F811
    s = both(sg)
    ingest_items(s, [firms_fire(30.5, 79.5), news("n1", FIRE_NEWS)])
    sql(s, "UPDATE events e SET review_decision = 'reject' FROM raw_items r "
           "WHERE r.id = e.raw_item_id AND r.source_id = 'gdelt'")
    assert by_source(s, "nasa_firms")["verification"] == "unverified"


def test_item_without_point_is_unverified_without_error(sg):  # noqa: F811
    s = both(sg)
    ingest_items(s, [firms_fire(30.5, 79.5), news("n1", FIRE_NEWS)])
    sql(s, "UPDATE events e SET location = NULL FROM raw_items r "
           "WHERE r.id = e.raw_item_id AND r.source_id = 'nasa_firms'")
    rules = load_alert_rules(s.config_dir)

    async def go(conn):
        from cheqworld.db import repo
        evs = await repo.load_events(conn, repo.events_select())
        return await corroborating_sources(conn, s, rules, evs)
    found = asyncio.run(run(s, go))
    assert all(v == [] for v in found.values())


def test_people_report_near_a_fire_does_not_verify_it(sg):  # noqa: F811
    ingest_items(sg, [firms_fire(30.5, 79.5)])
    report(sg, "Forest fire near the village, smoke everywhere", lat=30.5, lon=79.5)
    assert by_source(sg, "nasa_firms")["verification"] == "unverified"


def test_group_carries_verification(sg):  # noqa: F811
    report(sg, "Landslide near the village, road blocked", lat=30.5, lon=79.5)
    [group] = [a for a in feed(sg) if a["kind"] == "unverified_report"]
    assert (group["verification"], group["verified_by"]) == ("unverified", None)


# ------------------------------------------------------------------ Task 3: review API
def call(s, method, path, json=None):
    from apiutil import MOD
    with TestClient(create_app(s)) as client:
        return client.request(method, path, json=json, headers=MOD)


def event_of(s, source_id: str) -> str:
    async def go(conn):
        e, r = t.events, t.raw_items
        return (await conn.execute(select(e.c.id).join(r, r.c.id == e.c.raw_item_id)
                                   .where(r.c.source_id == source_id))).scalar_one()
    return asyncio.run(run(s, go))


def old_task(s, event_id: str) -> str:
    """A pending task like the ones IMD warnings got before 16 Dec 2026."""
    from cheqworld.db import repo
    from cheqworld.schemas.records import ReviewTask
    task = ReviewTask(event_id=event_id, reasons=["temporal_inconsistency"], priority="normal",
                      is_mock=False)
    asyncio.run(run(s, lambda c: repo.insert_review_task(c, task)))
    return task.id


def test_suggestions_say_verified_and_by_whom(sg):  # noqa: F811
    s = both(sg)
    ingest_items(s, [live(d1=("15", 3))("2026-12-14T10:00:00Z"), firms_fire(30.5, 79.5),
                     news("n1", FIRE_NEWS), firms_fire(30.28, 79.16)])
    res = call(s, "GET", "/v1/review/suggestions")
    assert res.status_code == 200, res.text
    got = {(x["source"]["id"], x["verified"], x["verified_by"], tuple(x["corroborated_by"]))
           for x in res.json()}
    assert got == {("imd_district_warning", True, "official_source", ()),
                   ("nasa_firms", True, "two_sources", ("GDELT",)),
                   ("gdelt", True, "two_sources", ("NASA FIRMS (VIIRS)",)),
                   ("nasa_firms", False, None, ())}
    labels = {x["label"] for x in res.json()}
    assert any(x.startswith("UNVERIFIED - satellite fire") for x in labels)


def test_needs_me_now_hides_pending_task_of_imd(sg):  # noqa: F811
    s = sg.model_copy(update={"sources_use_permitted": "imd_district_warning"})
    ingest_items(s, [live(d1=("15", 3))("2026-12-14T10:00:00Z")])
    eid = event_of(s, "imd_district_warning")
    task = old_task(s, eid)
    now = call(s, "GET", "/v1/review/now?limit=200").json()
    assert all(x.get("task", {}).get("id") != task for x in now), now
    async def status(conn):
        return (await conn.execute(select(t.review_tasks.c.status).where(
            t.review_tasks.c.id == task))).scalar_one()
    assert asyncio.run(run(s, status)) == "pending"           # hidden, not closed
    assert by_source(s, "imd_district_warning")["verification"] == "verified"   # pin stays


def test_needs_me_now_keeps_gdacs_task(sg):  # noqa: F811
    s = sg.model_copy(update={"sources_use_permitted": "gdacs"})
    ingest_items(s, [gdacs()])
    now = call(s, "GET", "/v1/review/now?limit=200").json()
    assert any(x["kind"] == "task" for x in now)


def test_confirm_still_works_on_a_verified_item(sg):  # noqa: F811
    s = sg.model_copy(update={"sources_use_permitted": "imd_district_warning"})
    ingest_items(s, [live(d1=("15", 3))("2026-12-14T10:00:00Z")])
    eid = event_of(s, "imd_district_warning")
    res = call(s, "POST", f"/v1/review/suggestions/{eid}/confirm",
               {"basis": "called_officials", "timing": "LIVE", "categories": ["heavy_rain"]})
    assert res.status_code == 200, res.text
    [pin] = feed(s)
    assert (pin["kind"], pin["verification"], pin["verified_by"]) == (
        "moderated_incident", "verified", "moderator")


# ------------------------------------------------------------------ review fixes (17 Dec 2026)
def test_quake_near_the_border_still_waits_for_the_moderator(sg):  # noqa: F811
    """Review I1: a quake within ~1 km of the state line is hidden until a moderator decides
    whether it is inside; a verified source must not take that question away."""
    s = sg.model_copy(update={"sources_use_permitted": "usgs_earthquakes"})
    quake = usgs_quake(4.6, 79.5, 30.996, "q-border")          # ~0.4 km from the line at 31.0
    ingest_items(s, parse_usgs({"features": [quake]}, NOW_Q, is_mock=False))
    assert tasks_of(s, "usgs_earthquakes") == 1
    now = call(s, "GET", "/v1/review/now?limit=200").json()
    assert any(x["kind"] == "task" for x in now)
    [row] = call(s, "GET", "/v1/review/suggestions").json()
    assert row["shown"] is False and row["verified"] is True


def test_not_permitted_source_does_not_corroborate(sg):  # noqa: F811
    """Review I3: only items the public map may show count as a 2nd source."""
    s = sg.model_copy(update={"sources_use_permitted": "nasa_firms"})   # GDELT switched off
    ingest_items(s, [firms_fire(30.5, 79.5), news("n1", FIRE_NEWS)])
    assert by_source(s, "nasa_firms")["verification"] == "unverified"


def test_outside_coverage_item_does_not_corroborate(sg):  # noqa: F811
    s = both(sg)
    ingest_items(s, [firms_fire(30.5, 79.5), news("n1", FIRE_NEWS)])
    sql(s, "UPDATE events e SET location_quality = 'outside_coverage' FROM raw_items r "
           "WHERE r.id = e.raw_item_id AND r.source_id = 'gdelt'")
    assert by_source(s, "nasa_firms")["verification"] == "unverified"


def test_two_source_fire_label_never_claims_a_moderator_check(settings):
    labels = load_alert_rules(settings.config_dir).verification["labels"]
    for key in ("two_sources", "two_sources_fire"):
        assert "not checked by a moderator" in labels[key]["en"].lower(), key
        assert "मॉडरेटर ने जाँच नहीं की" in labels[key]["hi"], key
