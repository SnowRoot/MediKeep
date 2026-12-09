/**
 * Vaccine library — standardized vaccine names, WHO PCMT codes, brand names,
 * and combined-vaccine metadata. Powers the Immunization form autocomplete.
 *
 * Single source of truth: shared/data/vaccine_library.json
 */

import vaccineLibraryData from '../../../shared/data/vaccine_library.json';
import i18n from '../i18n/config';
import {
  LocalizedNames,
  VaccineLibraryItem,
  VaccineLibraryData,
} from './vaccineLibraryTypes';

const typedLibraryData = vaccineLibraryData as VaccineLibraryData;

export const VACCINE_LIBRARY: VaccineLibraryItem[] = typedLibraryData.vaccines;
export const VACCINE_LIBRARY_VERSION = typedLibraryData.version;
export const VACCINE_LIBRARY_LAST_UPDATED = typedLibraryData.lastUpdated;

export type {
  LocalizedNames,
  VaccineLibraryItem,
  VaccineCategory,
} from './vaccineLibraryTypes';

const byDisplayOrder = (
  a: VaccineLibraryItem,
  b: VaccineLibraryItem
): number => (a.display_order ?? 999) - (b.display_order ?? 999);

const SORTED_VACCINE_LIBRARY = [...VACCINE_LIBRARY].sort((a, b) =>
  a.vaccine_name.localeCompare(b.vaccine_name)
);

const COMMON_VACCINES_ORDERED = [...VACCINE_LIBRARY]
  .filter(v => v.is_common)
  .sort(byDisplayOrder);

const EMPTY_QUERY_RESULT: VaccineLibraryItem[] = [
  ...COMMON_VACCINES_ORDERED,
  ...SORTED_VACCINE_LIBRARY.filter(v => !v.is_common),
];

// O(1) lookups; getVaccineByName et al. are called per-option during dropdown
// renders, so the linear Array.find we used originally added up fast.
// Precedence: canonical > common_names > short_name > who_code. Mirrors the
// backend resolver's four-pass build_library_index so the form's link-status
// hint can't disagree with what the backend will actually link on save.
const VACCINES_BY_LOWER_NAME = new Map<string, VaccineLibraryItem>();
const VACCINES_BY_LOWER_COMMON = new Map<string, VaccineLibraryItem>();
const VACCINES_BY_LOWER_SHORT = new Map<string, VaccineLibraryItem>();
const VACCINES_BY_LOWER_WHO_CODE = new Map<string, VaccineLibraryItem>();
// Bloated display strings ("<canonical> (<short>)") saved by v0.67.0's form
// bug — indexed so handleEditImmunization can still auto-link those records.
const VACCINES_BY_LOWER_DISPLAY = new Map<string, VaccineLibraryItem>();
for (const v of VACCINE_LIBRARY) {
  VACCINES_BY_LOWER_NAME.set(v.vaccine_name.toLowerCase(), v);
  if (v.short_name) {
    VACCINES_BY_LOWER_SHORT.set(v.short_name.toLowerCase(), v);
  }
  if (v.who_code) {
    VACCINES_BY_LOWER_WHO_CODE.set(v.who_code.toLowerCase(), v);
  }
  for (const alt of v.common_names ?? []) {
    if (alt) {
      // setdefault — a common_name must never displace another vaccine's
      // canonical name.
      const key = alt.toLowerCase();
      if (!VACCINES_BY_LOWER_COMMON.has(key)) {
        VACCINES_BY_LOWER_COMMON.set(key, v);
      }
    }
  }
  if (v.short_name && v.short_name !== v.vaccine_name) {
    VACCINES_BY_LOWER_DISPLAY.set(
      `${v.vaccine_name} (${v.short_name})`.toLowerCase(),
      v
    );
  }
}

// ---------------------------------------------------------------------------
// Localized display names (library v1.6.0+: per-vaccine `names` maps plus
// top-level disease_names / component_names / category_names). Display only —
// stored records keep the English canonical names; helpers fall back to the
// input whenever the locale, the entry, or the map value is missing.
// ---------------------------------------------------------------------------

/** 'pl-PL'/'PL' → 'pl'; undefined for missing input (i18n loads languageOnly). */
const normalizeLocale = (lang?: string): string | undefined => {
  if (!lang) return undefined;
  const primary = lang.split('-')[0].trim().toLowerCase();
  return primary || undefined;
};

/** Current UI locale, normalized the same way as explicit `lang` arguments. */
const currentLocale = (): string | undefined => normalizeLocale(i18n.language);

const localizedFor = (
  map: LocalizedNames | undefined,
  lang?: string
): string | undefined => {
  const locale = normalizeLocale(lang) ?? currentLocale();
  if (!map || !locale) return undefined;
  const value = map[locale];
  return value && value.trim() ? value : undefined;
};

