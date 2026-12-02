"""PostgreSQL persistence + PostGIS query tests (run against a throwaway, migrated database)."""

import asyncio
from datetime import timedelta

import pytest
from dbutil import truncate_all
from sqlalchemy import func, select

from cheqworld.alerts.service import current_alerts
from cheqworld.auth import Actor
from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.config_files import load_alert_rules
from cheqworld.core.enums import (
    EventTiming,
    LifecycleState,
    ReportType,
    ReviewDecision,
    Role,
    SourceType,
)
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import utcnow
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.geo.facilities import nearby_facilities
from cheqworld.geo.routing import hazards_near_route
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.jobs.runner import run_connector
from cheqworld.mock_seed import clear
from cheqworld.review import service
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import Facility, Incident, Place, RawItem

pytestmark = pytest.mark.anyio

COMMUNITY = SourceRef(id="community", name="Community report", type=SourceType.USER_REPORT)
OSM = SourceRef(id="osm_geofabrik", name="OpenStreetMap", type=SourceType.RECOGNIZED_ORG,
                attribution="(c) OpenStreetMap contributors", licence="ODbL-1.0")


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url, mock_mode=True)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


def report(text, lat=None, lon=None, hint=None, mock=False) -> RawItem:
    return RawItem(
        source=COMMUNITY, report_type=ReportType.TEXT, original_text=text,
        submitted_location=GeoPoint.from_latlon(lat, lon) if lat is not None else None,
        location_accuracy_m=30 if lat is not None else None,
        timestamps=Timestamps(received_at=utcnow()), reporter_timing_hint=hint,
        content_hash=content_hash(text, [], None), is_mock=mock)


async def test_ingest_roundtrip_preserves_original_and_creates_review(ctx):
    raw = report("Landslide near Joshimath, road blocked right now", 30.555, 79.565,
                 EventTiming.LIVE)
    event = await ingest(ctx, raw)

    async with ctx.engine.connect() as conn:
        loaded = await repo.get_event(conn, event.id)
        stored_raw = await repo.get_raw_item(conn, raw.id)
        tasks = (await conn.execute(select(t.review_tasks)
                                    .where(t.review_tasks.c.event_id == event.id))).all()
        audits = (await conn.execute(select(t.audit_log)
                                     .where(t.audit_log.c.target_id == event.id))).all()

    assert stored_raw.original_text == raw.original_text  # original kept unchanged
    assert stored_raw.timestamps.received_at == raw.timestamps.received_at
    assert loaded.location.point.coordinates == pytest.approx([79.565, 30.555])
    assert loaded.timing.classification == EventTiming.LIVE
    assert {"landslide", "road_blockage"} <= {c.label for c in loaded.categories}
    assert loaded.review.required and "community_report_requires_review" in loaded.review.reasons
    assert loaded.review.task_id == tasks[0].id and len(tasks) == 1
    assert len(audits) == 1
    assert loaded.source.type == "user_report"


async def test_exact_and_near_duplicates(ctx):
    first = await ingest(ctx, report("Landslide blocks highway near Joshimath, vehicles stranded",
                                     30.555, 79.565))
    exact = await ingest(ctx, report("landslide blocks highway near joshimath vehicles stranded!",
                                     30.556, 79.566))
    # different wording (Jaccard ~0.90), within 5 km -> near duplicate
    near = await ingest(ctx, report(
        "Landslide blocks the highway near Joshimath, vehicles stranded", 30.557, 79.566))
    # similar wording but ~62 km away: outside DUPLICATE_RADIUS_M -> not a duplicate
    far = await ingest(ctx, report("Landslide blocks highway near Joshimath, vehicles stranded "
                                   "there", 30.0, 79.6))
    assert exact.duplicate.duplicate_of == first.id and exact.duplicate.method == "exact_hash"
    assert near.duplicate.duplicate_of == first.id and near.duplicate.method == "near_text"
    assert not near.duplicate.independent
    assert far.duplicate.duplicate_of is None and far.duplicate.independent


