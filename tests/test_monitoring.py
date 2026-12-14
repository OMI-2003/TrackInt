"""Live health monitoring (approved by Omar 18 Nov 2026): admin-only numbers and plain-English
warnings, so a silent failure ("no alerts" because the system stopped) gets noticed."""

import asyncio

from apiutil import ADMIN_KEY, MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_gate import report
from test_push_delivery import add_sub

from cheqworld.main import create_app

ADMIN = {"X-API-Key": ADMIN_KEY}
URL = "/v1/admin/monitor"


def snapshot(s, window="24h") -> dict:
    with TestClient(create_app(s)) as client:
        res = client.get(URL, headers=ADMIN, params={"window": window})
        assert res.status_code == 200, res.text
        return res.json()


def sql(s, statement):
    async def go(conn):
        await conn.execute(text(statement))
    asyncio.run(run(s, go))


def test_monitor_admin_only(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get(URL).status_code == 401
        assert client.get(URL, headers=MOD).status_code == 403
        assert client.get(URL, headers=ADMIN).status_code == 200


def test_monitor_window_validation(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get(URL, headers=ADMIN, params={"window": "2y"}).status_code == 422


def test_monitor_empty_system(settings):
    snap = snapshot(settings)
    assert snap["window"] == "24h" and snap["mock_included"] is False
    assert snap["reports"] == {"total": 0, "by_type": {}, "waiting_review": 0,
                               "oldest_waiting_min": None, "background_waiting": {}}
    assert snap["processing"]["done"] == 0 and snap["processing"]["avg_s"] is None
    assert snap["fast_alerts"] == {"created": 0, "confirmed": 0, "cancelled": 0, "active": 0}
    assert snap["push"]["enabled"] is False and snap["push"]["devices"] == 0
    # (the low-disk warning depends on this machine, so it is left out here)
    assert [w for w in snap["warnings"] if "disk" not in w["text"]] == []


def test_monitor_counts_reports_and_processing(fa):
    report(fa, "Flash flood in the river", ip="10.0.0.1")
    report(fa, "Heavy rain in the valley", lat=30.1, lon=79.1, ip="10.0.0.2")
    snap = snapshot(fa)
    assert snap["reports"]["total"] == 2 and snap["reports"]["by_type"] == {"text": 2}
    assert snap["reports"]["waiting_review"] == 2
    assert snap["processing"]["done"] >= 2 and snap["processing"]["avg_s"] is not None
    assert snap["processing"]["queued"] == 0
    assert snap["fast_alerts"]["created"] == 1 and snap["fast_alerts"]["active"] == 1


def test_monitor_models_push_fast_alerts(push):
    add_sub(push, "tok-chamoli-1234", ["Chamoli"])
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    sql(push, "INSERT INTO media_files (id, raw_item_id, position, kind, stored_path, sha256, "
              "size_bytes, extraction_status, extraction_method) SELECT 'm1', id, 0, 'photo', "
              "'x.png', '0', 1, 'low_confidence', 'ocr_tesseract' FROM raw_items LIMIT 1")
    snap = snapshot(push)
    assert snap["push"] == {"enabled": True, "devices": 1, "sent": 1, "partly_sent": 0,
                            "failed": 0, "no_recipients": 0}
    [ocr] = [m for m in snap["models"] if m["method"] == "ocr_tesseract"]
    assert (ocr["used"], ocr["low_confidence"], ocr["failed"]) == (1, 1, 0)


def test_monitor_warnings(fa):
    rid = report(fa, "Flash flood in the river")             # urgent (fast alert sent)
    sql(fa, "UPDATE review_tasks SET created_at = now() - interval '20 minutes'")
    sql(fa, "INSERT INTO work_queue (id, kind, payload) VALUES ('j1', 'process_report', '{}')")
    sql(fa, "UPDATE work_queue SET run_after = now() - interval '10 minutes' WHERE id = 'j1'")
    stale = fa.model_copy(update={"sources_enabled": "usgs_earthquakes"})
    warnings = snapshot(stale)["warnings"]
    texts = " | ".join(w["text"] for w in warnings)
    assert any(w["level"] == "critical" and "worker" in w["text"] for w in warnings), texts
    assert "urgent" in texts and "Earthquakes" in texts
    assert rid


def test_monitor_page_has_no_data(fa):
    """The page is a plain shell: no numbers, report text or secrets before an admin logs in."""
    report(fa, "Flash flood near the SECRET-MARKER bridge")
    with TestClient(create_app(fa)) as client:
        res = client.get("/monitor")
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/html")
    assert "SECRET-MARKER" not in res.text and "test-admin-key" not in res.text
    assert "<title>TraQint System Status</title>" in res.text   # product name (Omar 14 Dec)


def test_monitor_page_uses_login_and_api(settings):
    with TestClient(create_app(settings)) as client:
        page = client.get("/monitor").text
    assert 'id="login"' in page and 'type="password"' in page
    assert "/v1/auth/login" in page and "/v1/admin/monitor" in page and "/v1/auth/logout" in page
    assert "localStorage" not in page and "sessionStorage" not in page   # token in memory only
    assert "http://" not in page.replace("http://www.w3.org", "") and "https://" not in page


def test_monitor_page_says_when_the_server_is_unreachable(settings):
    """Review 18 Nov: if the backend is down the page must say so, never keep showing 'All good'."""
    with TestClient(create_app(settings)) as client:
        page = client.get("/monitor").text
    assert "Cannot reach the server" in page and "catch" in page
    assert 'aria-live="polite"' in page                     # warnings are announced
    assert "clearInterval(timer);\n    timer = setInterval" in page   # one timer, never two


def test_feed_poll_failures_left_out_and_lost_report_warns(settings):
    """Omar 18 Nov (A): feed timeouts are in the feeds table, not 'failed jobs'; a report or push
    job that failed for good is a warning (that report will never reach a moderator)."""
    sql(settings, "INSERT INTO work_queue (id, kind, payload, status) VALUES "
                  "('p1', 'poll_source', '{}', 'failed'), ('r1', 'process_report', '{}', 'failed')")
    snap = snapshot(settings)
    assert snap["processing"]["failed"] == 1
    assert any("will not retry" in w["text"] for w in snap["warnings"])


def test_review_warning_only_for_reports_and_official(fa):
    """Omar 18 Nov (B): only community reports and official warnings raise the 1-hour review
    warning; news and satellite items are counted separately without a warning."""
    import asyncio as aio
    from datetime import UTC, datetime

    from cheqworld.config_files import load_taxonomy
    from cheqworld.core.enums import ReportType, SourceType
    from cheqworld.db import create_engine
    from cheqworld.ingestion.pipeline import PipelineContext, ingest
    from cheqworld.schemas.common import SourceRef, Timestamps
    from cheqworld.schemas.records import RawItem

    async def add_news():
        engine = create_engine(fa)
        try:
            ctx = PipelineContext(engine=engine, settings=fa,
                                  taxonomy=load_taxonomy(fa.config_dir))
            now = datetime.now(UTC)
            await ingest(ctx, RawItem(
                source=SourceRef(id="gdelt", name="GDELT", type=SourceType.PUBLISHER),
                report_type=ReportType.FEED_ITEM, external_id="n1",
                original_text="Flood warning issued for Chamoli villages",
                timestamps=Timestamps(received_at=now, retrieved_at=now), content_hash="n1"))
        finally:
            await engine.dispose()
    aio.run(add_news())
    sql(fa, "UPDATE review_tasks SET created_at = now() - interval '2 hours'")
    snap = snapshot(fa)
    assert snap["reports"]["waiting_review"] == 0
    assert snap["reports"]["background_waiting"] == {"news": 1}
    assert not any("more than 1 hour" in w["text"] for w in snap["warnings"])

    report(fa, "Landslide on the road", lat=30.1, lon=79.1, ip="10.0.0.3")
    sql(fa, "UPDATE review_tasks SET created_at = now() - interval '2 hours'")
    snap = snapshot(fa)
    assert snap["reports"]["waiting_review"] == 1
    assert any("1 report(s) waiting for review more than 1 hour" in w["text"]
               for w in snap["warnings"])
