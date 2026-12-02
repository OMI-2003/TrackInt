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

from cheqworld.alerts.categories import capped, group_categories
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
from cheqworld.screening.rules import flag_reasons, held_reasons

log = logging.getLogger(__name__)

URGENT = "urgent"
REASON = "fast_alert_sent"
HELD_BACK = "fast_alert_held_back"
UNCONFIRMED = "fast_alert_unconfirmed_3h"
CHANNEL = "fcm_web_push"


def taxonomy_of(settings: Settings):
    from cheqworld.config_files import load_taxonomy

    return load_taxonomy(settings.config_dir)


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
            or held_reasons(event.review.reasons)   # report filter (19 Nov): never pushed
            or event.timing.classification != EventTiming.LIVE
            or loc.method != "submitted_gps" or loc.point is None
            or loc.accuracy_m is None or loc.accuracy_m > cfg["max_gps_accuracy_m"]
            or loc.border_check != "inside"):
        return None
    fe, fa = t.fast_alert_events, t.fast_alerts
    own = (await conn.execute(select(fa.c.id, fa.c.pushed, fa.c.hazard, fa.c.categories,
                                     fa.c.categories_by_moderator)
                              .join(fe, fe.c.fast_alert_id == fa.c.id)
                              .where(fe.c.event_id == event.id))).first()
    if own is not None and own.pushed:
        return None  # already part of a pushed alert (processing repeated)
    # Part A: the report may already sit in a display-only group (groups.py); if the gate
    # passes, that same group is upgraded to pushed - never a second pin for one event.
    own_group = own.id if own is not None else None

    linked = [x["event_id"] for x in event.extra.get("possible_same_events") or []]
    if own_group is None and linked and (alert_id := await _active_alert_of(conn, linked)):
        await _attach(conn, alert_id, [event.id])
        log.info("Fast alert %s: report %s joined (same event)", alert_id, event.id)
        return FastAlertResult(alert_id, False, "joined_group")

    if flag_reasons(event.review.reasons):
        return None  # flagged (20 Nov 2026): shown, may join an active alert, never starts a push
    found = await _hazard(conn, settings, cfg, event)
    if found is None:
        return None
    hazard, rule, event_ids = found
    if own is not None and own.categories_by_moderator and hazard not in group_categories(
            own._mapping):
        # The moderator set this alert's categories and ruled this hazard out (1 Dec 2026):
        # no push that contradicts them; the report stays in the group.
        return None
    now = utcnow()
    fa = t.fast_alerts
    await district_lock(conn, loc.district)  # two workers cannot both pass the brakes
    if own_group is None and linked and (alert_id := await _active_alert_of(conn, linked)):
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

    radius = float(cfg["radius_m"]["single" if rule == "single_report" else "two"])
    if own_group is not None:
        alert_id = own_group
        place = (await conn.execute(select(fa.c.place_name).where(fa.c.id == alert_id))
                 ).scalar_one() or loc.district
        values = {"pushed": True, "trigger_rule": rule, "radius_m": radius,
                  "pushed_hazard": hazard, "last_report_at": now}
        await conn.execute(update(fa).where(fa.c.id == alert_id).values(**values))
        if not own.categories_by_moderator:
            # The pushed hazard joins the list; the most serious still leads (1 Dec 2026) -
            # only while no moderator has set them meanwhile (review 2 Dec 2026).
            taxonomy = taxonomy_of(settings)
            cats = capped(rules, taxonomy, group_categories(own._mapping) + [hazard])
            await conn.execute(update(fa).where(fa.c.id == alert_id,
                                                fa.c.categories_by_moderator.is_(False))
                               .values(categories=cats, hazard=cats[0],
                                       topic=taxonomy.topic_of(cats[0])))
        await _attach(conn, alert_id, event_ids)
        await _mark_urgent(conn, list((await conn.execute(
            select(fe.c.event_id).where(fe.c.fast_alert_id == alert_id))).scalars()))
    else:
        place = await nearest_place(conn, loc.point, include_mock=event.is_mock) \
            or loc.district
        alert_id = new_id()
        await conn.execute(fa.insert().values(
            id=alert_id, hazard=hazard, pushed_hazard=hazard,
            categories=capped(rules, taxonomy_of(settings),
                              [hazard] + [c.label for c in event.categories]),
            trigger_rule=rule, district=loc.district,
            location=loc.point.model_dump(), place_name=place, radius_m=radius,
            status="active", report_count=0, trigger_sender=sender, created_at=now,
            last_report_at=now, is_mock=event.is_mock))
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
    single = [] if any(h in found for h in cfg.get("no_single_report_with", [])) \
        else cfg["single_report_types"]
    for hazard in single:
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
    same checks the report itself had to pass, not held or flagged by the report filter, and
    not closed by the moderator."""
    e, r = t.events, t.raw_items
    return [r.c.source_type == SourceType.USER_REPORT.value, e.c.duplicate_of.is_(None),
            e.c.timing_classification == EventTiming.LIVE.value,
            e.c.location_method == "submitted_gps",
            e.c.location_accuracy_m <= cfg["max_gps_accuracy_m"],
            e.c.location_border_check == "inside",
            ~e.c.review_reasons.contains([SPAM_LINKS_REASON]),
            func.coalesce(e.c.review_decision, "").notin_(["reject", "acknowledge"]),
            no_filter_reason()]


def no_filter_reason():
    """SQL: the event has no report-filter reason (held_* or flag_*, 20 Nov 2026): such a report
    is never a second witness. Matches reasons that START with the prefix (not e.g.
    'fast_alert_held_back')."""
    joined = func.concat(",", func.array_to_string(t.events.c.review_reasons, ","))
    return ~(joined.like("%,held\\_%") | joined.like("%,flag\\_%"))


async def people_count(conn: Conn, alert_id: str) -> int:
    """Different people behind a push. Held or flagged reports never count (final review
    20 Nov 2026): the push must not claim corroboration the filter does not give."""
    fe, e = t.fast_alert_events, t.events
    return (await conn.execute(
        select(func.count(func.distinct(fe.c.sender_key)))
        .select_from(fe.join(e, e.c.id == fe.c.event_id))
        .where(fe.c.fast_alert_id == alert_id, no_filter_reason()))).scalar_one()


async def add_reason(conn: Conn, event_ids: list[str], reason: str) -> None:
    """Add a review reason to these events and their tasks (once)."""
    rt, e = t.review_tasks, t.events
    for column, table, key in ((rt.c.reasons, rt, rt.c.event_id),
                               (e.c.review_reasons, e, e.c.id)):
        await conn.execute(update(table).where(key.in_(event_ids)).values({
            column: func.array_append(func.array_remove(column, reason), reason)}))


async def _count(conn: Conn, condition, is_mock: bool, since) -> int:
    """Pushed alerts only: display-only groups (Part A) never use up the brakes."""
    fa = t.fast_alerts
    return (await conn.execute(select(func.count()).select_from(fa).where(
        condition, fa.c.is_mock.is_(is_mock), fa.c.pushed.is_(True),
        fa.c.created_at >= since))).scalar_one()


async def _active_alert_of(conn: Conn, event_ids: list[str]) -> str | None:
    fa, fe = t.fast_alerts, t.fast_alert_events
    return (await conn.execute(
        select(fa.c.id).join(fe, fe.c.fast_alert_id == fa.c.id)
        .where(fe.c.event_id.in_(event_ids), fa.c.status == "active", fa.c.pushed.is_(True))
        .order_by(fa.c.created_at.desc()).limit(1))).scalar_one_or_none()


async def _attach(conn: Conn, alert_id: str, event_ids: list[str]) -> None:
    """Link events to a pushed alert and move their review tasks to the top."""
    await _attach_members(conn, alert_id, event_ids, urgent=True)


async def _attach_members(conn: Conn, alert_id: str, event_ids: list[str], *,
                          urgent: bool) -> list[str]:
    """Link events to the group (count + 1 each, latest report time). Pushed groups also move
    the reports to the top of the review queue (urgent). Returns the newly linked event ids."""
    fe, fa, e = t.fast_alert_events, t.fast_alerts, t.events
    now = utcnow()
    new = [i for i in event_ids if not (await conn.execute(
        select(fe.c.event_id).where(fe.c.event_id == i))).first()]
    if not new:
        return []
    raw_ids = dict((await conn.execute(select(e.c.id, e.c.raw_item_id)
                                       .where(e.c.id.in_(new)))).all())
    await conn.execute(fe.insert(), [
        {"fast_alert_id": alert_id, "event_id": i, "added_at": now,
         "sender_key": await sender_key(conn, raw_ids[i])} for i in new])
    await conn.execute(update(fa).where(fa.c.id == alert_id)
                       .values(report_count=fa.c.report_count + len(new), last_report_at=now))
    if urgent:
        await _mark_urgent(conn, new)
    return new


async def _mark_urgent(conn: Conn, event_ids: list[str]) -> None:
    rt, e = t.review_tasks, t.events
    for column, table, key in ((rt.c.reasons, rt, rt.c.event_id),
                               (e.c.review_reasons, e, e.c.id)):
        priority = rt.c.priority if table is rt else e.c.review_priority
        await conn.execute(update(table).where(key.in_(event_ids)).values({
            priority: URGENT,
            column: func.array_append(func.array_remove(column, REASON), REASON)}))
