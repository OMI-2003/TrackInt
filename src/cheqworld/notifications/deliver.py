"""Deliver recorded notifications to signed-up devices (step 9C, approach A: per device).

Recording a notification queues a `send_notification` job in the same transaction; the worker
sends it, so a slow or failing push service never blocks reports or moderator actions. Each
device gets a message once; results are stored per device; a retry re-sends only to devices
that failed. Devices that no longer exist, or fail 5 times in a row, are switched off.

Path to approach B (Firebase topics, for very many users): `recipients` is the only place that
decides who receives a message; PUSH_STRATEGY selects it. Only "per_device" is built.
"""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from cheqworld.alerts.categories import warned_hazard
from cheqworld.config import Settings
from cheqworld.config_files import load_alert_rules
from cheqworld.core.geo import coarse_point
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.fast_alerts import messages
from cheqworld.jobs import queue
from cheqworld.jobs.worker import PermanentJobError, RetryLater
from cheqworld.notifications.push import PushMessage, SendResult, fcm_payload, get_sender

log = logging.getLogger(__name__)

SEND_NOTIFICATION = "send_notification"
SHORT_LABEL = {"alert": "UNVERIFIED", "confirmed": "CONFIRMED", "cancelled": "CANCELLED"}
ALL = "all"
MAX_FAILURES = 5
PARALLEL = 10
RETENTION_DAYS = 30


class DeliveryIncomplete(RetryLater):
    """Some devices failed for a temporary reason: the job is retried for them only."""


async def queue_delivery(conn: Conn, notification_id: str, district: str | None = None) -> None:
    payload: dict[str, Any] = {"notification_id": notification_id}
    if district:
        payload["district"] = district
    await queue.enqueue(conn, SEND_NOTIFICATION, payload=payload)


async def recipients(conn: Conn, settings: Settings, district: str | None,
                     everyone: bool = False) -> list[dict]:
    """Enabled devices signed up for the district or for "all" (one row per device);
    `everyone` (push-test --district all): every enabled device."""
    if settings.push_strategy != "per_device":
        raise RuntimeError("PUSH_STRATEGY=topics (approach B) is not built yet.")
    ps = t.push_subscriptions
    wanted = [ALL, district] if district else [ALL]
    where = [ps.c.disabled_at.is_(None)] + ([] if everyone else [ps.c.districts.overlap(wanted)])
    rows = await conn.execute(select(ps).where(*where))
    return [dict(r) for r in rows.mappings()]


async def message_for(conn: Conn, settings: Settings, row: dict,
                      district_hint: str | None = None) -> PushMessage:
    kind = row["kind"]
    if row["fast_alert_id"]:
        from cheqworld.fast_alerts.gate import people_count

        fa = (await conn.execute(select(t.fast_alerts).where(
            t.fast_alerts.c.id == row["fast_alert_id"]))).mappings().one()
        rules = load_alert_rules(settings.config_dir)
        which = {"fast_alert": "alert", "fast_alert_confirmed": "confirmed",
                 "fast_alert_cancelled": "cancelled"}[kind]
        text = messages.parts(rules, which, hazard=warned_hazard(fa), place=fa["place_name"],
                              count=await people_count(conn, fa["id"]))
        lon, lat = coarse_point(fa["location"])["coordinates"]
        return PushMessage(kind=kind, ref_id=fa["id"], label=SHORT_LABEL[which],
                           district=fa["district"], lat=lat, lon=lon, radius_m=fa["radius_m"],
                           url=f"/alerts/{fa['id']}", is_mock=row["is_mock"], **text)
    if row["incident_id"]:
        from cheqworld.risk.service import district_at

        inc = (await conn.execute(select(t.incidents).where(
            t.incidents.c.id == row["incident_id"]))).mappings().one()
        point = inc["location"]
        lat = lon = district = None
        if point:
            lon, lat = point["coordinates"]
            district = await district_at(conn, lat, lon)    # exact: only the name leaves
            lon, lat = coarse_point(point)["coordinates"]   # the message: about 1 km
        return PushMessage(kind="incident", ref_id=inc["id"], title_en=row["message_title"],
                           title_hi=row["message_title"], body_en=row["message_body"],
                           body_hi=row["message_body"], label=inc["publish_label"] or "",
                           district=district, lat=lat, lon=lon, radius_m=None,
                           url=f"/incidents/{inc['id']}", is_mock=row["is_mock"])
    return PushMessage(kind=kind, ref_id=None, title_en=row["message_title"],
                       title_hi=row["message_title"], body_en=row["message_body"],
                       body_hi=row["message_body"], label="TEST", district=district_hint,
                       lat=None, lon=None, radius_m=None, url="/", is_mock=row["is_mock"])


