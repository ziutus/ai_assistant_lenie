import React from "react";
import CollapsibleSection from "../components/CollapsibleSection/collapsibleSection";
import TranscriptChaptersSuggest from "../components/TranscriptChaptersSuggest/transcriptChaptersSuggest";
import AnalysisProgressBar from "../components/AnalysisProgressBar/analysisProgressBar";
import SkillCommand from "../components/SkillCommand";
import ChapterBoundariesPanel from "../components/ChapterBoundariesPanel/chapterBoundariesPanel";
import { renderMarkdown } from "./read";
import axios from "axios";
import { useFormik } from "formik";
import { useManageLLM } from "../hooks/useManageLLM";
import SharedInputs from "../components/SharedInputs/sharedInputs";
import InputsForAllExceptLink from "../components/SharedInputs/InputsForAllExceptLink";
import { NavLink, useParams } from "react-router-dom";
import FormButtons from "../components/FormButtons/formButtons";
import ChannelBadge from "../components/ChannelBadge";
import { AuthorizationContext } from '../context/authorizationContext';
import { markCaptionsFetching, isCaptionsFetching } from "../utils/youtubeCaptionsFetchStatus";

// Map of every action on a YouTube document's text (docs/youtube-text-workflow.md; the repository is public).
const TEXT_WORKFLOW_DOC_URL = "https://github.com/ziutus/ai_assistant_lenie/blob/main/docs/youtube-text-workflow.md";

