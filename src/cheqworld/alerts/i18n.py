"""English + Hindi texts (Part A, approved by Omar 19 Nov 2026).

Fixed backend texts live in the config files as {"en": ..., "hi": ...}. User-written text is
never translated.
"""

LANGS = ("en", "hi")


def pick(texts: dict[str, str], lang: str) -> str:
    """The text in `lang`, falling back to English when that language is missing."""
    return texts.get(lang) or texts["en"]
