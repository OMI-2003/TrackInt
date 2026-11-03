"""Public alert feed: moderator-published incidents + permitted, labelled official/satellite items.

Never implies safety: every response carries the coverage notice and per-source freshness.
"""

from datetime import timedelta
from typing import Any

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, SourceConfig
from cheqworld.core.enums import ACTIVE_STATES, AlertKind, EventTiming
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Database, mock_filter
from cheqworld.sources.service import source_statuses


def _label(text: str, is_mock: bool, rules: AlertRules) -> str:
    return (rules.mock_label_prefix + text) if is_mock else text


def displayable_feed_query(settings: Settings, rules: AlertRules) -> dict[str, Any]:
    """MongoDB filter for feed events that may be shown without moderator review."""
    now = utcnow()
    permitted = sorted(settings.permitted_source_ids)
    permission = [{"source.id": {"$in": permitted}, "is_mock": False}]
    if settings.mock_mode:
        permission.append({"is_mock": True})  # mock items are labelled as mock data
    return {
        "source.type": {"$in": [r["source_type"] for r in rules.auto_display]},
        "review.required": False,
        "timing.classification": {"$in": [EventTiming.PRE.value, EventTiming.LIVE.value]},
        "duplicate.duplicate_of": None,
        "$and": [
            {"$or": permission},
            {"$or": [
                {"timestamps.expires_at": {"$gt": now}},
                {"timestamps.expires_at": None,
                 "timestamps.retrieved_at": {"$gte": now - timedelta(hours=settings.live_window_hours)}},
            ]},
        ],
    }


async def current_alerts(
    db: Database, settings: Settings, rules: AlertRules, registry: dict[str, SourceConfig],
    limit: int = 200,
) -> dict[str, Any]:
    alerts: list[dict[str, Any]] = []

    incident_q = {"published": True, "state": {"$in": [s.value for s in ACTIVE_STATES]},
                  **mock_filter(settings.mock_mode)}
    async for inc in db.incidents.find(incident_q).sort("updated_at", -1).limit(limit):
        alerts.append({
            "kind": AlertKind.MODERATED_INCIDENT,
            "id": inc["_id"],
            "label": _label(inc.get("publish_label") or "", inc.get("is_mock", False), rules),
            "title": inc["title"],
            "state": inc["state"],
            "timing": inc["timing"],
            "categories": inc.get("categories", []),
            "location": inc.get("location"),
            "place_name": inc.get("place_name"),
            "updated_at": inc.get("updated_at"),
            "evidence_count": len(inc.get("evidence", [])),
            "is_mock": inc.get("is_mock", False),
        })

    async for ev in db.events.find(displayable_feed_query(settings, rules)) \
            .sort("timestamps.received_at", -1).limit(limit):
        rule = rules.auto_display_rule(ev["source"]["type"])
        if not rule:
            continue
        text = rule["label"].format(source_name=ev["source"]["name"])
        alerts.append({
            "kind": rule["kind"],
            "id": ev["_id"],
            "label": _label(text, ev.get("is_mock", False), rules),
            "title": (ev["text"]["cleaned"] or "")[:200],
            "state": "not_verified",
            "timing": ev["timing"]["classification"],
            "categories": [c["label"] for c in ev.get("categories", [])],
            "location": ev["location"].get("point"),
            "area_description": ev["location"].get("area_description"),
            "source": {k: ev["source"].get(k) for k in ("name", "attribution", "url")},
            "original_url": ev.get("original_url"),
            "timestamps": ev["timestamps"],
            "is_mock": ev.get("is_mock", False),
        })

    return {
        "generated_at": utcnow(),
        "mock_mode": settings.mock_mode,
        "notice": rules.coverage_notice,
        "sources": await source_statuses(db, settings, registry),
        "alerts": alerts,
    }
