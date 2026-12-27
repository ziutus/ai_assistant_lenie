import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import PromptTemplates from "./promptTemplates";

vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "http://nas:5000", apiKey: "test-key" }) };
});

const template = {
  id: 3, task: "content_group_suggestion", variant: "feed_item", version: 2, label: "feed_item-v2",
  system_template: "SYS", user_template: "Katalog: {{ catalog }} {{ material }}", note: "krótszy", is_active: true, created_at: null,
};
const listing = {
  templates: [template], variables: { catalog: "katalog", material: "materiał", schema: "schemat" },
  builtin: { feed_item: { system_template: "B-SYS", user_template: "B-USER {{ catalog }}" } },
};
const comparison = {
  runs_considered: 3,
  rows: [{
    model: "openrouter/google/gemini-2.5-flash-lite", prompt_version: "feed_item-v2", prompt_template_id: 3, runs: 3,
    avg_prompt_tokens: 900, avg_completion_tokens: 60, avg_latency_ms: 1500,
    cost: { USD: { total: "0.0003", per_run: "0.0001", runs_with_cost: 3, per_accepted: "0.00015" } },
    suggestions: 4, accepted: 2, dismissed: 1, pending: 1, accept_rate: 0.667, no_match_runs: 1, last_run_at: null,
  }],
};

const json = (body: object, status = 200) => new Response(JSON.stringify(body), { status });

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (url.includes("/prompt_templates/comparison")) return Promise.resolve(json(comparison));
    if (url.endsWith("/prompt_templates/preview")) return Promise.resolve(json({ system: "S", user: "RENDER", feed_item_id: null }));
    if (url.endsWith("/prompt_templates") && init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      return Promise.resolve(body.user_template.includes("{{ zle") ? json({ message: "user_template: syntax" }, 400)
        : json({ template: { ...template, id: 4, version: 3, label: "feed_item-v3" } }, 201));
    }
    if (url.includes("/prompt_templates?")) return Promise.resolve(json(listing));
    return Promise.reject(new TypeError("Failed to fetch"));
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const renderPage = () => render(<MemoryRouter initialEntries={["/prompt-templates"]}><PromptTemplates /></MemoryRouter>);

it("loads the active version into the editor and shows the comparison with cost per 1000 runs", async () => {
  renderPage();
  expect(await screen.findByDisplayValue("Katalog: {{ catalog }} {{ material }}")).toBeTruthy();
  expect(screen.getByDisplayValue("SYS")).toBeTruthy();
  expect(await screen.findByText("google/gemini-2.5-flash-lite")).toBeTruthy();
  expect(screen.getByText(/0,1 USD/)).toBeTruthy();
  expect(screen.getByText("67%")).toBeTruthy();
});

