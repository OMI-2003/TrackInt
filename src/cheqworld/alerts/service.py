"""Public alert feed: moderator-published incidents + permitted, labelled official/satellite items.

Never implies safety: every response carries the coverage notice and per-source freshness.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import and_, case, exists, false, func, literal, or_, select

from cheqworld.alerts.areas import affected_area
from cheqworld.alerts.categories import topics_of
from cheqworld.alerts.items import add_distance, incident_item, suggestion_item
from cheqworld.alerts.severity import LEVELS
from cheqworld.alerts.verification import corroborating_sources
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, SourceConfig, Taxonomy, load_taxonomy
from cheqworld.core.enums import ACTIVE_STATES, PUBLIC_TIMINGS
from cheqworld.core.timeutil import IST, utcnow
from cheqworld.db import Conn, mock_clause, repo
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point
from cheqworld.fast_alerts.display import feed_items as fast_alert_feed_items
from cheqworld.sources.service import source_statuses

# API suggestions (Omar 2 Dec 2026): what the public pin says. By source id from
# alert_rules api_suggestions.source_kinds; else by source type (no type fallback for others).
TYPE_KINDS = {"official_agency": "official_warning", "satellite": "satellite_fire",
              "publisher": "news"}
POINT_KINDS = ("satellite_fire", "earthquake")   # a point that must be clearly inside


def suggestion_kind(rules: AlertRules, source_id: str, source_type: str) -> str | None:
    return rules.api_suggestions["source_kinds"].get(source_id) or TYPE_KINDS.get(
        str(source_type))


def suggestion_sources(rules: AlertRules):
    """SQL: the raw item comes from a source that makes API suggestions."""
    r = t.raw_items
    return or_(r.c.source_id.in_(list(rules.api_suggestions["source_kinds"])),
               r.c.source_type.in_(list(TYPE_KINDS)))


def one_pin_per_event():
    """SQL: one pin per event - not a copy, except the current version of an official CAP
    chain (an Update often reads like the warning it replaces)."""
    e, r, c = t.events, t.raw_items, t.cap_messages
    is_cap = exists().where(c.c.raw_item_id == r.c.id)
    current_cap = exists().where(c.c.raw_item_id == r.c.id, c.c.superseded_by.is_(None),
                                 c.c.withdrawn.is_(False), c.c.msg_type.in_(["Alert", "Update"]))
    return or_(and_(~is_cap, e.c.duplicate_of.is_(None)), current_cap)


def displayable_feed_filter(settings: Settings, rules: AlertRules):
    """SQL condition (events JOIN raw_items) for API items shown as "API suggestions" (Omar
    2 Dec 2026): permitted source, inside Uttarakhand, not past, shown at once (a pending review
    task does not hide it), gone once a moderator decided (an incident replaces a confirmed
    one; a take-down or close removes it), fires / quakes / news after hide_after_hours, official
    warnings at their own expiry. News only with ONE clear place (gazetteer match), also with
    an unclear time.

    Official CAP warnings show only the current version of their chain (ingestion/cap.py): never
    a superseded or withdrawn message, never a Cancel. For them the chain, not the near-duplicate
    check, decides which message counts (an Update usually reads like the warning it replaces).
    """
    now = utcnow()
    e, r = t.events, t.raw_items
    permitted = sorted(settings.permitted_source_ids)
    permission = and_(r.c.source_id.in_(permitted), e.c.is_mock.is_(False)) if permitted \
        else false()
    if settings.mock_mode:
        permission = or_(permission, e.c.is_mock.is_(True))  # mock items are labelled
    official = r.c.source_type == "official_agency"
    news = r.c.source_type == "publisher"
    hours = float(rules.api_suggestions["hide_after_hours"])
    in_force = or_(r.c.expires_at > now,
                   and_(r.c.expires_at.is_(None),
                        r.c.retrieved_at >= now - timedelta(hours=settings.live_window_hours)))
    return and_(
        suggestion_sources(rules),
        e.c.location_quality != "outside_coverage",  # outside Uttarakhand: never shown
        # A fire or quake point within ~1 km of the state line may be outside: a moderator
        # decides first (review 2 Dec 2026); only "clearly inside" shows at once.
        or_(r.c.source_type.not_in(["satellite", "recognized_org"]),
            e.c.location_border_check == "inside"),
        # Past (POST) never; news usually has no clear time: shown as "time not clear".
        or_(e.c.timing_classification.in_(PUBLIC_TIMINGS),
            and_(news, e.c.timing_classification == "UNCLEAR")),
        # News only with ONE place from the Uttarakhand gazetteer (not ambiguous, not missing).
        or_(~news, and_(e.c.location_quality == "approximate", e.c.location.isnot(None))),
        one_pin_per_event(),
        permission,
        # Any decision ends the suggestion (confirm: the incident is the pin now; take-down;
        # a close - the system's tidy-up comes after 48 h, long after the 24 h anyway).
        e.c.review_decision.is_(None),
        case((official, in_force),
             else_=and_(r.c.received_at >= now - timedelta(hours=hours),
                        or_(r.c.expires_at.is_(None), r.c.expires_at > now))),
    )


INCIDENT_DECISIONS = ("create_incident", "link_to_incident")


def review_state_words(rules: AlertRules, decision: str | None,
                       decided_by: str | None) -> str | None:
    """A moderator task's outcome as the end of "not shown..." in "Behind the scenes" (final
    review 23 Nov 2026: a decided fire must not read "waiting for a moderator"). None = undecided.
    """
    if decision is None:
        return None
    if decision in INCIDENT_DECISIONS:
        return ("not shown on its own: a moderator made it part of an incident "
                "(the incident is what the public sees)")
    if decision == "reject":
        return "not shown: rejected by a moderator"
    if decision == "acknowledge" and decided_by == "system":
        hours = float(rules.review_queue["background_close_after_hours"])
        return f"not shown: closed after {hours:g} h without a decision"
    if decision == "acknowledge":
        return "not shown: a moderator marked it as seen"
    return f"not shown: moderator decision '{decision.replace('_', ' ')}'"


async def feed_display_reason(conn: Conn, settings: Settings, rules: AlertRules,
                              event_id: str) -> str | None:
    """Why a feed event (official warning, satellite detection) is NOT on the public map, as the
    full "not shown..." sentence for "Behind the scenes" (Step 1, Omar 23 Nov 2026); None when
    it is shown.

    `displayable_feed_filter` decides; this only names the first rule that failed, in a fixed
    order, so the explanation can never disagree with what the public sees.
    """
    e, r = t.events, t.raw_items
    shown = displayable_feed_filter(settings, rules).label("shown")
    row = (await conn.execute(
        select(shown, e.c.is_mock, e.c.location_quality, e.c.review_required,
               e.c.review_decision, e.c.review_decided_by, e.c.timing_classification,
               e.c.duplicate_of, r.c.id.label("raw_id"), r.c.source_id, r.c.expires_at,
               r.c.retrieved_at, r.c.received_at, r.c.source_type,
               e.c.location_border_check.label("border_check"),
               literal(float(rules.api_suggestions["hide_after_hours"])).label(
                   "hide_after_hours"))
        .select_from(e.join(r, r.c.id == e.c.raw_item_id)).where(e.c.id == event_id))).first()
    if row is None or row.shown:
        return None
    words = _feed_reason(settings, row)
    if words is None and row.review_decision is not None:   # a decision ends a suggestion
        return review_state_words(rules, row.review_decision, row.review_decided_by)
    if words is None:
        words = await _late_feed_reason(conn, settings, row)
    return "not shown: " + words


def _feed_reason(settings: Settings, row) -> str | None:
    """The reasons checked before the moderator step (order fixed, see feed_display_reason)."""
    if row.is_mock and not settings.mock_mode:
        return "sample data is switched off (MOCK_MODE)"
    if not row.is_mock and row.source_id not in settings.permitted_source_ids:
        return "showing this source is not switched on (SOURCES_USE_PERMITTED)"
    if row.location_quality == "outside_coverage":
        return "outside Uttarakhand"
    return None


async def _late_feed_reason(conn: Conn, settings: Settings, row) -> str:
    """The reasons checked after the moderator step: timing, CAP chain, copies, age."""
    c = t.cap_messages
    if row.source_type == "publisher" and row.location_quality != "approximate":
        return "a news mention without one clear Uttarakhand place"
    if row.source_type in ("satellite", "recognized_org") and row.border_check != "inside":
        return "near the Uttarakhand border: a moderator decides first"
    if row.timing_classification not in PUBLIC_TIMINGS and not (
            row.source_type == "publisher" and row.timing_classification == "UNCLEAR"):
        return "not current or upcoming"
    cap = (await conn.execute(select(c.c.superseded_by, c.c.withdrawn, c.c.msg_type)
                              .where(c.c.raw_item_id == row.raw_id))).first()
    if cap is not None and (cap.superseded_by is not None or cap.withdrawn
                            or cap.msg_type not in ("Alert", "Update")):
        return "replaced or cancelled by a newer official message"
    if cap is None and row.duplicate_of is not None:
        return "a copy of an earlier item"
    now = utcnow()
    if row.expires_at is not None and row.expires_at <= now:
        return f"expired {row.expires_at.astimezone(IST):%d %b %H:%M} IST"
    if row.expires_at is None and \
            row.retrieved_at < now - timedelta(hours=settings.live_window_hours):
        return f"older than {settings.live_window_hours:g} h"
    if row.source_type != "official_agency" and row.received_at < now - timedelta(
            hours=float(row.hide_after_hours)):
        return f"an API suggestion older than {float(row.hide_after_hours):g} h"
    return "not shown by the display rules"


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
    """Incidents the public may see: published, active, and present or expected - a past
    event (timing POST) is never public, even if it was published before (bug audit 30 Nov
    2026). Used by the feed, the alert page and route hazards."""
    i = t.incidents
    return and_(i.c.published.is_(True), i.c.state.in_([s.value for s in ACTIVE_STATES]),
                i.c.timing.in_(PUBLIC_TIMINGS), mock_clause(i.c.is_mock, settings.mock_mode))


async def current_alerts(
    conn: Conn, settings: Settings, rules: AlertRules, registry: dict[str, SourceConfig],
    limit: int = 200, *, taxonomy: Taxonomy | None = None, lat: float | None = None,
    lon: float | None = None, min_severity: str | None = None, topic: str | None = None,
    lang: str | None = None,
) -> dict[str, Any]:
    """The public feed. Part A filters: min_severity (the design's "Alerts" tab = high),
    topic, and lat/lon (distance on every item, nearest first; items without a point last)."""
    taxonomy = taxonomy or load_taxonomy(settings.config_dir)
    alerts: list[dict[str, Any]] = []

    incidents = await repo.load_incidents(
        conn, select(t.incidents).where(active_published_incidents(settings))
        .order_by(t.incidents.c.updated_at.desc()).limit(limit))
    alerts += [incident_item(inc, rules, taxonomy, lang) for inc in incidents]

    events = await repo.load_events(
        conn, repo.events_select().where(displayable_feed_filter(settings, rules))
        .order_by(t.raw_items.c.received_at.desc()).limit(limit))
    backed = await corroborating_sources(conn, settings, rules, events)   # 2 sources agree
    for ev in events:   # API items (2 Dec 2026); Verified / UNVERIFIED (16 Dec 2026)
        alerts.append(suggestion_item(ev, rules, taxonomy, lang, backed.get(ev.id)))

    # Unverified items from community reports (before moderator review), labelled.
    alerts.extend(await fast_alert_feed_items(conn, settings, rules, taxonomy, lang))

    if min_severity:
        floor = LEVELS.index(min_severity)
        alerts = [a for a in alerts if LEVELS.index(a["severity"]["level"]) >= floor]
    if topic:
        # An item belongs to its own topic and to the topic of every category it has: a
        # landslide that blocks a road is also traffic news (Omar 1 Dec 2026).
        alerts = [a for a in alerts
                  if a["topic"]["id"] == topic or topic in topics_of(taxonomy, a["categories"])]
    for a in alerts:
        add_distance(a, lat, lon)
        if a.get("affected_area") is None:      # the area it affects (15 Dec 2026)
            a["affected_area"] = affected_area(a, rules)
    if lat is not None:
        alerts.sort(key=lambda a: (a["distance_m"] is None, a["distance_m"] or 0.0))

    notice = rules.raw["hindi"]["coverage_notice"] if lang == "hi" else rules.coverage_notice
    return {
        "generated_at": utcnow(),
        "mock_mode": settings.mock_mode,
        "notice": " ".join(notice.split()),
        "sources": await source_statuses(conn, settings, registry),
        "alerts": alerts,
    }
