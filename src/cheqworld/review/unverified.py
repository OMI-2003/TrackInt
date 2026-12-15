"""Moderator actions on unverified groups (Part A, approved by Omar 19 Nov 2026).

Confirm = ONE transaction: the group's reports become one incident (or join the incident one of
them is already linked to), severity/summary set, Verified with the quick reason chip as the
written basis (spec rule kept), published, CONFIRMED push only if the group was pushed.
Reject = every open report of the group rejected; the group ends cancelled (CANCELLED push only
if it was pushed). All actions audited.
"""

from typing import Any

from sqlalchemy import select, update

from cheqworld.alerts.categories import group_categories
from cheqworld.alerts.i18n import pick
from cheqworld.alerts.severity import suggest_for_report
from cheqworld.auth import Actor
from cheqworld.config_files import AlertRules, Taxonomy
from cheqworld.core import audit
from cheqworld.core.enums import ACTIVE_STATES, EventTiming, LifecycleState, ReviewDecision
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, repo
from cheqworld.db import tables as t
from cheqworld.fast_alerts.followup import on_incident_published
from cheqworld.fast_alerts.groups import public_counts
from cheqworld.review import service
from cheqworld.review.service import Conflict, NotFound
from cheqworld.screening.rules import held_reasons

OPEN = ("pending", "in_review", "needs_info")
BASIS = ("saw_myself", "called_officials", "official_warning", "several_reports")


async def _lock_group(conn: Conn, group_id: str) -> dict:
    fa = t.fast_alerts
    row = (await conn.execute(select(fa).where(fa.c.id == group_id).with_for_update())
           ).mappings().first()
    if row is None:
        raise NotFound("Unverified group not found.")
    return dict(row)


async def _members(conn: Conn, group_id: str) -> list[dict]:
    fe, e, rt, r = t.fast_alert_events, t.events, t.review_tasks, t.raw_items
    return [dict(x) for x in (await conn.execute(
        select(fe.c.event_id, fe.c.added_at, e.c.incident_id, e.c.review_decision,
               e.c.text_cleaned, e.c.review_reasons.label("reasons"), r.c.original_text,
               rt.c.id.label("task_id"),
               rt.c.status.label("task_status"))
        .join(e, e.c.id == fe.c.event_id).join(r, r.c.id == e.c.raw_item_id)
        .outerjoin(rt, rt.c.event_id == fe.c.event_id)
        .where(fe.c.fast_alert_id == group_id).order_by(fe.c.added_at))).mappings()]


async def list_groups(conn: Conn, status: str = "active",
                      threshold: float = 0.9) -> list[dict[str, Any]]:
    fa = t.fast_alerts
    q = select(fa).order_by(fa.c.last_report_at.desc().nulls_last())
    if status != "all":
        q = q.where(fa.c.status == status)
    out = []
    for g in (await conn.execute(q)).mappings():
        reports, people = await public_counts(conn, g["id"])
        out.append({
            "id": g["id"], "status": g["status"], "severity": g["severity"],
            "topic": g["topic"], "hazard": g["hazard"], "public_text": g["public_text"],
            "categories": group_categories(g),
            "categories_by_moderator": g["categories_by_moderator"],
            "text_hidden": g["text_hidden"], "pushed": g["pushed"], "report_count": reports,
            "people_count": people, "place_name": g["place_name"], "district": g["district"],
            "incident_id": g["incident_id"], "created_at": g["created_at"],
            "last_report_at": g["last_report_at"], "is_mock": g["is_mock"],
            "reports": [{"event_id": m["event_id"], "task_id": m["task_id"],
                         "original_text": m["original_text"], "decision": m["review_decision"]}
                        for m in await _members(conn, g["id"])],
        })
    # The AI model's own pick per report, before the moderator decides (1 Dec 2026).
    from cheqworld.review.categories import model_picks, picture_picks

    picks = await model_picks(
        conn, [r["event_id"] for g in out for r in g["reports"]],
        {r["event_id"]: g["categories"] for g in out for r in g["reports"]}, threshold)
    # What the picture model saw (15 Dec 2026): per report, and the group's first one.
    pictures = await picture_picks(conn, [r["event_id"] for g in out for r in g["reports"]])
    for g in out:
        for r in g["reports"]:
            r["model_pick"] = picks.get(r["event_id"])
            r["picture_pick"] = pictures.get(r["event_id"])
        g["model_pick"] = g["reports"][0]["model_pick"] if g["reports"] else None
        g["picture_pick"] = next((r["picture_pick"] for r in g["reports"] if r["picture_pick"]),
                                 None)
    return out


async def _active_incident(conn: Conn, members: list[dict]) -> str | None:
    ids = [m["incident_id"] for m in members if m["incident_id"]]
    if not ids:
        return None
    i = t.incidents
    return (await conn.execute(select(i.c.id).where(
        i.c.id.in_(ids), i.c.state.in_([s.value for s in ACTIVE_STATES]),
        i.c.timing != EventTiming.POST.value).limit(1))   # a past one is never published
    ).scalar_one_or_none()


