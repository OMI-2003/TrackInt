"""Public alert feed: moderator-published incidents + permitted, labelled official/satellite items.

Never implies safety: every response carries the coverage notice and per-source freshness.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import and_, exists, false, func, or_, select

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, SourceConfig
from cheqworld.core.enums import ACTIVE_STATES, AlertKind, EventTiming
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, mock_clause, repo
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point
from cheqworld.fast_alerts.display import feed_items as fast_alert_feed_items
from cheqworld.sources.service import source_statuses


def _label(text: str, is_mock: bool, rules: AlertRules) -> str:
    return (rules.mock_label_prefix + text) if is_mock else text


def displayable_feed_filter(settings: Settings, rules: AlertRules):
    """SQL condition (events JOIN raw_items) for feed events shown without moderator review.

    Official CAP warnings show only the current version of their chain (ingestion/cap.py): never
    a superseded or withdrawn message, never a Cancel. For them the chain, not the near-duplicate
    check, decides which message counts (an Update usually reads like the warning it replaces).
    """
    now = utcnow()
    e, r, c = t.events, t.raw_items, t.cap_messages
    permitted = sorted(settings.permitted_source_ids)
    permission = and_(r.c.source_id.in_(permitted), e.c.is_mock.is_(False)) if permitted \
        else false()
    if settings.mock_mode:
        permission = or_(permission, e.c.is_mock.is_(True))  # mock items are labelled
    is_cap = exists().where(c.c.raw_item_id == r.c.id)
    current_cap = exists().where(c.c.raw_item_id == r.c.id, c.c.superseded_by.is_(None),
                                 c.c.withdrawn.is_(False), c.c.msg_type.in_(["Alert", "Update"]))
    return and_(
        r.c.source_type.in_([rule["source_type"] for rule in rules.auto_display]),
        e.c.review_required.is_(False),
        e.c.location_quality != "outside_coverage",  # outside Uttarakhand: never shown
        e.c.timing_classification.in_([EventTiming.PRE.value, EventTiming.LIVE.value]),
        or_(and_(~is_cap, e.c.duplicate_of.is_(None)), current_cap),
        permission,
        or_(r.c.expires_at > now,
            and_(r.c.expires_at.is_(None),
                 r.c.retrieved_at >= now - timedelta(hours=settings.live_window_hours))),
    )


async def warnings_covering(conn: Conn, lat: float, lon: float) -> list[str]:
    """raw_item ids of current, unexpired official CAP warnings whose area covers the point.

    A building block for location checks ("is this place / route under a warning?"); callers
    still apply display permission (displayable_feed_filter) before showing anything.
    """
    c, r = t.cap_messages, t.raw_items
    q = (select(c.c.raw_item_id).join(r, r.c.id == c.c.raw_item_id)
         .where(c.c.superseded_by.is_(None), c.c.withdrawn.is_(False),
                c.c.msg_type.in_(["Alert", "Update"]), c.c.area.isnot(None),
                or_(r.c.expires_at.is_(None), r.c.expires_at > utcnow()),
                func.ST_Covers(c.c.area, geog_point(lat, lon)))
         .order_by(c.c.sent_at.desc().nulls_last()))
    return list((await conn.execute(q)).scalars())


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

    # Fast UNVERIFIED alerts from community reports (before moderator review), labelled.
    alerts.extend(await fast_alert_feed_items(conn, settings, rules))

    return {
        "generated_at": utcnow(),
        "mock_mode": settings.mock_mode,
        "notice": rules.coverage_notice,
        "sources": await source_statuses(conn, settings, registry),
        "alerts": alerts,
    }
