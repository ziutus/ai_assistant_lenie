import React from "react";
import axios from "axios";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { ANALYSIS_CHANGED_EVENT } from "../../utils/analysisProgress";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";

export type AnalysisKind = "events" | "tone" | "period" | "offices";

interface AnalysisDefinition {
  label: string;
  /** Used in progress and error messages: "Ocena tonu: rozdział 2 z 5". */
  operation: string;
  title: string;
  path: string;
  /** Request body; tone and period must say they number chapters like `/ner/:id`. */
  body: Record<string, string>;
  timeout: number;
  usesModel: boolean;
}

export const ANALYSES: Record<AnalysisKind, AnalysisDefinition> = {
  events: {
    label: "🔎 Wykryj wydarzenia", operation: "Wykrywanie wydarzeń", path: "detect_events", body: {}, timeout: 240000,
    title: "Model szuka wydarzeń z datą; wynik zastępuje wcześniejsze propozycje (zignorowane zostają)", usesModel: true,
  },
  tone: {
    label: "🎭 Oceń ton", operation: "Ocena tonu", path: "detect_tone", body: { numbering: "editor" }, timeout: 300000,
    title: "Model ocenia emocje, nastawienie i rejestr tekstu; zastępuje zapisany ton (domyślny model)", usesModel: true,
  },
  period: {
    label: "⏳ Oceń okres historyczny", operation: "Ocena okresu historycznego", path: "detect_time_period",
    body: { numbering: "editor" }, timeout: 300000,
    title: "Model określa, o jakich latach lub epoce mówi tekst; zastępuje zapisane okresy (domyślny model)",
    usesModel: true,
  },
  offices: {
    label: "👔 Wykryj stanowiska", operation: "Wykrywanie stanowisk", path: "offices/detect", body: {}, timeout: 240000,
    title: "Szuka określeń typu „prezydent USA” czy „premier Wielkiej Brytanii” i ustala, kto wtedy pełnił ten urząd "
      + "(daty i Wikidata, bez modelu językowego)",
    usesModel: false,
  },
};

export const ANALYSIS_KINDS = Object.keys(ANALYSES) as AnalysisKind[];

/** `"all"` = every content chapter of the document, a number = that one chapter. */
export type AnalysisScope = "all" | number;

export interface AnalysisState {
  kind: AnalysisKind;
  scope: AnalysisScope;
  done: number;
  total: number;
}

export interface AnalysisResult {
  scope: AnalysisScope;
  note: string;
  error: RequestErrorInfo | null;
}

// After this many failures in a row the rest is not tried: the backend or the model is evidently unavailable.
const MAX_FAILURES_IN_A_ROW = 2;

/**
 * Runs one per-chapter analysis for the listed chapters, one request at a time. The per-chapter endpoints are used on
 * purpose: `POST /document/:id/enrich` numbers chapters like the reader, not like `/ner/:id`, and would also read the
 * advertisement and noise chapters.
 */
