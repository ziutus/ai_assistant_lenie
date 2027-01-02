import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import ChapterModelPicker, { useChapterModel } from "../ChapterModelPicker/chapterModelPicker";
import CollapsibleSection from "../CollapsibleSection/collapsibleSection";
import { useElementMenu } from "../ElementMenu/elementMenu";
import { NewTabMark } from "../NewTabMark";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { DEBUG_DATA_LABEL } from "../../utils/debugData";
import { isModelUnavailable, type ModelOption } from "../../utils/modelDetails";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";

const TITLE = "Analiza technik perswazji";
const description = "Płatny model do zadań specjalnych. Nie jest uruchamiany przez „Uruchom wszystkie analizy”.";
const techniqueLabels: Record<string, string> = {
  authority: "Powołanie na autorytet",
  converted_skeptic: "Nawrócony sceptyk",
  bandwagon: "Wszyscy tak uważają",
  false_dilemma: "Fałszywy dylemat",
  fear: "Granie na strachu",
  ad_hominem: "Atak na osobę",
  straw_man: "Chochoł (przeinaczone stanowisko)",
};
const supportLabels: Record<string, string> = {
  argument_in_text: "Tekst podaje argument",
  no_argument: "Tekst nie podaje argumentu",
  unverified: "Nie udało się potwierdzić argumentu w tekście",
};

type SignalStatus = "proposed" | "confirmed" | "rejected" | "borderline";
interface Signal {
  id: number;
  analysis_id: number;
  code: string;
  quote: string;
  signal_phrase: string | null;
  status: SignalStatus;
  details: { who: string; thesis: string; explanation: string; support: string; support_quote: string | null; doubt?: string | null };
}

interface InputSize {
  words: number;
  characters: number;
  fragments: number;
  estimated_input_tokens: number;
  max_output_tokens: number;
}

interface Cost { amount: string | null; currency: string | null; status: string }

interface Result {
  input?: InputSize | null;
  latest_analysis: { id: number; model: string; created_at: string; prompt_version: string; fragments: number;
    rejected_count: number; cost?: Cost | null } | null;
  signals: Signal[];
}

const number = (value: number) => value.toLocaleString("pl-PL");

function RequestSize({ size, model }: { size: InputSize; model: ModelOption | undefined }) {
  // The answer limit applies to every fragment separately.
  const perFragment = size.max_output_tokens / size.fragments;
  const maxOutput = Math.min(perFragment, model?.max_output_tokens ?? perFragment) * size.fragments;
  const { input_price_per_million: inputPrice, output_price_per_million: outputPrice, currency } = model ?? {};
  const inputCost = inputPrice != null ? size.estimated_input_tokens * Number(inputPrice) / 1_000_000 : null;
  const maxCost = inputCost != null && outputPrice != null ? inputCost + maxOutput * Number(outputPrice) / 1_000_000 : null;
  return (
    <div style={{ margin: "4px 0 8px", fontSize: "0.9em" }}>
      <div>Tekst: {number(size.words)} słów, {number(size.characters)} znaków · wysyłany w całości
        {size.fragments > 1 && <>, we fragmentach: {size.fragments}</>}</div>
      <div>Tokeny wejściowe: ok. {number(size.estimated_input_tokens)} (z instrukcją) · limit odpowiedzi: {number(maxOutput)} tokenów</div>
      {inputCost != null && maxCost != null
        ? <div>Szacowany koszt: wejście ok. {inputCost.toFixed(4)} {currency}, najwyżej ok. {maxCost.toFixed(4)} {currency} z pełną odpowiedzią</div>
        : <div>Szacowany koszt: brak ceny modelu</div>}
    </div>
  );
}

interface Props {
  apiUrl: string;
  apiKey: string | null | undefined;
  docId: string | undefined;
  enabled: boolean;
  disabled?: boolean;
  /** Marks the quoted passage in the article; `openMenu` is the finding's menu for a click on that passage. */
  onShowQuote: (quote: string, openMenu: (event: React.MouseEvent) => void) => void;
  children: (action: React.ReactNode, picker: React.ReactNode, results: React.ReactNode) => React.ReactNode;
}

