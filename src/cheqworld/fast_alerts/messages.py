"""Bilingual (English + Hindi) fast-alert texts from config/alert_rules.yaml -> fast_alerts."""

from typing import Any

from cheqworld.config_files import AlertRules


def hazard_names(rules: AlertRules, hazard: str) -> dict[str, str]:
    names = rules.fast_alerts["hazard_names"].get(hazard)
    return {"hazard_en": names["en"] if names else hazard,
            "hazard_hi": names["hi"] if names else hazard}


def text(rules: AlertRules, key: str, **values: Any) -> str:
    """'<English> / <Hindi>' for one text key, placeholders filled in."""
    t = rules.fast_alerts["texts"][key]
    return f"{t['en'].format(**values)} / {t['hi'].format(**values)}"


def push(rules: AlertRules, kind: str, *, hazard: str, place: str | None,
         count: int) -> tuple[str, str]:
    """(title, body) for kind 'alert', 'confirmed' or 'cancelled'."""
    values = {**hazard_names(rules, hazard), "place": place or "your area", "count": count}
    return text(rules, f"{kind}_title", **values), text(rules, f"{kind}_body", **values)
