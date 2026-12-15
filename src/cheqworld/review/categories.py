"""Categories on moderator cards (Omar 1 Dec 2026): each report's suggested categories,
ordered so the most serious leads, plus (Task 4) the AI model's own pick."""

from collections import defaultdict
from typing import Any

from sqlalchemy import select

from cheqworld.alerts.categories import order_categories
from cheqworld.config_files import AlertRules, Taxonomy
from cheqworld.db import Conn
from cheqworld.db import tables as t


def pick_of(extra: dict | None, categories: list[str], threshold: float) -> dict | None:
    """The AI model's own first pick for a report: label, score, sure (>= threshold) and
    ticked (among the suggested categories); None when the model gave no opinion."""
    top = (extra or {}).get("category_model_top") or []
    if not top:
        return None
    best = top[0]
    return {"label": best["label"], "score": best["score"],
            "sure": best["score"] >= threshold, "ticked": best["label"] in categories}


def picture_pick_of(extra: dict | None) -> dict | None:
    """What the picture model saw in the report's photo / video (15 Dec 2026): label, score,
    sure, frames; None when it did not look. Help only, shown as a chip."""
    p = (extra or {}).get("picture_model")
    if not p:
        return None
    return {"label": p["label"], "score": p["score"], "sure": bool(p["sure"]),
            "frames": p.get("frames", 1)}


async def picture_picks(conn: Conn, event_ids: list[str]) -> dict[str, dict | None]:
    ids = [i for i in dict.fromkeys(event_ids) if i]
    if not ids:
        return {}
    e = t.events
    rows = await conn.execute(select(e.c.id, e.c.extra).where(e.c.id.in_(ids)))
    return {i: picture_pick_of(extra) for i, extra in rows}


async def model_picks(conn: Conn, event_ids: list[str], categories: dict[str, list[str]],
                      threshold: float) -> dict[str, dict | None]:
    ids = [i for i in dict.fromkeys(event_ids) if i]
    if not ids:
        return {}
    e = t.events
    rows = await conn.execute(select(e.c.id, e.c.extra).where(e.c.id.in_(ids)))
    return {i: pick_of(extra, categories.get(i, []), threshold) for i, extra in rows}


async def category_facts(conn: Conn, rules: AlertRules, taxonomy: Taxonomy,
                         event_ids: list[str], threshold: float = 0.9
                         ) -> dict[str, dict[str, Any]]:
    """{event_id: {"categories": [...], "model_pick": ..., "picture_pick": ...}}."""
    ids = [i for i in dict.fromkeys(event_ids) if i]
    if not ids:
        return {}
    ec = t.event_categories
    labels: dict[str, list[str]] = defaultdict(list)
    for event_id, label in await conn.execute(
            select(ec.c.event_id, ec.c.label).where(ec.c.event_id.in_(ids))
            .order_by(ec.c.event_id, ec.c.position)):
        labels[event_id].append(label)
    cats = {i: order_categories(rules, taxonomy, labels.get(i, [])) or [taxonomy.fallback]
            for i in ids}
    picks = await model_picks(conn, ids, cats, threshold)
    pictures = await picture_picks(conn, ids)
    return {i: {"categories": cats[i], "model_pick": picks.get(i),
                "picture_pick": pictures.get(i)} for i in ids}
