import React from "react";
import axios from "axios";
import AnalysisProblems from "./analysisProblems";
import { ANALYSIS_CHANGED_EVENT } from "../../utils/analysisProgress";
import { problemReport, type ChapterProblem } from "./problemReport";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";

export type AnalysisKind = "events" | "tone" | "period" | "offices" | "combined";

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
  combined: {
    label: "Uruchom wszystkie analizy", operation: "Wspólna analiza", path: "analyse_all", body: {}, timeout: 600000,
    title: "Po kolei: okresy historyczne, państwa, NER (osoby, miejsca, organizacje), potem wydarzenia, ton, "
      + "stanowiska i relacje geopolityczne.",
    usesModel: true,
  },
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

/** `"all"` = every content chapter of the document, a number = that one chapter. */
export type AnalysisScope = "all" | number;

export interface AnalysisState {
  kind: AnalysisKind;
  scope: AnalysisScope;
  done: number;
  total: number;
  /** A step of the combined run before the chapter loop; then `done` / `total` do not apply. */
  step?: string;
}

export interface AnalysisResult {
  kind: AnalysisKind;
  scope: AnalysisScope;
  note: string;
  error: RequestErrorInfo | null;
  incomplete?: boolean;
  /** Chapters that failed, stayed incomplete or were not tried; `report` is the same, ready to paste to an agent. */
  problems: ChapterProblem[];
  report: string;
}

// After this many failures in a row the rest is not tried: the backend or the model is evidently unavailable.
const MAX_FAILURES_IN_A_ROW = 2;
const COUNTRIES_TIMEOUT = 600000;
const NER_TIMEOUT = 600000;
const combinedSectionLabels: Record<string, string> = {
  tone: "ton", periods: "okresy historyczne", events: "wydarzenia", geopolitics: "relacje geopolityczne",
};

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

  const run = async (
    kind: AnalysisKind, scope: AnalysisScope, positions: number[], options: { chaptersOnly?: boolean } = {},
  ) => {
    if (current.current || !docId || positions.length === 0) return;
    const definition = ANALYSES[kind];
    const token = { cancelled: false };
    current.current = token;
    setResult(null);
    let succeeded = 0;
    let unreadable = 0;
    let failuresInARow = 0;
    let found = 0;
    let llmCalls = 0;
    let geopoliticalProposals = 0;
    let incompleteChapters = 0;
    const failed: number[] = [];
    const warnings: string[] = [];
    let error: RequestErrorInfo | null = null;
    const problems: ChapterProblem[] = [];
    let addedCountries: string[] | null = null;
    let nerDone = false;
    let periodsDone = 0;
    const headers = { "x-api-key": apiKey ?? "" };
    // A step of the combined run that the chapter analyses can do without: its failure only adds a warning.
    const prepare = async (step: string, operation: string, warning: string, request: () => Promise<void>) => {
      if (token.cancelled) return false;
      setRunning({ kind, scope, done: 0, total: positions.length, step });
      const startedAt = Date.now();
      try {
        await request();
        return true;
      } catch (err) {
        const info = describeRequestError(err, operation, { startedAt, context: { dokument: docId } });
        warnings.push(`${warning}: ${info.summary}`);
        return false;
      }
    };
    if (kind === "combined" && scope === "all" && !options.chaptersOnly) {
      // Periods first: NER uses them to tell apart people and organizations in historical texts.
      let periodFailures = 0;
      for (const [index, position] of positions.entries()) {
        if (periodFailures >= MAX_FAILURES_IN_A_ROW) break;
        const ok = await prepare(
          `okresy historyczne, rozdział ${index + 1} z ${positions.length}`, "Ocena okresu historycznego",
          `Okres rozdziału ${position} nie został oceniony przed NER`,
          async () => {
            await axios.post(`${apiUrl}/document/${docId}/chapter/${position}/${ANALYSES.period.path}`,
              ANALYSES.period.body, { headers, timeout: ANALYSES.period.timeout });
          },
        );
        if (ok) periodsDone += 1;
        periodFailures = ok ? 0 : periodFailures + 1;
      }
      // Countries and NER belong to the whole document, so each runs once, never per chapter.
      await prepare("wykrywanie państw", "Wykrywanie państw", "Państwa nie zostały wykryte", async () => {
        const { data } = await axios.post(`${apiUrl}/document/${docId}/countries/detect`,
          { trigger: "combined_analysis" }, { headers, timeout: COUNTRIES_TIMEOUT });
        addedCountries = data?.added ?? [];
      });
      nerDone = await prepare("NER (osoby, miejsca, organizacje)", "NER", "NER nie został wykonany", async () => {
        await axios.post(`${apiUrl}/website_entities`, { id: docId }, { headers, timeout: NER_TIMEOUT });
      });
    }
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
        if (data?.kept_previous) {
          unreadable += 1;
          problems.push({ position, summary: "nieczytelna odpowiedź modelu (poprzedni wynik bez zmian)" });
        }
        if (kind === "events") found += data?.events?.length ?? 0;
        if (kind === "offices") {
          found += data?.items?.length ?? 0;
          warnings.push(...(data?.warnings ?? []));
        }
        if (kind === "combined") {
          found += data.events_found;
          llmCalls += data.llm_calls;
          geopoliticalProposals += data.geopolitics_proposed;
          const incomplete = (data.incomplete as string[]).map((name) => combinedSectionLabels[name] ?? name);
          if (incomplete.length) {
            incompleteChapters += 1;
            problems.push({
              position, summary: `do ponowienia: ${incomplete.join(", ")}`, model: data.model,
              issues: (data.issues ?? []).map((issue: { section: string }) => (
                { ...issue, section: combinedSectionLabels[issue.section] ?? issue.section }
              )),
            });
          }
          if (data.fragments_skipped) warnings.push(`Rozdział ${position}. Pominięte fragmenty: ${data.fragments_skipped}.`);
          warnings.push(...data.warnings);
        }
      } catch (err) {
        failed.push(position);
        failuresInARow += 1;
        error = describeRequestError(err, `${definition.operation} (rozdział ${position})`, {
          startedAt, context: { dokument: docId, rozdział: position },
        });
        problems.push({ position, summary: error.summary, technical: error.details });
        if (failuresInARow >= MAX_FAILURES_IN_A_ROW) {
          problems.push(...positions.slice(index + 1).map((skipped) => (
            { position: skipped, summary: "nie uruchomiono po kolejnych błędach" }
          )));
          break;
        }
      }
    }
    // A cancelled run of another document must not report on the one now shown.
    if (current.current !== token) return;
    current.current = null;
    setRunning(null);
    const parts = [`${definition.operation}: gotowe rozdziały ${succeeded - incompleteChapters} z ${positions.length}`];
    if (kind === "events") parts.push(`znalezione wydarzenia: ${found}`);
    if (kind === "offices") parts.push(`stanowiska: ${found}`);
    if (kind === "combined") {
      parts.push(`zapytania do modelu: ${llmCalls}`, `wydarzenia: ${found}`,
        `nowe propozycje relacji geopolitycznych: ${geopoliticalProposals}`);
      const added = addedCountries as string[] | null;
      if (added !== null) parts.push(`nowe państwa: ${added.length}`);
      if (nerDone) parts.push("NER wykonany");
    }
    if (unreadable) parts.push(`nieczytelna odpowiedź modelu (poprzedni wynik bez zmian): ${unreadable}`);
    if (failed.length) parts.push(`błąd w rozdziałach: ${failed.join(", ")}`);
    if (token.cancelled) parts.push("przerwano na życzenie");
    const note = [`${parts.join("; ")}.`, ...warnings].join(" ");
    setResult({
      kind, scope, error, incomplete: incompleteChapters > 0, note, problems,
      report: problems.length
        ? problemReport({ operation: definition.operation, docId, apiUrl, note, problems, now: new Date() })
        : "",
    });
    if (succeeded > 0 || periodsDone > 0 || nerDone || ((addedCountries as string[] | null)?.length ?? 0) > 0) {
      onChanged(kind);
      window.dispatchEvent(new Event(ANALYSIS_CHANGED_EVENT));
    }
  };

  const cancel = () => { if (current.current) current.current.cancelled = true; };

  return { running, result, run, cancel };
}

