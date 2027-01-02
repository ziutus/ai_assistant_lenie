import React from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";

type Variant = "feed_item" | "document" | "event_extraction" | "pr_analysis" | "persuasion_analysis" | "search_query_parse" | "search_answer" | "search_terms_generation"
  | "timeline_event_extraction" | "time_period_classification" | "tone_classification" | "tone_span_detection"
  | "combined_chapter_analysis" | "control_question_selection"
  | "chunk_combined_analysis" | "chunk_rewrite" | "chunk_summary" | "chunk_semantic_analysis"
  | "article_chunk_analysis" | "topic_grouping" | "document_synthesis" | "transcript_paragraphization" | "transcript_chapter_suggestion" | "outline_boundaries"
  | "transcript_spellcheck" | "transcript_spellcheck_reanalysis" | "speaker_extraction" | "author_extraction"
  | "publication_date_extraction" | "article_extraction" | "thematic_tagging" | "country_tagging" | "place_relevance"
  | "infrastructure_relevance"
  | "place_candidate_selection"
  | "ner_capital_metonymy"
  | "ner_country_abbreviation_verification"
  | "ner_institution_country"
  | "ner_generic_geo_head_verification"
  | "ner_state_descriptor_verification"
  | "ner_place_context_verification"
  | "ner_person_context_verification"
  | "ner_common_word_media_verification"
  | "ner_org_ambiguous_word_verification"
  | "ner_org_bare_head_verification"
  | "ner_org_context_verification"
  | "ner_org_descriptor_verification"
  | "ner_org_person_verification"
  | "ner_org_short_name_verification"
  | "ner_org_nominative"
  | "organization_alias_context_resolution"
  | "ner_person_title"
  | "ner_entity_sense"
  | "ner_entity_sense_decision"
  | "ner_org_ambiguous_word_decision"
  | "relation_extraction"
  | "relation_verification"
  | "information_provenance"
  | "source_attribution"
  | "source_relationship_analysis"
  | "document_quality"
  | "author_biography_extract"
  | "author_biography_merge"
  | "entity_description_batch"
  | "entity_research_name"
  | "entity_research_description"
  | "event_description"
  | "organization_description"
  | "world_event_participants"
  | "recipe_ingredients"
  | "world_event_web_enrich"
  | "world_event_duplicate_check"
  | "tool_candidate_detect"
  | "tool_tag_suggestion"
  | "tool_profile_suggestion"
  | "address_parse"
  | "contact_photo_description"
  | "contact_photo_classification"
  | "whatsapp_profile_extract"
  | "whatsapp_profile_suggestions"
  | "organization_description_backfill"
  | "organization_type_backfill"
  | "recipe_photo_match"
  | "footnote_marker_locate"
  | "intent_parsing"
  | "narrative_trial"
  | "bedrock_titan_wrapper"
  | "bedrock_image_description"
  | "bedrock_image_demo"
  | "openrouter_smoke_probe"
  | "model_identity_comparison"
  | "legacy_rag_question"
  | "legacy_rag_context"
  | "legacy_rag_direct";
type Template = {
  id: number; variant: Variant; version: number; label: string; system_template: string | null; user_template: string;
  note: string | null; is_active: boolean; created_at: string | null;
};
type Preview = {
  attachment?: { role: string; media_types: string[] };
  system: string | null; user: string; feed_item_id?: number | null; document_id?: number | null;
  state?: Record<string, unknown>; questions?: Record<string, unknown>;
};
type Builtin = Record<string, { system_template: string | null; user_template: string }>;
type CostSummary = { total: string; per_run: string; runs_with_cost: number; per_accepted: string | null };
type ComparisonRow = {
  model: string; prompt_version: string; prompt_template_id: number | null; runs: number;
  avg_prompt_tokens: number | null; avg_completion_tokens: number | null; avg_latency_ms: number | null;
  cost: Record<string, CostSummary>; suggestions: number; accepted: number; dismissed: number; pending: number;
  accept_rate: number | null; no_match_runs: number; last_run_at: string | null;
};

