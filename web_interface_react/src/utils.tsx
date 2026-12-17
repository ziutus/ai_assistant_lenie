import React from "react";
import CollapsibleSection from "./modules/shared/components/CollapsibleSection/collapsibleSection";
import { buildObsidianNoteUrl } from "./modules/shared/utils/obsidian";
import { toOpenableSourceUrl } from "./modules/shared/utils/sourceUrl";

export interface SearchSourceSelection {
  checked: boolean;
  disabled: boolean;
  unavailableReason: string | null;
  onChange: () => void;
}

interface ListItemSearchSimilarProps {
  query: string;
  sourceSelection?: SearchSourceSelection;
  item: {
    similarity?: number | null;
    semantic_similarity?: number | null;
    text_score?: number | null;
    search_match?: "text" | "semantic" | "hybrid" | "filters_only";
    id: number | null;
    text?: string;
    text_original?: string | null;
    title?: string | null;
    document_type?: string | null;
    document_id: number;
    url: string;
    published_on?: string | null;
    ingested_at?: string | null;
    chunk_id?: number | null;
    obsidian_note_paths?: string[];
  };
}

const formatDocDate = (value?: string | null) =>
  value ? new Date(value).toLocaleDateString("pl-PL") : null;

const meaningfulTerms = (query: string) =>
  Array.from(new Set(query.trim().split(/\s+/).filter(term => term.length >= 3)))
    .sort((a, b) => b.length - a.length);

const makeSnippet = (text: string | undefined, query: string, maxLength = 460) => {
  const compact = (text || "").replace(/\s+/g, " ").trim();
  if (compact.length <= maxLength) return compact;

  const lower = compact.toLocaleLowerCase("pl");
  const positions = meaningfulTerms(query)
    .map(term => lower.indexOf(term.toLocaleLowerCase("pl")))
    .filter(position => position >= 0);
  const matchAt = positions.length ? Math.min(...positions) : 0;
  let start = Math.max(0, matchAt - Math.floor(maxLength * 0.28));
  let end = Math.min(compact.length, start + maxLength);
  if (end === compact.length) start = Math.max(0, end - maxLength);
  if (start > 0) start = compact.indexOf(" ", start) + 1;
  if (end < compact.length) end = compact.lastIndexOf(" ", end);
  return `${start > 0 ? "…" : ""}${compact.slice(start, end)}${end < compact.length ? "…" : ""}`;
};

