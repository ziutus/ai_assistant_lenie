import ElementMenu from "../ElementMenu/elementMenu";
import { countrySearchActions } from "../../utils/countryActions";
import { useElementMenu } from "../ElementMenu/elementMenu";
import { ordinaryPlaceCount, PLACE_KIND_LABELS } from "../../utils/placeKinds";
import React from "react";
import CountryDetectionHistory from "../CountryDetectionHistory/countryDetectionHistory";
import ChapterSourcesPanel from "../ChapterSourcesPanel/chapterSourcesPanel";
import "./entitiesPanel.css";
import actionStyles from "./documentActions.module.css";
import axios from "axios";
import { Link } from "react-router-dom";
import { AuthorizationContext } from "../../context/authorizationContext";
import { copyText } from "../../utils/copyText";
import { DEBUG_DATA_LABEL, type DebugData } from "../../utils/debugData";
import { conceptExpansions, entityDescription, KIND_LABELS } from "../../utils/entityHighlight";
import ConceptRegistryDialog from "../ConceptRegistryDialog/conceptRegistryDialog";
import { describeRequestError } from "../../utils/requestError";
import { probeBackend } from "../../utils/backendProbe";
import { attributionBadge, type AttributionCounts } from "../../utils/sourceAttribution";
import { isModelUnavailable, modelOptionText, type ModelOption } from "../../utils/modelDetails";
import type { CountryTag } from "../CountryMap/countryMap";
import InfoTip from "../InfoTip";
import SkillHint from "../SkillHint";
import RejectedPlaces from "./rejectedPlaces";
import EntityResearchDialog from "./entityResearchDialog";
import { emptySearchCriteria, explicitSearchParams } from "../../utils/searchCriteria";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import OrganizationMergePreview, { type MergePreviewData } from "./organizationMergePreview";
import OrganizationCountryForm from "./organizationCountryForm";
import OrganizationGroups from "./organizationGroups";
import type { OrganizationSeat } from "../../utils/organizationCountry";
import { ANALYSIS_CHANGED_EVENT } from "../../utils/analysisProgress";
import { hostileActionLines, hostileActionSummary, type HostileAction } from "../../utils/hostileActions";
import DocumentRelationProposals from "../DocumentRelationProposals/documentRelationProposals";

type CountryMode = "none" | "local" | "remote";
type CountryModeStatus = { global_mode: CountryMode; document_mode: CountryMode | null; local_available: boolean };

async function documentRequestError(err: unknown, operation: string, apiUrl: string, docId: number | string, startedAt: number) {
  const info = describeRequestError(err, operation, { startedAt, context: { Dokument: docId } });
  if (axios.isAxiosError(err) && !err.response) {
    info.details += `\n${(await probeBackend(apiUrl)).join("\n")}`;
  }
  return info;
}

function CountryModeControls({ docId }: { docId: number | string }) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [status, setStatus] = React.useState<CountryModeStatus | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState<ReturnType<typeof describeRequestError> | null>(null);
  const url = `${apiUrl}/document/${docId}/countries/llm_mode`;
  React.useEffect(() => {
    let active = true;
    const load = async () => {
      const startedAt = Date.now();
      try {
        const { data } = await axios.get(url, { headers: { "x-api-key": apiKey ?? "" } });
        if (active && data?.global_mode) setStatus(data);
      } catch (err) {
        console.error("Country mode settings", err);
        const info = await documentRequestError(err, "Nie udało się pobrać ustawień automatu państw", apiUrl, docId, startedAt);
        if (active) setError(info);
      }
    };
    void load();
    return () => { active = false; };
  }, [url, apiUrl, apiKey, docId]);
  const save = async (global: boolean, value: string) => {
    setSaving(true); setError(null);
    const startedAt = Date.now();
    try {
      await axios.put(global ? `${apiUrl}/countries/llm_mode` : url, { mode: value || null }, { headers: { "x-api-key": apiKey ?? "" } });
      const { data } = await axios.get(url, { headers: { "x-api-key": apiKey ?? "" } });
      setStatus(data);
    } catch (err) {
      console.error("Country mode settings", err);
      setError(await documentRequestError(err, "Nie udało się zapisać ustawień automatu państw", apiUrl, docId, startedAt));
    } finally { setSaving(false); }
  };
  const labels = { none: "bez LLM", local: `lokalny LLM${status?.local_available ? "" : " (jeszcze niedostępny – działa jak bez LLM)"}`, remote: "zdalny LLM" };
  const options = () => (Object.keys(labels) as CountryMode[]).map(mode => <option key={mode} value={mode}>{labels[mode]}</option>);
  return <div style={{ fontSize: "0.85em", marginTop: 8 }}>
    {status && <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
      <label>Automat państw – ten dokument <select disabled={saving} value={status.document_mode ?? ""} onChange={e => void save(false, e.target.value)}>
        <option value="">jak globalnie ({labels[status.global_mode]})</option>{options()}
      </select></label>
      <label>domyślnie dla wszystkich <select disabled={saving} value={status.global_mode} onChange={e => void save(true, e.target.value)}>{options()}</select></label>
    </div>}
    {status && <p>Działa po wykryciu osób i miejsc, gdy dokument nie ma jeszcze państw. Bez LLM: tylko państwa z co najmniej 5 wzmiankami. Przycisk Wykryj państwa zawsze używa zdalnego modelu.</p>}
    {error && <div role="alert">{error.summary}<RequestErrorDetails details={error.details} /></div>}
  </div>;
}

// NER entities detected in the document (backend: GET/POST /website_entities,
// table document_entities — see docs/ner-integration-plan.md).

export type EntityRelevance = "central" | "related" | "figurative";

export interface EntityItem {
  relevance?: EntityRelevance;
  id?: number;
  text: string;
  count: number;
  // Reviewer-approved description (eventName entities only).
  description?: string | null;
  related_organizations?: { text: string; organization_id?: number }[];
  /** Event names only: the registry event this name is linked to for this document (null = not linked). */
  registry_event?: { id: number; title: string; status: string; surface: string } | null;
  // The registry concept a conceptName chip is linked to for this document (null = not linked yet).
  registry_concept?: { id: number; name: string; surface: string; expansion_pl?: string | null; expansion_en?: string | null } | null;
  // Who attacks whom, when the concept is a hostile action and the sentence names the countries.
  hostile_actions?: HostileAction[];
  // Original NER category. Required when a combined "Miejsca" chip is
  // excluded, so a placeName rule does not turn into a wildcard rule.
  entity_type?: "persName" | "orgName" | "geogName" | "placeName";
  // True when country_gazetteer recognizes this entity's text as a country
  // name (geogName/placeName/orgName only) — geogName/placeName/orgName
  // country mentions are hidden from "Miejsca"/"Organizacje" here since the
  // reader's own "Państwa" block (kraj-* tags, LLM-vetted) already covers them.
  is_country?: boolean;
  // Surface forms seen in the text ("Kijów", "Kijowa") — used server-side for
  // chapter-scoped filtering; not rendered
  variants?: string[];
  // Surface forms actually matched in the selected reader chapter.
  chapter_variants?: string[];
  // Linear infrastructure match (Overpass/OSM, infra_geometries cache) —
  // geojson is a MultiLineString drawn on the reader map
  pipeline?: {
    kind: string;
    substance?: string | null;
    name?: string | null;
    geojson?: { type: string; coordinates: [number, number][][] } | null;
  };
  // Stage-3 place verification (geogName/placeName only): absent = not checked,
  // true = accepted geocoder result; false includes proposals awaiting human review.
  place_verification_status?: "needs_review" | "confirmed" | "rejected" | null;
  place_review_reason?: string | null;
  // Countries the place mention lists ("Pakistanem Afganistanem"); offered by the "Podziel" menu entry.
  split_suggestion?: string[];
  // Wikipedia article of the place from the cross-document place registry (/places).
  wikipedia_url?: string;
  proposed_geocode_id?: number;
  proposed_display_name?: string | null;
  proposed_lat?: number | null;
  proposed_lon?: number | null;
  verified?: boolean;
  lat?: number | null;
  lon?: number | null;
  display_name?: string;
  // Historical state or territory (Jugosławia, ZSRR...) resolved from the
  // curated gazetteer, not by the geocoder (library/historical_state_gazetteer.py).
  historical?: { year_from: number; year_to: number; successors: string };
  // Stage-4 person resolution (persName only): present when linked to a Person
  link_id?: number;
  person_id?: number;
  canonical_name?: string;
  person_description?: string | null;
  person_long_description_excerpt?: string | null;
  wikidata_qid?: string | null;
  confidence?: string;
  // Organization classified as an explicitly cited information source.
  information_source_id?: number;
  source_evidence?: string | null;
  // The information source record behind a cited source (library/organization_source_sync.py).
  information_source_name?: string;
  information_source_type?: string | null;
  information_source_domain?: string | null;
  information_source_description?: string | null;
  // How the text attributes the source: anonymous / official / leaked_document / unspecified (null = not evaluated).
  source_role?: string | null;
  source_attribution?: string | null;
  source_attribution_counts?: AttributionCounts;
  source_attribution_method?: string | null;
  // Global organization registry (orgName only) — present once resolved
  // (library/organization_registry.py). Lets the editor offer "Połącz z…".
  organization_id?: number;
  organization_link_id?: number;
  organization_review_status?: string;
  // Short explanation shown as a tooltip (e.g. "EDF — francuski operator
  // energetyczny") — Organization.description, edited via PATCH /organizations/<id>.
  organization_description?: string | null;
  // Registry type and "based_in" countries of the organization — drive the grouping by country.
  organization_type?: string | null;
  organization_countries?: OrganizationSeat[];
  // External pages of the registry organization ({url, label}); the first *.wikipedia.org one is also
  // exposed as wikipedia_url so the chip shows the same 📖 link a place has.
  organization_links?: { url: string; label: string }[];
  // Rule-detected physical facility, built from a type phrase and a place.
  facility_type?: string;
  place_kind?: string;
  base_mentions?: { kind: string; count: number }[];
  place_name?: string | null;
  facility_description?: string | null;
  operator_name?: string | null;
  source_url?: string | null;
}

function displayedPlaces(places: EntityItem[], facilities: EntityItem[] = []): EntityItem[] {
  return [
    ...places.map((item) => ({
      ...item, count: ordinaryPlaceCount(item),
    })).filter((item) => item.count > 0 || !item.base_mentions?.length),
    ...facilities.filter((item) => item.place_kind),
  ];
}

export interface EntitiesByType {
  persName: EntityItem[];
  orgName: EntityItem[];
  geogName: EntityItem[];
  placeName: EntityItem[];
  facility?: EntityItem[];
  // Added by hand from selected text (SelectionEntityMenu) or by retyping a mislabelled entity.
  eventName?: EntityItem[];
  productName?: EntityItem[];
  // A concept or ideology ("Ciemne oświecenie"), hand-marked; its canonical entry lives in /concepts.
  conceptName?: EntityItem[];
  ethnicGroup?: EntityItem[];
}

type ManualTarget = "persName" | "orgName" | "placeName" | "productName" | "eventName" | "conceptName";

// Kinds the /ner/:id page can highlight; also what "Podświetl w tekście" reports back.
export type ShownInTextKind = "persName" | "orgName" | "place" | "event" | "product" | "concept" | "ethnicGroup";

interface PersonSearchResult {
  id: number;
  canonical_name: string;
  description: string | null;
  wikidata_qid: string | null;
  aliases: string[];
}

interface OrganizationSearchResult {
  id: number;
  canonical_name: string;
  aliases: string[];
  document_count: number;
}

interface EntityEnrichmentJob {
  id: string;
  status: "queued" | "running" | "done" | "failed" | "cancel_requested" | "cancelled";
  progress?: { stages?: Record<string, { label: string; current: number; total: number }> } | null;
  error?: string | null;
}

const REVIEW_REASONS = [
  { code: "not_a_person", label: "To nie jest osoba ani miejsce" },
  { code: "misread_name", label: "Błędnie odczytana nazwa" },
  { code: "fictional_or_collective", label: "Osoba fikcyjna lub zbiorowa" },
  { code: "organization_as_person", label: "Organizacja rozpoznana jako osoba" },
  { code: "duplicate_person", label: "Duplikat innej osoby" },
  { code: "wrong_person", label: "Wskazano niewłaściwą osobę" },
  { code: "irrelevant", label: "Encja nieistotna dla dokumentu" },
  { code: "other", label: "Inny powód" },
] as const;

const chipStyle: React.CSSProperties = {
  display: "inline-block",
  padding: "2px 8px",
  margin: "2px 4px 2px 0",
  borderRadius: "10px",
  background: "#e8eef7",
  border: "1px solid #b9c8de",
  fontSize: "0.85em",
};

const chipActionStyle: React.CSSProperties = {
  cursor: "pointer",
  marginLeft: 4,
  border: "none",
  background: "transparent",
  padding: 0,
  fontSize: "1em",
  lineHeight: 1,
};

// Vertical placement of a floating menu opened at `y`: below the point when it fits, otherwise above
// when there is more room there; `maxHeight` makes it scroll instead of leaving the window.
export function placeMentionMenu(y: number, contentHeight: number, viewportHeight: number): { top: number; maxHeight: number } {
  const margin = 8;
  const below = viewportHeight - y - margin;
  const above = y - margin;
  if (contentHeight <= below || below >= above) return { top: Math.max(margin, y), maxHeight: Math.max(below, 80) };
  const height = Math.min(contentHeight, above);
  return { top: Math.max(margin, y - height), maxHeight: above };
}

interface MenuEntry {
  label: string;
  action?: () => void;
  // Navigation entry (rendered as a router link) instead of an in-panel action.
  to?: string;
  // With `to`: open the page in a new browser tab (a plain link) so the reviewed text stays where it is.
  newTab?: boolean;
  // Submenu: the entry expands in place (no flyout, so it works on touch screens).
  children?: MenuEntry[];
}

const retypeSubmenu = (children: MenuEntry[]): MenuEntry[] =>
  children.length ? [{ label: "Zmień na…", children }] : [];

const entityLabel = (item: EntityItem): string =>
  item.person_id != null && item.canonical_name && item.confidence !== "manual_review"
    ? item.canonical_name : item.text;

// First two entries of every entity menu: copy the name, then search it on Google (new tab).
const baseMenuEntries = (text: string): MenuEntry[] => [
  { label: "Kopiuj nazwę", action: () => void copyText(text) },
  { label: "Szukaj w Google", to: `https://www.google.com/search?q=${encodeURIComponent(text)}`, newTab: true },
];

// Tooltip for a chip that is a cited source: "gazeta · telegraph.co.uk · opis".
const sourceTitleOf = (item: EntityItem): string | undefined => {
  if (item.information_source_id == null) return undefined;
  const title = [
    item.information_source_type,
    item.information_source_domain,
    item.information_source_description ?? item.organization_description,
  ].filter(Boolean).join(" · ");
  return title || undefined;
};

const RELEVANCE_OPTIONS = [
  { value: "central", label: "Główny temat", title: "Bezpośrednio dotyczy głównego tematu dokumentu" },
  { value: "related", label: "Pośrednio", title: "Pośredni związek z tematem dokumentu" },
  { value: "figurative", label: "Przenośnie", title: "Wzmianka przenośna; miejsce nie jest pokazywane na mapie" },
] as const;

