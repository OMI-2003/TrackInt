"""A lighter moderator queue (approved by Omar 17 Nov 2026).

- Bundles: open tasks whose reports are linked as "possibly the same event" form one card.
- Auto-close: low-priority noise (not high impact, no same-event link, no fast alert) waiting
  longer than auto_close_after_hours is closed with decision 'acknowledge' by 'system'. Nothing
  is deleted; a moderator can reopen it. Runs only when FAST_ALERTS_ENABLED=true.
"""

from datetime import datetime, timedelta

from sqlalchemy import and_, exists, func, not_, or_, select, update

from cheqworld.auth import SYSTEM_ACTOR
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules
from cheqworld.core import audit
from cheqworld.db import Conn, mock_clause
from cheqworld.db import tables as t

OPEN = ("pending", "in_review", "needs_info")
PRIORITY_ORDER = {"urgent": 0, "high": 1, "normal": 2, "low": 3}


def starts_with_reason(column, prefix: str):
    """SQL: one of the reasons (text array) starts with `prefix` (e.g. 'held_', 'flag_'; never
    'fast_alert_held_back')."""
    return func.concat(",", func.array_to_string(column, ",")).like(
        "%," + prefix.replace("_", "\\_") + "%")
AUTO_CLOSE_NOTE = "auto-closed: low priority"
BACKGROUND_NOTE = "auto-closed: background item older than {hours:g} h"
WAITING_NOTE = "auto-closed: waiting longer than {hours:g} h"
# Always to a person (design): unclear place or time, and sensitive types - unless it is spam.
UNCLEAR_REASONS = ("timing_unclear", "location_ambiguous", "location_missing")
SENSITIVE_LABELS = ("crime", "protest", "medical_emergency", "accident")
SPAM_REASON = "possible_spam_links"


async def _links(conn: Conn, event_ids: list[str]) -> list[tuple[str, str]]:
    """(event, earlier event) pairs from events.extra.possible_same_events."""
    e = t.events
    rows = await conn.execute(select(e.c.id, e.c.extra).where(e.c.id.in_(event_ids)))
    return [(r.id, link["event_id"]) for r in rows
            for link in (r.extra or {}).get("possible_same_events") or []]


async def components(conn: Conn, task_rows: list[dict]) -> list[list[dict]]:
    """Group tasks whose events are linked (directly or through each other)."""
    by_event = {r["event_id"]: r for r in task_rows}
    parent = {i: i for i in by_event}

    def root(i: str) -> str:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in await _links(conn, list(by_event)):
        if a in parent and b in parent:
            parent[root(a)] = root(b)
    groups: dict[str, list[dict]] = {}
    for event_id, row in by_event.items():
        groups.setdefault(root(event_id), []).append(row)
    return list(groups.values())


def sort_key(row: dict) -> tuple:
    return (PRIORITY_ORDER.get(row["priority"], 2), row["created_at"])


async def grouped_cards(conn: Conn, task_rows: list[dict]) -> list[dict]:
    cards = []
    for group in await components(conn, task_rows):
        group.sort(key=sort_key)
        head = group[0]
        cards.append({**head, "related_task_ids": [r["id"] for r in group[1:]],
                      "report_count": len(group),
                      "oldest_created_at": min(r["created_at"] for r in group)})
    cards.sort(key=lambda c: (PRIORITY_ORDER.get(c["priority"], 2), -c["report_count"],
                              c["created_at"]))
    return cards


async def related_task_ids(conn: Conn, task_id: str) -> list[str]:
    """Other open tasks in the same bundle as task_id."""
    rt = t.review_tasks
    me = (await conn.execute(select(rt.c.event_id, rt.c.is_mock).where(rt.c.id == task_id))
          ).first()
    if me is None:
        return []
    rows = [dict(r) for r in (await conn.execute(
        select(rt.c.id, rt.c.event_id, rt.c.priority, rt.c.created_at)
        .where(or_(rt.c.status.in_(OPEN), rt.c.id == task_id),
               rt.c.is_mock.is_(me.is_mock)))).mappings()]
    for group in await components(conn, rows):
        if any(r["id"] == task_id for r in group):
            return [r["id"] for r in group if r["id"] != task_id]
    return []


