"""Moderator review queue and incident management (database operations)."""

from typing import Any

from pymongo import ReturnDocument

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
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Database
from cheqworld.notifications.service import notify_incident
from cheqworld.review.lifecycle import TransitionError, check_transition
from cheqworld.schemas.common import GeoPoint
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


async def get_event(db: Database, event_id: str) -> Event:
    doc = await db.events.find_one({"_id": event_id})
    if not doc:
        raise NotFound(f"Event {event_id} not found")
    return Event.from_doc(doc)


async def get_incident(db: Database, incident_id: str) -> Incident:
    doc = await db.incidents.find_one({"_id": incident_id})
    if not doc:
        raise NotFound(f"Incident {incident_id} not found")
    return Incident.from_doc(doc)


async def get_task(db: Database, task_id: str) -> ReviewTask:
    doc = await db.review_tasks.find_one({"_id": task_id})
    if not doc:
        raise NotFound(f"Review task {task_id} not found")
    return ReviewTask.from_doc(doc)


async def claim_task(db: Database, task_id: str, actor: Actor) -> ReviewTask:
    doc = await db.review_tasks.find_one_and_update(
        {"_id": task_id, "status": {"$in": [ReviewStatus.PENDING, ReviewStatus.NEEDS_INFO]}},
        {"$set": {"status": ReviewStatus.IN_REVIEW.value, "assigned_to": actor.id}},
        return_document=ReturnDocument.AFTER,
    )
    if not doc:
        raise Conflict("Task not found or not claimable (already in review or done).")
    await audit.record(db, actor, "review.claimed", "review_task", task_id)
    return ReviewTask.from_doc(doc)


async def decide(
    db: Database,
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
) -> dict[str, Any]:
    task = await get_task(db, task_id)
    if task.status == ReviewStatus.DONE:
        raise Conflict("Task already decided.")
    event = await get_event(db, task.event_id)
    now = utcnow()
    result: dict[str, Any] = {"task_id": task_id, "decision": decision}

    final_timing = timing_override or event.timing.classification
    final_categories = confirmed_categories or [c.label for c in event.categories]

    if decision == ReviewDecision.CREATE_INCIDENT:
        if final_timing == EventTiming.UNCLEAR:
            raise Conflict("Set timing_override (PRE/LIVE/POST) before creating an incident.")
        location = location_override or event.location.point
        incident = Incident(
            title=title or (event.text.cleaned[:120] or "Untitled incident"),
            categories=final_categories,
            timing=final_timing,
            location=location,
            place_name=event.location.candidates[0].name if event.location.candidates else None,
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
            is_mock=event.is_mock,
        )
        await db.incidents.insert_one(incident.to_doc())
        await db.events.update_one({"_id": event.id}, {"$set": {"incident_id": incident.id}})
        await audit.record(db, actor, "incident.created", "incident", incident.id,
                           from_event=event.id)
        result["incident_id"] = incident.id

    elif decision == ReviewDecision.LINK_TO_INCIDENT:
        if not incident_id:
            raise Conflict("incident_id is required to link evidence.")
        await add_evidence(db, incident_id, event.id, actor, stance=stance, note=notes)
        result["incident_id"] = incident_id

    task_status = ReviewStatus.NEEDS_INFO if decision == ReviewDecision.NEEDS_INFO \
        else ReviewStatus.DONE
    await db.review_tasks.update_one(
        {"_id": task_id},
        {"$set": {"status": task_status.value, "decision": str(decision), "decision_notes": notes,
                  "decided_by": actor.id, "decided_at": now}},
    )
    event_update: dict[str, Any] = {"review.decision": str(decision), "review.decided_by": actor.id,
                                    "review.decided_at": now}
    if location_override:
        event_update["location.point"] = location_override.model_dump()
        event_update["location.method"] = "moderator"
        event_update["location.quality"] = "approximate"
    await db.events.update_one({"_id": event.id}, {"$set": event_update})

    if decision != ReviewDecision.NEEDS_INFO:
        # Reviewed outcome stored as an EVALUATION example (never used to train models).
        example = EvaluationExample(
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
        )
        await db.evaluation_examples.insert_one(example.to_doc())

    await audit.record(db, actor, "review.decided", "review_task", task_id,
                       decision=str(decision), event_id=event.id, notes=notes)
    return result


