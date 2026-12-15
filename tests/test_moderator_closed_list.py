"""Moderator page in 3 tabs (Omar 15 Dec 2026): the Closed tab lists the newest decisions first,
so `GET /v1/review/tasks` can sort by the time of the decision."""

from test_review_background import add_news, sql, tasks


def test_closed_list_newest_decision_first(fa):
    add_news(fa, "a", "Flood warning issued for Chamoli villages")
    add_news(fa, "b", "Heavy rain alert for Dehradun district")
    sql(fa, "UPDATE review_tasks t SET status = 'done', decision = 'acknowledge', "
            "decided_by = 'system', decided_at = now() - CASE r.external_id "
            "WHEN 'a' THEN interval '3 hours' ELSE interval '1 hour' END "
            "FROM events e JOIN raw_items r ON r.id = e.raw_item_id WHERE e.id = t.event_id")
    queue = tasks(fa, status="done").json()                  # queue order: oldest report first
    newest = tasks(fa, status="done", order="newest_decided").json()
    assert len(newest) == 2 and [x["id"] for x in newest] == [x["id"] for x in queue][::-1]
    assert newest[0]["decided_at"] > newest[1]["decided_at"]
    assert tasks(fa, status="done", order="bad").status_code == 422
