import React from "react";
import axios from "axios";
import { Link, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";

const DOCUMENT_TYPES: Record<string, string> = { webpage: "Artykuł", link: "Link", youtube: "YouTube", movie: "Film" };
const ANALYSES = { pr: "Działania PR", persuasion: "Perswazja" } as const;
const VIEWS = { done: "Zrobione", missing: "Brakuje" } as const;
const PAGE_SIZE = 20;
const cell: React.CSSProperties = { padding: "8px", borderBottom: "1px solid #e2e8f0", textAlign: "left", verticalAlign: "top" };

type Name = keyof typeof ANALYSES;
type View = keyof typeof VIEWS;
type Done = {
  created_at: string; model: string; prompt_version: string;
  cost: { amount: string | null; currency: string | null } | null;
  signals_by_status: { proposed: number; confirmed: number; rejected: number; borderline?: number };
};
type Row = {
  document_id: number; title: string | null; url: string; document_type: string;
  // view "missing"
  characters?: number; ingested_at?: string | null; has_pr?: boolean; has_persuasion?: boolean;
  // view "done"
  pr?: Done | null; persuasion?: Done | null;
};
type Overview = { view: View; analysis: string; total: number; waiting_for_review?: number; documents: Row[] };

const day = (value: string | null | undefined) => value ? new Date(value).toLocaleDateString("pl-PL") : "—";

const costText = ({ cost, model }: Done) => {
  if (cost?.amount != null) return `${Number(cost.amount).toFixed(4)} ${cost.currency ?? ""}`;
  return /^(claude-code|codex)\//.test(model) ? "abonament" : "brak wyceny";
};

function AnalysisCell({ done }: { done: Done | null | undefined }) {
  if (!done) return <span style={{ color: "#64748b" }}>brak</span>;
  const { proposed, confirmed, rejected, borderline } = done.signals_by_status;
  return <>
    <div>Do oceny: {proposed} · potwierdzone: {confirmed} · odrzucone: {rejected}
      {!!borderline && <> · graniczne: {borderline}</>}</div>
    <small style={{ color: "#64748b" }}>
      {day(done.created_at)} · {done.model} · prompt {done.prompt_version} · koszt: {costText(done)}
    </small>
  </>;
}

export default function TextAnalyses() {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [searchParams, setSearchParams] = useSearchParams();
  const view: View = searchParams.get("view") === "missing" ? "missing" : "done";
  const requested = searchParams.get("analysis");
  const analysis = requested === "pr" || requested === "persuasion" ? requested : "any";
  const [offset, setOffset] = React.useState(0);
  const [overview, setOverview] = React.useState<Overview | null>(null);
  const [error, setError] = React.useState("");

  React.useEffect(() => {
    const controller = new AbortController();
    setOverview(null);
    setError("");
    axios.get<Overview>(`${apiUrl}/text_analyses`, {
      headers: { "x-api-key": apiKey ?? "" },
      params: { view, analysis, limit: PAGE_SIZE, offset },
      signal: controller.signal,
    }).then(({ data }) => {
      if (!controller.signal.aborted) setOverview(data);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Nie udało się pobrać listy analiz.");
    });
    return () => controller.abort();
  }, [apiUrl, apiKey, view, analysis, offset]);

  const show = (nextView: View, nextAnalysis: string) => {
    setOffset(0);
    setSearchParams({
      ...(nextView === "missing" ? { view: nextView } : {}),
      ...(nextAnalysis !== "any" ? { analysis: nextAnalysis } : {}),
    });
  };
  const headings = view === "missing" ? ["Dokument", "Dodany", "Znaki", ...Object.values(ANALYSES)]
    : ["Dokument", ...Object.values(ANALYSES)];

  return <div>
    <h2>Analizy PR i perswazji</h2>
    <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
      <div role="group" aria-label="Widok" style={{ display: "flex", gap: 8 }}>
        {(Object.keys(VIEWS) as View[]).map((value) =>
          <button key={value} type="button" aria-pressed={view === value} onClick={() => show(value, analysis)}
            style={{ minHeight: 44, padding: "0 16px", fontWeight: view === value ? 700 : 400 }}>
            {VIEWS[value]}
          </button>)}
      </div>
      <label>Analiza{" "}
        <select value={analysis} style={{ minHeight: 44 }} onChange={(event) => show(view, event.target.value)}>
          <option value="any">obie</option>
          {(Object.keys(ANALYSES) as Name[]).map((name) => <option key={name} value={name}>{ANALYSES[name]}</option>)}
        </select>
      </label>
      <Link to="/pr-analyses">Filtry sygnałów PR i łączny koszt</Link>
    </div>
    {error ? <p role="alert">{error}</p> : !overview && <p role="status">Ładowanie listy…</p>}
    {overview && overview.view === view && overview.analysis === analysis && <>
      <p>Dokumenty: <strong>{overview.total}</strong>
        {view === "done" && <> · Znaleziska oczekujące na ocenę: <strong>{overview.waiting_for_review}</strong></>}</p>
      {view === "missing" && <p>Nadrabianie na abonamencie:{" "}
        {analysis !== "pr" && <code>/lenie-persuasion-analysis --missing 10</code>}{" "}
        {analysis !== "persuasion" && <code>/lenie-pr-analysis --missing 10</code>}</p>}
      {overview.documents.length ? <div style={{ overflowX: "auto" }}>
        <table style={{ width: "100%", borderCollapse: "collapse" }}>
          <thead><tr>{headings.map((label) => <th key={label} scope="col" style={cell}>{label}</th>)}</tr></thead>
          <tbody>{overview.documents.map((row) => <tr key={row.document_id}>
            <td style={{ ...cell, overflowWrap: "anywhere", minWidth: 160 }}>
              <Link to={`/ner/${row.document_id}`}>{row.title || `Dokument #${row.document_id}`}</Link>
              <div><small>{DOCUMENT_TYPES[row.document_type] ?? row.document_type}</small></div>
            </td>
            {view === "missing" ? <>
              <td style={cell}>{day(row.ingested_at)}</td>
              <td style={cell}>{row.characters?.toLocaleString("pl-PL")}</td>
              <td style={cell}>{row.has_pr ? "jest" : "brak"}</td>
              <td style={cell}>{row.has_persuasion ? "jest" : "brak"}</td>
            </> : (Object.keys(ANALYSES) as Name[]).map((name) =>
              <td key={name} style={{ ...cell, overflowWrap: "anywhere", minWidth: 150 }}>
                <AnalysisCell done={row[name]} />
              </td>)}
          </tr>)}</tbody>
        </table>
      </div> : <p>{view === "missing" ? "Żadnemu dokumentowi nie brakuje tej analizy." : "Nie ma jeszcze żadnej analizy."}</p>}
      {overview.total > PAGE_SIZE && <nav aria-label="Strony listy" style={{ display: "flex", gap: 12, marginTop: 16 }}>
        <button type="button" style={{ minHeight: 44 }} disabled={offset === 0}
          onClick={() => setOffset(offset - PAGE_SIZE)}>Poprzednia</button>
        <span>Strona {offset / PAGE_SIZE + 1} z {Math.ceil(overview.total / PAGE_SIZE)}</span>
        <button type="button" style={{ minHeight: 44 }} disabled={offset + PAGE_SIZE >= overview.total}
          onClick={() => setOffset(offset + PAGE_SIZE)}>Następna</button>
      </nav>}
    </>}
  </div>;
}
