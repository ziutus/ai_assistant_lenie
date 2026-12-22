import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import RequestErrorDetails from "../components/RequestErrorDetails/requestErrorDetails";
import { describeRequestError, type RequestErrorInfo } from "../utils/requestError";
import { probeBackend } from "../utils/backendProbe";

type Alert = {
  kind: "retiring" | "missing" | "new" | "price" | "check_failed" | "stale";
  provider: string; model_id?: string; catalog_id?: number; days_left?: number;
  deprecation_date?: string; currency?: string; error?: string; last_success_at?: string;
  catalog_prices?: Record<string, string>; active_prices?: Record<string, string>;
};
type Model = {
  id: number; model_id: string; provider: string; status: string; retires_on: string | null;
  added_on?: string | null; retired_on?: string | null; note?: string | null;
  suspended_reason?: string | null; suspended_at?: string | null;
  special_tasks?: boolean;
};
const labels = {
  retiring: "Model jest wycofywany", missing: "Model zniknął z katalogu", new: "Nowy model",
  price: "Zmiana ceny", check_failed: "Sprawdzenie katalogu nie powiodło się", stale: "Brak aktualnego sprawdzenia",
};

export function ModelCatalogWarning() {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [alerts, setAlerts] = React.useState<Alert[]>([]);
  React.useEffect(() => {
    if (!apiKey) return;
    let active = true;
    const load = async () => {
      try {
        const { data } = await axios.get(`${apiUrl}/llm_models/alerts`, { headers: { "x-api-key": apiKey } });
        if (active) setAlerts(data.alerts ?? []);
      } catch { /* Keep the last warning during an outage; the model page exposes check diagnostics. */ }
    };
    void load();
    const timer = window.setInterval(load, 60_000);
    window.addEventListener("llm-catalog-updated", load);
    return () => { active = false; window.clearInterval(timer); window.removeEventListener("llm-catalog-updated", load); };
  }, [apiUrl, apiKey]);
  const warnings = alerts.filter(a => a.kind === "retiring" || a.kind === "missing");
  if (!warnings.length) return null;
  return <div role="alert" style={{ padding: 12, background: "#fef3c7", color: "#92400e" }}>
    Uwaga: używane modele są wycofywane lub zniknęły z katalogu. <Link to="/llm-models">Sprawdź modele LLM</Link>
  </div>;
}

