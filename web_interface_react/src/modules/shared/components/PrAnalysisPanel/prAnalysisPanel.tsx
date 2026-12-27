import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import ChapterModelPicker, { useChapterModel } from "../ChapterModelPicker/chapterModelPicker";
import CollapsibleSection from "../CollapsibleSection/collapsibleSection";
import { NewTabMark } from "../NewTabMark";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { isModelUnavailable, type ModelOption } from "../../utils/modelDetails";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";

const description = "Drogi model do zadań specjalnych. Nie jest uruchamiany przez „Uruchom wszystkie analizy”.";
const techniqueLabels: Record<string, string> = {
  no_denial: "Brak zaprzeczenia",
  reframing: "Zmiana ramy",
  refusal_to_answer: "Odmowa odpowiedzi",
  memory_gap: "Zasłanianie się niepamięcią",
  anonymous_attribution: "Powołanie się na anonimowe źródło",
  agentless_wording: "Sformułowanie bez sprawcy",
};
const replyLabels: Record<string, string> = {
  denies: "Zaprzecza drugiej wersji",
  confirms: "Potwierdza drugą wersję",
  does_not_address: "Nie odnosi się do drugiej wersji",
};
const referenceLabels: Record<string, string> = {
  published_on: "data publikacji",
  ingested_at: "data dodania dokumentu",
  created_at: "data utworzenia dokumentu",
  today: "data analizy",
};

interface Version {
  actor: string;
  told_by?: string;
  speaker_interest?: string | null;
  response_to_other?: string;
  quote: string;
}

type SignalStatus = "proposed" | "confirmed" | "rejected";
type Signal = { id: number; analysis_id: number; quote: string; status: SignalStatus } & (
  | { kind: "version_conflict"; details: { act: string; versions: Version[] } }
  | { kind: "technique"; code: string; details: { who: string; explanation: string } }
  | { kind: "absent_actor"; details: {
    person: string; qid: string; description: string; died: string; reference_date: string;
    told_by?: string; speaker_interest?: string | null;
  } }
);

interface Cost {
  amount: string | null;
  currency: string | null;
  status: string;
  prompt_tokens: number | null;
  completion_tokens: number | null;
}

function costText(cost: Cost | null | undefined): string {
  if (!cost || cost.amount === null) return "Koszt: nieznany";
  const estimated = cost.status === "estimated" ? " (szacunek)" : "";
  const tokens = cost.prompt_tokens === null ? ""
    : ` · tokeny: ${cost.prompt_tokens} wejściowych, ${cost.completion_tokens ?? 0} wyjściowych`;
  return `Koszt: ${Number(cost.amount).toFixed(4)} ${cost.currency ?? ""}${estimated}${tokens}`;
}

interface InputSize {
  words: number;
  characters: number;
  sent_words: number;
  sent_characters: number;
  estimated_input_tokens: number;
  max_output_tokens: number;
}

function RequestSize({ size, model }: { size: InputSize; model: ModelOption | undefined }) {
  const number = (value: number) => value.toLocaleString("pl-PL");
  const maxOutput = Math.min(size.max_output_tokens, model?.max_output_tokens ?? size.max_output_tokens);
  const { input_price_per_million: inputPrice, output_price_per_million: outputPrice, currency } = model ?? {};
  const inputCost = inputPrice != null ? size.estimated_input_tokens * Number(inputPrice) / 1_000_000 : null;
  const maxCost = inputCost != null && outputPrice != null ? inputCost + maxOutput * Number(outputPrice) / 1_000_000 : null;
  return (
    <div style={{ margin: "4px 0 8px", fontSize: "0.9em" }}>
      <div>Tekst: {number(size.words)} słów, {number(size.characters)} znaków
        {size.sent_characters < size.characters &&
          <> · wysyłane: {number(size.sent_words)} słów, {number(size.sent_characters)} znaków</>}</div>
      <div>Tokeny wejściowe: ok. {number(size.estimated_input_tokens)} (z instrukcją) · limit odpowiedzi: {number(maxOutput)} tokenów</div>
      {inputCost != null && maxCost != null
        ? <div>Szacowany koszt: wejście ok. {inputCost.toFixed(4)} {currency}, najwyżej ok. {maxCost.toFixed(4)} {currency} z pełną odpowiedzią</div>
        : <div>Szacowany koszt: brak ceny modelu</div>}
    </div>
  );
}

interface Result {
  input?: InputSize | null;
  latest_analysis: { id: number; model: string; created_at: string; reference_date: string;
    reference_date_source: string; truncated: boolean; prompt_version: string; cost?: Cost | null } | null;
  signals: Signal[];
}

