"""Push housekeeping (step 9C): 30-day cleanup, the `demo check` line, the approach-B guard."""

import asyncio
from datetime import timedelta

import pytest
from apiutil import run_db as run
from sqlalchemy import func, select

from cheqworld import demo
from cheqworld.core.timeutil import utcnow
from cheqworld.db import tables as t
from cheqworld.main import create_app
from cheqworld.notifications.deliver import cleanup_push
from cheqworld.schemas.common import new_id


def add(s, *, disabled_days_ago=None, delivery_days_ago=None) -> None:
    async def go(conn):
        now = utcnow()
        sid = new_id()
        await conn.execute(t.push_subscriptions.insert().values(
            id=sid, token=f"tok-{sid}", platform="web", districts=["all"], created_at=now,
            last_seen_at=now, disabled_at=(now - timedelta(days=disabled_days_ago))
            if disabled_days_ago is not None else None))
        if delivery_days_ago is not None:
            nid = new_id()
            await conn.execute(t.notifications.insert().values(
                id=nid, kind="test", channel="fcm_web_push", status="sent",
                message_title="x", message_body="y", created_at=now))
            await conn.execute(t.push_deliveries.insert().values(
                notification_id=nid, subscription_id=sid, status="sent",
                attempted_at=now - timedelta(days=delivery_days_ago)))
    asyncio.run(run(s, go))


def count(s, table) -> int:
    async def go(conn):
        return (await conn.execute(select(func.count()).select_from(table))).scalar_one()
    return asyncio.run(run(s, go))


def test_cleanup_deletes_old_disabled_and_deliveries(settings):
    add(settings, disabled_days_ago=31)                 # switched off long ago: deleted
    add(settings, disabled_days_ago=2)                  # recently switched off: kept
    add(settings, delivery_days_ago=40)                 # active device, old delivery record
    add(settings, delivery_days_ago=1)
    result = asyncio.run(run(settings, lambda c: cleanup_push(c, utcnow())))
    assert result == {"devices_deleted": 1, "deliveries_deleted": 1}
    assert count(settings, t.push_subscriptions) == 3 and count(settings, t.push_deliveries) == 1


def _push_line(s, monkeypatch) -> demo.Check:
    monkeypatch.setattr(demo, "docker_running", lambda: True)
    monkeypatch.setattr(demo, "_get", lambda url, timeout=5: None)
    monkeypatch.setattr(demo, "find_processes", lambda match: [])
    return next(c for c in demo.run_checks(s) if c.name == "Push (Firebase)")


def test_demo_check_push_line(settings, tmp_path, monkeypatch):
    monkeypatch.setattr("cheqworld.notifications.push.google_library_ready", lambda: True)
    s = settings.model_copy(update={"local_tools_dir": tmp_path})
    assert _push_line(s, monkeypatch).status == demo.INFO                # switched off
    on = s.model_copy(update={"fcm_enabled": True, "firebase_project_id": "demo"})
    key = tmp_path / "secrets" / "firebase-service-account.json"
    key.parent.mkdir()
    key.write_text("{}")
    add(settings)
    add(settings, disabled_days_ago=1)
    line = _push_line(on, monkeypatch)
    assert line.status == demo.OK and "1 device(s) signed up" in line.detail
    no_project = _push_line(on.model_copy(update={"firebase_project_id": ""}), monkeypatch)
    assert no_project.status == demo.FAIL and "FIREBASE_PROJECT_ID" in no_project.detail


def test_missing_key_file_is_reported(settings, tmp_path, monkeypatch):
    on = settings.model_copy(update={"local_tools_dir": tmp_path, "fcm_enabled": True,
                                     "firebase_project_id": "demo"})
    line = _push_line(on, monkeypatch)
    assert line.status == demo.FAIL and "key file" in line.detail
    assert "{" not in line.detail                                        # never file contents


def test_topics_strategy_refused(settings):
    with pytest.raises(ValueError, match="approach B"):
        create_app(settings.model_copy(update={"push_strategy": "topics"}))


def test_topics_strategy_job_fails_once(push):
    """Approach B is not built: a send job fails at once (no 5 retries), it does not crash."""
    import asyncio as aio

    from cheqworld.jobs.worker import PermanentJobError
    from cheqworld.notifications.deliver import deliver_job

    s = push.model_copy(update={"push_strategy": "topics"})

    class Ctx:
        settings = s
        engine = None
    with pytest.raises(PermanentJobError, match="approach B"):
        aio.run(deliver_job(Ctx(), {"payload": {"notification_id": "x"}}))


def test_demo_check_flags_topics(settings, tmp_path, monkeypatch):
    monkeypatch.setattr("cheqworld.notifications.push.google_library_ready", lambda: True)
    on = settings.model_copy(update={"local_tools_dir": tmp_path, "fcm_enabled": True,
                                     "firebase_project_id": "demo", "push_strategy": "topics"})
    key = tmp_path / "secrets" / "firebase-service-account.json"
    key.parent.mkdir()
    key.write_text("{}")
    line = _push_line(on, monkeypatch)
    assert line.status == demo.FAIL and "PUSH_STRATEGY" in line.detail


def test_push_off_beats_topics_guard(push):
    """FCM off + PUSH_STRATEGY=topics: the job does nothing (push is off), it does not fail."""
    import asyncio as aio

    from cheqworld.notifications.deliver import deliver_job

    s = push.model_copy(update={"push_strategy": "topics", "fcm_enabled": False})

    class Ctx:
        settings = s
        engine = None
    assert aio.run(deliver_job(Ctx(), {"payload": {"notification_id": "x"}})) is None
