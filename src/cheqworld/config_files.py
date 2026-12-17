"""Loaders for the versioned YAML files in `config/`."""

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from cheqworld.core.text import nfc


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass(frozen=True)
class Category:
    id: str
    group: str
    high_impact: bool
    keywords_en: tuple[str, ...]
    keywords_hi: tuple[str, ...]


@dataclass(frozen=True)
class Topic:
    """One of the 8 public topic groups (Part A, Omar 19 Nov 2026); names in en + hi."""
    id: str
    names: dict[str, str]


@dataclass(frozen=True)
class Taxonomy:
    version: str
    fallback: str
    categories: tuple[Category, ...]
    topics: tuple[Topic, ...] = ()
    category_topics: dict[str, str] = field(default_factory=dict)

    def topic_of(self, category_id: str) -> str:
        """Public topic of a category; unknown categories (and the fallback) are 'other'."""
        return self.category_topics.get(category_id, "other")

    def get(self, category_id: str) -> Category | None:
        return next((c for c in self.categories if c.id == category_id), None)

    def is_high_impact(self, category_id: str) -> bool:
        cat = self.get(category_id)
        return bool(cat and cat.high_impact)

    @property
    def ids(self) -> set[str]:
        return {c.id for c in self.categories} | {self.fallback}


def load_taxonomy(config_dir: Path) -> Taxonomy:
    data = load_yaml(config_dir / "taxonomy.yaml")
    cats = tuple(
        Category(
            id=c["id"],
            group=c.get("group", "other"),
            high_impact=bool(c.get("high_impact", False)),
            # Latin-script keywords: English plus Hinglish (Hindi written in Latin letters).
            keywords_en=tuple(nfc(k) for k in (c.get("keywords", {}).get("en", [])
                                              + c.get("keywords", {}).get("hinglish", []))),
            keywords_hi=tuple(nfc(k) for k in c.get("keywords", {}).get("hi", [])),
        )
        for c in data.get("categories", [])
    )
    topics = tuple(Topic(id=t["id"], names=dict(t["names"])) for t in data.get("topics", []))
    return Taxonomy(version=str(data["version"]), fallback=data.get("fallback_category", "other"),
                    categories=cats, topics=topics,
                    category_topics={c["id"]: c.get("topic", "other")
                                     for c in data.get("categories", [])})


@dataclass(frozen=True)
class SourceConfig:
    id: str
    name: str
    source_type: str
    task: str
    access: str
    implemented: bool
    poll_interval_minutes: int | None
    stale_after_minutes: int | None
    attribution: str | None
    reference: str | None
    pending: str | None
    # Licence gate (11 Dec 2026): open / attribution run when enabled; gated / non_commercial
    # also need their id in SOURCES_TERMS_ACCEPTED. licence_checked = date the terms were read.
    licence: str | None = None
    licence_checked: str | None = None
    name_hi: str | None = None   # Hindi name for public pages (browser check 14 Dec 2026)
    attribution_hi: str | None = None


# Licence statuses (idea from TraQint's adapter contract, credit A. Chakraborty).
LICENCES = ("open", "attribution", "gated", "non_commercial")
NEEDS_ACCEPTANCE = frozenset({"gated", "non_commercial"})


def load_sources(config_dir: Path) -> dict[str, SourceConfig]:
    data = load_yaml(config_dir / "sources.yaml")
    return {
        s["id"]: SourceConfig(
            id=s["id"],
            name=s["name"],
            source_type=s["source_type"],
            task=s.get("task", ""),
            access=s["access"],
            implemented=bool(s.get("implemented", False)),
            poll_interval_minutes=s.get("poll_interval_minutes"),
            stale_after_minutes=s.get("stale_after_minutes"),
            attribution=s.get("attribution"),
            reference=s.get("reference"),
            pending=s.get("pending"),
            licence=s.get("licence"),
            licence_checked=str(s["licence_checked"]) if s.get("licence_checked") else None,
            name_hi=s.get("name_hi"),
            attribution_hi=s.get("attribution_hi"),
        )
        for s in data.get("sources", [])
    }


