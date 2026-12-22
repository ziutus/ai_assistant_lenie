/**
 * How a document attributes a cited source: an anonymous official, an official statement, a leaked document.
 * Mirrors `backend/library/source_attribution.py`; "unspecified" (or nothing evaluated yet) draws no badge, because
 * "no marker found" is not a finding worth a mark. The exception is original reporting with no marker: the outlet
 * takes the finding on itself and the text does not say what it rests on.
 */
export type SourceAttribution = "anonymous" | "official" | "leaked_document" | "unspecified";

export type AttributionCounts = Partial<Record<SourceAttribution, number>>;

interface AttributionStyle {
  icon: string;
  label: string;
  hint: string;
  background: string;
  color: string;
}

const STYLES: Record<Exclude<SourceAttribution, "unspecified">, AttributionStyle> = {
  anonymous: {
    icon: "🕵", label: "anonimowe", background: "#fff1d6", color: "#8a4b00",
    hint: "Informacja od anonimowego urzędnika lub przedstawiciela, nie oficjalne stanowisko",
  },
  official: {
    icon: "🏛", label: "oficjalne", background: "#e3edf9", color: "#1d4f8a",
    hint: "Jawna wypowiedź, komunikat lub oświadczenie",
  },
  leaked_document: {
    icon: "📄", label: "przeciek", background: "#fde4ea", color: "#9b1c3a",
    hint: "Przeciek lub zdobyty dokument",
  },
};

const OWN_FINDINGS: AttributionStyle = {
  icon: "🔎", label: "ustalenia własne, podstawa nieujawniona", background: "#eef0f4", color: "#414a5c",
  hint: "Redakcja podaje to jako własne ustalenie i nie mówi, na czym je opiera",
};

const ORDER: Exclude<SourceAttribution, "unspecified">[] = ["anonymous", "leaked_document", "official"];

export const attributionLabel = (code: string | null | undefined): string =>
  code && code in STYLES ? STYLES[code as keyof typeof STYLES].label : "nie ustalono";

export interface AttributionBadge {
  text: string;
  title: string;
  background: string;
  color: string;
}

/** Badge for a source, or `null` when nothing marks it. Counts add "×N" and a per-label breakdown to the tooltip. */
export const attributionBadge = (
  attribution: string | null | undefined,
  counts?: AttributionCounts | null,
  method?: string | null,
  role?: string | null,
): AttributionBadge | null => {
  if (role === "original_reporting" && (!attribution || attribution === "unspecified")) {
    const { icon, label, hint, background, color } = OWN_FINDINGS;
    return { text: `${icon} ${label}`, title: hint, background, color };
  }
  if (!attribution || !(attribution in STYLES)) return null;
  const style = STYLES[attribution as keyof typeof STYLES];
  const own = counts?.[attribution as SourceAttribution] ?? 0;
  const breakdown = ORDER.filter((code) => (counts?.[code] ?? 0) > 0)
    .map((code) => `${STYLES[code].label}: ${counts?.[code]}`).join(", ");
  const origin = method === "manual" ? "ustawione ręcznie" : method === "llm" ? "ocena modelu" : "wykryte regułą";
  return {
    text: `${style.icon} ${style.label}${own > 1 ? ` ×${own}` : ""}`,
    title: [style.hint, breakdown && `Wzmianki: ${breakdown}`, origin].filter(Boolean).join("\n"),
    background: style.background,
    color: style.color,
  };
};
