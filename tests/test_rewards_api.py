"""Reporter rewards, Task 3 (Omar 30 Nov 2026): the moderator sees the reporter's tag and points
as a hint chip, Trusted/Reliable move up a little in Needs me now, Watch is a chip without
points, the profile endpoint never returns the ID or its hash, and the public sees nothing."""

from apiutil import MOD, event_id_for
from fastapi.testclient import TestClient
from test_fast_alert_followup import decide
from test_fast_alert_gate import report
from test_needs_me_now import card_for

from cheqworld.main import create_app

A = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa"


def confirmed_reports(s, n, reporter=A):
    """n earlier reports by one reporter, each confirmed as its own incident."""
    rids = [report(s, f"Flash flood in the river near bridge {i}", lat=30.2 + i * 0.1,
                   reporter=reporter, ip=f"10.0.5.{i}") for i in range(n)]
    with TestClient(create_app(s)) as client:
        for i, rid in enumerate(rids):
            decide(client, s, rid, decision="create_incident", title=f"Flood {i}",
                   confirmed_categories=["flood"])
    return rids


def chips(client, s, rid):
    eid = event_id_for(s, rid)
    return [h for h in client.get(f"/v1/events/{eid}", headers=MOD).json()["hints"]
            if h["code"].startswith("reporter")]


def test_reporter_chip_on_cards_and_detail(fa):
    s = fa.model_copy(update={"reward_demo_levels": True})     # Reliable after 3
    confirmed_reports(s, 3)
    rid = report(s, "Landslide near the village, road blocked", lat=30.9, reporter=A,
                 ip="10.0.5.9")
    with TestClient(create_app(s)) as client:
        [h] = chips(client, s, rid)
        assert h["code"] == "reporter_reliable" and h["points"] == 45   # 3 x (10 + 5 first)
        assert h["text"] == "Reliable reporter · 45 pts · 3 of 3 correct" and h["text_hi"]
        tasks = client.get("/v1/review/tasks", headers=MOD).json()
        card = next(x for x in tasks if x["event_id"] == event_id_for(s, rid))
        assert any(c["code"] == "reporter_reliable" for c in card["hints"])


def test_new_reporter_chip(fa):
    rid = report(fa, "Landslide near the village, road blocked", reporter=A)
    with TestClient(create_app(fa)) as client:
        [h] = chips(client, fa, rid)
    assert h["code"] == "reporter_new" and h["text"] == "New reporter · 0 pts · nothing decided yet"


def test_no_reporter_no_chip(fa):
    rid = report(fa, "Landslide near the village, road blocked")
    with TestClient(create_app(fa)) as client:
        assert chips(client, fa, rid) == []


def test_needs_me_now_points(fa):
    s = fa.model_copy(update={"reward_demo_levels": True})
    confirmed_reports(s, 3)
    rid = report(s, "Landslide near the village, road blocked", lat=30.9, reporter=A,
                 ip="10.0.5.9")
    with TestClient(create_app(s)) as client:
        items = client.get("/v1/review/now", headers=MOD).json()
    # The new report's own card (a single report or an UNVERIFIED group, whichever it became);
    # the earlier groups wait for their incidents to be published and carry the chip too.
    card = card_for(items, event_id_for(s, rid))
    [reason] = [r for r in card["reasons"] if r["text"].startswith("Reliable reporter")]
    assert reason["points"] == 5


def test_watch_chip_no_points(fa):
    first = report(fa, "Flash flood in the river near the bridge", lat=30.2, reporter=A,
                   ip="10.0.5.1")
    with TestClient(create_app(fa)) as client:
        decide(client, fa, first, decision="reject", reject_reason="fake")
    rid = report(fa, "Landslide near the village, road blocked", lat=30.9, reporter=A,
                 ip="10.0.5.2")
    with TestClient(create_app(fa)) as client:
        [h] = chips(client, fa, rid)
        assert h["code"] == "reporter_watch" and h["points"] == -15
        items = client.get("/v1/review/now", headers=MOD).json()
    [card] = [i for i in items if any(h["code"] == "reporter_watch"
                                      for h in i[i["kind"]]["hints"])]
    assert not any(r["text"].startswith("Check carefully") for r in card["reasons"])


def test_profile_endpoint(fa):
    rid = report(fa, "Landslide near the village, road blocked", reporter=A)
    plain = report(fa, "Flash flood in the river near the bridge", lat=30.2, ip="10.0.5.3")
    with TestClient(create_app(fa)) as client:
        url = f"/v1/events/{event_id_for(fa, rid)}/reporter"
        assert client.get(url).status_code == 401
        res = client.get(url, headers=MOD)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["tag"] == "new" and body["reports_sent"] == 1 and len(body["reports"]) == 1
        assert A not in res.text and "reporter_hash" not in res.text
        assert client.get(f"/v1/events/{event_id_for(fa, plain)}/reporter",
                          headers=MOD).status_code == 404
        assert client.get("/v1/events/nope/reporter", headers=MOD).status_code == 404


def test_group_reject_with_reason_counts(fa):
    rid = report(fa, "Flash flood in the river near the school", reporter=A)
    with TestClient(create_app(fa)) as client:
        groups = client.get("/v1/review/unverified", headers=MOD).json()
        gid = groups[0]["id"] if isinstance(groups, list) else groups["groups"][0]["id"]
        bad = client.post(f"/v1/review/unverified/{gid}/reject", headers=MOD,
                          json={"reason": "made up", "reject_reason": "nonsense"})
        assert bad.status_code == 422
        ok = client.post(f"/v1/review/unverified/{gid}/reject", headers=MOD,
                         json={"reason": "made up", "reject_reason": "fake"})
        assert ok.status_code == 200, ok.text
        body = client.get(f"/v1/events/{event_id_for(fa, rid)}/reporter", headers=MOD).json()
    assert body["points"] == -15 and body["rejected"]["fake"] == 1


def test_public_never_sees_reporter(fa):
    rid = report(fa, "Flash flood in the river near the school", reporter=A)
    with TestClient(create_app(fa)) as client:
        for url in ("/v1/alerts", f"/v1/reports/{rid}"):
            text = client.get(url).text
            assert "reporter_" not in text and "pts" not in text and A not in text