const Youtube = () => {
  const { id } = useParams();
  const { selectedDocumentType, selectedDocumentState, apiKey, apiUrl } = React.useContext(AuthorizationContext);

  React.useEffect(() => {
    if (id) {
      handleGetLinkByID(id).then(() => null);
    }
  }, [id]);
  const formik: any = useFormik({
    initialValues: {
      id: "",
      byline: "",
      source: "",
      language: "",
      url: "",
      tags: "",
      title: "",
      document_type: "youtube",
      summary: "",
      text: "",
      processing_status: "",
      processing_error_code: "",
      chapter_list: "",
      outline_md: "",
      note: "",
      next_id: null,
      previous_id: null,
      next_type: "",
      previous_type: "",
    },
    onSubmit: () => {},
  });

  const {
    message,
    errorDetails,
    isError,
    isLoading,
    handleGetPageByUrl,
    handleSaveWebsiteNext,
    handleSaveWebsiteToCorrect,
    handleGetLinkByID,
    handleGetEntryToReview,
    handleRemoveNotNeededText,
    handleYoutubeRetryCaptions,
  } = useManageLLM({
    formik, selectedDocumentType, selectedDocumentState
  });

  const descriptionLength = String(formik.values.video_description || "").trim().length;
  const hasDescription = descriptionLength > 0;
  const chapterCount = String(formik.values.chapter_list || "").split(/\r?\n/).filter((line) => line.trim()).length;
  const transcriptMissing = !String(formik.values.text || "").trim();
  // Paragraphization is deliberately constrained to imported Markdown
  // chapters, so the model can only add whitespace within a known section.
  const hasMarkdownChapters = /^## .+/m.test(String(formik.values.text || ""));
  // A chapter that still has its imported single-block body yields one heading
  // block and one body block; paragraphization adds more blocks per chapter.
  const textBlocks = String(formik.values.text || "").split(/\n{2,}/).map((block) => block.trim()).filter(Boolean);
  const headingBlocks = textBlocks.filter((block) => /^#{1,2} /.test(block)).length;
  const paragraphBlocks = textBlocks.length - headingBlocks;
  const alreadyParagraphized = hasMarkdownChapters && paragraphBlocks > headingBlocks;
  const canFetchCaptions = Boolean(id) && transcriptMissing
    && ["URL_ADDED", "NEED_TRANSCRIPTION", "TEMPORARY_ERROR", "READY_FOR_EMBEDDING"].includes(formik.values.processing_status);
  const showChapterEditor = Boolean(id) && hasMarkdownChapters && /^## /m.test(String(formik.values.text || ""));
  const [chapterEditorBusy, setChapterEditorBusy] = React.useState(false);
  const [captionMessage, setCaptionMessage] = React.useState("");
  const [paragraphizing, setParagraphizing] = React.useState(false);
  const [paragraphMessage, setParagraphMessage] = React.useState("");
  const [applyingOutline, setApplyingOutline] = React.useState(false);
  const [outlineChaptersMessage, setOutlineChaptersMessage] = React.useState("");
  const hasOutline = Boolean(String(formik.values.outline_md || "").trim());
  const [refetchingDescription, setRefetchingDescription] = React.useState(false);
  const [descriptionMessage, setDescriptionMessage] = React.useState("");
  // Covers the case where the fetch was triggered from /list (or another tab)
  // and this page was opened while it's still running — see
  // utils/youtubeCaptionsFetchStatus.ts for why a plain isLoading flag here
  // isn't enough.
  const [fetchingElsewhere, setFetchingElsewhere] = React.useState(false);

  React.useEffect(() => {
    if (!id || !isCaptionsFetching(id)) {
      setFetchingElsewhere(false);
      return;
    }
    setFetchingElsewhere(true);
    const interval = setInterval(() => {
      if (!isCaptionsFetching(id)) {
        clearInterval(interval);
        setFetchingElsewhere(false);
        handleGetLinkByID(id).then(() => null);
      }
    }, 2000);
    return () => clearInterval(interval);
  }, [id]);

  const fetchCaptions = async () => {
    if (!id) return;
    setCaptionMessage("");
    markCaptionsFetching(id, true);
    let result;
    try {
      result = await handleYoutubeRetryCaptions(id, { localMessage: true });
    } finally {
      markCaptionsFetching(id, false);
    }
    if ("error" in result) {
      setCaptionMessage(`Nie udało się pobrać napisów: ${result.error}`);
      return;
    }
    await handleGetLinkByID(id);
    if (result.processing_status === "NEED_MANUAL_REVIEW") {
      setCaptionMessage("Napisy zostały pobrane przez Webshare. Transkrypcja jest gotowa do przeglądu.");
    } else {
      setCaptionMessage(`Nie pobrano transkrypcji. Stan: ${result.processing_status}${result.processing_error_code ? ` (${result.processing_error_code})` : ""}.`);
    }
  };

  const refetchDescription = async () => {
    if (!id) return;
    setRefetchingDescription(true);
    setDescriptionMessage("");
    try {
      const response = await axios.post(
        `${apiUrl}/website_youtube_refetch_description`,
        { id },
        {
          headers: { "Content-Type": "application/json", "x-api-key": `${apiKey}` },
          timeout: 60000,
        },
      );
      await handleGetLinkByID(id);
      setDescriptionMessage(response.data.message);
    } catch (error: any) {
      const detail = error.response?.data?.message || error.message;
      setDescriptionMessage(`Nie udało się pobrać opisu: ${detail}`);
    } finally {
      setRefetchingDescription(false);
    }
  };

  const paragraphizeTranscript = async () => {
    if (!hasMarkdownChapters) return;
    if (!id || !window.confirm("Podzielić transkrypcję na akapity tematyczne przy użyciu Bielika? Tekst nie będzie parafrazowany.")) return;
    setParagraphizing(true);
    setParagraphMessage("");
    try {
      const response = await axios.post(
        `${apiUrl}/document/${id}/paragraphize_transcript`,
        {},
        {
          headers: { "Content-Type": "application/json", "x-api-key": `${apiKey}` },
          timeout: 240000,
        },
      );
      await handleGetLinkByID(id);
      setParagraphMessage(`Gotowe: ${response.data.paragraph_count} akapitów w ${response.data.chapter_count} rozdziałach (${response.data.model_calls} wywołań Bielika).`);
    } catch (error: any) {
      const detail = error.response?.data?.message || error.message;
      setParagraphMessage(`Nie udało się podzielić transkrypcji: ${detail}`);
    } finally {
      setParagraphizing(false);
    }
  };

  const applyOutlineChapters = async () => {
    if (!id || hasMarkdownChapters) return;
    if (!window.confirm("Zastosować spis treści jako rozdziały? Do transkrypcji zostaną dodane nagłówki, tekst się nie zmieni.")) return;
    setApplyingOutline(true);
    setOutlineChaptersMessage("");
    try {
      const response = await axios.post(
        `${apiUrl}/document/${id}/apply_outline_chapters`,
        {},
        { headers: { "Content-Type": "application/json", "x-api-key": `${apiKey}` }, timeout: 60000 },
      );
      await handleGetLinkByID(id);
      const dropped = response.data.dropped?.length ? `, pominięto: ${response.data.dropped.join(", ")}` : "";
      const stale = response.data.has_analysis_runs ? ". Istniejące analizy chunków dotyczą starego podziału" : "";
      setOutlineChaptersMessage(`Gotowe: ${response.data.chapter_count} rozdziałów${dropped}${stale}.`);
    } catch (error: any) {
      const detail = error.response?.data?.message || error.message;
      setOutlineChaptersMessage(`Nie udało się dodać rozdziałów: ${detail}`);
    } finally {
      setApplyingOutline(false);
    }
  };

  return (
    <div>
      <h2 style={{ marginBottom: "10px" }}>
        Youtube<ChannelBadge channel={formik.values.byline} style={{ marginLeft: 8, verticalAlign: "middle" }} />
      </h2>
      <div style={{ marginBottom: 10, fontSize: "0.9em", display: "flex", flexWrap: "wrap", gap: "4px 16px" }}>
        {id && <NavLink to={`/llm-costs?document_id=${id}`} style={{ color: "#0369a1" }}>💰 Koszty i etapy LLM</NavLink>}
        <a href={TEXT_WORKFLOW_DOC_URL} target="_blank" rel="noopener noreferrer" style={{ color: "#0369a1" }}>
          📖 Flow pracy z tekstem (dokumentacja)
        </a>
      </div>
      {id && (
        <AnalysisProgressBar apiUrl={apiUrl} apiKey={apiKey} docId={id}
          refreshKey={`${formik.values.text?.length ?? 0}|${formik.values.chapter_list?.length ?? 0}|${isLoading || chapterEditorBusy}`} />
      )}
      <form onSubmit={formik.handleSubmit} style={{ maxWidth: "800px" }}>
        {id && (
          <>
          <CollapsibleSection key={String(hasDescription)} title="Opis filmu" defaultOpen={!hasDescription}>
            <div style={{ marginTop: 6, color: "#475569" }}>
              Pobiera aktualny opis z YouTube i wyciąga z niego spis rozdziałów (linie w formacie „0:00 Tytuł”). Nadpisuje pole „Chapter list” poniżej, jeśli znajdzie co najmniej dwa znaczniki czasu{hasDescription ? " — ponowne pobranie zastąpi obecną listę rozdziałów" : ""}.
            </div>
            {hasDescription && (
              <div style={{ marginTop: 6, color: "#166534" }}>
                ✓ Opis zapisany ({descriptionLength} znaków), {chapterCount > 0 ? `rozdziałów: ${chapterCount}` : "brak spisu rozdziałów"}
              </div>
            )}
            {!hasDescription && <button type="button" className="button" style={{ marginTop: 10 }} onClick={refetchDescription} disabled={refetchingDescription || isLoading}>
              {refetchingDescription ? "Pobieram opis…" : hasDescription ? "Pobierz opis ponownie (odśwież z YouTube)" : "Pobierz opis z YouTube"}
            </button>}
            {descriptionMessage && <div style={{ marginTop: 8 }}>{descriptionMessage}</div>}
          </CollapsibleSection>
          {hasDescription && <button type="button" className="button" style={{ marginTop: 10 }} onClick={refetchDescription} disabled={refetchingDescription || isLoading}>
              {refetchingDescription ? "Pobieram opis…" : hasDescription ? "Pobierz opis ponownie (odśwież z YouTube)" : "Pobierz opis z YouTube"}
            </button>}
          </>
        )}
        {formik.values.outline_md?.trim() && (
          <details style={{ marginBottom: 14 }}>
            <summary style={{ cursor: "pointer" }}>Spis treści (AI)</summary>
            {renderMarkdown(formik.values.outline_md, [])}
          </details>
        )}
        {/* A transcript that already has chapters (from the description's timestamps) is
            chunked from them; the AI outline matters only when there are none. */}
        {id && !transcriptMissing && !hasMarkdownChapters && !formik.values.outline_md?.trim() && (
          <div style={{ marginBottom: 14, color: "#667" }}>
            Brak spisu treści (AI).
            <SkillCommand command={`/lenie-youtube-outline ${id}`}>
              Skill wygeneruje spis treści tematów i zapisze go po Twojej akceptacji.
            </SkillCommand>
          </div>
        )}
        {id && transcriptMissing && (
          <section style={{ marginBottom: 14, padding: 12, border: "1px solid #cbd5e1", borderRadius: 6, background: "#f8fafc" }}>
            <strong>Transkrypcja nie jest jeszcze dostępna.</strong>
            <div style={{ marginTop: 6, color: "#475569" }}>
              Stan: {formik.values.processing_status || "brak"}
              {formik.values.processing_error_code && ` · ${formik.values.processing_error_code}`}
            </div>
            {fetchingElsewhere ? (
              <div style={{ marginTop: 10, color: "#0369a1" }}>⏳ Pobieram napisy… (uruchomione z listy dokumentów)</div>
            ) : canFetchCaptions && (
              <button type="button" className="button" style={{ marginTop: 10 }} onClick={fetchCaptions} disabled={isLoading}>
                {isLoading
                  ? "Pobieram napisy…"
                  : formik.values.processing_status === "URL_ADDED"
                    ? "Pobierz transkrypcję (napisy przez Webshare)"
                    : "Spróbuj pobrać napisy ponownie"}
              </button>
            )}
            {captionMessage && <div style={{ marginTop: 8 }}>{captionMessage}</div>}
          </section>
        )}
        {id && !transcriptMissing && !hasMarkdownChapters && (
          <TranscriptChaptersSuggest key={id} docId={id} disabled={isLoading}
            onBusyChange={setChapterEditorBusy} onSaved={async () => {
            await handleGetLinkByID(id);
            setParagraphMessage("Zapisano rozdziały.");
          }} />
        )}
        {id && !transcriptMissing && (
          <CollapsibleSection key={String(hasMarkdownChapters)} title="Formatowanie transkrypcji" defaultOpen={!hasMarkdownChapters}>
            <div style={{ marginTop: 6, color: "#475569" }}>
              Bielik wskaże granice akapitów w obrębie istniejących rozdziałów. Zmieni wyłącznie odstępy między zdaniami{alreadyParagraphized ? ". Ponowne uruchomienie jest zwykle zbędne i zużywa wywołania modelu" : ""}.
            </div>
            {alreadyParagraphized && (
              <div style={{ marginTop: 6, color: "#166534" }}>
                ✓ Transkrypcja jest już podzielona na akapity ({paragraphBlocks} akapitów w {headingBlocks} rozdziałach)
              </div>
            )}
            {!hasMarkdownChapters && (
              <div role="status" style={{ marginTop: 8, color: "#92400e" }}>
                Nie można jeszcze podzielić transkrypcji na akapity: nie ma w niej rozdziałów. Użyj sekcji „Podział na rozdziały (AI)” powyżej albo zaimportuj rozdziały z ręcznie podanej listy czasowej, z co najmniej dwóch znaczników czasu w opisie filmu YouTube albo ze spisu treści (AI) z zatwierdzonymi kotwicami (skill <code>/lenie-youtube-outline</code>).
              </div>
            )}
            {!hasMarkdownChapters && hasOutline && (
              <div style={{ marginTop: 8 }}>
                <button type="button" className="button" onClick={applyOutlineChapters} disabled={applyingOutline || isLoading}>
                  {applyingOutline ? "Dodaję rozdziały…" : "Zastosuj spis treści jako rozdziały"}
                </button>
              </div>
            )}
            {outlineChaptersMessage && <div style={{ marginTop: 8 }}>{outlineChaptersMessage}</div>}
            <button type="button" className="button" style={{ marginTop: 10 }} onClick={paragraphizeTranscript} disabled={!hasMarkdownChapters || paragraphizing || isLoading}>
              {paragraphizing ? "Dzielę na akapity…" : alreadyParagraphized ? "Podziel na akapity ponownie (Bielik)" : "Podziel transkrypcję na akapity (Bielik)"}
            </button>
            {paragraphMessage && <div style={{ marginTop: 8 }}>{paragraphMessage}</div>}
          </CollapsibleSection>
        )}
        {id && showChapterEditor && (
          <ChapterBoundariesPanel key={id} docId={id} defaultOpen disabled={isLoading || paragraphizing}
            onBusyChange={setChapterEditorBusy}
            onSaved={() => handleGetLinkByID(id)} />
        )}
        <SharedInputs
          formik={formik}
          isLoading={isLoading}
          handleGetLinkByID={(id: any) => handleGetLinkByID(id, true)}
          handleGetEntryToReview={handleGetEntryToReview}
          handleGetPageByUrl={handleGetPageByUrl}
        />
        <InputsForAllExceptLink
          hideText={showChapterEditor}
          formik={formik}
          isLoading={isLoading}
          handleRemoveNotNeededText={handleRemoveNotNeededText}
        />
        <FormButtons
          message={message}
          errorDetails={errorDetails}
          formik={formik}
          isError={isError}
          isLoading={isLoading || chapterEditorBusy}
          handleSaveWebsiteNext={handleSaveWebsiteNext}
          handleSaveWebsiteToCorrect={handleSaveWebsiteToCorrect}
        />
      </form>
    </div>
  );
};

export default Youtube;