async def auto_close_noise(conn: Conn, settings: Settings, rules: AlertRules,
                           now: datetime) -> int:
    if not (settings.fast_alerts_enabled or settings.unverified_display_enabled):
        return 0
    from cheqworld.fast_alerts.followup import on_event_closed

    rt, e, fe, fa = t.review_tasks, t.events, t.fast_alert_events, t.fast_alerts
    hours = float(rules.fast_alerts["auto_close_after_hours"])
    linked_from_later = exists().where(
        t.events.alias("later").c.extra["possible_same_events"].op("@>")(
            func.jsonb_build_array(func.jsonb_build_object("event_id", e.c.id))))
    ids = list((await conn.execute(
        select(rt.c.id).join(e, e.c.id == rt.c.event_id)
        .where(rt.c.status == "pending", rt.c.priority == "low",
               rt.c.created_at <= now - timedelta(hours=hours),
               e.c.high_impact.is_(False),
               not_(exists().where(t.event_categories.c.event_id == e.c.id,
                                   t.event_categories.c.label.in_(SENSITIVE_LABELS))),
               or_(e.c.review_reasons.contains([SPAM_REASON]),
                   not_(e.c.review_reasons.overlap(list(UNCLEAR_REASONS)))),
               not_(e.c.extra.has_key("possible_same_events")),
               # Held by the report filter: always waits for a person (20 Nov 2026) - except
               # link spam, which is closed automatically as before (17 Nov design).
               or_(e.c.review_reasons.contains([SPAM_REASON]),
                   not_(starts_with_reason(e.c.review_reasons, "held_"))),
               not_(linked_from_later),
               # Pushed alerts are never closed by the system; display-only groups (Part A) are.
               not_(exists().where(fe.c.event_id == e.c.id, fe.c.fast_alert_id == fa.c.id,
                                   fa.c.pushed.is_(True)))))).scalars())
    for task_id in ids:
        event_id = (await conn.execute(update(rt).where(rt.c.id == task_id).values(
            status="done", decision="acknowledge", decision_notes=AUTO_CLOSE_NOTE,
            decided_by=SYSTEM_ACTOR.id, decided_at=now).returning(rt.c.event_id))).scalar_one()
        await conn.execute(update(e).where(e.c.id == event_id).values(
            review_decision="acknowledge", review_decided_by=SYSTEM_ACTOR.id,
            review_decided_at=now))
        await audit.record(conn, SYSTEM_ACTOR, "review.auto_closed", "review_task", task_id,
                           rule=AUTO_CLOSE_NOTE)
        await on_event_closed(conn, rules, event_id, SYSTEM_ACTOR)  # group may end (no push)
    return len(ids)



def background_clause(rules: AlertRules):
    """SQL: the review task's report came from a background source (news, satellite)."""
    rt, e, r = t.review_tasks, t.events, t.raw_items
    return rt.c.event_id.in_(select(e.c.id).join(r, r.c.id == e.c.raw_item_id).where(
        r.c.source_id.in_(rules.review_queue["background_sources"])))


def verified_clause(rules: AlertRules):
    """SQL: the review task's item came from a verified source (IMD, SACHET, USGS, EMSC; Omar
    16 Dec 2026). Such items never wait for the moderator: old pending tasks are left out of the
    list (not closed, so the pin stays on the map). A point near the state line still waits
    (alerts/verification.py needs_border_decision)."""
    from cheqworld.alerts.verification import BORDER_TYPES

    rt, e, r = t.review_tasks, t.events, t.raw_items
    return rt.c.event_id.in_(select(e.c.id).join(r, r.c.id == e.c.raw_item_id).where(
        r.c.source_id.in_(rules.verification["verified_sources"]),
        or_(r.c.source_type.not_in(BORDER_TYPES),
            e.c.location_border_check.in_(["inside", "outside"]))))


BULK_NOTE = "closed in bulk by a moderator (older than {hours} h)"


async def bulk_close_background(conn: Conn, settings: Settings, rules: AlertRules,
                                source_ids: list[str], actor, hours: int, now: datetime, *,
                                dry_run: bool) -> int:
    """Close PENDING Background tasks of these sources older than `hours` (Omar 26 Nov 2026):
    decision "acknowledge" by the moderator, audited, reopenable. Never touches anything else:
    no held or flagged item, no sample item the queue hides, and never an item someone decided
    in the meantime. Like tidy_background it records no evaluation example (not a real review
    label) and runs no fast-alert follow-up (fast alerts come only from community reports)."""
    rt, e, r = t.review_tasks, t.events, t.raw_items
    ids = list((await conn.execute(
        select(rt.c.id).join(e, e.c.id == rt.c.event_id).join(r, r.c.id == e.c.raw_item_id)
        .where(rt.c.status == "pending", rt.c.created_at <= now - timedelta(hours=hours),
               background_clause(rules), r.c.source_id.in_(source_ids),
               mock_clause(rt.c.is_mock, settings.mock_mode),
               ~starts_with_reason(rt.c.reasons, "held_"),
               ~starts_with_reason(rt.c.reasons, "flag_")))).scalars())
    if dry_run:
        return len(ids)
    note = BULK_NOTE.format(hours=hours)
    closed = 0
    for task_id in ids:
        event_id = (await conn.execute(update(rt).where(
            rt.c.id == task_id, rt.c.status == "pending").values(   # decided meanwhile: skip
            status="done", decision="acknowledge", decision_notes=note,
            decided_by=actor.id, decided_at=now).returning(rt.c.event_id))).scalar_one_or_none()
        if event_id is None:
            continue
        await conn.execute(update(e).where(e.c.id == event_id).values(
            review_decision="acknowledge", review_decided_by=actor.id, review_decided_at=now))
        await audit.record(conn, actor, "review.bulk_closed", "review_task", task_id,
                           older_than_hours=hours)
        closed += 1
    return closed


