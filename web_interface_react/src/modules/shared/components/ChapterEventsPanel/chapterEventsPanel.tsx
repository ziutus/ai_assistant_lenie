import ElementMenu from "../ElementMenu/elementMenu";
import type { ElementAction } from "../../utils/debugData";
import React from "react";
import axios from "axios";
import { Link } from "react-router-dom";
import ChapterModelPicker, { useChapterModel } from "../ChapterModelPicker/chapterModelPicker";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import SkillHint from "../SkillHint";
import EventReviewControls, { eventContext } from "./eventReviewControls";
import { copyText } from "../../utils/copyText";
import { SOURCE_ROLES, SOURCE_TYPES } from "../ChapterSourcesPanel/sourceOptions";
import { describeRequestError, type RequestErrorInfo } from "../../utils/requestError";
import { countryLabel, type CountryRef } from "../../utils/countryDisplay";
import { modelOptionText, isModelUnavailable, type ModelOption } from "../../utils/modelDetails";
import { formatPrecise, formatPreciseRange } from "../WorldEventCard/worldEventCard";

interface RegistryRef { id: number; title: string }

interface EventProposal {
  id?: number;
  /** The reader dismissed it ("not an event"): hidden from the list, kept so a new detection leaves it out. */
  ignored?: boolean;
  /** Marked "Wymaga poprawki LLM": waits for the /lenie-event-fix skill, kept by a new detection. */
  review_requested?: boolean;
  review_comment?: string | null;
  /** The quote with some text around it, for the copied context block. */
  context?: string;
  date_precision?: string;
  world_events?: RegistryRef[];
  date_text: string;
  event_date: string | null;
  event_date_end: string | null;
  description: string;
  anchor_quote: string | null;
}

/** A registry event that cites this chapter's text without a timeline proposal behind it (the chapter skill). */
interface RegistrySource {
  id: number;
  anchor_quote: string;
  stance: string;
  event: { id: number; title: string; status: string; event_date: string | null; date_precision?: string };
}

const STATUS_LABEL: Record<string, string> = { confirmed: "zatwierdzone", proposed: "propozycja", rejected: "odrzucone" };

interface Candidate { reason: string; score: number; event: { id: number; title: string; event_date: string | null; date_precision?: string } }
interface Kind { code: string; label: string }
interface Role { code: string; label: string }
/** A country, organization or person the new registry event is about (`POST /document_events/:id/to_world_event`). */
interface PickedParticipant { type: "country" | "organization" | "person"; ref: string | number; role: string; label: string }

const PARTICIPANT_TYPE_LABEL: Record<PickedParticipant["type"], string> = {
  country: "kraj", organization: "organizacja", person: "osoba",
};

/** The remarks detection appends to a description about where its date came from (`timeline_events.py`). */
const DATE_ORIGIN_NOTE = /\s*\((?:rok|data) ustalon[ya] (?:z daty|przez model)[^()]*\)/g;
export const withoutDateNote = (text: string): string => text.replace(DATE_ORIGIN_NOTE, "").trim();

/** What "✨ Zaproponuj (LLM)" returned, kept so that a wrong proposal can be reported. */
interface ModelAnswer {
  model?: string;
  prompt_version?: string;
  response_text?: string;
  usage_log_ids?: number[];
  proposal: unknown;
  rejected: Record<string, number>;
}

/** A country taken from a hint says only that the event concerns it: "location" would be a guess. */
const HINT_ROLE = "subject";

interface PromoteProps {
  docId: string | number;
  position: number;
  documentInfo: { title?: string; published_on?: string | null };
  onMarked: (comment: string | null) => void;
  apiUrl: string;
  headers: Record<string, string>;
  event: EventProposal;
  onDone: (registry: RegistryRef) => void;
  onCancel: () => void;
}

/**
 * Promotes ONE timeline proposal to the registry of world events (`POST /document_events/:id/to_world_event`,
 * ADR-034): either a new event under a title the reviewer corrects here (the transcript often spells names
 * wrongly) or one more source of an event that already exists. Nothing is written before "Dodaj".
 */
