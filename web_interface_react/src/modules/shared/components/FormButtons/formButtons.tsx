import React from "react";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { isTranscriptType } from "../../utils/transcriptTypes";

interface FormButtonsProps {
  message: string;
  /** Collapsed technical block under an error message (`useManageLLM().errorDetails`). */
  errorDetails?: string;
  formik: any;
  isError: boolean;
  isLoading: boolean;
  // `destination` is only used for YouTube documents: "chapters" (next stage of the flow), "ner" or "chunks".
  handleSaveWebsiteNext: (values: any, destination?: "ner" | "chunks" | "chapters") => void;
  handleSaveWebsiteToCorrect: (values: any) => void;
  handleDeleteDocumentNext?: (values: any) => void;
  saveOnly?: boolean;
  afterSaveButton?: React.ReactNode;
  saveLabel?: string;
}

const FormButtons = ({
  message,
  errorDetails,
  formik,
  isError,
  isLoading,
  handleSaveWebsiteNext,
  handleSaveWebsiteToCorrect,
  handleDeleteDocumentNext,
  saveOnly = false,
  afterSaveButton,
  saveLabel = "Zapisz",

}: FormButtonsProps) => {
  return (
    <>
      <button
        type="button"
        disabled={isLoading}
        style={{ marginRight: "15px" }}
        className={"button"}
        onClick={() => handleSaveWebsiteToCorrect(formik.values)}
      >
        {saveLabel}
      </button>
      {afterSaveButton}
      {!saveOnly && <button
        type="button"
        disabled={isLoading || (isTranscriptType(formik.values.document_type) && !String(formik.values.text || "").trim())}
        style={{ marginRight: "15px" }}
        className={"button"}
        onClick={() => handleSaveWebsiteNext(formik.values, isTranscriptType(formik.values.document_type) ? "chapters" : "ner")}
      >
        {formik.values.document_type === "webpage"
          ? "Zatwierdź Markdown i przejdź do chunków"
          : isTranscriptType(formik.values.document_type)
            ? "Zapisz i przejdź dalej: poprawienie rozdziałów →"
            : "Zapisz jako gotowy i przejdź dalej"}
      </button>}
      {!saveOnly && handleDeleteDocumentNext && <button
        type="button"
        disabled={isLoading}
        style={{ marginRight: "15px" }}
        className={"button"}
        onClick={() => handleDeleteDocumentNext?.(formik.values)}
      >
        Usuń
      </button>}

      {isLoading && (
        <div className="loader" style={{ marginTop: "10px" }}></div>
      )}
      {message && (
        <p className={isError ? "errorText" : ""} style={{ marginTop: "10px" }}>
          {message}
        </p>
      )}
      {message && isError && errorDetails && <RequestErrorDetails details={errorDetails} />}
    </>
  );
};

export default FormButtons;