async def tidy_background(conn: Conn, settings: Settings, rules: AlertRules,
                          now: datetime) -> int:
    """Close news and satellite review items older than `background_close_after_hours` (Omar
    23 Nov 2026): decision "acknowledge" by the system, kept and reopenable."""
    rt, e = t.review_tasks, t.events
    hours = float(rules.review_queue["background_close_after_hours"])
    note = BACKGROUND_NOTE.format(hours=hours)
    ids = list((await conn.execute(
        select(rt.c.id).where(rt.c.status == "pending", rt.c.created_at <= now - timedelta(
            hours=hours), background_clause(rules)))).scalars())
    for task_id in ids:
        event_id = (await conn.execute(update(rt).where(
            rt.c.id == task_id, rt.c.status == "pending").values(   # decided meanwhile: skip
            status="done", decision="acknowledge", decision_notes=note,
            decided_by=SYSTEM_ACTOR.id, decided_at=now).returning(rt.c.event_id))
        ).scalar_one_or_none()
        if event_id is None:
            continue
        await conn.execute(update(e).where(e.c.id == event_id).values(
            review_decision="acknowledge", review_decided_by=SYSTEM_ACTOR.id,
            review_decided_at=now))
        await audit.record(conn, SYSTEM_ACTOR, "review.auto_closed", "review_task", task_id,
                           rule=note)
    return len(ids)


async def close_waiting(conn: Conn, settings: Settings, rules: AlertRules,
                        now: datetime) -> int:
    """Close ANY item still waiting longer than `close_waiting_after_hours` (Omar 15 Dec 2026):
    decision "acknowledge" by the system, audited, kept and reopenable; never a verification and
    never reward points (those come only from confirm and reject). Kept waiting: an item whose
    own end time is still ahead (closing would take a valid official warning off the map), held
    reports (a person always looks at them), reports of a pushed UNVERIFIED alert, an item a
    moderator reopened within the wait (review I1), and an item with a duplicate that is still
    inside the wait: the same UNVERIFIED alert, or a "possibly the same event" link either way.
    Duplicates therefore close together once the newest is old enough, so a public "N people
    reported" count never drops (Omar 15 Dec 2026)."""
    from cheqworld.fast_alerts.followup import on_event_closed

    rt, e, r, fe, fa = t.review_tasks, t.events, t.raw_items, t.fast_alert_events, t.fast_alerts
    al = t.audit_log
    hours = float(rules.review_queue["close_waiting_after_hours"])
    cutoff = now - timedelta(hours=hours)
    note = WAITING_NOTE.format(hours=hours)

    def recent(task):
        """SQL: this pending task is still inside the wait (new, or reopened within it)."""
        return and_(task.c.status == "pending", or_(
            task.c.created_at > cutoff,
            exists().where(al.c.target_id == task.c.id, al.c.action == "review.reopened",
                           al.c.at > cutoff)))

    def links(a, b):
        """SQL: event `a` lists event `b` as possibly the same event."""
        return a.c.extra["possible_same_events"].op("@>")(
            func.jsonb_build_array(func.jsonb_build_object("event_id", b.c.id)))

    rt2, e2 = rt.alias("twin_task"), e.alias("twin")
    fe1, fe2 = fe.alias("fe_self"), fe.alias("fe_twin")
    # correlate(e, e2): tie the inner check to THIS item and its twin (review C1 - without it
    # SQLAlchemy read `events` as a new table, so any grouped report counted as a twin).
    twin = or_(exists().where(fe1.c.event_id == e.c.id, fe2.c.event_id == e2.c.id,
                              fe1.c.fast_alert_id == fe2.c.fast_alert_id).correlate(e, e2),
               links(e, e2), links(e2, e))
    recent_twin = exists().where(rt2.c.event_id == e2.c.id, e2.c.id != e.c.id, twin,
                                 recent(rt2))
    ids = list((await conn.execute(
        select(rt.c.id).join(e, e.c.id == rt.c.event_id).join(r, r.c.id == e.c.raw_item_id)
        .where(rt.c.status == "pending", not_(recent(rt)), not_(recent_twin),
               or_(r.c.expires_at.is_(None), r.c.expires_at <= now),
               ~starts_with_reason(rt.c.reasons, "held_"),
               not_(exists().where(fe.c.event_id == e.c.id, fe.c.fast_alert_id == fa.c.id,
                                   fa.c.pushed.is_(True)))))).scalars())
    closed = 0
    for task_id in ids:
        event_id = (await conn.execute(update(rt).where(
            rt.c.id == task_id, rt.c.status == "pending").values(   # decided meanwhile: skip
            status="done", decision="acknowledge", decision_notes=note,
            decided_by=SYSTEM_ACTOR.id, decided_at=now).returning(rt.c.event_id))
        ).scalar_one_or_none()
        if event_id is None:
            continue
        await conn.execute(update(e).where(e.c.id == event_id).values(
            review_decision="acknowledge", review_decided_by=SYSTEM_ACTOR.id,
            review_decided_at=now))
        await audit.record(conn, SYSTEM_ACTOR, "review.auto_closed", "review_task", task_id,
                           rule=note)
        await on_event_closed(conn, rules, event_id, SYSTEM_ACTOR)  # group may end (no push)
        closed += 1
    return closed
