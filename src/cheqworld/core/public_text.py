"""Clean a reporter's own words before the public sees them (Part A, Omar 19 Nov 2026).

Removes what could identify or expose people: phone numbers (also written in Devanagari
digits), emails, web links, UPI ids, Aadhaar-like and PAN-like numbers and vehicle number
plates (bystanders' privacy). Each removed part becomes "[…]". Ordinary Hindi and English text,
dates, years, times and road kilometre numbers stay. The original report is never changed.
"""

import re

GONE = "[…]"
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_STATES = ("AN|AP|AR|AS|BR|CG|CH|DD|DL|DN|GA|GJ|HP|HR|JH|JK|KA|KL|LA|LD|MH|ML|MN|MP|MZ|NL|OD|OR|"
           "PB|PY|RJ|SK|TN|TR|TS|UK|UA|UP|WB")
_PATTERNS = [
    re.compile(r"(?i)\b(?:https?://|www\.)\S+"),                       # web links
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),                       # emails
    re.compile(r"\b[\w.-]{2,}@[A-Za-z]{2,}\b"),                        # UPI ids
    re.compile(r"(?i)\b[A-Z]{5}\d{4}[A-Z]\b"),                         # PAN-like ids
    # Number plates: only with a real Indian state code (UK07 AB 1234), so dates like
    # "on 19 Nov 2026" or "at 10 am 2026" are never taken for plates (20 Nov 2026).
    re.compile(rf"(?i)\b(?:{_STATES})[\s-]?\d{{1,2}}[\s-]?[A-Z]{{1,3}}[\s-]?\d{{4}}\b"),
    # Phones by shape (20 Nov 2026), so two numbers side by side are both removed and a year
    # next to a number stays: mobiles (+91 / 0 optional), landlines with STD code, Aadhaar
    # 4-4-4, and any other unbroken run of 10-13 digits.
    # Mobile, grouped any way ("987 654 3210", "98-7654-3210").
    re.compile(r"(?<!\d)(?:\+?91[\s.-]?|0[\s.-]?)?[6-9](?:[\s.-]?\d){9}(?!\d)"),
    re.compile(r"(?<!\d)\(?0\d{2,4}\)?[\s.-]?\d{6,8}(?!\d)"),
    re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)"),
    re.compile(r"(?<!\d)\+?\d{10,13}(?!\d)"),
]


def _spans(work: str) -> list[tuple[int, int]]:
    spans = [m.span() for p in _PATTERNS for m in p.finditer(work)]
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
