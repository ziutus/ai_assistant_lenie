import React from "react";
import axios from "axios";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";

interface Props {
  apiUrl: string;
  apiKey: string;
  docId: string;
  position: number;
  /** The stored title, without the "#N" prefix. */
  title: string;
  /** What is shown while the title is not being edited. */
  label: string;
  disabled: boolean;
  /** Called after the title was saved; `chapterListUpdated` is false when "Chapter list" kept the old title. */
  onSaved: (chapterListUpdated: boolean) => void;
}

/** A chapter heading with a button that swaps it for a field holding the whole title. */
export default function ChapterTitleEditor({ apiUrl, apiKey, docId, position, title, label, disabled, onSaved }: Props) {
  const [draft, setDraft] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const input = React.useRef<HTMLInputElement>(null);
  const close = () => { setDraft(null); setError(null); };

  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    const next = (draft ?? "").trim();
    if (!next || busy || disabled) return;
    if (next === title) { close(); return; }
    setBusy(true);
    setError(null);
    const startedAt = Date.now();
    try {
      const response = await axios.post<{ chapter_list_updated?: boolean }>(
        `${apiUrl}/document/${docId}/rename_chapter`, { position, title: next }, { headers: { "x-api-key": apiKey } },
      );
      close();
      onSaved(response.data.chapter_list_updated !== false);
    } catch (failure) {
      setError(describeRequestError(failure, `Zmiana tytułu rozdziału ${position}`, {
        startedAt, context: { dokument: docId, rozdział: position },
      }));
    } finally {
      setBusy(false);
    }
  };

  if (draft === null) {
    return (
      <>
        <strong>{label}</strong>
        <button type="button" disabled={disabled} aria-label={`Zmień tytuł rozdziału ${position}`}
          onClick={() => setDraft(title)} style={{ fontSize: "0.8em" }}>✎ Zmień tytuł</button>
      </>
    );
  }
  return (
    <form onSubmit={save} style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center", flexBasis: "100%" }}
      onKeyDown={(event) => { if (event.key === "Escape" && !busy) { event.preventDefault(); close(); } }}>
      <strong>#{position}</strong>
      <input ref={input} autoFocus maxLength={200} value={draft} disabled={busy} aria-label={`Tytuł rozdziału ${position}`}
        onChange={(event) => setDraft(event.target.value)} style={{ flex: "1 1 320px", minWidth: 0, padding: "3px 8px" }} />
      <button type="button" disabled={busy || !draft} onClick={() => { setDraft(""); input.current?.focus(); }}>Wyczyść</button>
      <button type="submit" disabled={busy || disabled || !draft.trim()}>{busy ? "Zapisuję…" : "Zapisz"}</button>
      <button type="button" disabled={busy} onClick={close}>Anuluj</button>
      {error && (
        <div role="alert" style={{ color: "#a33", flexBasis: "100%" }}>
          <p>{error.summary}</p>
          <RequestErrorDetails details={error.details} />
        </div>
      )}
    </form>
  );
}
