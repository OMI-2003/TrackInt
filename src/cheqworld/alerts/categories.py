"""Category rules (Omar 1 Dec 2026): a report or alert may have several categories.

- The most serious one LEADS (title, icon, public topic): `severity.main_category`, the same
  order the severity rules use (config/alert_rules.yaml -> severity.defaults); ties keep the
  order given. The others follow, most serious first, then in taxonomy order (so cutting a
  list to MAX_CATEGORIES drops the least serious).
- `other` (the taxonomy fallback) only when nothing else fits.
- At most MAX_CATEGORIES per item.
- The public list (names EN/HI, topic, level) is built from the config files, so a new category
  is a config change only (taxonomy.yaml + fast_alerts.hazard_names + severity.defaults).
"""

from typing import Any

from cheqworld.alerts.severity import LEVELS, default_level, main_category
from cheqworld.config_files import AlertRules, Taxonomy

MAX_CATEGORIES = 4


class CategoryError(ValueError):
    """A category list the moderator sent cannot be used (plain-English message)."""


def known_ids(taxonomy: Taxonomy) -> list[str]:
    return [c.id for c in taxonomy.categories] + [taxonomy.fallback]


def order_categories(rules: AlertRules, taxonomy: Taxonomy, ids: list[str]) -> list[str]:
    """Without duplicates, `other` only when alone, the leading (most serious) one first."""
    seen = list(dict.fromkeys(i for i in ids if i))
    real = [i for i in seen if i != taxonomy.fallback]
    if not real:
        return [taxonomy.fallback] if seen else []
    lead = main_category(rules, real)
    position = {c: n for n, c in enumerate(known_ids(taxonomy))}
    rest = sorted((i for i in real if i != lead),
                  key=lambda i: (-LEVELS.index(default_level(rules, i)),
                                 position.get(i, len(position))))
    return [lead, *rest]


def capped(rules: AlertRules, taxonomy: Taxonomy, ids: list[str]) -> list[str]:
    """Ordered and cut to MAX_CATEGORIES (the least serious drop off)."""
    return order_categories(rules, taxonomy, ids)[:MAX_CATEGORIES]


def group_categories(row: dict) -> list[str]:
    """A group's categories; groups from before 1 Dec 2026 have none stored = [hazard]."""
    return list(row.get("categories") or [row["hazard"]])


def warned_hazard(row: dict) -> str:
    """The hazard named in a group's push (follow-ups must match what people were told)."""
    return row.get("pushed_hazard") or row["hazard"]


def check_categories(taxonomy: Taxonomy, ids: list[str] | None) -> list[str] | None:
    """A moderator's list: 1 to MAX_CATEGORIES known ids (duplicates count once). None (not
    sent) passes through unchanged."""
    if ids is None:
        return None
    unique = list(dict.fromkeys(ids))
    if not unique:
        raise CategoryError("Choose at least one category")
    known = set(known_ids(taxonomy))
    for i in unique:
        if i not in known:
            raise CategoryError(f"Unknown category '{i}'")
    if len(unique) > MAX_CATEGORIES:
        raise CategoryError(f"At most {MAX_CATEGORIES} categories")
    return unique


def topics_of(taxonomy: Taxonomy, ids: list[str]) -> set[str]:
    return {taxonomy.topic_of(i) for i in ids}


def category_list(rules: AlertRules, taxonomy: Taxonomy) -> dict[str, Any]:
    """Every topic and category with English and Hindi names (GET /v1/categories)."""
    names = rules.fast_alerts["hazard_names"]

    def entry(cid: str, topic: str) -> dict[str, Any]:
        n = names.get(cid) or {"en": cid, "hi": cid}
        return {"id": cid, "topic": topic, "names": {"en": n["en"], "hi": n["hi"]},
                "level": default_level(rules, cid)}

    categories = [entry(c.id, taxonomy.topic_of(c.id)) for c in taxonomy.categories]
    categories.append(entry(taxonomy.fallback, "other"))
    return {"topics": [{"id": t.id, "names": dict(t.names)} for t in taxonomy.topics],
            "categories": categories, "fallback": taxonomy.fallback,
            "max_per_item": MAX_CATEGORIES}