async def test_gazetteer_resolution_from_place_names(ctx):
    async with ctx.engine.begin() as conn:
        await repo.upsert_places(conn, [
            Place(place_key="t:joshimath", name="Joshimath", alt_names=["जोशीमठ"],
                  names_lower=["joshimath", "जोशीमठ"], kind="town",
                  location=GeoPoint.from_latlon(30.555, 79.565), source=OSM),
            Place(place_key="t:almora", name="Almora", names_lower=["almora"], kind="town",
                  location=GeoPoint.from_latlon(29.597, 79.659), source=OSM),
        ])
    one = await ingest(ctx, report("जोशीमठ में भूस्खलन"))
    two = await ingest(ctx, report("Smoke between Joshimath and Almora"))
    assert one.location.method == "gazetteer" and one.location.quality == "approximate"
    assert one.location.point.coordinates == pytest.approx([79.565, 30.555])
    assert two.location.quality == "ambiguous" and two.location.point is None
    async with ctx.engine.connect() as conn:
        reloaded = await repo.get_event(conn, two.id)
    assert {c.name for c in reloaded.location.candidates} == {"Joshimath", "Almora"}


async def test_nearby_facilities_uses_postgis_distance(ctx):
    def fac(key, kind, lat, lon, mock=False):
        return Facility(facility_key=key, name=key, kind=kind,
                        location=GeoPoint.from_latlon(lat, lon), source=OSM, is_mock=mock)

    async with ctx.engine.begin() as conn:
        await repo.upsert_facilities(conn, [
            fac("near-hospital", "hospital", 30.3200, 78.0400),
            fac("far-hospital", "hospital", 30.5550, 79.5650),        # ~100 km away
            fac("police", "police", 30.3170, 78.0330),
            fac("mock-hospital", "hospital", 30.3166, 78.0323, mock=True),
        ])
        # upsert is idempotent on the stable key
        await repo.upsert_facilities(conn, [fac("near-hospital", "hospital", 30.3200, 78.0400)])
        count = (await conn.execute(select(func.count()).select_from(t.facilities))).scalar_one()

        res = await nearby_facilities(conn, lat=30.3165, lon=78.0322, kinds=["hospital"],
                                      radius_m=20_000, limit=10, mock_mode=False)
        with_mock = await nearby_facilities(conn, lat=30.3165, lon=78.0322, kinds=None,
                                            radius_m=20_000, limit=10, mock_mode=True)
    assert count == 4
    assert [f["facility_key"] for f in res] == ["near-hospital"]  # far one and mock excluded
    assert 800 < res[0]["distance_m"] < 900  # PostGIS geography distance (~844 m)
    assert res[0]["availability"] == "unknown"
    assert {f["facility_key"] for f in with_mock} == {"near-hospital", "police", "mock-hospital"}


async def test_route_hazard_overlay(ctx):
    now = utcnow()

    def incident(title, lat, lon, published=True):
        return Incident(title=title, timing=EventTiming.LIVE,
                        location=GeoPoint.from_latlon(lat, lon),
                        state=LifecycleState.PRELIMINARY, published=published,
                        publish_label="Preliminary", created_by="mod1",
                        created_at=now, updated_at=now)

    async with ctx.engine.begin() as conn:
        # Public places are rounded to about 1 km (bug audit 30 Nov 2026): 30.006 -> 30.01.
        await repo.insert_incident(conn, incident("near route", 30.006, 78.05))
        await repo.insert_incident(conn, incident("far from route", 30.2, 78.05))
        await repo.insert_incident(conn, incident("unpublished", 30.001, 78.05, published=False))
        line = [[78.0, 30.0], [78.1, 30.0]]
        hazards = await hazards_near_route(conn, ctx.settings, rules_for(), line)
    assert [h["title"] for h in hazards] == ["near route"]
    assert 1100 < hazards[0]["distance_from_route_m"] < 1125   # from the rounded point


def rules_for():
    return load_alert_rules(PROJECT_ROOT / "config")


