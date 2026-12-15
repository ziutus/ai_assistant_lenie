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
}

/**
 * "Dalej: <next stage> →" at the end of a page of the text-analysis flow: opens the page of the stage that follows the
 * work of this one, in the order the server lists them. An editor can save before navigating.
 */
export default function NextStageButton({ apiUrl, apiKey, docId, page, refreshKey, editorPath, saveBeforeContinue, disabled }: Props) {
  const navigate = useNavigate();
  const [saving, setSaving] = React.useState(false);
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
  if (saveBeforeContinue) {
    return <button type="button" className="button" disabled={disabled || saving} onClick={async () => {
      setSaving(true);
      try {
        if (await saveBeforeContinue()) navigate(path);
      } finally {
        setSaving(false);
      }
    }}>Zapisz i dalej: {next.label} →</button>;
  }
  return (
    <div style={{ marginTop: 16 }}>
      <Link className="button" to={path}>
        Dalej: {next.label} →
      </Link>
    </div>
  );
}
