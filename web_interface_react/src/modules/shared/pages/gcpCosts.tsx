import React from "react";
import axios from "axios";
import { NavLink, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import { amount, monthLabel, previousMonth, type CloudReport, type CloudRow } from "../utils/cloudCosts";

const COST_TYPES: Record<string, string> = { tax: "podatek", adjustment: "korekta", rounding_error: "zaokrąglenie" };
const ACCOUNT_ROWS = "Pozycje na poziomie konta";

const table: React.CSSProperties = { width: "100%", borderCollapse: "collapse", marginTop: 10 };
const th: React.CSSProperties = { textAlign: "left", padding: "7px 8px", borderBottom: "1px solid #cbd5e1" };
const td: React.CSSProperties = { padding: "7px 8px", borderBottom: "1px solid #e2e8f0" };

const sum = (rows: CloudRow[]) => rows.reduce((total, row) => total + Number(row.total), 0);

const groupBy = (rows: CloudRow[], key: (row: CloudRow) => string): [string, CloudRow[]][] => {
  const groups = new Map<string, CloudRow[]>();
  rows.forEach(row => groups.set(key(row), [...(groups.get(key(row)) ?? []), row]));
  return Array.from(groups.entries()).sort((a, b) => sum(b[1]) - sum(a[1]));
};

const GcpCosts = () => {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [params, setParams] = useSearchParams();
  const month = params.get("month") ?? previousMonth();
  const [report, setReport] = React.useState<CloudReport | null>(null);
  const [error, setError] = React.useState("");

  React.useEffect(() => {
    let active = true;
    setReport(null); setError("");
    axios.get<CloudReport>(`${apiUrl}/cloud_costs/gcp`, { params: { month }, headers: { "x-api-key": apiKey ?? "" } })
      .then(({ data }) => { if (active) setReport(data); })
      .catch(e => { if (active) setError(e.response?.data?.message ?? "Nie udało się pobrać kosztów Google Cloud"); });
    return () => { active = false; };
  }, [apiUrl, apiKey, month]);

  return <div>
    <h2>Koszty Google Cloud</h2>
    <p style={{ color: "#64748b" }}>Miesiąc rozliczeniowy całego konta, wszystkie projekty. Razem z pozostałymi wydatkami: <NavLink to={`/costs?month=${month}`}>Wydatki łącznie</NavLink>.</p>
    <label>Miesiąc<br />
      <input type="month" value={month} onChange={e => { if (e.target.value) setParams({ month: e.target.value }); }} />
    </label>

    {error && <p role="alert" style={{ color: "#b91c1c" }}>{error}</p>}
    {!report && !error && <p role="status">Ładuję…</p>}
    {report?.status === "not_configured" && <p>Brak konfiguracji: ustaw <code>GCP_BILLING_TABLE</code> i <code>GCP_BILLING_SERVICE_ACCOUNT_KEY</code> (instrukcja: <code>docs/deployment/gcloud-cost-monitoring.md</code>).</p>}
    {report?.status === "unavailable" && <p role="alert" style={{ color: "#b91c1c" }}>Nie udało się odczytać eksportu rozliczeń z BigQuery. To nie znaczy, że koszt wynosi zero. Szczegóły są w logu backendu.</p>}
    {report?.status === "ok" && <>
      <h3>{monthLabel(month)}</h3>
      {!report.currencies.length && <p>Eksport nie zawiera danych za ten miesiąc.</p>}
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>{report.currencies.map(item =>
        <div key={item.currency} style={{ padding: 12, minWidth: 190, border: "1px solid #cbd5e1", borderRadius: 8 }}>
          <strong style={{ fontSize: "1.3em" }}>{amount(item.total, item.currency)}</strong><br />
          przed ulgami {amount(item.cost, item.currency)}<br />ulgi {amount(item.credits, item.currency)}
        </div>)}</div>
      {report.last_export && <p style={{ color: "#64748b" }}>Ostatni eksport z Google: {new Date(report.last_export).toLocaleString("pl")}. Dane za świeży miesiąc mogą być jeszcze niepełne.</p>}

      {!!report.rows.length && <>
        <h3>Projekt → usługa → SKU</h3>
        {groupBy(report.rows, row => `${row.project || ACCOUNT_ROWS}\n${row.currency}`).map(([key, projectRows]) => {
          const [project, currency] = key.split("\n");
          return <details key={key} open style={{ marginBottom: 10 }}>
            <summary style={{ padding: "10px 0", cursor: "pointer" }}><strong>{project}</strong>: {amount(sum(projectRows), currency)}</summary>
            <div style={{ overflowX: "auto" }}>
              <table style={table} aria-label={`Koszty: ${project}`}>
                <thead><tr><th style={th}>Usługa / SKU</th><th style={th}>Po ulgach</th><th style={th}>Ulgi</th></tr></thead>
                <tbody>{groupBy(projectRows, row => row.service).map(([service, serviceRows]) => <React.Fragment key={service}>
                  <tr><td style={td}><strong>{service}</strong></td><td style={td}><strong>{amount(sum(serviceRows), currency)}</strong></td><td style={td} /></tr>
                  {serviceRows.map(row => <tr key={`${row.sku}-${row.cost_type}`}>
                    <td style={{ ...td, paddingLeft: 24 }}>{row.sku}{row.cost_type !== "regular" && ` (${COST_TYPES[row.cost_type] ?? row.cost_type})`}</td>
                    <td style={td}>{amount(row.total, currency)}</td><td style={td}>{Number(row.credits) ? amount(row.credits, currency) : "—"}</td>
                  </tr>)}
                </React.Fragment>)}</tbody>
              </table>
            </div>
          </details>;
        })}
      </>}

      {!!report.history.length && <>
        <h3>Wszystkie miesiące</h3>
        <table style={table} aria-label="Historia miesięcy"><thead><tr><th style={th}>Miesiąc</th><th style={th}>Po ulgach</th></tr></thead><tbody>
          {report.history.map(item => {
            const value = `${item.month.slice(0, 4)}-${item.month.slice(4)}`;
            return <tr key={`${item.month}-${item.currency}`}>
              <td style={td}><NavLink to={`/cloud-costs/gcp?month=${value}`}>{monthLabel(value)}</NavLink></td>
              <td style={td}>{amount(item.total, item.currency)}</td>
            </tr>;
          })}
        </tbody></table>
      </>}
    </>}
  </div>;
};

export default GcpCosts;
