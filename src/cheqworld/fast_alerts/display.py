"""Fast alerts as public feed items and as district risk reasons."""

from datetime import timedelta
from typing import Any

from sqlalchemy import select

from cheqworld.alerts.categories import group_categories
from cheqworld.alerts.items import topic_obj
from cheqworld.alerts.risk_score import risk
from cheqworld.alerts.severity import suggest_for_report
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, Taxonomy, load_taxonomy
from cheqworld.core.enums import AlertKind
from cheqworld.core.geo import coarse_point
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, mock_clause
from cheqworld.db import tables as t
from cheqworld.fast_alerts import messages


async def active_alerts(conn: Conn, settings: Settings, since=None, *,
                        pushed_only: bool = False) -> list[dict]:
    fa = t.fast_alerts
    q = select(fa).where(fa.c.status == "active", mock_clause(fa.c.is_mock, settings.mock_mode))
    if pushed_only:
        q = q.where(fa.c.pushed.is_(True))
    if since is not None:
        q = q.where(fa.c.created_at >= since)
    return [dict(r) for r in (await conn.execute(q.order_by(fa.c.created_at.desc())))
            .mappings()]


async def feed_items(conn: Conn, settings: Settings, rules: AlertRules,
                     taxonomy: Taxonomy | None = None, lang: str | None = None,
                     group_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """Active groups as public items. With the show-at-once switch off only pushed alerts are
    shown (exactly as before Part A); with it on, display-only groups too, hidden once their
    latest report is older than hide_after_hours (even before the hourly job flips them)."""
    taxonomy = taxonomy or load_taxonomy(settings.config_dir)
    now = utcnow()
    hide = timedelta(hours=float(rules.unverified["hide_after_hours"]))
    rows = await active_alerts(conn, settings, pushed_only=not settings.unverified_display_enabled)
    items = []
    for a in rows:
        if group_ids is not None and a["id"] not in group_ids:
            continue
        if settings.unverified_display_enabled \
                and now - (a["last_report_at"] or a["created_at"]) > hide:
            continue
        items.append(await group_item(conn, rules, taxonomy, a, lang, now))
    return items


async def group_item(conn: Conn, rules: AlertRules, taxonomy: Taxonomy, a: dict,
                     lang: str | None, now=None) -> dict[str, Any]:
    from cheqworld.fast_alerts.groups import public_counts

    now = now or utcnow()
    hours = messages.hours_since(a["created_at"], now)
    names = messages.hazard_names(rules, a["hazard"])
    reports, people = await public_counts(conn, a["id"])
    label = messages.feed_label(rules, count=people, hours=hours, lang=lang)
    level = a["severity"] or suggest_for_report(rules, [a["hazard"]], "")
    return {
        "kind": AlertKind.UNVERIFIED_REPORT,
        "id": a["id"],
        "verification": "unverified",   # people's reports: only a moderator verifies them
        "verified_by": None,
        "corroborated_by": [],
        "label": (rules.mock_label_prefix + label) if a["is_mock"] else label,
        "title": messages.text(rules, "alert_title", lang,
                               place=a["place_name"] or a["district"], **names),
        "text": None if a["text_hidden"] else a["public_text"],
        "hazard": a["hazard"],
        "categories": group_categories(a),   # several possible; the first leads (1 Dec 2026)
        # Coarse (about 1 km): never the anonymous reporter's exact GPS position.
        "location": coarse_point(a["location"]),
        "radius_m": a["radius_m"],
        "place_name": a["place_name"],
        "district": a["district"],
        "report_count": reports,
        "people_count": people,
        "created_at": a["created_at"],
        "unconfirmed_hours": hours,
        "is_mock": a["is_mock"],
        "severity": {"level": level, "source": "suggested"},
        "risk": risk(rules, severity=level, verified=False, official=False, people=people,
                     unconfirmed_hours=hours, timing="LIVE", lang=lang or "en"),
        "topic": topic_obj(taxonomy, a["topic"] or taxonomy.topic_of(a["hazard"]), lang),
    }


def risk_reason(rules: AlertRules, alert: dict) -> dict[str, Any]:
    name = messages.hazard_names(rules, alert["hazard"])["hazard_en"]
    return {"level": "medium", "kind": "unverified_report",
            "text": f"Unverified report: {name} ({alert['report_count']} report(s)), "
                    "being checked",
            "id": alert["id"], "at": alert["created_at"], "is_mock": alert["is_mock"]}
