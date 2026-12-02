import React from "react";
import axios from "axios";
import RelationshipGraph, { type RelationshipGraphData } from "../RelationshipGraph/relationshipGraph";
import { errorText } from "../EntityRelations/types";

interface Props {
  apiUrl: string;
  apiKey: string;
  organizationId: number;
  /** Bump to reload after a relation was added or removed elsewhere on the page. */
  refreshKey?: number;
}

const DEPTHS = [1, 2, 3];
const GRAPH_HEIGHT = 600;

/** Graph of the organization's relations (units, parent formations, countries, people) up to N steps away. */
export default function OrganizationGraph({ apiUrl, apiKey, organizationId, refreshKey = 0 }: Props) {
  const [depth, setDepth] = React.useState(2);
  const [data, setData] = React.useState<RelationshipGraphData | null>(null);
  const [truncated, setTruncated] = React.useState(false);
  const [error, setError] = React.useState("");

  React.useEffect(() => {
    let active = true;
    setError("");
    axios.get(`${apiUrl}/organizations/${organizationId}/graph`, { headers: { "x-api-key": apiKey }, params: { depth } })
      .then(response => {
        if (!active) return;
        setData({ nodes: response.data.nodes ?? [], edges: response.data.edges ?? [] });
        setTruncated(Boolean(response.data.truncated));
      })
      .catch(e => { if (active) { setData(null); setError(errorText(e)); } });
    return () => { active = false; };
  }, [apiUrl, apiKey, organizationId, depth, refreshKey]);

  return (
    <section aria-label="Graf powiązań organizacji" style={{ marginTop: 12 }}>
      <label style={{ fontSize: "0.85em" }}>
        Zasięg grafu:{" "}
        <select value={depth} onChange={event => setDepth(Number(event.target.value))} aria-label="Zasięg grafu (liczba kroków)">
          {DEPTHS.map(value => <option key={value} value={value}>{value} {value === 1 ? "krok" : "kroki"}</option>)}
        </select>
      </label>
      {error && <p role="alert">{error}</p>}
      {data && data.nodes.length < 2 && <p style={{ color: "#64748b", fontSize: "0.85em" }}>Brak powiązań do narysowania.</p>}
      {data && <RelationshipGraph data={data} height={GRAPH_HEIGHT} controls />}
      {truncated && <p role="status" style={{ color: "#b45309", fontSize: "0.8em" }}>
        Graf jest obcięty (zbyt wiele węzłów) — zmniejsz zasięg, aby zobaczyć całość najbliższego otoczenia.
      </p>}
    </section>
  );
}
