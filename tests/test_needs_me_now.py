"""'Needs me now' (Omar 26 Nov 2026): one list, most urgent first, with reasons and points.
Help only: it orders and explains, never decides. Held reports are in it, ranked lower;
Background (news, satellite) is not."""

import asyncio
import copy
from datetime import timedelta

import pytest
from apiutil import MOD, event_id_for
from apiutil import run_db as run
from fastapi.testclient import TestClient
from test_fast_alert_gate import report
from test_moderator_hints import LANDSLIDE, feed, news, warning
from test_review_background import add_news

from cheqworld.config_files import load_alert_rules
from cheqworld.core.timeutil import utcnow
from cheqworld.main import create_app


@pytest.fixture
def s(fa):
    """Reports stay single review tasks (no UNVERIFIED groups, no push)."""
    return fa.model_copy(update={"fast_alerts_enabled": False})


@pytest.fixture
def both(fa):
    """Groups shown at once and pushed (fast alerts on)."""
    return fa.model_copy(update={"unverified_display_enabled": True})


def now_list(s, headers=MOD):
    with TestClient(create_app(s)) as client:
        res = client.get("/v1/review/now", headers=headers)
        if headers is MOD:
            assert res.status_code == 200, res.text
            return res.json()
        return res


def sql(s, stmt):
    asyncio.run(run(s, lambda c: c.exec_driver_sql(stmt)))


def card_for(items, event_id):
    for it in items:
        ids = ([it["task"]["event_id"]] if it["kind"] == "task"
               else [r["event_id"] for r in it["group"]["reports"]])
        if event_id in ids:
            return it
    raise AssertionError(f"{event_id} not in the list")


def reason_texts(item):
    return " | ".join(r["text"] for r in item["reasons"])


def test_reasons_always_add_up_and_texts_exist(s):
    report(s, LANDSLIDE)
    [item] = now_list(s)
    assert item["kind"] == "task" and item["score"] == sum(r["points"] for r in item["reasons"])
    assert all(r["text"] and r["text_hi"] for r in item["reasons"])
    assert "high-impact" in reason_texts(item).lower()        # landslide is high impact


def test_pushed_group_comes_first(both):
    report(both, "Accident on the highway near the bridge", lat=30.7, ip="10.0.0.2")
    pushed = report(both, LANDSLIDE, ip="10.0.0.1")              # landslide + GPS: pushed
    items = now_list(both)
    assert items[0]["kind"] == "group"
    assert card_for(items, event_id_for(both, pushed)) is items[0]
    assert "push" in reason_texts(items[0]).lower()


