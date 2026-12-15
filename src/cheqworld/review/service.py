"""Moderator review queue and incident management.

Every function takes an open connection; the API layer wraps each call in one transaction, so
a decision, its incident/evidence rows, its audit entries and notifications commit together.

Concurrency: each action first locks the row it checks (SELECT ... FOR UPDATE) - the review task
in `decide`, the incident in `add_evidence` / `transition` / `publish` / `unpublish`. A second
moderator acting on the same row waits, then re-checks against the committed result instead of
a stale read. Locks are always taken task -> incident, never the reverse, so they cannot deadlock.
"""

from typing import Any

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from cheqworld.alerts.severity import suggest_for_report
from cheqworld.auth import Actor
from cheqworld.config_files import AlertRules
from cheqworld.core import audit
from cheqworld.core.enums import (
    ACTIVE_STATES,
    EventTiming,
    LifecycleState,
    ReviewDecision,
    ReviewStatus,
)
from cheqworld.core.geo import haversine_m
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, repo
from cheqworld.db import tables as t
from cheqworld.fast_alerts.followup import (
    on_event_closed,
    on_incident_closed,
    on_incident_published,
)
from cheqworld.fast_alerts.places import nearest_place
from cheqworld.fast_alerts.queue_tools import related_task_ids
from cheqworld.notifications.service import notify_incident
from cheqworld.review.lifecycle import TransitionError, check_transition
from cheqworld.schemas.common import GeoPoint, new_id
from cheqworld.schemas.records import (
    EvaluationExample,
    Event,
    EvidenceLink,
    Incident,
    ReviewTask,
    StateChange,
)


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    pass


EVIDENCE_UNIQUE = "uq_incident_evidence_incident_id_event_id"
# CLAUDE.md hard rule 2: a past event (timing POST) is never published.
PAST_EVENT = "This event is over: only current or expected events are published."
PAST_EVENT_CHOOSE = PAST_EVENT + " Choose 'Happening now' or 'Expected' if it is not over."


def is_unique_violation(exc: IntegrityError, constraint: str) -> bool:
    """True if the database rejected a row because of the named unique constraint."""
    return constraint in str(exc.orig)


async def get_event(conn: Conn, event_id: str) -> Event:
    ev = await repo.get_event(conn, event_id)
    if ev is None:
        raise NotFound(f"Event {event_id} not found")
    return ev


async def get_incident(conn: Conn, incident_id: str, *, lock: bool = False) -> Incident:
    inc = await repo.get_incident(conn, incident_id, lock=lock)
    if inc is None:
        raise NotFound(f"Incident {incident_id} not found")
    return inc


async def get_task(conn: Conn, task_id: str, *, lock: bool = False) -> ReviewTask:
    task = await repo.get_review_task(conn, task_id, lock=lock)
    if task is None:
        raise NotFound(f"Review task {task_id} not found")
    return task


async def claim_task(conn: Conn, task_id: str, actor: Actor) -> ReviewTask:
    # Single conditional UPDATE: two moderators cannot claim the same task.
    row = (await conn.execute(
        update(t.review_tasks)
        .where(t.review_tasks.c.id == task_id,
               t.review_tasks.c.status.in_([ReviewStatus.PENDING.value,
                                            ReviewStatus.NEEDS_INFO.value]))
        .values(status=ReviewStatus.IN_REVIEW.value, assigned_to=actor.id)
        .returning(*t.review_tasks.c)
    )).mappings().first()
    if row is None:
        await get_task(conn, task_id)  # raises NotFound if it does not exist
        raise Conflict("Task not claimable (already in review or done).")
    await audit.record(conn, actor, "review.claimed", "review_task", task_id)
    return repo.task_from(row)


def default_title(rules: AlertRules, categories: list[str], place: str | None,
                  lang: str = "en") -> str:
    """System title when the moderator typed none (20 Nov 2026): hazard + place, never the
    reporter's own words."""
    from cheqworld.alerts.severity import main_category
    from cheqworld.fast_alerts import messages

    # The leading (most serious) category names the incident, like its public topic
    # (Omar 1 Dec 2026: several categories, the most serious leads).
    hazard = main_category(rules, [c for c in categories if c != "other"]) or (
        categories[0] if categories else "other")
    return messages.text(rules, "incident_title", lang, place=place or "Uttarakhand",
                         **messages.hazard_names(rules, hazard))