@dataclass(frozen=True)
class AlertRules:
    version: str
    auto_display: tuple[dict[str, str], ...]
    publish_labels: dict[str, str]
    mock_label_prefix: str
    coverage_notice: str
    facility_notice: str
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def fast_alerts(self) -> dict[str, Any]:
        return self.raw["fast_alerts"]

    @property
    def severity(self) -> dict[str, Any]:
        return self.raw["severity"]

    @property
    def risk_score(self) -> dict[str, Any]:
        return self.raw["risk_score"]

    @property
    def unverified(self) -> dict[str, Any]:
        return self.raw["unverified"]

    @property
    def review_queue(self) -> dict[str, Any]:
        return self.raw["review_queue"]

    @property
    def needs_me_now(self) -> dict[str, Any]:
        return self.raw["needs_me_now"]

    @property
    def moderator_hints(self) -> dict[str, Any]:
        return self.raw["moderator_hints"]

    @property
    def rewards(self) -> dict[str, Any]:
        return self.raw["rewards"]

    @property
    def api_suggestions(self) -> dict[str, Any]:
        return self.raw["api_suggestions"]

    @property
    def verification(self) -> dict[str, Any]:
        return self.raw["verification"]

    @property
    def confirmed_alerts(self) -> dict[str, Any]:
        return self.raw["confirmed_alerts"]

    @property
    def basis_chips(self) -> dict[str, dict[str, str]]:
        return self.raw["basis_chips"]

    def auto_display_rule(self, source_type: str) -> dict[str, str] | None:
        return next((r for r in self.auto_display if r["source_type"] == source_type), None)


@lru_cache(maxsize=8)
def load_alert_rules(config_dir: Path) -> AlertRules:
    """Cached: read once per process (restart the API and worker after editing the file)."""
    data = load_yaml(config_dir / "alert_rules.yaml")
    return AlertRules(
        version=str(data["version"]),
        auto_display=tuple(data.get("auto_display", [])),
        publish_labels=data.get("publish_labels", {}),
        mock_label_prefix=data.get("mock_label_prefix", "MOCK DATA. "),
        coverage_notice=" ".join(data.get("coverage_notice", "").split()),
        facility_notice=" ".join(data.get("facility_notice", "").split()),
        raw=data,
    )


def _pair(value: Any) -> tuple[float, float] | None:
    return None if value is None else tuple(float(x) for x in value)


@dataclass(frozen=True)
class TravelMode:
    """routing.yaml `modes`: one way to travel (16 Dec 2026). Car / bike: engine time x factor;
    walk: distance / speed."""
    costing: str                                         # Valhalla profile
    time_factor_hill: tuple[float, float] | None = None
    time_factor_plains: tuple[float, float] | None = None
    speed_kmh_hill: tuple[float, float] | None = None    # slow, fast
    speed_kmh_plains: tuple[float, float] | None = None
    max_km: float | None = None                          # longest straight-line trip


@dataclass(frozen=True)
class FewerHazardsRules:
    """routing.yaml `fewer_hazards`: how the fewest-known-hazards route is chosen."""
    avoid_other_reports_m: int = 300
    avoid_source_kinds: dict[str, int] = field(default_factory=dict)
    max_extra_time: float = 2.0
    blocking_extra: float = 10.0
    verified_factor: float = 1.0
    weights: dict[str, float] = field(default_factory=dict)
    severity: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class RoutingRules:
    """config/routing.yaml: travel modes, what a route goes around, how the fewest-known-hazards
    route is chosen and the journey texts (EN/HI). Journey planner, 2 + 16 Dec 2026."""
    version: str
    route_around: dict[str, int]
    rounding_margin_m: int
    max_exclude_perimeter_m: int
    max_exclude_vertices: int
    hill_districts: frozenset[str]
    texts: dict[str, dict[str, str]]
    modes: dict[str, TravelMode] = field(default_factory=dict)
    fewer_hazards: FewerHazardsRules = field(default_factory=FewerHazardsRules)
    # treks (16 Dec 2026): walking part when the start/destination is this far from the road
    walk_min_gap_m: int = 1000
    walk_max_km: float = 40.0
    walk_speed_kmh: tuple[float, float] = (2.0, 3.0)      # slow, fast
    walk_max_hiking_difficulty: int = 3

    def text(self, key: str, lang: str, **values: str) -> str:
        pair = self.texts[key]
        return pair.get(lang, pair["en"]).format(**values)


