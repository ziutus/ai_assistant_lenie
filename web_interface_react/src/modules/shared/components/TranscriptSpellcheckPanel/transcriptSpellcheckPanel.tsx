import React from "react";
import axios from "axios";
import { AuthorizationContext } from "../../context/authorizationContext";
import { ANALYSIS_CHANGED_EVENT } from "../../utils/analysisProgress";
import { isModelUnavailable, ModelOption, modelOptionText } from "../../utils/modelDetails";
import { describeRequestError, RequestErrorInfo } from "../../utils/requestError";
import CollapsibleSection from "../CollapsibleSection/collapsibleSection";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";

type Counters = Record<string, number>;
type Usage = { tokens?: number; cost?: string | number; currency?: string } | null;
type KnownRejected = { word: string; count: number; context: string; chapter: number; memory_id: number };
type Preview = {
  suspects: { word: string; count: number; context?: string; chapter?: number; status?: "new" | "memory" | "rejected" }[];
  skipped: Counters; skipped_chapters?: Counters; to_model?: number; from_memory?: number;
};
type Proposal = {
  original: string; replacement: string; confidence: "high" | "medium" | "low"; count: number; context: string;
  chapter?: number; chapter_title?: string; source?: "model" | "memory"; trusted?: boolean;
  memory_documents?: number; memory_id?: number;
  proposal_token?: string;
};
type Result = {
  proposals: Proposal[]; suspects: number; skipped: Counters; rejected: Counters; skipped_chapters?: Counters;
  from_memory?: number; known_rejected?: KnownRejected[]; model?: string; model_calls?: number; usage: Usage;
};
type Reanalysis = {
  results: ({
    original: string; replacement: string | null; confidence?: Proposal["confidence"]; reason?: string | null;
    context?: string; changed?: boolean; rejected?: string; proposal_token?: string;
  } | null)[];
  rejected: Counters; model?: string; model_calls?: number; usage: Usage; context_chars: number;
};
// `edited`: the reviewer typed the replacement, a re-analysis must not overwrite it (it is offered as `suggestion`).
type Row = Proposal & {
  checked: boolean; applied: boolean; edited?: boolean; reason?: string | null; suggestion?: string; note?: string;
  suggestionToken?: string;
  // `fragment`: a longer stretch of the transcript to replace instead of the single word; `wordReplacement` is the
  // replacement to restore when the reviewer goes back to the word alone.
  fragment?: string; wordReplacement?: string;
};
type ModelSettings = { default_model: string | null; saved: boolean; models: ModelOption[] };
const skippedLabels: Record<string, string> = {
  capitalized: "wielkie litery", fillers: "wypełniacze", short: "krótkie", repeated: "powtarzane", over_limit: "ponad limit",
  glossary: "ze słownika kanału",
};
const chapterTypeLabels: Record<string, string> = { REKLAMA: "reklama", SZUM: "szum", ZRODLA: "źródła" };
const rejectedLabels: Record<string, string> = {
  unchanged: "bez zmiany", unknown_word: "wymyślone słowo", too_different: "zbyt różne od oryginału",
  not_words: "nie są słowami", no_proposal: "brak propozycji", missing_answer: "brak odpowiedzi", unparseable_answer: "nieczytelna odpowiedź",
  not_found: "nie ma już w tekście",
};
// Context (characters on each side of the word) of the successive re-analyses; mirrors the server's steps.
const CONTEXT_STEPS = [400, 900, 1800];
const patternOf = (row: Row) => row.fragment === undefined ? row.original : row.fragment.trim();
const isExtended = (row: Row) => patternOf(row) !== row.original;
const proposalProof = (row: Row) =>
  !row.edited && !isExtended(row) && row.proposal_token ? { proposal_token: row.proposal_token } : {};
// The text to add on one side of the fragment, taken from the context. The first and the last word of the context
// may be cut in half by the server's character window, so they are never offered.
function neighbour(context: string, fragment: string, side: "before" | "after") {
  const at = context.toLowerCase().indexOf(fragment.trim().toLowerCase());
  if (!fragment.trim() || at === -1) return null;
  if (side === "before") {
    const match = context.slice(0, at).match(/\S+\s*$/);
    return match && match.index! > 0 ? match[0] : null;
  }
  const rest = context.slice(at + fragment.trim().length);
  const match = rest.match(/^\s*[^\s]+/);
  return match && match[0].length < rest.length ? match[0] : null;
}
const total = (counts: Counters) => Object.values(counts).reduce((sum, count) => sum + count, 0);
const chapterLabel = (chapter?: number, title?: string) =>
  chapter === undefined ? "" : chapter === 0 ? "wstęp" : `rozdz. ${chapter}${title ? ` „${title}”` : ""}`;