async def confirm_group(conn: Conn, rules: AlertRules, group_id: str, actor: Actor, *,
                        basis: str, note: str | None, severity: str | None,
                        title: str | None, summary: str | None, categories: list[str] | None,
                        timing: EventTiming | None,
                        taxonomy: Taxonomy | None = None) -> dict[str, Any]:
    if basis not in BASIS:
        raise Conflict(f"Unknown basis '{basis}'.")
    if timing == EventTiming.POST:      # hard rule 2: checked before anything is written
        raise Conflict(service.PAST_EVENT_CHOOSE)
    group = await _lock_group(conn, group_id)
    if group["status"] in ("confirmed", "cancelled"):
        raise Conflict(f"This group is already {group['status']}.")
    members = await _members(conn, group_id)
    open_members = [m for m in members if m["task_id"] and m["task_status"] in OPEN]
    incident_id = await _active_incident(conn, members)
    reused = incident_id is not None
    # What the moderator ticked (checked and ordered by the route), else what the card showed;
    # stored for the incident and for EVERY report's evaluation example (1 Dec 2026).
    cats = categories or group_categories(group)
    if incident_id is None:
        if not open_members:
            raise Conflict("No open report left to confirm in this group.")
        # Never start the incident from a held report (its words were stopped by the filter).
        open_members.sort(key=lambda m: bool(held_reasons(m.get("reasons") or [])))
        first = open_members.pop(0)
        result = await service.decide(
            conn, rules, first["task_id"], actor, decision=ReviewDecision.CREATE_INCIDENT,
            notes=note, incident_id=None, stance="supports",
            title=title or service.default_title(rules, cats,
                                                 group["place_name"] or group["district"]),
            timing_override=timing, confirmed_categories=cats, location_override=None)
        incident_id = result["incident_id"]
    for m in open_members:
        await service.decide(conn, rules, m["task_id"], actor,
                             decision=ReviewDecision.LINK_TO_INCIDENT, notes=note,
                             incident_id=incident_id, stance="supports", title=None,
                             timing_override=None, confirmed_categories=cats,
                             location_override=None)
    if categories:
        if reused:   # the incident made earlier takes the moderator's categories too
            old = await service.get_incident(conn, incident_id)
            await repo.update_incident(
                conn, incident_id, categories=cats,
                title=title or service.retitled(rules, old.title, old.categories, cats))
        await _set_group_categories(conn, group_id, cats, by_moderator=True,
                                    taxonomy=taxonomy)

    incident = await service.get_incident(conn, incident_id, lock=True)
    # Moderator's summary first; the group's cleaned words only when not hidden; otherwise
    # nothing (never a hidden, held or uncleaned text).
    words = summary or (None if group["text_hidden"] else group["public_text"])
    await repo.update_incident(
        conn, incident_id, severity=severity or group["severity"] or incident.severity,
        severity_source="confirmed", summary=incident.summary or words,
        verification_basis_code=basis, updated_at=utcnow())
    await _verify_and_publish(conn, rules, incident_id, actor, basis=basis, note=note)
    await audit.record(conn, actor, "unverified.confirmed", "fast_alert", group_id,
                       incident_id=incident_id, basis=basis)
    return {"group_id": group_id, "incident_id": incident_id}


async def _set_group_categories(conn: Conn, group_id: str, cats: list[str], *,
                                by_moderator: bool, taxonomy: Taxonomy | None = None,
                                **extra: Any) -> None:
    values: dict[str, Any] = {"categories": cats, "hazard": cats[0],
                              "categories_by_moderator": by_moderator, **extra}
    if taxonomy is not None and cats != [taxonomy.fallback]:
        values["topic"] = taxonomy.topic_of(cats[0])   # a vague group keeps its own topic
    await conn.execute(update(t.fast_alerts).where(t.fast_alerts.c.id == group_id)
                       .values(**values))


async def set_group_categories(conn: Conn, rules: AlertRules, taxonomy: Taxonomy,
                               group_id: str, actor: Actor, categories: list[str]
                               ) -> dict[str, Any]:
    """The moderator corrects an UNVERIFIED alert's categories before confirming (1 Dec 2026):
    the public item changes at once (title, topic, suggested severity); nothing automatic
    changes them again. No push. `categories` must already be checked and ordered."""
    group = await _lock_group(conn, group_id)
    if group["status"] in ("confirmed", "cancelled"):
        raise Conflict(f"This alert is already {group['status']}: change the live alert "
                       "instead.")
    before = group_categories(group)
    severity = suggest_for_report(rules, categories, group["public_text"] or "")
    await _set_group_categories(conn, group_id, categories, by_moderator=True,
                                taxonomy=taxonomy, severity=severity)
    await audit.record(conn, actor, "unverified.categories_changed", "fast_alert", group_id,
                       before=before, after=categories)
    return {"group_id": group_id, "categories": categories, "hazard": categories[0],
            "topic": taxonomy.topic_of(categories[0]) if categories != [taxonomy.fallback]
            else group["topic"], "severity": severity}


