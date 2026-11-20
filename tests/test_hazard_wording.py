"""Filter fixes Task 8 (Omar 20 Nov 2026): everyday Hinglish/Hindi/English hazard wording is
recognised, so real reports are not held as 'no hazard found'."""

import pytest

from cheqworld.classification.keywords import suggest_categories
from cheqworld.config import Settings
from cheqworld.config_files import load_taxonomy

TAX = load_taxonomy(Settings(_env_file=None).config_dir)


def labels(text):
    return {c.label for c in suggest_categories(text, TAX)}


@pytest.mark.parametrize(("text", "label"), [
    ("patthar gire road pe", "landslide"),
    ("pahad gira Gauchar ke paas", "landslide"),
    ("pul tuta Gauchar mein", "infrastructure_outage"),
    ("Pul bah gaya!!! Gauchar", "infrastructure_outage"),
    ("gaadi khai mein giri", "accident"),
    ("Car fell in the river near Rishikesh!!", "accident"),
    ("ghar gir gaya baarish mein", "infrastructure_outage"),
    ("nadi ka paani badh raha hai", "flood"),
    ("घर में दरारें आ गई जोशीमठ में", "landslide"),
    ("Cracks in houses at Joshimath, land sinking", "landslide"),
    ("Joshimath mein darar badh rahi", "landslide"),
    ("Bear attacked a woman in Chamoli", "wildlife_attack"),
    ("guldar ne bachche par hamla kiya", "wildlife_attack"),
    ("Bhalu ne hamla kiya", "wildlife_attack"),
    ("Tree fell on the road near Mussoorie", "road_blockage"),
    ("BJP rally causing jam on Rajpur Road", "road_blockage"),
    ("Congress workers blocking highway near Dehradun", "road_blockage"),
    ("Sikh pilgrims stuck near Hemkund Sahib due to snow", "snow_avalanche"),
    ("sabko bhejo, kal Tehri dam tootega", "dam_break"),
    ("Houses flooded after the rain", "flood"),
])
def test_everyday_wording(text, label):
    assert label in labels(text)


def test_no_new_false_category_for_names():
    assert labels("Thakur ji ka ghar") == {"other"}


def test_hinglish_aage_is_not_fire():
    assert "fire" not in labels("aage bhejo sabko")
