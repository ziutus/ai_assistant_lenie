import React from "react";
import AnalysisProgressBar from "../components/AnalysisProgressBar/analysisProgressBar";
import { useFormik } from "formik";
import { useManageLLM } from "../hooks/useManageLLM";
import SharedInputs from "../components/SharedInputs/sharedInputs";
import InputsForAllExceptLink from "../components/SharedInputs/InputsForAllExceptLink";
import { useParams } from "react-router-dom";
import FormButtons from "../components/FormButtons/formButtons";
import { AuthorizationContext } from '../context/authorizationContext';

const Movie = () => {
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
    handleRemoveNotNeededText,
  } = useManageLLM({
    formik, selectedDocumentType, selectedDocumentState
  });

  // With chapters the text is edited chapter by chapter (/chapters/:id), as for YouTube.
  const hasMarkdownChapters = Boolean(id) && /^## /m.test(String(formik.values.text || ""));

  return (
    <div>
      <h2 style={{ marginBottom: "10px" }}>Movie</h2>
      {id && (
        <AnalysisProgressBar apiUrl={apiUrl} apiKey={apiKey} docId={id} page="editor"
          refreshKey={`${formik.values.text?.length ?? 0}|${formik.values.chapter_list?.length ?? 0}|${isLoading}`} />
      )}
      <form onSubmit={formik.handleSubmit} style={{ maxWidth: "800px" }}>
        <SharedInputs
          formik={formik}
          isLoading={isLoading}
          handleGetLinkByID={(id: any) => handleGetLinkByID(id, true)}
          handleGetEntryToReview={handleGetEntryToReview}
          handleGetPageByUrl={handleGetPageByUrl}
        />
        <InputsForAllExceptLink
          hideText={hasMarkdownChapters}
          formik={formik}
          isLoading={isLoading}
          handleRemoveNotNeededText={handleRemoveNotNeededText}
        />

        <FormButtons
          message={message}
          errorDetails={errorDetails}
          formik={formik}
          isError={isError}
          isLoading={isLoading}
          handleSaveWebsiteNext={handleSaveWebsiteNext}
          handleSaveWebsiteToCorrect={handleSaveWebsiteToCorrect}
        />
      </form>
    </div>
  );
};

export default Movie;
