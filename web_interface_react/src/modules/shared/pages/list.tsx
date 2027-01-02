import { filterCsv, filterValues } from "../utils/multiValueFilter";
import MultiSelectFilter from "../components/MultiSelectFilter/MultiSelectFilter";
import { BrowseTelemetry, listOrigins, type BrowseAction } from "../utils/browseTelemetry";
import React from "react";
import styles from "./list.module.css";
import { useList } from "../hooks/useList";
import { useDocumentStates } from "../hooks/useDocumentStates";
import { NavLink, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import { useManageLLM } from "../hooks/useManageLLM";
import { useFormik } from 'formik';
import { buildObsidianNoteUrl } from "../utils/obsidian";
import { toOpenableSourceUrl } from "../utils/sourceUrl";
import { loadListFilters, saveListFilters } from "../services/storage";
import { markCaptionsFetching } from "../utils/youtubeCaptionsFetchStatus";
import type { ContentGroup } from "../../../types";

// Mirrors backend's _YOUTUBE_CAPTIONS_RETRY_ALLOWED_STATES — retry is only safe
// before a transcript has ever been captured, so it can't clobber reviewed text.
const YOUTUBE_CAPTIONS_RETRY_STATES = ["TEMPORARY_ERROR", "URL_ADDED", "NEED_TRANSCRIPTION"];
const WITHOUT_TOPICS_VALUE = "__without_topics__";

const List = () => {
    const [searchParams, setSearchParams] = useSearchParams();
    const telemetry = React.useRef<BrowseTelemetry>();
    telemetry.current ??= new BrowseTelemetry(listOrigins(searchParams));
    const tel = telemetry.current;
    const { isLoading, isError, data, message, handleGetList, dataAllLength } = useList();
    const { states: fetchedStates, types: fetchedTypes } = useDocumentStates();

  const formik: any = useFormik({
    initialValues: {
      id: "",
      search: ""
    },
    onSubmit: () => {},
  });

  const { apiUrl, apiKey, selectedDocumentType, setSelectedDocumentType, selectedDocumentState, setSelectedDocumentState } = React.useContext(AuthorizationContext);
  const { searchInDocument, setSearchInDocument} = React.useContext(AuthorizationContext);
  const { searchType, setSearchType} = React.useContext(AuthorizationContext);
  const initialObsidian = searchParams.get("obsidian");
  const [obsidianFilter, setObsidianFilter] = React.useState<"none" | "missing" | "has">(
    initialObsidian === "missing" || initialObsidian === "has"
      ? initialObsidian : loadListFilters().obsidianFilter,
  );
  const parsedPage = Number(searchParams.get("page") ?? "1");
  const parsedPageSize = Number(searchParams.get("page_size") ?? "100");
  const [page, setPage] = React.useState(Number.isInteger(parsedPage) && parsedPage > 0 ? parsedPage : 1);
  const [pageSize, setPageSize] = React.useState(
    [25, 50, 100].includes(parsedPageSize) ? parsedPageSize : 100,
  );
  const [withoutEmbedding, setWithoutEmbedding] = React.useState(
    searchParams.get("without_embedding") === "1",
  );
  const [copyMessage, setCopyMessage] = React.useState("");
  // Phones only: the less used filters start folded (list.module.css).
  const [filtersOpen, setFiltersOpen] = React.useState(false);
  // Deleting takes two clicks: the row being confirmed.
  const [confirmDeleteId, setConfirmDeleteId] = React.useState<number | null>(null);
  const [expandedObsidian, setExpandedObsidian] = React.useState<Set<number>>(new Set());
  const [contentGroups, setContentGroups] = React.useState<ContentGroup[]>([]);
  const readerListContext = searchParams.toString();
  const [topicFilterActive, setTopicFilterActive] = React.useState(
    () => searchParams.has("topic_filter") || searchParams.has("topic_group_ids") || searchParams.has("without_topics"),
  );
  const [selectedTopicValues, setSelectedTopicValues] = React.useState<string[]>(() => [
    ...(searchParams.get("topic_group_ids") || "").split(",").filter(Boolean),
    ...(searchParams.get("without_topics") === "1" ? [WITHOUT_TOPICS_VALUE] : []),
  ]);
  const [topicMatch, setTopicMatch] = React.useState<"any" | "all">(searchParams.get("topic_match") === "all" ? "all" : "any");
  const [priorityGroupId, setPriorityGroupId] = React.useState<number | undefined>(searchParams.get("priority_group_id") ? Number(searchParams.get("priority_group_id")) : undefined);
  const [groupSort, setGroupSort] = React.useState<"newest" | "priority">(searchParams.get("sort") === "priority" ? "priority" : "newest");
  const [withoutPriority, setWithoutPriority] = React.useState(searchParams.get("without_priority") === "1");
  const allTopicValues = [...contentGroups.filter(group => group.kind === "topic").map(group => String(group.id)), WITHOUT_TOPICS_VALUE];
  const effectiveSelectedTopicValues = topicFilterActive ? selectedTopicValues : allTopicValues;
  const isAllTopicsSelected = effectiveSelectedTopicValues.length === allTopicValues.length
    && allTopicValues.every(value => effectiveSelectedTopicValues.includes(value));

  React.useEffect(() => {
    void fetch(`${apiUrl}/content_groups`, { headers: { "x-api-key": apiKey || "" } }).then(response => response.json()).then(body => setContentGroups(Array.isArray(body.content_groups) ? body.content_groups : [])).catch(() => undefined);
  }, [apiUrl, apiKey]);

  const toggleObsidianExpanded = (id: number) => {
    setExpandedObsidian(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const obsidianFilterParams = (filter: "none" | "missing" | "has") => ({
    onlyMissing: filter === "missing",
    onlyHas: filter === "has",
  });

  const listUrlParams = (
    type: string, state: string, query: string, obsidian: "none" | "missing" | "has",
    nextPage: number, nextPageSize: number, nextWithoutEmbedding: boolean,
  ) => {
    const params: Record<string, string> = {};
    if (type !== "ALL") params.type = type;
    if (state !== "ALL") params.status = state;
    if (query.trim()) params.q = query.trim();
    if (obsidian !== "none") params.obsidian = obsidian;
    if (nextPage !== 1) params.page = String(nextPage);
    if (nextPageSize !== 100) params.page_size = String(nextPageSize);
    if (nextWithoutEmbedding) params.without_embedding = "1";
    if (topicFilterActive && !isAllTopicsSelected) {
      params.topic_filter = "1";
      const selectedTopicIds = effectiveSelectedTopicValues.filter(value => value !== WITHOUT_TOPICS_VALUE);
      if (selectedTopicIds.length) params.topic_group_ids = selectedTopicIds.join(",");
      if (effectiveSelectedTopicValues.includes(WITHOUT_TOPICS_VALUE)) params.include_without_topics = "1";
    }
    if (topicMatch !== "any") params.topic_match = topicMatch;
    if (priorityGroupId) params.priority_group_id = String(priorityGroupId);
    if (groupSort !== "newest") params.sort = groupSort;
    if (withoutPriority) params.without_priority = "1";
    return params;
  };

  const loadPage = async (
    nextPage: number, type = selectedDocumentType, state = selectedDocumentState,
    query = searchInDocument, obsidian = obsidianFilter, nextPageSize = pageSize,
    nextWithoutEmbedding = withoutEmbedding, action: BrowseAction = "page_change",
  ) => {
    setPage(nextPage);
    setPageSize(nextPageSize);
    setWithoutEmbedding(nextWithoutEmbedding);
    setSearchParams(listUrlParams(
      type, state, query, obsidian, nextPage, nextPageSize, nextWithoutEmbedding,
    ));
    await handleGetList(
      type, state, query, obsidianFilterParams(obsidian), nextPage, nextPageSize,
      nextWithoutEmbedding, {
        topicGroupIds: topicFilterActive ? effectiveSelectedTopicValues.filter(value => value !== WITHOUT_TOPICS_VALUE).map(Number) : [],
        topicFilterActive: topicFilterActive && !isAllTopicsSelected,
        includeWithoutTopics: topicFilterActive && !isAllTopicsSelected && effectiveSelectedTopicValues.includes(WITHOUT_TOPICS_VALUE),
        topicMatch,
        priorityGroupId: withoutPriority ? undefined : priorityGroupId,
        withoutPriority,
        sort: groupSort,
      }, tel.next(action, searchType),
    );
  };

  const initialLoadDone = React.useRef(false);
  React.useEffect(() => {
    if (initialLoadDone.current) return;
    initialLoadDone.current = true;
    const type = searchParams.get("type") ?? selectedDocumentType;
    const state = searchParams.get("status") ?? selectedDocumentState;
    const query = searchParams.get("q") ?? searchInDocument;
    setSelectedDocumentType(type);
    setSelectedDocumentState(state);
    setSearchInDocument(query);
    void loadPage(page, type, state, query, obsidianFilter, pageSize, withoutEmbedding, "initial_load");
    // URL parameters are intentionally read once; later changes go through loadPage().
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const { handleDeleteDocument, handleYoutubeRetryCaptions, message: manageMessage, isLoading: isRetrying } = useManageLLM({ formik, selectedDocumentType, selectedDocumentState });

  const handleTypeChange = (values: string[]) => {
    const value = filterCsv(values, fetchedTypes);
    setSelectedDocumentType(value);
    void loadPage(1, value, selectedDocumentState, searchInDocument, obsidianFilter, pageSize, withoutEmbedding, "filter_change");
  };

  const handleDocumentStateChange = (values: string[]) => {
    const value = filterCsv(values, fetchedStates);
    setSelectedDocumentState(value);
    void loadPage(1, selectedDocumentType, value, searchInDocument, obsidianFilter, pageSize, withoutEmbedding, "filter_change");
  };

  const handleObsidianFilterChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
          const filter = event.target.value as "none" | "missing" | "has";
          tel.manual("only_missing_obsidian_notes", "only_has_obsidian_notes");
          setObsidianFilter(filter);
          saveListFilters({ obsidianFilter: filter });
          void loadPage(1, selectedDocumentType, selectedDocumentState, searchInDocument, filter, pageSize, withoutEmbedding, "filter_change");
  };

  const clearSearch = () => {
    tel.manual("query");
    setSearchInDocument("");
    void loadPage(1, selectedDocumentType, selectedDocumentState, "", obsidianFilter, pageSize, withoutEmbedding, "clear");
  };

  const handleDocumentDeleteOnThisPage = async (document_id: string | number) => {
    console.log("handleDocumentDeleteOnThisPage, page id: " + document_id);
    await handleDeleteDocument(String(document_id));
    void loadPage(page, selectedDocumentType, selectedDocumentState, searchInDocument, obsidianFilter, pageSize, withoutEmbedding, "refresh");
  };

  const handleRetryCaptionsOnThisPage = async (document_id: string | number) => {
    markCaptionsFetching(document_id, true);
    try {
      await handleYoutubeRetryCaptions(document_id);
    } finally {
      markCaptionsFetching(document_id, false);
    }
    void loadPage(page, selectedDocumentType, selectedDocumentState, searchInDocument, obsidianFilter, pageSize, withoutEmbedding, "refresh");
  };

  const copyListLink = async () => {
    const url = window.location.href;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(url);
      } else {
        const input = document.createElement("textarea");
        input.value = url;
        input.style.position = "fixed";
        input.style.opacity = "0";
        document.body.appendChild(input);
        input.select();
        document.execCommand("copy");
        document.body.removeChild(input);
      }
      setCopyMessage("Link skopiowany");
    } catch {
      setCopyMessage("Nie udało się skopiować linku");
    }
  };

  const totalPages = Math.max(1, Math.ceil(dataAllLength / pageSize));
  const visiblePages = Array.from({ length: totalPages }, (_, index) => index + 1)
    .filter(number => number === 1 || number === totalPages || Math.abs(number - page) <= 2);

  const pagination = (position: "top" | "bottom") => data && totalPages > 1 ? (
    <nav aria-label={`Stronicowanie listy (${position === "top" ? "góra" : "dół"})`}
      style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 6,
        padding: position === "top" ? "14px 0 8px" : "8px 0 30px" }}>
      <button type="button" className="button" disabled={isLoading || page <= 1}
        onClick={() => { void loadPage(page - 1); }}>Poprzednia</button>
      {visiblePages.map((number, index) => {
        const previous = visiblePages[index - 1];
        return (
          <React.Fragment key={number}>
            {previous && number - previous > 1 && <span>…</span>}
            <button type="button" className="button" disabled={isLoading || number === page}
              aria-current={number === page ? "page" : undefined}
              onClick={() => { void loadPage(number); }}
              style={{ minWidth: 36, opacity: number === page ? .6 : 1 }}>
              {number}
            </button>
          </React.Fragment>
        );
      })}
      <button type="button" className="button" disabled={isLoading || page >= totalPages}
        onClick={() => { void loadPage(page + 1); }}>Następna</button>
      <label style={{ display: "flex", alignItems: "center", gap: 5, marginLeft: 8 }}>
        Strona
        <select value={Math.min(page, totalPages)} disabled={isLoading}
          onChange={event => { void loadPage(Number(event.target.value)); }}>
          {Array.from({ length: totalPages }, (_, index) => index + 1).map(number => (
            <option key={number} value={number}>{number}</option>
          ))}
        </select>
        z {totalPages}
      </label>
    </nav>
  ) : null;

  // Single compact indicator for the row — details (links, counts) live in an
  // expandable panel instead of cluttering the main line with several badges.
  const obsidianSummary = (item: any) => {
    const hasDocNotes = !!item.obsidian_note_paths?.length;
    const hasChunkNotes = !!item.chunks_with_obsidian_notes;
    const hasTodo = !!item.chunks_missing_obsidian_notes;
    if (!hasDocNotes && !hasChunkNotes && !hasTodo) return null;

    let label: string;
    let color: string;
    if (hasTodo && !hasDocNotes && !hasChunkNotes) {
      label = `📝 ${item.chunks_missing_obsidian_notes} do zrobienia`;
      color = "#7c3aed";
    } else if (hasTodo) {
      label = "📝 częściowo opracowane";
      color = "#b45309";
    } else {
      label = "📝 notatka";
      color = "#15803d";
    }
    return { label, color };
  };

  return (
    <div className="document-list">
      <h2 style={{ marginBottom: "20px" }}>
        Lista Zapisanych Stron i linków {!!data && `(${data?.length} z ${dataAllLength})`}
      </h2>

      <MultiSelectFilter
        variant="select"
        options={fetchedTypes.map(value => ({ value, label: value }))}
        selectedValues={filterValues(selectedDocumentType, fetchedTypes)}
        onChange={handleTypeChange}
        onTelemetry={() => tel.manual("document_type")}
        labels={{ all: "Wszystkie typy", selected: "Typy", heading: "Wybierz typy dokumentów:" }}
        style={{ display: "inline-block", verticalAlign: "middle" }}
      />
      <MultiSelectFilter
        variant="select"
        options={fetchedStates.map(value => ({ value, label: value }))}
        selectedValues={filterValues(selectedDocumentState, fetchedStates)}
        onChange={handleDocumentStateChange}
        onTelemetry={() => tel.manual("processing_status")}
        labels={{ all: "Wszystkie statusy", selected: "Statusy", heading: "Wybierz statusy:" }}
        style={{ display: "inline-block", verticalAlign: "middle" }}
      />
      <input
        type="text"
        id="search"
        className={styles.search}
        aria-label="Szukana fraza"
        name="search"
        size={40}
        value={searchInDocument}
        onChange={(event: React.ChangeEvent<HTMLInputElement>) => { tel.manual("query"); setSearchInDocument(event.target.value); }}
        disabled={isLoading}
      />


        <input
          type="radio"
          id="strict"
          name="search_type"
          value="strict"
          checked={searchType === 'strict'}
          onChange={(event: React.ChangeEvent<HTMLInputElement>) => { tel.manual("requested_mode"); setSearchType(event.target.value); }}
          disabled={isLoading}
        />
        <label htmlFor="strict">Strict</label>

        <input
          type="radio"
          id="similar"
          name="search_type"
          value="similar"
          checked={searchType === 'similar'}
          onChange={(event: React.ChangeEvent<HTMLInputElement>) => { tel.manual("requested_mode"); setSearchType(event.target.value); }}
          disabled={isLoading}
        />
        <label htmlFor="similar">Similar</label>
      <button
        disabled={isLoading}
        className={"button"}
        type={"button"}
        onClick={() => { void loadPage(1, selectedDocumentType, selectedDocumentState, searchInDocument, obsidianFilter, pageSize, withoutEmbedding, "submit"); }}
      >
        Search
      </button>
      <button
        disabled={isLoading || !searchInDocument}
        className={"button"}
        type={"button"}
        onClick={clearSearch}
      >
        Wyczyść
      </button>
      <button type="button" className={styles.filtersToggle} aria-expanded={filtersOpen}
        onClick={() => setFiltersOpen((open) => !open)}>
        {filtersOpen ? "▾" : "▸"} Więcej filtrów
      </button>
      <div className={filtersOpen ? styles.moreFilters : `${styles.moreFilters} ${styles.closed}`}>
      <br />
      <label htmlFor="obsidian_filter"> 📝 Notatki Obsidian: </label>
      <select id="obsidian_filter" value={obsidianFilter} onChange={handleObsidianFilterChange} disabled={isLoading}>
        <option value="none">wszystkie</option>
        <option value="missing">tylko z brakującymi</option>
        <option value="has">tylko z notatką</option>
      </select>
      <label htmlFor="page_size" style={{ marginLeft: 12 }}> Wyników na stronę: </label>
      <select id="page_size" value={pageSize} disabled={isLoading}
        onChange={event => { tel.manual("page_size"); void loadPage(1, selectedDocumentType, selectedDocumentState,
          searchInDocument, obsidianFilter, Number(event.target.value), withoutEmbedding, "page_size_change"); }}>
        {[25, 50, 100].map(size => <option key={size} value={size}>{size}</option>)}
      </select>
      <label style={{ marginLeft: 12 }}>
        <input type="checkbox" checked={withoutEmbedding} disabled={isLoading}
          onChange={event => { tel.manual("without_embedding"); void loadPage(
            1, selectedDocumentType, selectedDocumentState, searchInDocument,
            obsidianFilter, pageSize, event.target.checked, "filter_change",
          ); }} />
        Without embedding
      </label>
      <MultiSelectFilter
        variant="select"
        options={contentGroups.filter(group => group.kind === "topic").map(group => ({ value: String(group.id), label: group.name }))}
        selectedValues={effectiveSelectedTopicValues}
        onChange={values => { setTopicFilterActive(true); setSelectedTopicValues(values); }}
        onTelemetry={() => tel.manual("topic_filter_active", "topic_group_ids", "include_without_topics")}
        labels={{ all: "Wszystkie tematy", selected: "Tematy", heading: "Wybierz widoczne tematy:" }}
        emptyOption={{ value: WITHOUT_TOPICS_VALUE, label: "(bez tematów)" }}
        style={{ display: "inline-block", marginLeft: 12, verticalAlign: "middle" }}
      />
      <label style={{ marginLeft: 12 }}>Dopasowanie tematów <select aria-label="Dopasowanie tematów" value={topicMatch} onChange={event => { tel.manual("topic_match"); setTopicMatch(event.target.value as "any" | "all"); }}><option value="any">Dowolny temat</option><option value="all">Wszystkie wybrane tematy</option></select></label>
      <label style={{ marginLeft: 12 }}>Priorytet <select value={priorityGroupId || ""} onChange={event => { tel.manual("priority_group_id"); setPriorityGroupId(event.target.value ? Number(event.target.value) : undefined); }}><option value="">Wszystkie</option>{contentGroups.filter(group => group.kind === "priority").map(group => <option key={group.id} value={group.id}>{group.name}</option>)}</select></label>
      <label style={{ marginLeft: 12 }}>Sortowanie <select value={groupSort} onChange={event => { tel.manual("sort"); setGroupSort(event.target.value as "newest" | "priority"); }}><option value="priority">Według priorytetu</option><option value="newest">Najnowsze</option></select></label>
      <label style={{ marginLeft: 12 }}><input type="checkbox" checked={withoutPriority} onChange={event => { tel.manual("without_priority", "priority_group_id"); setWithoutPriority(event.target.checked); if (event.target.checked) setPriorityGroupId(undefined); }} /> Bez priorytetu</label>
      <button type="button" className="button" disabled={isLoading}
        style={{ marginLeft: 12 }} onClick={() => { void copyListLink(); }}>
        Kopiuj link
      </button>
      </div>
      {copyMessage && <span role="status" style={{ marginLeft: 8, fontSize: ".85rem" }}>{copyMessage}</span>}
      {pagination("top")}
      <div>
        <p role="status" className={isError ? "errorText" : undefined}>{message}</p>
        {manageMessage && <p className={"errorText"}>{manageMessage}</p>}
      </div>

      {isLoading && (
        <div style={{ marginBottom: "10px" }} className={"loader"}></div>
      )}
      <ul>
        {data &&
          data.map((item: any) => {
            const obsidian = obsidianSummary(item);
            const isExpanded = expandedObsidian.has(item.id);
            // has_readable_content also covers YouTube/movie documents with chunks but no text_md (reader falls back to TEMAT topics)
            const hasReadableText = (item.has_readable_content ?? item.has_text_md) === true;
            return (
            <li
              key={item.id}
              style={{
                marginBottom: "7px",
                paddingBottom: "7px",
                borderBottom: "1px solid rgb(179, 179, 179)",
              }}
            >
            <div className={`flexBox ${styles.row}`}>
              {item.id}&nbsp;&nbsp;|&nbsp;&nbsp;
              {item.title} &nbsp;
              {item.groups?.map((group: ContentGroup) => <span key={group.id} style={{ background: group.kind === "priority" ? "#dbeafe" : "#f1f5f9", borderRadius: 10, padding: "2px 6px", marginRight: 4, fontSize: ".8em" }}>{group.name}</span>)}
              {item.byline && (
                <span style={{ color: "#6c757d", fontStyle: "italic" }}>({item.byline}) </span>
              )}
              <a
                href={toOpenableSourceUrl(item.url)}
                className={styles.link}
                style={{ color: "rgba(0,122,255)" }}
                target="_blank"
                rel="noopener noreferrer"
              >
                {(item.title && item.title.length > 10) ? item.url.substring(0, 50) + '...' : item.url}
              </a>
              <span> {item.processing_status}
                {item.processing_error_code && item.processing_error_code !== 'NONE' && ` | ${item.processing_error_code}`}
              </span>
              {obsidian && (
                <span
                  onClick={() => toggleObsidianExpanded(item.id)}
                  style={{ margin: "0 0 0 10px", color: obsidian.color, cursor: "pointer", fontWeight: 500 }}
                  title="Kliknij, aby zobaczyć szczegóły notatek Obsidian"
                >
                  {obsidian.label} {isExpanded ? "▾" : "▸"}
                </span>
              )}
              {item.is_private && <span
                title="Zawiera dane osobowe — nie pokazywać w prezentacjach"
                style={{ marginLeft: 6, padding: "2px 6px", borderRadius: 4, background: "#fef3c7" }}
              >🔒</span>}
              {(item.link_count > 0 || item.proposed_link_count > 0) && (
                <NavLink
                  to={item.document_type === "obsidian_note" ? `/read/${item.id}` : `/${item.document_type}/${item.id}`}
                  title={
                    `Powiązane dokumenty: ${item.link_count || 0} potwierdzonych`
                    + (item.proposed_link_count ? `, ${item.proposed_link_count} do przeglądu` : "")
                  }
                  style={{
                    margin: "0 0 0 10px", fontSize: ".82em", fontWeight: 500,
                    color: item.link_count > 0 ? "#334155" : "#a16207", textDecoration: "none",
                  }}
                >
                  🔗 {item.link_count || 0}
                  {item.proposed_link_count > 0 && (
                    <span style={{ color: "#a16207" }}> · {item.proposed_link_count}?</span>
                  )}
                </NavLink>
              )}
              <span className={styles.type} style={{ margin: "0 0 0 auto", fontWeight: "500" }}>
                {item.document_type}
              </span>
              <span className={styles.actions}>
              {hasReadableText ? (
                <NavLink
                  className={"button"}
                  style={{ margin: "0 0 0 10px" }}
                  to={{ pathname: `/read/${item.id}`, search: readerListContext ? `?list=${encodeURIComponent(readerListContext)}` : "" }}
                >
                  Czytaj
                </NavLink>
              ) : (
                <span
                  style={{ margin: "0 0 0 10px" }}
                  title="Brak treści do czytania"
                >
                  <button type="button" className="button" disabled>
                    Czytaj
                  </button>
                </span>
              )}
              {/* obsidian_note is read-only (imported from the vault, edited in Obsidian itself) — no /obsidian_note/:id editor route exists. */}
              {item.document_type !== "obsidian_note" && (
                <NavLink
                  className={"button"}
                  style={{ margin: "0 0 0 6px" }}
                  onClick={() => {
                  }}
                  to={`/${item.document_type}/${item.id}`}
                >
                  Edit
                </NavLink>
              )}
              {hasReadableText && (
                <NavLink
                  className={"button"}
                  style={{ margin: "0 0 0 6px" }}
                  to={`/chunks/${item.id}`}
                  state={{ docType: item.document_type }}
                >
                  Chunki
                </NavLink>
              )}
              {item.document_type === "youtube" && YOUTUBE_CAPTIONS_RETRY_STATES.includes(item.processing_status) && (
                <button
                  className={"button"}
                  style={{ margin: "0 0 0 6px" }}
                  disabled={isRetrying}
                  onClick={() => handleRetryCaptionsOnThisPage(item.id)}
                >
                  {item.processing_status === "URL_ADDED" ? "Pobierz napisy" : "Pobierz napisy ponownie"}
                </button>
              )}
              {confirmDeleteId === item.id ? (
                <span role="group" aria-label={`Potwierdź usunięcie dokumentu ${item.id}`} className={styles.confirm}
                  style={{ margin: "0 0 0 10px" }}>
                  <button type="button" className="button" autoFocus onClick={() => setConfirmDeleteId(null)}>Anuluj</button>
                  <button type="button" className="button" style={{ background: "#b91c1c" }}
                    onClick={() => { setConfirmDeleteId(null); void handleDocumentDeleteOnThisPage(item.id); }}>
                    Usuń na pewno
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  className={"button"}
                  style={{ margin: "0 0 0 10px" }}
                  onClick={() => setConfirmDeleteId(item.id)}
                >
                  Delete
                </button>
              )}
              </span>
            </div>
            {isExpanded && obsidian && (
              <div style={{ marginTop: 6, paddingLeft: 20, fontSize: "0.85em", color: "#475569" }}>
                {!!item.obsidian_note_paths?.length && (
                  <div>
                    Notatka dokumentu:{" "}
                    {item.obsidian_note_paths.map((notePath: string, i: number) => (
                      <React.Fragment key={notePath}>
                        {i > 0 && ", "}
                        <a href={buildObsidianNoteUrl(notePath)} title={`Otwórz w Obsidianie: ${notePath}`}>
                          {notePath.split("/").pop()?.replace(/\.md$/i, "")}
                        </a>
                      </React.Fragment>
                    ))}
                  </div>
                )}
                {(!!item.chunks_with_obsidian_notes || !!item.chunks_missing_obsidian_notes) && (
                  <div>
                    Chunki: {item.chunks_with_obsidian_notes || 0} gotowych, {item.chunks_missing_obsidian_notes || 0} do zrobienia —{" "}
                    <NavLink to={`/chunks/${item.id}`} state={{ docType: item.document_type }}>
                      przejdź do przeglądu chunków
                    </NavLink>
                  </div>
                )}
              </div>
            )}
            </li>
            );
          })}
      </ul>
      {pagination("bottom")}
    </div>
  );
};

export default List;
