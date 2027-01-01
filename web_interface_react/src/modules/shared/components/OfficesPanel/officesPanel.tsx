import ElementMenu from "../ElementMenu/elementMenu";
import React from "react";
import axios from "axios";
import type { ElementAction } from "../../utils/debugData";
import { Link } from "react-router-dom";
import { AuthorizationContext } from "../../context/authorizationContext";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";
import { probeBackend } from "../../utils/backendProbe";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import CollapsibleSection from "../CollapsibleSection/collapsibleSection";

export interface OfficeMention {
  reader_chapter_position?: number | null;
  id: number; chapter_position: number; phrase: string; anchor_quote: string; office_code: string;
  country_slug?: string | null;
  /** Set by the server: proposals sharing it have the same office, person and time evidence. */
  group_key?: string | null;
  person_id: number | null; person_name: string | null; wikidata_qid: string | null;
  evidence: string; manual_year: number | null; status: "proposed" | "confirmed" | "rejected";
  candidates: { qid: string; name: string; start: string | null; end: string | null; person_id: number | null }[];
}

export function officeTitle(row: OfficeMention): string {
  const name = row.person_name || row.candidates.map(c => c.name).join(" lub ");
  return `${name || "Osoba nierozpoznana"} — ${row.phrase}; ${row.evidence}${row.status === "proposed" ? " (przypuszczenie)" : ""}`;
}

export function officeActions(row: OfficeMention, decide: (status: "confirmed" | "rejected") => void, suffix = ""): ElementAction[] {
  return [
    ...(row.status !== "confirmed" ? [{ label: `Zatwierdź${suffix}`, onSelect: () => decide("confirmed") }] : []),
    ...(row.status !== "rejected" ? [{ label: `Odrzuć${suffix}`, onSelect: () => decide("rejected") }] : []),
  ];
}

export async function officeError(error: unknown, apiUrl: string, docId?: string, startedAt?: number) {
  console.error("Office request failed", error);
  const info = describeRequestError(error, "Nie udało się obsłużyć stanowisk", { startedAt, context: { Dokument: docId } });
  if (axios.isAxiosError(error) && !error.response) info.details += `\n${(await probeBackend(apiUrl)).join("\n")}`;
  return info;
}

export function useOffices(docId?: string, refreshKey = 0) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [items, setItems] = React.useState<OfficeMention[]>([]);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  React.useEffect(() => {
    let active = true;
    setItems([]); setError(null);
    if (!docId) return;
    const startedAt = Date.now();
    axios.get(`${apiUrl}/document/${docId}/offices`, { headers: { "x-api-key": apiKey ?? "" } })
      .then(r => { if (active) setItems(r.data.items ?? []); })
      .catch(async e => { const info = await officeError(e, apiUrl, docId, startedAt); if (active) setError(info); });
    return () => { active = false; };
  }, [apiUrl, apiKey, docId, refreshKey]);
  return { items, error };
}

export function OfficeError({ error }: { error: RequestErrorInfo | null }) {
  return error ? <div role="alert">{error.summary}<RequestErrorDetails details={error.details} /></div> : null;
}

