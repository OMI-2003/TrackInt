"""Signing a device up for push alerts (step 9C): public, no login; the Firebase token is the
device's address and the proof of ownership. Districts are the made-up squares of
test_boundaries ("Dehradun", "Chamoli")."""

import asyncio

from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from cheqworld.db import tables as t
from cheqworld.main import create_app

TOKEN = "fcm-token-abc123-" + "x" * 100
URL = "/v1/push/subscriptions"


def body(**kw):
    return {"token": TOKEN, "platform": "web", "districts": ["Chamoli"], **kw}


def rows(s) -> list[dict]:
    async def go(conn):
        return [dict(r) for r in (await conn.execute(select(t.push_subscriptions))).mappings()]
    return asyncio.run(run(s, go))


def test_sign_up_without_login(ps):
    with TestClient(create_app(ps)) as client:
        res = client.post(URL, json=body())
    assert res.status_code == 201, res.text
    out = res.json()
    assert (out["platform"], out["districts"], out["language"]) == ("web", ["Chamoli"], "both")
    [row] = rows(ps)
    assert row["token"] == TOKEN and row["disabled_at"] is None


def test_same_token_updates_not_duplicates(ps):
    with TestClient(create_app(ps)) as client:
        assert client.post(URL, json=body()).status_code == 201
        again = client.post(URL, json=body(districts=["Dehradun"], language="hi"))
    assert again.status_code == 200
    [row] = rows(ps)
    assert row["districts"] == ["Dehradun"] and row["language"] == "hi"


def test_unknown_district_rejected(ps):
    with TestClient(create_app(ps)) as client:
        res = client.post(URL, json=body(districts=["Atlantis"]))
    assert res.status_code == 422
    assert "Atlantis" in res.text and "Chamoli" in res.text and "Dehradun" in res.text
    assert rows(ps) == []


def test_all_districts(ps):
    with TestClient(create_app(ps)) as client:
        assert client.post(URL, json=body(districts=["all"])).status_code == 201
    assert rows(ps)[0]["districts"] == ["all"]


def test_delete_removes_row(ps):
    with TestClient(create_app(ps)) as client:
        client.post(URL, json=body())
        assert client.request("DELETE", URL, json={"token": TOKEN}).status_code == 204
        assert client.request("DELETE", URL, json={"token": TOKEN}).status_code == 404
    assert rows(ps) == []


def test_put_changes_and_unknown_token_404(ps):
    with TestClient(create_app(ps)) as client:
        assert client.put(URL, json=body()).status_code == 404
        client.post(URL, json=body())
        res = client.put(URL, json=body(districts=["Chamoli", "Dehradun"]))
    assert res.status_code == 200 and res.json()["districts"] == ["Chamoli", "Dehradun"]


def test_token_not_echoed(ps):
    with TestClient(create_app(ps)) as client:
        res = client.post(URL, json=body())
    assert res.status_code == 201
    assert TOKEN not in res.text and "token" not in res.json()


def test_too_many_changes_429(ps, monkeypatch):
    monkeypatch.setattr("cheqworld.api.routes_push.CHANGES_PER_HOUR", 20)
    with TestClient(create_app(ps)) as client:
        codes = [client.post(URL, json=body(language=["en", "hi"][n % 2]),
                             headers={"X-Forwarded-For": "10.9.9.9"}).status_code
                 for n in range(21)]
        other = client.post(URL, json=body(token=TOKEN + "other"),
                            headers={"X-Forwarded-For": "10.8.8.8"})
    assert codes[:20].count(429) == 0 and codes[20] == 429
    assert other.status_code == 201


def test_long_token_and_bad_platform_rejected(ps):
    with TestClient(create_app(ps)) as client:
        assert client.post(URL, json=body(token="t" * 4097)).status_code == 422
        assert client.post(URL, json=body(platform="fax")).status_code == 422
        assert client.post(URL, json=body(districts=[])).status_code == 422


def test_limit_is_200_per_hour():
    """Raised from 20 (Omar, 18 Nov): many mobile users in India share one internet address."""
    from cheqworld.api import routes_push
    assert routes_push.CHANGES_PER_HOUR == 200


def test_unchanged_sign_up_not_counted(ps, monkeypatch):
    monkeypatch.setattr("cheqworld.api.routes_push.CHANGES_PER_HOUR", 3)
    ip = {"X-Forwarded-For": "10.7.7.7"}
    with TestClient(create_app(ps)) as client:
        same = [client.post(URL, json=body(), headers=ip).status_code for _ in range(6)]
        changes = [client.post(URL, json=body(language=lang), headers=ip).status_code
                   for lang in ("en", "hi", "en")]
    assert same == [201, 200, 200, 200, 200, 200]          # repeats are free
    assert changes == [200, 200, 429]                       # 1 sign-up + 2 changes = 3


def test_blocked_sender_can_still_get_alerts(ps):
    """Omar, 18 Nov (option a): blocking stops a spammer SENDING REPORTS, but nobody loses safety
    alerts - many mobile users share one internet address with the blocked person."""
    from datetime import timedelta

    from cheqworld import intake
    from cheqworld.core.timeutil import utcnow

    blocked = intake.sender_hash("10.6.6.6", ps)

    async def block(conn):
        await conn.execute(t.blocked_senders.insert().values(
            sender_hash=blocked, blocked_until=utcnow() + timedelta(days=7), reason="abuse",
            blocked_by="adm1"))
    asyncio.run(run(ps, block))
    with TestClient(create_app(ps)) as client:
        res = client.post(URL, json=body(), headers={"X-Forwarded-For": "10.6.6.6"})
        report = client.post("/v1/reports", data={"report_type": "text", "text": "spam again"},
                             headers={"X-Forwarded-For": "10.6.6.6"})
    assert res.status_code == 201
    assert report.status_code == 429                           # reports stay blocked


def test_cleanup_forgets_old_sign_up_senders(ps):
    """Privacy: sign-up audit rows and the sender hash on a sign-up are not kept beyond
    SENDER_HASH_RETENTION_DAYS (30), like the senders of reports."""
    from cheqworld import intake
    from cheqworld.core.timeutil import utcnow

    with TestClient(create_app(ps)) as client:
        client.post(URL, json=body())

    async def age_and_clean(conn):
        await conn.execute(text("UPDATE audit_log SET at = now() - interval '31 days' "
                                "WHERE action LIKE 'push.subscription.%'"))
        await conn.execute(text("UPDATE push_subscriptions SET last_seen_at = "
                                "now() - interval '31 days'"))
        await intake.cleanup(conn, ps, utcnow())
        left = (await conn.execute(text("SELECT count(*) FROM audit_log WHERE action LIKE "
                                         "'push.subscription.%'"))).scalar_one()
        sender = (await conn.execute(text("SELECT sender_hash FROM push_subscriptions"))
                  ).scalar_one()
        return left, sender
    assert asyncio.run(run(ps, age_and_clean)) == (0, None)
    assert len(rows(ps)) == 1                                    # the sign-up itself stays
