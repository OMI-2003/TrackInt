"""Repository: converts the Pydantic domain records to/from relational rows.

All functions take an open `AsyncConnection`; callers own the transaction
(`async with engine.begin() as conn:`), so multi-step operations are atomic.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import Select, desc, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.schemas.common import GeoPoint, Signal, SourceRef, Timestamps, new_id
from cheqworld.schemas.records import (
    AuditEntry,
    CategorySuggestion,
    DuplicateInfo,
    EvaluationExample,
    Event,
    EventText,
    EvidenceLink,
    ExtractionResult,
    Facility,
    Incident,
    JobRecord,
    LocationInfo,
    MediaRef,
    NotificationRecord,
    Place,
    PlaceCandidate,
    ProcessingInfo,
    QualityAssessment,
    RawItem,
    ReviewState,
    ReviewTask,
    StateChange,
    TimingResult,
)

TIMESTAMP_FIELDS = ("received_at", "retrieved_at", "published_at", "event_time",
                    "event_time_end", "effective_at", "onset_at", "expires_at")


# ------------------------------------------------------------------ helpers

def _point(value: Any) -> GeoPoint | None:
    return GeoPoint.model_validate(value) if value else None


def _point_dump(point: GeoPoint | None) -> dict | None:
    return point.model_dump() if point else None


def source_cols(src: SourceRef, prefix: str = "source") -> dict[str, Any]:
    return {f"{prefix}_id": src.id, f"{prefix}_name": src.name, f"{prefix}_type": src.type,
            f"{prefix}_attribution": src.attribution, f"{prefix}_url": src.url,
            f"{prefix}_licence": src.licence}


def source_from(row: Any, prefix: str = "source") -> SourceRef:
    return SourceRef(id=row[f"{prefix}_id"], name=row[f"{prefix}_name"],
                     type=row[f"{prefix}_type"], attribution=row[f"{prefix}_attribution"],
                     url=row[f"{prefix}_url"], licence=row[f"{prefix}_licence"])


# ------------------------------------------------------------------ raw items + media

async def insert_raw_item(conn: Conn, raw: RawItem) -> None:
    await conn.execute(insert(t.raw_items).values(
        id=raw.id,
        **source_cols(raw.source),
        report_type=raw.report_type,
        external_id=raw.external_id,
        original_text=raw.original_text,
        original_url=raw.original_url,
        submitted_location=_point_dump(raw.submitted_location),
        location_accuracy_m=raw.location_accuracy_m,
        place_text=raw.place_text,
        **{f: getattr(raw.timestamps, f) for f in TIMESTAMP_FIELDS},
        reporter_timing_hint=raw.reporter_timing_hint,
        language_hint=raw.language_hint,
        raw_payload=raw.raw_payload,
        content_hash=raw.content_hash,
        is_mock=raw.is_mock,
        extra=raw.extra,
    ))
    if raw.media:
        await conn.execute(insert(t.media_files), [
            {
                "id": new_id(), "raw_item_id": raw.id, "position": i, "kind": m.kind,
                "stored_path": m.stored_path, "sha256": m.sha256, "size_bytes": m.size_bytes,
                "content_type": m.content_type, "original_filename": m.original_filename,
                "extraction_status": m.extraction.status if m.extraction else None,
                "extraction_method": m.extraction.method if m.extraction else None,
                "extraction_text": m.extraction.text if m.extraction else None,
                "extraction_confidence": m.extraction.confidence if m.extraction else None,
                "extraction_message": m.extraction.message if m.extraction else None,
            }
            for i, m in enumerate(raw.media)
        ])


async def raw_item_exists(conn: Conn, source_id: str, external_id: str, is_mock: bool) -> bool:
    q = select(t.raw_items.c.id).where(t.raw_items.c.source_id == source_id,
                                        t.raw_items.c.external_id == external_id,
                                        t.raw_items.c.is_mock.is_(is_mock)).limit(1)
    return (await conn.execute(q)).first() is not None


async def raw_exists_with_hash(conn: Conn, content_hash: str, is_mock: bool) -> bool:
    q = select(t.raw_items.c.id).where(t.raw_items.c.content_hash == content_hash,
                                        t.raw_items.c.is_mock.is_(is_mock)).limit(1)
    return (await conn.execute(q)).first() is not None


async def _media_for(conn: Conn, raw_ids: Iterable[str]) -> dict[str, list[MediaRef]]:
    ids = list(set(raw_ids))
    out: dict[str, list[MediaRef]] = defaultdict(list)
    if not ids:
        return out
    q = select(t.media_files).where(t.media_files.c.raw_item_id.in_(ids)) \
        .order_by(t.media_files.c.raw_item_id, t.media_files.c.position)
    for r in (await conn.execute(q)).mappings():
        extraction = None
        if r["extraction_status"]:
            extraction = ExtractionResult(status=r["extraction_status"],
                                          method=r["extraction_method"],
                                          text=r["extraction_text"],
                                          confidence=r["extraction_confidence"],
                                          message=r["extraction_message"])
        out[r["raw_item_id"]].append(MediaRef(
            kind=r["kind"], stored_path=r["stored_path"], sha256=r["sha256"],
            size_bytes=r["size_bytes"], content_type=r["content_type"],
            original_filename=r["original_filename"], extraction=extraction))
    return out


def _raw_from_row(r: Any, media: list[MediaRef], prefix: str = "") -> RawItem:
    def g(key: str) -> Any:
        return r[prefix + key]

    return RawItem(
        id=g("id"),
        source=SourceRef(id=g("source_id"), name=g("source_name"), type=g("source_type"),
                         attribution=g("source_attribution"), url=g("source_url"),
                         licence=g("source_licence")),
        report_type=g("report_type"),
        external_id=g("external_id"),
        original_text=g("original_text"),
        original_url=g("original_url"),
        media=media,
        submitted_location=_point(g("submitted_location")),
        location_accuracy_m=g("location_accuracy_m"),
        place_text=g("place_text"),
        timestamps=Timestamps(**{f: g(f) for f in TIMESTAMP_FIELDS}),
        reporter_timing_hint=g("reporter_timing_hint"),
        language_hint=g("language_hint"),
        raw_payload=g("raw_payload"),
        content_hash=g("content_hash"),
        is_mock=g("is_mock"),
        extra=g("extra") or {},
    )


async def save_media_extraction(conn: Conn, raw: RawItem) -> None:
    """Store derived extraction results on a report's files (the files and their metadata stay
    unchanged; only the extraction_* columns are filled in)."""
    for position, m in enumerate(raw.media):
        if m.extraction is None:
            continue
        await conn.execute(
            update(t.media_files)
            .where(t.media_files.c.raw_item_id == raw.id, t.media_files.c.position == position)
            .values(extraction_status=m.extraction.status, extraction_method=m.extraction.method,
                    extraction_text=m.extraction.text,
                    extraction_confidence=m.extraction.confidence,
                    extraction_message=m.extraction.message))


async def event_id_for_raw_item(conn: Conn, raw_id: str) -> str | None:
    q = select(t.events.c.id).where(t.events.c.raw_item_id == raw_id)
    return (await conn.execute(q)).scalar_one_or_none()


async def get_raw_item(conn: Conn, raw_id: str) -> RawItem | None:
    r = (await conn.execute(select(t.raw_items).where(t.raw_items.c.id == raw_id))).mappings() \
        .first()
    if r is None:
        return None
    return _raw_from_row(r, (await _media_for(conn, [raw_id])).get(raw_id, []))


# ------------------------------------------------------------------ events

async def insert_event(conn: Conn, ev: Event) -> None:
    await conn.execute(insert(t.events).values(
        id=ev.id,
        raw_item_id=ev.raw_item_id,
        report_type=ev.report_type,
        is_mock=ev.is_mock,
        text_cleaned=ev.text.cleaned,
        analysis_text=ev.text.analysis_text,
        script=ev.text.script,
        language_code=ev.text.language.get("code"),
        language_method=ev.text.language.get("method"),
        language_confidence=ev.text.language.get("confidence"),
        language_note=ev.text.language.get("note"),
        location=_point_dump(ev.location.point),
        location_accuracy_m=ev.location.accuracy_m,
        location_method=ev.location.method,
        location_quality=ev.location.quality,
        location_place_text=ev.location.place_text,
        area_description=ev.location.area_description,
        location_district=ev.location.district,
        location_border_check=ev.location.border_check,
        timing_classification=ev.timing.classification,
        timing_confidence=ev.timing.confidence,
        timing_reasons=ev.timing.reasons,
        content_hash=ev.content_hash,
        duplicate_of=ev.duplicate.duplicate_of,
        duplicate_method=ev.duplicate.method,
        duplicate_similarity=ev.duplicate.similarity,
        duplicate_independent=ev.duplicate.independent,
        high_impact=ev.quality.high_impact,
        review_required=ev.review.required,
        review_reasons=ev.review.reasons,
        review_priority=ev.review.priority,
        review_decision=ev.review.decision,
        review_decided_by=ev.review.decided_by,
        review_decided_at=ev.review.decided_at,
        incident_id=ev.incident_id,
        pipeline_version=ev.processing.pipeline_version,
        taxonomy_version=ev.processing.taxonomy_version,
        model_versions=ev.processing.model_versions,
        processed_at=ev.processing.processed_at,
        extra=ev.extra,
    ))
    if ev.categories:
        await conn.execute(insert(t.event_categories), [
            {"event_id": ev.id, "position": i, "label": c.label, "group_name": c.group,
             "score": c.score, "method": c.method, "model_version": c.model_version,
             "matched_terms": c.matched_terms}
            for i, c in enumerate(ev.categories)
        ])
    if ev.quality.signals:
        await conn.execute(insert(t.event_signals), [
            {"event_id": ev.id, "position": i, "code": s.code, "severity": s.severity,
             "message": s.message}
            for i, s in enumerate(ev.quality.signals)
        ])
    if ev.location.candidates:
        await conn.execute(insert(t.event_place_candidates), [
            {"event_id": ev.id, "position": i, "place_id": c.place_id}
            for i, c in enumerate(ev.location.candidates)
        ])


def events_select() -> Select:
    """Events joined with their raw item (source, timestamps) and latest review task id."""
    task_id = (select(t.review_tasks.c.id)
               .where(t.review_tasks.c.event_id == t.events.c.id)
               .order_by(desc(t.review_tasks.c.created_at)).limit(1)
               .scalar_subquery().label("task_id"))
    return (select(t.events, *[c.label(f"raw_{c.name}") for c in t.raw_items.c], task_id)
            .join(t.raw_items, t.raw_items.c.id == t.events.c.raw_item_id))


async def load_events(conn: Conn, query: Select) -> list[Event]:
    rows = (await conn.execute(query)).mappings().all()
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    cats: dict[str, list[CategorySuggestion]] = defaultdict(list)
    q = select(t.event_categories).where(t.event_categories.c.event_id.in_(ids)) \
        .order_by(t.event_categories.c.event_id, t.event_categories.c.position)
    for c in (await conn.execute(q)).mappings():
        cats[c["event_id"]].append(CategorySuggestion(
            label=c["label"], group=c["group_name"], score=c["score"], method=c["method"],
            model_version=c["model_version"], matched_terms=list(c["matched_terms"])))
    sigs: dict[str, list[Signal]] = defaultdict(list)
    q = select(t.event_signals).where(t.event_signals.c.event_id.in_(ids)) \
        .order_by(t.event_signals.c.event_id, t.event_signals.c.position)
    for s in (await conn.execute(q)).mappings():
        sigs[s["event_id"]].append(Signal(code=s["code"], severity=s["severity"],
                                          message=s["message"]))
    cands: dict[str, list[PlaceCandidate]] = defaultdict(list)
    q = (select(t.event_place_candidates.c.event_id, t.places.c.id, t.places.c.name,
                t.places.c.location, t.places.c.district)
         .join(t.places, t.places.c.id == t.event_place_candidates.c.place_id)
         .where(t.event_place_candidates.c.event_id.in_(ids))
         .order_by(t.event_place_candidates.c.event_id, t.event_place_candidates.c.position))
    for p in (await conn.execute(q)).mappings():
        cands[p["event_id"]].append(PlaceCandidate(place_id=p["id"], name=p["name"],
                                                   point=_point(p["location"]),
                                                   district=p["district"]))
    media = await _media_for(conn, [r["raw_item_id"] for r in rows])

    events = []
    for r in rows:
        raw = _raw_from_row(r, media.get(r["raw_item_id"], []), prefix="raw_")
        events.append(Event(
            id=r["id"],
            raw_item_id=r["raw_item_id"],
            source=raw.source,
            report_type=r["report_type"],
            external_id=raw.external_id,
            original_url=raw.original_url,
            is_mock=r["is_mock"],
            text=EventText(original=raw.original_text, cleaned=r["text_cleaned"],
                           analysis_text=r["analysis_text"], script=r["script"],
                           language={"code": r["language_code"], "method": r["language_method"],
                                     "confidence": r["language_confidence"],
                                     "note": r["language_note"]}),
            timestamps=raw.timestamps,
            location=LocationInfo(point=_point(r["location"]),
                                  accuracy_m=r["location_accuracy_m"],
                                  method=r["location_method"], quality=r["location_quality"],
                                  place_text=r["location_place_text"],
                                  area_description=r["area_description"],
                                  candidates=cands.get(r["id"], []),
                                  district=r["location_district"],
                                  border_check=r["location_border_check"]),
            timing=TimingResult(classification=r["timing_classification"],
                                confidence=r["timing_confidence"],
                                reasons=list(r["timing_reasons"])),
            categories=cats.get(r["id"], []),
            content_hash=r["content_hash"],
            duplicate=DuplicateInfo(duplicate_of=r["duplicate_of"], method=r["duplicate_method"],
                                    similarity=r["duplicate_similarity"],
                                    independent=r["duplicate_independent"]),
            quality=QualityAssessment(signals=sigs.get(r["id"], []),
                                      high_impact=r["high_impact"]),
            review=ReviewState(required=r["review_required"], reasons=list(r["review_reasons"]),
                               priority=r["review_priority"], task_id=r["task_id"],
                               decision=r["review_decision"],
                               decided_by=r["review_decided_by"],
                               decided_at=r["review_decided_at"]),
            media=raw.media,
            incident_id=r["incident_id"],
            processing=ProcessingInfo(pipeline_version=r["pipeline_version"],
                                      taxonomy_version=r["taxonomy_version"],
                                      model_versions=r["model_versions"] or {},
                                      processed_at=r["processed_at"]),
            extra=r["extra"] or {},
        ))
    return events


async def get_event(conn: Conn, event_id: str) -> Event | None:
    found = await load_events(conn, events_select().where(t.events.c.id == event_id))
    return found[0] if found else None


# ------------------------------------------------------------------ review tasks

async def insert_review_task(conn: Conn, task: ReviewTask) -> None:
    await conn.execute(insert(t.review_tasks).values(**task.model_dump()))


def task_from(r: Any) -> ReviewTask:
    return ReviewTask.model_validate({**r, "reasons": list(r["reasons"])})


def review_task_query(task_id: str, lock: bool = False) -> Select:
    """`lock=True` adds FOR UPDATE: the row stays locked until the transaction ends, so a
    concurrent moderator action on the same task waits and then sees the committed result."""
    q = select(t.review_tasks).where(t.review_tasks.c.id == task_id)
    return q.with_for_update() if lock else q


async def get_review_task(conn: Conn, task_id: str, *, lock: bool = False) -> ReviewTask | None:
    r = (await conn.execute(review_task_query(task_id, lock))).mappings().first()
    return task_from(r) if r else None


# ------------------------------------------------------------------ incidents

async def insert_incident(conn: Conn, inc: Incident) -> None:
    data = inc.model_dump(exclude={"evidence", "history"})
    data["location"] = _point_dump(inc.location)
    await conn.execute(insert(t.incidents).values(**data))
    for link in inc.evidence:
        await insert_evidence(conn, inc.id, link)
    for change in inc.history:
        await insert_state_change(conn, inc.id, change)


async def insert_evidence(conn: Conn, incident_id: str, link: EvidenceLink) -> None:
    await conn.execute(insert(t.incident_evidence).values(
        id=new_id(), incident_id=incident_id, **link.model_dump()))


async def insert_state_change(conn: Conn, incident_id: str, change: StateChange) -> None:
    await conn.execute(insert(t.incident_state_changes).values(
        id=new_id(), incident_id=incident_id, **change.model_dump()))


async def load_incidents(conn: Conn, query: Select) -> list[Incident]:
    rows = (await conn.execute(query)).mappings().all()
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    evidence: dict[str, list[EvidenceLink]] = defaultdict(list)
    q = select(t.incident_evidence).where(t.incident_evidence.c.incident_id.in_(ids)) \
        .order_by(t.incident_evidence.c.added_at)
    for e in (await conn.execute(q)).mappings():
        evidence[e["incident_id"]].append(EvidenceLink.model_validate(dict(e)))
    history: dict[str, list[StateChange]] = defaultdict(list)
    q = select(t.incident_state_changes) \
        .where(t.incident_state_changes.c.incident_id.in_(ids)) \
        .order_by(t.incident_state_changes.c.at, t.incident_state_changes.c.id)
    for h in (await conn.execute(q)).mappings():
        history[h["incident_id"]].append(StateChange.model_validate(dict(h)))
    return [
        Incident.model_validate({**r, "categories": list(r["categories"]),
                                 "location": _point(r["location"]),
                                 "evidence": evidence.get(r["id"], []),
                                 "history": _ordered_history(history.get(r["id"], []))})
        for r in rows
    ]


def _ordered_history(changes: list[StateChange]) -> list[StateChange]:
    # Same-timestamp changes (e.g. candidate -> preliminary on creation) keep causal order.
    return sorted(changes, key=lambda c: (c.at, c.from_state is not None))


def incident_query(incident_id: str, lock: bool = False) -> Select:
    """`lock=True` adds FOR UPDATE on the incident row (see review_task_query)."""
    q = select(t.incidents).where(t.incidents.c.id == incident_id)
    return q.with_for_update() if lock else q


async def get_incident(conn: Conn, incident_id: str, *, lock: bool = False) -> Incident | None:
    found = await load_incidents(conn, incident_query(incident_id, lock))
    return found[0] if found else None


async def update_incident(conn: Conn, incident_id: str, **values: Any) -> None:
    await conn.execute(update(t.incidents).where(t.incidents.c.id == incident_id).values(**values))


# ------------------------------------------------------------------ audit / jobs / misc

async def insert_audit(conn: Conn, entry: AuditEntry) -> None:
    await conn.execute(insert(t.audit_log).values(**entry.model_dump()))


async def insert_job(conn: Conn, job: JobRecord) -> None:
    await conn.execute(insert(t.jobs).values(**job.model_dump()))


async def insert_notification(conn: Conn, rec: NotificationRecord) -> None:
    await conn.execute(insert(t.notifications).values(**rec.model_dump()))


async def insert_evaluation_example(conn: Conn, ex: EvaluationExample) -> None:
    await conn.execute(insert(t.evaluation_examples).values(**ex.model_dump()))


async def upsert_source_runtime(conn: Conn, source_id: str, **values: Any) -> None:
    stmt = pg_insert(t.sources).values(id=source_id, **values)
    await conn.execute(stmt.on_conflict_do_update(index_elements=[t.sources.c.id], set_=values))


async def source_runtime(conn: Conn, source_id: str) -> dict[str, Any]:
    r = (await conn.execute(select(t.sources).where(t.sources.c.id == source_id))) \
        .mappings().first()
    return dict(r) if r else {}


async def all_source_runtime(conn: Conn) -> dict[str, dict[str, Any]]:
    return {r["id"]: dict(r) for r in (await conn.execute(select(t.sources))).mappings()}


# ------------------------------------------------------------------ facilities / places

def facility_row(f: Facility) -> dict[str, Any]:
    data = f.model_dump(exclude={"source"})
    data["location"] = _point_dump(f.location)
    return {**data, **source_cols(f.source)}


def facility_from(r: Any) -> Facility:
    data = {k: v for k, v in dict(r).items() if not k.startswith("source_")
            or k == "source_retrieved_at"}
    data["source"] = source_from(r)
    data["verified_attributes"] = list(r["verified_attributes"])
    return Facility.model_validate(data)


def place_row(p: Place) -> dict[str, Any]:
    data = p.model_dump(exclude={"source"})
    data["location"] = _point_dump(p.location)
    return {**data, **source_cols(p.source)}


async def upsert_facilities(conn: Conn, items: Sequence[Facility]) -> None:
    for f in items:
        row = facility_row(f)
        stmt = pg_insert(t.facilities).values(**row)
        await conn.execute(stmt.on_conflict_do_update(
            index_elements=[t.facilities.c.facility_key],
            set_={k: v for k, v in row.items() if k not in {"id", "facility_key"}}))


async def upsert_places(conn: Conn, items: Sequence[Place]) -> None:
    for p in items:
        row = place_row(p)
        stmt = pg_insert(t.places).values(**row)
        await conn.execute(stmt.on_conflict_do_update(
            index_elements=[t.places.c.place_key],
            set_={k: v for k, v in row.items() if k not in {"id", "place_key"}}))
