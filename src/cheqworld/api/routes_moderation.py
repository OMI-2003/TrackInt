"""Moderator endpoints: events, review queue, incidents, evidence, lifecycle, publishing, audit."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from cheqworld.api.deps import DB, Rules, SettingsDep, clean
from cheqworld.auth import Actor, AdminActor, ModeratorActor
from cheqworld.core.enums import EventTiming, LifecycleState, ReviewDecision, ReviewStatus
from cheqworld.db import mock_filter
from cheqworld.review import service
from cheqworld.schemas.common import GeoPoint
from cheqworld.storage.local import UploadRejected, resolve_media_path

router = APIRouter(prefix="/v1", tags=["moderation"])


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, service.NotFound):
        return HTTPException(404, str(exc))
    return HTTPException(409, str(exc))


# ---------- Events ----------

@router.get("/events", summary="List normalised events (moderator)")
async def list_events(
    db: DB, settings: SettingsDep, actor: Actor = ModeratorActor,
    timing: EventTiming | None = None,
    review_required: bool | None = None,
    source_id: str | None = None,
    category: str | None = None,
    limit: int = Query(50, le=500),
):
    q: dict = dict(mock_filter(settings.mock_mode))
    if timing:
        q["timing.classification"] = timing.value
    if review_required is not None:
        q["review.required"] = review_required
    if source_id:
        q["source.id"] = source_id
    if category:
        q["categories.label"] = category
    docs = await db.events.find(q).sort("timestamps.received_at", -1).limit(limit).to_list(None)
    return [clean(d) for d in docs]


@router.get("/events/{event_id}", summary="Event detail with original raw item (moderator)")
async def get_event(event_id: str, db: DB, actor: Actor = ModeratorActor):
    ev = await db.events.find_one({"_id": event_id})
    if not ev:
        raise HTTPException(404, "Event not found")
    raw = await db.raw_items.find_one({"_id": ev["raw_item_id"]})
    return {"event": clean(ev), "raw_item": clean(raw)}


@router.get("/events/{event_id}/media/{index}", summary="Download original evidence (moderator)")
async def get_media(event_id: str, index: int, db: DB, settings: SettingsDep,
                    actor: Actor = ModeratorActor):
    ev = await db.events.find_one({"_id": event_id}, {"media": 1})
    if not ev or index < 0 or index >= len(ev.get("media", [])):
        raise HTTPException(404, "Media not found")
    media = ev["media"][index]
    try:
        path = resolve_media_path(settings.media_dir, media["stored_path"])
    except UploadRejected as exc:
        raise HTTPException(400, str(exc)) from exc
    if not path.exists():
        raise HTTPException(404, "Media file missing from store")
    return FileResponse(path, media_type=media.get("content_type") or "application/octet-stream",
                        filename=media.get("original_filename") or path.name)


# ---------- Review queue ----------

@router.get("/review/tasks", summary="Review queue (moderator)")
async def list_tasks(db: DB, settings: SettingsDep, actor: Actor = ModeratorActor,
                     status: ReviewStatus | None = ReviewStatus.PENDING,
                     limit: int = Query(50, le=500)):
    q: dict = dict(mock_filter(settings.mock_mode))
    if status:
        q["status"] = status.value
    order = {"high": 0, "normal": 1, "low": 2}
    docs = await db.review_tasks.find(q).sort("created_at", 1).limit(limit).to_list(None)
    docs.sort(key=lambda d: order.get(d.get("priority"), 1))
    return [clean(d) for d in docs]


@router.post("/review/tasks/{task_id}/claim", summary="Claim a review task")
async def claim(task_id: str, db: DB, actor: Actor = ModeratorActor):
    try:
        return clean((await service.claim_task(db, task_id, actor)).to_doc())
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


class DecisionIn(BaseModel):
    decision: ReviewDecision
    notes: str | None = Field(None, max_length=2000)
    incident_id: str | None = None
    stance: Literal["supports", "contradicts", "context"] = "supports"
    title: str | None = Field(None, max_length=200)
    timing_override: EventTiming | None = None
    confirmed_categories: list[str] | None = None
    location_lat: float | None = Field(None, ge=-90, le=90)
    location_lon: float | None = Field(None, ge=-180, le=180)


@router.post("/review/tasks/{task_id}/decision", summary="Record a moderator decision")
async def decide(task_id: str, body: DecisionIn, db: DB, rules: Rules,
                 actor: Actor = ModeratorActor):
    location = None
    if body.location_lat is not None and body.location_lon is not None:
        location = GeoPoint.from_latlon(body.location_lat, body.location_lon)
    try:
        return await service.decide(
            db, rules, task_id, actor, decision=body.decision, notes=body.notes,
            incident_id=body.incident_id, stance=body.stance, title=body.title,
            timing_override=body.timing_override, confirmed_categories=body.confirmed_categories,
            location_override=location)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


# ---------- Incidents ----------

@router.get("/incidents", summary="List incidents (moderator)")
async def list_incidents(db: DB, settings: SettingsDep, actor: Actor = ModeratorActor,
                         state: LifecycleState | None = None, published: bool | None = None,
                         limit: int = Query(50, le=500)):
    q: dict = dict(mock_filter(settings.mock_mode))
    if state:
        q["state"] = state.value
    if published is not None:
        q["published"] = published
    docs = await db.incidents.find(q).sort("updated_at", -1).limit(limit).to_list(None)
    return [clean(d) for d in docs]


@router.get("/incidents/{incident_id}", summary="Incident detail with history and evidence")
async def get_incident(incident_id: str, db: DB, actor: Actor = ModeratorActor):
    doc = await db.incidents.find_one({"_id": incident_id})
    if not doc:
        raise HTTPException(404, "Incident not found")
    return clean(doc)


class EvidenceIn(BaseModel):
    event_id: str
    stance: Literal["supports", "contradicts", "context"] = "supports"
    note: str | None = Field(None, max_length=2000)


@router.post("/incidents/{incident_id}/evidence", summary="Link an event as evidence")
async def add_evidence(incident_id: str, body: EvidenceIn, db: DB,
                       actor: Actor = ModeratorActor):
    try:
        inc = await service.add_evidence(db, incident_id, body.event_id, actor,
                                         stance=body.stance, note=body.note)
        return clean(inc.to_doc())
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


class TransitionIn(BaseModel):
    to_state: LifecycleState
    reason: str = Field(..., min_length=3, max_length=2000)
    verification_basis: str | None = Field(
        None, max_length=2000,
        description="Required for 'verified': what human check was done (not just API/model).")


@router.post("/incidents/{incident_id}/transition", summary="Change lifecycle state")
async def transition(incident_id: str, body: TransitionIn, db: DB, rules: Rules,
                     actor: Actor = ModeratorActor):
    try:
        inc = await service.transition(db, rules, incident_id, actor, to_state=body.to_state,
                                       reason=body.reason,
                                       verification_basis=body.verification_basis)
        return clean(inc.to_doc())
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


@router.post("/incidents/{incident_id}/publish", summary="Publish to the public alert feed")
async def publish(incident_id: str, db: DB, rules: Rules, actor: Actor = ModeratorActor):
    try:
        return clean((await service.publish(db, rules, incident_id, actor)).to_doc())
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


class UnpublishIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=2000)


@router.post("/incidents/{incident_id}/unpublish", summary="Remove from the public feed")
async def unpublish(incident_id: str, body: UnpublishIn, db: DB, actor: Actor = ModeratorActor):
    try:
        return clean((await service.unpublish(db, incident_id, actor, body.reason)).to_doc())
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


# ---------- Audit ----------

@router.get("/audit", summary="Audit trail (admin)")
async def audit_log(db: DB, actor: Actor = AdminActor, target_id: str | None = None,
                    limit: int = Query(100, le=1000)):
    q = {"target_id": target_id} if target_id else {}
    docs = await db.audit_log.find(q).sort("at", -1).limit(limit).to_list(None)
    return [clean(d) for d in docs]