export default function LlmModels() {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [alerts, setAlerts] = React.useState<Alert[]>([]);
  const [models, setModels] = React.useState<Model[]>([]);
  const [busy, setBusy] = React.useState(false);
  const [loaded, setLoaded] = React.useState(false);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const run = React.useCallback(async (action?: string) => {
    setBusy(true); setError(null);
    const startedAt = Date.now();
    try {
      const config = { headers: { "x-api-key": apiKey ?? "" } };
      if (action) await axios.post(`${apiUrl}${action}`, {}, config);
      const [catalog, allowlist] = await Promise.all([
        axios.get(`${apiUrl}/llm_models/alerts`, config), axios.get(`${apiUrl}/llm_models`, config),
      ]);
      setAlerts(catalog.data.alerts); setModels(allowlist.data.models); setLoaded(true);
      if (action) window.dispatchEvent(new Event("llm-catalog-updated"));
    } catch (cause) {
      console.error(cause);
      const info = describeRequestError(cause, "Nie udało się odświeżyć modeli LLM", { startedAt });
      if (!(cause as { response?: unknown })?.response) info.details += "\n" + (await probeBackend(apiUrl)).join("\n");
      setError(info);
    } finally { setBusy(false); }
  }, [apiUrl, apiKey]);
  React.useEffect(() => { void run(); }, [run]);
  const resume = React.useCallback(async (model: Model) => {
    setBusy(true); setError(null);
    const startedAt = Date.now();
    try {
      await axios.patch(`${apiUrl}/llm_models/${model.id}`, { status: "active" }, { headers: { "x-api-key": apiKey ?? "" } });
      await run();
    } catch (cause) {
      console.error(cause);
      setError(describeRequestError(cause, `Nie udało się wznowić modelu ${model.model_id}`, { startedAt }));
      setBusy(false);
    }
  }, [apiUrl, apiKey, run]);
  const setSpecialTasks = async (model: Model, specialTasks: boolean) => {
    setBusy(true);
    setError(null);
    const startedAt = Date.now();
    try {
      const { data } = await axios.patch<{ model: Model }>(
        `${apiUrl}/llm_models/${model.id}`, { special_tasks: specialTasks }, { headers: { "x-api-key": apiKey ?? "" } },
      );
      setModels((current) => current.map((item) => item.id === model.id ? data.model : item));
    } catch (cause) {
      setError(describeRequestError(cause, "Zapis ustawienia do zadań specjalnych", { startedAt }));
    } finally {
      setBusy(false);
    }
  };
  const specialTasksCheckbox = (model: Model) => (
    <input type="checkbox" checked={Boolean(model.special_tasks)} disabled={busy}
      aria-label={`Do zadań specjalnych: ${model.model_id}`}
      onChange={(event) => void setSpecialTasks(model, event.target.checked)} />
  );
  const offered = models.filter(m => m.status !== "retired" && m.status !== "suspended");
  const suspended = models.filter(m => m.status === "suspended")
    .sort((a, b) => (b.suspended_at ?? "").localeCompare(a.suspended_at ?? ""));
  const retired = models.filter(m => m.status === "retired")
    .sort((a, b) => (b.retired_on ?? "").localeCompare(a.retired_on ?? ""));
  return <section>
    <h2>Modele LLM</h2>
    <button disabled={busy} onClick={() => void run("/llm_models/catalog/check")}>Sprawdź teraz</button>
    {busy && <p role="status">Trwa sprawdzanie…</p>}
    {error && <div role="alert">{error.summary}<RequestErrorDetails details={error.details} /></div>}
    <h3>Alerty</h3>
    {loaded && !alerts.length && <p>Brak alertów.</p>}
    <ul>{alerts.map((a, i) => <li key={`${a.kind}-${a.catalog_id ?? a.provider}-${i}`}>
      <strong>{labels[a.kind]}</strong>: {a.provider} {a.model_id}
      {a.deprecation_date && <> — {a.deprecation_date} (pozostało dni: {a.days_left})</>}
      {a.error && <> — {a.error}</>}
      {a.kind === "stale" && <> — ostatni sukces: {a.last_success_at ?? "nigdy"}</>}
      {a.kind === "price" && <span> — za 1 mln tokenów ({a.currency}): wejście {a.active_prices?.input_price_per_million} → {a.catalog_prices?.input_price_per_million}, wyjście {a.active_prices?.output_price_per_million} → {a.catalog_prices?.output_price_per_million}</span>}
      {a.kind === "new" && <button disabled={busy} onClick={() => void run(`/llm_models/alerts/${a.catalog_id}/ack`)}>Przyjąłem</button>}
    </li>)}</ul>
    <h3>Lista dozwolonych modeli</h3>
    <table><thead><tr><th>Model</th><th>Dostawca</th><th>Status</th><th>Dodany</th><th>Data wycofania</th>
      <th>Do zadań specjalnych</th></tr></thead>
      <tbody>{offered.map(m => <tr key={m.id}><td>{m.model_id}</td><td>{m.provider}</td>
        <td>{{ active: "Aktywny", deprecated: "Wycofywany" }[m.status] ?? m.status}</td>
        <td>{m.added_on ?? "—"}</td><td>{m.retires_on ?? "—"}</td>
        <td>{specialTasksCheckbox(m)}</td></tr>)}</tbody>
    </table>
    <h3>Zawieszone modele</h3>
    {loaded && !suspended.length && <p>Brak zawieszonych modeli.</p>}
    {suspended.length > 0 && <table><thead><tr><th>Model</th><th>Dostawca</th><th>Zawieszony</th><th>Powód</th>
      <th>Do zadań specjalnych</th><th></th></tr></thead>
      <tbody>{suspended.map(m => <tr key={m.id}><td>{m.model_id}</td><td>{m.provider}</td>
        <td>{m.suspended_at ?? "—"}</td><td>{m.suspended_reason ?? "—"}</td>
        <td>{specialTasksCheckbox(m)}</td>
        <td><button disabled={busy} onClick={() => void resume(m)}>Wznów</button></td></tr>)}</tbody>
    </table>}
    <h3>Wycofane modele</h3>
    {loaded && !retired.length && <p>Brak wycofanych modeli.</p>}
    {retired.length > 0 && <table><thead><tr><th>Model</th><th>Dostawca</th><th>Dodany</th><th>Wycofany</th><th>Uwagi</th>
      <th>Do zadań specjalnych</th></tr></thead>
      <tbody>{retired.map(m => <tr key={m.id}><td>{m.model_id}</td><td>{m.provider}</td>
        <td>{m.added_on ?? "—"}</td><td>{m.retired_on ?? "—"}</td><td>{m.note ?? "—"}</td>
        <td>{specialTasksCheckbox(m)}</td></tr>)}</tbody>
    </table>}
  </section>;
}
