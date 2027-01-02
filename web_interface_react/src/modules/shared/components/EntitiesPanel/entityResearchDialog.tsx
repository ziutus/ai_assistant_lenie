import React from "react";
import axios from "axios";
import ChapterModelPicker, { useChapterModel } from "../ChapterModelPicker/chapterModelPicker";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { probeBackend } from "../../utils/backendProbe";
import { describeRequestError } from "../../utils/requestError";
import type { EntityItem } from "./entitiesPanel";

interface Props {
  item: EntityItem;
  kind: "person" | "place" | "organization";
  storedText?: { position: number; wholeDocument: boolean };
  docId: string | number;
  apiUrl: string;
  headers: Record<string, string>;
  onClose: () => void;
  onSaved: () => void;
}

export default function EntityResearchDialog({ item, kind, storedText, docId, apiUrl, headers, onClose, onSaved }: Props) {
  const modelState = useChapterModel(apiUrl, headers["x-api-key"], "/entity_research/model");
  React.useEffect(() => { modelState.load(); }, [modelState.load]);
  const dialogRef = React.useRef<HTMLDialogElement>(null);
  const requestRef = React.useRef<AbortController | null>(null);
  const titleId = React.useId();
  const nameHintId = React.useId();
  const needsName = kind === "person" && item.person_id == null;
  const [name, setName] = React.useState("");
  const [source, setSource] = React.useState("");
  const [proposalTokens, setProposalTokens] = React.useState<Record<string, string>>();
  const [description, setDescription] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [notice, setNotice] = React.useState("");
  const [error, setError] = React.useState<ReturnType<typeof describeRequestError> | null>(null);
  const url = `${apiUrl}/website_entities/${item.id}/research_description`;

  React.useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    return () => {
      requestRef.current?.abort();
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    };
  }, []);

  const submit = async (save: boolean) => {
    setBusy(true);
    setError(null);
    setNotice("");
    const startedAt = Date.now();
    const request = new AbortController();
    requestRef.current = request;
    const options = { headers, signal: request.signal, timeout: save ? 30000 : 120000 };
    const target = { kind, mention: item.text, person_id: item.person_id ?? null, name: name.trim(),
      ...(kind === "organization" ? { organization_id: item.organization_id } : {}) };
    try {
      if (save) {
        await axios.put(url, { ...target, description: description.trim(), ...(proposalTokens && { proposal_tokens: proposalTokens }) }, options);
        if (!request.signal.aborted) onSaved();
      } else {
        const material = storedText ? { chapter_position: storedText.position } : { source: source.trim() };
        const { data } = await axios.post(url, { ...target, ...material, ...(modelState.model ? { model: modelState.model } : {}) }, options);
        if (request.signal.aborted) return;
        setProposalTokens(data.proposal_tokens);
        if (data.description) setDescription(data.description);
        else {
          if (storedText) setDescription("");
          setNotice(storedText ? "W zapisanym tekście zabrakło informacji do przygotowania opisu."
            : "Model nie znalazł w materiale informacji o tej encji. Uzupełnij materiał lub wpisz opis ręcznie.");
        }
        if (needsName) {
          if (data.name) setName(current => current.trim() ? current : data.name);
          else if (!name.trim()) setNotice("Nie znaleziono imienia i nazwiska. Wpisz je przed zapisaniem.");
        }
      }
    } catch (failure) {
      if (request.signal.aborted) return;
      console.error("Entity research request failed", failure);
      const info = describeRequestError(failure, save ? "Nie udało się zapisać uzupełnienia" : "Nie udało się przygotować propozycji", {
        startedAt, context: { Dokument: docId, Encja: item.id ?? "" },
      });
      if (axios.isAxiosError(failure) && !failure.response) {
        info.details += `\n${(await probeBackend(apiUrl)).join("\n")}`;
      }
      if (!request.signal.aborted) setError(info);
    } finally {
      if (!request.signal.aborted) setBusy(false);
    }
  };

  return (
    <dialog ref={dialogRef} aria-labelledby={titleId}
      style={{ margin: "auto", width: "min(540px, 88vw)", maxHeight: "85vh", border: "1px solid #94a3b8", borderRadius: 8 }}
      onCancel={(event) => { event.preventDefault(); if (!busy) onClose(); }}>
      <h2 id={titleId} style={{ marginTop: 0 }}>Uzupełnij opis · {item.canonical_name ?? item.text}</h2>
      {needsName && (
        <div style={{ marginBottom: 8 }}><label style={{ display: "block" }}>Imię i nazwisko osoby
          <input value={name} maxLength={500} disabled={busy} aria-describedby={nameHintId} style={{ display: "block", width: "100%" }}
            onChange={(event) => { setName(event.target.value); setDescription(""); }} />
        </label>
          <small id={nameHintId}>Możesz zostawić puste — model spróbuje odczytać imię i nazwisko z tekstu.</small>
        </div>
      )}
      {storedText ? <p>Źródło opisu to zapisany tekst {storedText.wholeDocument ? "dokumentu" : "tego rozdziału"}.</p> : (
        <label style={{ display: "block" }}>Tekst z Google lub innego źródła
          <textarea value={source} rows={5} maxLength={12000} disabled={busy}
            style={{ display: "block", width: "100%", boxSizing: "border-box" }}
            onChange={(event) => setSource(event.target.value)} />
        </label>
      )}
      <ChapterModelPicker state={modelState} disabled={busy} ariaLabel="Model do uzupełnienia opisu"
        initiallyOpen externalText="materiał źródłowy" />
      <button type="button" disabled={busy || (!storedText && !source.trim())}
        style={{ margin: "8px 0" }} onClick={() => void submit(false)}>
        {storedText ? "Wygeneruj opis" : "Przygotuj opis z LLM"}
      </button>
      <label style={{ display: "block" }}>Tekst do dopisania w rejestrze
        <textarea value={description} rows={5} maxLength={4000} disabled={busy}
          style={{ display: "block", width: "100%", boxSizing: "border-box" }}
          onChange={(event) => setDescription(event.target.value)} />
      </label>
      {busy && <p role="status">Przetwarzanie…</p>}
      {notice && <p role="status">{notice}</p>}
      {error && <><p role="alert">{error.summary}</p><RequestErrorDetails details={error.details} /></>}
      <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
        <button type="button" disabled={busy || !description.trim() || (needsName && !name.trim())}
          onClick={() => void submit(true)}>Zapisz w rejestrze</button>
        <button type="button" disabled={busy} onClick={onClose}>Anuluj</button>
      </div>
    </dialog>
  );
}
