"""Deterministic text normalisation, script detection and similarity (no ML)."""

import re
import unicodedata

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_SPACES = re.compile(r"[ \t ]+")
_NEWLINES = re.compile(r"\n{3,}")


def nfc(text: str) -> str:
    """Unicode NFC. Apply to BOTH sides of any comparison: some Devanagari letters (e.g. ड़, ढ़)
    are composition exclusions, so precomposed and NFC forms differ."""
    return unicodedata.normalize("NFC", text)


def normalize_text(text: str) -> str:
    """Clean text for analysis. The original text is always stored separately and unchanged."""
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = _SPACES.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _NEWLINES.sub("\n\n", text).strip()


def canonical(text: str) -> str:
    """Aggressive form used only for hashing / similarity.

    Keeps letters, numbers and combining marks (Devanagari vowel signs are marks, which a
    plain `\\w` regex would strip) and turns everything else into spaces.
    """
    text = normalize_text(text).casefold()
    kept = (ch if unicodedata.category(ch)[0] in "LNM" else " " for ch in text)
    return " ".join("".join(kept).split())


def detect_script(text: str) -> str:
    """Return 'devanagari', 'latin', 'mixed' or 'none' from character counts."""
    deva = sum(1 for ch in text if "ऀ" <= ch <= "ॿ")
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    total = deva + latin
    if total == 0:
        return "none"
    if deva / total >= 0.8:
        return "devanagari"
    if latin / total >= 0.8:
        return "latin"
    return "mixed"


def guess_language(script: str, hint: str | None) -> dict:
    """Rule-based language guess. Confidence is deliberately low; moderators see the original."""
    if hint:
        return {"code": hint, "method": "reporter_hint", "confidence": "medium", "note": None}
    if script == "devanagari":
        return {
            "code": "hi",
            "method": "script_heuristic",
            "confidence": "low",
            "note": "Devanagari script: may be Hindi, Garhwali, Kumaoni, Nepali or other.",
        }
    if script == "latin":
        return {
            "code": "en",
            "method": "script_heuristic",
            "confidence": "low",
            "note": "Latin script: may be English or romanised Hindi.",
        }
    if script == "mixed":
        return {"code": "mul", "method": "script_heuristic", "confidence": "low",
                "note": "Mixed scripts."}
    return {"code": "und", "method": "script_heuristic", "confidence": "low", "note": "No text."}


def shingles(text: str, n: int = 3) -> set[str]:
    c = canonical(text)
    if len(c) <= n:
        return {c} if c else set()
    return {c[i : i + n] for i in range(len(c) - n + 1)}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)
