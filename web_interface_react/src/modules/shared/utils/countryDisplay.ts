export interface CountryRef {
  id: number;
  slug: string;
  name_pl: string;
  entity_kind?: string;
  aliases?: string[];
  valid_from?: string | null;
  valid_to?: string | null;
}

const existenceRange = (country: CountryRef) =>
  country.valid_from || country.valid_to ? `${country.valid_from ?? "?"}–${country.valid_to ?? "?"}` : null;

export const historicalCountryDetails = (country?: CountryRef) => {
  if (country?.entity_kind !== "historical") return null;
  const dates = existenceRange(country);
  return dates ? `państwo historyczne · ${dates}` : "państwo historyczne";
};

export const countryLabel = (country: CountryRef) => {
  if (country.entity_kind !== "historical") {
    const year = country.valid_from && Number(country.valid_from.slice(0, 4));
    return year ? `${country.name_pl} (od ${year})` : country.name_pl;
  }
  const details = [country.aliases?.[0], existenceRange(country)].filter(Boolean);
  return details.length ? `${country.name_pl} (${details.join(", ")})` : country.name_pl;
};
