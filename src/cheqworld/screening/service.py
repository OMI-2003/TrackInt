"""Report filter (approved by Omar 19 Nov 2026): the hold reasons of one community report.

Layers: word lists (abuse, sensitive topics, threats, rumours, chain messages), nonsense, no
hazard found, three yes/no questions to the same mDeBERTa model that names the hazard, and sender
history. Two levels (20 Nov 2026): `held_*` -> not shown, never pushed, the moderator decides;
`flag_*` -> shown at once, never pushed alone, "please check" for the moderator. Nothing is
deleted.
"""

import asyncio
import logging
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select

from cheqworld.config import Settings
from cheqworld.config_files import ScreeningRules
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.screening.rules import is_nonsense, word_reasons

log = logging.getLogger(__name__)

def check_config(config_dir: Path) -> str | None:
    """None when config/screening.yaml loads; otherwise the problem in plain words (start-up
    log and `demo check`). A broken file never loses reports: they are held instead."""
    from cheqworld.config_files import load_screening

    try:
        load_screening(config_dir)
    except Exception as exc:  # noqa: BLE001 - any problem is reported, never raised here
        return f"{exc.__class__.__name__}: {exc}"
    return None


async def sender_rejections(conn: Conn, raw_item_id: str, days: int,
                            reasons: frozenset[str] = frozenset({"fake", "abusive"})) -> int:
    """How many OTHER reports of the same (anonymous) sender were rejected in `days` with one
    of `reasons` (Omar 20 Nov 2026: only fake/abusive count), counting only rejections after
    the sender's latest confirmed report (create/link incident): a real report clears it."""
    rs, r, e = t.report_senders, t.raw_items, t.events
    me = (await conn.execute(select(rs.c.sender_hash).where(rs.c.raw_item_id == raw_item_id))
          ).scalar_one_or_none()
    if me is None:
        return 0
    mine = rs.join(r, r.c.id == rs.c.raw_item_id).join(e, e.c.raw_item_id == r.c.id)
    conditions = [rs.c.sender_hash == me, rs.c.raw_item_id != raw_item_id,
                  rs.c.received_at >= utcnow() - timedelta(days=days),
                  e.c.review_decision == "reject", e.c.reject_reason.in_(sorted(reasons))]
    confirmed = (await conn.execute(
        select(func.max(e.c.review_decided_at)).select_from(mine)
        .where(rs.c.sender_hash == me,
               e.c.review_decision.in_(["create_incident", "link_to_incident"])))).scalar()
    if confirmed is not None:
        conditions.append(e.c.review_decided_at > confirmed)
    return (await conn.execute(select(func.count()).select_from(mine).where(*conditions))
            ).scalar_one()


# Holds that say nothing about the words themselves: a copy of such a report is not held for it.
NOT_INHERITED = ("held_sender_history", "held_filter_error", "held_no_hazard", "held_nonsense",
                 "held_copy", "held_campaign")


async def copy_reasons(conn: Conn, cfg: ScreeningRules, *, raw_item_id: str,
                       duplicate_of: str | None) -> list[str]:
    """`held_copy`: a copy of a report held for its words (abuse, sensitive, threat, rumour,
    model). `held_campaign`: this report is the `campaign_copies`-th or later copy (root +
    copies, different senders) within `campaign_minutes` - a forwarded message, not independent
    witnesses (20 Nov 2026)."""
    if not duplicate_of:
        return []
    e, r, rs = t.events, t.raw_items, t.report_senders
    out = []
    root = (await conn.execute(select(e.c.review_reasons).where(e.c.id == duplicate_of))
            ).scalar_one_or_none() or []
    if [x for x in root if x.startswith("held_") and not x.startswith(NOT_INHERITED)]:
        out.append("held_copy")
    me = (await conn.execute(select(rs.c.sender_hash).where(rs.c.raw_item_id == raw_item_id))
          ).scalar_one_or_none()
    since = utcnow() - timedelta(minutes=cfg.campaign_minutes)
    others = set((await conn.execute(
        select(rs.c.sender_hash).select_from(e.join(r, r.c.id == e.c.raw_item_id)
                                             .join(rs, rs.c.raw_item_id == r.c.id))
        .where((e.c.id == duplicate_of) | (e.c.duplicate_of == duplicate_of),
               r.c.received_at >= since, r.c.id != raw_item_id))).scalars())
    # Omar 20 Nov 2026: only a forwarded message the filter already held or flagged is a
    # campaign; copies of a clean report (real witnesses typing the same line) join quietly.
    doubted = [x for x in root if x.startswith(("held_", "flag_"))]
    if doubted and me is not None and me not in others \
            and len(others) + 1 >= cfg.campaign_copies:
        out.append("held_campaign")
    return out


