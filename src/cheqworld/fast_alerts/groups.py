"""Unverified groups (Part A, approved by Omar 19 Nov 2026; spec change).

Every usable community report creates or joins one group (a row in `fast_alerts`): the public
sees ONE item per event, labelled UNVERIFIED, until a moderator confirms or rejects it. Only
groups that pass the fast-alert gate (gate.py) also push. Off unless
UNVERIFIED_DISPLAY_ENABLED=true. Runs inside process_raw_item, in the event's transaction.

Usable = community report, inside Uttarakhand (phone GPS checked against the border, or ONE
unambiguous place from the Uttarakhand-only gazetteer), not flagged as spam, timing PRE / LIVE /
UNCLEAR, MOCK only in MOCK_MODE. A report joins the group of an exact copy or of a "possibly the
same event" partner: an active group (joined), an expired one (revived) or a confirmed one
(joined quietly; the moderator sees "matches a confirmed incident").
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import exists, func, or_, select, update

from cheqworld.alerts.categories import capped, group_categories
from cheqworld.alerts.severity import LEVELS, main_category, suggest_for_report
from cheqworld.auth import SYSTEM_ACTOR
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, Taxonomy
from cheqworld.core import audit
from cheqworld.core.enums import ACTIVE_STATES, SourceType
from cheqworld.core.public_text import clean_public_text
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point
from cheqworld.fast_alerts.gate import _attach_members, add_reason, district_lock
from cheqworld.fast_alerts.places import nearest_place, sender_key
from cheqworld.intake import SPAM_LINKS_REASON
from cheqworld.schemas.common import GeoPoint, new_id
from cheqworld.schemas.records import Event
from cheqworld.screening.rules import held_reasons

log = logging.getLogger(__name__)

MATCHES_CONFIRMED = "matches_confirmed_incident"
JOINABLE = ("active", "expired", "confirmed")


@dataclass
class GroupResult:
    group_id: str
    created: bool
    reason: str   # new | joined | joined_confirmed | revived


@dataclass
class _Where:
    point: GeoPoint
    district: str | None
    place_name: str | None


def _where(event: Event) -> _Where | None:
    loc = event.location
    if loc.point is None:
        return None
    if loc.method == "submitted_gps":
        return _Where(loc.point, loc.district, None) if loc.border_check == "inside" else None
    if loc.method == "gazetteer" and len(loc.candidates) == 1 \
            and loc.quality not in ("ambiguous", "missing", "outside_coverage"):
        c = loc.candidates[0]
        return _Where(c.point, c.district or loc.district, c.name)
    return None


def eligible(settings: Settings, rules: AlertRules, event: Event) -> bool:
    return (settings.unverified_display_enabled
            and str(event.source.type) == SourceType.USER_REPORT.value
            and (settings.mock_mode or not event.is_mock)
            and SPAM_LINKS_REASON not in event.review.reasons
            and not held_reasons(event.review.reasons)   # report filter: held for moderator
            and str(event.timing.classification) in rules.unverified["show_timing"]
            and _where(event) is not None)


def public_words(event: Event) -> str | None:
    """The reporter's own words for the public: the transcript for voice/video, nothing for
    documents (only the title is shown), otherwise the typed text. Always cleaned."""
    kind = str(event.report_type)
    if kind == "document":
        return None
    raw = event.text.analysis_text if kind in ("voice", "video") else event.text.cleaned
    return clean_public_text(raw)


async def group_of_event(conn: Conn, event_id: str) -> str | None:
    fe = t.fast_alert_events
    return (await conn.execute(select(fe.c.fast_alert_id).where(fe.c.event_id == event_id))
            ).scalar_one_or_none()


async def _partner_group(conn: Conn, event: Event) -> dict | None:
    partners = [x["event_id"] for x in event.extra.get("possible_same_events") or []]
    if event.duplicate.duplicate_of:
        partners.append(event.duplicate.duplicate_of)
    if not partners:
        return None
    fa, fe, i = t.fast_alerts, t.fast_alert_events, t.incidents
    # A confirmed group is joined only while its incident is still live on the map; once it
    # has ended (over, taken down, or 24 h quiet) a new report starts a new UNVERIFIED group
    # instead of joining silently (Omar 1 Dec 2026).
    still_live = exists().where(i.c.id == fa.c.incident_id, i.c.published.is_(True),
                                i.c.state.in_([s.value for s in ACTIVE_STATES]))
    rows = (await conn.execute(
        select(fa).join(fe, fe.c.fast_alert_id == fa.c.id)
        .where(fe.c.event_id.in_(partners), fa.c.status.in_(JOINABLE),
               or_(fa.c.status != "confirmed", still_live))
        .order_by(fa.c.created_at.desc()))).mappings().all()
    # An active group first, then a confirmed one, then an expired one.
    for status in ("active", "confirmed", "expired"):
        for r in rows:
            if r["status"] == status:
                return dict(r)
    return None


async def _recent_group_nearby(conn: Conn, settings: Settings, event: Event, hazard: str,
                               point: GeoPoint) -> dict | None:
    """An active group of the same hazard near this report, started within the duplicate
    window: found under the district lock, so two FIRST reports of one event processed at the
    same moment (neither linked to the other yet) still end in one group (20 Nov 2026)."""
    fa = t.fast_alerts
    since = utcnow() - timedelta(hours=settings.duplicate_window_hours)
    row = (await conn.execute(
        select(fa).where(fa.c.status == "active", fa.c.hazard == hazard,
                         fa.c.is_mock.is_(event.is_mock), fa.c.created_at >= since,
                         func.ST_DWithin(fa.c.location, geog_point(point.lat, point.lon),
                                         settings.duplicate_radius_m))
        .order_by(fa.c.created_at).limit(1))).mappings().first()
    return dict(row) if row else None


async def track(conn: Conn, settings: Settings, rules: AlertRules, taxonomy: Taxonomy,
                event: Event) -> GroupResult | None:
    if not eligible(settings, rules, event) or await group_of_event(conn, event.id):
        return None
    where = _where(event)
    labels = [c.label for c in event.categories]
    severity = suggest_for_report(rules, labels, event.text.analysis_text)
    now = utcnow()
    fa = t.fast_alerts
    await district_lock(conn, where.district)  # one group per event under concurrency

    main = main_category(rules, [x for x in labels if x != taxonomy.fallback])
    group = await _partner_group(conn, event) or await _recent_group_nearby(
        conn, settings, event, main or taxonomy.fallback, where.point)
    if group is not None:
        await _attach_members(conn, group["id"], [event.id], urgent=group["pushed"])
        values = {"last_report_at": now}
        if not group["categories_by_moderator"] and group["status"] != "confirmed":
            # Until a moderator sets them, the reports add up (1 Dec 2026): "road blocked" +
            # "landslide" = both, the most serious leads the public title and topic.
            before = group_categories(group)
            cats = capped(rules, taxonomy, before + labels)
            if cats != before:
                follow = {"categories": cats, "hazard": cats[0]}
                if cats != [taxonomy.fallback]:
                    follow["topic"] = taxonomy.topic_of(cats[0])
                # Only while no moderator has set them meanwhile (review 2 Dec 2026: the group
                # was read without a lock; a "Change category" saved since must win).
                await conn.execute(update(fa).where(fa.c.id == group["id"],
                                                    fa.c.categories_by_moderator.is_(False))
                                   .values(**follow))
        if LEVELS.index(severity) > LEVELS.index(group["severity"] or "low"):
            values["severity"] = severity
        if not group["public_text"] and (words := public_words(event)):
            values["public_text"] = words
        reason = {"active": "joined", "expired": "revived", "confirmed": "joined_confirmed"}[
            group["status"]]
        if reason == "revived":
            values["status"] = "active"
        await conn.execute(update(fa).where(fa.c.id == group["id"]).values(**values))
        if reason == "joined_confirmed":
            await add_reason(conn, [event.id], MATCHES_CONFIRMED)
        await audit.record(conn, SYSTEM_ACTOR, f"unverified.{reason}", "fast_alert",
                           group["id"], event_id=event.id)
        return GroupResult(group["id"], False, reason)

    hint = (event.extra.get("reporter_hint") or {}).get("topic")
    topic = taxonomy.topic_of(main) if main else (hint or "other")
    cats = capped(rules, taxonomy, labels) or [taxonomy.fallback]
    place = where.place_name or await nearest_place(conn, where.point,
                                                    include_mock=event.is_mock) \
        or where.district
    group_id = new_id()
    await conn.execute(fa.insert().values(
        id=group_id, hazard=cats[0], categories=cats, trigger_rule="display_only",
        district=where.district, location=where.point.model_dump(), place_name=place,
        radius_m=float(rules.fast_alerts["radius_m"]["single"]), status="active",
        report_count=0, trigger_sender=await sender_key(conn, event.raw_item_id),
        created_at=now, last_report_at=now, is_mock=event.is_mock, pushed=False,
        severity=severity, topic=topic, public_text=public_words(event)))
    await _attach_members(conn, group_id, [event.id], urgent=False)
    await audit.record(conn, SYSTEM_ACTOR, "unverified.created", "fast_alert", group_id,
                       event_id=event.id, severity=severity, topic=topic)
    log.info("Unverified group %s: %s near %s", group_id, main, place)
    return GroupResult(group_id, True, "new")


async def public_counts(conn: Conn, group_id: str) -> tuple[int, int]:
    """(reports, different people) of a group, leaving out reports a moderator rejected or
    closed: "reported by N people" follows the moderator's per-report decisions."""
    fe, e = t.fast_alert_events, t.events
    row = (await conn.execute(
        select(func.count(), func.count(func.distinct(fe.c.sender_key)))
        .select_from(fe.join(e, e.c.id == fe.c.event_id))
        .where(fe.c.fast_alert_id == group_id,
               func.coalesce(e.c.review_decision, "").notin_(["reject", "acknowledge"]))
    )).one()
    return int(row[0]), int(row[1])


async def expire_stale(conn: Conn, settings: Settings, rules: AlertRules,
                       now: datetime) -> int:
    """Hide groups with no decision for hide_after_hours after their latest report. The
    reports stay in the moderator queue; no push (people who got UNVERIFIED still get
    CONFIRMED if a moderator confirms later). Only with the switch on."""
    if not settings.unverified_display_enabled:
        return 0
    fa = t.fast_alerts
    cutoff = now - timedelta(hours=float(rules.unverified["hide_after_hours"]))
    ids = list((await conn.execute(
        update(fa).where(fa.c.status == "active",
                         func.coalesce(fa.c.last_report_at, fa.c.created_at) <= cutoff)
        .values(status="expired").returning(fa.c.id))).scalars())
    for group_id in ids:
        await audit.record(conn, SYSTEM_ACTOR, "unverified.expired", "fast_alert", group_id)
    return len(ids)
