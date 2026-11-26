""""Needs me now" (Omar 26 Nov 2026): one list for the moderator, most urgent first.

Every card carries its reasons with points (they always add up to the score), like the public
risk score. HELP ONLY: it orders and explains; it never decides, publishes or hides anything.
In the list: active UNVERIFIED groups and pending review tasks that are not Background and not
part of an active group; held reports are included with a negative reason (ranked lower).
Points, bands and texts live in config/alert_rules.yaml (`needs_me_now`).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import select

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, SourceConfig
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, mock_clause, repo
from cheqworld.db import tables as t
from cheqworld.fast_alerts import queue_tools
from cheqworld.review import unverified
from cheqworld.review.hints import hints_for_events
from cheqworld.screening.rules import held_reasons


async def needs_me_now(conn: Conn, settings: Settings, rules: AlertRules,
                       registry: dict[str, SourceConfig],
                       now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or utcnow()
    cfg = rules.needs_me_now
    groups = [g for g in await unverified.list_groups(conn, "active")
              if settings.mock_mode or not g["is_mock"]]
    in_groups = {r["event_id"] for g in groups for r in g["reports"]}
    rt = t.review_tasks
    rows = (await conn.execute(
        select(rt).where(rt.c.status == "pending", mock_clause(rt.c.is_mock, settings.mock_mode),
                         ~queue_tools.background_clause(rules))
        .order_by(rt.c.created_at))).mappings()
    tasks = [x for x in (repo.task_from(r) for r in rows) if x.event_id not in in_groups]
    firsts = {g["id"]: g["reports"][0]["event_id"] for g in groups if g["reports"]}
    event_ids = [*firsts.values(), *(x.event_id for x in tasks)]
    hints = await hints_for_events(conn, rules, registry, event_ids)
    e = t.events
    high = set((await conn.execute(select(e.c.id).where(
        e.c.id.in_(event_ids), e.c.high_impact.is_(True)))).scalars()) if event_ids else set()

    items = []
    for g in groups:
        eid = firsts.get(g["id"], "")
        reasons = _reasons(cfg, pushed=g["pushed"], high=eid in high, flagged=False, held=False,
                           people=g["people_count"], hints=hints.get(eid, []),
                           waiting=_minutes(now, g["created_at"]))
        items.append(_item("group", {**g, "hints": hints.get(eid, [])}, reasons,
                           _minutes(now, g["created_at"])))
    for x in tasks:
        task_hints = hints.get(x.event_id, [])
        people = next((h["count"] for h in task_hints if h["code"] == "several_people"), 1)
        reasons = _reasons(cfg, pushed=x.priority == "urgent", high=x.event_id in high,
                           flagged=any(r.startswith("flag_") for r in x.reasons),
                           held=bool(held_reasons(x.reasons)), people=people,
                           hints=task_hints, waiting=_minutes(now, x.created_at))
        items.append(_item("task", {**x.model_dump(mode="json"), "hints": task_hints}, reasons,
                           _minutes(now, x.created_at)))
    items.sort(key=lambda i: (-i["score"], -i["waiting_minutes"]))
    return items[:cfg.get("max_items", 50)]


def _minutes(now: datetime, since: datetime | None) -> int:
    return max(0, int((now - since).total_seconds() // 60)) if since else 0


def _item(kind: str, card: dict, reasons: list[dict], waiting: int) -> dict[str, Any]:
    return {"kind": kind, "score": sum(r["points"] for r in reasons), "reasons": reasons,
            "waiting_minutes": waiting, kind: card}


def _reasons(cfg: dict, *, pushed: bool, high: bool, flagged: bool, held: bool, people: int,
             hints: list[dict], waiting: int) -> list[dict[str, Any]]:
    pts, texts = cfg["points"], cfg["texts"]
    out: list[dict[str, Any]] = []

    def add(key: str, points: int, **values: Any) -> None:
        out.append({"text": texts[key]["en"].format(**values),
                    "text_hi": texts[key]["hi"].format(**values), "points": points})

    if pushed:
        add("pushed", pts["pushed"])
    if high:
        add("high_impact", pts["high_impact"])
    for h in hints:
        if h["code"] in cfg.get("hint_points", {}):
            out.append({"text": h["text"], "text_hi": h["text_hi"],
                        "points": cfg["hint_points"][h["code"]]})
    if flagged:
        add("flagged", pts["flagged"])
    if people >= 2:
        add("people", min(pts["per_person"] * people, pts["people_max"]), count=people)
    band = max((b for b in cfg["waiting"] if waiting >= b["minutes"]),
               key=lambda b: b["minutes"], default=None)
    if band:
        add("waiting", band["points"], minutes=band["minutes"])
    fake = next((h.get("fake", 0) for h in hints if h["code"] == "sender_history"), 0)
    if fake:
        add("sender_fake", pts["sender_fake"], count=fake)
    if held:
        add("held", pts["held"])
    return out
