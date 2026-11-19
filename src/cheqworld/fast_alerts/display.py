"""Fast alerts as public feed items and as district risk reasons."""

from typing import Any

from sqlalchemy import select

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules
from cheqworld.core.enums import AlertKind
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, mock_clause
from cheqworld.db import tables as t
from cheqworld.fast_alerts import messages
from cheqworld.fast_alerts.gate import people_count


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


async def feed_items(conn: Conn, settings: Settings, rules: AlertRules) -> list[dict[str, Any]]:
    now = utcnow()
    items = []
    for a in await active_alerts(conn, settings):
        hours = messages.hours_since(a["created_at"], now)
        names = messages.hazard_names(rules, a["hazard"])
        people = await people_count(conn, a["id"])
        label = messages.feed_label(rules, count=people, hours=hours)
        items.append({
            "kind": AlertKind.UNVERIFIED_REPORT,
            "id": a["id"],
            "label": (rules.mock_label_prefix + label) if a["is_mock"] else label,
            "title": messages.text(rules, "alert_title", place=a["place_name"] or a["district"],
                                   **names),
            "hazard": a["hazard"],
            "categories": [a["hazard"]],
            # Coarse (about 1 km): never the anonymous reporter's exact GPS position.
            "location": coarse(a["location"]),
            "radius_m": a["radius_m"],
            "place_name": a["place_name"],
            "district": a["district"],
            "report_count": a["report_count"],
            "people_count": people,
            "created_at": a["created_at"],
            "unconfirmed_hours": hours,
            "is_mock": a["is_mock"],
        })
    return items


def coarse(point: dict, places: int = 2) -> dict:
    lon, lat = point["coordinates"]
    return {"type": "Point", "coordinates": [round(lon, places), round(lat, places)]}


def risk_reason(rules: AlertRules, alert: dict) -> dict[str, Any]:
    name = messages.hazard_names(rules, alert["hazard"])["hazard_en"]
    return {"level": "medium", "kind": "unverified_report",
            "text": f"Unverified report: {name} ({alert['report_count']} report(s)), "
                    "being checked",
            "id": alert["id"], "at": alert["created_at"], "is_mock": alert["is_mock"]}
