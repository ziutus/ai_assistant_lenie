import React from "react";
import axios from "axios";
import { Link, useParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import ChannelBadge from "../components/ChannelBadge";
import AnalysisProgressBar from "../components/AnalysisProgressBar/analysisProgressBar";
import TranscriptSpellcheckPanel from "../components/TranscriptSpellcheckPanel/transcriptSpellcheckPanel";

/** Transcription errors of one YouTube/movie document: a page of their own, reached from the stage bar. */
const Spellcheck = () => {
  const { id } = useParams();
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [doc, setDoc] = React.useState<{ title?: string; document_type?: string; byline?: string } | null>(null);
  const [version, setVersion] = React.useState(0);

  React.useEffect(() => {
    let cancelled = false;
    setDoc(null);
    axios.get(`${apiUrl}/website_get`, { headers: { "x-api-key": apiKey ?? "" }, params: { id } })
      .then((response) => { if (!cancelled) setDoc(response.data); })
      .catch(() => { if (!cancelled) setDoc({}); });
    return () => { cancelled = true; };
  }, [apiUrl, apiKey, id]);

  if (!id) return null;
  const editorPath = `/${doc?.document_type || "youtube"}/${id}`;
  const transcript = doc?.document_type === "youtube" || doc?.document_type === "movie";

  return (
    <div>
      <h2 style={{ marginBottom: 4 }}>Błędy transkrypcji</h2>
      <div style={{ color: "#475569", marginBottom: 8 }}>
        {doc?.title ? <strong>{doc.title}</strong> : `Dokument ${id}`}
        {doc?.byline?.trim() && <>{" "}<ChannelBadge channel={doc.byline} /></>}
        {" · "}<Link to={editorPath}>← Edytor</Link>
        {" · "}<Link to={`/ner/${id}`}>Przegląd NER →</Link>
        {" · "}<Link to={`/read/${id}`}>Czytnik</Link>
      </div>
      {transcript && <AnalysisProgressBar apiUrl={apiUrl} apiKey={apiKey} docId={id} editorPath={editorPath}
        onSpellcheckPage refreshKey={String(version)} />}
      {transcript
        ? <TranscriptSpellcheckPanel key={id} docId={id} defaultOpen onApplied={() => setVersion((current) => current + 1)} />
        : doc && <p style={{ color: "#92400e" }}>Poprawa błędów transkrypcji dotyczy tylko filmów i nagrań YouTube.</p>}
    </div>
  );
};

export default Spellcheck;