def localized_title(rules: AlertRules, title: str, categories: list[str],
                    lang: str | None) -> str:
    """A title the SYSTEM made (hazard + place) in the page language; a title the moderator
    typed stays as it is (browser check 14 Dec 2026: Hindi pages showed English titles)."""
    if lang != "hi":
        return title
    mark = "\x00"
    prefix, _, suffix = default_title(rules, categories, mark).partition(mark)
    if not (title.startswith(prefix) and title.endswith(suffix)
            and len(title) > len(prefix) + len(suffix)):
        return title
    place = title[len(prefix):len(title) - len(suffix)] if suffix else title[len(prefix):]
    return default_title(rules, categories, place, "hi")


def retitled(rules: AlertRules, title: str, old: list[str], new: list[str]) -> str:
    """After a category change the SYSTEM title ("<Hazard> near <place>") follows the new
    leading category; a title the moderator typed stays as it is (Omar 1 Dec 2026)."""

    mark = "\x00"
    prefix, _, suffix = default_title(rules, old, mark).partition(mark)
    if not (title.startswith(prefix) and title.endswith(suffix)
            and len(title) > len(prefix) + len(suffix)):
        return title
    place = title[len(prefix):len(title) - len(suffix)] if suffix else title[len(prefix):]
    return default_title(rules, new, place)


