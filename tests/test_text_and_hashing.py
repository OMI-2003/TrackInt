from cheqworld.core.hashing import content_hash
from cheqworld.core.text import (
    canonical,
    detect_script,
    jaccard,
    nfc,
    normalize_text,
    shingles,
)


def test_normalize_keeps_meaning_and_trims():
    assert normalize_text("  Road\tblocked \r\n\n\n\nnear  Joshimath\x07 ") == \
        "Road blocked\n\nnear Joshimath"


def test_canonical_preserves_devanagari_vowel_signs():
    # Vowel signs (matras) and nukta are combining marks; they must not be stripped.
    assert canonical("भूस्खलन!! सड़क बंद") == nfc("भूस्खलन सड़क बंद")


def test_precomposed_and_decomposed_nukta_match():
    precomposed, decomposed = "ड़", "ड़"  # ड़
    assert nfc(precomposed) == nfc(decomposed)


def test_detect_script():
    assert detect_script("बाढ़ आई है") == "devanagari"
    assert detect_script("flood here") == "latin"
    assert detect_script("flood बाढ़ flood बाढ़") == "mixed"
    assert detect_script("1234 !!") == "none"


def test_content_hash_ignores_case_and_punctuation():
    assert content_hash("Road BLOCKED!", [], None) == content_hash("road blocked", [], None)
    assert content_hash("road blocked", ["a"], None) != content_hash("road blocked", [], None)


def test_jaccard_near_duplicates():
    a = shingles("Landslide blocks highway near Joshimath, vehicles stranded")
    b = shingles("Landslide blocks highway near Joshimath; vehicles stranded!")
    c = shingles("Forest fire reported above Almora town")
    assert jaccard(a, b) > 0.9
    assert jaccard(a, c) < 0.3