const VARIANT_LABELS: Record<Variant, string> = {
  address_parse: "Podział tekstu adresu",
  contact_photo_description: "Opis zdjęcia kontaktu",
  contact_photo_classification: "Klasyfikacja zdjęcia kontaktu",
  whatsapp_profile_extract: "Aktualizacja profilu z WhatsAppa",
  whatsapp_profile_suggestions: "Pomysły na rozmowę z profilu WhatsApp",
  organization_description_backfill: "Uzupełnianie opisów organizacji",
  organization_type_backfill: "Uzupełnianie typów organizacji",
  recipe_photo_match: "Dopasowanie zdjęcia do przepisu",
  footnote_marker_locate: "Lokalizacja znacznika przypisu",
  intent_parsing: "Rozpoznawanie polecenia użytkownika",
  narrative_trial: "Ocena zgodności tekstu z narracją",
  bedrock_titan_wrapper: "Instrukcja Bedrock Titan",
  bedrock_image_description: "Opis obrazu w Bedrock",
  bedrock_image_demo: "Próba opisu zdjęcia w Bedrock",
  openrouter_smoke_probe: "Próba połączenia z OpenRouterem",
  model_identity_comparison: "Porównanie tożsamości modeli",
  legacy_rag_question: "Przykładowe pytanie CLI RAG",
  legacy_rag_context: "Odpowiedź CLI RAG z kontekstem",
  legacy_rag_direct: "Odpowiedź CLI RAG bez kontekstu",
  document_quality: "Ocena jakości artykułu",
  author_biography_extract: "Biogram autora",
  author_biography_merge: "Porównanie biogramów autora",
  entity_description_batch: "Opisy encji w rozdziale",
  entity_research_name: "Pełne nazwisko osoby",
  entity_research_description: "Opis encji na podstawie źródeł",
  event_description: "Opis wzmianki o wydarzeniu",
  organization_description: "Opis organizacji z rozdziału",
  world_event_participants: "Uczestnicy wydarzenia",
  recipe_ingredients: "Składniki przepisu",
  world_event_duplicate_check: "Duplikaty wydarzeń",
  world_event_web_enrich: "Uzupełnianie wydarzenia z internetu",
  tool_candidate_detect: "Wykrywanie narzędzi w newsletterze",
  tool_tag_suggestion: "Propozycje tagów narzędzi",
  tool_profile_suggestion: "Propozycje profilu narzędzia",
  ner_entity_sense: "Rozpoznawanie znaczenia wzmianki (model czatowy)",
  ner_entity_sense_decision: "Rozpoznawanie znaczenia wzmianki (decyzja typowana)",
  ner_org_ambiguous_word_decision: "Wieloznaczne nazwy organizacji (decyzja typowana)",
  relation_extraction: "Wydobywanie relacji między encjami",
  relation_verification: "Weryfikacja relacji między encjami",
  information_provenance: "Wykrywanie źródeł informacji",
  source_attribution: "Klasyfikacja sposobu cytowania źródła",
  source_relationship_analysis: "Relacje źródeł w cytacie",
  feed_item: "Kuracja feedów", document: "Dokumenty (Tematy)", event_extraction: "Geopolityka (wydarzenia)",
  pr_analysis: "Analiza działań PR", persuasion_analysis: "Analiza technik perswazji",
  search_query_parse: "Interpretacja zapytań",
  search_answer: "Odpowiedź ze źródeł", search_terms_generation: "Frazy wyszukiwania",
  timeline_event_extraction: "Wydarzenia na osi czasu", time_period_classification: "Okresy historyczne",
  tone_classification: "Analiza tonu", tone_span_detection: "Wyróżnione fragmenty",
  combined_chapter_analysis: "Łączna analiza rozdziału",
  control_question_selection: "Odpowiedzi na pytania kontrolne",
  chunk_combined_analysis: "Łączna analiza fragmentu transkrypcji",
  chunk_rewrite: "Korekta transkrypcji STT",
  chunk_summary: "Streszczenia fragmentów",
  chunk_semantic_analysis: "Klasyfikacja i streszczenia fragmentów",
  article_chunk_analysis: "Analiza fragmentów artykułu",
  topic_grouping: "Grupowanie tematów",
  document_synthesis: "Synteza dokumentu",
  transcript_paragraphization: "Podział na akapity",
  transcript_chapter_suggestion: "Propozycje rozdziałów",
  outline_boundaries: "Granice tematów konspektu",
  transcript_spellcheck: "Błędy transkrypcji (pierwsza analiza)",
  transcript_spellcheck_reanalysis: "Błędy transkrypcji (ponowna analiza)",
  speaker_extraction: "Rozpoznawanie rozmówców",
  author_extraction: "Rozpoznawanie autorów",
  publication_date_extraction: "Rozpoznawanie daty publikacji",
  article_extraction: "Ekstrakcja artykułu ze strony",
  thematic_tagging: "Tagi tematyczne",
  country_tagging: "Tagi krajów (lista otwarta)",
  place_relevance: "Ocena istotności miejsc",
  infrastructure_relevance: "Weryfikacja krajów z gazetteera",
  place_candidate_selection: "Wybór osoby z Wikidanych",
  ner_capital_metonymy: "Rozróżnianie stolicy i władz",
  ner_country_abbreviation_verification: "Weryfikacja skrótów nazw państw",
  ner_institution_country: "Przypisywanie instytucji do państwa",
  ner_generic_geo_head_verification: "Rozpoznawanie ogólnych nazw geograficznych",
  ner_state_descriptor_verification: "Przypisywanie określeń do państwa",
  ner_place_context_verification: "Weryfikacja miejsc w kontekście",
  ner_person_context_verification: "Weryfikacja osób w kontekście",
  ner_common_word_media_verification: "Weryfikacja nazw mediów będących słowami pospolitymi",
  ner_org_ambiguous_word_verification: "Weryfikacja wieloznacznych słów w nazwach organizacji",
  ner_org_bare_head_verification: "Weryfikacja pojedynczych członów nazw organizacji",
  ner_org_context_verification: "Weryfikacja organizacji w kontekście",
  ner_org_descriptor_verification: "Weryfikacja opisowych określeń organizacji",
  ner_org_person_verification: "Rozróżnianie organizacji i osób",
  ner_org_short_name_verification: "Weryfikacja skróconych nazw organizacji",
  ner_org_nominative: "Mianownik nazwy organizacji",
  organization_alias_context_resolution: "Rozstrzyganie wieloznacznych aliasów organizacji",
  ner_person_title: "Przypisywanie tytułów do osób",
};
// Every variant belongs to one task; the task decides the allowed variables and the preview.
const TASK_OF: Record<Variant, string> = {
  address_parse: "address_parse",
  contact_photo_description: "contact_photo_description",
  contact_photo_classification: "contact_photo_classification",
  whatsapp_profile_extract: "whatsapp_profile_extract",
  whatsapp_profile_suggestions: "whatsapp_profile_suggestions",
  organization_description_backfill: "organization_description_backfill",
  organization_type_backfill: "organization_type_backfill",
  recipe_photo_match: "recipe_photo_match",
  footnote_marker_locate: "footnote_marker_locate",
  intent_parsing: "intent_parsing",
  narrative_trial: "narrative_trial",
  bedrock_titan_wrapper: "bedrock_titan_wrapper",
  bedrock_image_description: "bedrock_image_description",
  bedrock_image_demo: "bedrock_image_demo",
  openrouter_smoke_probe: "openrouter_smoke_probe",
  model_identity_comparison: "model_identity_comparison",
  legacy_rag_question: "legacy_rag_question",
  legacy_rag_context: "legacy_rag_context",
  legacy_rag_direct: "legacy_rag_direct",
  document_quality: "document_quality",
  author_biography_extract: "author_biography_extract",
  author_biography_merge: "author_biography_merge",
  entity_description_batch: "entity_description_batch",
  entity_research_name: "entity_research_name",
  entity_research_description: "entity_research_description",
  event_description: "event_description",
  organization_description: "organization_description",
  world_event_participants: "world_event_participants",
  recipe_ingredients: "recipe_ingredients",
  world_event_duplicate_check: "world_event_duplicate_check",
  world_event_web_enrich: "world_event_web_enrich",
  tool_candidate_detect: "tool_candidate_detect",
  tool_tag_suggestion: "tool_tag_suggestion",
  tool_profile_suggestion: "tool_profile_suggestion",
  ner_entity_sense: "ner_entity_sense",
  ner_entity_sense_decision: "ner_entity_sense_decision",
  ner_org_ambiguous_word_decision: "ner_org_ambiguous_word_decision",
  relation_extraction: "relation_extraction",
  relation_verification: "relation_verification",
  information_provenance: "information_provenance",
  source_attribution: "source_attribution",
  source_relationship_analysis: "source_relationship_analysis",
  feed_item: "content_group_suggestion", document: "content_group_suggestion", event_extraction: "geopolitics_events",
  pr_analysis: "pr_analysis", persuasion_analysis: "persuasion_analysis", search_query_parse: "search_query_parse",
  search_answer: "search_answer", search_terms_generation: "search_terms_generation",
  timeline_event_extraction: "timeline_event_extraction", time_period_classification: "time_period_classification",
  tone_classification: "tone_classification", tone_span_detection: "tone_span_detection",
  combined_chapter_analysis: "combined_chapter_analysis",
  control_question_selection: "control_question_selection",
  chunk_combined_analysis: "chunk_combined_analysis",
  chunk_rewrite: "chunk_rewrite",
  chunk_summary: "chunk_summary",
  chunk_semantic_analysis: "chunk_semantic_analysis",
  article_chunk_analysis: "article_chunk_analysis",
  topic_grouping: "topic_grouping",
  document_synthesis: "document_synthesis",
  transcript_paragraphization: "transcript_paragraphization",
  transcript_chapter_suggestion: "transcript_chapter_suggestion",
  outline_boundaries: "outline_boundaries",
  transcript_spellcheck: "transcript_spellcheck",
  transcript_spellcheck_reanalysis: "transcript_spellcheck_reanalysis",
  speaker_extraction: "speaker_extraction",
  author_extraction: "author_extraction",
  publication_date_extraction: "publication_date_extraction",
  article_extraction: "article_extraction",
  thematic_tagging: "thematic_tagging",
  country_tagging: "country_tagging",
  place_relevance: "place_relevance",
  infrastructure_relevance: "infrastructure_relevance",
  place_candidate_selection: "place_candidate_selection",
  ner_capital_metonymy: "ner_capital_metonymy",
  ner_country_abbreviation_verification: "ner_country_abbreviation_verification",
  ner_institution_country: "ner_institution_country",
  ner_generic_geo_head_verification: "ner_generic_geo_head_verification",
  ner_state_descriptor_verification: "ner_state_descriptor_verification",
  ner_place_context_verification: "ner_place_context_verification",
  ner_person_context_verification: "ner_person_context_verification",
  ner_common_word_media_verification: "ner_common_word_media_verification",
  ner_org_ambiguous_word_verification: "ner_org_ambiguous_word_verification",
  ner_org_bare_head_verification: "ner_org_bare_head_verification",
  ner_org_context_verification: "ner_org_context_verification",
  ner_org_descriptor_verification: "ner_org_descriptor_verification",
  ner_org_person_verification: "ner_org_person_verification",
  ner_org_short_name_verification: "ner_org_short_name_verification",
  ner_org_nominative: "ner_org_nominative",
  organization_alias_context_resolution: "organization_alias_context_resolution",
  ner_person_title: "ner_person_title",
};
const VARIANTS = Object.keys(VARIANT_LABELS) as Variant[];
// Order of the prompt picker. A variant missing here still shows up, under "Inne".
const NAMED_GROUPS: readonly (readonly [string, readonly Variant[]])[] = [
  ["Kontakty i WhatsApp", ["address_parse", "contact_photo_description", "contact_photo_classification",
    "whatsapp_profile_extract", "whatsapp_profile_suggestions"]],
  ["Importy i analizy", ["organization_description_backfill", "organization_type_backfill",
    "recipe_photo_match", "footnote_marker_locate", "intent_parsing", "narrative_trial"]],
  ["Dostawcy i narzędzia CLI", ["bedrock_titan_wrapper", "bedrock_image_description", "bedrock_image_demo",
    "openrouter_smoke_probe", "model_identity_comparison", "legacy_rag_question", "legacy_rag_context", "legacy_rag_direct"]],
  ["Ocena artykułu i biogram", ["document_quality", "author_biography_extract", "author_biography_merge"]],
  ["Opisy i badanie encji", ["entity_description_batch", "entity_research_name", "entity_research_description", "event_description", "organization_description"]],
  ["Przepisy", ["recipe_ingredients"]],
  ["Rejestr wydarzeń", ["world_event_participants", "world_event_web_enrich", "world_event_duplicate_check"]],
  ["Radar narzędzi", ["tool_candidate_detect", "tool_tag_suggestion", "tool_profile_suggestion"]],
  ["Wyszukiwanie", ["search_query_parse", "search_answer", "search_terms_generation"]],
  ["Transkrypcje", [
    "chunk_combined_analysis", "chunk_rewrite", "chunk_summary", "chunk_semantic_analysis",
    "transcript_spellcheck", "transcript_spellcheck_reanalysis", "transcript_paragraphization",
    "transcript_chapter_suggestion", "outline_boundaries", "speaker_extraction",
  ]],
  ["Artykuły i metadane", [
    "article_extraction", "article_chunk_analysis", "topic_grouping", "document_synthesis",
    "author_extraction", "publication_date_extraction",
  ]],
  ["Analizy rozdziałów i dokumentów", [
    "combined_chapter_analysis", "timeline_event_extraction", "time_period_classification",
    "tone_classification", "tone_span_detection", "control_question_selection", "pr_analysis",
    "persuasion_analysis",
  ]],
  ["Tagowanie", ["thematic_tagging", "country_tagging", "place_relevance", "infrastructure_relevance"]],
  ["Encje (NER)", [
    "ner_entity_sense", "ner_entity_sense_decision", "ner_org_ambiguous_word_decision",
    "place_candidate_selection", "ner_person_context_verification", "ner_person_title",
    "ner_common_word_media_verification",
    "ner_org_ambiguous_word_verification",
    "ner_org_bare_head_verification",
    "ner_org_context_verification",
    "ner_org_descriptor_verification",
    "ner_org_person_verification",
    "ner_org_short_name_verification",
    "ner_org_nominative",
    "organization_alias_context_resolution",
    "ner_place_context_verification", "ner_capital_metonymy", "ner_country_abbreviation_verification",
    "ner_institution_country", "ner_generic_geo_head_verification", "ner_state_descriptor_verification",
  ]],
  ["Relacje i źródła informacji", [
    "relation_extraction", "relation_verification", "information_provenance", "source_attribution",
    "source_relationship_analysis",
  ]],
  ["Tematy, feedy i geopolityka", ["feed_item", "document", "event_extraction"]],
];
const UNGROUPED = VARIANTS.filter(value => !NAMED_GROUPS.some(([, items]) => items.includes(value)));
const VARIANT_GROUPS = UNGROUPED.length ? [...NAMED_GROUPS, ["Inne", UNGROUPED] as const] : NAMED_GROUPS;
const CHAPTER_VARIANTS: readonly Variant[] = [
  "timeline_event_extraction", "time_period_classification", "tone_classification", "tone_span_detection",
  "combined_chapter_analysis", "control_question_selection",
];
const TRANSCRIPT_VARIANTS: readonly Variant[] = [
  "chunk_combined_analysis", "chunk_rewrite", "chunk_summary", "chunk_semantic_analysis",
];
const DECISION_VARIANTS: readonly Variant[] = ["ner_entity_sense_decision", "ner_org_ambiguous_word_decision"];
const DOCUMENT_VARIANTS: readonly Variant[] = [
  "address_parse",
  "contact_photo_description",
  "contact_photo_classification",
  "whatsapp_profile_extract",
  "whatsapp_profile_suggestions",
  "organization_description_backfill",
  "organization_type_backfill",
  "recipe_photo_match",
  "footnote_marker_locate",
  "intent_parsing",
  "narrative_trial",
  "bedrock_titan_wrapper",
  "bedrock_image_description",
  "bedrock_image_demo",
  "openrouter_smoke_probe",
  "model_identity_comparison",
  "legacy_rag_question",
  "legacy_rag_context",
  "legacy_rag_direct",
  "document_quality",
  "author_biography_extract",
  "author_biography_merge",
  "entity_description_batch",
  "entity_research_name",
  "entity_research_description",
  "event_description",
  "organization_description",
  "world_event_participants",
  "recipe_ingredients",
  "world_event_web_enrich",
  "world_event_duplicate_check",
  "tool_candidate_detect",
  "tool_tag_suggestion",
  "tool_profile_suggestion",
  "information_provenance", "source_attribution", "source_relationship_analysis",
  "article_chunk_analysis", "topic_grouping", "document_synthesis", "speaker_extraction", "author_extraction",
  "publication_date_extraction", "thematic_tagging", "country_tagging", "place_relevance", "infrastructure_relevance",
  "place_candidate_selection", "organization_alias_context_resolution",
];
const SEGMENTATION_VARIANTS: readonly Variant[] = [
  "transcript_paragraphization", "transcript_chapter_suggestion", "outline_boundaries",
];
const DOCUMENT_SYSTEM_VARIANTS: readonly Variant[] = [
  "address_parse", "contact_photo_description", "contact_photo_classification",
  "whatsapp_profile_extract", "whatsapp_profile_suggestions", "organization_type_backfill",
  "tool_candidate_detect",
  ...DECISION_VARIANTS, "ner_entity_sense", "relation_extraction", "relation_verification",
  ...SEGMENTATION_VARIANTS, "transcript_spellcheck", "transcript_spellcheck_reanalysis", "article_extraction",
  "ner_capital_metonymy",
  "ner_country_abbreviation_verification",
  "ner_institution_country",
  "ner_generic_geo_head_verification",
  "ner_state_descriptor_verification",
  "ner_place_context_verification",
  "ner_person_context_verification",
  "ner_common_word_media_verification",
  "ner_org_ambiguous_word_verification",
  "ner_org_bare_head_verification",
  "ner_org_context_verification",
  "ner_org_descriptor_verification",
  "ner_org_person_verification",
  "ner_org_short_name_verification",
  "ner_org_nominative",
  "ner_person_title",
];
const DAY_OPTIONS = [{ value: 30, label: "30 dni" }, { value: 90, label: "90 dni" }, { value: 365, label: "rok" }, { value: 0, label: "całość" }];
const TIMEOUT_MS = 20_000;
const mono: React.CSSProperties = { fontFamily: "ui-monospace, Menlo, Consolas, monospace", fontSize: ".85rem", width: "100%", boxSizing: "border-box" };

