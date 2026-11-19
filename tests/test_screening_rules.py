"""Report filter word and nonsense rules (approved by Omar 19 Nov 2026): abuse, sensitive topics
(religion, caste, community, politics), rumours/threats, nonsense - with spelling tricks
cleaned up first; Uttarakhand place names and road numbers are never caught by accident."""

import pytest

from cheqworld.config import Settings
from cheqworld.config_files import load_screening
from cheqworld.screening import rules

CFG = load_screening(Settings(_env_file=None).config_dir)


def reasons(text):
    return rules.word_reasons(CFG, text)


@pytest.mark.parametrize("text", ["f*ck this road", "chuuutiya log", "b h e n c h o d",
                                  "m@d@rch0d", "मादरचोद", "saala harami"])
def test_abuse_spelling_tricks(text):
    assert reasons(text) == ["held_abuse"]


@pytest.mark.parametrize("text", ["Muslim log ne road band kiya", "BJP ki rally se jam",
                                  "dalit basti mein aag", "हिंदू मुस्लिम झगड़ा",
                                  "Congress workers blocking highway", "jaati ka jhagda"])
def test_sensitive_words(text):
    assert "held_sensitive" in reasons(text)


@pytest.mark.parametrize("text", ["Landslide near Kedarnath temple",
                                  "मंदिर के पास भूस्खलन", "masjid road waterlogged",
                                  "Gurudwara Hemkund path blocked by snow",
                                  "Badrinath highway closed"])
def test_places_of_worship_are_not_sensitive(text):
    assert reasons(text) == []


@pytest.mark.parametrize("text", ["forward this to everyone", "sabko bhejo jaldi",
                                  "main tujhe maar dunga", "जान से मार देंगे",
                                  "please share before it gets deleted"])
def test_rumour_and_threat(text):
    assert reasons(text) == ["held_rumour_threat"]


@pytest.mark.parametrize("text", ["Road blocked near Shitlakhet", "Assam rifles convoy stuck",
                                  "Gangolihat road closed", "रानीखेत में भूस्खलन",
                                  "Dhaula kuan class assignment",
                                  "Hindustan Petroleum tanker overturned"])
def test_place_names_with_inner_words_kept(text):
    """Review Focus 2: a listed word inside a longer place or company name is not caught."""
    assert reasons(text) == []


def test_numbers_untouched():
    """Review Focus 3: the look-alike mapping never turns road numbers or times into letters."""
    out = rules.normalize("NH-58 km 120 at 10:30 in 2026")
    for keep in ("58", "120", "10:30", "2026"):
        assert keep in out
    assert rules.is_nonsense(CFG, "NH-58 km 120 road blocked by boulders") is False


@pytest.mark.parametrize("text", ["asdf qwer", "😡😡😡😡😡😡", "aaaaaaaaaaaaaaaaaaaa",
                                  "xkcd zxcvbn mnbvcx qwrtp", "help", "", "  ", "!!!???..."])
def test_nonsense(text):
    assert rules.is_nonsense(CFG, text) is True


@pytest.mark.parametrize("text", ["Landslide near Joshimath, road blocked",
                                  "भारी बारिश से सड़क बंद है",
                                  "Pahad se malba gira, road band hai"])
def test_real_reports_are_not_nonsense(text):
    assert rules.is_nonsense(CFG, text) is False


def test_lists_have_all_languages():
    for name in ("abuse", "sensitive", "rumour_threat"):
        for lang in ("en", "hi", "hinglish"):
            assert CFG.lists[name][lang], (name, lang)
    # Measured 19 Nov on the sample reports: only these three questions separate harmful from
    # clean reports with the untuned model (docs/MODELS.md); each has its own threshold.
    assert set(CFG.model_questions) == {"abusive", "violence", "hate"}
    assert CFG.model_thresholds == {"abusive": 0.80, "violence": 0.80, "hate": 0.85}
    assert CFG.min_letters == 15
    assert (CFG.sender_count, CFG.sender_days) == (2, 30)


def test_held_reasons_helper():
    assert rules.HELD_PREFIX == "held_"
    assert rules.held_reasons(["timing_unclear", "held_abuse", "held_no_hazard"]) == [
        "held_abuse", "held_no_hazard"]
    assert rules.held_reasons([]) == []


def test_switch_defaults_on():
    assert Settings(_env_file=None).screening_enabled is True


@pytest.mark.parametrize("text", ["aap log dhyan rakhein, landslide hua hai",
                                  "paani sadak par aa jati hai, road band",
                                  "nadi ka paani tez jaati hai", "London se aaye tourists fanse"])
def test_everyday_hindi_words_are_not_sensitive(text):
    """'aap' = you, 'jati/jaati' = goes: not the party or caste words."""
    assert reasons(text) == []
