import React from "react";
import axios from "axios";
import { Link, useNavigate } from "react-router-dom";
import { ANALYSIS_CHANGED_EVENT, STAGE_PAGE, analysisPagePath, nextStage, type AnalysisPage } from "../../utils/analysisProgress";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { useRequestError } from "../../hooks/useRequestError";
import styles from "./analysisProgressBar.module.css";

export interface ProgressStage {
  key: string;
  label: string;
  state: "done" | "partial" | "todo";
  detail: string;
  marked_at: string | null;
  /** Why the stage cannot be worked on yet (an earlier stage must produce its input); the bar then shows it disabled. */
  blocked_reason?: string | null;
  retry_chapters?: number[];
  missing_chapters?: number[];
}

interface Props {
  apiUrl: string;
  apiKey: string | undefined;
  docId: string;
  /** The page the bar sits on: its stages open the detail, every other stage navigates to its own page. */
  page: AnalysisPage;
  /** Changes when the page saved something that may move a stage. */
  refreshKey?: string;
  onStagesChange?: (stages: ProgressStage[]) => void;
  hidden?: boolean;
  /** The editor of the document (`/youtube/:id` or `/movie/:id`); unset on the editor itself. */
  editorPath?: string;
  /** Page-owned actions replace manual marking for a stage (e.g. saving reviewed Markdown). */
  stageActions?: Record<string, React.ReactNode>;
  beforeNavigate?: () => Promise<boolean>;
  beforeMarkDone?: () => Promise<boolean>;
  disabled?: boolean;
  nextWhenDone?: { stages: string[]; label: string };
}

const STATE_ICON = { done: "✓", partial: "◐", todo: "○" };
const STATE_NAME = { done: "zrobione", partial: "częściowo", todo: "do zrobienia" };

/** Stages of the text analysis as a row of arrows. A stage worked on elsewhere opens its page at once; one of this page shows the detail and lets the reader mark it. */
const AnalysisProgressBar = ({
  apiUrl, apiKey, docId, page, refreshKey, editorPath, stageActions, beforeNavigate, beforeMarkDone, disabled = false,
  nextWhenDone, hidden, onStagesChange,
}: Props) => {
  const navigate = useNavigate();
  const [stages, setStages] = React.useState<ProgressStage[]>([]);
  const [selected, setSelected] = React.useState<string | null>(null);
  const [error, setError] = useRequestError(apiUrl, { Dokument: docId });
  const [saving, setSaving] = React.useState(false);
  const [navigating, setNavigating] = React.useState(false);
  const savedRevision = React.useRef(0);
  const url = `${apiUrl}/document/${docId}/analysis_progress`;
  const headers = React.useMemo(() => ({ "x-api-key": apiKey ?? "" }), [apiKey]);

  React.useEffect(() => {
    setStages([]);
    setSelected(null);
  }, [docId]);

  React.useEffect(() => { onStagesChange?.(stages); }, [onStagesChange, stages]);

  // Also reloaded when the tab gets the focus back: most stages are worked on in another view.
  React.useEffect(() => {
    let cancelled = false;
    const load = () => {
      const revision = ++savedRevision.current;
      axios.get(url, { headers })
        .then((response) => {
          if (cancelled || revision !== savedRevision.current) return;
          setStages(response.data?.stages ?? []);
          setError("");
        })
        .catch((cause) => {
          if (!cancelled && revision === savedRevision.current) {
            if (onStagesChange) setStages([]);
            setError("Nie udało się pobrać postępu analizy", cause);
          }
        });
    };
    load();
    window.addEventListener("focus", load);
    window.addEventListener(ANALYSIS_CHANGED_EVENT, load);
    return () => {
      cancelled = true;
      window.removeEventListener("focus", load);
      window.removeEventListener(ANALYSIS_CHANGED_EVENT, load);
    };
  }, [url, headers, refreshKey, setError, onStagesChange]);

  const mark = async (stage: ProgressStage, done: boolean) => {
    setSaving(true);
    try {
      if (done && beforeMarkDone && !await beforeMarkDone()) return;
      const response = await axios.put(`${url}/${stage.key}`, { done }, { headers });
      savedRevision.current += 1;
      setStages(response.data.stages);
      setError("");
    } catch (cause) {
      setError("Nie udało się zapisać oznaczenia etapu", cause);
    } finally {
      setSaving(false);
    }
  };

  // "You are here": a stage of this page, not the first unfinished one of the whole flow (chapter review is only ever
  // marked by hand and would keep the highlight). A page with several stages points at its first unfinished one.
  const own = stages.filter((stage) => STAGE_PAGE[stage.key] === page);
  const current = own.find((stage) => stage.state !== "done") ?? own[0];
  const shown = stages.find((stage) => stage.key === selected);
  const next = nextWhenDone?.stages.every((key) => stages.some((stage) => stage.key === key && stage.state === "done"))
    ? nextStage(stages, page) : null;

  if (hidden) return null;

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
                stage.blocked_reason ? styles.blocked : "",
              ].join(" ")}
              disabled={disabled || navigating || saving || Boolean(stage.blocked_reason)}
              title={stage.blocked_reason ?? `${STATE_NAME[stage.state]}: ${stage.detail}${
                STAGE_PAGE[stage.key] === "content" && page !== "content" ? " · Otwiera ekran treści" : ""
              }`}
              aria-label={`${stage.label}: ${STATE_NAME[stage.state]}`}
              aria-expanded={stage.key === selected}
              aria-current={stage === current ? "step" : undefined}
              onClick={async () => {
                const target = STAGE_PAGE[stage.key];
                if (target && target !== page) {
                  setNavigating(true);
                  try {
                    if (!beforeNavigate || await beforeNavigate()) navigate(analysisPagePath(target, docId, editorPath));
                  } finally {
                    setNavigating(false);
                  }
                }
                else setSelected(stage.key === selected ? null : stage.key);
              }}
            >
              <span aria-hidden="true">{STATE_ICON[stage.state]} </span>{stage.label}
            </button>
          </li>
        ))}
      </ol>
      {next && !disabled && <Link className="button" to={analysisPagePath(STAGE_PAGE[next.key], docId, editorPath)}>
        Dalej: {nextWhenDone?.label} →
      </Link>}
      {shown && (
        <div className={styles.details}>
          <strong>{shown.label}</strong>
          <span>{STATE_NAME[shown.state]} — {shown.detail}</span>
          {shown.marked_at && <span>oznaczone ręcznie {shown.marked_at.slice(0, 10)}</span>}
          {stageActions && shown.key in stageActions ? stageActions[shown.key] : (shown.marked_at || shown.state !== "done") && (
            <button type="button" disabled={disabled || saving || navigating} onClick={() => void mark(shown, !shown.marked_at)}>
              {shown.marked_at ? "Cofnij oznaczenie" : "Oznacz jako zrobione"}
            </button>
          )}
        </div>
      )}
      {error.summary && (
        <div role="alert" style={{ color: "#a33", fontSize: "0.85rem" }}>
          {error.summary}
          <RequestErrorDetails key={error.details} details={error.details} />
        </div>
      )}
    </nav>
  );
};

export default AnalysisProgressBar;