const number = (value: string | number | null | undefined, digits = 3) =>
  value === null || value === undefined ? "—" : Number(value).toLocaleString("pl-PL", { maximumSignificantDigits: digits });

async function request(url: string, init: RequestInit): Promise<Record<string, unknown>> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const response = await fetch(url, { ...init, signal: controller.signal });
    const text = await response.text();
    let data: Record<string, unknown> = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { message: text }; }
    if (!response.ok) throw new Error(String(data.message || data.error || `HTTP ${response.status}`));
    return data;
  } catch (cause) {
    if (controller.signal.aborted) throw new Error("Brak odpowiedzi z API — zmiana NIE została zapisana.");
    if (cause instanceof TypeError) throw new Error("Nie można połączyć się z API — zmiana NIE została zapisana.");
    throw cause;
  } finally { window.clearTimeout(timer); }
}

export default function PromptTemplates() {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [searchParams, setSearchParams] = useSearchParams();
  const variantParam = searchParams.get("variant");
  const variant = VARIANTS.find(value => value === variantParam) ?? "feed_item";
  const task = TASK_OF[variant];
  const isGeopolitics = variant === "event_extraction";
  const isPrAnalysis = variant === "pr_analysis";
  const isPersuasion = variant === "persuasion_analysis";
  const isInstructions = isPrAnalysis || isPersuasion;
  const isSearchQuery = variant === "search_query_parse";
  const isSearchAnswer = variant === "search_answer";
  const isSearchTerms = variant === "search_terms_generation";
  const isCombinedAnalysis = variant === "combined_chapter_analysis";
  const isChapterAnalysis = CHAPTER_VARIANTS.includes(variant);
  const isTranscript = TRANSCRIPT_VARIANTS.includes(variant);
  const isCombinedTranscript = variant === "chunk_combined_analysis";
  const isDecision = DECISION_VARIANTS.includes(variant);
  const documentSystemPrompt = DOCUMENT_SYSTEM_VARIANTS.includes(variant);
  const isDocumentAnalysis = DOCUMENT_VARIANTS.includes(variant) || documentSystemPrompt;
  const syntheticPreview = isSearchQuery || isSearchAnswer || isSearchTerms || isChapterAnalysis || isTranscript || isDocumentAnalysis;
  const hasSystemPrompt = isCombinedTranscript || documentSystemPrompt
    || !(isInstructions || isSearchTerms || isChapterAnalysis || isTranscript || isDocumentAnalysis);
  const requiresSystemPrompt = isSearchQuery || isSearchAnswer || isCombinedTranscript || documentSystemPrompt;
  const documentPreview = isGeopolitics || isInstructions;
  const showComparison = task === "content_group_suggestion";
  const headers = React.useMemo(() => ({ "x-api-key": apiKey || "", "Content-Type": "application/json" }), [apiKey]);

  const [templates, setTemplates] = React.useState<Template[]>([]);
  const [builtin, setBuiltin] = React.useState<Builtin>({});
  const [variables, setVariables] = React.useState<Record<string, string>>({});
  const [selectedId, setSelectedId] = React.useState<number | "builtin">("builtin");
  const [system, setSystem] = React.useState("");
  const [user, setUser] = React.useState("");
  const [note, setNote] = React.useState("");
  const [feedItemId, setFeedItemId] = React.useState(() => searchParams.get("document") ?? "");
  const versionParam = searchParams.get("version");
  const [preview, setPreview] = React.useState<Preview | null>(null);
  const [days, setDays] = React.useState(90);
  const [rows, setRows] = React.useState<ComparisonRow[]>([]);
  const [runsConsidered, setRunsConsidered] = React.useState(0);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  const [message, setMessage] = React.useState("");

  const active = templates.find(item => item.is_active);
  const selected = selectedId === "builtin" ? undefined : templates.find(item => item.id === selectedId);
  const baseline = selected ?? builtin[variant];
  const dirty = !!baseline && ((baseline.system_template ?? "") !== system || baseline.user_template !== user);

  const loadEditor = React.useCallback((source: { system_template: string | null; user_template: string } | undefined, nextNote = "") => {
    setSystem(source?.system_template ?? "");
    setUser(source?.user_template ?? "");
    setNote(nextNote);
    setPreview(null);
  }, []);

  const loadTemplates = React.useCallback(async (selectId?: number) => {
    setError("");
    try {
      const data = await request(`${apiUrl}/prompt_templates?task=${task}&variant=${variant}`, { headers });
      const list = (Array.isArray(data.templates) ? data.templates : []) as Template[];
      setTemplates(list);
      setBuiltin((data.builtin || {}) as Builtin);
      setVariables((data.variables || {}) as Record<string, string>);
      // `?version=<label>` (a link from a stored result) opens that version instead of the active one.
      const wanted = selectId === undefined ? versionParam : null;
      const next = wanted === `${variant}-builtin` ? undefined
        : list.find(item => item.id === selectId) ?? list.find(item => item.label === wanted) ?? list.find(item => item.is_active);
      setSelectedId(next ? next.id : "builtin");
      loadEditor(next ?? (data.builtin as Builtin | undefined)?.[variant]);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Nie udało się pobrać szablonów"); }
  }, [apiUrl, headers, variant, task, loadEditor, versionParam]);

  const loadComparison = React.useCallback(async () => {
    if (!showComparison) { setRows([]); setRunsConsidered(0); return; }
    try {
      const data = await request(`${apiUrl}/prompt_templates/comparison?variant=${variant}&days=${days}`, { headers });
      setRows((Array.isArray(data.rows) ? data.rows : []) as ComparisonRow[]);
      setRunsConsidered(Number(data.runs_considered || 0));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Nie udało się pobrać porównania"); }
  }, [apiUrl, headers, variant, days, showComparison]);

  React.useEffect(() => { void loadTemplates(); }, [loadTemplates]);
  React.useEffect(() => { void loadComparison(); }, [loadComparison]);

  const pick = (value: string) => {
    setMessage(""); setError("");
    if (value === "builtin") { setSelectedId("builtin"); loadEditor(builtin[variant]); return; }
    const found = templates.find(item => item.id === Number(value));
    if (found) { setSelectedId(found.id); loadEditor(found); }
  };

  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true); setError(""); setMessage("");
    try { await action(); } catch (cause) { setError(cause instanceof Error ? cause.message : "Operacja nie powiodła się"); } finally { setBusy(false); }
  };

  const save = (activate: boolean) => run(async () => {
    const data = await request(`${apiUrl}/prompt_templates`, {
      method: "POST", headers, body: JSON.stringify({ task, variant, system_template: hasSystemPrompt ? system || null : null, user_template: user, note, activate }),
    });
    const created = data.template as Template;
    await loadTemplates(created.id);
    setMessage(activate ? `Zapisano ${created.label} i ustawiono jako aktywną — działa od następnego żądania.` : `Zapisano ${created.label} jako szkic (nieaktywny).`);
  });

  const activateSelected = () => selected && run(async () => {
    await request(`${apiUrl}/prompt_templates/${selected.id}/activate`, { method: "POST", headers });
    await loadTemplates(selected.id);
    setMessage(`${selected.label} jest teraz aktywna.`);
  });

  const showPreview = () => run(async () => {
    const id = !syntheticPreview && feedItemId.trim() ? Number(feedItemId) : undefined;
    if (id !== undefined && !Number.isInteger(id)) throw new Error(documentPreview ? "Numer dokumentu musi być liczbą całkowitą" : "Numer wpisu musi być liczbą całkowitą");
    const data = await request(`${apiUrl}/prompt_templates/preview`, {
      method: "POST", headers, body: JSON.stringify({
        task, variant, system_template: hasSystemPrompt ? system || null : null, user_template: user,
        ...(documentPreview ? { document_id: id } : { feed_item_id: id }),
      }),
    });
    setPreview(data as Preview);
  });

  const money = (row: ComparisonRow) => Object.entries(row.cost).map(([currency, cost]) => (
    <div key={currency} title={`Razem ${number(cost.total)} ${currency} z ${cost.runs_with_cost} przebiegów z ceną`}>
      {number(Number(cost.per_run) * 1000)} {currency}
    </div>
  ));
  const perAccepted = (row: ComparisonRow) => Object.entries(row.cost).map(([currency, cost]) => (
    <div key={currency}>{cost.per_accepted ? `${number(cost.per_accepted)} ${currency}` : "—"}</div>
  ));

  return <div style={{ padding: "0 16px 32px", maxWidth: 1100 }}>
    <h1>Prompty LLM</h1>
    <p style={{ color: "#475569" }}>
      Zapis promptu tworzy <strong>nową wersję</strong> (stare zostają, każdy przebieg pamięta wersję i model),
      więc zmiana działa bez wdrażania aplikacji. Dla tematów poniżej porównasz modele i brzmienia; wersję można też wybrać ręcznie w <Link to="/feed-review">Kuracji feedów</Link>.
      Wersja promptu geopolitycznego zapisuje się przy każdym wydarzeniu i propozycji na <Link to="/geopolitics?tab=events">stronie Geopolityka</Link>.
    </p>

    <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", margin: "12px 0" }}>
      <label htmlFor="pt-variant">Prompt</label>
      <select id="pt-variant" value={variant} onChange={event => setSearchParams({ variant: event.target.value })}>
        {VARIANT_GROUPS.map(([group, items]) => (
          <optgroup key={group} label={group}>
            {items.map(key => <option key={key} value={key}>{VARIANT_LABELS[key]}</option>)}
          </optgroup>
        ))}
      </select>
    </div>

    {error && <p role="alert" style={{ color: "#b91c1c" }}>{error}</p>}
    {message && <p role="status" style={{ color: "#166534" }}>{message}</p>}

    <section aria-label="Edytor">
      {isCombinedAnalysis && <p>
        Tego szablonu używa „Uruchom wszystkie analizy”. Edycja osobnych promptów tonu, okresów historycznych
        i wydarzeń na osi czasu nie zmienia analizy łącznej. Gdy wykryto kandydatów na państwa, analiza łączna
        dołącza aktywny prompt geopolityczny. Podgląd pokazuje przykładowy fragment z wbudowanym promptem geopolitycznym.
      </p>}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 8 }}>
        <label htmlFor="pt-version">Wersja do edycji:</label>
        <select id="pt-version" value={selectedId} onChange={event => pick(event.target.value)} disabled={busy}>
          <option value="builtin">Wbudowany tekst z kodu{templates.length === 0 ? " (brak wersji w bazie)" : ""}</option>
          {templates.map(item => <option key={item.id} value={item.id}>{item.label}{item.is_active ? " — aktywna" : ""}{item.note ? ` — ${item.note}` : ""}</option>)}
        </select>
        {active && <small style={{ color: "#64748b" }}>W użyciu: <strong>{active.label}</strong></small>}
        {dirty && <strong style={{ color: "#92400e" }}>● niezapisane zmiany</strong>}
      </div>

      {hasSystemPrompt && <>
        <label htmlFor="pt-system"><strong>{isDecision ? "Instrukcja decyzji" : "Prompt systemowy"}</strong> <small style={{ color: "#64748b" }}>{requiresSystemPrompt ? "(wymagany)" : "(opcjonalny; wysyłany jako osobna wiadomość)"}</small></label>
        <textarea id="pt-system" style={mono} rows={requiresSystemPrompt ? 20 : 3} value={system} onChange={event => setSystem(event.target.value)} />
      </>}

      <label htmlFor="pt-user" style={{ display: "block", marginTop: 8 }}><strong>{isDecision ? "Opisy opcji (JSON)" : variant === "narrative_trial" ? "Instrukcja decyzji" : isInstructions ? "Instrukcje analizy" : "Prompt użytkownika"}</strong></label>
      <textarea id="pt-user" style={mono} rows={isSearchQuery || isSearchAnswer ? 2 : 20} value={user} readOnly={isSearchQuery}
        onChange={event => setUser(event.target.value)} />

      <details style={{ margin: "8px 0", color: "#475569" }}>
        <summary>Składnia szablonu i zmienne</summary>
        <p>Szablon Jinja2 (tryb bezpieczny): <code>{"{{ zmienna }}"}</code>. Nieznana zmienna blokuje zapis.</p>
        <ul>{Object.entries(variables).map(([name, description]) => <li key={name}><code>{`{{ ${name} }}`}</code> — {description}</li>)}</ul>
        {isDecision
          ? <p>Każdy klucz w JSON musi mieć niepusty opis opcji. Klucze są stałe.</p>
          : isSearchQuery
          ? <p>Zapytanie trafia w oryginalnej postaci jako osobna wiadomość użytkownika. Schemat JSON odpowiedzi dołącza aplikacja.</p>
          : isSearchAnswer
          ? <p>W odpowiedzi kod sprawdza listę <code>paragraphs</code> i odsyłacze <code>source_ids</code> do wybranych źródeł.</p>
          : isSearchTerms
          ? <p>Podaj modelowi format listy fraz oddzielonych przecinkami. Aplikacja zapisuje do sześciu fraz.</p>
          : isCombinedAnalysis
          ? <p>Kod sprawdza cztery pola odpowiedzi: <code>tone</code>, <code>periods</code>, <code>events</code> i <code>geopolitics</code>.</p>
          : isChapterAnalysis
          ? <p>Ten prompt działa przy osobnym uruchomieniu analizy. „Uruchom wszystkie analizy” ma własny szablon.</p>
          : isCombinedTranscript
          ? <p>Aplikacja dołącza schemat JSON i sprawdza zgodność korekty z transkrypcją. Po dwóch odrzuconych odpowiedziach używa osobnych promptów korekty i streszczenia.</p>
          : isTranscript
          ? <p>Podgląd korzysta z przykładowego fragmentu transkrypcji.</p>
          : isPersuasion
          ? <p>Tytuł, tekst, kody technik i format odpowiedzi są dołączane automatycznie. Cytaty i zwroty sygnałowe są sprawdzane względem tekstu dokumentu. Z tej samej aktywnej wersji korzysta skill <code>/lenie-persuasion-analysis</code>.</p>
          : isPrAnalysis
          ? <p>Tytuł, tekst, kody technik i format odpowiedzi są dołączane automatycznie. Cytaty są sprawdzane względem tekstu dokumentu.</p>
          : <p>{showComparison && <>Dla modeli bez trybu strukturalnego schemat JSON trafia do <code>schema</code>; dla pozostałych <code>schema</code> jest pusty, a schemat idzie osobno jako <code>response_format</code>. </>}
          {isGeopolitics
            ? <>Kod nadal wymaga od modelu tablicy JSON z kluczami <code>title</code>, <code>date</code>, <code>quote</code>, <code>participants</code>, <code>relation</code> — nie usuwaj ich z instrukcji. Cytat jest sprawdzany względem tekstu dokumentu.</>
            : <>Kod nadal wymaga od modelu kluczy <code>suggestions</code>, <code>no_match</code>{variant === "feed_item" ? " i new_topics" : ""} — nie usuwaj ich z instrukcji.</>}</p>}
      </details>

      <label htmlFor="pt-note">Notatka do wersji <small style={{ color: "#64748b" }}>(po co ta zmiana, np. „krótszy, bez przykładów”)</small></label>
      <input id="pt-note" style={{ ...mono, fontFamily: "inherit" }} maxLength={300} value={note} onChange={event => setNote(event.target.value)} />

      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 10 }}>
        <button type="button" disabled={busy || !user.trim()} onClick={() => void save(true)}>Zapisz jako nową wersję i aktywuj</button>
        <button type="button" disabled={busy || !user.trim()} onClick={() => void save(false)}>Zapisz jako szkic (bez aktywacji)</button>
        {selected && !selected.is_active && <button type="button" disabled={busy || dirty} onClick={() => void activateSelected()}>Aktywuj {selected.label}</button>}
        <button type="button" disabled={busy || !builtin[variant]} onClick={() => { setSelectedId("builtin"); loadEditor(builtin[variant]); }}>Wczytaj tekst wbudowany</button>
      </div>

      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 10 }}>
        <button type="button" disabled={busy || !user.trim()} onClick={() => void showPreview()}>Podgląd (bez wywołania modelu)</button>
        {variant !== "document" && !syntheticPreview && <>
          <label htmlFor="pt-feed-item">{documentPreview ? "na dokumencie nr" : "na wpisie nr"}</label>
          <input id="pt-feed-item" inputMode="numeric" size={8} placeholder={documentPreview ? "np. 11205" : "np. 12382"} value={feedItemId} onChange={event => setFeedItemId(event.target.value)} />
        </>}
      </div>
      {preview && (isDecision || variant === "narrative_trial") && <div aria-label="Podgląd">
        <h3>Przykładowe żądanie decyzji</h3>
        <pre style={{ ...mono, whiteSpace: "pre-wrap", background: "#f1f5f9", padding: 8 }}>
          {JSON.stringify({ state: preview.state, questions: preview.questions }, null, 2)}
        </pre>
      </div>}
      {preview && !isDecision && variant !== "narrative_trial" && <div aria-label="Podgląd">
        {preview.attachment && <p>Załącznik ({preview.attachment.role}): {preview.attachment.media_types.join(", ")}</p>}
        {preview.system && <><h3>System</h3><pre style={{ ...mono, whiteSpace: "pre-wrap", background: "#f1f5f9", padding: 8 }}>{preview.system}</pre></>}
        <h3>Użytkownik{preview.feed_item_id ? ` (wpis ${preview.feed_item_id})` : preview.document_id ? ` (dokument ${preview.document_id})` : isSearchQuery ? " (przykładowe zapytanie)" : " (przykładowy materiał)"}</h3>
        <pre style={{ ...mono, whiteSpace: "pre-wrap", background: "#f1f5f9", padding: 8 }}>{preview.user}</pre>
      </div>}
    </section>

    {isGeopolitics && <p style={{ color: "#475569", marginTop: 24 }}>Porównania modeli i wersji dla tego promptu jeszcze nie ma. Zobacz, co dała dana wersja, na liście wydarzeń i propozycji (pole „prompt”), a koszt w <Link to="/llm-costs">kosztach LLM</Link> (operacja <code>geopolitics_event_extraction</code>).</p>}
    {isPrAnalysis && <p><Link to="/pr-analyses">Wyniki analiz działań PR</Link> · <Link to="/llm-costs">Koszty według wersji promptu</Link></p>}
    {isPersuasion && <p><Link to="/text-analyses">Wyniki i brakujące analizy</Link> · <Link to="/llm-costs">Koszty według wersji promptu</Link></p>}
    {showComparison && <section aria-label="Porównanie" style={{ marginTop: 32 }}>
      <h2>Porównanie modeli i wersji promptu</h2>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <label htmlFor="pt-days">Okres:</label>
        <select id="pt-days" value={days} onChange={event => setDays(Number(event.target.value))}>
          {DAY_OPTIONS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
        <small style={{ color: "#64748b" }}>Zakończone przebiegi: {runsConsidered}. „Zaakceptowane” liczy decyzje człowieka, więc porównuj próby o podobnej liczbie wpisów.</small>
      </div>
      {rows.length === 0 ? <p>Brak zakończonych przebiegów w tym okresie.</p> : <div style={{ overflowX: "auto" }}>
        <table style={{ borderCollapse: "collapse", width: "100%", marginTop: 8 }}>
          <thead><tr style={{ textAlign: "left", borderBottom: "2px solid #cbd5e1" }}>
            <th>Prompt</th><th>Model</th><th>Przebiegi</th><th>Tokeny (wej./wyj.)</th><th>Czas</th>
            <th title="Średni koszt przeliczony na 1000 przebiegów (tylko przebiegi z ceną)">Koszt / 1000</th>
            <th>Zaakc. / odrzuc.</th><th>% zaakc.</th><th title="Koszt podzielony przez liczbę zaakceptowanych podpowiedzi">Koszt / zaakc.</th><th>Brak dopasowania</th>
          </tr></thead>
          <tbody>{rows.map(row => <tr key={`${row.model}|${row.prompt_version}`} style={{ borderBottom: "1px solid #e2e8f0", verticalAlign: "top" }}>
            <td>{row.prompt_version}</td>
            <td>{row.model.replace(/^openrouter\//, "")}</td>
            <td>{row.runs}</td>
            <td>{number(row.avg_prompt_tokens, 4)} / {number(row.avg_completion_tokens, 4)}</td>
            <td>{row.avg_latency_ms === null ? "—" : `${number(row.avg_latency_ms / 1000, 2)} s`}</td>
            <td>{Object.keys(row.cost).length ? money(row) : "brak ceny"}</td>
            <td>{row.accepted} / {row.dismissed}{row.pending ? <small style={{ color: "#64748b" }}> (+{row.pending} czeka)</small> : null}</td>
            <td>{row.accept_rate === null ? "—" : `${Math.round(row.accept_rate * 100)}%`}</td>
            <td>{Object.keys(row.cost).length ? perAccepted(row) : "—"}</td>
            <td>{row.no_match_runs} / {row.runs}</td>
          </tr>)}</tbody>
        </table>
      </div>}
    </section>}
  </div>;
}
