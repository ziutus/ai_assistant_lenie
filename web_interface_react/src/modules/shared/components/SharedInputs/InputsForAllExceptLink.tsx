import React from "react";
import Input from "../Input/input";
import MarkdownLineEditor from "../MarkdownLineEditor/markdownLineEditor";
import ArticleSourceComparison from "../ArticleSourceComparison/articleSourceComparison";
import EntitiesSummary from "../EntitiesSummary/entitiesSummary";
import axios from "axios";
import { AuthorizationContext } from "../../context/authorizationContext";
import type { ChunkForPreview } from "../../utils/chunkBoundaries";
import { isTranscriptType } from "../../utils/transcriptTypes";
import { hasAnalysisBar } from "../../utils/analysisProgress";

// Mounted only in the webpage branch; its key resets the cache on document/run changes.
const WebpageLineEditor = ({ formik, disabled, onSave }: { formik: any; disabled: boolean; onSave?: (values: any) => void }) => {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [chunks, setChunks] = React.useState<ChunkForPreview[] | null>(null);
  const value: string = formik.values.text_md || formik.values.text || "";
  const chunksTextSnapshot = React.useRef<string>(value);
  const runId = formik.values.analysis_run_id;
  const requestChunks = async () => {
    if (!runId) return;
    setChunks(null);
    const response = await axios.get<{ chunks: Array<Omit<ChunkForPreview, "original_text"> & { original_text?: string | null }> }>(
      `${apiUrl}/analysis_run/${runId}/chunks`, { headers: { "x-api-key": `${apiKey ?? ""}` } },
    );
    chunksTextSnapshot.current = value;
    setChunks(response.data.chunks.map(({ id, position, type, status, original_text }) => ({
      id, position, type, status, original_text: original_text ?? "",
    })));
  };
  const headers = { "x-api-key": `${apiKey ?? ""}` };
  const changeChunkType = async (id: number, type: string) => {
    await axios.patch(`${apiUrl}/chunk/${id}`, { type }, { headers });
  };
  const mergeChunk = async (id: number) => {
    const response = await axios.post<{ chunk: ChunkForPreview }>(`${apiUrl}/chunk/${id}/merge_with_next`, undefined, { headers });
    return response.data.chunk;
  };
  const splitChunk = async (id: number, splitAtLines: number[], splitTypes?: string[]) => {
    await axios.post(`${apiUrl}/chunk/${id}/execute_split`, { split_at_lines: splitAtLines, split_types: splitTypes }, { headers });
  };
  return <MarkdownLineEditor formik={formik} disabled={disabled} onSave={onSave}
    chunks={runId ? chunks ?? undefined : undefined}
    chunksStale={value !== chunksTextSnapshot.current}
    onRequestChunks={runId && chunks === null ? requestChunks : undefined}
    onRefreshChunks={requestChunks}
    onChangeChunkType={runId ? changeChunkType : undefined}
    onMergeChunk={runId ? mergeChunk : undefined}
    onSplitChunk={runId ? splitChunk : undefined} />;
};

interface InputsForAllExceptLinkProps {
  formik: any;
  section?: "metadata" | "content";
  isLoading: boolean;
  // "Clean Text" applies portal cleanup rules (site_rules.json) — only makes
  // sense for webpage documents, so only the webpage editor passes true.
  showCleanText?: boolean;
  hideText?: boolean;
  onProcessingChange?: (busy: boolean) => void;
  entitiesRefreshKey?: number;
  // Save button under the article text (webpage editor).
  onSaveText?: (values: any) => void;
}

const InputsForAllExceptLink = ({
  formik,
  section,
  isLoading,
  showCleanText,
  hideText = false,
  onProcessingChange,
  entitiesRefreshKey,
  onSaveText,
}: InputsForAllExceptLinkProps) => {
  return (
    <>
      {section !== "metadata" && <>
        {showCleanText ? (
          <div style={{
            display: "grid",
            gridTemplateColumns: "minmax(620px, 3fr) minmax(360px, 2fr)",
            gap: 14,
            alignItems: "start",
          }}>
            <WebpageLineEditor key={`${formik.values.id}-${formik.values.analysis_run_id}`}
              formik={formik} disabled={isLoading} onSave={onSaveText} />
            <ArticleSourceComparison formik={formik} />
          </div>
        ) : formik.values.text_md && (
          <details style={{ marginBottom: "8px" }}>
            <summary style={{ cursor: "pointer" }}>Website MarkDown content</summary>
            <Input
              disabled={isLoading}
              value={formik.values.text_md}
              onChange={formik.handleChange}
              id={"text_md"}
              name={"text_md"}
              type={"text_md"}
              multiline
            />
          </details>
        )}
        {!showCleanText && !hideText && (
          <Input disabled={isLoading} value={formik.values.text} label={"Website content"}
            onChange={formik.handleChange} id={"text"} name={"text"} type={"text"} multiline />
        )}{" "}
          {(showCleanText ? (formik.values.text_md || formik.values.text) : formik.values.text) && (
              <div style={{marginTop: "10px"}}>
                  Długość: {(showCleanText ? (formik.values.text_md || formik.values.text) : formik.values.text).length} znaków
                  {" · "}
                  Słowa: {(showCleanText ? (formik.values.text_md || formik.values.text) : formik.values.text).trim().split(/\s+/).length}
                  {formik.values.embeddings_count != null && (
                      <>
                          {" · "}
                          Embeddingi w bazie: {formik.values.embeddings_count}
                      </>
                  )}
                  {formik.values.approved_chunks_count != null && (
                      <>
                          {" · "}
                          Zatwierdzone chunki TEMAT: {formik.values.approved_chunks_count}
                      </>
                  )}
              </div>
          )}
        <br/>
        {isTranscriptType(formik.values.document_type) && (
          <Input
            disabled={isLoading}
            value={formik.values.chapter_list}
            label={"Chapter list:"}
            onChange={formik.handleChange}
            id={"chapter_list"}
            name={"chapter_list"}
            type={"text"}
            multiline
          />
        )}
        {formik.values.document_type === "youtube" && (
          <Input
            disabled={isLoading}
            value={formik.values.outline_md ?? ""}
            label={"Spis treści (AI) — Markdown:"}
            onChange={formik.handleChange}
            id={"outline_md"}
            name={"outline_md"}
            type={"text"}
            multiline
          />
        )}
      </>}
      {section !== "content" && <Input
        disabled={isLoading}
        value={formik.values.note}
        label={"Note:"}
        onChange={formik.handleChange}
        id={"note"}
        name={"note"}
        type={"text"}
        multiline
      />}
      {/* Documents with a stage bar use /ner/:id for entity detection and review. */}
      {section !== "metadata" && formik.values.id && !hasAnalysisBar(formik.values.document_type) && (
        <section style={{ marginTop: 16, padding: 12, border: "1px solid #cbd5e1", borderRadius: 6, background: "#f8fafc" }}>
          <EntitiesSummary key={formik.values.id} docId={formik.values.id} externalDisabled={isLoading}
            onBusyChange={onProcessingChange} refreshKey={entitiesRefreshKey} />
        </section>
      )}
    </>
  );
};

export default InputsForAllExceptLink;
