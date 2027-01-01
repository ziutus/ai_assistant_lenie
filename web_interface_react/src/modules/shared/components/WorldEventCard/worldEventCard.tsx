import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import { NewTabMark } from "../NewTabMark";
import WorldEventWebEnrichDialog from "../WorldEventWebEnrichDialog/worldEventWebEnrichDialog";
import { countryLabel, historicalCountryDetails, type CountryRef } from "../../utils/countryDisplay";

// One registry event (ADR-034): dates, kind, names (aliases), participants of three kinds, the documents that
// talk about it. The card owns its small writes and asks the page to reload afterwards.

export interface Kind { code: string; label: string }
export interface Role { code: string; label: string }
const isBefore = (left: string, right: string) => {
  const precision = Math.min(left.length, right.length);
  return left.slice(0, precision) < right.slice(0, precision);
};
export interface Participant {
  type: "country" | "organization" | "person";
  role: string;
  country?: CountryRef;
  organization?: { id: number; name: string };
  person?: { id: number; name: string };
}
export interface WorldEvent {
  id: number; title: string; description: string | null; kind: string;
  event_date: string | null; date_precision: string; event_date_end: string | null; end_date_precision: string | null;
  is_ongoing: boolean; status: string; version: number;
  detection_method?: string; model?: string | null; prompt_version?: string | null;
  aliases: { id: number; alias: string }[];
  participants: Participant[];
  is_series?: boolean; parent_id?: number | null;
  parent?: { id: number; title: string; is_series: boolean } | null;
  children?: { id: number; title: string; status: string; event_date: string | null }[];
  source_count?: number; document_count?: number; mention_names?: string[];
  documents?: { id: number; title: string | null; via: string; chapter_position?: number | null; reader_chapter?: number | null; quote?: string | null }[];
}

export const STATUS_LABEL: Record<string, string> = { proposed: "propozycja", confirmed: "zatwierdzone", rejected: "odrzucone" };
const TYPE_LABEL: Record<string, string> = { country: "kraj", organization: "organizacja", person: "osoba" };

export const errorText = (reason: any): string => {
  const data = reason?.response?.data?.message;
  if (data) return data;
  if (reason?.response) return `serwer odpowiedział błędem ${reason.response.status}`;
  if (reason?.request || reason?.message === "Network Error") return "brak odpowiedzi serwera; sprawdź logi backendu";
  return reason?.message || "nieznany błąd";
};

/** A date at the precision it was recorded with: "2022" for a year, "2026-06" for a month (never "2022-01-01"). */
export const formatPrecise = (date: string, precision?: string | null): string => {
  if (precision === "year") return date.slice(0, 4);
  if (precision === "month") return date.slice(0, 7);
  return date;
};

/** A start–end pair of one dated proposal. A range that is exactly the whole year(s) or month(s) of its precision
 *  reads as "2026" / "2026-06"; a narrower one (a season stored with "year" precision) keeps both full dates. */
export const formatPreciseRange = (start: string, end?: string | null, precision?: string | null): string => {
  if (!end) return formatPrecise(start, precision);
  const lastDayOfMonth = (date: string) => new Date(Date.UTC(+date.slice(0, 4), +date.slice(5, 7), 0)).getUTCDate();
  const wholeYears = precision === "year" && start.endsWith("-01-01") && end.endsWith("-12-31");
  const wholeMonths = precision === "month" && start.endsWith("-01") && +end.slice(8, 10) === lastDayOfMonth(end);
  const [from, to] = wholeYears || wholeMonths
    ? [formatPrecise(start, precision), formatPrecise(end, precision)]
    : [start, end];
  return from === to ? from : `${from} – ${to}`;
};

export const formatDates = (event: Pick<WorldEvent, "event_date" | "event_date_end" | "is_ongoing"> &
  Partial<Pick<WorldEvent, "date_precision" | "end_date_precision">>): string => {
  if (!event.event_date) return "bez daty";
  const start = formatPrecise(event.event_date, event.date_precision);
  if (event.event_date_end) return `${start} – ${formatPrecise(event.event_date_end, event.end_date_precision)}`;
  return event.is_ongoing ? `${start} – trwa` : start;
};