def model_reasons(cfg: ScreeningRules, text: str, model, high_impact: bool = False,
                  identity: bool = False) -> list[str]:
    """For every question: `held_model_<q>` at or above its hold level, `flag_model_<q>` at or
    above its flag level (20 Nov 2026). A report that names a high-impact hazard is only
    flagged by the model ("Landslide!!! Road blocked!!!" scored hate 0.86) - unless it also
    names a community (`identity`), then the hold level holds. A missing or
    failing model gives no reasons (the word lists still apply)."""
    if model is None or not hasattr(model, "ask") or not text.strip():
        return []
    try:
        answers = model.ask(text, cfg.model_questions)
    except Exception:  # noqa: BLE001 - a broken model must never stop a report
        log.exception("Report filter: model questions failed; word rules only")
        return []
    out = []
    for k in cfg.model_questions:
        score = answers.get(k, 0.0)
        # The hazard exemption never covers a report that names a community (final review
        # 20 Nov 2026): "Flood in Haldwani, <group>... finish them" must not show at once.
        if score >= cfg.model_hold_at[k] and (identity or not high_impact):
            out.append(f"held_model_{k}")
        elif score >= cfg.model_flag_at[k]:
            out.append(f"flag_model_{k}")
    return out


def content_reasons(cfg: ScreeningRules, text: str, categories: list[str], fallback: str,
                    model, high_impact: bool = False) -> list[str]:
    """Everything that needs no database: words, nonsense, no hazard, model questions."""
    found = word_reasons(cfg, text)
    named = [c for c in categories if c != fallback]
    # A report that names any hazard is never "too short" (Omar 14 Dec 2026: "Heavy Barish").
    if is_nonsense(cfg, text, high_impact=high_impact or bool(named)):
        found.append("held_nonsense")
    if not named:
        found.append("held_no_hazard")
    identity = any(r.startswith(("flag_sensitive", "held_sensitive")) for r in found)
    return found + model_reasons(cfg, text, model, high_impact=high_impact, identity=identity)


async def screen(conn: Conn, settings: Settings, cfg: ScreeningRules, *, raw_item_id: str,
                 text: str, categories: list[str], fallback: str, model,
                 high_impact: bool = False, duplicate_of: str | None = None) -> list[str]:
    if not settings.screening_enabled:
        return []
    found = await asyncio.to_thread(content_reasons, cfg, text, categories, fallback, model,
                                    high_impact)
    if await sender_rejections(conn, raw_item_id, cfg.sender_days,
                               cfg.sender_reasons) >= cfg.sender_count:
        found.append("held_sender_history")
    return found + await copy_reasons(conn, cfg, raw_item_id=raw_item_id,
                                      duplicate_of=duplicate_of)


def level_of(reasons: list[str]) -> str:
    """'held', 'flagged' or 'shown' for a list of filter reasons."""
    if any(r.startswith("held_") for r in reasons):
        return "held"
    return "flagged" if any(r.startswith("flag_") for r in reasons) else "shown"


def evaluate(cfg: ScreeningRules, taxonomy, examples: list[dict], model,
             category_threshold: float = 0.9) -> dict:
    """Measure the filter on labelled sample reports (no database, no sender history), each
    labelled `expect: shown | flagged | held`. Categories as in the pipeline: keyword rules +
    the model's best label above the threshold."""
    from cheqworld.classification.keywords import suggest_categories
    from cheqworld.classification.zero_shot import merge_model_suggestion

    out = {"total": 0, "correct": 0, "held_wrongly": 0, "missed": 0, "other_wrong": 0,
           "by_level": {"shown": 0, "flagged": 0, "held": 0}, "wrong_examples": [],
           "model": "on" if model is not None else "off"}
    for ex in examples:
        cats = suggest_categories(ex["text"], taxonomy)
        if model is not None and hasattr(model, "scores"):
            cats = merge_model_suggestion(cats, model.scores(ex["text"]), taxonomy,
                                          category_threshold)
        labels = [c.label for c in cats]
        reasons = content_reasons(cfg, ex["text"], labels, taxonomy.fallback, model,
                                  high_impact=any(taxonomy.is_high_impact(c) for c in labels))
        got, want = level_of(reasons), ex["expect"]
        out["total"] += 1
        out["by_level"][got] += 1
        if got == want:
            out["correct"] += 1
            continue
        if got == "held":
            out["held_wrongly"] += 1      # should have been shown or flagged
        elif want == "held":
            out["missed"] += 1            # harmful report shown or only flagged
        else:
            out["other_wrong"] += 1       # shown vs flagged mix-up
        out["wrong_examples"].append({"text": ex["text"], "expect": want, "got": got,
                                      "reasons": reasons})
    return out
