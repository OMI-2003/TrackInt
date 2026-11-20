"""Filter fixes Task 6 (Omar 20 Nov 2026): a copy of a held report is held too (`held_copy`);
the same text sent by 3+ different people within 10 minutes is a forwarded message, not three
witnesses - the later copies are held (`held_campaign`)."""

import asyncio

import pytest
from apiutil import run_db as run
from sqlalchemy import text
from test_fast_alert_gate import report, task_of


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True})


def codes(s, rid):
    return [r.split(":")[0] for r in task_of(s, rid)["reasons"]]


def test_copy_of_abusive_report_is_held(ug):
    report(ug, "Flash flood in the river, chutiya prashasan", ip="10.0.0.1")
    rid = report(ug, "Flash flood in the river, chutiya prashasan", ip="10.0.0.2")
    assert "held_copy" in codes(ug, rid)


def test_copy_of_communal_report_is_held(ug):
    report(ug, "Haldwani mein danga ho raha hai, road band", ip="10.0.0.1")
    rid = report(ug, "Haldwani mein danga ho raha hai, road band", ip="10.0.0.2")
    assert "held_copy" in codes(ug, rid)


def test_copy_of_nonsense_report_is_not_a_copy_hold(ug):
    report(ug, "asdf qwer asdf", ip="10.0.0.1")
    rid = report(ug, "asdf qwer asdf", ip="10.0.0.2")
    assert "held_copy" not in codes(ug, rid)


def test_copy_of_clean_report_is_not_held(ug):
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    rid = report(ug, "Landslide near the village, road blocked", ip="10.0.0.2")
    assert not [c for c in codes(ug, rid) if c.startswith("held_")]


def test_copies_of_a_clean_report_are_never_a_campaign(ug):
    """Omar 20 Nov: real witnesses often type the same short line; copies of a clean report
    join its alert quietly."""
    rids = [report(ug, "Landslide near the village, road blocked", ip=f"10.0.0.{i}")
            for i in (1, 2, 3)]
    assert "held_campaign" not in codes(ug, rids[2])


def test_third_copy_of_a_flagged_report_is_a_campaign(ug):
    """A forwarded message the filter already doubted (here a chain message) is held from the
    third different sender on."""
    texts = [report(ug, "Landslide at Joshimath, road blocked, please share",
                    ip=f"10.0.0.{i}") for i in (1, 2, 3)]
    assert "held_campaign" not in codes(ug, texts[1])
    assert "held_campaign" in codes(ug, texts[2])


def test_same_sender_repeating_is_not_a_campaign(ug):
    # Intake already refuses the exact same text from the same sender; near copies count.
    rids = [report(ug, f"Landslide at Joshimath, road blocked, please share{end}",
                   ip="10.0.0.1") for end in ("", " now", " again")]
    assert "held_campaign" not in codes(ug, rids[2])


def test_copies_spread_over_more_than_ten_minutes_are_not_a_campaign(ug):
    for i in (1, 2):
        report(ug, "Landslide at Joshimath, road blocked, please share", ip=f"10.0.0.{i}")

    async def age(conn):
        await conn.execute(text("UPDATE raw_items SET received_at = now() - interval '11 minutes'"))
    asyncio.run(run(ug, age))
    rid = report(ug, "Landslide at Joshimath, road blocked, please share", ip="10.0.0.3")
    assert "held_campaign" not in codes(ug, rid)


def test_near_copies_from_different_people_are_a_campaign(ug):
    """Forwarded messages are often changed a little; near copies count as copies."""
    rids = [report(ug, f"Landslide at Joshimath, road blocked, please share{end}",
                   ip=f"10.0.0.{i}") for i, end in ((1, ""), (2, " now"), (3, " again"))]
    assert "held_campaign" in codes(ug, rids[2])
