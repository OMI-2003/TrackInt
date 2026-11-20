"""Rule-based multi-label category suggestions (English + Hindi keywords). Advisory only."""

import re
from functools import lru_cache

from cheqworld.config_files import Taxonomy
from cheqworld.core.text import nfc
from cheqworld.schemas.records import CategorySuggestion


@lru_cache(maxsize=512)
def _en_pattern(term: str) -> re.Pattern[str]:
    # Optional endings: plurals ("tremors", "landslides") and -ed/-d/-ing ("attacked",
    # "flooded", "rescued", 20 Nov 2026). Hinglish verb forms are listed in the taxonomy.
    return re.compile(r"\b" + re.escape(term.casefold()) + r"(?:s|es|ed|d|ing)?\b")


def suggest_categories(text: str, taxonomy: Taxonomy) -> list[CategorySuggestion]:
    """Return every category whose keywords appear in the text (multi-label).

    Score = share of the matched terms that came from this category; it is a relative ranking
    signal, NOT a calibrated probability. Falls back to the taxonomy's 'other' category.
    """
    text = nfc(text)  # taxonomy keywords are NFC-normalised at load time
    lowered = text.casefold()
    hits: list[tuple[str, str, list[str]]] = []
    for cat in taxonomy.categories:
        matched = [t for t in cat.keywords_en if _en_pattern(t).search(lowered)]
        matched += [t for t in cat.keywords_hi if t in text]
        if matched:
            hits.append((cat.id, cat.group, matched))

    if not hits:
        return [CategorySuggestion(label=taxonomy.fallback, group=None, score=0.0)]

    total = sum(len(m) for _, _, m in hits)
    suggestions = [
        CategorySuggestion(label=cid, group=group, score=round(len(m) / total, 3), matched_terms=m)
        for cid, group, m in hits
    ]
    return sorted(suggestions, key=lambda s: s.score, reverse=True)
