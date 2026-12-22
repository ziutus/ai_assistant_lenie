import React from "react";
import axios from "axios";
import { Link, useNavigate } from "react-router-dom";
import { ANALYSIS_CHANGED_EVENT, STAGE_PAGE, analysisPagePath, nextStage, type AnalysisPage } from "../../utils/analysisProgress";

interface Props {
  apiUrl: string;
  apiKey: string | undefined;
  docId: string;
  /** The page the button sits on. */
  page: AnalysisPage;
  /** Changes when the page saved something that may move a stage (like the stage bar's). */
  refreshKey?: string;
  editorPath?: string;
  saveBeforeContinue?: () => Promise<boolean>;
  disabled?: boolean;
  /** Replaces "Zapisz i dalej" when the action before navigating is more than a save (e.g. approving Markdown). */
  continueLabel?: string;
}

/**
 * "Dalej: <next stage> →" opens the page of the stage that follows the
 * work of this one, in the order the server lists them. An editor can save before navigating.
 * Leaving the metadata (editor) or chapter boundaries page this way also marks that stage as done: neither
 * leaves a trace in the data, so it would otherwise need separate clicks on the stage bar.
 */
export default function NextStageButton({ apiUrl, apiKey, docId, page, refreshKey, editorPath, saveBeforeContinue, disabled, continueLabel }: Props) {
  const navigate = useNavigate();
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState("");
  const [stages, setStages] = React.useState<{ key: string; label: string; blocked_reason?: string | null }[]>([]);
  React.useEffect(() => {
    let cancelled = false;
    const load = () => {
      axios.get(`${apiUrl}/document/${docId}/analysis_progress`, { headers: { "x-api-key": apiKey ?? "" } })
        .then((response) => { if (!cancelled) setStages(response.data?.stages ?? []); })
        .catch(() => { if (!cancelled) setStages([]); /* the stage bar reports the failure */ });
    };
    load();
    window.addEventListener(ANALYSIS_CHANGED_EVENT, load);
    return () => { cancelled = true; window.removeEventListener(ANALYSIS_CHANGED_EVENT, load); };
  }, [apiUrl, apiKey, docId, refreshKey]);

  const next = nextStage(stages, page);
  if (!next) return null;
  const path = analysisPagePath(STAGE_PAGE[next.key], docId, editorPath);
  const label = `${saveBeforeContinue ? (continueLabel ?? "Zapisz i dalej") : "Dalej"}: ${next.label} →`;
  // A blocked stage means the text has no chapters yet, so there is nothing that could have been reviewed.
  const reviewable = page === "chapters" && !stages.some((stage) => stage.blocked_reason);
  const leaving = page === "editor" ? "metadata" : reviewable ? "chapter_review" : null;
  const stageToMark = stages.some((stage) => stage.key === leaving) ? leaving : null;
  const markStage = async () => {
    try {
      await axios.put(`${apiUrl}/document/${docId}/analysis_progress/${stageToMark}`, { done: true },
        { headers: { "x-api-key": apiKey ?? "" } });
      window.dispatchEvent(new Event(ANALYSIS_CHANGED_EVENT));
      return true;
    } catch {
      setError("Nie udało się zapisać oznaczenia etapu.");
      return false;
    }
  };
  if (disabled || saveBeforeContinue || stageToMark) {
    return <>
      <button type="button" className="button" disabled={disabled || saving} onClick={async () => {
        setSaving(true);
        setError("");
        try {
          if (saveBeforeContinue && !await saveBeforeContinue()) return;
          if (stageToMark && !await markStage()) return;
          navigate(path);
        } finally {
          setSaving(false);
        }
      }}>{label}</button>
      {error && <div role="alert" style={{ color: "#a33", fontSize: "0.85rem" }}>{error}</div>}
    </>;
  }
  return <Link className="button" to={path}>{label}</Link>;
}