function SignalContent({ signal }: { signal: Signal }) {
  switch (signal.kind) {
    case "version_conflict":
      return <>
        <strong>Sprzeczne wersje: {signal.details.act}</strong>
        <ol>{signal.details.versions.map((version, index) => <li key={index}>
          <div><strong>{version.actor}</strong>{version.told_by && <> — wersję podaje {version.told_by}</>}</div>
          {version.speaker_interest && <div>Czyjego interesu broni: {version.speaker_interest}</div>}
          {version.response_to_other && <small>{replyLabels[version.response_to_other]}</small>}
          <blockquote>{version.quote}</blockquote>
        </li>)}</ol>
      </>;
    case "technique":
      return <>
        <strong>{techniqueLabels[signal.code] ?? "Technika komunikacyjna"}</strong>
        {signal.details.who && <div>Kto jej używa: {signal.details.who}</div>}
        <p>{signal.details.explanation}</p>
        <blockquote>{signal.quote}</blockquote>
      </>;
    case "absent_actor": {
      const { person, qid, description, died, reference_date, told_by, speaker_interest } = signal.details;
      return <div style={{ background: "#fff7ed", color: "#7c2d12", borderLeft: "4px solid #f59e0b", padding: 8 }}>
        <strong>⚠ Możliwa niezgodność dat — sprawdź tożsamość osoby</strong>
        <div>{person}{description && <> — {description}</>}</div>
        <div>Data śmierci: {died} · Data odniesienia: {reference_date}</div>
        {told_by && <div>Wersję podaje: {told_by}</div>}
        {speaker_interest && <div>Czyjego interesu broni: {speaker_interest}</div>}
        {/^Q[1-9]\d*$/.test(qid) && (
          <a href={`https://www.wikidata.org/wiki/${qid}`} target="_blank" rel="noreferrer">
            Sprawdź dopasowanie w Wikidanych ({qid})
          </a>
        )}
        <blockquote>{signal.quote}</blockquote>
      </div>;
    }
  }
}

interface Props {
  apiUrl: string;
  apiKey: string | null | undefined;
  docId: string | undefined;
  enabled: boolean;
  disabled?: boolean;
  /** The button belongs to the document's action row, the model choice under it, the results to the right column. */
  children: (action: React.ReactNode, picker: React.ReactNode, results: React.ReactNode) => React.ReactNode;
}

