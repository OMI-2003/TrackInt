"""GET /v1/conditions: forecast advisories for Uttarakhand (11 Dec 2026).

Reads the latest run of each forecast source and applies conditions/rules.py. Public only for
sources in SOURCES_USE_PERMITTED (live data) or, in MOCK_MODE, mock runs (labelled). A run older
than max_age_hours is reported as stale and gives no advisories.
"""

from datetime import timedelta
from typing import Any

from cheqworld.conditions import rules as R
from cheqworld.conditions.config import load_conditions
from cheqworld.conditions.store import facts_of_run, latest_run
from cheqworld.config import Settings
from cheqworld.config_files import NEEDS_ACCEPTANCE, load_sources
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn

FACT_SOURCES = ("open_meteo_forecast", "open_meteo_flood")


async def conditions(conn: Conn, settings: Settings, lang: str | None,
                     district: str | None = None) -> dict[str, Any]:
    cfg = load_conditions(settings.config_dir)
    registry = load_sources(settings.config_dir)
    language = "hi" if lang == "hi" else "en"
    now = utcnow()
    sources, advisories = [], []
    for sid in FACT_SOURCES:
        run = None
        src = registry.get(sid)
        terms_ok = src is None or src.licence not in NEEDS_ACCEPTANCE \
            or sid in settings.terms_accepted_source_ids
        if sid in settings.permitted_source_ids and terms_ok:
            run = await latest_run(conn, sid, is_mock=False)
        if run is None and settings.mock_mode:
            run = await latest_run(conn, sid, is_mock=True)
        max_age = timedelta(hours=float(cfg["max_age_hours"][sid]))
        stale = run is not None and now - run["fetched_at"] > max_age
        shown = run is not None and not stale
        sources.append({"id": sid, "name": src.name if src else sid,
                        "attribution": ((language == "hi" and src.attribution_hi)
                                        or src.attribution) if src else None,
                        "licence": src.licence if src else None,
                        "fetched_at": run["fetched_at"] if run else None,
                        "is_mock": bool(run and run["is_mock"]), "stale": stale,
                        "shown": shown,
                        "permitted": sid in settings.permitted_source_ids})
        if not shown:
            continue
        found = R.advisories(cfg, await facts_of_run(conn, run["id"]), now, language)
        for a in found:
            a["is_mock"] = bool(run["is_mock"])
            a["issued_at"] = run["fetched_at"]
        advisories.extend(found)
    if district:
        advisories = [a for a in advisories if a["district"].casefold() == district.casefold()]
    advisories.sort(key=lambda a: (-R.LEVEL_RANK[a["level"]], a["window_start"]))
    return {
        "rules_version": cfg["version"],
        "generated_at": now,
        "notice": R._t(cfg["texts"]["notice"], language),
        "sources": sources,
        "advisories": advisories,
        "summary": {"warning": sum(a["level"] == "warning" for a in advisories),
                    "watch": sum(a["level"] == "watch" for a in advisories)},
    }