const PromoteForm = ({
  apiUrl, headers, event, docId, position, documentInfo, onMarked, onDone, onCancel,
}: PromoteProps) => {
  const [title, setTitle] = React.useState(() => withoutDateNote(event.description));
  const [modelAnswer, setModelAnswer] = React.useState<ModelAnswer | null>(null);
  const [mistake, setMistake] = React.useState(event.review_comment ?? "");
  const [mistakeNote, setMistakeNote] = React.useState("");
  const [marking, setMarking] = React.useState(false);
  const [kind, setKind] = React.useState("other");
  const [kinds, setKinds] = React.useState<Kind[]>([]);
  const [candidates, setCandidates] = React.useState<Candidate[]>([]);
  const [target, setTarget] = React.useState<number | null>(null);
  const [countries, setCountries] = React.useState<CountryRef[]>([]);
  const [roles, setRoles] = React.useState<Role[]>([]);
  const [participants, setParticipants] = React.useState<PickedParticipant[]>([]);
  const [pick, setPick] = React.useState<{ type: PickedParticipant["type"]; ref: string; role: string }>(
    { type: "country", ref: "", role: "location" },
  );
  const [withoutEntities, setWithoutEntities] = React.useState(false);
  const [documentCountries, setDocumentCountries] = React.useState<{ slug: string; name: string; mentions?: number }[]>([]);
  const [showManual, setShowManual] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const [llmModels, setLlmModels] = React.useState<ModelOption[]>([]);
  const [llmModel, setLlmModel] = React.useState("");
  const [proposing, setProposing] = React.useState(false);
  const [proposalNote, setProposalNote] = React.useState("");

  React.useEffect(() => {
    axios.get<{ default_model: string | null; models: ModelOption[] }>(
      `${apiUrl}/world_events/participants/model`, { headers },
    ).then(({ data }) => {
      setLlmModels(data.models ?? []);
      setLlmModel(data.default_model ?? "");
    }).catch(() => setLlmModels([]));
  }, [apiUrl, headers]);

  React.useEffect(() => {
    axios.get<{ kinds: Kind[] }>(`${apiUrl}/geo_event_kinds`, { headers })
      .then(({ data }) => setKinds(data.kinds ?? []))
      .catch(() => setKinds([]));
    axios.get<{ countries: CountryRef[] }>(`${apiUrl}/countries`, { headers })
      .then(({ data }) => setCountries(data.countries ?? []))
      .catch(() => setCountries([]));
    axios.get<{ roles: Role[] }>(`${apiUrl}/geo_event_roles`, { headers })
      .then(({ data }) => setRoles(data.roles ?? []))
      .catch(() => setRoles([]));
  }, [apiUrl, headers]);

  // Countries named in the entry, then the most mentioned ones of the document, are offered as one-click buttons;
  // nothing is selected or saved before the reviewer clicks. Nothing is saved before "Dodaj".
  React.useEffect(() => {
    if (event.id == null) return;
    axios.get<{ in_entry: { slug: string; name: string }[]; in_document: { slug: string; name: string; mentions: number }[] }>(
      `${apiUrl}/document_events/${event.id}/country_suggestions`, { headers },
    ).then(({ data }) => {
      // Hints only (the role of a country is the model's or the reviewer's call): countries named in the entry first.
      setDocumentCountries([...(data.in_entry ?? []), ...(data.in_document ?? [])]);
    }).catch(() => setDocumentCountries([]));
  }, [apiUrl, headers, event.id]);

  // One short, cheap model call fills kind, title and countries with roles; the reviewer corrects and confirms.
  const [proposalTokens, setProposalTokens] = React.useState<Record<string, string>>();
  const proposeWithModel = async () => {
    if (event.id == null || proposing) return;
    setProposing(true);
    setError(null);
    setProposalNote("");
    const startedAt = Date.now();
    try {
      const { data } = await axios.post<{
        proposal: { title: string | null; kind: string | null; no_entities: boolean;
          participants: { ref: string; role: string; label: string }[] } | null;
        rejected: Record<string, number>;
        proposal_tokens?: Record<string, string>;
        model?: string;
        prompt_version?: string;
        response_text?: string;
        usage?: { llm_cost_amount?: string | null; llm_cost_currency?: string | null; usage_log_ids?: number[] };
      }>(`${apiUrl}/document_events/${event.id}/suggest_participants`, llmModel ? { model: llmModel } : {}, { headers });
      const proposal = data.proposal;
      setProposalTokens(data.proposal_tokens);
      setModelAnswer({
        model: data.model ?? llmModel, prompt_version: data.prompt_version, response_text: data.response_text,
        usage_log_ids: data.usage?.usage_log_ids, proposal, rejected: data.rejected ?? {},
      });
      if (!proposal) {
        setProposalNote("Model nie zwrócił użytecznej odpowiedzi.");
        return;
      }
      if (proposal.title) setTitle(proposal.title);
      if (proposal.kind) setKind(proposal.kind);
      setParticipants(proposal.participants.map((p) => ({ type: "country" as const, ref: p.ref, role: p.role, label: p.label })));
      setWithoutEntities(proposal.no_entities);
      setShowManual(false);
      void lookup(proposal.title ?? title);
      const cost = data.usage?.llm_cost_amount;
      const dropped = Object.values(data.rejected ?? {}).reduce((a, b) => a + b, 0);
      setProposalNote(
        `Propozycja modelu — sprawdź przed „Dodaj”. Rodzaj: ${proposal.kind ? (kinds.find((k) => k.code === proposal.kind)?.label ?? proposal.kind) : "model nie wybrał (zostaje bieżący)"}.${cost ? ` Koszt: ${cost} ${data.usage?.llm_cost_currency ?? ""}.` : ""}`
        + (dropped > 0 ? ` Odrzucono ${dropped} niepoprawnych pozycji.` : ""),
      );
    } catch (err) {
      setError(describeRequestError(err, "Propozycja uczestników wydarzenia", {
        startedAt, context: { wpis: event.id },
      }));
    } finally {
      setProposing(false);
    }
  };

  const addSuggestedCountry = (slug: string, name: string) => {
    if (participants.some((p) => p.type === "country" && p.ref === slug)) return;
    setParticipants([...participants, { type: "country", ref: slug, role: HINT_ROLE, label: name }]);
  };

  // Changing a role to one the same participant already has removes the row instead of doubling it.
  const changeRole = (index: number, role: string) => {
    const changed = { ...participants[index], role };
    const doubled = participants.some((p, i) => i !== index && p.type === changed.type && p.ref === changed.ref && p.role === role);
    setParticipants(participants.flatMap((p, i) => (i !== index ? [p] : doubled ? [] : [changed])));
  };

  const formState = () => ({
    title: title.trim(),
    kind,
    participants: participants.map(({ type, ref, role, label }) => ({ type, ref, role, label })),
    no_entities: withoutEntities,
  });

  // The same mark as "🛠️ Wymaga poprawki LLM", with what the model said and what the form holds now.
  const markMistake = async () => {
    if (event.id == null || marking) return;
    setMarking(true);
    setError(null);
    setMistakeNote("");
    const startedAt = Date.now();
    try {
      const { data } = await axios.post<{ review_comment: string | null }>(
        `${apiUrl}/document_events/${event.id}/review`,
        { requested: true, comment: mistake, analysis: { proposal: modelAnswer, form: formState() } },
        { headers },
      );
      onMarked(data?.review_comment ?? null);
      setMistakeNote("Oznaczono do poprawki (skill /lenie-event-fix).");
    } catch (err) {
      setError(describeRequestError(err, "Oznaczanie błędu analizy", { startedAt, context: { wpis: event.id } }));
    } finally {
      setMarking(false);
    }
  };

  const copyReport = async () => {
    const state = formState();
    const roleLabel = (code: string) => roles.find((r) => r.code === code)?.label ?? code;
    const report = [
      eventContext({
        docId, position, documentInfo,
        event: { ...event, id: event.id as number, review_comment: mistake.trim() || null },
      }),
      "",
      "Formularz rejestru (stan teraz):",
      `Tytuł: ${state.title}`,
      `Rodzaj: ${kinds.find((k) => k.code === kind)?.label ?? kind} (${kind})`,
      "Uczestnicy:",
      ...(state.participants.length > 0
        ? state.participants.map((p) => `- ${PARTICIPANT_TYPE_LABEL[p.type]}: ${p.label} [${p.ref}] — ${roleLabel(p.role)} (${p.role})`)
        : [state.no_entities ? "- brak (zaznaczone: nie dotyczy kraju ani osoby)" : "- brak"]),
      "",
      modelAnswer
        ? `Propozycja modelu: ${modelAnswer.model ?? "?"}, prompt ${modelAnswer.prompt_version ?? "?"}`
          + (modelAnswer.usage_log_ids?.length ? `, llm_usage ${modelAnswer.usage_log_ids.join(", ")}` : "")
          + `\n${modelAnswer.response_text ?? JSON.stringify(modelAnswer.proposal)}`
        : "Propozycja modelu: nie uruchomiono w tym formularzu.",
    ].join("\n");
    setMistakeNote(await copyText(report) ? "Skopiowano." : "Nie udało się skopiować.");
  };

  const addParticipant = () => {
    const raw = pick.ref.trim();
    if (!raw) return;
    const country = pick.type === "country" ? countries.find((c) => c.slug === raw) : undefined;
    const label = country ? countryLabel(country) : raw;
    const ref = pick.type !== "country" && /^\d+$/.test(raw) ? Number(raw) : raw;
    if (participants.some((p) => p.type === pick.type && p.ref === ref && p.role === pick.role)) return;
    setParticipants([...participants, { type: pick.type, ref, role: pick.role, label }]);
    setPick({ ...pick, ref: "" });
  };

  const lookup = async (nameOverride?: string) => {
    const name = (nameOverride ?? title).trim();
    if (!name) { setCandidates([]); return; }
    try {
      const { data } = await axios.get<{ candidates: Candidate[] }>(
        `${apiUrl}/world_events/candidates`, { headers, params: { name } },
      );
      setCandidates(data.candidates ?? []);
      setTarget(null);
    } catch {
      setCandidates([]);
    }
  };

  // A NEW event must say who or where it is about, or the reviewer states that it has no country or person
  // (an outage, a product launch); attaching a source to an existing event needs neither.
  const entitiesDecided = target !== null || participants.length > 0 || withoutEntities;
  const canSubmit = !busy && event.id != null && (target !== null || title.trim() !== "") && entitiesDecided;

  const submit = async () => {
    if (!canSubmit) return;
    setBusy(true);
    setError(null);
    const startedAt = Date.now();
    try {
      const body = target !== null
        ? { event_id: target }
        : {
          title: title.trim(),
          kind,
          // The reader's "Dodaj do rejestru" is the decision: no second approval in /world-events.
          status: "confirmed",
          ...(proposalTokens && { proposal_tokens: proposalTokens }),
          ...(participants.length > 0
            ? { participants: participants.map(({ type, ref, role }) => ({ type, ref, role })) }
            : {}),
        };
      const { data } = await axios.post<{ event: RegistryRef }>(
        `${apiUrl}/document_events/${event.id}/to_world_event`, body, { headers },
      );
      onDone({ id: data.event.id, title: data.event.title });
    } catch (err) {
      setError(describeRequestError(err, "Dodawanie wydarzenia do rejestru", {
        startedAt, context: { wpis: event.id },
      }));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ margin: "4px 0 8px", padding: 8, border: "1px solid #e2e8f0", borderRadius: 6, background: "#f8fafc" }}>
      <label style={{ display: "block", marginBottom: 6 }}>
        Tytuł wydarzenia (popraw pisownię z transkrypcji)
        <input type="text" value={title} disabled={target !== null} style={{ width: "100%", padding: "4px 6px" }}
          onChange={(e) => setTitle(e.target.value)} onBlur={() => void lookup()} />
      </label>
      <label style={{ display: "block", marginBottom: 6 }}>
        Rodzaj{" "}
        <select value={kind} disabled={target !== null} onChange={(e) => setKind(e.target.value)}>
          {kinds.length === 0 && <option value="other">inne</option>}
          {kinds.map((k) => <option key={k.code} value={k.code}>{k.label}</option>)}
        </select>
      </label>
      {target === null && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center", margin: "4px 0" }}>
          <button type="button" disabled={proposing || event.id == null || !llmModel} onClick={() => void proposeWithModel()}>
            {proposing ? "Model pracuje…" : "✨ Zaproponuj (LLM)"}
          </button>
          <select aria-label="Model propozycji" style={{ maxWidth: "100%" }} value={llmModel} onChange={(e) => setLlmModel(e.target.value)}>
            {llmModels.map((m) => (
              <option key={m.id} value={m.id} disabled={isModelUnavailable(m)}>{modelOptionText(m)}</option>
            ))}
          </select>
          {proposalNote && <span role="status">{proposalNote}</span>}
        </div>
      )}
      {target === null && (
        <fieldset style={{ margin: "4px 0 8px", border: "1px solid #e2e8f0" }}>
          <legend>Kogo i gdzie dotyczy wydarzenie</legend>
          {participants.length > 0 && (
            <ul aria-label="Wybrani uczestnicy" style={{ margin: "0 0 6px", paddingLeft: 18 }}>
              {participants.map((p, i) => (
                <li key={`${p.type}-${p.ref}-${p.role}`}>
                  {PARTICIPANT_TYPE_LABEL[p.type]}: {p.label}{" "}
                  <select aria-label={`Rola: ${p.label}`} value={p.role} onChange={(e) => changeRole(i, e.target.value)}>
                    {roles.length === 0 && <option value={p.role}>{p.role}</option>}
                    {(p.type === "person" ? roles.filter((r) => r.code !== "location") : roles)
                      .map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}
                  </select>{" "}
                  <button type="button" aria-label={`Usuń uczestnika ${p.label}`}
                    onClick={() => setParticipants(participants.filter((_, j) => j !== i))}>×</button>
                </li>
              ))}
            </ul>
          )}
          {documentCountries.filter((c) => !participants.some((p) => p.type === "country" && p.ref === c.slug)).length > 0 && (
            <div aria-label="Podpowiedziane kraje" style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 6 }}>
              <span>Podpowiedź krajów:</span>
              {documentCountries
                .filter((c) => !participants.some((p) => p.type === "country" && p.ref === c.slug))
                .map((c) => (
                  <button key={c.slug} type="button" title={c.mentions ? `${c.mentions} wzmianek w dokumencie` : "wymieniony we wpisie"}
                    onClick={() => addSuggestedCountry(c.slug, c.name)}>+ {c.name}</button>
                ))}
            </div>
          )}
          {!(showManual || participants.length === 0) && (
            <button type="button" onClick={() => setShowManual(true)}>+ Dodaj kolejny kraj, osobę lub organizację</button>
          )}
          {(showManual || participants.length === 0) && <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            <select aria-label="Typ uczestnika" value={pick.type}
              onChange={(e) => setPick({
                type: e.target.value as PickedParticipant["type"], ref: "", role: e.target.value === "person" ? "subject" : "location",
              })}>
              {Object.entries(PARTICIPANT_TYPE_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            {pick.type === "country"
              ? (
                <select aria-label="Kraj uczestnika" value={pick.ref} onChange={(e) => setPick({ ...pick, ref: e.target.value })}>
                  <option value="">— kraj —</option>
                  {countries.map((c) => <option key={c.id} value={c.slug}>{countryLabel(c)}</option>)}
                </select>
              )
              : (
                <input type="text" aria-label="Uczestnik (id lub dokładna nazwa)" placeholder="id lub dokładna nazwa z rejestru"
                  value={pick.ref} onChange={(e) => setPick({ ...pick, ref: e.target.value })} />
              )}
            <select aria-label="Rola uczestnika" value={pick.role} onChange={(e) => setPick({ ...pick, role: e.target.value })}>
              {(pick.type === "person" ? roles.filter((r) => r.code !== "location") : roles)
                .map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}
            </select>
            <button type="button" disabled={!pick.ref.trim()} onClick={addParticipant}>Dodaj uczestnika</button>
          </div>}
          {participants.length === 0 && (
            <label style={{ display: "block", marginTop: 6 }}>
              <input type="checkbox" checked={withoutEntities} onChange={(e) => setWithoutEntities(e.target.checked)} />
              {" "}To wydarzenie nie dotyczy żadnego kraju ani osoby (np. awaria, premiera produktu)
            </label>
          )}
        </fieldset>
      )}
      <button type="button" onClick={() => void lookup()} style={{ marginBottom: 6 }}>
        🔎 Sprawdź, czy już jest w rejestrze
      </button>
      {candidates.length > 0 && (
        <fieldset style={{ margin: "4px 0", border: "1px solid #e2e8f0" }}>
          <legend>Czy to to samo wydarzenie?</legend>
          <label style={{ display: "block" }}>
            <input type="radio" name={`target-${event.id}`} checked={target === null} onChange={() => setTarget(null)} />
            {" "}Nie, utwórz nowe wydarzenie
          </label>
          {candidates.map((c) => (
            <label key={c.event.id} style={{ display: "block" }}>
              <input type="radio" name={`target-${event.id}`} checked={target === c.event.id}
                onChange={() => setTarget(c.event.id)} />
              {" "}Tak, dodaj jako źródło: #{c.event.id} {c.event.title}
              <small style={{ color: "#64748b" }}>
                {" "}({c.event.event_date ? formatPrecise(c.event.event_date, c.event.date_precision) : "bez daty"}, {c.reason === "alias" ? "ta sama nazwa" : `podobna nazwa ${c.score}`})
              </small>
            </label>
          ))}
        </fieldset>
      )}
      <details open style={{ margin: "4px 0 8px" }}>
        <summary style={{ cursor: "pointer" }}>Błąd analizy LLM (tytuł, rodzaj, kraje, role, opis wpisu)</summary>
        <label style={{ display: "block" }}>
          Co powinno być (opcjonalnie)
          <textarea value={mistake} maxLength={2000} rows={2} style={{ width: "100%" }}
            onChange={(e) => setMistake(e.target.value)} />
        </label>
        <button type="button" disabled={marking || event.id == null} onClick={() => void markMistake()}
          title="Zapisuje propozycję modelu, stan formularza i komentarz; poprawkę zrobi później skill /lenie-event-fix">
          {marking ? "⏳ Zapisuję…" : "🛠️ Oznacz błąd analizy (na później)"}
        </button>{" "}
        <button type="button" onClick={() => void copyReport()}>📋 Kopiuj dane dla agenta</button>
        {mistakeNote && <small role="status" style={{ marginLeft: 6 }}>{mistakeNote}</small>}
      </details>
      <div style={{ display: "flex", gap: 8 }}>
        <button type="button" disabled={!canSubmit} onClick={() => void submit()}>
          {busy ? "⏳ Zapisuję…" : target !== null ? "Dodaj jako źródło" : "Dodaj do rejestru"}
        </button>
        <button type="button" disabled={busy} onClick={onCancel}>Anuluj</button>
      </div>
      {!entitiesDecided && title.trim() !== "" && (
        <small style={{ color: "#64748b" }}>
          Wskaż kraj lub osobę, której dotyczy wydarzenie, albo zaznacz, że nie dotyczy żadnej.
        </small>
      )}
      {error && (
        <div role="alert" style={{ color: "#a33" }}>
          <p>{error.summary}</p>
          <RequestErrorDetails details={error.details} />
        </div>
      )}
    </div>
  );
};

