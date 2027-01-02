import React from "react";
import axios from "axios";
import { NavLink, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import OpenRouterBalance from "../components/OpenRouterBalance/openRouterBalance";
import ProviderBalances from "../components/ProviderBalance/providerBalance";
import LlmPayloadView, { type LlmPayload } from "../components/LlmPayloadView/llmPayloadView";
import RequestErrorDetails from "../components/RequestErrorDetails/requestErrorDetails";
import { describeRequestError, type RequestErrorInfo } from "../utils/requestError";

type CostRow = { currency: string | null; calls: number; tokens: number; cost: string | null; unknown_calls?: number };
type OperationRow = CostRow & { operation: string; model: string };
type PromptVersionRow = CostRow & { operation: string; prompt_version: string | null; failed_calls: number };
type ProviderRow = CostRow & { provider: string; failed_calls: number };
type DailyRow = CostRow & { day: string };
type AnalysisRow = CostRow & { job_id: string; run_id: number | null; started_at: string | null };
type DocumentRow = CostRow & { document_id: number | null; title: string | null };
type CallRow = { id: number; document_id: number | null; job_id: string | null; run_id: number | null; called_at: string;
  operation: string; provider: string; model: string; prompt_tokens: number | null; completion_tokens: number | null;
  tokens: number | null; cost: string | null; currency: string | null; cost_status: string; success: boolean; error_code: string | null; has_payload?: boolean };
type LedgerRow = CostRow & { environment: string };
type Ledger = { status: "ok" | "off" | "unavailable"; rows: LedgerRow[] };
type Report = { ledger?: Ledger | null; totals: CostRow[]; providers?: ProviderRow[]; documents: DocumentRow[]; daily: DailyRow[];
  operations: OperationRow[]; prompt_versions?: PromptVersionRow[]; analyses: AnalysisRow[]; calls: CallRow[] };

const OPERATION_LABELS: Record<string, string> = {
  address_parse: "Podział tekstu adresu",
  contact_photo_description: "Opis zdjęcia kontaktu",
  contact_photo_classification: "Klasyfikacja zdjęcia kontaktu",
  organization_description_backfill: "Uzupełnianie opisów organizacji",
  organization_type_backfill: "Uzupełnianie typów organizacji",
  recipe_photo_match: "Dopasowanie zdjęcia do przepisu",
  footnote_marker_locate: "Lokalizacja znacznika przypisu",
  intent_parsing: "Rozpoznawanie polecenia użytkownika",
  narrative_trial: "Ocena zgodności tekstu z narracją",
  bedrock_titan_wrapper: "Instrukcja Bedrock Titan",
  bedrock_image_description: "Opis obrazu w Bedrock",
  bedrock_image_demo: "Próba opisu zdjęcia w Bedrock",
  openrouter_smoke_probe: "Próba połączenia z OpenRouterem",
  model_identity_comparison: "Porównanie tożsamości modeli",
  whatsapp_neighbor_profile: "Analiza profilu WhatsApp",
  combined_chapter_analysis: "Łączna analiza rozdziału",
  pr_analysis: "Analiza działań PR",
  persuasion_analysis: "Analiza technik perswazji",
  version_conflict_prototype: "Analiza działań PR (CLI)",
  document_quality: "Ocena jakości artykułu",
  author_biography_extract: "Biogram autora",
  author_biography_merge: "Porównanie biogramów autora",
  entity_description_batch: "Opisy encji w rozdziale",
  entity_research_name: "Pełne nazwisko osoby",
  entity_research_description: "Opis encji na podstawie źródeł",
  event_description: "Opis wzmianki o wydarzeniu",
  organization_description: "Opis organizacji z rozdziału",
  world_event_participants: "Uczestnicy wydarzenia",
  recipe_ingredients: "Składniki przepisu",
  world_event_web_enrich: "Uzupełnianie wydarzenia z internetu",
  tool_candidate_detect: "Wykrywanie narzędzi w newsletterze",
  tool_tag_suggestion: "Propozycje tagów narzędzi",
  tool_profile_suggestion: "Propozycje profilu narzędzia",
  transcript_paragraphization: "Podział transkrypcji na akapity",
  chunk_combined_analysis: "Łączna analiza fragmentu transkrypcji",
  chunk_rewrite: "Korekta transkrypcji STT",
  chunk_summary: "Streszczenia fragmentów",
  chunk_semantic_analysis: "Klasyfikacja i streszczenia fragmentów",
  article_chunk_analysis: "Analiza fragmentów artykułu",
  transcript_chapter_suggestion: "Propozycje rozdziałów",
  outline_boundaries: "Granice tematów konspektu",
  topic_grouping: "Grupowanie fragmentów w sekcje",
  document_synthesis: "Synteza całego materiału",
  thematic_tagging: "Tagi tematyczne",
  country_tagging: "Tagi krajów",
  timeline_event_extraction: "Ekstrakcja wydarzeń na osi czasu",
  time_period_classification: "Rozpoznawanie okresów historycznych",
  tone_classification: "Analiza tonu",
  tone_span_detection: "Wyróżnione fragmenty",
  control_question_selection: "Odpowiedzi na pytania kontrolne",
  place_candidate_selection: "Wybór osoby z Wikidanych",
  place_relevance: "Ocena istotności miejsc",
  ner_person_context_verification: "Weryfikacja osób w kontekście",
  ner_common_word_media_verification: "Weryfikacja nazw mediów będących słowami pospolitymi",
  ner_org_ambiguous_word_verification: "Weryfikacja wieloznacznych słów w nazwach organizacji",
  ner_org_bare_head_verification: "Weryfikacja pojedynczych członów nazw organizacji",
  ner_org_context_verification: "Weryfikacja organizacji w kontekście",
  ner_org_descriptor_verification: "Weryfikacja opisowych określeń organizacji",
  ner_org_person_verification: "Rozróżnianie organizacji i osób",
  ner_org_short_name_verification: "Weryfikacja skróconych nazw organizacji",
  ner_org_nominative: "Mianownik nazwy organizacji",
  organization_alias_context_resolution: "Rozstrzyganie wieloznacznych aliasów organizacji",
  ner_place_context_verification: "Weryfikacja miejsc w kontekście",
  information_provenance: "Analiza źródeł informacji",
  ner_entity_sense: "Rozpoznawanie znaczenia wzmianki (model czatowy)",
  ner_entity_sense_decision: "Rozpoznawanie znaczenia wzmianki (decyzja typowana)",
  ner_org_ambiguous_word_decision: "Wieloznaczne nazwy organizacji (decyzja typowana)",
  relation_extraction: "Wydobywanie i weryfikacja relacji między encjami",
  relation_verification: "Weryfikacja relacji między encjami",
  source_attribution: "Klasyfikacja sposobu cytowania źródła",
  source_relationship_analysis: "Relacje źródeł w cytacie",
  infrastructure_relevance: "Weryfikacja krajów z gazetteera",
  transcript_spellcheck: "Błędy transkrypcji (pierwsza analiza)",
  transcript_spellcheck_reanalysis: "Błędy transkrypcji (ponowna analiza)",
  speaker_extraction: "Rozpoznawanie rozmówców",
  author_extraction: "Rozpoznawanie autorów",
  publication_date_extraction: "Rozpoznawanie daty publikacji",
  article_extraction: "Ekstrakcja artykułu ze strony",
  document_prepare: "Przygotowanie treści strony",
  ner_capital_metonymy: "Rozróżnianie stolicy i władz",
  ner_country_abbreviation_verification: "Weryfikacja skrótów nazw państw",
  ner_institution_country: "Przypisywanie instytucji do państwa",
  ner_generic_geo_head_verification: "Rozpoznawanie ogólnych nazw geograficznych",
  ner_state_descriptor_verification: "Przypisywanie określeń do państwa",
  ner_person_title: "Przypisywanie tytułów do osób",
};
const operationLabel = (operation: string) => OPERATION_LABELS[operation] ?? operation;

const PROVIDER_LABELS: Record<string, string> = {
  openai: "OpenAI", "google-vertexai": "Google (Vertex AI, Gemini)", openrouter: "OpenRouter", cloudferro: "CloudFerro (Bielik)", mistral: "Mistral (bezpośrednio)",
  arklabs: "ARK Labs", "aws-bedrock": "AWS Bedrock",
};
const providerLabel = (provider: string) => PROVIDER_LABELS[provider] ?? provider;

const iso = (d: Date) => d.toISOString().slice(0, 10);
const money = (value: string | null, currency: string | null) => value == null ? "—" : `${Number(value).toFixed(6)} ${currency ?? "?"}`;

const NO_PAYLOAD = "Brak zapisanej treści tego wywołania (starsze wywołanie, wyłączony zapis albo upłynęła retencja).";

function CallPayload({ usageId, documentId }: { usageId: number; documentId: number | null }) {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [payload, setPayload] = React.useState<LlmPayload | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<RequestErrorInfo | null>(null);
  React.useEffect(() => {
    let active = true;
    const startedAt = Date.now();
    setLoading(true); setError(null);
    axios.get<{ payload: LlmPayload | null }>(`${apiUrl}/llm_usage/${usageId}/payload`, { headers: { "x-api-key": apiKey ?? "" } })
      .then(({ data }) => { if (active) setPayload(data.payload); })
      .catch(err => {
        console.error("LLM payload", err);
        if (active) setError(describeRequestError(err, "Nie udało się pobrać treści wywołania LLM", { startedAt, context: { Dokument: documentId, Wywołanie: usageId } }));
      }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [apiUrl, apiKey, usageId, documentId]);
  if (loading) return <p role="status">Ładowanie treści wywołania…</p>;
  if (error) return <div role="alert"><p>{error.summary}</p><RequestErrorDetails details={error.details} /></div>;
  return payload ? <LlmPayloadView payload={payload} /> : <p>{NO_PAYLOAD}</p>;
}

const LlmCosts = () => {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [params, setParams] = useSearchParams();
  const now = new Date();
  const [documentId, setDocumentId] = React.useState(params.get("document_id") ?? "");
  const isDocumentView = Boolean(params.get("document_id"));
  const [from, setFrom] = React.useState(params.get("from") ?? (isDocumentView ? "" : iso(new Date(now.getFullYear(), now.getMonth(), 1))));
  const [to, setTo] = React.useState(params.get("to") ?? (isDocumentView ? "" : iso(now)));
  const [report, setReport] = React.useState<Report | null>(null);
  const [error, setError] = React.useState("");
  const [loading, setLoading] = React.useState(false);
  const [expandedCalls, setExpandedCalls] = React.useState<Set<number>>(new Set());

  const requestReport = React.useCallback(async (query: Record<string, string>) => {
    setLoading(true); setError("");
    try {
      const response = await axios.get(`${apiUrl}/llm_costs`, { params: query, headers: { "x-api-key": apiKey ?? "" } });
      setReport(response.data);
    } catch (e: any) { setError(e.response?.data?.message ?? "Nie udało się pobrać kosztów LLM"); }
    finally { setLoading(false); }
  }, [apiUrl, apiKey]);

  const load = React.useCallback(() => {
    const query: Record<string, string> = {};
    if (from) query.from = from;
    if (to) query.to = to;
    if (documentId.trim()) query.document_id = documentId.trim();
    setParams(query);
    void requestReport(query);
  }, [documentId, from, requestReport, setParams, to]);

  React.useEffect(() => {
    const nextDocumentId = params.get("document_id") ?? "";
    const nextFrom = params.get("from") ?? (nextDocumentId ? "" : iso(new Date(now.getFullYear(), now.getMonth(), 1)));
    const nextTo = params.get("to") ?? (nextDocumentId ? "" : iso(now));
    setDocumentId(nextDocumentId);
    setFrom(nextFrom);
    setTo(nextTo);
    const query: Record<string, string> = {};
    if (nextFrom) query.from = nextFrom;
    if (nextTo) query.to = nextTo;
    if (nextDocumentId) query.document_id = nextDocumentId;
    void requestReport(query);
  }, [params, requestReport]);

  const tableStyle: React.CSSProperties = { width: "100%", borderCollapse: "collapse", marginTop: 10 };
  const th: React.CSSProperties = { textAlign: "left", padding: "7px 8px", borderBottom: "1px solid #cbd5e1" };
  const td: React.CSSProperties = { padding: "7px 8px", borderBottom: "1px solid #e2e8f0" };

  return <div>
    <h2>{documentId ? `Koszty LLM — dokument #${documentId}` : "Koszty LLM"}</h2>
    <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "end", padding: 14, background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 8 }}>
      <label>Od<br/><input type="date" value={from} onChange={e => setFrom(e.target.value)} /></label>
      <label>Do<br/><input type="date" value={to} onChange={e => setTo(e.target.value)} /></label>
      <label>Dokument ID (opcjonalnie)<br/><input type="number" min="1" value={documentId} onChange={e => setDocumentId(e.target.value)} placeholder="np. 9258" /></label>
      <button className="button" onClick={load} disabled={loading}>{loading ? "Ładuję…" : "Pokaż"}</button>
      {documentId && <NavLink to={`/chunks/${documentId}`}>Otwórz dokument #{documentId}</NavLink>}
    </div>
    <div style={{ margin: "10px 0 0" }}><OpenRouterBalance /></div>
    <div style={{ margin: "4px 0 0" }}><ProviderBalances /></div>
    {error && <p style={{ color: "#b91c1c" }}>{error}</p>}
    {report && <>
      <h3>Podsumowanie</h3>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>{report.totals.map((r, i) =>
        <div key={`${r.currency}-${i}`} style={{ padding: 12, minWidth: 190, border: "1px solid #cbd5e1", borderRadius: 8 }}>
          <strong style={{ fontSize: "1.3em" }}>{money(r.cost, r.currency)}</strong><br/>{r.calls} wywołań · {r.tokens.toLocaleString("pl")} tokenów
          {!!r.unknown_calls && <div style={{ color: "#b45309" }}>{r.unknown_calls} bez wyceny</div>}
        </div>)}</div>
      {!report.totals.length && <p>Brak wywołań w wybranym okresie.</p>}
      {report.ledger?.status === "unavailable" && <p role="alert" style={{ color: "#b45309" }}>Wspólny rejestr kosztów jest niedostępny — widać tylko tę instancję.</p>}
      {report.ledger?.status === "ok" && <>
        <h3>Wszystkie środowiska (wspólny rejestr)</h3>
        <table style={tableStyle} aria-label="Koszty wszystkich środowisk"><thead><tr><th style={th}>Środowisko</th><th style={th}>Koszt</th><th style={th}>Wywołania</th><th style={th}>Tokeny</th><th style={th}>Bez ceny</th></tr></thead><tbody>
          {report.ledger.rows.map(r => <tr key={`${r.environment}-${r.currency}`}><td style={td}>{r.environment}</td><td style={td}>{money(r.cost, r.currency)}</td><td style={td}>{r.calls}</td><td style={td}>{r.tokens.toLocaleString("pl")}</td><td style={td}>{r.unknown_calls || "—"}</td></tr>)}
        </tbody></table>
      </>}
      {!!report.providers?.length && <>
        <h3>Koszt per dostawca</h3>
        <table style={tableStyle}><thead><tr><th style={th}>Dostawca</th><th style={th}>Koszt</th><th style={th}>Wywołania</th><th style={th}>Tokeny</th><th style={th}>Wycena</th><th style={th}>Błędy</th></tr></thead><tbody>
          {report.providers.map((r, i) => <tr key={`${r.provider}-${r.currency}-${i}`}>
            <td style={td}>{providerLabel(r.provider)}<div style={{ color: "#64748b", fontSize: "0.8em" }}>{r.provider}</div></td>
            <td style={td}>{money(r.cost, r.currency)}</td><td style={td}>{r.calls}</td><td style={td}>{r.tokens.toLocaleString("pl")}</td>
            <td style={td}>{r.unknown_calls
              ? <span style={{ color: "#b45309" }} title="Dla tych wywołań w cenniku (llm_pricing) nie ma ceny modelu, więc kwota nie jest policzona; tokeny są znane.">{r.unknown_calls} bez ceny</span>
              : "pełna"}</td>
            <td style={td}>{r.failed_calls ? <span style={{ color: "#b91c1c" }}>{r.failed_calls}</span> : "—"}</td>
          </tr>)}
        </tbody></table>
      </>}
      <h3>Koszt per dokument</h3>
      <table style={tableStyle}><thead><tr><th style={th}>Dokument</th><th style={th}>Koszt</th><th style={th}>Wywołania</th><th style={th}>Tokeny</th><th style={th}>Wycena</th></tr></thead><tbody>
        {report.documents.map((r, i) => <tr key={`${r.document_id ?? "none"}-${r.currency}-${i}`}>
          <td style={td}>{r.document_id != null
            ? <NavLink to={`/llm-costs?document_id=${r.document_id}`}>#{r.document_id} — {r.title || "bez tytułu"}</NavLink>
            : <span style={{ color: "#64748b" }}>Nieprzypisane (starsze lub globalne wywołania)</span>}</td>
          <td style={td}>{money(r.cost, r.currency)}</td><td style={td}>{r.calls}</td><td style={td}>{r.tokens.toLocaleString("pl")}</td>
          <td style={td}>{r.unknown_calls ? <span style={{ color: "#b45309" }}>{r.unknown_calls} bez ceny</span> : "pełna"}</td>
        </tr>)}
      </tbody></table>
      <h3>Koszt dzienny</h3>
      <table style={tableStyle}><thead><tr><th style={th}>Dzień</th><th style={th}>Koszt</th><th style={th}>Wywołania</th><th style={th}>Tokeny</th></tr></thead><tbody>
        {report.daily.map((r, i) => <tr key={`${r.day}-${r.currency}-${i}`}><td style={td}>{r.day}</td><td style={td}>{money(r.cost, r.currency)}</td><td style={td}>{r.calls}</td><td style={td}>{r.tokens.toLocaleString("pl")}</td></tr>)}
      </tbody></table>
      <h3>{documentId ? "Co wykonano i ile to kosztowało" : "Modele i operacje"}</h3>
      <table style={tableStyle}><thead><tr><th style={th}>Operacja</th><th style={th}>Model</th><th style={th}>Koszt</th><th style={th}>Wywołania</th><th style={th}>Tokeny</th></tr></thead><tbody>
        {report.operations.map((r, i) => <tr key={`${r.operation}-${r.model}-${r.currency}-${i}`}><td style={td}>{documentId ? operationLabel(r.operation) : r.operation}{documentId && <div style={{ color: "#64748b", fontSize: "0.8em" }}>{r.operation}</div>}</td><td style={td}>{r.model}</td><td style={td}>{money(r.cost, r.currency)}</td><td style={td}>{r.calls}</td><td style={td}>{r.tokens.toLocaleString("pl")}</td></tr>)}
      </tbody></table>
      {!!report.prompt_versions?.length && <>
        <h3>Operacje i wersje promptów</h3>
        <table style={tableStyle} aria-label="Operacje i wersje promptów">
          <thead><tr><th style={th}>Operacja</th><th style={th}>Wersja promptu</th><th style={th}>Koszt</th>
            <th style={th}>Wywołania</th><th style={th}>Tokeny</th><th style={th}>Błędy</th></tr></thead>
          <tbody>{report.prompt_versions.map(row => (
            <tr key={JSON.stringify([row.operation, row.prompt_version, row.currency])}>
              <td style={td}>{operationLabel(row.operation)}</td><td style={td}>{row.prompt_version ?? "Bez wersji"}</td>
              <td style={td}>{money(row.cost, row.currency)}</td><td style={td}>{row.calls}</td>
              <td style={td}>{row.tokens.toLocaleString("pl")}</td><td style={td}>{row.failed_calls}</td>
            </tr>
          ))}</tbody>
        </table>
      </>}
      {documentId && <><h3>Analizy dokumentu</h3><p style={{ color: "#64748b" }}>Powiązanie obejmuje wywołania wykonane po wdrożeniu tej funkcji.</p>
        <table style={tableStyle}><thead><tr><th style={th}>Data</th><th style={th}>Job / run</th><th style={th}>Koszt</th><th style={th}>Wywołania</th><th style={th}>Tokeny</th></tr></thead><tbody>
          {report.analyses.map((r, i) => <tr key={`${r.job_id}-${r.currency}-${i}`}><td style={td}>{r.started_at?.replace("T", " ").slice(0, 19)}</td><td style={td}>{r.job_id.slice(0, 8)} / {r.run_id ?? "—"}</td><td style={td}>{money(r.cost, r.currency)}</td><td style={td}>{r.calls}</td><td style={td}>{r.tokens.toLocaleString("pl")}</td></tr>)}
        </tbody></table>
        <h3>Historia operacji LLM</h3>
        <table style={tableStyle}><thead><tr><th style={th}>Moment</th><th style={th}>Operacja</th><th style={th}>Dostawca / model</th><th style={th}>Run / job</th><th style={th}>Tokeny</th><th style={th}>Koszt</th><th style={th}>Status</th></tr></thead><tbody>
          {report.calls.map(r => <React.Fragment key={r.id}><tr>
            <td style={td}>{r.called_at.replace("T", " ").slice(0, 19)}</td><td style={td}>{r.operation}</td>
            <td style={td}>{r.provider}<br/><span style={{ color: "#64748b" }}>{r.model}</span></td>
            <td style={td}>{r.run_id != null ? `run ${r.run_id}` : "—"}{r.job_id ? <><br/><span title={r.job_id}>job {r.job_id.slice(0, 8)}</span></> : null}</td>
            <td style={td}>{r.tokens?.toLocaleString("pl") ?? "—"}<br/><span style={{ color: "#64748b" }}>{r.prompt_tokens ?? "?"} in / {r.completion_tokens ?? "?"} out</span></td>
            <td style={td}>{money(r.cost, r.currency)}<br/><span style={{ color: r.cost_status === "unknown" ? "#b45309" : "#64748b" }}>{r.cost_status}</span></td>
            <td style={td}>{r.success ? "OK" : <span style={{ color: "#b91c1c" }}>Błąd: {r.error_code ?? "nieznany"}</span>}
              {r.has_payload ? <button type="button" aria-expanded={expandedCalls.has(r.id)} aria-controls={`llm-payload-${r.id}`} onClick={() => setExpandedCalls(previous => {
                const next = new Set(previous);
                if (next.has(r.id)) next.delete(r.id); else next.add(r.id);
                return next;
              })}>Podgląd</button> : <p>{NO_PAYLOAD}</p>}
            </td>
          </tr>{r.has_payload && expandedCalls.has(r.id) && <tr id={`llm-payload-${r.id}`}><td colSpan={7} style={td}><CallPayload usageId={r.id} documentId={r.document_id} /></td></tr>}</React.Fragment>)}
        </tbody></table>
        {!report.calls.length && <p>Brak zarejestrowanych operacji LLM dla dokumentu w tym okresie.</p>}
      </>}
    </>}
  </div>;
};

export default LlmCosts;