async def test_mock_connector_feeds_alerts_with_labels(ctx, registry):
    result = await run_connector(ctx, registry, "sachet", mock=True, triggered_by="test")
    again = await run_connector(ctx, registry, "sachet", mock=True, triggered_by="test")
    assert result["new"] == 1 and again["skipped_existing"] == 1

    async with ctx.engine.connect() as conn:
        feed = await current_alerts(conn, ctx.settings, rules_for(), registry)
        jobs = (await conn.execute(select(t.jobs))).mappings().all()
    [alert] = feed["alerts"]
    assert (alert["kind"], alert["source_kind"]) == ("api_suggestion", "official_warning")
    assert alert["is_mock"] and alert["label"].startswith("MOCK DATA")
    assert "not confirmation of damage" in alert["label"]
    assert "does NOT mean" in feed["notice"]
    assert {j["status"] for j in jobs} == {"succeeded"}

    real = Settings(_env_file=None, database_url=ctx.settings.database_url, mock_mode=False)
    async with ctx.engine.connect() as conn:
        feed = await current_alerts(conn, real, rules_for(), registry)
    assert feed["alerts"] == []  # mock data never shown when MOCK_MODE=false


async def test_expired_official_items_are_not_shown(ctx, registry):
    await run_connector(ctx, registry, "sachet", mock=True, triggered_by="test")
    async with ctx.engine.begin() as conn:
        await conn.execute(t.raw_items.update().values(expires_at=utcnow() - timedelta(hours=1)))
        feed = await current_alerts(conn, ctx.settings, rules_for(), registry)
    assert feed["alerts"] == []


async def test_clear_mock_removes_only_mock_rows(ctx):
    real = await ingest(ctx, report("Bridge damaged at Pithoragarh market"))
    await ingest(ctx, report("[MOCK] bridge test", mock=True))
    counts = await clear(ctx.engine)
    async with ctx.engine.connect() as conn:
        remaining = (await conn.execute(select(t.events.c.id))).scalars().all()
    assert counts["raw_items"] == 1 and remaining == [real.id]


# ---------- Concurrency: row locks on moderator actions ----------

def _decide_kwargs(decision, incident_id=None):
    return dict(decision=decision, notes=None, incident_id=incident_id, stance="supports",
                title=None, timing_override=None, confirmed_categories=None,
                location_override=None)


async def _in_tx_holding_lock(ctx, fn, hold_s=0.3):
    """Run fn(conn) in its own transaction and keep it open briefly, so a concurrent attempt
    on the same row must wait for the lock. Returns the result or 'conflict'."""
    try:
        async with ctx.engine.begin() as conn:
            result = await fn(conn)
            await asyncio.sleep(hold_s)
            return result
    except service.Conflict:
        return "conflict"


async def test_concurrent_decisions_on_one_task_create_one_incident(ctx):
    ev = await ingest(ctx, report("Landslide near Joshimath, road blocked", 30.555, 79.565,
                                  EventTiming.LIVE))
    rules = rules_for()

    def attempt(name):
        return _in_tx_holding_lock(ctx, lambda conn: service.decide(
            conn, rules, ev.review.task_id, Actor(id=name, role=Role.MODERATOR),
            **_decide_kwargs(ReviewDecision.CREATE_INCIDENT)))

    results = await asyncio.gather(attempt("mod1"), attempt("mod2"))
    assert sorted(r == "conflict" for r in results) == [False, True]
    async with ctx.engine.connect() as conn:
        count = (await conn.execute(select(func.count()).select_from(t.incidents))).scalar_one()
    assert count == 1


async def test_concurrent_duplicate_evidence_returns_conflict(ctx):
    first = await ingest(ctx, report("Landslide near Joshimath, road blocked", 30.555, 79.565,
                                     EventTiming.LIVE))
    second = await ingest(ctx, report("Debris on the Joshimath road", 30.556, 79.566,
                                      EventTiming.LIVE))
    mod = Actor(id="mod1", role=Role.MODERATOR)
    async with ctx.engine.begin() as conn:
        created = await service.decide(conn, rules_for(), first.review.task_id, mod,
                                       **_decide_kwargs(ReviewDecision.CREATE_INCIDENT))
    incident_id = created["incident_id"]

    def attempt():
        return _in_tx_holding_lock(ctx, lambda conn: service.add_evidence(
            conn, incident_id, second.id, mod, stance="supports", note=None))

    results = await asyncio.gather(attempt(), attempt())
    assert sorted(r == "conflict" for r in results) == [False, True]
    async with ctx.engine.connect() as conn:
        incident = await repo.get_incident(conn, incident_id)
    assert {e.event_id for e in incident.evidence} == {first.id, second.id}
