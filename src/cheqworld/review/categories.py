"""Categories on moderator cards (Omar 1 Dec 2026): each report's suggested categories,
ordered so the most serious leads, plus (Task 4) the AI model's own pick."""

from collections import defaultdict
from typing import Any

from sqlalchemy import select

from cheqworld.alerts.categories import order_categories
from cheqworld.config_files import AlertRules, Taxonomy
from cheqworld.db import Conn
from cheqworld.db import tables as t


async def category_facts(conn: Conn, rules: AlertRules, taxonomy: Taxonomy,
                         event_ids: list[str]) -> dict[str, dict[str, Any]]:
    """{event_id: {"categories": [...], "model_pick": ...}} for the given reports."""
    ids = [i for i in dict.fromkeys(event_ids) if i]
    if not ids:
        return {}
    ec = t.event_categories
    labels: dict[str, list[str]] = defaultdict(list)
    for event_id, label in await conn.execute(
            select(ec.c.event_id, ec.c.label).where(ec.c.event_id.in_(ids))
            .order_by(ec.c.event_id, ec.c.position)):
        labels[event_id].append(label)
    return {i: {"categories": order_categories(rules, taxonomy, labels.get(i, []))
                or [taxonomy.fallback],
                "model_pick": None}
            for i in ids}
