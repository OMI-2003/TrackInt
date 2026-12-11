"""Severity levels (Part A, approved by Omar 19 Nov 2026): rules SUGGEST, a moderator confirms.

All numbers and word lists come from config/alert_rules.yaml -> severity.
"""

from cheqworld.alerts.i18n import pick
from cheqworld.classification.keywords import _en_pattern
from cheqworld.config_files import AlertRules
from cheqworld.core.text import nfc

LEVELS = ("low", "moderate", "high", "critical")


def _rank(level: str) -> int:
    return LEVELS.index(level)


def default_level(rules: AlertRules, category: str) -> str:
    for level, cats in rules.severity["defaults"].items():
        if category in cats:
            return level
    return "low"


def main_category(rules: AlertRules, categories: list[str]) -> str | None:
    """The most severe category (ties keep the given order); None for no categories."""
    if not categories:
        return None
    return max(categories, key=lambda c: (_rank(default_level(rules, c)),
                                          -categories.index(c)))


def _has_casualty_words(rules: AlertRules, text: str) -> bool:
    words = rules.severity["casualty_words"]
    text = nfc(text or "")
    lowered = text.casefold()
    latin = words.get("en", []) + words.get("hinglish", [])
    return (any(_en_pattern(w).search(lowered) for w in latin)
            or any(nfc(w) in text for w in words.get("hi", [])))


def suggest_for_report(rules: AlertRules, categories: list[str], text: str) -> str:
    main = main_category(rules, categories)
    if main is None:
        return "low"
    level = _rank(default_level(rules, main))
    if (set(categories) & set(rules.severity["escalate_with"]) and main not in
            rules.severity["escalate_with"]) or _has_casualty_words(rules, text):
        level += 1
    return LEVELS[min(level, len(LEVELS) - 1)]


def for_cap(rules: AlertRules, cap_severity: str | None) -> str:
    return rules.severity["cap"].get(cap_severity or "Unknown", "low")


def for_earthquake(rules: AlertRules, magnitude: float | None) -> str:
    if magnitude is None:
        return "low"
    for level in ("critical", "high", "moderate"):
        if magnitude >= float(rules.severity["earthquake"][level]):
            return level
    return "low"


def for_gdacs(rules: AlertRules, alert_level: str | None) -> str:
    return rules.severity["gdacs"].get(alert_level or "Green", "low")


def for_satellite(rules: AlertRules) -> str:
    return rules.severity["satellite_fire"]


def level_name(rules: AlertRules, level: str, lang: str = "en") -> str:
    return pick(rules.severity["names"][level], lang)