export const EntityChips = ({
  label,
  items,
  linkPersons,
  linkInformationSources,
  linkOrganizations,
  searchUnresolvedPersons,
  actions,
  highlightMode,
  onHighlight,
  menuActions,
  nameOf,
  noteOf,
}: {
  label?: string;
  items: EntityItem[];
  // Display-only overrides: the name shown on the chip and a short muted note after it.
  nameOf?: (item: EntityItem, name: string) => string;
  noteOf?: (item: EntityItem) => string;
  // Resolved persons (person_id) become links to /persons/:id — used by the reader view.
  linkPersons?: boolean;
  linkInformationSources?: boolean;
  // Resolved organizations (organization_id) become links to /organizations/:id
  // — used by the reader view. Skipped when the chip is already a cited
  // information source link (linkInformationSources takes priority).
  linkOrganizations?: boolean;
  // Unresolved persons link to the registry search (/persons?q=) — stage 4
  // may not have run for the document yet, but the name is still searchable.
  searchUnresolvedPersons?: boolean;
  // Edit-mode buttons rendered inside each chip — used by the editor panel.
  actions?: (item: EntityItem) => React.ReactNode;
  menuActions?: (item: EntityItem) => MenuEntry[];
  // When true, every chip becomes a click-to-highlight button (calls
  // onHighlight instead of navigating) — used by the reader's mode toggle.
  highlightMode?: boolean;
  onHighlight?: (item: EntityItem) => void;
}) => {
  const [openMenu, setOpenMenu] = React.useState<string | null>(null);
  const menuRef = React.useRef<HTMLSpanElement>(null);
  const panelRef = React.useRef<HTMLSpanElement>(null);
  const [openSub, setOpenSub] = React.useState<string | null>(null);
  // Keeps a long menu on screen: opens upwards when there is more room above,
  // scrolls when it fits neither way, and right-aligns near the right edge.
  const [placement, setPlacement] = React.useState<{ up: boolean; right: boolean; maxHeight?: number }>(
    { up: false, right: false });
  const triggerRef = React.useRef<HTMLButtonElement | null>(null);
  React.useEffect(() => {
    if (openMenu === null) return;
    const outside = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) setOpenMenu(null);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpenMenu(null);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [openMenu]);
  React.useEffect(() => setOpenMenu(null), [items, menuActions]);
  React.useEffect(() => setOpenSub(null), [openMenu]);
  React.useLayoutEffect(() => {
    const panel = panelRef.current;
    const chip = menuRef.current;
    if (openMenu === null || !panel || !chip) return;
    const chipRect = chip.getBoundingClientRect();
    const below = window.innerHeight - chipRect.bottom - 8;
    const above = chipRect.top - 8;
    const height = panel.scrollHeight;
    const up = height > below && above > below;
    const room = up ? above : below;
    const next = {
      up,
      right: chipRect.left + panel.offsetWidth > window.innerWidth - 8,
      maxHeight: height > room ? Math.max(room, 120) : undefined,
    };
    setPlacement((prev) => (prev.up === next.up && prev.right === next.right && prev.maxHeight === next.maxHeight
      ? prev : next));
  }, [openMenu, openSub]);
  if (!items.length) {
    return null;
  }
  const labelOf = (item: EntityItem) => nameOf ? nameOf(item, entityLabel(item)) : entityLabel(item);
  const alphabeticalItems = [...items].sort((a, b) => labelOf(a).localeCompare(labelOf(b), "pl"));
  return (
    <div style={{ marginTop: "6px" }}>
      {label && <><strong>{label}:</strong>{" "}</>}
      {alphabeticalItems.map((item) => {
        const displayLabel = labelOf(item);
        const note = noteOf?.(item);
        const key = `${item.entity_type ?? ""}:${item.id ?? item.text}`;
        const entries = menuActions
          ? [...baseMenuEntries(displayLabel), ...menuActions(item)]
          : [];
        const menuOpen = openMenu === key;
        const isResolvedPerson = item.person_id != null;
        const personTitle = isResolvedPerson
          ? [item.canonical_name, entityDescription(item), item.wikidata_qid, item.confidence]
              .filter(Boolean)
              .join(" | ")
          : undefined;
        const facilityTitle = item.facility_description
          ? [item.text, item.facility_description, item.operator_name && `Operator: ${item.operator_name}`]
              .filter(Boolean)
              .join(" | ")
          : undefined;
        const historicalTitle = item.historical
          ? `Państwo historyczne (${item.historical.year_from}–${item.historical.year_to}). Następcy: ${item.historical.successors}`
          : undefined;
        const isDimmed = item.verified === false && item.place_verification_status !== "needs_review";
        const chipContent = (
          <>
            {entries.length ? (
              <button type="button" aria-label={displayLabel} aria-haspopup="menu" aria-expanded={menuOpen}
                style={{ border: 0, background: "transparent", padding: 0, color: "inherit", font: "inherit", cursor: "pointer" }}
                onClick={(event) => { triggerRef.current = event.currentTarget; setOpenMenu(menuOpen ? null : key); }}>
                {displayLabel}
              </button>
            ) : displayLabel}
            {note && <span style={{ color: "#667" }}> · {note}</span>}
            {item.wikipedia_url && (
              <a href={item.wikipedia_url} target="_blank" rel="noopener noreferrer" title="Artykuł w Wikipedii"
                aria-label={`Wikipedia: ${displayLabel}`} style={{ textDecoration: "none" }}> 📖</a>
            )}
            {item.place_kind === "pipeline" && <span style={{ color: "#667" }}> · {PLACE_KIND_LABELS.pipeline}</span>}
            {item.pipeline && <span title={`Rurociąg (${item.pipeline.substance ?? "?"}) — dane © OpenStreetMap`}> 🛢️</span>}
            {(item.organization_description || item.information_source_description) && (
              <span title={item.information_source_description ?? item.organization_description ?? undefined}
                style={{ color: "#667" }}> ℹ️</span>
            )}
            {item.facility_description && <span title={facilityTitle} style={{ color: "#667" }}> ℹ️</span>}
            {item.place_verification_status === "needs_review" && <span style={{ color: "#92400e" }}>
              {" "}Wymaga potwierdzenia
              {item.proposed_display_name && <span style={{ display: "block" }}>
                Propozycja lokalizacji: {item.proposed_display_name}
              </span>}
            </span>}
            {item.verified === true && !item.historical && <span style={{ color: "#2e7d43" }}> ✓</span>}
            {item.historical && <span style={{ color: "#a86a0a" }}> 🕰️</span>}
            {isResolvedPerson && (
              <span style={{ color: item.confidence === "manual_review" ? "#b45309" : "#1d5ca8" }}>
                {" "}{item.confidence === "manual_review" ? "?" : "✓"}
              </span>
            )}
            {item.registry_event && (
              <span style={{ color: "#2e7d43" }} title={`W rejestrze wydarzeń: #${item.registry_event.id} ${item.registry_event.title}`}> 🔗</span>
            )}
            {item.registry_concept && (
              <span style={{ color: "#2e7d43" }} title={`W rejestrze pojęć: #${item.registry_concept.id} ${item.registry_concept.name}`}> 🔗</span>
            )}
            {(() => {
              const badge = item.information_source_id != null
                ? attributionBadge(
                    item.source_attribution, item.source_attribution_counts, item.source_attribution_method,
                    item.source_role,
                  )
                : null;
              return badge && (
                <span title={badge.title} data-testid="source-attribution"
                  style={{ marginLeft: 4, padding: "0 5px", borderRadius: 3, fontSize: "0.85em",
                    background: badge.background, color: badge.color }}>
                  {badge.text}
                </span>
              );
            })()}
            {item.count > 1 && <span style={{ color: "#667" }}> ×{item.count}</span>}
            {hostileActionLines(item.hostile_actions ?? []).map((line) => (
              <span key={line.text} title={line.title} data-testid="hostile-action"
                style={{ display: "block", fontSize: "0.85em", color: "#7a2e2e" }}>{line.text}</span>
            ))}
            {actions && actions(item)}
          </>
        );
        const chip = (
          <span
            key={key}
            ref={menuOpen ? menuRef : undefined}
            className={`entity-chip entity-chip--${item.relevance ?? "central"}`}
            style={{
              ...chipStyle,
              position: "relative",
              ...(isDimmed ? { background: "#e8eef78c", border: "1px solid #b9c8de8c" } : {}),
              ...(item.verified === true ? { background: "#e6f4ea", border: "1px solid #7cb98a" } : {}),
              ...(item.historical ? { background: isDimmed ? "#fdf3e18c" : "#fdf3e1",
                border: isDimmed ? "1px solid #d9a4418c" : "1px solid #d9a441" } : {}),
              ...(isResolvedPerson ? { background: isDimmed ? "#e3edf98c" : "#e3edf9",
                border: isDimmed ? "1px solid #7ba3d08c" : "1px solid #7ba3d0" } : {}),
              ...(item.relevance && item.relevance !== "central" ? { background: undefined, border: undefined } : {}),
            }}
            title={[(item.relevance && item.relevance !== "central"
              ? RELEVANCE_OPTIONS.find((option) => option.value === item.relevance)?.title : undefined)
              ?? historicalTitle ?? personTitle
              ?? sourceTitleOf(item)
              ?? item.organization_description
              ?? conceptExpansions(item.registry_concept)
              ?? facilityTitle
              ?? (item.place_verification_status === "needs_review" ? "Wymaga potwierdzenia" : undefined)
              ?? (item.verified === true ? item.display_name : item.verified === false ? "Geokoder nie potwierdził tego miejsca" : undefined),
              item.related_organizations?.length
                ? `Powiązane: ${item.related_organizations.map((org) => org.text).join(", ")}` : undefined,
            ].filter(Boolean).join("\n") || undefined}
          >
            {isDimmed ? <span style={{ opacity: 0.55 }}>{chipContent}</span> : chipContent}
            {menuOpen && entries.length > 0 && (
              <span role="menu" ref={panelRef} aria-label={`Działania: ${displayLabel}`}
                style={{ position: "absolute", ...(placement.up ? { bottom: "100%" } : { top: "100%" }),
                  ...(placement.right ? { right: 0 } : { left: 0 }), zIndex: 10, padding: 4,
                  background: "white", border: "1px solid #b9c8de", borderRadius: 6, minWidth: 230,
                  maxWidth: "calc(100vw - 16px)", maxHeight: placement.maxHeight, overflowY: "auto",
                  boxShadow: "0 2px 8px #0002" }}>
                {entries.map((entry) => {
                  const itemStyle: React.CSSProperties = { display: "block", width: "100%", textAlign: "left",
                    padding: "6px 8px", boxSizing: "border-box" };
                  if (entry.to) {
                    return (
                      <a key={entry.label} role="menuitem" href={entry.to} target="_blank" rel="noopener noreferrer"
                        onClick={() => setOpenMenu(null)} style={{ ...itemStyle, color: "inherit", textDecoration: "none" }}>
                        {entry.label}
                      </a>
                    );
                  }
                  if (entry.children) {
                    const subOpen = openSub === entry.label;
                    return (
                      <React.Fragment key={entry.label}>
                        <button type="button" role="menuitem" aria-haspopup="menu" aria-expanded={subOpen}
                          style={{ ...itemStyle, background: "transparent", border: 0, cursor: "pointer" }}
                          onClick={() => setOpenSub(subOpen ? null : entry.label)}>
                          {entry.label} {subOpen ? "▾" : "▸"}
                        </button>
                        {subOpen && entry.children.map((child) => (
                          <button key={child.label} type="button" role="menuitem"
                            style={{ ...itemStyle, paddingLeft: 24, background: "transparent", border: 0,
                              cursor: "pointer" }}
                            onClick={() => { setOpenMenu(null); child.action?.(); }}>
                            {child.label}
                          </button>
                        ))}
                      </React.Fragment>
                    );
                  }
                  return (
                    <button key={entry.label} type="button" role="menuitem"
                      style={{ ...itemStyle, background: "transparent", border: 0, cursor: "pointer" }}
                      onClick={() => { setOpenMenu(null); entry.action?.(); }}>
                      {entry.label}
                    </button>
                  );
                })}
              </span>
            )}
          </span>
        );
        if (entries.length) return chip;
        if (highlightMode && onHighlight) {
          return (
            <button
              key={item.text}
              type="button"
              onClick={() => onHighlight(item)}
              title="Podświetl w tekście rozdziału"
              style={{ border: "none", background: "none", padding: 0, cursor: "pointer", textAlign: "left" }}
            >
              {chip}
            </button>
          );
        }
        if (linkPersons && isResolvedPerson) {
          return (
            <Link key={item.text} to={`/persons/${item.person_id}`} style={{ textDecoration: "none" }}>
              {chip}
            </Link>
          );
        }
        if (linkInformationSources && item.information_source_id != null) {
          return (
            <Link
              key={item.text}
              to={`/information-sources?id=${item.information_source_id}`}
              style={{ textDecoration: "none" }}
              title={item.source_evidence ?? "Źródło cytowane w dokumencie"}
            >
              {chip}
            </Link>
          );
        }
        if (linkOrganizations && item.organization_id != null && item.information_source_id == null) {
          return (
            <Link
              key={item.text}
              to={`/organizations/${item.organization_id}`}
              style={{ textDecoration: "none" }}
              title={item.organization_description ?? "Otwórz w rejestrze organizacji"}
            >
              {chip}
            </Link>
          );
        }
        if (item.source_url) {
          return (
            <a
              key={item.text}
              href={item.source_url}
              target="_blank"
              rel="noreferrer"
              style={{ textDecoration: "none" }}
              title="Otwórz źródło i więcej informacji o obiekcie"
            >
              {chip}
            </a>
          );
        }
        if (searchUnresolvedPersons && !isResolvedPerson) {
          return (
            <Link
              key={item.text}
              to={`/persons?q=${encodeURIComponent(item.text)}`}
              style={{ textDecoration: "none" }}
              title="Szukaj w rejestrze osób"
            >
              {chip}
            </Link>
          );
        }
        return chip;
      })}
    </div>
  );
};

type StoredDescriptionText = { position: number; title?: string; wholeDocument: boolean };