function OfficeRow({ docId, row, busy, action, search }: {
  docId: string | number | undefined; row: OfficeMention; busy: boolean;
  action: (method: "patch" | "delete" | "post", path: string, data?: object) => Promise<void>;
  search: (q: string) => Promise<{ id: number; canonical_name: string }[]>;
}) {
  const [year, setYear] = React.useState(row.manual_year == null ? "" : String(row.manual_year));
  const [query, setQuery] = React.useState("");
  const [persons, setPersons] = React.useState<{ id: number; canonical_name: string }[]>([]);
  const requestNumber = React.useRef(0);
  React.useEffect(() => { setYear(row.manual_year == null ? "" : String(row.manual_year)); }, [row.manual_year]);
  const path = `/office_mentions/${row.id}`;
  return <li style={{ marginBottom: 12 }}>
    <strong>{row.phrase}</strong>{" — "}
    {row.person_id ? <Link to={`/persons/${row.person_id}`}>{row.person_name}</Link> : row.person_name || "Osoba nierozpoznana"}
    <ElementMenu docId={docId} chapter={{ position: row.chapter_position }} element="Stanowisko" name={row.phrase}
      actions={busy ? undefined : officeActions(row, (status) => void action("patch", path, { status }))}
      details={[["ID stanowiska", row.id], ["Osoba", row.person_name], ["ID osoby w rejestrze", row.person_id], ["Status", row.status]]} />
    <div>{row.evidence}</div>
    <div>{row.status === "confirmed" && row.evidence.startsWith("nazwisko w tekście i Wikidata") ? "Zatwierdzone automatycznie"
      : ({ proposed: "System zaproponował", confirmed: "Zatwierdziłem", rejected: "Odrzuciłem" })[row.status]}</div>
    <fieldset disabled={busy} style={{ border: 0, padding: 0 }}>
      {row.status !== "confirmed" && <button onClick={() => action("patch", path, { status: "confirmed" })}>Zatwierdź</button>}
      {row.status !== "rejected" && <button onClick={() => action("patch", path, { status: "rejected" })}>Odrzuć</button>}
      {row.status !== "proposed" && <button onClick={() => action("patch", path, { status: "proposed" })}>Przywróć</button>}
      <label> Rok <input aria-label={`Rok: ${row.phrase}`} type="number" min={1800} value={year}
        onChange={e => setYear(e.target.value)} style={{ width: 85 }} /></label>
      <button onClick={() => action("patch", path, { manual_year: year === "" ? null : Number(year) })}>Przelicz</button>
      {row.candidates.length > 1 && <label> Kandydat <select aria-label={`Kandydat: ${row.phrase}`} value={row.wikidata_qid ?? ""}
        onChange={e => { if (e.target.value) void action("patch", path, { candidate_qid: e.target.value }); }}>
        <option value="">Wybierz osobę</option>
        {row.candidates.map(c => <option key={c.qid} value={c.qid}>{c.name} ({c.start ?? "?"}–{c.end ?? "obecnie"})</option>)}
      </select></label>}
      <label> Inna osoba z rejestru <input value={query} onChange={async e => {
        const q = e.target.value, n = ++requestNumber.current; setQuery(q);
        const results = q.trim().length >= 2 ? await search(q) : [];
        if (n === requestNumber.current) setPersons(results);
      }} /></label>
      {persons.length > 0 && <select aria-label="Osoba z rejestru" value="" onChange={e => {
        if (e.target.value) { void action("patch", path, { person_id: Number(e.target.value) }); setPersons([]); setQuery(""); }
      }}><option value="">Wybierz osobę</option>{persons.map(p => <option key={p.id} value={p.id}>{p.canonical_name}</option>)}</select>}
      {!row.person_id && row.person_name && row.wikidata_qid && <button onClick={() => action("post", `${path}/add_person`)}>Dodaj do rejestru osób</button>}
      <button onClick={() => action("delete", path)}>Usuń stanowisko</button>
    </fieldset>
  </li>;
}

/** Proposals the server marked as one group are reviewed together; every other proposal stays alone. */
export function groupProposals(proposals: OfficeMention[]): OfficeMention[][] {
  const groups: OfficeMention[][] = [];
  const byKey = new Map<string, OfficeMention[]>();
  for (const row of proposals) {
    const group = row.group_key ? byKey.get(row.group_key) : undefined;
    if (group) { group.push(row); continue; }
    const next = [row];
    groups.push(next);
    if (row.group_key) byKey.set(row.group_key, next);
  }
  return groups;
}

