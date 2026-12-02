"""Public alert items with severity, risk, topic and distance (Part A, approved by Omar
19 Nov 2026). Shared by the feed (/v1/alerts) and the alert page (/v1/alerts/{id}).

Every builder keeps the keys the feed had before Part A, and adds `severity`, `risk`, `topic`.
`lang` None keeps today's texts (bilingual where they were); 'en' / 'hi' gives one language.
"""

from typing import Any

from cheqworld.alerts.categories import order_categories
from cheqworld.alerts.i18n import pick
from cheqworld.alerts.risk_score import risk
from cheqworld.alerts.severity import (
    for_cap,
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
    level = inc.severity or suggest_for_report(rules, inc.categories,
                                               f"{inc.title} {inc.summary or ''}")
    label = inc.publish_label or ""
    if lang == "hi":
        label = rules.raw["hindi"]["publish_labels"].get(str(inc.state), label)
    return {
        "kind": AlertKind.MODERATED_INCIDENT,
        "id": inc.id,
        "label": _label(label, inc.is_mock, rules),
        "title": inc.title,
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
