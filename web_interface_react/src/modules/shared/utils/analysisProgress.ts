/** Fired by a panel that ran an analysis, so the stage bar (`AnalysisProgressBar`) reloads. */
export const ANALYSIS_CHANGED_EVENT = "lenie:analysis-changed";

/** The pages of the text-analysis flow; every stage of the bar is worked on in exactly one of them. */
export type AnalysisPage = "editor" | "formatting" | "chapters" | "spellcheck" | "ner" | "chunks";

export const STAGE_PAGE: Record<string, AnalysisPage> = {
  chapter_list: "editor",
  formatting: "formatting",
  chapter_review: "chapters",
  spellcheck: "spellcheck",
  countries: "ner",
  ner: "ner",
  time_periods: "ner",
  events: "ner",
  tones: "ner",
  chunks: "chunks",
  chunk_review: "chunks",
  embeddings: "chunks",
};

/** Address of a page for one document; the editor depends on the document type (`/youtube/:id`, `/movie/:id`). */
export function analysisPagePath(page: AnalysisPage, docId: string, editorPath?: string): string {
  switch (page) {
    case "editor": return editorPath ?? `/youtube/${docId}`;
    case "formatting": return `/formatting/${docId}`;
    case "chapters": return `/chapters/${docId}`;
    case "spellcheck": return `/spellcheck/${docId}`;
    case "ner": return `/ner/${docId}`;
    case "chunks": return `/chunks/${docId}`;
  }
}
