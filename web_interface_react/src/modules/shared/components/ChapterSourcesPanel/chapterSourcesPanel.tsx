import ElementMenu from "../ElementMenu/elementMenu";
import React from "react";
import axios from "axios";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";
import { SOURCE_ROLES, SOURCE_TYPES, sourceRoleLabel, sourceTypeLabel } from "./sourceOptions";
import { attributionBadge, type AttributionCounts } from "../../utils/sourceAttribution";
import { anonymousSourceSentences } from "../../utils/anonymousSources";
import { unaccountableSentences } from "../../utils/unaccountable";

/** One link between the document and an information source (`GET /document/:id/information_sources`). */
export interface DocumentSourceEntry {
  id: number;
  source_id: number;
  canonical_name: string;
  source_type: string | null;
  organization_id: number | null;
  role: string;
  evidence_excerpt: string | null;
  review_status: string;
  extraction_method: string;
  attribution?: string | null;
  attribution_counts?: AttributionCounts;
  attribution_method?: string | null;
}

/** Letters and digits only, so a quote matches its chapter whatever the quotation marks, dashes and spacing. */
export const looseText = (value: string): string => value.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

/**
 * The stored quote scopes each source to a chapter. Older organization links without
 * quotes can still be placed in the chapter by their NER entity.
 */
export const sourcesOfChapter = (
  entries: DocumentSourceEntry[], chapterText: string, organizationSourceIds: number[] = [],
): DocumentSourceEntry[] => {
  const haystack = looseText(chapterText);
  return entries.filter((entry) => {
    if (entry.role === "publisher" || entry.review_status === "rejected") return false;
    const quote = looseText(entry.evidence_excerpt ?? "");
    return quote !== "" ? haystack.includes(quote)
      : entry.organization_id != null && organizationSourceIds.includes(entry.source_id);
  });
};

interface Props {
  apiUrl: string;
  apiKey: string;
  docId: string | number;
  /** Text of the chapter (its sentences joined): decides which of the document's sources belong here. */
  chapterText: string;
  editMode?: boolean;
  organizationSourceIds?: number[];
  renderOrganization?: (sourceId: number, sectionLabel: string) => React.ReactNode;
  /** Bump to reload (e.g. after a timeline entry was turned into a source). */
  refreshKey?: number;
}

interface EditFormProps {
  entry: DocumentSourceEntry;
  busy: boolean;
  onSave: (body: { name: string; source_type: string; role: string; attribution?: string }) => void;
  onCancel: () => void;
}

const EditForm = ({ entry, busy, onSave, onCancel }: EditFormProps) => {
  const [name, setName] = React.useState(entry.canonical_name);
  const [sourceType, setSourceType] = React.useState(entry.source_type ?? "other");
  const [role, setRole] = React.useState(entry.role);
  const [attribution, setAttribution] = React.useState(entry.attribution ?? "unspecified");
  return (
    <div style={{ margin: "4px 0 8px", padding: 8, border: "1px solid #e2e8f0", borderRadius: 6, background: "#f8fafc" }}>
      <label style={{ display: "block", marginBottom: 6 }}>
        Nazwa źródła (autorzy i/lub tytuł)
        <input type="text" value={name} maxLength={200} style={{ width: "100%", padding: "4px 6px" }}
          onChange={(event) => setName(event.target.value)} />
      </label>
      <label style={{ display: "block", marginBottom: 6 }}>
        Rodzaj źródła{" "}
        <select value={sourceType} onChange={(event) => setSourceType(event.target.value)}>
          {SOURCE_TYPES.map((type) => <option key={type.code} value={type.code}>{type.label}</option>)}
        </select>
      </label>
      <label style={{ display: "block", marginBottom: 6 }}>
        Rola w dokumencie{" "}
        <select value={role} onChange={(event) => setRole(event.target.value)}>
          {SOURCE_ROLES.map((item) => <option key={item.code} value={item.code}>{item.label}</option>)}
        </select>
      </label>
      <label style={{ display: "block", marginBottom: 6 }}>
        Jak przypisano źródło{" "}
        <select value={attribution} onChange={(event) => setAttribution(event.target.value)}>
          <option value="unspecified">nie ustalono</option>
          <option value="anonymous">anonimowe</option>
          <option value="official">oficjalne</option>
          <option value="leaked_document">przeciek / zdobyty dokument</option>
        </select>
      </label>
      <div style={{ display: "flex", gap: 8 }}>
        <button type="button" disabled={busy || name.trim() === ""}
          onClick={() => onSave({
            name: name.trim(), source_type: sourceType, role,
            // Only a changed value is sent: a reviewer's word is stored as manual and never recomputed.
            ...(attribution !== (entry.attribution ?? "unspecified") ? { attribution } : {}),
          })}>
          {busy ? "⏳ Zapisuję…" : "Zapisz"}
        </button>
        <button type="button" disabled={busy} onClick={onCancel}>Anuluj</button>
      </div>
    </div>
  );
};

