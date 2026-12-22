import React from "react";
import { Link, useParams } from "react-router-dom";
import TranscriptPageShell, { useTranscriptDoc } from "../components/TranscriptPageShell/transcriptPageShell";
import TranscriptChaptersSuggest from "../components/TranscriptChaptersSuggest/transcriptChaptersSuggest";
import ChapterBoundariesPanel from "../components/ChapterBoundariesPanel/chapterBoundariesPanel";

/** Chapter boundaries of a transcript (AI proposal when there are none, then the boundary editor): a page of its own. */
const Chapters = () => {
  const { id } = useParams();
  const { doc, error, reload } = useTranscriptDoc(id);
  const [busy, setBusy] = React.useState(false);
  const [saved, setSaved] = React.useState(0);
  const [message, setMessage] = React.useState("");
  if (!id) return null;

  const text = String(doc?.text || "");
  const hasChapters = /^## .+/m.test(text);

  return (
    <TranscriptPageShell id={id} doc={doc} error={error} reload={reload} heading="Granice rozdziałów" page="chapters" refreshKey={`${saved}|${busy}`}>
      {doc && !text.trim() && (
        <p style={{ color: "#92400e" }}>Transkrypcja nie jest jeszcze dostępna — pobierz ją w <Link to={`/${doc.document_type}/${id}`}>edytorze</Link>.</p>
      )}
      {doc && text.trim() && !hasChapters && (
        <TranscriptChaptersSuggest key={id} docId={id} onBusyChange={setBusy} onSaved={async () => {
          reload();
          setSaved((current) => current + 1);
          setMessage("Zapisano rozdziały.");
        }} />
      )}
      {message && <div role="status" style={{ marginBottom: 10 }}>{message}</div>}
      {doc && hasChapters && (
        <ChapterBoundariesPanel key={id} docId={id} defaultOpen collapsible={false} onBusyChange={setBusy}
          onSaved={async () => { reload(); setSaved((current) => current + 1); }} />
      )}
    </TranscriptPageShell>
  );
};

export default Chapters;
