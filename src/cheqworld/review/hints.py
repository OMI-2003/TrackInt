"""Moderator hint chips (Omar 26 Nov 2026): what else the backend knows about a community report.

HINTS ONLY. They never verify, publish, reorder or hide anything (a source never verifies by
itself). Computed when the moderator loads the queue, so a warning that arrives after the
report still shows. Rules live in config/alert_rules.yaml (`moderator_hints`) and select feeds
by SOURCE TYPE (config/sources.yaml) and hazard (config/taxonomy.yaml): a new feed or hazard
needs configuration, not code. Moderators see every source (not only the publicly permitted
ones). The sender's identity is never returned, only counts.
"""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select

from cheqworld.config_files import AlertRules, SourceConfig
from cheqworld.core.enums import ReportType
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point
from cheqworld.review.rewards import chip as reporter_chip
from cheqworld.review.rewards import summaries_for_events
from cheqworld.review.senders import sender_summary


async def hints_for_events(conn: Conn, rules: AlertRules, registry: dict[str, SourceConfig],
                           event_ids: list[str], *, demo: bool = False
                           ) -> dict[str, list[dict[str, Any]]]:
    """Hints per community-report event id (feed items get none). `demo`: the reporter tag uses
    the low demo thresholds (REWARD_DEMO_LEVELS)."""
    cfg = rules.moderator_hints
    out: dict[str, list[dict[str, Any]]] = {}
    reports = (await _reports(conn, event_ids))[:cfg.get("max_cards", 100)]  # bounded work
    # Reporter rewards (30 Nov 2026): tag + points of reports sent with a reporter ID.
    reporters = await summaries_for_events(conn, rules, demo, [rep["id"] for rep in reports])
    for rep in reports:
        found: list[dict[str, Any]] = []
        for rule in cfg["rules"]:
            sources = [sid for sid, sc in registry.items()
                       if sc.source_type in rule["source_types"]]
            wanted = rule.get("report_hazards")
            if not sources or rep["point"] is None or (
                    wanted and not set(wanted) & rep["hazards"]):
                continue
            items = await (_area_items if rule["match"] == "area" else _distance_items)(
                conn, rep, rule, sources)
            items = [i for i in items if _hazard_ok(rule, cfg, rep["hazards"], i["hazards"])]
            if items:
                found.append(_hint(rule["code"], rule["text"], items, count=len(items)))
        people = await _people(conn, rep)
        if people >= cfg["several_people"]["min_people"]:
            found.append(_hint("several_people", cfg["several_people"]["text"], [],
                               count=people))
        history = await _sender_history(conn, rep["id"], cfg)
        if history:
            found.append(history)
        if rep["id"] in reporters:
            found.append(reporter_chip(rules, reporters[rep["id"]]))
        out[rep["id"]] = found
    return out


# --------------------------------------------------------------------------------- helpers

def _hint(code: str, text: dict[str, str], items: list[dict], **values: Any) -> dict[str, Any]:
    return {"code": code, "text": text["en"].format(**values),
            "text_hi": text["hi"].format(**values), "count": values.get("count", len(items)),
            "items": [{k: i[k] for k in ("event_id", "title", "distance_km", "at")}
                      for i in items[:5]]}


def _hazard_ok(rule: dict, cfg: dict, report: set[str], feed: set[str]) -> bool:
    want = rule.get("feed_hazards", "related")
    if want != "related":
        return bool(set(want) & feed)
    related = cfg.get("related_hazards") or {}
    return bool(report & feed) or any(set(related.get(f, [])) & report for f in feed)


def _title(text: str) -> str:
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    return line[:90] + ("…" if len(line) > 90 else "")


async def _hazards(conn: Conn, ids: list[str]) -> dict[str, set[str]]:
    c = t.event_categories
    out: dict[str, set[str]] = {i: set() for i in ids}
    if ids:
        for row in await conn.execute(select(c.c.event_id, c.c.label)
                                      .where(c.c.event_id.in_(ids))):
            out[row.event_id].add(row.label)
    return out


async def _reports(conn: Conn, event_ids: list[str]) -> list[dict[str, Any]]:
    if not event_ids:
        return []
    e, r = t.events, t.raw_items
    rows = (await conn.execute(
        select(e.c.id, e.c.is_mock, e.c.extra, e.c.location_district,
               func.ST_X(func.geometry(e.c.location)).label("lon"),
               func.ST_Y(func.geometry(e.c.location)).label("lat"),
               func.coalesce(r.c.event_time, r.c.received_at).label("at"))
        .join(r, r.c.id == e.c.raw_item_id)
        .where(e.c.id.in_(event_ids), e.c.report_type != ReportType.FEED_ITEM.value))).all()
    hazards = await _hazards(conn, [row.id for row in rows])
    order = {eid: i for i, eid in enumerate(event_ids)}
    rows = sorted(rows, key=lambda row: order[row.id])    # same order as the queue
    return [{"id": row.id, "is_mock": row.is_mock, "extra": row.extra or {},
             "district": row.location_district, "at": row.at, "hazards": hazards[row.id],
             "point": None if row.lat is None else geog_point(row.lat, row.lon)}
            for row in rows]


