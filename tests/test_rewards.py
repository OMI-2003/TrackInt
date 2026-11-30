"""Reporter rewards, Task 2 (Omar 30 Nov 2026): points only from moderator decisions, worked out
from the stored decisions every time; tags New / Reliable / Trusted / Watch from config.
+10 per confirmed incident, +5 first reporter, +2 photo/voice, -15 fake or abusive, 0 for an
honest mistake (not_true) and every other reason."""

import asyncio
from datetime import timedelta

from apiutil import MOD, drain_worker, event_id_for, run_db
from fastapi.testclient import TestClient
from sqlalchemy import update
from test_fast_alert_followup import decide, task_id
from test_fast_alert_gate import report

from cheqworld.config_files import load_alert_rules
from cheqworld.core.timeutil import utcnow
from cheqworld.db import tables as t
from cheqworld.main import create_app
from cheqworld.review import rewards

A = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa"
B = "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb"
LANDSLIDE = "Landslide near the village, road blocked"


def summary(s, rid, demo=False):
    eid = event_id_for(s, rid)
    rules = load_alert_rules(s.config_dir)
    out = asyncio.run(run_db(s, lambda c: rewards.summaries_for_events(c, rules, demo, [eid])))
    return out.get(eid)


def profile(s, rid):
    eid = event_id_for(s, rid)
    rules = load_alert_rules(s.config_dir)
    return asyncio.run(run_db(s, lambda c: rewards.reporter_profile(c, rules, False, eid)))


def sql(s, stmt):
    asyncio.run(run_db(s, lambda c: c.execute(stmt)))


def confirm(client, s, rid, incident=None):
    if incident is None:
        return decide(client, s, rid, decision="create_incident", title="Landslide",
                      confirmed_categories=["landslide"])["incident_id"]
    decide(client, s, rid, decision="link_to_incident", incident_id=incident)
    return incident


def test_confirmed_points_and_first_reporter(fa):
    a = report(fa, LANDSLIDE, reporter=A, ip="10.0.1.1")
    b = report(fa, "Landslide here too, boulders on the road", lat=30.501, reporter=B,
               ip="10.0.1.2")
    with TestClient(create_app(fa)) as client:
        inc = confirm(client, fa, b)              # the moderator starts from B's report ...
        confirm(client, fa, a, inc)               # ... but A reported first
    sa, sb = summary(fa, a), summary(fa, b)
    assert (sa["points"], sa["confirmed"], sa["first_reports"]) == (15, 1, 1)
    assert (sb["points"], sb["confirmed"], sb["first_reports"]) == (10, 1, 0)
    assert sa["correct"] == 1 and sa["judged"] == 1 and sa["correct_pct"] == 100


def test_photo_proof_bonus(fa):
    with TestClient(create_app(fa)) as client:
        res = client.post("/v1/reports", data={
            "report_type": "photo", "text": "Landslide on the road, photo attached",
            "lat": "30.5", "lon": "79.5", "timing_hint": "LIVE"},
            files={"file": ("road.jpg", b"\xff\xd8\xff\xe0fake-jpeg", "image/jpeg")},
            headers={"X-Forwarded-For": "10.0.1.3", "X-Reporter-Id": A})
        assert res.status_code == 202, res.text
        rid = res.json()["report_id"]
        drain_worker(fa)
        confirm(client, fa, rid)
    s = summary(fa, rid)
    assert (s["points"], s["proof"]) == (17, 1)        # 10 confirmed + 5 first + 2 photo


def test_same_incident_counts_once(fa):
    rids = [report(fa, f"Landslide near the village, road blocked, update {n}",
                   lat=30.5 + n * 0.001, reporter=A, ip="10.0.1.4") for n in range(3)]
    with TestClient(create_app(fa)) as client:
        inc = confirm(client, fa, rids[0])
        for rid in rids[1:]:
            confirm(client, fa, rid, inc)
    s = summary(fa, rids[2])
    assert (s["points"], s["confirmed"], s["first_reports"]) == (15, 1, 1)
    per_report = [r["points"] for r in profile(fa, rids[0])["reports"]]
    assert sorted(per_report) == [0, 0, 15]            # shown once, on the earliest report


