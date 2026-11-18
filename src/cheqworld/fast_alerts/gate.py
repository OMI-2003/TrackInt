"""Which community reports trigger a fast UNVERIFIED alert (approved by Omar 17 Nov 2026).

Runs inside process_raw_item, in the same transaction as the new event. All numbers come from
config/alert_rules.yaml -> fast_alerts. Off unless FAST_ALERTS_ENABLED=true.

A report triggers an alert when it is a LIVE community report with phone GPS (accuracy known
and <= max_gps_accuracy_m) inside Uttarakhand, not a duplicate, not flagged as spam, and:
- single-report types (flood, cloudburst, landslide, avalanche): keyword rules found the type
  AND the category model agrees (score >= CATEGORY_MODEL_THRESHOLD); or
- two-report types (fire, accident, ...): a second, different sender reported the same type
  within second_report_radius_m and second_report_window_hours.
Brakes: per sender per day, per district per hour, one alert per event group (later reports
of the same event join it). The model only names the hazard; it never decides that a report
is true.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select, text, update

from cheqworld.auth import SYSTEM_ACTOR
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules
from cheqworld.core import audit
from cheqworld.core.enums import EventTiming, SourceType
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.fast_alerts import messages
from cheqworld.fast_alerts.places import UNKNOWN_SENDER, nearest_place, sender_key
from cheqworld.intake import SPAM_LINKS_REASON
from cheqworld.schemas.common import new_id
from cheqworld.schemas.records import Event

log = logging.getLogger(__name__)

URGENT = "urgent"
REASON = "fast_alert_sent"
HELD_BACK = "fast_alert_held_back"
UNCONFIRMED = "fast_alert_unconfirmed_3h"
CHANNEL = "fcm_web_push"


@dataclass
class FastAlertResult:
    alert_id: str
    created: bool
    reason: str   # single_report | two_reports | joined_group


def delivery_status(is_mock: bool) -> str:
    """Push sending is added in step 9C (Firebase); until then messages are only recorded."""
    return "mock_logged" if is_mock else "not_sent_channel_disabled"


async def consider(conn: Conn, settings: Settings, rules: AlertRules,
                   event: Event) -> FastAlertResult | None:
    if not settings.fast_alerts_enabled:
        return None
    cfg = rules.fast_alerts
    loc = event.location
    if (str(event.source.type) != SourceType.USER_REPORT.value
            or event.duplicate.duplicate_of
            or SPAM_LINKS_REASON in event.review.reasons
            or event.timing.classification != EventTiming.LIVE
            or loc.method != "submitted_gps" or loc.point is None
            or loc.accuracy_m is None or loc.accuracy_m > cfg["max_gps_accuracy_m"]
            or loc.border_check != "inside"):
        return None
    fe = t.fast_alert_events
    if (await conn.execute(select(fe.c.event_id).where(fe.c.event_id == event.id))).first():
        return None  # already part of an alert (processing repeated)

    linked = [x["event_id"] for x in event.extra.get("possible_same_events") or []]
    if linked and (alert_id := await _active_alert_of(conn, linked)):
        await _attach(conn, alert_id, [event.id])
        log.info("Fast alert %s: report %s joined (same event)", alert_id, event.id)
        return FastAlertResult(alert_id, False, "joined_group")

    found = await _hazard(conn, settings, cfg, event)
    if found is None:
        return None
    hazard, rule, event_ids = found
    now = utcnow()
    fa = t.fast_alerts
    await district_lock(conn, loc.district)  # two workers cannot both pass the brakes
    if linked and (alert_id := await _active_alert_of(conn, linked)):
        # Created by another worker while we waited for the lock: join it, no second push.
        await _attach(conn, alert_id, [event.id])
        return FastAlertResult(alert_id, False, "joined_group")
    sender = await sender_key(conn, event.raw_item_id)
    sent_by_sender = await _count(conn, fa.c.trigger_sender == sender, event.is_mock,
                                  now - timedelta(days=1))
    in_district = await _count(conn, fa.c.district == loc.district, event.is_mock,
                               now - timedelta(hours=1))
    if sent_by_sender >= cfg["per_sender_per_day"] or in_district >= cfg["per_district_per_hour"]:
        log.warning("Fast alert held back by a brake (sender %s today, %s in %s this hour)",
                    sent_by_sender, in_district, loc.district)
        # Recorded, and the moderator sees why this urgent-looking report got no fast alert.
        await add_reason(conn, [event.id], HELD_BACK)
        await audit.record(conn, SYSTEM_ACTOR, "fast_alert.held_back", "event", event.id,
                           hazard=hazard, sender_today=sent_by_sender,
                           district_this_hour=in_district)
        return None

    place = await nearest_place(conn, loc.point, include_mock=event.is_mock) or loc.district
    alert_id = new_id()
    await conn.execute(fa.insert().values(
        id=alert_id, hazard=hazard, trigger_rule=rule, district=loc.district,
        location=loc.point.model_dump(), place_name=place,
        radius_m=float(cfg["radius_m"]["single" if rule == "single_report" else "two"]),
        status="active", report_count=0, trigger_sender=sender, created_at=now,
        is_mock=event.is_mock))
    await _attach(conn, alert_id, event_ids)
    title, body = messages.push(rules, "alert", hazard=hazard, place=place,
                                count=await people_count(conn, alert_id))
    await record_message(conn, alert_id, "fast_alert", title, body, event.is_mock)
    await audit.record(conn, SYSTEM_ACTOR, "fast_alert.created", "fast_alert", alert_id,
                       hazard=hazard, rule=rule, events=",".join(event_ids))
    log.warning("FAST ALERT %s: %s near %s (%s)", alert_id, hazard, place, rule)
    return FastAlertResult(alert_id, True, rule)


async def record_message(conn: Conn, alert_id: str, kind: str, title: str, body: str,
                         is_mock: bool) -> None:
    from cheqworld.notifications.deliver import queue_delivery

    notification_id = new_id()
    await conn.execute(t.notifications.insert().values(
        id=notification_id, fast_alert_id=alert_id, kind=kind, channel=CHANNEL,
        status=delivery_status(is_mock), message_title=title[:300], message_body=body,
        created_at=utcnow(), is_mock=is_mock))
    await queue_delivery(conn, notification_id)  # the worker sends it (step 9C)


async def _hazard(conn: Conn, settings: Settings, cfg: dict,
                  event: Event) -> tuple[str, str, list[str]] | None:
    found = {c.label: c for c in event.categories}
    scores = event.extra.get("category_model_scores") or {}
    for hazard in cfg["single_report_types"]:
        c = found.get(hazard)
        if c and c.method == "keyword_rules" \
                and scores.get(hazard, 0.0) >= settings.category_model_threshold:
            return hazard, "single_report", [event.id]
    two = [h for h in cfg["two_report_types"] if h in found]
    if not two:
        return None
    me = await sender_key(conn, event.raw_item_id)
    if me == UNKNOWN_SENDER:
        return None  # cannot tell this sender apart: never a second independent person
    for link in event.extra.get("possible_same_events") or []:
        if (link["distance_m"] > cfg["second_report_radius_m"]
                or link["hours_apart"] > cfg["second_report_window_hours"]):
            continue
        shared = [h for h in two if h in link["shared_categories"]]
        if not shared:
            continue
        e = t.events
        other = (await conn.execute(
            select(t.raw_items.c.id).join(e, e.c.raw_item_id == t.raw_items.c.id)
            .where(e.c.id == link["event_id"], *clean_witness(cfg)))).first()
        if other is None:
            continue
        if await sender_key(conn, other.id) not in (me, UNKNOWN_SENDER):
            return shared[0], "two_reports", [link["event_id"], event.id]
    return None


async def district_lock(conn: Conn, district: str | None) -> None:
    """Transaction-scoped lock per district around the brake check and the new alert."""
    await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                       {"k": f"fast_alert:{district}"})


def clean_witness(cfg: dict) -> list:
    """SQL conditions (events JOIN raw_items) for a report that may count as a witness: the
    same checks the report itself had to pass, and not closed by the moderator."""
    e, r = t.events, t.raw_items
    return [r.c.source_type == SourceType.USER_REPORT.value, e.c.duplicate_of.is_(None),
            e.c.timing_classification == EventTiming.LIVE.value,
            e.c.location_method == "submitted_gps",
            e.c.location_accuracy_m <= cfg["max_gps_accuracy_m"],
            e.c.location_border_check == "inside",
            ~e.c.review_reasons.contains([SPAM_LINKS_REASON]),
            func.coalesce(e.c.review_decision, "").notin_(["reject", "acknowledge"])]


async def people_count(conn: Conn, alert_id: str) -> int:
    fe = t.fast_alert_events
    return (await conn.execute(select(func.count(func.distinct(fe.c.sender_key)))
                               .where(fe.c.fast_alert_id == alert_id))).scalar_one()


async def add_reason(conn: Conn, event_ids: list[str], reason: str) -> None:
    """Add a review reason to these events and their tasks (once)."""
    rt, e = t.review_tasks, t.events
    for column, table, key in ((rt.c.reasons, rt, rt.c.event_id),
                               (e.c.review_reasons, e, e.c.id)):
        await conn.execute(update(table).where(key.in_(event_ids)).values({
            column: func.array_append(func.array_remove(column, reason), reason)}))


async def _count(conn: Conn, condition, is_mock: bool, since) -> int:
    fa = t.fast_alerts
    return (await conn.execute(select(func.count()).select_from(fa).where(
        condition, fa.c.is_mock.is_(is_mock), fa.c.created_at >= since))).scalar_one()


async def _active_alert_of(conn: Conn, event_ids: list[str]) -> str | None:
    fa, fe = t.fast_alerts, t.fast_alert_events
    return (await conn.execute(
        select(fa.c.id).join(fe, fe.c.fast_alert_id == fa.c.id)
        .where(fe.c.event_id.in_(event_ids), fa.c.status == "active")
        .order_by(fa.c.created_at.desc()).limit(1))).scalar_one_or_none()


async def _attach(conn: Conn, alert_id: str, event_ids: list[str]) -> None:
    """Link events to the alert (count + 1 each) and move their review tasks to the top."""
    fe, fa, rt, e = t.fast_alert_events, t.fast_alerts, t.review_tasks, t.events
    now = utcnow()
    new = [i for i in event_ids if not (await conn.execute(
        select(fe.c.event_id).where(fe.c.event_id == i))).first()]
    if not new:
        return
    raw_ids = dict((await conn.execute(select(e.c.id, e.c.raw_item_id)
                                       .where(e.c.id.in_(new)))).all())
    await conn.execute(fe.insert(), [
        {"fast_alert_id": alert_id, "event_id": i, "added_at": now,
         "sender_key": await sender_key(conn, raw_ids[i])} for i in new])
    await conn.execute(update(fa).where(fa.c.id == alert_id)
                       .values(report_count=fa.c.report_count + len(new)))
    for column, table, key in ((rt.c.reasons, rt, rt.c.event_id),
                               (e.c.review_reasons, e, e.c.id)):
        priority = rt.c.priority if table is rt else e.c.review_priority
        await conn.execute(update(table).where(key.in_(new)).values({
            priority: URGENT,
            column: func.array_append(func.array_remove(column, REASON), REASON)}))