@lru_cache(maxsize=8)
def load_routing_rules(config_dir: Path) -> RoutingRules:
    """Cached: read once per process (restart the API after editing the file)."""
    data = load_yaml(config_dir / "routing.yaml")
    walk = data.get("walk") or {}
    fewer = data.get("fewer_hazards") or {}
    texts = {k: {lang: " ".join(str(v).split()) for lang, v in pair.items()}
             for k, pair in data["texts"].items()}
    return RoutingRules(
        version=str(data["version"]),
        route_around={str(k): int(v) for k, v in data["route_around"].items()},
        rounding_margin_m=int(data["rounding_margin_m"]),
        max_exclude_perimeter_m=int(data["max_exclude_perimeter_m"]),
        max_exclude_vertices=int(data.get("max_exclude_vertices", 100)),
        hill_districts=frozenset(data["hill_districts"]),
        texts=texts,
        modes={str(name): TravelMode(
            costing=str(m["costing"]),
            time_factor_hill=_pair(m.get("time_factor_hill")),
            time_factor_plains=_pair(m.get("time_factor_plains")),
            speed_kmh_hill=_pair(m.get("speed_kmh_hill")),
            speed_kmh_plains=_pair(m.get("speed_kmh_plains")),
            max_km=None if m.get("max_km") is None else float(m["max_km"]))
            for name, m in data["modes"].items()},
        fewer_hazards=FewerHazardsRules(
            avoid_other_reports_m=int(fewer.get("avoid_other_reports_m", 300)),
            avoid_source_kinds={str(k): int(v) for k, v in
                                (fewer.get("avoid_source_kinds") or {}).items()},
            max_extra_time=float(fewer.get("max_extra_time", 2.0)),
            blocking_extra=float(fewer.get("blocking_extra", 10)),
            verified_factor=float(fewer.get("verified_factor", 1.0)),
            weights={str(k): float(v) for k, v in (fewer.get("weights") or {}).items()},
            severity={str(k): float(v) for k, v in (fewer.get("severity") or {}).items()}),
        walk_min_gap_m=int(walk.get("min_gap_m", 1000)),
        walk_max_km=float(walk.get("max_km", 40)),
        walk_speed_kmh=tuple(float(x) for x in walk.get("speed_kmh", (2.0, 3.0))),
        walk_max_hiking_difficulty=int(walk.get("max_hiking_difficulty", 3)),
    )


def load_model_register(config_dir: Path) -> list[dict[str, Any]]:
    return load_yaml(config_dir / "model_register.yaml").get("models", [])


@dataclass(frozen=True)
class LandmarkRule:
    """One `landmark_kinds` line: every tag present with one of its values, none of `not_tags`."""
    kind: str
    tags: dict[str, frozenset[str]]
    not_tags: dict[str, frozenset[str]]


@dataclass(frozen=True)
class PlaceRules:
    ignore: frozenset[str]
    big_kinds: frozenset[str]
    small_kinds: frozenset[str]
    # place search (16 Dec 2026): landmarks and towns outside Uttarakhand, search only
    landmark_kinds: tuple[LandmarkRule, ...] = ()
    landmark_skip_names: frozenset[str] = frozenset()
    # lon_min, lat_min, lon_max, lat_max
    search_box: tuple[float, float, float, float] | None = None
    outside_kinds: frozenset[str] = frozenset()


def _tag_values(spec: dict[str, Any] | None) -> dict[str, frozenset[str]]:
    """YAML reads `yes` as True: tag values are always OSM text ("yes")."""
    def word(v: Any) -> str:
        return {True: "yes", False: "no"}.get(v, str(v)) if isinstance(v, bool) else str(v)
    return {str(k): frozenset(word(x) for x in (v if isinstance(v, list) else [v]))
            for k, v in (spec or {}).items()}


@lru_cache(maxsize=8)
def load_place_rules(config_dir: Path) -> PlaceRules:
    """config/places.yaml: everyday words never matched as places; bigger places win; landmark
    kinds for place search."""
    from cheqworld.core.text import nfc

    data = load_yaml(config_dir / "places.yaml")
    words = [w for lang in data.get("ignore_words", {}).values() for w in lang]
    box = data.get("search_box")
    return PlaceRules(
        ignore=frozenset(nfc(str(w)).casefold() for w in words),
        big_kinds=frozenset(data.get("big_kinds", [])),
        small_kinds=frozenset(data.get("small_kinds", [])),
        landmark_kinds=tuple(LandmarkRule(kind=str(r["kind"]), tags=_tag_values(r.get("tags")),
                                          not_tags=_tag_values(r.get("not")))
                             for r in data.get("landmark_kinds", [])),
        landmark_skip_names=frozenset(nfc(str(w)).casefold()
                                      for w in data.get("landmark_skip_names", [])),
        search_box=tuple(float(x) for x in box) if box else None,
        outside_kinds=frozenset(data.get("outside_kinds", [])))


