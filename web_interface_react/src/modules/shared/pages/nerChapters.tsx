import ElementMenu, { useElementMenu } from "../components/ElementMenu/elementMenu";
import { countrySearchActions } from "../utils/countryActions";
import React from "react";
import styles from "./nerChapters.module.css";
import axios from "axios";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import EntitiesPanel, { type EntitiesByType, type EntityItem } from "../components/EntitiesPanel/entitiesPanel";
import ChannelBadge from "../components/ChannelBadge";
import AnalysisProgressBar from "../components/AnalysisProgressBar/analysisProgressBar";
import { ANALYSIS_CHANGED_EVENT, hasAnalysisBar } from "../utils/analysisProgress";
import { ANALYSES, AnalysisOutcome, DocumentAnalysisButtons, DocumentAnalysisStatus, useChapterAnalyses, type AnalysisKind } from "../components/ChapterAnalyses/chapterAnalyses";
import AutomaticDocumentProcessing, {
  supportsAutomaticProcessing, useDocumentProcessing,
} from "../components/AutomaticDocumentProcessing";
import { FinishChapterAnalyses, useFinishChapterAnalyses } from "../components/ChapterAnalyses/finishChapterAnalyses";
import ChapterDescriptionsPanel, { ChapterDescriptionsButton } from "../components/ChapterDescriptionsPanel/chapterDescriptionsPanel";
import ChapterEventsPanel, { ChapterEventsDetectButton, type DatedEventMark } from "../components/ChapterEventsPanel/chapterEventsPanel";
import ChapterRegionDictionary from "../components/ChapterRegionDictionary/chapterRegionDictionary";
import ChapterTitleEditor from "../components/ChapterTitleEditor/chapterTitleEditor";
import TimePeriodsPanel from "../components/TimePeriodsPanel/timePeriodsPanel";
import OfficesPanel, { useOffices, officeActions, officeError, officeTitle, OfficeError } from "../components/OfficesPanel/officesPanel";
import TonePanel from "../components/TonePanel/tonePanel";
import ToneSpansPanel, { useToneSpans } from "../components/ToneSpansPanel/toneSpansPanel";
import PrAnalysisPanel from "../components/PrAnalysisPanel/prAnalysisPanel";
import { type GlossaryInfo, glossaryHint, glossarySwaps, GLOSSARY_UNDERLINE } from "../utils/channelGlossary";
import type { RegionDictionaryInfo } from "../utils/regionDictionary";
import SelectionEntityMenu, { selectedFragment } from "../components/SelectionEntityMenu/selectionEntityMenu";
import DebugDataDialog from "../components/DebugDataDialog/debugDataDialog";
import { copyText } from "../utils/copyText";
import { buildDebugData, type DebugData, type ElementAction } from "../utils/debugData";
import EventDescriptionDialog from "../components/EventDescriptionDialog/eventDescriptionDialog";
import EventRegistryDialog from "../components/EventRegistryDialog/eventRegistryDialog";
import ConceptRegistryDialog from "../components/ConceptRegistryDialog/conceptRegistryDialog";
import RequestErrorDetails from "../components/RequestErrorDetails/requestErrorDetails";
import { describeRequestError, type RequestErrorInfo } from "../utils/requestError";
import {
  entityDescription, placeWithCountry, KIND_COLORS, SOFT_COUNTRY_STYLE, type CountryAdjective, KIND_LABELS, officePersonEntries, sentenceIndexesForQuote, splitByEntities, type HighlightEntry, type HighlightKind,
} from "../utils/entityHighlight";
import { ordinaryPlaceCount } from "../utils/placeKinds";
import { anonymousSourcePhrases } from "../utils/anonymousSources";

type ChapterType = "TEMAT" | "REKLAMA" | "SZUM" | "ZRODLA";
// Events (eventName), products/systems (productName) and concepts (conceptName) are added by hand from selected
// text; the shared panel does not draw them.
type ChapterEntities = Partial<EntitiesByType> & {
  eventName?: EntityItem[]; productName?: EntityItem[]; conceptName?: EntityItem[];
};

import { layoutSentence, splitBold, startsWithBullet } from "../utils/sentenceMarkdown";

interface Sentence { index: number; text: string; paragraph_start?: boolean }
interface Section {
  position: number;
  title: string;
  type?: ChapterType;
  is_preamble?: boolean;
  sentence_count: number;
  sentences?: Sentence[];
}
// A named group of states found in the chapter text ("państwa bałtyckie") with its member countries.
interface CountryGroup { name: string; members: string[]; variants: string[]; count: number }
interface EntityResponse {
  sections: { position: number; type: ChapterType; entities: ChapterEntities; country_groups?: CountryGroup[];
    country_adjectives?: CountryAdjective[] }[];
  has_entities: boolean;
}

const TYPE_LABELS: Record<ChapterType, string> = { TEMAT: "Treść", REKLAMA: "Reklama", SZUM: "Szum", ZRODLA: "Źródła" };
const KINDS: HighlightKind[] = ["persName", "place", "orgName", "country", "event", "product", "concept", "ethnicGroup", "office", "dated_event", "anonymous"];

const isShown = (item: EntityItem) => !item.is_country && item.place_verification_status !== "rejected";
const itemName = (item: EntityItem) => item.canonical_name ?? item.text;

// Entities of one chapter reduced to the kinds the reviewer wants to see (and, when a search
// text is set, to the entities whose name or a surface form contains it).
function filterEntities(entities: ChapterEntities | undefined, kinds: Set<HighlightKind>, query: string): ChapterEntities {
  const needle = query.trim().toLowerCase();
  const keep = (item: EntityItem) => isShown(item) && (!needle || [item.text, itemName(item), ...(item.variants ?? [])]
    .some((value) => value.toLowerCase().includes(needle)));
  return {
    persName: kinds.has("persName") ? (entities?.persName ?? []).filter(keep) : [],
    orgName: kinds.has("orgName") ? (entities?.orgName ?? []).filter(keep) : [],
    geogName: kinds.has("place") ? (entities?.geogName ?? []).filter(keep) : [],
    placeName: kinds.has("place") ? (entities?.placeName ?? []).filter(keep) : [],
    facility: kinds.has("place") ? (entities?.facility ?? []).filter((item) => item.place_kind && keep(item)) : [],
    eventName: kinds.has("event") ? (entities?.eventName ?? []).filter(keep) : [],
    productName: kinds.has("product") ? (entities?.productName ?? []).filter(keep) : [],
    conceptName: kinds.has("concept") ? (entities?.conceptName ?? []).filter(keep) : [],
    ethnicGroup: kinds.has("ethnicGroup") ? (entities?.ethnicGroup ?? []).filter(keep) : [],
  };
}

function highlightEntries(entities: ChapterEntities): HighlightEntry[] {
  const entry = (kind: HighlightKind) => (item: EntityItem): HighlightEntry => {
    const hint = entityDescription(item);
    const shownLabel = kind === "place" ? placeWithCountry(itemName(item), item) : itemName(item);
    return {
      ...(shownLabel !== itemName(item) ? { shownLabel } : {}),
      kind, label: itemName(item), variants: item.chapter_variants?.length ? item.chapter_variants : [item.text],
      ...(hint ? { hint } : {}),
    };
  };
  return [
    ...(entities.persName ?? []).map(entry("persName")),
    ...(entities.orgName ?? []).map(entry("orgName")),
    ...(entities.facility ?? []).map(entry("place")),
    ...(entities.geogName ?? []).map(entry("place")),
    ...(entities.placeName ?? []).map(entry("place")),
    ...(entities.eventName ?? []).map(entry("event")),
    ...(entities.productName ?? []).map(entry("product")),
    ...(entities.conceptName ?? []).map(entry("concept")),
    ...(entities.ethnicGroup ?? []).map(entry("ethnicGroup")),
  ];
}

// The highlighted entity goes first so that it wins the match; it keeps the tooltip of its regular entry.
function withFocus(
  focus: { kind: HighlightKind; label: string; variants: string[] } | null, entries: HighlightEntry[],
): HighlightEntry[] {
  if (!focus) return entries;
  const { hint, shownLabel } = entries.find((entry) => entry.kind === focus.kind && entry.label === focus.label) ?? {};
  return [{ kind: focus.kind, label: focus.label, variants: focus.variants, ...(hint ? { hint } : {}),
    ...(shownLabel ? { shownLabel } : {}) }, ...entries];
}

// Country mentions stay out of the chip lists (they belong to the kraj-* pipeline) but the
// reviewer still needs to see which state a chapter is about, so they are shown separately.
function countryItems(entities: ChapterEntities | undefined): EntityItem[] {
  return [...(entities?.geogName ?? []), ...(entities?.placeName ?? []), ...(entities?.orgName ?? [])]
    .filter((item) => item.is_country && item.place_verification_status !== "rejected");
}

const chapterCountries = (entities: ChapterEntities | undefined): string[] => [...new Set(countryItems(entities).map(itemName))];

// Countries matching the search text, highlighted in the sentences like the other kinds.
function highlightCountries(entities: ChapterEntities | undefined, kinds: Set<HighlightKind>, query: string): HighlightEntry[] {
  if (!kinds.has("country")) return [];
  const needle = query.trim().toLowerCase();
  return countryItems(entities)
    .filter((item) => !needle || [item.text, itemName(item), ...(item.variants ?? [])].some((value) => value.toLowerCase().includes(needle)))
    .map((item) => ({ kind: "country" as const, label: itemName(item), variants: item.chapter_variants?.length ? item.chapter_variants : [item.text] }));
}

// Groups of states matching the search text (name, member or surface form), highlighted like countries.
function visibleGroups(groups: CountryGroup[] | undefined, kinds: Set<HighlightKind>, query: string): CountryGroup[] {
  if (!kinds.has("country")) return [];
  const needle = query.trim().toLowerCase();
  return (groups ?? []).filter((group) => !needle
    || [group.name, ...group.members, ...group.variants].some((value) => value.toLowerCase().includes(needle)));
}

const groupHighlights = (groups: CountryGroup[]): HighlightEntry[] => groups.map((group) => ({
  kind: "country" as const, label: group.name, variants: group.variants, hint: `Obejmuje: ${group.members.join(", ")}`,
}));

