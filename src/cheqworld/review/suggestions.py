"""The moderator's control over API suggestions (Omar 2 Dec 2026).

An API item inside Uttarakhand is on the public map at once as an "API suggestion"
(alerts/service.displayable_feed_filter). Here the moderator sees them (also why one is not
on the map) and acts: Confirm (a Verified, published incident replaces the pin), Take down
(its review task rejected with the reason: off the map at once) or Update (title, description,
severity, categories kept in events.extra.suggestion; it stays a suggestion). Items without a
review task get one first, so every action is a normal, audited moderator decision.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update

from cheqworld.alerts.items import suggestion_item
from cheqworld.alerts.service import (
    displayable_feed_filter,
    feed_display_reason,
    one_pin_per_event,
    suggestion_kind,
    suggestion_sources,
)
from cheqworld.alerts.verification import corroborating_sources
from cheqworld.auth import Actor
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, Taxonomy
from cheqworld.core import audit
from cheqworld.core.enums import ReviewDecision
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, mock_clause, repo
from cheqworld.db import tables as t
from cheqworld.review import unverified
from cheqworld.review.categories import category_facts
from cheqworld.review.service import Conflict, NotFound, decide
from cheqworld.schemas.records import ReviewTask

OPEN = ("pending", "in_review", "needs_info")
REASON = "api_suggestion"


async def list_suggestions(conn: Conn, settings: Settings, rules: AlertRules,
                           taxonomy: Taxonomy) -> list[dict[str, Any]]:
    """API items of the last hide_after_hours (official warnings while in force) inside
    Uttarakhand that no moderator decided yet: the ones on the map first, then the others
    with why they are not shown. Newest first."""
    e, r = t.events, t.raw_items
    now = utcnow()
    hours = float(rules.api_suggestions["hide_after_hours"])
    official_in_force = and_(r.c.source_type == "official_agency",
                             or_(r.c.expires_at > now,
                                 and_(r.c.expires_at.is_(None),
                                      r.c.retrieved_at >= now - timedelta(
                                          hours=settings.live_window_hours))))
    events = await repo.load_events(conn, repo.events_select().where(
        suggestion_sources(rules),
        e.c.location_quality != "outside_coverage", one_pin_per_event(),
        e.c.review_decision.is_(None), mock_clause(e.c.is_mock, settings.mock_mode),
        or_(r.c.received_at >= now - timedelta(hours=hours), official_in_force))
        .order_by(r.c.received_at.desc()).limit(300))
    ids = [ev.id for ev in events]
    if not ids:
        return []
    shown = set((await conn.execute(select(e.c.id).select_from(
        e.join(r, r.c.id == e.c.raw_item_id)).where(
        e.c.id.in_(ids), displayable_feed_filter(settings, rules)))).scalars())
    rt = t.review_tasks
    tasks = {row.event_id: row.id for row in await conn.execute(
        select(rt.c.event_id, rt.c.id).where(rt.c.event_id.in_(ids), rt.c.status.in_(OPEN)))}
    facts = await category_facts(conn, rules, taxonomy, ids, settings.category_model_threshold)
    backed = await corroborating_sources(conn, settings, rules, events)
    out = []
    for ev in events:
        pin = suggestion_item(ev, rules, taxonomy, "en", backed.get(ev.id))
        on_map = ev.id in shown
        out.append({
            "event_id": ev.id, "task_id": tasks.get(ev.id), "source_kind": pin["source_kind"],
            "source": pin["source"], "title": pin["title"], "summary": pin["summary"],
            "label": pin["label"], "place_name": pin["place_name"],
            "district": ev.location.district, "categories": pin["categories"],
            "model_pick": facts.get(ev.id, {}).get("model_pick"),
            "severity": pin["severity"]["level"], "timing": pin["timing"],
            "received_at": ev.timestamps.received_at, "ends_at": pin["ends_at"],
            "updated_by_moderator": pin["updated_by_moderator"], "shown": on_map,
            # Verified / Non-verified alerts (16 Dec 2026)
            "verified": pin["verification"] == "verified", "verified_by": pin["verified_by"],
            "corroborated_by": pin["corroborated_by"],
            "why_not": None if on_map else await feed_display_reason(conn, settings, rules,
                                                                       ev.id),
            "is_mock": ev.is_mock})
    out.sort(key=lambda x: (not x["shown"], -x["received_at"].timestamp()))
    return out


async def _suggestion(conn: Conn, rules: AlertRules, event_id: str):
    """The event, if it is an API item a moderator may still act on."""
    [ev] = await repo.load_events(conn, repo.events_select().where(
        t.events.c.id == event_id)) or [None]
    if ev is None:
        raise NotFound("No such item.")
    if str(ev.source.type) == "user_report" or not suggestion_kind(rules, ev.source.id,
                                                                    ev.source.type):
        raise Conflict("This is not an API item.")
    if ev.location.quality == "outside_coverage":
        raise Conflict("This item is outside Uttarakhand; it is never shown.")
    if ev.review.decision is not None:
        raise Conflict("A moderator already decided about this item.")
    return ev


async def _open_task(conn: Conn, event_id: str, is_mock: bool) -> str:
    """The item's open review task; one is made first when it has none (e.g. a warning or a
    quake that needed no review), so every action is a normal moderator decision."""
    rt = t.review_tasks
    row = (await conn.execute(select(rt.c.id).where(rt.c.event_id == event_id,
                                                    rt.c.status.in_(OPEN)).limit(1))).first()
    if row is not None:
        return row.id
    task = ReviewTask(event_id=event_id, reasons=[REASON], priority="normal", is_mock=is_mock)
    await repo.insert_review_task(conn, task)
    return task.id


async def confirm(conn: Conn, rules: AlertRules, event_id: str, actor: Actor,
                  **body: Any) -> dict[str, Any]:
    ev = await _suggestion(conn, rules, event_id)
    task_id = await _open_task(conn, ev.id, ev.is_mock)
    result = await unverified.confirm_task(conn, rules, task_id, actor, **body)
    await audit.record(conn, actor, "suggestion.confirmed", "event", ev.id,
                       incident_id=result["incident_id"])
    return {"event_id": ev.id, "incident_id": result["incident_id"]}


async def take_down(conn: Conn, rules: AlertRules, event_id: str, actor: Actor,
                    reason: str) -> dict[str, Any]:
    ev = await _suggestion(conn, rules, event_id)
    task_id = await _open_task(conn, ev.id, ev.is_mock)
    await decide(conn, rules, task_id, actor, decision=ReviewDecision.REJECT, notes=reason,
                 incident_id=None, stance="supports", title=None, timing_override=None,
                 confirmed_categories=None, location_override=None)
    await audit.record(conn, actor, "suggestion.taken_down", "event", ev.id, reason=reason)
    return {"event_id": ev.id, "taken_down": True}


async def update_suggestion(conn: Conn, rules: AlertRules, event_id: str, actor: Actor, *,
                            title: str | None,
                            summary: str | None, severity: str | None,
                            categories: list[str] | None) -> dict[str, Any]:
    """`categories` must already be checked and ordered. The moderator's own words only."""
    ev = await _suggestion(conn, rules, event_id)
    changes = {k: v for k, v in (("title", (title or "").strip() or None),
                                 ("summary", (summary or "").strip() or None),
                                 ("severity", severity), ("categories", categories)) if v}
    if not changes:
        raise Conflict("Nothing to change.")
    extra = dict(ev.extra or {})
    suggestion = {**(extra.get("suggestion") or {}), **changes, "by": actor.id,
                  "at": utcnow().isoformat()}
    extra["suggestion"] = suggestion
    await conn.execute(update(t.events).where(t.events.c.id == ev.id).values(extra=extra))
    await audit.record(conn, actor, "suggestion.updated", "event", ev.id,
                       fields=sorted(changes))
    return {"event_id": ev.id, "suggestion": suggestion}
