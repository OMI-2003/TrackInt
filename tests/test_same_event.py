"""'Possibly the same event' links (place + time + shared hazard type, no model) and the keyword
fixes they rely on (Hinglish words, plurals)."""

import pytest
from apiutil import MOD, drain_worker, event_id_for
from fastapi.testclient import TestClient

from cheqworld.classification.evaluate import evaluate_same_event, load_rows
from cheqworld.classification.keywords import suggest_categories
from cheqworld.config import PROJECT_ROOT
from cheqworld.config_files import load_taxonomy
from cheqworld.main import create_app

TAXONOMY = load_taxonomy(PROJECT_ROOT / "config")
EVAL = PROJECT_ROOT / "tests" / "fixtures" / "eval"
JOSHIMATH = {"lat": "30.555", "lon": "79.565"}


def labels(text):
    return {c.label for c in suggest_categories(text, TAXONOMY)} - {"other"}


@pytest.mark.parametrize("text, expected", [
    ("Mild tremors jolted Pithoragarh", {"earthquake"}),            # plural
    ("Two landslides on the Gangotri road", {"landslide"}),
    ("Road pe malba aa gaya hai", {"landslide"}),                    # Hinglish
    ("Jangal jal raha hai, bahut dhuan hai", {"fire"}),
    ("Bhukamp ke jhatke Uttarkashi mein", {"earthquake"}),
    ("Barf girne se raasta band ho gaya", {"snow_avalanche", "road_blockage"}),
    ("Baadal phata gaon ke upar", {"cloudburst"}),
])
def test_plural_and_hinglish_keywords(text, expected):
    assert expected <= labels(text)


@pytest.mark.parametrize("text", [
    "Aaj mausam bahut accha hai, dhoop nikli hai",
    "Uske baad hum ghar gaye",          # "baad" (after) is not "baadh" (flood)
    "Pahad bahut sundar hai",           # "pahad" (mountain) alone is not a landslide
])
def test_everyday_hinglish_is_not_a_hazard(text):
    assert labels(text) == set()


def send(client, text, lat="30.555", lon="79.565", ip="10.0.0.1"):
    return client.post("/v1/reports", data={"report_type": "text", "text": text,
                                            "lat": lat, "lon": lon},
                       headers={"X-Forwarded-For": ip}).json()["report_id"]


def test_same_event_is_linked_other_hazards_and_far_places_are_not(settings):
    s = settings.model_copy(update={"trust_proxy_headers": True})
    with TestClient(create_app(s)) as client:
        first = send(client, "Landslide blocked the Badrinath highway near Joshimath")
        drain_worker(s)
        same = send(client, "जोशीमठ के पास मलबा आने से बद्रीनाथ मार्ग बंद", ip="10.0.0.2")
        fire = send(client, "Forest fire on the hill near Joshimath", ip="10.0.0.3")
        far = send(client, "Landslide on the road near Gopeshwar", lat="30.41", lon="79.32",
                   ip="10.0.0.4")  # about 27 km away
        drain_worker(s)

        def event(rid):
            return client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()["event"]

        linked = event(same)
        [link] = linked["extra"]["possible_same_events"]
        assert link["event_id"] == event_id_for(s, first)
        assert "landslide" in link["shared_categories"] and link["distance_m"] < 100
        assert any(sig["code"] == "possible_same_event" for sig in linked["quality"]["signals"])
        assert linked["duplicate"]["duplicate_of"] is None   # nothing hidden or merged
        assert linked["review"]["required"] is True
        for rid in (fire, far):
            assert "possible_same_events" not in event(rid)["extra"]


def test_measured_same_event_links_on_report_pairs():
    """Keyword rules only (model off), 16 Nov 2026: v1 14/20 found, 2/11 wrong; held-out
    7/8 with the model on; here the floor for keywords alone on the held-out set."""
    result = evaluate_same_event(load_rows(EVAL / "similar_pairs_v2_holdout.jsonl"), labels)
    found, total = map(int, result["same_event_found"].split("/"))
    assert found >= 5 and result["wrong_links"] == "0/8"