def test_group_members_are_not_listed_twice(both):
    report(both, LANDSLIDE, ip="10.0.0.1")
    report(both, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2")
    items = now_list(both)
    assert [i["kind"] for i in items] == ["group"]


@pytest.mark.parametrize("minutes, points", [(5, 0), (20, 5), (45, 10), (180, 20)])
def test_waiting_time_bands(s, minutes, points):
    report(s, LANDSLIDE)
    then = (utcnow() - timedelta(minutes=minutes)).isoformat()
    sql(s, f"UPDATE review_tasks SET created_at = '{then}'")
    [item] = now_list(s)
    waiting = [r for r in item["reasons"] if "waiting" in r["text"].lower()]
    assert sum(r["points"] for r in waiting) == points
    assert item["waiting_minutes"] >= minutes - 1


def test_held_reports_are_in_the_list_but_lower(s):
    held = report(s, "saala harami, landslide near the village, road blocked", ip="10.0.0.1")
    normal = report(s, "Road blocked near the bridge, trucks stuck", lat=30.7, ip="10.0.0.2")
    items = now_list(s)
    h, n = card_for(items, event_id_for(s, held)), card_for(items, event_id_for(s, normal))
    assert items.index(h) > items.index(n)
    assert any(r["points"] < 0 and "held" in r["text"].lower() for r in h["reasons"])


def test_background_is_not_in_the_list(s):
    add_news(s)
    assert now_list(s) == []


def test_official_warning_adds_points(s):
    feed(s, warning())
    rid = report(s, LANDSLIDE)
    item = card_for(now_list(s), event_id_for(s, rid))
    assert any("official warning" in r["text"].lower() and r["points"] == 15
               for r in item["reasons"])


def test_sender_with_fake_reports_loses_points(s):
    from test_fast_alert_followup import decide
    first = report(s, LANDSLIDE, ip="10.0.0.5")
    with TestClient(create_app(s)) as client:
        decide(client, s, first, decision="reject", reject_reason="fake")
    second = report(s, "Road blocked again near the bridge", lat=30.6, ip="10.0.0.5")
    item = card_for(now_list(s), event_id_for(s, second))
    assert any(r["points"] == -10 for r in item["reasons"])


def test_cards_carry_the_usual_data_with_hints(s):
    feed(s, warning(), news("Landslide blocks road near Joshimath", 30.55, 79.55))
    report(s, LANDSLIDE)
    [item] = now_list(s)
    assert item["task"]["id"] and {"official_warning", "in_the_news"} <= {
        h["code"] for h in item["task"]["hints"]}


def test_login_required(s):
    assert now_list(s, headers={}).status_code == 401


def test_points_live_in_the_config_file(s):
    cfg = load_alert_rules(s.config_dir).needs_me_now
    assert cfg["points"]["pushed"] == 40 and cfg["points"]["held"] == -25
    assert cfg["hint_points"]["official_warning"] == 15
    assert [b["minutes"] for b in cfg["waiting"]] == [15, 30, 120]


# ----------------------------------------------------------------- review fixes 26 Nov

def test_empty_queue_gives_an_empty_list(s):
    assert now_list(s) == []


def test_sample_reports_only_when_samples_are_on(s):
    report(s, LANDSLIDE)
    sql(s, "UPDATE review_tasks SET is_mock = true")
    assert now_list(s) == []                                       # MOCK_MODE off
    assert len(now_list(s.model_copy(update={"mock_mode": True}))) == 1


def test_newest_items_keep_their_hint_points_beyond_the_cap(s, monkeypatch):
    """Review I1: hint work is capped, so the most important candidates get it first."""
    from cheqworld import config_files
    real = config_files.load_alert_rules

    def capped(d):
        # A copy: load_alert_rules is cached, so changing its result would set the cap for
        # every later test in the run (found 30 Nov 2026: a reward test passed only because).
        rules = copy.deepcopy(real(d))
        rules.raw["moderator_hints"]["max_cards"] = 1
        return rules
    monkeypatch.setattr("cheqworld.main.load_alert_rules", capped)
    feed(s, warning())
    report(s, "Road blocked near the bridge, trucks stuck", lat=30.7, ip="10.0.0.2")  # older
    rid = report(s, LANDSLIDE, ip="10.0.0.1")              # newer, high impact + warning
    item = card_for(now_list(s), event_id_for(s, rid))
    assert any("official warning" in r["text"].lower() for r in item["reasons"])


@pytest.mark.parametrize("reason, sign, word", [("flag_sensitive:x", 1, "flagged"),
                                                ("held_abuse:x", -1, "held")])
def test_group_takes_the_filter_state_of_its_reports(both, reason, sign, word):
    """Review I2: a group whose reports are flagged / all held gets that reason too."""
    report(both, LANDSLIDE, ip="10.0.0.1")
    sql(both, f"UPDATE review_tasks SET reasons = reasons || ARRAY['{reason}']")
    [group] = [i for i in now_list(both) if i["kind"] == "group"]
    assert any(r["points"] * sign > 0 and word in r["text"].lower() for r in group["reasons"])


def test_page_can_ask_for_more_than_the_default_cap(s):
    """Review I1 (15 Dec 2026, 3 tabs): the old Held / Flagged / Other tabs showed up to 200 each;
    To check is this list, so the page asks for up to 200 (default stays `max_items`)."""
    for i, place in enumerate(("village", "bridge", "market")):
        report(s, f"Landslide near the {place}, road blocked", ip=f"10.0.1.{i}")
    assert len(now_list(s)) == 3
    with TestClient(create_app(s)) as client:
        two = client.get("/v1/review/now?limit=2", headers=MOD)
        bad = client.get("/v1/review/now?limit=0", headers=MOD)
    assert two.status_code == 200 and len(two.json()) == 2
    assert bad.status_code == 422
