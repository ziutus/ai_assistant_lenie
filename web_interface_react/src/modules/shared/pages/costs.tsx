import React from "react";
import axios from "axios";
import { NavLink, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import { amount, monthBounds, monthLabel, previousMonth, type CloudReport } from "../utils/cloudCosts";

type LlmProvider = { provider: string; currency: string | null; cost: string | null; unknown_calls?: number };
type Row = { source: string; link: string; currency: string; value: number; note?: string; counted: boolean };

/** Models called through Vertex AI are billed on the Google Cloud account, so they are already in its bill. */
const IN_GCP_BILL = "google-vertexai";

const th: React.CSSProperties = { textAlign: "left", padding: "7px 8px", borderBottom: "1px solid #cbd5e1" };
const td: React.CSSProperties = { padding: "7px 8px", borderBottom: "1px solid #e2e8f0" };

const Costs = () => {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [params, setParams] = useSearchParams();
  const month = params.get("month") ?? previousMonth();
  const [llm, setLlm] = React.useState<LlmProvider[] | null | "error">(null);
  const [gcp, setGcp] = React.useState<CloudReport | null | "error">(null);

  React.useEffect(() => {
    let active = true;
    const headers = { "x-api-key": apiKey ?? "" };
    setLlm(null); setGcp(null);
    axios.get<{ providers?: LlmProvider[] }>(`${apiUrl}/llm_costs`, { params: monthBounds(month), headers })
      .then(({ data }) => { if (active) setLlm(data.providers ?? []); })
      .catch(() => { if (active) setLlm("error"); });
    axios.get<CloudReport>(`${apiUrl}/cloud_costs/gcp`, { params: { month }, headers })
      .then(({ data }) => { if (active) setGcp(data); })
      .catch(() => { if (active) setGcp("error"); });
    return () => { active = false; };
  }, [apiUrl, apiKey, month]);

  const loading = llm === null || gcp === null;
  const gcpRows = gcp && gcp !== "error" && gcp.status === "ok" ? gcp.currencies : [];
  const rows: Row[] = [];
  const missing: string[] = [];
  let unpriced = 0;

  if (!loading) {
    if (gcp !== "error" && gcpRows.length) {
      gcpRows.forEach(item => rows.push({ source: "Google Cloud", link: `/cloud-costs/gcp?month=${month}`, currency: item.currency, value: Number(item.total), counted: true }));
    } else {
      missing.push(gcp !== "error" && gcp.status === "ok" ? "Google Cloud (eksport nie ma danych za ten miesiąc)"
        : gcp !== "error" && gcp.status === "not_configured" ? "Google Cloud (brak konfiguracji)" : "Google Cloud (błąd odczytu)");
    }
    if (llm === "error") missing.push("Modele LLM (błąd odczytu)");
    else llm.forEach(item => {
      unpriced += item.unknown_calls ?? 0;
      if (item.cost === null || !item.currency) return;
      const inBill = item.provider === IN_GCP_BILL && gcpRows.length > 0;
      rows.push({
        source: `Modele LLM: ${item.provider}`, link: `/llm-costs?from=${monthBounds(month).from}&to=${monthBounds(month).to}`,
        currency: item.currency, value: Number(item.cost), counted: !inBill,
        note: inBill ? "jest już w rachunku Google Cloud, nie doliczam" : undefined,
      });
    });
  }

  const totals = new Map<string, number>();
  rows.filter(row => row.counted).forEach(row => totals.set(row.currency, (totals.get(row.currency) ?? 0) + row.value));

  return <div>
    <h2>Wydatki łącznie</h2>
    <label>Miesiąc<br />
      <input type="month" value={month} onChange={e => { if (e.target.value) setParams({ month: e.target.value }); }} />
    </label>
    {loading && <p role="status">Ładuję…</p>}
    {!loading && <>
      <h3>{monthLabel(month)}</h3>
      {missing.length > 0 && <p role="alert" style={{ color: "#b45309" }}>Suma jest niepełna, brakuje: {missing.join("; ")}.</p>}
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>{Array.from(totals.entries()).sort().map(([currency, value]) =>
        <div key={currency} data-testid={`total-${currency}`} style={{ padding: 12, minWidth: 160, border: "1px solid #cbd5e1", borderRadius: 8 }}>
          <strong style={{ fontSize: "1.3em" }}>{amount(value, currency)}</strong>
        </div>)}</div>
      <p style={{ color: "#64748b" }}>Osobna suma dla każdej waluty, bez przeliczania kursów.</p>
      {!!rows.length && <table style={{ width: "100%", borderCollapse: "collapse" }} aria-label="Źródła wydatków">
        <thead><tr><th style={th}>Źródło</th><th style={th}>Koszt</th></tr></thead>
        <tbody>{rows.map((row, i) => <tr key={`${row.source}-${row.currency}-${i}`}>
          <td style={td}><NavLink to={row.link}>{row.source}</NavLink>{row.note && <div style={{ color: "#64748b", fontSize: "0.85em" }}>{row.note}</div>}</td>
          <td style={{ ...td, color: row.counted ? undefined : "#64748b" }}>{amount(row.value, row.currency)}</td>
        </tr>)}</tbody>
      </table>}
      {!rows.length && !missing.length && <p>Brak wydatków w tym miesiącu.</p>}
      <p style={{ color: "#64748b" }}>
        Zestawienie obejmuje Google Cloud (miesiąc faktury) i wywołania modeli z tej instancji Lenie (szacunek z cennika).
        {unpriced > 0 && ` ${unpriced} wywołań modeli nie ma ceny.`} Nie obejmuje AWS, abonamentów ani prądu NAS.
      </p>
    </>}
  </div>;
};

export default Costs;