async def decide(
    conn: Conn,
    rules: AlertRules,
    task_id: str,
    actor: Actor,
    *,
    decision: ReviewDecision,
    notes: str | None,
    incident_id: str | None,
    stance: str,
    title: str | None,
    timing_override: EventTiming | None,
    confirmed_categories: list[str] | None,
    location_override: GeoPoint | None,
    apply_to_related: bool = False,
    severity: str | None = None,
    summary: str | None = None,
    reject_reason: str | None = None,
) -> dict[str, Any]:
    related = await related_task_ids(conn, task_id) if apply_to_related else []
    task = await get_task(conn, task_id, lock=True)
    if task.status == ReviewStatus.DONE:
        raise Conflict("Task already decided.")
    event = await get_event(conn, task.event_id)
    now = utcnow()
    result: dict[str, Any] = {"task_id": task_id, "decision": decision}

    final_timing = timing_override or event.timing.classification
    final_categories = confirmed_categories or [c.label for c in event.categories]

    if decision == ReviewDecision.CREATE_INCIDENT:
        if final_timing == EventTiming.UNCLEAR:
            raise Conflict("Set timing_override (PRE/LIVE/POST) before creating an incident.")
        location = location_override or event.location.point
        place_name = event.location.candidates[0].name if event.location.candidates else None
        if location_override is not None:
            # The moderator chose the spot: name the matched place nearest to it (within
            # 10 km), otherwise the nearest settlement - never an arbitrary matched name.
            near = sorted(
                (haversine_m(location.lat, location.lon, c.point.lat, c.point.lon), c.name)
                for c in event.location.candidates)
            place_name = near[0][1] if near and near[0][0] <= 10_000 else None
        if place_name is None and location is not None:
            # Phone-GPS reports name no place: use the nearest settlement (within 10 km).
            place_name = await nearest_place(conn, location, include_mock=event.is_mock)
        incident = Incident(
            title=title or default_title(rules, final_categories,
                                         place_name or event.location.district),
            summary=summary,
            # Part A: severity suggested by the rules unless the moderator chose one.
            severity=severity or suggest_for_report(rules, final_categories,
                                                    event.text.analysis_text),
            severity_source="confirmed" if severity else "suggested",
            categories=final_categories,
            timing=final_timing,
            location=location,
            place_name=place_name,
            state=LifecycleState.PRELIMINARY,
            evidence=[EvidenceLink(event_id=event.id, stance="supports",
                                   independent=event.duplicate.independent,
                                   added_by=actor.id, added_at=now, note=notes)],
            history=[
                StateChange(from_state=None, to_state=LifecycleState.CANDIDATE, actor_id="system",
                            actor_role="system", reason="created from reviewed event", at=now),
                StateChange(from_state=LifecycleState.CANDIDATE,
                            to_state=LifecycleState.PRELIMINARY, actor_id=actor.id,
                            actor_role=str(actor.role), reason=notes or "moderator review",
                            at=now),
            ],
            created_by=actor.id,
            created_at=now,
            updated_at=now,
            is_mock=event.is_mock,
        )
        await repo.insert_incident(conn, incident)
        await conn.execute(update(t.events).where(t.events.c.id == event.id)
                           .values(incident_id=incident.id))
        await audit.record(conn, actor, "incident.created", "incident", incident.id,
                           from_event=event.id)
        result["incident_id"] = incident.id

    elif decision == ReviewDecision.LINK_TO_INCIDENT:
        if not incident_id:
            raise Conflict("incident_id is required to link evidence.")
        await add_evidence(conn, incident_id, event.id, actor, stance=stance, note=notes,
                           rules=rules)
        result["incident_id"] = incident_id

    task_status = ReviewStatus.NEEDS_INFO if decision == ReviewDecision.NEEDS_INFO \
        else ReviewStatus.DONE
    await conn.execute(update(t.review_tasks).where(t.review_tasks.c.id == task_id).values(
        status=task_status.value, decision=str(decision), decision_notes=notes,
        decided_by=actor.id, decided_at=now))
    event_update: dict[str, Any] = {
        "review_decision": str(decision), "review_decided_by": actor.id,
        "review_decided_at": now,
        "reject_reason": reject_reason if decision == ReviewDecision.REJECT else None}
    if location_override:
        event_update.update(location=location_override.model_dump(), location_method="moderator",
                            location_quality="approximate")
    await conn.execute(update(t.events).where(t.events.c.id == event.id).values(**event_update))

    if decision in (ReviewDecision.REJECT, ReviewDecision.ACKNOWLEDGE) or (
            decision == ReviewDecision.LINK_TO_INCIDENT
            and (await get_incident(conn, incident_id)).timing == EventTiming.POST):
        # A report linked to a past event can never be CONFIRMED (hard rule 2), so its
        # UNVERIFIED alert ends like after a reject (2nd review 30 Nov 2026).
        await on_event_closed(conn, rules, event.id, actor)  # may send CANCELLED

    if decision != ReviewDecision.NEEDS_INFO:
        # Reviewed outcome stored as an EVALUATION example (never used to train models).
        await repo.insert_evaluation_example(conn, EvaluationExample(
            event_id=event.id,
            text=event.text.analysis_text,
            language=event.text.language.get("code"),
            suggested_categories=[c.label for c in event.categories],
            moderator_categories=final_categories if decision != ReviewDecision.REJECT else [],
            suggested_timing=event.timing.classification,
            moderator_timing=final_timing,
            decision=decision,
            reviewed_by=actor.id,
            reviewed_at=now,
            is_mock=event.is_mock,
        ))

    await audit.record(conn, actor, "review.decided", "review_task", task_id,
                       decision=str(decision), event_id=event.id, notes=notes)
    if related and decision in (ReviewDecision.CREATE_INCIDENT, ReviewDecision.REJECT):
        # One decision for the whole bundle of reports about possibly the same event.
        follow = ReviewDecision.LINK_TO_INCIDENT if decision == ReviewDecision.CREATE_INCIDENT \
            else ReviewDecision.REJECT
        for other in related:
            await decide(conn, rules, other, actor, decision=follow, notes=notes,
                         incident_id=result.get("incident_id"), stance="supports", title=None,
                         timing_override=None, confirmed_categories=None,
                         location_override=None, reject_reason=reject_reason)
        result["related_decided"] = related
    return result


RELEASED = "released_by_moderator"


