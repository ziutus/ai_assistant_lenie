// Splits a sentence into plain and entity-mention segments for the /ner/:id review page.
// Matching mirrors backend entity_service.filter_entities_to_text(): case-insensitive whole
// tokens with Unicode boundaries, longest surface form first, and a capitalised surface form
// only matches a capitalised mention ("Unia" does not match "unia").

export type HighlightKind = "persName" | "place" | "orgName" | "country" | "event" | "product" | "concept" | "glossary" | "office";

export const KIND_LABELS: Record<HighlightKind, string> = {
  persName: "Osoby", place: "Miejsca", orgName: "Organizacje", country: "Państwa", event: "Nazwy wydarzeń",
  product: "Produkty i systemy", concept: "Pojęcia i ideologie", glossary: "Słownik kanału", office: "Stanowiska",
};
export const KIND_COLORS: Record<HighlightKind, string> = {
  persName: "#bfdbfe", place: "#bbf7d0", orgName: "#e2e8f0", country: "#fde68a", event: "#fbcfe8",
  product: "#ddd6fe", concept: "#fed7aa", glossary: "#bae6fd", office: "#99f6e4",
};

// The stored description of an entity, whichever registry it comes from (used by mention tooltips).
export function entityDescription(item: {
  description?: string | null; person_description?: string | null;
  organization_description?: string | null; facility_description?: string | null;
}): string | undefined {
  return item.description || item.person_description || item.organization_description
    || item.facility_description || undefined;
}

export interface HighlightEntry {
  variants: string[];
  kind: HighlightKind;
  label: string;
  // Extra tooltip line, e.g. the member countries of a group of states.
  hint?: string;
  // Text shown instead of the matched wording (channel glossary: "Rzymianie" is displayed as "Żydzi").
  substitute?: string;
}

export interface HighlightSegment {
  text: string;
  kind?: HighlightKind;
  label?: string;
  hint?: string;
  substitute?: string;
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
    segments.push({ text: match[0], kind: found.entry.kind, label: found.entry.label, hint: found.entry.hint, substitute: found.entry.substitute });
    last = start + match[0].length;
  }
  if (last < text.length) segments.push({ text: text.slice(last) });
  return segments.length ? segments : [{ text }];
}
