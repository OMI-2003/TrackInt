"""Resolve fast alerts after the moderator decides (approved by Omar 17 Nov 2026).

CONFIRMED: an incident holding one of the alert's reports is published (or a report is linked
to an incident that is already published). CANCELLED: after a reject / acknowledge, none of the
alert's reports is still waiting for review or part of an incident. Each resolution records a
follow-up message for the same area and an audit entry. Only people resolve alerts.
"""

from sqlalchemy import exists, select, update

from cheqworld.auth import Actor
from cheqworld.config_files import AlertRules
from cheqworld.core import audit
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.fast_alerts import messages
from cheqworld.fast_alerts.gate import record_message

OPEN_TASK = ("pending", "in_review", "needs_info")


async def on_incident_published(conn: Conn, rules: AlertRules, incident_id: str,
                                 actor: Actor) -> list[str]:
    fa, fe, ev = t.fast_alerts, t.fast_alert_events, t.incident_evidence
    ids = list((await conn.execute(
        select(fa.c.id).distinct().join(fe, fe.c.fast_alert_id == fa.c.id)
        .join(ev, ev.c.event_id == fe.c.event_id)
        .where(ev.c.incident_id == incident_id, fa.c.status == "active"))).scalars())
    for alert_id in ids:
        await _resolve(conn, rules, alert_id, "confirmed", actor, incident_id=incident_id)
    return ids


async def on_event_closed(conn: Conn, rules: AlertRules, event_id: str,
                          actor: Actor) -> list[str]:
    fa, fe, rt, e = t.fast_alerts, t.fast_alert_events, t.review_tasks, t.events
    alert_id = (await conn.execute(
        select(fa.c.id).join(fe, fe.c.fast_alert_id == fa.c.id)
        .where(fe.c.event_id == event_id, fa.c.status == "active"))).scalar_one_or_none()
    if alert_id is None:
        return []
    members = select(fe.c.event_id).where(fe.c.fast_alert_id == alert_id)
    still_open = (await conn.execute(select(
        exists().where(rt.c.event_id.in_(members), rt.c.status.in_(OPEN_TASK))
        | exists().where(e.c.id.in_(members), e.c.incident_id.isnot(None))))).scalar_one()
    if still_open:
        return []
    await _resolve(conn, rules, alert_id, "cancelled", actor)
    return [alert_id]


async def _resolve(conn: Conn, rules: AlertRules, alert_id: str, status: str, actor: Actor,
                   incident_id: str | None = None) -> None:
    fa = t.fast_alerts
    row = (await conn.execute(select(fa).where(fa.c.id == alert_id))).mappings().one()
    values = {"status": status, "resolved_at": utcnow(), "resolved_by": actor.id}
    if incident_id:
        values["incident_id"] = incident_id
    await conn.execute(update(fa).where(fa.c.id == alert_id).values(**values))
    kind = "confirmed" if status == "confirmed" else "cancelled"
    title, body = messages.push(rules, kind, hazard=row["hazard"], place=row["place_name"],
                                count=row["report_count"])
    await record_message(conn, alert_id, f"fast_alert_{kind}", title, body, row["is_mock"])
    await audit.record(conn, actor, f"fast_alert.{kind}", "fast_alert", alert_id,
                       incident_id=incident_id)
