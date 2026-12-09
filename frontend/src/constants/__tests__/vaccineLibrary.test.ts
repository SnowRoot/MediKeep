/**
 * Tests for the vaccine library search and autocomplete helpers.
 *
 * Covers exact matches, brand-name lookups via common_names, the is_common
 * boost on tie-breaks, autocomplete formatting, the extractor that
 * round-trips "Vaccine Name (SHORT)" back to a canonical name, and the
 * localized display-name helpers (library v1.6.0+).
 */

import { describe, test, expect, afterEach } from 'vitest';
import {
  searchVaccines,
  getVaccineByName,
  getVaccineByWhoCode,
  getCommonVaccines,
  getAutocompleteOptions,
  extractVaccineName,
  getMatchedCommonName,
  getVaccineDisplayName,
  getDiseaseDisplayName,
  getComponentDisplayName,
  getCategoryDisplayName,
  VACCINE_LIBRARY,
} from '../vaccineLibrary';
import vaccineLibraryData from '../../../../shared/data/vaccine_library.json';
import i18n from '../../i18n/config';

// setupTests.js mocks ./i18n/config with a plain object exposing `language`.
// Cast around the real i18next instance type so tests can flip the locale.
const setLocale = (lang: string) => {
  (i18n as unknown as { language: string }).language = lang;
};

afterEach(() => {
  setLocale('en');
});

describe('searchVaccines', () => {
  test('exact short_name match ranks first ("MMR")', () => {
    const results = searchVaccines('MMR');
    expect(results[0].short_name).toBe('MMR');
  });

  test('common_names brand match surfaces vaccine ("Shingrix")', () => {
    const shorts = searchVaccines('Shingrix').map(v => v.short_name);
    expect(shorts).toContain('RZV');
  });

  test('common_names brand match surfaces vaccine ("Gardasil")', () => {
    const shorts = searchVaccines('Gardasil').map(v => v.short_name);
    expect(shorts).toContain('HPV4');
  });

  test('case-insensitive on common_names matches', () => {
    const lower = searchVaccines('priorix').map(v => v.short_name);
    const upper = searchVaccines('PRIORIX').map(v => v.short_name);
    expect(lower).toContain('MMR');
    expect(upper).toContain('MMR');
  });

  test('partial vaccine_name substring matches ("Rubella")', () => {
    const shorts = searchVaccines('Rubella').map(v => v.short_name);
    expect(shorts).toContain('MMR');
    expect(shorts).toContain('MMRV');
  });

  test('exact match (1000) outranks contains match (200)', () => {
    const results = searchVaccines('mmr');
    const shorts = results.map(v => v.short_name);
    expect(shorts.indexOf('MMR')).toBeLessThan(shorts.indexOf('MMRV'));
  });

  test('empty query lists common vaccines first', () => {
    const results = searchVaccines('', 5);
    expect(results.length).toBeGreaterThan(0);
    expect(results.every(v => v.is_common)).toBe(true);
  });

  test('respects limit', () => {
    expect(searchVaccines('', 3).length).toBe(3);
  });

  test('returns empty array for nonsense query', () => {
    expect(searchVaccines('zzzz_no_such_vaccine')).toEqual([]);
  });

  // Regression for issue #993: typing "Meningococcal B" only surfaced the
  // ACWY entries, so the form showed "not linked to library" on save.
  test.each([
    ['Meningococcal B', 'MenB'],
    ['MenB', 'MenB'],
    ['Bexsero', 'MenB'],
    ['Trumenba', 'MenB'],
    ['Meningococcal ABCWY', 'MenABCWY'],
    ['MenABCWY', 'MenABCWY'],
    ['Penbraya', 'MenABCWY'],
    ['Penmenvy', 'MenABCWY'],
  ])('%s surfaces %s', (query, expected) => {
    expect(searchVaccines(query).map(v => v.short_name)).toContain(expected);
  });
});

