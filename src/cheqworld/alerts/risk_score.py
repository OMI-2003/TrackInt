"""Risk score 0-100 with its reasons (Part A, approved by Omar 19 Nov 2026).

The score is the sum of the listed factors, each shown with its points (spec: "avoid opaque
all-hazard scores; show component factors"), clamped to 0-100. Numbers and texts come from
config/alert_rules.yaml -> risk_score. Nothing here ever says "safe" or "clear".
"""

from typing import Any

from cheqworld.alerts.i18n import pick
from cheqworld.alerts.severity import level_name
from cheqworld.config_files import AlertRules


def _band(rules: AlertRules, score: int) -> dict:
    return next(b for b in rules.risk_score["bands"] if score <= b["max"])


def risk(rules: AlertRules, *, severity: str, verified: bool, official: bool, people: int,
         unconfirmed_hours: float, timing: str, lang: str = "en",
         community: bool = True) -> dict[str, Any]:
    """community=False for items a person or an agency already stands behind (published
    incidents, satellite detections): no "reported by N people" / "unconfirmed" factors."""
    cfg = rules.risk_score
    texts = cfg["reason_texts"]

    def reason(key: str, points: int, **kw) -> dict[str, Any]:
        return {"text": pick(texts[key], lang).format(**kw), "points": int(points)}

    reasons = [reason("base", cfg["base"][severity], level=level_name(rules, severity, lang))]
    if verified:
        reasons.append(reason("verified", cfg["verified"]))
    if official:
        reasons.append(reason("official", cfg["official"]))
    if community and not verified and not official:
        if people <= 1:
            reasons.append(reason("single_person", cfg["single_person"]))
        else:
            extra = min((people - 1) * cfg["per_extra_person"], cfg["extra_person_cap"])
            reasons.append(reason("extra_people", extra, count=people - 1))
        if unconfirmed_hours >= float(rules.fast_alerts["unconfirmed_after_hours"]):
            reasons.append(reason("unconfirmed", cfg["unconfirmed"],
                                  hours=int(unconfirmed_hours)))
    if timing == "POST":
        reasons.append(reason("timing_post", cfg["timing_post"]))
    score = max(0, min(100, sum(r["points"] for r in reasons)))
    band = _band(rules, score)
    return {"score": score, "band": band["id"], "band_name": pick(band["names"], lang),
            "reasons": [r for r in reasons if r["points"] != 0]}
