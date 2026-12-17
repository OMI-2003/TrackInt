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
                       now: datetime | None = None,
                       max_items: int | None = None) -> list[dict[str, Any]]:
    now = now or utcnow()
    cfg = rules.needs_me_now
    groups = [g for g in await unverified.list_groups(conn, "active",
                                                      settings.category_model_threshold)
              if settings.mock_mode or not g["is_mock"]]
    in_groups = {r["event_id"] for g in groups for r in g["reports"]}
    rt = t.review_tasks
    rows = (await conn.execute(
        select(rt).where(rt.c.status == "pending", mock_clause(rt.c.is_mock, settings.mock_mode),
                         ~queue_tools.background_clause(rules),
                         ~queue_tools.verified_clause(rules))
        .order_by(rt.c.created_at))).mappings()
    tasks = [x for x in (repo.task_from(r) for r in rows) if x.event_id not in in_groups]
    members = await open_members(conn, [g["id"] for g in groups])
    from cheqworld.config_files import load_taxonomy
    from cheqworld.review.categories import category_facts

    facts = await category_facts(conn, rules, load_taxonomy(settings.config_dir),
                                 [x.event_id for x in tasks], settings.category_model_threshold)

    # One candidate per card: {kind, card, event (for hints), flags, waiting}.
    cands = []
    for g in groups:
        open_ = members.get(g["id"], [])
        since = min((m["added_at"] for m in open_), default=g["created_at"])
        cands.append({"kind": "group", "card": g, "pushed": g["pushed"],
                      "event": open_[0]["event_id"] if open_ else
                      (g["reports"][0]["event_id"] if g["reports"] else ""),
                      "flagged": any(r.startswith("flag_") for m in open_ for r in m["reasons"]),
                      "held": bool(open_) and all(held_reasons(m["reasons"]) for m in open_),
                      "people": g["people_count"], "waiting": _minutes(now, since)})
    for x in tasks:
        cands.append({"kind": "task", "card": {**x.model_dump(mode="json"),
                                               **facts.get(x.event_id, {})},
                      "event": x.event_id,
                      "pushed": x.priority == "urgent",
                      "flagged": any(r.startswith("flag_") for r in x.reasons),
                      "held": bool(held_reasons(x.reasons)), "people": 1,
                      "waiting": _minutes(now, x.created_at)})
    e = t.events
    ids = [c["event"] for c in cands if c["event"]]
    high = set((await conn.execute(select(e.c.id).where(
        e.c.id.in_(ids), e.c.high_impact.is_(True)))).scalars()) if ids else set()

    # Hint work is capped (moderator_hints.max_cards): give it to the most important
    # candidates first (score without hints, then waiting), so the cap never ranks unfairly.
    def score(c: dict, hints: list[dict]) -> list[dict]:
        people = next((h["count"] for h in hints if h["code"] == "several_people"),
                      c["people"])
        return _reasons(cfg, pushed=c["pushed"], high=c["event"] in high, flagged=c["flagged"],
                        held=c["held"], people=max(people, c["people"]), hints=hints,
                        waiting=c["waiting"])
    for c in cands:
        c["base"] = sum(r["points"] for r in score(c, []))
    cands.sort(key=lambda c: (-c["base"], -c["waiting"]))
    hints = await hints_for_events(conn, rules, registry, [c["event"] for c in cands if c["event"]],
                                   demo=settings.reward_demo_levels)

    items = []
    for c in cands:
        found = hints.get(c["event"], [])
        item = _item(c["kind"], {**c["card"], "hints": found}, score(c, found), c["waiting"])
        items.append({**item, "waiting_level": waiting_level(c["waiting"], cfg)})
    items.sort(key=lambda i: (-i["score"], -i["waiting_minutes"]))
    return items[:max_items or cfg.get("max_items", 50)]


async def open_members(conn: Conn, group_ids: list[str]) -> dict[str, list[dict]]:
    """Per group: its reports whose review task is still open, oldest first, with the task's
    filter reasons (held_* / flag_*)."""
    if not group_ids:
        return {}
    fe, rt = t.fast_alert_events, t.review_tasks
    rows = await conn.execute(
        select(fe.c.fast_alert_id, fe.c.event_id, fe.c.added_at, rt.c.reasons)
        .join(rt, rt.c.event_id == fe.c.event_id)
        .where(fe.c.fast_alert_id.in_(group_ids), rt.c.status.in_(unverified.OPEN))
        .order_by(fe.c.added_at))
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(row.fast_alert_id, []).append(
            {"event_id": row.event_id, "added_at": row.added_at, "reasons": row.reasons or []})
    return out


def waiting_level(minutes: int, cfg: dict) -> str:
    """'ok', 'amber' or 'red' for a card that has waited this long (Omar 26 Nov 2026)."""
    levels = cfg.get("waiting_levels") or {}
    red, amber = levels.get("red", 120), levels.get("amber", 30)
    return "red" if minutes >= red else "amber" if minutes >= amber else "ok"


def waiting_fields(now: datetime, since: datetime | None, cfg: dict,
                   status: str = "pending") -> dict[str, Any]:
    """Waiting time of an open card; a decided card gets none (null)."""
    if status not in unverified.OPEN:
        return {"waiting_minutes": None, "waiting_level": None}
    minutes = _minutes(now, since)
    return {"waiting_minutes": minutes, "waiting_level": waiting_level(minutes, cfg)}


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
