"""District risk level: transparent, rule-based (approved by Omar 16 Nov 2026).

For each Uttarakhand district: HIGH, MEDIUM or LOW ("no known alerts"), always with the reasons
and a freshness warning. Rules and numbers live in config/alert_rules.yaml (`risk:`):

HIGH   - active official warning (CAP via SACHET) for the district with severity Extreme/Severe
       - verified/updated/corrected published incident in the district within window_hours of a
         serious category
       - earthquake >= earthquake_high_magnitude within earthquake_radius_km of the district
MEDIUM - active official warning with severity Moderate
       - preliminary published incident, or a verified one of a lighter category, in the window
       - satellite fire detection inside the district in the window that the public may see
         (needs no review, or a moderator checked it and did not reject it; Omar 25 Nov 2026)
       - earthquake >= earthquake_medium_magnitude within the radius
LOW    - none of the above; never means safe

Only displayable data is used: moderator-published incidents and items from sources listed in
SOURCES_USE_PERMITTED (official warnings, satellite detections, earthquakes are labelled as such
and are not verification). Not a forecast.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select

from cheqworld.auth import SYSTEM_ACTOR
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, SourceConfig
from cheqworld.core.enums import PUBLIC_TIMINGS, LifecycleState
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, mock_clause
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point
from cheqworld.fast_alerts.display import active_alerts as active_fast_alerts
from cheqworld.fast_alerts.display import risk_reason as fast_alert_risk_reason
from cheqworld.sources.service import source_statuses

LEVELS = ("low", "medium", "high")
VERIFIED_STATES = {LifecycleState.VERIFIED.value, LifecycleState.UPDATED.value,
                   LifecycleState.CORRECTED.value}
STATE = "Uttarakhand"


def _rules(rules: AlertRules) -> dict[str, Any]:
    return rules.raw["risk"]


def _permitted(settings: Settings, source_ids: set[str]) -> list[str]:
    return sorted(source_ids & set(settings.permitted_source_ids))


def _districts_q():
    b = t.admin_boundaries
    return select(b.c.name, b.c.area).where(b.c.admin_level == 5, b.c.state_name == STATE)


def official_sources(rules: AlertRules) -> set[str]:
    """Sources whose items are official warnings (config: api_suggestions.source_kinds). Was
    only SACHET; IMD district warnings were missing from District risk (browser check 14 Dec)."""
    return {sid for sid, kind in rules.api_suggestions["source_kinds"].items()
            if kind == "official_warning"}


def _say(cfg: dict, key: str, lang: str | None, **values: Any) -> str:
    """A reason text in the page language (risk.texts, EN + HI; browser check 14 Dec 2026)."""
    texts = cfg["texts"][key]
    return texts["hi" if lang == "hi" else "en"].format(**values)


async def _official_warnings(conn: Conn, settings: Settings, cfg: dict,
                             sources: set[str], lang: str | None = None) -> list[dict]:
    """Current (latest in chain, not withdrawn, not expired) CAP warnings with their districts."""
    permitted = _permitted(settings, sources)
    if not permitted:
        return []
    e, r, c = t.events, t.raw_items, t.cap_messages
    now = utcnow()
    rows = await conn.execute(
        select(r.c.id, r.c.expires_at, e.c.extra, e.c.is_mock, c.c.area)
        .join(e, e.c.raw_item_id == r.c.id).join(c, c.c.raw_item_id == r.c.id)
        .where(r.c.source_id.in_(permitted), c.c.superseded_by.is_(None),
               c.c.withdrawn.is_(False), c.c.msg_type.in_(["Alert", "Update"]),
               or_(r.c.expires_at.is_(None), r.c.expires_at > now),
               mock_clause(e.c.is_mock, settings.mock_mode)))
    out = []
    for row in rows:
        extra = row.extra or {}
        level = cfg["official_warning_severity"].get(extra.get("severity") or "")
        if not level:
            continue
        out.append({"id": row.id, "level": level, "districts": set(
                        extra.get("affected_districts") or []),
                    "state_wide": extra.get("area_scope") == "state",
                    "has_area": row.area is not None,
                    "text": _say(
                        cfg, "official_warning", lang,
                        sender=extra.get("sender_name") or extra.get("sender") or "NDMA SACHET",
                        event=(lang == "hi" and extra.get("event_hi")) or extra.get("event")
                        or ("चेतावनी" if lang == "hi" else "warning"),
                        severity=(cfg["cap_severity_hi"].get(extra.get("severity") or "")
                                  if lang == "hi" else None) or extra.get("severity")),
                    "until": row.expires_at, "is_mock": row.is_mock})
    return out


async def _area_districts(conn: Conn, raw_item_id: str) -> set[str]:
    b, c = t.admin_boundaries, t.cap_messages
    rows = await conn.execute(
        select(b.c.name).join(c, func.ST_Intersects(b.c.area, c.c.area))
        .where(c.c.raw_item_id == raw_item_id, b.c.admin_level == 5, b.c.state_name == STATE))
    return set(rows.scalars())


async def district_risk(conn: Conn, settings: Settings, rules: AlertRules,
                        registry: dict[str, SourceConfig],
                        lang: str | None = None) -> dict[str, Any]:
    from cheqworld.fast_alerts import messages
    from cheqworld.review.service import localized_title

    cfg = _rules(rules)
    hi = lang == "hi"
    now = utcnow()
    since = now - timedelta(hours=float(cfg["window_hours"]))
    districts = {row.name: [] for row in await conn.execute(_districts_q())}
    b = t.admin_boundaries

    def add(district: str, level: str, kind: str, text: str, **extra: Any) -> None:
        if district in districts:
            districts[district].append({"level": level, "kind": kind, "text": text, **extra})

    # 1. Official warnings
    official = official_sources(rules)
    for w in await _official_warnings(conn, settings, cfg, official, lang):
        names = set(districts) if w["state_wide"] else set(w["districts"])
        if not names and w["has_area"]:
            names = await _area_districts(conn, w["id"])
        for name in names:
            add(name, w["level"], "official_warning", w["text"], id=w["id"],
                until=w["until"], is_mock=w["is_mock"])

    # 2. Moderator-published incidents
    i = t.incidents
    rows = await conn.execute(
        select(i.c.id, i.c.title, i.c.state, i.c.categories, i.c.updated_at, i.c.is_mock,
               b.c.name.label("district"))
        .join(b, and_(b.c.admin_level == 5, b.c.state_name == STATE,
                      func.ST_Covers(b.c.area, i.c.location)))
        .where(i.c.published.is_(True), i.c.updated_at >= since,
               i.c.timing.in_(PUBLIC_TIMINGS),       # never a past event (audit 30 Nov 2026)
               i.c.state.in_([s for s in (*VERIFIED_STATES, LifecycleState.PRELIMINARY.value)]),
               mock_clause(i.c.is_mock, settings.mock_mode)))
    serious = set(cfg["serious_categories"])
    for row in rows:
        verified = row.state in VERIFIED_STATES
        level = "high" if verified and serious & set(row.categories or []) else "medium"
        add(row.district, level, "incident",
            _say(cfg, "incident_verified" if verified else "incident_preliminary", lang,
                 title=localized_title(rules, row.title, list(row.categories or []), lang)),
            id=row.id,
            at=row.updated_at, is_mock=row.is_mock)

    e, r = t.events, t.raw_items
    # 3. Satellite fire detections inside a district (labelled: not ground-confirmed).
    # I3 (Omar 25 Nov 2026, option a): only fires the public may see - no review needed, or a
    # moderator checked it and kept it as seen. Waiting, rejected or auto-closed fires don't
    # count; a fire made part of an incident counts through that incident (rule 2).
    sat = _permitted(settings, {"nasa_firms"})
    checked = or_(e.c.review_required.is_(False),
                  and_(e.c.review_decision == "acknowledge",
                       e.c.review_decided_by != SYSTEM_ACTOR.id))
    if sat:
        rows = await conn.execute(
            select(e.c.location_district, func.count().label("n"),
                   func.max(func.coalesce(r.c.event_time, r.c.received_at)).label("last"))
            .join(r, r.c.id == e.c.raw_item_id)
            .where(r.c.source_id.in_(sat), e.c.location_border_check == "inside",
                   e.c.location_district.isnot(None), e.c.duplicate_of.is_(None), checked,
                   func.coalesce(r.c.event_time, r.c.received_at) >= since,
                   mock_clause(e.c.is_mock, settings.mock_mode))
            .group_by(e.c.location_district))
        for row in rows:
            add(row.location_district, "medium", "satellite_fire",
                _say(cfg, "satellite_fire", lang, n=row.n), at=row.last)

    # 4. Earthquakes near a district
    quakes = _permitted(settings, {"usgs_earthquakes", "emsc_earthquakes"})
    if quakes:
        mag = e.c.extra["magnitude"].as_float()
        radius_m = float(cfg["earthquake_radius_km"]) * 1000
        rows = await conn.execute(
            select(b.c.name, e.c.id, mag.label("mag"), e.c.extra["place"].as_string().label(
                   "place"), func.coalesce(r.c.event_time, r.c.received_at).label("at"),
                   r.c.source_id.label("src"))
            .join(r, r.c.id == e.c.raw_item_id)
            .join(b, and_(b.c.admin_level == 5, b.c.state_name == STATE,
                          func.ST_DWithin(b.c.area, e.c.location, radius_m)))
            .where(r.c.source_id.in_(quakes), e.c.duplicate_of.is_(None),
                   func.coalesce(r.c.event_time, r.c.received_at) >= since,
                   mag >= float(cfg["earthquake_medium_magnitude"]),
                   mock_clause(e.c.is_mock, settings.mock_mode)))
        for row in rows:
            level = "high" if row.mag >= float(cfg["earthquake_high_magnitude"]) else "medium"
            add(row.name, level, "earthquake",
                _say(cfg, "earthquake", lang, mag=f"{row.mag:.1f}", place=row.place,
                     by="EMSC" if row.src == "emsc_earthquakes" else "USGS"),
                id=row.id, at=row.at)

    # 5. Fast UNVERIFIED alerts (approved 17 Nov 2026): never more than MEDIUM
    # Only pushed groups count (approved 17 Nov; Part A): one small display-only report never
    # raises a district.
    for alert in await active_fast_alerts(conn, settings, since, pushed_only=True):
        if alert["district"]:
            reason = fast_alert_risk_reason(rules, alert)
            reason.pop("text")
            names = messages.hazard_names(rules, alert["hazard"])
            add(alert["district"], reason.pop("level"), reason.pop("kind"),
                _say(cfg, "unverified_report", lang, n=alert["report_count"],
                     hazard=names["hazard_hi" if hi else "hazard_en"]), **reason)

    statuses = await source_statuses(conn, settings, registry)
    shown = _permitted(settings, official)
    warnings = []
    if not shown:
        warnings.append(cfg["hi"]["not_permitted"].format(sources=", ".join(sorted(official)))
                        if hi else
                        "Official warnings (" + ", ".join(sorted(official)) + ") are not "
                        "permitted for display, so they are not counted. Risk may be higher "
                        "than shown.")
    elif not any(s["id"] in shown and s["freshness"] == "fresh" for s in statuses):
        warnings.append(cfg["hi"]["stale_warning"] if hi else cfg["stale_warning"])

    result = []
    for name in sorted(districts):
        reasons = sorted(districts[name], key=lambda x: -LEVELS.index(x["level"]))
        level = reasons[0]["level"] if reasons else "low"
        word = cfg["levels"].get(level, {}).get("hi" if hi else "en", level.upper())
        result.append({"district": name, "level": level,
                       "summary": (cfg["hi"]["low_label"] if hi else cfg["low_label"])
                       if level == "low" else
                       f"{word}: " + "; ".join(x["text"] for x in reasons[:3]),
                       "reasons": reasons})
    notice = cfg["hi"]["notice"] if hi else cfg["notice"]
    return {"generated_at": now, "rules_version": rules.version,
            "notice": " ".join(notice.split()), "warnings": warnings,
            "window_hours": cfg["window_hours"], "districts": result, "sources": statuses}


async def district_at(conn: Conn, lat: float, lon: float) -> str | None:
    b = t.admin_boundaries
    return (await conn.execute(
        select(b.c.name).where(b.c.admin_level == 5, b.c.state_name == STATE,
                               func.ST_Covers(b.c.area, geog_point(lat, lon))).limit(1)
    )).scalar_one_or_none()
