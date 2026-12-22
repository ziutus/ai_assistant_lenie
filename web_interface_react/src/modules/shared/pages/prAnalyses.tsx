import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";

const KINDS = { version_conflict: "Sprzeczne wersje", technique: "Techniki komunikacyjne", absent_actor: "Nieobecny sprawca" };
const STATUSES = { proposed: "Do oceny", confirmed: "Potwierdzone", rejected: "Odrzucone" };
const DOCUMENT_TYPES: Record<string, string> = { webpage: "Artykuł", link: "Link", youtube: "YouTube", movie: "Film" };
const PAGE_SIZE = 20;
const cell: React.CSSProperties = { padding: "8px", borderBottom: "1px solid #e2e8f0", textAlign: "left", verticalAlign: "top" };

type Analysis = {
  document_id: number; title: string | null; url: string; document_type: string; created_at: string;
  model: string; prompt_version: string;
  cost: { amount: string | null; currency: string | null; status: string; prompt_tokens: number | null; completion_tokens: number | null } | null;
  signals_by_status: Record<keyof typeof STATUSES, number>;
  signals_by_kind: Record<keyof typeof KINDS, number>;
};
type Overview = { analyses: Analysis[]; total: number; waiting_for_review: number; total_cost: Record<string, string> };

const money = (amount: string, currency: string | null) =>
  `${Number(amount).toLocaleString("pl-PL", { maximumFractionDigits: 10 })} ${currency ?? ""}`.trim();

export default function PrAnalyses() {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [kind, setKind] = React.useState("");
  const [status, setStatus] = React.useState("");
  const [offset, setOffset] = React.useState(0);
  const [overview, setOverview] = React.useState<Overview | null>(null);
  const [error, setError] = React.useState("");

  React.useEffect(() => {
    const controller = new AbortController();
    setOverview(null);
    setError("");
    axios.get<Overview>(`${apiUrl}/pr_analyses`, {
      headers: { "x-api-key": apiKey ?? "" },
      params: { kind: kind || undefined, status: status || undefined, limit: PAGE_SIZE, offset },
      signal: controller.signal,
    }).then(({ data }) => {
      if (!controller.signal.aborted) setOverview(data);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Nie udało się pobrać analiz działań PR.");
    });
    return () => controller.abort();
  }, [apiUrl, apiKey, kind, status, offset]);

  const totals = Object.entries(overview?.total_cost ?? {});
  return <div>
    <h2>Analizy działań PR</h2>
    <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "end", padding: 14, background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 8 }}>
      <label>Rodzaj sygnału<br />
        <select value={kind} onChange={event => { setKind(event.target.value); setOffset(0); }}>
          <option value="">Wszystkie rodzaje</option>
          {Object.entries(KINDS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      <label>Status sygnału<br />
        <select value={status} onChange={event => { setStatus(event.target.value); setOffset(0); }}>
          <option value="">Wszystkie statusy</option>
          {Object.entries(STATUSES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
    </div>
    {error ? <p role="alert">{error}</p> : !overview && <p role="status">Ładowanie analiz…</p>}
    {overview && <>
      <p>Dokumenty: <strong>{overview.total}</strong> · Sygnały oczekujące na ocenę: <strong>{overview.waiting_for_review}</strong></p>
      <p>Łączny znany koszt wszystkich przebiegów: <strong>{totals.length
        ? totals.map(([currency, amount]) => money(amount, currency)).join(" · ")
        : "brak wyceny"}</strong></p>
      {overview.analyses.length ? <div style={{ overflowX: "auto" }}>
        <table style={{ width: "100%", borderCollapse: "collapse" }}>
          <thead><tr>{["Dokument", "Najnowsza analiza", "Koszt analizy", "Statusy sygnałów", "Rodzaje sygnałów"].map(label =>
            <th key={label} scope="col" style={cell}>{label}</th>)}</tr></thead>
          <tbody>{overview.analyses.map(row => <tr key={row.document_id}>
            <td style={cell}>
              <Link to={`/ner/${row.document_id}`}>{row.title || `Dokument #${row.document_id}`}</Link>
              <div>{DOCUMENT_TYPES[row.document_type] ?? row.document_type}</div>
              <small style={{ overflowWrap: "anywhere" }}>{row.url}</small>
            </td>
            <td style={cell}>
              <time dateTime={row.created_at}>{new Date(row.created_at).toLocaleString("pl-PL")}</time>
              <div>{row.model}</div><div>Prompt: {row.prompt_version}</div>
            </td>
            <td style={cell}>{row.cost?.amount != null ? <>
              {money(row.cost.amount, row.cost.currency)}{row.cost.status === "estimated" && " (szacunek)"}
            </> : "Brak wyceny"}</td>
            <td style={cell}>{(Object.keys(STATUSES) as (keyof typeof STATUSES)[]).map(key =>
              <div key={key}>{STATUSES[key]}: {row.signals_by_status[key]}</div>)}</td>
            <td style={cell}>{(Object.keys(KINDS) as (keyof typeof KINDS)[]).map(key =>
              <div key={key}>{KINDS[key]}: {row.signals_by_kind[key]}</div>)}</td>
          </tr>)}</tbody>
        </table>
      </div> : <p>Brak analiz spełniających filtry.</p>}
      {overview.total > PAGE_SIZE && <nav aria-label="Strony analiz" style={{ display: "flex", gap: 12, marginTop: 16 }}>
        <button type="button" disabled={offset === 0} onClick={() => setOffset(offset - PAGE_SIZE)}>Poprzednia</button>
        <span>Strona {offset / PAGE_SIZE + 1} z {Math.ceil(overview.total / PAGE_SIZE)}</span>
        <button type="button" disabled={offset + PAGE_SIZE >= overview.total} onClick={() => setOffset(offset + PAGE_SIZE)}>Następna</button>
      </nav>}
    </>}
  </div>;
}
