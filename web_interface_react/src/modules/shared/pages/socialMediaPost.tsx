import DocumentEditorSwitch from "../components/DocumentEditorSwitch";
import React from "react";
import { useFormik } from "formik";
import { useManageLLM } from "../hooks/useManageLLM";
import SharedInputs from "../components/SharedInputs/sharedInputs";
import InputsForAllExceptLink from "../components/SharedInputs/InputsForAllExceptLink";
import { useParams } from "react-router-dom";
import FormButtons from "../components/FormButtons/formButtons";
import DocumentLinksPanel from "../components/DocumentLinksPanel/documentLinksPanel";
import { AuthorizationContext } from '../context/authorizationContext';

const SocialMediaPost = ({ content = false }: { content?: boolean }) => {
  const { id } = useParams();
  const { selectedDocumentType, selectedDocumentState} = React.useContext(AuthorizationContext);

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
      document_type: "social_media_post",
      social_platform: "",
      summary: "",
      text: "",
      text_md: "",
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

  const editorPath = `/social_media_post/${id}`;
  const documentLoaded = !id || String(formik.values.id) === id;
  const contentLocked = Boolean(formik.values.content_locked || Number(formik.values.embeddings_count) > 0);
  const beforeNavigate = async () => (content && contentLocked) || !formik.dirty
    || await handleSaveWebsiteToCorrect(formik.values);

  return (
    <div>
      <h2 style={{ marginBottom: "10px" }}>
        Post społecznościowy{formik.values.social_platform ? ` (${formik.values.social_platform})` : ""} · {content ? "Treść" : "Metadane"}
      </h2>
      {id && <DocumentEditorSwitch editorPath={editorPath} content={content} dirty={formik.dirty}
        disabled={isLoading || !documentLoaded} beforeNavigate={beforeNavigate} />}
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
          <InputsForAllExceptLink
            formik={formik}
            isLoading={isLoading}
            section={content ? "content" : "metadata"}
          />

          <FormButtons
            saveOnly={!content}
            saveLabel={content ? "Zapisz treść" : "Zapisz metadane"}
            afterSaveButton={id && !content && <DocumentEditorSwitch editorPath={editorPath} content={false}
              dirty={formik.dirty} disabled={isLoading || !documentLoaded} beforeNavigate={beforeNavigate} />}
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
      {id && !content && <DocumentLinksPanel docId={id} />}
    </div>
  );
};

export default SocialMediaPost;
