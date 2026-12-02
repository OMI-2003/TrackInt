"""Official CAP warning chains: Alert -> Update -> Cancel linking and warning areas (no network).

Messages are real CAP 1.2 XML, parsed by the SACHET connector and stored by the real pipeline.
"""

from datetime import UTC, datetime, timedelta

import pytest
from dbutil import truncate_all
from sqlalchemy import select, update

from cheqworld.alerts.service import current_alerts, warnings_covering
from cheqworld.config import Settings
from cheqworld.connectors.sachet import cap_to_raw_item, parse_cap
from cheqworld.db import create_engine
from cheqworld.db import tables as t
from cheqworld.ingestion.cap import area_ewkt, parse_references
from cheqworld.ingestion.pipeline import PipelineContext, ingest

pytestmark = pytest.mark.anyio

SENDER = "sachet.ndma.gov.in"
T0 = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=3)
CHAMOLI = "30.30,79.20 30.30,79.70 30.70,79.70 30.70,79.20 30.30,79.20"


def cap_xml(identifier: str, msg_type: str = "Alert", sent: datetime = T0,
            references: str | None = None, polygon: str | None = CHAMOLI,
            circle: str | None = None) -> str:
    refs = f"<references>{references}</references>" if references else ""
    area = (f"<polygon>{polygon}</polygon>" if polygon else "") + \
        (f"<circle>{circle}</circle>" if circle else "")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
  <identifier>{identifier}</identifier><sender>{SENDER}</sender>
  <sent>{sent.isoformat()}</sent><status>Actual</status><msgType>{msg_type}</msgType>
  <scope>Public</scope>{refs}
  <info><language>en-IN</language><category>Met</category><event>Heavy Rain</event>
    <urgency>Expected</urgency><severity>Severe</severity><certainty>Likely</certainty>
    <onset>{(sent - timedelta(minutes=30)).isoformat()}</onset>
    <expires>{(sent + timedelta(hours=12)).isoformat()}</expires>
    <senderName>India Meteorological Department</senderName>
    <headline>Heavy rainfall warning for Chamoli district ({msg_type})</headline>
    <area><areaDesc>Chamoli district, Uttarakhand</areaDesc>{area}</area>
  </info>
