"""Report filter (approved by Omar 19 Nov 2026): the hold reasons of one community report.

Layers: word lists (abuse, sensitive topics, rumours/threats), nonsense, no hazard found, four
yes/no questions to the same mDeBERTa model that names the hazard, and sender history. Any reason
-> the report is held for the moderator (never shown at once, never pushed); nothing is deleted.
"""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import func, select

from cheqworld.config import Settings
from cheqworld.config_files import ScreeningRules
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.screening.rules import is_nonsense, word_reasons

log = logging.getLogger(__name__)

MODEL_ORDER = ("abusive", "rumour", "threat", "sensitive")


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
    """`held_model_<question>` for every question scored at or above the threshold. A missing
    or failing model gives no reasons (the word lists still apply)."""
    if model is None or not hasattr(model, "ask") or not text.strip():
        return []
    try:
        answers = model.ask(text, cfg.model_questions)
    except Exception:  # noqa: BLE001 - a broken model must never stop a report
        log.exception("Report filter: model questions failed; word rules only")
        return []
    return [f"held_model_{k}" for k in MODEL_ORDER
            if answers.get(k, 0.0) >= cfg.model_threshold]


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