/** First sentence of the wording, cut at a word before 120 characters (the server does the same when no name is sent). */
export const defaultSourceName = (description: string): string => {
  const text = description.replace(/\s+/g, " ").trim().replace(/\.$/, "");
  if (text.length <= 120) return text;
  const cut = text.slice(0, 120);
  const space = cut.lastIndexOf(" ");
  return space > 0 ? cut.slice(0, space) : cut;
};

interface SourceFormProps {
  apiUrl: string;
  headers: Record<string, string>;
  event: EventProposal;
  onDone: (name: string) => void;
  onCancel: () => void;
}

/**
 * "To źródło, nie wydarzenie": a study, report or book the LLM took for an event ("w 2015 roku opublikowano badanie…")
 * becomes an approved information source of the document (`POST /document_events/:id/to_information_source`) and leaves
 * the timeline. The name is the reviewer's to correct; nothing is written before "Zamień na źródło".
 */
const SourceForm = ({ apiUrl, headers, event, onDone, onCancel }: SourceFormProps) => {
  const [name, setName] = React.useState(() => defaultSourceName(withoutDateNote(event.description)));
  const [sourceType, setSourceType] = React.useState("study");
  const [role, setRole] = React.useState("cited");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);

  const canSubmit = !busy && event.id != null && name.trim() !== "";

  const submit = async () => {
    if (!canSubmit) return;
    setBusy(true);
    setError(null);
    const startedAt = Date.now();
    try {
      const { data } = await axios.post<{ name: string }>(
        `${apiUrl}/document_events/${event.id}/to_information_source`,
        { name: name.trim(), source_type: sourceType, role },
        { headers },
      );
      onDone(data.name ?? name.trim());
    } catch (err) {
      setError(describeRequestError(err, "Zamiana wpisu na źródło informacji", {
        startedAt, context: { wpis: event.id },
      }));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ margin: "4px 0 8px", padding: 8, border: "1px solid #e2e8f0", borderRadius: 6, background: "#f8fafc" }}>
      <p style={{ margin: "0 0 6px", color: "#475569" }}>
        Publikacja (badanie, książka, raport) jest źródłem informacji, a nie wydarzeniem ze świata. Wpis zniknie z tej
        listy i trafi do źródeł informacji tego dokumentu.
      </p>
      <label style={{ display: "block", marginBottom: 6 }}>
        Nazwa źródła (autorzy i/lub tytuł)
        <input type="text" value={name} maxLength={200} style={{ width: "100%", padding: "4px 6px" }}
          onChange={(e) => setName(e.target.value)} />
      </label>
      <label style={{ display: "block", marginBottom: 6 }}>
        Rodzaj źródła{" "}
        <select value={sourceType} onChange={(e) => setSourceType(e.target.value)}>
          {SOURCE_TYPES.map((t) => <option key={t.code} value={t.code}>{t.label}</option>)}
        </select>
      </label>
      <label style={{ display: "block", marginBottom: 6 }}>
        Rola w dokumencie{" "}
        <select value={role} onChange={(e) => setRole(e.target.value)}>
          {SOURCE_ROLES.map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}
        </select>
      </label>
      <div style={{ display: "flex", gap: 8 }}>
        <button type="button" disabled={!canSubmit} onClick={() => void submit()}>
          {busy ? "⏳ Zapisuję…" : "Zamień na źródło"}
        </button>
        <button type="button" disabled={busy} onClick={onCancel}>Anuluj</button>
      </div>
      {error && (
        <div role="alert" style={{ color: "#a33" }}>
          <p>{error.summary}</p>
          <RequestErrorDetails details={error.details} />
        </div>
      )}
    </div>
  );
};

