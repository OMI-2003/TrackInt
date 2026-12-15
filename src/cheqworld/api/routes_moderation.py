"""Moderator endpoints: events, review queue, incidents, evidence, lifecycle, publishing, audit."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import case, exists, select, true

from cheqworld.alerts.categories import CategoryError, check_categories, order_categories
from cheqworld.api.deps import DB, Ctx, Registry, Rules, SettingsDep, TaxonomyDep
from cheqworld.auth import Actor, AdminActor, ModeratorActor
from cheqworld.core.enums import EventTiming, LifecycleState, ReviewDecision, ReviewStatus
from cheqworld.core.timeutil import utcnow
from cheqworld.db import mock_clause, repo
from cheqworld.db import tables as t
from cheqworld.fast_alerts import queue_tools
from cheqworld.review import service, unverified
from cheqworld.review.categories import category_facts
from cheqworld.review.hints import hints_for_events
from cheqworld.review.now import needs_me_now, open_members, waiting_fields
from cheqworld.schemas.common import GeoPoint
from cheqworld.storage.local import UploadRejected, resolve_media_path

router = APIRouter(prefix="/v1", tags=["moderation"])


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, service.NotFound):
        return HTTPException(404, str(exc))
    return HTTPException(409, str(exc))


# ---------- Events ----------

MockFilter = Literal["include", "only", "exclude"]
MOCK_HELP = "include | only | exclude MOCK (demo) items; MOCK is never shown when MOCK_MODE=false"


def mock_filter(column, mock: str):
    """Moderator choice to see demo (MOCK) items only, real items only, or both."""
    if mock == "only":
        return column.is_(True)
    if mock == "exclude":
        return column.is_(False)
    return true()


@router.get("/events", summary="List normalised events (moderator)")
async def list_events(
    engine: DB, settings: SettingsDep, actor: Actor = ModeratorActor,
    timing: EventTiming | None = None,
    review_required: bool | None = None,
    source_id: str | None = None,
    category: str | None = None,
    limit: int = Query(50, le=500),
    mock: MockFilter = Query("include", description="include | only | exclude MOCK items"),
):
    e = t.events
    q = repo.events_select().where(mock_clause(e.c.is_mock, settings.mock_mode),
                                   mock_filter(e.c.is_mock, mock))
    if timing:
        q = q.where(e.c.timing_classification == timing.value)
    if review_required is not None:
        q = q.where(e.c.review_required.is_(review_required))
    if source_id:
        q = q.where(t.raw_items.c.source_id == source_id)
    if category:
        q = q.where(exists().where(t.event_categories.c.event_id == e.c.id,
                                   t.event_categories.c.label == category))
    q = q.order_by(t.raw_items.c.received_at.desc()).limit(limit)
    async with engine.connect() as conn:
        return await repo.load_events(conn, q)


@router.get("/events/{event_id}", summary="Event detail with original raw item (moderator)")
async def get_event(event_id: str, engine: DB, rules: Rules, registry: Registry,
                    settings: SettingsDep, actor: Actor = ModeratorActor):
    """`hints`: what else the backend knows about a community report (help only)."""
    async with engine.connect() as conn:
        ev = await repo.get_event(conn, event_id)
        if not ev:
            raise HTTPException(404, "Event not found")
        raw = await repo.get_raw_item(conn, ev.raw_item_id)
        hints = (await hints_for_events(conn, rules, registry, [event_id],
                                        demo=settings.reward_demo_levels)).get(event_id, [])
    return {"event": ev, "raw_item": raw, "hints": hints}


@router.get("/events/{event_id}/reporter",
            summary="Reporter profile: points, tag and past reports (moderator; help only)")
async def event_reporter(event_id: str, engine: DB, rules: Rules, settings: SettingsDep,
                         actor: Actor = ModeratorActor):
    """Reporter rewards (Omar 30 Nov 2026) for a report sent with a reporter ID: points, tag
    (new / reliable / trusted / watch / null), counts and the latest reports with the decision
    and points. Points come only from moderator decisions. HINT ONLY. Never the reporter ID or
    its hash. 404 when the report was sent without a reporter ID."""
    from cheqworld.review.rewards import reporter_profile

    async with engine.connect() as conn:
        found = await reporter_profile(conn, rules, settings.reward_demo_levels, event_id)
    if found is None:
        raise HTTPException(404, "No reporter ID for this report.")
    found.pop("recent_fake", None)
    found.pop("active_days", None)
    return found


@router.get("/events/{event_id}/sender",
            summary="This anonymous sender's recent reports and decisions (admin)")
async def event_sender(event_id: str, engine: DB, actor: Actor = AdminActor):
    """Reports from the same sender in the last 30 days: how many, rejected (by reason),
    confirmed, held now, and whether blocked. Never the address or its hash."""
    from cheqworld.review.senders import sender_summary

    async with engine.connect() as conn:
        found = await sender_summary(conn, event_id)
    if found is None:
        raise HTTPException(404, "No community sender for this event.")
    return found


@router.get("/reports/{report_id}/trace",
            summary="Behind the scenes: what the backend did with a report (moderator)")
async def report_trace(report_id: str, engine: DB, settings: SettingsDep, rules: Rules,
                       actor: Actor = ModeratorActor):
    """Each step with a result: saved, files read, language, timing, hazard type, place and
    border check, report filter, duplicates / same event, severity, shown to the public, push.
    `processing: true` while the report is still waiting for the background worker."""
    from cheqworld.review.trace import build_trace

    async with engine.connect() as conn:
        found = await build_trace(conn, settings, rules, report_id)
    if found is None:
        raise HTTPException(404, "Report not found")
    return found


@router.get("/events/{event_id}/media/{index}", summary="Download original evidence (moderator)")
async def get_media(event_id: str, index: int, engine: DB, settings: SettingsDep,
                    actor: Actor = ModeratorActor):
    async with engine.connect() as conn:
        ev = await repo.get_event(conn, event_id)
    if not ev or index < 0 or index >= len(ev.media):
        raise HTTPException(404, "Media not found")
    media = ev.media[index]
    try:
        path = resolve_media_path(settings.media_dir, media.stored_path)
    except UploadRejected as exc:
        raise HTTPException(400, str(exc)) from exc
    if not path.exists():
        raise HTTPException(404, "Media file missing from store")
    return FileResponse(path, media_type=media.content_type or "application/octet-stream",
                        filename=media.original_filename or path.name)


# ---------- Review queue ----------

@router.get("/review/tasks", summary="Review queue (moderator)")
async def list_tasks(engine: DB, settings: SettingsDep, rules: Rules, registry: Registry,
                     taxonomy: TaxonomyDep, actor: Actor = ModeratorActor,
                     status: ReviewStatus | None = ReviewStatus.PENDING,
                     limit: int = Query(50, le=500),
                     grouped: bool = Query(False, description="One card per bundle of reports "
                                           "about possibly the same event"),
                     decided_by: str | None = Query(None, description="e.g. 'system' for "
                                                    "auto-closed tasks"),
                     mock: MockFilter = Query("include", description=MOCK_HELP),
                     held: Literal["include", "only", "exclude"] = Query(
                         "include", description="Reports held by the report filter: include | "
                         "only | exclude"),
                     flagged: Literal["include", "only", "exclude"] = Query(
                         "include", description="Reports FLAGGED by the report filter (shown, "
                         "please check): include | only | exclude"),
                     background: Literal["include", "only", "exclude"] = Query(
                         "include", description="News and satellite items (config "
                         "review_queue.background_sources): include | only | exclude"),
                     order: Literal["queue", "newest_decided"] = Query(
                         "queue", description="queue (urgent, flagged, priority, oldest) | "
                         "newest_decided (latest decision first: the Closed tab, 15 Dec 2026)")):
    rt = t.review_tasks
    is_flagged = queue_tools.starts_with_reason(rt.c.reasons, "flag_")
    # Urgent first, then flagged reports (shown but please check), then by priority.
    priority_order = case((rt.c.priority == "urgent", 0), (is_flagged, 1),
                          else_=case(queue_tools.PRIORITY_ORDER, value=rt.c.priority,
                                     else_=2) + 2)
    q = select(rt).where(mock_clause(rt.c.is_mock, settings.mock_mode),
                         mock_filter(rt.c.is_mock, mock))
    if status:
        q = q.where(rt.c.status == status.value)
    if decided_by:
        q = q.where(rt.c.decided_by == decided_by)
    if held != "include":
        # Reasons starting with "held_" (not e.g. "fast_alert_held_back").
        is_held = queue_tools.starts_with_reason(rt.c.reasons, "held_")
        q = q.where(is_held if held == "only" else ~is_held)
    if flagged != "include":
        q = q.where(is_flagged if flagged == "only" else ~is_flagged)
    if background != "include":
        in_background = queue_tools.background_clause(rules)
        q = q.where(in_background if background == "only" else ~in_background)
    q = q.order_by(rt.c.decided_at.desc().nulls_last(), rt.c.created_at.desc()) \
        if order == "newest_decided" else q.order_by(priority_order, rt.c.created_at)
    # Every card carries `hints` (help only, never decides; feed items get none).
    async with engine.connect() as conn:
        if not grouped:
            tasks = [repo.task_from(r) for r in (await conn.execute(q.limit(limit))).mappings()]
            hints = await hints_for_events(conn, rules, registry, [x.event_id for x in tasks],
                                           demo=settings.reward_demo_levels)
            facts = await category_facts(conn, rules, taxonomy, [x.event_id for x in tasks],
                                         settings.category_model_threshold)
            now, cfg = utcnow(), rules.needs_me_now
            return [{**x.model_dump(mode="json"), "hints": hints.get(x.event_id, []),
                     **facts.get(x.event_id, {}),
                     **waiting_fields(now, x.created_at, cfg, str(x.status))} for x in tasks]
        rows = [dict(r) for r in (await conn.execute(q.limit(5000))).mappings()]
        cards = (await queue_tools.grouped_cards(conn, rows))[:limit]
        hints = await hints_for_events(conn, rules, registry, [c["event_id"] for c in cards],
                                       demo=settings.reward_demo_levels)
        facts = await category_facts(conn, rules, taxonomy, [c["event_id"] for c in cards],
                                     settings.category_model_threshold)
    now, cfg = utcnow(), rules.needs_me_now
    return [{**repo.task_from(c).model_dump(mode="json"),
             "related_task_ids": c["related_task_ids"], "report_count": c["report_count"],
             "hints": hints.get(c["event_id"], []), **facts.get(c["event_id"], {}),
             # The bundle waits as long as its OLDEST report (the head is the most urgent).
             **waiting_fields(now, c["oldest_created_at"], cfg, c["status"])}
            for c in cards]


@router.post("/review/tasks/{task_id}/claim", summary="Claim a review task")
async def claim(task_id: str, engine: DB, actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await service.claim_task(conn, task_id, actor)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


# Why a report was rejected. not_true = "Not true (honest mistake)" (Omar 30 Nov 2026).
RejectReason = Literal["fake", "abusive", "not_true", "outside_area", "old", "duplicate", "other"]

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
    apply_to_related: bool = Field(False, description="Also decide the other reports in this "
                                   "task's bundle: create_incident links them as evidence, "
                                   "reject rejects them")
    severity: Literal["low", "moderate", "high", "critical"] | None = Field(
        None, description="create_incident: severity (default: the rules' suggestion)")
    summary: str | None = Field(None, max_length=2000,
                                description="create_incident: public description")
    reject_reason: RejectReason | None = Field(
        None, description="reject only: why. Only 'fake' and 'abusive' count toward holding the "
        "sender's next reports (2 in 30 days) and cost reward points (-15); 'not_true' = an "
        "honest mistake (0 points)")

    @model_validator(mode="after")
    def _reason_only_with_reject(self):
        if self.reject_reason and self.decision != ReviewDecision.REJECT:
            raise ValueError("reject_reason is only for decision 'reject'")
        return self


@router.post("/review/tasks/{task_id}/decision", summary="Record a moderator decision")
async def decide(task_id: str, body: DecisionIn, engine: DB, rules: Rules, taxonomy: TaxonomyDep,
                 actor: Actor = ModeratorActor):
    location = None
    if body.location_lat is not None and body.location_lon is not None:
        location = GeoPoint.from_latlon(body.location_lat, body.location_lon)
    try:
        async with engine.begin() as conn:
            return await service.decide(
                conn, rules, task_id, actor, decision=body.decision, notes=body.notes,
                incident_id=body.incident_id, stance=body.stance, title=body.title,
                timing_override=body.timing_override,
                confirmed_categories=checked_categories(rules, taxonomy,
                                                        body.confirmed_categories),
                location_override=location,
                apply_to_related=body.apply_to_related, severity=body.severity,
                summary=body.summary, reject_reason=body.reject_reason)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


@router.post("/review/tasks/{task_id}/release",
             summary="Release a report held by the report filter (show it as UNVERIFIED)")
async def release(task_id: str, engine: DB, rules: Rules, ctx: Ctx,
                  actor: Actor = ModeratorActor):
    """The moderator looked at a held report and finds it fine to show: the hold reasons are
    removed (kept in the audit log) and the report joins or starts an UNVERIFIED group like a
    clean report. Not a confirmation, and no push (confirm it for that)."""
    try:
        async with engine.begin() as conn:
            return await service.release_task(conn, ctx.settings, rules, ctx.taxonomy, task_id,
                                              actor)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


@router.post("/review/tasks/{task_id}/reopen",
             summary="Reopen a closed task (e.g. one closed automatically)")
async def reopen(task_id: str, engine: DB, actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await service.reopen_task(conn, task_id, actor)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


# ---------- Incidents ----------

@router.get("/incidents", summary="List incidents (moderator)")
async def list_incidents(engine: DB, settings: SettingsDep, actor: Actor = ModeratorActor,
                         state: LifecycleState | None = None, published: bool | None = None,
                         limit: int = Query(50, le=500)):
    i = t.incidents
    q = select(i).where(mock_clause(i.c.is_mock, settings.mock_mode))
    if state:
        q = q.where(i.c.state == state.value)
    if published is not None:
        q = q.where(i.c.published.is_(published))
    q = q.order_by(i.c.updated_at.desc()).limit(limit)
    async with engine.connect() as conn:
        return await repo.load_incidents(conn, q)


@router.get("/incidents/{incident_id}", summary="Incident detail with history and evidence")
async def get_incident(incident_id: str, engine: DB, actor: Actor = ModeratorActor):
    async with engine.connect() as conn:
        inc = await repo.get_incident(conn, incident_id)
    if not inc:
        raise HTTPException(404, "Incident not found")
    return inc


class EvidenceIn(BaseModel):
    event_id: str
    stance: Literal["supports", "contradicts", "context"] = "supports"
    note: str | None = Field(None, max_length=2000)


@router.post("/incidents/{incident_id}/evidence", summary="Link an event as evidence")
async def add_evidence(incident_id: str, body: EvidenceIn, engine: DB, rules: Rules,
                       actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await service.add_evidence(conn, incident_id, body.event_id, actor,
                                              stance=body.stance, note=body.note, rules=rules)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


class TransitionIn(BaseModel):
    to_state: LifecycleState
    reason: str = Field(..., min_length=3, max_length=2000)
    verification_basis: str | None = Field(
        None, max_length=2000,
        description="Required for 'verified': what human check was done (not just API/model).")


@router.post("/incidents/{incident_id}/transition", summary="Change lifecycle state")
async def transition(incident_id: str, body: TransitionIn, engine: DB, rules: Rules,
                     actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await service.transition(conn, rules, incident_id, actor,
                                            to_state=body.to_state, reason=body.reason,
                                            verification_basis=body.verification_basis)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


@router.post("/incidents/{incident_id}/publish", summary="Publish to the public alert feed")
async def publish(incident_id: str, engine: DB, rules: Rules, actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await service.publish(conn, rules, incident_id, actor)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


class UnpublishIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=2000)


@router.post("/incidents/{incident_id}/unpublish", summary="Remove from the public feed")
async def unpublish(incident_id: str, body: UnpublishIn, engine: DB,
                    actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await service.unpublish(conn, incident_id, actor, body.reason)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


# ---------- Audit ----------

@router.get("/audit", summary="Audit trail (admin)")
async def audit_log(engine: DB, actor: Actor = AdminActor, target_id: str | None = None,
                    limit: int = Query(100, le=1000)):
    a = t.audit_log
    q = select(a).order_by(a.c.at.desc()).limit(limit)
    if target_id:
        q = q.where(a.c.target_id == target_id)
    async with engine.connect() as conn:
        return [dict(r) for r in (await conn.execute(q)).mappings()]


# ---------- Unverified groups (Part A, approved by Omar 19 Nov 2026) ----------

Level = Literal["low", "moderate", "high", "critical"]


@router.get("/review/background/options",
            summary="Choices for closing old Background items (kinds, hours)")
async def background_options(rules: Rules, actor: Actor = ModeratorActor):
    q = rules.review_queue
    return {"kinds": [{"id": k, "label": v["label"]["en"], "label_hi": v["label"]["hi"]}
                      for k, v in q["background_kinds"].items()],
            "hours": list(q["bulk_close_hours"])}


class BulkCloseIn(BaseModel):
    kinds: list[str] = Field(..., min_length=1, description="e.g. ['news', 'satellite']")
    older_than_hours: int = Field(..., description="One of review_queue.bulk_close_hours")
    dry_run: bool = Field(False, description="Only count; change nothing")


@router.post("/review/background/close",
             summary="Close old Background items in one tap (count first with dry_run)")
async def background_close(body: BulkCloseIn, engine: DB, settings: SettingsDep, rules: Rules,
                           registry: Registry, actor: Actor = ModeratorActor):
    """Only PENDING news / satellite items older than the chosen hours; closed as 'acknowledge'
    by you, audited and reopenable. Never reports, alerts, held or flagged items (Omar 26 Nov
    2026). 422 for kinds or hours not offered by /review/background/options."""
    q = rules.review_queue
    kinds = q["background_kinds"]
    if body.older_than_hours not in q["bulk_close_hours"] or any(k not in kinds
                                                                for k in body.kinds):
        raise HTTPException(422, f"Choose kinds from {sorted(kinds)} and hours from "
                                 f"{q['bulk_close_hours']}.")
    types = {st for k in body.kinds for st in kinds[k]["source_types"]}
    sources = [sid for sid, sc in registry.items() if sc.source_type in types]
    async with engine.begin() as conn:
        count = await queue_tools.bulk_close_background(
            conn, settings, rules, sources, actor, body.older_than_hours, utcnow(),
            dry_run=body.dry_run)
    return {"count": count, "dry_run": body.dry_run}


@router.get("/review/now", summary="Needs me now: one list, most urgent first, with reasons")
async def review_now(engine: DB, settings: SettingsDep, rules: Rules, registry: Registry,
                     limit: int | None = Query(None, ge=1, le=500, description=(
                         "At most this many items (default: needs_me_now.max_items). The "
                         "moderator page's To check tab asks for 200 (15 Dec 2026).")),
                     actor: Actor = ModeratorActor):
    """Active UNVERIFIED groups and pending tasks (not Background), each with `score`, `reasons`
    (text, text_hi, points; they add up to the score), `waiting_minutes` and the usual card
    (`group` or `task`, with hints). Help only: it orders and explains, never decides. Held
    reports are included, ranked lower. Points: config/alert_rules.yaml `needs_me_now`."""
    async with engine.connect() as conn:
        return await needs_me_now(conn, settings, rules, registry, max_items=limit)


@router.get("/review/live", summary="Alerts live on the public map, with their end time")
async def review_live(engine: DB, settings: SettingsDep, rules: Rules,
                      actor: Actor = ModeratorActor):
    """Every confirmed alert the public sees now (also those without a report group), newest
    activity first. `ends_at`: it ends by itself then unless something happens (a change, a
    public update, a new report in its group); setting `confirmed_alerts` in alert_rules.yaml.
    End one now with `POST /v1/incidents/{id}/transition`: `resolved` (over) or `retracted`
    (taken down, reason required)."""
    async with engine.connect() as conn:
        return await service.list_live(conn, settings, rules)


@router.get("/review/unverified", summary="Unverified groups with their reports (moderator)")
async def list_unverified(engine: DB, rules: Rules, registry: Registry, settings: SettingsDep,
                          actor: Actor = ModeratorActor,
                          status: Literal["active", "confirmed", "expired", "all"] = "active"):
    """Each ACTIVE group carries `hints` from its first report (help only); confirmed and
    expired groups get none (they are decided, and that list grows forever)."""
    async with engine.connect() as conn:
        groups = await unverified.list_groups(conn, status,
                                              settings.category_model_threshold)
        firsts = {g["id"]: g["reports"][0]["event_id"] for g in groups
                  if g["reports"] and g["status"] == "active"}
        hints = await hints_for_events(conn, rules, registry, list(firsts.values()),
                                       demo=settings.reward_demo_levels)
        members = await open_members(conn, list(firsts))
    now, cfg = utcnow(), rules.needs_me_now

    def waiting(g: dict) -> dict:
        if g["status"] != "active":                 # decided: no waiting warning
            return {"waiting_minutes": None, "waiting_level": None}
        open_ = members.get(g["id"], [])
        return waiting_fields(now, min((m["added_at"] for m in open_),
                                       default=g["created_at"]), cfg)
    return [{**g, "hints": hints.get(firsts.get(g["id"], ""), []), **waiting(g)}
            for g in groups]


class ConfirmIn(BaseModel):
    basis: Literal["saw_myself", "called_officials", "official_warning", "several_reports"]
    note: str | None = Field(None, max_length=2000,
                             description="Private: only moderators see it, never the public")
    severity: Level | None = None
    title: str | None = Field(None, max_length=200)
    summary: str | None = Field(None, max_length=2000)
    categories: list[str] | None = None
    timing: EventTiming | None = Field(None, description="Needed when the timing is UNCLEAR")


def checked_categories(rules, taxonomy, ids: list[str] | None) -> list[str] | None:
    """The moderator's ticked categories: 1-4 known ids (422 otherwise), the most serious
    first (Omar 1 Dec 2026)."""
    try:
        ids = check_categories(taxonomy, ids)
    except CategoryError as exc:
        raise HTTPException(422, str(exc)) from exc
    return None if ids is None else order_categories(rules, taxonomy, ids)


@router.post("/review/unverified/{group_id}/confirm",
             summary="Confirm a whole group in one call: Verified + published")
async def confirm_unverified(group_id: str, body: ConfirmIn, engine: DB, rules: Rules,
                             taxonomy: TaxonomyDep, actor: Actor = ModeratorActor):
    """`categories`: what the moderator ticked (several possible, the most serious leads),
    stored for the incident (also one made earlier from a report) and for every report."""
    cats = checked_categories(rules, taxonomy, body.categories)
    try:
        async with engine.begin() as conn:
            return await unverified.confirm_group(
                conn, rules, group_id, actor, basis=body.basis, note=body.note,
                severity=body.severity, title=body.title, summary=body.summary,
                categories=cats, timing=body.timing, taxonomy=taxonomy)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


@router.post("/review/tasks/{task_id}/confirm",
             summary="Confirm one task in one call: incident Verified + published")
async def confirm_task(task_id: str, body: ConfirmIn, engine: DB, rules: Rules,
                       taxonomy: TaxonomyDep, actor: Actor = ModeratorActor):
    """Fire, earthquake, news item or report -> Verified, published incident with the reason
    chip (Omar 26 Nov 2026). `summary` = public words (the item's own words are never copied);
    `note` stays private. 409: already decided, held by the filter (release it first), or
    timing UNCLEAR without `timing`."""
    try:
        async with engine.begin() as conn:
            return await unverified.confirm_task(
                conn, rules, task_id, actor, basis=body.basis, note=body.note,
                severity=body.severity, title=body.title, summary=body.summary,
                categories=checked_categories(rules, taxonomy, body.categories),
                timing=body.timing)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


class CategoriesIn(BaseModel):
    categories: list[str] = Field(..., description="1-4 category ids (GET /v1/categories); "
                                  "the most serious leads")


@router.post("/review/unverified/{group_id}/categories",
             summary="Correct an UNVERIFIED alert's categories before confirming")
async def unverified_categories(group_id: str, body: CategoriesIn, engine: DB, rules: Rules,
                                taxonomy: TaxonomyDep, actor: Actor = ModeratorActor):
    """The public item changes at once (title, topic, suggested severity); from now on no
    report or rule changes the categories by itself. No push. 409 once confirmed or cancelled
    (then change the live alert: `POST /v1/incidents/{id}/details`)."""
    cats = checked_categories(rules, taxonomy, body.categories)
    try:
        async with engine.begin() as conn:
            return await unverified.set_group_categories(conn, rules, taxonomy, group_id,
                                                         actor, cats)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


# ---------- API suggestions (Omar 2 Dec 2026) ----------

@router.get("/review/suggestions", summary="API suggestions: on the map, or why not")
async def review_suggestions(engine: DB, settings: SettingsDep, rules: Rules,
                             taxonomy: TaxonomyDep, actor: Actor = ModeratorActor):
    """API items (official warnings, satellite fires, earthquakes, news with one clear place)
    of the last 24 h (official warnings while in force) inside Uttarakhand that no moderator
    decided yet: those on the public map first, then the others with `why_not`."""
    from cheqworld.review import suggestions

    async with engine.connect() as conn:
        return await suggestions.list_suggestions(conn, settings, rules, taxonomy)


@router.post("/review/suggestions/{event_id}/confirm",
             summary="Confirm an API suggestion: a Verified, published incident replaces it")
async def confirm_suggestion(event_id: str, body: ConfirmIn, engine: DB, rules: Rules,
                             taxonomy: TaxonomyDep, actor: Actor = ModeratorActor):
    from cheqworld.review import suggestions

    cats = checked_categories(rules, taxonomy, body.categories)
    try:
        async with engine.begin() as conn:
            return await suggestions.confirm(
                conn, rules, event_id, actor, basis=body.basis, note=body.note,
                severity=body.severity, title=body.title, summary=body.summary,
                categories=cats, timing=body.timing)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


class TakeDownIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=2000)


@router.post("/review/suggestions/{event_id}/take-down",
             summary="Take an API suggestion off the map (reason required)")
async def take_down_suggestion(event_id: str, body: TakeDownIn, engine: DB, rules: Rules,
                               actor: Actor = ModeratorActor):
    from cheqworld.review import suggestions

    try:
        async with engine.begin() as conn:
            return await suggestions.take_down(conn, rules, event_id, actor, body.reason)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


class SuggestionUpdateIn(BaseModel):
    title: str | None = Field(None, max_length=200)
    summary: str | None = Field(None, max_length=2000, description="Public words: your own")
    severity: Level | None = None
    categories: list[str] | None = None


@router.post("/review/suggestions/{event_id}/update",
             summary="Update an API suggestion (it stays a suggestion)")
async def update_suggestion(event_id: str, body: SuggestionUpdateIn, engine: DB, rules: Rules,
                            taxonomy: TaxonomyDep, actor: Actor = ModeratorActor):
    """Title, description (your own words; a news item's words are never shown), severity and
    categories (1-4) on the public pin, marked "updated by a moderator"."""
    from cheqworld.review import suggestions

    cats = checked_categories(rules, taxonomy, body.categories)
    try:
        async with engine.begin() as conn:
            return await suggestions.update_suggestion(
                conn, rules, event_id, actor, title=body.title, summary=body.summary,
                severity=body.severity, categories=cats)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


class RejectIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=2000)
    reject_reason: RejectReason | None = Field(
        None, description="Why, for every report of the group (as in a single decision): only "
        "'fake' and 'abusive' cost reward points; 'not_true' = honest mistake (0 points)")


@router.post("/review/unverified/{group_id}/reject", summary="Reject every report of a group")
async def reject_unverified(group_id: str, body: RejectIn, engine: DB, rules: Rules,
                            actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await unverified.reject_group(conn, rules, group_id, actor,
                                                 reason=body.reason,
                                                 reject_reason=body.reject_reason)
    except (service.NotFound, service.Conflict) as exc:
        raise _http(exc) from exc


@router.post("/review/unverified/{group_id}/hide-text",
             summary="Hide the reporter's words from the public (title stays)")
async def hide_text(group_id: str, engine: DB, actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await unverified.set_text_hidden(conn, group_id, actor, True)
    except service.NotFound as exc:
        raise _http(exc) from exc


@router.post("/review/unverified/{group_id}/show-text", summary="Show the reporter's words again")
async def show_text(group_id: str, engine: DB, actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await unverified.set_text_hidden(conn, group_id, actor, False)
    except service.NotFound as exc:
        raise _http(exc) from exc


class UpdateIn(BaseModel):
    text: str = Field(..., min_length=3, max_length=500)
    text_hi: str | None = Field(None, max_length=500)


@router.post("/incidents/{incident_id}/updates", summary="Add a public update to the timeline")
async def public_update(incident_id: str, body: UpdateIn, engine: DB,
                        actor: Actor = ModeratorActor):
    try:
        async with engine.begin() as conn:
            return await service.add_public_update(conn, incident_id, actor, body.text,
                                                   body.text_hi)
    except service.NotFound as exc:
        raise _http(exc) from exc


class DetailsIn(BaseModel):
    severity: Level | None = None
    summary: str | None = Field(None, max_length=2000)
    categories: list[str] | None = Field(None, description="1-4 category ids; the system "
                                         "title follows the leading one, a typed title stays")


@router.post("/incidents/{incident_id}/details", summary="Change severity or public description")
async def incident_details(incident_id: str, body: DetailsIn, engine: DB, rules: Rules,
                           taxonomy: TaxonomyDep, actor: Actor = ModeratorActor):
    cats = checked_categories(rules, taxonomy, body.categories)
    try:
        async with engine.begin() as conn:
            return await service.set_details(conn, incident_id, actor,
                                             severity=body.severity, summary=body.summary,
                                             categories=cats, rules=rules)
    except service.NotFound as exc:
        raise _http(exc) from exc