async def deliver_now(engine, settings: Settings, notification_id: str, sender,
                      district_hint: str | None = None, everyone: bool = False) -> str:
    """Send one notification to its devices; returns the notification's new status.

    Three steps so no database transaction stays open while messages travel: (1) a short
    transaction picks the devices, (2) messages are sent with no transaction open, (3) a short
    transaction saves the results. A device deleted meanwhile is simply skipped, so a problem
    with one device never rolls back - and never re-sends - the others.
    """
    n, pd = t.notifications, t.push_deliveries
    async with engine.begin() as conn:
        row = (await conn.execute(select(n).where(n.c.id == notification_id))
               ).mappings().first()
        if row is None:
            return "gone"
        row = dict(row)
        if row["is_mock"] and not settings.push_send_mock:
            return row["status"]
        msg = await message_for(conn, settings, row, district_hint)
        earlier = dict((await conn.execute(select(pd.c.subscription_id, pd.c.status).where(
            pd.c.notification_id == notification_id))).all())
        done = {sid for sid, st in earlier.items() if st == "sent"}
        targets = [r for r in await recipients(conn, settings, msg.district, everyone)
                   if r["id"] not in done]
        if not targets and not done:
            await conn.execute(update(n).where(n.c.id == notification_id)
                               .values(status="no_recipients"))
            return "no_recipients"

    limit = asyncio.Semaphore(PARALLEL)

    async def one(sub):
        async with limit:
            try:
                return sub, await sender.send(sub["token"],
                                              fcm_payload(msg, sub["token"], sub["language"]))
            except Exception as exc:  # noqa: BLE001 - one device never stops the others
                return sub, SendResult("failed", exc.__class__.__name__)

    results = await asyncio.gather(*(one(s) for s in targets))

    now = utcnow()
    ps = t.push_subscriptions
    saved = []
    async with engine.begin() as conn:
        for sub, res in results:
            try:
                async with conn.begin_nested():
                    await conn.execute(pg_insert(pd).values(
                        notification_id=notification_id, subscription_id=sub["id"],
                        status=res.status, error=res.error, attempted_at=now)
                        .on_conflict_do_update(
                            index_elements=[pd.c.notification_id, pd.c.subscription_id],
                            set_={"status": res.status, "error": res.error,
                                  "attempted_at": now}))
            except IntegrityError:
                continue  # the device was switched off while we were sending
            saved.append(res)
            if res.status == "sent":
                await conn.execute(update(ps).where(ps.c.id == sub["id"])
                                   .values(failure_count=0))
            elif res.status == "gone":
                await conn.execute(update(ps).where(ps.c.id == sub["id"]).values(
                    disabled_at=now, disabled_reason="gone"))
            elif res.device_fault and earlier.get(sub["id"]) != "failed":
                # Counted once per message per device; outages never count.
                failures = sub["failure_count"] + 1
                await conn.execute(update(ps).where(ps.c.id == sub["id"]).values(
                    failure_count=failures,
                    **({"disabled_at": now, "disabled_reason": "failures"}
                       if failures >= MAX_FAILURES else {})))
        sent = len(done) + sum(r.status == "sent" for r in saved)
        total = len(done) + len(saved)
        status = "no_recipients" if total == 0 else (
            "sent" if sent == total else ("partly_sent" if sent else "failed"))
        await conn.execute(update(n).where(n.c.id == notification_id).values(status=status))
    return status


