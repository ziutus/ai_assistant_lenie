import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import type { SearchSourceSelection } from "../../../utils";
import RequestErrorDetails from "./RequestErrorDetails/requestErrorDetails";
import { AuthorizationContext } from "../context/authorizationContext";
import { probeBackend } from "../utils/backendProbe";
import { isModelUnavailable, modelOptionText, type ModelOption } from "../utils/modelDetails";
import { describeRequestError, type RequestErrorInfo } from "../utils/requestError";

type Source = { id: number; title: string };
type SearchSource = { id: number; matchPercent: number | null };
export type GetSearchSourceSelection = (documentId: number) => SearchSourceSelection | undefined;
type ModelOptions = { models: ModelOption[]; default_model: string | null; max_sources: number };
type Answer = {
  model: string;
  paragraphs: { text: string; source_ids: number[] }[];
  sources: Source[];
  skipped_source_ids: number[];
};

interface SearchAnswerPanelProps {
  initialQuestion: string;
  sources: SearchSource[];
  renderResults: (getSourceSelection?: GetSearchSourceSelection) => React.ReactNode;
  traceId?: number | null;
}

function meetsThreshold(source: SearchSource, minimum: number | null) {
  return minimum == null || (source.matchPercent != null && source.matchPercent >= minimum);
}

function validThreshold(minimum: number | null) {
  return minimum == null || (Number.isInteger(minimum) && minimum >= 0 && minimum <= 100);
}

