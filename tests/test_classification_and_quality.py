from cheqworld.classification.keywords import suggest_categories
from cheqworld.core.enums import EventTiming, SourceType
from cheqworld.ingestion.quality import assess
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import DuplicateInfo, LocationInfo, TimingResult


def labels(text, taxonomy):
    return {c.label for c in suggest_categories(text, taxonomy)}


def test_multilabel_english(taxonomy):
    got = labels("Heavy rain caused a landslide, road blocked near Chamoli", taxonomy)
    assert {"heavy_rain", "landslide", "road_blockage"} <= got


def test_thunderstorm_lightning_from_real_sachet_headlines(taxonomy):
    """Headlines of live IMD Dehradun / Uttarakhand SDMA warnings (12 Nov 2026)."""
    english = ("Light rain accompanied with thunder/lightning/gusty wind(30-40kmph) is very "
               "likely to occur at isolated places over Bageshwar, Chamoli, Pithoragarh")
    hindi = ("कहीं-कहीं हल्की वर्षा के साथ गर्जन /आकाशीय बिजली चमकने / झोंकेदार हवाएं "
             "(30-40 kmph) चलने की संभावना है।")
    event = "Thunderstorm with Lightning"
    for text in (english, hindi, event):
        assert "thunderstorm_lightning" in labels(text, taxonomy), text
    assert not taxonomy.is_high_impact("thunderstorm_lightning")  # frequent: normal priority


def test_hindi_keywords(taxonomy):
    assert "cloudburst" in labels("रुद्रप्रयाग में बादल फटा", taxonomy)
    assert "landslide" in labels("भूस्खलन से मलबा आया", taxonomy)


def test_word_boundaries(taxonomy):
    # "fireplace" must not match "fire"
    assert "fire" not in labels("nice fireplace in the hotel", taxonomy)


def test_fallback_other(taxonomy):
    assert labels("hello world", taxonomy) == {"other"}


def _assess(taxonomy, now, source_type, timing=EventTiming.LIVE, quality="good", text="flood"):
    src = SourceRef(id="x", name="x", type=source_type)
    return assess(
        source=src, timestamps=Timestamps(received_at=now),
        timing=TimingResult(classification=timing, confidence="medium", reasons=[]),
        location=LocationInfo(point=GeoPoint.from_latlon(30.3, 78.0), quality=quality),
        categories=suggest_categories(text, taxonomy), duplicate=DuplicateInfo(), media=[],
        field_problems=[], taxonomy=taxonomy, now=now, post_after_hours=72,
    )


def test_community_reports_always_need_review(taxonomy, now):
    _, review = _assess(taxonomy, now, SourceType.USER_REPORT, text="all fine here")
    assert review.required and "community_report_requires_review" in review.reasons


def test_official_item_without_issues_needs_no_review(taxonomy, now):
    q, review = _assess(taxonomy, now, SourceType.OFFICIAL_AGENCY)
    assert not review.required and q.high_impact


def test_unclear_timing_forces_review_even_for_official(taxonomy, now):
    _, review = _assess(taxonomy, now, SourceType.OFFICIAL_AGENCY, timing=EventTiming.UNCLEAR)
    assert review.required and "timing_unclear" in review.reasons


def test_news_high_impact_needs_review(taxonomy, now):
    _, review = _assess(taxonomy, now, SourceType.PUBLISHER)
    assert {"non_authoritative_source", "high_impact_category"} <= set(review.reasons)
    assert review.priority == "high"


def test_location_outside_coverage(taxonomy, now):
    _, review = _assess(taxonomy, now, SourceType.SATELLITE, quality="outside_coverage")
    assert "outside_coverage" in review.reasons


def test_everyday_rain_words_name_heavy_rain(taxonomy):
    """Omar 14 Dec 2026: 'Heavy Barish' was held as 'no hazard'. Everyday report words for rain
    (English + Hinglish mix, Hinglish, Hindi) now name heavy rain."""
    for text in ("Heavy Barish", "heavy baarish in Dehradun", "barish ho rahi hai",
                 "bahut baarish", "barsaat band nahi ho rahi", "यहाँ बहुत बारिश हो रही है",
                 "लगातार बरसात"):
        assert "heavy_rain" in labels(text, taxonomy), text


def test_official_light_rain_is_not_called_heavy_rain(taxonomy):
    """Plain 'rain' / 'वर्षा' stay out on purpose: IMD warnings say 'Light rain ... likely'."""
    assert "heavy_rain" not in labels(
        "Light rain accompanied with thunder/lightning is very likely at isolated places", taxonomy)
    assert "heavy_rain" not in labels("कहीं-कहीं हल्की वर्षा के साथ गर्जन", taxonomy)