/** A cited document opens at the chapter that holds the quote: in the reader (`/read/:id?chapter=N`, its own
 *  numbering) when `text_md` has the quote, else in the editor view (`/ner/:id/:n`, anchor numbering, 0 = preamble),
 *  else at the reader's own place. Never the whole book: both views show one chapter. */
export const documentLink = (d: {
  id: number; chapter_position?: number | null; reader_chapter?: number | null; quote?: string | null;
}): string => {
  // The quote travels with the link: `/ner` backs and scrolls to its sentences (`?quote=`), the reader marks it
  // (`?highlight=`), so nobody has to read the whole chapter to find the passage.
  const quote = d.quote ? encodeURIComponent(d.quote.slice(0, 400)) : "";
  if (d.reader_chapter != null) return `/read/${d.id}?chapter=${d.reader_chapter}${quote ? `&highlight=${quote}` : ""}`;
  if (d.chapter_position != null) return `/ner/${d.id}/${d.chapter_position}${quote ? `?quote=${quote}` : ""}`;
  return `/read/${d.id}`;
};

export const participantName = (p: Participant): string =>
  p.country?.name_pl ?? p.organization?.name ?? p.person?.name ?? "?";

const participantId = (p: Participant): number => (p.country ?? p.organization ?? p.person)!.id;

interface Props {
  event: WorldEvent;
  kinds: Kind[];
  roles: Role[];
  countries: CountryRef[];
  series?: { id: number; title: string }[];
  apiUrl: string;
  headers: Record<string, string>;
  onChanged: () => void;
  onMessage: (message: string, isError?: boolean) => void;
}

