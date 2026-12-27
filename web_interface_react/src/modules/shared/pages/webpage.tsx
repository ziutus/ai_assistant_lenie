import React from "react";
import { useFormik } from "formik";
import { useManageLLM } from "../hooks/useManageLLM";
import SharedInputs from "../components/SharedInputs/sharedInputs";
import InputsForAllExceptLink from "../components/SharedInputs/InputsForAllExceptLink";
import { useParams } from "react-router-dom";
import FormButtons from "../components/FormButtons/formButtons";
import DocumentLinksPanel from "../components/DocumentLinksPanel/documentLinksPanel";
import DocumentImagesPanel from "../components/DocumentImagesPanel/documentImagesPanel";
import AnalysisProgressBar from "../components/AnalysisProgressBar/analysisProgressBar";
import NextStageButton from "../components/NextStageButton/nextStageButton";
import { AuthorizationContext } from '../context/authorizationContext';
import axios from "axios";
import DocumentEditorSwitch from "../components/DocumentEditorSwitch";
import ArticlePreparationPanel from "../components/ArticlePreparationPanel/articlePreparationPanel";

const Webpage = ({ content = false, documentType = "webpage" }: { content?: boolean; documentType?: "webpage" | "text" | "recipe" }) => {
  const { id } = useParams();
  const { selectedDocumentType, selectedDocumentState, apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const [reopening, setReopening] = React.useState(false);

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
      document_type: documentType,
      summary: "",
      text: "",
      text_md: "",
      paywall: false,
      requires_login: false,
      processing_status: "",
      processing_error_code: "",
      chapter_list: "",
      note: "",
      ingested_at: "",
      published_on: "",
      published_on_method: "",
      next_id: null,
      previous_id: null,
      next_type: "",
      previous_type: "",
      embeddings_count: 0,
      approved_chunks_count: 0,
      analysis_run_id: null,
      analysis_chunks_count: 0,
      pending_chunks_count: 0,
      content_locked: false,
    },
    onSubmit: () => {},
  });

  const {
    message,
    errorDetails,
    isError,
    isLoading,
    handleDeleteDocumentNext,
    handleGetPageByUrl,
    handleSaveWebsiteNext,
    handleSaveWebsiteToCorrect,
    handleGetLinkByID,
    handleGetEntryToReview,
  } = useManageLLM({
    formik, selectedDocumentType, selectedDocumentState, section: content ? "content" : "metadata"
  });

  // Saving the text can drop images whose [imgN] marker was deleted (backend
  // prunes document_images) — reload the "Ilustracje" panel when a load/save ends.
  const [imagesRefresh, setImagesRefresh] = React.useState(0);
  const wasLoading = React.useRef(false);
  React.useEffect(() => {
    if (wasLoading.current && !isLoading) setImagesRefresh((n) => n + 1);
    wasLoading.current = isLoading;
  }, [isLoading]);

  const formatIngestedAt = (value: string | null | undefined) => {
    if (!value) return "brak danych";
    const parsed = new Date(value.includes("T") ? value : value.replace(" ", "T"));
    return Number.isNaN(parsed.getTime())
      ? value
      : parsed.toLocaleString("pl-PL", { dateStyle: "medium", timeStyle: "short" });
  };
  const publicationMethodLabels: Record<string, string> = {
    html: "metadane strony",
    llm: "analiza treści",
    manual: "ręcznie",
    relative: "data względna",
  };
  const contentLocked = Boolean(formik.values.content_locked || Number(formik.values.embeddings_count) > 0);
  const isArticle = formik.values.document_type === "webpage";
  const editorPath = `/${documentType}/${id}`;
  const pageBusy = isLoading || reopening;
  const refreshKey = `${isLoading}|${reopening}`;
  const saveEdits = () => handleSaveWebsiteToCorrect(formik.values);
  const documentLoaded = Boolean(!id || String(formik.values.id) === id);
  const beforeNavigate = async () => (content && contentLocked) || !formik.dirty || await saveEdits();
  const markdown = String(formik.values.text_md || formik.values.text || "");
  const approveMarkdown = async (): Promise<boolean> => {
    if (pageBusy || contentLocked || !formik.values.id || !markdown.trim()) return false;
    return handleSaveWebsiteToCorrect({ ...formik.values, text_md: markdown }, true);
  };
  const markdownApproved = ["MD_SIMPLIFIED", "READY_FOR_EMBEDDING", "EMBEDDING_EXIST"]
    .includes(String(formik.values.processing_status));

  const deleteDocument = () => {
    if (pageBusy || !formik.values.id) return;
    if (window.confirm(`Usunąć cały dokument „${formik.values.title || formik.values.id}”? Tej operacji nie można cofnąć.`)) {
      void handleDeleteDocumentNext(formik.values);
    }
  };

  const reopenForEditing = async () => {
    if (!id || !window.confirm(
      "Otworzyć dokument ponownie do edycji? Chunki, embeddingi, encje i pozostałe analizy zostaną usunięte i trzeba będzie wykonać proces od początku.",
    )) return;
    setReopening(true);
    try {
      await axios.post(`${apiUrl}/document/${id}/reopen_editing`, {}, {
        headers: { "Content-Type": "application/json", "x-api-key": `${apiKey}` },
      });
      await handleGetLinkByID(id);
    } finally {
      setReopening(false);
    }
  };

  return (
    <div>
      <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12, marginBottom: "10px" }}>
        <h2 style={{ margin: 0 }}>{content ? "Treść" : "Metadane"}{formik.values.title ? ` · ${formik.values.title}` : ""}</h2>
        {id && !content && (
          <div style={{
            display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center",
            padding: "5px 10px", border: "1px solid #e2e8f0",
            borderRadius: 6, background: "#f8fafc", fontSize: "0.84em", color: "#475569",
          }}>
            <span>
              Dodano do Lenie: <strong>{formatIngestedAt(formik.values.ingested_at)}</strong>
            </span>
            <span>
              Opublikowano: <strong>{formik.values.published_on || "nie wykryto"}</strong>
              {formik.values.published_on_method && (
                <small style={{ marginLeft: 5, color: "#64748b" }}>
                  ({publicationMethodLabels[formik.values.published_on_method]
                    ?? formik.values.published_on_method})
                </small>
              )}
            </span>
          </div>
        )}
        {id && (content || !isArticle
          ? <DocumentEditorSwitch editorPath={editorPath} content={content} dirty={formik.dirty}
              disabled={pageBusy || !documentLoaded} beforeNavigate={beforeNavigate} />
          : <NextStageButton apiUrl={apiUrl} apiKey={apiKey} docId={id} page="editor" editorPath={editorPath}
              disabled={pageBusy || !documentLoaded} saveBeforeContinue={formik.dirty ? beforeNavigate : undefined} />)}
        {id && !content && (
          <button type="button" className="button" disabled={pageBusy || !documentLoaded}
            onClick={deleteDocument} style={{ marginLeft: "auto", backgroundColor: "#b91c1c" }}>
            Usuń dokument
          </button>
        )}
      </div>
      {id && isArticle && <AnalysisProgressBar apiUrl={apiUrl} apiKey={apiKey} docId={id}
        page={content ? "content" : "editor"} editorPath={editorPath}
        refreshKey={refreshKey} disabled={pageBusy || !documentLoaded} beforeNavigate={beforeNavigate}
        beforeMarkDone={!content ? beforeNavigate : undefined}
        stageActions={{ cleanup: null }} />}
      <form onSubmit={formik.handleSubmit} style={{ width: "min(1600px, calc(100vw - 48px))", maxWidth: "100%" }}>
        {content && isArticle && !contentLocked && !markdownApproved && markdown.trim() && (
          <div role="status" style={{ marginBottom: 12, fontSize: "0.9em", color: "#475569" }}>
            Etap „Czyszczenie tekstu” czeka na zatwierdzenie: sprawdź tekst, a potem użyj „Zatwierdź Markdown i dalej”.
          </div>
        )}
        {content && contentLocked && (
          <div style={{
            marginBottom: 12, padding: 10, borderRadius: 6,
            border: "1px solid #f59e0b", background: "#fffbeb", color: "#92400e",
          }}>
            Dokument ma embeddingi. Treść i dane pochodne są zablokowane. Aby ją zmienić,
            otwórz dokument ponownie do edycji i wykonaj cały proces od początku.
            <button type="button" className="button" onClick={reopenForEditing} disabled={pageBusy}>
              {reopening ? "Otwieram…" : "Otwórz ponownie do edycji"}
            </button>
          </div>
        )}
        {content && !contentLocked
          && !formik.values.text_md
          && formik.values.processing_status === "NEED_CLEAN_MD" && (
          <div style={{
            marginBottom: 12, padding: 10, borderRadius: 6,
            border: "1px solid #93c5fd", background: "#eff6ff", color: "#1e40af",
          }}>
            Trwa pobieranie i ekstrakcja treści strony.
            <button type="button" className="button" disabled={pageBusy} onClick={() => id && handleGetLinkByID(id)}>
              Odśwież treść
            </button>
          </div>
        )}
        {content && formik.values.processing_error_code === "ERROR_DOWNLOAD" && (
          <div style={{
            marginBottom: 12, padding: 10, borderRadius: 6,
            border: "1px solid #fca5a5", background: "#fef2f2", color: "#991b1b",
          }}>
            Nie udało się pobrać treści tej strony (możliwe logowanie lub blokada bota).
            Otwórz stronę w przeglądarce i prześlij ją wtyczką Lenie — treść zostanie
            uzupełniona.
          </div>
        )}
        <fieldset disabled={pageBusy || !documentLoaded || (content && contentLocked)}
          style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
          {!content && <SharedInputs metadataOnly
            formik={formik}
            isLoading={pageBusy}
            handleGetLinkByID={(value) => handleGetLinkByID(value, true)}
            handleGetEntryToReview={handleGetEntryToReview}
            handleGetPageByUrl={handleGetPageByUrl}
          />}
          {id && isArticle && documentLoaded &&
            <ArticlePreparationPanel key={id} section={content ? "content" : "metadata"} formik={formik} />}
          <InputsForAllExceptLink
            section={content ? "content" : "metadata"}
            formik={formik}
            isLoading={pageBusy || (content && contentLocked)}
            showCleanText={content && isArticle}
            onSaveText={handleSaveWebsiteToCorrect}
          />
          <FormButtons
            saveOnly={isArticle || !content}
            saveLabel={content ? "Zapisz edycje tekstu" : "Zapisz metadane"}
            afterSaveButton={id && !content && (isArticle
              ? <NextStageButton apiUrl={apiUrl} apiKey={apiKey} docId={id} page="editor" editorPath={editorPath}
                  disabled={pageBusy || !documentLoaded} saveBeforeContinue={formik.dirty ? beforeNavigate : undefined} />
              : <DocumentEditorSwitch editorPath={editorPath} content={false} dirty={formik.dirty}
                  disabled={pageBusy || !documentLoaded} beforeNavigate={beforeNavigate} />)
              || (id && isArticle && content && !contentLocked && (
              <NextStageButton key={id} apiUrl={apiUrl} apiKey={apiKey} docId={id} page="content" editorPath={editorPath}
                refreshKey={refreshKey} disabled={pageBusy || !documentLoaded || !markdown.trim()}
                continueLabel="Zatwierdź Markdown i dalej"
                saveBeforeContinue={markdownApproved ? (formik.dirty ? beforeNavigate : undefined) : approveMarkdown} />
              ))}
            message={message}
            errorDetails={errorDetails}
            formik={formik}
            isError={isError}
            isLoading={pageBusy}
            handleSaveWebsiteNext={handleSaveWebsiteNext}
            handleSaveWebsiteToCorrect={handleSaveWebsiteToCorrect}
          />
        </fieldset>
      </form>
      {id && content && <DocumentImagesPanel docId={id} refreshKey={imagesRefresh} />}
      {id && !content && <DocumentLinksPanel docId={id} />}
    </div>
  );
};

export default Webpage;