async def _verify_and_publish(conn: Conn, rules: AlertRules, incident_id: str, actor: Actor, *,
                              basis: str, note: str | None) -> None:
    """Verified with the reason chip as the written basis (spec rule kept), then published."""
    incident = await service.get_incident(conn, incident_id)
    if incident.timing == EventTiming.POST:   # e.g. one published before 30 Nov (rule 2)
        raise Conflict(service.PAST_EVENT)
    chip = pick(rules.basis_chips[basis], "en")
    if incident.state != LifecycleState.VERIFIED:
        await service.transition(
            conn, rules, incident_id, actor, to_state=LifecycleState.VERIFIED,
            reason="confirmed by a moderator (quick confirm)",
            verification_basis=f"{chip}: {note}" if note else chip)
    incident = await service.get_incident(conn, incident_id)
    if not incident.published:
        await service.publish(conn, rules, incident_id, actor)   # -> CONFIRMED if pushed
    else:
        await on_incident_published(conn, rules, incident_id, actor)


async def confirm_task(conn: Conn, rules: AlertRules, task_id: str, actor: Actor, *,
                       basis: str, note: str | None, severity: str | None, title: str | None,
                       summary: str | None, categories: list[str] | None,
                       timing: EventTiming | None) -> dict[str, Any]:
    """Confirm and publish ONE review task (Omar 26 Nov 2026): a fire, quake, news item or report
    becomes a Verified, published incident in one transaction. Only the moderator's own summary
    is public (never the item's words). Held reports must be released first."""
    if basis not in BASIS:
        raise Conflict(f"Unknown basis '{basis}'.")
    task = await service.get_task(conn, task_id, lock=True)
    if held_reasons(task.reasons or []):
        raise Conflict("This report is held by the filter. Release it first, then confirm.")
    event = await service.get_event(conn, task.event_id)
    if event.location.quality == "outside_coverage":
        raise Conflict("This item is outside Uttarakhand; it is not published.")
    if (timing or event.timing.classification) == EventTiming.POST:
        raise Conflict(service.PAST_EVENT_CHOOSE)
    fa, fe = t.fast_alerts, t.fast_alert_events
    in_group = (await conn.execute(select(fa.c.id).join(fe, fe.c.fast_alert_id == fa.c.id).where(
        fe.c.event_id == event.id, fa.c.status.not_in(("confirmed", "cancelled"))).limit(1))
    ).first()
    if in_group is not None:
        raise Conflict("This report is part of an UNVERIFIED alert: confirm the alert (On "
                       "the map tab), so all its reports are confirmed together.")
    result = await service.decide(
        conn, rules, task_id, actor, decision=ReviewDecision.CREATE_INCIDENT, notes=note,
        incident_id=None, stance="supports", title=title, timing_override=timing,
        confirmed_categories=categories, location_override=None, severity=severity,
        summary=summary)
    incident_id = result["incident_id"]
    await repo.update_incident(conn, incident_id, verification_basis_code=basis,
                               severity_source="confirmed", updated_at=utcnow())
    await _verify_and_publish(conn, rules, incident_id, actor, basis=basis, note=note)
    await audit.record(conn, actor, "review.task_confirmed", "review_task", task_id,
                       incident_id=incident_id, basis=basis)
    return {"task_id": task_id, "incident_id": incident_id}


async def reject_group(conn: Conn, rules: AlertRules, group_id: str, actor: Actor, *,
                       reason: str, reject_reason: str | None = None) -> dict[str, Any]:
    group = await _lock_group(conn, group_id)
    if group["status"] in ("confirmed", "cancelled"):
        raise Conflict(f"This group is already {group['status']}.")
    rejected = []
    for m in await _members(conn, group_id):
        if m["task_id"] and m["task_status"] in OPEN:
            await service.decide(conn, rules, m["task_id"], actor,
                                 decision=ReviewDecision.REJECT, notes=reason, incident_id=None,
                                 stance="supports", title=None, timing_override=None,
                                 confirmed_categories=None, location_override=None,
                                 reject_reason=reject_reason)
            rejected.append(m["task_id"])
    await audit.record(conn, actor, "unverified.rejected", "fast_alert", group_id,
                       reason=reason, tasks=",".join(rejected))
    return {"group_id": group_id, "rejected_tasks": rejected}


async def set_text_hidden(conn: Conn, group_id: str, actor: Actor, hidden: bool) -> dict:
    await _lock_group(conn, group_id)
    fa = t.fast_alerts
    await conn.execute(update(fa).where(fa.c.id == group_id).values(text_hidden=hidden))
    await audit.record(conn, actor, "unverified.text_hidden" if hidden else
                       "unverified.text_shown", "fast_alert", group_id)
    return {"group_id": group_id, "text_hidden": hidden}
