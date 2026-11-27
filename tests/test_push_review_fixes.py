"""Findings of the whole-branch review of push notifications (18 Nov 2026), each pinned."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
from apiutil import drain_worker
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_gate import report
from test_push_delivery import add_sub, note, rows, sent_tokens
from test_push_subscriptions import TOKEN, URL, body
from test_push_subscriptions import rows as subs

from cheqworld.db import create_engine
from cheqworld.db import tables as t
from cheqworld.main import create_app
from cheqworld.notifications import push as push_mod
from cheqworld.notifications.push import FcmSender, PushMessage, SendResult, fcm_payload


def _all_due(s):
    async def go(conn):
        await conn.execute(text("UPDATE work_queue SET run_after = now() "
                                "WHERE kind = 'send_notification' AND status = 'queued'"))
    asyncio.run(run(s, go))


# 1. A Firebase outage must not switch every device off.
def test_outage_across_all_attempts_disables_nobody(push):
    for n in range(3):
        add_sub(push, f"tok-device-{n}-abcdef", ["Chamoli"])
        push.fake.results[f"tok-device-{n}-abcdef"] = SendResult("failed", "HTTP 503")
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    for _ in range(6):                       # every retry the job gets
        _all_due(push)
        drain_worker(push)
    assert all(r["disabled_at"] is None and r["failure_count"] == 0
               for r in rows(push, t.push_subscriptions))


def test_device_fault_counts_once_per_notification(push):
    add_sub(push, "tok-badtoken-123", ["Chamoli"])
    push.fake.results["tok-badtoken-123"] = SendResult("failed", "INVALID_ARGUMENT",
                                                       device_fault=True)
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    for _ in range(4):
        _all_due(push)
        drain_worker(push)
    [sub] = rows(push, t.push_subscriptions)
    assert sub["failure_count"] == 1 and sub["disabled_at"] is None


def _fcm(status, error_body):
    def handler(request):
        return httpx.Response(status, json=error_body)
    return FcmSender("p", lambda: "A", httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_plain_404_is_not_device_gone():
    msg = PushMessage("incident", "i", "t", "t", "b", "b", "l", None, None, None, None, "/",
                      False)
    res = asyncio.run(_fcm(404, {"error": {"status": "NOT_FOUND"}}).send(
        "tok", fcm_payload(msg, "tok", "en")))
    assert res.status == "failed" and res.device_fault is False
    bad = asyncio.run(_fcm(400, {"error": {"status": "INVALID_ARGUMENT"}}).send(
        "tok", fcm_payload(msg, "tok", "en")))
    assert bad.status == "failed" and bad.device_fault is True
    for code in (401, 403, 429, 500):
        res = asyncio.run(_fcm(code, {"error": {"status": "X"}}).send(
            "tok", fcm_payload(msg, "tok", "en")))
        assert res.device_fault is False, code


# 2. Two tabs signing up together: no error, one row; database errors never log parameters.
def test_two_tabs_same_token(ps):
    # One app, as in real life (one server, many requests at once). Building 8 apps in parallel
    # threads made FastAPI/Pydantic print a harmless schema warning (26 Nov 2026).
    with TestClient(create_app(ps)) as client:
        def post(_):
            return client.post(URL, json=body()).status_code
        for _ in range(2):                   # 16 sign-ups: below the 20/hour limit
            with ThreadPoolExecutor(8) as pool:
                codes = list(pool.map(post, range(8)))
            assert set(codes) <= {200, 201}, codes
            assert len(subs(ps)) == 1


def test_engine_hides_sql_parameters(settings):
    engine = create_engine(settings)
    assert engine.sync_engine.hide_parameters is True
    asyncio.run(engine.dispose())


# 3. A device removed while a send is running: the others are saved, nobody gets it twice.
def test_unsubscribe_during_send_resends_nobody(push, monkeypatch):
    add_sub(push, "tok-a-1234567890", ["Chamoli"])
    add_sub(push, "tok-b-1234567890", ["Chamoli"])
    original = push.fake.send

    async def send(token, payload):
        if token == "tok-b-1234567890":
            engine = create_engine(push)
            async with engine.begin() as conn:
                await conn.execute(t.push_subscriptions.delete().where(
                    t.push_subscriptions.c.token == token))
            await engine.dispose()
        return await original(token, payload)
    monkeypatch.setattr(push.fake, "send", send)
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    _all_due(push)
    drain_worker(push)
    assert sent_tokens(push) == ["tok-a-1234567890", "tok-b-1234567890"]
    assert note(push, "fast_alert")["status"] == "sent"


def test_sender_crash_is_a_failed_delivery(push, monkeypatch):
    add_sub(push, "tok-a-1234567890", ["Chamoli"])

    async def boom(token, payload):
        raise RuntimeError("transport broke")
    monkeypatch.setattr(push.fake, "send", boom)
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    assert note(push, "fast_alert")["status"] == "failed"
    [d] = rows(push, t.push_deliveries)
    assert d["status"] == "failed" and "RuntimeError" in d["error"]


# 4. Text that exists only in English is not shown twice.
def test_english_only_text_not_doubled():
    msg = PushMessage("incident", "i", "Road flooded", "Road flooded", "Take care",
                      "Take care", "Preliminary", None, None, None, None, "/", False)
    data = fcm_payload(msg, "tok", "both")["message"]["data"]
    assert (data["title"], data["body"]) == ("Road flooded", "Take care")


# 5. demo check / sender: the Google library must really be usable.
def test_sender_needs_the_google_library(settings, tmp_path, monkeypatch):
    on = settings.model_copy(update={"local_tools_dir": tmp_path, "fcm_enabled": True,
                                     "firebase_project_id": "demo"})
    key = tmp_path / "secrets" / "firebase-service-account.json"
    key.parent.mkdir()
    key.write_text("{}")
    monkeypatch.setattr(push_mod, "google_library_ready", lambda: False)
    assert push_mod.get_sender(on) is None
    from test_push_ops import _push_line
    line = _push_line(on, monkeypatch)
    assert line.status == "problem" and 'uv sync' in line.detail and 'google-auth' in line.detail


# 7. "Change my settings" switches a disabled device back on.
def test_put_reenables_a_disabled_device(ps):
    with TestClient(create_app(ps)) as client:
        client.post(URL, json=body())

        async def disable(conn):
            await conn.execute(text("UPDATE push_subscriptions SET disabled_at = now(), "
                                    "failure_count = 5, disabled_reason = 'gone'"))
        asyncio.run(run(ps, disable))
        assert client.put(URL, json=body()).status_code == 200
    [row] = subs(ps)
    assert row["disabled_at"] is None and row["failure_count"] == 0
    assert json.dumps(row, default=str).count(TOKEN) == 1
