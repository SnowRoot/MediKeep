"""
Tests for app.services.vaccine_localization — display-only localized names
resolved from shared/data/vaccine_library.json for report/PDF rendering.

Assertions are data-driven against the real library file so they keep working
when translations are added or corrected; the fallback contract (English
canonical names pass through untouched) is asserted explicitly.
"""

import json

import pytest

from app.services import vaccine_library_loader as loader
from app.services import vaccine_localization as vl


@pytest.fixture(autouse=True)
def _reset_caches():
    """Cold caches per test — the localization index is built lazily."""
    loader._vaccine_library_cache = None
    vl._vaccine_names_index = None
    yield
    loader._vaccine_library_cache = None
    vl._vaccine_names_index = None


@pytest.fixture(scope="module")
def library():
    with loader.VACCINE_LIBRARY_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def _any_entry_with_locale(library, locale):
    return next(
        v for v in library["vaccines"] if locale in (v.get("names") or {})
    )


class TestNormalizeLanguage:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("pl", "pl"),
            ("pl-PL", "pl"),
            ("PL", "pl"),
            ("  pl-PL  ", "pl"),
            ("en-US", "en"),
            ("", None),
            (None, None),
            ("-", None),
            ("   ", None),
        ],
    )
    def test_normalize(self, raw, expected):
        assert vl.normalize_language(raw) == expected


class TestGetVaccineDisplayName:
    def test_resolves_from_library_names_map(self, library):
        entry = _any_entry_with_locale(library, "pl")
        assert (
            vl.get_vaccine_display_name(entry["vaccine_name"], "pl")
            == entry["names"]["pl"]
        )

    def test_case_and_whitespace_insensitive_lookup(self, library):
        entry = _any_entry_with_locale(library, "pl")
        padded = f"  {entry['vaccine_name'].upper()}  "
        assert (
            vl.get_vaccine_display_name(padded, "pl") == entry["names"]["pl"]
        )

    def test_region_tag_falls_back_to_primary_subtag(self, library):
        entry = _any_entry_with_locale(library, "pl")
        assert (
            vl.get_vaccine_display_name(entry["vaccine_name"], "pl-PL")
            == entry["names"]["pl"]
        )

    def test_untranslated_locale_returns_canonical(self, library):
        entry = _any_entry_with_locale(library, "pl")
        assert (
            vl.get_vaccine_display_name(entry["vaccine_name"], "de")
            == entry["vaccine_name"]
        )

    def test_english_returns_canonical(self, library):
        """'en' is never stored in the JSON — English passes through."""
        entry = _any_entry_with_locale(library, "pl")
        assert (
            vl.get_vaccine_display_name(entry["vaccine_name"], "en")
            == entry["vaccine_name"]
        )

    def test_unknown_vaccine_passes_through(self):
        assert (
            vl.get_vaccine_display_name("Not A Real Vaccine", "pl")
            == "Not A Real Vaccine"
        )

    @pytest.mark.parametrize("value", [None, ""])
    def test_falsy_names_pass_through(self, value):
        assert vl.get_vaccine_display_name(value, "pl") == value


class TestTopLevelResolvers:
    def test_disease_resolves(self, library):
        disease = next(iter(library.get("disease_names") or {}), None)
        if disease is None:
            pytest.skip("library has no disease_names maps")
        assert (
            vl.get_disease_display_name(disease, "pl")
            == library["disease_names"][disease]["pl"]
        )

    def test_disease_unknown_key_passes_through(self):
        assert vl.get_disease_display_name("Nonexistent Disease", "pl") == (
            "Nonexistent Disease"
        )

    def test_component_resolves(self, library):
        component = next(iter(library.get("component_names") or {}), None)
        if component is None:
            pytest.skip("library has no component_names maps")
        assert (
            vl.get_component_display_name(component, "pl")
            == library["component_names"][component]["pl"]
        )

    def test_component_unknown_key_passes_through(self):
        assert vl.get_component_display_name("Unobtainium", "pl") == "Unobtainium"

    def test_category_resolves(self, library):
        category = next(iter(library.get("category_names") or {}), None)
        if category is None:
            pytest.skip("library has no category_names maps")
        assert (
            vl.get_category_display_name(category, "pl")
            == library["category_names"][category]["pl"]
        )

    def test_category_unknown_key_passes_through(self):
        assert vl.get_category_display_name("Alien", "pl") == "Alien"

    @pytest.mark.parametrize("value", [None, ""])
    def test_falsy_keys_pass_through(self, value):
        assert vl.get_disease_display_name(value, "pl") == value
        assert vl.get_component_display_name(value, "pl") == value
        assert vl.get_category_display_name(value, "pl") == value


class TestLocalizeImmunizationRecords:
    def test_localizes_vaccine_name_and_copies(self, library):
        entry = _any_entry_with_locale(library, "pl")
        records = [
            {"vaccine_name": entry["vaccine_name"], "lot_number": "X1"},
        ]
        localized = vl.localize_immunization_records(records, "pl")
        assert localized[0]["vaccine_name"] == entry["names"]["pl"]
        # Other fields ride along; input untouched.
        assert localized[0]["lot_number"] == "X1"
        assert records[0]["vaccine_name"] == entry["vaccine_name"]
        assert localized[0] is not records[0]

    def test_unlinked_records_pass_through(self):
        records = [{"vaccine_name": "Some Free Text Shot", "notes": "n"}]
        localized = vl.localize_immunization_records(records, "pl")
        assert localized[0]["vaccine_name"] == "Some Free Text Shot"

    def test_records_without_vaccine_name_keep_shape(self):
        records = [{"lot_number": "X1"}]
        localized = vl.localize_immunization_records(records, "pl")
        assert "vaccine_name" not in localized[0]

    def test_empty_list(self):
        assert vl.localize_immunization_records([], "pl") == []