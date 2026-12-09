/**
 * TypeScript interfaces for the Vaccine Library.
 *
 * Matches the structure of shared/data/vaccine_library.json (WHO PreQualVaccineType
 * plus curated additions for common Western vaccines).
 */

export type VaccineCategory =
  | 'Viral'
  | 'Bacterial'
  | 'Combined'
  | 'Toxoid'
  | 'Parasitic'
  | 'Other';

/**
 * Locale code (bare ISO 639-1, e.g. 'pl') → localized display name.
 *
 * Entries identical to the English canonical name are omitted from the JSON;
 * a missing locale key means "fall back to English". 'en' is never stored.
 */
export type LocalizedNames = Record<string, string>;

export interface VaccineLibraryItem {
  who_code: string | null;
  vaccine_name: string;
  short_name: string | null;
  category: VaccineCategory;
  common_names: string[] | null;
  is_combined: boolean;
  components: string[] | null;
  disease_keys: string[] | null;
  default_manufacturer: string | null;
  is_common: boolean;
  display_order: number | null;
  names?: LocalizedNames;
}

export interface VaccineLibraryData {
  version: string;
  lastUpdated: string;
  _source?: string;
  disease_names?: Record<string, LocalizedNames>;
  component_names?: Record<string, LocalizedNames>;
  category_names?: Record<string, LocalizedNames>;
  vaccines: VaccineLibraryItem[];
}
