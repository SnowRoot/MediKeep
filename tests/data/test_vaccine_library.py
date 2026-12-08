"""Integrity checks for shared/data/vaccine_library.json.

These tests guard against drift between the JSON library and the resolver's
expectations — especially the ``disease_keys`` contract added for the
immunization history By-Disease view (issue #864). If someone adds a new
vaccine entry without filling in ``disease_keys``, this catches it.
"""

import json
from pathlib import Path

import pytest

from app.schemas.user_preferences import SUPPORTED_LANGUAGES


LIBRARY_FILE = (
    Path(__file__).resolve().parents[2] / "shared" / "data" / "vaccine_library.json"
)


@pytest.fixture(scope="module")
def library() -> dict:
    with LIBRARY_FILE.open("r", encoding="utf-8") as f:
        return json.load(f)


def test_library_file_exists():
    assert LIBRARY_FILE.exists(), f"Vaccine library JSON missing at {LIBRARY_FILE}"


def test_every_entry_has_non_empty_disease_keys(library):
    """Every vaccine must declare which diseases it covers, so the resolver
    can group it. Empty/missing disease_keys would silently hide records from
    the By Disease view."""
    missing = [
        v["vaccine_name"] for v in library["vaccines"] if not v.get("disease_keys")
    ]
    assert (
        not missing
    ), "These vaccines have missing or empty disease_keys:\n  - " + "\n  - ".join(
        missing
    )


def test_disease_keys_are_unique_per_entry(library):
    """A combo listing the same disease twice would inflate dose counts in the
    history view's per-disease badges."""
    bad = []
    for v in library["vaccines"]:
        keys = v.get("disease_keys") or []
        if len(set(keys)) != len(keys):
            bad.append((v["vaccine_name"], keys))
    assert not bad, f"Duplicate disease_keys entries:\n{bad}"


def test_single_vaccines_have_exactly_one_disease_key(library):
    """is_combined=False means a single-disease vaccine — by definition it
    covers exactly one disease. More than one would indicate a mis-tag."""
    bad = []
    for v in library["vaccines"]:
        if v.get("is_combined"):
            continue
        keys = v.get("disease_keys") or []
        if len(keys) != 1:
            bad.append((v["vaccine_name"], keys))
    assert not bad, (
        "Single-disease vaccines must have exactly one disease_keys entry:\n" f"{bad}"
    )


def test_combined_vaccines_have_at_least_two_disease_keys(library):
    """is_combined=True means more than one disease covered. A combo with only
    one disease_key is either a tag bug or should be flipped to is_combined=False."""
    bad = []
    for v in library["vaccines"]:
        if not v.get("is_combined"):
            continue
        keys = v.get("disease_keys") or []
        if len(keys) < 2:
            bad.append((v["vaccine_name"], keys))
    # MenACWY-type vaccines collapse multiple serogroups to "Meningococcal";
    # OPV variants collapse Polio types to "Polio". Both legitimately resolve
    # to a single disease key despite is_combined=True (they bundle multiple
    # antigens against the same disease).
    allowed_single_disease_combos = {
        "Meningococcal ACYWX (Polysaccharide conjugate)",
        "Meningococcal ACYW-135 (conjugate vaccine)",
        "Meningococcal ACYW-135 Tetanus Toxoid (conjugate vaccine)",
        "Meningococcal A+C (Polysaccharide)",
        "Meningococcal ABCWY",
        "Polio Vaccine - Oral (OPV) Bivalent Types 1 and 3",
        "Polio Vaccine - Oral (OPV) Trivalent",
    }
    bad = [entry for entry in bad if entry[0] not in allowed_single_disease_combos]
    assert not bad, (
        "Combined vaccines (is_combined=True) should cover ≥2 diseases:\n" f"{bad}"
    )


