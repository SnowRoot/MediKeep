"""Unit tests for diacritic- and case-insensitive search normalization.

Regression cover for the MCP/backend search bug where queries typed without
Polish diacritics ("zelazo") failed to match stored names ("Żelazo w surowicy").
"""

from app.utils.text_normalization import normalize_search_text, strip_diacritics


def test_strip_diacritics_polish_characters():
    assert strip_diacritics("Żelazo w surowicy") == "Zelazo w surowicy"
    assert strip_diacritics("Ferrytyna") == "Ferrytyna"
    assert strip_diacritics("Sodium") == "Sodium"


def test_strip_diacritics_handles_l_with_stroke():
    # "ł" has no canonical NFD decomposition; the explicit fold map must cover it
    assert strip_diacritics("Łazno") == "Lazno"
    assert strip_diacritics("łazno") == "lazno"


def test_strip_diacritics_empty_and_none():
    assert strip_diacritics("") == ""
    assert strip_diacritics(None) is None


def test_normalize_search_text_is_case_and_accent_insensitive():
    assert normalize_search_text("ŻELAZO") == normalize_search_text("zelazo")
    assert normalize_search_text("Ferrytyna") == normalize_search_text("ferrytyna")
    assert normalize_search_text("  Hemoglobin  ") == "hemoglobin"


def test_normalize_search_text_handles_none():
    assert normalize_search_text(None) == ""


def test_normalize_search_text_query_matches_stored_name():
    # The exact scenario from the field report: MCP client searches "zelazo"
    # and must find the stored component "Żelazo w surowicy".
    stored = normalize_search_text("Żelazo w surowicy")
    assert "zelazo" in stored
    assert "surowicy" in stored