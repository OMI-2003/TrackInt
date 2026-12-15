"""The area an alert affects (Omar 15 Dec 2026: a big calamity must not look like one dot).

- An official warning for a district (IMD district warnings) covers that whole district.
- Every other alert with a place: a circle around it, sized by its leading hazard and its
  severity (config/alert_rules.yaml `affected_area`; a new hazard = one line there).
A rough "who should take care" area for the map, never a measured footprint; it leaves the map
with the alert (only present and future calamities are shown).
"""

from typing import Any

from cheqworld.config_files import AlertRules


def district_area(district: str | None) -> dict[str, Any] | None:
    return {"type": "districts", "districts": [district]} if district else None


def affected_area(item: dict[str, Any], rules: AlertRules) -> dict[str, Any] | None:
    """Circle for a feed item that has a point: radius_km[leading category] (or default_km)
    x severity_factor[level]; None without a point."""
    loc = item.get("location")
    kind = loc.get("type") if isinstance(loc, dict) else getattr(loc, "type", None)
    if kind != "Point":    # a GeoPoint model or its JSON form
        return None
    cfg = rules.raw.get("affected_area") or {}
    cats = item.get("categories") or []
    km = float((cfg.get("radius_km") or {}).get(cats[0] if cats else "", cfg.get("default_km", 3)))
    level = ((item.get("severity") or {}).get("level")) or "moderate"
    factor = float((cfg.get("severity_factor") or {}).get(level, 1.0))
    return {"type": "circle", "radius_m": round(km * factor * 1000)}
