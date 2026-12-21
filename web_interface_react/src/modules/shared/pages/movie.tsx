import DocumentEditorSwitch from "../components/DocumentEditorSwitch";
import NextStageButton from "../components/NextStageButton/nextStageButton";
import React from "react";
import AnalysisProgressBar from "../components/AnalysisProgressBar/analysisProgressBar";
import { useFormik } from "formik";
import { useManageLLM } from "../hooks/useManageLLM";
import SharedInputs from "../components/SharedInputs/sharedInputs";
import InputsForAllExceptLink from "../components/SharedInputs/InputsForAllExceptLink";
import { NavLink, useParams } from "react-router-dom";
import FormButtons from "../components/FormButtons/formButtons";
import { AuthorizationContext } from '../context/authorizationContext';

const Movie = ({ content = false }: { content?: boolean }) => {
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
      document_type: "movie",
      summary: "",
      text: "",
      processing_status: "",
      processing_error_code: "",
      chapter_list: "",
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
  } = useManageLLM({
    formik, selectedDocumentType, selectedDocumentState, section: content ? "content" : "metadata"
  });

  const editorPath = `/movie/${id}`;
  const documentLoaded = !id || String(formik.values.id) === id;
  const contentLocked = Boolean(formik.values.content_locked || Number(formik.values.embeddings_count) > 0);
  const beforeNavigate = async () => (content && contentLocked) || !formik.dirty
    || await handleSaveWebsiteToCorrect(formik.values);

  // With chapters the text is edited chapter by chapter (/chapters/:id), as for YouTube.
  const hasMarkdownChapters = Boolean(id) && /^## /m.test(String(formik.values.text || ""));

  return (
    <div>
      <h2 style={{ marginBottom: "10px" }}>Film · {content ? "Treść" : "Metadane"}</h2>
      {id && (content
        ? <DocumentEditorSwitch editorPath={editorPath} content
            disabled={isLoading || !documentLoaded} beforeNavigate={beforeNavigate} />
        : <NextStageButton apiUrl={apiUrl} apiKey={apiKey} docId={id} page="editor" editorPath={editorPath}
            disabled={isLoading || !documentLoaded} saveBeforeContinue={formik.dirty ? beforeNavigate : undefined} />)}
      {id && (
        <AnalysisProgressBar apiUrl={apiUrl} apiKey={apiKey} docId={id} page={content ? "content" : "editor"} editorPath={editorPath}
          beforeMarkDone={!content ? beforeNavigate : undefined}
          disabled={isLoading || !documentLoaded} beforeNavigate={beforeNavigate}
          refreshKey={`${formik.values.text?.length ?? 0}|${formik.values.chapter_list?.length ?? 0}|${isLoading}`} />
      )}
      <form onSubmit={formik.handleSubmit} style={{ maxWidth: "800px" }}>
        {content && contentLocked && <p>Dokument ma embeddingi. Edycja treści jest zablokowana.</p>}
        <fieldset disabled={isLoading || !documentLoaded || (content && contentLocked)}
          style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
          {!content && <SharedInputs metadataOnly
            formik={formik}
            isLoading={isLoading}
            handleGetLinkByID={(id: any) => handleGetLinkByID(id, true)}
            handleGetEntryToReview={handleGetEntryToReview}
            handleGetPageByUrl={handleGetPageByUrl}
          />}
          {content && hasMarkdownChapters && <p><NavLink to={`/chapters/${id}`}>Edytuj tekst według rozdziałów →</NavLink></p>}
          <InputsForAllExceptLink
            hideText={hasMarkdownChapters}
            formik={formik}
            isLoading={isLoading}
            section={content ? "content" : "metadata"}
          />

          <FormButtons
            saveOnly={!content}
            saveLabel={content ? "Zapisz treść" : "Zapisz metadane"}
            afterSaveButton={id && !content && <NextStageButton apiUrl={apiUrl} apiKey={apiKey} docId={id}
              page="editor" editorPath={editorPath} disabled={isLoading || !documentLoaded}
              saveBeforeContinue={formik.dirty ? beforeNavigate : undefined} />}
            message={message}
            errorDetails={errorDetails}
            formik={formik}
            isError={isError}
            isLoading={isLoading}
            handleSaveWebsiteNext={handleSaveWebsiteNext}
            handleSaveWebsiteToCorrect={handleSaveWebsiteToCorrect}
          />
        </fieldset>
      </form>
    </div>
  );
};

export default Movie;