const costText = (usage: Usage) => `${usage?.tokens ?? "?"} tokenów · koszt: ${usage?.cost ?? "nieznany"} ${usage?.currency ?? "?"}`;

// Whether the text to search for is in the shown context (the server squeezes its whitespace).
const inContext = (context: string, pattern: string) =>
  context.toLowerCase().includes(pattern.replace(/\s+/g, " ").toLowerCase());

function Context({ text, original }: { text: string; original: string }) {
  if (!original) return <>{text}</>;
  const escaped = original.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return <>{text.split(new RegExp(`(${escaped})`, "gi")).map((part, index) =>
    index % 2 ? <mark key={index}>{part}</mark> : part)}</>;
}

export default function TranscriptSpellcheckPanel({ docId, onApplied, defaultOpen = false }: { docId: string; onApplied: () => void; defaultOpen?: boolean }) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const opened = React.useRef(false);
  const running = React.useRef(false);
  const dismissed = React.useRef(new Set<string>());
  const [models, setModels] = React.useState<ModelOption[]>([]);
  const [model, setModel] = React.useState("");
  const [preview, setPreview] = React.useState<Preview>();
  const [result, setResult] = React.useState<Result>();
  const [rows, setRows] = React.useState<Row[]>([]);
  const [knownRejected, setKnownRejected] = React.useState<KnownRejected[]>([]);
  const [hideDecided, setHideDecided] = React.useState(false);
  const [level, setLevel] = React.useState(0); // how many re-analyses were done: the next one reads a larger context
  const [busy, setBusy] = React.useState(false);
  const [confirming, setConfirming] = React.useState(false);
  const [error, setError] = React.useState<RequestErrorInfo>();
  const [message, setMessage] = React.useState("");
  const config = { headers: { "x-api-key": `${apiKey}` }, timeout: 240000 };
  const endpoint = `${apiUrl}/document/${docId}/transcript_spellcheck`;
  const selected = models.find(item => item.id === model);
  const modelBlocked = !!selected && isModelUnavailable(selected);
  const checked = rows.filter(row => row.checked && !row.applied);
  // Decided: ticked or already applied (a rejected row leaves the list at once). Hiding keeps only the doubtful ones.
  const isDecided = (row: Row) => row.checked || row.applied;
  const decided = rows.filter(isDecided).length;
  const invalid = !checked.length || checked.some(row =>
    !row.replacement.trim() || !patternOf(row) || patternOf(row) === row.replacement.trim());
  // A pair the reviewer already confirmed in several documents needs no second opinion from the model.
  // An extended fragment was worded by the reviewer; the model only knows how to repair the single word.
  const reanalysable = rows.filter(row => !row.applied && !isExtended(row) && !(row.source === "memory" && row.trusted));
  const nextContext = CONTEXT_STEPS[Math.min(level, CONTEXT_STEPS.length - 1)];
  const run = async (operation: string, action: () => Promise<void>) => {
    if (running.current) return;
    running.current = true;
    setBusy(true); setError(undefined); setMessage(""); setConfirming(false);
    const startedAt = Date.now();
    try { await action(); }
    catch (cause) {
      console.error(cause);
      setError(describeRequestError(cause, operation, { startedAt, context: { Dokument: docId } }));
    } finally { running.current = false; setBusy(false); }
  };
  // The reviewer's decisions feed the per-channel memory (no model call for the same word next time). Never throws:
  // a failed save must not hide that the text was already changed.
  const remember = async (decisions: {
    original: string; decision: "accepted" | "rejected"; replacement?: string; proposal_token?: string;
  }[]) => {
    if (!decisions.length) return true;
    try {
      await axios.post(`${endpoint}/decisions`, { decisions }, config);
      window.dispatchEvent(new Event(ANALYSIS_CHANGED_EVENT));
      return true;
    } catch (cause) { console.error(cause); return false; }
  };
  const settings = (data: ModelSettings) => { setModels(data.models); setModel(data.default_model ?? ""); };
  const loadModels = () => run("Nie udało się pobrać modeli", async () => {
    const { data } = await axios.get<ModelSettings>(`${apiUrl}/transcript_spellcheck/model`, config);
    settings(data);
  });
  const saveDefault = (value: string | null) => run("Nie udało się zapisać modelu domyślnego", async () => {
    const { data } = await axios.put<ModelSettings>(`${apiUrl}/transcript_spellcheck/model`, { model: value }, config);
    settings(data);
    setMessage(value ? "Zapisano model domyślny." : "Przywrócono domyślny model serwera.");
  });
  const propose = () => run("Nie udało się zaproponować poprawek", async () => {
    const { data } = await axios.post<Result>(endpoint, model ? { model } : {}, config);
    window.dispatchEvent(new Event(ANALYSIS_CHANGED_EVENT));
    setResult(data);
    setLevel(0);
    setHideDecided(false);
    setKnownRejected(data.known_rejected ?? []);
    // One list for the whole transcript, ordered by chapter (the sort is stable, so the server order holds inside one).
    setRows(data.proposals.filter(row => !dismissed.current.has(row.original))
      .map(row => ({ ...row, checked: row.source === "memory" && row.trusted === true, applied: false }))
      .sort((a, b) => (a.chapter ?? 0) - (b.chapter ?? 0)));
  });
  const reanalyse = () => run("Nie udało się przeanalizować ponownie", async () => {
    const items = reanalysable;
    const { data } = await axios.post<Reanalysis>(`${endpoint}/reanalyze`, {
      items: items.map(row => ({ original: row.original, replacement: row.replacement || null, chapter: row.chapter ?? null })),
      context_chars: nextContext, ...(model ? { model } : {}),
    }, config);
    // The panel is locked while this runs, so `rows` cannot change under the answer; computed outside the state updater
    // so that the counter is not doubled by a re-run of the updater.
    let changed = 0;
    const next = rows.map(row => {
      const index = items.indexOf(row);
      const answer = index === -1 ? null : data.results[index];
      if (!answer) return row;
      // A longer context is useful on its own, even when the model keeps or cannot improve the proposal.
      const base = { ...row, context: answer.context ?? row.context };
      if (!answer.replacement) {
        return { ...base, note: `Model nie zmienił propozycji${answer.rejected ? ` (${rejectedLabels[answer.rejected] ?? answer.rejected})` : ""}.` };
      }
      const confidence = answer.confidence ?? row.confidence;
      if (row.edited) {
        return { ...base, confidence, reason: answer.reason, note: undefined, suggestionToken: answer.proposal_token,
          suggestion: answer.replacement.toLowerCase() === row.replacement.toLowerCase() ? undefined : answer.replacement };
      }
      if (answer.changed) changed++;
      // A changed proposal has to be read again: it loses its tick.
      return { ...base, replacement: answer.replacement, confidence, reason: answer.reason, suggestion: undefined, note: undefined,
        proposal_token: answer.proposal_token, checked: answer.changed ? false : row.checked };
    });
    setRows(next);
    setLevel(value => value + 1);
    setMessage(`Ponowna analiza (±${data.context_chars} znaków kontekstu): ${changed} z ${items.length} poprawek zmienionych · ${data.model ?? "?"} · ${data.model_calls ?? "?"} wywołań · ${costText(data.usage)}`);
  });
  const apply = () => run("Nie udało się zastosować poprawki", async () => {
    const done: Row[] = [];
    let saved = true;
    let missing = 0;
    try {
      for (const row of checked) {
        const { data } = await axios.post<{ fields?: Record<string, { changed?: boolean }> }>(
          `${apiUrl}/transcript_corrections/apply`,
          { document_id: Number(docId), dry_run: false, pattern: patternOf(row), replacement: row.replacement,
            ...proposalProof(row) }, config);
        // A hand-edited fragment may not be in the text word for word: say so instead of reporting it as applied.
        if (isExtended(row) && data?.fields && !Object.values(data.fields).some(field => field.changed)) {
          missing++;
          setRows(items => items.map(item => item === row ? { ...item, checked: false,
            note: "Nie znaleziono tego fragmentu w tekście — popraw pole „Szukaj”." } : item));
          continue;
        }
        done.push(row);
        setRows(items => items.map(item => item === row ? { ...item, checked: false, applied: true } : item));
      }
    } finally {
      if (missing && !done.length) setMessage(`Nie znaleziono w tekście: ${missing}. Nic nie zmieniono.`);
      if (done.length) {
        // A longer fragment is a one-off repair of this sentence, not a spelling to remember for the channel.
        saved = await remember(done.filter(row => !isExtended(row))
          .map(row => ({ original: row.original, decision: "accepted", replacement: row.replacement, ...proposalProof(row) })));
        setMessage(`Zastosowano ${done.length} poprawek w tekście. Encje i chunki nie zostały przebudowane — uruchom „Wykryj osoby i miejsca”, jeśli to potrzebne.${missing ? ` Nie znaleziono w tekście: ${missing}.` : ""}${saved ? "" : " Nie zapisano decyzji w pamięci kanału."}`);
        onApplied();
      }
    }
  });
  const reject = (index: number) => {
    const row = rows[index];
    dismissed.current.add(row.original);
    setConfirming(false);
    setRows(items => items.filter((_, i) => i !== index));
    // "Odrzuć" means: not a transcription error. The word is remembered for this channel and not sent to the model again.
    void remember([{ original: row.original, decision: "rejected" }]).then(saved => {
      if (!saved) setMessage(`Nie zapisano odrzucenia „${row.original}” w pamięci — słowo może wrócić przy następnym uruchomieniu.`);
    });
  };
  const restore = (item: KnownRejected) => run("Nie udało się przywrócić słowa", async () => {
    await axios.delete(`${apiUrl}/transcript_spellcheck/memory/${item.memory_id}`, config);
    dismissed.current.delete(item.word);
    setKnownRejected(items => items.filter(other => other !== item));
    setMessage(`Przywrócono „${item.word}”. Uruchom „Zaproponuj poprawki” ponownie, żeby je zobaczyć.`);
  });
  const update = (index: number, change: Partial<Row>) => {
    setConfirming(false);
    setRows(items => items.map((item, i) => i === index ? { ...item, ...change } : item));
  };
  const memoryCount = result ? result.proposals.filter(row => row.source === "memory").length : 0;
  // A page that shows only this panel opens it at once; the model list is then loaded on mount, not on the first toggle.
  React.useEffect(() => {
    if (defaultOpen && !opened.current) { opened.current = true; void loadModels(); }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return <CollapsibleSection title="Błędy transkrypcji (słownik + model)" defaultOpen={defaultOpen} onToggle={event => {
    if (event.currentTarget.open && !opened.current) { opened.current = true; void loadModels(); }
  }}>
    <fieldset disabled={busy} style={{ border: 0, padding: 0, minWidth: 0 }}>
      <p>Tekst jest czytany rozdział po rozdziale; rozdziały typu reklama, szum i źródła są pomijane. Słowa, które już oceniałeś
        w tym kanale, wracają z pamięci bez wywołania modelu.</p>
      <p><button type="button" onClick={() => run("Nie udało się znaleźć podejrzanych słów", async () => {
        const { data } = await axios.post<Preview>(endpoint, { dry_run: true }, config);
        setPreview(data);
      })}>Znajdź podejrzane słowa</button></p>
      {preview && <div>
        <p>Słownik uznał za podejrzane: {preview.suspects.length} słów. Pominięto: {total(preview.skipped)}.</p>
        {preview.skipped_chapters && total(preview.skipped_chapters) > 0 && <p>Pominięte rozdziały: {Object.entries(preview.skipped_chapters)
          .map(([type, count]) => `${chapterTypeLabels[type] ?? type}: ${count}`).join(", ")}.</p>}
        {preview.to_model !== undefined && <p>Do modelu trafi: {preview.to_model} · z pamięci: {preview.from_memory ?? 0}
          {" "}· odrzucone wcześniej: {preview.suspects.filter(item => item.status === "rejected").length}.</p>}
        <ul>{Object.entries(preview.skipped).map(([reason, count]) => <li key={reason}>{skippedLabels[reason] ?? reason}: {count}</li>)}</ul>
        {preview.suspects.length ? <ul>{preview.suspects.map(item => <li key={item.word}>{item.word} ×{item.count}{
          item.status === "memory" ? " · z pamięci" : item.status === "rejected" ? " · odrzucone wcześniej" : ""}</li>)}</ul>
          : <p>Nie znaleziono podejrzanych słów.</p>}
      </div>}
      <label>Model <select value={model} onChange={event => setModel(event.target.value)}>
        <option value="">Domyślny model serwera</option>
        {models.map(item => <option key={item.id} value={item.id} disabled={isModelUnavailable(item)}>{modelOptionText(item)}</option>)}
      </select></label>
      {selected?.external && <p role="note">Ten model wysyła tekst transkrypcji do zewnętrznego pośrednika.</p>}
      <p>
        <button type="button" disabled={!model || modelBlocked} onClick={() => saveDefault(model)}>Ustaw jako domyślny</button>{" "}
        <button type="button" onClick={() => saveDefault(null)}>Przywróć domyślny serwera</button>{" "}
        <button type="button" disabled={modelBlocked} onClick={propose}>Zaproponuj poprawki</button>
      </p>
      {result && <>
        <p>Model zaproponował {result.proposals.length - memoryCount} poprawek{memoryCount ? ` · z pamięci: ${memoryCount} (bez modelu)` : ""} · {result.model ?? "?"} · {result.model_calls ?? "?"} wywołań · {costText(result.usage)}</p>
        {result.skipped_chapters && total(result.skipped_chapters) > 0 && <p>Pominięte rozdziały: {Object.entries(result.skipped_chapters)
          .map(([type, count]) => `${chapterTypeLabels[type] ?? type}: ${count}`).join(", ")}.</p>}
        <CollapsibleSection title={`Odrzucone przez walidację (${total(result.rejected)})`}>
          <ul>{Object.entries(result.rejected).map(([reason, count]) => <li key={reason}>{rejectedLabels[reason] ?? reason}: {count}</li>)}</ul>
        </CollapsibleSection>
      </>}
      {knownRejected.length > 0 && <CollapsibleSection title={`Pominięte — odrzucone wcześniej (${knownRejected.length})`}>
        <ul>{knownRejected.map(item => <li key={item.memory_id}>{item.word} ×{item.count}{" "}
          <button type="button" aria-label={`Przywróć słowo ${item.word}`} onClick={() => restore(item)}>Przywróć</button></li>)}</ul>
      </CollapsibleSection>}
      {rows.length > 0 && <>
        <button type="button" onClick={() => { setConfirming(false); setRows(items => items.map(item => item.applied ? item : { ...item, checked: true })); }}>Zaznacz wszystkie</button>{" "}
        <button type="button" onClick={() => { setConfirming(false); setRows(items => items.map(item => ({ ...item, checked: false }))); }}>Odznacz wszystkie</button>{" "}
        <button type="button" aria-pressed={hideDecided} disabled={!hideDecided && !decided}
          title="Zdecydowane to zaznaczone i zastosowane; na liście zostają tylko te do rozstrzygnięcia"
          onClick={() => setHideDecided(value => !value)}>
          {hideDecided ? "Pokaż zdecydowane" : "Ukryj zdecydowane"} ({decided})</button>{" "}
        <button type="button" disabled={modelBlocked || !reanalysable.length} onClick={reanalyse}
          title="Model czyta dłuższy fragment wokół każdej nieodrzuconej poprawki i podaje, co mówca miał na myśli">
          Przeanalizuj ponownie z większym kontekstem (±{nextContext} znaków)</button>
        {hideDecided && decided === rows.length && <p>Wszystkie pozycje są zdecydowane.</p>}
        {/* filtered inside map: `index` must stay the position in `rows` */}
        {rows.map((row, index) => hideDecided && isDecided(row) ? null : <div key={row.original} style={{ marginTop: 10 }}>
          {row.applied ? <span>✓ zastosowano </span> : <input type="checkbox" aria-label={`Zastosuj poprawkę dla ${row.original}`}
            checked={row.checked} onChange={event => update(index, { checked: event.target.checked })} />}
          {row.fragment === undefined ? <>
            <span>{row.original} → </span>
            <input aria-label={`Poprawka dla ${row.original}`} value={row.replacement} disabled={row.applied}
              onChange={event => update(index, { replacement: event.target.value, edited: true })} />
          </> : <span>{row.original} (dłuższy fragment)</span>}
          <span> ×{row.count} · pewność: {({ high: "wysoka", medium: "średnia", low: "niska" })[row.confidence]}
            {row.chapter !== undefined && <> · {chapterLabel(row.chapter, row.chapter_title)}</>}
            {row.source === "memory" && <> · z pamięci{row.memory_documents ? ` (${row.memory_documents} dok.)` : ""}{row.trusted ? ", sprawdzone" : ""}</>} </span>
          <button type="button" aria-label={`Odrzuć poprawkę dla ${row.original}`} disabled={row.applied}
            title="To nie jest błąd transkrypcji: słowo zostanie zapamiętane i nie będzie ponownie proponowane dla tego kanału"
            onClick={() => reject(index)}>Odrzuć</button>
          {!row.applied && row.fragment === undefined && <>{" "}
            <button type="button" aria-label={`Rozszerz fragment dla ${row.original}`}
              title="Popraw więcej niż jedno słowo, np. razem z poprzednim"
              onClick={() => update(index, { fragment: row.original, wordReplacement: row.replacement })}>Rozszerz fragment</button></>}
          {row.fragment !== undefined && <p>
            <label>Szukaj: <input aria-label={`Fragment w tekście dla ${row.original}`} value={row.fragment}
              size={Math.max(20, row.fragment.length + 2)} maxLength={200} disabled={row.applied}
              onChange={event => update(index, { fragment: event.target.value, note: undefined })} /></label>{" "}
            <label>Zamień na: <input aria-label={`Poprawka dla ${row.original}`} value={row.replacement}
              size={Math.max(20, row.replacement.length + 2)} maxLength={200} disabled={row.applied}
              onChange={event => update(index, { replacement: event.target.value, edited: true })} /></label>
            {!row.applied && !!patternOf(row) && !inContext(row.context, patternOf(row)) && <><br />
              <span role="alert">Tekstu z „Szukaj” nie ma w zdaniu poniżej. Zostaw tam stary tekst, a nowy wpisz w „Zamień na”.</span></>}
            <br />
            {!row.applied && <>{(["before", "after"] as const).map(side => {
              const added = neighbour(row.context, row.fragment!, side);
              const label = side === "before" ? "słowo przed" : "słowo po";
              return <React.Fragment key={side}><button type="button" disabled={!added}
                aria-label={`Dodaj ${label} dla ${row.original}`}
                onClick={() => update(index, { edited: true,
                  fragment: side === "before" ? added + row.fragment!.trim() : row.fragment!.trim() + added,
                  replacement: side === "before" ? added + row.replacement : row.replacement + added })}>+ {label}</button>{" "}</React.Fragment>;
            })}
              <button type="button" aria-label={`Tylko jedno słowo dla ${row.original}`}
                onClick={() => update(index, { fragment: undefined, replacement: row.wordReplacement ?? row.replacement,
                  wordReplacement: undefined, edited: false, note: undefined })}>Tylko jedno słowo</button>
              <br />Zmiana dotyczy tylko tego dokumentu, bez zapisu w pamięci kanału.</>}
          </p>}
          {row.reason && <p>Co mówca miał na myśli: {row.reason}</p>}
          {row.suggestion && <p>Model proponuje po ponownej analizie: „{row.suggestion}”{" "}
            <button type="button" aria-label={`Użyj propozycji modelu dla ${row.original}`}
              onClick={() => update(index, { replacement: row.suggestion!, proposal_token: row.suggestionToken,
                suggestion: undefined, suggestionToken: undefined, edited: false })}>Użyj</button></p>}
          {row.note && <p>{row.note}</p>}
          <p style={row.context.length > 700 ? { maxHeight: "14em", overflow: "auto" } : undefined}><Context text={row.context} original={patternOf(row)} /></p>
        </div>)}
        <button type="button" disabled={invalid} onClick={() => setConfirming(true)}>Zastosuj zaznaczone ({checked.length})</button>
        {confirming && <div>
          <p>Zmienię tekst dokumentu: {checked.length} poprawek. Tego nie cofnie się jednym kliknięciem.</p>
          <button type="button" disabled={invalid} onClick={apply}>Potwierdź</button>{" "}
          <button type="button" onClick={() => setConfirming(false)}>Anuluj</button>
        </div>}
      </>}
      {error && <div role="alert"><p>{error.summary}</p><RequestErrorDetails details={error.details} /></div>}
    </fieldset>
    {busy && <p role="status">Przetwarzam…</p>}
    {message && <p role="status">{message}</p>}
  </CollapsibleSection>;
}
