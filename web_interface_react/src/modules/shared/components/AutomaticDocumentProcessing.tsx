import React from "react";
import { useRequestError } from "../hooks/useRequestError";
import { apiFetch, requestFailure } from "../utils/apiFetch";
import RequestErrorDetails from "./RequestErrorDetails/requestErrorDetails";

type AnalysisJob = {
  id: string;
  automatic?: boolean;
  status: "queued" | "running" | "done" | "failed";
  progress?: string | null;
  error?: string | null;
  run_id?: number | null;
  result?: {
    reasons: string[];
    approved: number;
    skipped_by_type: Record<string, number>;
    noise_percent: number;
    embeddings?: { embeddings_created: number };
  } | null;
};

type Options = { model?: string; chunk_size?: number };
type WatchJob = (job: AnalysisJob) => void;

export function supportsAutomaticProcessing(documentType?: string | null) {
  return documentType === "webpage" || documentType === "youtube";
}

function isActive(job: AnalysisJob) {
  return job.status === "queued" || job.status === "running";
}

export function useDocumentProcessing(
  apiUrl: string, apiKey: string | null | undefined, docId: string | undefined,
  onFinished: (job: AnalysisJob) => void,
) {
  const [jobId, setJobId] = React.useState<string | null>(null);
  const [jobStatus, setJobStatus] = React.useState<string | null>(null);
  const [automaticJob, setAutomaticJob] = React.useState<AnalysisJob | null>(null);
  const [starting, setStarting] = React.useState(false);
  const [error, setError] = useRequestError(apiUrl, { Dokument: docId });
  const headers = React.useMemo(() => ({
    "x-api-key": apiKey ?? "", "Content-Type": "application/json",
  }), [apiKey]);
  const finished = React.useRef(onFinished);
  finished.current = onFinished;
  const scope = React.useRef<{ signal: AbortSignal; watch: WatchJob; refresh: () => void } | null>(null);

  React.useEffect(() => {
    setJobId(null);
    setJobStatus(null);
    setAutomaticJob(null);
    setStarting(false);
    setError("");
    if (!docId) return;

    const controller = new AbortController();
    const { signal } = controller;
    let activeId: string | null = null;
    let timer: ReturnType<typeof setTimeout>;
    let revision = 0;
    const loadJob = async (url: string): Promise<AnalysisJob | null> => {
      const response = await apiFetch(url, { headers, signal });
      const data = await response.json();
      if (!response.ok) throw requestFailure(data);
      return data.job ?? null;
    };
    const update = (job: AnalysisJob) => {
      setJobStatus(job.progress ?? job.status);
      if (job.automatic) setAutomaticJob(job);
    };
    const poll = async (id: string) => {
      try {
        const job = await loadJob(`${apiUrl}/analysis_job/${id}`);
        if (signal.aborted || activeId !== id) return;
        if (!job) throw new Error("Brak stanu zadania.");
        update(job);
        if (!isActive(job)) {
          activeId = null;
          setJobId(null);
          finished.current(job);
          return;
        }
      } catch {
        if (signal.aborted || activeId !== id) return;
        setJobStatus("Oczekiwanie na backend…");
      }
      timer = setTimeout(() => void poll(id), 5000);
    };
    const watch: WatchJob = (job) => {
      if (signal.aborted || activeId === job.id) return;
      clearTimeout(timer);
      revision++;
      activeId = job.id;
      setJobId(job.id);
      update(job);
      void poll(job.id);
    };
    const refresh = async () => {
      if (activeId) return;
      const request = ++revision;
      try {
        const job = await loadJob(`${apiUrl}/document/${docId}/analysis_job?include_automatic_result=1`);
        if (signal.aborted || request !== revision || !job?.id) return;
        if (isActive(job)) watch(job);
        else if (job.automatic) setAutomaticJob(job);
      } catch { /* The other document actions remain usable when the queue is unavailable. */ }
    };
    scope.current = { signal, watch, refresh };
    void refresh();
    window.addEventListener("focus", refresh);
    return () => {
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener("focus", refresh);
      scope.current = null;
    };
  }, [apiUrl, docId, headers, setError]);

  const start = async (options: Options = {}) => {
    const current = scope.current;
    if (!current || jobId || starting) return;
    const { signal } = current;
    const url = `${apiUrl}/document/${docId}/process_automatically`;
    const post = (body: Options & { dry_run?: boolean }) =>
      apiFetch(url, { method: "POST", headers, body: JSON.stringify(body), signal });
    setStarting(true);
    setError("");
    try {
      const preview = await post({ ...options, dry_run: true });
      const plan = await preview.json();
      if (signal.aborted) return;
      if (!preview.ok) throw requestFailure(plan);
      if (!plan.allowed) {
        setError(plan.reasons?.join(" ") || "Nie można przetworzyć automatycznie.");
        return;
      }
      if (!window.confirm(
        `Automatyczne przetwarzanie użyje płatnych wywołań modelu ${plan.plan.model} i wygeneruje embeddingi po zatwierdzeniu fragmentów. Uruchomić?`,
      )) return;
      const response = await post(options);
      const data = await response.json();
      if (signal.aborted) return;
      if (!response.ok || !data.job_id) throw requestFailure(data);
      current.watch({ id: data.job_id, automatic: true, status: "queued", progress: "Oczekuje w kolejce" });
    } catch (cause) {
      if (!signal.aborted) {
        setError("Nie udało się uruchomić automatycznego przetwarzania", cause);
        current.refresh();
      }
    } finally {
      if (!signal.aborted) setStarting(false);
    }
  };
  return {
    automaticJob, jobId, jobStatus, starting, error, start,
    watchJob: (job: AnalysisJob) => scope.current?.watch(job),
  };
}

export default function AutomaticDocumentProcessing({ processing, disabled, options }: {
  processing: ReturnType<typeof useDocumentProcessing>;
  disabled?: boolean;
  options?: Options;
}) {
  const { automaticJob, jobId, jobStatus, starting, error, start } = processing;
  const active = automaticJob && automaticJob.id === jobId && isActive(automaticJob);
  const result = automaticJob?.result;
  const skipped = Object.entries(result?.skipped_by_type ?? {});
  return (
    <>
      <button className="button" type="button" disabled={disabled || !!jobId || starting}
        onClick={() => void start(options)}>
        Przetwórz automatycznie
      </button>
      {error.summary && <div role="alert" style={{ flexBasis: "100%" }}>
        {error.summary}
        <RequestErrorDetails details={error.details} />
      </div>}
      {automaticJob && <div role="status" aria-busy={!!active}
        style={{ flexBasis: "100%", marginTop: 8, color: "#334155" }}>
        <strong>Przetwarzanie automatyczne</strong>
        <div>{active ? jobStatus : automaticJob.progress}</div>
        {automaticJob.error && <div>{automaticJob.error}</div>}
        {result && <>
          {result.reasons.length > 0 && <ul>
            {result.reasons.map(reason => <li key={reason}>{reason}</li>)}
          </ul>}
          <div>
            Zatwierdzono {result.approved}. Pominięto {skipped.reduce((sum, [, count]) => sum + count, 0)}.
            {" "}Reklamy i szum stanowią {result.noise_percent.toLocaleString("pl")}% znaków we fragmentach.
          </div>
          {skipped.length > 0 && <div>
            Pominięte typy {skipped.map(([type, count]) => `${type} (${count})`).join(", ")}.
            {" "}Do indeksu trafiają zatwierdzone fragmenty TEMAT.
          </div>}
          {result.embeddings && <div>Utworzono {result.embeddings.embeddings_created} embeddingów.</div>}
        </>}
      </div>}
    </>
  );
}
