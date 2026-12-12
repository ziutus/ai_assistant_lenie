import React from "react";
import axios from "axios";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";
import { probeBackend } from "../../utils/backendProbe";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";

const platforms: Record<string, string> = {
  youtube: "YouTube", spotify: "Spotify", patronite: "Patronite", website: "Strona internetowa", other: "Inna",
};
const roles: Record<string, string> = {
  author: "autor", host: "prowadzący", instructor: "instruktor", guest: "gość", other: "inna rola",
};
type Fields = { platform: string; name: string; url: string | null; external_id: string | null; is_paid: boolean; subscribed: boolean };
type Channel = Fields & { id: number; document_count: number };
type Source = { id: number; name: string; role: string; channels: Channel[] };
type Props = { personId: number; apiUrl: string; apiKey: string };
const empty: Fields = { platform: "youtube", name: "", url: "", external_id: "", is_paid: false, subscribed: false };

function AddChannel({ disabled, save }: { disabled: boolean; save: (fields: Fields) => Promise<boolean> }) {
  const [fields, setFields] = React.useState(empty);
  return <form onSubmit={async (event) => {
    event.preventDefault();
    if (await save(fields)) setFields(empty);
  }}>
    <fieldset disabled={disabled}>
      <legend>Dodaj kanał</legend>
      <label>Platforma <select value={fields.platform} onChange={(e) => setFields({ ...fields, platform: e.target.value })}>
        {Object.entries(platforms).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>{" "}
      <label>Nazwa <input required value={fields.name} onChange={(e) => setFields({ ...fields, name: e.target.value })} /></label>{" "}
      <label>Adres URL <input type="url" value={fields.url ?? ""} onChange={(e) => setFields({ ...fields, url: e.target.value })} /></label>{" "}
      <label>Identyfikator zewnętrzny <input maxLength={200} value={fields.external_id ?? ""}
        onChange={(e) => setFields({ ...fields, external_id: e.target.value })} /></label>{" "}
      <label><input type="checkbox" checked={fields.is_paid} onChange={(e) => setFields({ ...fields, is_paid: e.target.checked })} /> Płatny</label>{" "}
      <label><input type="checkbox" checked={fields.subscribed} onChange={(e) => setFields({ ...fields, subscribed: e.target.checked })} /> Subskrybuję</label>{" "}
      <button type="submit" disabled={!fields.name.trim()}>Dodaj kanał</button>
    </fieldset>
  </form>;
}

function SourceChannels({ personId, apiUrl, apiKey }: Props) {
  const [sources, setSources] = React.useState<Source[]>([]);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [deleting, setDeleting] = React.useState<number | null>(null);
  const headers = React.useMemo(() => ({ "x-api-key": apiKey }), [apiKey]);
  const fail = React.useCallback(async (cause: unknown, operation: string, startedAt: number) => {
    console.error(cause);
    const info = describeRequestError(cause, operation, { startedAt, context: { Osoba: personId } });
    setError(info);
    if (!(cause as { response?: unknown })?.response) {
      const lines = await probeBackend(apiUrl);
      setError((current) => current === info ? { ...info, details: `${info.details}\n${lines.join("\n")}` } : current);
    }
  }, [personId, apiUrl]);
  const load = React.useCallback(async () => {
    const response = await axios.get(`${apiUrl}/persons/${personId}/channels`, { headers });
    setSources(response.data.sources);
  }, [apiUrl, personId, headers]);
  React.useEffect(() => {
    const started = Date.now();
    void load().catch((cause) => fail(cause, "Nie udało się pobrać kanałów", started));
  }, [load, fail]);

  const mutate = async (action: () => Promise<unknown>, operation: string) => {
    const started = Date.now();
    setBusy(true); setError(null);
    try {
      await action();
      setDeleting(null);
      await load();
      return true;
    } catch (cause) {
      await fail(cause, operation, started);
      return false;
    } finally { setBusy(false); }
  };
  if (!sources.length && !error) return null;
  return <section aria-label="Kanały" style={{ marginTop: 12 }}>
    <h3>Kanały ({sources.reduce((total, source) => total + source.channels.length, 0)})</h3>
    {error && <div role="alert">{error.summary}<RequestErrorDetails details={error.details} /></div>}
    {sources.map((source) => <section key={source.id} aria-label={source.name}>
      <h4>{source.name} — {roles[source.role] ?? source.role}</h4>
      <ul>{source.channels.map((channel) => <li key={channel.id}>
        <span>{platforms[channel.platform]}: </span>
        {channel.url && /^https?:\/\//i.test(channel.url)
          ? <a href={channel.url} target="_blank" rel="noreferrer">{channel.name}</a> : <span>{channel.name}</span>}
        {" "}<span>Dokumenty: {channel.document_count}</span>{" "}
        {(["is_paid", "subscribed"] as const).map((field) => <label key={field}>
          <input type="checkbox" checked={channel[field]} disabled={busy}
            onChange={(event) => void mutate(() => axios.patch(`${apiUrl}/source_channels/${channel.id}`,
              { [field]: event.target.checked }, { headers }), "Nie udało się zapisać kanału")} />
          {field === "is_paid" ? "Płatny" : "Subskrybuję"}{" "}
        </label>)}
        {deleting === channel.id ? <>
          <span>Usunąć kanał „{channel.name}”?</span>{" "}
          <button type="button" disabled={busy} onClick={() => void mutate(
            () => axios.delete(`${apiUrl}/source_channels/${channel.id}`, { headers }), "Nie udało się usunąć kanału",
          )}>Potwierdź usunięcie</button>{" "}
          <button type="button" disabled={busy} onClick={() => setDeleting(null)}>Anuluj</button>
        </> : <button type="button" disabled={busy} onClick={() => setDeleting(channel.id)}>Usuń</button>}
      </li>)}</ul>
      <AddChannel disabled={busy} save={(fields) => mutate(
        () => axios.post(`${apiUrl}/sources/${source.id}/channels`, fields, { headers }), "Nie udało się dodać kanału",
      )} />
    </section>)}
  </section>;
}

export default function SourceChannelsForPerson(props: Props) {
  return <SourceChannels key={`${props.apiUrl}:${props.personId}:${props.apiKey}`} {...props} />;
}
