import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import RequestErrorDetails from "./RequestErrorDetails/requestErrorDetails";
import { AuthorizationContext } from "../context/authorizationContext";
import { probeBackend } from "../utils/backendProbe";
import { isModelUnavailable, modelOptionText, type ModelOption } from "../utils/modelDetails";
import { describeRequestError, type RequestErrorInfo } from "../utils/requestError";

type Source = { id: number; title: string };
type ModelOptions = { models: ModelOption[]; default_model: string | null; max_sources: number };
type Answer = {
  model: string;
  paragraphs: { text: string; source_ids: number[] }[];
  sources: Source[];
  skipped_source_ids: number[];
};

export function SearchAnswerPanel({ initialQuestion, sources }: { initialQuestion: string; sources: Source[] }) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [options, setOptions] = React.useState<ModelOptions | null>(null);
  const [question, setQuestion] = React.useState(initialQuestion);
  const [model, setModel] = React.useState("");
  const [selected, setSelected] = React.useState<number[]>([]);
  const [loadingModels, setLoadingModels] = React.useState(false);
  const [answering, setAnswering] = React.useState(false);
  const [answer, setAnswer] = React.useState<Answer | null>(null);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const headers = { "x-api-key": apiKey };

  const reportFailure = async (failure: unknown, operation: string, startedAt: number) => {
    const info = describeRequestError(failure, operation, { startedAt });
    setError(info);
    if (axios.isAxiosError(failure) && !failure.response) {
      const probe = await probeBackend(String(apiUrl ?? ""));
      setError(current => current === info ? { ...info, details: [info.details, ...probe].join("\n") } : current);
    }
  };

  const loadModels = async () => {
    setLoadingModels(true);
    setError(null);
    const startedAt = Date.now();
    try {
      const { data } = await axios.get<ModelOptions>(`${apiUrl}/search/answer/models`, { headers, timeout: 20000 });
      setModel(data.default_model ?? "");
      setSelected(sources.slice(0, data.max_sources).map(source => source.id));
      setOptions(data);
    } catch (failure) {
      void reportFailure(failure, "Nie udało się pobrać modeli odpowiedzi", startedAt);
    } finally {
      setLoadingModels(false);
    }
  };

  const generate = async (event: React.FormEvent) => {
    event.preventDefault();
    setAnswering(true);
    setAnswer(null);
    setError(null);
    const startedAt = Date.now();
    try {
      const { data } = await axios.post<Answer>(`${apiUrl}/search/answer`, {
        question: question.trim(), model,
        document_ids: sources.filter(source => selected.includes(source.id)).map(source => source.id),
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

  return (
    <section aria-label="Odpowiedź na podstawie wyników" style={{ maxWidth: 1050, margin: "16px 0" }}>
      {!options && (
        <button type="button" className="button" disabled={loadingModels} onClick={() => void loadModels()}>
          {loadingModels ? "Pobieranie modeli…" : "Odpowiedz na podstawie wyników"}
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
          <details style={{ margin: "10px 0" }}>
            <summary>Źródła z tej strony ({selected.length}/{options.max_sources})</summary>
            <ul>
              {sources.map(source => {
                const checked = selected.includes(source.id);
                return (
                  <li key={source.id}>
                    <label>
                      <input type="checkbox" checked={checked}
                        disabled={answering || (!checked && selected.length >= options.max_sources)}
                        onChange={() => setSelected(current => checked
                          ? current.filter(id => id !== source.id)
                          : [...current, source.id])} />
                      {" "}{source.title}
                    </label>
                  </li>
                );
              })}
            </ul>
          </details>
          <button type="submit" className="button" disabled={answering || !question.trim() || !model || !selected.length}>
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
}
