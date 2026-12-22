/** Fired by a panel that ran an analysis, so the stage bar (`AnalysisProgressBar`) reloads. */
export const ANALYSIS_CHANGED_EVENT = "lenie:analysis-changed";

/** The pages of the text-analysis flow; every stage of the bar is worked on in exactly one of them. */
export type AnalysisPage = "editor" | "content" | "formatting" | "chapters" | "spellcheck" | "ner" | "chunks";

export const STAGE_PAGE: Record<string, AnalysisPage> = {
  metadata: "editor",
  cleanup: "content",
  chapter_list: "content",
  formatting: "formatting",
  chapter_review: "chapters",
  spellcheck: "spellcheck",
  countries: "ner",
  ner: "ner",
  time_periods: "ner",
  events: "ner",
  tones: "ner",
  offices: "ner",
  geopolitics: "ner",
  chunks: "chunks",
  chunk_review: "chunks",
  embeddings: "chunks",
};

/** Document types that show the stage bar; the server lists the stages that apply to each. */
export const hasAnalysisBar = (documentType: string | null | undefined): boolean =>
  documentType === "youtube" || documentType === "movie" || documentType === "webpage";

/** Address of a page for one document; the editor depends on the document type (`/youtube/:id`, `/movie/:id`). */
export function analysisPagePath(page: AnalysisPage, docId: string, editorPath?: string): string {
  switch (page) {
    case "editor": return editorPath ?? `/youtube/${docId}`;
    case "content": return `${editorPath ?? `/youtube/${docId}`}/content`;
    case "formatting": return `/formatting/${docId}`;
    case "chapters": return `/chapters/${docId}`;
    case "spellcheck": return `/spellcheck/${docId}`;
    case "ner": return `/ner/${docId}`;
    case "chunks": return `/chunks/${docId}`;
  }
}

/**
 * The stage that follows the work of `page`: the first stage, in the order the server lists them, that lies after
 * the last stage of this page and belongs to another page. `null` when this page holds the last stage.
 */
export function nextStage<T extends { key: string; blocked_reason?: string | null }>(stages: T[], page: AnalysisPage): T | null {
  let last = -1;
  stages.forEach((stage, index) => { if (STAGE_PAGE[stage.key] === page) last = index; });
  if (last < 0) return null;
  // A stage whose input is still missing (`blocked_reason`) is skipped: the button leads to the next one that can be worked on.
  return stages.slice(last + 1).find(
    (stage) => STAGE_PAGE[stage.key] && STAGE_PAGE[stage.key] !== page && !stage.blocked_reason) ?? null;
}