/** What came out of the last run of this scope (a chapter's own, or the whole document's). */
export const AnalysisOutcome = ({ analyses, scope }: {
  analyses: ReturnType<typeof useChapterAnalyses>; scope: AnalysisScope;
}) => {
  const { result, running, run } = analyses;
  if (!result || result.scope !== scope) return null;
  return (
    <>
      <p role="status" style={{ color: result.error || result.incomplete ? "#92400e" : "#166534",
        margin: "4px 0", fontSize: "0.85em" }}>
        {result.note}
      </p>
      {result.problems.length > 0 && (
        <AnalysisProblems problems={result.problems} report={result.report} disabled={running !== null}
          onRetry={() => void run(result.kind, scope, result.problems.map((problem) => problem.position),
            { chaptersOnly: true })} />
      )}
    </>
  );
};

interface DocumentButtonsProps {
  kinds: AnalysisKind[];
  positions: number[];
  analyses: ReturnType<typeof useChapterAnalyses>;
  disabled: boolean;
}

/** Whole-document analysis buttons on `/ner/:id`; the host places them among its other document actions. */
export const DocumentAnalysisButtons = ({ kinds, positions, analyses, disabled }: DocumentButtonsProps) => {
  const { running, run } = analyses;
  const start = (kind: AnalysisKind) => {
    const { operation, usesModel } = ANALYSES[kind];
    const modelNote = kind === "combined"
      ? "Kolejno: okresy historyczne, państwa i NER (bez reklam i szumu), potem wspólne zapytanie do modelu dla każdego fragmentu tekstu (możliwy koszt). Relacje pozostaną propozycjami. "
      : usesModel ? "Każdy rozdział to wywołanie modelu (możliwy koszt). " : "";
    if (!window.confirm(
      `${operation} dla całego dokumentu: ${positions.length} rozdz., po kolei (reklama, szum i źródła są pomijane). `
      + modelNote
      + "Wcześniejsze automatyczne wyniki tych rozdziałów zostaną zastąpione. Uruchomić?",
    )) return;
    void run(kind, "all", positions);
  };
  return (
    <>
      {kinds.map((kind) => (
        <button key={kind} className="button" type="button" title={ANALYSES[kind].title}
          disabled={disabled || running !== null || positions.length === 0}
          onClick={() => start(kind)}>{ANALYSES[kind].label}</button>
      ))}
    </>
  );
};

/** Progress and outcome of a whole-document run. */
export const DocumentAnalysisStatus = ({ analyses }: { analyses: ReturnType<typeof useChapterAnalyses> }) => {
  const { running, cancel } = analyses;
  return (
    <>
      {running?.scope === "all" && (
        <p role="status" aria-busy="true" style={{ margin: "4px 0", fontSize: "0.85em" }}>
          ⏳ {ANALYSES[running.kind].operation}: {running.step ?? `rozdział ${running.done + 1} z ${running.total}`}. Nie zamykaj tej strony.{" "}
          <button type="button" onClick={cancel}>{running.step ? "Przerwij po tym kroku" : "Przerwij po tym rozdziale"}</button>
        </p>
      )}
      <AnalysisOutcome analyses={analyses} scope="all" />
    </>
  );
};