async def deliver_job(ctx, job: dict) -> None:
    payload = job.get("payload") or {}
    sender = get_sender(ctx.settings)
    if sender is None:
        return  # push off or not configured: the notification keeps its honest status
    if ctx.settings.push_strategy != "per_device":
        await sender.aclose()
        raise PermanentJobError("PUSH_STRATEGY=topics (approach B) is not built yet; "
                                "set PUSH_STRATEGY=per_device.")
    try:
        status = await deliver_now(ctx.engine, ctx.settings, payload["notification_id"],
                                   sender, payload.get("district"))
    finally:
        await sender.aclose()
    if status in ("partly_sent", "failed"):
        async with ctx.engine.connect() as conn:
            retry = await _retryable(conn, payload["notification_id"])
        if retry:
            raise DeliveryIncomplete(f"push {status}: some devices failed; retrying those only")


async def _retryable(conn: Conn, notification_id: str) -> bool:
    pd, ps = t.push_deliveries, t.push_subscriptions
    return (await conn.execute(select(pd.c.subscription_id).join(
        ps, ps.c.id == pd.c.subscription_id).where(
        pd.c.notification_id == notification_id, pd.c.status == "failed",
        ps.c.disabled_at.is_(None)).limit(1))).first() is not None


async def cleanup_push(conn: Conn, now: datetime) -> dict[str, int]:
    """Privacy: switched-off devices and delivery records older than 30 days are deleted."""
    cutoff = now - timedelta(days=RETENTION_DAYS)
    ps, pd = t.push_subscriptions, t.push_deliveries
    devices = (await conn.execute(delete(ps).where(
        ps.c.disabled_at.isnot(None), ps.c.disabled_at < cutoff))).rowcount
    deliveries = (await conn.execute(delete(pd).where(pd.c.attempted_at < cutoff))).rowcount
    return {"devices_deleted": devices, "deliveries_deleted": deliveries}


TEST_TITLE = "TEST - CheqWorld push check"
TEST_BODY = ("This is a test message from the CheqWorld backend. There is no alert. "
             "/ यह केवल परीक्षण संदेश है, कोई चेतावनी नहीं।")


async def push_test(engine, settings: Settings, district: str, sender) -> dict[str, Any]:
    """`cheqworld push-test`: record a clearly labelled TEST message and send it now to the
    devices signed up for `district` (or "all")."""
    from cheqworld.risk.service import STATE
    from cheqworld.schemas.common import new_id

    b = t.admin_boundaries
    async with engine.begin() as conn:
        known = set((await conn.execute(select(b.c.name).where(
            b.c.admin_level == 5, b.c.state_name == STATE))).scalars())
        if district != ALL and district not in known:
            raise ValueError(f"Unknown district {district!r}. Use 'all' or one of: "
                             f"{', '.join(sorted(known))}.")
        notification_id = new_id()
        await conn.execute(t.notifications.insert().values(
            id=notification_id, kind="test", channel="fcm_web_push",
            status="not_sent_channel_disabled", message_title=TEST_TITLE,
            message_body=TEST_BODY, created_at=utcnow(), is_mock=False))
    status = await deliver_now(engine, settings, notification_id, sender,
                               None if district == ALL else district, everyone=district == ALL)
    async with engine.connect() as conn:
        devices = (await conn.execute(select(t.push_deliveries.c.subscription_id).where(
            t.push_deliveries.c.notification_id == notification_id))).all()
    return {"notification_id": notification_id, "status": status, "devices": len(devices)}