async def release_task(conn: Conn, settings, rules: AlertRules, taxonomy, task_id: str,
                       actor: Actor) -> dict[str, Any]:
    """Show a report the filter held (20 Nov 2026): drop its held_* reasons (audited), mark it
    released, then let it create or join an UNVERIFIED group like a clean report. No push."""
    from cheqworld.fast_alerts.groups import track
    from cheqworld.screening.rules import HELD_PREFIX

    task = await get_task(conn, task_id, lock=True)
    if task.status == ReviewStatus.DONE:
        raise Conflict("Task already decided.")
    held = [r for r in task.reasons if r.startswith(HELD_PREFIX)]
    if not held:
        raise Conflict("This report is not held by the report filter.")
    keep = [r for r in task.reasons if not r.startswith(HELD_PREFIX)] + [RELEASED]
    event = await get_event(conn, task.event_id)
    event_reasons = [r for r in event.review.reasons if not r.startswith(HELD_PREFIX)]
    await conn.execute(update(t.review_tasks).where(t.review_tasks.c.id == task_id)
                       .values(reasons=keep))
    await conn.execute(update(t.events).where(t.events.c.id == event.id)
                       .values(review_reasons=event_reasons + [RELEASED]))
    await audit.record(conn, actor, "event.released", "event", event.id, task_id=task_id,
                       released=",".join(held))
    group = await track(conn, settings, rules, taxonomy, await get_event(conn, event.id))
    return {"task_id": task_id, "event_id": event.id, "released": held,
            "group_id": group.group_id if group else None}


async def reopen_task(conn: Conn, task_id: str, actor: Actor) -> ReviewTask:
    """Put a closed task back in the queue (e.g. one closed automatically as noise)."""
    task = await get_task(conn, task_id, lock=True)
    if task.status != ReviewStatus.DONE:
        raise Conflict("Only a closed task can be reopened.")
    if task.decision in (ReviewDecision.CREATE_INCIDENT, ReviewDecision.LINK_TO_INCIDENT):
        raise Conflict("This task is part of an incident; change the incident instead.")
    await conn.execute(update(t.review_tasks).where(t.review_tasks.c.id == task_id).values(
        status=ReviewStatus.PENDING.value, decision=None, decision_notes=None,
        decided_by=None, decided_at=None, assigned_to=None))
    await conn.execute(update(t.events).where(t.events.c.id == task.event_id).values(
        review_decision=None, review_decided_by=None, review_decided_at=None,
        reject_reason=None))
    await audit.record(conn, actor, "review.reopened", "review_task", task_id,
                       previous_decision=str(task.decision))
    return await get_task(conn, task_id)


async def add_evidence(
    conn: Conn, incident_id: str, event_id: str, actor: Actor, *, stance: str, note: str | None,
    rules: AlertRules | None = None,
) -> Incident:
    incident = await get_incident(conn, incident_id, lock=True)
    event = await get_event(conn, event_id)
    if any(e.event_id == event_id for e in incident.evidence):
        raise Conflict("Event already linked to this incident.")
    now = utcnow()
    try:
        await repo.insert_evidence(conn, incident_id, EvidenceLink(
            event_id=event_id, stance=stance, independent=event.duplicate.independent,
            added_by=actor.id, added_at=now, note=note))
    except IntegrityError as exc:
        # Backstop for the unique (incident_id, event_id) rule: report a clear conflict (409)
        # instead of a server error. The caller's transaction is rolled back.
        if is_unique_violation(exc, EVIDENCE_UNIQUE):
            raise Conflict("Event already linked to this incident.") from exc
        raise
    await repo.update_incident(conn, incident_id, updated_at=now)
    await conn.execute(update(t.events).where(t.events.c.id == event_id)
                       .values(incident_id=incident_id))
    await audit.record(conn, actor, "incident.evidence_added", "incident", incident_id,
                       event_id=event_id, stance=stance)
    if incident.published and rules is not None:  # joined an incident already public
        await on_incident_published(conn, rules, incident_id, actor)
    return await get_incident(conn, incident_id)


