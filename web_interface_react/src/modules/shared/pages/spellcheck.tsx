import React from "react";
import { useParams } from "react-router-dom";
import TranscriptPageShell, { useTranscriptDoc } from "../components/TranscriptPageShell/transcriptPageShell";
import TranscriptSpellcheckPanel from "../components/TranscriptSpellcheckPanel/transcriptSpellcheckPanel";

/** Transcription errors of one YouTube/movie document: a page of their own, reached from the stage bar. */
const Spellcheck = () => {
  const { id } = useParams();
  const { doc, error, reload } = useTranscriptDoc(id);
  const [version, setVersion] = React.useState(0);
  if (!id) return null;
  return (
    <TranscriptPageShell id={id} doc={doc} error={error} reload={reload} heading="Błędy transkrypcji" page="spellcheck" refreshKey={String(version)}>
      <TranscriptSpellcheckPanel key={id} docId={id} defaultOpen onApplied={() => setVersion((current) => current + 1)} />
    </TranscriptPageShell>
  );
};

export default Spellcheck;
