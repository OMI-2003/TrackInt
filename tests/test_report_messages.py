"""The message a reporter sees (Omar 20 Nov 2026): it must say what really happens. With "show
at once" on, a report may appear at once on the map as UNVERIFIED; with it off, nothing is
public before a moderator checks. Every message also comes in Hindi (`message_hi`)."""

import pytest
from apiutil import drain_worker
from fastapi.testclient import TestClient

from cheqworld.main import create_app


def send(s, text="Landslide near Joshimath, road blocked", ip="10.0.0.1"):
    with TestClient(create_app(s)) as client:
        res = client.post("/v1/reports", data={"report_type": "text", "text": text},
                          headers={"X-Forwarded-For": ip})
        assert res.status_code in (200, 202), res.text
        return res.json()


def status_of(s, report_id):
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/reports/{report_id}").json()


@pytest.fixture
def shown(settings):
    return settings.model_copy(update={"unverified_display_enabled": True,
                                       "trust_proxy_headers": True})


@pytest.fixture
def hidden(settings):
    return settings.model_copy(update={"unverified_display_enabled": False,
                                       "trust_proxy_headers": True})


def test_message_says_it_may_appear_at_once(shown):
    body = send(shown)
    assert "may appear at once on the map marked UNVERIFIED" in body["message"]
    assert "without your name or exact location" in body["message"]
    assert "before anything is published" not in body["message"]
    assert "112" in body["message"] and "112" in body["message_hi"]
    assert "असत्यापित" in body["message_hi"]


def test_message_with_show_at_once_off_keeps_the_review_promise(hidden):
    body = send(hidden)
    assert "reviewed by a moderator before anything is published" in body["message"]
    assert "112" in body["message_hi"]


def test_processed_status_matches_the_switch(shown, hidden):
    rid = send(shown)["report_id"]
    drain_worker(shown)
    st = status_of(shown, rid)
    assert st["status"] == "processed"
    assert "UNVERIFIED" in st["message"] and st["message_hi"]
    rid2 = send(hidden, text="Flood near Rishikesh, water rising", ip="10.0.0.2")["report_id"]
    drain_worker(hidden)
    assert "before anything is published" in status_of(hidden, rid2)["message"]


def test_repeat_message_has_hindi(shown):
    send(shown)
    again = send(shown)
    assert again["status"] == "already_received" and "112" in again["message_hi"]
