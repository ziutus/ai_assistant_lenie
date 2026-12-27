// Splits a sentence into plain and entity-mention segments for the /ner/:id review page.
// Matching mirrors backend entity_service.filter_entities_to_text(): case-insensitive whole
// tokens with Unicode boundaries, longest surface form first, and a capitalised surface form
// only matches a capitalised mention ("Unia" does not match "unia").

export type HighlightKind = "persName" | "place" | "orgName" | "country" | "event" | "product" | "concept" | "ethnicGroup" | "glossary" | "office"
  | "dated_event" | "anonymous";

export const KIND_LABELS: Record<HighlightKind, string> = {
  persName: "Osoby", place: "Miejsca", orgName: "Organizacje", country: "Państwa", event: "Nazwy wydarzeń",
  product: "Produkty i systemy", concept: "Pojęcia i ideologie", glossary: "Słownik kanału", office: "Stanowiska",
  ethnicGroup: "Grupy etniczne",
  dated_event: "Wydarzenia z datą", anonymous: "Anonimowe źródła",
};
export const KIND_COLORS: Record<HighlightKind, string> = {
  persName: "#bfdbfe", place: "#bbf7d0", orgName: "#e2e8f0", country: "#fde68a", event: "#fbcfe8",
  product: "#ddd6fe", concept: "#fed7aa", glossary: "#bae6fd", office: "#99f6e4", dated_event: "#dbeafe", anonymous: "#fecaca",
  ethnicGroup: "#fbcfe8",
};

/**
 * Whitespace-collapsed, trimmed, lower-cased: quotes and sentences are compared in this form. The import's `[linkN]` /
 * `[imgN]` markers (and the space before them) are dropped on both sides, because a model quotes "Epstein przyjechał"
 * where the text reads "Epstein [link3] przyjechał" (the backend ignores them the same way, `_quote_is_grounded`).
 */
const squash = (value: string) => value.replace(/\s*\[(?:link|img)\d+\]/gi, "").replace(/\s+/g, " ").trim().toLowerCase();

/**
 * The sentences (array indexes) a quoted passage touches. A dated-event proposal carries a verbatim `anchor_quote`;
 * it may sit inside one sentence or run across several, so the sentences are joined and the quote is looked up in the
 * joined text — every sentence overlapping the match counts. An empty list means the quote was not found.
 */
export function sentenceIndexesForQuote(sentences: string[], quote: string): number[] {
  const needle = squash(quote);
  if (!needle) return [];
  const parts = sentences.map(squash);
  const starts: number[] = [];
  let joined = "";
  for (const part of parts) {
    starts.push(joined.length);
    joined += part + " ";
  }
  const at = joined.indexOf(needle);
  if (at < 0) return [];
  const end = at + needle.length;
  const found: number[] = [];
  parts.forEach((part, index) => {
    if (part && starts[index] < end && starts[index] + part.length > at) found.push(index);
  });
  return found;
}

/**
 * "Belgrad - Serbia": a verified place with the country it lies in, the last part of the geocoder's display name.
 * A country, or a place without such a name (a sea, an unverified one), stays as it is.
 */
export function placeWithCountry(name: string, item: { is_country?: boolean; display_name?: string }): string {
  const parts = item.is_country ? [] : (item.display_name ?? "").split(",").map((part) => part.trim()).filter(Boolean);
  const country = parts.length > 1 ? parts[parts.length - 1] : "";
  return country && country.toLowerCase() !== name.toLowerCase() ? `${name} - ${country}` : name;
}

// The stored description of an entity, whichever registry it comes from (used by mention tooltips).
// "rozwinięcie polskie · English expansion" of a concept linked to the registry (FIMI).
export function conceptExpansions(concept?: { expansion_pl?: string | null; expansion_en?: string | null } | null): string | undefined {
  return [concept?.expansion_pl, concept?.expansion_en].filter(Boolean).join(" · ") || undefined;
}