async def add_evidence(
    db: Database, incident_id: str, event_id: str, actor: Actor, *, stance: str, note: str | None
) -> Incident:
    incident = await get_incident(db, incident_id)
    event = await get_event(db, event_id)
    if any(e.event_id == event_id for e in incident.evidence):
        raise Conflict("Event already linked to this incident.")
    link = EvidenceLink(event_id=event_id, stance=stance, independent=event.duplicate.independent,
                        added_by=actor.id, added_at=utcnow(), note=note)
    await db.incidents.update_one(
        {"_id": incident_id},
        {"$push": {"evidence": link.model_dump()}, "$set": {"updated_at": utcnow()}},
    )
    await db.events.update_one({"_id": event_id}, {"$set": {"incident_id": incident_id}})
    await audit.record(db, actor, "incident.evidence_added", "incident", incident_id,
                       event_id=event_id, stance=stance)
    return await get_incident(db, incident_id)


async def transition(
    db: Database,
    rules: AlertRules,
    incident_id: str,
    actor: Actor,
    *,
    to_state: LifecycleState,
    reason: str,
    verification_basis: str | None,
) -> Incident:
    incident = await get_incident(db, incident_id)
    try:
        check_transition(incident.state, to_state, actor, reason, len(incident.evidence),
                         verification_basis)
    except TransitionError as exc:
        raise Conflict(str(exc)) from exc

    now = utcnow()
    change = StateChange(from_state=incident.state, to_state=to_state, actor_id=actor.id,
                         actor_role=str(actor.role), reason=reason, at=now)
    update: dict[str, Any] = {"state": LifecycleState(to_state).value, "updated_at": now}
    if to_state == LifecycleState.VERIFIED:
        update["verification_basis"] = verification_basis
    if incident.published and to_state in ACTIVE_STATES:
        update["publish_label"] = rules.publish_labels.get(str(to_state))
    await db.incidents.update_one({"_id": incident_id},
                                  {"$set": update, "$push": {"history": change.model_dump()}})
    await audit.record(db, actor, "incident.transition", "incident", incident_id,
                       from_state=incident.state, to_state=str(to_state), reason=reason)
    updated = await get_incident(db, incident_id)
    if incident.published:  # users are notified about material changes/corrections
        await notify_incident(db, updated, change_kind=f"state:{to_state}")
    return updated


async def publish(db: Database, rules: AlertRules, incident_id: str, actor: Actor) -> Incident:
    incident = await get_incident(db, incident_id)
    if incident.state not in ACTIVE_STATES:
        raise Conflict(f"Only active incidents can be published (state is '{incident.state}').")
    label = rules.publish_labels.get(str(incident.state))
    await db.incidents.update_one(
        {"_id": incident_id},
        {"$set": {"published": True, "publish_label": label, "published_at": utcnow(),
                  "published_by": actor.id, "updated_at": utcnow()}},
    )
    await audit.record(db, actor, "incident.published", "incident", incident_id, label=label)
    updated = await get_incident(db, incident_id)
    await notify_incident(db, updated, change_kind="published")
    return updated


async def unpublish(db: Database, incident_id: str, actor: Actor, reason: str) -> Incident:
    await get_incident(db, incident_id)
    await db.incidents.update_one({"_id": incident_id},
                                  {"$set": {"published": False, "updated_at": utcnow()}})
    await audit.record(db, actor, "incident.unpublished", "incident", incident_id, reason=reason)
    return await get_incident(db, incident_id)