@pytest.mark.parametrize(
    "vaccine_name,brands",
    [
        ("Meningococcal B", ("bexsero", "trumenba", "menb")),
        ("Meningococcal ABCWY", ("penbraya", "penmenvy", "menabcwy")),
    ],
)
def test_serogroup_b_vaccines_are_present_and_findable(library, vaccine_name, brands):
    """Regression for issue #993: the library covered the ACWY serogroups but
    nothing containing B, so these names and their brands resolved to nothing
    and the immunization form reported the record as unlinked."""
    entry = next(
        (v for v in library["vaccines"] if v["vaccine_name"] == vaccine_name), None
    )
    assert entry is not None, f"{vaccine_name} missing from the vaccine library"
    assert entry["disease_keys"] == ["Meningococcal"]
    searchable = {n.lower() for n in entry.get("common_names") or []}
    for brand in brands:
        assert (
            brand in searchable
        ), f"{brand!r} missing from {vaccine_name} common_names"


def test_polio_vaccines_share_one_disease_key(library):
    """Regression for issue #864: all Polio-containing vaccines must use a
    single 'Polio' bucket. If someone ever adds a new polio variant with a
    different key, this catches the split before users see it."""
    polio_entries = [
        v
        for v in library["vaccines"]
        if "Polio" in (v.get("components") or [])
        or "polio" in v["vaccine_name"].lower()
        or any("polio" in c.lower() for c in (v.get("components") or []))
    ]
    assert polio_entries, "Expected to find polio-related vaccines"
    for v in polio_entries:
        assert "Polio" in (v.get("disease_keys") or []), (
            f"{v['vaccine_name']!r} touches polio but lacks 'Polio' in "
            f"disease_keys: {v.get('disease_keys')}"
        )


# ---------------------------------------------------------------------------
# Localization maps (library v1.6.0+: top-level disease_names /
# component_names / category_names plus a per-vaccine `names` map). Display
# only — the resolvers in app.services.vaccine_localization and
# frontend/src/constants/vaccineLibrary.ts rely on the shape below.
# ---------------------------------------------------------------------------


def _iter_locale_maps(library):
    """Yield (description, locale_map) for every locale->string map present."""
    for field in ("disease_names", "component_names", "category_names"):
        for key, locale_map in (library.get(field) or {}).items():
            yield f"{field}[{key!r}]", locale_map
    for vaccine in library["vaccines"]:
        if vaccine.get("names") is not None:
            yield f"names[{vaccine['vaccine_name']!r}]", vaccine["names"]


def test_localization_locale_keys_are_supported_and_never_english(library):
    """Locale keys must be app-supported language codes, and 'en' is never
    stored — English is the canonical fallback source, not a translation."""
    bad = [
        (where, locale)
        for where, locale_map in _iter_locale_maps(library)
        for locale in locale_map
        if locale not in SUPPORTED_LANGUAGES or locale == "en"
    ]
    assert not bad, (
        "Invalid locale keys (must be non-'en' SUPPORTED_LANGUAGES codes):\n"
        + "\n".join(f"  {where}: {locale!r}" for where, locale in bad)
    )


def test_localization_values_are_non_empty_strings(library):
    bad = [
        (where, locale, value)
        for where, locale_map in _iter_locale_maps(library)
        for locale, value in locale_map.items()
        if not isinstance(value, str) or not value.strip()
    ]
    assert not bad, (
        "Localization values must be non-empty strings:\n"
        + "\n".join(f"  {where}[{locale!r}]: {value!r}" for where, locale, value in bad)
    )


def test_disease_name_keys_exist_in_disease_keys(library):
    """A disease_names key no vaccine declares would be dead data — or, worse,
    a typo that silently leaves a disease group untranslated."""
    known = {k for v in library["vaccines"] for k in (v.get("disease_keys") or [])}
    unknown = sorted(set(library.get("disease_names") or {}) - known)
    assert not unknown, f"disease_names keys used by no vaccine: {unknown}"


def test_component_name_keys_exist_in_components(library):
    known = {c for v in library["vaccines"] for c in (v.get("components") or [])}
    unknown = sorted(set(library.get("component_names") or {}) - known)
    assert not unknown, f"component_names keys used by no vaccine: {unknown}"


def test_category_name_keys_exist(library):
    known = {v["category"] for v in library["vaccines"]}
    unknown = sorted(set(library.get("category_names") or {}) - known)
    assert not unknown, f"category_names keys used by no vaccine: {unknown}"