export function entityDescription(item: {
  description?: string | null; person_description?: string | null;
  person_long_description_excerpt?: string | null;
  organization_description?: string | null; facility_description?: string | null;
  registry_concept?: { expansion_pl?: string | null; expansion_en?: string | null } | null;
}): string | undefined {
  return item.description || item.person_description?.trim() || item.person_long_description_excerpt
    || item.organization_description
    || item.facility_description || conceptExpansions(item.registry_concept);
}

export interface HighlightEntry {
  variants: string[];
  kind: HighlightKind;
  label: string;
  // Name shown in the tooltip when it differs from the label that identifies the entity ("Belgrad - Serbia").
  shownLabel?: string;
  // Extra tooltip line, e.g. the member countries of a group of states.
  hint?: string;
  // Text shown instead of the matched wording (channel glossary: "Rzymianie" is displayed as "Żydzi").
  substitute?: string;
  // A weaker mark: the text only points at the entity (a country adjective, "rosyjskich").
  soft?: boolean;
}

// A country named by an adjective, found in the chapter text by the backend (never stored).
export interface CountryAdjective { name: string; variants: string[]; count: number }

export const SOFT_COUNTRY_STYLE = { background: "#fefce8", borderBottom: "2px dotted #d97706" };

export interface HighlightSegment {
  text: string;
  kind?: HighlightKind;
  label?: string;
  shownLabel?: string;
  hint?: string;
  substitute?: string;
  soft?: boolean;
}

/**
 * An office phrase directly followed by a person's surname ("prezydent Francji Macron") is one mention of that
 * person, not an office mark plus a person mark. For every office phrase and every person of the chapter this
 * yields a person entry whose surface forms are "<phrase> <person form>"; longest-first matching in
 * `splitByEntities` then wins over the two shorter marks, and the combined mark keeps the person's menu.
 */
export function officePersonEntries(
  phrases: string[], persons: { label: string; variants: string[]; hint?: string }[],
): HighlightEntry[] {
  const unique = [...new Set(phrases.map((phrase) => phrase.trim()).filter(Boolean))];
  return persons.flatMap((person) => unique.map((phrase) => ({
    kind: "persName" as const, label: person.label, variants: person.variants.filter(Boolean).map((form) => `${phrase} ${form}`),
    hint: [person.hint, `stanowisko: ${phrase}`].filter(Boolean).join(" — "),
  })));
}

const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export function splitByEntities(text: string, entries: HighlightEntry[]): HighlightSegment[] {
  const needles = new Map<string, { needle: string; entry: HighlightEntry }>();
  for (const entry of entries) {
    for (const raw of entry.variants) {
      const needle = raw.trim();
      const key = needle.toLowerCase();
      if (needle && !needles.has(key)) needles.set(key, { needle, entry });
    }
  }
  if (!needles.size) return [{ text }];

  const ordered = [...needles.values()].sort((a, b) => b.needle.length - a.needle.length);
  const pattern = new RegExp(
    "(?<![\\p{L}\\p{N}_])(?:" + ordered.map(({ needle }) => escapeRegExp(needle)).join("|") + ")(?![\\p{L}\\p{N}_])",
    "giu",
  );

  const segments: HighlightSegment[] = [];
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    const found = needles.get(match[0].toLowerCase()) ?? ordered.find(({ needle }) => needle.toLowerCase() === match[0].toLowerCase());
    if (!found) continue;
    const needleIsCapitalised = found.needle[0] !== found.needle[0].toLowerCase();
    const mentionIsCapitalised = match[0][0] !== match[0][0].toLowerCase();
    if (needleIsCapitalised && !mentionIsCapitalised) continue;
    const start = match.index ?? 0;
    if (start > last) segments.push({ text: text.slice(last, start) });
    segments.push({ text: match[0], kind: found.entry.kind, label: found.entry.label, shownLabel: found.entry.shownLabel, hint: found.entry.hint, substitute: found.entry.substitute, soft: found.entry.soft });
    last = start + match[0].length;
  }
  if (last < text.length) segments.push({ text: text.slice(last) });
  return segments.length ? segments : [{ text }];
}
