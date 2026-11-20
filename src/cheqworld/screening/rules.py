"""Word-list and nonsense rules of the report filter (config/screening.yaml).

Text is cleaned first so spelling tricks still match (f*ck -> fck, chuuutiya -> chutiya,
m@d@rch0d -> madarchod, "k i l l" -> kill). Latin entries (English + Hinglish) match whole words,
Hindi entries match at the start of a Devanagari word; listed `allow` words never count.
"""

import re
import unicodedata

from cheqworld.classification.keywords import _en_pattern
from cheqworld.core.text import nfc

HELD_PREFIX = "held_"
FILTER_ERROR = "held_filter_error"   # the filter itself failed: hold, never lose
FLAG_PREFIX = "flag_"   # shown at once, but never pushed alone, never a witness (20 Nov 2026)
LIST_REASONS = (("abuse", "held_abuse"), ("sensitive", "held_sensitive"),
                ("rumour_threat", "held_rumour_threat"))

_LOOKALIKE = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
                            "@": "a", "$": "s", "!": "i"})
_INNER = re.compile(r"(?<=\w)[*._'\-]+(?=\w)")
_REPEAT = re.compile(r"(\w)\1{2,}")
_DEVA = "ऀ-ॿ"
_KEYBOARD = ("asdf", "sdfg", "qwer", "wert", "zxcv", "hjkl")


def _is_letter(ch: str) -> bool:
    return unicodedata.category(ch)[0] in ("L", "M")


def _token(tok: str) -> str:
    letters = sum(ch.isalpha() for ch in tok)
    digits = sum(ch.isdigit() for ch in tok)
    if letters and letters > digits:          # "m@d@rch0d" yes, "nh-58" / "2026" no
        tok = tok.translate(_LOOKALIKE)
    tok = _INNER.sub("", tok)                 # f*ck -> fck, sh.it -> shit
    return _REPEAT.sub(r"\1", tok)            # chuuutiya -> chutiya


def normalize(text: str) -> str:
    tokens = [_token(t) for t in nfc(text or "").casefold().split()]
    out: list[str] = []
    run: list[str] = []
    for tok in tokens + [""]:                 # join runs of single letters: "k i l l" -> kill
        if len(tok) == 1 and tok.isalpha() and tok.isascii():
            run.append(tok)
            continue
        out.append("".join(run)) if len(run) >= 3 else out.extend(run)
        run = []
        if tok:
            out.append(tok)
    return " ".join(out)


def _hindi_hit(text: str, word: str, allow: set[str]) -> bool:
    for m in re.finditer(rf"(?<![{_DEVA}]){re.escape(word)}", text):
        end = m.end()
        while end < len(text) and re.match(rf"[{_DEVA}]", text[end]):
            end += 1
        if text[m.start():end] not in allow:
            return True
    return False


def word_reasons(cfg, text: str) -> list[str]:
    cleaned, original = normalize(text), nfc(text or "")
    found = []
    for name, reason in LIST_REASONS:
        lists = cfg.lists[name]
        latin = lists["en"] + lists["hinglish"]
        if any(_en_pattern(w).search(cleaned) for w in latin) \
                or any(_hindi_hit(original, w, cfg.allow) for w in lists["hi"]):
            found.append(reason)
    return found


def is_nonsense(cfg, text: str) -> bool:
    text = nfc(text or "")
    letters = [ch.casefold() for ch in text if _is_letter(ch)]
    if len(letters) < cfg.min_letters or len(set(letters)) < 4:
        return True
    tokens = text.casefold().split()
    if any(k in tok for tok in tokens for k in _KEYBOARD):
        return True
    long_latin = [t for t in (re.sub(r"[^a-z]", "", tok) for tok in tokens) if len(t) >= 5]
    no_vowel = [t for t in long_latin if not re.search(r"[aeiouy]", t)]
    return bool(long_latin) and len(no_vowel) * 2 >= len(long_latin)


def held_reasons(reasons: list[str]) -> list[str]:
    return [r for r in reasons if r.startswith(HELD_PREFIX)]


def flag_reasons(reasons: list[str]) -> list[str]:
    return [r for r in reasons if r.startswith(FLAG_PREFIX)]


def filter_reasons(reasons: list[str]) -> list[str]:
    """Every report-filter reason (held or flagged)."""
    return [r for r in reasons if r.startswith((HELD_PREFIX, FLAG_PREFIX))]
