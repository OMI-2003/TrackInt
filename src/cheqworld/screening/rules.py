"""Word-list and nonsense rules of the report filter (config/screening.yaml).

Text is cleaned first so spelling tricks still match (f*ck -> fck, chuuutiya -> chutiya,
m@d@rch0d -> madarchod, "k i l l" -> kill). Latin entries (English + Hinglish) match whole words,
Hindi entries match at the start of a Devanagari word (or as a whole word if listed in
`whole_word_hi`); `allow` words and `allow_latin` phrases never count.

Two levels (Omar 20 Nov 2026): `held_*` (not shown, never pushed) and `flag_*` (shown, never
pushed alone, the moderator checks). Each reason names the matched entry: held_abuse:chutiya.
"""

import re
import unicodedata

from cheqworld.classification.keywords import _en_pattern
from cheqworld.core.text import nfc

HELD_PREFIX = "held_"
FILTER_ERROR = "held_filter_error"   # the filter itself failed: hold, never lose
FLAG_PREFIX = "flag_"   # shown at once, but never pushed alone, never a witness (20 Nov 2026)
# Lists that hold on their own, in reason order.
HOLD_LISTS = (("abuse", "held_abuse"), ("always_hold", "held_sensitive"),
              ("threat", "held_threat"), ("rumour", "held_rumour"))

_LOOKALIKE = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
                            "@": "a", "$": "s"})
_INNER_BANG = re.compile(r"(?<=\w)!(?=\w)")   # sh!t -> shit; a trailing "!" stays punctuation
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
        tok = _INNER_BANG.sub("i", tok).translate(_LOOKALIKE)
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


def _hindi_hit(text: str, word: str, allow: frozenset[str], whole: frozenset[str]) -> bool:
    for m in re.finditer(rf"(?<![{_DEVA}]){re.escape(word)}", text):
        end = m.end()
        while end < len(text) and re.match(rf"[{_DEVA}]", text[end]):
            end += 1
        found = text[m.start():end]
        if found in allow or (word in whole and found != word):
            continue
        return True
    return False


def _first_hit(cfg, name: str, cleaned: str, original: str) -> str | None:
    """The first entry of one list found in the text (English, Hinglish, then Hindi)."""
    lists = cfg.lists[name]
    for w in lists["en"] + lists["hinglish"]:
        if _en_pattern(w).search(cleaned):
            return w
    for w in lists["hi"]:
        if _hindi_hit(original, w, cfg.allow, cfg.whole_word_hi):
            return w
    return None


_BLAME_CACHE: dict[int, tuple] = {}


def _alt(words) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


def _blame_patterns(cfg) -> tuple:
    """Latin and Devanagari patterns for blame pointing at a group (final review 20 Nov 2026):
    <group> [up to 2 fillers] <blame_after>  or  <blame_before> [up to 2 fillers] <group>."""
    if id(cfg) not in _BLAME_CACHE:
        lists = cfg.lists
        lat = lambda n: list(lists[n]["en"]) + list(lists[n]["hinglish"])  # noqa: E731
        who = rf"\b(?P<who>{_alt(lat('identity'))})(?:s|es|on|o)?\b"
        fill = rf"(?:\s+(?:{_alt(lat('fillers'))})\b){{0,2}}"
        after = re.compile(rf"{who}{fill}\s+(?P<why>{_alt(lat('blame_after'))})\b")
        before = re.compile(rf"\b(?P<why>{_alt(lat('blame_before'))}){fill}\s+"
                            rf"(?P<who>{_alt(lat('identity'))})(?:s|es|on|o)?\b")
        d = _DEVA
        hi_who = rf"(?<![{d}])(?P<who>(?:{_alt(lists['identity']['hi'])})[{d}]*)"
        hi_fill = rf"(?:\s+(?:{_alt(lists['fillers']['hi'])})(?![{d}])){{0,2}}"
        hi_after = re.compile(rf"{hi_who}{hi_fill}\s+(?P<why>{_alt(lists['blame_after']['hi'])})")
        hi_before = re.compile(rf"(?P<why>{_alt(lists['blame_before']['hi'])}){hi_fill}\s+"
                               rf"(?<![{d}])(?P<who>(?:{_alt(lists['identity']['hi'])})[{d}]*)")
        _BLAME_CACHE[id(cfg)] = (cfg, (after, before), (hi_after, hi_before))
    return _BLAME_CACHE[id(cfg)]


def _blame_hit(cfg, cleaned: str, original: str) -> tuple[str, str] | None:
    """(group word, blame phrase) when blame points at a named group, else None."""
    _, latin, hindi = _blame_patterns(cfg)
    for pattern in latin:
        if m := pattern.search(cleaned):
            return m.group("who"), m.group("why")
    for pattern in hindi:
        for m in pattern.finditer(original):
            who = m.group("who")
            if who in cfg.allow or any(who != w and who.startswith(w)
                                       for w in cfg.whole_word_hi):
                continue
            return who, m.group("why")
    return None


def word_reasons(cfg, text: str) -> list[str]:
    """Hold or flag reasons from the word lists, each with the matched entry."""
    cleaned, original = normalize(text), nfc(text or "")
    for phrase in cfg.allow_latin:   # names that look like a listed word ("B.C. Khanduri")
        cleaned = re.sub(rf"(?<!\w){re.escape(phrase)}(?!\w)", " ", cleaned)
    found = []
    for name, reason in HOLD_LISTS:
        if hit := _first_hit(cfg, name, cleaned, original):
            found.append(f"{reason}:{hit}")
    if not any(r.startswith("held_sensitive") for r in found) and \
            (who := _first_hit(cfg, "identity", cleaned, original)):
        if blame := _blame_hit(cfg, cleaned, original):
            who, why = blame
        else:
            why = _first_hit(cfg, "conflict", cleaned, original)
        found.append(f"held_sensitive:{who}+{why}" if why else f"flag_sensitive:{who}")
    if hit := _first_hit(cfg, "chain", cleaned, original):
        if not any(r.startswith("held_rumour") for r in found) and \
                (guess := _first_hit(cfg, "prediction", cleaned, original)):
            found.append(f"held_rumour:{hit}+{guess}")   # forwarded disaster prediction
        else:
            found.append(f"flag_chain:{hit}")
    # Reason order: abuse, sensitive, threat, rumour, chain.
    order = ("held_abuse", "held_sensitive", "flag_sensitive", "held_threat", "held_rumour",
             "flag_chain")
    return sorted(found, key=lambda r: order.index(r.split(":")[0]))


def is_nonsense(cfg, text: str, high_impact: bool = False) -> bool:
    """Too short or gibberish. Letters and digits both count ("NH-58"); a report that names a
    high-impact hazard ("बादल फटा धराली") is never nonsense (20 Nov 2026)."""
    if high_impact:
        return False
    text = nfc(text or "")
    chars = [ch.casefold() for ch in text if _is_letter(ch) or ch.isdigit()]
    if len(chars) < cfg.min_letters or len(set(chars)) < 4:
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