const Highlight = ({ text, query }: { text: string; query: string }) => {
  const terms = meaningfulTerms(query);
  if (!terms.length) return <>{text}</>;
  const escaped = terms.map(term => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const regex = new RegExp(`(${escaped.join("|")})`, "giu");
  return <>{text.split(regex).map((part, index) =>
    terms.some(term => term.toLocaleLowerCase("pl") === part.toLocaleLowerCase("pl")) ? (
      <mark key={index} style={{ background: "#fef08a", color: "inherit", padding: "0 1px", borderRadius: 2 }}>{part}</mark>
    ) : <React.Fragment key={index}>{part}</React.Fragment>
  )}</>;
};

const MATCH_LABELS = {
  text: "dopasowanie tekstowe",
  semantic: "dopasowanie semantyczne",
  hybrid: "dopasowanie hybrydowe",
  filters_only: "dopasowanie filtrów",
};

export const searchMatchPercent = (similarity?: number | null) =>
  similarity != null && Number.isFinite(similarity) ? Math.round(similarity * 100) : null;

const scoreFormat = new Intl.NumberFormat("pl-PL", { style: "percent", maximumFractionDigits: 2 });
const displayScore = (score?: number | null) =>
  score != null && Number.isFinite(score) ? scoreFormat.format(score).replace(/\s/g, "") : "brak oceny";

function SearchMatchDetails({ item, query }: Pick<ListItemSearchSimilarProps, "item" | "query">) {
  const filtersOnly = item.search_match === "filters_only";
  const matchesEmbedding = item.search_match === "semantic" || item.search_match === "hybrid";
  const fragment = item.text?.trim();
  const original = item.text_original?.trim();

  return (
    <CollapsibleSection title="Dlaczego ten wynik?" style={{ margin: "12px 0 0", fontSize: ".85rem" }}>
      {filtersOnly ? (
        <p>Dokument spełnia ustawione filtry. Wyszukiwanie bez frazy nie wylicza ocen dopasowania.</p>
      ) : (
        <>
          <dl style={{ display: "grid", gridTemplateColumns: "auto 1fr", gap: "4px 12px", margin: "10px 0" }}>
            <dt>Użyta fraza</dt><dd style={{ margin: 0 }}>{query || "brak danych"}</dd>
            <dt>Wynik końcowy</dt><dd style={{ margin: 0 }}>{displayScore(item.similarity)}</dd>
            <dt>Wynik tekstowy</dt><dd style={{ margin: 0 }}>{displayScore(item.text_score)}</dd>
            <dt>Wynik semantyczny</dt><dd style={{ margin: 0 }}>{displayScore(item.semantic_similarity)}</dd>
            {matchesEmbedding && item.id != null && (
              <><dt>ID embeddingu</dt><dd style={{ margin: 0 }}>{item.id}</dd></>
            )}
          </dl>
          {fragment && (
            <div>
              <strong>{matchesEmbedding ? "Pełny tekst dopasowanego embeddingu" : "Fragment tekstu zwrócony przez wyszukiwarkę"}</strong>
              <blockquote style={{ margin: "4px 0 8px", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{fragment}</blockquote>
            </div>
          )}
          {matchesEmbedding && original && original !== fragment && (
            <div>
              <strong>Oryginalny fragment</strong>
              <blockquote style={{ margin: "4px 0 8px", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{original}</blockquote>
            </div>
          )}
        </>
      )}
    </CollapsibleSection>
  );
}

const ListItemSearchSimilar = ({ item, query, sourceSelection }: ListItemSearchSimilarProps) => {
  const notes = item.obsidian_note_paths ?? [];
  const title = item.title || `Dokument #${item.document_id}`;
  const match = item.search_match ?? "semantic";
  const score = searchMatchPercent(item.similarity);
  const strongMatch = score != null && score >= 70;
  const snippet = makeSnippet(item.text, query);

  return (
    <article style={{ border: "1px solid #e2e8f0", borderRadius: 10, padding: "16px 18px", background: "#fff", boxShadow: "0 1px 2px rgba(15,23,42,.04)" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 16 }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ display: "flex", alignItems: "flex-start", gap: 8 }}>
            {sourceSelection && (
              <input
                type="checkbox"
                aria-label={`Użyj jako źródła: ${title}`}
                title={sourceSelection.unavailableReason ?? "Użyj jako źródła"}
                checked={sourceSelection.checked}
                disabled={sourceSelection.disabled}
                onChange={sourceSelection.onChange}
                style={{ flexShrink: 0, margin: "4px 0 0", width: 16, height: 16 }}
              />
            )}
            <a href={`/read/${item.document_id}`} style={{ color: "#0f4c81", fontSize: "1.05rem", fontWeight: 700, lineHeight: 1.35, textDecoration: "none" }}>
              <Highlight text={title} query={query} />
            </a>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 7, color: "#64748b", fontSize: ".76rem" }}>
            <span style={{ background: match === "text" ? "#ecfccb" : match === "hybrid" ? "#e0f2fe" : "#f1f5f9", color: "#334155", borderRadius: 999, padding: "2px 8px" }}>
              {MATCH_LABELS[match]}
            </span>
            <span>Wynik tekstowy {displayScore(item.text_score)}</span>
            {item.document_type && <span>{item.document_type}</span>}
            {formatDocDate(item.published_on) && <span title="Data publikacji">📅 {formatDocDate(item.published_on)}</span>}
            {!item.published_on && formatDocDate(item.ingested_at) && (
              <span title="Data dodania do Lenie (brak daty publikacji)">📅 dodano {formatDocDate(item.ingested_at)}</span>
            )}
            <span>ID {item.document_id}</span>
            {item.chunk_id != null && <span>chunk #{item.chunk_id}</span>}
            {sourceSelection?.unavailableReason && <span>{sourceSelection.unavailableReason}</span>}
          </div>
        </div>
        <div title={score == null ? "Brak wyniku dopasowania" : `Wynik dopasowania: ${item.similarity}`} style={{ flexShrink: 0, borderRadius: 999, background: strongMatch ? "#dcfce7" : "#f1f5f9", color: strongMatch ? "#166534" : "#475569", padding: "5px 9px", fontWeight: 700, fontSize: ".78rem" }}>
          {score == null ? "Brak oceny" : `${score}%`}
        </div>
      </div>

      {snippet && <p style={{ margin: "13px 0", color: "#334155", lineHeight: 1.58, fontSize: ".91rem" }}><Highlight text={snippet} query={query} /></p>}

      <div style={{ display: "flex", flexWrap: "wrap", gap: 14, alignItems: "center", fontSize: ".82rem" }}>
        <a href={`/read/${item.document_id}`} style={{ fontWeight: 600 }}>📖 Czytaj</a>
        {item.chunk_id != null && <a href={`/chunks/${item.document_id}`}>🧩 Otwórz chunki</a>}
        <a href={toOpenableSourceUrl(item.url)} target="_blank" rel="noopener noreferrer">↗ Źródło</a>
        {notes.map(notePath => (
          <a key={notePath} href={buildObsidianNoteUrl(notePath)} title={`Otwórz w Obsidianie: ${notePath}`}>
            📝 {notePath.split("/").pop()?.replace(/\.md$/i, "")}
          </a>
        ))}
      </div>
      <SearchMatchDetails item={item} query={query} />
    </article>
  );
};

export default ListItemSearchSimilar;
