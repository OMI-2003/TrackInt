"""Delivering recorded notifications to signed-up devices (step 9C). Firebase is replaced by a
FakeSender; reports, decisions and the worker are real. Districts: test_boundaries squares
("Dehradun" lon 78-79, "Chamoli" lon 79-80)."""

import asyncio

import pytest
from apiutil import MOD, drain_worker, event_id_for
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_fast_alert_gate import report

from cheqworld.core.timeutil import utcnow
from cheqworld.db import tables as t
from cheqworld.main import create_app
from cheqworld.notifications.push import SendResult
from cheqworld.schemas.common import new_id


async def with_engine(s, fn):
    from cheqworld.db import create_engine

    engine = create_engine(s)
    try:
        return await fn(engine)
    finally:
        await engine.dispose()


def add_sub(s, token, districts, language="both", platform="web") -> str:
    sid = new_id()

    async def go(conn):
        now = utcnow()
        await conn.execute(t.push_subscriptions.insert().values(
            id=sid, token=token, platform=platform, districts=districts, language=language,
            created_at=now, last_seen_at=now))
    asyncio.run(run(s, go))
    return sid


def rows(s, table, **where) -> list[dict]:
    q = select(table)
    for k, v in where.items():
        q = q.where(table.c[k] == v)

    async def go(conn):
        return [dict(r) for r in (await conn.execute(q)).mappings()]
    return asyncio.run(run(s, go))


def sent_tokens(s) -> list[str]:
    return sorted(tok for tok, _ in s.fake.calls)


def note(s, kind) -> dict:
    [n] = rows(s, t.notifications, kind=kind)
    return n


def test_fast_alert_reaches_district_devices(push):
    add_sub(push, "tok-chamoli-1234", ["Chamoli"])
    add_sub(push, "tok-all-12345678", ["all"], language="en")
    add_sub(push, "tok-dehradun-123", ["Dehradun"])
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    assert sent_tokens(push) == ["tok-all-12345678", "tok-chamoli-1234"]
    payload = dict(push.fake.calls)["tok-all-12345678"]["message"]["data"]
    assert payload["kind"] == "fast_alert" and payload["title"].startswith("UNVERIFIED: Flood")
    assert "असत्यापित" not in payload["title"]                      # language "en"
    assert (payload["lat"], payload["radius_m"]) == ("30.50", "5000")
    assert note(push, "fast_alert")["status"] == "sent"
    assert len(rows(push, t.push_deliveries, status="sent")) == 2


def test_one_message_per_device(push):
    add_sub(push, "tok-two-districts", ["Chamoli", "Dehradun", "all"])
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    assert sent_tokens(push) == ["tok-two-districts"]


def _incident(push, *, lat=30.5, lon=79.5, location=True) -> None:
    rid = report(push, "Heavy rain in the valley", lat=lat, lon=lon)
    with TestClient(create_app(push)) as client:
        ev = client.get(f"/v1/events/{event_id_for(push, rid)}", headers=MOD).json()["event"]
        tid = ev["review"]["task_id"]
        client.post(f"/v1/review/tasks/{tid}/claim", headers=MOD)
        inc = client.post(f"/v1/review/tasks/{tid}/decision", headers=MOD, json={
            "decision": "create_incident", "title": "Road flooded", "timing_override": "LIVE",
            "confirmed_categories": ["heavy_rain"]}).json()["incident_id"]
        if not location:
            async def drop(conn):
                await conn.execute(text(f"UPDATE incidents SET location = NULL "
                                        f"WHERE id = '{inc}'"))
            asyncio.run(run(push, drop))
        client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
    drain_worker(push)


def test_incident_publish_reaches_its_district(push):
    add_sub(push, "tok-chamoli-1234", ["Chamoli"])
    add_sub(push, "tok-dehradun-123", ["Dehradun"])
    _incident(push)
    assert sent_tokens(push) == ["tok-chamoli-1234"]
    data = push.fake.calls[0][1]["message"]["data"]
    assert data["kind"] == "incident" and "Road flooded" in data["title"]
    assert data["district"] == "Chamoli"


def test_incident_without_point_goes_to_all_only(push):
    add_sub(push, "tok-chamoli-1234", ["Chamoli"])
    add_sub(push, "tok-all-12345678", ["all"])
    _incident(push, location=False)
    assert sent_tokens(push) == ["tok-all-12345678"]


def test_gone_device_disabled(push):
    sid = add_sub(push, "tok-gone-1234567", ["Chamoli"])
    push.fake.results["tok-gone-1234567"] = SendResult("gone", "UNREGISTERED")
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    [sub] = rows(push, t.push_subscriptions, id=sid)
    assert sub["disabled_at"] is not None and sub["disabled_reason"] == "gone"
    assert note(push, "fast_alert")["status"] == "failed"