it("saves the edited text as a new active version and reports it", async () => {
  renderPage();
  const user = await screen.findByLabelText(/Prompt użytkownika/);
  fireEvent.change(user, { target: { value: "Nowy {{ catalog }}" } });
  expect(screen.getByText(/niezapisane zmiany/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Zapisz jako nową wersję i aktywuj" }));
  expect((await screen.findByRole("status")).textContent).toContain("feed_item-v3");
  const post = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === "POST" && String(init.body).includes("Nowy"));
  expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({ variant: "feed_item", activate: true, user_template: "Nowy {{ catalog }}" });
});

it("shows the backend validation message and keeps the draft", async () => {
  renderPage();
  const user = await screen.findByLabelText(/Prompt użytkownika/);
  fireEvent.change(user, { target: { value: "{{ zle" } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz jako nową wersję i aktywuj" }));
  expect((await screen.findByRole("alert")).textContent).toContain("user_template: syntax");
  expect((screen.getByLabelText(/Prompt użytkownika/) as HTMLTextAreaElement).value).toBe("{{ zle");
});

it("previews the rendered prompt without saving", async () => {
  renderPage();
  await screen.findByDisplayValue("SYS");
  fireEvent.click(screen.getByRole("button", { name: /Podgląd/ }));
  await waitFor(() => expect(screen.getByText("RENDER")).toBeTruthy());
});

it("can load the built-in text into the editor", async () => {
  renderPage();
  await screen.findByDisplayValue("SYS");
  fireEvent.click(screen.getByRole("button", { name: "Wczytaj tekst wbudowany" }));
  expect(screen.getByDisplayValue("B-USER {{ catalog }}")).toBeTruthy();
});

it("edits the geopolitics prompt: asks for its own task, previews on a document and hides the topic comparison", async () => {
  const geoListing = {
    templates: [], variables: { fragment: "fragment dokumentu", countries: "slugi krajów" },
    builtin: { event_extraction: { system_template: null, user_template: "GEO {{ countries }} {{ fragment }}" } },
  };
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (url.endsWith("/prompt_templates/preview")) return Promise.resolve(json({ system: null, user: "GEO RENDER", document_id: 11205 }));
    if (url.endsWith("/prompt_templates") && init?.method === "POST") {
      return Promise.resolve(json({ template: { ...template, id: 9, task: "geopolitics_events", variant: "event_extraction", version: 1, label: "event_extraction-v1" } }, 201));
    }
    if (url.includes("/prompt_templates?")) return Promise.resolve(json(geoListing));
    return Promise.reject(new TypeError("Failed to fetch"));
  }));
  render(<MemoryRouter initialEntries={["/prompt-templates?variant=event_extraction"]}><PromptTemplates /></MemoryRouter>);

  expect(await screen.findByDisplayValue("GEO {{ countries }} {{ fragment }}")).toBeTruthy();
  const listCall = vi.mocked(fetch).mock.calls.find(([url]) => String(url).includes("/prompt_templates?"));
  expect(String(listCall?.[0])).toContain("task=geopolitics_events");
  expect(String(listCall?.[0])).toContain("variant=event_extraction");
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("/comparison"))).toBe(false);
  expect(screen.queryByText("Porównanie modeli i wersji promptu")).toBeNull();

  fireEvent.change(screen.getByLabelText("na dokumencie nr"), { target: { value: "11205" } });
  fireEvent.click(screen.getByRole("button", { name: "Podgląd (bez wywołania modelu)" }));
  expect(await screen.findByText("GEO RENDER")).toBeTruthy();
  expect(screen.getByText(/dokument 11205/)).toBeTruthy();
  const preview = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith("/preview"));
  expect(JSON.parse(String(preview?.[1]?.body))).toMatchObject({ task: "geopolitics_events", variant: "event_extraction", document_id: 11205 });

  fireEvent.click(screen.getByRole("button", { name: "Zapisz jako nową wersję i aktywuj" }));
  expect((await screen.findByRole("status")).textContent).toContain("event_extraction-v1");
  const post = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === "POST" && String(init.body).includes("activate"));
  expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({ task: "geopolitics_events", variant: "event_extraction", activate: true });
});

it("edits only the PR instructions and previews the complete prompt for a document", async () => {
  const prListing = {
    templates: [], variables: { title: "tytuł", text: "tekst" },
    builtin: { pr_analysis: { system_template: null, user_template: "PR {{ title }}" } },
  };
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (url.endsWith("/prompt_templates/preview")) {
      return Promise.resolve(json({ system: null, user: "PR Artykuł\nKody technik:", document_id: 42 }));
    }
    if (url.endsWith("/prompt_templates") && init?.method === "POST") {
      return Promise.resolve(json({ template: { id: 8, label: "pr_analysis-v1" } }, 201));
    }
    if (url.includes("task=pr_analysis&variant=pr_analysis")) return Promise.resolve(json(prListing));
    return Promise.reject(new TypeError("Unexpected request"));
  }));
  render(<MemoryRouter initialEntries={["/prompt-templates?variant=pr_analysis"]}><PromptTemplates /></MemoryRouter>);

  const editor = await screen.findByDisplayValue("PR {{ title }}");
  expect(screen.getByRole("option", { name: "Analiza działań PR", selected: true })).toBeTruthy();
  expect(screen.queryByLabelText(/Prompt systemowy/)).toBeNull();
  fireEvent.change(editor, { target: { value: "Nowe instrukcje dla {{ title }}" } });
  fireEvent.change(screen.getByLabelText("na dokumencie nr"), { target: { value: "42" } });
  fireEvent.click(screen.getByRole("button", { name: /Podgląd/ }));
  expect(await screen.findByText(/Kody technik/)).toBeTruthy();
  const preview = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith("/preview"));
  expect(JSON.parse(String(preview?.[1]?.body))).toEqual({
    task: "pr_analysis", variant: "pr_analysis", document_id: 42, system_template: null,
    user_template: "Nowe instrukcje dla {{ title }}",
  });

  fireEvent.click(screen.getByRole("button", { name: "Zapisz jako nową wersję i aktywuj" }));
  expect((await screen.findByRole("status")).textContent).toContain("pr_analysis-v1");
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("/comparison"))).toBe(false);
});