@dataclass(frozen=True)
class ScreeningRules:
    """config/screening.yaml (report filter, approved by Omar 19 Nov 2026; HOLD + FLAG 20 Nov)."""
    version: str
    min_letters: int
    sender_count: int
    sender_days: int
    lists: dict[str, dict[str, tuple[str, ...]]]
    model_questions: dict[str, str]          # name -> question sentence (config order)
    model_flag_at: dict[str, float] = field(default_factory=dict)
    model_hold_at: dict[str, float] = field(default_factory=dict)
    allow: frozenset[str] = frozenset()
    allow_latin: tuple[str, ...] = ()
    whole_word_hi: frozenset[str] = frozenset()
    sender_reasons: frozenset[str] = frozenset({"fake", "abusive"})
    campaign_copies: int = 3
    campaign_minutes: int = 10


class ScreeningConfigError(ValueError):
    """config/screening.yaml is missing something (the message names it)."""


SCREENING_LISTS = ("abuse", "always_hold", "identity", "conflict", "blame_after", "blame_before",
                   "fillers", "threat", "rumour", "chain", "prediction")


def _check_screening(data) -> None:
    if not isinstance(data, dict):
        raise ScreeningConfigError("screening.yaml: not a mapping")
    for key in ("version", "min_letters", "sender_history", "campaign", "lists",
                "model_questions"):
        if key not in data:
            raise ScreeningConfigError(f"screening.yaml: missing '{key}'")
    for key in ("count", "days", "reasons"):
        if key not in (data["sender_history"] or {}):
            raise ScreeningConfigError(f"screening.yaml: missing 'sender_history.{key}'")
    for name in SCREENING_LISTS:
        langs = (data["lists"] or {}).get(name)
        if not isinstance(langs, dict):
            raise ScreeningConfigError(f"screening.yaml: missing list 'lists.{name}'")
        for lang in ("en", "hi", "hinglish"):
            if not isinstance(langs.get(lang), list):
                raise ScreeningConfigError(f"screening.yaml: 'lists.{name}.{lang}' must be a list")
    for name, q in (data["model_questions"] or {}).items():
        if not isinstance(q, dict) or not {"question", "flag_at", "hold_at"} <= set(q):
            raise ScreeningConfigError(
                f"screening.yaml: 'model_questions.{name}' needs question, flag_at and hold_at")


@lru_cache(maxsize=8)
def load_screening(config_dir: Path) -> ScreeningRules:
    """Cached: read once per process (restart the API and the worker after editing). Raises
    ScreeningConfigError naming what is missing."""
    from cheqworld.screening.rules import normalize

    data = load_yaml(config_dir / "screening.yaml")
    _check_screening(data)
    lists = {
        name: {"en": tuple(normalize(w) for w in langs.get("en", [])),
               "hinglish": tuple(normalize(w) for w in langs.get("hinglish", [])),
               "hi": tuple(nfc(w) for w in langs.get("hi", []))}
        for name, langs in data["lists"].items()
    }
    history, campaign, questions = data["sender_history"], data["campaign"], \
        data["model_questions"]
    return ScreeningRules(
        version=str(data["version"]), min_letters=int(data["min_letters"]),
        sender_count=int(history["count"]), sender_days=int(history["days"]), lists=lists,
        model_questions={k: v["question"] for k, v in questions.items()},
        model_flag_at={k: float(v["flag_at"]) for k, v in questions.items()},
        model_hold_at={k: float(v["hold_at"]) for k, v in questions.items()},
        allow=frozenset(nfc(w) for w in data.get("allow", [])),
        allow_latin=tuple(normalize(w) for w in data.get("allow_latin", [])),
        whole_word_hi=frozenset(nfc(w) for w in data.get("whole_word_hi", [])),
        sender_reasons=frozenset(history["reasons"]),
        campaign_copies=int(campaign["copies"]), campaign_minutes=int(campaign["minutes"]))