interface Props {
  apiUrl: string;
  apiKey: string;
  docId: string | number;
  position: number;
  /**
   * Host-driven detection: the host draws `ChapterEventsDetectButton` among its own chapter buttons and bumps this
   * counter on every click; the panel runs the detection when it changes. Without it (undefined) the panel draws
   * its own "Wykryj wydarzenia" button.
   */
  detectSignal?: number;
  /** Bump to reload the stored proposals (the host ran a detection itself). */
  refreshKey?: number;
  /** Tells the host whether a detection is running (to show "Wykrywam…" on its button). */
  onBusyChange?: (busy: boolean) => void;
  /** Called when the document's information sources changed here (an entry became a source, or a detection stored some). */
  onSourcesChanged?: () => void;
  /**
   * The chapter's shown (not ignored) proposals that carry a quote, reported on load and after every change, so the
   * host can mark the quoted sentences in the text. An ignored or converted proposal drops out of the list.
   */
  onMarksChange?: (marks: DatedEventMark[]) => void;
}

/** One proposal as the host needs it to highlight its sentence: the verbatim quote and a tooltip. */
export interface DatedEventMark { id?: number; quote: string; title: string; actions?: ElementAction[] }

const DETECT_TITLE = "Model szuka w tym rozdziale wydarzeń z datą; wynik zastępuje wcześniejsze propozycje tego rozdziału";