it("opens the linked version with the document id prefilled", async () => {
  const version = (id: number, is_active: boolean) => ({
    id, task: "pr_analysis", variant: "pr_analysis", version: id, label: `pr_analysis-v${id}`,
    system_template: null, user_template: `PR wersja ${id}`, is_active, note: null,
  });
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(json({
    templates: [version(2, true), version(1, false)], variables: {},
    builtin: { pr_analysis: { system_template: null, user_template: "PR wbudowany" } },
  }))));
  render(<MemoryRouter initialEntries={["/prompt-templates?variant=pr_analysis&document=11416&version=pr_analysis-v1"]}>
    <PromptTemplates />
  </MemoryRouter>);

  expect(await screen.findByDisplayValue("PR wersja 1")).toBeTruthy();
  expect((screen.getByLabelText("na dokumencie nr") as HTMLInputElement).value).toBe("11416");
});

it("edits the search system prompt and previews a sample query with the user template fixed", async () => {
  const searchListing = {
    templates: [],
    variables: { sort_values: "obsługiwane sposoby sortowania", query: "oryginalne zapytanie" },
    builtin: { search_query_parse: { system_template: "Sortowanie: {{ sort_values }}", user_template: "{{ query }}" } },
  };
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (url.endsWith("/prompt_templates/preview")) {
      return Promise.resolve(json({ system: "Sortowanie: relevance", user: "Co wiemy o porozumieniu z Oslo?" }));
    }
    if (url.endsWith("/prompt_templates") && init?.method === "POST") {
      return Promise.resolve(json({ template: { id: 12, label: "search_query_parse-v1" } }, 201));
    }
    if (url.includes("task=search_query_parse&variant=search_query_parse")) return Promise.resolve(json(searchListing));
    return Promise.reject(new TypeError("Unexpected request"));
  }));
  render(<MemoryRouter initialEntries={["/prompt-templates?variant=search_query_parse"]}><PromptTemplates /></MemoryRouter>);

  const editor = await screen.findByDisplayValue("Sortowanie: {{ sort_values }}");
  expect(screen.getByRole("option", { name: "Interpretacja zapytań", selected: true })).toBeTruthy();
  expect(screen.getByDisplayValue("{{ query }}").hasAttribute("readonly")).toBe(true);
  expect(screen.queryByLabelText(/na (wpisie|dokumencie) nr/)).toBeNull();
  fireEvent.change(editor, { target: { value: "Wybierz sortowanie: {{ sort_values }}" } });
  fireEvent.click(screen.getByRole("button", { name: /Podgląd/ }));
  expect(await screen.findByText("Co wiemy o porozumieniu z Oslo?")).toBeTruthy();
  expect(screen.getByText("Sortowanie: relevance")).toBeTruthy();
  const draft = {
    task: "search_query_parse", variant: "search_query_parse",
    system_template: "Wybierz sortowanie: {{ sort_values }}", user_template: "{{ query }}",
  };
  const preview = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith("/preview"));
  expect(JSON.parse(String(preview?.[1]?.body))).toEqual(draft);

  fireEvent.click(screen.getByRole("button", { name: "Zapisz jako nową wersję i aktywuj" }));
  expect((await screen.findByRole("status")).textContent).toContain("search_query_parse-v1");
  const save = vi.mocked(fetch).mock.calls.find(([url, init]) => String(url).endsWith("/prompt_templates") && init?.method === "POST");
  expect(JSON.parse(String(save?.[1]?.body))).toEqual({ ...draft, note: "", activate: true });
  expect(screen.queryByRole("region", { name: "Porównanie" })).toBeNull();
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("/comparison"))).toBe(false);
});


