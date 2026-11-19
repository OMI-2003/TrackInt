"""Bilingual (English + Hindi) fast-alert texts from config/alert_rules.yaml -> fast_alerts."""

from typing import Any

from cheqworld.config_files import AlertRules


def hazard_names(rules: AlertRules, hazard: str) -> dict[str, str]:
    names = rules.fast_alerts["hazard_names"].get(hazard)
    return {"hazard_en": names["en"] if names else hazard,
            "hazard_hi": names["hi"] if names else hazard}


def text(rules: AlertRules, key: str, lang: str | None = None, **values: Any) -> str:
    """'<English> / <Hindi>' for one text key, placeholders filled in; one language when
    `lang` is 'en' or 'hi' (Part A feed option)."""
    t = rules.fast_alerts["texts"][key]
    if lang in ("en", "hi"):
        return t[lang].format(**values)
    return f"{t['en'].format(**values)} / {t['hi'].format(**values)}"


def push(rules: AlertRules, kind: str, *, hazard: str, place: str | None,
         count: int) -> tuple[str, str]:
    """(title, body) for kind 'alert', 'confirmed' or 'cancelled'."""
    values = {**hazard_names(rules, hazard), "place": place or "your area", "count": count}
    return text(rules, f"{kind}_title", **values), text(rules, f"{kind}_body", **values)


def hours_since(created_at, now) -> int:
    return int((now - created_at).total_seconds() // 3600)


def feed_label(rules: AlertRules, *, count: int, hours: int, lang: str | None = None) -> str:
    """'still unconfirmed' once older than unconfirmed_after_hours."""
    if hours >= rules.fast_alerts["unconfirmed_after_hours"]:
        return text(rules, "feed_label_stale", lang, hours=hours)
    return text(rules, "feed_label", lang, count=count)


def parts(rules: AlertRules, kind: str, *, hazard: str, place: str | None,
          count: int) -> dict[str, str]:
    """English and Hindi title/body separately (push lets each device choose a language)."""
    values = {**hazard_names(rules, hazard), "place": place or "your area", "count": count}
    out = {}
    for field in ("title", "body"):
        t = rules.fast_alerts["texts"][f"{kind}_{field}"]
        out[f"{field}_en"] = t["en"].format(**values)
        out[f"{field}_hi"] = t["hi"].format(**values)
    return out
