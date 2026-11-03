from datetime import timedelta

from cheqworld.core.enums import EventTiming
from cheqworld.ingestion.timing import classify_timing
from cheqworld.schemas.common import Timestamps


def run(now, text="", hint=None, **ts):
    return classify_timing(timestamps=Timestamps(received_at=now, **ts), text=text,
                           reporter_hint=hint, now=now, live_window_hours=24,
                           post_after_hours=72)


def test_cap_future_onset_is_pre(now):
    r = run(now, onset_at=now + timedelta(hours=6), expires_at=now + timedelta(hours=18))
    assert r.classification == EventTiming.PRE and r.confidence == "high"


def test_cap_within_validity_is_live(now):
    r = run(now, onset_at=now - timedelta(hours=1), expires_at=now + timedelta(hours=5))
    assert r.classification == EventTiming.LIVE


def test_cap_expired_is_post(now):
    r = run(now, onset_at=now - timedelta(days=2), expires_at=now - timedelta(hours=1))
    assert r.classification == EventTiming.POST


def test_recent_event_time_is_live(now):
    assert run(now, event_time=now - timedelta(hours=2)).classification == EventTiming.LIVE


def test_old_event_time_is_post(now):
    assert run(now, event_time=now - timedelta(days=10)).classification == EventTiming.POST


def test_gap_between_windows_is_unclear(now):
    assert run(now, event_time=now - timedelta(hours=40)).classification == EventTiming.UNCLEAR


def test_conflicting_strong_signals_are_unclear(now):
    r = run(now, hint=EventTiming.PRE, event_time=now - timedelta(hours=1))
    assert r.classification == EventTiming.UNCLEAR


def test_reporter_hint_as_plain_string_matches(now):
    # Stored models keep enums as plain strings; equality must still hold.
    r = run(now, hint="LIVE", event_time=now - timedelta(hours=1))
    assert r.classification == EventTiming.LIVE


def test_text_cues_only(now):
    assert run(now, text="Heavy rain forecast for tomorrow").classification == EventTiming.PRE
    assert run(now, text="रास्ता अभी बंद है").classification == EventTiming.LIVE
    assert run(now, text="Road reopened yesterday").classification == EventTiming.POST


def test_no_information_is_unclear(now):
    r = run(now, text="Something near the bridge")
    assert r.classification == EventTiming.UNCLEAR and r.confidence == "low"
