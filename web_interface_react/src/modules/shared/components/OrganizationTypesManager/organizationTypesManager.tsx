import React from "react";
import axios from "axios";
import CollapsibleSection from "../CollapsibleSection/collapsibleSection";

export interface OrganizationTypeItem {
  code: string;
  label: string;
  description: string | null;
  sort_order: number;
  organization_count: number;
}

interface Props {
  apiUrl: string;
  apiKey: string;
  types: OrganizationTypeItem[];
  untypedCount: number;
  // called after every successful change so the page can reload the list and the filter
  onChanged: () => void;
  // opens the list filtered to one type ("none" = organizations without a type)
  onShowType: (code: string) => void;
}

const COUNTRY = "country";
const CODE_HINT = "Kod: 2–30 znaków, małe litery, cyfry i podkreślenia, zaczyna się od litery";

// Dictionary of organization types (GET/POST /organization_types, PATCH/DELETE .../<code>, POST .../<code>/merge).
// Deleting and merging are two-step (no native dialogs); the "country" type is never offered for either.
const OrganizationTypesManager = ({ apiUrl, apiKey, types, untypedCount, onChanged, onShowType }: Props) => {
  const jsonHeaders = { "Content-Type": "application/json", "x-api-key": apiKey };
  const [newCode, setNewCode] = React.useState("");
  const [newLabel, setNewLabel] = React.useState("");
  const [newDescription, setNewDescription] = React.useState("");
  const [renaming, setRenaming] = React.useState<string | null>(null);
  const [labelDraft, setLabelDraft] = React.useState("");
  const [merging, setMerging] = React.useState<string | null>(null);
  const [mergeTarget, setMergeTarget] = React.useState("");
  const [confirmDelete, setConfirmDelete] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [message, setMessage] = React.useState("");
  const [isError, setIsError] = React.useState(false);

  const run = async (action: () => Promise<unknown>, success: string) => {
    setBusy(true);
    setMessage("");
    setIsError(false);
    try {
      await action();
      setMessage(success);
      onChanged();
    } catch (error: any) {
      setIsError(true);
      setMessage(error.response?.data?.message || `Nie udało się zapisać zmiany: ${error.message}`);
    }
    setBusy(false);
  };

  const add = () => run(async () => {
    await axios.post(`${apiUrl}/organization_types`, {
      code: newCode.trim(), label: newLabel.trim(), description: newDescription.trim() || null,
    }, { headers: jsonHeaders });
    setNewCode("");
    setNewLabel("");
    setNewDescription("");
  }, "Dodano typ.");

  const rename = (code: string) => run(async () => {
    await axios.patch(`${apiUrl}/organization_types/${code}`, { label: labelDraft.trim() }, { headers: jsonHeaders });
    setRenaming(null);
  }, "Zmieniono nazwę typu.");

  const merge = (code: string) => run(async () => {
    await axios.post(`${apiUrl}/organization_types/${code}/merge`, { target: mergeTarget }, { headers: jsonHeaders });
    setMerging(null);
    setMergeTarget("");
  }, "Scalono typy: organizacje przeniesiono, stary typ usunięto.");

  const remove = (code: string) => run(async () => {
    await axios.delete(`${apiUrl}/organization_types/${code}`, { headers: jsonHeaders });
    setConfirmDelete(null);
  }, "Usunięto typ.");

  const buttonStyle: React.CSSProperties = {
    border: "none", background: "none", cursor: "pointer", color: "#0369a1", fontSize: "0.9em", padding: "0 6px",
  };

  return (
    <CollapsibleSection title={`Typy organizacji (${types.length})`} data-testid="organization-types">
      <p style={{ color: "#667", marginTop: 8 }}>
        Słownik typów porządkuje rejestr: organizacja ma jeden typ z tej listy. Zduplikowane typy scal, a nowy rodzaj
        dodaj poniżej. Typ „country” należy do krajów i nie podlega scalaniu ani usuwaniu.
      </p>
      <table style={{ borderCollapse: "collapse", width: "100%" }}>
        <thead>
          <tr style={{ textAlign: "left", color: "#667" }}>
            <th>Typ</th><th>Kod</th><th>Organizacji</th><th></th>
          </tr>
        </thead>
        <tbody>
          {types.map((type) => (
            <tr key={type.code} style={{ borderTop: "1px solid #e2e8f0" }}>
              <td style={{ padding: "4px 6px" }}>
                {renaming === type.code ? (
                  <input
                    type="text" value={labelDraft} aria-label={`Nazwa typu ${type.code}`} maxLength={80}
                    onChange={(e) => setLabelDraft(e.target.value)} style={{ padding: "2px 6px", minWidth: 220 }}
                  />
                ) : (
                  <span title={type.description ?? undefined}>{type.label}</span>
                )}
              </td>
              <td style={{ color: "#667" }}><code>{type.code}</code></td>
              <td>
                <button type="button" style={buttonStyle} onClick={() => onShowType(type.code)}
                  title="Pokaż organizacje tego typu">{type.organization_count}</button>
              </td>
              <td style={{ whiteSpace: "nowrap" }}>
                {renaming === type.code ? (
                  <>
                    <button type="button" style={buttonStyle} disabled={busy || !labelDraft.trim()}
                      onClick={() => rename(type.code)}>Zapisz</button>
                    <button type="button" style={buttonStyle} onClick={() => setRenaming(null)}>Anuluj</button>
                  </>
                ) : merging === type.code ? (
                  <>
                    <select value={mergeTarget} aria-label={`Scal ${type.code} z`}
                      onChange={(e) => setMergeTarget(e.target.value)}>
                      <option value="">scal z…</option>
                      {types.filter((t) => t.code !== type.code && t.code !== COUNTRY).map((t) => (
                        <option key={t.code} value={t.code}>{t.label}</option>
                      ))}
                    </select>
                    <button type="button" style={buttonStyle} disabled={busy || !mergeTarget}
                      onClick={() => merge(type.code)}>Scal ({type.organization_count} → wybrany)</button>
                    <button type="button" style={buttonStyle} onClick={() => setMerging(null)}>Anuluj</button>
                  </>
                ) : confirmDelete === type.code ? (
                  <>
                    <button type="button" style={{ ...buttonStyle, color: "#b91c1c" }} disabled={busy}
                      onClick={() => remove(type.code)}>Na pewno usuń</button>
                    <button type="button" style={buttonStyle} onClick={() => setConfirmDelete(null)}>Anuluj</button>
                  </>
                ) : (
                  <>
                    <button type="button" style={buttonStyle}
                      onClick={() => { setRenaming(type.code); setLabelDraft(type.label); }}>Zmień nazwę</button>
                    {type.code !== COUNTRY && (
                      <button type="button" style={buttonStyle}
                        onClick={() => { setMerging(type.code); setMergeTarget(""); }}>Scal z…</button>
                    )}
                    {type.code !== COUNTRY && type.organization_count === 0 && (
                      <button type="button" style={buttonStyle} onClick={() => setConfirmDelete(type.code)}>Usuń</button>
                    )}
                  </>
                )}
              </td>
            </tr>
          ))}
          <tr style={{ borderTop: "1px solid #e2e8f0", color: "#667" }}>
            <td style={{ padding: "4px 6px" }}>Bez typu</td>
            <td></td>
            <td>
              <button type="button" style={buttonStyle} onClick={() => onShowType("none")}
                title="Pokaż organizacje bez typu">{untypedCount}</button>
            </td>
            <td></td>
          </tr>
        </tbody>
      </table>

      <form
        onSubmit={(e) => { e.preventDefault(); void add(); }}
        style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 12 }}
      >
        <input type="text" value={newCode} placeholder="kod (np. think_tank)" aria-label="Kod nowego typu"
          title={CODE_HINT} maxLength={30} onChange={(e) => setNewCode(e.target.value)} style={{ padding: "4px 8px" }} />
        <input type="text" value={newLabel} placeholder="Nazwa (np. Think tank)" aria-label="Nazwa nowego typu"
          maxLength={80} onChange={(e) => setNewLabel(e.target.value)} style={{ padding: "4px 8px", minWidth: 200 }} />
        <input type="text" value={newDescription} placeholder="Opis (opcjonalnie)" aria-label="Opis nowego typu"
          maxLength={300} onChange={(e) => setNewDescription(e.target.value)} style={{ padding: "4px 8px", minWidth: 240 }} />
        <button type="submit" className={"button"} disabled={busy || !newCode.trim() || !newLabel.trim()}>
          Dodaj typ
        </button>
      </form>
      {message && (
        <p className={isError ? "errorText" : undefined} style={isError ? undefined : { color: "#2e7d43" }}>{message}</p>
      )}
    </CollapsibleSection>
  );
};

export default OrganizationTypesManager;