export default function PrAnalysisPanel({ apiUrl, apiKey, docId, enabled, disabled, children }: Props) {
  const modelState = useChapterModel(apiUrl, apiKey ?? undefined, "/pr_analysis/model");
  const { load } = modelState;
  const headers = React.useMemo(() => ({ "x-api-key": apiKey ?? "" }), [apiKey]);
  const url = `${apiUrl}/document/${docId}/pr_analysis`;
  const [result, setResult] = React.useState<Result | null>(null);
  const [size, setSize] = React.useState<InputSize | null>(null);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [loaded, setLoaded] = React.useState(false);
  const [showRejected, setShowRejected] = React.useState(false);
  const [choosing, setChoosing] = React.useState(false);
  const [open, setOpen] = React.useState(false);
  const descriptionId = React.useId();

  React.useEffect(() => {
    if (!enabled) return;
    let active = true;
    const startedAt = Date.now();
    setLoaded(false);
    setError(null);
    axios.get<Result>(url, { headers })
      .then(({ data }) => { if (active) { setResult(data); setSize(data.input ?? null); } })
      .catch((cause) => {
        if (active) setError(describeRequestError(cause, "Pobieranie analizy działań PR", { startedAt }));
      })
      .finally(() => { if (active) setLoaded(true); });
    return () => { active = false; };
  }, [enabled, headers, url]);

  const selected = modelState.models.find((model) => model.id === modelState.model && !isModelUnavailable(model));
  const run = async () => {
    if (!selected) return;
    setChoosing(false);
    setBusy(true);
    setError(null);
    const startedAt = Date.now();
    try {
      const { data } = await axios.post<Result>(url, { model: selected.id }, { headers });
      setResult(data);
      setOpen(true);
    } catch (cause) {
      setError(describeRequestError(cause, "Analiza działań PR", { startedAt }));
    } finally {
      setBusy(false);
    }
  };

  const review = async (id: number, status: SignalStatus) => {
    setBusy(true);
    setError(null);
    const startedAt = Date.now();
    try {
      const { data } = await axios.patch<{ signal: Signal }>(`${apiUrl}/pr_signals/${id}`, { status }, { headers });
      setResult((current) => current && {
        ...current, signals: current.signals.map((signal) => signal.id === id ? data.signal : signal),
      });
    } catch (cause) {
      setError(describeRequestError(cause, "Zapis decyzji o sygnale", { startedAt }));
    } finally {
      setBusy(false);
    }
  };

  const latest = result?.latest_analysis;
  const signals = result?.signals ?? [];
  const rejectedCount = signals.filter(({ status }) => status === "rejected").length;
  // The editor opens on the given version and with this document ready for the preview.
  const promptPath = (version?: string) => `/prompt-templates?variant=pr_analysis&document=${docId}`
    + (version ? `&version=${encodeURIComponent(version)}` : "");
  const results = (latest || error || busy) && (
    <section aria-label="Wyniki analizy działań PR">
      {busy && <p role="status">Trwa operacja analizy działań PR…</p>}
      {error && <div role="alert">{error.summary}<RequestErrorDetails details={error.details} /></div>}
      {latest && <CollapsibleSection open={open} onToggle={(event) => setOpen(event.currentTarget.open)}
        title={`Analiza działań PR (${signals.length - rejectedCount})`} style={{ marginTop: 12, marginBottom: 0 }}>
        <p>
          {new Date(latest.created_at).toLocaleString("pl-PL")} · {latest.model}
          {latest.prompt_version && <> · <Link to={promptPath(latest.prompt_version)} target="_blank" rel="noreferrer">
            Prompt: {latest.prompt_version}<NewTabMark to={promptPath(latest.prompt_version)} />
          </Link></>}
          <br />Data odniesienia: {latest.reference_date} ({referenceLabels[latest.reference_date_source]})
          <br />{costText(latest.cost)}
        </p>
        {latest.truncated && <p>Tekst skrócono do 30 000 znaków.</p>}
        <p>To sygnały do sprawdzenia, a nie werdykt.</p>
        {!signals.some((signal) => signal.analysis_id === latest.id) &&
          <p>W najnowszej analizie nic nie znaleziono do ponownej oceny.</p>}
        {rejectedCount > 0 && <label>
          <input type="checkbox" checked={showRejected} onChange={(event) => setShowRejected(event.target.checked)} />
          Pokaż odrzucone ({rejectedCount})
        </label>}
        <ul>{signals.filter(({ status }) => showRejected || status !== "rejected").map((signal) => (
          <li key={signal.id}>
            <SignalContent signal={signal} />
            {signal.status === "confirmed" && <span>Potwierdzony </span>}
            {signal.status === "rejected" && <span>Odrzucony </span>}
            {signal.status !== "confirmed" &&
              <button type="button" disabled={busy} onClick={() => void review(signal.id, "confirmed")}>
                Potwierdź
              </button>}
            {signal.status !== "rejected" &&
              <button type="button" disabled={busy} onClick={() => void review(signal.id, "rejected")}>Odrzuć</button>}
          </li>
        ))}</ul>
      </CollapsibleSection>}
    </section>
  );
  if (!enabled) return <>{children(null, null, null)}</>;
  const action = (
    <button type="button" title={description} aria-describedby={descriptionId} aria-expanded={choosing}
      disabled={disabled || busy || !loaded}
      onClick={() => { load(); setChoosing((current) => !current); }}
      style={{
        background: "#c2410c", color: "#fff", border: "1px solid #9a3412", borderRadius: 4, padding: "4px 10px",
        fontWeight: 600, cursor: "pointer", opacity: disabled || busy || !loaded ? 0.6 : 1,
      }}>
      {busy && !choosing ? "⏳ Analiza działań PR…" : "💰 Analiza działań PR"}
    </button>
  );
  const picker = (
    <>
      <span id={descriptionId} hidden>{description}</span>
      {choosing && (
        <div style={{ marginTop: 6, padding: 8, border: "1px solid #fdba74", borderRadius: 6, background: "#fff7ed" }}>
          <small>{description}</small>
          <ChapterModelPicker state={modelState} ariaLabel="Model do analizy działań PR" initiallyOpen
            disabled={busy} externalText="tekst dokumentu" />
          <div style={{ margin: "4px 0 8px" }}>
            <Link to={promptPath()} target="_blank" rel="noreferrer">
              Podgląd i edycja promptu<NewTabMark to={promptPath()} />
            </Link>
          </div>
          {!modelState.loading && !modelState.error && !selected && <div>Brak dostępnego modelu.</div>}
          {size && <RequestSize size={size} model={selected} />}
          <button type="button" disabled={disabled || busy || !selected || modelState.loading} onClick={() => void run()}>
            Uruchom płatną analizę
          </button>{" "}
          <button type="button" onClick={() => setChoosing(false)}>Anuluj</button>
        </div>
      )}
    </>
  );
  return <>{children(action, picker, results)}</>;
}
