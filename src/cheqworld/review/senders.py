"""Sender history for the moderator detail screen (Part E, Omar 20 Nov 2026): what the same
anonymous sender (hashed address, kept 30 days) sent recently and how it was decided. The answer
never contains the address or the hash."""

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select

from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.fast_alerts.queue_tools import starts_with_reason

REJECT_REASONS = ("fake", "abusive", "not_true", "outside_area", "old", "duplicate",
                  "other")


async def sender_summary(conn: Conn, event_id: str, days: int = 30) -> dict[str, Any] | None:
    """None when the event is unknown or has no sender (not a community report)."""
    e, r, rs, rt, b = t.events, t.raw_items, t.report_senders, t.review_tasks, t.blocked_senders
    me = (await conn.execute(
        select(rs.c.sender_hash).select_from(e.join(r, r.c.id == e.c.raw_item_id)
                                             .join(rs, rs.c.raw_item_id == r.c.id))
        .where(e.c.id == event_id))).scalar_one_or_none()
    if me is None:
        return None
    mine = (rs.join(r, r.c.id == rs.c.raw_item_id).join(e, e.c.raw_item_id == r.c.id)
            .outerjoin(rt, rt.c.event_id == e.c.id))
    rows = (await conn.execute(
        select(e.c.review_decision, e.c.reject_reason, rt.c.status,
               starts_with_reason(rt.c.reasons, "held_").label("held"))
        .select_from(mine)
        .where(rs.c.sender_hash == me, rs.c.received_at >= utcnow() - timedelta(days=days))
    )).all()
    rejected = dict.fromkeys(REJECT_REASONS, 0) | {"no_reason": 0}
    for row in rows:
        if row.review_decision == "reject":
            rejected[row.reject_reason or "no_reason"] += 1
    blocked_until = (await conn.execute(
        select(b.c.blocked_until).where(b.c.sender_hash == me,
                                        b.c.blocked_until > func.now()))).scalar_one_or_none()
    return {
        "days": days,
        "reports": len(rows),
        "rejected": rejected,
        "confirmed": sum(r.review_decision in ("create_incident", "link_to_incident")
                         for r in rows),
        "held_now": sum(bool(r.held) and r.status != "done" for r in rows),
        "blocked_until": blocked_until,
    }
