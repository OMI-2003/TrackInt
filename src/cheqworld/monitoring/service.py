"""Live health snapshot: numbers + plain-English warnings (spec P0 "inference and cost
monitoring - basic"). Read-only; everything comes from tables the system already fills.

A disaster-alert service must never fail silently: "no alerts" has to mean "nothing reported",
not "the worker stopped" or "the official feed went quiet". The warnings say so in words.
"""

import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import and_, func, select

from cheqworld.config import Settings
from cheqworld.config_files import SourceConfig, load_alert_rules
from cheqworld.db import Conn, mock_clause
from cheqworld.db import tables as t
from cheqworld.jobs.queue import queue_stats
from cheqworld.sources.service import source_statuses

WINDOWS = {"1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7)}
OPEN = ("pending", "in_review", "needs_info")
# Review backlog that should warn (Omar 18 Nov, B): people's reports and official warnings.
# News and satellite items are counted separately, without a warning.
IMPORTANT_SOURCES = ("user_report", "official_agency")
BACKGROUND_NAMES = {"publisher": "news", "unverified_social": "news", "satellite": "satellite",
                    "recognized_org": "other"}
FEED_NAMES = {"sachet": "Official warnings (SACHET)", "nasa_firms": "Satellite fires (NASA)",
              "usgs_earthquakes": "Earthquakes (USGS)", "gdelt": "News (GDELT)",
              "emsc_earthquakes": "Earthquakes (EMSC)", "gdacs": "Disaster alerts (GDACS)",
              "open_meteo_forecast": "Weather forecast (Open-Meteo)",
              "open_meteo_flood": "River forecast (GloFAS)",
              "imd_district_warning": "Official warnings (IMD districts)"}


def _mins(delta: timedelta) -> int:
    return int(delta.total_seconds() // 60)


async def snapshot(conn: Conn, settings: Settings, registry: dict[str, SourceConfig],
                   window: str, now: datetime) -> dict[str, Any]:
    since = now - WINDOWS[window]
    out = {"window": window, "generated_at": now, "mock_included": settings.mock_mode,
           "reports": await _reports(conn, settings, since, now),
           "processing": await _processing(conn, since),
           "feeds": await _feeds(conn, settings, registry, since, now),
           "models": await _models(conn, settings, since),
           "push": await _push(conn, settings, since),
           "fast_alerts": await _fast_alerts(conn, settings, since),
           "reviews": await _reviews(conn, settings, since),
           "category_accuracy": await _category_accuracy(conn, settings)}
    out["warnings"] = await _warnings(conn, settings, out, now)
    return out


async def _reports(conn, settings, since, now) -> dict:
    r, rt = t.raw_items, t.review_tasks
    rows = await conn.execute(
        select(r.c.report_type, func.count()).where(
            r.c.source_type == "user_report", r.c.received_at >= since,
            mock_clause(r.c.is_mock, settings.mock_mode)).group_by(r.c.report_type))
    by_type = {k: n for k, n in rows}
    e = t.events
    rows = await conn.execute(
        select(r.c.source_type, func.count(), func.min(rt.c.created_at))
        .select_from(rt.join(e, e.c.id == rt.c.event_id).join(r, r.c.id == e.c.raw_item_id))
        .where(rt.c.status.in_(OPEN), mock_clause(rt.c.is_mock, settings.mock_mode))
        .group_by(r.c.source_type))
    waiting, oldest, background = 0, None, {}
    for source_type, n, first in rows:
        if source_type in IMPORTANT_SOURCES:
            waiting += n
            oldest = first if oldest is None or first < oldest else oldest
        else:
            name = BACKGROUND_NAMES.get(source_type, "other")
            background[name] = background.get(name, 0) + n
    return {"total": sum(by_type.values()), "by_type": by_type, "waiting_review": waiting,
            "oldest_waiting_min": _mins(now - oldest) if oldest else None,
            "background_waiting": background}


async def _processing(conn, since) -> dict:
    q = t.work_queue
    took = func.extract("epoch", q.c.finished_at - q.c.created_at)
    done, avg_s, slowest = (await conn.execute(select(func.count(), func.avg(took),
                                                      func.max(took)).where(
        q.c.kind == "process_report", q.c.status == "succeeded",
        q.c.finished_at >= since))).one()
    # Feed polls are left out (Omar 18 Nov, A): the feeds table already shows their failures.
    counts = {s: n for s, n in await conn.execute(
        select(q.c.status, func.count()).where(
            q.c.kind != "poll_source",
            (q.c.status == "queued") | (q.c.updated_at >= since)).group_by(q.c.status))}
    return {"done": done, "avg_s": round(float(avg_s), 1) if avg_s is not None else None,
            "slowest_s": round(float(slowest), 1) if slowest is not None else None,
            "queued": counts.get("queued", 0), "failed": counts.get("failed", 0),
            "dead": counts.get("dead", 0)}


async def _feeds(conn, settings, registry, since, now) -> list[dict]:
    j = t.jobs
    failures = {name: n for name, n in await conn.execute(
        select(j.c.name, func.count()).where(j.c.status == "failed", j.c.started_at >= since)
        .group_by(j.c.name))}
    out = []
    for s in await source_statuses(conn, settings, registry):
        if s["id"] not in settings.enabled_source_ids:
            continue
        out.append({"id": s["id"], "name": FEED_NAMES.get(s["id"], s["name"]),
                    "state": str(s["state"]), "freshness": str(s["freshness"]),
                    "last_success_at": s["last_success_at"],
                    "failures": failures.get(f"connector:{s['id']}", 0)})
    return out


async def _models(conn, settings, since) -> list[dict]:
    m, r = t.media_files, t.raw_items
    rows = await conn.execute(
        select(m.c.extraction_method, m.c.extraction_status, func.count())
        .join(r, r.c.id == m.c.raw_item_id)
        .where(m.c.extraction_method.isnot(None), r.c.received_at >= since,
               mock_clause(r.c.is_mock, settings.mock_mode))
        .group_by(m.c.extraction_method, m.c.extraction_status))
    by: dict[str, dict] = {}
    for method, status, n in rows:
        row = by.setdefault(method, {"method": method, "used": 0, "low_confidence": 0,
                                     "failed": 0})
        row["used"] += n
        if status == "low_confidence":
            row["low_confidence"] += n
        elif status == "failed":
            row["failed"] += n
    return sorted(by.values(), key=lambda x: x["method"])


async def _category_accuracy(conn, settings) -> dict:
    """The AI category model against the moderator's decisions (Omar 1 Dec 2026), all time:
    every report a moderator confirmed (made an incident from or linked to one; its LATEST
    decision) that has the model's own pick stored. Rejected reports have no right category
    and do not count; reports from before 1 Dec have no stored pick and do not count."""
    from cheqworld.alerts.categories import order_categories
    from cheqworld.config_files import load_taxonomy

    rules = load_alert_rules(settings.config_dir)
    taxonomy = load_taxonomy(settings.config_dir)
    ex, e, ec = t.evaluation_examples, t.events, t.event_categories
    newest = func.row_number().over(partition_by=ex.c.event_id,
                                    order_by=ex.c.reviewed_at.desc()).label("n")
    latest = (select(ex.c.event_id, ex.c.decision, ex.c.moderator_categories, newest)
              .where(mock_clause(ex.c.is_mock, settings.mock_mode)).subquery())
    rows = (await conn.execute(
        select(latest.c.event_id, latest.c.moderator_categories, e.c.extra)
        .join(e, e.c.id == latest.c.event_id)
        .where(latest.c.n == 1,
               latest.c.decision.in_(["create_incident", "link_to_incident"]),
               func.cardinality(latest.c.moderator_categories) > 0))).all()
    rows = [r for r in rows if (r.extra or {}).get("category_model_top")]
    keywords: dict[str, set[str]] = {}
    if rows:
        for event_id, label in await conn.execute(
                select(ec.c.event_id, ec.c.label).where(
                    ec.c.event_id.in_([r.event_id for r in rows]),
                    ec.c.method == "keyword_rules")):
            keywords.setdefault(event_id, set()).add(label)
    out = {"decided": len(rows), "first_pick_leading": 0, "first_pick_any": 0,
           "keywords_leading": 0, "unsure": 0}
    for r in rows:
        yours = order_categories(rules, taxonomy, list(r.moderator_categories))
        best = r.extra["category_model_top"][0]
        out["first_pick_leading"] += best["label"] == yours[0]
        out["first_pick_any"] += best["label"] in yours
        out["keywords_leading"] += yours[0] in keywords.get(r.event_id, set())
        out["unsure"] += best["score"] < settings.category_model_threshold
    return out


async def _push(conn, settings, since) -> dict:
    n, ps = t.notifications, t.push_subscriptions
    statuses = {s: c for s, c in await conn.execute(
        select(n.c.status, func.count()).where(n.c.created_at >= since,
                                               mock_clause(n.c.is_mock, settings.mock_mode))
        .group_by(n.c.status))}
    devices = (await conn.execute(select(func.count()).select_from(ps).where(
        ps.c.disabled_at.is_(None)))).scalar_one()
    return {"enabled": settings.fcm_enabled, "devices": devices,
            **{k: statuses.get(k, 0) for k in ("sent", "partly_sent", "failed",
                                                "no_recipients")}}


async def _fast_alerts(conn, settings, since) -> dict:
    fa = t.fast_alerts
    mock = mock_clause(fa.c.is_mock, settings.mock_mode)

    async def count(*where):
        return (await conn.execute(select(func.count()).select_from(fa).where(mock, *where))
                ).scalar_one()
    return {"created": await count(fa.c.created_at >= since),
            "confirmed": await count(fa.c.status == "confirmed", fa.c.resolved_at >= since),
            "cancelled": await count(fa.c.status == "cancelled", fa.c.resolved_at >= since),
            "active": await count(fa.c.status == "active")}


async def _reviews(conn, settings, since) -> dict:
    rt = t.review_tasks
    base = and_(rt.c.decided_at >= since, mock_clause(rt.c.is_mock, settings.mock_mode))
    took = func.extract("epoch", rt.c.decided_at - rt.c.created_at) / 60
    decided, avg_min = (await conn.execute(select(func.count(), func.avg(took)).where(
        base, rt.c.decided_by != "system"))).one()
    auto = (await conn.execute(select(func.count()).select_from(rt).where(
        base, rt.c.decided_by == "system"))).scalar_one()
    return {"decided": decided, "auto_closed": auto,
            "avg_decision_min": round(float(avg_min), 1) if avg_min is not None else None}


async def _warnings(conn, settings, snap, now) -> list[dict]:
    out: list[dict] = []

    def add(level, text):
        out.append({"level": level, "text": text})

    q = await queue_stats(conn)
    age = q["oldest_ready_age_s"]
    if age is not None and age > 300:
        add("critical", f"Work has waited {round(age / 60)} min to be processed: the background "
                        "worker may be stopped, so new reports are not reaching moderators.")
    rt = t.review_tasks
    mock = mock_clause(rt.c.is_mock, settings.mock_mode)
    urgent = (await conn.execute(select(func.count()).select_from(rt).where(
        mock, rt.c.status.in_(OPEN), rt.c.priority == "urgent",
        rt.c.created_at < now - timedelta(minutes=15)))).scalar_one()
    if urgent:
        add("warning", f"{urgent} urgent review(s) (a fast alert already went out) waiting "
                       "more than 15 min.")
    e, r = t.events, t.raw_items
    old = (await conn.execute(
        select(func.count()).select_from(
            rt.join(e, e.c.id == rt.c.event_id).join(r, r.c.id == e.c.raw_item_id))
        .where(mock, rt.c.status.in_(OPEN), rt.c.created_at < now - timedelta(hours=1),
               r.c.source_type.in_(IMPORTANT_SOURCES)))).scalar_one()
    if old:
        add("warning", f"{old} report(s) waiting for review more than 1 hour.")
    # Waiting-time warning (Omar 26 Nov 2026): CRITICAL after the red threshold.
    red = (load_alert_rules(settings.config_dir).raw.get("needs_me_now", {})
           .get("waiting_levels", {}).get("red", 120))
    overdue = (await conn.execute(
        select(func.count()).select_from(
            rt.join(e, e.c.id == rt.c.event_id).join(r, r.c.id == e.c.raw_item_id))
        .where(mock, rt.c.status.in_(OPEN), rt.c.created_at < now - timedelta(minutes=red),
               r.c.source_type.in_(IMPORTANT_SOURCES)))).scalar_one()
    if overdue:
        span = f"{red // 60} hours" if red % 60 == 0 else f"{red} minutes"
        add("critical", f"{overdue} report(s) waiting for review more than {span}: "
                        "open the moderator page.")
    for f in snap["feeds"]:
        last = f["last_success_at"]
        if f["freshness"] == "fresh":
            continue
        if last is None:
            add("warning", f"{f['name']}: no data received yet.")
        elif now - last > timedelta(hours=3):
            add("critical", f"{f['name']}: silent for {round((now - last).total_seconds() / 3600)}"
                            " h. Risk may be higher than shown.")
        else:
            add("warning", f"{f['name']}: data is late (last {_mins(now - last)} min ago).")
    p = snap["push"]
    total = p["sent"] + p["partly_sent"] + p["failed"]
    if p["enabled"] and total and (p["failed"] + p["partly_sent"]) / total > 0.2:
        add("warning", f"Push: {p['failed'] + p['partly_sent']} of {total} messages did not reach "
                       "every device.")
    lost = snap["processing"]["failed"] + snap["processing"]["dead"]
    if lost:
        add("warning", f"{lost} report or push job(s) failed and will not retry: a report may "
                       "not reach moderators or a message may not be sent. See the worker log.")
    folder = Path(settings.media_dir)
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    free_gb = shutil.disk_usage(folder).free / 1024**3
    if free_gb < settings.min_free_disk_gb:
        add("critical", f"Only {free_gb:.1f} GB disk left: photo and voice uploads are refused.")
    return out
