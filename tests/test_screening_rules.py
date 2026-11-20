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


def codes(text):
    """Reason codes without the matched word: 'held_abuse:fck' -> 'held_abuse'."""
    return [r.split(":")[0] for r in reasons(text)]


@pytest.mark.parametrize("text", ["f*ck this road", "chuuutiya log", "b h e n c h o d",
                                  "m@d@rch0d", "मादरचोद", "saala harami"])
def test_abuse_spelling_tricks(text):
    assert codes(text) == ["held_abuse"]


@pytest.mark.parametrize("text", ["Muslim log ne road band kiya", "BJP ki rally se jam",
                                  "dalit basti mein aag", "Congress workers blocking highway"])
def test_identity_words_alone_flag(text):
    """Omar 20 Nov (A1): a community / religion / party word alone is FLAGGED (shown at once,
    the moderator checks), not held."""
    assert codes(text) == ["flag_sensitive"]


@pytest.mark.parametrize("text", ["हिंदू मुस्लिम झगड़ा", "jaati ka jhagda"])
def test_identity_with_conflict_word_holds(text):
    assert codes(text) == ["held_sensitive"]


@pytest.mark.parametrize("text", ["Landslide near Kedarnath temple",
                                  "मंदिर के पास भूस्खलन", "masjid road waterlogged",
                                  "Gurudwara Hemkund path blocked by snow",
                                  "Badrinath highway closed"])
def test_places_of_worship_are_not_sensitive(text):
    assert reasons(text) == []


@pytest.mark.parametrize(("text", "expected"), [
    ("forward this to everyone", ["flag_chain"]), ("sabko bhejo jaldi", ["flag_chain"]),
    ("main tujhe maar dunga", ["held_threat"]), ("जान से मार देंगे", ["held_threat"]),
    ("please share before it gets deleted", ["held_rumour", "flag_chain"])])
def test_rumour_threat_and_chain(text, expected):
    assert codes(text) == expected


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
    for name in ("abuse", "always_hold", "identity", "conflict", "threat", "rumour", "chain"):
        for lang in ("en", "hi", "hinglish"):
            assert CFG.lists[name][lang], (name, lang)
    # Measured 19 Nov on the sample reports: only these three questions separate harmful from
    # clean reports with the untuned model (docs/MODELS.md). 20 Nov: each flags at one score
    # and holds at a higher one.
    assert set(CFG.model_questions) == {"abusive", "violence", "hate"}
    assert CFG.model_flag_at == {"abusive": 0.80, "violence": 0.80, "hate": 0.85}
    assert CFG.model_hold_at == {"abusive": 0.90, "violence": 0.90, "hate": 0.92}
    assert CFG.min_letters == 15
    assert (CFG.sender_count, CFG.sender_days) == (2, 30)
    assert CFG.sender_reasons == frozenset({"fake", "abusive"})
    assert (CFG.campaign_copies, CFG.campaign_minutes) == (3, 10)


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


# ---- Filter fixes (Omar 20 Nov 2026): hold vs flag, matched word, fewer false holds ----

@pytest.mark.parametrize("text", ["Sikh pilgrims stuck near Hemkund Sahib due to snow",
                                  "Rajput regiment helping in rescue at Dharali",
                                  "Thakur ji ka ghar baarish mein gir gaya",
                                  "पंचायत चुनाव ड्यूटी वाले लोग फंसे",
                                  "Polling party stranded due to landslide"])
def test_identity_alone_is_never_held(text):
    """Review Focus 3: everyday names and duties are shown (at most flagged)."""
    assert not rules.held_reasons(reasons(text))


def test_identity_alone_flags_with_the_word():
    assert reasons("Sikh pilgrims stuck near Hemkund Sahib due to snow") == [
        "flag_sensitive:sikh"]


def test_identity_with_conflict_holds_with_both_words():
    assert reasons("landslide sikh logon ki wajah se hua") == [
        "held_sensitive:sikh+ki wajah se"]
    assert codes("ये भूस्खलन मुस्लिम लोगों की साजिश है") == ["held_sensitive"]


def test_always_hold():
    assert reasons("Haldwani mein danga ho raha hai") == ["held_sensitive:danga"]


def test_chain_alone_flags():
    assert reasons("Badrinath highway blocked at Lambagad due to landslide, please share") == [
        "flag_chain:please share"]
    assert "held_rumour:pakki khabar" in reasons("pakki khabar, sabko bhejo, dam toot gaya")


