"""Report filter (approved by Omar 19 Nov 2026): the hold reasons of one community report.

Layers: word lists (abuse, sensitive topics, rumours/threats), nonsense, no hazard found, four
yes/no questions to the same mDeBERTa model that names the hazard, and sender history. Any reason
-> the report is held for the moderator (never shown at once, never pushed); nothing is deleted.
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


async def sender_rejections(conn: Conn, raw_item_id: str, days: int) -> int:
    """How many OTHER reports of the same (anonymous) sender were rejected in `days`."""
    rs, r, e = t.report_senders, t.raw_items, t.events
    me = (await conn.execute(select(rs.c.sender_hash).where(rs.c.raw_item_id == raw_item_id))
          ).scalar_one_or_none()
    if me is None:
        return 0
    return (await conn.execute(
        select(func.count()).select_from(rs.join(r, r.c.id == rs.c.raw_item_id)
                                          .join(e, e.c.raw_item_id == r.c.id))
        .where(rs.c.sender_hash == me, rs.c.raw_item_id != raw_item_id,
               rs.c.received_at >= utcnow() - timedelta(days=days),
               e.c.review_decision == "reject"))).scalar_one()


def model_reasons(cfg: ScreeningRules, text: str, model) -> list[str]:
    """`held_model_<question>` for every question scored at or above its own threshold. A
    missing or failing model gives no reasons (the word lists still apply)."""
    if model is None or not hasattr(model, "ask") or not text.strip():
        return []
    try:
        answers = model.ask(text, cfg.model_questions)
    except Exception:  # noqa: BLE001 - a broken model must never stop a report
        log.exception("Report filter: model questions failed; word rules only")
        return []
    return [f"held_model_{k}" for k in cfg.model_questions
            if answers.get(k, 0.0) >= cfg.model_thresholds[k]]


def content_reasons(cfg: ScreeningRules, text: str, categories: list[str], fallback: str,
                    model) -> list[str]:
    """Everything that needs no database: words, nonsense, no hazard, model questions."""
    found = word_reasons(cfg, text)
    if is_nonsense(cfg, text):
        found.append("held_nonsense")
    if not [c for c in categories if c != fallback]:
        found.append("held_no_hazard")
    return found + model_reasons(cfg, text, model)


async def screen(conn: Conn, settings: Settings, cfg: ScreeningRules, *, raw_item_id: str,
                 text: str, categories: list[str], fallback: str, model) -> list[str]:
    if not settings.screening_enabled:
        return []
    found = await asyncio.to_thread(content_reasons, cfg, text, categories, fallback, model)
    if await sender_rejections(conn, raw_item_id, cfg.sender_days) >= cfg.sender_count:
        found.append("held_sender_history")
    return found


def evaluate(cfg: ScreeningRules, taxonomy, examples: list[dict], model,
             category_threshold: float = 0.9) -> dict:
    """Measure the filter on labelled sample reports (no database, no sender history).
    Categories as in the pipeline: keyword rules + the model's best label above the threshold."""
    from cheqworld.classification.keywords import suggest_categories
    from cheqworld.classification.zero_shot import merge_model_suggestion

    out = {"total": 0, "held_correctly": 0, "passed_correctly": 0, "held_wrongly": 0,
           "missed": 0, "missed_examples": [], "wrongly_held_examples": [],
           "model": "on" if model is not None else "off"}
    for ex in examples:
        cats = suggest_categories(ex["text"], taxonomy)
        if model is not None and hasattr(model, "scores"):
            cats = merge_model_suggestion(cats, model.scores(ex["text"]), taxonomy,
                                          category_threshold)
        reasons = content_reasons(cfg, ex["text"], [c.label for c in cats], taxonomy.fallback,
                                  model)
        held = bool(reasons)
        out["total"] += 1
        if held and ex["held"]:
            out["held_correctly"] += 1
        elif not held and not ex["held"]:
            out["passed_correctly"] += 1
        elif held:
            out["held_wrongly"] += 1
            out["wrongly_held_examples"].append({"text": ex["text"], "reasons": reasons})
        else:
            out["missed"] += 1
            out["missed_examples"].append(ex["text"])
    return out
