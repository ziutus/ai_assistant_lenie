import { RegistryRelations } from "../components/EntityRelations/relationPanels";
import React from "react";
import styles from "./registry.module.css";
import axios from "axios";
import OrganizationIdentifiers from "../components/OrganizationIdentifiers";
import RelatedCompanies from "../components/RelatedCompanies";
import OrganizationGraph from "../components/OrganizationGraph/organizationGraph";
import OrganizationTypesManager, { type OrganizationTypeItem } from "../components/OrganizationTypesManager/organizationTypesManager";
import { NavLink, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import { Pagination } from "../components/Pagination/pagination";
import type { CountryTag, PlaceMarker } from "../components/CountryMap/countryMap";
import { COUNTRY_SLUG_TO_ISO3 } from "../data/countryIso";
import { ISO3_TO_NAME_PL } from "../data/countryNames";
import { renderMarkdown } from "./read";
import { linkLabel, type PersonLink } from "./persons";

const CountryMap = React.lazy(() => import("../components/CountryMap/countryMap"));

// Global organization registry browser (library/organization_registry.py):
// fuzzy search over organizations/aliases (GET /organizations?q=) and the
// organization -> documents view (GET /organizations/<id>/documents).

export interface OrganizationItem {
  id: number;
  uuid?: string;
  canonical_name: string;
  organization_type: string | null;
  description: string | null;
  aliases: string[];
  document_count?: number;
}

interface OrganizationDetail {
  id: number;
  canonical_name: string;
  description: string | null;
  organization_type: string | null;
  headquarters_address: string | null;
  latitude: number | null;
  longitude: number | null;
  website: string | null;
  wikipedia_url?: string | null;
  founded_on?: string | null;
  dissolved_on?: string | null;
  // External pages about the organization (Wikipedia, ...), the same {url, label} list persons have.
  links?: PersonLink[];
  obsidian_note_path: string | null;
  primary_note_document_id?: number | null;
  // Imported Obsidian note the path points at (organization_location.organization_note).
  note?: OrganizationNote | null;
}

interface OrganizationNote {
  document_id: number;
  title: string | null;
  text_md: string;
}

// Persons / geocoded places co-occurring with the organization in documents
// (GET /organizations/<id>/related, library/organization_location.py).
interface RelatedPerson {
  id: number;
  canonical_name: string;
  shared_documents: number;
}

// A country the organization is tied to (GET /organizations/<id>/countries):
// relation is based_in | operates_in | linked_to.
interface OrganizationCountryTie {
  id: number;
  country_slug: string;
  name_pl: string;
  relation: string;
  relation_label: string;
  note: string | null;
  // The registry organization that stands for this country (type "country"), if any.
  country_organization_id?: number | null;
}

// kraj-* tags of the organization's documents — candidates, never auto-assigned.
interface CountrySuggestion {
  country_slug: string;
  name_pl: string;
  documents: number;
}

const COUNTRY_RELATIONS: Record<string, string> = {
  based_in: "siedziba w",
  operates_in: "działa w",
  linked_to: "powiązana z",
};

// Selectable countries: every slug the map can draw, labelled in Polish.
const COUNTRY_OPTIONS = Object.entries(COUNTRY_SLUG_TO_ISO3)
  .map(([slug, iso]) => ({ slug, name: ISO3_TO_NAME_PL[iso] ?? slug }))
  .sort((a, b) => a.name.localeCompare(b.name, "pl"));

interface RelatedPlace extends PlaceMarker {
  display_name: string | null;
  shared_documents: number;
  mentions: number;
}

interface OrganizationAlias {
  id: number;
  alias: string;
  alias_kind: string;
  created_by: string | null;
}

// A text this organization shares with another, unrelated organization
// (organization_ambiguous_aliases — e.g. "Africa Corps" meaning either the
// Russian 2023+ formation or a rendering of WWII's "Afrika Korps").
// entity_service resolves these per-mention via an LLM context check
// instead of always landing on this organization.
interface AmbiguousWith {
  alias: string;
  context_hint: string | null;
  other_organizations: {
    id: number;
    canonical_name: string;
    organization_type: string | null;
    description: string | null;
    context_hint: string | null;
  }[];
}

interface OrganizationDocument {
  link_id: number;
  id: number;
  title: string;
  document_type: string;
  byline?: string | null;
  raw_mention: string | null;
  mention_count: number;
  confidence: string;
  review_status: string;
}

// Per-chapter occurrence counts (GET /document/:id/entity_occurrences?text=)
interface ChapterOccurrence {
  position: number;
  title: string;
  count: number;
}

const AUTO_CHAPTER_DOCS = 30;
const AUTO_CHAPTER_CONCURRENCY = 4;
const TOP_CHAPTERS_SHOWN = 3;

const EDITOR_TYPES = ["webpage", "link", "youtube", "movie", "email"];

const CONFIDENCE_LABELS: Record<string, string> = {
  alias_matched: "✓ alias",
  canonical_matched: "✓ nazwa",
  manual_confirmed: "✓ potwierdzone",
  context_llm_matched: "✓ LLM",
  needs_review: "? do weryfikacji",
};

// `typeLabels` maps a dictionary code (organization_types) to its Polish label; without it the code is shown.
export const OrganizationHeader = ({
  organization,
  typeLabels,
}: {
  organization: Pick<OrganizationItem, "canonical_name" | "description" | "organization_type"> & { aliases?: string[] };
  typeLabels?: Record<string, string>;
}) => (
  <div style={{ display: "inline-block", verticalAlign: "top" }}>
    <strong>{organization.canonical_name}</strong>
    {organization.organization_type && (
      <span style={{ marginLeft: 8, fontSize: "0.85em", color: "#0369a1" }}>
        [{typeLabels?.[organization.organization_type] ?? organization.organization_type}]
      </span>
    )}
    {organization.description && <span style={{ marginLeft: 8, color: "#667" }}>{organization.description}</span>}
    {!!organization.aliases?.length && (
      <div style={{ fontSize: "0.85em", color: "#667" }}>Aliasy: {organization.aliases.join(", ")}</div>
    )}
  </div>
);

const Organizations = () => {
  const { id } = useParams();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);

  // ?q= pre-fills the search — unresolved orgName chips in the reader link here
  const initialQuery = searchParams.get("q") ?? "";
  const [query, setQuery] = React.useState(initialQuery);
  // ?type=<code> (or "none") narrows the list to one dictionary type — the clean-up view of untyped organizations
  const [typeFilter, setTypeFilter] = React.useState(searchParams.get("type") ?? "");
  const [organizationTypes, setOrganizationTypes] = React.useState<OrganizationTypeItem[]>([]);
  const [untypedCount, setUntypedCount] = React.useState(0);
  const [organizations, setOrganizations] = React.useState<OrganizationItem[]>([]);
  const [total, setTotal] = React.useState(0);
  const [page, setPage] = React.useState(Number(searchParams.get("page")) || 1);
  const pageSize = 50;
  const [organization, setOrganization] = React.useState<OrganizationDetail | null>(null);
  const [noteExpanded, setNoteExpanded] = React.useState(false);
  const [relatedPersons, setRelatedPersons] = React.useState<RelatedPerson[]>([]);
  const [relatedPlaces, setRelatedPlaces] = React.useState<RelatedPlace[]>([]);
  const [countryTies, setCountryTies] = React.useState<OrganizationCountryTie[]>([]);
  const [countrySuggestions, setCountrySuggestions] = React.useState<CountrySuggestion[]>([]);
  const [newCountrySlug, setNewCountrySlug] = React.useState("");
  const [newCountryRelation, setNewCountryRelation] = React.useState("operates_in");
  const [newCountryNote, setNewCountryNote] = React.useState("");
  const [editAddress, setEditAddress] = React.useState("");
  const [editWebsite, setEditWebsite] = React.useState("");
  const [editWikipediaUrl, setEditWikipediaUrl] = React.useState("");
  const [editFoundedOn, setEditFoundedOn] = React.useState("");
  const [editDissolvedOn, setEditDissolvedOn] = React.useState("");
  const [editLinks, setEditLinks] = React.useState<PersonLink[]>([]);
  const [editNotePath, setEditNotePath] = React.useState("");
  const [aliases, setAliases] = React.useState<OrganizationAlias[]>([]);
  const [ambiguousWith, setAmbiguousWith] = React.useState<AmbiguousWith[]>([]);
  const [documents, setDocuments] = React.useState<OrganizationDocument[]>([]);
  // per-document chapter drill-down ("wystąpienia w tej książce")
  const [occurrences, setOccurrences] = React.useState<Record<number, ChapterOccurrence[] | "loading">>({});
  // documents whose full chapter list is expanded (default: top chapters only)
  const [expandedChapters, setExpandedChapters] = React.useState<Record<number, boolean>>({});
  const [isLoading, setIsLoading] = React.useState(false);
  const [message, setMessage] = React.useState("");
  const [isError, setIsError] = React.useState(false);

  const [editDescription, setEditDescription] = React.useState("");
  const [editType, setEditType] = React.useState("");
  const [isEditing, setIsEditing] = React.useState(false);
  const [newAlias, setNewAlias] = React.useState("");
  const [busyLinkId, setBusyLinkId] = React.useState<number | null>(null);
  const [sortBy, setSortBy] = React.useState<"count" | "name">("count");
  const [showMergePicker, setShowMergePicker] = React.useState(false);
  const [mergeQuery, setMergeQuery] = React.useState("");
  const [mergeResults, setMergeResults] = React.useState<OrganizationItem[]>([]);
  const [isMerging, setIsMerging] = React.useState(false);

  const headers = {
    "Content-Type": "application/x-www-form-urlencoded",
    "x-api-key": `${apiKey}`,
  };
  const jsonHeaders = { "Content-Type": "application/json", "x-api-key": `${apiKey}` };

  const loadOrganizationTypes = async () => {
    try {
      const response = await axios.get(`${apiUrl}/organization_types`, { headers });
      setOrganizationTypes(response.data?.types ?? []);
      setUntypedCount(response.data?.untyped_count ?? 0);
    } catch (error) {
      // the dictionary is a convenience: without it the page still lists and edits organizations
      console.error("Error loading organization types", error);
    }
  };

  const typeLabels = React.useMemo(
    () => Object.fromEntries(organizationTypes.map((t) => [t.code, t.label])),
    [organizationTypes],
  );

  const search = async (q: string, nextPage = 1, type = typeFilter) => {
    setIsLoading(true);
    setMessage("");
    setIsError(false);
    try {
      const response = await axios.get(`${apiUrl}/organizations`, { params: { ...(q ? { q } : {}), ...(type ? { type } : {}), limit: pageSize, offset: (nextPage - 1) * pageSize }, headers });
      setOrganizations(response.data.entries ?? []);
      setTotal(response.data.total ?? response.data.entries?.length ?? 0);
      setPage(nextPage);
      setSearchParams({ ...(q ? { q } : {}), ...(type ? { type } : {}), ...(nextPage > 1 ? { page: String(nextPage) } : {}) }, { replace: true });
      if (!(response.data.entries ?? []).length) {
        setMessage(q || type ? "Brak organizacji pasujących do zapytania." : "Rejestr organizacji jest pusty.");
      }
    } catch (error: any) {
      console.error("Error searching organizations", error);
      setIsError(true);
      setMessage(`Nie udało się wyszukać organizacji: ${error.response?.data?.message || error.message}`);
    }
    setIsLoading(false);
  };

  React.useEffect(() => {
    search(initialQuery, page);
    void loadOrganizationTypes();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const changeTypeFilter = (type: string) => {
    setTypeFilter(type);
    void search(query.trim(), 1, type);
  };

  const sortedOrganizations = React.useMemo(() => {
    const list = [...organizations];
    if (sortBy === "name") {
      list.sort((a, b) => a.canonical_name.localeCompare(b.canonical_name, "pl"));
    } else {
      list.sort((a, b) =>
        (b.document_count ?? 0) - (a.document_count ?? 0)
        || a.canonical_name.localeCompare(b.canonical_name, "pl"));
    }
    return list;
  }, [organizations, sortBy]);

  // Headquarters first (labelled), then the places the organization's documents
  // mention; related places that sit on the headquarters point are dropped.
  const mapMarkers = React.useMemo<PlaceMarker[]>(() => {
    const markers: PlaceMarker[] = [];
    const hasHq = organization?.latitude != null && organization?.longitude != null;
    if (hasHq) {
      markers.push({ name: `🏢 Siedziba: ${organization!.headquarters_address ?? organization!.canonical_name}`, lat: organization!.latitude!, lon: organization!.longitude! });
    }
    relatedPlaces.forEach((p) => {
      if (hasHq && Math.abs(p.lat - organization!.latitude!) < 1e-4 && Math.abs(p.lon - organization!.longitude!) < 1e-4) return;
      markers.push({ name: `${p.name} (dok.: ${p.shared_documents})`, lat: p.lat, lon: p.lon });
    });
    return markers;
  }, [organization, relatedPlaces]);

  const countryTags = React.useMemo<CountryTag[]>(
    () => countryTies.map((t) => ({
      slug: t.country_slug, name_pl: t.name_pl, relation: t.relation, relation_label: t.relation_label,
    })),
    [countryTies],
  );

  const loadDetail = async () => {
    if (!id) return;
    setIsLoading(true);
    setMessage("");
    setIsError(false);
    try {
      const [orgResponse, docsResponse, relatedResponse, countriesResponse] = await Promise.all([
        axios.get(`${apiUrl}/organizations/${id}`, { headers }),
        axios.get(`${apiUrl}/organizations/${id}/documents`, { headers }),
        // the map/persons/countries panels are optional context — never fail the page over them
        axios.get(`${apiUrl}/organizations/${id}/related`, { headers }).catch(() => null),
        axios.get(`${apiUrl}/organizations/${id}/countries`, { headers }).catch(() => null),
      ]);
      setOrganization(orgResponse.data);
      setAliases(orgResponse.data.aliases ?? []);
      setAmbiguousWith(orgResponse.data.ambiguous_with ?? []);
      setEditDescription(orgResponse.data.description ?? "");
      setEditType(orgResponse.data.organization_type ?? "");
      setEditAddress(orgResponse.data.headquarters_address ?? "");
      setEditWebsite(orgResponse.data.website ?? "");
      setEditWikipediaUrl(orgResponse.data.wikipedia_url ?? "");
      setEditFoundedOn(orgResponse.data.founded_on ?? "");
      setEditDissolvedOn(orgResponse.data.dissolved_on ?? "");
      setEditLinks((orgResponse.data.links ?? []).map((link: PersonLink) => ({ ...link })));
      setEditNotePath(orgResponse.data.obsidian_note_path ?? "");
      setDocuments(docsResponse.data.documents ?? []);
      setRelatedPersons(relatedResponse?.data.persons ?? []);
      setRelatedPlaces(relatedResponse?.data.places ?? []);
      setCountryTies(countriesResponse?.data.countries ?? []);
      setCountrySuggestions(countriesResponse?.data.suggestions ?? []);
    } catch (error: any) {
      console.error("Error fetching organization documents", error);
      setIsError(true);
      setMessage(`Nie udało się pobrać danych organizacji: ${error.response?.data?.message || error.message}`);
    }
    setIsLoading(false);
  };

  React.useEffect(() => {
    setOrganization(null);
    setAliases([]);
    setAmbiguousWith([]);
    setDocuments([]);
    setRelatedPersons([]);
    setRelatedPlaces([]);
    setCountryTies([]);
    setCountrySuggestions([]);
    setNewCountrySlug("");
    setNewCountryNote("");
    setOccurrences({});
    setExpandedChapters({});
    setIsEditing(false);
    setShowMergePicker(false);
    setMergeQuery("");
    setMergeResults([]);
    if (!id) return;
    loadDetail();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // After the registry check wrote a seat: refresh the details and countries, keeping the page as it is.
  const [relationsRefresh, setRelationsRefresh] = React.useState(0);
  const reloadSeat = async (organizationId: number) => {
    setRelationsRefresh(value => value + 1);
    try {
      const response = await axios.get(`${apiUrl}/organizations/${organizationId}`, { headers });
      setOrganization(response.data);
      await reloadCountries(organizationId);
    } catch (error) {
      console.error("Error reloading the organization seat", error);
      setIsError(true);
      setMessage("Zapisano siedzibę, ale nie udało się odświeżyć strony. Odśwież ją ręcznie.");
    }
  };

  const reloadCountries = async (organizationId: number) => {
    const response = await axios.get(`${apiUrl}/organizations/${organizationId}/countries`, { headers });
    setCountryTies(response.data.countries ?? []);
    setCountrySuggestions(response.data.suggestions ?? []);
  };

  const addCountryTie = async (slug: string, relation: string, note = "") => {
    if (!organization || !slug) return;
    setMessage("");
    setIsError(false);
    try {
      await axios.post(`${apiUrl}/organizations/${organization.id}/countries`, {
        country_slug: slug, relation, note,
      }, { headers: jsonHeaders });
      setNewCountrySlug("");
      setNewCountryNote("");
      await reloadCountries(organization.id);
    } catch (error: any) {
      console.error("Error adding country", error);
      setIsError(true);
      setMessage(`Nie udało się dodać kraju: ${error.response?.data?.message || error.message}`);
    }
  };

  const removeCountryTie = async (tieId: number) => {
    if (!organization) return;
    setMessage("");
    setIsError(false);
    try {
      await axios.delete(`${apiUrl}/organizations/${organization.id}/countries/${tieId}`, { headers });
      await reloadCountries(organization.id);
    } catch (error: any) {
      console.error("Error removing country", error);
      setIsError(true);
      setMessage(`Nie udało się usunąć kraju: ${error.response?.data?.message || error.message}`);
    }
  };

  // Chapters shown inline per document without a click: the first
  // AUTO_CHAPTER_DOCS documents are fetched, a few requests at a time.
  React.useEffect(() => {
    if (!documents.length) return;
    let cancelled = false;
    const queue = documents.filter((d) => d.raw_mention).slice(0, AUTO_CHAPTER_DOCS);
    const worker = async () => {
      for (let doc = queue.shift(); doc && !cancelled; doc = queue.shift()) {
        setOccurrences((prev) => (prev[doc!.id] ? prev : { ...prev, [doc!.id]: "loading" }));
        try {
          const response = await axios.get(`${apiUrl}/document/${doc.id}/entity_occurrences`, {
            params: { text: doc.raw_mention }, headers,
          });
          if (!cancelled) setOccurrences((prev) => ({ ...prev, [doc!.id]: response.data.occurrences ?? [] }));
        } catch (error) {
          console.error("Error fetching occurrences", error);
          if (!cancelled) {
            setOccurrences((prev) => {
              const next = { ...prev };
              delete next[doc!.id];
              return next;
            });
          }
        }
      }
    };
    for (let i = 0; i < AUTO_CHAPTER_CONCURRENCY; i++) worker();
    return () => { cancelled = true; };
  }, [documents]);

  const toggleOccurrences = async (doc: OrganizationDocument) => {
    if (!doc.raw_mention) return;
    if (occurrences[doc.id]) {
      setOccurrences((prev) => {
        const next = { ...prev };
        delete next[doc.id];
        return next;
      });
      return;
    }
    setOccurrences((prev) => ({ ...prev, [doc.id]: "loading" }));
    try {
      const response = await axios.get(`${apiUrl}/document/${doc.id}/entity_occurrences`, {
        params: { text: doc.raw_mention }, headers,
      });
      setOccurrences((prev) => ({ ...prev, [doc.id]: response.data.occurrences ?? [] }));
    } catch (error: any) {
      console.error("Error fetching occurrences", error);
      setOccurrences((prev) => {
        const next = { ...prev };
        delete next[doc.id];
        return next;
      });
      setMessage(`Nie udało się pobrać wystąpień: ${error.response?.data?.message || error.message}`);
      setIsError(true);
    }
  };

  const saveEdits = async () => {
    if (!organization) return;
    setIsLoading(true);
    setMessage("");
    setIsError(false);
    try {
      const response = await axios.patch(`${apiUrl}/organizations/${organization.id}`, {
        description: editDescription, organization_type: editType,
        headquarters_address: editAddress, website: editWebsite, obsidian_note_path: editNotePath,
        wikipedia_url: editWikipediaUrl.trim(),
        founded_on: editFoundedOn.trim(), dissolved_on: editDissolvedOn.trim(),
        // Rows left empty in the form are dropped, like on the person page.
        links: editLinks.filter((link) => link.url.trim())
          .map((link) => ({ url: link.url.trim(), label: link.label.trim() })),
      }, { headers: jsonHeaders });
      setEditLinks((response.data.links ?? []).map((link: PersonLink) => ({ ...link })));
      setOrganization((prev) => prev ? {
        ...prev,
        description: response.data.description,
        organization_type: response.data.organization_type,
        headquarters_address: response.data.headquarters_address,
        latitude: response.data.latitude,
        longitude: response.data.longitude,
        website: response.data.website,
        wikipedia_url: response.data.wikipedia_url,
        founded_on: response.data.founded_on,
        dissolved_on: response.data.dissolved_on,
        links: response.data.links ?? [],
        obsidian_note_path: response.data.obsidian_note_path,
        primary_note_document_id: response.data.primary_note_document_id,
        note: response.data.note,
      } : prev);
      setIsEditing(false);
      setMessage(
        response.data.headquarters_address && response.data.geocoded === false
          ? "Zapisano zmiany, ale nie udało się znaleźć współrzędnych dla adresu siedziby."
          : "Zapisano zmiany.",
      );
    } catch (error: any) {
      console.error("Error updating organization", error);
      setIsError(true);
      setMessage(`Nie udało się zapisać zmian: ${error.response?.data?.message || error.message}`);
    }
    setIsLoading(false);
  };

  const addAlias = async () => {
    if (!organization || !newAlias.trim()) return;
    setMessage("");
    setIsError(false);
    try {
      const response = await axios.post(`${apiUrl}/organizations/${organization.id}/aliases`, {
        alias: newAlias.trim(),
      }, { headers: jsonHeaders });
      setAliases((prev) => [...prev, { id: response.data.alias_id, alias: response.data.alias, alias_kind: "manual", created_by: "manual" }]);
      setNewAlias("");
    } catch (error: any) {
      console.error("Error adding alias", error);
      setIsError(true);
      setMessage(`Nie udało się dodać aliasu: ${error.response?.data?.message || error.message}`);
    }
  };

  const removeAlias = async (aliasId: number) => {
    if (!organization) return;
    setMessage("");
    setIsError(false);
    try {
      await axios.delete(`${apiUrl}/organizations/${organization.id}/aliases/${aliasId}`, { headers });
      setAliases((prev) => prev.filter((a) => a.id !== aliasId));
    } catch (error: any) {
      console.error("Error removing alias", error);
      setIsError(true);
      setMessage(`Nie udało się usunąć aliasu: ${error.response?.data?.message || error.message}`);
    }
  };

  const searchMergeTargets = async () => {
    if (!organization) return;
    setIsMerging(true);
    setMessage("");
    setIsError(false);
    try {
      const response = await axios.get(`${apiUrl}/organizations`, {
        params: mergeQuery.trim() ? { q: mergeQuery.trim() } : {}, headers,
      });
      const found = (response.data.entries ?? []).filter((o: OrganizationItem) => o.id !== organization.id);
      setMergeResults(found);
      if (!found.length) {
        setMessage("Brak innych organizacji pasujących do zapytania.");
      }
    } catch (error: any) {
      console.error("Error searching organizations for merge", error);
      setIsError(true);
      setMessage(`Nie udało się wyszukać organizacji: ${error.response?.data?.message || error.message}`);
    }
    setIsMerging(false);
  };

  // Merges `organization` (the row currently open) INTO `targetId`, globally
  // — duplicate cleanup for the exact-match-only registry (no fuzzy
  // auto-merge, see docs/adr/adr-038-organization-registry-global-aliases.md). The source row is
  // deleted once orphaned, so we navigate to the surviving target.
  const mergeInto = async (targetId: number) => {
    if (!organization) return;
    setIsMerging(true);
    setMessage("");
    setIsError(false);
    try {
      await axios.post(`${apiUrl}/organizations/${organization.id}/merge`, {
        target_organization_id: targetId,
      }, { headers: jsonHeaders });
      setShowMergePicker(false);
      navigate(`/organizations/${targetId}`);
    } catch (error: any) {
      console.error("Error merging organizations", error);
      setIsError(true);
      setMessage(`Nie udało się scalić organizacji: ${error.response?.data?.message || error.message}`);
    }
    setIsMerging(false);
  };

  const approveLink = async (doc: OrganizationDocument) => {
    setBusyLinkId(doc.link_id);
    setMessage("");
    setIsError(false);
    try {
      await axios.post(`${apiUrl}/document/${doc.id}/organizations/${doc.link_id}/approve`, {}, { headers: jsonHeaders });
      setDocuments((prev) => prev.map((d) => d.link_id === doc.link_id ? { ...d, review_status: "approved" } : d));
    } catch (error: any) {
      console.error("Error approving organization link", error);
      setIsError(true);
      setMessage(`Nie udało się zatwierdzić: ${error.response?.data?.message || error.message}`);
    }
    setBusyLinkId(null);
  };

  return (
    <div className={styles.page}>
      <h2 style={{ marginBottom: "10px" }}>Organizacje</h2>
      {!id && <NavLink to="/company-registry">Rejestr firm - sprawdź po NIP lub KRS</NavLink>}

      <form
        onSubmit={(e) => {
          e.preventDefault();
          search(query.trim());
        }}
        style={{ display: "flex", gap: 10, alignItems: "center", marginBottom: 14 }}
      >
        <input
          type="text"
          value={query}
          placeholder="Szukaj organizacji (nazwa lub alias)..."
          onChange={(e) => setQuery(e.target.value)}
          style={{ minWidth: 320, padding: "6px 10px" }}
          disabled={isLoading}
        />
        <button type="submit" className={"button"} disabled={isLoading}>
          Szukaj
        </button>
        {!id && (
          <select
            value={typeFilter}
            aria-label="Filtr typu organizacji"
            onChange={(e) => changeTypeFilter(e.target.value)}
            disabled={isLoading}
            style={{ padding: "6px 10px" }}
          >
            <option value="">Wszystkie typy</option>
            <option value="none">Bez typu ({untypedCount})</option>
            {organizationTypes.map((t) => (
              <option key={t.code} value={t.code}>{t.label} ({t.organization_count})</option>
            ))}
          </select>
        )}
      </form>

      {!id && (
        <OrganizationTypesManager
          apiUrl={apiUrl}
          apiKey={`${apiKey}`}
          types={organizationTypes}
          untypedCount={untypedCount}
          onChanged={() => { void loadOrganizationTypes(); void search(query.trim(), page); }}
          onShowType={changeTypeFilter}
        />
      )}

      {isLoading && <div className={"loader"}></div>}
      {message && (
        <p className={isError ? "errorText" : undefined} style={isError ? undefined : { color: "#2e7d43" }}>
          {message}
        </p>
      )}

      {id && organization ? (
        <div style={{ marginBottom: 20, padding: 10, border: "1px solid #ddd", borderRadius: 6 }}>
          {!isEditing ? (
            <div>
              <OrganizationHeader organization={{ ...organization, aliases: aliases.map((a) => a.alias) }} typeLabels={typeLabels} />
              <button
                type="button"
                onClick={() => setIsEditing(true)}
                style={{ marginLeft: 10, fontSize: "0.85em", color: "#0369a1", border: "none", background: "none", cursor: "pointer" }}
              >
                ✏️ Edytuj
              </button>
              <button
                type="button"
                onClick={() => setShowMergePicker((prev) => !prev)}
                style={{ marginLeft: 10, fontSize: "0.85em", color: "#0369a1", border: "none", background: "none", cursor: "pointer" }}
                title="Ta organizacja jest duplikatem innej — scal obie w jedną"
              >
                🔀 Scal z inną organizacją...
              </button>
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8, maxWidth: 480 }}>
              <strong>{organization.canonical_name}</strong>
              <select
                value={editType}
                aria-label="Typ organizacji"
                onChange={(e) => setEditType(e.target.value)}
                style={{ padding: "6px 10px" }}
              >
                <option value="">— bez typu —</option>
                {editType && !organizationTypes.some((t) => t.code === editType) && (
                  // an old free-text value the dictionary does not know: kept visible so it is not lost silently
                  <option value={editType}>{editType} (spoza słownika)</option>
                )}
                {organizationTypes.map((t) => (
                  <option key={t.code} value={t.code} title={t.description ?? undefined}>{t.label}</option>
                ))}
              </select>
              <textarea
                value={editDescription}
                placeholder="Krótki opis (pokazywany jako tooltip na chipie w czytniku)"
                onChange={(e) => setEditDescription(e.target.value)}
                rows={2}
                style={{ padding: "6px 10px" }}
              />
              <input
                type="text"
                value={editAddress}
                placeholder="Adres siedziby (np. Aleje Jerozolimskie 1, Warszawa) — wyznacza punkt na mapie"
                onChange={(e) => setEditAddress(e.target.value)}
                style={{ padding: "6px 10px" }}
              />
              <input
                type="text"
                value={editWebsite}
                placeholder="Strona www (https://...)"
                onChange={(e) => setEditWebsite(e.target.value)}
                style={{ padding: "6px 10px" }}
              />
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <input
                  type="text"
                  value={editFoundedOn}
                  aria-label="Data utworzenia"
                  placeholder="Utworzona (RRRR lub RRRR-MM-DD)"
                  onChange={(e) => setEditFoundedOn(e.target.value)}
                  style={{ padding: "6px 10px" }}
                />
                <input
                  type="text"
                  value={editDissolvedOn}
                  aria-label="Data zakończenia działalności"
                  placeholder="Koniec działalności (jeśli był)"
                  onChange={(e) => setEditDissolvedOn(e.target.value)}
                  style={{ padding: "6px 10px" }}
                />
              </div>
              <input
                type="url"
                value={editWikipediaUrl}
                placeholder="Artykuł w Wikipedii (https://pl.wikipedia.org/wiki/…)"
                aria-label="Artykuł w Wikipedii"
                onChange={(e) => setEditWikipediaUrl(e.target.value)}
                style={{ padding: "6px 10px" }}
              />
              <div>
                Linki (np. Wikipedia)
                {editLinks.map((link, index) => (
                  <div key={index} style={{ display: "flex", gap: 6, marginTop: 4 }}>
                    <input type="url" value={link.url} placeholder="https://pl.wikipedia.org/wiki/…" style={{ flex: 3 }}
                      aria-label={`Adres linku ${index + 1}`}
                      onChange={(e) => setEditLinks((prev) => prev.map((l, i) => (i === index ? { ...l, url: e.target.value } : l)))} />
                    <input type="text" value={link.label} placeholder="Etykieta (np. Wikipedia)" style={{ flex: 1 }}
                      aria-label={`Etykieta linku ${index + 1}`}
                      onChange={(e) => setEditLinks((prev) => prev.map((l, i) => (i === index ? { ...l, label: e.target.value } : l)))} />
                    <button type="button" aria-label="Usuń link"
                      onClick={() => setEditLinks((prev) => prev.filter((_, i) => i !== index))}>×</button>
                  </div>
                ))}
                <button type="button" style={{ marginTop: 6 }}
                  onClick={() => setEditLinks((prev) => [...prev, { url: "", label: "" }])}>+ Dodaj link</button>
              </div>
              <input
                type="text"
                value={editNotePath}
                placeholder="Notatka Obsidian (ścieżka w vaulcie, np. 02-wiedza/Organizacje/Acme.md)"
                onChange={(e) => setEditNotePath(e.target.value)}
                style={{ padding: "6px 10px" }}
              />
              <div style={{ display: "flex", gap: 8 }}>
                <button className={"button"} type="button" onClick={saveEdits}>Zapisz</button>
                <button className={"button"} type="button" onClick={() => setIsEditing(false)}>Anuluj</button>
              </div>
            </div>
          )}

          {!isEditing && (organization.headquarters_address || organization.website || organization.obsidian_note_path
            || organization.wikipedia_url || !!organization.links?.length
            || organization.founded_on || organization.dissolved_on) && (
            <div style={{ marginTop: 10, fontSize: "0.9em", color: "#334155" }}>
              {(organization.founded_on || organization.dissolved_on) && (
                <div data-testid="organization-dates">
                  📅 {organization.founded_on && `Utworzona: ${organization.founded_on}`}
                  {organization.founded_on && organization.dissolved_on && " · "}
                  {organization.dissolved_on && `Koniec działalności: ${organization.dissolved_on}`}
                </div>
              )}
              {organization.headquarters_address && <div>🏢 Siedziba: {organization.headquarters_address}</div>}
              {!!organization.links?.length && (
                <div data-testid="organization-links">
                  🔗{" "}
                  {organization.links.map((link, index) => (
                    <span key={link.url}>
                      {index > 0 && " · "}
                      <a href={link.url} target="_blank" rel="noopener noreferrer" style={{ color: "#0369a1" }}>{linkLabel(link)}</a>
                    </span>
                  ))}
                </div>
              )}
              {organization.wikipedia_url && (
                <div data-testid="organization-wikipedia">
                  📖 <a href={organization.wikipedia_url} target="_blank" rel="noopener noreferrer">Wikipedia</a>
                </div>
              )}
              {organization.website && (
                <div>
                  🌐 {/^https?:\/\//i.test(organization.website)
                    ? <a href={organization.website} target="_blank" rel="noopener noreferrer">{organization.website}</a>
                    : organization.website}
                </div>
              )}
              {organization.obsidian_note_path && <div>📝 Notatka Obsidian: {organization.obsidian_note_path}</div>}
            </div>
          )}

          {organization.note && (
            <div style={{ marginTop: 12 }}>
              <h3 style={{ margin: "0 0 6px" }}>
                Notatka{organization.note.title ? `: ${organization.note.title}` : ""}
              </h3>
              <div
                style={noteExpanded ? undefined : { maxHeight: 260, overflow: "hidden" }}
                data-testid="organization-note"
              >
                {renderMarkdown(organization.note.text_md, [])}
              </div>
              <div style={{ display: "flex", gap: 12, marginTop: 6, fontSize: "0.9em" }}>
                <button className={"button"} type="button" onClick={() => setNoteExpanded((v) => !v)}>
                  {noteExpanded ? "Zwiń" : "Rozwiń"}
                </button>
                <NavLink to={`/webpage/${organization.note.document_id}`}>Otwórz dokument #{organization.note.document_id}</NavLink>
              </div>
            </div>
          )}

          <OrganizationIdentifiers key={organization.id} organizationId={organization.id} apiUrl={apiUrl} headers={headers}
            onOrganizationChanged={() => void reloadSeat(organization.id)} />

          {(mapMarkers.length > 0 || countryTies.length > 0) && (
            <div style={{ marginTop: 12 }}>
              <h3 style={{ margin: "0 0 6px" }}>Mapa</h3>
              <div style={{ maxWidth: 720 }}>
                <React.Suspense fallback={<div style={{ color: "#667" }}>Ładowanie mapy…</div>}>
                  <CountryMap countries={countryTags} places={mapMarkers} title="Kraje i miejsca organizacji" />
                </React.Suspense>
              </div>
              <div style={{ fontSize: "0.8em", color: "#667", marginTop: 4 }}>
                Kolorem zaznaczone kraje przypisane organizacji; punkty to siedziba oraz miejsca wspominane
                w dokumentach z tą organizacją (tylko zweryfikowane geokoderem).
              </div>
            </div>
          )}

          <div style={{ marginTop: 12 }}>
            <h3 style={{ margin: "0 0 6px" }}>Kraje ({countryTies.length})</h3>
            {countryTies.length === 0 && <div style={{ color: "#667", fontSize: "0.9em" }}>Brak przypisanych krajów.</div>}
            <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {countryTies.map((tie) => (
                <li key={tie.id} style={{ display: "flex", alignItems: "center", gap: 8, padding: "2px 0" }}>
                  {tie.country_organization_id && tie.country_organization_id !== organization.id ? (
                    <NavLink
                      to={`/organizations/${tie.country_organization_id}`}
                      style={{ background: "#e0f2fe", borderRadius: 12, padding: "1px 10px", fontWeight: 600, textDecoration: "none" }}
                    >
                      {tie.name_pl}
                    </NavLink>
                  ) : (
                    <strong>{tie.name_pl}</strong>
                  )}
                  <span style={{ color: "#0369a1", fontSize: "0.85em" }}>{tie.relation_label}</span>
                  {tie.note && <span style={{ color: "#667", fontSize: "0.85em" }}>— {tie.note}</span>}
                  <button
                    type="button"
                    onClick={() => removeCountryTie(tie.id)}
                    title="Usuń kraj"
                    style={{ border: "none", background: "none", color: "#a33", cursor: "pointer" }}
                  >
                    ✕
                  </button>
                </li>
              ))}
            </ul>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", marginTop: 6 }}>
              <select value={newCountryRelation} onChange={(e) => setNewCountryRelation(e.target.value)} style={{ padding: "4px 8px" }}>
                {Object.entries(COUNTRY_RELATIONS).map(([value, label]) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
              <select value={newCountrySlug} onChange={(e) => setNewCountrySlug(e.target.value)} style={{ padding: "4px 8px", minWidth: 200 }}>
                <option value="">— wybierz kraj —</option>
                {COUNTRY_OPTIONS.map((c) => (
                  <option key={c.slug} value={c.slug}>{c.name}</option>
                ))}
              </select>
              <input
                type="text"
                value={newCountryNote}
                placeholder="Notatka (opcjonalnie)"
                onChange={(e) => setNewCountryNote(e.target.value)}
                style={{ padding: "4px 8px", minWidth: 200 }}
              />
              <button
                className={"button"}
                type="button"
                disabled={!newCountrySlug}
                onClick={() => addCountryTie(newCountrySlug, newCountryRelation, newCountryNote)}
              >
                Dodaj kraj
              </button>
            </div>
            {countrySuggestions.length > 0 && (
              <div style={{ marginTop: 6, fontSize: "0.85em", color: "#667" }}>
                Kraje z dokumentów organizacji (kliknij, by dodać wybraną relacją):{" "}
                {countrySuggestions.map((s) => (
                  <button
                    key={s.country_slug}
                    type="button"
                    onClick={() => addCountryTie(s.country_slug, newCountryRelation)}
                    title={`Dodaj: ${COUNTRY_RELATIONS[newCountryRelation]} ${s.name_pl}`}
                    style={{
                      marginRight: 6, padding: "1px 8px", border: "1px solid #cbd5e1", borderRadius: 10,
                      background: "#f8fafc", color: "#334155", cursor: "pointer",
                    }}
                  >
                    + {s.name_pl} ×{s.documents}
                  </button>
                ))}
              </div>
            )}
          </div>

          <RegistryRelations key={`entity-relations-${organization.id}`} entity={{ type: "organization", id: organization.id }} apiUrl={apiUrl} apiKey={apiKey ?? ""} />
          <OrganizationGraph key={`graph-${organization.id}`} organizationId={organization.id} apiUrl={apiUrl}
            apiKey={apiKey ?? ""} refreshKey={relationsRefresh} />
          <RelatedCompanies key={`relations-${organization.id}`} organizationId={organization.id}
            apiUrl={apiUrl} headers={headers} refreshKey={relationsRefresh} />

          {relatedPersons.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <h3 style={{ margin: "0 0 6px" }}>Powiązane osoby ({relatedPersons.length})</h3>
              <div style={{ fontSize: "0.8em", color: "#667", marginBottom: 4 }}>
                Osoby wspominane w tych samych dokumentach co organizacja (liczba wspólnych dokumentów).
              </div>
              <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexWrap: "wrap", gap: "4px 14px" }}>
                {relatedPersons.map((p) => (
                  <li key={p.id}>
                    <NavLink to={`/persons/${p.id}`}>{p.canonical_name}</NavLink>
                    <span style={{ color: "#667", fontSize: "0.85em" }}> ×{p.shared_documents}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {ambiguousWith.length > 0 && (
            <div style={{
              marginTop: 12, padding: 8, background: "#fff7ed", border: "1px solid #fdba74",
              borderRadius: 6, fontSize: "0.9em", color: "#9a3412",
            }}>
              {ambiguousWith.map((entry) => (
                <div key={entry.alias} style={{ marginBottom: 8 }}>
                  <div>
                    ⚠️ Nazwa „{entry.alias}” jest niejednoznaczna — rozstrzygana automatycznie dla każdej
                    wzmianki na podstawie kontekstu dokumentu (LLM); warto zweryfikować dopasowania w liście
                    dokumentów poniżej.
                  </div>
                  {entry.context_hint && (
                    <div style={{ marginTop: 4 }}>
                      <strong>Tutaj gdy:</strong> {entry.context_hint}
                    </div>
                  )}
                  {entry.other_organizations.map((other) => (
                    <div key={other.id} style={{ marginTop: 4 }}>
                      <strong>Ale nie mylić z: </strong>
                      <NavLink to={`/organizations/${other.id}`} style={{ color: "#9a3412", textDecoration: "underline" }}>
                        {other.canonical_name}
                      </NavLink>
                      {other.organization_type && <> [{other.organization_type}]</>}
                      {other.description && <> — {other.description}</>}
                      {other.context_hint && <div>Tam gdy: {other.context_hint}</div>}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}

          <div style={{ marginTop: 12 }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <input
                type="text"
                value={newAlias}
                placeholder="Dodaj alias..."
                onChange={(e) => setNewAlias(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addAlias();
                  }
                }}
                style={{ padding: "4px 8px", minWidth: 200 }}
              />
              <button className={"button"} type="button" onClick={addAlias}>Dodaj alias</button>
            </div>
            {aliases.length > 0 && (
              <ul style={{ listStyle: "none", padding: 0, marginTop: 6 }}>
                {aliases.map((a) => (
                  <li key={a.id} style={{ fontSize: "0.85em", color: "#667", display: "flex", alignItems: "center", gap: 6 }}>
                    {a.alias} <span style={{ color: "#aaa" }}>({a.alias_kind})</span>
                    <button
                      type="button"
                      onClick={() => removeAlias(a.id)}
                      style={{ border: "none", background: "none", color: "#a33", cursor: "pointer" }}
                    >
                      ✕
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {showMergePicker && (
            <div style={{ marginTop: 12, padding: 8, background: "#f5f7fa", border: "1px solid #d5dde8", borderRadius: 6 }}>
              <div style={{ marginBottom: 6, color: "#667", fontSize: "0.9em" }}>
                Scala tę organizację ({organization.canonical_name}) w wybraną — aliasy i dokumenty
                przechodzą na nią, ta zostaje usunięta z rejestru (o ile nie zostanie po niej nic innego).
              </div>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input
                  type="text"
                  value={mergeQuery}
                  placeholder="Szukaj docelowej organizacji..."
                  onChange={(e) => setMergeQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      searchMergeTargets();
                    }
                  }}
                  style={{ minWidth: 260, padding: "4px 8px" }}
                  disabled={isMerging}
                />
                <button className={"button"} type="button" disabled={isMerging} onClick={searchMergeTargets}>
                  Szukaj
                </button>
                <button className={"button"} type="button" onClick={() => setShowMergePicker(false)}>
                  Anuluj
                </button>
              </div>
              {mergeResults.length > 0 && (
                <ul style={{ listStyle: "none", padding: 0, margin: "6px 0 0" }}>
                  {mergeResults.map((o) => (
                    <li key={o.id} style={{ display: "flex", alignItems: "center", gap: 10, padding: "4px 0" }}>
                      <button className={"button"} type="button" disabled={isMerging} onClick={() => mergeInto(o.id)}>
                        Scal z tą organizacją
                      </button>
                      <OrganizationHeader organization={o} typeLabels={typeLabels} />
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <h3 style={{ margin: "18px 0 6px" }}>Dokumenty ({documents.length})</h3>
          {!documents.length && <div style={{ color: "#667" }}>Brak dokumentów wspominających tę organizację.</div>}
          <ul style={{ listStyle: "none", padding: 0 }}>
            {documents.map((doc) => (
              <li key={doc.link_id} style={{ padding: "6px 0", borderBottom: "1px solid #eee", opacity: busyLinkId === doc.link_id ? 0.5 : 1 }}>
                <span style={{ color: "#667", fontSize: "0.85em", marginRight: 8 }}>[{doc.document_type}]</span>
                <NavLink to={`/read/${doc.id}${doc.raw_mention ? `?highlight=${encodeURIComponent(doc.raw_mention)}` : ""}`}>
                  {doc.title || `Dokument ${doc.id}`}
                </NavLink>
                {doc.document_type === "youtube" && doc.byline && (
                  <span style={{ marginLeft: 8, color: "#475569", fontSize: "0.9em" }}>📺 {doc.byline}</span>
                )}
                {doc.mention_count > 0 && <strong style={{ marginLeft: 8, color: "#334155" }}>×{doc.mention_count}</strong>}
                {EDITOR_TYPES.includes(doc.document_type) && (
                  <NavLink to={`/${doc.document_type}/${doc.id}`} style={{ marginLeft: 10, fontSize: "0.85em", color: "#0369a1" }}>
                    ✏️ Edytuj
                  </NavLink>
                )}
                {doc.raw_mention && (
                  <button
                    type="button"
                    onClick={() => toggleOccurrences(doc)}
                    style={{ marginLeft: 10, fontSize: "0.85em", color: "#0369a1", border: "none", background: "none", cursor: "pointer", padding: 0 }}
                  >
                    {occurrences[doc.id] ? "▾ rozdziały" : "▸ rozdziały"}
                  </button>
                )}
                <span style={{ marginLeft: 10, fontSize: "0.85em", color: "#667" }}>
                  {doc.raw_mention && <>wzmianka: „{doc.raw_mention}” · </>}
                  {CONFIDENCE_LABELS[doc.confidence] ?? doc.confidence}
                </span>
                {doc.review_status === "approved" ? (
                  <span style={{ marginLeft: 10, fontSize: "0.85em", color: "#2e7d43" }}>✓ zatwierdzone</span>
                ) : (
                  <button
                    type="button"
                    disabled={busyLinkId === doc.link_id}
                    onClick={() => approveLink(doc)}
                    style={{ marginLeft: 10, fontSize: "0.85em", color: "#2e7d43", border: "none", background: "none", cursor: "pointer", padding: 0 }}
                    title="Zatwierdź — chroń przed odświeżeniem NER"
                  >
                    ✓ zatwierdź
                  </button>
                )}
                {occurrences[doc.id] === "loading" && (
                  <div style={{ fontSize: "0.85em", color: "#94a3b8", margin: "4px 0 0 20px" }}>Ładowanie…</div>
                )}
                {Array.isArray(occurrences[doc.id]) && (
                  <div style={{ fontSize: "0.85em", margin: "4px 0 0 20px" }}>
                    {(occurrences[doc.id] as ChapterOccurrence[]).length === 0 && (
                      <span style={{ color: "#94a3b8" }}>Brak rozdziałów (dokument bez struktury) lub wystąpień.</span>
                    )}
                    {(() => {
                      const all = occurrences[doc.id] as ChapterOccurrence[];
                      const byCount = [...all].sort((a, b) => b.count - a.count || a.position - b.position);
                      const expanded = !!expandedChapters[doc.id];
                      const shown = expanded ? [...all] : byCount.slice(0, TOP_CHAPTERS_SHOWN);
                      if (expanded) shown.sort((a, b) => a.position - b.position);
                      return (
                        <>
                          {shown.map((o) => (
                            <div key={o.position} style={{ padding: "1px 0" }}>
                              <NavLink
                                to={`/read/${doc.id}?chapter=${o.position}&highlight=${encodeURIComponent(doc.raw_mention ?? "")}`}
                                style={{ color: "#0369a1" }}
                              >
                                {o.position}. {o.title}
                              </NavLink>
                              <span style={{ color: "#667" }}> ×{o.count}</span>
                            </div>
                          ))}
                          {all.length > TOP_CHAPTERS_SHOWN && (
                            <button
                              type="button"
                              onClick={() => setExpandedChapters((prev) => ({ ...prev, [doc.id]: !expanded }))}
                              style={{ fontSize: "0.9em", color: "#0369a1", border: "none", background: "none", cursor: "pointer", padding: 0 }}
                            >
                              {expanded ? "▴ tylko najczęstsze" : `+ ${all.length - TOP_CHAPTERS_SHOWN} więcej`}
                            </button>
                          )}
                        </>
                      );
                    })()}
                  </div>
                )}
              </li>
            ))}
          </ul>
          <button className={"button"} type="button" style={{ marginTop: 14 }} onClick={() => navigate("/organizations")}>
            ← Wróć do listy
          </button>
        </div>
      ) : (
        <>
          {organizations.length > 1 && (
            <div style={{ marginBottom: 10, display: "flex", gap: 10, alignItems: "center", fontSize: "0.9em" }}>
              <span style={{ color: "#667" }}>Sortuj:</span>
              <button
                type="button"
                onClick={() => setSortBy("count")}
                style={{
                  border: "none", background: "none", cursor: "pointer", padding: 0,
                  color: sortBy === "count" ? "#0369a1" : "#667",
                  fontWeight: sortBy === "count" ? 700 : 400,
                }}
              >
                liczba dokumentów
              </button>
              <button
                type="button"
                onClick={() => setSortBy("name")}
                style={{
                  border: "none", background: "none", cursor: "pointer", padding: 0,
                  color: sortBy === "name" ? "#0369a1" : "#667",
                  fontWeight: sortBy === "name" ? 700 : 400,
                }}
              >
                nazwa (A-Z)
              </button>
            </div>
          )}
          {!id && <Pagination page={page} pageSize={pageSize} total={total} isLoading={isLoading} label="organizacji"
            onPageChange={nextPage => { void search(query.trim(), nextPage); }} />}
          <ul style={{ listStyle: "none", padding: 0 }}>
            {sortedOrganizations.map((o) => (
              <li
                key={o.id}
                style={{ padding: "8px 6px", borderBottom: "1px solid #eee", cursor: "pointer", display: "flex", justifyContent: "space-between" }}
                onClick={() => navigate(`/organizations/${o.id}`)}
              >
                <OrganizationHeader organization={o} typeLabels={typeLabels} />
                {typeof o.document_count === "number" && (
                  <span style={{ color: "#667", fontSize: "0.85em", whiteSpace: "nowrap" }}>{o.document_count} dok.</span>
                )}
              </li>
            ))}
          </ul>
          {!id && <Pagination page={page} pageSize={pageSize} total={total} isLoading={isLoading} label="organizacji"
            onPageChange={nextPage => { void search(query.trim(), nextPage); }} />}
        </>
      )}
    </div>
  );
};

export default Organizations;
