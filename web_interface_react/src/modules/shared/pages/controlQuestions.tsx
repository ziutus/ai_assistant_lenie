import React from "react";
import axios from "axios";
import { AuthorizationContext } from "../context/authorizationContext";

interface Question {
  id: number;
  section_header: string;
  body: string | null;
  tags: string[];
  source_file: string;
  position: number;
  active: boolean;
}

interface QuestionDraft {
  section_header: string;
  body: string;
  tags: string;
  source_file: string;
}

const emptyDraft: QuestionDraft = { section_header: "", body: "", tags: "", source_file: "lenie" };

function backendMessage(error: unknown, fallback: string): string {
  const requestError = error as { response?: { data?: { message?: string } } } | undefined;
  return requestError?.response?.data?.message || fallback;
}

function QuestionForm({ draft, setDraft, tags, busy, onSave, onCancel }: {
  draft: QuestionDraft;
  setDraft: (draft: QuestionDraft) => void;
  tags: string[];
  busy: boolean;
  onSave: () => void;
  onCancel?: () => void;
}) {
  const tagListId = React.useId();
  // A datalist offers complete input values, so preserve any tags already entered.
  const tagPrefix = draft.tags.match(/^.*,\s*/)?.[0] ?? "";
  const setField = (field: keyof QuestionDraft) => (
    event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>,
  ) => setDraft({ ...draft, [field]: event.target.value });

  return (
    <form onSubmit={event => { event.preventDefault(); onSave(); }}>
      <fieldset disabled={busy} style={{ border: 0, padding: 0, margin: 0, display: "grid", gap: 8, maxWidth: 640 }}>
        <label style={{ display: "grid", gap: 4 }}>
          Pytanie
          <input required maxLength={2000} value={draft.section_header} onChange={setField("section_header")} />
        </label>
        <label style={{ display: "grid", gap: 4 }}>
          Opis
          <textarea rows={3} value={draft.body} onChange={setField("body")} />
        </label>
        <label style={{ display: "grid", gap: 4 }}>
          Tagi (oddzielone przecinkami)
          <input value={draft.tags} onChange={setField("tags")} list={tagListId} />
        </label>
        <datalist id={tagListId}>
          {tags.map(tag => <option key={tag} value={tagPrefix + tag} />)}
        </datalist>
        <label style={{ display: "grid", gap: 4 }}>
          Kategoria
          <input required maxLength={255} value={draft.source_file} onChange={setField("source_file")} />
        </label>
        <div style={{ display: "flex", gap: 8 }}>
          <button type="submit" className="button">{onCancel ? "Zapisz" : "Dodaj pytanie"}</button>
          {onCancel && <button type="button" className="button" onClick={onCancel}>Anuluj</button>}
        </div>
      </fieldset>
    </form>
  );
}

export default function ControlQuestions() {
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const headers = React.useMemo(
    () => ({ "Content-Type": "application/json", "x-api-key": `${apiKey}` }),
    [apiKey],
  );
  const url = `${apiUrl}/control_questions`;
  const [questions, setQuestions] = React.useState<Question[]>([]);
  const [knownTags, setKnownTags] = React.useState<string[]>([]);
  const [query, setQuery] = React.useState("");
  const [addDraft, setAddDraft] = React.useState(emptyDraft);
  const [editing, setEditing] = React.useState<{ id: number; draft: QuestionDraft } | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState("");

  React.useEffect(() => {
    let current = true;
    setLoading(true);
    setError("");
    axios.get<{ questions: Question[]; tags: string[] }>(url, { headers })
      .then(({ data }) => {
        if (!current) return;
        setQuestions(data.questions);
        setKnownTags(data.tags);
      })
      .catch(error => {
        if (current) setError(backendMessage(error, "Nie udało się pobrać pytań kontrolnych."));
      })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [url, headers]);

  const save = async (id: number | null, draft: QuestionDraft | { active: boolean }) => {
    setSaving(true);
    setError("");
    const payload = "tags" in draft
      ? { ...draft, body: draft.body || null, tags: draft.tags.split(",").map(tag => tag.trim()).filter(Boolean) }
      : draft;
    try {
      const { data: { question } } = id === null
        ? await axios.post<{ question: Question }>(url, payload, { headers })
        : await axios.patch<{ question: Question }>(`${url}/${id}`, payload, { headers });
      setQuestions(rows => [...rows.filter(row => row.id !== question.id), question]);
      setKnownTags(tags => [...new Set([...tags, ...question.tags])].sort());
      if (id === null) setAddDraft(emptyDraft);
      if (editing?.id === id) setEditing(null);
    } catch (error) {
      setError(backendMessage(error, "Nie udało się zapisać pytania kontrolnego."));
    } finally {
      setSaving(false);
    }
  };

  const filter = query.trim().toLocaleLowerCase("pl");
  const groups = new Map<string, Question[]>();
  for (const question of questions) {
    if (![question.section_header, question.body ?? "", ...question.tags, question.source_file]
      .some(value => value.toLocaleLowerCase("pl").includes(filter))) continue;
    const group = groups.get(question.source_file) ?? [];
    group.push(question);
    groups.set(question.source_file, group);
  }

  return (
    <div>
      <h2>Pytania kontrolne</h2>
      <p style={{ color: "#667" }}>Pytanie bez tagu nigdy nie jest używane w analizie.</p>
      <h3>Dodaj pytanie</h3>
      <QuestionForm draft={addDraft} setDraft={setAddDraft} tags={knownTags} busy={loading || saving}
        onSave={() => save(null, addDraft)} />

      <label style={{ display: "block", marginTop: 16 }}>
        Filtruj pytania{" "}
        <input type="search" value={query} onChange={event => setQuery(event.target.value)} />
      </label>
      {loading && <div className="loader" />}
      {error && <p className="errorText" role="alert">{error}</p>}
      {!loading && !error && !groups.size && <p>Brak pytań do wyświetlenia.</p>}

      {[...groups].sort(([a], [b]) => a.localeCompare(b, "pl")).map(([source, rows]) => (
        <section key={source}>
          <h3>{source} ({rows.length})</h3>
          <ul style={{ listStyle: "none", padding: 0 }}>
            {rows.sort((a, b) => a.position - b.position || a.id - b.id).map(question => (
              <li key={question.id} style={{
                padding: "10px 8px", borderBottom: "1px solid #eee",
                background: question.active ? undefined : "#f1f5f9",
                color: question.active ? undefined : "#475569",
              }}>
                {editing?.id === question.id ? (
                  <QuestionForm draft={editing.draft} setDraft={draft => setEditing({ id: question.id, draft })}
                    tags={knownTags} busy={saving} onSave={() => save(question.id, editing.draft)}
                    onCancel={() => { setEditing(null); setError(""); }} />
                ) : (
                  <>
                    <strong>{question.section_header}</strong>
                    {!question.active && <span> · Nieaktywne</span>}
                    {question.body && <p style={{ whiteSpace: "pre-wrap" }}>{question.body}</p>}
                    <p>{question.tags.length ? question.tags.join(", ") : "Brak tagów"}</p>
                    <div style={{ display: "flex", gap: 8 }}>
                      <button type="button" className="button" disabled={saving} onClick={() => setEditing({
                        id: question.id,
                        draft: {
                          section_header: question.section_header, body: question.body ?? "",
                          tags: question.tags.join(", "), source_file: question.source_file,
                        },
                      })}>Edytuj</button>
                      <button type="button" className="button" disabled={saving}
                        onClick={() => save(question.id, { active: !question.active })}>
                        {question.active ? "Dezaktywuj" : "Aktywuj"}
                      </button>
                    </div>
                  </>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