def test_fake_and_abusive_minus_15_honest_zero(fa):
    reasons = ["fake", "abusive", "not_true", "outside_area"]
    rids = [report(fa, f"Flash flood in the river near bridge {n}", lat=30.2 + n * 0.1,
                   reporter=A, ip=f"10.0.2.{n}") for n in range(len(reasons))]
    with TestClient(create_app(fa)) as client:
        for rid, why in zip(rids, reasons, strict=True):
            decide(client, fa, rid, decision="reject", reject_reason=why)
    s = summary(fa, rids[0])
    assert s["points"] == -30
    assert s["rejected"]["not_true"] == 1 and s["rejected"]["outside_area"] == 1
    assert s["fake"] == 2 and s["judged"] == 2 and s["correct"] == 0   # honest ones not judged
    assert s["decided"] == 4 and s["tag"] == "watch"


def test_reopen_changes_points(fa):
    rid = report(fa, LANDSLIDE, reporter=A)
    with TestClient(create_app(fa)) as client:
        decide(client, fa, rid, decision="reject", reject_reason="fake")
        assert summary(fa, rid)["points"] == -15
        tid = task_id(client, fa, rid)
        assert client.post(f"/v1/review/tasks/{tid}/reopen", headers=MOD).status_code == 200
        assert summary(fa, rid)["points"] == 0
        confirm(client, fa, rid)
    assert summary(fa, rid)["points"] == 15


def test_retracted_incident_no_points(fa):
    rid = report(fa, LANDSLIDE, reporter=A)
    with TestClient(create_app(fa)) as client:
        inc = confirm(client, fa, rid)
    sql(fa, update(t.incidents).where(t.incidents.c.id == inc).values(state="retracted"))
    s = summary(fa, rid)
    assert (s["points"], s["confirmed"]) == (0, 0)


def test_no_reporter_no_profile(fa):
    rid = report(fa, LANDSLIDE)                        # older app: no reporter ID
    assert summary(fa, rid) is None and profile(fa, rid) is None


def test_profile_lists_reports_without_the_id(fa):
    rid = report(fa, LANDSLIDE, reporter=A)
    p = profile(fa, rid)
    assert p["reports_sent"] == 1 and p["reports"][0]["event_id"] == event_id_for(fa, rid)
    assert p["reports"][0]["decision"] is None and p["reports"][0]["title"]
    assert A not in str(p) and "reporter_hash" not in str(p)


# ------------------------------------------------------------------------ tags (pure rules)

TAGS = {"watch": {"recent_days": 30, "below_correct_pct": 50},
        "new": {"below_decided": 5},
        "trusted": {"min_confirmed": 50, "min_correct_pct": 90, "min_hazards": 3,
                    "min_active_days": 30},
        "reliable": {"min_confirmed": 10, "min_correct_pct": 80}}


def stats(**kw):
    base = {"decided": 0, "confirmed": 0, "correct_pct": None, "hazards": [],
            "active_days": 0, "recent_fake": False}
    return base | kw


def test_tag_rules():
    tag = rewards.tag_for
    assert tag(stats(), TAGS) == "new"
    assert tag(stats(decided=4, confirmed=4, correct_pct=100), TAGS) == "new"
    assert tag(stats(decided=6, confirmed=6, correct_pct=100), TAGS) is None   # no tag yet
    assert tag(stats(decided=10, confirmed=10, correct_pct=100), TAGS) == "reliable"
    assert tag(stats(decided=12, confirmed=10, correct_pct=79), TAGS) is None
    trusted = stats(decided=50, confirmed=50, correct_pct=96,
                    hazards=["flood", "fire", "landslide"], active_days=31)
    assert tag(trusted, TAGS) == "trusted"
    assert tag(trusted | {"active_days": 29}, TAGS) == "reliable"
    assert tag(trusted | {"hazards": ["flood", "fire"]}, TAGS) == "reliable"
    assert tag(trusted | {"recent_fake": True}, TAGS) == "watch"      # watch comes first
    assert tag(stats(decided=6, confirmed=2, correct_pct=40), TAGS) == "watch"
    assert tag(stats(decided=1, confirmed=0, correct_pct=0), TAGS) == "watch"