async def transition(
    conn: Conn,
    rules: AlertRules,
    incident_id: str,
    actor: Actor,
    *,
    to_state: LifecycleState,
    reason: str,
    verification_basis: str | None,
) -> Incident:
    incident = await get_incident(conn, incident_id, lock=True)
    try:
        check_transition(incident.state, to_state, actor, reason, len(incident.evidence),
                         verification_basis)
    except TransitionError as exc:
        raise Conflict(str(exc)) from exc

    now = utcnow()
    target = LifecycleState(to_state)
    values: dict[str, Any] = {"state": target.value, "updated_at": now}
    if target == LifecycleState.VERIFIED:
        values["verification_basis"] = verification_basis
    if incident.published and target in ACTIVE_STATES:
        values["publish_label"] = rules.publish_labels.get(target.value)
    await repo.update_incident(conn, incident_id, **values)
    await repo.insert_state_change(conn, incident_id, StateChange(
        from_state=incident.state, to_state=target, actor_id=actor.id,
        actor_role=str(actor.role), reason=reason, at=now))
    await audit.record(conn, actor, "incident.transition", "incident", incident_id,
                       from_state=incident.state, to_state=target.value, reason=reason)
    if target not in ACTIVE_STATES and not (incident.published and target ==
                                            LifecycleState.RESOLVED):
        # Ended without being confirmed in public: a waiting fast alert is cancelled.
        await on_incident_closed(conn, rules, incident_id, actor)
    updated = await get_incident(conn, incident_id)
    if incident.published:  # users are notified about material changes/corrections
        await notify_incident(conn, updated, change_kind=f"state:{target.value}")
    return updated


async def add_public_update(conn: Conn, incident_id: str, actor: Actor, text: str,
                            text_hi: str | None) -> dict[str, Any]:
    """A public line on the incident's timeline (Part A), e.g. "One lane open again"."""
    incident = await get_incident(conn, incident_id)
    row = {"id": new_id(), "incident_id": incident_id, "text": text.strip(),
           "text_hi": (text_hi or "").strip() or None, "created_by": actor.id,
           "created_at": utcnow(), "is_mock": incident.is_mock}
    await conn.execute(t.incident_updates.insert().values(**row))
    await audit.record(conn, actor, "incident.public_update", "incident", incident_id,
                       text=row["text"])
    return row


async def set_details(conn: Conn, incident_id: str, actor: Actor, *, severity: str | None,
                      summary: str | None, categories: list[str] | None = None,
                      rules: AlertRules | None = None) -> Incident:
    """Edit severity, the public description and (1 Dec 2026) the categories later (Part A).
    `categories` must already be checked and ordered; the system title follows them."""
    incident = await get_incident(conn, incident_id, lock=True)
    values: dict[str, Any] = {"updated_at": utcnow()}
    if severity:
        values.update(severity=severity, severity_source="confirmed")
    if summary is not None:
        values["summary"] = summary.strip() or None
    if categories is not None and rules is not None:
        values.update(categories=categories,
                      title=retitled(rules, incident.title, incident.categories, categories))
    await repo.update_incident(conn, incident_id, **values)
    await audit.record(conn, actor, "incident.details_changed", "incident", incident_id,
                       severity=severity, summary_changed=summary is not None,
                       **({"categories_before": incident.categories,
                           "categories_after": categories} if categories is not None else {}))
    return await get_incident(conn, incident_id)


async def publish(conn: Conn, rules: AlertRules, incident_id: str, actor: Actor) -> Incident:
    incident = await get_incident(conn, incident_id, lock=True)
    if incident.state not in ACTIVE_STATES:
        raise Conflict(f"Only active incidents can be published (state is '{incident.state}').")
    if incident.timing == EventTiming.POST:
        raise Conflict(PAST_EVENT)
    now = utcnow()
    label = rules.publish_labels.get(str(incident.state))
    await repo.update_incident(conn, incident_id, published=True, publish_label=label,
                               published_at=now, published_by=actor.id, updated_at=now)
    await audit.record(conn, actor, "incident.published", "incident", incident_id, label=label)
    await on_incident_published(conn, rules, incident_id, actor)  # may send CONFIRMED
    updated = await get_incident(conn, incident_id)
    await notify_incident(conn, updated, change_kind="published")
    return updated


async def unpublish(conn: Conn, incident_id: str, actor: Actor, reason: str) -> Incident:
    await get_incident(conn, incident_id, lock=True)
    await repo.update_incident(conn, incident_id, published=False, updated_at=utcnow())
    await audit.record(conn, actor, "incident.unpublished", "incident", incident_id,
                       reason=reason)
    return await get_incident(conn, incident_id)


