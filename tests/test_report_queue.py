"""Report uploads go through the work queue: store + queue on upload, process in the worker."""

import asyncio

from apiutil import drain_worker, event_id_for
from apiutil import run_db as _run
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from cheqworld.db import tables as t
from cheqworld.ingestion import report_job
from cheqworld.main import create_app

q = t.work_queue
TEXT = {"report_type": "text", "text": "Landslide near Joshimath, road blocked right now",
        "lat": "30.555", "lon": "79.565", "accuracy_m": "20", "timing_hint": "LIVE"}


def count(settings, table) -> int:
    return asyncio.run(_run(settings, lambda c: c.scalar(select(func.count()).select_from(table))))


def job_row(settings, report_id):
    async def go(conn):
        return (await conn.execute(select(q).where(q.c.raw_item_id == report_id))).mappings().one()
    return asyncio.run(_run(settings, go))


def test_upload_stores_original_and_queues_without_processing(settings):
    with TestClient(create_app(settings)) as client:
        r = client.post("/v1/reports", data=TEXT)
        assert r.status_code == 202 and r.json()["status"] == "received"
        report_id = r.json()["report_id"]
        assert set(r.json()) == {"report_id", "status", "message", "message_hi"}  # no ids leak
        status = client.get(f"/v1/reports/{report_id}").json()
        assert status["status"] == "received" and status["received_at"]
        assert client.get("/v1/reports/does-not-exist").status_code == 404
    assert count(settings, t.raw_items) == 1 and count(settings, t.events) == 0
    job = job_row(settings, report_id)
    assert job["kind"] == "process_report" and job["status"] == "queued"


def test_worker_produces_the_same_event_and_review_task(settings):
    with TestClient(create_app(settings)) as client:
        report_id = client.post("/v1/reports", data=TEXT).json()["report_id"]
        drain_worker(settings)
        assert client.get(f"/v1/reports/{report_id}").json()["status"] == "processed"
        event = client.get(f"/v1/events/{event_id_for(settings, report_id)}",
                           headers={"X-API-Key": "test-moderator-key-123"}).json()["event"]
    assert event["timing"]["classification"] == "LIVE"
    assert "landslide" in [c["label"] for c in event["categories"]]
    assert event["review"]["required"] and event["review"]["priority"] == "high"
    assert count(settings, t.review_tasks) == 1
    assert job_row(settings, report_id)["status"] == "succeeded"


def test_processing_twice_creates_only_one_event(settings):
    with TestClient(create_app(settings)) as client:
        report_id = client.post("/v1/reports", data=TEXT).json()["report_id"]
    drain_worker(settings)

    async def again(conn):  # e.g. a worker crashed after processing, before marking it done
        await conn.execute(update(q).values(status="queued", run_after=func.now()))
    asyncio.run(_run(settings, again))
    assert [j["status"] for j in drain_worker(settings)] == ["succeeded"]
    assert count(settings, t.events) == 1 and count(settings, t.review_tasks) == 1
    assert event_id_for(settings, report_id)


def test_failed_processing_keeps_the_original_and_retries(settings, monkeypatch):
    with TestClient(create_app(settings)) as client:
        report_id = client.post("/v1/reports", data=TEXT).json()["report_id"]

        async def boom(*args, **kwargs):
            raise RuntimeError("database hiccup")
        monkeypatch.setattr(report_job, "process_raw_item", boom)
        assert [j["status"] for j in drain_worker(settings)] == ["queued"]  # will retry
        job = job_row(settings, report_id)
        assert job["attempts"] == 1 and "database hiccup" in job["last_error"]
        assert count(settings, t.raw_items) == 1 and count(settings, t.events) == 0
        assert client.get(f"/v1/reports/{report_id}").json()["status"] == "processing"

        monkeypatch.undo()
        asyncio.run(_run(settings, lambda c: c.execute(update(q).values(run_after=func.now()))))
        assert [j["status"] for j in drain_worker(settings)] == ["succeeded"]
        assert client.get(f"/v1/reports/{report_id}").json()["status"] == "processed"

        asyncio.run(_run(settings, lambda c: c.execute(
            update(q).values(status="dead"))))  # status only reads the job, never the event
        assert client.get(f"/v1/reports/{report_id}").json()["status"] == "processed"


def test_report_status_failed_when_job_gave_up(settings):
    with TestClient(create_app(settings)) as client:
        report_id = client.post("/v1/reports", data=TEXT).json()["report_id"]
        asyncio.run(_run(settings, lambda c: c.execute(update(q).values(status="dead"))))
        body = client.get(f"/v1/reports/{report_id}").json()
    assert body["status"] == "failed" and "original is kept" in body["message"]


def test_health_warns_when_reports_wait_too_long(settings):
    with TestClient(create_app(settings)) as client:
        client.post("/v1/reports", data=TEXT)
        fresh = client.get("/health/ready").json()
        assert fresh["queue"]["counts"]["queued"] == 1 and fresh["warnings"] == []

        asyncio.run(_run(settings, lambda c: c.execute(
            update(q).values(run_after=func.now() - func.make_interval(0, 0, 0, 0, 0, 10)))))
        stale = client.get("/health/ready")
        assert stale.status_code == 200  # the API itself is fine; the warning says why
        assert "Is the background worker running?" in stale.json()["warnings"][0]