async def _area_items(conn: Conn, rep: dict, rule: dict, sources: list[str]) -> list[dict]:
    """Current official items whose area or affected districts cover the report."""
    e, r, c = t.events, t.raw_items, t.cap_messages
    at: datetime = rep["at"]
    window = timedelta(hours=rule.get("hours", 24))
    covers = func.coalesce(func.ST_Covers(c.c.area, rep["point"]), False).label("covers")
    rows = (await conn.execute(
        select(e.c.id, e.c.text_cleaned, e.c.extra, r.c.received_at, covers)
        .join(r, r.c.id == e.c.raw_item_id)
        .outerjoin(c, c.c.raw_item_id == r.c.id)
        .where(r.c.source_id.in_(sources), e.c.is_mock == rep["is_mock"],
               e.c.report_type == ReportType.FEED_ITEM.value,
               or_(c.c.raw_item_id.is_(None),
                   and_(c.c.superseded_by.is_(None), c.c.withdrawn.is_(False),
                        c.c.msg_type.in_(["Alert", "Update"]))),
               r.c.received_at <= at + window,     # not issued long after the report
               or_(r.c.expires_at > at,
                   and_(r.c.expires_at.is_(None), r.c.received_at >= at - window))))
    ).all()
    hits = []
    for row in rows:
        extra = row.extra or {}
        districts = set(extra.get("affected_districts") or [])
        if row.covers or extra.get("area_scope") == "state" or (
                rep["district"] and rep["district"] in districts):
            hits.append({"id": row.id, "event_id": row.id, "title": _title(row.text_cleaned),
                         "distance_km": 0.0, "at": row.received_at})
    return await _with_hazards(conn, hits)


async def _distance_items(conn: Conn, rep: dict, rule: dict, sources: list[str]) -> list[dict]:
    e, r = t.events, t.raw_items
    at: datetime = rep["at"]
    window = timedelta(hours=rule.get("hours", 24))
    when = func.coalesce(r.c.event_time, r.c.received_at)
    dist = func.ST_Distance(e.c.location, rep["point"]).label("dist")
    q = (select(e.c.id, e.c.text_cleaned, when.label("at"), dist)
         .join(r, r.c.id == e.c.raw_item_id)
         .where(r.c.source_id.in_(sources), e.c.is_mock == rep["is_mock"],
                e.c.report_type == ReportType.FEED_ITEM.value, e.c.location.is_not(None),
                func.ST_DWithin(e.c.location, rep["point"], rule["radius_km"] * 1000),
                when.between(at - window, at + window))
         .order_by(dist).limit(20))
    if rule.get("min_magnitude") is not None:
        mag = r.c.extra["magnitude"].as_float()
        q = q.where(mag >= rule["min_magnitude"])
    hits = [{"id": row.id, "event_id": row.id, "title": _title(row.text_cleaned),
             "distance_km": round(row.dist / 1000, 1), "at": row.at}
            for row in await conn.execute(q)]
    return await _with_hazards(conn, hits)


async def _with_hazards(conn: Conn, items: list[dict]) -> list[dict]:
    hazards = await _hazards(conn, [i["id"] for i in items])
    return [{**i, "hazards": hazards[i["id"]]} for i in items]


async def _people(conn: Conn, rep: dict) -> int:
    """Different senders: this report, the earlier reports it links to, and the later reports
    that link back to it ("possibly the same event" links only point to earlier reports)."""
    links = rep["extra"].get("possible_same_events") or []
    e, rs = t.events, t.report_senders
    later = list((await conn.execute(select(e.c.id).where(
        e.c.extra["possible_same_events"].op("@>")(
            func.jsonb_build_array(func.jsonb_build_object("event_id", rep["id"])))))).scalars())
    ids = [rep["id"], *later, *[link["event_id"] for link in links if link.get("event_id")]]
    return int((await conn.execute(
        select(func.count(func.distinct(rs.c.sender_hash)))
        .select_from(e.join(rs, rs.c.raw_item_id == e.c.raw_item_id))
        .where(e.c.id.in_(ids)))).scalar_one())


async def _sender_history(conn: Conn, event_id: str, cfg: dict) -> dict[str, Any] | None:
    days = cfg.get("sender_history_days", 30)
    summary = await sender_summary(conn, event_id, days=days)
    if not summary or summary["reports"] < 2:      # nothing earlier than this report
        return None
    decided = summary["confirmed"] + sum(summary["rejected"].values())
    if not decided:                                 # earlier reports still waiting: no help
        return None
    # Only fake / abusive count against a sender (as in the report filter); duplicates, old or
    # outside-the-area reports are honest mistakes.
    fake = summary["rejected"]["fake"] + summary["rejected"]["abusive"]
    hint = _hint("sender_history", cfg["sender_history"]["text"], [], count=summary["reports"],
                 days=days, confirmed=summary["confirmed"], fake=fake)
    return {**hint, "confirmed": summary["confirmed"], "fake": fake}
