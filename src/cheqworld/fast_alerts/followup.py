"""Resolve fast alerts after the moderator decides (approved by Omar 17 Nov 2026).

CONFIRMED: an incident holding one of the alert's reports is published (or a report is linked
to an incident that is already published). CANCELLED: after a reject / acknowledge, none of the
alert's reports is still waiting for review or part of an incident. Each resolution records a
follow-up message for the same area and an audit entry. Only people resolve alerts.
"""

from datetime import datetime, timedelta

from sqlalchemy import exists, select, update

from cheqworld.alerts.categories import warned_hazard
from cheqworld.auth import SYSTEM_ACTOR, Actor
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules
from cheqworld.core import audit
from cheqworld.core.enums import ACTIVE_STATES, EventTiming
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.fast_alerts import messages
from cheqworld.fast_alerts.gate import UNCONFIRMED, add_reason, people_count, record_message

OPEN_TASK = ("pending", "in_review", "needs_info")


async def on_incident_published(conn: Conn, rules: AlertRules, incident_id: str,
                                 actor: Actor) -> list[str]:
    i, fa, fe, ev = t.incidents, t.fast_alerts, t.fast_alert_events, t.incident_evidence
    timing = (await conn.execute(select(i.c.timing).where(i.c.id == incident_id))).scalar()
    if timing == EventTiming.POST:   # hard rule 2: a past event is never CONFIRMED in public
        return []
    # Also a CANCELLED alert whose report was later proven true: people heard "cancelled",
    # so they must now hear "confirmed".
    ids = list((await conn.execute(
        select(fa.c.id).distinct().join(fe, fe.c.fast_alert_id == fa.c.id)
        .join(ev, ev.c.event_id == fe.c.event_id)
        .where(ev.c.incident_id == incident_id,
               fa.c.status.in_(["active", "cancelled", "expired"])))).scalars())
    for alert_id in ids:
        await _resolve(conn, rules, alert_id, "confirmed", actor, incident_id=incident_id)
    return ids


async def on_event_closed(conn: Conn, rules: AlertRules, event_id: str,
                          actor: Actor) -> list[str]:
    fa, fe = t.fast_alerts, t.fast_alert_events
    alert_id = (await conn.execute(
        select(fa.c.id).join(fe, fe.c.fast_alert_id == fa.c.id)
        .where(fe.c.event_id == event_id, fa.c.status.in_(["active", "expired"]))
    )).scalar_one_or_none()
    if alert_id is None:
        return []
    return [alert_id] if await _cancel_if_finished(conn, rules, alert_id, actor) else []


async def on_incident_closed(conn: Conn, rules: AlertRules, incident_id: str,
                             actor: Actor) -> list[str]:
    """The incident ended without (still) being public: retracted, expired, or resolved while
    unpublished. Alerts whose reports have nothing else open are cancelled."""
    fa, fe, ev = t.fast_alerts, t.fast_alert_events, t.incident_evidence
    ids = list((await conn.execute(
        select(fa.c.id).distinct().join(fe, fe.c.fast_alert_id == fa.c.id)
        .join(ev, ev.c.event_id == fe.c.event_id)
        .where(ev.c.incident_id == incident_id, fa.c.status == "active"))).scalars())
    return [i for i in ids if await _cancel_if_finished(conn, rules, i, actor)]


async def _cancel_if_finished(conn: Conn, rules: AlertRules, alert_id: str,
                              actor: Actor) -> bool:
    """Cancel when no report of the alert waits for review and none belongs to an incident
    that can still be published -> CONFIRMED (active, and not a past event)."""
    fe, rt, ev, i = t.fast_alert_events, t.review_tasks, t.incident_evidence, t.incidents
    members = select(fe.c.event_id).where(fe.c.fast_alert_id == alert_id)
    still_open = (await conn.execute(select(
        exists().where(rt.c.event_id.in_(members), rt.c.status.in_(OPEN_TASK))
        | exists().where(ev.c.event_id.in_(members), ev.c.incident_id == i.c.id,
                         i.c.state.in_([s.value for s in ACTIVE_STATES]),
                         i.c.timing != EventTiming.POST.value)))).scalar_one()
    if still_open:
        return False
    await _resolve(conn, rules, alert_id, "cancelled", actor)
    return True


async def _resolve(conn: Conn, rules: AlertRules, alert_id: str, status: str, actor: Actor,
                   incident_id: str | None = None) -> None:
    fa = t.fast_alerts
    row = (await conn.execute(select(fa).where(fa.c.id == alert_id))).mappings().one()
    values = {"status": status, "resolved_at": utcnow(), "resolved_by": actor.id}
    if incident_id:
        values["incident_id"] = incident_id
    await conn.execute(update(fa).where(fa.c.id == alert_id).values(**values))
    kind = "confirmed" if status == "confirmed" else "cancelled"
    if not row["pushed"]:
        # Display-only group (Part A): nobody got a push, so no follow-up push either.
        await audit.record(conn, actor, f"unverified.{kind}", "fast_alert", alert_id,
                           incident_id=incident_id)
        return
    # The hazard people were warned about, even if the categories changed since (1 Dec 2026).
    title, body = messages.push(rules, kind, hazard=warned_hazard(row), place=row["place_name"],
                                count=await people_count(conn, alert_id))
    await record_message(conn, alert_id, f"fast_alert_{kind}", title, body, row["is_mock"])
    await audit.record(conn, actor, f"fast_alert.{kind}", "fast_alert", alert_id,
                       incident_id=incident_id)


async def escalate_unconfirmed(conn: Conn, settings: Settings, rules: AlertRules,
                               now: datetime) -> int:
    """Design: no decision within unconfirmed_after_hours -> the moderator card is escalated
    (reason fast_alert_unconfirmed_3h on its open tasks, once). Run hourly by the worker."""
    fa, fe, rt = t.fast_alerts, t.fast_alert_events, t.review_tasks
    hours = float(rules.fast_alerts["unconfirmed_after_hours"])
    rows = (await conn.execute(
        select(fe.c.event_id).join(fa, fa.c.id == fe.c.fast_alert_id)
        .join(rt, rt.c.event_id == fe.c.event_id)
        .where(fa.c.status == "active", fa.c.pushed.is_(True),
               fa.c.created_at <= now - timedelta(hours=hours),
               rt.c.status.in_(OPEN_TASK), ~rt.c.reasons.contains([UNCONFIRMED])))).scalars()
    event_ids = list(rows)
    if event_ids:
        await add_reason(conn, event_ids, UNCONFIRMED)
        await audit.record(conn, SYSTEM_ACTOR, "fast_alert.escalated", "event",
                           ",".join(event_ids), after_hours=hours)
    return len(event_ids)
