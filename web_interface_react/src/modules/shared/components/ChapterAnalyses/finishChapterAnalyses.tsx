import React from "react";
import axios from "axios";
import { ANALYSIS_CHANGED_EVENT } from "../../utils/analysisProgress";

type PlanItem = { analysis: string; label: string; chapters: number[] };
type Step = { analysis: string; label: string; chapter: number };
type Outcome = Step & { status: "succeeded" | "failed" | "skipped"; error?: string; reason?: string; warnings?: string[] };
type Progress = { total: number; outcomes: Outcome[]; current: Step | null };
type Cost = { amounts: { amount: string; currency: string }[]; unknown_calls: number };
type JobStatus = "queued" | "running" | "cancel_requested" | "done" | "failed" | "cancelled" | "needs_intervention";
type CompletionJob = {
  job_id: string;
  status: JobStatus;
  progress?: Progress | null;
  result?: (Partial<Progress> & { cost: Cost }) | null;
  error?: string | null;
};
type CompletionStatus = { count: number; job: CompletionJob | null };

function isActive(job: CompletionJob | null | undefined) {
  return job?.status === "queued" || job?.status === "running" || job?.status === "cancel_requested";
}

export function useFinishChapterAnalyses(
  apiUrl: string, apiKey: string | null | undefined, docId: string | undefined, onFinished: () => void,
) {
  const url = `${apiUrl}/document/${docId}/analysis_progress/finish`;
  const headers = React.useMemo(() => ({ "x-api-key": apiKey ?? "" }), [apiKey]);
  const [status, setStatus] = React.useState<CompletionStatus>();
  const [loadingPlan, setLoadingPlan] = React.useState(false);
  const [loadError, setLoadError] = React.useState("");
  const [startError, setStartError] = React.useState("");
  const [revision, reload] = React.useReducer((value: number) => value + 1, 0);
  const watched = React.useRef<string | null>(null);
  const scope = React.useRef<AbortController | null>(null);

  React.useEffect(() => {
    const controller = new AbortController();
    scope.current = controller;
    watched.current = null;
    setStatus(undefined);
    setLoadingPlan(false);
    setStartError("");
    setLoadError("");
    return () => controller.abort();
  }, [url, headers]);

  React.useEffect(() => {
    if (!docId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let request = 0;
    const load = async () => {
      clearTimeout(timer);
      const currentRequest = ++request;
      try {
        const { data } = await axios.get<CompletionStatus>(url, { headers, signal: controller.signal });
        if (controller.signal.aborted || currentRequest !== request) return;
        const { job } = data;
        setStatus(data);
        setLoadError("");
        if (job && isActive(job)) {
          watched.current = job.job_id;
          timer = setTimeout(load, 2000);
        } else if (watched.current) {
          watched.current = null;
          onFinished();
        }
      } catch {
        if (controller.signal.aborted || currentRequest !== request) return;
        setLoadError("Nie udało się pobrać stanu dokańczania analiz. Ponawiam odczyt.");
        timer = setTimeout(load, 5000);
      }
    };
    void load();
    const refresh = () => void load();
    window.addEventListener("focus", refresh);
    window.addEventListener(ANALYSIS_CHANGED_EVENT, refresh);
    return () => {
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener("focus", refresh);
      window.removeEventListener(ANALYSIS_CHANGED_EVENT, refresh);
    };
  }, [docId, url, headers, revision, onFinished]);

  const start = async () => {
    const signal = scope.current?.signal;
    setLoadingPlan(true);
    setStartError("");
    try {
      const { data } = await axios.post<{ plan: PlanItem[] }>(url, { dry_run: true }, { headers, signal });
      if (signal?.aborted || !data.plan.length) return;
      const list = data.plan.map(({ label, chapters }) =>
        `${label} — rozdziały ${chapters.map((number) => number === 0 ? "0 (wstęp lub cały tekst)" : number).join(", ")}`);
      if (!window.confirm(
        `Uruchomić brakujące analizy?\n\n${list.join("\n")}\n\nAnalizy korzystające z modelu mogą naliczyć koszt.`,
      )) return;
      const { data: job } = await axios.post<CompletionJob>(url, { plan: data.plan }, { headers, signal });
      if (!signal?.aborted && job?.job_id) {
        watched.current = job.job_id;
        setStatus({ count: 0, job });
      }
    } catch (error) {
      if (!signal?.aborted) {
        setStartError(axios.isAxiosError(error) && error.response?.status === 409
          ? "Plan się zmienił. Otwórz aktualny plan i potwierdź go ponownie."
          : "Nie udało się uruchomić dokańczania analiz.");
      }
    } finally {
      if (!signal?.aborted) {
        setLoadingPlan(false);
        reload();
      }
    }
  };
  return { status, busy: loadingPlan || isActive(status?.job), error: startError || loadError, start };
}

export function FinishChapterAnalyses({ completion, disabled }: {
  completion: ReturnType<typeof useFinishChapterAnalyses>;
  disabled: boolean;
}) {
  const { status, busy, error, start } = completion;
  const job = status?.job;
  const active = isActive(job);
  const progress = job?.result ?? job?.progress;
  const outcomes = progress?.outcomes ?? [];
  const cost = job?.result?.cost;
  return (
    <>
      {!!status?.count && (
        <button className="button" type="button" disabled={disabled || busy} onClick={() => void start()}>
          Dokończ brakujące analizy ({status.count})
        </button>
      )}
      {error && <p role="alert">{error}</p>}
      {active && <p role="status" aria-busy="true">
        {job?.status === "queued" ? "Dokańczanie analiz czeka w kolejce."
          : progress?.total ? `Dokańczanie analiz: ${outcomes.length} z ${progress.total}.` : "Rozpoczynam dokańczanie analiz."}
        {progress?.current && ` ${progress.current.label}, rozdział ${progress.current.chapter}.`}
      </p>}
      {job && !active && <details>
        <summary>
          {job.status === "done" ? "Dokończono przebieg analiz" : "Przebieg analiz przerwany"}
          {` · udane: ${outcomes.filter((item) => item.status === "succeeded").length}`}
          {` · błędy: ${outcomes.filter((item) => item.status === "failed").length}`}
          {` · pominięte: ${outcomes.filter((item) => item.status === "skipped").length}`}
          {!!cost?.amounts.length && ` · koszt: ${cost.amounts.map(({ amount, currency }) => `${amount} ${currency}`).join(", ")}`}
          {!!cost?.unknown_calls && ` · wywołania bez znanej ceny: ${cost.unknown_calls}`}
        </summary>
        {job.error && <p>{job.error}</p>}
        <ul>{outcomes.map((item) => <li key={`${item.analysis}/${item.chapter}`}>
          {item.label}, rozdział {item.chapter} — {item.error || item.reason || "ukończono"}
          {!!item.warnings?.length && ` (${item.warnings.join(", ")})`}
        </li>)}</ul>
      </details>}
    </>
  );
}
