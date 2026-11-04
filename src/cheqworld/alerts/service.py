"""Public alert feed: moderator-published incidents + permitted, labelled official/satellite items.

Never implies safety: every response carries the coverage notice and per-source freshness.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import and_, false, or_, select

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, SourceConfig
from cheqworld.core.enums import ACTIVE_STATES, AlertKind, EventTiming
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, mock_clause, repo
from cheqworld.db import tables as t
from cheqworld.sources.service import source_statuses


def _label(text: str, is_mock: bool, rules: AlertRules) -> str:
    return (rules.mock_label_prefix + text) if is_mock else text


def displayable_feed_filter(settings: Settings, rules: AlertRules):
    """SQL condition (events JOIN raw_items) for feed events shown without moderator review."""
    now = utcnow()
    e, r = t.events, t.raw_items
    permitted = sorted(settings.permitted_source_ids)
    permission = and_(r.c.source_id.in_(permitted), e.c.is_mock.is_(False)) if permitted \
        else false()
    if settings.mock_mode:
        permission = or_(permission, e.c.is_mock.is_(True))  # mock items are labelled
    return and_(
        r.c.source_type.in_([rule["source_type"] for rule in rules.auto_display]),
        e.c.review_required.is_(False),
        e.c.timing_classification.in_([EventTiming.PRE.value, EventTiming.LIVE.value]),
        e.c.duplicate_of.is_(None),
        permission,
        or_(r.c.expires_at > now,
            and_(r.c.expires_at.is_(None),
                 r.c.retrieved_at >= now - timedelta(hours=settings.live_window_hours))),
    )


def active_published_incidents(settings: Settings):
    i = t.incidents
    return and_(i.c.published.is_(True), i.c.state.in_([s.value for s in ACTIVE_STATES]),
                mock_clause(i.c.is_mock, settings.mock_mode))


async def current_alerts(
    conn: Conn, settings: Settings, rules: AlertRules, registry: dict[str, SourceConfig],
    limit: int = 200,
) -> dict[str, Any]:
    alerts: list[dict[str, Any]] = []

    incidents = await repo.load_incidents(
        conn, select(t.incidents).where(active_published_incidents(settings))
        .order_by(t.incidents.c.updated_at.desc()).limit(limit))
    for inc in incidents:
        alerts.append({
            "kind": AlertKind.MODERATED_INCIDENT,
            "id": inc.id,
            "label": _label(inc.publish_label or "", inc.is_mock, rules),
            "title": inc.title,
            "state": inc.state,
            "timing": inc.timing,
            "categories": inc.categories,
            "location": inc.location,
            "place_name": inc.place_name,
            "updated_at": inc.updated_at,
            "evidence_count": len(inc.evidence),
            "is_mock": inc.is_mock,
        })

    events = await repo.load_events(
        conn, repo.events_select().where(displayable_feed_filter(settings, rules))
        .order_by(t.raw_items.c.received_at.desc()).limit(limit))
    for ev in events:
        rule = rules.auto_display_rule(ev.source.type)
        if not rule:
            continue
        alerts.append({
            "kind": rule["kind"],
            "id": ev.id,
            "label": _label(rule["label"].format(source_name=ev.source.name), ev.is_mock, rules),
            "title": ev.text.cleaned[:200],
            "state": "not_verified",
            "timing": ev.timing.classification,
            "categories": [c.label for c in ev.categories],
            "location": ev.location.point,
            "area_description": ev.location.area_description,
            "source": {"name": ev.source.name, "attribution": ev.source.attribution,
                       "url": ev.source.url},
            "original_url": ev.original_url,
            "timestamps": ev.timestamps,
            "is_mock": ev.is_mock,
        })

    return {
        "generated_at": utcnow(),
        "mock_mode": settings.mock_mode,
        "notice": rules.coverage_notice,
        "sources": await source_statuses(conn, settings, registry),
        "alerts": alerts,
    }