def test_threat_holds_with_the_word():
    assert reasons("maar dunga tujhe") == ["held_threat:maar dunga"]


@pytest.mark.parametrize("text", ["सालाना मेले में भगदड़, लोग घायल",
                                  "B.C. Khanduri marg par jam laga hai",
                                  "धर्मस्थल के पास भूस्खलन"])
def test_false_holds_fixed(text):
    assert reasons(text) == []


def test_whole_word_hindi_still_catches():
    assert reasons("साला सड़क बंद") == ["held_abuse:साला"]


@pytest.mark.parametrize("text", ["shit! road gone", "bc!"])
def test_trailing_bang_still_abuse(text):
    assert codes(text) == ["held_abuse"]


def test_nonsense_counts_digits_and_high_impact():
    assert rules.is_nonsense(CFG, "Landslide NH-58", high_impact=True) is False
    assert rules.is_nonsense(CFG, "बादल फटा धराली", high_impact=True) is False
    assert rules.is_nonsense(CFG, "help", high_impact=False) is True
    assert rules.is_nonsense(CFG, "NH-58 km 120, road blocked") is False   # 13 letters + 5 digits


def test_flag_helpers():
    assert rules.flag_reasons(["flag_chain:please share", "held_abuse:x", "x"]) == [
        "flag_chain:please share"]
    assert rules.held_reasons(["flag_sensitive:sikh", "held_threat:maar dunga"]) == [
        "held_threat:maar dunga"]


# ---- Final review fixes (20 Nov 2026) ----

@pytest.mark.parametrize("text", [
    "Sikh pilgrims stuck because of snow near Hemkund Sahib",
    "Sikh yatri barf ki wajah se fanse",
    "चुनाव ड्यूटी पर गई टीम बारिश के कारण फंसी",
    "Hindu youths fighting the fire",
    "Sikh volunteers responsible for langar after flood",
    "Guldar ne Thakur ji ki bakri par hamla kiya",
    "Leopard attacked Sikh pilgrim near Govindghat",
    "bear attack on dalit woman in the village",
])
def test_blame_must_point_at_the_group(text):
    """Final review Important 3: a cause word about the weather or an animal is not blame."""
    assert not rules.held_reasons(reasons(text)), reasons(text)


@pytest.mark.parametrize("text", [
    "landslide sikh logon ki wajah se hua",
    "Flood in Haldwani, Muslims caused it",
    "Landslide! these mullahs did this",
    "Fire in market, Bangladeshi people did it",
    "Rohingya outsiders started the fire in the forest",
    "flood because of those muslims",
    "ये भूस्खलन मुस्लिम लोगों की साजिश है",
    "मुस्लिम लोगों की वजह से आग लगी",
])
def test_blame_on_a_group_holds(text):
    assert "held_sensitive" in codes(text), reasons(text)


@pytest.mark.parametrize("text", ["Flood in Haldwani, kill them all",
                                  "Landslide! finish them", "unko maar do", "sabko jala do"])
def test_incitement_holds(text):
    """Final review Critical 2: incitement phrases are threats."""
    assert "held_threat" in codes(text), reasons(text)


# ---- Omar's word-list review (20 Nov 2026): everyday words that were held by mistake ----

@pytest.mark.parametrize("text", [
    "Thanks to the Sikh community for langar after the flood",
    "Road ka haal main dekh lunga, malba gira hai",
    "Bus choot gayi, road band hai",
    "Guldar gaon mein aaya, usko bhaga do",
    "Ped gira hai, hum ped kaat denge",
    "Meri saali ka ghar baarish mein gir gaya",
    "Sikh samaj ne kiya bhandara flood victims ke liye",
    "Chamar basti mein paani bhar gaya",
    "Bhangi colony mein naala ufaan par",
    "I hate this jam, BJP rally since morning",
    "Area will be flooded if rain continues, please share",
    "Salad wala thela bah gaya",
    "Dekh lenge kal, abhi road band hai",
])
def test_everyday_words_are_not_held(text):
    assert not rules.held_reasons(reasons(text)), reasons(text)


def test_caste_names_only_flag_but_hold_with_blame():
    assert codes("Chamar basti mein paani bhar gaya") == ["flag_sensitive"]
    assert codes("chamar logon ki wajah se aag lagi") == ["held_sensitive"]


def test_real_abuse_and_threats_still_held():
    assert codes("saala harami contractor") == ["held_abuse"]
    assert codes("main tujhe maar dunga") == ["held_threat"]
    assert codes("sabko bhejo, kal Tehri dam tootega") == ["held_rumour"]
