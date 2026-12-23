import { COUNTRY_SLUG_TO_ISO3 } from "../data/countryIso";

// Grouping of a document's organizations by the country they are based in (display only).

export interface OrganizationSeat {
  slug: string;
  name_pl: string;
}

export interface SeatedOrganization {
  organization_type?: string | null;
  organization_countries?: OrganizationSeat[];
}

export interface OrganizationGroup<T> {
  key: string;
  label: string;
  items: T[];
}

const INTERNATIONAL_TYPE = "international_org";
const INTERNATIONAL = "international";
const UNKNOWN = "unknown";
const BLOC_TYPE = "state_bloc";
const BLOC = "bloc";

// Names of a country as they appear in a disambiguating suffix of an organization name, besides name_pl.
const SUFFIX_ALIASES: Record<string, string[]> = {
  "stany-zjednoczone": ["usa"],
  "wielka-brytania": ["uk", "w. brytania"],
};

const SHORT_NAMES: Record<string, string> = {
  "stany-zjednoczone": "USA",
  "wielka-brytania": "UK",
  "zjednoczone-emiraty-arabskie": "ZEA",
};

export const isInternational = (item: SeatedOrganization): boolean => item.organization_type === INTERNATIONAL_TYPE;

const isStateBloc = (item: SeatedOrganization): boolean => item.organization_type === BLOC_TYPE;

/** Short text shown next to a name in the ungrouped list; empty when nothing is known. */
export const seatShortName = (item: SeatedOrganization): string => {
  if (isInternational(item)) return "międzynar.";
  if (isStateBloc(item)) return "blok państw";
  const seat = item.organization_countries?.[0];
  if (!seat) return "";
  return SHORT_NAMES[seat.slug]
    ?? (seat.name_pl.length <= 8 ? seat.name_pl : COUNTRY_SLUG_TO_ISO3[seat.slug] ?? seat.name_pl);
};

/** "Rząd (Chiny)" -> "Rząd", only when the suffix names the country the organization is shown under. */
export const withoutCountrySuffix = (name: string, item: SeatedOrganization): string => {
  const seat = item.organization_countries?.[0];
  if (!seat || isInternational(item) || isStateBloc(item)) return name;
  const match = /^(.*\S)\s*\(([^()]+)\)$/.exec(name);
  if (!match) return name;
  const suffix = match[2].trim().toLocaleLowerCase("pl");
  const names = [seat.name_pl.toLocaleLowerCase("pl"), ...(SUFFIX_ALIASES[seat.slug] ?? [])];
  return names.includes(suffix) ? match[1] : name;
};

/** Countries with the most organizations first, then "Międzynarodowe", "Bloki państw" and "Kraj nieznany". */
export const groupByCountry = <T extends SeatedOrganization>(items: T[]): OrganizationGroup<T>[] => {
  const groups = new Map<string, OrganizationGroup<T>>();
  for (const item of items) {
    const seat = item.organization_countries?.[0];
    const [key, label] = isInternational(item) ? [INTERNATIONAL, "Międzynarodowe"]
      : isStateBloc(item) ? [BLOC, "Bloki państw"]
      : seat ? [seat.slug, seat.name_pl] : [UNKNOWN, "Kraj nieznany"];
    const group = groups.get(key);
    if (group) group.items.push(item);
    else groups.set(key, { key, label, items: [item] });
  }
  const rank = (key: string) => key === UNKNOWN ? 3 : key === BLOC ? 2 : key === INTERNATIONAL ? 1 : 0;
  return [...groups.values()].sort((a, b) =>
    rank(a.key) - rank(b.key) || b.items.length - a.items.length || a.label.localeCompare(b.label, "pl"));
};