</alert>"""


def ref(identifier: str, sent: datetime = T0) -> str:
    return f"{SENDER},{identifier},{sent.isoformat()}"


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


async def receive(ctx, xml: str) -> str:
    raw = cap_to_raw_item(parse_cap(xml), xml, datetime.now(UTC), is_mock=False)
    await ingest(ctx, raw)
    return raw.id


async def chain(ctx) -> dict[str, dict]:
    """identifier -> stored CAP row (with superseded_by as the identifier, not the raw id)."""
    c = t.cap_messages
    async with ctx.engine.connect() as conn:
        rows = (await conn.execute(select(c))).mappings().all()
    by_raw = {row["raw_item_id"]: row["identifier"] for row in rows}
    return {row["identifier"]: {**row, "superseded_by": by_raw.get(row["superseded_by"])}
            for row in rows}


def current(rows: dict[str, dict]) -> set[str]:
    """Messages that may still be displayed."""
    return {i for i, r in rows.items()
            if not r["superseded_by"] and not r["withdrawn"] and r["msg_type"] != "Cancel"}


async def test_alert_then_update_then_cancel(ctx):
    await receive(ctx, cap_xml("A1"))
    assert current(await chain(ctx)) == {"A1"}

    await receive(ctx, cap_xml("U1", "Update", T0 + timedelta(hours=1), ref("A1")))
    rows = await chain(ctx)
    assert rows["A1"]["superseded_by"] == "U1" and current(rows) == {"U1"}
    assert rows["A1"]["thread_key"] == rows["U1"]["thread_key"] == f"{SENDER},A1"

    await receive(ctx, cap_xml("C1", "Cancel", T0 + timedelta(hours=2),
                               f"{ref('A1')} {ref('U1', T0 + timedelta(hours=1))}"))
    rows = await chain(ctx)
    assert current(rows) == set()  # withdrawn: nothing may be shown
    assert all(r["withdrawn"] for r in rows.values())


async def test_cancel_referring_only_to_the_original_withdraws_the_update_too(ctx):
    await receive(ctx, cap_xml("A1"))
    await receive(ctx, cap_xml("U1", "Update", T0 + timedelta(hours=1), ref("A1")))
    await receive(ctx, cap_xml("C1", "Cancel", T0 + timedelta(hours=2), ref("A1")))
    assert current(await chain(ctx)) == set()


async def test_update_arriving_before_its_alert(ctx):
    await receive(ctx, cap_xml("U1", "Update", T0 + timedelta(hours=1), ref("A1")))
    assert current(await chain(ctx)) == {"U1"}  # original not seen yet: the update counts
    await receive(ctx, cap_xml("A1"))  # e.g. the feed was down, then caught up
    rows = await chain(ctx)
    assert rows["A1"]["superseded_by"] == "U1" and current(rows) == {"U1"}
    assert rows["A1"]["thread_key"] == rows["U1"]["thread_key"]


async def test_alert_arriving_after_its_cancel_stays_withdrawn(ctx):
    await receive(ctx, cap_xml("C1", "Cancel", T0 + timedelta(hours=2), ref("A1")))
    await receive(ctx, cap_xml("A1"))
    assert current(await chain(ctx)) == set()


async def test_older_update_arriving_late_does_not_replace_the_newer_one(ctx):
    await receive(ctx, cap_xml("A1"))
    await receive(ctx, cap_xml("U2", "Update", T0 + timedelta(hours=2), ref("A1")))
    await receive(ctx, cap_xml("U1", "Update", T0 + timedelta(hours=1), ref("A1")))
    rows = await chain(ctx)
    assert rows["A1"]["superseded_by"] == rows["U1"]["superseded_by"] == "U2"
    assert current(rows) == {"U2"}  # never two versions of one warning at once


async def test_update_replacing_two_alerts(ctx):
    await receive(ctx, cap_xml("A1"))
    await receive(ctx, cap_xml("A2", sent=T0 + timedelta(minutes=5)))
    await receive(ctx, cap_xml("U1", "Update", T0 + timedelta(hours=1),
                               f"{ref('A1')} {ref('A2', T0 + timedelta(minutes=5))}"))
    rows = await chain(ctx)
    assert rows["A1"]["superseded_by"] == rows["A2"]["superseded_by"] == "U1"
    assert current(rows) == {"U1"}


async def test_unrelated_warnings_are_independent(ctx):
    await receive(ctx, cap_xml("A1"))
    await receive(ctx, cap_xml("B1", sent=T0 + timedelta(minutes=10)))
    await receive(ctx, cap_xml("C1", "Cancel", T0 + timedelta(hours=1), ref("A1")))
    assert current(await chain(ctx)) == {"B1"}


async def test_warning_area_is_stored_as_a_multipolygon(ctx):
    await receive(ctx, cap_xml("A1"))
    await receive(ctx, cap_xml("A2", polygon=None, circle="30.40,79.30 10"))
    await receive(ctx, cap_xml("A3", polygon=None))
    rows = await chain(ctx)
    assert rows["A1"]["area"]["type"] == "MultiPolygon"
    assert rows["A1"]["area"]["coordinates"][0][0][0] == [79.2, 30.3]  # lon, lat order
    assert rows["A2"]["area"]["type"] == "MultiPolygon"  # circle -> polygon
    assert rows["A3"]["area"] is None


async def public_warnings(ctx, rules, registry) -> list[str]:
    """Titles of official warnings in the public alert feed (SACHET permitted for display)."""
    settings = Settings(_env_file=None, database_url=ctx.settings.database_url, mock_mode=False,
                        sources_use_permitted="sachet")
    async with ctx.engine.connect() as conn:
        feed = await current_alerts(conn, settings, rules, registry)
    return [a["title"] for a in feed["alerts"] if a.get("source_kind") == "official_warning"]


async def test_public_feed_shows_only_the_current_version(ctx, rules, registry):
    await receive(ctx, cap_xml("A1"))
    shown = await public_warnings(ctx, rules, registry)
    assert len(shown) == 1 and "(Alert)" in shown[0]

    await receive(ctx, cap_xml("U1", "Update", T0 + timedelta(hours=1), ref("A1")))
    shown = await public_warnings(ctx, rules, registry)
    assert len(shown) == 1 and "(Update)" in shown[0]  # the update replaces the alert

    await receive(ctx, cap_xml("C1", "Cancel", T0 + timedelta(hours=2), ref("A1")))
    assert await public_warnings(ctx, rules, registry) == []  # withdrawn, cancel not shown


async def test_update_flagged_as_near_duplicate_is_still_shown(ctx, rules, registry):
    """An Update often reads like the warning it replaces. If the near-duplicate check flags it,
    the chain still decides: the current version must be shown."""
    a1 = await receive(ctx, cap_xml("A1"))
    u1 = await receive(ctx, cap_xml("U1", "Update", T0 + timedelta(hours=1), ref("A1")))
    e = t.events
    async with ctx.engine.begin() as conn:
        alert_event = (await conn.execute(select(e.c.id).where(e.c.raw_item_id == a1))).scalar()
        await conn.execute(update(e).where(e.c.raw_item_id == u1)
                           .values(duplicate_of=alert_event, duplicate_method="near_text"))
    shown = await public_warnings(ctx, rules, registry)
    assert len(shown) == 1 and "(Update)" in shown[0]


async def test_point_inside_a_current_warning_area(ctx):
    a1 = await receive(ctx, cap_xml("A1"))  # Chamoli polygon
    async with ctx.engine.connect() as conn:
        assert await warnings_covering(conn, 30.55, 79.56) == [a1]  # Joshimath: inside
        assert await warnings_covering(conn, 30.32, 78.03) == []  # Dehradun: outside

    u1 = await receive(ctx, cap_xml("U1", "Update", T0 + timedelta(hours=1), ref("A1"),
                                    polygon="30.00,78.00 30.00,78.20 30.20,78.20 30.00,78.00"))
    async with ctx.engine.connect() as conn:
        assert await warnings_covering(conn, 30.55, 79.56) == []  # old area no longer counts
        assert await warnings_covering(conn, 30.10, 78.10) == [u1]  # the updated area does

    await receive(ctx, cap_xml("C1", "Cancel", T0 + timedelta(hours=2), ref("A1")))
    async with ctx.engine.connect() as conn:
        assert await warnings_covering(conn, 30.10, 78.10) == []


def test_parse_references():
    sent = "2026-11-12T10:00:00+05:30"
    refs = parse_references(f"{SENDER},A1,{sent} {SENDER},A2 broken")
    assert refs == [(SENDER, "A1", datetime(2026, 11, 12, 4, 30, tzinfo=UTC)),
                    (SENDER, "A2", None)]
    assert parse_references(None) == []


def test_area_ewkt_closes_rings_and_rejects_non_areas():
    open_ring = [[79.2, 30.3], [79.7, 30.3], [79.7, 30.7]]
    assert area_ewkt([open_ring], None) == ("SRID=4326;MULTIPOLYGON(((79.2 30.3, 79.7 30.3, "
                                            "79.7 30.7, 79.2 30.3)))")
    assert area_ewkt([[[79.2, 30.3], [79.7, 30.3]]], ["30.4,79.3 0", "bad"]) is None