/**
 * Structured sources of a chapter on `/ner/:id`, including organizations and named speakers.
 * A source can be approved or rejected (`PATCH /document/:id/information_sources/:linkId`).
 * Organizations retain their entity menus. A rejected source is
 * remembered, so a new detection does not propose it again. "Anonimowe źródła" lists the sentences that lean on an
 * unnamed informant and "Bez rozliczenia" the ones saying nobody can be held to account (both read from the chapter
 * text, nothing stored). Nothing is drawn when the chapter has none of these.
 */
const ChapterSourcesPanel = ({
  apiUrl, apiKey, docId, chapterText, editMode = false, organizationSourceIds, renderOrganization, refreshKey = 0,
}: Props) => {
  const headers = React.useMemo(() => ({ "x-api-key": apiKey }), [apiKey]);
  const [entries, setEntries] = React.useState<DocumentSourceEntry[]>([]);
  const [editing, setEditing] = React.useState<number | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [note, setNote] = React.useState("");
  const [collapsed, setCollapsed] = React.useState(false);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);

  const load = React.useCallback(async () => {
    try {
      const { data } = await axios.get<{ entries?: DocumentSourceEntry[] }>(
        `${apiUrl}/document/${docId}/information_sources`, { headers },
      );
      setEntries(Array.isArray(data?.entries) ? data.entries : []);
    } catch {
      setEntries([]);
    }
  }, [apiUrl, docId, headers]);

  React.useEffect(() => { void load(); }, [load, refreshKey]);

  const update = async (entry: DocumentSourceEntry, body: Record<string, string>, done: string, action: string) => {
    setBusy(true);
    setError(null);
    const startedAt = Date.now();
    try {
      await axios.patch(`${apiUrl}/document/${docId}/information_sources/${entry.id}`, body, { headers });
      setEditing(null);
      setNote(done);
      await load();
    } catch (err) {
      setError(describeRequestError(err, action, { startedAt, context: { źródło: entry.id } }));
    } finally {
      setBusy(false);
    }
  };

  const shown = sourcesOfChapter(entries, chapterText, organizationSourceIds);
  const isCited = (entry: DocumentSourceEntry) => entry.role === "cited" || entry.role === "original_reporting";
  const citedSources = shown.filter(isCited);
  const otherSources = shown.filter((entry) => !isCited(entry));
  const sourceHeading = citedSources.length > 0 && otherSources.length === 0 ? "Źródła cytowane" : "Źródła informacji";
  const anonymous = anonymousSourceSentences(chapterText);
  const showSources = shown.length > 0 || note !== "";
  const unaccountable = unaccountableSentences(chapterText);
  if (!showSources && anonymous.length === 0 && unaccountable.length === 0) return null;

  return (
    <div aria-label="Źródła informacji rozdziału" style={{ marginTop: 6 }}>
      {anonymous.length > 0 && (
        <div aria-label="Anonimowe źródła rozdziału" style={{ marginBottom: 6 }}>
          <strong title="Zdania powołujące się na niewymienionego informatora (wykrywane regułami)">
            Anonimowe źródła ({anonymous.length}):
          </strong>
          <ul style={{ margin: "4px 0", paddingLeft: 18, color: "#64748b", fontSize: "0.85em" }}>
            {anonymous.map((sentence) => <li key={sentence}>„{sentence}”
              <ElementMenu docId={docId} element="Anonimowe źródło" name={sentence} />
            </li>)}
          </ul>
        </div>
      )}
      {unaccountable.length > 0 && (
        <div aria-label="Bez rozliczenia w rozdziale" style={{ marginBottom: 6 }}>
          <strong title="Zdania o tym, że sprawy nie da się lub nie dało się rozliczyć (wykrywane regułami); nie przesądzają o winie">
            ⚖ Bez rozliczenia ({unaccountable.length}):
          </strong>
          <ul style={{ margin: "4px 0", paddingLeft: 18, color: "#64748b", fontSize: "0.85em" }}>
            {unaccountable.map(({ sentence, reasons }) => (
              <li key={sentence}><strong>{reasons.join(", ")}:</strong> „{sentence}”
                <ElementMenu docId={docId} element="Bez rozliczenia" name={sentence}
                  details={[["Powody", reasons.join(", ")]]} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {showSources && <>
      <button type="button" aria-expanded={!collapsed} onClick={() => setCollapsed((value) => !value)}
        title={collapsed ? "Rozwiń źródła informacji" : "Zwiń źródła informacji"}
        style={{ background: "none", border: "none", padding: 0, cursor: "pointer", font: "inherit" }}>
        {collapsed ? "▸" : "▾"} <strong>{sourceHeading}{shown.length > 0 ? ` (${shown.length})` : ""}:</strong>
      </button>
      {!collapsed && <div style={{ marginTop: 6, paddingLeft: 8, borderLeft: "3px solid #bfdbfe" }}>
        {note && <p role="status" style={{ color: "#166534", margin: "4px 0" }}>{note}</p>}
        {error && (
          <div role="alert" style={{ color: "#a33" }}>
            <p>{error.summary}</p>
            <RequestErrorDetails details={error.details} />
          </div>
        )}
        {[
          { heading: "Źródła cytowane", entries: citedSources },
          { heading: "Pozostałe źródła informacji", entries: otherSources },
        ].filter((group) => group.entries.length > 0).map((group) => (
        <React.Fragment key={group.heading}>
        {citedSources.length > 0 && otherSources.length > 0 && <strong>{group.heading} ({group.entries.length})</strong>}
        <ul style={{ margin: "6px 0", paddingLeft: 18 }}>
          {group.entries.map((entry) => (
            <li key={entry.id} style={{ marginBottom: 6 }}>
              {(entry.organization_id != null && renderOrganization?.(entry.source_id,
                citedSources.length > 0 && otherSources.length > 0 ? group.heading : sourceHeading)) ||
                <strong>{entry.canonical_name}</strong>}
              <small style={{ color: "#64748b" }}>
                {" "}({sourceTypeLabel(entry.source_type)}, {sourceRoleLabel(entry.role)})
              </small>
              <ElementMenu docId={docId} element="Źródło informacji" name={entry.canonical_name}
                details={[["ID wpisu", entry.id], ["ID źródła informacji", entry.source_id], ["ID organizacji", entry.organization_id]]} />
              {(() => {
                const badge = attributionBadge(
                  entry.attribution, entry.attribution_counts, entry.attribution_method, entry.role,
                );
                return badge && (
                  <span title={badge.title} data-testid="source-attribution"
                    style={{ marginLeft: 6, padding: "0 6px", borderRadius: 3, fontSize: "0.85em",
                      background: badge.background, color: badge.color }}>
                    {badge.text}
                  </span>
                );
              })()}
              {entry.review_status === "needs_review" && (
                <span title="Źródło wykryte automatycznie; zatwierdź je albo odrzuć"
                  style={{ marginLeft: 6, padding: "0 6px", borderRadius: 3, background: "#fef3c7", fontSize: "0.85em" }}>
                  do potwierdzenia
                </span>
              )}
              {entry.evidence_excerpt && (
                <div style={{ color: "#64748b", fontSize: "0.85em" }}>„{entry.evidence_excerpt}”</div>
              )}
              {(editMode || entry.review_status === "needs_review") && (editing === entry.id ? (
                <EditForm entry={entry} busy={busy} onCancel={() => setEditing(null)}
                  onSave={(body) => void update(entry, body, `Zapisano źródło: „${body.name}”.`, "Zapis źródła")} />
              ) : (
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 2 }}>
                  {entry.review_status !== "approved" && (
                    <button type="button" disabled={busy}
                      onClick={() => void update(entry, { review_status: "approved" },
                        `Zatwierdzono źródło: „${entry.canonical_name}”.`, "Zatwierdzanie źródła")}>
                      ✓ Zatwierdź
                    </button>
                  )}
                  {entry.organization_id == null &&
                    <button type="button" disabled={busy} onClick={() => setEditing(entry.id)}>✎ Edytuj</button>}
                  <button type="button" disabled={busy}
                    title="To nie jest źródło tego dokumentu; kolejne wykrywanie nie zaproponuje go ponownie"
                    onClick={() => void update(entry, { review_status: "rejected" },
                      `Odrzucono źródło: „${entry.canonical_name}”.`, "Odrzucanie źródła")}>
                    🚫 Odrzuć
                  </button>
                </div>
              ))}
            </li>
          ))}
        </ul>
        </React.Fragment>
        ))}
      </div>}
      </>}
    </div>
  );
};

export default ChapterSourcesPanel;