// Countries named by an adjective ("rosyjskich"): marked weaker than a name of the country.
function visibleAdjectives(items: CountryAdjective[] | undefined, kinds: Set<HighlightKind>, query: string): CountryAdjective[] {
  if (!kinds.has("country")) return [];
  const needle = query.trim().toLowerCase();
  return (items ?? []).filter((item) => !needle
    || [item.name, ...item.variants].some((value) => value.toLowerCase().includes(needle)));
}

const adjectiveHighlights = (items: CountryAdjective[]): HighlightEntry[] => items.map((item) => ({
  kind: "country" as const, label: item.name, variants: item.variants, hint: "przymiotnik", soft: true,
}));

const entityCount = (entities: ChapterEntities) =>
  (entities.persName?.length ?? 0) + (entities.orgName?.length ?? 0)
  + [...(entities.geogName ?? []), ...(entities.placeName ?? [])]
    .filter((item) => ordinaryPlaceCount(item) > 0 || !item.base_mentions?.length).length
  + (entities.facility?.length ?? 0) + (entities.eventName?.length ?? 0)
  + (entities.productName?.length ?? 0) + (entities.conceptName?.length ?? 0) + (entities.ethnicGroup?.length ?? 0);

const allItems = (entities: ChapterEntities | undefined): EntityItem[] =>
  [entities?.persName, entities?.orgName, entities?.geogName, entities?.placeName, entities?.eventName,
    entities?.productName, entities?.conceptName, entities?.ethnicGroup].flatMap((items) => items ?? []);

// Entities that appear in the given chapter and in no other content (TEMAT) chapter: once the
// chapter is marked as noise these have no mention left in the text NER is run on.
function entitiesOnlyIn(data: EntityResponse | null, position: number): EntityItem[] {
  if (!data) return [];
  const elsewhere = new Set(data.sections
    .filter((section) => section.position !== position && section.type === "TEMAT")
    .flatMap((section) => allItems(section.entities).map((item) => item.id)));
  const own = data.sections.find((section) => section.position === position);
  return allItems(own?.entities).filter((item) => item.id !== undefined && !elsewhere.has(item.id));
}

const chapterTitle = (section: Section) => (section.is_preamble || section.position === 0
  ? "Wstęp (przed pierwszym rozdziałem)"
  : `#${section.position} ${section.title}`);


// Occurrences of a glossary phrase in a chapter's sentences, counted with the same matcher that draws the
// highlight (whole tokens, case-insensitive). The stored text is never changed (the repair is applied to a copy
// before NER), so the original wording is still there to find.
const countPhrase = (sentences: { text: string }[] | undefined, phrase: string) =>
  (sentences ?? []).reduce((sum, sentence) => sum + splitByEntities(sentence.text, [{ kind: "glossary", label: phrase, variants: [phrase] }])
    .filter((segment) => segment.kind).length, 0);

// Same look as the other per-chapter blocks (bold label + indented list with a coloured left rule, as in
// "Wydarzenia z datą w rozdziale"). One phrase per line, each with a button that marks it in the text; the active
// phrase is also kept in the page address (`?glossary=`) so the highlighted view can be copied and shown.
const ChapterGlossary = ({ glossary, section, active, onHighlight, showOriginal, onShowOriginal }: {
  glossary: GlossaryInfo; section: Section; active: string | null; onHighlight: (phrase: string | null) => void;
  showOriginal: boolean; onShowOriginal: (value: boolean) => void;
}) => {
  if (!glossary.author) return null;
  const used = glossary.applications
    .map((app) => ({ app, found: countPhrase(section.sentences, app.original_text) }))
    .filter((row) => row.found > 0);
  return (
    <div role="note" aria-label="Słownik kanału" style={{ marginTop: 6 }}>
      <strong>Słownik kanału „{glossary.author}” — w tym rozdziale użyto{used.length > 0 ? ` (${used.length})` : ""}:</strong>
      <div style={{ marginTop: 6, paddingLeft: 8, borderLeft: "3px solid #bae6fd" }}>
        {glossary.entries.length === 0
          ? <small style={{ color: "#64748b" }}>Słownik kanału jest pusty — poprawki transkrypcji nie obowiązują.</small>
          : used.length === 0
            ? <small style={{ color: "#64748b" }}>Żadne wyrażenie ze słownika nie wymagało poprawki w tym rozdziale.</small>
            : <ul style={{ margin: "6px 0", paddingLeft: 18 }}>
                {used.map(({ app, found }) => (
                  <li key={app.original_text} style={{ marginBottom: 4 }}>
                    <span style={active === app.original_text ? { background: KIND_COLORS.glossary, padding: "0 2px", borderRadius: 3 } : undefined}>
                      {app.original_text}
                    </span> → <strong>{app.replacement_text}</strong> ×{found}{" "}
                    <button type="button" aria-pressed={active === app.original_text}
                      title="Podświetl to wyrażenie w tekście (adres strony zapamięta wybór)"
                      onClick={() => onHighlight(active === app.original_text ? null : app.original_text)}>
                      🔎 {active === app.original_text ? "Wyczyść" : "Podświetl"}
                    </button>
                  </li>
                ))}
              </ul>}
        <label style={{ display: "block", marginTop: 4 }}>
          <input type="checkbox" checked={showOriginal} onChange={(event) => onShowOriginal(event.target.checked)} />
          {" "}Pokaż oryginalny tekst (bez podmiany ze słownika)
        </label>
        {glossary.entries.length > 0 && (
          <details style={{ marginTop: 2, fontSize: "0.9em" }}>
            <summary>Nazwy w słowniku ({glossary.entries.length})</summary>
            {glossary.entries.map((entry) => entry.canonical_name).join(", ")}
          </details>
        )}
        <small>
          Przed rozpoznawaniem encji kopia transkrypcji jest poprawiana (zapisany tekst się nie zmienia).{" "}
          <Link to={`/ner-glossary?author=${encodeURIComponent(glossary.author)}`}>Słownik kanału →</Link>
        </small>
      </div>
    </div>
  );
};

