import React from "react";
import axios from "axios";
import { NavLink, useNavigate } from "react-router-dom";
import { ANALYSIS_CHANGED_EVENT } from "../../utils/analysisProgress";
import styles from "./analysisProgressBar.module.css";

export interface ProgressStage {
  key: string;
  label: string;
  state: "done" | "partial" | "todo";
  detail: string;
  marked_at: string | null;
}

interface Props {
  apiUrl: string;
  apiKey: string | undefined;
  docId: string;
  /** Changes when the page saved something that may move a stage. */
  refreshKey?: string;
  /** The editor page of the document, where the first three stages are done; unset on the editor itself. */
  editorPath?: string;
  /** Set on the NER review, which then needs no link to itself. */
  onNerPage?: boolean;
  /** Set on the chunk review, likewise. */
  onChunksPage?: boolean;
  /** Set on the transcription-errors page, likewise. */
  onSpellcheckPage?: boolean;
}

const STATE_ICON = { done: "✓", partial: "◐", todo: "○" };
const STATE_NAME = { done: "zrobione", partial: "częściowo", todo: "do zrobienia" };
/** Stages worked on in the NER review; the first three are done on the editor page itself. */
const ON_NER_PAGE = new Set(["countries", "ner", "time_periods", "events", "tones"]);
const ON_SPELLCHECK_PAGE = new Set(["spellcheck"]);
const ON_CHUNKS_PAGE = new Set(["chunks", "chunk_review", "embeddings"]);

/** Stages of the text analysis as a row of arrows; a click shows the detail and lets the reader mark the stage. */
const AnalysisProgressBar = ({ apiUrl, apiKey, docId, refreshKey, editorPath, onNerPage, onChunksPage, onSpellcheckPage }: Props) => {
  const navigate = useNavigate();
  const [stages, setStages] = React.useState<ProgressStage[]>([]);
  const [selected, setSelected] = React.useState<string | null>(null);
  const [error, setError] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const url = `${apiUrl}/document/${docId}/analysis_progress`;
  const headers = React.useMemo(() => ({ "x-api-key": apiKey ?? "" }), [apiKey]);

  React.useEffect(() => {
    setStages([]);
    setSelected(null);
  }, [docId]);

  // Also reloaded when the tab gets the focus back: most stages are worked on in another view.
  React.useEffect(() => {
    let cancelled = false;
    const load = () => {
      axios.get(url, { headers })
        .then((response) => {
          if (cancelled) return;
          setStages(response.data?.stages ?? []);
          setError("");
        })
        .catch(() => { if (!cancelled) setError("Nie udało się pobrać postępu analizy."); });
    };
    load();
    window.addEventListener("focus", load);
    window.addEventListener(ANALYSIS_CHANGED_EVENT, load);
    return () => {
      cancelled = true;
      window.removeEventListener("focus", load);
      window.removeEventListener(ANALYSIS_CHANGED_EVENT, load);
    };
  }, [url, headers, refreshKey]);

  const mark = async (stage: ProgressStage, done: boolean) => {
    setSaving(true);
    try {
      const response = await axios.put(`${url}/${stage.key}`, { done }, { headers });
      setStages(response.data.stages);
      setError("");
    } catch {
      setError("Nie udało się zapisać oznaczenia etapu.");
    } finally {
      setSaving(false);
    }
  };

  const current = stages.find((stage) => stage.state !== "done");
  const shown = stages.find((stage) => stage.key === selected);

  return (
    <nav aria-label="Postęp analizy tekstu" style={{ marginBottom: 14 }}>
      <ol className={styles.bar}>
        {stages.map((stage) => (
          <li key={stage.key} className={styles.item}>
            <button
              type="button"
              className={[
                styles.step,
                stage === current ? styles.current : styles[stage.state],
                stage.key === selected ? styles.selected : "",
              ].join(" ")}
              title={`${STATE_NAME[stage.state]}: ${stage.detail}`}
              aria-label={`${stage.label}: ${STATE_NAME[stage.state]}`}
              aria-expanded={stage.key === selected}
              aria-current={stage === current ? "step" : undefined}
              onClick={() => {
                // This stage is worked on only on its own page: go there at once instead of opening the detail.
                if (!onSpellcheckPage && ON_SPELLCHECK_PAGE.has(stage.key)) navigate(`/spellcheck/${docId}`);
                else setSelected(stage.key === selected ? null : stage.key);
              }}
            >
              <span aria-hidden="true">{STATE_ICON[stage.state]} </span>{stage.label}
            </button>
          </li>
        ))}
      </ol>
      {shown && (
        <div className={styles.details}>
          <strong>{shown.label}</strong>
          <span>{STATE_NAME[shown.state]} — {shown.detail}</span>
          {shown.marked_at && <span>oznaczone ręcznie {shown.marked_at.slice(0, 10)}</span>}
          {!onNerPage && ON_NER_PAGE.has(shown.key) && <NavLink to={`/ner/${docId}`}>Przejdź do przeglądu NER →</NavLink>}
          {!onChunksPage && ON_CHUNKS_PAGE.has(shown.key) && <NavLink to={`/chunks/${docId}`}>Przejdź do chunków →</NavLink>}
          {editorPath && !ON_NER_PAGE.has(shown.key) && !ON_SPELLCHECK_PAGE.has(shown.key) && !ON_CHUNKS_PAGE.has(shown.key) &&
            <NavLink to={editorPath}>Przejdź do edytora →</NavLink>}
          {(shown.marked_at || shown.state !== "done") && (
            <button type="button" disabled={saving} onClick={() => void mark(shown, !shown.marked_at)}>
              {shown.marked_at ? "Cofnij oznaczenie" : "Oznacz jako zrobione"}
            </button>
          )}
        </div>
      )}
      {error && <div role="alert" style={{ color: "#a33", fontSize: "0.85rem" }}>{error}</div>}
    </nav>
  );
};

export default AnalysisProgressBar;
