import type { SearchInterpretation } from "../hooks/useSearch";

export const SEARCH_FILTER_KEYS = [
  "author_name", "publisher_name", "publisher_domain", "discovery_source_name",
  "collection_name", "ethnic_group", "published_on_from", "published_on_to", "ingested_at_from",
  "ingested_at_to", "subject_period_start_year", "subject_period_end_year",
  "document_types", "languages", "without_embedding",
] as const;

export type SearchFilterKey = typeof SEARCH_FILTER_KEYS[number];

// Mirrors the closed enum backend/library/models/stalker_document_type.py validates
// document_types against (library/search/types.py:35, VALID_DOCUMENT_TYPES).
export const DOCUMENT_TYPE_OPTIONS: { value: string; label: string }[] = [
  { value: "webpage", label: "Strona WWW" },
  { value: "youtube", label: "YouTube" },
  { value: "movie", label: "Film" },
  { value: "link", label: "Link" },
  { value: "text", label: "Tekst" },
  { value: "text_message", label: "SMS" },
  { value: "email", label: "E-mail" },
  { value: "social_media_post", label: "Post w social media" },
  { value: "recipe", label: "Przepis" },
];

export const emptySearchCriteria = (query = ""): SearchInterpretation => ({
  query: query || null, author_name: null, publisher_name: null, publisher_domain: null,
  discovery_source_name: null, collection_name: null, published_on_from: null,
  published_on_to: null, ingested_at_from: null, ingested_at_to: null,
  subject_period_start_year: null, subject_period_end_year: null, temporal_expression: null,
  document_types: [], languages: [], without_embedding: false, sort: "relevance",
  interpretation_summary: "Jawne kryteria wyszukiwania (bez interpretacji LLM).", warnings: [],
  clarification_required: false, clarification_question: null, model_confidence: "high",
});

const BARE_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export const buildExplicitSearchPayload = (criteria: SearchInterpretation, limit: string) => {
  const filters = Object.fromEntries(SEARCH_FILTER_KEYS.flatMap(key => {
    // ingested_at is a timestamp column (Document.ingested_at <= filters.ingested_at_to); a
    // bare <input type="date"> value would otherwise parse to midnight and exclude the whole
    // day the user picked as the upper bound.
    const value = key === "ingested_at_to" && typeof criteria[key] === "string"
      && BARE_DATE_RE.test(criteria[key] as string)
      ? `${criteria[key]}T23:59:59` : criteria[key];
    return value == null || value === "" || value === false || (Array.isArray(value) && value.length === 0)
      ? [] : [[key, value]];
  }));
  return {
    ...(criteria.query ? { query: criteria.query } : {}),
    filters,
    limit: Number(limit),
    sort: criteria.sort,
  };
};

export const explicitSearchParams = (criteria: SearchInterpretation, limit: string) => ({
  mode: "explicit",
  criteria: JSON.stringify(criteria),
  ...(limit === "10" ? {} : { limit }),
});

export const parseExplicitCriteria = (raw: string | null): SearchInterpretation | null => {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && typeof parsed.interpretation_summary === "string"
      ? parsed as SearchInterpretation : null;
  } catch {
    return null;
  }
};
