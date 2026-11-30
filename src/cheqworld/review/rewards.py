"""Reporter rewards (Omar 30 Nov 2026): points and tags for reporters, from moderator decisions.

HINTS ONLY. Points and tags never verify, publish, hide, reorder or refuse anything by themselves
(Needs me now may add a few points to a card through `hint_points`), and the public never sees
them. A reporter is known only by a keyed hash of the random ID the app sends (intake.py); no
answer here contains the ID or the hash.

Points are worked out from the stored decisions every time, so a reopened or changed decision
changes them at once. Rules and texts: config/alert_rules.yaml (`rewards`).
"""

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from cheqworld.config_files import AlertRules
from cheqworld.core.enums import ReportType
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.review.senders import REJECT_REASONS

CONFIRMED = ("create_incident", "link_to_incident")


async def summaries_for_events(conn: Conn, rules: AlertRules, demo: bool,
                               event_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Reporter summary per event id; events without a reporter ID are left out."""
    who = await _reporters_of(conn, event_ids)
    done: dict[str, dict[str, Any]] = {}
    for reporter in set(who.values()):
        done[reporter] = (await _work_out(conn, rules, demo, reporter))["summary"]
    return {eid: done[reporter] for eid, reporter in who.items()}


async def reporter_profile(conn: Conn, rules: AlertRules, demo: bool,
                           event_id: str) -> dict[str, Any] | None:
    """Summary + the latest reports with decision and points; None without a reporter ID."""
    reporter = (await _reporters_of(conn, [event_id])).get(event_id)
    if reporter is None:
        return None
    found = await _work_out(conn, rules, demo, reporter)
    return {**found["summary"], "reports": found["reports"]}


def tag_for(s: dict[str, Any], tags: dict[str, dict[str, Any]]) -> str | None:
    """watch -> new -> trusted -> reliable; None when no tag matches."""
    pct = s["correct_pct"]
    watch, new, trusted, reliable = tags["watch"], tags["new"], tags["trusted"], tags["reliable"]
    if s["recent_fake"] or (pct is not None and pct < watch["below_correct_pct"]):
        return "watch"
    if s["decided"] < new["below_decided"]:
        return "new"
    if (s["confirmed"] >= trusted["min_confirmed"] and (pct or 0) >= trusted["min_correct_pct"]
            and len(s["hazards"]) >= trusted["min_hazards"]
            and s["active_days"] >= trusted["min_active_days"]):
        return "trusted"
    if s["confirmed"] >= reliable["min_confirmed"] and (pct or 0) >= reliable["min_correct_pct"]:
        return "reliable"
    return None


def chip(rules: AlertRules, s: dict[str, Any]) -> dict[str, Any]:
    """The moderator hint chip (same shape as review/hints.py hints)."""
    texts = rules.rewards["texts"]
    name = texts["tags"][s["tag"] or "none"]
    line = texts["chip"] if s["judged"] else texts["chip_undecided"]
    values = {"points": s["points"], "correct": s["correct"], "judged": s["judged"]}
    return {"code": f"reporter_{s['tag']}" if s["tag"] else "reporter",
            "text": line["en"].format(tag=name["en"], **values),
            "text_hi": line["hi"].format(tag=name["hi"], **values),
            "count": s["points"], "items": [], "tag": s["tag"], **values,
            "confirmed": s["confirmed"]}


# --------------------------------------------------------------------------------- helpers

async def _reporters_of(conn: Conn, event_ids: list[str]) -> dict[str, str]:
    if not event_ids:
        return {}
    e, rr = t.events, t.report_reporters
    rows = await conn.execute(select(e.c.id, rr.c.reporter_hash)
                              .join(rr, rr.c.raw_item_id == e.c.raw_item_id)
                              .where(e.c.id.in_(event_ids)))
    return {row.id: row.reporter_hash for row in rows}


async def _work_out(conn: Conn, rules: AlertRules, demo: bool, reporter: str) -> dict[str, Any]:
    cfg = rules.rewards
    pts = cfg["points"]
    e, r, rr, rp = t.events, t.raw_items, t.report_reporters, t.reporters
    seen = (await conn.execute(select(rp.c.first_seen_at, rp.c.last_seen_at)
                               .where(rp.c.reporter_hash == reporter))).one()
    sent = (await conn.execute(select(func.count()).select_from(rr)
                               .where(rr.c.reporter_hash == reporter))).scalar_one()
    mine = (await conn.execute(
        select(e.c.id, e.c.report_type, e.c.text_cleaned, e.c.review_decision, e.c.reject_reason,
               e.c.review_decided_at, r.c.received_at)
        .join(r, r.c.id == e.c.raw_item_id).join(rr, rr.c.raw_item_id == r.c.id)
        .where(rr.c.reporter_hash == reporter)
        .order_by(r.c.received_at, e.c.id))).all()

    # Confirmed incidents: the reporter's report supports it and it is not retracted.
    support = await _supported_incidents(conn, [m.id for m in mine if
                                                m.review_decision in CONFIRMED])
    earliest = await _earliest_community_report(conn, list(support))
    by_event = {m.id: m for m in mine}
    event_points: dict[str, int] = defaultdict(int)
    first_reports = proof = 0
    hazards: set[str] = set()
    for incident, info in support.items():
        events = sorted(info["events"], key=lambda eid: (by_event[eid].received_at, eid))
        first = by_event[events[0]]
        got = pts["confirmed"]
        if first.received_at <= earliest[incident]:
            got += pts["first_reporter"]
            first_reports += 1
        if any(by_event[eid].report_type in cfg["proof_report_types"] for eid in events):
            got += pts["proof"]
            proof += 1
        event_points[first.id] += got
        hazards.update(info["categories"])

    rejected = dict.fromkeys(REJECT_REASONS, 0) | {"no_reason": 0}
    now = utcnow()
    tags = cfg["demo_tags"] if demo else cfg["tags"]
    recent_since = now - timedelta(days=tags["watch"]["recent_days"])
    recent_fake = False
    for m in mine:
        if m.review_decision != "reject":
            continue
        rejected[m.reject_reason or "no_reason"] += 1
        if m.reject_reason in pts["rejected"]:
            event_points[m.id] += pts["rejected"][m.reject_reason]
            recent_fake = recent_fake or (m.review_decided_at or now) >= recent_since

    confirmed = len(support)
    fake = sum(rejected[k] for k in pts["rejected"])
    judged = confirmed + fake
    s: dict[str, Any] = {
        "points": sum(event_points.values()), "confirmed": confirmed,
        "first_reports": first_reports, "proof": proof, "rejected": rejected, "fake": fake,
        "decided": confirmed + sum(rejected.values()), "correct": confirmed, "judged": judged,
        "correct_pct": round(100 * confirmed / judged) if judged else None,
        "hazards": sorted(hazards), "reports_sent": sent,
        "first_seen_at": seen.first_seen_at, "last_seen_at": seen.last_seen_at,
        "active_days": _days(now, seen.first_seen_at), "recent_fake": recent_fake}
    s["tag"] = tag_for(s, tags)
    reports = [{"event_id": m.id, "received_at": m.received_at, "title": _title(m.text_cleaned),
                "report_type": m.report_type, "decision": m.review_decision,
                "reject_reason": m.reject_reason,
                "incident_id": next((i for i, info in support.items()
                                     if m.id in info["events"]), None),
                "points": event_points.get(m.id, 0)}
               for m in reversed(mine)][:cfg.get("profile_reports", 50)]
    return {"summary": s, "reports": reports}


async def _supported_incidents(conn: Conn, event_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not event_ids:
        return {}
    ev, i = t.incident_evidence, t.incidents
    rows = await conn.execute(
        select(ev.c.incident_id, ev.c.event_id, i.c.categories)
        .join(i, i.c.id == ev.c.incident_id)
        .where(ev.c.event_id.in_(event_ids), ev.c.stance == "supports",
               i.c.state != "retracted"))
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        info = out.setdefault(row.incident_id, {"events": [], "categories": set()})
        info["events"].append(row.event_id)
        info["categories"].update(row.categories or [])
    return out


async def _earliest_community_report(conn: Conn, incident_ids: list[str]
                                     ) -> dict[str, datetime]:
    if not incident_ids:
        return {}
    ev, e, r = t.incident_evidence, t.events, t.raw_items
    rows = await conn.execute(
        select(ev.c.incident_id, func.min(r.c.received_at).label("at"))
        .join(e, e.c.id == ev.c.event_id).join(r, r.c.id == e.c.raw_item_id)
        .where(ev.c.incident_id.in_(incident_ids), ev.c.stance == "supports",
               e.c.report_type != ReportType.FEED_ITEM.value)
        .group_by(ev.c.incident_id))
    return {row.incident_id: row.at for row in rows}


def _days(now: datetime, since: datetime | None) -> int:
    return max(0, (now - since).days) if since else 0


def _title(text: str | None) -> str:
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    return line[:90] + ("…" if len(line) > 90 else "")
