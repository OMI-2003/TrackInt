"""Verified and Non-verified alerts (Omar 16 Dec 2026): official warnings (IMD, SACHET) and
earthquakes measured by USGS / EMSC are Verified at once and never wait for the moderator; people's
reports, satellite fires, news and GDACS are UNVERIFIED until the moderator confirms them, or until a
2nd independent feed source reports the same hazard nearby. Spec:
docs/superpowers/specs/2026-12-16-verified-alerts-design.md"""

import asyncio
from datetime import UTC, datetime, timedelta

from apiutil import run_db as run
from sqlalchemy import func, select
from test_api_suggestions import sg  # noqa: F401  (fixture)
from test_feed_part_a import ingest_items, official
from test_imd_warnings import live

from cheqworld.alerts.verification import is_verified_source
from cheqworld.config_files import load_alert_rules
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.db import tables as t
from cheqworld.schemas.common import SourceRef, Timestamps
from cheqworld.schemas.records import RawItem


def tasks_of(s, source_id: str) -> int:
    async def go(conn):
        rt, e, r = t.review_tasks, t.events, t.raw_items
        return (await conn.execute(select(func.count()).select_from(
            rt.join(e, e.c.id == rt.c.event_id).join(r, r.c.id == e.c.raw_item_id))
            .where(r.c.source_id == source_id))).scalar_one()
    return asyncio.run(run(s, go))


def gdacs(key: str = "g1") -> RawItem:
    now = datetime.now(UTC)
    return RawItem(source=SourceRef(id="gdacs", name="GDACS", type=SourceType.OFFICIAL_AGENCY),
                   report_type=ReportType.FEED_ITEM, external_id=key,
                   original_text="Flood alert in Chamoli district, Uttarakhand",
                   timestamps=Timestamps(received_at=now, retrieved_at=now,
                                         event_time=now + timedelta(hours=1)),
                   content_hash=key, extra={"alert_level": "Orange"})


# ------------------------------------------------------------------ Task 1: config + pipeline
def test_verified_source_list_from_config(settings):
    rules = load_alert_rules(settings.config_dir)
    for src in ("imd_district_warning", "sachet", "usgs_earthquakes", "emsc_earthquakes"):
        assert is_verified_source(rules, src), src
    for src in ("nasa_firms", "gdelt", "gdacs", "community"):
        assert not is_verified_source(rules, src), src


def test_pipeline_makes_no_task_for_a_verified_source(sg):  # noqa: F811
    s = sg.model_copy(update={"sources_use_permitted": "sachet,imd_district_warning"})
    # an IMD issue time 6 h ahead = "from the future" (temporal_inconsistency), which used to
    # put every IMD warning in the moderator's list
    ahead = (datetime.now(UTC) + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ingest_items(s, [live(d1=("15", 3))(ahead), official("w1", "Severe")])
    assert tasks_of(s, "imd_district_warning") == 0
    assert tasks_of(s, "sachet") == 0


def test_pipeline_still_makes_a_task_for_gdacs(sg):  # noqa: F811
    s = sg.model_copy(update={"sources_use_permitted": "gdacs"})
    ingest_items(s, [gdacs()])
    assert tasks_of(s, "gdacs") == 1
