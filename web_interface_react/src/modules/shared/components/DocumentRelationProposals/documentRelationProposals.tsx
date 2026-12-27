import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";

// Relation proposals resting on this document (ADR-033), decided in place. Nothing reaches the map without a click.

interface Proposal {
  id: number; version: number; axis: string; score: number; valid_from: string; detection_method: string;
  rationale: string | null; from_country: { name_pl: string }; to_country: { name_pl: string };
}

const AXIS: Record<string, string> = { political: "Polityczna", security: "Bezpieczeństwo" };
const SCORE_WORD: Record<string, string> = { "-2": "wroga", "-1": "napięta", "0": "neutralna", "1": "przyjazna", "2": "sojusznicza" };

interface Props { apiUrl: string; apiKey: string; docId: number | string; refreshKey: number; disabled?: boolean }

const DocumentRelationProposals = ({ apiUrl, apiKey, docId, refreshKey, disabled }: Props) => {
  const [proposals, setProposals] = React.useState<Proposal[]>([]);
  const [note, setNote] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [reload, setReload] = React.useState(0);

  React.useEffect(() => { setNote(""); setProposals([]); }, [docId]);
  React.useEffect(() => {
    let cancelled = false;
    Promise.resolve(axios.get(`${apiUrl}/geopolitics/proposals`, { headers: { "x-api-key": apiKey }, params: { document_id: docId } }))
      .then((r) => { if (!cancelled) setProposals(r?.data?.proposals ?? []); })
      .catch(() => { if (!cancelled) setNote("Nie udało się pobrać propozycji relacji."); });
    return () => { cancelled = true; };
  }, [apiUrl, apiKey, docId, refreshKey, reload]);

  const decide = async (item: Proposal, decision: "approve" | "reject") => {
    setBusy(true);
    setNote("");
    try {
      await axios.post(`${apiUrl}/geopolitics/proposals/${item.id}/decision`,
        { decision, expected_version: item.version }, { headers: { "x-api-key": apiKey } });
      setNote(`${decision === "approve" ? "Zatwierdzono" : "Odrzucono"}: ${item.from_country.name_pl} → ${item.to_country.name_pl}.`);
    } catch (error: any) {
      setNote(`Nie udało się zapisać decyzji: ${error?.response?.data?.message || error?.message || "nieznany błąd"}`);
    } finally {
      setBusy(false);
      setReload((n) => n + 1);
    }
  };

  if (proposals.length === 0 && !note) return null;
  return (
    <div style={{ margin: "6px 0", padding: "6px 10px", border: "1px solid #fcd34d", borderRadius: 6, background: "#fffbeb" }}>
      {proposals.length > 0 && (
        <strong>Relacje państw do zatwierdzenia z tego dokumentu ({proposals.length}) · <Link to="/geopolitics?tab=hostile">wrogie działania</Link></strong>
      )}
      <ul aria-label="Propozycje relacji z dokumentu" style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {proposals.map((p) => (
          <li key={p.id} style={{ marginTop: 4 }}>
            <strong>{p.from_country.name_pl} → {p.to_country.name_pl}</strong>{" "}
            {AXIS[p.axis] ?? p.axis}: {SCORE_WORD[String(p.score)]} ({p.score > 0 ? "+" : ""}{p.score}), od {p.valid_from}
            {p.detection_method === "rule" ? " · reguła" : p.detection_method === "llm" ? " · model" : ""}{" "}
            <button type="button" className="button" disabled={busy || disabled} onClick={() => void decide(p, "approve")}>Zatwierdź</button>{" "}
            <button type="button" className="button" disabled={busy || disabled} onClick={() => void decide(p, "reject")}>Odrzuć</button>
            {p.rationale && <div style={{ fontSize: "0.85em", color: "#475569" }}>{p.rationale}</div>}
          </li>
        ))}
      </ul>
      {note && <div role="status">{note}</div>}
    </div>
  );
};

export default DocumentRelationProposals;