/**
 * Localized display name for a stored (English canonical) vaccine name.
 * `lang` overrides the current UI language; omit it to follow the UI.
 */
export function getVaccineDisplayName(
  vaccineName: string,
  lang?: string
): string {
  if (!vaccineName) return vaccineName;
  const entry = getVaccineByName(vaccineName);
  return localizedFor(entry?.names, lang) ?? vaccineName;
}

/** Localized display name for a disease key (e.g. 'Influenza' → 'Grypa'). */
export function getDiseaseDisplayName(
  diseaseKey: string,
  lang?: string
): string {
  return (
    localizedFor(typedLibraryData.disease_names?.[diseaseKey], lang) ??
    diseaseKey
  );
}

/** Localized display name for a vaccine component (e.g. 'Tetanus toxoid'). */
export function getComponentDisplayName(
  component: string,
  lang?: string
): string {
  return (
    localizedFor(typedLibraryData.component_names?.[component], lang) ??
    component
  );
}

/** Localized display name for a vaccine category (e.g. 'Viral' → 'Wirusowe'). */
export function getCategoryDisplayName(
  category: string,
  lang?: string
): string {
  return (
    localizedFor(typedLibraryData.category_names?.[category], lang) ?? category
  );
}

/** Best localized name for an entry's diseases, for search hints/matching. */
const localizedDiseaseNamesFor = (v: VaccineLibraryItem): string[] => {
  const locale = currentLocale();
  if (!locale || !v.disease_keys?.length) return [];
  const names: string[] = [];
  for (const key of v.disease_keys) {
    const localized = localizedFor(
      typedLibraryData.disease_names?.[key],
      locale
    );
    if (localized) names.push(localized);
  }
  return names;
};

export function searchVaccines(
  query: string,
  limit: number = 200
): VaccineLibraryItem[] {
  if (!query || query.trim().length === 0) {
    return EMPTY_QUERY_RESULT.slice(0, limit);
  }

  const searchTerm = query.toLowerCase().trim();

  return VACCINE_LIBRARY.map(vaccine => {
    let score = 0;

    if (
      vaccine.vaccine_name.toLowerCase() === searchTerm ||
      vaccine.short_name?.toLowerCase() === searchTerm ||
      vaccine.who_code?.toLowerCase() === searchTerm
    ) {
      score = 1000;
    } else if (
      vaccine.vaccine_name.toLowerCase().startsWith(searchTerm) ||
      vaccine.short_name?.toLowerCase().startsWith(searchTerm)
    ) {
      score = 500;
    } else if (vaccine.vaccine_name.toLowerCase().includes(searchTerm)) {
      score = 200;
    } else if (vaccine.short_name?.toLowerCase().includes(searchTerm)) {
      score = 150;
    } else if (
      vaccine.common_names?.some(name =>
        name.toLowerCase().includes(searchTerm)
      )
    ) {
      score = 100;
    }

    // Localized matches (current UI language) rank just below the English
    // tiers above, so an English match always wins over a translated one.
    const localName = localizedFor(vaccine.names, currentLocale());
    if (localName) {
      const localized = localName.toLowerCase();
      if (localized === searchTerm) {
        score = Math.max(score, 900);
      } else if (localized.startsWith(searchTerm)) {
        score = Math.max(score, 400);
      } else if (localized.includes(searchTerm)) {
        score = Math.max(score, 180);
      }
    }

    // Polish vaccine names are inflected ("grypa" won't substring-match
    // "grypie"), but the disease key usually isn't (Influenza → "Grypa"), so
    // matching on localized disease names keeps "grypa" → influenza working.
    for (const diseaseName of localizedDiseaseNamesFor(vaccine)) {
      const localized = diseaseName.toLowerCase();
      if (localized === searchTerm) {
        score = Math.max(score, 90);
        break;
      }
      if (
        score < 70 &&
        (localized.startsWith(searchTerm) || localized.includes(searchTerm))
      ) {
        score = Math.max(score, 70);
      }
    }

    if (vaccine.is_common && score > 0) {
      score += 50;
    }

    return { vaccine, score };
  })
    .filter(result => result.score > 0)
    .sort((a, b) => {
      const scoreDiff = b.score - a.score;
      if (scoreDiff !== 0) return scoreDiff;
      return a.vaccine.vaccine_name.localeCompare(b.vaccine.vaccine_name);
    })
    .slice(0, limit)
    .map(result => result.vaccine);
}

export function getVaccinesByCategory(
  category: VaccineLibraryItem['category']
): VaccineLibraryItem[] {
  return VACCINE_LIBRARY.filter(v => v.category === category).sort(
    byDisplayOrder
  );
}