const NerChapters = () => {
  const { id, chapter } = useParams();
  const navigate = useNavigate();
  const position = chapter === undefined ? undefined : (/^\d+$/.test(chapter) ? Number(chapter) : NaN);
  const chapterMode = chapter !== undefined;
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [sections, setSections] = React.useState<Section[]>([]);
  const [entityData, setEntityData] = React.useState<EntityResponse | null>(null);
  const [entityError, setEntityError] = React.useState(false);
  const [loadError, setLoadError] = React.useState("");
  // Without plain text there is nothing to show per chapter; the panel then lists the whole document's entities.
  const [noText, setNoText] = React.useState(false);
  const [doc, setDoc] = React.useState<{
    title?: string; document_type?: string; byline?: string; is_private?: boolean; loadedFor?: string;
  } | null>(null);
  const [version, setVersion] = React.useState(0);
  const [kinds, setKinds] = React.useState<Set<HighlightKind>>(new Set(KINDS));
  const [onlyWithEntities, setOnlyWithEntities] = React.useState(false);
  const [query, setQuery] = React.useState("");
  // Used only on phones, where both blocks start folded (nerChapters.module.css).
  const [chapterListOpen, setChapterListOpen] = React.useState(false);
  const [filtersOpen, setFiltersOpen] = React.useState(false);
  const [sectionsVersion, setSectionsVersion] = React.useState(0);
  const [merging, setMerging] = React.useState(false);
  const [mergeError, setMergeError] = React.useState("");
  // Position of the chapter the model is paragraphizing right now, and the outcome of the last try.
  // "all" = the whole document is being split. Seconds elapsed feed the progress banner, so a long model run
  // visibly keeps going instead of looking frozen.
  const [paragraphizing, setParagraphizing] = React.useState<number | "all" | null>(null);
  const [paragraphSeconds, setParagraphSeconds] = React.useState(0);
  React.useEffect(() => {
    if (paragraphizing === null) return undefined;
    setParagraphSeconds(0);
    const timer = window.setInterval(() => setParagraphSeconds((current) => current + 1), 1000);
    return () => window.clearInterval(timer);
  }, [paragraphizing]);
  const [paragraphError, setParagraphError] = React.useState<RequestErrorInfo | null>(null);
  const [paragraphNote, setParagraphNote] = React.useState("");
  const headers = React.useMemo(() => ({ "x-api-key": apiKey ?? "" }), [apiKey]);
  const base = `${apiUrl}/document/${id}`;

  React.useEffect(() => {
    if (!id) return;
    let cancelled = false;
    setLoadError("");
    setNoText(false);
    axios.get<{ sections: Section[] }>(`${base}/chapter_sections`, { headers, params: chapterMode ? { position } : { with_sentences: 1 } })
      .then((response) => { if (!cancelled) setSections(response.data.sections); })
      .catch((error) => {
        if (cancelled) return;
        const message = axios.isAxiosError(error) ? error.response?.data?.message : "";
        if (message === "Document has no transcript text") setNoText(true);
        else setLoadError("Nie udało się pobrać rozdziałów dokumentu.");
      });
    return () => { cancelled = true; };
  }, [id, base, headers, sectionsVersion, chapterMode, position]);

  React.useEffect(() => {
    if (!id) return;
    let cancelled = false;
    axios.get(`${apiUrl}/website_get`, { headers, params: { id } })
      .then((response) => { if (!cancelled) setDoc({ ...response.data, loadedFor: id }); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [id, apiUrl, headers]);

  // The channel's name glossary (speech-to-text repairs applied before NER) and what it changed here.
  const [glossary, setGlossary] = React.useState<GlossaryInfo | null>(null);
  // The text shows the glossary name instead of the author's wording; this switch brings the original back.
  const [showOriginal, setShowOriginal] = React.useState(false);
  const glossaryHighlights = React.useMemo(() => {
    if (!glossary || showOriginal) return { entries: [] as HighlightEntry[], hints: new Map<string, { canonical: string; hint: string }>() };
    const hints = new Map<string, { canonical: string; hint: string }>();
    const entries = glossarySwaps(glossary).map((swap) => {
      const hint = glossaryHint(glossary, swap, doc?.document_type);
      hints.set(swap.original.toLowerCase(), { canonical: swap.canonical, hint });
      return { kind: "glossary" as const, label: swap.canonical, variants: [swap.original], hint, substitute: swap.canonical };
    });
    return { entries, hints };
  }, [glossary, showOriginal, doc?.document_type]);
  React.useEffect(() => {
    if (!id) return;
    let cancelled = false;
    axios.get<GlossaryInfo>(`${apiUrl}/ner_channel_glossary/applications`, { headers, params: { document_id: id } })
      .then((response) => { if (!cancelled) setGlossary(response.data); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [id, apiUrl, headers, chapterMode ? 0 : version]);

  // The region dictionary (stored correction rules of the document's countries) and what it changed in the text.
  const [regionInfo, setRegionInfo] = React.useState<RegionDictionaryInfo | null>(null);
  // Bumped only after the dictionary rewrote the text — entity edits must not refetch it.
  const [regionVersion, setRegionVersion] = React.useState(0);
  React.useEffect(() => {
    if (!id) return;
    let cancelled = false;
    axios.get<RegionDictionaryInfo>(`${apiUrl}/document/${id}/transcript_corrections`, { headers })
      .then((response) => {
        if (cancelled) return;
        const data = (response.data ?? {}) as Partial<RegionDictionaryInfo>;
        setRegionInfo({
          author: data.author ?? null, applications: data.applications ?? [],
          dictionaries: data.dictionaries ?? [], pending_changes: data.pending_changes ?? 0,
        });
      })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [id, apiUrl, headers, regionVersion]);

  const refreshChapters = async (preferredPosition: number) => {
    if (chapterMode) {
      const response = await axios.get<{ sections: Section[] }>(`${base}/chapter_sections`, { headers });
      const available = response.data.sections;
      setSections(available);
      const target = available.find((section) => section.position === preferredPosition)
        ?? available[available.length - 1];
      if (target && target.position !== position) {
        navigate(`/ner/${id}/${target.position}`, { replace: true });
        return;
      }
    }
    setSectionsVersion((current) => current + 1);
    setVersion((current) => current + 1);
  };

  // Same endpoint and guards as the editor's chapter panel: the text is rewritten, so the
  // chapter list and the per-chapter entities are refetched afterwards.
  const mergeChapter = async (position: number, label: string) => {
    if (merging || analysing || !window.confirm(`Scalić ${label}? Numery kolejnych rozdziałów zmienią się.`)) return;
    setMerging(true);
    setMergeError("");
    try {
      await axios.post(`${base}/merge_chapter`, { position }, { headers });
      await refreshChapters(position - 1);
    } catch (error) {
      const status = axios.isAxiosError(error) ? error.response?.status : undefined;
      setMergeError(status === 409
        ? "Nie można scalić: dokument ma embeddingi (otwórz go ponownie do edycji) albo trwa jego analiza."
        : "Nie udało się scalić rozdziałów.");
    } finally {
      setMerging(false);
    }
  };

  // The same model-guided paragraph split as the YouTube editor, limited to one chapter: the model only
  // chooses sentence boundaries, the text is never rephrased. Entities stay as they are (only whitespace
  // is added), so the chapter list is refetched but the entities are not rebuilt.
  const paragraphizeChapter = async (target: number) => {
    if (paragraphizing !== null || detectionBusy || !window.confirm(
      "Podzielić ten rozdział na akapity tematyczne przy użyciu Bielika? Tekst nie będzie parafrazowany.",
    )) return;
    setParagraphizing(target);
    setParagraphError(null);
    setParagraphNote("");
    const startedAt = Date.now();
    try {
      const response = await axios.post<{ paragraph_count: number; model_calls: number }>(
        `${base}/paragraphize_transcript`, { position: target }, { headers, timeout: 240000 },
      );
      setSectionsVersion((current) => current + 1);
      setParagraphNote(`Rozdział ${target}: ${response.data.paragraph_count} akapitów (${response.data.model_calls} wywołań Bielika).`);
    } catch (error) {
      setParagraphError(describeRequestError(error, `Podział rozdziału ${target} na akapity`, {
        startedAt, context: { dokument: id, rozdział: target },
      }));
    } finally {
      setParagraphizing(null);
    }
  };

  // The same split for the WHOLE transcript (no `position`): the model walks through every chapter, one call per
  // window of sentences, so it can take minutes. The banner and the disabled buttons show that work is going on.
  const paragraphizeAll = async () => {
    if (paragraphizing !== null || detectionBusy || !window.confirm(
      "Podzielić cały tekst na akapity tematyczne przy użyciu Bielika? To może potrwać kilka minut. Tekst nie będzie parafrazowany.",
    )) return;
    setParagraphizing("all");
    setParagraphError(null);
    setParagraphNote("");
    const startedAt = Date.now();
    try {
      const response = await axios.post<{
        paragraph_count: number; model_calls: number; chapter_count: number; skipped_chapters?: number;
      }>(`${base}/paragraphize_transcript`, {}, { headers, timeout: 900000 });
      setSectionsVersion((current) => current + 1);
      const skipped = response.data.skipped_chapters ?? 0;
      setParagraphNote(
        `Cały tekst: ${response.data.paragraph_count} akapitów w ${response.data.chapter_count} rozdziałach (${response.data.model_calls} wywołań Bielika)`
        + (skipped > 0 ? `; pominięto ${skipped} rozdz. typu reklama, szum lub źródła.` : "."),
      );
    } catch (error) {
      setParagraphError(describeRequestError(error, "Podział całego tekstu na akapity", {
        startedAt, context: { dokument: id },
      }));
    } finally {
      setParagraphizing(null);
    }
  };

  // Undoes "Oznacz jako szum" / "Oznacz jako reklamę": the chapter becomes content again (same endpoint, type TEMAT).
  // The entities that were removed together with the marking are NOT brought back (they lived only in this chapter),
  // so the confirmation says so and points to the detection button.
  const restoreChapter = async (position: number, label: string) => {
    if (merging || analysing) return;
    if (!window.confirm(
      `Przywrócić ${label} jako treść? Encje usunięte przy oznaczaniu nie wrócą same — po przywróceniu uruchom „Wykryj osoby, miejsca i obiekty”.`,
    )) return;
    setMerging(true);
    setMergeError("");
    try {
      await axios.post(`${base}/chapter_type`, { position, type: "TEMAT" }, { headers });
    } catch (error) {
      const status = axios.isAxiosError(error) ? error.response?.status : undefined;
      setMergeError(status === 409
        ? "Nie można zmienić typu: dokument ma embeddingi (otwórz go ponownie do edycji) albo trwa jego analiza."
        : "Nie udało się przywrócić rozdziału jako treści.");
      setMerging(false);
      return;
    }
    try {
      await refreshChapters(position);
    } catch {
      setMergeError("Nie udało się odświeżyć rozdziałów.");
    } finally {
      setMerging(false);
    }
  };

  // Marks a content chapter as noise or as an advertisement (same endpoint as the editor's type select) and
  // then drops the entities that were mentioned only there; entities shared with other chapters stay.
  const markChapterAs = async (position: number, label: string, newType: "SZUM" | "REKLAMA") => {
    if (merging || analysing) return;
    const asWhat = newType === "REKLAMA" ? "reklamę" : "szum";
    let fullData = entityData;
    if (chapterMode) {
      setMerging(true);
      try {
        fullData = (await axios.get<EntityResponse>(`${base}/chapter_entities`, { headers })).data;
      } catch {
        setMergeError(`Nie udało się pobrać encji do oznaczenia rozdziału jako ${asWhat}.`);
        return;
      } finally {
        setMerging(false);
      }
    }
    const doomed = entitiesOnlyIn(fullData, position);
    if (!window.confirm(`Oznaczyć ${label} jako ${asWhat} i usunąć ${doomed.length} encji występujących tylko w nim?`)) return;
    setMerging(true);
    setMergeError("");
    try {
      await axios.post(`${base}/chapter_type`, { position, type: newType }, { headers });
    } catch (error) {
      const status = axios.isAxiosError(error) ? error.response?.status : undefined;
      setMergeError(status === 409
        ? "Nie można zmienić typu: dokument ma embeddingi (otwórz go ponownie do edycji) albo trwa jego analiza."
        : `Nie udało się oznaczyć rozdziału jako ${asWhat}.`);
      setMerging(false);
      return;
    }
    let failed = 0;
    for (const item of doomed) {
      try {
        await axios.delete(`${apiUrl}/website_entities/${item.id}`, {
          headers, data: { decision: "deleted", reason_code: "irrelevant" },
        });
      } catch {
        failed += 1;
      }
    }
    if (failed > 0) setMergeError(`Rozdział oznaczono jako ${asWhat}, ale nie udało się usunąć ${failed} z ${doomed.length} encji.`);
    try {
      await refreshChapters(position);
    } catch {
      setMergeError("Nie udało się odświeżyć rozdziałów.");
    } finally {
      setMerging(false);
    }
  };

  // Skipped (ad/noise/source) chapters keep their text folded away until asked for.
  const [shownSkipped, setShownSkipped] = React.useState<Set<number>>(new Set());
  const toggleSkipped = (target: number) => setShownSkipped((current) => {
    const next = new Set(current);
    if (next.has(target)) next.delete(target); else next.add(target);
    return next;
  });
  const [titleNote, setTitleNote] = React.useState("");
  const chapterRenamed = (chapterListUpdated: boolean) => {
    setTitleNote(chapterListUpdated ? "" : "Tytuł rozdziału zapisany. „Chapter list” (lista rozdziałów filmu ze znacznikami czasu) zostaje bez zmian, bo nie ma w niej jednego wpisu dla tego rozdziału.");
    setSectionsVersion((current) => current + 1);
  };

  React.useEffect(() => {
    setShownSkipped(new Set());
    setTitleNote("");
  }, [id]);

  React.useEffect(() => {
    setEntityData(null);
    setEntityError(false);
    setEntityFocus(null); // a `?glossary=` highlight stays in the address across chapters
    setMentionMenu(null);
    setSelectionMenu(null);
    setDebugData(null);
    setDescribing(null);
  }, [id, chapter]);

  // Entities are refetched whenever the panel reports a change (detect, rename, delete,
  // merge, exclude) — it also reports its own first load, so this covers the initial fetch.
  React.useEffect(() => {
    if (!id) return;
    let cancelled = false;
    axios.get<EntityResponse>(`${base}/chapter_entities`, { headers, ...(chapterMode ? { params: { position } } : {}) })
      .then((response) => { if (!cancelled) { setEntityData(response.data); setEntityError(false); } })
      .catch(() => { if (!cancelled) setEntityError(true); });
    return () => { cancelled = true; };
  }, [id, base, headers, version, chapterMode, position]);

  // "Podświetl w tekście" from a chip menu: that entity's mentions are marked strongly in every
  // chapter (whatever the kind filters say) and the view jumps to the first one.
  // A channel-glossary phrase is highlighted the same way, but its state lives in the address (`?glossary=`),
  // so the highlighted view can be copied and shown to somebody.
  type Focus = { kind: HighlightKind; label: string; variants: string[] };
  const [searchParams, setSearchParams] = useSearchParams();
  const glossaryPhrase = searchParams.get("glossary");
  const [entityFocus, setEntityFocus] = React.useState<Focus | null>(null);
  const focus = React.useMemo<Focus | null>(
    () => entityFocus ?? (glossaryPhrase ? { kind: "glossary", label: glossaryPhrase, variants: [glossaryPhrase] } : null),
    [entityFocus, glossaryPhrase]);
  const sourceQuote = searchParams.get("quote");
  const setGlossaryPhrase = (phrase: string | null) => {
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      if (phrase) next.set("glossary", phrase); else next.delete("glossary");
      return next;
    }, { replace: true });
  };
  const highlightGlossary = (phrase: string | null) => { setEntityFocus(null); setGlossaryPhrase(phrase); };
  const setFocus = (value: Focus | null) => { setEntityFocus(value); if (value || glossaryPhrase) setGlossaryPhrase(null); };
  const showInText = (item: EntityItem, kind: HighlightKind) => setFocus({
    kind, label: itemName(item), variants: [...new Set([item.text, ...(item.variants ?? []), ...(item.chapter_variants ?? [])])],
  });
  React.useEffect(() => {
    if (!focus) return;
    document.querySelector("[data-focus-mark]")?.scrollIntoView?.({ behavior: "smooth", block: "center" });
  }, [focus]);

  // Several spellings of one product ("Starlinka", "Starlinek", "Starling") fold into a single entity. The form lists
  // every product of the document (the chapter chips show only the chapter's own), the reviewer ticks the spellings
  // and names the result; `POST /document/:id/products/merge` keeps counts and spellings as variants.
  const [productMerge, setProductMerge] = React.useState<
    { items: EntityItem[]; selected: number[]; name: string; busy: boolean; error: string } | null>(null);
  const openProductMerge = async (seed: EntityItem) => {
    try {
      const response = await axios.get(`${apiUrl}/website_entities`, { params: { id }, headers });
      const items: EntityItem[] = (response.data?.entities?.productName ?? []).filter((item: EntityItem) => item.id !== undefined);
      setProductMerge({
        items, selected: seed.id !== undefined ? [seed.id] : [], name: itemName(seed), busy: false, error: "",
      });
    } catch {
      setMergeError("Nie udało się pobrać listy produktów.");
    }
  };
  const submitProductMerge = async () => {
    if (!productMerge || productMerge.selected.length < 2 || !productMerge.name.trim()) return;
    setProductMerge({ ...productMerge, busy: true, error: "" });
    try {
      await axios.post(`${apiUrl}/document/${id}/products/merge`,
        { entity_ids: productMerge.selected, name: productMerge.name.trim() }, { headers });
      setProductMerge(null);
      setVersion((current) => current + 1);
    } catch (error: any) {
      setProductMerge((current) => current && ({
        ...current, busy: false, error: error.response?.data?.message || "Nie udało się scalić produktów.",
      }));
    }
  };

  // The description dialog of an event: left click on its chip or right click on its mention in the text.
  const [describing, setDescribing] = React.useState<EntityItem | null>(null);
  const closeDescription = React.useCallback(() => setDescribing(null), []);
  // The registry dialog of an event name ("Dodaj do rejestru wydarzeń…" in the chip menu).
  const [registering, setRegistering] = React.useState<EntityItem | null>(null);
  const closeRegistry = React.useCallback(() => setRegistering(null), []);
  // A concept name being linked to / created in the registry of concepts.
  const [conceptRegistering, setConceptRegistering] = React.useState<EntityItem | null>(null);
  const closeConceptRegistry = React.useCallback(() => setConceptRegistering(null), []);
  // The chapter whose "Uzupełnij brakujące opisy" panel is open (the trigger sits in the chapter's button bar).
  const [descriptionsFor, setDescriptionsFor] = React.useState<number | null>(null);
  // "Wykryj wydarzenia" sits in the same button bar: a click bumps the nonce, the chapter's panel runs the detection.
  const [eventsDetect, setEventsDetect] = React.useState<{ position: number; nonce: number } | null>(null);
  const [eventsBusyFor, setEventsBusyFor] = React.useState<number | null>(null);
  // The entities panel is running a detection (NER, countries, geopolitics). The paragraph split rewrites the text
  // those detections read, so it waits for them (and for event detection) — the server answers 409 otherwise.
  const [panelBusy, setPanelBusy] = React.useState(false);
  const [sourcesVersion, setSourcesVersion] = React.useState(0);
  // Tone passages found on request (ToneSpansPanel); one list for the whole document, filtered per chapter by the panel.
  const [toneSpans, setToneSpans] = useToneSpans(apiUrl, apiKey, id);
  const [toneVersion, setToneVersion] = React.useState(0);
  const describeFromText = (item: EntityItem | undefined) => (event: React.MouseEvent) => {
    // A selected fragment keeps the "add entity" menu of the surrounding text.
    if (!item || item.id === undefined || selectedFragment(window.getSelection())) return;
    event.preventDefault();
    event.stopPropagation();
    setDescribing(item);
  };

  // A click on a highlighted person / organization / place / country / event / product / concept / ethnic group in the text opens the chip's action menu
  // (retype, rename, delete, ...) right there, so the reviewer does not have to look for the chip in the side column.
  const [mentionMenu, setMentionMenu] = React.useState<React.ComponentProps<typeof EntitiesPanel>["mentionMenu"]>(null);
  const closeMentionMenu = React.useCallback(() => setMentionMenu(null), []);
  // Marks and sentences with no entity behind them (offices, anonymous sources, dated events, ...).
  const elementMenu = useElementMenu(id);
  const openMentionMenu = ({ position, title }: Section, segment: { kind?: HighlightKind; label?: string }) => (event: React.MouseEvent) => {
    // Selecting text (to add an entity) must not pop the menu.
    if (!segment.kind || selectedFragment(window.getSelection())) return;
    const raw = entityData?.sections.find((section) => section.position === position)?.entities;
    const places = [
      ...(raw?.geogName ?? []).map((item) => ({ ...item, entity_type: "geogName" as const })),
      ...(raw?.placeName ?? []).map((item) => ({ ...item, entity_type: "placeName" as const })),
    ];
    const candidates: { item: EntityItem; kind: "persName" | "orgName" | "place" | "concept" | "event" | "product" | "ethnicGroup" }[] = segment.kind === "persName"
      ? (raw?.persName ?? []).map((item) => ({ item, kind: "persName" as const }))
      : segment.kind === "event"
        ? (raw?.eventName ?? []).map((item) => ({ item, kind: "event" as const }))
      : segment.kind === "product"
        ? (raw?.productName ?? []).map((item) => ({ item, kind: "product" as const }))
      : segment.kind === "ethnicGroup"
        ? (raw?.ethnicGroup ?? []).map((item) => ({ item, kind: "ethnicGroup" as const }))
      : segment.kind === "concept"
        ? (raw?.conceptName ?? []).map((item) => ({ item, kind: "concept" as const }))
      : segment.kind === "orgName"
        ? (raw?.orgName ?? []).filter((item) => !item.is_country).map((item) => ({ item, kind: "orgName" as const }))
        : segment.kind === "place"
          ? places.filter((item) => !item.is_country).map((item) => ({ item, kind: "place" as const }))
          : segment.kind === "country"
            ? [...places.filter((item) => item.is_country).map((item) => ({ item, kind: "place" as const })),
              ...(raw?.orgName ?? []).filter((item) => item.is_country).map((item) => ({ item, kind: "orgName" as const }))]
            : [];
    const found = candidates.find(({ item }) => itemName(item) === segment.label);
    if (!found || found.item.id === undefined) {
      const shown = event.currentTarget.textContent ?? "";
      elementMenu.open(event, { chapter: { position, title }, name: shown,
        element: `Wzmianka w tekście (${KIND_LABELS[segment.kind]})`,
        actions: segment.kind === "office" ? officeMentionActions(position, shown)
          : segment.kind === "country" ? countrySearchActions(segment.label ?? shown) : undefined,
        details: [["Etykieta", segment.label !== shown ? segment.label : undefined]] });
      return;
    }
    event.stopPropagation();
    setAddedMessage("");
    setMentionMenu({ ...found, x: event.clientX, y: event.clientY, chapterPersons: raw?.persName ?? [],
      storedText: { position, title, wholeDocument: headless } });
  };

  // Right click on a selected fragment of the text opens the "add entity" menu; without a selection
  // (or over the chips, buttons and fields) the browser's own menu stays.
  const [selectionMenu, setSelectionMenu] = React.useState<{
    x: number; y: number; text: string; chapterPosition: number; chapterTitle: string;
  } | null>(null);
  const [debugData, setDebugData] = React.useState<{ text: string; initialCopy: Promise<boolean> } | null>(null);
  const openDebugData = (data: DebugData) => {
    if (!id) return;
    const text = buildDebugData(window.location.href, id, data);
    setDebugData({ text, initialCopy: copyText(text) });
  };
  const [panelKey, setPanelKey] = React.useState(0);
  const [officeVersion, setOfficeVersion] = React.useState(0);
  const offices = useOffices(id, officeVersion + panelKey);
  const officesChanged = () => setOfficeVersion(v => v + 1);
  const [officeDecisionError, setOfficeDecisionError] = React.useState<RequestErrorInfo | null>(null);
  const decideOffice = async (officeId: number, status: "confirmed" | "rejected") => {
    setOfficeDecisionError(null);
    const startedAt = Date.now();
    try {
      await axios.patch(`${apiUrl}/office_mentions/${officeId}`, { status }, { headers: { "x-api-key": apiKey ?? "" } });
      officesChanged();
    } catch (e) { setOfficeDecisionError(await officeError(e, apiUrl, id, startedAt)); }
  };
  // The menu of an office mention in the text: the same decisions as on its row in the "Stanowiska" panel.
  const officeMentionActions = (position: number, shown: string) => {
    const rows = offices.items.filter((row) => row.chapter_position === position && row.status !== "rejected"
      && shown.toLowerCase().includes(row.phrase.toLowerCase()));
    return rows.flatMap((row) => officeActions(row, (status) => void decideOffice(row.id, status),
      rows.length > 1 ? `: ${row.phrase} (${row.person_name ?? `#${row.id}`})` : ""));
  };
  // Tone / period / office / event runs started from the chapter bar or for the whole document.
  const [eventsVersion, setEventsVersion] = React.useState(0);
  const [periodVersion, setPeriodVersion] = React.useState(0);
  const analyses = useChapterAnalyses(apiUrl, apiKey ?? undefined, id, (kind) => {
    if (kind === "events" || kind === "combined") {
      setEventsVersion((current) => current + 1); setSourcesVersion((current) => current + 1);
    }
    if (kind === "tone" || kind === "combined") setToneVersion((current) => current + 1);
    if (kind === "period" || kind === "combined") setPeriodVersion((current) => current + 1);
    if (kind === "offices" || kind === "combined") setOfficeVersion((current) => current + 1);
    // The combined run includes NER: the panel reloads its entities and polls the enrichment job it queued.
    if (kind === "combined" || kind === "geopolitics") setPanelKey((current) => current + 1);
  });
  // Merging or retyping chapters renumbers them, so it waits until a run over the chapters is over.
  const finishCompleted = React.useCallback(() => {
    setEventsVersion((current) => current + 1);
    setSourcesVersion((current) => current + 1);
    setToneVersion((current) => current + 1);
    setPeriodVersion((current) => current + 1);
    setOfficeVersion((current) => current + 1);
    setPanelKey((current) => current + 1);
    window.dispatchEvent(new Event(ANALYSIS_CHANGED_EVENT));
  }, []);
  const completion = useFinishChapterAnalyses(apiUrl, apiKey, id, finishCompleted);
  const supportsAutomatic = doc?.loadedFor === id && supportsAutomaticProcessing(doc?.document_type);
  const processing = useDocumentProcessing(apiUrl, apiKey, supportsAutomatic ? id : undefined, (job) => {
    if (job.automatic && job.status === "done") {
      setSectionsVersion((current) => current + 1);
      setVersion((current) => current + 1);
      finishCompleted();
    }
  });
  const automaticBusy = processing.starting || (!!processing.jobId && processing.jobId === processing.automaticJob?.id);
  const analysing = analyses.running !== null || completion.busy || automaticBusy;
  const detectionBusy = panelBusy || eventsBusyFor !== null || analysing;
  // Dated-event proposals per chapter (reported by each ChapterEventsPanel): their quoted sentences get a blue backdrop.
  const [datedMarks, setDatedMarks] = React.useState<Record<number, DatedEventMark[]>>({});
  const setChapterMarks = React.useCallback((position: number, marks: DatedEventMark[]) =>
    setDatedMarks((current) => ({ ...current, [position]: marks })), []);
  const documentReopened = () => {
    setDatedMarks({});
    setVersion((current) => current + 1);
    setEventsVersion((current) => current + 1);
    setSourcesVersion((current) => current + 1);
    setPeriodVersion((current) => current + 1);
    setToneVersion((current) => current + 1);
    setOfficeVersion((current) => current + 1);
  };
  const [addedMessage, setAddedMessage] = React.useState("");
  const closeSelectionMenu = React.useCallback(() => setSelectionMenu(null), []);
  const openSelectionMenu = (event: React.MouseEvent, { position, title }: Section) => {
    const text = selectedFragment(window.getSelection());
    if (!text) return;
    event.preventDefault();
    setAddedMessage("");
    setSelectionMenu({ x: event.clientX, y: event.clientY, text, chapterPosition: position, chapterTitle: title });
  };

  const toggleKind = (kind: HighlightKind) => setKinds((current) => {
    const next = new Set(current);
    if (next.has(kind)) next.delete(kind); else next.add(kind);
    return next;
  });

  // Office marks of one sentence. An office phrase followed by a person's surname is merged with that person into
  // one mark ("prezydent Francji Macron"); the plain office mark stays for offices without a named holder in the text.
  const officeMarks = (position: number, sentence: string, entities: ChapterEntities): HighlightEntry[] => {
    if (!kinds.has("office")) return [];
    const rows = offices.items.filter((r) => r.chapter_position === position && r.status !== "rejected"
      && (r.anchor_quote.includes(sentence.trim()) || sentence.includes(r.anchor_quote)));
    const persons = (entities.persName ?? []).map((item) => ({
      label: itemName(item), variants: item.chapter_variants?.length ? item.chapter_variants : [item.text],
      hint: entityDescription(item),
    }));
    return [
      ...officePersonEntries(rows.map((r) => r.phrase), persons),
      ...rows.map((r) => ({
        kind: "office" as const, label: r.person_name || r.phrase, variants: [r.phrase], hint: officeTitle(r),
      })),
    ];
  };

  const anonymousMarks = (sentence: string): HighlightEntry[] => {
    if (!kinds.has("anonymous")) return [];
    const needle = query.trim().toLowerCase();
    const variants = anonymousSourcePhrases(sentence).filter((phrase) => phrase.toLowerCase().includes(needle));
    return variants.length ? [{ kind: "anonymous", label: "Anonimowe źródło", variants }] : [];
  };

  const chapters = sections.map((section) => {
    const raw = entityData?.sections.find((item) => item.position === section.position);
    const type = raw?.type ?? section.type ?? "TEMAT";
    const entities = filterEntities(raw?.entities, kinds, query);
    const groups = type === "TEMAT" ? visibleGroups(raw?.country_groups, kinds, query) : [];
    const adjectives = type === "TEMAT" ? visibleAdjectives(raw?.country_adjectives, kinds, query) : [];
    const countries = type === "TEMAT" ? chapterCountries(raw?.entities) : [];
    // A country already listed by its name is not repeated in the row; its adjectives are still marked.
    const adjectiveOnly = adjectives.filter((item) => !countries.includes(item.name));
    // Adjectives go last: the first entry claims a wording, so entity marks win.
    const countryHighlights = type === "TEMAT" ? [...highlightCountries(raw?.entities, kinds, query),
      ...groupHighlights(groups), ...adjectiveHighlights(adjectives)] : [];
    // sentence.index -> tooltip of the dated events quoted in it; the sentence is wrapped, so entity marks stay on top.
    const datedSentences = new Map<number, string>();
    const datedActions = new Map<number, ElementAction[]>();
    // sentences that hold the quote a registry link points at (`?quote=`): backed yellow, the view scrolls to them
    const quoteSentences = new Set<number>();
    if (sourceQuote && type === "TEMAT" && section.sentences) {
      const texts = section.sentences.map((sentence) => sentence.text);
      for (const at of sentenceIndexesForQuote(texts, sourceQuote)) quoteSentences.add(section.sentences[at].index);
    }
    if (type === "TEMAT" && kinds.has("dated_event") && section.sentences) {
      const texts = section.sentences.map((sentence) => sentence.text);
      for (const mark of datedMarks[section.position] ?? []) {
        for (const at of sentenceIndexesForQuote(texts, mark.quote)) {
          const key = section.sentences[at].index;
          datedSentences.set(key, [datedSentences.get(key), mark.title].filter(Boolean).join(" · "));
          datedActions.set(key, [...(datedActions.get(key) ?? []), ...(mark.actions ?? []).map((action) => ({
            ...action,
            // Several events may share a sentence: the label says which one it acts on.
            label: (datedMarks[section.position] ?? []).filter((other) => sentenceIndexesForQuote(texts, other.quote)
              .some((index) => section.sentences![index].index === key)).length > 1
              ? `${action.label}: ${mark.title.slice(0, 40)}` : action.label,
          }))]);
        }
      }
    }
    return {
      section, type, entities, count: entityCount(entities), countryHighlights, groups, datedSentences, datedActions, quoteSentences,
      countries, adjectiveOnly,
    };
  });
  // jump to the quoted passage once its sentences are on the page (a link from the world-events registry)
  const quoteFound = chapters.some((chapter) => chapter.quoteSentences.size > 0);
  React.useEffect(() => {
    if (!quoteFound) return;
    const timer = window.setTimeout(
      () => document.querySelector("[data-source-quote]")?.scrollIntoView?.({ behavior: "smooth", block: "center" }), 300);
    return () => window.clearTimeout(timer);
  }, [quoteFound, sourceQuote]);
  const lastPosition = Math.max(0, ...sections.map((section) => section.position));
  const analysablePositions = chapters.filter((item) => item.type === "TEMAT" && item.section.sentence_count > 0)
    .map((item) => item.section.position);
  const documentAnalysisButtons = (analysisKinds: AnalysisKind[]) => id && (
    <DocumentAnalysisButtons kinds={analysisKinds} analyses={analyses} positions={analysablePositions}
      disabled={merging || paragraphizing !== null || detectionBusy} />
  );

  // The chapter's buttons. A content chapter shows them as ONE bar (wrapping onto two rows if needed) at the top of its
  // right-hand column; a skipped chapter has no such column, so its merge buttons stay in the header row.
  const renderChapterBar = (section: Section, type: ChapterType) => (
    <>
      {type === "TEMAT" && (
        <ChapterDescriptionsButton expanded={descriptionsFor === section.position}
          onClick={() => setDescriptionsFor((current) => current === section.position ? null : section.position)} />
      )}
      {type === "TEMAT" && id && (
        <ChapterEventsDetectButton busy={eventsBusyFor === section.position || analysing}
          onClick={() => setEventsDetect((current) => ({ position: section.position, nonce: (current?.nonce ?? 0) + 1 }))} />
      )}
      {type === "TEMAT" && id && (["tone", "period", "offices"] as AnalysisKind[]).map((kind) => (
        <button key={kind} type="button" title={ANALYSES[kind].title} disabled={analysing || merging || paragraphizing !== null}
          onClick={() => void analyses.run(kind, section.position, [section.position])}>
          {analyses.running?.kind === kind && analyses.running.scope === section.position
            ? `⏳ ${ANALYSES[kind].operation}…` : ANALYSES[kind].label}
        </button>
      ))}
      {section.position >= 2 && (
        <button type="button" disabled={merging || analysing || paragraphizing !== null} aria-label={`Scal rozdział ${section.position} z poprzednim`}
          onClick={() => void mergeChapter(section.position, "ten rozdział z poprzednim")}>⇡ Scal z poprzednim</button>
      )}
      {section.position >= 1 && section.position < lastPosition && (
        <button type="button" disabled={merging || analysing || paragraphizing !== null} aria-label={`Scal rozdział ${section.position} z następnym`}
          onClick={() => void mergeChapter(section.position + 1, "ten rozdział z następnym")}>⇣ Scal z następnym</button>
      )}
      {type === "TEMAT" && section.position >= 1 && (
        <button type="button" disabled={merging || paragraphizing !== null || detectionBusy}
          aria-label={`Podziel rozdział ${section.position} na akapity`}
          title={detectionBusy ? "Poczekaj, aż skończy się wykrywanie w tym dokumencie"
            : "Bielik wybiera granice akapitów; tekst się nie zmienia"}
          onClick={() => void paragraphizeChapter(section.position)}>
          {paragraphizing === section.position ? "⏳ Dzielę na akapity…" : "¶ Podziel na akapity"}
        </button>
      )}
      {type === "TEMAT" && section.position >= 1 && (
        <button type="button" disabled={merging || analysing || loadingEntities || paragraphizing !== null} aria-label={`Oznacz rozdział ${section.position} jako szum`}
          onClick={() => void markChapterAs(section.position, "ten rozdział", "SZUM")}>🗑 Oznacz jako szum</button>
      )}
      {type === "TEMAT" && section.position >= 1 && (
        <button type="button" disabled={merging || analysing || loadingEntities || paragraphizing !== null} aria-label={`Oznacz rozdział ${section.position} jako reklamę`}
          onClick={() => void markChapterAs(section.position, "ten rozdział", "REKLAMA")}>📢 Oznacz jako reklamę</button>
      )}
      {(type === "SZUM" || type === "REKLAMA") && section.position >= 1 && (
        <button type="button" disabled={merging || analysing || paragraphizing !== null}
          aria-label={`Przywróć rozdział ${section.position} jako treść`}
          title={`Cofa oznaczenie „${TYPE_LABELS[type]}”; usunięte encje trzeba wykryć ponownie`}
          onClick={() => void restoreChapter(section.position, "ten rozdział")}>↺ Przywróć jako treść</button>
      )}
    </>
  );
  // An article without `##` headings is one section: the chapter list, scope switch and chapter links say nothing then.
  const headless = sections.length === 1 && sections[0].position === 0;
  const chaptered = !headless && !noText;
  const prEnabled = Boolean(doc && doc.loadedFor === id && !doc.is_private && !noText &&
    ["webpage", "link", "youtube", "movie"].includes(doc.document_type ?? ""));
  // With a filter active only content chapters that still have matching entities stay listed;
  // without one every chapter is shown, skipped (ad/noise/source) chapters included.
  const loadingEntities = entityData === null && !entityError;
  // Never fetched (a failed refetch keeps the previous entities): counts and "no entities" would be untrue then.
  const entitiesMissing = entityData === null && entityError;
  const entityErrorNote = <p role="status" style={{ color: "#92400e" }}>Nie udało się pobrać encji rozdziałów.</p>;
  const filtering = onlyWithEntities || query.trim() !== "";
  const visible = chapters.filter((item) => chapterMode ? item.section.position === position
    : !filtering || (item.type === "TEMAT" && item.count + item.countryHighlights.length > 0));
  const selectedIndex = sections.findIndex((section) => section.position === position);
  const previous = sections[selectedIndex - 1];
  const next = selectedIndex >= 0 ? sections[selectedIndex + 1] : undefined;
  // Whole-document / single-chapter switch drawn in the entities panel header. "Rozdział" opens the first content
  // chapter (or the first section) when no chapter is selected.
  const firstChapter = chapters.find((item) => item.type === "TEMAT")?.section.position ?? sections[0]?.position;
  const scopeLinkStyle = (active: boolean): React.CSSProperties => ({
    padding: "2px 10px", border: "1px solid #94a3b8", borderRadius: 4, textDecoration: "none",
    background: active ? "#e0e7ff" : "#fff", fontWeight: active ? "bold" : undefined,
  });
  const scopeSwitch = (
    <span role="group" aria-label="Zakres widoku" style={{ display: "inline-flex", gap: 4, marginLeft: "auto" }}>
      <Link to={`/ner/${id}`} aria-current={chapterMode ? undefined : "page"} style={scopeLinkStyle(!chapterMode)}>
        Cały dokument
      </Link>
      {chapterMode
        ? <Link to={`/ner/${id}/${position}`} aria-current="page" style={scopeLinkStyle(true)}>Rozdział {position}</Link>
        : firstChapter !== undefined
          ? <Link to={`/ner/${id}/${firstChapter}`} style={scopeLinkStyle(false)}>Rozdział</Link>
          : null}
    </span>
  );
  const editorPath = `/${doc?.document_type || "youtube"}/${id}`;
  const scrollTo = (position: number) => (event: React.MouseEvent) => {
    event.preventDefault();
    document.getElementById(`ner-chapter-${position}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  if (!id) return null;

  return (
    <div>
      {elementMenu.node}
      <OfficeError error={officeDecisionError} />
      {debugData && <DebugDataDialog {...debugData} onClose={() => setDebugData(null)} />}
      <h2 style={{ marginBottom: 4 }}>{chaptered ? "NER per rozdział" : "Przegląd NER"}</h2>
      <div style={{ color: "#475569", marginBottom: 8 }}>
        {doc?.title ? <strong>{doc.title}</strong> : `Dokument ${id}`}
        {doc?.byline?.trim() && <>{" "}<ChannelBadge channel={doc.byline} documentId={id} /></>}
        {" · "}<Link to={editorPath}>← Edytor</Link>
        {doc && !hasAnalysisBar(doc.document_type) && <>{" · "}<Link to={`/chunks/${id}`}>Chunki →</Link></>}
        {" · "}<Link to={`/read/${id}`}>Czytnik</Link>
      </div>
      {id && doc &&
        <AnalysisProgressBar apiUrl={apiUrl} apiKey={apiKey} docId={id} editorPath={editorPath} page="ner"
          hidden={!hasAnalysisBar(doc.document_type)}
          nextWhenDone={{
            stages: ["time_periods", "events", "tones", "offices", "geopolitics"],
            label: "Chunki i embeddingi",
          }}
          disabled={detectionBusy}
          refreshKey={`${version}|${sectionsVersion}|${panelKey}|${panelBusy}|${eventsBusyFor}|${paragraphizing}`} />}
      {supportsAutomatic && <div role="group" aria-label="Analiza fragmentów i indeksowanie"
        style={{ margin: "8px 0 12px", padding: "8px 12px", background: "#eff6ff", borderLeft: "3px solid #2563eb" }}>
        <AutomaticDocumentProcessing processing={processing}
          disabled={merging || paragraphizing !== null || panelBusy || eventsBusyFor !== null
            || analyses.running !== null || completion.busy} />
      </div>}
      {chaptered && <div style={{ fontSize: "0.85em", color: "#64748b", marginBottom: 10 }}>
        Encje są zapisane dla całego dokumentu: poprawka (nazwa, usunięcie, wykluczenie, scalenie) dotyczy wszystkich
        rozdziałów. Rozdziały typu reklama, szum i źródła są pomijane przez NER (typ ustawisz w edytorze albo przyciskiem „Oznacz jako szum” albo „Oznacz jako reklamę”, które usuwają też encje występujące tylko w tym rozdziale).
      </div>}
      {noText && (
        <p style={{ color: "#92400e" }}>Dokument nie ma zwykłego tekstu, więc encje są pokazane bez podświetleń w treści.</p>
      )}
      {paragraphizing !== null && (
        <div role="status" aria-busy="true" style={{ marginBottom: 10, padding: "8px 12px", background: "#e0f2fe",
          border: "1px solid #38bdf8", borderRadius: 6, position: "sticky", top: "var(--top-bar-height, 0px)", zIndex: 5 }}>
          ⏳ Bielik dzieli {paragraphizing === "all" ? "cały tekst" : `rozdział ${paragraphizing}`} na akapity… {paragraphSeconds} s
          <div style={{ fontSize: "0.85em", color: "#475569" }}>
            {paragraphizing === "all"
              ? "To może potrwać kilka minut. Nie zamykaj tej strony. "
              : "Nie zamykaj tej strony. "}
            Scalanie rozdziałów, oznaczanie szumu lub reklamy i kolejne podziały są zablokowane do końca operacji.
          </div>
        </div>
      )}
      <div className={chaptered ? `${styles.layout} ${styles.chaptered}` : styles.layout}>
        {chaptered && <nav aria-label="Rozdziały" className={styles.chapterNav}>
          <button type="button" className={styles.mobileToggle} aria-expanded={chapterListOpen}
            onClick={() => setChapterListOpen((open) => !open)}>
            {chapterListOpen ? "▾" : "▸"} Spis rozdziałów ({sections.length})
          </button>
          <div className={chapterListOpen ? undefined : styles.mobileClosed} onClick={() => setChapterListOpen(false)}>
          {(chapterMode ? chapters : visible).map(({ section, type, count }) => (
            <div key={section.position} style={{ marginBottom: 6 }}>
              {chapterMode ? <Link to={`/ner/${id}/${section.position}`}
                aria-current={section.position === position ? "page" : undefined}
                style={{ fontWeight: section.position === position ? "bold" : undefined }}>
                {chapterTitle(section)}
              </Link> : <a href={`#ner-chapter-${section.position}`} onClick={scrollTo(section.position)} style={{ textDecoration: "none" }}>
                {chapterTitle(section)}
              </a>}
              <span style={{ color: "#64748b" }}>
                {type !== "TEMAT" ? ` · ${TYPE_LABELS[type]}` : loadingEntities || entitiesMissing || (chapterMode && section.position !== position) ? "" : ` (${count})`}
              </span>
            </div>
          ))}
          </div>
        </nav>}
        <main style={{ minWidth: 0 }}>
          {chapterMode && chaptered && <nav aria-label="Nawigacja rozdziału" style={{ display: "flex", gap: 16, marginBottom: 12 }}>
            {previous && <Link to={`/ner/${id}/${previous.position}`}>← Poprzedni</Link>}
            <Link to={`/ner/${id}`}>Wszystkie rozdziały</Link>
            {next && <Link to={`/ner/${id}/${next.position}`}>Następny →</Link>}
          </nav>}
          {!noText && <button type="button" className={styles.mobileToggle} aria-expanded={filtersOpen}
            onClick={() => setFiltersOpen((open) => !open)}>
            {filtersOpen ? "▾" : "▸"} Filtry encji
          </button>}
          {!noText && <div className={filtersOpen ? undefined : styles.mobileClosed}
            style={{ display: "flex", flexWrap: "wrap", gap: 14, alignItems: "center", marginBottom: 8 }}>
            {KINDS.map((kind) => (
              <label key={kind}>
                <input type="checkbox" checked={kinds.has(kind)} onChange={() => toggleKind(kind)} />{" "}
                <span style={{ background: KIND_COLORS[kind], padding: "0 4px", borderRadius: 3 }}>{KIND_LABELS[kind]}</span>
              </label>
            ))}
            {chaptered && <label>
              <input type="checkbox" checked={onlyWithEntities} onChange={(event) => setOnlyWithEntities(event.target.checked)} />{" "}
              Tylko rozdziały z encjami
            </label>}
            <input type="search" value={query} placeholder="Szukaj encji…" aria-label="Szukaj encji"
              onChange={(event) => setQuery(event.target.value)} style={{ padding: "3px 8px" }} />
          </div>}
          {focus && (
            <div role="status" style={{ marginBottom: 8, padding: "4px 10px", background: "#fef9c3", border: "1px solid #facc15", borderRadius: 6, fontSize: "0.9em" }}>
              🔎 Podświetlono w tekście: <strong>{focus.label}</strong>{" "}
              <button type="button" onClick={() => setFocus(null)}>✕ wyczyść</button>
            </div>
          )}
          {addedMessage && <div role="status" style={{ marginBottom: 8, color: "#166534" }}>{addedMessage}</div>}
          {productMerge && (
            <form aria-label="Scal produkty" style={{ marginBottom: 8, padding: "6px 10px", fontSize: "0.9em",
              background: "#f5f3ff", border: "1px solid #c4b5fd", borderRadius: 6 }}
              onSubmit={(event) => { event.preventDefault(); void submitProductMerge(); }}>
              <div>Zaznacz zapisy tego samego produktu (min. 2):</div>
              {productMerge.items.map((item) => (
                <label key={item.id} style={{ display: "inline-block", marginRight: 10 }}>
                  <input type="checkbox" checked={productMerge.selected.includes(item.id as number)}
                    onChange={(event) => setProductMerge({
                      ...productMerge,
                      selected: event.target.checked
                        ? [...productMerge.selected, item.id as number]
                        : productMerge.selected.filter((value) => value !== item.id),
                    })} /> {itemName(item)} ×{item.count}
                </label>
              ))}
              <div>
                <label>Nazwa po scaleniu:{" "}
                  <input aria-label="Nazwa produktu po scaleniu" value={productMerge.name}
                    onChange={(event) => setProductMerge({ ...productMerge, name: event.target.value })} />
                </label>{" "}
                <button type="submit"
                  disabled={productMerge.busy || productMerge.selected.length < 2 || !productMerge.name.trim()}>
                  Scal</button>{" "}
                <button type="button" onClick={() => setProductMerge(null)}>Anuluj</button>
                {productMerge.error && <span role="alert"> {productMerge.error}</span>}
              </div>
            </form>
          )}
          {describing && describing.id !== undefined && (
            <EventDescriptionDialog key={describing.id} entityId={describing.id} name={itemName(describing)}
              description={describing.description ?? null} apiUrl={apiUrl} headers={headers} onClose={closeDescription}
              onSaved={() => { setDescribing(null); setVersion((current) => current + 1); }} />
          )}
          {registering && (
            <EventRegistryDialog key={registering.id ?? itemName(registering)} name={itemName(registering)} docId={id}
              apiUrl={apiUrl} headers={headers} onClose={closeRegistry}
              current={registering.registry_event ? { id: registering.registry_event.id, surface: registering.registry_event.surface } : null}
              onDone={(message) => { setRegistering(null); setAddedMessage(message); setVersion((current) => current + 1); }} />
          )}
          {conceptRegistering && (
            <ConceptRegistryDialog key={conceptRegistering.id ?? itemName(conceptRegistering)} name={itemName(conceptRegistering)}
              docId={id} apiUrl={apiUrl} headers={headers} onClose={closeConceptRegistry}
              current={conceptRegistering.registry_concept
                ? { id: conceptRegistering.registry_concept.id, surface: conceptRegistering.registry_concept.surface } : null}
              onDone={(message) => { setConceptRegistering(null); setAddedMessage(message); setVersion((current) => current + 1); }} />
          )}
          <OfficeError error={offices.error} />
          {selectionMenu && (
            <SelectionEntityMenu {...selectionMenu} apiUrl={apiUrl} docId={id} headers={headers} byline={doc?.byline}
              onClose={closeSelectionMenu}
              onDebugData={() => openDebugData({
                chapter: { position: selectionMenu.chapterPosition, title: selectionMenu.chapterTitle },
                element: "Zaznaczony tekst", name: selectionMenu.text,
              })}
              onAdded={(message) => { setSelectionMenu(null); setAddedMessage(message); setPanelKey((current) => current + 1); setVersion((current) => current + 1); }} />
          )}
          <PrAnalysisPanel key={id} apiUrl={apiUrl} apiKey={apiKey} docId={id} enabled={prEnabled} disabled={analysing}>
          {(prAction, prPicker, prResults) => <EntitiesPanel
            docId={id}
            hideCountriesRow={chapterMode}
            headerExtra={chaptered ? scopeSwitch : null}
            externalDisabled={paragraphizing !== null || merging || eventsBusyFor !== null || analysing}
            onBusyChange={setPanelBusy}
            onDocumentReopened={documentReopened}
            actionGroups={noText || sections.length === 0 ? undefined : {
              first: <>{documentAnalysisButtons(["combined"])}
                <FinishChapterAnalyses completion={completion}
                  disabled={merging || paragraphizing !== null || detectionBusy} />
              </>,
              detection: documentAnalysisButtons(["offices"]),
              analysis: documentAnalysisButtons(["period", "events", "tone"]),
              text: sections.some((section) => section.position >= 1) && (
              <button className="button" type="button" disabled={merging || paragraphizing !== null || detectionBusy}
                title={detectionBusy ? "Poczekaj, aż skończy się wykrywanie w tym dokumencie"
                  : "Bielik wybiera granice akapitów w każdym rozdziale; tekst się nie zmienia"}
                onClick={() => void paragraphizeAll()}>
                {paragraphizing === "all" ? "⏳ Dzielę cały tekst na akapity…" : "¶ Podziel cały tekst na akapity"}
              </button>
              ),
              last: prAction,
              status: <><DocumentAnalysisStatus analyses={analyses} />{prPicker}</>,
            }}
            refreshKey={panelKey}
            onShowInText={showInText}
            onDescribeEvent={setDescribing}
            onLinkEvent={setRegistering}
            onLinkConcept={setConceptRegistering}
            onMergeProducts={(item) => void openProductMerge(item)}
            mentionMenu={mentionMenu}
            onMentionMenuClose={closeMentionMenu}
            onDebugData={openDebugData}
            onEntitiesChanged={() => setVersion((current) => current + 1)}
            onNerRefreshed={() => setSourcesVersion((current) => current + 1)}
            chapterRenderer={noText ? undefined : (renderGroups) => (
              <div>
                {entityData?.has_entities === false && (
                  <p style={{ color: "#667" }}>Brak zapisanych encji — użyj przycisku „Wykryj osoby, miejsca i obiekty”.</p>
                )}
                {mergeError && <p role="alert" style={{ color: "#a33" }}>{mergeError}</p>}
                {paragraphNote && <p role="status" style={{ color: "#166534" }}>{paragraphNote}</p>}
                {titleNote && <p role="status" style={{ color: "#166534" }}>{titleNote}</p>}
                {paragraphError && (
                  <div role="alert" style={{ color: "#a33" }}>
                    <p>{paragraphError.summary}</p>
                    <RequestErrorDetails details={paragraphError.details} />
                  </div>
                )}
                {/* A failed request is reported where its data would be. */}
                {loadError && <p role="alert" style={{ color: "#a33" }}>{loadError}</p>}
                {entityError && (sections.length === 0 || (!chapterMode && visible.length === 0)) && entityErrorNote}
                {visible.map(({ section, type, entities, count, countries, adjectiveOnly, countryHighlights, groups, datedSentences, datedActions, quoteSentences }) => (
                  <section key={section.position} id={`ner-chapter-${section.position}`}
                    aria-label={headless ? "Cały tekst" : chapterTitle(section)}
                    style={{ marginTop: 12, padding: 10, border: "1px solid #e2e8f0", borderRadius: 6, background: "#fff" }}>
                    <div style={{ display: "flex", gap: 8, alignItems: "baseline", flexWrap: "wrap" }}>
                      {headless || section.position === 0 || !id
                        ? <strong>{headless ? "Cały tekst" : chapterTitle(section)}</strong>
                        : <ChapterTitleEditor key={`${section.position}:${section.title}`} apiUrl={apiUrl} apiKey={apiKey ?? ""}
                            docId={id} position={section.position} title={section.title} label={chapterTitle(section)}
                            disabled={merging || paragraphizing !== null || detectionBusy} onSaved={chapterRenamed} />}
                      {!chapterMode && !headless && <Link to={`/ner/${id}/${section.position}`} style={{ fontSize: "0.85em" }}>
                        Tylko ten rozdział →
                      </Link>}
                      {type !== "TEMAT" && (
                        <span style={{ fontSize: "0.8em", padding: "0 6px", borderRadius: 3, background: "#fef3c7" }}>
                          {TYPE_LABELS[type]}
                        </span>
                      )}
                      <span style={{ color: "#64748b", fontSize: "0.85em" }}>
                        {section.sentence_count} zdań{loadingEntities ? " · wczytuję encje…" : entitiesMissing ? "" : ` · ${count} encji`}
                      </span>
                      {type !== "TEMAT" && section.position >= 1 && (
                        <span style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
                          {renderChapterBar(section, type)}
                        </span>
                      )}
                    </div>
                    {type !== "TEMAT" ? (
                      <>
                        <p style={{ color: "#667" }}>
                          Rozdział pominięty w NER (typ: {TYPE_LABELS[type]}).{" "}
                          {section.sentence_count > 0 && (
                            <button type="button" aria-expanded={shownSkipped.has(section.position)}
                              aria-label={`${shownSkipped.has(section.position) ? "Ukryj" : "Pokaż"} treść rozdziału ${section.position}`}
                              onClick={() => toggleSkipped(section.position)}>
                              {shownSkipped.has(section.position) ? "Ukryj treść" : "Pokaż treść"}
                            </button>
                          )}
                        </p>
                        {shownSkipped.has(section.position) && (
                          <div style={{ lineHeight: 1.65, fontSize: "0.9em" }}>
                            {section.sentences?.map((sentence) => (
                              <React.Fragment key={sentence.index}>
                                {sentence.paragraph_start && <div aria-hidden="true" style={{ height: "0.8em" }} />}
                                <span>{sentence.text} </span>
                              </React.Fragment>
                            ))}
                          </div>
                        )}
                      </>
                    ) : (
                      <div className={styles.chapterGrid}>
                        <div style={{ lineHeight: 1.65, fontSize: "0.9em", whiteSpace: "pre-line" }} onContextMenu={e => openSelectionMenu(e, section)}>
                          {(() => { let bold = false; return section.sentences?.map((sentence) => {
                            const laidOut = layoutSentence(sentence.text);
                            return (
                            <React.Fragment key={sentence.index}>
                            {sentence.paragraph_start && <div aria-hidden="true" style={{ height: "0.8em" }} />}
                            {!sentence.paragraph_start && sentence.index > 1 && startsWithBullet(laidOut) && <br />}
                            <span {...(quoteSentences.has(sentence.index) ? {
                              "data-source-quote": "",
                              title: "Cytat z rejestru wydarzeń",
                              style: { background: "#fef08a", borderBottom: "2px solid #eab308" },
                            } : datedSentences.has(sentence.index) ? {
                              "data-dated-event": "",
                              title: `Wydarzenie z datą: ${datedSentences.get(sentence.index)}`,
                              style: { background: "#eff6ff", borderBottom: `2px solid #60a5fa`, cursor: "pointer" },
                              onClick: (event: React.MouseEvent) => {
                                if (selectedFragment(window.getSelection())) return;
                                elementMenu.open(event, { chapter: { position: section.position, title: section.title },
                                  element: "Wydarzenie z datą (zdanie w tekście)", actions: datedActions.get(sentence.index),
                                  name: datedSentences.get(sentence.index) ?? "", details: [["Zdanie", sentence.text]] });
                              },
                            } : {})}>
                              {splitByEntities(laidOut, withFocus(focus,
                                [...officeMarks(section.position, sentence.text, entities), ...highlightEntries(entities),
                                  ...countryHighlights, ...glossaryHighlights.entries, ...anonymousMarks(sentence.text)],
                              )).map((segment, index) => {
                                const styled = splitBold(segment.text, bold);
                                bold = styled.bold;
                                if (!segment.kind) return <React.Fragment key={index}>{styled.pieces.map((piece, at) =>
                                  piece.bold ? <strong key={at}>{piece.text}</strong> : <React.Fragment key={at}>{piece.text}</React.Fragment>)}</React.Fragment>;
                                // Glossary wording is shown as the glossary name (also inside an entity chip).
                                const swapped = glossaryHighlights.hints.get(segment.text.toLowerCase());
                                const focused = focus !== null && segment.kind === focus.kind && segment.label === focus.label;
                                const title = [
                                  segment.substitute ? "" : segment.kind === "anonymous" ? "Anonimowe źródło: informator niewymieniony z nazwiska"
                                    : `${segment.shownLabel ?? segment.label} (${KIND_LABELS[segment.kind]})${segment.hint ? ` — ${segment.hint}` : ""}`,
                                  swapped?.hint ?? "",
                                ].filter(Boolean).join(" — ");
                                const Weight = styled.pieces[0]?.bold ? "strong" : React.Fragment;
                                return <Weight key={index}><mark title={title}
                                  {...(focused ? { "data-focus-mark": "" } : {})}
                                  {...(segment.kind === "event"
                                    ? { onClick: openMentionMenu(section, segment),
                                        onContextMenu: describeFromText(entities.eventName?.find((item) => itemName(item) === segment.label)) }
                                    : { onClick: openMentionMenu(section, segment) })}
                                  style={{
                                    cursor: "pointer",
                                    background: focused ? "#fde047" : KIND_COLORS[segment.kind], padding: "0 2px", borderRadius: 3,
                                    ...(segment.soft && !focused ? SOFT_COUNTRY_STYLE : {}),
                                    ...(swapped && segment.kind !== "glossary" ? { borderBottom: GLOSSARY_UNDERLINE } : {}),
                                    ...(focused ? { outline: "2px solid #d97706" } : {}),
                                  }}>{swapped ? swapped.canonical : segment.text.split("**").join("")}</mark></Weight>;
                              })}{" "}
                            </span>
                            </React.Fragment>
                            );
                          }); })()}
                        </div>
                        <div>
                          <div aria-label={`Przyciski rozdziału ${section.position}`}
                            style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 6 }}>
                            {renderChapterBar(section, type)}
                          </div>
                          <AnalysisOutcome analyses={analyses} scope={section.position} />
                          {entityError && entityErrorNote}
                          {renderGroups(entities, { position: section.position, title: section.title, wholeDocument: headless }, {
                            text: (section.sentences ?? []).map((sentence) => sentence.text).join(" "),
                            refreshKey: sourcesVersion,
                          })}
                          {id && <ChapterDescriptionsPanel apiUrl={apiUrl} apiKey={apiKey ?? ""} docId={id}
                            position={section.position} onSaved={() => setVersion((current) => current + 1)}
                            open={descriptionsFor === section.position}
                            onOpenChange={(value) => setDescriptionsFor(value ? section.position : null)} />}
                          {id && <ChapterEventsPanel apiUrl={apiUrl} apiKey={apiKey ?? ""} docId={id}
                            position={section.position}
                            onMarksChange={(marks) => setChapterMarks(section.position, marks)}
                            detectSignal={eventsDetect?.position === section.position ? eventsDetect.nonce : 0}
                            refreshKey={eventsVersion}
                            onBusyChange={(busy) => setEventsBusyFor((current) =>
                              busy ? section.position : current === section.position ? null : current)}
                            onSourcesChanged={() => setSourcesVersion((current) => current + 1)} />}
                          {id && (
                            <div aria-label={`Ton i okres rozdziału ${section.position}`}>
                              <TimePeriodsPanel docId={id} currentChapter={section.position} numbering="editor" refreshKey={periodVersion} />
                              {id && <OfficesPanel docId={id} currentChapter={section.position} items={offices.items} onChanged={officesChanged} hideDetect />}
                              <TonePanel docId={id} currentChapter={section.position} numbering="editor" refreshKey={toneVersion} />
                              <ToneSpansPanel docId={id} currentChapter={section.position} compact={false}
                                spans={toneSpans} onSpansChange={setToneSpans}
                                onToneChanged={() => setToneVersion((current) => current + 1)} />
                              {/* Results of a whole-document analysis, shown once: in the first content chapter's column. */}
                              {section.position === visible.find((item) => item.type === "TEMAT")?.section.position && prResults}
                            </div>
                          )}
                          {(countries.length > 0 || groups.length > 0 || adjectiveOnly.length > 0) && (
                            <div aria-label="Państwa rozdziału" style={{ marginTop: 6, display: "flex", flexWrap: "wrap", gap: 6, alignItems: "baseline" }}>
                              <strong style={{ fontSize: "0.85em" }}>Państwa:</strong>
                              {countries.map((country) => (
                                <span key={country} title="Państwo wspomniane w rozdziale"
                                  style={{ fontSize: "0.85em", padding: "0 6px", borderRadius: 3, background: "#fde68a" }}>
                                  <ElementMenu docId={id} chapter={{ position: section.position, title: section.title }}
                                    element="Państwa rozdziału" name={country}
                                    actions={countrySearchActions(country)}>🌍 {country}</ElementMenu>
                                </span>
                              ))}
                              {adjectiveOnly.map((item) => (
                                <span key={item.name} title={`Tylko przymiotnik: ${item.variants.join(", ")} (×${item.count})`}
                                  style={{ fontSize: "0.85em", padding: "0 6px", borderRadius: 3, ...SOFT_COUNTRY_STYLE }}>
                                  <ElementMenu docId={id} chapter={{ position: section.position, title: section.title }}
                                    element="Państwa rozdziału (przymiotnik)" name={item.name}
                                    actions={countrySearchActions(item.name)}>🌍 {item.name}</ElementMenu>
                                </span>
                              ))}
                              {groups.map((group) => (
                                <span key={group.name} title={`Grupa państw: ${group.members.join(", ")}`}
                                  style={{ fontSize: "0.85em", padding: "0 6px", borderRadius: 3, background: "#fde68a", border: "1px dashed #d97706" }}>
                                  <ElementMenu docId={id} chapter={{ position: section.position, title: section.title }}
                                    element="Grupa państw" name={group.name} details={[["Państwa", group.members.join(", ")]]}>
                                    🌍 {group.name} ({group.members.join(", ")})
                                  </ElementMenu>
                                </span>
                              ))}
                            </div>
                          )}
                          {glossary && <ChapterGlossary glossary={glossary} section={section}
                            active={glossaryPhrase} onHighlight={highlightGlossary}
                            showOriginal={showOriginal} onShowOriginal={setShowOriginal} />}
                          {id && <ChapterRegionDictionary documentId={id} position={section.position} info={regionInfo}
                            apiUrl={apiUrl} apiKey={apiKey ?? ""}
                            onChanged={() => { setRegionVersion((current) => current + 1); void refreshChapters(section.position); }} />}
                          {loadingEntities &&<small style={{ color: "#64748b" }}>Wczytuję encje…</small>}
                          {!loadingEntities && !entitiesMissing && count === 0 && entityData?.has_entities !== false && (
                            <small style={{ color: "#64748b" }}>Brak encji w tym rozdziale.</small>
                          )}
                        </div>
                      </div>
                    )}
                  </section>
                ))}
                {visible.length === 0 && !loadError && sections.length > 0 && (
                  <p style={{ color: "#667" }}>Żaden rozdział nie spełnia filtrów.</p>
                )}
              </div>
            )}
          />}
          </PrAnalysisPanel>
        </main>
      </div>
    </div>
  );
};

export default NerChapters;
