"""Public alert page (Part A, approved by Omar 19 Nov 2026): GET /v1/alerts/{id} for every public
item kind, with a public-safe timeline (newest first).

Never returned: reporter identity, sender hash, exact GPS, media, moderator free notes. Ids of
raw community reports are private (404). Items no longer shown answer 410.
"""

from typing import Any

from sqlalchemy import and_, select

from cheqworld.alerts.i18n import pick
from cheqworld.alerts.items import incident_item, suggestion_item
from cheqworld.alerts.service import active_published_incidents, displayable_feed_filter
from cheqworld.alerts.verification import corroborating_sources
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, SourceConfig, Taxonomy
from cheqworld.core.enums import ReportType
from cheqworld.core.public_text import clean_public_text
from cheqworld.db import Conn, repo
from cheqworld.db import tables as t
from cheqworld.fast_alerts.display import feed_items
from cheqworld.screening.rules import filter_reasons


class NotFound(Exception):
    pass


class Gone(Exception):
    pass


def _line(at, text: str) -> dict[str, Any]:
    return {"at": at, "text": text}


async def _group_lines(conn: Conn, rules: AlertRules, group_id: str,
                       lang: str) -> list[dict[str, Any]]:
    """First report, then one line for the people who reported it later (rejected or closed
    reports left out)."""
    fe, e = t.fast_alert_events, t.events
    rows = (await conn.execute(
        select(fe.c.added_at, fe.c.sender_key).join(e, e.c.id == fe.c.event_id)
        .where(fe.c.fast_alert_id == group_id,
               e.c.review_decision.is_(None) | e.c.review_decision.notin_(["reject",
                                                                            "acknowledge"]))
        .order_by(fe.c.added_at))).all()
    if not rows:
        return []
    texts = rules.unverified["timeline_texts"]
    lines = [_line(rows[0].added_at, pick(texts["first_report"], lang))]
    later = {r.sender_key for r in rows[1:]} - {rows[0].sender_key}
    if later:
        lines.append(_line(rows[-1].added_at,
                           pick(texts["more_people"], lang).format(count=len(later))))
    return lines


async def _incident_page(conn: Conn, rules: AlertRules, taxonomy: Taxonomy, inc,
                         lang: str | None) -> dict[str, Any]:
    lg = lang or "en"
    texts = rules.unverified["timeline_texts"]
    item = incident_item(inc, rules, taxonomy, lang)
    lines: list[dict[str, Any]] = []
    fa = t.fast_alerts
    for group_id in (await conn.execute(select(fa.c.id).where(fa.c.incident_id == inc.id))
                     ).scalars():
        lines += await _group_lines(conn, rules, group_id, lg)
    if not lines and inc.evidence:
        lines.append(_line(inc.evidence[0].added_at, pick(texts["first_report"], lg)))
    if inc.published_at:
        lines.append(_line(inc.published_at, pick(texts["published"], lg)))
    verified = next((h for h in inc.history if str(h.to_state) == "verified"), None)
    if verified:
        chip = rules.basis_chips.get(inc.verification_basis_code or "")
        text = (pick(texts["confirmed"], lg).format(basis=pick(chip, lg)) if chip
                else pick(texts["verified_legacy"], lg))
        lines.append(_line(verified.at, text))
    u = t.incident_updates
    for row in (await conn.execute(select(u).where(u.c.incident_id == inc.id))).mappings():
        words = row["text_hi"] if lang == "hi" and row["text_hi"] else row["text"]
        lines.append(_line(row["created_at"], pick(texts["updated"], lg).format(text=words)))
    description = inc.summary or await _evidence_words(conn, inc.evidence[0].event_id) \
        if inc.evidence else inc.summary
    lines.sort(key=lambda x: x["at"], reverse=True)
    return {**item, "description": description, "timeline": lines, "district": None}


async def _evidence_words(conn: Conn, event_id: str) -> str | None:
    """The first report's cleaned words, only when a moderator did not hide them and the report
    filter did not hold or flag them (final review 20 Nov 2026); otherwise no words."""
    ev = await repo.load_events(conn, repo.events_select().where(t.events.c.id == event_id))
    if not ev or filter_reasons(ev[0].review.reasons):
        return None
    if ev[0].report_type == ReportType.FEED_ITEM:
        return None   # a publisher's or agency's words are never copied (Omar 26 Nov 2026)
    fa, fe = t.fast_alerts, t.fast_alert_events
    hidden = (await conn.execute(select(fa.c.id).join(fe, fe.c.fast_alert_id == fa.c.id).where(
        fe.c.event_id == event_id, fa.c.text_hidden.is_(True)).limit(1))).first()
    return None if hidden else clean_public_text(ev[0].text.cleaned)


async def alert_page(conn: Conn, settings: Settings, rules: AlertRules,
                     registry: dict[str, SourceConfig], taxonomy: Taxonomy, alert_id: str,
                     lang: str | None = None) -> dict[str, Any]:
    notice = rules.raw["hindi"]["coverage_notice"] if lang == "hi" else rules.coverage_notice
    base = {"notice": " ".join(notice.split())}

    # A moderator-published incident.
    i = t.incidents
    incs = await repo.load_incidents(conn, select(i).where(i.c.id == alert_id))
    if incs:
        inc = incs[0]
        public = await conn.execute(select(i.c.id).where(
            and_(i.c.id == alert_id, active_published_incidents(settings))))
        if public.first() is None:
            raise Gone
        return {**await _incident_page(conn, rules, taxonomy, inc, lang), **base}

    # An unverified group (or the incident that replaced it).
    fa = t.fast_alerts
    group = (await conn.execute(select(fa).where(fa.c.id == alert_id))).mappings().first()
    if group is not None:
        if group["status"] == "confirmed" and group["incident_id"]:
            replaced = await repo.load_incidents(conn, select(i).where(
                and_(i.c.id == group["incident_id"], active_published_incidents(settings))))
            if replaced:
                page = await _incident_page(conn, rules, taxonomy, replaced[0], lang)
                return {**page, "replaced_by": replaced[0].id, **base}
            raise Gone
        shown = await feed_items(conn, settings, rules, taxonomy, lang, group_ids=[alert_id])
        if not shown:
            raise Gone   # cancelled, expired, hidden after 6 h, or the switch is off
        lines = await _group_lines(conn, rules, alert_id, lang or "en")
        lines.sort(key=lambda x: x["at"], reverse=True)
        return {**shown[0], "description": shown[0]["text"], "timeline": lines, **base}

    # An API suggestion (2 Dec 2026): official warning, fire, earthquake or news.
    evs = await repo.load_events(conn, repo.events_select().where(
        t.events.c.id == alert_id, displayable_feed_filter(settings, rules)))
    if evs:
        ev = evs[0]
        backed = await corroborating_sources(conn, settings, rules, [ev])
        item = suggestion_item(ev, rules, taxonomy, lang, backed.get(ev.id))
        at = ev.timestamps.event_time or ev.timestamps.received_at
        # News: never the article's words (hard rule 3) - only the moderator's summary.
        words = item["summary"] if item["source_kind"] == "news" else \
            (item["summary"] or ev.text.cleaned)
        return {**item, "description": words, "district": ev.location.district,
                "timeline": [_line(at, item["label"])], **base}
    raise NotFound