describe('lookups', () => {
  test('getVaccineByName matches vaccine_name', () => {
    expect(getVaccineByName('Covid-19')?.short_name).toBe('COVID-19');
  });

  test('getVaccineByName matches short_name', () => {
    expect(getVaccineByName('MMR')?.is_combined).toBe(true);
  });

  test('getVaccineByName is case-insensitive', () => {
    expect(getVaccineByName('rabies')?.vaccine_name).toBe('Rabies');
  });

  test('getVaccineByWhoCode looks up by WHO PCMT code', () => {
    expect(getVaccineByWhoCode('Covid19')?.short_name).toBe('COVID-19');
  });

  test('getCommonVaccines returns only is_common entries', () => {
    const common = getCommonVaccines();
    expect(common.length).toBeGreaterThan(0);
    expect(common.every(v => v.is_common)).toBe(true);
  });

  test('getCommonVaccines is sorted by display_order', () => {
    const orders = getCommonVaccines()
      .map(v => v.display_order)
      .filter((o): o is number => o !== null);
    const sortedCopy = [...orders].sort((a, b) => a - b);
    expect(orders).toEqual(sortedCopy);
  });
});

describe('getAutocompleteOptions', () => {
  test('appends short_name in parentheses when distinct', () => {
    const opts = getAutocompleteOptions('Measles, Mumps and');
    expect(opts).toContain('Measles, Mumps and Rubella (MMR)');
  });

  test('omits short_name when it equals vaccine_name (BCG)', () => {
    const opts = getAutocompleteOptions('BCG');
    expect(opts).toContain('BCG');
    expect(opts).not.toContain('BCG (BCG)');
  });
});

describe('extractVaccineName', () => {
  test('strips a trailing parenthetical that matches a known short_name', () => {
    expect(extractVaccineName('Measles, Mumps and Rubella (MMR)')).toBe(
      'Measles, Mumps and Rubella'
    );
  });

  test('preserves parentheticals that are not short_names', () => {
    const input = 'Hepatitis A (Human Diploid Cell), Inactivated (Adult)';
    expect(extractVaccineName(input)).toBe(input);
  });

  test('passes through free text untouched', () => {
    expect(extractVaccineName('Regional Custom Vaccine')).toBe(
      'Regional Custom Vaccine'
    );
  });

  test('strips short_names that contain nested parens (regression for Ebola/JE/HepA/Flu/MenA/TBE)', () => {
    // Before the suffix-iteration fix, the regex \([^()]+\)$ couldn't match
    // short_names like "Ebola (Ad26)" because of the inner parens — so the
    // full display string ended up saved as vaccine_name and the WHO code
    // never resolved. New records came back as "Unlinked" in the history view.
    expect(
      extractVaccineName(
        'Ebola vaccine (Ad26.ZEBOV-GP [recombinant]) (Ebola (Ad26))'
      )
    ).toBe('Ebola vaccine (Ad26.ZEBOV-GP [recombinant])');

    expect(
      extractVaccineName(
        'Japanese Encephalitis Vaccine (Inactivated) (3 mcg Pediatric) (JE (Inactivated, Pediatric))'
      )
    ).toBe('Japanese Encephalitis Vaccine (Inactivated) (3 mcg Pediatric)');

    expect(
      extractVaccineName(
        'Hepatitis A (Human Diploid Cell), Inactivated (Adult) (HepA (Adult))'
      )
    ).toBe('Hepatitis A (Human Diploid Cell), Inactivated (Adult)');

    expect(
      extractVaccineName('Influenza, seasonal (Quadrivalent) (Flu (Quad))')
    ).toBe('Influenza, seasonal (Quadrivalent)');
  });
});

describe('getMatchedCommonName', () => {
  test('returns the matching brand when query did not hit name/short_name', () => {
    expect(
      getMatchedCommonName('Zoster Recombinant (Shingles)', 'shingrix')
    ).toBe('Shingrix');
  });

  test('returns undefined when query also matches the vaccine_name', () => {
    expect(
      getMatchedCommonName('Measles, Mumps and Rubella', 'measles')
    ).toBeUndefined();
  });

  test('returns undefined for empty query', () => {
    expect(getMatchedCommonName('Covid-19', '   ')).toBeUndefined();
  });
});

