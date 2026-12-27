import React from "react";
import axios from "axios";
import { AuthorizationContext } from "../context/authorizationContext";
import type { SearchTraceSummary } from "../hooks/useSearch";
import { copyText } from "../utils/copyText";

export const traceRequestText = (traceId: number, comment: string) =>
  `przeanalizuj wyszukiwanie #${traceId} (ślad: GET /search/traces/${traceId})`
  + (comment.trim() ? `\nOczekiwałem: ${comment.trim()}` : "");

const seconds = (milliseconds: number) => `${(milliseconds / 1000).toFixed(1)} s`;

interface SearchTracePanelProps {
  traceId: number;
  summary?: SearchTraceSummary;
  model: string | null;
  fallbackUsed: boolean;
}

/** "What did the system do with my question" and the short id to hand to an agent. */
export function SearchTracePanel({ traceId, summary, model, fallbackUsed }: SearchTracePanelProps) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [comment, setComment] = React.useState("");
  const [status, setStatus] = React.useState("");

  const copy = async () => {
    const messages: string[] = [];
    messages.push(await copyText(traceRequestText(traceId, comment))
      ? "Skopiowano."
      : `Nie udało się skopiować. Przepisz: przeanalizuj wyszukiwanie #${traceId}.`);
    if (comment.trim()) {
      try {
        await axios.put(`${apiUrl}/search/traces/${traceId}/comment`, { comment: comment.trim() },
          { headers: { "x-api-key": `${apiKey}` } });
        messages.push("Komentarz zapisany w śladzie.");
      } catch {
        messages.push("Komentarza nie udało się zapisać w śladzie.");
      }
    }
    setStatus(messages.join(" "));
  };

  const timings = summary?.timings_ms ?? {};
  return (
    <details style={{
      margin: "12px 0", padding: "10px 14px", border: "1px solid #cbd5e1", borderRadius: 8, maxWidth: 1050,
    }}>
      <summary style={{ cursor: "pointer" }}>
        Wyszukiwanie #{traceId} — co system zrobił z moim pytaniem
      </summary>
      {summary && (
        <ul style={{ margin: "10px 0", lineHeight: 1.6 }}>
          {summary.natural_query && <li>Twoje pytanie: „{summary.natural_query}”</li>}
          <li>
            {model
              ? <>Pytanie przerabiał model {model}{fallbackUsed ? " (nieudanie, użyto dosłownej frazy)" : ""}.</>
              : <>Bez przerabiania przez model.</>}
          </li>
          {summary.kind === "clarification"
            ? <li>Nie szukano: system poprosił o doprecyzowanie.</li>
            : <li>Szukana fraza: {summary.executed_query ? `„${summary.executed_query}”` : "brak (same filtry)"}</li>}
          {summary.kind === "hybrid" && (
            <li>
              Kandydaci: {summary.lexical_count} po słowach, {summary.semantic_count} po znaczeniu
              {summary.embedding_status !== "success" && " (embedding się nie udał)"}
              {summary.embedding_model && ` · model embeddingów ${summary.embedding_model}`}
            </li>
          )}
          {timings.total != null && (
            <li>
              Czas: {seconds(timings.total)}
              {timings.interpretation != null && `, w tym interpretacja ${seconds(timings.interpretation)}`}
              {timings.embedding != null && `, embedding ${seconds(timings.embedding)}`}
            </li>
          )}
        </ul>
      )}
      <label style={{ display: "grid", gap: 4, marginBottom: 8 }}>
        Czego oczekiwałem (opcjonalnie)
        <textarea rows={2} maxLength={2000} value={comment} onChange={event => setComment(event.target.value)} />
      </label>
      <button type="button" className="button" onClick={() => void copy()}>Kopiuj dla agenta</button>
      {status && <span role="status" style={{ marginLeft: 8, fontSize: ".85rem" }}>{status}</span>}
    </details>
  );
}
