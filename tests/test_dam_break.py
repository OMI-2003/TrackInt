"""Omar 20 Nov 2026 (after the final review): a dam-break report is a classic hoax. One
person's report is shown as UNVERIFIED (top of the queue) but never pushes alone - a second,
separate person is needed. A chain message that predicts a disaster ("sabko bhejo, kal Tehri dam
tootega") is held as a rumour."""

import pytest
from test_fast_alert_gate import alerts, report

from cheqworld.classification.keywords import suggest_categories
from cheqworld.config import Settings
from cheqworld.config_files import load_screening, load_taxonomy
from cheqworld.screening.rules import word_reasons

CONFIG = Settings(_env_file=None).config_dir
TAX, CFG = load_taxonomy(CONFIG), load_screening(CONFIG)


@pytest.mark.parametrize("text", ["Tehri dam toot gaya, Haridwar khali karo",
                                  "Tehri dam is going to break tonight, leave Haridwar now",
                                  "टिहरी बांध टूट गया", "Dam burst near Joshimath, water coming"])
def test_dam_break_wording(text):
    assert "dam_break" in {c.label for c in suggest_categories(text, TAX)}


def test_one_dam_break_report_never_pushes(fa):
    report(fa, "Tehri dam toot gaya, flash flood aa raha hai, paani badh raha", ip="10.0.0.1")
    assert alerts(fa) == []


def test_second_person_dam_break_pushes(fa):
    report(fa, "Tehri dam toot gaya, flash flood aa raha hai", ip="10.0.0.1")
    report(fa, "Dam burst, water coming fast down the valley", lat=30.501, ip="10.0.0.2")
    [alert] = alerts(fa)
    assert (alert["hazard"], alert["trigger_rule"]) == ("dam_break", "two_reports")


@pytest.mark.parametrize("text", ["sabko bhejo, kal Tehri dam tootega",
                                  "Tehri dam is going to break tonight, please share",
                                  "forward this to everyone, dam is going to break tonight"])
def test_chain_plus_prediction_is_held(text):
    assert any(r.startswith("held_rumour") for r in word_reasons(CFG, text))


def test_chain_without_prediction_only_flags():
    assert word_reasons(CFG, "Badrinath highway blocked at Lambagad, please share") == [
        "flag_chain:please share"]