const EntitiesPanel = ({
  docId,
  externalDisabled = false,
  onBusyChange,
  onEntitiesChanged,
  onNerRefreshed,
  onDocumentReopened,
  countries: providedCountries,
  hideCountriesRow = false,
  headerExtra,
  actionGroups,
  refreshKey = 0,
  chapterRenderer,
  onShowInText,
  onDescribeEvent,
  onLinkEvent,
  onLinkConcept,
  onMergeProducts,
  mentionMenu,
  onMentionMenuClose,
  onDebugData: hostDebugData,
}: {
  docId?: string | number;
  // A click on a highlighted mention in the text (the /ner/:id page): opens the same action menu a
  // chip has, at the click point. The host passes a fresh object per click and clears it on close.
  mentionMenu?: {
    item: EntityItem; kind: "persName" | "orgName" | "place" | "concept" | "event" | "product" | "ethnicGroup"; x: number; y: number; chapterPersons?: EntityItem[];
    storedText?: StoredDescriptionText;
  } | null;
  onMentionMenuClose?: () => void;
  onDebugData?: (data: DebugData) => void;
  // When set, every chip menu offers "Podświetl w tekście" and calls this with the chip's entity
  // and its kind (the /ner/:id page marks that entity's mentions in the transcript).
  onShowInText?: (item: EntityItem, kind: ShownInTextKind) => void;
  // Page-owned dialogs the event and product menus open (the panel has no form for them): an event's
  // description dialog and the form that folds several spellings of a product into one.
  onDescribeEvent?: (item: EntityItem) => void;
  // Promotes the name of an event marked in the text to the registry of world events (link or create).
  onLinkEvent?: (item: EntityItem) => void;
  // Promotes a concept marked in the text to the registry of concepts (link or create with a description).
  onLinkConcept?: (item: EntityItem) => void;
  onMergeProducts?: (item: EntityItem) => void;
  // Chapter mode (the /ner/:id page): the host draws the entity groups itself, once per
  // chapter, through renderGroups(), so every chip keeps this panel's action menus and
  // dialogs. Dialogs then dock to the bottom of the window because the chips can be far
  // above the panel's end. Without it the panel renders its usual document-level groups.
  chapterRenderer?: (renderGroups: (source: Partial<EntitiesByType> | null | undefined,
    storedText?: StoredDescriptionText, chapterSources?: { text: string; refreshKey: number }) => React.ReactNode) => React.ReactNode;
  // Bump to force a full reset + refetch for the same document (e.g. after the
  // editor reopened it, which deletes all derived entities server-side).
  refreshKey?: number;
  externalDisabled?: boolean;
  onBusyChange?: (busy: boolean) => void;
  // Fires after a successful refresh/delete/merge/exclude — lets a host page
  // that keeps its own copy of this document's entities (e.g. read.tsx's
  // chapter-scoped sidebar) know it should refetch too.
  onEntitiesChanged?: () => void;
  onNerRefreshed?: () => void;
  // The NER page can offer to discard derived data and retry detection.
  onDocumentReopened?: () => void;
  // kraj-* tags (country_gazetteer + extract_countries_hybrid, LLM-vetted),
  // scoped by the caller (read.tsx passes the chapter- or document-level
  // list) — rendered as the first block, ahead of Osoby. When omitted, use
  // the document-level countries returned by GET /website_entities.
  countries?: CountryTag[];
  // Single-chapter review (/ner/:id/:n) draws its own per-chapter "Państwa" row, so the document-wide row of
  // kraj-* tags (which can name a country the chapter never mentions) is left out there. The countries are
  // still loaded and used by the empty-state check.
  hideCountriesRow?: boolean;
  // Page-owned controls drawn at the end of the header row (e.g. the whole-document / single-chapter switch on /ner/:id).
  headerExtra?: React.ReactNode;
  // Page-owned actions (/ner/:id), placed among the panel's own buttons in the one header row: `detection` after
  // "Wykryj państwa", `analysis` before the geopolitics button, `text` before "Edytuj"; `status` goes under the row.
  actionGroups?: {
    first?: React.ReactNode; detection?: React.ReactNode; analysis?: React.ReactNode; text?: React.ReactNode;
    last?: React.ReactNode; status?: React.ReactNode;
  };
}) => {
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const [entities, setEntities] = React.useState<EntitiesByType | null>(null);
  const [isRefreshing, setIsRefreshing] = React.useState(false);
  const [reopenFor, setReopenFor] = React.useState<string | number | null>(null);
  const reopenTitleId = React.useId();
  const reopenDetailsId = React.useId();
  const showReopenDialog = React.useCallback((dialog: HTMLDialogElement | null) => {
    if (!dialog) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  }, []);
  const [isDetectingCountries, setIsDetectingCountries] = React.useState(false);
  const [detectionId, setDetectionId] = React.useState<number>();
  // The automatic-detection settings stay hidden until "Wykryj państwa" is pressed for this document.
  const [countrySettingsDocId, setCountrySettingsDocId] = React.useState<number | string>();
  const [isProposingGeopolitics, setIsProposingGeopolitics] = React.useState(false);
  const [relationProposalsKey, setRelationProposalsKey] = React.useState(0);
  const [fetchedCountries, setFetchedCountries] = React.useState<CountryTag[]>([]);
  const countries = providedCountries ?? fetchedCountries;
  const [enrichmentJob, setEnrichmentJob] = React.useState<EntityEnrichmentJob | null>(null);
  const [message, setMessageText] = React.useState("");
  // Technical details of the last failed request (see utils/requestError.ts);
  // any plain message clears them so a stale block never sits under new text.
  const [messageDetails, setMessageDetails] = React.useState("");
  const setMessage = (text: string) => {
    setMessageText(text);
    setMessageDetails("");
  };
  const reportError = (
    error: unknown,
    operation: string,
    options: { startedAt?: number } = {},
  ) => {
    const info = describeRequestError(error, operation, { ...options, context: { Dokument: docId } });
    setMessageText(info.summary);
    setMessageDetails(info.details);
  };
  // Set when the last NER refresh found ner_service unreachable (backend:
  // web_documents.ner_unavailable_at) — lets us warn instead of implying
  // "no entities" when the real cause was a dead service.
  const [nerUnavailableAt, setNerUnavailableAt] = React.useState<string | null>(null);
  // miejsce-* tags of Document.tags (summary of verified places), read-only.
  const [placeTags, setPlaceTags] = React.useState<string[]>([]);
  const [editMode, setEditMode] = React.useState(false);
  // Phones only: the long list of whole-document buttons starts folded on the per-chapter page.
  const [actionsOpen, setActionsOpen] = React.useState(false);
  const [researchFor, setResearchFor] = React.useState<{
    item: EntityItem; kind: "person" | "place" | "organization"; storedText?: StoredDescriptionText;
  } | null>(null);
  // "To inna osoba…" flow: chip whose person link is being re-pointed
  const [mergeFor, setMergeFor] = React.useState<EntityItem | null>(null);
  const [searchQ, setSearchQ] = React.useState("");
  const [searchResults, setSearchResults] = React.useState<PersonSearchResult[]>([]);
  // "Połącz z…" flow (orgName): chip being merged into another organization
  const [orgMergeFor, setOrgMergeFor] = React.useState<EntityItem | null>(null);
  const [orgSearchQ, setOrgSearchQ] = React.useState("");
  const [orgSearchResults, setOrgSearchResults] = React.useState<OrganizationSearchResult[]>([]);
  // "Połącz z innym miejscem" flow (geogName/placeName, or a misclassified
  // orgName mention of the same real-world place — e.g. "Kijów"): chip being
  // merged into a place entity of this same document. Per-document only,
  // unlike orgName merges — places have no cross-document registry.
  const [placeMergeFor, setPlaceMergeFor] = React.useState<EntityItem | null>(null);
  // "Dodaj alias" flow
  const [aliasFor, setAliasFor] = React.useState<EntityItem | null>(null);
  const [aliasText, setAliasText] = React.useState("");
  // "Kraj siedziby…" flow (orgName)
  const [countryFor, setCountryFor] = React.useState<EntityItem | null>(null);
  // "Opis" flow (orgName): chip whose Organization.description is being edited
  const [orgDescriptionFor, setOrgDescriptionFor] = React.useState<EntityItem | null>(null);
  const [orgProposalTokens, setOrgProposalTokens] = React.useState<Record<string, string>>();
  const [orgDescriptionText, setOrgDescriptionText] = React.useState("");
  const [orgDescriptionBusy, setOrgDescriptionBusy] = React.useState(false);
  const [orgPromptOpen, setOrgPromptOpen] = React.useState(false);
  const [orgPrompt, setOrgPrompt] = React.useState("");
  const [orgModels, setOrgModels] = React.useState<ModelOption[]>([]);
  // Arena: the same prompt through 2-4 models, proposals side by side (nothing stored).
  const [arenaOpen, setArenaOpen] = React.useState(false);
  const [arenaModels, setArenaModels] = React.useState<string[]>([]);
  const [arenaResults, setArenaResults] = React.useState<{
    model: string; label: string; result_status: string; description: string | null; latency_ms: number;
    proposal_tokens?: Record<string, string>;
    tokens: number | null; cost: string | null; currency: string | null; error_code: string | null;
  }[]>([]);
  const [orgModel, setOrgModel] = React.useState("");
  const [orgDescriptionInfo, setOrgDescriptionInfo] = React.useState("");
  // "Wyklucz" flow: entity to suppress in future NER runs (ner_exclusions)
  const [excludeFor, setExcludeFor] = React.useState<{ item: EntityItem; entityType: string } | null>(null);
  const [deleteFor, setDeleteFor] = React.useState<EntityItem | null>(null);
  const [renameFor, setRenameFor] = React.useState<EntityItem | null>(null);
  const [renameText, setRenameText] = React.useState("");
  const [manualRenameFor, setManualRenameFor] = React.useState<EntityItem | null>(null);
  const [manualRenameText, setManualRenameText] = React.useState("");
  const [isManualRenaming, setIsManualRenaming] = React.useState(false);
  const [isRenaming, setIsRenaming] = React.useState(false);
  const [renameFixText, setRenameFixText] = React.useState(false);
  const [isSettingRelevance, setIsSettingRelevance] = React.useState(false);
  // "Zmień na miejsce" (person -> place) and "Podziel" (one place entity listing several places) forms.
  const [toPlaceFor, setToPlaceFor] = React.useState<EntityItem | null>(null);
  const [toPlaceText, setToPlaceText] = React.useState("");
  // "Zmień na organizację" for a person: the organization may be named differently than the mention ("Xie" -> "X").
  const [toOrgFor, setToOrgFor] = React.useState<EntityItem | null>(null);
  const [toOrgText, setToOrgText] = React.useState("");
  // "Połącz z inną osobą w dokumencie": two person rows of this document folded into one ("Stone" -> "Andy Stone").
  // `chapter` = the persons of the chapter the menu was opened in (the list starts there; a book has hundreds).
  const [personDocMergeFor, setPersonDocMergeFor] =
    React.useState<{ item: EntityItem; chapter?: EntityItem[] } | null>(null);
  // "Nadaj prawdziwe nazwisko": a nickname ("Łacha Piachu") is an alias of the person it names ("Icchak Herzog").
  // "To błąd transkrypcji": the mention is a speech-to-text slip of another entity of this document ("Hutni" -> "Huti").
  const [slipFor, setSlipFor] = React.useState<EntityItem | null>(null);
  const [slipText, setSlipText] = React.useState("");
  const [realNameFor, setRealNameFor] = React.useState<EntityItem | null>(null);
  const [realNameText, setRealNameText] = React.useState("");
  const [placeMergeQuery, setPlaceMergeQuery] = React.useState("");
  const [personMergeAll, setPersonMergeAll] = React.useState(false);
  const [personMergeQuery, setPersonMergeQuery] = React.useState("");
  // Further persons (entity ids) folded into the same target together with the one the menu was opened on.
  const [personMergeExtra, setPersonMergeExtra] = React.useState<number[]>([]);
  // Floating action menu of a mention clicked in the host's text (see the mentionMenu prop).
  // Hosts without their own debug dialog get the shared one, so "Dane do debug" is in every chip menu.
  const elementMenu = useElementMenu(docId);
  const onDebugData = hostDebugData ?? elementMenu.showDebug;
  const [openMentionSub, setOpenMentionSub] = React.useState<string | null>(null);
  const mentionMenuRef = React.useRef<HTMLDivElement>(null);
  // Real placement of that menu: measured from its content so it never runs off the bottom of the
  // window (a mention at the end of a long text is clicked near the bottom edge); it opens upwards
  // when there is more room above and scrolls inside when it fits nowhere.
  const [mentionPlace, setMentionPlace] = React.useState<{ top: number; maxHeight: number } | null>(null);
  React.useLayoutEffect(() => {
    const el = mentionMenuRef.current;
    if (!mentionMenu || !el) { setMentionPlace(null); return; }
    const place = placeMentionMenu(mentionMenu.y, el.scrollHeight + 2, window.innerHeight);
    setMentionPlace((prev) => (prev && prev.top === place.top && prev.maxHeight === place.maxHeight ? prev : place));
  }, [mentionMenu, openMentionSub]);
  React.useEffect(() => {
    if (!mentionMenu) return;
    setOpenMentionSub(null);
    const outside = (event: PointerEvent) => {
      if (!mentionMenuRef.current?.contains(event.target as Node)) onMentionMenuClose?.();
    };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") onMentionMenuClose?.(); };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [mentionMenu, onMentionMenuClose]);
  const [splitFor, setSplitFor] = React.useState<EntityItem | null>(null);
  const [splitKind, setSplitKind] = React.useState<"place" | "organization">("place");
  const [splitText, setSplitText] = React.useState("");
  const [isRetyping, setIsRetyping] = React.useState(false);
  const [wikiFor, setWikiFor] = React.useState<EntityItem | null>(null);
  const [wikiText, setWikiText] = React.useState("");
  // Confirmation step of every organization merge: side-by-side comparison + what will change.
  const [mergePreview, setMergePreview] = React.useState<{
    source: EntityItem;
    targetOrganizationId: number;
    targetEntityId?: number;
    data: MergePreviewData | null;
    error: string | null;
  } | null>(null);
  const [isMergingOrg, setIsMergingOrg] = React.useState(false);
  // "Dane źródła" flow: type / website / description of a cited source (information_sources).
  const [sourceDetailsFor, setSourceDetailsFor] = React.useState<EntityItem | null>(null);
  const [sourceType, setSourceType] = React.useState("");
  const [sourceDomain, setSourceDomain] = React.useState("");
  const [sourceDescription, setSourceDescription] = React.useState("");
  const [isSavingSource, setIsSavingSource] = React.useState(false);
  const [mergeHint, setMergeHint] = React.useState<{
    source: EntityItem; target: EntityItem; conflict: boolean;
  } | null>(null);
  const [isMergingPlace, setIsMergingPlace] = React.useState(false);
  const [reviewReason, setReviewReason] = React.useState("");
  const [reviewComment, setReviewComment] = React.useState("");

  const headers = {
    "Content-Type": "application/x-www-form-urlencoded",
    "x-api-key": `${apiKey}`,
  };
  const jsonHeaders = { "Content-Type": "application/json", "x-api-key": `${apiKey}` };

  const fetchEntities = React.useCallback(() => {
    if (!docId) {
      return;
    }
    axios
      .get(`${apiUrl}/website_entities`, { params: { id: docId }, headers })
      .then((response) => {
        setEntities(response.data.entities);
        setFetchedCountries(response.data.countries ?? []);
        setNerUnavailableAt(response.data.ner_unavailable_at ?? null);
        setPlaceTags(Array.isArray(response.data.place_tags) ? response.data.place_tags : []);
        onEntitiesChanged?.();
      })
      .catch((error) => {
        console.error("Error fetching entities", error);
        setMessage("Nie udało się pobrać encji.");
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docId, apiUrl, apiKey]);

  const sawActiveJobRef = React.useRef(false);

  const fetchEnrichmentJob = React.useCallback(() => {
    if (!docId) return;
    axios
      .get(`${apiUrl}/website_entities/enrichment_job`, { params: { id: docId }, headers })
      .then((response) => {
        const job = response.data.job ?? null;
        setEnrichmentJob(job);
        // Only announce completion of a job watched in this session. A stale
        // "done" record (e.g. from before the document was reopened for
        // editing) next to an empty list read as a contradiction.
        if (job?.status === "done" && sawActiveJobRef.current) {
          fetchEntities();
          setMessage("Pełna weryfikacja encji zakończona.");
        }
      })
      .catch((error) => console.error("Error fetching entity enrichment job", error));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docId, apiUrl, apiKey]);

  React.useEffect(() => {
    sawActiveJobRef.current = false;
    setReopenFor(null);
    setEntities(null);
    setPlaceTags([]);
    setFetchedCountries([]);
    setSourceDetailsFor(null);
    setMergePreview(null);
    setMessage("");
    setEditMode(false);
    setResearchFor(null);
    setMergeFor(null);
    setOrgMergeFor(null);
    setPlaceMergeFor(null);
    setAliasFor(null);
    setOrgDescriptionFor(null);
    setCountryFor(null);
    setExcludeFor(null);
    setDeleteFor(null);
    setRenameFor(null);
    setRenameText("");
    setRenameFixText(false);
    setMergeHint(null);
    setReviewReason("");
    setReviewComment("");
    fetchEntities();
    fetchEnrichmentJob();
  }, [docId, refreshKey, fetchEntities, fetchEnrichmentJob]);

  const enrichmentActive = enrichmentJob?.status === "queued"
    || enrichmentJob?.status === "running"
    || enrichmentJob?.status === "cancel_requested";

  React.useEffect(() => {
    if (enrichmentActive) sawActiveJobRef.current = true;
  }, [enrichmentActive]);

  React.useEffect(() => {
    if (!enrichmentActive) return undefined;
    const timer = window.setInterval(() => {
      fetchEnrichmentJob();
      fetchEntities();
    }, 3000);
    return () => window.clearInterval(timer);
  }, [enrichmentActive, fetchEnrichmentJob, fetchEntities]);

  const handleDetectCountries = async () => {
    if (!docId) return;
    setCountrySettingsDocId(docId);
    setIsDetectingCountries(true);
    onBusyChange?.(true);
    setMessage("");
    try {
      const response = await axios.post(
        `${apiUrl}/document/${docId}/countries/detect`, {}, { headers: jsonHeaders },
      );
      setFetchedCountries(response.data.countries);
      setDetectionId(response.data.detection_id);
      setMessage(response.data.added.length > 0
        ? `Dodano państw: ${response.data.added.length}.` : "Nie wykryto nowych państw.");
      onEntitiesChanged?.();
    } catch (error: any) {
      console.error("Error detecting countries", error);
      reportError(error, "Nie udało się wykryć państw");
    } finally {
      setIsDetectingCountries(false);
      onBusyChange?.(false);
    }
  };

  // Asks the household's default model for geopolitical events of this document (ADR-033). It only creates
  // proposals; the reader confirms them below the button or on /geopolitics.
  const handleProposeGeopolitics = async () => {
    if (!docId) return;
    setIsProposingGeopolitics(true);
    onBusyChange?.(true);
    setMessage("");
    try {
      const response = await axios.post(
        `${apiUrl}/document/${docId}/geopolitics/detect`, {}, { headers: jsonHeaders, timeout: 180000 },
      );
      window.dispatchEvent(new Event(ANALYSIS_CHANGED_EVENT));
      setRelationProposalsKey((n) => n + 1);
      const d = response.data;
      const rejected = Object.values((d.rejected ?? {}) as Record<string, number>).reduce((a, b) => a + b, 0);
      const cost = d.usage?.llm_cost_amount != null
        ? ` Koszt ${Number(d.usage.llm_cost_amount).toFixed(4)} ${d.usage.llm_cost_currency ?? ""}${d.usage.llm_cost_status === "estimated" ? " (szacunek)" : ""}, model ${d.model}.`
        : ` Model ${d.model}, koszt nieznany.`;
      const hostile = hostileActionSummary(d.hostile_actions);
      setMessage(d.events_created + d.events_existing === 0
        ? `Geopolityka: model nie znalazł wydarzeń do zapisania${rejected ? ` (odrzucone przez walidację: ${rejected})` : ""}.${hostile}${cost}`
        : `Geopolityka: ${d.events_created} nowych wydarzeń, ${d.events_existing} już znanych, ${d.assessments_proposed} propozycji relacji`
          + `${d.assessments_merged ? ` (+${d.assessments_merged} dowodów dołączono do istniejących)` : ""}`
          + `${rejected ? `, odrzucone przez walidację: ${rejected}` : ""}. Propozycje do zatwierdzenia są niżej.${hostile}${cost}`);
    } catch (error: any) {
      console.error("Error proposing geopolitics", error);
      const reason = error.response?.data?.message
        || (error.response ? `serwer odpowiedział błędem ${error.response.status}` : "brak odpowiedzi serwera");
      setMessage(`Nie udało się zaproponować relacji geopolitycznych: ${reason}`);
    } finally {
      setIsProposingGeopolitics(false);
      onBusyChange?.(false);
    }
  };

  const handleRefresh = async (reopen = false) => {
    if (!docId || isRefreshing || externalDisabled || enrichmentActive) return;
    setReopenFor(null);
    setIsRefreshing(true);
    onBusyChange?.(true);
    setMessage("");
    let startedAt = Date.now();
    let operation = "Nie udało się wykryć encji";
    try {
      if (reopen) {
        operation = "Nie udało się ponownie otworzyć dokumentu do edycji";
        await axios.post(`${apiUrl}/document/${docId}/reopen_editing`, {}, { headers: jsonHeaders });
        sawActiveJobRef.current = false;
        setEntities(null);
        setEnrichmentJob(null);
        setPlaceTags([]);
        setNerUnavailableAt(null);
        onDocumentReopened?.();
        setMessage("Dokument otwarto do edycji. Ponawiam wykrywanie encji…");
        operation = "Nie udało się wykryć encji po ponownym otwarciu dokumentu";
        startedAt = Date.now();
      }
      // A long transcript needs minutes of server work (NER, LLM checks), and the first
      // call after an ner_service restart also loads the spaCy model (~90s).
      const response = await axios.post(
        `${apiUrl}/website_entities`,
        { id: docId },
        { headers, timeout: 600000 },
      );
      setEntities(response.data.entities);
      setEnrichmentJob(response.data.enrichment_job ?? null);
      setNerUnavailableAt(null);
      onEntitiesChanged?.();
      onNerRefreshed?.();
      if (response.data.refreshed === 0) {
        setMessage("Nie wykryto żadnych osób ani miejsc w tym dokumencie.");
      } else {
        setMessage("Wykryto encje. Trwa ich pełna weryfikacja w tle.");
      }
    } catch (error: any) {
      console.error("Error refreshing entities", error);
      if (!reopen && onDocumentReopened && error.response?.status === 409
        && error.response.data?.message === "Document has embeddings. Reopen it for editing before refreshing entities.") {
        setReopenFor(docId);
      } else if (error.response?.data?.ner_unavailable) {
        setNerUnavailableAt(new Date().toISOString());
        setMessage((reopen ? "Dokument otwarto do edycji. " : "")
          + "Serwis NER jest niedostępny — spróbuj ponownie za chwilę.");
      } else {
        const info = await documentRequestError(error, operation, apiUrl, docId, startedAt);
        setMessageText(info.summary);
        setMessageDetails(info.details);
      }
    } finally {
      setIsRefreshing(false);
      onBusyChange?.(false);
    }
  };

  const openMergePreview = async (sourceItem: EntityItem, targetOrganizationId: number, targetEntityId?: number) => {
    if (sourceItem.organization_id == null) return;
    setMergePreview({ source: sourceItem, targetOrganizationId, targetEntityId, data: null, error: null });
    try {
      const response = await axios.get(`${apiUrl}/organizations/${sourceItem.organization_id}/merge_preview`,
        { params: { target_id: targetOrganizationId }, headers });
      setMergePreview((current) => current && { ...current, data: response.data });
    } catch (error: any) {
      setMergePreview((current) => current && {
        ...current, error: error.response?.data?.message || "Nie udało się pobrać porównania organizacji.",
      });
    }
  };

  const confirmMergePreview = async () => {
    if (!mergePreview?.data || mergePreview.source.id == null || isMergingOrg) return;
    const { source, targetEntityId, targetOrganizationId, data } = mergePreview;
    setIsMergingOrg(true);
    setMessage("");
    try {
      await axios.post(`${apiUrl}/document/${docId}/organizations/merge`, {
        source_entity_id: source.id,
        ...(targetEntityId != null ? { target_entity_id: targetEntityId } : { target_organization_id: targetOrganizationId }),
        make_global_alias: true,
      }, { headers: jsonHeaders });
      setMergePreview(null);
      setRenameFor(null);
      setOrgMergeFor(null);
      fetchEntities();
      setMessage(`Połączono organizacje: „${data.source.canonical_name}” → „${data.target.canonical_name}”.`);
    } catch (error: any) {
      reportError(error, "Nie udało się połączyć organizacji");
    } finally {
      setIsMergingOrg(false);
    }
  };

  // Renaming an organization is global (registry + every document entity + the cited
  // source bound to it); the backend keeps the old name as an alias and merges a
  // same-named duplicate source.
  const handleOrganizationRename = async () => {
    if (renameFor?.organization_id == null || !renameText.trim() || isRenaming) return;
    setIsRenaming(true);
    setMessage("");
    try {
      const response = await axios.patch(`${apiUrl}/organizations/${renameFor.organization_id}`,
        { canonical_name: renameText.trim() }, { headers: jsonHeaders });
      const rename = response.data.rename;
      setRenameFor(null);
      fetchEntities();
      const sourceNote = rename?.source?.action === "merged"
        ? " Źródło scalono z istniejącym wpisem o tej nazwie."
        : rename?.source?.action === "renamed" ? " Nazwa źródła zmieniona." : "";
      setMessage(`Nazwa organizacji poprawiona: „${rename?.old_name ?? renameFor.text}” → „${response.data.canonical_name}”.${sourceNote}`);
    } catch (error: any) {
      const status = error.response?.status;
      if (status === 404) {
        setRenameFor(null);
        fetchEntities();
        setMessage("Ta organizacja już nie istnieje. Odświeżono listę.");
      } else if (status === 409 && error.response?.data?.existing_organization_id != null) {
        // The name is taken: this is really a merge into that organization — show the comparison.
        const source = renameFor;
        setMessage(`Nazwa „${renameText.trim()}” należy już do innej organizacji (id ${error.response.data.existing_organization_id}). Sprawdź porównanie poniżej i potwierdź połączenie.`);
        setRenameFor(null);
        void openMergePreview(source, error.response.data.existing_organization_id);
      } else if (status === 409) {
        setMessage(`${error.response?.data?.message || "Taka nazwa już istnieje."} Użyj „Połącz z inną organizacją”.`);
      } else {
        // Everything needed to reproduce the failure: document, names before/after, and why.
        const reason = error.response
          ? `${error.response.data?.message || "brak komunikatu z serwera"} (HTTP ${status})`
          : `${error.message || "brak odpowiedzi serwera"} (brak odpowiedzi HTTP)`;
        setMessage(`Nie udało się poprawić nazwy organizacji. Dokument: ${docId}, organizacja: ${renameFor.organization_id}, `
          + `nazwa początkowa: „${renameFor.text}”, nazwa końcowa: „${renameText.trim()}”. Przyczyna: ${reason}`);
      }
    } finally {
      setIsRenaming(false);
    }
  };

  const handleSourceDetailsSubmit = async () => {
    if (sourceDetailsFor?.information_source_id == null || isSavingSource) return;
    setIsSavingSource(true);
    setMessage("");
    try {
      await axios.patch(`${apiUrl}/information_sources/${sourceDetailsFor.information_source_id}`, {
        source_type: sourceType.trim(),
        domain: sourceDomain.trim(),
        description: sourceDescription.trim(),
      }, { headers: jsonHeaders });
      setSourceDetailsFor(null);
      fetchEntities();
      setMessage("Dane źródła zapisane.");
    } catch (error: any) {
      if (error.response?.status === 404) {
        setSourceDetailsFor(null);
        fetchEntities();
        setMessage("To źródło już nie istnieje. Odświeżono listę.");
      } else {
        setMessage(error.response?.data?.message || "Nie udało się zapisać danych źródła.");
      }
    } finally {
      setIsSavingSource(false);
    }
  };

  const handleRelevanceChange = async (item: EntityItem, relevance: EntityRelevance) => {
    if (item.id == null || isSettingRelevance || externalDisabled) return;
    setIsSettingRelevance(true);
    setMessage("");
    try {
      await axios.patch(`${apiUrl}/website_entities/${item.id}/relevance`, { relevance }, { headers: jsonHeaders });
      fetchEntities();
      setMessage("Związek encji z tematem został zapisany.");
    } catch (error: unknown) {
      setMessage("Nie udało się zapisać związku encji z tematem.");
      if (axios.isAxiosError(error) && error.response?.status === 404) fetchEntities();
    } finally {
      setIsSettingRelevance(false);
    }
  };

  const handleManualRename = async () => {
    if (manualRenameFor?.id == null || !manualRenameText.trim() || isManualRenaming) return;
    setIsManualRenaming(true);
    setMessage("");
    try {
      await axios.patch(`${apiUrl}/website_entities/${manualRenameFor.id}/name`,
        { text: manualRenameText.trim() }, { headers: jsonHeaders });
      setManualRenameFor(null);
      fetchEntities();
      setMessage("Nazwa pojęcia została poprawiona.");
    } catch (error) {
      reportError(error, "Nie udało się poprawić nazwy pojęcia");
    } finally {
      setIsManualRenaming(false);
    }
  };

  const handleRename = async () => {
    if (renameFor?.organization_id != null) {
      await handleOrganizationRename();
      return;
    }
    if (renameFor?.id == null || !renameText.trim() || isRenaming) return;
    if (renameDuplicate) {
      // The typed name is a place that already exists in this document: renaming would only hit a 409.
      await mergePlaces(renameFor, renameDuplicate);
      return;
    }
    setIsRenaming(true);
    setMergeHint(null);
    setMessage("");
    try {
      const response = await axios.patch(`${apiUrl}/website_entities/${renameFor.id}`,
        { text: renameText.trim(), ...(renameFixText ? { fix_text: true } : {}) }, { headers: jsonHeaders });
      setRenameFor(null);
      setRenameFixText(false);
      fetchEntities();
      setMessage(`Nazwa miejsca została poprawiona${response.data.text_replacements
        ? ` (w tekście: ${response.data.text_replacements} zamian)` : ""} — ${response.data.geocoded
        ? "miejsce potwierdzone przez geokoder" : "geokoder nie potwierdził"}.`);
      if (response.data.same_place_entity) {
        setMergeHint({ source: renameFor, target: response.data.same_place_entity, conflict: false });
      }
    } catch (error: any) {
      setMessage(error.response?.data?.message || "Nie udało się poprawić nazwy miejsca.");
      if (error.response?.status === 404) {
        // Stale list: the entity is gone (e.g. the document was reopened for
        // editing, which deletes its derived entities) — reload what exists.
        setRenameFor(null);
        fetchEntities();
        setMessage("Ta encja już nie istnieje (dokument mógł zostać otwarty do edycji lub encje wykryto ponownie). Odświeżono listę.");
      }
      if (error.response?.status === 409 && error.response.data.conflict_entity) {
        setMergeHint({ source: renameFor, target: error.response.data.conflict_entity, conflict: true });
      }
    } finally {
      setIsRenaming(false);
    }
  };

  const handleDelete = async () => {
    if (deleteFor?.id == null || !reviewReason) {
      return;
    }
    if (reviewReason === "other" && !reviewComment.trim()) {
      return;
    }
    setMessage("");
    try {
      await axios.delete(`${apiUrl}/website_entities/${deleteFor.id}`, {
        headers: jsonHeaders,
        data: {
          decision: "rejected",
          reason_code: reviewReason,
          comment: reviewComment.trim() || null,
        },
      });
      setDeleteFor(null);
      setReviewReason("");
      setReviewComment("");
      fetchEntities();
    } catch (error: any) {
      console.error("Error deleting entity", error);
      reportError(error, "Nie udało się usunąć encji");
    }
  };

  const handlePersonSearch = async (q: string) => {
    setSearchQ(q);
    if (q.trim().length < 2) {
      setSearchResults([]);
      return;
    }
    try {
      const response = await axios.get(`${apiUrl}/persons`, { params: { q }, headers });
      setSearchResults(response.data.persons ?? []);
    } catch (error) {
      console.error("Error searching persons", error);
    }
  };

  const handleMergePick = async (target: PersonSearchResult) => {
    if (!mergeFor?.link_id) {
      return;
    }
    setMessage("");
    try {
      await axios.patch(
        `${apiUrl}/document_persons/${mergeFor.link_id}`,
        { action: "merge", target_person_id: target.id },
        { headers: jsonHeaders },
      );
      setMergeFor(null);
      setSearchQ("");
      setSearchResults([]);
      fetchEntities();
    } catch (error: any) {
      console.error("Error merging person link", error);
      reportError(error, "Nie udało się zmienić osoby");
    }
  };

  const handleOrgSearch = async (q: string) => {
    setOrgSearchQ(q);
    if (q.trim().length < 2) {
      setOrgSearchResults([]);
      return;
    }
    try {
      const response = await axios.get(`${apiUrl}/organizations`, { params: { q }, headers });
      setOrgSearchResults(response.data.entries ?? []);
    } catch (error) {
      console.error("Error searching organizations", error);
    }
  };

  const handleOrgMergePick = async (
    target: { targetEntityId?: number; targetOrganizationId?: number },
  ) => {
    if (orgMergeFor?.id == null) {
      return;
    }
    setMessage("");
    try {
      await axios.post(
        `${apiUrl}/document/${docId}/organizations/merge`,
        {
          source_entity_id: orgMergeFor.id,
          target_entity_id: target.targetEntityId,
          target_organization_id: target.targetOrganizationId,
          make_global_alias: true,
        },
        { headers: jsonHeaders },
      );
      setOrgMergeFor(null);
      setOrgSearchQ("");
      setOrgSearchResults([]);
      fetchEntities();
    } catch (error: any) {
      console.error("Error merging organization", error);
      reportError(error, "Nie udało się połączyć organizacji");
    }
  };

  const approveOrganization = async (item: EntityItem) => {
    if (item.organization_link_id == null) return;
    try {
      await axios.post(`${apiUrl}/document/${docId}/organizations/${item.organization_link_id}/approve`, {}, { headers: jsonHeaders });
      fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się zatwierdzić organizacji");
    }
  };

  const mergePlaces = async (source: EntityItem | null, target: EntityItem) => {
    if (source?.id == null || target.id == null || isMergingPlace) {
      return;
    }
    setMessage("");
    setIsMergingPlace(true);
    try {
      await axios.post(
        `${apiUrl}/document/${docId}/places/merge`,
        { source_entity_id: source.id, target_entity_id: target.id },
        { headers: jsonHeaders },
      );
      setPlaceMergeFor(null);
      setMergeHint(null);
      setRenameFor(null);
      fetchEntities();
      setMessage("Miejsca zostały połączone.");
    } catch (error: any) {
      console.error("Error merging place", error);
      reportError(error, "Nie udało się połączyć miejsc");
    } finally {
      setIsMergingPlace(false);
    }
  };
  const handlePlaceMergePick = (target: EntityItem) => mergePlaces(placeMergeFor, target);

  // Folds every source into the target one after another (the endpoint merges a single pair). Stops at the first
  // failure; the ones already merged stay merged and the list is refetched either way.
  const mergeDocumentPersons = async (sources: EntityItem[], target: EntityItem) => {
    const pending = sources.filter((source) => source.id != null && source.id !== target.id);
    if (target.id == null || pending.length === 0 || isMergingPlace) return;
    setMessage("");
    setIsMergingPlace(true);
    const merged: string[] = [];
    try {
      for (const source of pending) {
        await axios.post(`${apiUrl}/document/${docId}/persons/merge`,
          { source_entity_id: source.id, target_entity_id: target.id }, { headers: jsonHeaders });
        merged.push(source.text);
      }
      setPersonDocMergeFor(null);
      setPersonMergeExtra([]);
      setMessage(merged.length === 1
        ? `Osoby „${merged[0]}” i „${target.text}” zostały połączone.`
        : `Połączono ${merged.length} osoby (${merged.map((name) => `„${name}”`).join(", ")}) z „${target.text}”.`);
    } catch (error: any) {
      const done = merged.length ? ` (połączono już: ${merged.map((name) => `„${name}”`).join(", ")})` : "";
      reportError(error, `Nie udało się połączyć osób${done}`);
    } finally {
      await fetchEntities();
      setIsMergingPlace(false);
    }
  };

  const handleExclude = async (scope: "global" | "author" | "document") => {
    if (!excludeFor || !reviewReason || (reviewReason === "other" && !reviewComment.trim())) {
      return;
    }
    setMessage("");
    try {
      await axios.post(
        `${apiUrl}/ner_exclusions`,
        {
          entity_text: excludeFor.item.text,
          entity_type: excludeFor.entityType,
          scope,
          document_id: docId,
        },
        { headers: jsonHeaders },
      );
      if (excludeFor.item.id != null) {
        await axios.delete(`${apiUrl}/website_entities/${excludeFor.item.id}`, {
          headers: jsonHeaders,
          data: {
            decision: scope === "global" ? "excluded_global" : scope === "document" ? "excluded_document" : "excluded_author",
            reason_code: reviewReason,
            comment: reviewComment.trim() || null,
          },
        });
      }
      setExcludeFor(null);
      setReviewReason("");
      setReviewComment("");
      setMessage(`„${excludeFor.item.text}" wykluczono (${scope === "global" ? "globalnie" : scope === "document" ? "w tym dokumencie" : "dla autora"}).`);
      fetchEntities();
    } catch (error: any) {
      console.error("Error excluding entity", error);
      reportError(error, "Nie udało się wykluczyć");
    }
  };

  const handleOrgDescriptionSubmit = async () => {
    if (!orgDescriptionFor?.organization_id) {
      return;
    }
    setMessage("");
    try {
      await axios.patch(
        `${apiUrl}/organizations/${orgDescriptionFor.organization_id}`,
        { description: orgDescriptionText.trim(), ...(orgProposalTokens && { proposal_tokens: orgProposalTokens }) },
        { headers: jsonHeaders },
      );
      setOrgDescriptionFor(null);
      setOrgDescriptionText("");
      fetchEntities();
    } catch (error: any) {
      console.error("Error updating organization description", error);
      reportError(error, "Nie udało się zapisać opisu");
    }
  };

  // Bielik drafts the organization description from the chapter that mentions it most; nothing is
  // stored until the reviewer presses "Zapisz".
  // The prompt and the model are shown first (POST .../describe/preview, no LLM call) so the reviewer can
  // edit the prompt and pick the model before "Generuj" sends exactly that text.
  const handleOrgDescriptionSuggest = async () => {
    if (orgDescriptionFor?.id == null) return;
    setMessage("");
    setOrgDescriptionBusy(true);
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${orgDescriptionFor.id}/describe/preview`, {}, { headers: jsonHeaders });
      setOrgPrompt(response.data.prompt ?? "");
      setOrgModels(response.data.models ?? []);
      setOrgModel(response.data.default_model ?? response.data.models?.[0]?.id ?? "");
      setOrgPromptOpen(true);
    } catch (error: any) {
      reportError(error, "Nie udało się przygotować promptu");
    } finally {
      setOrgDescriptionBusy(false);
    }
  };

  const handleArenaRun = async () => {
    if (orgDescriptionFor?.id == null) return;
    setMessage("");
    setArenaResults([]);
    setOrgDescriptionBusy(true);
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${orgDescriptionFor.id}/describe/arena`,
        { models: arenaModels, prompt: orgPrompt }, { headers: jsonHeaders });
      setArenaResults(response.data.results ?? []);
    } catch (error: any) {
      reportError(error, "Arena nie powiodła się");
    } finally {
      setOrgDescriptionBusy(false);
    }
  };

  const toggleArenaModel = (id: string) => setArenaModels((current) =>
    current.includes(id) ? current.filter((item) => item !== id) : current.length < 4 ? [...current, id] : current);

  const handleOrgDescriptionGenerate = async () => {
    if (orgDescriptionFor?.id == null) return;
    setMessage("");
    setOrgDescriptionBusy(true);
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${orgDescriptionFor.id}/describe`,
        { model: orgModel || undefined, prompt: orgPrompt }, { headers: jsonHeaders });
      const data = response.data;
      if (data.result_status === "ok" && data.description) {
        setOrgDescriptionText(data.description);
        setOrgProposalTokens(data.proposal_tokens);
        setOrgDescriptionInfo(`Propozycja: ${data.model}, ${data.latency_ms} ms`);
      } else if (data.result_status === "error") {
        setOrgDescriptionInfo("");
        setMessage(`Model ${data.model} nie odpowiedział: ${data.error_code ?? "błąd"}.`);
      } else {
        setOrgDescriptionInfo("");
        setMessage(`Model ${data.model} uznał, że rozdział nie wystarcza do opisu — wpisz go ręcznie.`);
      }
    } catch (error: any) {
      reportError(error, "Nie udało się wygenerować opisu");
    } finally {
      setOrgDescriptionBusy(false);
    }
  };

  const handleAliasSubmit = async () => {
    if (!aliasFor?.person_id || !aliasText.trim()) {
      return;
    }
    setMessage("");
    try {
      await axios.post(
        `${apiUrl}/persons/${aliasFor.person_id}/aliases`,
        { alias: aliasText.trim() },
        { headers: jsonHeaders },
      );
      setAliasFor(null);
      setAliasText("");
      setMessage(`Alias dodany do: ${aliasFor.canonical_name}`);
    } catch (error: any) {
      console.error("Error adding alias", error);
      reportError(error, "Nie udało się dodać aliasu");
    }
  };

  const [confirmingPlace, setConfirmingPlace] = React.useState<number | null>(null);
  const confirmPlace = async (item: EntityItem) => {
    if (item.id == null) return;
    setConfirmingPlace(item.id);
    setMessage("");
    try {
      await axios.post(`${apiUrl}/website_entities/${item.id}/confirm_place`,
        { selected_geocode_id: item.proposed_geocode_id }, { headers: jsonHeaders });
      await fetchEntities();
    } catch {
      setMessage("Nie udało się zatwierdzić lokalizacji.");
    } finally {
      setConfirmingPlace(null);
    }
  };

  const rejectPlace = async (item: EntityItem) => {
    if (item.id == null) return;
    setConfirmingPlace(item.id);
    setMessage("");
    try {
      await axios.post(`${apiUrl}/website_entities/${item.id}/reject_place`, {}, { headers: jsonHeaders });
      setMessage(`Propozycja lokalizacji dla „${item.text}” odrzucona — miejsce zostaje bez lokalizacji.`);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się odrzucić propozycji");
    } finally {
      setConfirmingPlace(null);
    }
  };

  const changePlaceToOrganization = async (item: EntityItem) => {
    if (item.id == null) return;
    setMessage("");
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${item.id}/to_organization`, {},
        { headers: jsonHeaders });
      setMessage(`„${item.text}” zmienione na organizację: ${response.data.organization_name}.`);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się zmienić na organizację");
    }
  };

  const changeOrganizationToPerson = async (item: EntityItem) => {
    if (item.id == null) return;
    setMessage("");
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${item.id}/to_person`, {},
        { headers: jsonHeaders });
      const linked = response.data.linked?.[0];
      setMessage(`„${item.text}” zmienione na osobę${linked ? `: ${linked}` : " (bez dopasowania w rejestrze osób)"}.`);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się zmienić na osobę");
    }
  };

  // A concept being linked to the registry, for hosts without a form of their own (the reader, /entities/:id).
  const [registeringConcept, setRegisteringConcept] = React.useState<EntityItem | null>(null);
  const linkConcept = onLinkConcept ?? ((item: EntityItem) => setRegisteringConcept(item));

  // The name stays a concept mark in this document; only its link to the registry concept is removed.
  const unlinkConceptName = async (item: EntityItem) => {
    const linked = item.registry_concept;
    if (!linked) return;
    setMessage("");
    try {
      await axios.post(`${apiUrl}/concepts/mentions/unlink`,
        { name: linked.surface || item.text, concept_id: linked.id, document_id: Number(docId) }, { headers: jsonHeaders });
      setMessage(`„${item.text}” odłączone od pojęcia #${linked.id} ${linked.name}.`);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się odłączyć nazwy od pojęcia");
    }
  };

  // Person / organization / place -> product / system (default), named event or concept.
  // The name stays a name in this document; only its link to the registry event is removed.
  const unlinkEventName = async (item: EntityItem) => {
    const linked = item.registry_event;
    if (!linked) return;
    setMessage("");
    try {
      await axios.post(`${apiUrl}/world_events/mentions/unlink`,
        { name: linked.surface || item.text, event_id: linked.id, document_id: Number(docId) }, { headers: jsonHeaders });
      setMessage(`„${item.text}” odłączone od wydarzenia #${linked.id} ${linked.title}.`);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się odłączyć nazwy od wydarzenia");
    }
  };

  const changeEntityToProduct = async (item: EntityItem, target: "productName" | "eventName" | "conceptName" = "productName") => {
    if (item.id == null) return;
    const noun = target === "eventName" ? "wydarzenie" : target === "conceptName" ? "pojęcie" : "produkt / system";
    setMessage("");
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${item.id}/to_product`,
        target === "productName" ? {} : { entity_type: target }, { headers: jsonHeaders });
      setMessage(`„${item.text}” zmienione na ${noun}: ${response.data.product_name}.`);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, `Nie udało się zmienić na ${noun}`);
    }
  };

  // Product / event -> person, organization, place or the other of the two (marked by mistake).
  const changeManualEntityTo = async (item: EntityItem, entityType: ManualTarget, label: string) => {
    if (item.id == null) return;
    setMessage("");
    try {
      await axios.post(`${apiUrl}/website_entities/${item.id}/from_product`, { entity_type: entityType },
        { headers: jsonHeaders });
      setMessage(`„${item.text}” zmienione na ${label}.`);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, `Nie udało się zmienić na ${label}`);
    }
  };

  const changePersonToPlace = async () => {
    if (toPlaceFor?.id == null || !toPlaceText.trim()) return;
    setIsRetyping(true);
    setMessage("");
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${toPlaceFor.id}/to_place`,
        { text: toPlaceText.trim() }, { headers: jsonHeaders });
      setMessage(`„${toPlaceFor.text}” zmienione na miejsce: ${response.data.place_name}.`);
      setToPlaceFor(null);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się zmienić na miejsce");
    } finally {
      setIsRetyping(false);
    }
  };

  const changePersonToOrganization = async () => {
    if (toOrgFor?.id == null || !toOrgText.trim()) return;
    setIsRetyping(true);
    setMessage("");
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${toOrgFor.id}/to_organization`,
        { text: toOrgText.trim() }, { headers: jsonHeaders });
      setMessage(`„${toOrgFor.text}” zmienione na organizację: ${response.data.organization_name}.`);
      setToOrgFor(null);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się zmienić na organizację");
    } finally {
      setIsRetyping(false);
    }
  };

  const markTranscriptionError = async () => {
    if (slipFor?.id == null || !slipText.trim()) return;
    setIsRetyping(true);
    setMessage("");
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${slipFor.id}/transcription_error`,
        { correct_name: slipText.trim() }, { headers: jsonHeaders });
      setMessage(`„${slipFor.text}” oznaczone jako błąd transkrypcji „${response.data.entity_text}”${
        response.data.glossary ? " (dopisane do słownika kanału)" : ""}.`);
      setSlipFor(null);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się oznaczyć błędu transkrypcji");
    } finally {
      setIsRetyping(false);
    }
  };

  const assignRealName = async () => {
    if (realNameFor?.id == null || !realNameText.trim()) return;
    setIsRetyping(true);
    setMessage("");
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${realNameFor.id}/real_name`,
        { name: realNameText.trim() }, { headers: jsonHeaders });
      setMessage(`„${realNameFor.text}” to ${response.data.canonical_name}${response.data.created ? " (nowa osoba w rejestrze)" : ""}.`);
      setRealNameFor(null);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się nadać nazwiska");
    } finally {
      setIsRetyping(false);
    }
  };

  // An organization keeps its Wikipedia article in the general `links` list (like a person), so saving swaps
  // only the Wikipedia entry and leaves every other link of the organization as it was.
  const saveOrganizationWikipedia = async (item: EntityItem, url: string) => {
    const others = (item.organization_links ?? []).filter((link) => link.url !== item.wikipedia_url);
    const links = url ? [{ url, label: "Wikipedia" }, ...others] : others;
    await axios.patch(`${apiUrl}/organizations/${item.organization_id}`, { links }, { headers: jsonHeaders });
  };

  const savePlaceWikipedia = async () => {
    if (!wikiFor) return;
    const isOrganization = wikiFor.organization_id != null;
    if (isOrganization && wikiText.trim() && !/^https?:\/\/([a-z0-9-]+\.)*wikipedia\.org\//i.test(wikiText.trim())) {
      setMessage("Adres musi być artykułem Wikipedii (https://….wikipedia.org/wiki/…). Inne strony dodasz w edycji organizacji.");
      return;
    }
    setIsRetyping(true);
    setMessage("");
    try {
      if (isOrganization) {
        await saveOrganizationWikipedia(wikiFor, wikiText.trim());
      } else {
        await axios.put(`${apiUrl}/places/profile`,
          { name: wikiFor.text, wikipedia_url: wikiText.trim() || null }, { headers: jsonHeaders });
      }
      setMessage(wikiText.trim() ? `Zapisano artykuł Wikipedii dla „${wikiFor.text}”.` : `Usunięto link Wikipedii dla „${wikiFor.text}”.`);
      setWikiFor(null);
      await fetchEntities();
    } catch (error: any) {
      reportError(error, "Nie udało się zapisać linku Wikipedii");
    } finally {
      setIsRetyping(false);
    }
  };

  const splitParts = splitText.split(/[,;]+/).map((part) => part.trim()).filter(Boolean);
  const splitEntity = async () => {
    if (splitFor?.id == null || splitParts.length < 2) return;
    const endpoint = splitKind === "organization" ? "split_organization" : "split_place";
    setIsRetyping(true);
    setMessage("");
    try {
      const response = await axios.post(`${apiUrl}/website_entities/${splitFor.id}/${endpoint}`,
        { parts: splitParts }, { headers: jsonHeaders });
      setMessage(`„${splitFor.text}” podzielone na: ${response.data.parts.join(", ")}.`);
      setSplitFor(null);
      await fetchEntities();
    } catch (error: any) {
      const what = splitKind === "organization" ? "organizacji" : "miejsca";
      reportError(error, `Nie udało się podzielić ${what}`);
    } finally {
      setIsRetyping(false);
    }
  };

  if (!docId) {
    return null;
  }

  const persons = entities?.persName ?? [];
  // A country mention NER tags as orgName (e.g. "Arabią Saudyjską" in a
  // "rząd Arabii Saudyjskiej" phrase) is dropped here — it belongs in the
  // "Państwa" block below, not Organizacje.
  const organizations = (entities?.orgName ?? []).filter((item) => !item.is_country);
  const citedSources = organizations.filter((item) => item.information_source_id != null);
  const otherOrganizations = organizations.filter((item) => item.information_source_id == null);
  // The UI combines both NER place categories into one section, while an
  // exclusion must preserve the category that produced each chip. Country
  // mentions (is_country) are dropped the same way as for orgName above —
  // the "Państwa" block covers them with LLM-vetted kraj-* tags instead of
  // an ungeocoded, permanently-unverified NER chip.
  const allPlaces = [
    ...(entities?.geogName ?? []).map((item) => ({ ...item, entity_type: "geogName" as const })),
    ...(entities?.placeName ?? []).map((item) => ({ ...item, entity_type: "placeName" as const })),
  ];
  const rejectedPlaces = allPlaces.filter(item => item.place_verification_status === "rejected");
  const places = allPlaces.filter(item => !item.is_country && item.place_verification_status !== "rejected");
  // Another place of this document that already carries the name typed in "Popraw nazwę miejsca" (its name or
  // one of its spellings, case-insensitive): the form then offers a merge instead of a rename.
  const renameKey = renameText.trim().toLocaleLowerCase("pl");
  const renameDuplicate: EntityItem | null = renameFor != null && renameFor.organization_id == null && renameKey
    ? places.find((place) => place.id != null && place.id !== renameFor.id
      && [place.text, ...(place.variants ?? [])].some((name) => name.toLocaleLowerCase("pl") === renameKey)) ?? null
    : null;
  const facilities = entities?.facility ?? [];
  const isEmpty =!persons.length && !organizations.length && !places.length && !rejectedPlaces.length
    && !facilities.length && !countries.length;
  const reviewFormValid = Boolean(reviewReason)
    && (reviewReason !== "other" || Boolean(reviewComment.trim()));

  const resetFlows = () => {
    setManualRenameFor(null);
    setMergeHint(null);
    setRenameFor(null);
    setToPlaceFor(null);
    setToOrgFor(null);
    setPersonDocMergeFor(null);
    setRealNameFor(null);
    setSlipFor(null);
    setMergeFor(null);
    setSplitFor(null);
    setWikiFor(null);
    setDeleteFor(null);
    setExcludeFor(null);
    setMergeFor(null);
    setOrgMergeFor(null);
    setPlaceMergeFor(null);
    setAliasFor(null);
    setOrgDescriptionFor(null);
    setCountryFor(null);
    setSourceDetailsFor(null);
    setSplitFor(null);
    setMergePreview(null);
    setReviewReason("");
    setReviewComment("");
  };
  const showInTextEntry = (item: EntityItem, kind: ShownInTextKind): MenuEntry[] =>
    onShowInText ? [{ label: "🔎 Podświetl w tekście", action: () => onShowInText(item, kind) }] : [];

  // A speech-to-text slip of another entity of this document: no registry change, no alias of a person name.
  const slipEntry = (item: EntityItem): MenuEntry => ({
    label: "To błąd transkrypcji…", action: () => { resetFlows(); setSlipFor(item); setSlipText(""); },
  });

  const storedDescriptionEntry = (item: EntityItem, kind: "person" | "organization",
    storedText: StoredDescriptionText): MenuEntry => ({
    label: storedText.wholeDocument ? "Wygeneruj opis z tekstu dokumentu" : "Wygeneruj opis z tego rozdziału",
    action: () => { resetFlows(); setResearchFor({ item, kind, storedText }); },
  });

  const organizationMenuActions = (item: EntityItem, storedText?: StoredDescriptionText): MenuEntry[] => {
    if (item.id == null) return [];
    const entries: MenuEntry[] = [...showInTextEntry(item, "orgName")];
    if (storedText && item.organization_id != null && !item.is_country) {
      entries.unshift(storedDescriptionEntry(item, "organization", storedText));
    }
    if (item.information_source_id != null) {
      entries.push({ label: "Otwórz w rejestrze źródeł", to: `/information-sources?id=${item.information_source_id}` });
    } else if (item.organization_id != null) {
      entries.push({ label: "Otwórz w rejestrze organizacji", to: `/organizations/${item.organization_id}` });
    }
    if (item.organization_id != null) {
      entries.push({ label: "Popraw nazwę", action: () => { resetFlows(); setRenameFor(item); setRenameText(item.text); setRenameFixText(false); } });
    }
    if (item.information_source_id != null) {
      entries.push({ label: "Dane źródła (typ, strona, opis)", action: () => {
        resetFlows();
        setSourceDetailsFor(item);
        setSourceType(item.information_source_type ?? "");
        setSourceDomain(item.information_source_domain ?? "");
        setSourceDescription(item.information_source_description ?? item.organization_description ?? "");
      } });
    } else if (item.organization_id != null) {
      entries.push({ label: "Opis organizacji", action: () => {
        resetFlows();
        setOrgDescriptionFor(item);
        setOrgProposalTokens(undefined);
        setOrgDescriptionText(item.organization_description ?? "");
        setOrgPromptOpen(false);
        setOrgDescriptionInfo("");
      } });
    }
    if (item.organization_id != null) {
      if (item.information_source_id == null) {
        entries.push({ label: "Kraj siedziby…", action: () => { resetFlows(); setCountryFor(item); } });
      }
      entries.push({ label: "Połącz z inną organizacją", action: () => {
        resetFlows();
        setOrgMergeFor(item);
        setOrgSearchQ("");
        setOrgSearchResults([]);
      } });
      entries.push({ label: item.wikipedia_url ? "Zmień stronę Wikipedii" : "Dodaj stronę Wikipedii",
        action: () => { resetFlows(); setWikiFor(item); setWikiText(item.wikipedia_url ?? ""); } });
    }
    // Two glued mentions ("NATO Moskwa"): a two-word name is only offered as a pre-filled split, never applied.
    const words = item.text.trim().split(/\s+/);
    const orgSuggestion = words.length === 2 ? words : null;
    entries.push({
      label: orgSuggestion ? `Podziel na: ${orgSuggestion.join(", ")}` : "Podziel na kilka organizacji…",
      action: () => {
        resetFlows(); setSplitKind("organization"); setSplitFor(item); setSplitText(orgSuggestion?.join(", ") ?? item.text);
      },
    });
    // NER mislabel: a place ("Tela Avivwu") or a person tagged as an organization.
    entries.push(slipEntry(item));
    entries.push(...retypeSubmenu([
      { label: "Osoba", action: () => { resetFlows(); void changeOrganizationToPerson(item); } },
      { label: "Miejsce", action: () => { resetFlows(); setToPlaceFor(item); setToPlaceText(item.text); } },
      { label: "Produkt / system", action: () => { resetFlows(); void changeEntityToProduct(item); } },
      { label: "Wydarzenie", action: () => { resetFlows(); void changeEntityToProduct(item, "eventName"); } },
      { label: "Pojęcie", action: () => { resetFlows(); void changeEntityToProduct(item, "conceptName"); } },
    ]));
    entries.push({ label: "× Usuń encję", action: () => { resetFlows(); setDeleteFor(item); } });
    entries.push({ label: "🚫 Usuń i nie wykrywaj więcej", action: () => {
      resetFlows(); setExcludeFor({ item, entityType: "orgName" });
    } });
    return entries;
  };
  const relevanceEntries = (item: EntityItem): MenuEntry[] => [{
    label: `Związek z tematem: ${RELEVANCE_OPTIONS.find((option) => option.value === (item.relevance ?? "central"))?.label}`,
    children: RELEVANCE_OPTIONS.map((option) => ({
      label: `${(item.relevance ?? "central") === option.value ? "✓" : "○"} ${option.label}`,
      action: () => void handleRelevanceChange(item, option.value),
    })),
  }];
  const personMenuActions = (item: EntityItem, chapterPersons?: EntityItem[],
    storedText?: StoredDescriptionText): MenuEntry[] => item.id == null ? [] : [
    ...(storedText ? [storedDescriptionEntry(item, "person", storedText)] : []),
    { label: "Uzupełnij opis z LLM…", action: () => { resetFlows(); setResearchFor({ item, kind: "person" }); } },
    ...showInTextEntry(item, "persName"),
    ...relevanceEntries(item),
    // A nickname ("Łacha Piachu") or a mishearing: name the real person, or point the mention at a registry person.
    slipEntry(item),
    { label: "Nadaj prawdziwe nazwisko…", action: () => { resetFlows(); setRealNameFor(item); setRealNameText(item.canonical_name ?? ""); } },
    ...(item.link_id != null ? [{ label: "To inna osoba z rejestru…", action: () => {
      resetFlows(); setMergeFor(item); setSearchQ(""); setSearchResults([]);
    } }] : []),
    { label: "Otwórz osobę w rejestrze (nowa karta, edycja)", to: item.person_id != null
      ? `/persons/${item.person_id}` : `/persons?q=${encodeURIComponent(item.text)}`, newTab: true },
    ...retypeSubmenu([
      { label: "Organizacja", action: () => { resetFlows(); setToOrgFor(item); setToOrgText(item.text); } },
      { label: "Miejsce", action: () => { resetFlows(); setToPlaceFor(item); setToPlaceText(item.text); } },
      { label: "Produkt / system", action: () => { resetFlows(); void changeEntityToProduct(item); } },
      { label: "Wydarzenie", action: () => { resetFlows(); void changeEntityToProduct(item, "eventName"); } },
      { label: "Pojęcie", action: () => { resetFlows(); void changeEntityToProduct(item, "conceptName"); } },
    ]),
    ...(persons.some((person) => person.id != null && person.id !== item.id)
      ? [{ label: "Połącz z inną osobą w dokumencie…", action: () => {
        resetFlows(); setPersonMergeAll(false); setPersonMergeQuery(""); setPersonMergeExtra([]);
        setPersonDocMergeFor({ item, chapter: chapterPersons });
      } }] : []),
    { label: "× Usuń encję", action: () => { resetFlows(); setDeleteFor(item); } },
    // A transcription slip ("egzekwo" heard as "Egekwo") or any other non-person: delete + never detect again.
    { label: "🚫 To nie jest osoba", action: () => {
      resetFlows(); setExcludeFor({ item, entityType: "persName" }); setReviewReason("not_a_person");
    } },
  ];
  const placeMenuActions = (item: EntityItem): MenuEntry[] => item.id == null ? [] : [
    { label: "Uzupełnij opis z LLM…", action: () => { resetFlows(); setResearchFor({ item, kind: "place" }); } },
    ...showInTextEntry(item, "place"),
    ...relevanceEntries(item),
    { label: "Popraw nazwę", action: () => { resetFlows(); setRenameFor(item); setRenameText(item.text); setRenameFixText(false); } },
    ...(places.some((place) => place.id != null && place.id !== item.id)
      ? [{ label: "Połącz z innym miejscem", action: () => { resetFlows(); setPlaceMergeQuery(""); setPlaceMergeFor(item); } }] : []),
    { label: item.split_suggestion ? `Podziel na: ${item.split_suggestion.join(", ")}` : "Podziel na kilka miejsc…",
      action: () => {
        resetFlows(); setSplitKind("place"); setSplitFor(item); setSplitText(item.split_suggestion?.join(", ") ?? item.text);
      } },
    { label: item.wikipedia_url ? "Zmień stronę Wikipedii" : "Dodaj stronę Wikipedii",
      action: () => { resetFlows(); setWikiFor(item); setWikiText(item.wikipedia_url ?? ""); } },
    { label: "Otwórz w rejestrze miejsc", to: `/places?name=${encodeURIComponent(item.text)}` },
    slipEntry(item),
    ...retypeSubmenu([
      { label: "Osoba", action: () => { resetFlows(); void changeOrganizationToPerson(item); } },
      { label: "Organizacja", action: () => { resetFlows(); void changePlaceToOrganization(item); } },
      { label: "Produkt / system", action: () => { resetFlows(); void changeEntityToProduct(item); } },
      { label: "Wydarzenie", action: () => { resetFlows(); void changeEntityToProduct(item, "eventName"); } },
      { label: "Pojęcie", action: () => { resetFlows(); void changeEntityToProduct(item, "conceptName"); } },
    ]),
    { label: "× Usuń encję", action: () => { resetFlows(); setDeleteFor(item); } },
    { label: "🚫 Usuń i nie wykrywaj więcej", action: () => {
      resetFlows(); setExcludeFor({ item, entityType: item.entity_type! });
    } },
  ];

  // Hand-added product / system and event chips share one menu shape with the NER chips: highlight, the
  // type changes, delete. Their own actions (merge spellings, event description) open page-owned dialogs.
  const manualRetypeEntries = (item: EntityItem, current: "productName" | "eventName" | "conceptName"): MenuEntry[] => retypeSubmenu([
    { label: "Osoba", action: () => { resetFlows(); void changeManualEntityTo(item, "persName", "osobę"); } },
    { label: "Organizacja", action: () => { resetFlows(); void changeManualEntityTo(item, "orgName", "organizację"); } },
    { label: "Miejsce", action: () => { resetFlows(); void changeManualEntityTo(item, "placeName", "miejsce"); } },
    ...(current !== "productName"
      ? [{ label: "Produkt / system", action: () => { resetFlows(); void changeManualEntityTo(item, "productName", "produkt / system"); } }] : []),
    ...(current !== "eventName"
      ? [{ label: "Wydarzenie", action: () => { resetFlows(); void changeManualEntityTo(item, "eventName", "wydarzenie"); } }] : []),
    ...(current !== "conceptName"
      ? [{ label: "Pojęcie", action: () => { resetFlows(); void changeManualEntityTo(item, "conceptName", "pojęcie"); } }] : []),
  ]);
  const productMenuActions = (item: EntityItem): MenuEntry[] => item.id == null ? [] : [
    ...showInTextEntry(item, "product"),
    { label: "Otwórz stronę produktu", to: `/products/${encodeURIComponent(item.text)}`, newTab: true },
    ...(onMergeProducts ? [{ label: "Scal z innymi zapisami…", action: () => { resetFlows(); onMergeProducts(item); } }] : []),
    ...manualRetypeEntries(item, "productName"),
    { label: "× Usuń encję", action: () => { resetFlows(); setDeleteFor(item); } },
  ];
  const eventMenuActions = (item: EntityItem): MenuEntry[] => item.id == null ? [] : [
    ...showInTextEntry(item, "event"),
    ...(onDescribeEvent ? [{ label: item.description ? "Opis wydarzenia…" : "Dodaj opis wydarzenia…",
      action: () => { resetFlows(); onDescribeEvent(item); } }] : []),
    ...(item.registry_event ? [
      { label: `🔗 W rejestrze: #${item.registry_event.id} ${item.registry_event.title}`,
        to: `/world-events?id=${item.registry_event.id}`, newTab: true },
      ...(onLinkEvent ? [{ label: "Zmień powiązanie z rejestrem…", action: () => { resetFlows(); onLinkEvent(item); } }] : []),
      { label: "Odłącz od wydarzenia z rejestru", action: () => { resetFlows(); void unlinkEventName(item); } },
    ] : onLinkEvent ? [{ label: "Dodaj do rejestru wydarzeń…", action: () => { resetFlows(); onLinkEvent(item); } }] : []),
    ...manualRetypeEntries(item, "eventName"),
    { label: "× Usuń encję", action: () => { resetFlows(); setDeleteFor(item); } },
  ];
  const conceptMenuActions = (item: EntityItem): MenuEntry[] => item.id == null ? [] : [
    ...showInTextEntry(item, "concept"),
    ...(item.registry_concept ? [
      { label: `🔗 W rejestrze: #${item.registry_concept.id} ${item.registry_concept.name}`,
        to: `/concepts?id=${item.registry_concept.id}`, newTab: true },
      { label: "Zmień powiązanie z rejestrem…", action: () => { resetFlows(); linkConcept(item); } },
      { label: "Odłącz od pojęcia z rejestru", action: () => { resetFlows(); void unlinkConceptName(item); } },
    ] : [{ label: "Dodaj do rejestru pojęć…", action: () => { resetFlows(); linkConcept(item); } }]),
    { label: "Popraw nazwę", action: () => {
      resetFlows(); setManualRenameFor(item); setManualRenameText(item.text);
    } },
    ...manualRetypeEntries(item, "conceptName"),
    { label: "× Usuń encję", action: () => { resetFlows(); setDeleteFor(item); } },
  ];
  const ethnicGroupMenuActions = (item: EntityItem): MenuEntry[] => [
    ...showInTextEntry(item, "ethnicGroup"),
    { label: "Szukaj dokumentów o tej grupie", newTab: true, to: `/search?${new URLSearchParams(
      explicitSearchParams({ ...emptySearchCriteria(), ethnic_group: item.text }, "10"),
    )}` },
  ];

  const reviewFields = (
    <>
      <label style={{ display: "block", marginTop: 6 }}>
        Powód <span style={{ color: "#a33" }}>*</span>
        <select
          value={reviewReason}
          onChange={(event) => setReviewReason(event.target.value)}
          style={{ display: "block", marginTop: 3, padding: "4px 8px", minWidth: 300 }}
        >
          <option value="">Wybierz powód…</option>
          {REVIEW_REASONS.map((reason) => (
            <option key={reason.code} value={reason.code}>{reason.label}</option>
          ))}
        </select>
      </label>
      <label style={{ display: "block", marginTop: 6 }}>
        Komentarz {reviewReason === "other" ? <span style={{ color: "#a33" }}>*</span> : "(opcjonalny)"}
        <textarea
          value={reviewComment}
          onChange={(event) => setReviewComment(event.target.value)}
          placeholder="Co zostało rozpoznane błędnie?"
          rows={2}
          style={{ display: "block", marginTop: 3, padding: "4px 8px", width: "min(520px, 95%)" }}
        />
      </label>
    </>
  );

  const editActions = (entityType: string) => (item: EntityItem) => (
    <>
      <button
        type="button"
        style={{ ...chipActionStyle, color: "#a33" }}
        title="Usuń encję (dla osoby usuwa też powiązanie z rejestrem)"
        onClick={() => {
          setRenameFor(null); setDeleteFor(item);
          setExcludeFor(null);
          setMergeFor(null);
          setOrgMergeFor(null);
          setPlaceMergeFor(null);
          setAliasFor(null);
          setReviewReason("");
          setReviewComment("");
        }}
      >
        ×
      </button>
      <button
        type="button"
        style={{ ...chipActionStyle }}
        title="Usuń i nie wykrywaj więcej (słownik wykluczeń NER)"
        onClick={() => {
          // The places section combines geogName and placeName visually.
          // Use the item type there; '*' is only appropriate when explicitly
          // requested, never as a side effect of that presentation grouping.
          setRenameFor(null); setExcludeFor({ item, entityType: item.entity_type ?? entityType });
          setDeleteFor(null);
          setMergeFor(null);
          setOrgMergeFor(null);
          setPlaceMergeFor(null);
          setAliasFor(null);
          setReviewReason("");
          setReviewComment("");
        }}
      >
        🚫
      </button>
      {item.link_id != null && (
        <button
          type="button"
          style={{ ...chipActionStyle, color: "#1d5ca8" }}
          title="To inna osoba — wskaż właściwą w rejestrze"
          onClick={() => { setRenameFor(null); setMergeFor(item); setAliasFor(null); setSearchQ(""); setSearchResults([]); }}
        >
          ↷
        </button>
      )}
      {entityType === "orgName" && item.organization_id != null && (
        <button
          type="button"
          style={{ ...chipActionStyle, color: "#1d5ca8" }}
          title="Połącz z inną organizacją (globalnie, dla wszystkich dokumentów)"
          onClick={() => {
            setRenameFor(null); setOrgMergeFor(item);
            setDeleteFor(null);
            setExcludeFor(null);
            setMergeFor(null);
            setPlaceMergeFor(null);
            setAliasFor(null);
            setOrgSearchQ("");
            setOrgSearchResults([]);
          }}
        >
          ↷
        </button>
      )}
      {entityType === "orgName" && item.organization_id != null && (
        <button
          type="button"
          style={{ ...chipActionStyle, color: "#667" }}
          title="Dodaj/edytuj krótki opis (widoczny jako podpowiedź w czytniku)"
          onClick={() => {
            setRenameFor(null); setOrgDescriptionFor(item);
            setOrgProposalTokens(undefined);
            setOrgDescriptionText(item.organization_description ?? "");
            setDeleteFor(null);
            setExcludeFor(null);
            setMergeFor(null);
            setOrgMergeFor(null);
            setPlaceMergeFor(null);
            setAliasFor(null);
          }}
        >
          ℹ️
        </button>
      )}
      {entityType === "orgName" && item.organization_link_id != null && (
        item.organization_review_status === "approved"
          ? <span title="Zatwierdzone — NER nie usunie powiązania" style={{ color: "#15803d", marginLeft: 3 }}>✓</span>
          : <button type="button" style={{ ...chipActionStyle, color: "#15803d" }} title="Zatwierdź — chroń przed odświeżeniem NER" onClick={() => void approveOrganization(item)}>✓</button>
      )}
      {entityType === "orgName" && item.id != null && places.length > 0 && (
        <button
          type="button"
          style={{ ...chipActionStyle, color: "#1d5ca8" }}
          title="To nie organizacja, tylko miejsce — połącz z miejscem w tym dokumencie"
          onClick={() => {
            setRenameFor(null); setPlaceMergeFor(item);
            setDeleteFor(null);
            setExcludeFor(null);
            setMergeFor(null);
            setOrgMergeFor(null);
            setAliasFor(null);
          }}
        >
          🗺️
        </button>
      )}
      {entityType === "*" && item.id != null && places.filter((p) => p.id !== item.id).length > 0 && (
        <button
          type="button"
          style={{ ...chipActionStyle, color: "#1d5ca8" }}
          title="Połącz z innym miejscem w tym dokumencie"
          onClick={() => {
            setRenameFor(null); setPlaceMergeFor(item);
            setDeleteFor(null);
            setExcludeFor(null);
            setMergeFor(null);
            setOrgMergeFor(null);
            setAliasFor(null);
          }}
        >
          ↷
        </button>
      )}
      {item.person_id != null && (
        <button
          type="button"
          style={{ ...chipActionStyle, color: "#2e7d43" }}
          title="Dodaj alias (przezwisko) do tej osoby"
          onClick={() => { setRenameFor(null); setAliasFor(item); setMergeFor(null); setAliasText(""); }}
        >
          +
        </button>
      )}
    </>
  );

  const debugEntries = (item: EntityItem, element: string, entityType?: string, chapter?: StoredDescriptionText): MenuEntry[] =>
    [{
      label: DEBUG_DATA_LABEL,
      action: () => onDebugData({ chapter, element, name: entityLabel(item), entityType: item.entity_type ?? entityType, item }),
    }];

  const withDebugData = (menuActions: (item: EntityItem) => MenuEntry[], element: string,
    entityType?: string, chapter?: StoredDescriptionText) =>
    (item: EntityItem) => [...menuActions(item), ...debugEntries(item, element, entityType, chapter)];

  // Same grouping, filters and actions as the document-level chips below, applied to any
  const placeChipMenu = (item: EntityItem): MenuEntry[] => item.facility_type && item.place_kind
    ? [{ label: "Otwórz w rejestrze miejsc",
      to: `/places?${new URLSearchParams({ name: item.text, detail_kind: item.place_kind })}` }]
    : placeMenuActions(item);


  // subset of entities (chapter mode). Items keep their ids, so every action still acts on
  // the document's entity rows.
  const renderGroups = (
    source: Partial<EntitiesByType> | null | undefined,
    storedText?: StoredDescriptionText,
    chapterSources?: { text: string; refreshKey: number },
  ) => {
    const scopedOrganizations = (source?.orgName ?? []).filter((item) => !item.is_country);
    const citedOrganizations = scopedOrganizations.filter((item) => item.information_source_id != null);
    const scopedPlaces = [
      ...(source?.geogName ?? []).map((item) => ({ ...item, entity_type: "geogName" as const })),
      ...(source?.placeName ?? []).map((item) => ({ ...item, entity_type: "placeName" as const })),
    ].filter((item) => !item.is_country && item.place_verification_status !== "rejected");
    return (
      <>
        <EntityChips label={"Osoby"} items={source?.persName ?? []}
          menuActions={withDebugData((item) => personMenuActions(item, source?.persName, storedText), "Osoby", "persName", storedText)}
          actions={editMode ? editActions("persName") : undefined} />
        {chapterSources && docId ? (
          <ChapterSourcesPanel apiUrl={apiUrl} apiKey={apiKey ?? ""} docId={docId}
            chapterText={chapterSources.text} refreshKey={chapterSources.refreshKey} editMode={editMode}
            organizationSourceIds={citedOrganizations.map((item) => item.information_source_id).filter((id) => id != null)}
            renderOrganization={(sourceId, sectionLabel) => {
              const item = citedOrganizations.find((candidate) => candidate.information_source_id === sourceId);
              return item && <EntityChips items={[item]} linkInformationSources
                menuActions={withDebugData((candidate) => organizationMenuActions(candidate, storedText), sectionLabel, "orgName", storedText)}
                actions={editMode ? editActions("orgName") : undefined} />;
            }} />
        ) : <EntityChips label={"Źródła cytowane"} items={citedOrganizations}
          linkInformationSources menuActions={withDebugData((item) => organizationMenuActions(item, storedText), "Źródła cytowane", "orgName", storedText)}
          actions={editMode ? editActions("orgName") : undefined} />}
        <OrganizationGroups items={scopedOrganizations.filter((item) => item.information_source_id == null)}
          renderChips={(variant) => <EntityChips {...variant} linkOrganizations
            menuActions={withDebugData((item) => organizationMenuActions(item, storedText), "Organizacje", "orgName", storedText)}
            actions={editMode ? editActions("orgName") : undefined} />} />
        <EntityChips label={"Miejsca"} items={displayedPlaces(scopedPlaces, source?.facility)}
          menuActions={withDebugData(placeChipMenu, "Miejsca", undefined, storedText)}
          actions={(item) => <>
            {item.place_verification_status === "needs_review" && item.proposed_geocode_id != null
              && item.proposed_lat != null && item.proposed_lon != null && (
              <button type="button" className="button" disabled={confirmingPlace !== null}
                onClick={() => void confirmPlace(item)}>Zatwierdź tę lokalizację</button>
            )}
            {item.place_verification_status === "needs_review" && (
              <button type="button" className="button" disabled={confirmingPlace !== null}
                onClick={() => void rejectPlace(item)}>Odrzuć propozycję</button>
            )}
            {editMode && !item.facility_type && editActions("placeName")(item)}
          </>} />
        <EntityChips label={"Nazwy wydarzeń"} items={source?.eventName ?? []}
          menuActions={withDebugData(eventMenuActions, "Nazwy wydarzeń", "eventName", storedText)} />
        <EntityChips label={"Produkty i systemy"} items={source?.productName ?? []}
          menuActions={withDebugData(productMenuActions, "Produkty i systemy", "productName", storedText)} />
        <EntityChips label={"Pojęcia i ideologie"} items={source?.conceptName ?? []}
          menuActions={withDebugData(conceptMenuActions, "Pojęcia i ideologie", "conceptName", storedText)} />
        <EntityChips label={"Grupy etniczne"} items={source?.ethnicGroup ?? []}
          menuActions={withDebugData(ethnicGroupMenuActions, "Grupy etniczne", "ethnicGroup", storedText)} />
      </>
    );
  };

  const mentionEntries: MenuEntry[] = !mentionMenu ? [] : [
    ...baseMenuEntries(entityLabel(mentionMenu.item)),
    ...(mentionMenu.kind === "persName" ? personMenuActions(mentionMenu.item, mentionMenu.chapterPersons, mentionMenu.storedText)
      : mentionMenu.kind === "orgName" ? organizationMenuActions(mentionMenu.item, mentionMenu.storedText)
        : mentionMenu.kind === "concept" ? conceptMenuActions(mentionMenu.item)
        : mentionMenu.kind === "event" ? eventMenuActions(mentionMenu.item)
        : mentionMenu.kind === "product" ? productMenuActions(mentionMenu.item)
        : mentionMenu.kind === "ethnicGroup" ? ethnicGroupMenuActions(mentionMenu.item)
        : placeMenuActions(mentionMenu.item)),
    ...debugEntries(mentionMenu.item,
      `Wzmianka w tekście (${KIND_LABELS[mentionMenu.item.is_country ? "country" : mentionMenu.kind]})`,
      mentionMenu.kind === "place" ? undefined : mentionMenu.kind === "concept" ? "conceptName"
        : mentionMenu.kind === "event" ? "eventName" : mentionMenu.kind === "product" ? "productName" : mentionMenu.kind,
      mentionMenu.storedText),
  ];
  const mentionItemStyle: React.CSSProperties = { display: "block", width: "100%", textAlign: "left",
    padding: "6px 8px", boxSizing: "border-box", background: "transparent", border: 0, cursor: "pointer" };

  return (
    <div style={{ marginTop: "10px", padding: "8px", border: "1px solid #ddd", borderRadius: "6px" }}>
      {reopenFor === docId && (
        <dialog ref={showReopenDialog} aria-labelledby={reopenTitleId} aria-describedby={reopenDetailsId}
          style={{ margin: "auto", maxWidth: "min(32rem, calc(100vw - 3rem))" }}
          onCancel={(event) => { event.preventDefault(); setReopenFor(null); }}>
          <h3 id={reopenTitleId}>Otworzyć dokument do edycji?</h3>
          <div id={reopenDetailsId}>
            <p>Dokument ma zapisane embeddingi. Ponowne otwarcie usunie je razem z chunkami, encjami i wynikami analiz.</p>
            <p>Pasek przeliczy statusy etapów na podstawie zapisanych wyników. Ręczne oznaczenia ukończenia zostaną zachowane.</p>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "flex-end", gap: 8 }}>
            <button type="button" className="button" autoFocus onClick={() => setReopenFor(null)}>Anuluj</button>
            <button type="button" className="button" disabled={externalDisabled || enrichmentActive}
              onClick={() => void handleRefresh(true)}>Otwórz do edycji i ponów NER</button>
          </div>
        </dialog>
      )}
      {researchFor && <EntityResearchDialog {...researchFor} docId={docId} apiUrl={apiUrl} headers={jsonHeaders}
        onClose={() => setResearchFor(null)}
        onSaved={() => { setResearchFor(null); setMessage("Zapisano uzupełnienie w rejestrze."); fetchEntities(); }} />}
      {registeringConcept && docId && (
        <ConceptRegistryDialog key={registeringConcept.id ?? registeringConcept.text} name={registeringConcept.text}
          docId={docId} apiUrl={apiUrl} headers={jsonHeaders} onClose={() => setRegisteringConcept(null)}
          current={registeringConcept.registry_concept
            ? { id: registeringConcept.registry_concept.id, surface: registeringConcept.registry_concept.surface } : null}
          onDone={(text) => { setRegisteringConcept(null); setMessage(text); fetchEntities(); }} />
      )}
      {mentionMenu && mentionEntries.length > 0 && (
        <div role="menu" ref={mentionMenuRef} aria-label={`Działania: ${entityLabel(mentionMenu.item)}`}
          style={{ position: "fixed", zIndex: 30, minWidth: 230, maxWidth: "calc(100vw - 16px)", maxHeight: mentionPlace?.maxHeight ?? "70vh",
            overflowY: "auto", padding: 4, background: "white", border: "1px solid #b9c8de", borderRadius: 6,
            boxShadow: "0 2px 8px #0003",
            left: Math.max(8, Math.min(mentionMenu.x, window.innerWidth - 250)),
            top: mentionPlace?.top ?? Math.max(8, mentionMenu.y) }}>
          <div style={{ padding: "2px 8px", fontSize: "0.8em", color: "#667" }}>{entityLabel(mentionMenu.item)}</div>
          {mentionEntries.map((entry) => {
            if (entry.to) {
              return (
                <a key={entry.label} role="menuitem" href={entry.to} target="_blank" rel="noopener noreferrer"
                  onClick={() => onMentionMenuClose?.()} style={{ ...mentionItemStyle, color: "inherit", textDecoration: "none" }}>
                  {entry.label}
                </a>
              );
            }
            if (entry.children) {
              const subOpen = openMentionSub === entry.label;
              return (
                <React.Fragment key={entry.label}>
                  <button type="button" role="menuitem" aria-expanded={subOpen} style={mentionItemStyle}
                    onClick={() => setOpenMentionSub(subOpen ? null : entry.label)}>
                    {entry.label} {subOpen ? "▾" : "▸"}
                  </button>
                  {subOpen && entry.children.map((child) => (
                    <button key={child.label} type="button" role="menuitem" style={{ ...mentionItemStyle, paddingLeft: 24 }}
                      onClick={() => { onMentionMenuClose?.(); child.action?.(); }}>{child.label}</button>
                  ))}
                </React.Fragment>
              );
            }
            return (
              <button key={entry.label} type="button" role="menuitem" style={mentionItemStyle}
                onClick={() => { onMentionMenuClose?.(); entry.action?.(); }}>{entry.label}</button>
            );
          })}
        </div>
      )}
      {(() => {
        const detectButtons = (
          <>
        <button className={"button"} type="button"
          disabled={isRefreshing || isDetectingCountries || isProposingGeopolitics || enrichmentActive || externalDisabled}
          onClick={handleDetectCountries}>
          {isDetectingCountries ? "Wykrywam państwa..." : "Wykryj państwa"}
        </button>
        <button className={"button"} type="button" disabled={isRefreshing || isDetectingCountries || isProposingGeopolitics || enrichmentActive || externalDisabled} onClick={() => void handleRefresh()}>
          {isRefreshing ? "Wykrywam..." : "Wykryj osoby, miejsca i obiekty"}
        </button>
          </>
        );
        const geopoliticsButton = (
        <button className={"button"} type="button"
          title="Model (domyślny z strony Geopolityka) tylko proponuje wydarzenia i zmiany relacji między państwami; nic nie trafia na mapę bez Twojego zatwierdzenia."
          disabled={isRefreshing || isDetectingCountries || isProposingGeopolitics || enrichmentActive || externalDisabled}
          onClick={handleProposeGeopolitics}>
          {isProposingGeopolitics ? "Analizuję geopolitykę..." : "Zaproponuj relacje geopolityczne"}
        </button>
        );
        const editButton = !isEmpty && (
          <button className={"button"} type="button" onClick={() => { setRenameFor(null); setEditMode(!editMode); setMergeFor(null); setOrgMergeFor(null); setPlaceMergeFor(null); setAliasFor(null); setExcludeFor(null); setDeleteFor(null); }}>
            {editMode ? "Zakończ edycję" : "Edytuj"}
          </button>
        );
        return (
          <>
            <div role="group" aria-label="Akcje dla całego dokumentu"
              className={chapterRenderer && !actionsOpen ? actionStyles.closed : undefined}
              style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 6 }}>
              <strong>Osoby, miejsca i obiekty (NER)</strong>
              {chapterRenderer && <button type="button" className={actionStyles.toggle} aria-expanded={actionsOpen}
                onClick={() => setActionsOpen((open) => !open)}>
                {actionsOpen ? "▾" : "▸"} Akcje dla całego dokumentu
              </button>}
              {actionGroups?.first}
              {actionGroups?.text}
              {detectButtons}
              {actionGroups?.analysis}
              {actionGroups?.detection}
              {geopoliticsButton}
              {editButton}
              {headerExtra}
              {actionGroups?.last}
            </div>
            {actionGroups?.status}
          </>
        );
      })()}
      {/* The result of an action sits right under the buttons that started it: on /ner/:id this panel also holds every
          chip, so a message at the very bottom was several screens away. The polite live region stays mounted (a region
          that appears together with its text is often not announced); an error with technical details is a role="alert". */}
      <div role="status" aria-live="polite">
        {message && !messageDetails && (
          <div style={{ marginTop: "6px", color: message.startsWith("Pełna weryfikacja") ? "#2e7d43" : "#a33" }}>
            {message}
          </div>
        )}
      </div>
      {message && messageDetails && (
        <div role="alert" style={{ marginTop: "6px", color: "#a33" }}>
          {message}
          <RequestErrorDetails details={messageDetails} />
        </div>
      )}
      {docId && <DocumentRelationProposals apiUrl={apiUrl} apiKey={apiKey ?? ""} docId={docId} refreshKey={relationProposalsKey} disabled={externalDisabled} />}
      {docId && countrySettingsDocId === docId && <CountryModeControls key={`${apiUrl}:${apiKey}:${docId}`} docId={docId} />}
      {docId && <CountryDetectionHistory docId={docId} apiUrl={apiUrl} apiKey={apiKey} detectionId={detectionId} />}
      {nerUnavailableAt && (
        <div style={{
          marginTop: 8, padding: 8, background: "#fff7ed", border: "1px solid #fdba74",
          borderRadius: 6, fontSize: "0.85em", color: "#9a3412",
        }}>
          ⚠️ Serwis NER był niedostępny ({new Date(nerUnavailableAt).toLocaleString("pl-PL")}) — lista poniżej
          może być pusta lub niepełna niezależnie od zawartości dokumentu. Spróbuj ponownie za chwilę.
        </div>
      )}
      {enrichmentActive && (
        <div style={{ marginTop: 8, color: "#667", fontSize: "0.9em" }}>
          Pełna weryfikacja encji trwa
          {Object.values(enrichmentJob?.progress?.stages ?? {}).length > 0
            ? ` — ${Object.values(enrichmentJob?.progress?.stages ?? {})
              .filter((stage) => stage.label !== "Gotowe")
              .map((stage) => `${stage.label}: ${stage.current} z ${stage.total}`)
              .join(" · ")}`
            : ""}.
          Wyniki odświeżą się automatycznie.
        </div>
      )}
      {enrichmentJob?.status === "failed" && (
        <div style={{ marginTop: 8, color: "#a33", fontSize: "0.9em" }}>
          Pełna weryfikacja encji nie powiodła się: {enrichmentJob.error || "nieznany błąd"}. Kliknij ponownie, aby spróbować jeszcze raz.
        </div>
      )}
      {!hideCountriesRow && countries.length > 0 && (
        <div style={{ marginTop: "6px" }}>
          <strong>Państwa:</strong>{" "}
          {[...countries].sort((a, b) => a.name_pl.localeCompare(b.name_pl, "pl")).map((country) => (
            <span key={country.slug} style={chipStyle}>
              <ElementMenu docId={docId} element="Państwa dokumentu" name={country.name_pl} details={[["Tag", country.slug]]}
                actions={countrySearchActions(country.name_pl)}>
                {country.name_pl}
              </ElementMenu>
            </span>
          ))}
        </div>
      )}
      {chapterRenderer ? chapterRenderer(renderGroups) : <>
      <EntityChips label={"Osoby"} items={persons} menuActions={withDebugData(personMenuActions, "Osoby", "persName")}
        actions={editMode ? editActions("persName") : undefined} />
      <EntityChips
        label={"Źródła cytowane"}
        items={citedSources}
        linkInformationSources
        menuActions={withDebugData(organizationMenuActions, "Źródła cytowane", "orgName")}
        actions={editMode ? editActions("orgName") : undefined}
      />
      <OrganizationGroups items={otherOrganizations}
        renderChips={(variant) => <EntityChips {...variant} linkOrganizations
          menuActions={withDebugData(organizationMenuActions, "Organizacje", "orgName")}
          actions={editMode ? editActions("orgName") : undefined} />} />
      <EntityChips label={"Miejsca"} items={displayedPlaces(places, facilities)} menuActions={withDebugData(placeChipMenu, "Miejsca")}
        actions={(item) => <>
          {item.place_verification_status === "needs_review" && item.proposed_geocode_id != null
            && item.proposed_lat != null && item.proposed_lon != null && (
            <button type="button" className="button" disabled={confirmingPlace !== null}
              onClick={() => void confirmPlace(item)}>Zatwierdź tę lokalizację</button>
          )}
          {item.place_verification_status === "needs_review" && (
            <button type="button" className="button" disabled={confirmingPlace !== null}
              onClick={() => void rejectPlace(item)}>Odrzuć propozycję</button>
          )}
          {editMode && !item.facility_type && editActions("placeName")(item)}
        </>} />
      <EntityChips label={"Pojęcia i ideologie"} items={entities?.conceptName ?? []}
        menuActions={withDebugData(conceptMenuActions, "Pojęcia i ideologie", "conceptName")} />
      </>}
      <RejectedPlaces key={docId} docId={docId} items={rejectedPlaces} />
      {docId && (
        <div style={{ marginTop: 4, fontSize: "0.85em", color: "#667" }}>
          Encja źle rozpoznana lub bez lokalizacji?
          <SkillHint skill="/lenie-entity-diagnose" command={`/lenie-entity-diagnose ${docId}`}>
            Skill sprawdzi, dlaczego encja nie została rozpoznana, zgeokodowana lub połączona, i zaproponuje poprawkę.
            Podaj dokładny tekst encji lub rozdział.
          </SkillHint>
        </div>
      )}
      {placeTags.length > 0 && (
        <div style={{ marginTop: 4, fontSize: "0.85em", color: "#667" }}>
          Tagi miejsc: {placeTags.join(", ")}
          <InfoTip label="Czym są tagi miejsc">
            <strong>Tagi miejsc (miejsce-…)</strong> to podsumowanie miejsc potwierdzonych w tym dokumencie,
            zapisane w tagach dokumentu. Tu tylko do odczytu.
            <br /><br />
            <strong>Jak powstają:</strong> po wykryciu encji worker geokoduje miejsca, a model językowy wybiera
            te, które dokument faktycznie omawia. Nazwa kanoniczna z geokodera staje się tagiem. „Popraw nazwę”
            geokoduje poprawioną nazwę i dopisuje jej tag. Tag znika przy usunięciu ostatniej encji tego
            miejsca oraz przy otwarciu dokumentu do edycji.
            <br /><br />
            <strong>Gdzie są używane:</strong> w wyszukiwarce tagi są częścią przeszukiwanego tekstu dokumentu
            (dopasowanie tekstowe i ocena trafności); nie ma osobnego filtra po tagach. Widać je też w polu
            tagów edytora i w czytniku. Mapa ich nie używa: kraje bierze z tagów kraj-…, a punkty
            ze współrzędnych encji.
            <br /><br />
            <strong>Inne tagi:</strong> tematyczne (np. geopolityka, wojsko), nadawane przez model; kraj-…
            (omawiane państwa); tagi z notatek Obsidiana (np. wiedza-…) i własne. Pytania kontrolne są dobierane
            po zgodności tagów dokumentu z tagami pytań.
          </InfoTip>
        </div>
      )}
      <EntityChips label={"Obiekty infrastruktury"} items={facilities.filter((item) => !item.place_kind)}
        menuActions={withDebugData(() => [], "Obiekty infrastruktury", "facility")} />
      {elementMenu.node}

      <div style={chapterRenderer ? { position: "sticky", bottom: 0, zIndex: 5, maxHeight: "50vh", overflowY: "auto" } : undefined}>
      {mergeHint && (
        <div style={{ marginTop: 8 }}>
          <span>{mergeHint.conflict
            ? `Miejsce „${mergeHint.target.text}” już istnieje — połączyć?`
            : `To samo miejsce co „${mergeHint.target.text}” — połączyć?`}</span>
          <button type="button" disabled={isMergingPlace}
            onClick={() => void mergePlaces(mergeHint.source, mergeHint.target)}>Połącz</button>
          <button type="button" disabled={isMergingPlace} onClick={() => setMergeHint(null)}>Nie</button>
        </div>
      )}
      {manualRenameFor && (
        <div onKeyDown={(event) => {
          if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
            event.preventDefault(); event.stopPropagation(); void handleManualRename();
          }
        }} style={{ marginTop: 8, padding: 8, background: "#eef4ff", borderRadius: 6 }}>
          <label>Popraw nazwę pojęcia
            <input autoFocus value={manualRenameText} maxLength={500} disabled={isManualRenaming}
              onChange={(event) => setManualRenameText(event.target.value)} />
          </label>
          <button type="button" className="button" disabled={isManualRenaming || !manualRenameText.trim()}
            onClick={() => void handleManualRename()}>Zatwierdź</button>
          <button type="button" disabled={isManualRenaming} onClick={() => setManualRenameFor(null)}>Anuluj</button>
        </div>
      )}
      {renameFor && (
        <div onKeyDown={(event) => {
          if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
            event.preventDefault(); event.stopPropagation(); void handleRename();
          }
        }}
          style={{ marginTop: 8, padding: 8, background: "#eef4ff", borderRadius: 6 }}>
          <label>{renameFor.organization_id != null ? "Popraw nazwę organizacji" : "Popraw nazwę miejsca"}
            <input autoFocus value={renameText} maxLength={500} disabled={isRenaming}
              onChange={(event) => setRenameText(event.target.value)} />
          </label>
          {renameDuplicate && (
            <div style={{ fontSize: "0.9em" }}>
              To samo miejsce co „{renameDuplicate.text}” (już jest w tym dokumencie) — zamiast zmieniać nazwę,
              połącz je. Tekst dokumentu zostaje bez zmian, a ta forma (np. odmiana) dopisuje się do „{renameDuplicate.text}”.
            </div>
          )}
          {renameFor.organization_id == null && !renameDuplicate && (
            <label style={{ display: "block", fontSize: "0.9em" }}>
              <input type="checkbox" checked={renameFixText} disabled={isRenaming}
                onChange={(event) => setRenameFixText(event.target.checked)} />
              {" "}Poprawna pisownia — to błąd transkrypcji: popraw też tekst dokumentu
            </label>
          )}
          {renameFor.organization_id != null && (
            <div style={{ color: "#667", fontSize: "0.85em" }}>
              Zmiana jest globalna: dotyczy rejestru organizacji, tego i innych dokumentów oraz powiązanego
              źródła. Stara nazwa zostaje aliasem.
            </div>
          )}
          <button type="button" className="button" disabled={isRenaming || isMergingPlace || !renameText.trim()}
            onClick={() => void handleRename()}>{renameDuplicate ? `Połącz z „${renameDuplicate.text}”` : "Zatwierdź"}</button>
          <button type="button" disabled={isRenaming || isMergingPlace} onClick={() => setRenameFor(null)}>Anuluj</button>
        </div>
      )}

      {toOrgFor && (
        <div onKeyDown={(event) => {
          if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
            event.preventDefault(); event.stopPropagation(); void changePersonToOrganization();
          }
        }}
          style={{ marginTop: 8, padding: 8, background: "#eef4ff", borderRadius: 6 }}>
          <label>Nazwa organizacji (zamiast „{toOrgFor.text}”)
            <input autoFocus value={toOrgText} maxLength={500} disabled={isRetyping}
              onChange={(event) => setToOrgText(event.target.value)} />
          </label>
          <button type="button" className="button" disabled={isRetyping || !toOrgText.trim()}
            onClick={() => void changePersonToOrganization()}>Zmień na organizację</button>
          <button type="button" disabled={isRetyping} onClick={() => setToOrgFor(null)}>Anuluj</button>
        </div>
      )}

      {toPlaceFor && (
        <div onKeyDown={(event) => {
          if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
            event.preventDefault(); event.stopPropagation(); void changePersonToPlace();
          }
        }}
          style={{ marginTop: 8, padding: 8, background: "#eef4ff", borderRadius: 6 }}>
          <label>Nazwa miejsca (zamiast „{toPlaceFor.text}”)
            <input autoFocus value={toPlaceText} maxLength={500} disabled={isRetyping}
              onChange={(event) => setToPlaceText(event.target.value)} />
          </label>
          <button type="button" className="button" disabled={isRetyping || !toPlaceText.trim()}
            onClick={() => void changePersonToPlace()}>Zmień na miejsce</button>
          <button type="button" disabled={isRetyping} onClick={() => setToPlaceFor(null)}>Anuluj</button>
        </div>
      )}

      {wikiFor && (
        <div onKeyDown={(event) => {
          if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
            event.preventDefault(); event.stopPropagation(); void savePlaceWikipedia();
          }
        }}
          style={{ marginTop: 8, padding: 8, background: "#eef4ff", borderRadius: 6 }}>
          <label>Artykuł Wikipedii dla „{wikiFor.text}”
            <input autoFocus value={wikiText} maxLength={500} disabled={isRetyping} placeholder="https://pl.wikipedia.org/wiki/…"
              onChange={(event) => setWikiText(event.target.value)} />
          </label>
          <div style={{ color: "#667", fontSize: "0.85em" }}>
            Link zapisuje się globalnie dla {wikiFor.organization_id != null ? "organizacji" : "miejsca"} (dotyczy też innych
            dokumentów). Pusty adres usuwa link.
          </div>
          <button type="button" className="button" disabled={isRetyping || (!wikiText.trim() && !wikiFor.wikipedia_url)}
            onClick={() => void savePlaceWikipedia()}>Zapisz</button>
          <button type="button" disabled={isRetyping} onClick={() => setWikiFor(null)}>Anuluj</button>
        </div>
      )}

      {splitFor && (
        <div onKeyDown={(event) => {
          if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
            event.preventDefault(); event.stopPropagation(); void splitEntity();
          }
        }}
          style={{ marginTop: 8, padding: 8, background: "#eef4ff", borderRadius: 6 }}>
          <label>Podziel „{splitFor.text}” na (nazwy oddzielone przecinkami)
            <input autoFocus value={splitText} maxLength={500} disabled={isRetyping}
              onChange={(event) => setSplitText(event.target.value)} />
          </label>
          <div style={{ color: "#667", fontSize: "0.85em" }}>
            {splitKind === "organization"
              ? "Każda część to osobna organizacja z rejestru (nowa, jeśli jeszcze jej nie ma); wystąpienia w tekście zostają przypisane."
              : "Każda część to osobne miejsce (państwo trafia do „Państw”); wystąpienia w tekście zostają przypisane."}
          </div>
          <button type="button" className="button" disabled={isRetyping || splitParts.length < 2}
            onClick={() => void splitEntity()}>Podziel</button>
          <button type="button" disabled={isRetyping} onClick={() => setSplitFor(null)}>Anuluj</button>
        </div>
      )}

      {deleteFor && (
        <div style={{ marginTop: 8, padding: 8, background: "#fff4f0", borderRadius: 6 }}>
          <div>Usuń „{deleteFor.text}” i zapisz informację o błędzie:</div>
          {reviewFields}
          <button
            className={"button"}
            type="button"
            disabled={!reviewFormValid}
            style={{ marginTop: 8 }}
            onClick={handleDelete}
          >
            Usuń encję
          </button>
          <button
            type="button"
            style={{ ...chipActionStyle, marginLeft: 8 }}
            onClick={() => setDeleteFor(null)}
          >
            ✕ anuluj
          </button>
        </div>
      )}

      {excludeFor && (
        <div style={{ marginTop: 8, padding: 8, background: "#fff4f0", borderRadius: 6 }}>
          <div style={{ marginBottom: 4 }}>
            Nie wykrywaj więcej „{excludeFor.item.text}":
          </div>
          {reviewFields}
          <button className={"button"} type="button" disabled={!reviewFormValid} style={{ marginTop: 8 }} onClick={() => handleExclude("global")}>
            Globalnie
          </button>
          <button className={"button"} type="button" disabled={!reviewFormValid} style={{ marginLeft: 8, marginTop: 8 }} onClick={() => handleExclude("author")}>
            Tylko dla autora tego dokumentu
          </button>
          <button className={"button"} type="button" disabled={!reviewFormValid} style={{ marginLeft: 8, marginTop: 8 }} onClick={() => handleExclude("document")}>
            Tylko w tym dokumencie
          </button>
          <button type="button" style={{ ...chipActionStyle, marginLeft: 8 }} onClick={() => setExcludeFor(null)}>✕ anuluj</button>
        </div>
      )}

      {slipFor && (
        <div onKeyDown={(event) => {
          if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
            event.preventDefault(); event.stopPropagation(); void markTranscriptionError();
          }
        }}
          style={{ marginTop: 8, padding: 8, background: "#eef4ff", borderRadius: 6 }}>
          <label>„{slipFor.text}” to błąd transkrypcji nazwy (encja już występująca w dokumencie, bez aliasu w rejestrze)
            <input autoFocus value={slipText} maxLength={500} disabled={isRetyping} list="slip-targets"
              placeholder="Poprawna nazwa, np. Huti" onChange={(event) => setSlipText(event.target.value)} />
          </label>
          <datalist id="slip-targets">
            {[...persons, ...organizations, ...allPlaces, ...(entities?.orgName ?? []).filter((o) => o.is_country)]
              .filter((candidate) => candidate.id !== slipFor.id)
              .map((candidate) => <option key={`${candidate.entity_type ?? ""}${candidate.id}`} value={candidate.text} />)}
          </datalist>
          <button type="button" className="button" disabled={isRetyping || !slipText.trim()}
            onClick={() => void markTranscriptionError()}>Oznacz</button>
          <button type="button" disabled={isRetyping} onClick={() => setSlipFor(null)}>Anuluj</button>
        </div>
      )}

      {realNameFor && (
        <div onKeyDown={(event) => {
          if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
            event.preventDefault(); event.stopPropagation(); void assignRealName();
          }
        }}
          style={{ marginTop: 8, padding: 8, background: "#eef4ff", borderRadius: 6 }}>
          <label>Prawdziwe nazwisko osoby „{realNameFor.text}” (z rejestru albo nowa osoba)
            <input autoFocus value={realNameText} maxLength={500} disabled={isRetyping}
              onChange={(event) => setRealNameText(event.target.value)} />
          </label>
          <button type="button" className="button" disabled={isRetyping || !realNameText.trim()}
            onClick={() => void assignRealName()}>Zapisz</button>
          <button type="button" disabled={isRetyping} onClick={() => setRealNameFor(null)}>Anuluj</button>
        </div>
      )}

      {mergeFor && (
        <div style={{ marginTop: 8, padding: 8, background: "#f0f6ff", borderRadius: 6 }}>
          <div style={{ marginBottom: 4 }}>
            „{mergeFor.text}" to inna osoba — wyszukaj właściwą w rejestrze:
            <button type="button" style={{ ...chipActionStyle, marginLeft: 8 }} onClick={() => setMergeFor(null)}>✕ anuluj</button>
          </div>
          <input
            value={searchQ}
            onChange={(e) => handlePersonSearch(e.target.value)}
            placeholder="Nazwisko osoby…"
            style={{ padding: "4px 8px", width: 260 }}
          />
          {searchResults.filter((p) => p.id !== mergeFor.person_id).map((p) => (
            <div key={p.id} style={{ padding: "3px 0" }}>
              <button className={"button"} type="button" onClick={() => handleMergePick(p)}>wybierz</button>
              {" "}<strong>{p.canonical_name}</strong>
              {p.description && <span style={{ color: "#667" }}> — {p.description}</span>}
              {p.wikidata_qid && <span style={{ color: "#999" }}> ({p.wikidata_qid})</span>}
            </div>
          ))}
        </div>
      )}

      {orgMergeFor && (
        <div style={{ marginTop: 8, padding: 8, background: "#f0f6ff", borderRadius: 6 }}>
          <div style={{ marginBottom: 4 }}>
            Połącz „{orgMergeFor.text}" z inną organizacją (globalnie — obowiązuje też w przyszłych dokumentach):
            <button type="button" style={{ ...chipActionStyle, marginLeft: 8 }} onClick={() => setOrgMergeFor(null)}>✕ anuluj</button>
          </div>
          {organizations.filter((o) => o.id !== orgMergeFor.id).length > 0 && (
            <div style={{ marginBottom: 6 }}>
              <div style={{ color: "#667", fontSize: "0.85em" }}>W tym dokumencie:</div>
              {organizations.filter((o) => o.id !== orgMergeFor.id).map((o) => (
                <div key={o.id} style={{ padding: "3px 0" }}>
                  <button className={"button"} type="button" onClick={() => {
                    if (o.organization_id != null) {
                      const source = orgMergeFor;
                      setOrgMergeFor(null);
                      void openMergePreview(source, o.organization_id, o.id);
                    } else {
                      void handleOrgMergePick({ targetEntityId: o.id });
                    }
                  }}>
                    wybierz
                  </button>
                  {" "}<strong>{o.text}</strong>
                </div>
              ))}
            </div>
          )}
          <div style={{ color: "#667", fontSize: "0.85em" }}>Albo szukaj w globalnym rejestrze:</div>
          <input
            value={orgSearchQ}
            onChange={(e) => handleOrgSearch(e.target.value)}
            placeholder="Nazwa organizacji…"
            style={{ padding: "4px 8px", width: 260 }}
          />
          {orgSearchResults.filter((o) => o.id !== orgMergeFor.organization_id).map((o) => (
            <div key={o.id} style={{ padding: "3px 0" }}>
              <button className={"button"} type="button" onClick={() => {
                const source = orgMergeFor;
                setOrgMergeFor(null);
                void openMergePreview(source, o.id);
              }}>
                wybierz
              </button>
              {" "}<strong>{o.canonical_name}</strong>
              {o.aliases.length > 0 && <span style={{ color: "#667" }}> ({o.aliases.join(", ")})</span>}
              <span style={{ color: "#999" }}> — {o.document_count} dok.</span>
            </div>
          ))}
        </div>
      )}

      {mergePreview && (mergePreview.data ? (
        <OrganizationMergePreview
          preview={mergePreview.data}
          busy={isMergingOrg}
          onConfirm={() => void confirmMergePreview()}
          onCancel={() => setMergePreview(null)}
        />
      ) : (
        <div style={{ marginTop: 8, padding: 8, background: "#f0f6ff", borderRadius: 6 }}>
          {mergePreview.error ?? "Pobieram porównanie organizacji…"}
          <button type="button" style={{ ...chipActionStyle, marginLeft: 8 }} onClick={() => setMergePreview(null)}>✕ zamknij</button>
        </div>
      ))}

      {personDocMergeFor && (
        <div style={{ marginTop: 8, padding: 8, background: "#f0f6ff", borderRadius: 6 }}>
          <div style={{ marginBottom: 4 }}>
            Połącz „{personDocMergeFor.item.text}” z inną osobą (zostanie nazwą połączonej osoby):
            <button type="button" style={{ ...chipActionStyle, marginLeft: 8 }} onClick={() => setPersonDocMergeFor(null)}>✕ anuluj</button>
          </div>
          <div style={{ marginBottom: 4, fontSize: "0.9em", color: "#475569" }}>
            Zaznacz „dołącz” przy innych osobach, które też mają trafić do tej samej osoby, a potem „scal do tej osoby” przy właściwej.
            {personMergeExtra.length > 0 && ` Zaznaczono dodatkowo: ${personMergeExtra.length}.`}
          </div>
          {personDocMergeFor.chapter && (
            <label style={{ marginRight: 12 }}>
              <input type="checkbox" checked={personMergeAll} onChange={(event) => setPersonMergeAll(event.target.checked)} />{" "}
              cały dokument (domyślnie tylko ten rozdział)
            </label>
          )}
          <input type="search" value={personMergeQuery} placeholder="Szukaj osoby…" aria-label="Szukaj osoby do połączenia"
            onChange={(event) => setPersonMergeQuery(event.target.value)} style={{ padding: "2px 6px", marginBottom: 4 }} />
          {(() => {
            // People sharing a word with the source ("Andy Stone" for "Stone") come first.
            const words = personDocMergeFor.item.text.toLowerCase().split(/\s+/);
            const shares = (person: EntityItem) => person.text.toLowerCase().split(/\s+/).some((word) => words.includes(word));
            const needle = personMergeQuery.trim().toLowerCase();
            const pool = personDocMergeFor.chapter && !personMergeAll ? personDocMergeFor.chapter : persons;
            return pool.filter((person) => person.id !== personDocMergeFor.item.id && person.id != null
              && (!needle || person.text.toLowerCase().includes(needle)))
              .sort((a, b) => Number(shares(b)) - Number(shares(a)) || a.text.localeCompare(b.text, "pl"));
          })().map((person) => (
            <div key={person.id} style={{ padding: "3px 0" }}>
              <button className={"button"} type="button" disabled={isMergingPlace}
                onClick={() => void mergeDocumentPersons(
                  [personDocMergeFor.item, ...persons.filter((other) => other.id != null && personMergeExtra.includes(other.id))],
                  person)}>
                {(() => {
                  const count = 1 + personMergeExtra.filter((id) => id !== person.id).length;
                  return count > 1 ? `scal ${count} do tej osoby` : "scal do tej osoby";
                })()}
              </button>
              {" "}<label>
                <input type="checkbox" checked={person.id != null && personMergeExtra.includes(person.id)}
                  onChange={(event) => setPersonMergeExtra((current) => event.target.checked
                    ? [...current, person.id as number] : current.filter((id) => id !== person.id))} />
                {" "}dołącz
              </label>
              {" "}<strong>{person.text}</strong>
            </div>
          ))}
        </div>
      )}

      {placeMergeFor && (
        <div style={{ marginTop: 8, padding: 8, background: "#f0f6ff", borderRadius: 6 }}>
          <div style={{ marginBottom: 4 }}>
            Połącz „{placeMergeFor.text}" z innym miejscem w tym dokumencie:
            <button type="button" style={{ ...chipActionStyle, marginLeft: 8 }} onClick={() => setPlaceMergeFor(null)}>✕ anuluj</button>
          </div>
          <input type="search" value={placeMergeQuery} placeholder="Szukaj miejsca…" aria-label="Szukaj miejsca do połączenia"
            onChange={(event) => setPlaceMergeQuery(event.target.value)} style={{ padding: "2px 6px", marginBottom: 4 }} />
          {(() => {
            // Names that start alike come first ("Rijad" for "Riad"), then the rest alphabetically.
            const own = placeMergeFor.text.toLowerCase();
            const prefix = (name: string) => {
              const other = name.toLowerCase();
              let n = 0;
              while (n < own.length && n < other.length && own[n] === other[n]) n += 1;
              return n;
            };
            const needle = placeMergeQuery.trim().toLowerCase();
            return places.filter((p) => p.id !== placeMergeFor.id && (!needle || p.text.toLowerCase().includes(needle)))
              .sort((a, b) => prefix(b.text) - prefix(a.text) || a.text.localeCompare(b.text, "pl"));
          })().map((p) => (
            <div key={p.id} style={{ padding: "3px 0" }}>
              <button className={"button"} type="button" onClick={() => handlePlaceMergePick(p)}>wybierz</button>
              {" "}<strong>{p.text}</strong>
            </div>
          ))}
        </div>
      )}

      {sourceDetailsFor && (
        <div style={{ marginTop: 8, padding: 8, background: "#f0fff4", borderRadius: 6 }}>
          <div style={{ marginBottom: 4 }}>
            Dane źródła: <strong>{sourceDetailsFor.text}</strong>
            <button type="button" style={{ ...chipActionStyle, marginLeft: 8 }} onClick={() => setSourceDetailsFor(null)}>✕ anuluj</button>
          </div>
          <label style={{ display: "block" }}>Typ źródła
            <input list="entities-source-types" value={sourceType} maxLength={30} disabled={isSavingSource}
              placeholder="np. gazeta, portal, agencja" onChange={(event) => setSourceType(event.target.value)}
              style={{ padding: "4px 8px", marginLeft: 6, width: 220 }} />
            <datalist id="entities-source-types">
              {["newspaper", "portal", "news agency", "agency", "institution", "company", "organization"].map((type) => (
                <option key={type} value={type} />
              ))}
            </datalist>
          </label>
          <label style={{ display: "block", marginTop: 4 }}>Strona (adres lub domena)
            <input value={sourceDomain} disabled={isSavingSource} placeholder="np. https://www.telegraph.co.uk/"
              onChange={(event) => setSourceDomain(event.target.value)}
              style={{ padding: "4px 8px", marginLeft: 6, width: 280 }} />
          </label>
          <label style={{ display: "block", marginTop: 4 }}>Opis (np. rok założenia, kraj, profil)
            <textarea value={sourceDescription} disabled={isSavingSource} rows={3} maxLength={2000}
              placeholder="np. brytyjski dziennik założony w 1855 w Londynie"
              onChange={(event) => setSourceDescription(event.target.value)}
              style={{ display: "block", padding: "4px 8px", width: "min(520px, 95%)" }} />
          </label>
          <button className={"button"} type="button" style={{ marginTop: 6 }} disabled={isSavingSource}
            onClick={() => void handleSourceDetailsSubmit()}>Zapisz</button>
        </div>
      )}

      {countryFor?.organization_id != null && (
        <OrganizationCountryForm key={countryFor.organization_id} apiUrl={apiUrl} apiKey={apiKey ?? ""}
          organizationId={countryFor.organization_id} name={countryFor.text}
          onClose={() => setCountryFor(null)} onSaved={() => { setCountryFor(null); fetchEntities(); }} />
      )}

      {orgDescriptionFor && (
        <div style={{ marginTop: 8, padding: 8, background: "#f0fff4", borderRadius: 6 }}>
          <div style={{ marginBottom: 4 }}>
            Krótki opis dla: <strong>{orgDescriptionFor.text}</strong> (widoczny jako podpowiedź na chipie w czytniku)
            <button type="button" style={{ ...chipActionStyle, marginLeft: 8 }} onClick={() => setOrgDescriptionFor(null)}>✕ anuluj</button>
          </div>
          <textarea
            value={orgDescriptionText}
            onChange={(e) => setOrgDescriptionText(e.target.value)}
            placeholder="np. francuski operator energetyczny, właściciel elektrowni jądrowych"
            rows={2}
            style={{ padding: "4px 8px", width: "min(420px, 95%)" }}
          />
          <div>
            <button className={"button"} type="button" style={{ marginTop: 6 }} onClick={handleOrgDescriptionSubmit}>
              Zapisz
            </button>
            <button className={"button"} type="button" style={{ marginTop: 6, marginLeft: 8 }}
              disabled={orgDescriptionBusy || orgDescriptionFor.id == null} onClick={handleOrgDescriptionSuggest}
              title="Pokaż prompt i wybierz model; opis powstaje z rozdziału, w którym organizacja pada najczęściej">
              {orgDescriptionBusy && !orgPromptOpen ? "Pracuję…" : "🤖 Zaproponuj z tekstu"}
            </button>
          </div>
          {orgPromptOpen && (
            <div style={{ marginTop: 8 }}>
              <label style={{ display: "block" }}>Model
                <select value={orgModel} onChange={(e) => setOrgModel(e.target.value)} style={{ marginLeft: 6 }}>
                  {orgModels.map((model) => <option key={model.id} value={model.id} disabled={isModelUnavailable(model)}>{modelOptionText(model)}</option>)}
                </select>
              </label>
              <label style={{ display: "block", marginTop: 6 }}>Prompt wysyłany do modelu (możesz go zmienić)
                <textarea value={orgPrompt} onChange={(e) => setOrgPrompt(e.target.value)} rows={10} maxLength={16000}
                  style={{ display: "block", width: "min(720px, 95%)", boxSizing: "border-box" }} />
              </label>
              <button className={"button"} type="button" style={{ marginTop: 6 }}
                disabled={orgDescriptionBusy || !orgPrompt.trim()} onClick={handleOrgDescriptionGenerate}>
                {orgDescriptionBusy ? "Pracuję…" : "Generuj"}
              </button>
              {orgDescriptionInfo && <span style={{ marginLeft: 8, color: "#475569" }}>{orgDescriptionInfo}</span>}
              {orgModels.find((model) => model.id === orgModel)?.external && (
                <p role="note" style={{ margin: "6px 0 0", color: "#92400e" }}>
                  ⚠ Ten model wysyła tekst rozdziału do zewnętrznego pośrednika (OpenRouter).
                  {orgModels.find((model) => model.id === orgModel)?.verified === false && " Jakość odpowiedzi po polsku nie jest jeszcze sprawdzona (cena i limity pochodzą z katalogu OpenRouter)."}
                </p>
              )}
              <div style={{ marginTop: 10 }}>
                <button type="button" onClick={() => setArenaOpen((open) => !open)}>
                  {arenaOpen ? "▾" : "▸"} ⚔ Arena — porównaj modele
                </button>
                {arenaOpen && (
                  <div style={{ marginTop: 6 }}>
                    <div>Wybierz od 2 do 4 modeli (ten sam prompt trafi do wszystkich):</div>
                    {orgModels.map((model) => (
                      <label key={model.id} style={{ display: "block" }}>
                        <input type="checkbox" checked={arenaModels.includes(model.id)} disabled={isModelUnavailable(model)} onChange={() => toggleArenaModel(model.id)} />
                        {" "}{modelOptionText(model)}{model.external ? " ⚠ zewnętrzny" : ""}
                      </label>
                    ))}
                    <button className={"button"} type="button" style={{ marginTop: 6 }}
                      disabled={orgDescriptionBusy || arenaModels.length < 2 || !orgPrompt.trim()} onClick={handleArenaRun}>
                      {orgDescriptionBusy ? "Pracuję…" : "Porównaj"}
                    </button>
                    {arenaResults.length > 0 && (
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 8 }}>
                        {arenaResults.map((result) => (
                          <div key={result.model} style={{ flex: "1 1 220px", maxWidth: 340, padding: 8, background: "#fff", border: "1px solid #cbd5e1", borderRadius: 6 }}>
                            <strong>{result.label}</strong>
                            <div style={{ fontSize: "0.8em", color: "#64748b" }}>
                              {result.latency_ms} ms
                              {result.tokens != null && ` · ${result.tokens} tok.`}
                              {result.cost != null ? ` · ${result.cost} ${result.currency ?? ""}` : " · koszt nieznany"}
                            </div>
                            <p style={{ margin: "6px 0" }}>
                              {result.result_status === "ok" && result.description}
                              {result.result_status === "insufficient_context" && "Model uznał, że rozdział nie wystarcza do opisu."}
                              {result.result_status === "error" && `Model nie odpowiedział: ${result.error_code ?? "błąd"}.`}
                            </p>
                            {result.result_status === "ok" && result.description && (
                              <button type="button" onClick={() => {
                                setOrgDescriptionText(result.description ?? "");
                                setOrgProposalTokens(result.proposal_tokens);
                                setOrgDescriptionInfo(`Propozycja: ${result.label}`);
                                setArenaOpen(false);
                                setArenaResults([]);
                              }}>
                                Użyj tego opisu
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {editMode && aliasFor && (
        <div style={{ marginTop: 8, padding: 8, background: "#f0fff4", borderRadius: 6 }}>
          <div style={{ marginBottom: 4 }}>
            Nowy alias dla: <strong>{aliasFor.canonical_name ?? aliasFor.text}</strong>
            <button type="button" style={{ ...chipActionStyle, marginLeft: 8 }} onClick={() => setAliasFor(null)}>✕ anuluj</button>
          </div>
          <input
            value={aliasText}
            onChange={(e) => setAliasText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); handleAliasSubmit(); } }}
            placeholder="np. przezwisko z podkastu"
            style={{ padding: "4px 8px", width: 260 }}
          />
          <button className={"button"} type="button" style={{ marginLeft: 8 }} onClick={handleAliasSubmit}>
            Dodaj
          </button>
        </div>
      )}
      </div>

      {isEmpty && !message && (
        <div style={{ marginTop: "6px", color: "#667" }}>
          Brak zapisanych encji — użyj przycisku, aby je wykryć.
        </div>
      )}
    </div>
  );
};

export default EntitiesPanel;