def test_watch_clears_after_30_clean_days(fa):
    rids = [report(fa, f"Flash flood in the river near bridge {n}", lat=30.2 + n * 0.1,
                   reporter=A, ip=f"10.0.3.{n}") for n in range(4)]
    with TestClient(create_app(fa)) as client:
        decide(client, fa, rids[0], decision="reject", reject_reason="fake")
        for n, rid in enumerate(rids[1:]):
            inc = decide(client, fa, rid, decision="create_incident", title=f"Flood {n}",
                         confirmed_categories=["flood"])["incident_id"]
            assert inc
    assert summary(fa, rids[0])["tag"] == "watch"            # fake decided just now
    old = utcnow() - timedelta(days=31)
    sql(fa, update(t.events).where(t.events.c.reject_reason == "fake")
        .values(review_decided_at=old))
    s = summary(fa, rids[0])
    assert s["tag"] == "new" and s["correct_pct"] == 75      # 3 of 4: no longer Watch


def test_demo_levels_reliable_after_three(fa):
    rids = [report(fa, f"Flash flood in the river near bridge {n}", lat=30.2 + n * 0.1,
                   reporter=A, ip=f"10.0.4.{n}") for n in range(3)]
    with TestClient(create_app(fa)) as client:
        for n, rid in enumerate(rids):
            decide(client, fa, rid, decision="create_incident", title=f"Flood {n}",
                   confirmed_categories=["flood"])
    assert summary(fa, rids[0])["tag"] == "new"
    assert summary(fa, rids[0], demo=True)["tag"] == "reliable"


def test_confirm_group_counts_once_per_reporter(fa):
    """Review: the one-tap group confirm (all reports of an UNVERIFIED group at once): A's two
    reports count once (+15 as first reporter), B's later report +10."""
    a1 = report(fa, LANDSLIDE, reporter=A, ip="10.0.6.1")
    a2 = report(fa, "Landslide again here, more debris on the road", lat=30.5005,
                reporter=A, ip="10.0.6.1")
    b = report(fa, "Landslide here too, boulders on the road", lat=30.501, reporter=B,
               ip="10.0.6.2")
    with TestClient(create_app(fa)) as client:
        groups = client.get("/v1/review/unverified", headers=MOD).json()
        [group] = [g for g in groups if g["status"] == "active"]
        assert len(group["reports"]) == 3
        res = client.post(f"/v1/review/unverified/{group['id']}/confirm", headers=MOD,
                          json={"basis": "several_reports"})
        assert res.status_code == 200, res.text
    sa, sb = summary(fa, a2), summary(fa, b)
    assert (sa["points"], sa["confirmed"], sa["first_reports"]) == (15, 1, 1)
    assert (sb["points"], sb["confirmed"], sb["first_reports"]) == (10, 1, 0)
    assert summary(fa, a1) == sa


def test_related_bundle_counts_once(settings):
    """Review: one decision for a bundle of 'possibly the same event' reports
    (apply_to_related) gives the reporter +15 once (setup as test_review_queue_grouping)."""
    first = report(settings, "Landslide blocks the road", lat=30.50, timing=None, reporter=A)
    report(settings, "Big landslide, debris on road", lat=30.51, timing=None, reporter=A)
    report(settings, "Landslide near the bridge", lat=30.52, timing=None, reporter=B)
    with TestClient(create_app(settings)) as client:
        [card] = client.get("/v1/review/tasks", headers=MOD,
                            params={"grouped": "true"}).json()
        assert len(card["related_task_ids"]) == 2
        res = client.post(f"/v1/review/tasks/{card['id']}/decision", headers=MOD, json={
            "decision": "create_incident", "title": "Landslide", "timing_override": "LIVE",
            "confirmed_categories": ["landslide"], "apply_to_related": True})
        assert res.status_code == 200, res.text
    s = summary(settings, first)
    assert (s["points"], s["confirmed"], s["first_reports"]) == (15, 1, 1)
