"""Verified and Non-verified alerts (Omar 16 Dec 2026; config `verification` in alert_rules.yaml).

Verified at once: items from a verified source (official warnings, measured earthquakes).
UNVERIFIED until the moderator confirms them: people's reports and every other feed item, unless a
2nd independent feed source reports a shared hazard nearby ("two_sources")."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, load_taxonomy
from cheqworld.core.enums import SourceType
from cheqworld.db import Conn, mock_clause
from cheqworld.db import tables as t
from cheqworld.schemas.records import Event

# Point sources whose items near the state line wait for a moderator before the map shows them
# (alerts/service.py displayable_feed_filter): "is it inside Uttarakhand?"
BORDER_TYPES = (SourceType.SATELLITE.value, SourceType.RECOGNIZED_ORG.value)


def is_verified_source(rules: AlertRules, source_id: str) -> bool:
    """True when items of this source are Verified on their own (IMD, SACHET, USGS, EMSC)."""
    return source_id in rules.verification["verified_sources"]


def needs_border_decision(source_type: str, border_check: str) -> bool:
    """A quake / fire point the boundary check could not settle (near the line or unchecked):
    hidden until a moderator decides, so it needs a task even from a verified source
    (review I1, 17 Dec 2026). Clearly outside = never shown, no task needed."""
    return str(source_type) in BORDER_TYPES and border_check not in ("inside", "outside")


def _hazards(labels: list[str], source_type: str, fallback: str) -> set[str]:
    """The hazards an item is about: its categories without the fallback; a satellite fire
    detection is about "fire" even when it has no category."""
    found = {c for c in labels if c != fallback}
    if source_type == SourceType.SATELLITE.value:
        found.add("fire")
    return found


async def corroborating_sources(conn: Conn, settings: Settings, rules: AlertRules,
                                events: list[Event]) -> dict[str, list[str]]:
    """Event id -> names of OTHER feed sources that report a shared hazard nearby (config
    `verification.two_sources`: within radius_km, received within window_hours of each other).
    The 2nd item must be one the public map may show (`displayable_feed_filter`: permitted source,
    inside Uttarakhand, current CAP message, not past, not decided by a moderator, ...; review I3)
    and is never the same source or a person's report. Only for feed items that are not verified
    on their own; one query per call, bounded by time first (review I2)."""
    from cheqworld.alerts.service import displayable_feed_filter

    cfg = rules.verification["two_sources"]
    taxonomy = load_taxonomy(settings.config_dir)
    out: dict[str, list[str]] = {ev.id: [] for ev in events}
    targets = {ev.id: ev for ev in events
               if ev.location.point is not None
               and str(ev.source.type) != SourceType.USER_REPORT.value
               and not is_verified_source(rules, ev.source.id)}
    if not targets:
        return out
    window = timedelta(hours=float(cfg["window_hours"]))
    received = [ev.timestamps.received_at for ev in targets.values()]
    e, r = t.events, t.raw_items
    # Candidate 2nd items: showable feed items received in the whole window, with a point.
    shown = (select(e.c.id).select_from(e.join(r, r.c.id == e.c.raw_item_id))
             .where(r.c.received_at >= min(received) - window,
                    r.c.received_at <= max(received) + window,
                    r.c.source_type != SourceType.USER_REPORT.value,
                    e.c.location.isnot(None), displayable_feed_filter(settings, rules))
             .cte("shown"))
    a, ra = t.events.alias("a"), t.raw_items.alias("ra")
    b, rb = t.events.alias("b"), t.raw_items.alias("rb")
    seconds = window.total_seconds()
    rows = (await conn.execute(
        select(a.c.id.label("aid"), b.c.id.label("bid"), rb.c.source_name, rb.c.source_type)
        .select_from(a.join(ra, ra.c.id == a.c.raw_item_id)
                     .join(b, func.ST_DWithin(a.c.location, b.c.location,
                                              float(cfg["radius_km"]) * 1000))
                     .join(rb, rb.c.id == b.c.raw_item_id))
        .where(a.c.id.in_(list(targets)), b.c.id.in_(select(shown.c.id)),
               rb.c.source_id != ra.c.source_id,
               func.abs(func.extract("epoch", rb.c.received_at - ra.c.received_at)) <= seconds,
               mock_clause(b.c.is_mock, settings.mock_mode)))).all()
    if not rows:
        return out
    ec = t.event_categories
    cats: dict[str, list[str]] = {}
    for row in await conn.execute(select(ec.c.event_id, ec.c.label).where(
            ec.c.event_id.in_({r.bid for r in rows}))):
        cats.setdefault(row.event_id, []).append(row.label)
    for r in rows:
        ev = targets[r.aid]
        edit = ((ev.extra or {}).get("suggestion") or {}).get("categories")
        mine = _hazards(edit or [c.label for c in ev.categories], str(ev.source.type),
                        taxonomy.fallback)
        theirs = _hazards(cats.get(r.bid, []), r.source_type, taxonomy.fallback)
        if mine & theirs and r.source_name not in out[r.aid]:
            out[r.aid].append(r.source_name)
    for names in out.values():
        names.sort()
    return out


def verification_of(rules: AlertRules, source_id: str,
                    corroborated_by: list[str] | None) -> tuple[str, str | None]:
    """("verified" | "unverified", verified_by) of a feed item."""
    if is_verified_source(rules, source_id):
        return "verified", "official_source"
    if corroborated_by:
        return "verified", "two_sources"
    return "unverified", None