// ---------------------------------------------------------------------------
// Localized display names (library v1.6.0+). Assertions are data-driven
// against the real JSON so corrected translations keep these green.
// ---------------------------------------------------------------------------

describe('localized display names', () => {
  const anyPlEntry = VACCINE_LIBRARY.find(v => v.names?.pl);

  test('getVaccineDisplayName resolves from the names map', () => {
    expect(anyPlEntry).toBeDefined();
    expect(getVaccineDisplayName(anyPlEntry!.vaccine_name, 'pl')).toBe(
      anyPlEntry!.names!.pl
    );
  });

  test('getVaccineDisplayName normalizes region tags', () => {
    expect(getVaccineDisplayName(anyPlEntry!.vaccine_name, 'pl-PL')).toBe(
      anyPlEntry!.names!.pl
    );
  });

  test('getVaccineDisplayName falls back to the canonical name', () => {
    expect(getVaccineDisplayName(anyPlEntry!.vaccine_name, 'de')).toBe(
      anyPlEntry!.vaccine_name
    );
    expect(getVaccineDisplayName('Not A Real Vaccine', 'pl')).toBe(
      'Not A Real Vaccine'
    );
    // 'en' is never stored in the JSON — English passes through untouched.
    expect(getVaccineDisplayName(anyPlEntry!.vaccine_name, 'en')).toBe(
      anyPlEntry!.vaccine_name
    );
  });

  test('getDiseaseDisplayName resolves mapped keys', () => {
    const maps = vaccineLibraryData.disease_names ?? {};
    const key = Object.keys(maps)[0];
    expect(key).toBeDefined();
    expect(getDiseaseDisplayName(key, 'pl')).toBe(maps[key].pl);
    expect(getDiseaseDisplayName('Nonexistent Disease', 'pl')).toBe(
      'Nonexistent Disease'
    );
  });

  test('getComponentDisplayName resolves mapped components', () => {
    const maps = vaccineLibraryData.component_names ?? {};
    const key = Object.keys(maps)[0];
    expect(getComponentDisplayName(key, 'pl')).toBe(maps[key].pl);
    expect(getComponentDisplayName('Unobtainium', 'pl')).toBe('Unobtainium');
  });

  test('getCategoryDisplayName resolves mapped categories', () => {
    const maps = vaccineLibraryData.category_names ?? {};
    const key = Object.keys(maps)[0];
    expect(getCategoryDisplayName(key, 'pl')).toBe(maps[key].pl);
    expect(getCategoryDisplayName('Alien', 'pl')).toBe('Alien');
  });
});

describe('searchVaccines with localized matching', () => {
  // Find a vaccine whose diseases are translated, to exercise the
  // disease-name indexing path (inflected vaccine names still match).
  const influenza = VACCINE_LIBRARY.find(v =>
    (v.disease_keys ?? []).includes('Influenza')
  );

  test('localized disease term matches ("grypa" → influenza) under pl', () => {
    expect(influenza).toBeDefined();
    setLocale('pl');
    const shortNames = searchVaccines('grypa').map(v => v.short_name);
    expect(shortNames).toContain(influenza!.short_name);
  });

  test('localized terms do not match under en (fallback locale)', () => {
    // Default mock locale is 'en'; "grypa" matches nothing.
    expect(searchVaccines('grypa')).toEqual([]);
  });

  test('English match outranks localized match under pl', () => {
    setLocale('pl');
    // 'flu' is a substring of the English short_name; the localized hint
    // ("Grypa") must not demote the English hit.
    const results = searchVaccines('flu');
    expect(results.map(v => v.short_name)).toContain(influenza!.short_name);
    expect(results[0].vaccine_name.toLowerCase()).toContain('flu');
  });

  test('localized vaccine-name prefix matches under pl', () => {
    expect(influenza).toBeDefined();
    setLocale('pl');
    // pl name is "Szczepionka przeciw grypie ..." — the prefix "szcz" only
    // matches via the localized-name scoring tier.
    const results = searchVaccines('szcz');
    expect(results.map(v => v.vaccine_name)).toContain(influenza!.vaccine_name);
  });
});
