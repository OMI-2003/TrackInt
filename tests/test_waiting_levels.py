"""Waiting-time warning (Omar 26 Nov 2026): every moderator card says how long it waited and
turns amber after 30 min, red after 2 h; the health page adds a CRITICAL line after 2 h.
Help only: nothing is decided or hidden."""

import pytest
from apiutil import ADMIN_KEY, MOD
from fastapi.testclient import TestClient
from test_fast_alert_gate import report
from test_moderator_hints import LANDSLIDE
from test_needs_me_now import sql

from cheqworld.config_files import load_alert_rules
from cheqworld.main import create_app
from cheqworld.review.now import waiting_level

ADMIN = {"X-API-Key": ADMIN_KEY}


@pytest.fixture
def s(fa):
    return fa.model_copy(update={"fast_alerts_enabled": False})


def get(s, path, headers=MOD, **params):
    with TestClient(create_app(s)) as client:
        res = client.get(path, params=params, headers=headers)
        assert res.status_code == 200, res.text
        return res.json()


def age(s, minutes):
    sql(s, f"UPDATE review_tasks SET created_at = now() - interval '{minutes} minutes'")
    sql(s, f"UPDATE fast_alerts SET created_at = now() - interval '{minutes} minutes'")
    sql(s, f"UPDATE fast_alert_events SET added_at = now() - interval '{minutes} minutes'")


@pytest.mark.parametrize("minutes, level", [(0, "ok"), (29, "ok"), (30, "amber"), (119, "amber"),
                                            (120, "red"), (600, "red")])
def test_levels_and_boundaries(s, minutes, level):
    cfg = load_alert_rules(s.config_dir).needs_me_now
    assert cfg["waiting_levels"] == {"amber": 30, "red": 120}
    assert waiting_level(minutes, cfg) == level


@pytest.mark.parametrize("minutes, level", [(5, "ok"), (45, "amber"), (150, "red")])
def test_queue_cards_carry_the_level(s, minutes, level):
    report(s, LANDSLIDE)
    age(s, minutes)
    for grouped in (False, True):
        [task] = get(s, "/v1/review/tasks", grouped=grouped)
        assert task["waiting_level"] == level and task["waiting_minutes"] >= minutes - 1
    [item] = get(s, "/v1/review/now")
    assert item["waiting_level"] == level


def test_groups_carry_the_level(fa):
    shown = fa.model_copy(update={"unverified_display_enabled": True})
    report(shown, LANDSLIDE)
    age(shown, 45)
    [group] = get(shown, "/v1/review/unverified")
    assert group["waiting_level"] == "amber" and group["waiting_minutes"] >= 44


def test_health_page_turns_critical_after_two_hours(s):
    report(s, LANDSLIDE)
    age(s, 150)
    warnings = get(s, "/v1/admin/monitor", headers=ADMIN)["warnings"]
    assert any(w["level"] == "critical" and "2 hours" in w["text"] for w in warnings), warnings
    age(s, 70)
    warnings = get(s, "/v1/admin/monitor", headers=ADMIN)["warnings"]
    assert not any("2 hours" in w["text"] for w in warnings)
    assert any("1 hour" in w["text"] for w in warnings)          # the old warning stays


def test_bundle_waits_as_long_as_its_oldest_report(s):
    """Review I1: the bundle's head is the most urgent report, not the oldest one."""
    report(s, LANDSLIDE, ip="10.0.0.1")
    report(s, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2")
    sql(s, "UPDATE review_tasks SET created_at = now() - interval '150 minutes' "
           "WHERE created_at = (SELECT min(created_at) FROM review_tasks)")
    sql(s, "UPDATE review_tasks SET priority = 'urgent' "
           "WHERE created_at = (SELECT max(created_at) FROM review_tasks)")
    [card] = get(s, "/v1/review/tasks", grouped=True)
    assert card["report_count"] == 2 and card["priority"] == "urgent"
    assert card["waiting_level"] == "red" and card["waiting_minutes"] >= 149


def test_decided_tasks_have_no_waiting_time(s):
    report(s, LANDSLIDE)
    age(s, 150)
    sql(s, "UPDATE review_tasks SET status = 'done', decision = 'acknowledge'")
    [task] = get(s, "/v1/review/tasks", status="done")
    assert task["waiting_level"] is None and task["waiting_minutes"] is None


def test_missing_setting_falls_back_to_defaults():
    assert waiting_level(45, {}) == "amber" and waiting_level(130, {}) == "red"
