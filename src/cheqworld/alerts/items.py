"""Public alert items with severity, risk, topic and distance (Part A, approved by Omar
19 Nov 2026). Shared by the feed (/v1/alerts) and the alert page (/v1/alerts/{id}).

Every builder keeps the keys the feed had before Part A, and adds `severity`, `risk`, `topic`.
`lang` None keeps today's texts (bilingual where they were); 'en' / 'hi' gives one language.
"""

from typing import Any

from cheqworld.alerts.areas import district_area
from cheqworld.alerts.categories import order_categories
from cheqworld.alerts.i18n import pick
from cheqworld.alerts.risk_score import risk
from cheqworld.alerts.severity import (
    LEVELS,
    for_cap,
    for_earthquake,
    for_gdacs,
    for_satellite,
    main_category,
    suggest_for_report,
)
from cheqworld.config_files import AlertRules, Taxonomy
from cheqworld.core.enums import AlertKind
from cheqworld.core.geo import coarse_point, haversine_m

VERIFIED_STATES = ("verified", "updated", "corrected")


def topic_obj(taxonomy: Taxonomy, topic_id: str, lang: str | None) -> dict[str, str]:
    topic = next((x for x in taxonomy.topics if x.id == topic_id), None)
    name = pick(topic.names, lang or "en") if topic else topic_id
    return {"id": topic_id, "name": name}


def _topic_of(rules: AlertRules, taxonomy: Taxonomy, categories: list[str]) -> str:
    main = main_category(rules, [c for c in categories if c != taxonomy.fallback])
    return taxonomy.topic_of(main) if main else "other"


def _label(text: str, is_mock: bool, rules: AlertRules) -> str:
    return (rules.mock_label_prefix + text) if is_mock else text


def incident_item(inc, rules: AlertRules, taxonomy: Taxonomy, lang: str | None) -> dict:
    from cheqworld.review.service import localized_title

    level = inc.severity or suggest_for_report(rules, inc.categories,
                                               f"{inc.title} {inc.summary or ''}")
    label = inc.publish_label or ""
    if lang == "hi":
        label = rules.raw["hindi"]["publish_labels"].get(str(inc.state), label)
    return {
        "kind": AlertKind.MODERATED_INCIDENT,
        "id": inc.id,
        "verification": "verified",   # confirmed by a moderator (16 Dec 2026)
        "verified_by": "moderator",
        "corroborated_by": [],
        "label": _label(label, inc.is_mock, rules),
        "title": localized_title(rules, inc.title, inc.categories, lang),
        "state": inc.state,
        "timing": inc.timing,
        # Always the most serious first, 'other' only alone (review 2 Dec 2026): incidents
        # from before 1 Dec, or made through the generic API, may store another order.
        "categories": order_categories(rules, taxonomy, inc.categories),
        # About 1 km: an incident starts at its first report's exact GPS point (audit 30 Nov).
        "location": coarse_point(inc.location),
        "place_name": inc.place_name,
        "updated_at": inc.updated_at,
        "evidence_count": len(inc.evidence),
        "is_mock": inc.is_mock,
        "severity": {"level": level,
                     "source": "confirmed" if inc.severity_source == "confirmed"
                     else "suggested"},
        "risk": risk(rules, severity=level, verified=str(inc.state) in VERIFIED_STATES,
                     official=False, people=len(inc.evidence), unconfirmed_hours=0,
                     timing=str(inc.timing), lang=lang or "en", community=False),
        "topic": topic_obj(taxonomy, _topic_of(rules, taxonomy, inc.categories), lang),
    }


def event_item(ev, rule: dict, rules: AlertRules, taxonomy: Taxonomy,
               lang: str | None) -> dict:
    """Official warning or satellite detection (shown without review, if permitted)."""
    official = rule["kind"] == AlertKind.OFFICIAL_WARNING
    label = rule["label"]
    if lang == "hi":
        label = rules.raw["hindi"]["auto_display"].get(str(rule["kind"]), label)
    categories = [c.label for c in ev.categories]
    level = for_cap(rules, ev.extra.get("severity")) if official else for_satellite(rules)
    topic = _topic_of(rules, taxonomy, categories) if official else "fire"
    return {
        "kind": rule["kind"],
        "id": ev.id,
        "label": _label(label.format(source_name=ev.source.name), ev.is_mock, rules),
        "title": ev.text.cleaned[:200],
        "state": "not_verified",
        "timing": ev.timing.classification,
        "categories": order_categories(rules, taxonomy, categories),
        "location": ev.location.point,
        "area_description": ev.location.area_description,
        "source": {"name": ev.source.name, "attribution": ev.source.attribution,
                   "url": ev.source.url},
        "original_url": ev.original_url,
        "timestamps": ev.timestamps,
        "is_mock": ev.is_mock,
        "severity": {"level": level, "source": "suggested"},
        "risk": risk(rules, severity=level, verified=False, official=official, people=1,
                     unconfirmed_hours=0, timing=str(ev.timing.classification),
                     lang=lang or "en", community=False),
        "topic": topic_obj(taxonomy, topic, lang),
    }


def _point_latlon(location) -> tuple[float, float] | None:
    if location is None:
        return None
    if isinstance(location, dict):
        lon, lat = location["coordinates"]
        return lat, lon
    return location.lat, location.lon


def add_distance(item: dict[str, Any], lat: float | None, lon: float | None) -> None:
    here = _point_latlon(item.get("location")) if lat is not None else None
    item["distance_m"] = round(haversine_m(lat, lon, *here), 1) if here else None


