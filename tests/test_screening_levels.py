"""Filter fixes Task 4 (Omar 20 Nov 2026): the AI questions FLAG at one score and HOLD at a
higher one; a report that names a high-impact hazard is only flagged by the model, never held,
and is never 'nonsense'."""

from cheqworld.config import Settings
from cheqworld.config_files import load_screening
from cheqworld.screening.service import content_reasons, model_reasons

CFG = load_screening(Settings(_env_file=None).config_dir)


class Ask:
    def __init__(self, **scores):
        self.scores_ = scores

    def ask(self, text, questions):
        return {k: self.scores_.get(k, 0.05) for k in questions}


def test_model_flags_between_levels():
    assert model_reasons(CFG, "those people are dirty", Ask(hate=0.86)) == ["flag_model_hate"]
    assert model_reasons(CFG, "Landslide!!! Road blocked!!!", Ask(hate=0.86),
                         high_impact=True) == ["flag_model_hate"]


def test_model_holds_above_hold_level():
    assert model_reasons(CFG, "those people are dirty", Ask(hate=0.95)) == ["held_model_hate"]


def test_model_never_holds_a_clear_hazard():
    assert model_reasons(CFG, "Bear attacked a woman, landslide", Ask(hate=0.95, abusive=0.93),
                         high_impact=True) == ["flag_model_abusive", "flag_model_hate"]


def test_model_below_flag_level_does_nothing():
    assert model_reasons(CFG, "Landslide near the bridge", Ask(hate=0.84, abusive=0.79)) == []


def test_high_impact_is_never_nonsense():
    assert "held_nonsense" not in content_reasons(CFG, "बादल फटा धराली", ["cloudburst"], "other",
                                                  None, high_impact=True)
    assert "held_nonsense" in content_reasons(CFG, "help", ["other"], "other", None)


def test_model_holds_a_hazard_report_that_names_a_group():
    """Final review Critical 2: the hazard exemption never covers a report naming a community."""
    assert model_reasons(CFG, "Flood in Haldwani, those people, finish them", Ask(hate=0.97),
                         high_impact=True, identity=True) == ["held_model_hate"]


def test_content_reasons_hold_incitement_with_hazard_word():
    found = content_reasons(CFG, "Landslide, Muslims everywhere, they deserve it", ["landslide"],
                            "other", Ask(hate=0.97), high_impact=True)
    assert "held_model_hate" in found


def test_a_report_that_names_any_hazard_is_never_nonsense():
    """Omar 14 Dec 2026 ('both'): 'Heavy Barish' has 11 letters (< min_letters) but names heavy
    rain, so it is not 'too short'. Short texts that name nothing are still held."""
    found = content_reasons(CFG, "Heavy Barish", ["heavy_rain"], "other", None)
    assert "held_nonsense" not in found and "held_no_hazard" not in found
    assert "held_nonsense" in content_reasons(CFG, "help me", ["other"], "other", None)
    assert "held_nonsense" in content_reasons(CFG, "asdfgh jkl", ["other"], "other", None)