export default function PersuasionPanel({ apiUrl, apiKey, docId, enabled, disabled, onShowQuote, children }: Props) {
  const modelState = useChapterModel(apiUrl, apiKey ?? undefined, "/persuasion_analysis/model");
  const { load } = modelState;
  const headers = React.useMemo(() => ({ "x-api-key": apiKey ?? "" }), [apiKey]);
  const url = `${apiUrl}/document/${docId}/persuasion_analysis`;
  const [result, setResult] = React.useState<Result | null>(null);
  const [size, setSize] = React.useState<InputSize | null>(null);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [loaded, setLoaded] = React.useState(false);
  const [showRejected, setShowRejected] = React.useState(false);
  const [choosing, setChoosing] = React.useState(false);
  const [open, setOpen] = React.useState(false);
  const descriptionId = React.useId();
  const elementMenu = useElementMenu(docId);
  // The menu can be opened from the article later, so it reads the finding's current status.
  const signalsRef = React.useRef<Signal[]>([]);
  signalsRef.current = result?.signals ?? [];

  React.useEffect(() => {
    if (!enabled) return;
    let active = true;
    const startedAt = Date.now();
    setLoaded(false);
    setError(null);
    axios.get<Result>(url, { headers })
      .then(({ data }) => { if (active) { setResult(data); setSize(data.input ?? null); } })
      .catch((cause) => { if (active) setError(describeRequestError(cause, `Pobieranie: ${TITLE}`, { startedAt })); })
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
      setError(describeRequestError(cause, TITLE, { startedAt }));
    } finally {
      setBusy(false);
    }
  };

  const review = async (id: number, status: SignalStatus) => {
    setError(null);
    const startedAt = Date.now();
    try {
      const { data } = await axios.patch<{ signal: Signal }>(`${apiUrl}/persuasion_signals/${id}`, { status }, { headers });
      setResult((current) => current && {
        ...current, signals: current.signals.map((signal) => signal.id === id ? data.signal : signal),
      });
    } catch (cause) {
      setError(describeRequestError(cause, "Zapis decyzji o sygnale", { startedAt }));
    }
  };

  const openMenu = (event: React.MouseEvent, id: number) => {
    const signal = signalsRef.current.find((item) => item.id === id);
    if (!signal) return;
    const label = techniqueLabels[signal.code] ?? signal.code;
    const data = { element: "Technika perswazji", name: label, details: [
      ["ID sygnału", signal.id], ["ID analizy", signal.analysis_id], ["Status", signal.status],
      ["Cytat", signal.quote], ["Zwrot sygnałowy", signal.signal_phrase], ["Kto", signal.details.who],
      ["Teza", signal.details.thesis], ["Argument", supportLabels[signal.details.support]],
      ["Wątpliwość", signal.details.doubt ?? null],
    ] as [string, string | number | null][] };
    elementMenu.open(event, data, event.currentTarget, [
      { label: "Pokaż w tekście", onSelect: () => onShowQuote(signal.quote, (click) => openMenu(click, id)) },
      { label: "Potwierdź", disabled: signal.status === "confirmed", onSelect: () => void review(id, "confirmed") },
      { label: "Odrzuć", disabled: signal.status === "rejected", onSelect: () => void review(id, "rejected") },
      { label: DEBUG_DATA_LABEL, onSelect: () => elementMenu.showDebug(data) },
    ]);
  };

  const latest = result?.latest_analysis;
  const signals = result?.signals ?? [];
  const rejectedCount = signals.filter(({ status }) => status === "rejected").length;
  const borderline = signals.filter(({ status }) => status === "borderline");
  const counted = signals.length - rejectedCount - borderline.length;
  const renderSignal = (signal: Signal) => (
    <li key={signal.id} style={{ marginBottom: 10 }}>
      <button type="button" aria-haspopup="menu" className="element-menu-label" style={{ minHeight: 44 }}
        onClick={(event) => openMenu(event, signal.id)}>
        <strong>{techniqueLabels[signal.code] ?? signal.code}</strong> ⋮
      </button>
      {signal.status === "confirmed" && <span> · Potwierdzony</span>}
      {signal.status === "rejected" && <span> · Odrzucony</span>}
      <blockquote style={{ margin: "4px 0" }}>{signal.quote}</blockquote>
      {signal.signal_phrase && <div>Zwrot sygnałowy: <mark>{signal.signal_phrase}</mark></div>}
      <div>Kto: {signal.details.who}</div>
      <div>Teza: {signal.details.thesis}</div>
      <div>{supportLabels[signal.details.support] ?? signal.details.support}
        {signal.details.support_quote && <>: <q>{signal.details.support_quote}</q></>}</div>
      <p style={{ margin: "4px 0" }}>{signal.details.explanation}</p>
      {signal.details.doubt && <p style={{ margin: "4px 0" }}>Wątpliwość: {signal.details.doubt}</p>}
    </li>
  );
  const promptPath = (version?: string) => `/prompt-templates?variant=persuasion_analysis&document=${docId}`
    + (version ? `&version=${encodeURIComponent(version)}` : "");
  const results = (latest || error || busy) && (
    <section aria-label="Wyniki analizy technik perswazji">
      {busy && <p role="status">Trwa analiza technik perswazji…</p>}
      {error && <div role="alert">{error.summary}<RequestErrorDetails details={error.details} /></div>}
      {latest && <CollapsibleSection open={open} onToggle={(event) => setOpen(event.currentTarget.open)}
        title={`Techniki perswazji (${counted})`} style={{ marginTop: 12, marginBottom: 0 }}>
        <p>
          {new Date(latest.created_at).toLocaleString("pl-PL")} · {latest.model}
          {latest.prompt_version && <> · <Link to={promptPath(latest.prompt_version)} target="_blank" rel="noreferrer">
            Prompt: {latest.prompt_version}<NewTabMark to={promptPath(latest.prompt_version)} />
          </Link></>}
          <br />{latest.cost?.amount != null
            ? `Koszt: ${Number(latest.cost.amount).toFixed(4)} ${latest.cost.currency ?? ""}`
            : "Koszt: nieznany"}
          {latest.fragments > 1 && ` · fragmenty: ${latest.fragments}`}
          {latest.rejected_count > 0 && ` · pominięte bez pokrycia w tekście: ${latest.rejected_count}`}
        </p>
        <p>To sygnały do sprawdzenia, a nie werdykt. Samo użycie techniki nie oznacza, że teza jest fałszywa.</p>
        {!signals.some((signal) => signal.analysis_id === latest.id && signal.status !== "borderline") &&
          <p>W najnowszej analizie nic nie znaleziono do ponownej oceny.</p>}
        {rejectedCount > 0 && <label>
          <input type="checkbox" checked={showRejected} onChange={(event) => setShowRejected(event.target.checked)} />
          Pokaż odrzucone ({rejectedCount})
        </label>}
        <ul style={{ paddingLeft: 18, overflowWrap: "anywhere" }}>
          {signals.filter(({ status }) => status !== "borderline" && (showRejected || status !== "rejected"))
            .map(renderSignal)}
        </ul>
        {borderline.length > 0 && <details>
          <summary style={{ minHeight: 44, cursor: "pointer" }}>Przypadki graniczne ({borderline.length})</summary>
          <p>Model nie był pewien, czy to chwyt. Nie liczą się do wyniku.</p>
          <ul style={{ paddingLeft: 18, overflowWrap: "anywhere" }}>{borderline.map(renderSignal)}</ul>
        </details>}
      </CollapsibleSection>}
      {elementMenu.node}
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
      {busy ? "⏳ Techniki perswazji…" : "💰 Techniki perswazji"}
    </button>
  );
  const picker = (
    <>
      <span id={descriptionId} hidden>{description}</span>
      {choosing && (
        <div style={{ marginTop: 6, padding: 8, border: "1px solid #fdba74", borderRadius: 6, background: "#fff7ed" }}>
          <small>{description}</small>
          <ChapterModelPicker state={modelState} ariaLabel="Model do analizy technik perswazji" initiallyOpen
            disabled={busy} externalText="tekst dokumentu" />
          <div style={{ margin: "4px 0 8px" }}>
            <Link to={promptPath()} target="_blank" rel="noreferrer">
              Podgląd i edycja promptu perswazji<NewTabMark to={promptPath()} />
            </Link>
          </div>
          {!modelState.loading && !modelState.error && !selected && <div>Brak dostępnego modelu.</div>}
          {size && size.fragments > 0 && <RequestSize size={size} model={selected} />}
          <button type="button" disabled={disabled || busy || !selected || modelState.loading} onClick={() => void run()}>
            Uruchom płatną analizę perswazji
          </button>{" "}
          <button type="button" onClick={() => setChoosing(false)}>Anuluj</button>
        </div>
      )}
    </>
  );
  return <>{children(action, picker, results)}</>;
}