export function getCommonVaccines(): VaccineLibraryItem[] {
  return COMMON_VACCINES_ORDERED.slice();
}

export function getVaccineByName(
  vaccineName: string
): VaccineLibraryItem | undefined {
  // Trim before lowercasing so callers that pass raw user input (e.g. the
  // form's link-status hint) don't silently miss a match because of trailing
  // whitespace from copy-paste or accidental keystrokes.
  const needle = vaccineName.trim().toLowerCase();
  if (!needle) return undefined;
  return (
    VACCINES_BY_LOWER_NAME.get(needle) ??
    VACCINES_BY_LOWER_COMMON.get(needle) ??
    VACCINES_BY_LOWER_SHORT.get(needle) ??
    VACCINES_BY_LOWER_WHO_CODE.get(needle) ??
    VACCINES_BY_LOWER_DISPLAY.get(needle)
  );
}

export function getVaccineByWhoCode(
  whoCode: string
): VaccineLibraryItem | undefined {
  return VACCINES_BY_LOWER_WHO_CODE.get(whoCode.toLowerCase());
}

function formatOptionValue(v: VaccineLibraryItem): string {
  return v.short_name && v.short_name !== v.vaccine_name
    ? `${v.vaccine_name} (${v.short_name})`
    : v.vaccine_name;
}

export interface VaccineAutocompleteEntry {
  value: string;
  entry: VaccineLibraryItem;
  matched: string | undefined;
}

/**
 * Returns autocomplete options enriched with the resolved library entry and
 * the matched common_name (if any). Lets the dropdown's renderer do a single
 * O(1) lookup per option instead of re-parsing the display string and calling
 * back into the lookup helpers.
 */
export function getAutocompleteEntries(
  query: string = '',
  limit: number = 200
): VaccineAutocompleteEntry[] {
  const vaccines = searchVaccines(query, limit);
  return vaccines.map(v => ({
    value: formatOptionValue(v),
    entry: v,
    matched: getMatchedCommonNameForEntry(v, query),
  }));
}

export function getAutocompleteOptions(
  query: string = '',
  limit: number = 200
): string[] {
  return searchVaccines(query, limit).map(formatOptionValue);
}

/**
 * Round-trips an autocomplete display string back to the canonical
 * vaccine_name. Strips a trailing " (short_name)" suffix ONLY when ``short_name``
 * matches a known library entry — vaccine names like "Hepatitis A (Human
 * Diploid Cell), Inactivated (Adult)" pass through unmodified when shown
 * without a short_name suffix.
 *
 * We iterate short_names rather than regex-matching ``(...)`` because many
 * short_names contain nested parens ("Ebola (Ad26)", "HepA (Adult)", "JE
 * (Inactivated, Pediatric)") that a balanced-paren regex can't capture. The
 * longest matching suffix wins so partial overlaps can't strip too little.
 */
export function extractVaccineName(selection: string): string {
  const trimmed = selection.trim();
  const lowered = trimmed.toLowerCase();
  let bestSuffix = '';
  for (const shortName of VACCINES_BY_LOWER_SHORT.keys()) {
    const suffix = ` (${shortName})`;
    if (suffix.length > bestSuffix.length && lowered.endsWith(suffix)) {
      bestSuffix = suffix;
    }
  }
  return bestSuffix
    ? trimmed.slice(0, trimmed.length - bestSuffix.length).trim()
    : trimmed;
}

/**
 * Returns the term that triggered the match when the query did NOT also match
 * vaccine_name or short_name. Lets the dropdown show "matched on: Shingrix"
 * when the user typed a brand the canonical name doesn't contain, or
 * "matched on: Grypa" when they typed a localized term ("grypa").
 */
export function getMatchedCommonNameForEntry(
  v: VaccineLibraryItem,
  query: string
): string | undefined {
  if (!query.trim()) return undefined;
  const q = query.toLowerCase().trim();
  const nameOrShortMatches =
    v.vaccine_name.toLowerCase().includes(q) ||
    (v.short_name?.toLowerCase().includes(q) ?? false);
  if (nameOrShortMatches) return undefined;
  const commonMatch = v.common_names?.find(name =>
    name.toLowerCase().includes(q)
  );
  if (commonMatch) return commonMatch;
  const localName = localizedFor(v.names, currentLocale());
  if (localName && localName.toLowerCase().includes(q)) return localName;
  for (const diseaseName of localizedDiseaseNamesFor(v)) {
    if (diseaseName.toLowerCase().includes(q)) return diseaseName;
  }
  return undefined;
}

export function getMatchedCommonName(
  vaccineName: string,
  query: string
): string | undefined {
  const v = getVaccineByName(vaccineName);
  return v ? getMatchedCommonNameForEntry(v, query) : undefined;
}
