import React from "react";
import axios from "axios";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { copyText } from "../../utils/copyText";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";

export interface ReviewedEvent {
  id: number;
  date_text: string;
  date_precision?: string;
  event_date: string | null;
  event_date_end: string | null;
  description: string;
  anchor_quote: string | null;
  context?: string;
  review_requested?: boolean;
  review_comment?: string | null;
}

interface Props {
  apiUrl: string;
  headers: Record<string, string>;
  docId: string | number;
  position: number;
  documentInfo: { title?: string; published_on?: string | null };
  event: ReviewedEvent;
  onChange: (requested: boolean, comment: string | null) => void;
}

/** Plain text to paste into a coding session: which entry, where, what it says and what is wrong. */
export function eventContext({ docId, position, documentInfo, event }: Omit<Props, "apiUrl" | "headers" | "onChange">) {
  return [
    `Lenie — wydarzenie #${event.id} (document_events.id)`,
    `Dokument: ${docId}${documentInfo.title ? ` — ${documentInfo.title}` : ""}`,
    `Strona: ${window.location.origin}/ner/${docId}/${position}`,
    `Rozdział: ${position}`,
    `Data publikacji: ${documentInfo.published_on ?? "nieznana"}`,
    `Data w tekście: ${event.date_text}`,
    `Zapisana data: ${event.event_date ?? "brak"}${event.event_date_end ? ` – ${event.event_date_end}` : ""}`
      + ` (precyzja: ${event.date_precision ?? "?"})`,
    `Opis: ${event.description}`,
    `Cytat: ${event.anchor_quote ?? "brak"}`,
    ...(event.context ? [`Kontekst: ${event.context}`] : []),
    ...(event.review_comment ? [`Uwaga czytelnika: ${event.review_comment}`] : []),
    `Analiza: /lenie-event-fix ${event.id}`,
  ].join("\n");
}

/** "Wymaga poprawki LLM" (mark for a later fix, with an optional note) and a copy of the entry's context. */
const EventReviewControls = (props: Props) => {
  const { apiUrl, headers, event, onChange } = props;
  const [editing, setEditing] = React.useState(false);
  const [comment, setComment] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [copied, setCopied] = React.useState<boolean | null>(null);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);

  const save = async (requested: boolean) => {
    setBusy(true);
    setError(null);
    const startedAt = Date.now();
    try {
      const { data } = await axios.post(`${apiUrl}/document_events/${event.id}/review`,
        { requested, ...(requested ? { comment } : {}) }, { headers });
      setEditing(false);
      onChange(requested, data?.review_comment ?? null);
    } catch (err) {
      setError(describeRequestError(err, "Oznaczanie wydarzenia do poprawki", {
        startedAt, context: { wpis: event.id },
      }));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ margin: "2px 0" }}>
      {event.review_requested && (
        <div style={{ color: "#92400e", fontSize: "0.85em" }}>
          🛠️ Oznaczone do poprawki{event.review_comment ? `: ${event.review_comment}` : ""}
        </div>
      )}
      {event.review_requested ? (
        <button type="button" disabled={busy} onClick={() => void save(false)}>Cofnij oznaczenie</button>
      ) : !editing && (
        <button type="button" onClick={() => setEditing(true)}
          title="Oznacza źle przeanalizowane wydarzenie do poprawki w sesji z LLM (skill /lenie-event-fix)">
          🛠️ Wymaga poprawki LLM
        </button>
      )}{" "}
      <button type="button" onClick={async () => setCopied(await copyText(eventContext(props)))}>
        📋 Kopiuj ID i kontekst
      </button>
      {copied === true && <small style={{ marginLeft: 6 }}>Skopiowano.</small>}
      {copied === false && <small style={{ marginLeft: 6, color: "#a33" }}>Nie udało się skopiować.</small>}
      {editing && !event.review_requested && (
        <div style={{ margin: "4px 0" }}>
          <label style={{ display: "block" }}>
            Co jest źle (opcjonalnie)
            <textarea value={comment} maxLength={2000} rows={2} style={{ width: "100%" }}
              onChange={(e) => setComment(e.target.value)} />
          </label>
          <button type="button" disabled={busy} onClick={() => void save(true)}>
            {busy ? "⏳ Zapisuję…" : "Oznacz do poprawki"}
          </button>{" "}
          <button type="button" disabled={busy} onClick={() => setEditing(false)}>Anuluj</button>
        </div>
      )}
      {error && (
        <div role="alert" style={{ color: "#a33" }}>
          <p>{error.summary}</p>
          <RequestErrorDetails details={error.details} />
        </div>
      )}
    </div>
  );
};

export default EventReviewControls;