def suggestion_item(ev, rules: AlertRules, taxonomy: Taxonomy, lang: str | None,
                    corroborated_by: list[str] | None = None) -> dict:
    """An API item as a pin (Omar 2 Dec 2026): what the source says, with the moderator's updates
    (event.extra.suggestion) on top. News: the title is made by the system and the article's own
    words are never used. Verified (16 Dec 2026): a verified source (IMD, SACHET, USGS, EMSC) or
    a 2nd feed source nearby (`corroborated_by`, from verification.corroborating_sources);
    otherwise UNVERIFIED until a moderator confirms it."""
    from datetime import timedelta

    from cheqworld.alerts.service import suggestion_kind
    from cheqworld.alerts.verification import verification_of
    from cheqworld.review.service import default_title

    cfg = rules.api_suggestions
    kind = suggestion_kind(rules, ev.source.id, ev.source.type) or "news"
    edit = (ev.extra or {}).get("suggestion") or {}
    found = [c.label for c in ev.categories]
    if kind == "satellite_fire" and not [c for c in found if c != taxonomy.fallback]:
        found = ["fire"]
    cats = order_categories(rules, taxonomy, edit.get("categories") or found) \
        or [taxonomy.fallback]
    if kind == "official_warning":
        level = for_cap(rules, ev.extra.get("severity"))
    elif kind == "satellite_fire":
        level = for_satellite(rules)
    elif kind == "earthquake":
        level = for_earthquake(rules, ev.extra.get("magnitude"))
    elif kind == "disaster_alert":
        level = for_gdacs(rules, ev.extra.get("alert_level"))
    else:   # news: from its categories, never above news_max_severity (nobody checked it)
        cap = cfg["news_max_severity"]
        level = suggest_for_report(rules, cats, "")
        if LEVELS.index(level) > LEVELS.index(cap):
            level = cap
    level = edit.get("severity") or level
    loc = ev.location
    from cheqworld.journeys.places import plain_name

    # plain spelling, no OSM marks ("Haridwār" -> "Haridwar"; fix M, 14 Dec 2026)
    place = plain_name((loc.candidates[0].name if loc.candidates else None) or loc.district or "") \
        or None
    if edit.get("title"):
        title = edit["title"]
    elif kind in ("satellite_fire", "news"):
        title = default_title(rules, cats, place, "hi" if lang == "hi" else "en")
    elif isinstance((ev.extra or {}).get("titles"), dict):   # short EN + HI title (IMD, 14 Dec)
        title = ev.extra["titles"].get("hi" if lang == "hi" else "en") or ev.text.cleaned[:200]
    else:
        title = ev.text.cleaned[:200]
    language = "hi" if lang == "hi" else "en"
    # Official warnings name their sender briefly where the source gives it ("IMD"; fix H).
    sender = ((ev.extra or {}).get("sender_name") if kind == "official_warning" else None) \
        or ev.source.name
    corroborated_by = list(corroborated_by or [])
    verification, verified_by = verification_of(rules, ev.source.id, corroborated_by)

    def pin_label(lng: str) -> str:
        labels = rules.verification["labels"]
        if verified_by == "official_source":
            key = "measured_earthquake" if kind == "earthquake" else "official_source"
        elif verified_by == "two_sources":
            key = "two_sources_fire" if kind == "satellite_fire" else "two_sources"
        else:
            key = kind
        return labels[key][lng].format(source_name=sender,
                                       sources=", ".join([ev.source.name, *corroborated_by]))

    label = pin_label(language)
    if kind == "news" and str(ev.timing.classification) == "UNCLEAR":
        label += " " + cfg["unclear_time"][language]
    if edit:
        label += " " + cfg["updated"][language]
    if lang is None:   # both languages, like the other feed labels without `lang`
        label = label + " / " + pin_label("hi")
    received = ev.timestamps.received_at
    ends = ev.timestamps.expires_at if kind == "official_warning" else \
        received + timedelta(hours=float(cfg["hide_after_hours"]))
    topic = "fire" if kind == "satellite_fire" and not edit.get("categories") \
        else _topic_of(rules, taxonomy, cats)
    return {
        "kind": AlertKind.API_SUGGESTION,
        "source_kind": kind,
        "id": ev.id,
        "label": _label(label, ev.is_mock, rules),
        "title": title,
        "summary": edit.get("summary"),   # the moderator's own words only
        "state": "verified" if verification == "verified" else "not_verified",
        "verification": verification,
        "verified_by": verified_by,
        "corroborated_by": corroborated_by,
        "timing": ev.timing.classification,
        "categories": cats,
        "location": loc.point,
        "area_description": loc.area_description,
        # An official warning for a district covers the whole district (15 Dec 2026).
        **({"affected_area": district_area(loc.district,
                                           (ev.extra or {}).get("affected_districts"))}
           if kind == "official_warning" and (loc.district or (ev.extra or {}).get(
               "affected_districts")) else {}),
        "place_name": place,
        "source": {"id": ev.source.id, "name": ev.source.name,
                   "attribution": ev.source.attribution, "url": ev.source.url},
        # News: no article link (its address usually carries the headline words; review
        # 2 Dec 2026). The moderator still sees it in the report detail.
        "original_url": None if kind == "news" else ev.original_url,
        "timestamps": ev.timestamps,
        "ends_at": ends,
        "updated_by_moderator": bool(edit),
        "is_mock": ev.is_mock,
        "severity": {"level": level, "source": "confirmed" if edit.get("severity")
                     else "suggested"},
        # risk "verified" = confirmed by a moderator (its reason text says so): not for feed items
        "risk": risk(rules, severity=level, verified=False,
                     official=kind == "official_warning", people=1, unconfirmed_hours=0,
                     timing=str(ev.timing.classification), lang=lang or "en", community=False),
        "topic": topic_obj(taxonomy, topic, lang),
    }