const WorldEventCard = ({ event, kinds, roles, countries, series = [], apiUrl, headers, onChanged, onMessage }: Props) => {
  const [editing, setEditing] = React.useState(false);
  const [enriching, setEnriching] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [form, setForm] = React.useState({
    title: event.title, description: event.description ?? "", kind: event.kind, event_date: event.event_date ?? "",
    event_date_end: event.event_date_end ?? "", is_ongoing: event.is_ongoing,
    is_series: event.is_series ?? false, parent_id: event.parent_id ? String(event.parent_id) : "",
  });
  const [alias, setAlias] = React.useState("");
  const [participant, setParticipant] = React.useState({ type: "country", ref: "", role: "location" });
  const kindLabel = kinds.find((k) => k.code === event.kind)?.label ?? event.kind;
  const url = `${apiUrl}/geo_events/${event.id}`;

  const run = async (action: () => Promise<unknown>, success?: string) => {
    setBusy(true);
    try {
      await action();
      if (success) onMessage(success);
      onChanged();
    } catch (reason: any) {
      onMessage(reason?.response?.status === 409 && /changed since/.test(errorText(reason))
        ? "Ktoś zmienił to wydarzenie w międzyczasie; odświeżam. Spróbuj ponownie."
        : `Nie udało się zapisać: ${errorText(reason)}`, true);
      if (reason?.response?.status === 409) onChanged();
    } finally {
      setBusy(false);
    }
  };

  const save = (e: React.FormEvent) => {
    e.preventDefault();
    const changes: Record<string, unknown> = {};
    if (form.title !== event.title) changes.title = form.title;
    if (form.description !== (event.description ?? "")) changes.description = form.description;
    if (form.kind !== event.kind) changes.kind = form.kind;
    if (form.event_date !== (event.event_date ?? "")) changes.event_date = form.event_date;
    if (form.event_date_end !== (event.event_date_end ?? "")) changes.event_date_end = form.event_date_end;
    if (form.is_ongoing !== event.is_ongoing) changes.is_ongoing = form.is_ongoing;
    if (form.is_series !== (event.is_series ?? false)) changes.is_series = form.is_series;
    if (form.parent_id !== String(event.parent_id ?? "")) changes.parent_id = form.parent_id ? Number(form.parent_id) : null;
    if (Object.keys(changes).length === 0) { setEditing(false); return; }
    void run(async () => {
      await axios.patch(url, { ...changes, expected_version: event.version }, { headers });
      setEditing(false);
    }, "Zapisano wydarzenie.");
  };

  const addParticipant = (e: React.FormEvent) => {
    e.preventDefault();
    const raw = participant.ref.trim();
    if (!raw) return;
    const ref = participant.type !== "country" && /^\d+$/.test(raw) ? Number(raw) : raw;
    void run(async () => {
      await axios.post(`${url}/participants`, { type: participant.type, ref, role: participant.role }, { headers });
      setParticipant({ ...participant, ref: "" });
    });
  };

  const parentOptions = series.filter((s) => s.id !== event.id);
  if (event.parent && !parentOptions.some((s) => s.id === event.parent!.id)) parentOptions.push(event.parent);
  const childrenLabel = event.is_series ? "Edycje" : "Etapy";

  const rolesFor = participant.type === "person" ? roles.filter((r) => r.code !== "location") : roles;
  const historical = countries.filter((country) => country.entity_kind === "historical");
  const start = event.event_date;
  const matchingHistorical = start ? historical.filter((country) => {
    const end = event.event_date_end ?? start;
    return (!country.valid_to || !isBefore(country.valid_to, start))
      && (event.is_ongoing || !country.valid_from || !isBefore(end, country.valid_from))
      && (country.valid_from || country.valid_to);
  }) : [];
  const otherHistorical = historical.filter((country) => !matchingHistorical.includes(country));

  return (
    <li style={{ padding: "8px 10px", marginBottom: 8, border: "1px solid #e2e8f0", borderRadius: 6, background: "#fff" }}>
      <div>
        <strong>{event.title}</strong>{" "}
        <span style={{ color: "#64748b", fontSize: "0.85em" }}>
          {event.is_series ? "cykl · " : ""}{kindLabel} · {formatDates(event)} · {STATUS_LABEL[event.status] ?? event.status}
          {event.detection_method === "llm" ? ` · ${event.model ?? "model"}${event.prompt_version ? `, prompt ${event.prompt_version}` : ""}` : ""}
        </span>
      </div>
      {event.description && <div style={{ margin: "4px 0" }}>{event.description}</div>}
      {event.parent && (
        <div style={{ fontSize: "0.85em", margin: "4px 0" }}>
          <span style={{ color: "#64748b" }}>{event.parent.is_series ? "Część cyklu: " : "Część wydarzenia: "}</span>
          <Link to={`/world-events?parent=${event.parent.id}`}>{event.parent.title}</Link>
        </div>
      )}
      {(event.children?.length ?? 0) > 0 && (
        <div style={{ fontSize: "0.85em", margin: "4px 0" }} aria-label={childrenLabel}>
          <Link to={`/world-events?parent=${event.id}`}>{childrenLabel} ({event.children!.length})</Link>
          <span style={{ color: "#64748b" }}>: </span>
          {event.children!.map((c) => (
            <span key={c.id} style={{ marginRight: 10 }}>{c.title}{c.event_date ? ` (${c.event_date})` : ""}</span>
          ))}
        </div>
      )}

      <div style={{ fontSize: "0.9em", margin: "4px 0" }} aria-label="Uczestnicy">
        {event.participants.length === 0
          ? <span style={{ color: "#94a3b8" }}>Bez uczestników (kraj nie jest wymagany).</span>
          : event.participants.map((p) => {
            const historicalDetails = historicalCountryDetails(p.country);
            return (
              <span key={`${p.type}-${participantId(p)}-${p.role}`}
                style={{ display: "inline-block", margin: "0 6px 4px 0", padding: "1px 8px", borderRadius: 10, background: "#f1f5f9" }}
                title={TYPE_LABEL[p.type]}>
                {p.type === "organization" ? "🏢 " : p.type === "person" ? "👤 " : "🌍 "}
                {participantName(p)}{" "}
                {editing
                  ? (
                    <select aria-label={`Rola: ${participantName(p)}`} value={p.role} disabled={busy}
                      onChange={(e) => {
                        const new_role = e.target.value;
                        void run(() => axios.patch(`${url}/participants`,
                          { type: p.type, id: participantId(p), role: p.role, new_role }, { headers }), "Zmieniono rolę.");
                      }}>
                      {(p.type === "person" ? roles.filter((r) => r.code !== "location") : roles)
                        .map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}
                    </select>
                  )
                  : <>({roles.find((r) => r.code === p.role)?.label ?? p.role})</>}
                {historicalDetails && <span style={{ marginLeft: 6, padding: "1px 5px", borderRadius: 4, background: "#ede9fe", color: "#4c1d95" }}>
                  {historicalDetails}
                </span>}
                <button type="button" aria-label={`Usuń uczestnika ${participantName(p)}`} disabled={busy}
                  style={{ border: 0, background: "none", cursor: "pointer", color: "#94a3b8" }}
                  onClick={() => run(() => axios.delete(`${url}/participants`, { headers, data: { type: p.type, id: participantId(p), role: p.role } }))}>×</button>
              </span>
            );
          })}
      </div>

      <div style={{ fontSize: "0.85em", margin: "4px 0" }} aria-label="Nazwy">
        <span style={{ color: "#64748b" }}>Nazwy: </span>
        {event.aliases.map((a) => (
          <span key={a.id} style={{ marginRight: 8 }}>
            {a.alias}
            {a.alias !== event.title && (
              <button type="button" aria-label={`Usuń nazwę ${a.alias}`} disabled={busy}
                style={{ border: 0, background: "none", cursor: "pointer", color: "#94a3b8" }}
                onClick={() => run(() => axios.delete(`${url}/aliases/${a.id}`, { headers }))}>×</button>
            )}
          </span>
        ))}
      </div>

      {(event.documents?.length ?? 0) > 0 && (
        <div style={{ fontSize: "0.85em", margin: "4px 0" }} aria-label="Dokumenty">
          <span style={{ color: "#64748b" }}>Dokumenty ({event.document_count}): </span>
          {event.documents!.map((d) => (
            <Link key={d.id} to={documentLink(d)} target="_blank" rel="noopener noreferrer" style={{ marginRight: 10 }}
              title={d.chapter_position != null ? `Cytat w rozdziale ${d.chapter_position === 0 ? "wstępnym" : d.chapter_position}` : undefined}>
              {d.title || `Dokument ${d.id}`}{d.via === "mention" ? " ⟲" : ""}
              {d.chapter_position != null && d.chapter_position > 0 ? ` (rozdz. ${d.chapter_position})` : ""}
              <NewTabMark to={documentLink(d)} />
            </Link>
          ))}
        </div>
      )}

      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 6 }}>
        <button type="button" className="button" onClick={() => setEnriching(true)}>🌐 Uzupełnij z internetu</button>
        {event.status === "proposed" && <>
          <button type="button" className="button" disabled={busy}
            onClick={() => run(() => axios.patch(url, { status: "confirmed" }, { headers }))}>Zatwierdź</button>
          <button type="button" className="button" disabled={busy}
            onClick={() => run(() => axios.patch(url, { status: "rejected" }, { headers }))}>Odrzuć</button>
        </>}
        <button type="button" className="button" onClick={() => setEditing(!editing)}>{editing ? "Zamknij edycję" : "Edytuj"}</button>
      </div>

      {enriching && <WorldEventWebEnrichDialog event={event} kinds={kinds} apiUrl={apiUrl} headers={headers}
        onClose={() => setEnriching(false)} onChanged={onChanged} />}
      {editing && (
        <div style={{ marginTop: 8, padding: 8, background: "#f8fafc", borderRadius: 6 }}>
          <form onSubmit={save} aria-label="Edycja wydarzenia" style={{ display: "grid", gap: 6 }}>
            <label>Nazwa <input aria-label="Nazwa wydarzenia" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} style={{ width: "100%" }} /></label>
            <label>Rodzaj{" "}
              <select aria-label="Rodzaj" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
                {kinds.map((k) => <option key={k.code} value={k.code}>{k.label}</option>)}
              </select>
            </label>
            <label>Początek <input aria-label="Data początku" placeholder="RRRR-MM-DD, RRRR-MM, RRRR albo puste" value={form.event_date} onChange={(e) => setForm({ ...form, event_date: e.target.value })} /></label>
            <label>Koniec <input aria-label="Data końca" placeholder="puste = brak" value={form.event_date_end} disabled={form.is_ongoing} onChange={(e) => setForm({ ...form, event_date_end: e.target.value })} /></label>
            <label><input type="checkbox" aria-label="Trwa nadal" checked={form.is_ongoing} onChange={(e) => setForm({ ...form, is_ongoing: e.target.checked, event_date_end: e.target.checked ? "" : form.event_date_end })} /> trwa nadal (koniec nieznany)</label>
            <label>Opis <textarea aria-label="Opis wydarzenia" rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} style={{ width: "100%" }} /></label>
            <label><input type="checkbox" aria-label="To cykl" checked={form.is_series}
              onChange={(e) => setForm({ ...form, is_series: e.target.checked, parent_id: e.target.checked ? "" : form.parent_id })} /> to cykl (np. coroczny szczyt); jego edycje to osobne wydarzenia</label>
            {!form.is_series && <label>Należy do{" "}
              <select aria-label="Należy do" value={form.parent_id} onChange={(e) => setForm({ ...form, parent_id: e.target.value })}>
                <option value="">— nic —</option>
                {parentOptions.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
              </select>
            </label>}
            <div><button type="submit" className="button" disabled={busy}>Zapisz</button></div>
          </form>

          <form onSubmit={(e) => { e.preventDefault(); if (alias.trim()) void run(async () => { await axios.post(`${url}/aliases`, { alias }, { headers }); setAlias(""); }); }}
            aria-label="Dodaj nazwę" style={{ display: "flex", gap: 6, marginTop: 8 }}>
            <input aria-label="Nowa nazwa" placeholder="inna nazwa tego wydarzenia" value={alias} onChange={(e) => setAlias(e.target.value)} />
            <button type="submit" className="button" disabled={busy}>Dodaj nazwę</button>
          </form>

          <form onSubmit={addParticipant} aria-label="Dodaj uczestnika" style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
            <select aria-label="Typ uczestnika" value={participant.type}
              onChange={(e) => setParticipant({ type: e.target.value, ref: "", role: e.target.value === "person" ? "subject" : "location" })}>
              {Object.entries(TYPE_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            {participant.type === "country"
              ? <select aria-label="Kraj uczestnika" value={participant.ref} onChange={(e) => setParticipant({ ...participant, ref: e.target.value })}>
                <option value="">— kraj —</option>
                {matchingHistorical.length > 0 && <optgroup label="Państwa historyczne z okresu wydarzenia">
                  {matchingHistorical.map((c) => <option key={c.id} value={c.slug}>{countryLabel(c)}</option>)}
                </optgroup>}
                <optgroup label="Współczesny katalog">
                  {countries.filter((c) => c.entity_kind !== "historical").map((c) => <option key={c.id} value={c.slug}>{countryLabel(c)}</option>)}
                </optgroup>
                {otherHistorical.length > 0 && <optgroup label="Pozostałe państwa historyczne">
                  {otherHistorical.map((c) => <option key={c.id} value={c.slug}>{countryLabel(c)}</option>)}
                </optgroup>}
              </select>
              : <input aria-label="Uczestnik (id lub dokładna nazwa)" placeholder="id lub dokładna nazwa z rejestru" value={participant.ref}
                onChange={(e) => setParticipant({ ...participant, ref: e.target.value })} />}
            <select aria-label="Rola uczestnika" value={participant.role} onChange={(e) => setParticipant({ ...participant, role: e.target.value })}>
              {rolesFor.map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}
            </select>
            <button type="submit" className="button" disabled={busy}>Dodaj uczestnika</button>
          </form>
        </div>
      )}
    </li>
  );
};

export default WorldEventCard;
