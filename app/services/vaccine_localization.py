"""
Vaccine Library Localization

Display-only localized names for vaccine/disease/component/category entries,
resolved from shared/data/vaccine_library.json (library v1.6.0+).

Stored records keep the English canonical ``vaccine_name`` (and English
disease/component keys); this module only resolves a localized *display* name
for report/PDF rendering. Fallbacks are deliberately silent: unknown language,
missing locale map, or unknown key all return the input unchanged.

Locale maps live in the JSON as ``locale -> string`` (e.g. ``{"pl": "Grypa"}``).
Entries identical to the English canonical name are omitted from the file, so
a missing key means "use English". English ('en') is never stored.
"""

from typing import Any, Dict, List, Optional

from app.core.logging.config import get_logger
from app.services.vaccine_library_loader import load_vaccine_library

logger = get_logger(__name__, "app")

__all__ = [
    "normalize_language",
    "get_vaccine_display_name",
    "get_disease_display_name",
    "get_component_display_name",
    "get_category_display_name",
    "localize_immunization_records",
]

# Canonical English vaccine_name (lowercased) -> its locale->string `names` map.
# Built lazily from the loader's cached JSON; None until first use.
_vaccine_names_index: Optional[Dict[str, Dict[str, str]]] = None


def normalize_language(language: Optional[str]) -> Optional[str]:
    """Reduce a locale tag to its primary subtag ('pl-PL'/'PL' -> 'pl').

    Returns None for missing/empty input so callers can treat it as
    "no localization requested".
    """
    if not language:
        return None
    primary = language.split("-")[0].strip().lower()
    return primary or None


def _translated(
    locale_map: Optional[Dict[str, str]], language: Optional[str]
) -> Optional[str]:
    """Look up *language* in a locale->string map; None when absent/blank."""
    lang = normalize_language(language)
    if not lang or not locale_map:
        return None
    value = locale_map.get(lang)
    if isinstance(value, str) and value.strip():
        return value
    return None


def _get_vaccine_names_index() -> Dict[str, Dict[str, str]]:
    global _vaccine_names_index
    if _vaccine_names_index is None:
        index: Dict[str, Dict[str, str]] = {}
        for vaccine in load_vaccine_library().get("vaccines", []):
            names = vaccine.get("names")
            name = vaccine.get("vaccine_name")
            if names and name:
                index[name.lower()] = names
        _vaccine_names_index = index
    return _vaccine_names_index


def get_vaccine_display_name(
    vaccine_name: Optional[str], language: Optional[str]
) -> Optional[str]:
    """Localized display name for a canonical English vaccine name.

    Falls back to *vaccine_name* when the language, the vaccine, or the
    locale map entry is missing. Matches on the canonical name only (records
    store canonical names); unlinked free-text values pass through untouched.
    """
    if not vaccine_name:
        return vaccine_name
    names = _get_vaccine_names_index().get(vaccine_name.strip().lower())
    return _translated(names, language) or vaccine_name


def get_disease_display_name(
    disease_key: Optional[str], language: Optional[str]
) -> Optional[str]:
    """Localized display name for a disease key (e.g. 'Influenza' -> 'Grypa')."""
    if not disease_key:
        return disease_key
    maps = load_vaccine_library().get("disease_names") or {}
    return _translated(maps.get(disease_key), language) or disease_key


def get_component_display_name(
    component: Optional[str], language: Optional[str]
) -> Optional[str]:
    """Localized display name for a vaccine component (e.g. 'Tetanus toxoid')."""
    if not component:
        return component
    maps = load_vaccine_library().get("component_names") or {}
    return _translated(maps.get(component), language) or component


def get_category_display_name(
    category: Optional[str], language: Optional[str]
) -> Optional[str]:
    """Localized display name for a vaccine category (e.g. 'Viral' -> 'Wirusowe')."""
    if not category:
        return category
    maps = load_vaccine_library().get("category_names") or {}
    return _translated(maps.get(category), language) or category


def localize_immunization_records(
    records: List[Dict[str, Any]], language: Optional[str]
) -> List[Dict[str, Any]]:
    """Return copies of *records* with ``vaccine_name`` localized for display.

    The input list and its dicts are never mutated — callers may still need
    the canonical English names (grouping, export round-trips). Records
    without a ``vaccine_name`` key keep their shape.
    """
    localized = []
    for record in records:
        new_record = dict(record)
        if "vaccine_name" in new_record:
            new_record["vaccine_name"] = get_vaccine_display_name(
                new_record["vaccine_name"], language
            )
        localized.append(new_record)
    return localized