it.each([
  { variant: "search_answer", label: "Odpowiedź ze źródeł", system: "Instrukcje", user: "{{ material }}" },
  { variant: "search_terms_generation", label: "Frazy wyszukiwania", system: null, user: "{{ title }}: {{ text }}" },
  { variant: "timeline_event_extraction", label: "Wydarzenia na osi czasu", system: null, user: "{{ fragment }}" },
  { variant: "time_period_classification", label: "Okresy historyczne", system: null, user: "{{ fragment }}" },
  { variant: "tone_classification", label: "Analiza tonu", system: null, user: "{{ emotions }} {{ fragment }}" },
  { variant: "tone_span_detection", label: "Wyróżnione fragmenty", system: null, user: "{{ outlier_labels }} {{ fragment }}" },
  { variant: "combined_chapter_analysis", label: "Łączna analiza rozdziału", system: null, user: "{{ geopolitics }} {{ fragment }}" },
  { variant: "control_question_selection", label: "Odpowiedzi na pytania kontrolne", system: null, user: "{{ numbered }} {{ fragment }}" },
  { variant: "chunk_combined_analysis", label: "Łączna analiza fragmentu transkrypcji", system: "System", user: "{{ text }}" },
  { variant: "chunk_rewrite", label: "Korekta transkrypcji STT", system: null, user: "{{ text }}" },
  { variant: "chunk_summary", label: "Streszczenia fragmentów", system: null, user: "{{ text }}" },
  { variant: "chunk_semantic_analysis", label: "Klasyfikacja i streszczenia fragmentów", system: null, user: "{{ text }}" },
  { variant: "ner_org_context_verification", label: "Weryfikacja organizacji w kontekście", system: "System", user: "{{ items }}" },
  { variant: "relation_verification", label: "Weryfikacja relacji między encjami", system: "System", user: "{{ payload }}" },
  { variant: "source_attribution", label: "Klasyfikacja sposobu cytowania źródła", system: null, user: "{{ listing }}" },
  { variant: "organization_alias_context_resolution", label: "Rozstrzyganie wieloznacznych aliasów organizacji", system: null, user: "{{ alias }}" },
])("edits and previews $variant with the correct message roles", async ({ variant, label, system, user }) => {
  const listing = {
    templates: [],
    variables: {},
    builtin: { [variant]: { system_template: system, user_template: user } },
  };
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (url.endsWith("/prompt_templates/preview")) {
      return Promise.resolve(json({ system, user: "Przykładowa treść po podstawieniu" }));
    }
    if (url.endsWith("/prompt_templates") && init?.method === "POST") {
      return Promise.resolve(json({ template: { id: 21, label: variant + "-v1" } }, 201));
    }
    if (url.includes(`task=${variant}&variant=${variant}`)) return Promise.resolve(json(listing));
    return Promise.reject(new TypeError("Unexpected request"));
  }));
  render(<MemoryRouter initialEntries={[`/prompt-templates?variant=${variant}`]}><PromptTemplates /></MemoryRouter>);

  expect(screen.getByRole("option", { name: label, selected: true })).toBeTruthy();
  const editor = await screen.findByDisplayValue(user);
  expect(Boolean(screen.queryByLabelText(/Prompt systemowy/))).toBe(system !== null);
  expect(screen.queryByLabelText(/na (wpisie|dokumencie) nr/)).toBeNull();
  if (variant === "combined_chapter_analysis") {
    expect(screen.getByText(/Edycja osobnych promptów tonu, okresów historycznych/).textContent)
      .toMatch(/nie zmienia analizy łącznej.*dołącza aktywny prompt geopolityczny/);
  }
  const updatedUser = "Próba " + user;
  fireEvent.change(editor, { target: { value: updatedUser } });
  fireEvent.click(screen.getByRole("button", { name: /Podgląd/ }));
  expect(await screen.findByText("Przykładowa treść po podstawieniu")).toBeTruthy();
  const draft = { task: variant, variant, system_template: system, user_template: updatedUser };
  const preview = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith("/preview"));
  expect(JSON.parse(String(preview?.[1]?.body))).toEqual(draft);

  fireEvent.click(screen.getByRole("button", { name: "Zapisz jako nową wersję i aktywuj" }));
  expect((await screen.findByRole("status")).textContent).toContain(variant + "-v1");
  const save = vi.mocked(fetch).mock.calls.find(([url, init]) => String(url).endsWith("/prompt_templates") && init?.method === "POST");
  expect(JSON.parse(String(save?.[1]?.body))).toEqual({ ...draft, note: "", activate: true });
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("/comparison"))).toBe(false);
});

