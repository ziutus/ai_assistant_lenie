import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import { COUNTRY_SLUG_TO_ISO3 } from "../../data/countryIso";
import { ISO3_TO_NAME_PL } from "../../data/countryNames";
import { describeRequestError } from "../../utils/requestError";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";

interface CountryTie {
  id: number;
  country_slug: string;
  name_pl: string;
  relation: string;
}

interface SeatSuggestion {
  country_slug: string;
  name_pl: string;
  document_id: number;
  quote: string;
}

const COUNTRY_OPTIONS = Object.entries(COUNTRY_SLUG_TO_ISO3)
  .map(([slug, iso]) => ({ slug, name: ISO3_TO_NAME_PL[iso] ?? slug }))
  .sort((a, b) => a.name.localeCompare(b.name, "pl"));

/** Headquarters country of one registry organization, opened from its chip menu. Saving replaces
 *  the "based_in" ties; "operates_in" and "linked_to" are edited on the organization page. */
export default function OrganizationCountryForm({ apiUrl, apiKey, organizationId, name, onSaved, onClose }: {
  apiUrl: string;
  apiKey: string;
  organizationId: number;
  name: string;
  onSaved: () => void;
  onClose: () => void;
}) {
  const [seats, setSeats] = React.useState<CountryTie[] | null>(null);
  const [slug, setSlug] = React.useState("");
  const [suggestions, setSuggestions] = React.useState<SeatSuggestion[]>([]);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<ReturnType<typeof describeRequestError> | null>(null);
  const url = `${apiUrl}/organizations/${organizationId}/countries`;
  const headers = { "x-api-key": apiKey };

  const report = (cause: unknown, operation: string, startedAt: number) =>
    setError(describeRequestError(cause, operation, { startedAt, context: { Organizacja: organizationId } }));

  React.useEffect(() => {
    const startedAt = Date.now();
    axios.get(url, { headers })
      .then((response) => {
        const based: CountryTie[] = (response.data.countries ?? []).filter((tie: CountryTie) => tie.relation === "based_in");
        setSeats(based);
        setSlug(based[0]?.country_slug ?? "");
        setSuggestions(response.data.seat_suggestions ?? []);
      })
      .catch((cause) => report(cause, "Nie udało się pobrać kraju organizacji", startedAt));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, apiKey]);

  const save = async () => {
    const startedAt = Date.now();
    setBusy(true);
    setError(null);
    try {
      // Add the new seat first: a failure then leaves the old one in place.
      if (slug) {
        const suggestion = suggestions.find((item) => item.country_slug === slug);
        const note = suggestion ? { note: `Dokument #${suggestion.document_id} – „${suggestion.quote}”` } : {};
        await axios.post(url, { country_slug: slug, relation: "based_in", ...note }, { headers });
      }
      for (const seat of seats ?? []) {
        if (seat.country_slug !== slug) await axios.delete(`${url}/${seat.id}`, { headers });
      }
      onSaved();
    } catch (cause) {
      report(cause, "Nie udało się zapisać kraju siedziby", startedAt);
      setBusy(false);
    }
  };

  return (
    <div role="form" aria-label={`Kraj siedziby: ${name}`}
      style={{ marginTop: 8, padding: 8, background: "#f0fff4", borderRadius: 6 }}>
      <label>
        Kraj siedziby dla <strong>{name}</strong>{" "}
        <select value={slug} disabled={seats === null || busy} onChange={(event) => setSlug(event.target.value)}>
          <option value="">— brak —</option>
          {COUNTRY_OPTIONS.map((country) => <option key={country.slug} value={country.slug}>{country.name}</option>)}
        </select>
      </label>
      <button type="button" className="button" style={{ marginLeft: 8 }} disabled={seats === null || busy}
        onClick={() => void save()}>Zapisz</button>
      <button type="button" className="button" style={{ marginLeft: 8 }} onClick={onClose}>Anuluj</button>
      {suggestions.length > 0 && (
        <ul aria-label="Propozycje kraju siedziby">
          {suggestions.map((item) => (
            <li key={item.country_slug}>
              <button type="button" className="button" disabled={busy} onClick={() => setSlug(item.country_slug)}>
                Wybierz {item.name_pl}
              </button>{" "}
              <q>{item.quote}</q>{" "}
              <Link to={`/read/${item.document_id}`} target="_blank" rel="noopener noreferrer">
                Dokument #{item.document_id} ⧉
              </Link>
            </li>
          ))}
        </ul>
      )}
      <div style={{ fontSize: "0.9em", color: "#475569", marginTop: 4 }}>
        Grupy „Międzynarodowe” i „Bloki państw” wyznacza typ organizacji, nie kraj siedziby —{" "}
        <Link to={`/organizations/${organizationId}`} target="_blank" rel="noopener noreferrer">zmień w rejestrze ⧉</Link>
      </div>
      {error && <div role="alert">{error.summary}<RequestErrorDetails details={error.details} /></div>}
    </div>
  );
}
