"""End-to-end API flow against PostgreSQL/PostGIS:
report -> review queue -> incident + evidence -> publish -> human verification -> alerts."""

import asyncio

import pytest
from dbutil import truncate_all
from fastapi.testclient import TestClient
from sqlalchemy import select

from cheqworld.auth import hash_key
from cheqworld.config import Settings
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.main import create_app
from cheqworld.schemas.common import GeoPoint, SourceRef
from cheqworld.schemas.records import Facility

MOD_KEY, ADMIN_KEY = "test-moderator-key-123", "test-admin-key-456"
MOD = {"X-API-Key": MOD_KEY}


async def _run(settings, fn):
    engine = create_engine(settings)
    try:
        async with engine.begin() as conn:
            return await fn(conn)
    finally:
        await engine.dispose()


@pytest.fixture
def settings(pg_url, tmp_path):
    asyncio.run(truncate_all(pg_url))
    return Settings(
        _env_file=None,
        database_url=pg_url,
        mock_mode=False,
        media_store_dir=tmp_path / "media",
        api_keys=f"moderator:mod1:{hash_key(MOD_KEY)},admin:adm1:{hash_key(ADMIN_KEY)}",
    )


def test_health_and_readiness(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json()["status"] == "ok"
        ready = client.get("/health/ready")
        assert ready.status_code == 200, ready.text
        body = ready.json()
        assert body["status"] == "ready" and body["schema_revision"] == body["expected_revision"]
        assert body["postgis"]


def test_report_review_incident_publish_verify_flow(settings):
    with TestClient(create_app(settings)) as client:
        # 1. Two community reports (text + photo) - both must wait for review.
        r1 = client.post("/v1/reports", data={
            "report_type": "text", "text": "Landslide near Joshimath, road blocked right now",
            "lat": "30.555", "lon": "79.565", "accuracy_m": "20", "timing_hint": "LIVE"})
        assert r1.status_code == 202, r1.text
        assert r1.json()["status"] == "received_pending_review"
        photo = b"\xff\xd8\xff\xe0fake-jpeg-bytes"
        r2 = client.post("/v1/reports",
                         data={"report_type": "photo", "text": "Debris on the highway",
                               "lat": "30.556", "lon": "79.566", "timing_hint": "LIVE"},
                         files={"file": ("road.jpg", photo, "image/jpeg")})
        assert r2.status_code == 202, r2.text
        ev1, ev2 = r1.json()["event_id"], r2.json()["event_id"]

        # Nothing is public before moderation; the notice is always present.
        alerts = client.get("/v1/alerts").json()
        assert alerts["alerts"] == [] and "does NOT mean" in alerts["notice"]
        assert any(s["id"] == "sachet" and s["freshness"] == "unavailable"
                   for s in alerts["sources"])

        # 2. Moderator-only endpoints require a key.
        assert client.get("/v1/review/tasks").status_code == 401
        tasks = client.get("/v1/review/tasks", headers=MOD).json()
        by_event = {tk["event_id"]: tk for tk in tasks}
        assert set(by_event) == {ev1, ev2}
        assert tasks[0]["priority"] == "high"  # landslide = high impact, sorted first

        # Original evidence is retrievable unchanged.
        media = client.get(f"/v1/events/{ev2}/media/0", headers=MOD)
        assert media.status_code == 200 and media.content == photo
        detail = client.get(f"/v1/events/{ev1}", headers=MOD).json()
        assert detail["raw_item"]["original_text"].startswith("Landslide near Joshimath")

        # 3. Claim + create incident from the first report.
        t1 = by_event[ev1]["id"]
        assert client.post(f"/v1/review/tasks/{t1}/claim", headers=MOD).status_code == 200
        assert client.post(f"/v1/review/tasks/{t1}/claim", headers=MOD).status_code == 409
        d1 = client.post(f"/v1/review/tasks/{t1}/decision", headers=MOD, json={
            "decision": "create_incident", "confirmed_categories": ["landslide", "road_blockage"],
            "notes": "Matches photo report", "title": "Landslide blocks road near Joshimath"})
        assert d1.status_code == 200, d1.text
        incident_id = d1.json()["incident_id"]

        # 4. Link the photo report as supporting evidence.
        t2 = by_event[ev2]["id"]
        d2 = client.post(f"/v1/review/tasks/{t2}/decision", headers=MOD, json={
            "decision": "link_to_incident", "incident_id": incident_id, "stance": "supports"})
        assert d2.status_code == 200, d2.text

        # 5. Publish -> appears as Preliminary (not verified).
        pub = client.post(f"/v1/incidents/{incident_id}/publish", headers=MOD)
        assert pub.status_code == 200, pub.text
        [alert] = client.get("/v1/alerts").json()["alerts"]
        assert alert["kind"] == "moderated_incident" and alert["state"] == "preliminary"
        assert alert["label"].startswith("Preliminary") and alert["evidence_count"] == 2

        # 6. Verification needs a written human basis; then succeeds.
        bad = client.post(f"/v1/incidents/{incident_id}/transition", headers=MOD,
                          json={"to_state": "verified", "reason": "looks right"})
        assert bad.status_code == 409
        ok = client.post(f"/v1/incidents/{incident_id}/transition", headers=MOD, json={
            "to_state": "verified", "reason": "confirmed",
            "verification_basis": "Called the district control room at 14:05; confirmed."})
        assert ok.status_code == 200, ok.text
        inc = client.get(f"/v1/incidents/{incident_id}", headers=MOD).json()
        assert [h["to_state"] for h in inc["history"]] == ["candidate", "preliminary", "verified"]
        assert {e["event_id"] for e in inc["evidence"]} == {ev1, ev2}
        assert inc["location"]["coordinates"] == pytest.approx([79.565, 30.555])
        [alert] = client.get("/v1/alerts").json()["alerts"]
        assert alert["label"] == "Verified by CheqWorld moderators."

        # 7. Audit trail (admin only) and honest notification records.
        assert client.get("/v1/audit", headers=MOD).status_code == 403
        audit = client.get("/v1/audit", headers={"X-API-Key": ADMIN_KEY},
                           params={"target_id": incident_id}).json()
        actions = {a["action"] for a in audit}
        assert {"incident.created", "incident.published", "incident.transition"} <= actions

    async def notifications(conn):
        return (await conn.execute(select(t.notifications.c.status))).scalars().all()

    statuses = asyncio.run(_run(settings, notifications))
    assert statuses and set(statuses) == {"not_sent_channel_disabled"}


def test_public_geo_endpoints(settings):
    osm = SourceRef(id="osm_geofabrik", name="OpenStreetMap", type="recognized_org",
                    attribution="(c) OpenStreetMap contributors", licence="ODbL-1.0")

    async def seed(conn):
        await repo.upsert_facilities(conn, [Facility(
            facility_key="osm:node/1", name="Test Hospital", kind="hospital",
            location=GeoPoint.from_latlon(30.32, 78.04), source=osm)])

    asyncio.run(_run(settings, seed))
    with TestClient(create_app(settings)) as client:
        res = client.get("/v1/facilities/nearby",
                         params={"lat": 30.3165, "lon": 78.0322, "kinds": "hospital"}).json()
        assert res["count"] == 1 and "capacity are NOT known" in res["notice"]
        fac = res["facilities"][0]
        assert fac["source"]["licence"] == "ODbL-1.0" and 800 < fac["distance_m"] < 900
        assert client.get("/v1/facilities/nearby",
                          params={"lat": 30.3, "lon": 78.0, "kinds": "spa"}).status_code == 422
        route = client.post("/v1/routes", json={"origin_lat": 30.3, "origin_lon": 78.0,
                                                "dest_lat": 30.5, "dest_lon": 79.5})
        assert route.status_code == 503 and "not configured" in route.json()["detail"]
        geo = client.get("/v1/geo/resolve", params={"q": "jos"}).json()
        assert geo["candidates"] == [] and geo["ambiguous"] is False


def test_document_report_text_is_extracted(settings):
    note = b"Landslide near Joshimath, road blocked right now"
    with TestClient(create_app(settings)) as client:
        r = client.post("/v1/reports", data={"report_type": "document"},
                        files={"file": ("note.txt", note, "text/plain")})
        assert r.status_code == 202, r.text
        event = client.get(f"/v1/events/{r.json()['event_id']}", headers=MOD).json()["event"]
    assert event["media"][0]["extraction"]["status"] == "ok"
    assert "road blocked" in event["text"]["analysis_text"]
    assert event["timing"]["classification"] == "LIVE"  # from the words inside the file
