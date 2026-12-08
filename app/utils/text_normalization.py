"""Diacritic- and case-insensitive text normalization for user-facing search.

Polish lab names carry diacritics ("Żelazo w surowicy", "Ferrytyna"), but users
and LLM clients frequently type queries without them ("zelazo"). SQL ``ILIKE``
compares code points, so such queries silently return nothing. Normalizing both
sides with NFKD + combining-mark removal makes matching accent-insensitive;
an explicit fold table covers characters that have no canonical decomposition
(e.g. Polish "ł", which NFKD leaves untouched).
"""

import unicodedata

# Characters without a canonical NFD/NFKD decomposition that still represent a
# base letter with a modifier. Map them to the base letter so that, e.g.,
# "lazno" and "łazno" are treated as equal by search.
_CHAR_FOLD_MAP = {
    "ł": "l",
    "Ł": "L",
}


def strip_diacritics(text: str) -> str:
    """Remove diacritical marks: "Żelazo" -> "Zelazo", "ł" -> "l"."""
    if not text:
        return text
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return "".join(_CHAR_FOLD_MAP.get(ch, ch) for ch in without_marks)


def normalize_search_text(text: str) -> str:
    """Normalize text for accent- and case-insensitive matching."""
    return strip_diacritics(text or "").strip().casefold()