def test_five_failures_disable(push):
    sid = add_sub(push, "tok-flaky-123456", ["Chamoli"])

    async def four(conn):
        await conn.execute(text(f"UPDATE push_subscriptions SET failure_count = 4 "
                                f"WHERE id = '{sid}'"))
    asyncio.run(run(push, four))
    push.fake.results["tok-flaky-123456"] = SendResult("failed", "INVALID_ARGUMENT",
                                                       device_fault=True)
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    [sub] = rows(push, t.push_subscriptions, id=sid)
    assert sub["failure_count"] == 5 and sub["disabled_reason"] == "failures"


def test_retry_resends_only_failed_devices(push):
    add_sub(push, "tok-good-1234567", ["Chamoli"])
    add_sub(push, "tok-busy-1234567", ["Chamoli"])
    push.fake.results["tok-busy-1234567"] = SendResult("failed", "HTTP 503")
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    assert note(push, "fast_alert")["status"] == "partly_sent"
    del push.fake.results["tok-busy-1234567"]

    async def due_now(conn):
        await conn.execute(text("UPDATE work_queue SET run_after = now() "
                                "WHERE kind = 'send_notification'"))
    asyncio.run(run(push, due_now))
    drain_worker(push)
    assert sent_tokens(push) == ["tok-busy-1234567", "tok-busy-1234567", "tok-good-1234567"]
    assert note(push, "fast_alert")["status"] == "sent"


def test_mock_not_sent_unless_allowed(push):
    add_sub(push, "tok-chamoli-1234", ["Chamoli"])

    async def mock_all(conn):  # pretend it was a MOCK alert that was never delivered
        await conn.execute(text("UPDATE notifications SET is_mock = true"))
        await conn.execute(text("DELETE FROM push_deliveries"))
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    push.fake.calls.clear()
    asyncio.run(run(push, mock_all))
    from cheqworld.notifications.deliver import deliver_now
    n = note(push, "fast_alert")
    asyncio.run(with_engine(push, lambda e: deliver_now(e, push, n["id"], push.fake)))
    assert push.fake.calls == []
    allowed = push.model_copy(update={"push_send_mock": True})
    asyncio.run(with_engine(allowed, lambda e: deliver_now(e, allowed, n["id"], push.fake)))
    [(_, payload)] = push.fake.calls
    assert payload["message"]["data"]["title"].startswith("MOCK - TEST ONLY: ")


def test_no_recipients_status(push):
    add_sub(push, "tok-dehradun-123", ["Dehradun"])
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    assert push.fake.calls == [] and note(push, "fast_alert")["status"] == "no_recipients"


def test_disabled_channel_sends_nothing(push):
    add_sub(push, "tok-chamoli-1234", ["Chamoli"])
    off = push.model_copy(update={"fcm_enabled": False})
    report(off, "Flash flood in the river", lat=30.5, lon=79.5)
    assert push.fake.calls == []
    assert note(off, "fast_alert")["status"] == "not_sent_channel_disabled"


def test_push_test_command_sends_to_district(push):
    """`cheqworld push-test --district X`: a clearly labelled TEST message to X's devices."""
    from cheqworld.notifications.deliver import push_test

    add_sub(push, "tok-chamoli-1234", ["Chamoli"])
    add_sub(push, "tok-dehradun-123", ["Dehradun"])
    result = asyncio.run(with_engine(push, lambda e: push_test(e, push, "Chamoli", push.fake)))
    assert result["status"] == "sent" and result["devices"] == 1
    [(token, payload)] = push.fake.calls
    assert token == "tok-chamoli-1234"
    data = payload["message"]["data"]
    assert data["kind"] == "test" and data["title"].startswith("TEST")
    assert data["district"] == "Chamoli"
    assert note(push, "test")["status"] == "sent"


def test_push_test_unknown_district(push):
    from cheqworld.notifications.deliver import push_test

    with pytest.raises(ValueError, match="Chamoli"):
        asyncio.run(with_engine(push, lambda e: push_test(e, push, "Atlantis", push.fake)))


def test_push_test_all_reaches_everyone(push):
    from cheqworld.notifications.deliver import push_test

    add_sub(push, "tok-chamoli-1234", ["Chamoli"])
    add_sub(push, "tok-dehradun-123", ["Dehradun"])
    add_sub(push, "tok-all-12345678", ["all"])
    result = asyncio.run(with_engine(push, lambda e: push_test(e, push, "all", push.fake)))
    assert result["devices"] == 3


def test_fast_alert_push_label_is_short(push):
    add_sub(push, "tok-chamoli-1234", ["Chamoli"], language="hi")
    report(push, "Flash flood in the river", lat=30.5, lon=79.5)
    data = push.fake.calls[0][1]["message"]["data"]
    assert data["label"] == "UNVERIFIED"