it("picks a prompt from a grouped list that holds every variant once", async () => {
  renderPage();
  const picker = await screen.findByLabelText("Prompt") as HTMLSelectElement;
  const values = Array.from(picker.options, option => option.value);
  expect(new Set(values).size).toBe(values.length);
  expect(picker.querySelector('optgroup[label="Inne"]')).toBeNull();
  const ner = picker.querySelector<HTMLOptGroupElement>('optgroup[label="Encje (NER)"]');
  expect(Array.from(ner?.querySelectorAll("option") ?? [], option => option.value)).toEqual(expect.arrayContaining([
    "ner_person_context_verification", "ner_place_context_verification", "ner_common_word_media_verification",
    "ner_org_ambiguous_word_verification", "ner_org_bare_head_verification", "ner_org_context_verification",
    "ner_org_descriptor_verification", "ner_org_person_verification", "ner_org_short_name_verification",
    "organization_alias_context_resolution", "ner_org_ambiguous_word_decision", "ner_entity_sense_decision",
  ]));
  const sources = picker.querySelector<HTMLOptGroupElement>('optgroup[label="Relacje i źródła informacji"]');
  expect(Array.from(sources?.querySelectorAll("option") ?? [], option => option.value)).toEqual([
    "relation_extraction", "relation_verification", "information_provenance", "source_attribution", "source_relationship_analysis",
  ]);
  fireEvent.change(picker, { target: { value: "outline_boundaries" } });
  expect(picker.value).toBe("outline_boundaries");
});

it("previews the state and typed question for entity sense", async () => {
  const variant = "ner_entity_sense_decision";
  const criteria = { kraj: "Państwo", osoba: "Osoba", miasto: "Miasto", inne: "Inne" };
  const draft = { system_template: "Wybierz znaczenie", user_template: JSON.stringify(criteria) };
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    if (url.endsWith("/prompt_templates/preview")) {
      return Promise.resolve(json({
        system: draft.system_template, user: draft.user_template,
        state: { candidate: "Salwador" },
        questions: { sense: { type: "choice", instructions: draft.system_template, criteria } },
      }));
    }
    return Promise.resolve(json({ templates: [], variables: {}, builtin: { [variant]: draft } }));
  }));
  render(<MemoryRouter initialEntries={[`/prompt-templates?variant=${variant}`]}><PromptTemplates /></MemoryRouter>);
  expect(await screen.findByDisplayValue(draft.user_template)).toBeTruthy();
  expect(screen.getByLabelText("Instrukcja decyzji", { exact: false })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Podgląd/ }));
  const preview = await screen.findByLabelText("Podgląd");
  expect(preview.textContent).toContain('"candidate": "Salwador"');
  expect(preview.textContent).toContain('"kraj": "Państwo"');
});

it("groups contact, decision, and provider templates and previews only synthetic attachment metadata", async () => {
  const visionListing = {
    templates: [], variables: {},
    builtin: { contact_photo_description: { system_template: "Demo system", user_template: "Demo prompt" } },
  };
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    if (url.endsWith("/prompt_templates/preview")) {
      return Promise.resolve(json({
        system: "Demo system", user: "Demo prompt", attachment: { role: "user", media_types: ["image/jpeg"] },
      }));
    }
    return Promise.resolve(json(visionListing));
  }));
  render(<MemoryRouter initialEntries={["/prompt-templates?variant=contact_photo_description"]}>
    <PromptTemplates />
  </MemoryRouter>);

  expect(await screen.findByDisplayValue("Demo prompt")).toBeTruthy();
  expect(screen.getByRole("group", { name: "Kontakty i WhatsApp" })).toBeTruthy();
  expect(screen.getByRole("option", { name: "Ocena zgodności tekstu z narracją" })).toBeTruthy();
  expect(screen.getByRole("option", { name: "Instrukcja Bedrock Titan" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Podgląd/ }));
  expect(await screen.findByText(/Załącznik.*image\/jpeg/)).toBeTruthy();
  const previewCall = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith("/preview"));
  expect(JSON.parse(String(previewCall?.[1]?.body))).toEqual({
    task: "contact_photo_description", variant: "contact_photo_description",
    system_template: "Demo system", user_template: "Demo prompt",
  });
});
