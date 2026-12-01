"""Fast unverified alerts (approved by Omar 17 Nov 2026): settings and rules file."""

from cheqworld.config import Settings
from cheqworld.core.enums import AlertKind


def test_fast_alert_rules_load(rules, taxonomy):
    fa = rules.fast_alerts
    assert rules.version == "2026.12-r5"   # r5 (1 Dec 2026): confirmed alerts end
    assert fa["single_report_types"] == ["flood", "cloudburst", "landslide", "snow_avalanche"]
    assert fa["two_report_types"] == ["fire", "accident", "medical_emergency", "earthquake",
                                      "dam_break"]
    assert fa["no_single_report_with"] == ["dam_break"]   # Omar 20 Nov: dam-break hoaxes
    assert fa["radius_m"] == {"single": 5000, "two": 10000}
    assert fa["max_gps_accuracy_m"] == 1000
    assert fa["second_report_radius_m"] == 5000
    assert fa["second_report_window_hours"] == 1
    assert fa["per_district_per_hour"] == 3
    assert fa["per_sender_per_day"] == 1
    assert fa["unconfirmed_after_hours"] == 3
    assert fa["auto_close_after_hours"] == 6
    for label in fa["single_report_types"] + fa["two_report_types"]:
        assert taxonomy.is_high_impact(label), label
        assert set(fa["hazard_names"][label]) == {"en", "hi"}
    assert set(fa["texts"]) == {"incident_title", "alert_title", "alert_body", "confirmed_title",
                                "confirmed_body", "cancelled_title", "cancelled_body",
                                "feed_label", "feed_label_stale"}
    for key, text in fa["texts"].items():
        assert set(text) == {"en", "hi"}, key


def test_fast_alerts_off_by_default():
    assert Settings(_env_file=None).fast_alerts_enabled is False


def test_unverified_report_alert_kind():
    assert AlertKind.UNVERIFIED_REPORT == "unverified_report"