# ------------------------------------------------- confirmed alerts end (Omar 1 Dec 2026)

def last_activity_expr():
    """When a live incident last showed activity: its own change (confirm, details, state,
    new evidence), a public update on its timeline, or a new report in its group."""
    from sqlalchemy import func, select

    i, u, fa = t.incidents, t.incident_updates, t.fast_alerts
    latest_update = select(func.max(u.c.created_at)).where(u.c.incident_id == i.c.id) \
        .scalar_subquery()
    latest_report = select(func.max(fa.c.last_report_at)).where(fa.c.incident_id == i.c.id) \
        .scalar_subquery()
    return func.greatest(i.c.updated_at, latest_update, latest_report)


def end_after_hours(rules: AlertRules) -> float:
    return float(rules.confirmed_alerts["end_after_hours_without_activity"])


async def end_quiet_incidents(conn: Conn, settings, rules: AlertRules, now) -> list[str]:
    """End live alerts with no activity for `end_after_hours_without_activity` hours: state
    'expired' by the system, recorded in the history and audit log. No push: a silent end is
    safer than a message that sounds like 'all safe'."""
    from datetime import timedelta

    from sqlalchemy import select

    from cheqworld.alerts.service import active_published_incidents
    from cheqworld.auth import SYSTEM_ACTOR

    hours = end_after_hours(rules)
    i = t.incidents
    rows = (await conn.execute(
        select(i.c.id, i.c.state).where(active_published_incidents(settings),
                                        last_activity_expr() <= now - timedelta(hours=hours))
        .with_for_update(of=i, skip_locked=True))).all()
    reason = f"No activity for {hours:g} h: ended by itself"
    for incident_id, state in rows:
        await repo.update_incident(conn, incident_id, state=LifecycleState.EXPIRED.value,
                                   updated_at=now)
        await repo.insert_state_change(conn, incident_id, StateChange(
            from_state=state, to_state=LifecycleState.EXPIRED, actor_id=SYSTEM_ACTOR.id,
            actor_role=str(SYSTEM_ACTOR.role), reason=reason, at=now))
        await audit.record(conn, SYSTEM_ACTOR, "incident.expired_quietly", "incident",
                           incident_id, from_state=state, hours=hours)
    return [r[0] for r in rows]


async def list_live(conn: Conn, settings, rules: AlertRules) -> list[dict[str, Any]]:
    """Every alert live on the public map, newest activity first, with the time it ends by
    itself unless something happens (moderator page, On the map tab)."""
    from datetime import timedelta

    from sqlalchemy import func, select

    from cheqworld.alerts.service import active_published_incidents

    i, fa, ev = t.incidents, t.fast_alerts, t.incident_evidence
    last = last_activity_expr().label("last_activity_at")
    group = select(fa.c.id).where(fa.c.incident_id == i.c.id) \
        .order_by(fa.c.created_at.desc()).limit(1).scalar_subquery().label("group_id")
    reports = select(func.count()).select_from(ev).where(ev.c.incident_id == i.c.id) \
        .scalar_subquery().label("report_count")
    from cheqworld.alerts.categories import order_categories
    from cheqworld.config_files import load_taxonomy

    taxonomy = load_taxonomy(settings.config_dir)
    rows = (await conn.execute(
        select(i.c.id, i.c.title, i.c.place_name, i.c.severity, i.c.state, i.c.published_at,
               i.c.is_mock, i.c.categories, last, group, reports)
        .where(active_published_incidents(settings)).order_by(last.desc()))).mappings()
    hours = timedelta(hours=end_after_hours(rules))
    return [{"incident_id": r["id"], "title": r["title"], "place_name": r["place_name"],
             "severity": r["severity"], "state": r["state"], "published_at": r["published_at"],
             "categories": order_categories(rules, taxonomy, list(r["categories"] or []))
             or [taxonomy.fallback],
             "last_activity_at": r["last_activity_at"],
             "ends_at": r["last_activity_at"] + hours, "group_id": r["group_id"],
             "report_count": r["report_count"], "is_mock": r["is_mock"]} for r in rows]
