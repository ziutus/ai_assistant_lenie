import React from "react";
import axios from "axios";
import { Link, useParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import TranscriptPageShell, { useTranscriptDoc } from "../components/TranscriptPageShell/transcriptPageShell";

/** Formatting of a transcript (paragraphs inside the existing chapters): a page of its own, reached from the stage bar. */
const Formatting = () => {
  const { id } = useParams();
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const { doc, error, reload } = useTranscriptDoc(id);
  const [paragraphizing, setParagraphizing] = React.useState(false);
  const [applyingOutline, setApplyingOutline] = React.useState(false);
  const [paragraphMessage, setParagraphMessage] = React.useState("");
  const [outlineMessage, setOutlineMessage] = React.useState("");
  const [version, setVersion] = React.useState(0);
  if (!id) return null;

  const text = String(doc?.text || "");
  const hasChapters = /^## .+/m.test(text);
  const hasOutline = Boolean(String(doc?.outline_md || "").trim());
  // Paragraphization adds blocks per chapter; one heading block + one body block means the imported single-block body.
  const blocks = text.split(/\n{2,}/).map((block) => block.trim()).filter(Boolean);
  const headingBlocks = blocks.filter((block) => /^#{1,2} /.test(block)).length;
  const paragraphBlocks = blocks.length - headingBlocks;
  const alreadyParagraphized = hasChapters && paragraphBlocks > headingBlocks;
  const headers = { "Content-Type": "application/json", "x-api-key": `${apiKey}` };

  const paragraphize = async () => {
    if (!hasChapters) return;
    if (!window.confirm("Podzielić transkrypcję na akapity tematyczne przy użyciu Bielika? Tekst nie będzie parafrazowany.")) return;
    setParagraphizing(true);
    setParagraphMessage("");
    try {
      const response = await axios.post(`${apiUrl}/document/${id}/paragraphize_transcript`, {}, { headers, timeout: 240000 });
      reload();
      setVersion((current) => current + 1);
      setParagraphMessage(`Gotowe: ${response.data.paragraph_count} akapitów w ${response.data.chapter_count} rozdziałach (${response.data.model_calls} wywołań Bielika).`);
    } catch (error: any) {
      setParagraphMessage(`Nie udało się podzielić transkrypcji: ${error.response?.data?.message || error.message}`);
    } finally {
      setParagraphizing(false);
    }
  };

  const applyOutline = async () => {
    if (hasChapters) return;
    if (!window.confirm("Zastosować spis treści jako rozdziały? Do transkrypcji zostaną dodane nagłówki, tekst się nie zmieni.")) return;
    setApplyingOutline(true);
    setOutlineMessage("");
    try {
      const response = await axios.post(`${apiUrl}/document/${id}/apply_outline_chapters`, {}, { headers, timeout: 60000 });
      reload();
      setVersion((current) => current + 1);
      const dropped = response.data.dropped?.length ? `, pominięto: ${response.data.dropped.join(", ")}` : "";
      const stale = response.data.has_analysis_runs ? ". Istniejące analizy chunków dotyczą starego podziału" : "";
      setOutlineMessage(`Gotowe: ${response.data.chapter_count} rozdziałów${dropped}${stale}.`);
    } catch (error: any) {
      setOutlineMessage(`Nie udało się dodać rozdziałów: ${error.response?.data?.message || error.message}`);
    } finally {
      setApplyingOutline(false);
    }
  };

  return (
    <TranscriptPageShell id={id} doc={doc} error={error} reload={reload} heading="Formatowanie transkrypcji" page="formatting"
      refreshKey={`${version}|${paragraphizing}`}>
      {doc && !text.trim()
        ? <p style={{ color: "#92400e" }}>Transkrypcja nie jest jeszcze dostępna — pobierz ją w <Link to={`/${doc.document_type}/${id}`}>edytorze</Link>.</p>
        : doc && (
          <section style={{ maxWidth: 800 }}>
            <div style={{ color: "#475569" }}>
              Bielik wskaże granice akapitów w obrębie istniejących rozdziałów. Zmieni wyłącznie odstępy między zdaniami{alreadyParagraphized ? ". Ponowne uruchomienie jest zwykle zbędne i zużywa wywołania modelu" : ""}.
            </div>
            {alreadyParagraphized && (
              <div style={{ marginTop: 6, color: "#166534" }}>
                ✓ Transkrypcja jest już podzielona na akapity ({paragraphBlocks} akapitów w {headingBlocks} rozdziałach)
              </div>
            )}
            {!hasChapters && (
              <div role="status" style={{ marginTop: 8, color: "#92400e" }}>
                Nie można jeszcze podzielić transkrypcji na akapity: nie ma w niej rozdziałów. Podziel ją na rozdziały na stronie{" "}
                <Link to={`/chapters/${id}`}>Granice rozdziałów</Link> albo zaimportuj rozdziały z ręcznie podanej listy czasowej, z co najmniej dwóch znaczników czasu w opisie filmu YouTube albo ze spisu treści (AI) z zatwierdzonymi kotwicami (skill <code>/lenie-youtube-outline</code>).
              </div>
            )}
            {!hasChapters && hasOutline && (
              <div style={{ marginTop: 8 }}>
                <button type="button" className="button" onClick={applyOutline} disabled={applyingOutline}>
                  {applyingOutline ? "Dodaję rozdziały…" : "Zastosuj spis treści jako rozdziały"}
                </button>
              </div>
            )}
            {outlineMessage && <div style={{ marginTop: 8 }}>{outlineMessage}</div>}
            <button type="button" className="button" style={{ marginTop: 10 }} onClick={paragraphize}
              disabled={!hasChapters || paragraphizing}>
              {paragraphizing ? "Dzielę na akapity…" : alreadyParagraphized ? "Podziel na akapity ponownie (Bielik)" : "Podziel transkrypcję na akapity (Bielik)"}
            </button>
            {paragraphMessage && <div style={{ marginTop: 8 }}>{paragraphMessage}</div>}
          </section>
        )}
    </TranscriptPageShell>
  );
};

export default Formatting;