export default function OfficesPanel({ docId, currentChapter, items, onChanged, hideDetect }: {
  docId: string; currentChapter: number; items: OfficeMention[]; onChanged: () => void;
  /** The host keeps "Wykryj stanowiska" among its own chapter buttons. */
  hideDetect?: boolean;
}) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const [warnings, setWarnings] = React.useState<string[]>([]);
  const headers = { "x-api-key": apiKey ?? "" };
  const action = async (method: "patch" | "delete" | "post", path: string, data?: object) => {
    setBusy(true); setError(null); setWarnings([]);
    const startedAt = Date.now();
    try {
      const response = await axios.request({ method, url: apiUrl + path, data, headers });
      setWarnings(response.data.warnings ?? []); onChanged();
    } catch (e) { setError(await officeError(e, apiUrl, docId, startedAt)); }
    finally { setBusy(false); }
  };
  const search = async (q: string) => {
    const startedAt = Date.now();
    try { return (await axios.get(`${apiUrl}/persons`, { params: { q }, headers })).data.persons ?? []; }
    catch (e) { setError(await officeError(e, apiUrl, docId, startedAt)); return []; }
  };
  const chapterItems = items.filter(r => r.chapter_position === currentChapter);
  const groups = React.useMemo(() => groupProposals(chapterItems.filter(r => r.status === "proposed")), [items, currentChapter]);
  const decideGroup = async (group: OfficeMention[], status: "confirmed" | "rejected") => {
    setBusy(true); setError(null); setWarnings([]);
    const startedAt = Date.now();
    try {
      // One request: the server changes every occurrence or none.
      await axios.post(`${apiUrl}/document/${docId}/offices/decide`, { ids: group.map(r => r.id), status }, { headers });
    } catch (e) { setError(await officeError(e, apiUrl, docId, startedAt)); }
    finally { onChanged(); setBusy(false); }
  };
  const reviewed = (status: "confirmed" | "rejected", label: string) => {
    const rows = chapterItems.filter(row => row.status === status);
    return rows.length > 0 && <CollapsibleSection title={`${label} (${rows.length})`}>
      <ul>{rows.map(row => <OfficeRow docId={docId} key={row.id} row={row} busy={busy} action={action} search={search} />)}</ul>
    </CollapsibleSection>;
  };
  return <div role="group" aria-label="Stanowiska" style={{ marginTop: 8, fontSize: "0.9em" }}>
    <strong style={{ marginRight: 8 }}>Stanowiska</strong>
    {!hideDetect && <button disabled={busy} onClick={() => action("post", `/document/${docId}/chapter/${currentChapter}/offices/detect`)}>Wykryj stanowiska</button>}
    {busy && <span role="status"> Przetwarzanie stanowisk…</span>}
    <OfficeError error={error} />
    {warnings.map((w, i) => <p role="status" key={i}>{w}</p>)}
    {groups.length > 0 && <><div>Do zatwierdzenia</div><ul>{groups.map(group => group.length === 1
      ? <OfficeRow docId={docId} key={group[0].id} row={group[0]} busy={busy} action={action} search={search} />
      : <li key={group[0].id} style={{ marginBottom: 12 }}>
        <strong>{[...new Set(group.map(r => r.phrase))].join(" / ")}</strong> — {group[0].person_name} ({group.length} wystąpień)
        <ElementMenu docId={docId} element="Grupa stanowisk" name={group[0].phrase}
          actions={busy ? undefined : [
            { label: "Zatwierdź wszystkie", onSelect: () => void decideGroup(group, "confirmed") },
            { label: "Odrzuć wszystkie", onSelect: () => void decideGroup(group, "rejected") },
          ]}
          details={[["ID stanowisk", group.map(r => r.id).join(", ")], ["Osoba", group[0].person_name]]} />
        <div>{group[0].evidence}</div>
        <button disabled={busy} onClick={() => void decideGroup(group, "confirmed")}>Zatwierdź wszystkie</button>{" "}
        <button disabled={busy} onClick={() => void decideGroup(group, "rejected")}>Odrzuć wszystkie</button>
        <CollapsibleSection title="Pokaż wystąpienia i edytuj osobno">
          <ul>{group.map(row => <React.Fragment key={row.id}>
            <OfficeRow docId={docId} row={row} busy={busy} action={action} search={search} />
            <li aria-label={`Cytat: ${row.phrase}`}>{row.anchor_quote}</li>
          </React.Fragment>)}</ul>
        </CollapsibleSection>
      </li>)}</ul></>}
    {reviewed("confirmed", "Zatwierdzone")}
    {reviewed("rejected", "Odrzuciłem")}
  </div>;
}
