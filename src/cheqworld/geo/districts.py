"""Uttarakhand's 13 districts: names (English, Hindi, common spellings) and LGD district codes.

Official warnings (SACHET CAP) name their area as LGD District Codes (Government of India Local
Government Directory) and/or district names in text, not as map shapes. Only LGD codes marked
verified are trusted; the others are kept for reference until confirmed from the official LGD
directory (https://lgdirectory.gov.in/).
"""

import re
from dataclasses import dataclass
from functools import lru_cache

from cheqworld.core.text import nfc


@dataclass(frozen=True)
class District:
    name: str
    lgd_code: str
    lgd_verified: bool  # code confirmed against a real warning or the LGD directory
    names_en: tuple[str, ...]
    names_hi: tuple[str, ...]


# Codes 45-57 follow alphabetical order. Verified on 12 Nov 2026 from a live SACHET warning
# whose codes 45,46,47,48,51,53,54,57 came with the headline naming exactly those 8 districts.
DISTRICTS: tuple[District, ...] = (
    District("Almora", "45", True, ("Almora",), ("अल्मोड़ा",)),
    District("Bageshwar", "46", True, ("Bageshwar", "Bageshwer", "Bagheshwar"), ("बागेश्वर",)),
    District("Chamoli", "47", True, ("Chamoli",), ("चमोली",)),
    District("Champawat", "48", True, ("Champawat", "Champavat"), ("चम्पावत", "चंपावत")),
    District("Dehradun", "49", False, ("Dehradun", "Dehra Dun"), ("देहरादून",)),
    District("Haridwar", "50", False, ("Haridwar", "Hardwar"), ("हरिद्वार",)),
    District("Nainital", "51", True, ("Nainital",), ("नैनीताल",)),
    District("Pauri Garhwal", "52", False, ("Pauri Garhwal", "Pauri"), ("पौड़ी",)),
    District("Pithoragarh", "53", True, ("Pithoragarh",), ("पिथौरागढ़",)),
    District("Rudraprayag", "54", True, ("Rudraprayag",), ("रुद्रप्रयाग",)),
    District("Tehri Garhwal", "55", False, ("Tehri Garhwal", "Tehri"), ("टिहरी",)),
    District("Udham Singh Nagar", "56", False,
             ("Udham Singh Nagar", "Udhamsingh Nagar", "US Nagar"),
             ("ऊधम सिंह नगर", "उधम सिंह नगर", "ऊधमसिंह नगर")),
    District("Uttarkashi", "57", True, ("Uttarkashi",), ("उत्तरकाशी",)),
)
STATE_NAMES_EN = ("Uttarakhand", "Uttaranchal")
STATE_NAMES_HI = ("उत्तराखंड", "उत्तराखण्ड")


@lru_cache(maxsize=1)
def _patterns() -> tuple[tuple[District, tuple[re.Pattern[str], ...], tuple[str, ...]], ...]:
    return tuple((d, tuple(re.compile(r"\b" + re.escape(n.casefold()) + r"\b") for n in d.names_en),
                  tuple(nfc(n) for n in d.names_hi)) for d in DISTRICTS)


def districts_named_in(text: str) -> list[str]:
    """District names mentioned in English or Hindi text, in the standard district order."""
    text = nfc(text or "")
    lowered = text.casefold()
    return [d.name for d, en, hi in _patterns()
            if any(p.search(lowered) for p in en) or any(n in text for n in hi)]


def districts_from_lgd(codes: list[str]) -> tuple[list[str], list[str]]:
    """(district names for verified codes, codes not used: unknown or not yet verified)."""
    by_code = {d.lgd_code: d for d in DISTRICTS}
    names, unused = [], []
    for code in dict.fromkeys(c.strip() for c in codes if c and c.strip()):
        d = by_code.get(code)
        if d and d.lgd_verified:
            names.append(d.name)
        else:
            unused.append(code)
    return names, unused


def mentions_state(text: str) -> bool:
    text = nfc(text or "")
    lowered = text.casefold()
    return (any(re.search(r"\b" + n.casefold() + r"\b", lowered) for n in STATE_NAMES_EN)
            or any(nfc(n) in text for n in STATE_NAMES_HI))


def ordered(names: list[str]) -> list[str]:
    """Unique district names in the standard district order."""
    wanted = set(names)
    return [d.name for d in DISTRICTS if d.name in wanted]