export function SearchAnswerPanel({ initialQuestion, sources, renderResults, traceId }: SearchAnswerPanelProps) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [options, setOptions] = React.useState<ModelOptions | null>(null);
  const [question, setQuestion] = React.useState(initialQuestion);
  const [model, setModel] = React.useState("");
  const [sourceSelection, setSourceSelection] = React.useState<number[] | null>(null);
  const [minimum, setMinimum] = React.useState("");
  const [modelRequest, setModelRequest] = React.useState(0);
  const [loadingModels, setLoadingModels] = React.useState(true);
  const [answering, setAnswering] = React.useState(false);
  const [answer, setAnswer] = React.useState<Answer | null>(null);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const headers = { "x-api-key": apiKey };
  const minimumPercent = minimum === "" ? null : Number(minimum);
  const validMinimum = validThreshold(minimumPercent);
  const eligible = sources.filter(source => meetsThreshold(source, minimumPercent));
  const selected = sourceSelection ?? sources.slice(0, options?.max_sources ?? 0).map(source => source.id);
  const selectedIds = eligible.filter(source => selected.includes(source.id)).map(source => source.id);
  const canGenerate = validMinimum && !answering && question.trim() && model && selectedIds.length > 0;

  const changeMinimum = (value: string) => {
    setMinimum(value);
    const threshold = value === "" ? null : Number(value);
    if (threshold != null && validThreshold(threshold)) {
      const allowed = new Set(sources.filter(source => meetsThreshold(source, threshold)).map(source => source.id));
      setSourceSelection(current => (current ?? selected).filter(id => allowed.has(id)));
    }
  };

  const selectAll = () => {
    if (!options) return;
    setSourceSelection([...new Set([...selectedIds, ...eligible.map(source => source.id)])].slice(0, options.max_sources));
  };

  const reportFailure = React.useCallback(async (failure: unknown, operation: string, startedAt: number) => {
    const info = describeRequestError(failure, operation, { startedAt });
    setError(info);
    if (axios.isAxiosError(failure) && !failure.response) {
      const probe = await probeBackend(String(apiUrl ?? ""));
      setError(current => current === info ? { ...info, details: [info.details, ...probe].join("\n") } : current);
    }
  }, [apiUrl]);

  React.useEffect(() => {
    const controller = new AbortController();
    const startedAt = Date.now();
    const loadModels = async () => {
      try {
        const { data } = await axios.get<ModelOptions>(`${apiUrl}/search/answer/models`, {
          headers: { "x-api-key": apiKey }, signal: controller.signal, timeout: 35000,
        });
        if (controller.signal.aborted) return;
        setModel(data.default_model ?? "");
        setOptions(data);
      } catch (failure) {
        if (!controller.signal.aborted) void reportFailure(failure, "Nie udało się pobrać modeli odpowiedzi", startedAt);
      } finally {
        if (!controller.signal.aborted) setLoadingModels(false);
      }
    };
    void loadModels();
    return () => controller.abort();
  }, [apiUrl, apiKey, modelRequest, reportFailure]);

  const generate = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canGenerate) return;
    setAnswering(true);
    setAnswer(null);
    setError(null);
    const startedAt = Date.now();
    try {
      const { data } = await axios.post<Answer>(`${apiUrl}/search/answer`, {
        question: question.trim(), model,
        document_ids: selectedIds,
        ...(traceId ? { trace_id: traceId } : {}),
      }, { headers, timeout: 120000 });
      setAnswer(data);
    } catch (failure) {
      void reportFailure(failure, "Nie udało się przygotować odpowiedzi", startedAt);
    } finally {
      setAnswering(false);
    }
  };

  const citationNumbers = new Map(answer?.sources.map((source, index) => [source.id, index + 1]));
  const sourceTitles = new Map(answer?.sources.map(source => [source.id, source.title]));
  const selectedModel = options?.models.find(option => option.id === model);
  const modelLabels = new Map(options?.models.map(option => [option.id, option.label]));
  const getSourceSelection: GetSearchSourceSelection = documentId => {
    const source = sources.find(item => item.id === documentId);
    if (!source) return undefined;
    const checked = selectedIds.includes(documentId);
    const matches = meetsThreshold(source, minimumPercent);
    const limitReached = options != null && !checked && selectedIds.length >= options.max_sources;
    const unavailableReason = validMinimum && !matches
      ? (source.matchPercent == null ? "Brak oceny dopasowania" : "Poniżej progu")
      : limitReached ? "Osiągnięto limit źródeł" : null;
    return {
      checked,
      disabled: !options || answering || !validMinimum || !matches || limitReached,
      unavailableReason,
      onChange: () => setSourceSelection(current => checked
        ? (current ?? selected).filter(id => id !== documentId)
        : [...(current ?? selected), documentId]),
    };
  };

  const panel = (
    <section aria-label="Odpowiedź na podstawie wyników" style={{ maxWidth: 1050, margin: "16px 0" }}>
      <h3>Odpowiedz na podstawie wyników</h3>
      {loadingModels && <p role="status">Pobieranie modeli odpowiedzi…</p>}
      {!options && !loadingModels && (
        <button type="button" className="button" onClick={() => {
          setLoadingModels(true);
          setError(null);
          setModelRequest(current => current + 1);
        }}>
          Ponów pobieranie modeli
        </button>
      )}
      {options && (
        <form onSubmit={event => void generate(event)}>
          <label style={{ display: "grid", gap: 4 }}>
            Pytanie do źródeł
            <textarea required maxLength={2000} rows={2} value={question} disabled={answering}
              onChange={event => setQuestion(event.target.value)} />
          </label>
          <label style={{ display: "grid", gap: 4, marginTop: 10 }}>
            Model odpowiedzi
            <select value={model} disabled={answering} onChange={event => setModel(event.target.value)}>
              {!model && <option value="">Wybierz model</option>}
              {options.models.map(option => (
                <option key={option.id} value={option.id} disabled={isModelUnavailable(option)}>
                  {modelOptionText(option)}
                </option>
              ))}
            </select>
          </label>
          {selectedModel?.external && (
            <p>Wybrany dostawca otrzyma pytanie i fragmenty źródeł. Dokumenty oznaczone jako prywatne będą pominięte.</p>
          )}
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "end", gap: 12, margin: "10px 0" }}>
            <label style={{ display: "grid", gap: 4 }}>
              Minimalne dopasowanie źródła (%)
              <input type="number" min={0} max={100} step={1} placeholder="Bez progu" value={minimum}
                disabled={answering} onChange={event => changeMinimum(event.target.value)} />
            </label>
            <p role="status" style={{ margin: 0 }}>
              Źródła do wysłania {selectedIds.length}/{options.max_sources}
              {validMinimum && !eligible.length && " · Żaden wynik nie spełnia progu"}
              {!validMinimum && " · Wpisz liczbę całkowitą od 0 do 100"}
            </p>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
            <button type="button" className="button" onClick={selectAll}
              disabled={answering || !validMinimum || selectedIds.length >= Math.min(eligible.length, options.max_sources)}
              title={eligible.length > options.max_sources ? `Zaznaczenie do ${options.max_sources} źródeł` : undefined}>
              Zaznacz wszystkie
            </button>
            <button type="button" className="button" onClick={() => setSourceSelection([])}
              disabled={answering || !selected.length}>
              Odznacz wszystkie
            </button>
          </div>
          <button type="submit" className="button" disabled={!canGenerate}>
            {answering ? "Przygotowywanie odpowiedzi…" : "Wygeneruj odpowiedź"}
          </button>
        </form>
      )}
      {error && <div role="alert"><p className="errorText">{error.summary}</p><RequestErrorDetails details={error.details} /></div>}
      {answer && (
        <article aria-label="Odpowiedź modelu" aria-live="polite">
          <h3>Odpowiedź</h3>
          <p>Model {modelLabels.get(answer.model) ?? answer.model}</p>
          {answer.paragraphs.length === 0 && <p>Wybrane źródła nie wystarczają do odpowiedzi.</p>}
          {answer.paragraphs.map(({ text, source_ids }, index) => (
            <p key={index}>
              {text}{" "}
              {source_ids.map(id => (
                <React.Fragment key={id}>
                  <Link to={`/read/${id}`} aria-label={sourceTitles.get(id)}>[{citationNumbers.get(id)}]</Link>{" "}
                </React.Fragment>
              ))}
            </p>
          ))}
          {answer.paragraphs.length > 0 && (
            <ol>
              {answer.sources.map(source => <li key={source.id}><Link to={`/read/${source.id}`}>{source.title}</Link></li>)}
            </ol>
          )}
          {answer.skipped_source_ids.length > 0 && (
            <p>Pominięte dokumenty ({answer.skipped_source_ids.length}) {answer.skipped_source_ids.join(", ")}</p>
          )}
        </article>
      )}
    </section>
  );
  return <>{panel}{renderResults(getSourceSelection)}</>;
}