/** The "🔎 Wykryj wydarzenia" trigger, for hosts that keep it among their other chapter buttons. */
export const ChapterEventsDetectButton = ({ onClick, busy }: { onClick: () => void; busy?: boolean }) => (
  <button type="button" disabled={busy} onClick={onClick} title={DETECT_TITLE}>
    {busy ? "⏳ Wykrywam wydarzenia…" : "🔎 Wykryj wydarzenia"}
  </button>
);

/**
 * "Wykryj wydarzenia": the LLM looks for dated events in ONE chapter
 * (`POST /document/:id/chapter/:pos/detect_events`). The result is stored as proposals in `document_events`
 * (replacing the earlier proposals of this chapter only) and shown here; they also appear on the reader's
 * timeline. Nothing is turned into a named-event entity automatically; a proposal can be promoted by hand to the
 * registry of world events ("➕ Do rejestru wydarzeń", `PromoteForm`).
 */
/** Drops a passage that only repeats a part of a longer one (same stance): it says nothing new. */
const withoutContainedQuotes = (sources: RegistrySource[]) => {
  const bare = (quote: string) => quote.replace(/\s+/g, " ").replace(/^[\s„”"]+|[\s„”".!?…]+$/g, "").toLowerCase();
  return sources.filter((source, index) => !sources.some((other, otherIndex) => {
    const [mine, theirs] = [bare(source.anchor_quote), bare(other.anchor_quote)];
    return otherIndex !== index && other.stance === source.stance && theirs.includes(mine)
      && (theirs.length > mine.length || otherIndex < index);
  }));
};

