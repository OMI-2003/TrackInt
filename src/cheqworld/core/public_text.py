"""Clean a reporter's own words before the public sees them (Part A, Omar 19 Nov 2026).

Removes what could identify or expose people: phone numbers (also written in Devanagari
digits), emails, web links, UPI ids, Aadhaar-like and PAN-like numbers and vehicle number
plates (bystanders' privacy). Each removed part becomes "[…]". Ordinary Hindi and English text,
years, times and road kilometre numbers stay. The original report is never changed.
"""

import re

GONE = "[…]"
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_PATTERNS = [
    re.compile(r"(?i)\b(?:https?://|www\.)\S+"),                       # web links
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),                       # emails
    re.compile(r"\b[\w.-]{2,}@[A-Za-z]{2,}\b"),                        # UPI ids
    re.compile(r"(?i)\b[A-Z]{5}\d{4}[A-Z]\b"),                         # PAN-like ids
    re.compile(r"(?i)\b[A-Z]{2}[\s-]?\d{1,2}[\s-]?[A-Z]{1,3}[\s-]?\d{4}\b"),   # number plates
]
# Long digit runs (phones, landlines, Aadhaar); only 10-13 digits count, so years, times and
# kilometre numbers stay.
_DIGIT_RUN = re.compile(r"\+?\d[\d\s-]{8,}\d")


def _spans(work: str) -> list[tuple[int, int]]:
    spans = [m.span() for p in _PATTERNS for m in p.finditer(work)]
    for m in _DIGIT_RUN.finditer(work):
        if 10 <= sum(ch.isdigit() for ch in m.group()) <= 13:
            spans.append(m.span())
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(s, e) for s, e in merged]


def clean_public_text(text: str | None, max_len: int = 500) -> str | None:
    if text is None or not text.strip():
        return None
    # Same length as the original (one character each), so spans map back exactly.
    work = text.translate(_DEVANAGARI_DIGITS)
    out, pos = [], 0
    for start, end in _spans(work):
        out.append(text[pos:start])
        out.append(GONE)
        pos = end
    out.append(text[pos:])
    cleaned = " ".join("".join(out).split())
    if len(cleaned) > max_len:
        cut = cleaned[:max_len]
        cleaned = (cut[:cut.rfind(" ")] if " " in cut else cut).rstrip() + "…"
    return cleaned
