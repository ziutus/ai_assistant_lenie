import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import { AuthorizationContext } from "../../context/authorizationContext";
import ChannelBadge from "../ChannelBadge";
import AnalysisProgressBar from "../AnalysisProgressBar/analysisProgressBar";
import NextStageButton from "../NextStageButton/nextStageButton";
import type { AnalysisPage } from "../../utils/analysisProgress";

export interface TranscriptDoc {
  title?: string;
  document_type?: string;
  byline?: string;
  text?: string;
  outline_md?: string;
}

/** The document behind a transcript page: `null` while loading, `{}` when the load failed. `reload` fetches it again. */
export function useTranscriptDoc(id: string | undefined) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [doc, setDoc] = React.useState<TranscriptDoc | null>(null);
  const [reloads, setReloads] = React.useState(0);
  React.useEffect(() => {
    let cancelled = false;
    axios.get(`${apiUrl}/website_get`, { headers: { "x-api-key": apiKey ?? "" }, params: { id } })
      .then((response) => { if (!cancelled) setDoc(response.data); })
      .catch(() => { if (!cancelled) setDoc((current) => current ?? {}); });
    return () => { cancelled = true; };
  }, [apiUrl, apiKey, id, reloads]);
  React.useEffect(() => { setDoc(null); }, [id]);
  const reload = React.useCallback(() => setReloads((current) => current + 1), []);
  return { doc, reload };
}

interface Props {
  id: string;
  doc: TranscriptDoc | null;
  /** The page's own title, e.g. "Błędy transkrypcji". */
  heading: string;
  page: AnalysisPage;
  /** Changes when the page saved something that may move a stage. */
  refreshKey?: string;
  children: React.ReactNode;
}

/** What the transcript pages of the flow (formatting, chapters, spellcheck) share: title, links and the stage bar. */
export default function TranscriptPageShell({ id, doc, heading, page, refreshKey, children }: Props) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const editorPath = `/${doc?.document_type || "youtube"}/${id}`;
  const transcript = doc?.document_type === "youtube" || doc?.document_type === "movie";
  return (
    <div>
      <h2 style={{ marginBottom: 4 }}>{heading}</h2>
      <div style={{ color: "#475569", marginBottom: 8 }}>
        {doc?.title ? <strong>{doc.title}</strong> : `Dokument ${id}`}
        {doc?.byline?.trim() && <>{" "}<ChannelBadge channel={doc.byline} documentId={id} /></>}
        {" · "}<Link to={editorPath}>← Edytor</Link>
        {" · "}<Link to={`/read/${id}`}>Czytnik</Link>
      </div>
      {transcript && <AnalysisProgressBar apiUrl={apiUrl} apiKey={apiKey} docId={id} editorPath={editorPath}
        page={page} refreshKey={refreshKey} />}
      {doc && !transcript
        ? <p style={{ color: "#92400e" }}>Ta strona dotyczy tylko filmów i nagrań YouTube.</p>
        : children}
      {transcript && <div style={{ marginTop: 16 }}>
        <NextStageButton apiUrl={apiUrl} apiKey={apiKey} docId={id} editorPath={editorPath}
          page={page} refreshKey={refreshKey} />
      </div>}
    </div>
  );
}