const ChapterEventsPanel = ({
  apiUrl, apiKey, docId, position, detectSignal, onBusyChange, onSourcesChanged, onMarksChange,
  refreshKey = 0,
}: Props) => {
  const headers = React.useMemo(() => ({ "x-api-key": apiKey }), [apiKey]);
  const modelState = useChapterModel(apiUrl, apiKey);
  const [busy, setBusy] = React.useState(false);
  // "Analogie historyczne": the model may supply the year of an event the text only names ("Monachium 38").
  const [knowledge, setKnowledge] = React.useState(false);
  const [events, setEvents] = React.useState<EventProposal[] | null>(null);
  const [registrySources, setRegistrySources] = React.useState<RegistrySource[]>([]);
  const [note, setNote] = React.useState("");
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  const [documentInfo, setDocumentInfo] = React.useState<{ title?: string; published_on?: string | null }>({});
  const [promoting, setPromoting] = React.useState<number | null>(null);
  const [convertingToSource, setConvertingToSource] = React.useState<number | null>(null);
  const [pendingOnly, setPendingOnly] = React.useState(false);

  const markConvertedToSource = (eventId: number, name: string) => {
    setEvents((current) => (current ?? []).filter((item) => item.id !== eventId));
    setConvertingToSource(null);
    setNote(`Zamieniono na źródło informacji: „${name}”. Wpis zniknął z listy wydarzeń.`);
    onSourcesChanged?.();
  };

  // A proposal that is no event ("XIX wieku — okres użycia symbolu piratów"): hidden now and left out by later
  // detections of this chapter (`POST /document_events/:id/ignore`); restorable from the "Zignorowane" section.
  const setIgnored = async (item: EventProposal, ignored: boolean) => {
    if (item.id == null) return;
    setError(null);
    const startedAt = Date.now();
    try {
      await axios.post(`${apiUrl}/document_events/${item.id}/ignore`, { ignored }, { headers });
      setEvents((current) => (current ?? []).map((entry) => (entry.id === item.id ? { ...entry, ignored } : entry)));
      setNote(ignored
        ? `Zignorowano: „${item.description}”. Kolejne wykrywanie nie pokaże tego fragmentu; cofniesz to w sekcji „Zignorowane”.`
        : `Przywrócono: „${item.description}”.`);
    } catch (err) {
      setError(describeRequestError(err, ignored ? "Ignorowanie wpisu" : "Przywracanie wpisu", {
        startedAt, context: { wpis: item.id },
      }));
    }
  };

  const markPromoted = (eventId: number, registry: RegistryRef) => {
    setEvents((current) => (current ?? []).map((item) => (
      item.id === eventId ? { ...item, world_events: [...(item.world_events ?? []), registry] } : item
    )));
    setPromoting(null);
    setNote(`Dodano do rejestru wydarzeń: #${registry.id} ${registry.title}.`);
  };

  // The panel is always expanded: proposals saved by an earlier run are loaded as soon as it appears.
  const load = async (afterDetection = false) => {
    try {
      const { data } = await axios.get<{
        events: EventProposal[]; registry_sources?: RegistrySource[]; title?: string; published_on?: string | null;
      }>(
        `${apiUrl}/document/${docId}/events`,
        { headers, params: { chapter_position: position, include_ignored: 1 } },
      );
      setEvents(Array.isArray(data?.events) ? data.events : []);
      setRegistrySources(Array.isArray(data?.registry_sources) ? data.registry_sources : []);
      setDocumentInfo({ title: data?.title, published_on: data?.published_on });
    } catch {
      if (!afterDetection) {
        setEvents([]);
        setRegistrySources([]);
      }
    }
  };

  const detect = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNote("");
    const startedAt = Date.now();
    try {
      const { data } = await axios.post<{
        events: EventProposal[]; model: string; rejected_without_quote: number; rejected_without_date: number;
        publications_as_sources?: number; skipped_ignored?: number; knowledge_dates?: number;
      }>(
        `${apiUrl}/document/${docId}/chapter/${position}/detect_events`,
        { ...(modelState.model ? { model: modelState.model } : {}), ...(knowledge ? { knowledge: true } : {}) },
        { headers, timeout: 240000 },
      );
      // The new proposals replace the earlier ones of this chapter; dismissed ones are kept (the server leaves them).
      setEvents((current) => [
        ...(current ?? []).filter((entry) => entry.ignored || entry.review_requested), ...data.events,
      ]);
      await load(true);
      const publications = data.publications_as_sources ?? 0;
      if (publications > 0) onSourcesChanged?.();
      const rejected = data.rejected_without_quote + data.rejected_without_date;
      setNote(`Model ${data.model}: ${data.events.length} wydarzeń`
        + (rejected > 0
          ? ` (odrzucone: ${data.rejected_without_quote} bez cytatu, ${data.rejected_without_date} bez daty)` : "")
        + (publications > 0
          ? `; ${publications} publikacji zapisano jako źródła informacji do potwierdzenia, bo to nie wydarzenia`
          : "")
        + ((data.skipped_ignored ?? 0) > 0 ? `; pominięto ${data.skipped_ignored} zignorowanych lub oznaczonych fragmentów` : "")
        + ((data.knowledge_dates ?? 0) > 0
          ? `; ${data.knowledge_dates} lat ustalił model z własnej wiedzy (oznaczone w opisie, sprawdź je)` : "")
        + ".");
    } catch (err) {
      setError(describeRequestError(err, `Wykrywanie wydarzeń w rozdziale ${position}`, {
        startedAt, context: { dokument: docId, rozdział: position },
      }));
    } finally {
      setBusy(false);
    }
  };

  React.useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiUrl, docId, position, refreshKey]);

  React.useEffect(() => {
    if (detectSignal) void detect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detectSignal]);

  // Only a change of `busy` is reported (the host usually passes a fresh callback on every render).
  React.useEffect(() => { onBusyChange?.(busy); }, [busy]); // eslint-disable-line react-hooks/exhaustive-deps

  const shown = (events ?? []).filter((entry) => !entry.ignored);
  const dismissed = (events ?? []).filter((entry) => entry.ignored);

  // What the menu of a proposal can do, the same in the list and on its sentence in the text. A proposal already
  // in the registry keeps only the minimum.
  const eventActions = (event: EventProposal): ElementAction[] => {
    const id = event.id;
    if (id == null || (event.world_events ?? []).length > 0) return [];
    return [
      { label: "Do rejestru wydarzeń", onSelect: () => {
        setPromoting(id);
        // Chosen in the text, the form opens further down, in this list.
        window.setTimeout(() => document.getElementById(`dated-event-${id}`)?.scrollIntoView?.({ block: "nearest" }), 0);
      } },
      { label: "Ignoruj", onSelect: () => void setIgnored(event, true) },
    ];
  };

  // Only a change of the proposals is reported (the host usually passes a fresh callback on every render).
  React.useEffect(() => {
    if (events === null) return;
    onMarksChange?.([
      ...shown.filter((entry) => entry.anchor_quote).map((entry) => ({
        id: entry.id,
        quote: entry.anchor_quote as string,
        title: `${entry.date_text} — ${entry.description}`,
        actions: eventActions(entry),
      })),
      ...registrySources.map((source) => ({
        quote: source.anchor_quote, title: `#${source.event.id} ${source.event.title}`,
      })),
    ]);
  }, [events, registrySources]); // eslint-disable-line react-hooks/exhaustive-deps

  // One registry event may be backed by several passages of the chapter: list the event once.
  const registryEvents = Array.from(registrySources.reduce(
    (groups, source) => groups.set(source.event.id, [...(groups.get(source.event.id) ?? []), source]),
    new Map<number, RegistrySource[]>(),
  ).values());

  const timelineItem = (event: EventProposal, index: number) => {
    const registry = event.world_events ?? [];
    const addButton = promoting !== event.id && event.id != null;
    return (
      <li key={event.id ?? `${event.date_text}-${index}`} id={event.id != null ? `dated-event-${event.id}` : undefined}
        style={{ marginBottom: 6 }}>
        <strong>{event.date_text}</strong>
        {event.event_date && (
          <small style={{ color: "#64748b" }}>
            {" "}({formatPreciseRange(event.event_date, event.event_date_end, event.date_precision)})
          </small>
        )}
        {" — "}{event.description}
        <ElementMenu docId={docId} chapter={{ position }} element="Wydarzenie z datą" name={event.description} actions={eventActions(event)}
          details={[["ID wydarzenia", event.id], ["Data w tekście", event.date_text], ["Cytat", event.anchor_quote]]} />
        {event.anchor_quote && <div style={{ color: "#64748b", fontSize: "0.85em" }}>„{event.anchor_quote}”</div>}
        {registry.map((entry) => (
          <div key={entry.id} style={{ fontSize: "0.85em", color: "#166534" }}>
            ✓ W rejestrze wydarzeń:{" "}
            <Link to={`/world-events?id=${entry.id}`} target="_blank" rel="noopener noreferrer">#{entry.id} {entry.title}</Link>
          </div>
        ))}
        {registry.length === 0 && addButton && (
          <button type="button" onClick={() => setPromoting(event.id ?? null)}
            title="Zapisuje to wydarzenie w globalnym rejestrze wydarzeń świata (/world-events)">
            ➕ Do rejestru wydarzeń
          </button>
        )}
        {event.id != null && (
          <details open={event.review_requested || undefined}
            style={{ display: "inline-block", verticalAlign: "top", marginLeft: 6 }}>
            <summary title="Poprawki wpisu" aria-label="Poprawki wpisu"
              style={{ cursor: "pointer", color: "#64748b", listStyle: "none" }}>⋯</summary>
            {event.id != null && (
              <EventReviewControls apiUrl={apiUrl} headers={headers} docId={docId} position={position}
                documentInfo={documentInfo} event={{ ...event, id: event.id }}
                onChange={(requested, comment) => setEvents((current) => (current ?? []).map((entry) => (
                  entry.id === event.id ? { ...entry, review_requested: requested, review_comment: comment } : entry
                )))} />
            )}
            {registry.length > 0 && addButton && (
              <button type="button" onClick={() => setPromoting(event.id ?? null)}
                title="Gdy fragment opisuje jeszcze inne wydarzenie albo dopasowanie jest błędne">
                Fragment dotyczy też innego wydarzenia
              </button>
            )}
            {registry.length === 0 && convertingToSource !== event.id && (
              <>
                <button type="button" onClick={() => setConvertingToSource(event.id ?? null)}
                  title="To badanie, książka lub raport, a nie wydarzenie ze świata: zapisz je jako źródło informacji dokumentu">
                  📚 To źródło, nie wydarzenie
                </button>
                {" "}
              </>
            )}
            {registry.length === 0 && (
              <button type="button" onClick={() => void setIgnored(event, true)}
                title="To nie jest wydarzenie: ukryj je i nie pokazuj przy kolejnym wykrywaniu tego rozdziału">
                🚫 Ignoruj
              </button>
            )}
          </details>
        )}
        {event.id != null && promoting === event.id && (
          <PromoteForm apiUrl={apiUrl} headers={headers} event={event}
            docId={docId} position={position} documentInfo={documentInfo}
            onMarked={(comment) => setEvents((current) => (current ?? []).map((entry) => (
              entry.id === event.id ? { ...entry, review_requested: true, review_comment: comment } : entry
            )))}
            onDone={(registry) => markPromoted(event.id as number, registry)}
            onCancel={() => setPromoting(null)} />
        )}
        {event.id != null && convertingToSource === event.id && (
          <SourceForm apiUrl={apiUrl} headers={headers} event={event}
            onDone={(name) => markConvertedToSource(event.id as number, name)}
            onCancel={() => setConvertingToSource(null)} />
        )}
      </li>
    );
  };

  const registryItem = (sources: RegistrySource[]) => {
    const { event } = sources[0];
    return (
      <li key={`registry-${event.id}`} style={{ marginBottom: 6 }}>
        <strong>{event.event_date ? formatPrecise(event.event_date, event.date_precision) : "bez daty"}</strong>
        {" — "}
        <span style={{ color: "#166534" }}>✓ </span>
        <Link to={`/world-events?id=${event.id}`} target="_blank" rel="noopener noreferrer">#{event.id} {event.title}</Link>
        <ElementMenu docId={docId} chapter={{ position }} element="Wydarzenie z rejestru" name={event.title}
          details={[["ID w rejestrze", event.id], ["Status", event.status]]} />
        {event.status !== "confirmed" && (
          <small style={{ color: "#64748b" }}> ({STATUS_LABEL[event.status] ?? event.status})</small>
        )}
        {withoutContainedQuotes(sources).map((source) => (
          <div key={source.id} style={{ color: "#64748b", fontSize: "0.85em" }}>
            „{source.anchor_quote}”{source.stance === "disputes" ? " (przeczy)" : ""}
          </div>
        ))}
      </li>
    );
  };

  // One chronological list, wherever an entry comes from; undated ones go last.
  const year = (date: string | null) => (date ? parseInt(date, 10) : Number.POSITIVE_INFINITY);
  const pending = shown.filter((entry) => (entry.world_events ?? []).length === 0);
  const onlyPending = pendingOnly && events !== null;
  const items = [
    ...(onlyPending ? pending : shown).map((event, index) => ({
      year: year(event.event_date), date: event.event_date ?? "", node: timelineItem(event, index),
    })),
    ...(onlyPending ? [] : registryEvents).map((sources) => ({
      year: year(sources[0].event.event_date), date: sources[0].event.event_date ?? "", node: registryItem(sources),
    })),
  ].sort((first, second) => (first.year === second.year ? first.date.localeCompare(second.date) : first.year < second.year ? -1 : 1));

  return (
    <div style={{ marginTop: 6 }}>
      {/* Same look as the label of the "Nazwy wydarzeń" chip row. */}
      <strong>
        Wydarzenia z datą w rozdziale{events && shown.length + registryEvents.length > 0 ? ` (${shown.length + registryEvents.length})` : ""}:
      </strong>
      {(
        <div style={{ marginTop: 6, paddingLeft: 8, borderLeft: "3px solid #fbcfe8" }}>
          {detectSignal === undefined && (
            <>
              <ChapterEventsDetectButton busy={busy} onClick={() => void detect()} />
              {" "}
            </>
          )}
          <SkillHint skill="/lenie-chapter-world-events" command={`/lenie-chapter-world-events ${docId} ${position}`}>
            Skill przejrzy wydarzenia tego rozdziału, sprawdzi duplikaty w rejestrze, dobierze rodzaj i kraje i po
            Twojej zgodzie doda je do rejestru wydarzeń.
          </SkillHint>
          <ChapterModelPicker state={modelState} summary="Model wykrywania" disabled={busy} />
          <label style={{ display: "block", margin: "4px 0" }}
            title="Tekst często tylko nazywa wydarzenie historyczne („Monachium 38”, „kongres westfalski”). W tym trybie model może podać jego rok ze swojej wiedzy; taki wpis ma to zaznaczone w opisie.">
            <input type="checkbox" checked={knowledge} disabled={busy}
              onChange={(event) => setKnowledge(event.target.checked)} />
            {" "}Analogie historyczne (rok z wiedzy modelu)
            <small style={{ display: "block", color: "#64748b" }}>
              Najlepiej z modelem frontier wybranym w „Model wykrywania”; mały model może pomylić rok.
            </small>
          </label>
          {note && <p role="status" style={{ color: "#166534", margin: "4px 0" }}>{note}</p>}
          {error && (
            <div role="alert" style={{ color: "#a33" }}>
              <p>{error.summary}</p>
              <RequestErrorDetails details={error.details} />
            </div>
          )}
          {events !== null && shown.length === 0 && registrySources.length === 0 && !busy && (
            <small style={{ color: "#64748b" }}>Brak zapisanych propozycji wydarzeń dla tego rozdziału.</small>
          )}
          {shown.length + registryEvents.length > 0 && (
            <label style={{ display: "block", margin: "6px 0" }}
              title="Pokaż tylko wpisy, których nie ma jeszcze w rejestrze wydarzeń">
              <input type="checkbox" checked={pendingOnly} onChange={(e) => setPendingOnly(e.target.checked)} />
              {" "}Tylko do decyzji ({pending.length})
            </label>
          )}
          {onlyPending && pending.length === 0 && shown.length + registryEvents.length > 0 && (
            <small style={{ color: "#64748b" }}>Nic nie czeka na decyzję w tym rozdziale.</small>
          )}
          {items.length > 0 && <ul style={{ margin: "6px 0", paddingLeft: 18 }}>{items.map((item) => item.node)}</ul>}
          {dismissed.length > 0 && (
            <details style={{ margin: "6px 0" }}>
              <summary style={{ cursor: "pointer", color: "#64748b" }}>Zignorowane ({dismissed.length})</summary>
              <ul style={{ margin: "4px 0", paddingLeft: 18 }}>
                {dismissed.map((event) => (
                  <li key={event.id} style={{ marginBottom: 4, color: "#64748b" }}>
                    <strong>{event.date_text}</strong>{" — "}{event.description}
                    <ElementMenu docId={docId} chapter={{ position }} element="Zignorowane wydarzenie" name={event.description}
          details={[["ID wydarzenia", event.id], ["Data w tekście", event.date_text]]} />
                    {" "}
                    <button type="button" onClick={() => void setIgnored(event, false)}
                      title="Pokaż ten wpis z powrotem na liście wydarzeń">
                      ↺ Przywróć
                    </button>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
    </div>
  );
};

export default ChapterEventsPanel;