export function useChapterAnalyses(
  apiUrl: string, apiKey: string | undefined, docId: string | undefined, onChanged: (kind: AnalysisKind) => void,
) {
  const [running, setRunning] = React.useState<AnalysisState | null>(null);
  const [result, setResult] = React.useState<AnalysisResult | null>(null);
  // The run in progress; leaving the document or "Przerwij" cancels it between two requests.
  const current = React.useRef<{ cancelled: boolean } | null>(null);

  React.useEffect(() => {
    setResult(null);
    setRunning(null);
    return () => {
      if (current.current) current.current.cancelled = true;
      current.current = null;
    };
  }, [docId]);

  const run = async (kind: AnalysisKind, scope: AnalysisScope, positions: number[]) => {
    if (current.current || !docId || positions.length === 0) return;
    const definition = ANALYSES[kind];
    const token = { cancelled: false };
    current.current = token;
    setResult(null);
    let succeeded = 0;
    let unreadable = 0;
    let failuresInARow = 0;
    let found = 0;
    const failed: number[] = [];
    const warnings: string[] = [];
    let error: RequestErrorInfo | null = null;
    for (const [index, position] of positions.entries()) {
      if (token.cancelled) break;
      setRunning({ kind, scope, done: index, total: positions.length });
      const startedAt = Date.now();
      try {
        const { data } = await axios.post(
          `${apiUrl}/document/${docId}/chapter/${position}/${definition.path}`,
          definition.body,
          { headers: { "x-api-key": apiKey ?? "" }, timeout: definition.timeout },
        );
        succeeded += 1;
        failuresInARow = 0;
        if (data?.kept_previous) unreadable += 1;
        if (kind === "events") found += data?.events?.length ?? 0;
        if (kind === "offices") {
          found += data?.items?.length ?? 0;
          warnings.push(...(data?.warnings ?? []));
        }
      } catch (err) {
        failed.push(position);
        failuresInARow += 1;
        error = describeRequestError(err, `${definition.operation} (rozdział ${position})`, {
          startedAt, context: { dokument: docId, rozdział: position },
        });
        if (failuresInARow >= MAX_FAILURES_IN_A_ROW) break;
      }
    }
    // A cancelled run of another document must not report on the one now shown.
    if (current.current !== token) return;
    current.current = null;
    setRunning(null);
    const parts = [`${definition.operation}: gotowe rozdziały ${succeeded} z ${positions.length}`];
    if (kind === "events") parts.push(`znalezione wydarzenia: ${found}`);
    if (kind === "offices") parts.push(`stanowiska: ${found}`);
    if (unreadable) parts.push(`nieczytelna odpowiedź modelu (poprzedni wynik bez zmian): ${unreadable}`);
    if (failed.length) parts.push(`błąd w rozdziałach: ${failed.join(", ")}`);
    if (token.cancelled) parts.push("przerwano na życzenie");
    setResult({ scope, error, note: [`${parts.join("; ")}.`, ...warnings].join(" ") });
    if (succeeded > 0) {
      onChanged(kind);
      window.dispatchEvent(new Event(ANALYSIS_CHANGED_EVENT));
    }
  };

  const cancel = () => { if (current.current) current.current.cancelled = true; };

  return { running, result, run, cancel };
}

/** What came out of the last run of this scope (a chapter's own, or the whole document's). */
export const AnalysisOutcome = ({ result, scope }: { result: AnalysisResult | null; scope: AnalysisScope }) => (
  result && result.scope === scope ? (
    <>
      <p role="status" style={{ color: result.error ? "#92400e" : "#166534", margin: "4px 0", fontSize: "0.85em" }}>
        {result.note}
      </p>
      {result.error && (
        <div role="alert" style={{ color: "#a33" }}>
          <p>{result.error.summary}</p>
          <RequestErrorDetails details={result.error.details} />
        </div>
      )}
    </>
  ) : null
);

interface DocumentBarProps {
  positions: number[];
  analyses: ReturnType<typeof useChapterAnalyses>;
  disabled: boolean;
}

/** The "whole document" row of analysis buttons on `/ner/:id`. */
export const DocumentAnalysesBar = ({ positions, analyses, disabled }: DocumentBarProps) => {
  const { running, result, run, cancel } = analyses;
  const start = (kind: AnalysisKind) => {
    const { operation, usesModel } = ANALYSES[kind];
    if (!window.confirm(
      `${operation} dla całego dokumentu: ${positions.length} rozdz., po kolei (reklama, szum i źródła są pomijane). `
      + `${usesModel ? "Każdy rozdział to wywołanie modelu (możliwy koszt). " : ""}`
      + "Wcześniejsze automatyczne wyniki tych rozdziałów zostaną zastąpione. Uruchomić?",
    )) return;
    void run(kind, "all", positions);
  };
  return (
    <div style={{ marginBottom: 8 }}>
      <div role="group" aria-label="Analizy całego dokumentu"
        style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
        <strong>Analizy całego dokumentu:</strong>
        {ANALYSIS_KINDS.map((kind) => (
          <button key={kind} type="button" title={ANALYSES[kind].title}
            disabled={disabled || running !== null || positions.length === 0}
            onClick={() => start(kind)}>{ANALYSES[kind].label}</button>
        ))}
      </div>
      {running?.scope === "all" && (
        <p role="status" aria-busy="true" style={{ margin: "4px 0", fontSize: "0.85em" }}>
          ⏳ {ANALYSES[running.kind].operation}: rozdział {running.done + 1} z {running.total}. Nie zamykaj tej strony.{" "}
          <button type="button" onClick={cancel}>Przerwij po tym rozdziale</button>
        </p>
      )}
      <AnalysisOutcome result={result} scope="all" />
    </div>
  );
};
