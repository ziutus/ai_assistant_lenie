import axios from "axios";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type React from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import EntitiesPanel, { EntityChips, placeMentionMenu } from "./entitiesPanel";
import ConceptRegistryDialog from "../ConceptRegistryDialog/conceptRegistryDialog";
import EntityResearchDialog from "./entityResearchDialog";
import { buildDebugData, type DebugData } from "../../utils/debugData";

// Tested on its own; here it would shift the GET calls these tests count.
vi.mock("../DocumentRelationProposals/documentRelationProposals", () => ({ default: () => null }));
vi.mock("axios");
afterEach(cleanup);

describe("placeMentionMenu", () => {
  it("opens below the click point when the menu fits", () => {
    expect(placeMentionMenu(100, 300, 800)).toEqual({ top: 100, maxHeight: 692 });
  });
  it("opens upwards near the bottom edge so the whole menu stays on screen", () => {
    const placed = placeMentionMenu(750, 400, 800);
    expect(placed.top).toBe(350);
    expect(placed.top + 400).toBeLessThanOrEqual(800 - 8);
  });
  it("scrolls inside the window when it fits nowhere", () => {
    const placed = placeMentionMenu(300, 2000, 600);
    expect(placed.maxHeight).toBeLessThanOrEqual(600 - 16);
    expect(placed.top).toBeGreaterThanOrEqual(8);
  });
});

const place = { id: 7, text: "Jemenu Północnego", count: 2 };

it("keeps entities usable when country settings fail to load", async () => {
  vi.mocked(axios.get).mockImplementation(async url => {
    if (url.endsWith("/llm_mode")) throw { response: { status: 500 }, config: { url, method: "get" } };
    return { data: url.endsWith("enrichment_job") ? { job: null }
      : { entities: { persName: [], orgName: [], geogName: [place], placeName: [] } } };
  });
  vi.mocked(axios.post).mockResolvedValue({ data: { countries: [], added: [], detection_id: 1 } });
  render(<MemoryRouter><EntitiesPanel docId={42} /></MemoryRouter>);
  expect(await screen.findByRole("button", { name: place.text })).toBeTruthy();
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: "Wykryj państwa" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Nie udało się pobrać ustawień automatu państw");
  expect(screen.getByText(/\/document\/42\/countries\/llm_mode/)).toBeTruthy();
});

it("loads and saves document and global country modes, including inheritance", async () => {
  let globalMode = "none";
  let documentMode: string | null = null;
  vi.mocked(axios.get).mockImplementation(async url => ({ data: url.endsWith("/llm_mode")
    ? { global_mode: globalMode, document_mode: documentMode, local_available: false }
    : url.endsWith("enrichment_job") ? { job: null }
    : { entities: { persName: [], orgName: [], geogName: [], placeName: [] } } }));
  vi.mocked(axios.put).mockImplementation(async (url, body) => {
    const { mode } = body as { mode: string | null };
    if (url.includes("/document/")) documentMode = mode;
    else globalMode = mode ?? "none";
    return { data: {} };
  });
  vi.mocked(axios.post).mockResolvedValue({ data: { countries: [], added: [], detection_id: 1 } });
  render(<MemoryRouter><EntitiesPanel docId={42} /></MemoryRouter>);
  const detect = await screen.findByRole("button", { name: "Wykryj państwa" });
  await act(async () => {});
  expect(screen.queryByLabelText("Automat państw – ten dokument")).toBeNull();
  expect(vi.mocked(axios.get).mock.calls.some(([url]) => url.endsWith("/llm_mode"))).toBe(false);
  fireEvent.click(detect);
  const documentSelect = await screen.findByLabelText("Automat państw – ten dokument") as HTMLSelectElement;
  const globalSelect = screen.getByLabelText("domyślnie dla wszystkich") as HTMLSelectElement;
  expect(documentSelect.value).toBe("");
  expect(within(documentSelect).getByText(/jeszcze niedostępny/)).toBeTruthy();
  fireEvent.change(globalSelect, { target: { value: "remote" } });
  await waitFor(() => expect(globalSelect.value).toBe("remote"));
  expect(within(documentSelect).getByText("jak globalnie (zdalny LLM)")).toBeTruthy();
  fireEvent.change(documentSelect, { target: { value: "none" } });
  await waitFor(() => expect(documentSelect.value).toBe("none"));
  fireEvent.change(documentSelect, { target: { value: "" } });
  await waitFor(() => expect(documentSelect.value).toBe(""));
  expect(axios.put).toHaveBeenLastCalledWith(expect.stringContaining("/document/42/countries/llm_mode"), { mode: null }, expect.anything());
});
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null }
    : { entities: { persName: [], orgName: [], geogName: [place], placeName: [{ id: 8, text: "Aden", count: 1 }] } } }));
  vi.mocked(axios.patch).mockResolvedValue({ data: {} });
});
const openMenu = async () => {
  await screen.findByRole("button", { name: place.text });
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: place.text }));
};

const clickRetype = (label: string) => {
  fireEvent.click(screen.getByRole("menuitem", { name: /^Zmień na…/ }));
  fireEvent.click(screen.getByRole("menuitem", { name: label }));
};

it("puts both cited sources from document 11346 under a single heading and keeps the organization menu", async () => {
  const organizationQuote = "Za operację obwiniono jednostkę o nazwie Centrum 16, która miała stać także za podobnym atakiem w Polsce w grudniu 2025 r.";
  const personQuote = "Rob Magowan powiedział stacji Sky News: - Rosja, Chiny, Iran i Korea Północna stanowią zagrożenie dla naszego stylu życia i prowadzą operacje w cyberprzestrzeni.";
  const source = { role: "cited", review_status: "auto_accepted", extraction_method: "ner_context_rule" };
  const groups = { orgName: [{ id: 3, text: "Centrum 16", count: 1, organization_id: 2757, information_source_id: 475 }] };
  vi.mocked(axios.get).mockImplementation(async (url) => {
    if (url.endsWith("/information_sources")) return { data: { entries: [
      { ...source, id: 1673, source_id: 475, canonical_name: "Centrum 16", source_type: "organization",
        organization_id: 2757, evidence_excerpt: organizationQuote },
      { ...source, id: 1674, source_id: 476, canonical_name: "Rob Magowan", source_type: "person",
        organization_id: null, evidence_excerpt: personQuote },
    ] } };
    return { data: url.endsWith("enrichment_job") ? { job: null } : { entities: groups } };
  });
  const page = "http://localhost/ner/11346/12";
  const onDebugData = vi.fn((data: DebugData) => buildDebugData(page, "11346", data));
  render(<MemoryRouter initialEntries={["/ner/11346/12"]}><EntitiesPanel docId={11346} onDebugData={onDebugData} chapterRenderer={(renderGroups) =>
    renderGroups(groups, { position: 12, title: "Cytowane wypowiedzi", wholeDocument: false }, {
      text: `${organizationQuote} Gen. ${personQuote}`, refreshKey: 0,
    })} /></MemoryRouter>);

  const heading = await screen.findByRole("button", { name: /Źródła cytowane \(2\)/ });
  expect(screen.getAllByText(/Źródła cytowane/)).toHaveLength(1);
  const panel = within(screen.getByLabelText("Źródła informacji rozdziału"));
  expect(panel.getByText("Rob Magowan")).toBeTruthy();
  for (const action of [/Zatwierdź/, /Odrzuć/, /Edytuj/]) {
    expect(panel.queryByRole("button", { name: action })).toBeNull();
  }
  fireEvent.click(screen.getByRole("button", { name: "Edytuj" }));
  expect(panel.getAllByRole("button", { name: /Zatwierdź/ })).toHaveLength(2);
  expect(panel.getAllByRole("button", { name: /Odrzuć/ })).toHaveLength(2);
  expect(panel.getByRole("button", { name: /Edytuj/ })).toBeTruthy();
  const organization = panel.getByRole("button", { name: "Centrum 16" });
  fireEvent.click(organization);
  expect(panel.getByRole("menuitem", { name: /Dane źródła/ })).toBeTruthy();
  const debug = panel.getByRole("menuitem", { name: "Dane do debug" });
  expect(panel.getAllByRole("menuitem").slice(-1)[0]).toBe(debug);
  fireEvent.click(debug);
  expect(onDebugData.mock.results[0]?.value).toBe([
    `Strona: ${page}`,
    "Dokument: 11346",
    "Rozdział: 12 „Cytowane wypowiedzi”",
    "Element: Źródła cytowane",
    "Nazwa elementu: Centrum 16",
    "Typ encji: orgName",
    "ID encji: 3",
    "ID źródła informacji: 475",
    "ID organizacji w rejestrze: 2757",
  ].join("\n"));
  fireEvent.click(heading);
  expect(panel.queryByText("Rob Magowan")).toBeNull();
  expect(panel.queryByRole("button", { name: "Centrum 16" })).toBeNull();
});

it("selects a research model with prices and context, remembers and resets the default", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { default_model: "first", saved: false, models: [
    { id: "first", label: "First", available: true, context_length: 32000 },
    { id: "second", label: "Second", available: true, context_length: 128000,
      input_price_per_million: "1", output_price_per_million: "2", currency: "USD" },
    { id: "off", label: "Off", available: false, unavailable_reason: "Brak klucza" },
  ] } });
  vi.mocked(axios.put).mockImplementation(async (_url, body) => {
    const model = (body as { model: string | null }).model;
    return { data: { default_model: model ?? "first", saved: model !== null } };
  });
  vi.mocked(axios.post).mockResolvedValue({ data: { description: "Opis." } });
  render(<EntityResearchDialog item={place} kind="place" docId={42} apiUrl="" headers={{ "x-api-key": "key" }}
    onClose={vi.fn()} onSaved={vi.fn()} />);
  const select = screen.getByLabelText<HTMLSelectElement>("Model do uzupełnienia opisu");
  await waitFor(() => expect(select.value).toBe("first"));
  expect(axios.get).toHaveBeenCalledWith("/entity_research/model", { headers: { "x-api-key": "key" } });
  expect(select.closest("details")?.open).toBe(true);
  expect(within(select).getByText(/Second/).textContent).toMatch(/128/);
  expect(within(select).getByText(/Second/).textContent).toContain("$1 / $2 za 1 mln tok.");
  expect((within(select).getByText(/Off/) as HTMLOptionElement).disabled).toBe(true);
  fireEvent.change(select, { target: { value: "second" } });
  fireEvent.click(screen.getByRole("button", { name: "Ustaw jako domyślny" }));
  await screen.findByRole("button", { name: "Przywróć domyślny serwera" });
  expect(axios.put).toHaveBeenCalledWith("/entity_research/model", { model: "second" }, expect.anything());
  fireEvent.change(screen.getByLabelText("Tekst z Google lub innego źródła"), { target: { value: "Materiał." } });
  fireEvent.click(screen.getByRole("button", { name: "Przygotuj opis z LLM" }));
  await waitFor(() => expect(screen.getByLabelText<HTMLTextAreaElement>("Tekst do dopisania w rejestrze").value).toBe("Opis."));
  expect(axios.post).toHaveBeenCalledWith("/website_entities/7/research_description",
    expect.objectContaining({ model: "second" }), expect.anything());
  fireEvent.click(screen.getByRole("button", { name: "Zapisz w rejestrze" }));
  await waitFor(() => expect(axios.put).toHaveBeenCalledWith("/website_entities/7/research_description",
    { kind: "place", mention: place.text, person_id: null, name: "", description: "Opis." }, expect.anything()));
  await waitFor(() => expect(select.disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Przywróć domyślny serwera" }));
  await waitFor(() => expect(select.value).toBe("first"));
  expect(axios.put).toHaveBeenCalledWith("/entity_research/model", { model: null }, expect.anything());
});

it("drafts with the server default when loading research models fails", async () => {
  vi.mocked(axios.get).mockRejectedValue({ response: { status: 500 }, config: { url: "/entity_research/model", method: "get" } });
  vi.mocked(axios.post).mockResolvedValue({ data: { description: "Opis." } });
  render(<EntityResearchDialog item={place} kind="place" docId={42} apiUrl="" headers={{}}
    onClose={vi.fn()} onSaved={vi.fn()} />);
  expect((await screen.findByRole("alert")).textContent).toContain("Pobieranie listy modeli");
  expect(screen.getByText(/GET \/entity_research\/model/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Tekst z Google lub innego źródła"), { target: { value: "Materiał." } });
  fireEvent.click(screen.getByRole("button", { name: "Przygotuj opis z LLM" }));
  await waitFor(() => expect(screen.getByLabelText<HTMLTextAreaElement>("Tekst do dopisania w rejestrze").value).toBe("Opis."));
  expect(axios.post).toHaveBeenCalledWith("/website_entities/7/research_description",
    { kind: "place", mention: place.text, person_id: null, name: "", source: "Materiał." }, expect.anything());
});

it.each(["person", "place"] as const)("drafts pasted facts for a %s and saves only the approved text", async (kind) => {
  const person = { id: 11, text: "Baszkirow", count: 1 };
  const item = kind === "person" ? person : place;
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null }
    : { entities: { persName: [person], orgName: [], geogName: [place], placeName: [] } } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { description: "Propozycja modelu." } });
  vi.mocked(axios.put).mockResolvedValue({ data: {} });
  render(<MemoryRouter><EntitiesPanel docId={42} /></MemoryRouter>);
  await screen.findByRole("button", { name: item.text });
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: item.text }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Uzupełnij opis z LLM…" }));
  const dialog = within(screen.getByRole("dialog"));
  const name = kind === "person" ? "Mariam Baszkirowa" : "";
  if (name) fireEvent.change(dialog.getByLabelText("Imię i nazwisko osoby"), { target: { value: name } });
  fireEvent.change(dialog.getByLabelText("Tekst z Google lub innego źródła"), { target: { value: "Wklejone fakty." } });
  fireEvent.click(dialog.getByRole("button", { name: "Przygotuj opis z LLM" }));
  const approvedText = dialog.getByLabelText<HTMLTextAreaElement>("Tekst do dopisania w rejestrze");
  await waitFor(() => expect(approvedText.value).toBe("Propozycja modelu."));
  const url = `/website_entities/${item.id}/research_description`;
  const target = { kind, mention: item.text, person_id: null, name };
  expect(axios.post).toHaveBeenCalledWith(url, { ...target, source: "Wklejone fakty." }, expect.anything());
  expect(axios.put).not.toHaveBeenCalled();
  fireEvent.change(approvedText, { target: { value: "Zatwierdzony tekst." } });
  fireEvent.click(dialog.getByRole("button", { name: "Zapisz w rejestrze" }));
  await screen.findByText("Zapisano uzupełnienie w rejestrze.");
  expect(axios.put).toHaveBeenCalledWith(url, { ...target, description: "Zatwierdzony tekst." }, expect.anything());
});

it.each([
  { kind: "person", wholeDocument: false, position: 2, item: { id: 11, text: "Anna Nowak", count: 1, person_id: 9 } },
  { kind: "organization", wholeDocument: true, position: 0,
    item: { id: 12, text: "Testowa Fundacja", count: 1, organization_id: 5 } },
])("generates an individual $kind description from stored text", async ({ kind, wholeDocument, position, item }) => {
  vi.mocked(axios.post).mockResolvedValue({ data: { description: "Propozycja." } });
  vi.mocked(axios.put).mockResolvedValue({ data: {} });
  const groups = kind === "person" ? { persName: [item] } : { orgName: [item] };
  render(<MemoryRouter><EntitiesPanel docId={42}
    chapterRenderer={(renderGroups) => renderGroups(groups, { position, wholeDocument })} /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: item.text }));
  fireEvent.click(screen.getByRole("menuitem", {
    name: wholeDocument ? "Wygeneruj opis z tekstu dokumentu" : "Wygeneruj opis z tego rozdziału",
  }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.queryByLabelText("Tekst z Google lub innego źródła")).toBeNull();
  fireEvent.click(dialog.getByRole("button", { name: "Wygeneruj opis" }));
  const description = dialog.getByLabelText<HTMLTextAreaElement>("Tekst do dopisania w rejestrze");
  await waitFor(() => expect(description.value).toBe("Propozycja."));
  const url = `/website_entities/${item.id}/research_description`;
  const target = { kind, mention: item.text, person_id: item.person_id ?? null, name: "",
    ...(kind === "organization" ? { organization_id: item.organization_id } : {}) };
  expect(axios.post).toHaveBeenCalledOnce();
  expect(axios.post).toHaveBeenCalledWith(url, { ...target, chapter_position: position }, expect.anything());
  expect(axios.put).not.toHaveBeenCalled();
  fireEvent.change(description, { target: { value: "Zaakceptowany opis." } });
  fireEvent.click(dialog.getByRole("button", { name: "Zapisz w rejestrze" }));
  await screen.findByText("Zapisano uzupełnienie w rejestrze.");
  expect(axios.put).toHaveBeenCalledWith(url, { ...target, description: "Zaakceptowany opis." }, expect.anything());
});

it.each(["Piotr Czajkowski", null])("drafts without a name and handles the proposed name %s", async proposed => {
  vi.mocked(axios.post).mockResolvedValue({ data: { description: "Kompozytor.", name: proposed } });
  vi.mocked(axios.put).mockResolvedValue({ data: {} });
  render(<EntityResearchDialog item={{ id: 11, text: "Czajkowskiego", count: 1 }} kind="person"
    docId={42} apiUrl="" headers={{}} onClose={vi.fn()} onSaved={vi.fn()} />);
  expect(screen.getByRole("dialog").style.margin).toBe("auto");
  const name = screen.getByLabelText<HTMLInputElement>("Imię i nazwisko osoby");
  const draft = screen.getByRole<HTMLButtonElement>("button", { name: "Przygotuj opis z LLM" });
  const save = screen.getByRole<HTMLButtonElement>("button", { name: "Zapisz w rejestrze" });
  expect(draft.disabled).toBe(true);
  expect(screen.getByText(/Możesz zostawić puste/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Tekst z Google lub innego źródła"), { target: { value: "Materiał." } });
  expect(draft.disabled).toBe(false);
  fireEvent.click(draft);
  const description = screen.getByLabelText<HTMLTextAreaElement>("Tekst do dopisania w rejestrze");
  await waitFor(() => expect(description.value).toBe("Kompozytor."));
  expect(name.value).toBe(proposed ?? "");
  expect(save.disabled).toBe(!proposed);
  expect(axios.post).toHaveBeenCalledWith("/website_entities/11/research_description",
    { kind: "person", mention: "Czajkowskiego", person_id: null, name: "", source: "Materiał." }, expect.anything());
  if (proposed) {
    fireEvent.click(save);
    await waitFor(() => expect(axios.put).toHaveBeenCalledWith("/website_entities/11/research_description",
      { kind: "person", mention: "Czajkowskiego", person_id: null, name: proposed, description: "Kompozytor." }, expect.anything()));
    await waitFor(() => expect(name.disabled).toBe(false));
  } else {
    expect(screen.getByText("Nie znaleziono imienia i nazwiska. Wpisz je przed zapisaniem.")).toBeTruthy();
    fireEvent.click(save);
    expect(axios.put).not.toHaveBeenCalled();
  }
  fireEvent.change(name, { target: { value: "Jan Czajkowski" } });
  expect(description.value).toBe("");
});

it("keeps a manually entered name when the draft response proposes another", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: { description: "Opis.", name: "Piotr Czajkowski" } });
  render(<EntityResearchDialog item={{ id: 11, text: "Czajkowskiego", count: 1 }} kind="person"
    docId={42} apiUrl="" headers={{}} onClose={vi.fn()} onSaved={vi.fn()} />);
  const name = screen.getByLabelText<HTMLInputElement>("Imię i nazwisko osoby");
  fireEvent.change(name, { target: { value: "Jan Czajkowski" } });
  fireEvent.change(screen.getByLabelText("Tekst z Google lub innego źródła"), { target: { value: "Materiał." } });
  fireEvent.click(screen.getByRole("button", { name: "Przygotuj opis z LLM" }));
  await waitFor(() => expect(screen.getByLabelText<HTMLTextAreaElement>("Tekst do dopisania w rejestrze").value).toBe("Opis."));
  expect(name.value).toBe("Jan Czajkowski");
});

it("keeps country history with hidden country chips and refreshes after detection", async () => {
  vi.mocked(axios.get).mockImplementation(async url => ({ data: url.includes("country_detections")
    ? { detections: [] } : url.endsWith("enrichment_job") ? { job: null }
    : { entities: { persName: [], orgName: [], geogName: [], placeName: [] } } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { countries: [], added: [], detection_id: 99 } });
  render(<MemoryRouter><EntitiesPanel docId={10753} hideCountriesRow /></MemoryRouter>);
  const historyCalls = () => vi.mocked(axios.get).mock.calls.filter(([url]) => url.includes("country_detections"));
  expect(historyCalls()).toHaveLength(0);
  fireEvent.click(screen.getByText("Dlaczego te państwa? (historia wykrywania)"));
  await screen.findByText("Brak zapisanej historii wykrywania państw dla tego dokumentu.");
  expect(historyCalls()).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Wykryj państwa" }));
  await waitFor(() => expect(historyCalls()).toHaveLength(2));
});

it("shows the full proposal and confirms it without edit mode", async () => {
  const proposed = { id: 7, text: "Huty", count: 4, verified: false, place_verification_status: "needs_review",
    proposed_geocode_id: 17, proposed_display_name: "Huti, obwód lwowski, Ukraina", proposed_lat: 49, proposed_lon: 24 };
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [], orgName: [], geogName: [proposed], placeName: [] } } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  expect(await screen.findByText(/Wymaga potwierdzenia/)).toBeTruthy();
  expect(screen.getByText("Propozycja lokalizacji: Huti, obwód lwowski, Ukraina")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź tę lokalizację" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/7/confirm_place",
    { selected_geocode_id: 17 }, { headers: expect.any(Object) }));
  await waitFor(() => expect(vi.mocked(axios.get).mock.calls.filter(([url]) => !url.endsWith("/llm_mode"))).toHaveLength(3));
});

it("rejects a location proposal without editing the name", async () => {
  const proposed = { id: 7, text: "Huty", count: 4, verified: false, place_verification_status: "needs_review",
    proposed_geocode_id: 17, proposed_display_name: "Huti, obwód lwowski, Ukraina", proposed_lat: 49, proposed_lon: 24 };
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [], orgName: [], geogName: [proposed], placeName: [] } } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Odrzuć propozycję" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/7/reject_place",
    {}, { headers: expect.any(Object) }));
  expect(await screen.findByText(/Propozycja lokalizacji dla „Huty” odrzucona/)).toBeTruthy();
});

it("changes a place into an organization from the menu", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", organization_name: "Huti" } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await openMenu();
  clickRetype("Organizacja");
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/7/to_organization",
    {}, { headers: expect.any(Object) }));
  expect(await screen.findByText(/zmienione na organizację: Huti/)).toBeTruthy();
});

it("renames a place without edit mode and refetches entities", async () => {
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await openMenu();
  expect(screen.getAllByRole("menuitem")).toHaveLength(14);
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  const input = screen.getByRole("textbox", { name: "Popraw nazwę miejsca" });
  expect((input as HTMLInputElement).value).toBe(place.text);
  fireEvent.change(input, { target: { value: " Jemen Północny " } });
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));
  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("/website_entities/7",
    { text: "Jemen Północny" }, { headers: expect.objectContaining({ "Content-Type": "application/json" }) }));
  expect(await screen.findByText("Nazwa miejsca została poprawiona — geokoder nie potwierdził.")).toBeTruthy();
  expect(vi.mocked(axios.get).mock.calls.filter(([url]) => !url.endsWith("/llm_mode"))).toHaveLength(3);
});

it("draws chapter-scoped groups through the panel's own menus in chapter mode", async () => {
  render(<MemoryRouter><EntitiesPanel docId={10753} chapterRenderer={(renderGroups) => (
    <div data-testid="chapter">{renderGroups({ placeName: [{ id: 8, text: "Aden", count: 1 }] })}</div>
  )} /></MemoryRouter>);
  const chapter = await screen.findByTestId("chapter");
  await act(async () => {});
  expect(within(chapter).getByRole("button", { name: "Aden" })).toBeTruthy();
  // The document-level groups are replaced, so the other place of the document is not drawn.
  expect(screen.queryByRole("button", { name: place.text })).toBeNull();
  fireEvent.click(within(chapter).getByRole("button", { name: "Aden" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  expect((screen.getByRole("textbox", { name: "Popraw nazwę miejsca" }) as HTMLInputElement).value).toBe("Aden");
});

it.each([false, true])("offers merge after rename (conflict: %s)", async (conflict) => {
  const target = { id: 8, text: "Aden", entity_type: "placeName" };
  if (conflict) {
    vi.mocked(axios.patch).mockRejectedValue({ response: { status: 409, data: { conflict_entity: target } } });
  } else {
    vi.mocked(axios.patch).mockResolvedValue({ data: { geocoded: true, same_place_entity: target } });
  }
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  // "Adenn" is not in the document's list, so only the server (409 / same geocode) knows it is Aden.
  fireEvent.change(screen.getByRole("textbox", { name: "Popraw nazwę miejsca" }), { target: { value: "Adenn" } });
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));
  expect(await screen.findByText(conflict
    ? "Miejsce „Aden” już istnieje — połączyć?" : "To samo miejsce co „Aden” — połączyć?")).toBeTruthy();
  if (!conflict) expect(screen.getByText(/miejsce potwierdzone przez geokoder/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Połącz" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/10753/places/merge",
    { source_entity_id: 7, target_entity_id: 8 }, { headers: expect.any(Object) }));
  expect(await screen.findByText("Miejsca zostały połączone.")).toBeTruthy();
  expect(vi.mocked(axios.get).mock.calls.filter(([url]) => !url.endsWith("/llm_mode"))).toHaveLength(conflict ? 3 : 4);
  expect(screen.queryByRole("button", { name: "Połącz" })).toBeNull();
});

it("turns the rename into a merge when the typed name is another place of the document", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  expect(screen.getByRole("checkbox")).toBeTruthy();
  fireEvent.change(screen.getByRole("textbox", { name: "Popraw nazwę miejsca" }), { target: { value: " aden " } });
  expect(screen.getByText(/To samo miejsce co „Aden”/)).toBeTruthy();
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.queryByRole("button", { name: "Zatwierdź" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Połącz z „Aden”" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/10753/places/merge",
    { source_entity_id: 7, target_entity_id: 8 }, { headers: expect.any(Object) }));
  expect(axios.patch).not.toHaveBeenCalled();
  expect(await screen.findByText("Miejsca zostały połączone.")).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Popraw nazwę miejsca" })).toBeNull();
});

it("shows a backend conflict and keeps the form open", async () => {
  vi.mocked(axios.patch).mockRejectedValue({ response: { status: 409, data: { message: "Wybierz „Połącz z innym miejscem”." } } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));
  expect(await screen.findByText("Wybierz „Połącz z innym miejscem”.")).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "Popraw nazwę miejsca" })).toBeTruthy();
});

it("reloads the list and closes the form when the renamed entity no longer exists", async () => {
  vi.mocked(axios.patch).mockRejectedValue({ response: { status: 404, data: { message: "Nie znaleziono encji." } } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));
  expect(await screen.findByText(/Ta encja już nie istnieje/)).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Popraw nazwę miejsca" })).toBeNull();
  expect(vi.mocked(axios.get).mock.calls.filter(([url]) => !url.endsWith("/llm_mode"))).toHaveLength(3);
});

it.each(["× Usuń encję", "🚫 Usuń i nie wykrywaj więcej", "Połącz z innym miejscem"])(
  "opens the existing %s flow without edit mode", async (action) => {
    render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
    await openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: action }));
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.getByRole("button", { name: "Edytuj" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "✕ anuluj" })).toBeTruthy();
    if (action !== "Połącz z innym miejscem") expect(screen.getByRole("combobox")).toBeTruthy();
  },
);

it("closes on outside pointerdown and Escape, and clears rename on document change", async () => {
  const view = render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await openMenu();
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole("menu")).toBeNull();
  await openMenu();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("menu")).toBeNull();
  await openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  view.rerender(<MemoryRouter><EntitiesPanel docId={10754} /></MemoryRouter>);
  expect(screen.queryByRole("textbox", { name: "Popraw nazwę miejsca" })).toBeNull();
});

it("refetches and clears open forms when refreshKey changes for the same document", async () => {
  const view = render(<MemoryRouter><EntitiesPanel docId={10753} refreshKey={0} /></MemoryRouter>);
  await openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  expect(screen.getByRole("textbox", { name: "Popraw nazwę miejsca" })).toBeTruthy();
  const callsBefore = vi.mocked(axios.get).mock.calls.length;
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null }
    : { entities: { persName: [], orgName: [], geogName: [], placeName: [] } } }));
  view.rerender(<MemoryRouter><EntitiesPanel docId={10753} refreshKey={1} /></MemoryRouter>);
  await waitFor(() => expect(vi.mocked(axios.get).mock.calls.length).toBe(callsBefore + 2));
  expect(screen.queryByRole("textbox", { name: "Popraw nazwę miejsca" })).toBeNull();
  expect(screen.queryByRole("button", { name: place.text })).toBeNull();
});

const emptyEntities = { persName: [], orgName: [], geogName: [], placeName: [] };

it("does not announce completion for a stale finished job it never saw running", async () => {
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: { id: "old", status: "done", progress: null } }
    : { entities: emptyEntities } }));
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await waitFor(() => expect(vi.mocked(axios.get).mock.calls.filter(([url]) => !url.endsWith("/llm_mode"))).toHaveLength(2));
  await act(async () => {});
  expect(screen.queryByText(/Pełna weryfikacja encji zakończona/)).toBeNull();
});

it("announces completion after watching a job go from running to done", async () => {
  let jobCalls = 0;
  vi.mocked(axios.get).mockImplementation(async (url) => {
    if (!url.endsWith("enrichment_job")) return { data: { entities: emptyEntities } };
    jobCalls += 1;
    return { data: { job: { id: "j", status: jobCalls === 1 ? "running" : "done", progress: null } } };
  });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  expect(await screen.findByText("Pełna weryfikacja encji zakończona.", {}, { timeout: 6000 })).toBeTruthy();
}, 10000);

it("puts the result message in a live region right under the action buttons, not at the bottom", async () => {
  let jobCalls = 0;
  vi.mocked(axios.get).mockImplementation(async (url) => {
    if (!url.endsWith("enrichment_job")) return { data: { entities: emptyEntities } };
    jobCalls += 1;
    return { data: { job: { id: "j", status: jobCalls === 1 ? "running" : "done", progress: null } } };
  });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  // The polite region is mounted before any text arrives, otherwise screen readers often skip the announcement.
  const region = screen.getByRole("status");
  expect(region.textContent).toBe("");
  await waitFor(() => expect(region.textContent).toBe("Pełna weryfikacja encji zakończona."), { timeout: 6000 });
  const detect = screen.getByRole("button", { name: "Wykryj osoby, miejsca i obiekty" });
  expect(detect.compareDocumentPosition(region) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // ...and it is the first thing after the button row, so nothing but the action row separates them.
  expect(region.previousElementSibling).toBe(detect.parentElement);
}, 10000);

it("shows read-only place tags under Miejsca only when the document has them", async () => {
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null }
    : { entities: { persName: [], orgName: [], geogName: [place], placeName: [] },
      place_tags: ["miejsce-aden", "miejsce-rijad"] } }));
  const view = render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  expect(await screen.findByText("Tagi miejsc: miejsce-aden, miejsce-rijad")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Czym są tagi miejsc" }));
  expect(screen.getByRole("note").textContent).toContain("nie ma osobnego filtra po tagach");
  view.unmount();

  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null }
    : { entities: { persName: [], orgName: [], geogName: [place], placeName: [] } } }));
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await screen.findByRole("button", { name: place.text });
  expect(screen.queryByText(/Tagi miejsc:/)).toBeNull();
});

// ── Cited sources / organizations: rename + source details ─────────────────────────
const citedOrg = {
  id: 11, text: "telegrapha", count: 1, organization_id: 842, information_source_id: 200,
  information_source_name: "telegrapha", information_source_type: "organization",
  information_source_domain: null, information_source_description: null, organization_description: null,
};
const mockOrgEntities = (org: Record<string, unknown> = citedOrg) => {
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null }
    : { entities: { persName: [], orgName: [org], geogName: [], placeName: [] } } }));
};
const renderInRouter = (ui: React.ReactElement) => render(<MemoryRouter>{ui}</MemoryRouter>);
const openOrgMenu = async (name = "telegrapha") => {
  await screen.findByRole("button", { name });
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name }));
};

it("offers the organization menu on a cited source, including a link to the sources registry", async () => {
  mockOrgEntities();
  renderInRouter(<EntitiesPanel docId={10753} onDebugData={vi.fn()} />);
  await openOrgMenu();

  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
    "Kopiuj nazwę", "Szukaj w Google", "Otwórz w rejestrze źródeł", "Popraw nazwę", "Dane źródła (typ, strona, opis)",
    "Połącz z inną organizacją", "Dodaj stronę Wikipedii", "Podziel na kilka organizacji…", "To błąd transkrypcji…", "Zmień na… ▸",
    "× Usuń encję", "🚫 Usuń i nie wykrywaj więcej", "Dane do debug",
  ]);
  expect(screen.getByRole("menuitem", { name: "Otwórz w rejestrze źródeł" }).getAttribute("href"))
    .toBe("/information-sources?id=200");
});

it("renames an organization globally and reports the merged source", async () => {
  mockOrgEntities();
  vi.mocked(axios.patch).mockResolvedValue({ data: {
    canonical_name: "The Telegraph",
    rename: { old_name: "telegrapha", source: { action: "merged", source_id: 75 } },
  } });
  renderInRouter(<EntitiesPanel docId={10753} />);
  await openOrgMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  const input = screen.getByRole("textbox", { name: /Popraw nazwę organizacji/ });
  expect((input as HTMLInputElement).value).toBe("telegrapha");
  fireEvent.change(input, { target: { value: " The Telegraph " } });
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));

  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("/organizations/842",
    { canonical_name: "The Telegraph" }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/Nazwa organizacji poprawiona: „telegrapha” → „The Telegraph”\. Źródło scalono/))
    .toBeTruthy();
  expect(axios.patch).not.toHaveBeenCalledWith(expect.stringContaining("/website_entities/"), expect.anything(), expect.anything());
  expect(vi.mocked(axios.get).mock.calls.filter(([url]) => !url.endsWith("/llm_mode"))).toHaveLength(3);
});

it("shows the backend conflict when the corrected organization name is taken", async () => {
  mockOrgEntities();
  vi.mocked(axios.patch).mockRejectedValue({ response: { status: 409, data: { message: "Nazwa zajęta." } } });
  renderInRouter(<EntitiesPanel docId={10753} />);
  await openOrgMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));

  expect(await screen.findByText("Nazwa zajęta. Użyj „Połącz z inną organizacją”.")).toBeTruthy();
});

const mergePreviewPayload = {
  status: "success",
  source: {
    id: 842, canonical_name: "telegrapha", organization_type: null, description: null, aliases: [],
    identifiers: [{ country_code: "PL", identifier_type: "krs", value: "0000000001" }],
    document_count: 3,
    information_source: { id: 200, canonical_name: "telegrapha", source_type: "organization", domain: null,
      description: null, document_count: 3 },
  },
  target: {
    id: 281, canonical_name: "Zjednoczone Emiraty Arabskie", organization_type: "country", description: "Państwo w Azji",
    aliases: ["ZEA"], document_count: 12,
    information_source: { id: 75, canonical_name: "Zjednoczone Emiraty Arabskie", source_type: "country",
      domain: "government.ae", description: null, document_count: 9 },
  },
  effects: {
    alias_added: "telegrapha", aliases_moved: [], documents_moved: 2, documents_in_both: 1, entities_renamed: 3,
    source_action: "merge_sources", source_fields_dropped: ["source_type"],
  },
};
const mockOrgEntitiesWithPreview = () => {
  vi.mocked(axios.get).mockImplementation(async (url) => {
    if (url.endsWith("enrichment_job")) return { data: { job: null } };
    if (url.endsWith("/merge_preview")) return { data: mergePreviewPayload };
    if (url.endsWith("/organizations")) {
      return { data: { entries: [{ id: 281, canonical_name: "Zjednoczone Emiraty Arabskie", aliases: ["ZEA"], document_count: 12 }] } };
    }
    return { data: { entities: { persName: [], orgName: [citedOrg], geogName: [], placeName: [] } } };
  });
};

it("turns a taken organization name into a merge with a side-by-side preview and a Połącz button", async () => {
  mockOrgEntitiesWithPreview();
  vi.mocked(axios.patch).mockRejectedValue({ response: { status: 409, data: {
    message: "alias 'Zjednoczone Emiraty Arabskie' already belongs to organization 281", existing_organization_id: 281,
  } } });
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
  renderInRouter(<EntitiesPanel docId={10753} />);
  await openOrgMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  fireEvent.change(screen.getByRole("textbox", { name: /Popraw nazwę organizacji/ }),
    { target: { value: "Zjednoczone Emiraty Arabskie" } });
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));

  expect(await screen.findByText("Łączona (zniknie)")).toBeTruthy();
  expect(axios.get).toHaveBeenCalledWith("/organizations/842/merge_preview",
    { params: { target_id: 281 }, headers: expect.any(Object) });
  expect(screen.getByText("Państwo w Azji")).toBeTruthy();
  expect(screen.getByText("PL KRS: 0000000001")).toBeTruthy();
  expect(screen.getByText(/Numery rejestrowe przejdą/)).toBeTruthy();
  expect(screen.getByText(/2 dok\. zostanie powiązanych/)).toBeTruthy();
  expect(screen.getByText(/1 dok\. ma obie organizacje/)).toBeTruthy();
  expect(screen.getByText(/3 encji w dokumentach zmieni nazwę/)).toBeTruthy();
  expect(screen.getByText(/Utracone dane źródła \(cel ma własne\): typ/)).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: /Popraw nazwę organizacji/ })).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Połącz" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/10753/organizations/merge",
    { source_entity_id: 11, target_organization_id: 281, make_global_alias: true }, { headers: expect.any(Object) }));
  expect(await screen.findByText("Połączono organizacje: „telegrapha” → „Zjednoczone Emiraty Arabskie”.")).toBeTruthy();
  expect(screen.queryByText("Łączona (zniknie)")).toBeNull();
});

it("shows the comparison before a registry merge and does nothing on Anuluj", async () => {
  mockOrgEntitiesWithPreview();
  renderInRouter(<EntitiesPanel docId={10753} />);
  await openOrgMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Połącz z inną organizacją" }));
  fireEvent.change(screen.getByPlaceholderText("Nazwa organizacji…"), { target: { value: "Emirat" } });
  await screen.findByText("ZEA", { exact: false });
  fireEvent.click(screen.getAllByRole("button", { name: "wybierz" })[0]);

  expect(await screen.findByText("Łączona (zniknie)")).toBeTruthy();
  expect(axios.post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Anuluj" }));
  expect(screen.queryByText("Łączona (zniknie)")).toBeNull();
  expect(axios.post).not.toHaveBeenCalled();
});

it("reports a failed preview instead of merging blind", async () => {
  vi.mocked(axios.get).mockImplementation(async (url) => {
    if (url.endsWith("enrichment_job")) return { data: { job: null } };
    if (url.endsWith("/merge_preview")) throw { response: { status: 404, data: { message: "Organization not found" } } };
    return { data: { entities: { persName: [], orgName: [citedOrg], geogName: [], placeName: [] } } };
  });
  vi.mocked(axios.patch).mockRejectedValue({ response: { status: 409, data: { existing_organization_id: 281 } } });
  renderInRouter(<EntitiesPanel docId={10753} />);
  await openOrgMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));

  expect(await screen.findByText(/Organization not found/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Połącz" })).toBeNull();
  expect(axios.post).not.toHaveBeenCalled();
});

it("saves source type, website and description from 'Dane źródła'", async () => {
  mockOrgEntities({ ...citedOrg, organization_description: "stary opis" });
  renderInRouter(<EntitiesPanel docId={10753} />);
  await openOrgMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Dane źródła (typ, strona, opis)" }));

  expect((screen.getByLabelText(/Typ źródła/) as HTMLInputElement).value).toBe("organization");
  expect((screen.getByLabelText(/Opis \(np\./) as HTMLTextAreaElement).value).toBe("stary opis");
  fireEvent.change(screen.getByLabelText(/Typ źródła/), { target: { value: " newspaper " } });
  fireEvent.change(screen.getByLabelText(/Strona/), { target: { value: "https://www.telegraph.co.uk/" } });
  fireEvent.change(screen.getByLabelText(/Opis \(np\./), { target: { value: "Brytyjski dziennik, 1855" } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));

  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("/information_sources/200", {
    source_type: "newspaper", domain: "https://www.telegraph.co.uk/", description: "Brytyjski dziennik, 1855",
  }, { headers: expect.any(Object) }));
  expect(await screen.findByText("Dane źródła zapisane.")).toBeTruthy();
});

it("shows the backend validation message for bad source details and keeps the form", async () => {
  mockOrgEntities();
  vi.mocked(axios.patch).mockRejectedValue({ response: { status: 400, data: { message: "domain must be a host name" } } });
  renderInRouter(<EntitiesPanel docId={10753} />);
  await openOrgMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Dane źródła (typ, strona, opis)" }));
  fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));

  expect(await screen.findByText("domain must be a host name")).toBeTruthy();
  expect(screen.getByLabelText(/Strona/)).toBeTruthy();
});

it("uses type, website and description as the cited source tooltip", async () => {
  mockOrgEntities({
    ...citedOrg, text: "The Telegraph", information_source_type: "newspaper",
    information_source_domain: "telegraph.co.uk", information_source_description: "Brytyjski dziennik, 1855",
  });
  renderInRouter(<EntitiesPanel docId={10753} />);
  const chip = (await screen.findByRole("button", { name: "The Telegraph" })).parentElement as HTMLElement;

  expect(chip.getAttribute("title")).toBe("newspaper · telegraph.co.uk · Brytyjski dziennik, 1855");
});

it("an organization that is not a source gets 'Opis organizacji' and the registry link", async () => {
  mockOrgEntities({ id: 12, text: "ONZ", count: 3, organization_id: 5, organization_description: null });
  renderInRouter(<EntitiesPanel docId={10753} onDebugData={vi.fn()} />);
  await openOrgMenu("ONZ");

  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
    "Kopiuj nazwę", "Szukaj w Google", "Otwórz w rejestrze organizacji", "Popraw nazwę", "Opis organizacji", "Kraj siedziby…",
    "Połącz z inną organizacją", "Dodaj stronę Wikipedii", "Podziel na kilka organizacji…", "To błąd transkrypcji…", "Zmień na… ▸",
    "× Usuń encję", "🚫 Usuń i nie wykrywaj więcej", "Dane do debug",
  ]);
  fireEvent.click(screen.getByRole("menuitem", { name: "Opis organizacji" }));
  expect(screen.getByText(/Krótki opis dla:/)).toBeTruthy();
});

describe("Wikipedia article of an organization (stored in its links list)", () => {
  const nato = {
    id: 12, text: "NATO", count: 3, organization_id: 5,
    organization_links: [{ url: "https://www.nato.int", label: "Strona" }],
  };
  const openWikiForm = async (org: Record<string, unknown>) => {
    mockOrgEntities(org);
    vi.mocked(axios.patch).mockResolvedValue({ data: { status: "success" } });
    renderInRouter(<EntitiesPanel docId={10753} />);
    await openOrgMenu("NATO");
  };

  it("adds the article and keeps the other links of the organization", async () => {
    await openWikiForm(nato);
    fireEvent.click(screen.getByRole("menuitem", { name: "Dodaj stronę Wikipedii" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: " https://pl.wikipedia.org/wiki/NATO " } });
    fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));

    await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("/organizations/5",
      { links: [{ url: "https://pl.wikipedia.org/wiki/NATO", label: "Wikipedia" },
        { url: "https://www.nato.int", label: "Strona" }] }, { headers: expect.any(Object) }));
    expect(await screen.findByText(/Zapisano artykuł Wikipedii/)).toBeTruthy();
    expect(axios.put).not.toHaveBeenCalled();
  });

  it("replaces only the Wikipedia entry and removes it on an empty address", async () => {
    const withWiki = { ...nato, wikipedia_url: "https://pl.wikipedia.org/wiki/NATO",
      organization_links: [{ url: "https://pl.wikipedia.org/wiki/NATO", label: "Wikipedia" }, ...nato.organization_links] };
    await openWikiForm(withWiki);
    expect(await screen.findByRole("link", { name: "Wikipedia: NATO" })).toBeTruthy();
    fireEvent.click(screen.getByRole("menuitem", { name: "Zmień stronę Wikipedii" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));

    await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("/organizations/5",
      { links: [{ url: "https://www.nato.int", label: "Strona" }] }, { headers: expect.any(Object) }));
    expect(await screen.findByText(/Usunięto link Wikipedii/)).toBeTruthy();
  });

  it("refuses an address that is not a Wikipedia article without calling the API", async () => {
    await openWikiForm(nato);
    fireEvent.click(screen.getByRole("menuitem", { name: "Dodaj stronę Wikipedii" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "https://wikipedia.org.evil.example/wiki/NATO" } });
    fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));

    expect(await screen.findByText(/musi być artykułem Wikipedii/)).toBeTruthy();
    expect(axios.patch).not.toHaveBeenCalled();
  });
});

it("changes a mis-tagged organization into a place with an editable name", async () => {
  mockOrgEntities({ id: 16615, text: "Tela Avivwu", count: 1, organization_id: 1140 });
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", place_name: "Tel Awiw" } });
  renderInRouter(<EntitiesPanel docId={10872} />);
  await openOrgMenu("Tela Avivwu");
  clickRetype("Miejsce");
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "Tel Awiw" } });
  fireEvent.click(screen.getByRole("button", { name: "Zmień na miejsce" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/16615/to_place",
    { text: "Tel Awiw" }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/zmienione na miejsce: Tel Awiw/)).toBeTruthy();
});

const renderManualChips = (props: Record<string, unknown> = {}) => {
  mockOrgEntities();
  renderInRouter(<EntitiesPanel docId={11143} onDebugData={vi.fn()} {...props} chapterRenderer={(renderGroups) => <>{renderGroups({
    productName: [{ id: 78, text: "Starlink", count: 3 }],
    eventName: [{ id: 77, text: "Szczyt NATO", count: 1, description: null }],
  })}</>} />);
};

it("gives product chips the shared dropdown menu with retype, merge, highlight and delete", async () => {
  const onMergeProducts = vi.fn();
  const onShowInText = vi.fn();
  renderManualChips({ onMergeProducts, onShowInText });
  await openOrgMenu("Starlink");
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
    "Kopiuj nazwę", "Szukaj w Google", "🔎 Podświetl w tekście", "Otwórz stronę produktu", "Scal z innymi zapisami…", "Zmień na… ▸", "× Usuń encję", "Dane do debug",
  ]);
  fireEvent.click(screen.getByRole("menuitem", { name: "Scal z innymi zapisami…" }));
  expect(onMergeProducts).toHaveBeenCalledWith(expect.objectContaining({ id: 78 }));
  await openOrgMenu("Starlink");
  fireEvent.click(screen.getByRole("menuitem", { name: "🔎 Podświetl w tekście" }));
  expect(onShowInText).toHaveBeenCalledWith(expect.objectContaining({ id: 78 }), "product");
});

it("shows retype targets in order without the product's own type", async () => {
  renderManualChips();
  await openOrgMenu("Starlink");
  const parent = screen.getByRole("menuitem", { name: /^Zmień na…/ });
  const topLevel = screen.getAllByRole("menuitem");
  expect(parent.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(parent);
  expect(parent.getAttribute("aria-expanded")).toBe("true");
  expect(screen.getAllByRole("menuitem").filter((item) => !topLevel.includes(item))
    .map((item) => item.textContent)).toEqual(["Osoba", "Organizacja", "Miejsce", "Wydarzenie", "Pojęcie"]);
  expect(screen.queryByRole("menuitem", { name: "Produkt / system" })).toBeNull();
});

it("turns a product back into a place from its menu", async () => {
  renderManualChips();
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  await openOrgMenu("Starlink");
  clickRetype("Miejsce");
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/78/from_product",
    { entity_type: "placeName" }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/zmienione na miejsce/)).toBeTruthy();
});

it("gives event chips the shared menu: description, retype to product, delete", async () => {
  const onDescribeEvent = vi.fn();
  renderManualChips({ onDescribeEvent });
  await openOrgMenu("Szczyt NATO");
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
    "Kopiuj nazwę", "Szukaj w Google", "Dodaj opis wydarzenia…", "Zmień na… ▸", "× Usuń encję", "Dane do debug",
  ]);
  fireEvent.click(screen.getByRole("menuitem", { name: "Dodaj opis wydarzenia…" }));
  expect(onDescribeEvent).toHaveBeenCalledWith(expect.objectContaining({ id: 77 }));
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  await openOrgMenu("Szczyt NATO");
  clickRetype("Produkt / system");
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/77/from_product",
    { entity_type: "productName" }, { headers: expect.any(Object) }));
});

it("offers promotion of an event name to the registry only when the page can open the dialog", async () => {
  const onLinkEvent = vi.fn();
  renderManualChips({ onLinkEvent });
  await openOrgMenu("Szczyt NATO");
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
    "Kopiuj nazwę", "Szukaj w Google", "Dodaj do rejestru wydarzeń…", "Zmień na… ▸", "× Usuń encję", "Dane do debug",
  ]);
  fireEvent.click(screen.getByRole("menuitem", { name: "Dodaj do rejestru wydarzeń…" }));
  expect(onLinkEvent).toHaveBeenCalledWith(expect.objectContaining({ id: 77, text: "Szczyt NATO" }));
});

const renderLinkedEvent = (props: Record<string, unknown> = {}) => {
  mockOrgEntities();
  renderInRouter(<EntitiesPanel docId={11237} onDebugData={vi.fn()} {...props} chapterRenderer={(renderGroups) => <>{renderGroups({
    eventName: [{ id: 77, text: "Konwencja Demokratów", count: 1, description: null,
      registry_event: { id: 68, title: "Krajowa Konwencja Demokratów 2024 (Chicago)", status: "confirmed",
        surface: "Konwencja Demokratów" } }],
  })}</>} />);
};

it("marks an event name that is linked to a registry event and offers open / change / unlink", async () => {
  const onLinkEvent = vi.fn();
  renderLinkedEvent({ onLinkEvent });
  expect(screen.getByTitle("W rejestrze wydarzeń: #68 Krajowa Konwencja Demokratów 2024 (Chicago)")).toBeTruthy();
  await openOrgMenu("Konwencja Demokratów");
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
    "Kopiuj nazwę", "Szukaj w Google", "🔗 W rejestrze: #68 Krajowa Konwencja Demokratów 2024 (Chicago)", "Zmień powiązanie z rejestrem…",
    "Odłącz od wydarzenia z rejestru", "Zmień na… ▸", "× Usuń encję", "Dane do debug",
  ]);
  const open = screen.getByRole("menuitem", { name: /W rejestrze: #68/ });
  expect(open.getAttribute("href")).toBe("/world-events?id=68");
  fireEvent.click(screen.getByRole("menuitem", { name: "Zmień powiązanie z rejestrem…" }));
  expect(onLinkEvent).toHaveBeenCalledWith(expect.objectContaining({ id: 77 }));
});

it("unlinks an event name from the registry for this document only", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  renderLinkedEvent();
  await openOrgMenu("Konwencja Demokratów");
  fireEvent.click(screen.getByRole("menuitem", { name: "Odłącz od wydarzenia z rejestru" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/world_events/mentions/unlink",
    { name: "Konwencja Demokratów", event_id: 68, document_id: 11237 }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/odłączone od wydarzenia #68/)).toBeTruthy();
});

const renderConcept = (props: Record<string, unknown> = {}, linked = false) => {
  mockOrgEntities();
  renderInRouter(<EntitiesPanel docId={11239} onDebugData={vi.fn()} {...props} chapterRenderer={(renderGroups) => <>{renderGroups({
    conceptName: [{ id: 90, text: "Ciemne oświecenie", count: 4,
      ...(linked ? { registry_concept: { id: 5, name: "Ciemne oświecenie", surface: "Ciemne oświecenie" } } : {}) }],
  })}</>} />);
};

it("gives concept chips a menu: registry promotion, retype to the other manual kinds, delete", async () => {
  const onLinkConcept = vi.fn();
  const onShowInText = vi.fn();
  renderConcept({ onLinkConcept, onShowInText });
  expect(screen.getByText(/Pojęcia i ideologie/)).toBeTruthy();
  await openOrgMenu("Ciemne oświecenie");
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
    "Kopiuj nazwę", "Szukaj w Google", "🔎 Podświetl w tekście", "Dodaj do rejestru pojęć…", "Popraw nazwę", "Zmień na… ▸", "× Usuń encję", "Dane do debug",
  ]);
  fireEvent.click(screen.getByRole("menuitem", { name: "Dodaj do rejestru pojęć…" }));
  expect(onLinkConcept).toHaveBeenCalledWith(expect.objectContaining({ id: 90, text: "Ciemne oświecenie" }));
  await openOrgMenu("Ciemne oświecenie");
  fireEvent.click(screen.getByRole("menuitem", { name: "🔎 Podświetl w tekście" }));
  expect(onShowInText).toHaveBeenCalledWith(expect.objectContaining({ id: 90 }), "concept");
});

it("marks a concept linked to the registry and offers open / change / unlink", async () => {
  const onLinkConcept = vi.fn();
  renderConcept({ onLinkConcept }, true);
  expect(screen.getByTitle("W rejestrze pojęć: #5 Ciemne oświecenie")).toBeTruthy();
  await openOrgMenu("Ciemne oświecenie");
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
    "Kopiuj nazwę", "Szukaj w Google", "🔗 W rejestrze: #5 Ciemne oświecenie", "Zmień powiązanie z rejestrem…",
    "Odłącz od pojęcia z rejestru", "Popraw nazwę", "Zmień na… ▸", "× Usuń encję", "Dane do debug",
  ]);
  expect(screen.getByRole("menuitem", { name: /W rejestrze: #5/ }).getAttribute("href")).toBe("/concepts?id=5");
});

it("renames a concept in this document and refreshes entities", async () => {
  vi.mocked(axios.patch).mockResolvedValue({ data: { status: "success" } });
  renderConcept();
  await openOrgMenu("Ciemne oświecenie");
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  const input = screen.getByRole("textbox", { name: "Popraw nazwę pojęcia" });
  expect((input as HTMLInputElement).value).toBe("Ciemne oświecenie");
  const reads = vi.mocked(axios.get).mock.calls.length;
  fireEvent.change(input, { target: { value: "Ciemne Oświecenie" } });
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));
  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("/website_entities/90/name",
    { text: "Ciemne Oświecenie" }, { headers: expect.any(Object) }));
  expect(await screen.findByText("Nazwa pojęcia została poprawiona.")).toBeTruthy();
  expect(vi.mocked(axios.get).mock.calls.length).toBeGreaterThan(reads);
  expect(screen.queryByRole("textbox", { name: "Popraw nazwę pojęcia" })).toBeNull();
});

it("shows the backend conflict message when renaming a concept", async () => {
  vi.mocked(axios.patch).mockRejectedValue({ response: { status: 409,
    data: { message: "Takie pojęcie już istnieje w tym dokumencie." } } });
  renderConcept();
  await openOrgMenu("Ciemne oświecenie");
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Popraw nazwę pojęcia" }), { target: { value: "Inne" } });
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));
  expect(await screen.findByText(
    "Nie udało się poprawić nazwy pojęcia: Takie pojęcie już istnieje w tym dokumencie."
  )).toBeTruthy();
});

it("unlinks a concept name from the registry for this document only", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  renderConcept({}, true);
  await openOrgMenu("Ciemne oświecenie");
  fireEvent.click(screen.getByRole("menuitem", { name: "Odłącz od pojęcia z rejestru" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/concepts/mentions/unlink",
    { name: "Ciemne oświecenie", concept_id: 5, document_id: 11239 }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/odłączone od pojęcia #5/)).toBeTruthy();
});

it("changes a mis-tagged organization into a concept", async () => {
  mockOrgEntities({ id: 31, text: "Ciemne oświecenie", count: 2, organization_id: 8 });
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", product_name: "Ciemne oświecenie" } });
  renderInRouter(<EntitiesPanel docId={11239} />);
  await openOrgMenu("Ciemne oświecenie");
  clickRetype("Pojęcie");
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/31/to_product",
    { entity_type: "conceptName" }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/zmienione na pojęcie: Ciemne oświecenie/)).toBeTruthy();
});

it("changes an organization into a named event", async () => {
  mockOrgEntities({ id: 31, text: "Szczyt", count: 2, organization_id: 8 });
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", product_name: "Szczyt" } });
  renderInRouter(<EntitiesPanel docId={10872} />);
  await openOrgMenu("Szczyt");
  clickRetype("Wydarzenie");
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/31/to_product",
    { entity_type: "eventName" }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/zmienione na wydarzenie: Szczyt/)).toBeTruthy();
});

it("changes an organization into a person and reports the registry match", async () => {
  mockOrgEntities({ id: 31, text: "Rawit Ruja", count: 2, organization_id: 8 });
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", linked: ["Rawit Ruja"] } });
  renderInRouter(<EntitiesPanel docId={10872} />);
  await openOrgMenu("Rawit Ruja");
  clickRetype("Osoba");
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/31/to_person", {},
    { headers: expect.any(Object) }));
  expect(await screen.findByText(/zmienione na osobę: Rawit Ruja/)).toBeTruthy();
});

it("changes a mis-tagged organization into a product / system", async () => {
  mockOrgEntities({ id: 41, text: "Starshield", count: 6, organization_id: 9 });
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", product_name: "Starshield" } });
  renderInRouter(<EntitiesPanel docId={11137} />);
  await openOrgMenu("Starshield");
  clickRetype("Produkt / system");
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/41/to_product", {},
    { headers: expect.any(Object) }));
  expect(await screen.findByText(/zmienione na produkt \/ system: Starshield/)).toBeTruthy();
});

it("offers 'Podświetl w tekście' in the person, organization and place menus when the host asks for it", async () => {
  const person = { id: 11, text: "Hegseth", count: 3 };
  const organization = { id: 12, text: "ONZ", count: 3, organization_id: 5 };
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [person], orgName: [organization], geogName: [place], placeName: [] } } }));
  const show = vi.fn();
  render(<MemoryRouter><EntitiesPanel docId={10872} onShowInText={show} /></MemoryRouter>);
  for (const [name, kind, item] of [["Hegseth", "persName", person], ["ONZ", "orgName", organization],
    [place.text, "place", place]] as const) {
    await screen.findByRole("button", { name });
    await act(async () => {});
    fireEvent.click(screen.getByRole("button", { name }));
    fireEvent.click(screen.getByRole("menuitem", { name: "🔎 Podświetl w tekście" }));
    expect(show).toHaveBeenLastCalledWith(expect.objectContaining({ id: item.id, text: item.text }), kind);
  }
});

it("does not add 'Podświetl w tekście' without a host callback", async () => {
  mockOrgEntities({ id: 12, text: "ONZ", count: 3, organization_id: 5 });
  renderInRouter(<EntitiesPanel docId={10753} />);
  await openOrgMenu("ONZ");
  expect(screen.queryByRole("menuitem", { name: /Podświetl/ })).toBeNull();
});

it("preserves reader highlight behavior when menuActions is absent", () => {
  const highlight = vi.fn();
  render(<EntityChips label="Miejsca" items={[place]} highlightMode onHighlight={highlight} />);
  fireEvent.click(screen.getByRole("button"));
  expect(highlight).toHaveBeenCalledWith(place);
  expect(screen.queryByRole("menu")).toBeNull();
});

it("submits rename with Enter without submitting the document form", async () => {
  const submitDocument = vi.fn((event) => event.preventDefault());
  render(<form onSubmit={submitDocument}><MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter></form>);
  await openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  fireEvent.keyDown(screen.getByRole("textbox", { name: "Popraw nazwę miejsca" }), { key: "Enter" });
  await waitFor(() => expect(axios.patch).toHaveBeenCalledTimes(1));
  expect(submitDocument).not.toHaveBeenCalled();
});

it("omits merge when there is no other place and keeps edit delete working", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: {
    job: null, entities: { persName: [], orgName: [], geogName: [place], placeName: [] },
  } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await openMenu();
  expect(screen.queryByRole("menuitem", { name: "Połącz z innym miejscem" })).toBeNull();
  fireEvent.click(screen.getByRole("menuitem", { name: "Popraw nazwę" }));
  fireEvent.click(screen.getByRole("button", { name: "Edytuj" }));
  expect(screen.queryByRole("textbox", { name: "Popraw nazwę miejsca" })).toBeNull();
  fireEvent.click(screen.getByTitle("Usuń encję (dla osoby usuwa też powiązanie z rejestrem)"));
  expect(screen.getByRole("combobox")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Zakończ edycję" }));
  expect(screen.queryByRole("combobox")).toBeNull();
});

// Copying is available only through existing chip action menus.
const clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, "clipboard");
const execCommandDescriptor = Object.getOwnPropertyDescriptor(document, "execCommand");
afterEach(() => {
  if (clipboardDescriptor) Object.defineProperty(navigator, "clipboard", clipboardDescriptor);
  else Reflect.deleteProperty(navigator, "clipboard");
  if (execCommandDescriptor) Object.defineProperty(document, "execCommand", execCommandDescriptor);
  else Reflect.deleteProperty(document, "execCommand");
});
const mockClipboard = (writeText = vi.fn().mockResolvedValue(undefined)) => {
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  return writeText;
};

it("shows a saved biography excerpt on the person chip", () => {
  const person = { text: "Anna Nowak", canonical_name: "Anna Nowak", person_id: 42, count: 1,
    person_description: null, person_long_description_excerpt: "Opis zapisany w rejestrze." };
  render(<EntityChips label="Osoby" items={[person]} />);
  expect(screen.getByTitle("Anna Nowak | Opis zapisany w rejestrze.")).toBeTruthy();
});

it.each([
  ["wikidata_matched", "Adam Kowalski"],
  ["manual_review", "Zdam Kowalski"],
])("uses the appropriate person label for %s without changing the action item", async (confidence, expectedLabel) => {
  const writeText = mockClipboard();
  const person = { text: "Zdam Kowalski", canonical_name: "Adam Kowalski", person_id: 42,
    count: 1, confidence, variants: ["Zdamem Kowalskim"], wikipedia_url: "https://pl.wikipedia.org/wiki/Adam_Kowalski" };
  const menuActions = vi.fn(() => []);
  render(<EntityChips label="Osoby" items={[person, { text: "Maria", count: 1 }]} menuActions={menuActions} />);
  expect(screen.getAllByRole("button").map(button => button.textContent)).toEqual(
    confidence === "manual_review" ? ["Maria", expectedLabel] : [expectedLabel, "Maria"]);
  expect(screen.getByRole("link", { name: `Wikipedia: ${expectedLabel}` }).getAttribute("href")).toBe(person.wikipedia_url);
  expect(menuActions).toHaveBeenCalledWith(person);
  fireEvent.click(screen.getByRole("button", { name: expectedLabel }));
  const menu = screen.getByRole("menu", { name: `Działania: ${expectedLabel}` });
  expect(within(menu).getByRole("menuitem", { name: "Szukaj w Google" }).getAttribute("href"))
    .toBe(`https://www.google.com/search?q=${encodeURIComponent(expectedLabel)}`);
  await act(async () => { fireEvent.click(within(menu).getByRole("menuitem", { name: "Kopiuj nazwę" })); });
  expect(writeText).toHaveBeenCalledExactlyOnceWith(expectedLabel);
});

it.each(["alias_matched", "manual_review"])("uses the appropriate person label in the mention menu for %s", async confidence => {
  const writeText = mockClipboard();
  const person = { id: 20, text: "Zdam Kowalski", canonical_name: "Adam Kowalski", person_id: 42, count: 1, confidence };
  const expectedLabel = confidence === "manual_review" ? person.text : person.canonical_name;
  const onDebugData = vi.fn();
  renderInRouter(<EntitiesPanel docId={42} onDebugData={onDebugData}
    mentionMenu={{ item: person, kind: "persName", x: 100, y: 100, storedText: { position: 0, wholeDocument: false } }} />);
  const menu = screen.getByRole("menu", { name: `Działania: ${expectedLabel}` });
  expect(within(menu).getByText(expectedLabel)).toBeTruthy();
  expect(within(menu).getByRole("menuitem", { name: "Szukaj w Google" }).getAttribute("href"))
    .toBe(`https://www.google.com/search?q=${encodeURIComponent(expectedLabel)}`);
  await act(async () => { fireEvent.click(within(menu).getByRole("menuitem", { name: "Kopiuj nazwę" })); });
  expect(writeText).toHaveBeenCalledExactlyOnceWith(expectedLabel);
  const debug = within(menu).getByRole("menuitem", { name: "Dane do debug" });
  expect(within(menu).getAllByRole("menuitem").slice(-1)[0]).toBe(debug);
  fireEvent.click(debug);
  expect(onDebugData).toHaveBeenCalledWith({
    chapter: { position: 0, wholeDocument: false },
    element: "Wzmianka w tekście (Osoby)", entityType: "persName", name: expectedLabel, item: person,
  });
});

it("keeps the original person item when highlighting a registry-labelled chip", () => {
  const person = { text: "Zdam Kowalski", canonical_name: "Adam Kowalski", person_id: 42, count: 1 };
  const highlight = vi.fn();
  render(<EntityChips label="Osoby" items={[person]} highlightMode onHighlight={highlight} />);
  fireEvent.click(screen.getByRole("button", { name: "Adam Kowalski ✓" }));
  expect(highlight).toHaveBeenCalledExactlyOnceWith(person);
});

it("copies the exact place name from the first menu entry and closes the menu", async () => {
  const writeText = mockClipboard();
  const { container } = render(<EntityChips label="Miejsca"
    items={[{ text: "Rijadzie", count: 2, entity_type: "placeName" }]}
    menuActions={() => [{ label: "Edytuj", action: vi.fn() }]} />);
  expect(container.querySelector('[aria-label^="Kopiuj nazwę:"]')).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Rijadzie" }));
  expect(screen.getAllByRole("menuitem")[0].textContent).toBe("Kopiuj nazwę");
  await act(async () => {
    fireEvent.click(screen.getByRole("menuitem", { name: "Kopiuj nazwę" }));
  });
  expect(writeText).toHaveBeenCalledExactlyOnceWith("Rijadzie");
  expect(screen.queryByRole("menu")).toBeNull();
  expect(container.querySelector('[aria-label^="Kopiuj nazwę:"]')).toBeNull();
});

it("does not add a menu (or copying) to a chip when menuActions is absent", () => {
  const { container } = renderInRouter(<EntityChips label="Osoby" linkPersons
    items={[{ text: "Paweł Kowalski", count: 1, person_id: 42, entity_type: "persName" }]} />);
  expect(screen.getByRole("link", { name: "Paweł Kowalski ✓" }).getAttribute("href")).toBe("/persons/42");
  expect(screen.queryByRole("button")).toBeNull();
  expect(screen.queryByText("Kopiuj nazwę")).toBeNull();
  expect(container.querySelector('[aria-label^="Kopiuj nazwę:"]')).toBeNull();
});

it("offers copying on a person chip whose menu has no other entries", async () => {
  const writeText = mockClipboard();
  render(<EntityChips label="Osoby" menuActions={() => []}
    items={[{ text: "Paweł Kowalski", count: 1, person_id: 42, entity_type: "persName" }]} />);
  fireEvent.click(screen.getByRole("button", { name: "Paweł Kowalski" }));
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Kopiuj nazwę", "Szukaj w Google"]);
  await act(async () => {
    fireEvent.click(screen.getByRole("menuitem", { name: "Kopiuj nazwę" }));
  });
  expect(writeText).toHaveBeenCalledExactlyOnceWith("Paweł Kowalski");
});

it.each(["missing", "rejected", "failed fallback"])("handles %s clipboard access safely from the menu", async (mode) => {
  if (mode === "missing") Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
  else mockClipboard(vi.fn().mockRejectedValue(new Error("Clipboard unavailable")));
  const execCommand = vi.fn(() => {
    expect(document.querySelector("textarea")?.value).toBe("Rijadzie");
    if (mode === "failed fallback") throw new Error("Copy unavailable");
    return true;
  });
  Object.defineProperty(document, "execCommand", { configurable: true, value: execCommand });
  render(<EntityChips label="Miejsca" items={[{ text: "Rijadzie", count: 1 }]}
    menuActions={() => [{ label: "Edytuj", action: vi.fn() }]} />);
  const trigger = screen.getByRole("button", { name: "Rijadzie" });
  trigger.focus();
  fireEvent.click(trigger);
  await act(async () => {
    fireEvent.click(screen.getByRole("menuitem", { name: "Kopiuj nazwę" }));
  });
  expect(execCommand).toHaveBeenCalledWith("copy");
  expect(document.querySelector("textarea")).toBeNull();
  expect(document.activeElement).toBe(trigger);
  expect(screen.queryByRole("menu")).toBeNull();
});


it("shows document countries from GET in the editor", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: {
    job: null, entities: {}, countries: [{ slug: "polska", name_pl: "Polska" }],
  } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  expect(await screen.findByText("Polska")).toBeTruthy();
  expect(screen.getByText("Państwa:")).toBeTruthy();
});

it("leaves out the document-wide countries row when hideCountriesRow is set (single-chapter review)", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: {
    job: null, entities: {}, countries: [{ slug: "salwador", name_pl: "Salwador" }],
  } });
  render(<MemoryRouter><EntitiesPanel docId={11237} hideCountriesRow /></MemoryRouter>);
  await act(async () => {});
  expect(screen.queryByText("Państwa:")).toBeNull();
  expect(screen.queryByText("Salwador")).toBeNull();
});

it.each([
  { countries: [] as { slug: string; name_pl: string }[] },
  { countries: [{ slug: "niemcy", name_pl: "Niemcy" }] },
])("reader countries override GET, including an empty list: $countries", async ({ countries }) => {
  vi.mocked(axios.get).mockResolvedValue({ data: {
    job: null, entities: {}, countries: [{ slug: "polska", name_pl: "Polska" }],
  } });
  render(<EntitiesPanel docId={10753} countries={countries} />);
  await act(async () => {});
  expect(screen.queryByText("Polska")).toBeNull();
  if (countries.length) expect(screen.getByText("Niemcy")).toBeTruthy();
  else expect(screen.queryByText("Państwa:")).toBeNull();
});

it("detects countries, updates chips and reports busy state", async () => {
  let finish!: (value: any) => void;
  vi.mocked(axios.post).mockReturnValue(new Promise(resolve => { finish = resolve; }));
  const onBusyChange = vi.fn();
  const onEntitiesChanged = vi.fn();
  render(<EntitiesPanel docId={10753} onBusyChange={onBusyChange} onEntitiesChanged={onEntitiesChanged} />);
  await screen.findByRole("button", { name: place.text });
  onEntitiesChanged.mockClear();
  fireEvent.click(screen.getByRole("button", { name: "Wykryj państwa" }));
  expect(axios.post).toHaveBeenCalledWith("/document/10753/countries/detect", {},
    { headers: expect.objectContaining({ "Content-Type": "application/json", "x-api-key": expect.any(String) }) });
  expect((screen.getByRole("button", { name: "Wykrywam państwa..." }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Wykryj osoby, miejsca i obiekty" }) as HTMLButtonElement).disabled).toBe(true);
  expect(onBusyChange).toHaveBeenLastCalledWith(true);
  await act(async () => finish({ data: {
    countries: [{ slug: "polska", name_pl: "Polska" }], added: ["polska"],
  } }));
  expect(screen.getByText("Polska")).toBeTruthy();
  expect(screen.getByText("Dodano państw: 1.")).toBeTruthy();
  expect(onBusyChange).toHaveBeenLastCalledWith(false);
  expect(onEntitiesChanged).toHaveBeenCalledOnce();
  expect((screen.getByRole("button", { name: "Wykryj państwa" }) as HTMLButtonElement).disabled).toBe(false);
});

it.each([false, true])("reports no new countries or a detection error: %s", async (fails) => {
  if (fails) vi.mocked(axios.post).mockRejectedValue({ response: { data: { message: "Database unavailable" } } });
  else vi.mocked(axios.post).mockResolvedValue({ data: { countries: [], added: [] } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await screen.findByRole("button", { name: place.text });
  fireEvent.click(screen.getByRole("button", { name: "Wykryj państwa" }));
  expect(await screen.findByText(fails
    ? "Nie udało się wykryć państw: Database unavailable" : "Nie wykryto nowych państw.")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Wykryj państwa" }) as HTMLButtonElement).disabled).toBe(false);
});

it("explains a network error on entity detection with target, source and a copyable details block", async () => {
  vi.mocked(axios.post).mockRejectedValue({
    message: "Network Error", code: "ERR_NETWORK",
    config: { method: "post", url: "/website_entities", baseURL: "http://192.168.200.7:5055", timeout: 150000 },
  });
  render(<MemoryRouter><EntitiesPanel docId={11226} /></MemoryRouter>);
  await screen.findByRole("button", { name: place.text });
  fireEvent.click(screen.getByRole("button", { name: "Wykryj osoby, miejsca i obiekty" }));
  expect(await screen.findByText(/Nie udało się wykryć encji: brak odpowiedzi serwera/)).toBeTruthy();
  const details = screen.getByText(/^Operacja: Nie udało się wykryć encji/).textContent ?? "";
  expect(details).toContain("Dokument: 11226");
  expect(details).toContain("Żądanie: POST http://192.168.200.7:5055/website_entities");
  expect(details).toContain("Strona (źródło żądania):");
  expect(details).toContain("Czas błędu:");
  expect(details).toContain("Kod błędu klienta: ERR_NETWORK");
  expect(screen.getByRole("button", { name: "Kopiuj szczegóły" })).toBeTruthy();
});

const embeddingsConflict = {
  response: { status: 409, data: { message: "Document has embeddings. Reopen it for editing before refreshing entities." } },
};

async function openReopenConfirmation(onDocumentReopened: () => void) {
  vi.mocked(axios.post).mockRejectedValueOnce(embeddingsConflict);
  render(<MemoryRouter><EntitiesPanel docId={11336} onDocumentReopened={onDocumentReopened} /></MemoryRouter>);
  await screen.findByRole("button", { name: place.text });
  fireEvent.click(screen.getByRole("button", { name: "Wykryj osoby, miejsca i obiekty" }));
  return within(await screen.findByRole("dialog", { name: "Otworzyć dokument do edycji?" }));
}

it("reopens the document only after confirmation, updates the page and retries NER", async () => {
  const onDocumentReopened = vi.fn();
  const dialog = await openReopenConfirmation(onDocumentReopened);
  expect(dialog.getByText(/embeddingi.*chunkami/)).toBeTruthy();
  expect(dialog.getByText(/Ręczne oznaczenia ukończenia zostaną zachowane/)).toBeTruthy();
  expect(axios.post).toHaveBeenCalledTimes(1);
  expect(onDocumentReopened).not.toHaveBeenCalled();

  vi.mocked(axios.post).mockResolvedValueOnce({ data: {} }).mockImplementationOnce(async () => {
    expect(onDocumentReopened).toHaveBeenCalledOnce();
    return { data: { entities: { persName: [{ id: 9, text: "Władimir Putin", count: 1 }] }, refreshed: 1 } };
  });
  fireEvent.click(dialog.getByRole("button", { name: "Otwórz do edycji i ponów NER" }));
  expect(await screen.findByText("Wykryto encje. Trwa ich pełna weryfikacja w tle.")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Władimir Putin" })).toBeTruthy();
  expect(vi.mocked(axios.post).mock.calls.map(([url]) => url)).toEqual([
    expect.stringMatching(/\/website_entities$/),
    expect.stringMatching(/\/document\/11336\/reopen_editing$/),
    expect.stringMatching(/\/website_entities$/),
  ]);
});

it("keeps the existing results when the reopen dialog is cancelled", async () => {
  const onDocumentReopened = vi.fn();
  const dialog = await openReopenConfirmation(onDocumentReopened);
  fireEvent.click(dialog.getByRole("button", { name: "Anuluj" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("button", { name: place.text })).toBeTruthy();
  expect(axios.post).toHaveBeenCalledTimes(1);
  expect(onDocumentReopened).not.toHaveBeenCalled();
});

it("reports a rejected reopen without retrying NER", async () => {
  const onDocumentReopened = vi.fn();
  const dialog = await openReopenConfirmation(onDocumentReopened);
  vi.mocked(axios.post).mockRejectedValueOnce({
    config: { method: "post", url: "/document/11336/reopen_editing" },
    response: { status: 409, data: { message: "Document analysis is still running" } },
  });
  fireEvent.click(dialog.getByRole("button", { name: "Otwórz do edycji i ponów NER" }));
  const error = await screen.findByRole("alert");
  expect(error.textContent).toContain("Nie udało się ponownie otworzyć dokumentu do edycji");
  expect(error.textContent).toContain("POST /document/11336/reopen_editing");
  expect(axios.post).toHaveBeenCalledTimes(2);
  expect(onDocumentReopened).not.toHaveBeenCalled();
});

it("does not offer to reopen for other NER conflicts", async () => {
  const onDocumentReopened = vi.fn();
  vi.mocked(axios.post).mockRejectedValueOnce({
    response: { status: 409, data: { message: "Document analysis is still running" } },
  });
  render(<MemoryRouter><EntitiesPanel docId={11336} onDocumentReopened={onDocumentReopened} /></MemoryRouter>);
  await screen.findByRole("button", { name: place.text });
  fireEvent.click(screen.getByRole("button", { name: "Wykryj osoby, miejsca i obiekty" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Document analysis is still running");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(axios.post).toHaveBeenCalledTimes(1);
});

it("puts its own and the page's document actions into one row without group labels", async () => {
  render(<MemoryRouter><EntitiesPanel docId={11205} actionGroups={{
    detection: <button type="button">Wykrycie strony</button>,
    analysis: <button type="button">Analiza strony</button>,
    text: <button type="button">Tekst strony</button>,
  }} /></MemoryRouter>);
  await screen.findByRole("button", { name: place.text });
  const row = screen.getByRole("group", { name: "Akcje dla całego dokumentu" });
  expect(Array.from(row.querySelectorAll("button")).map((button) => button.textContent)).toEqual([
    "Tekst strony", "Wykryj państwa", "Wykryj osoby, miejsca i obiekty", "Analiza strony",
    "Wykrycie strony", "Zaproponuj relacje geopolityczne", "Edytuj",
  ]);
  expect(screen.queryByText("Wykrywanie:")).toBeNull();
});

it("proposes geopolitical events with the default model, reports the cost and keeps the panel busy meanwhile", async () => {
  let finish!: (value: any) => void;
  vi.mocked(axios.post).mockReturnValue(new Promise(resolve => { finish = resolve; }));
  const onBusyChange = vi.fn();
  render(<MemoryRouter><EntitiesPanel docId={11205} onBusyChange={onBusyChange} /></MemoryRouter>);
  await screen.findByRole("button", { name: place.text });
  fireEvent.click(screen.getByRole("button", { name: "Zaproponuj relacje geopolityczne" }));
  expect(axios.post).toHaveBeenCalledWith("/document/11205/geopolitics/detect", {},
    { headers: expect.objectContaining({ "x-api-key": expect.any(String) }), timeout: 180000 });
  expect((screen.getByRole("button", { name: "Analizuję geopolitykę..." }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Wykryj państwa" }) as HTMLButtonElement).disabled).toBe(true);
  expect(onBusyChange).toHaveBeenLastCalledWith(true);
  await act(async () => finish({ data: {
    events_created: 6, events_existing: 0, assessments_proposed: 2, assessments_merged: 4, rejected: { bad_date: 1 },
    model: "Bielik-11B-v3.0-Instruct", usage: { llm_cost_amount: "0.0042", llm_cost_currency: "EUR", llm_cost_status: "estimated" },
  } }));
  const message = screen.getByText(/^Geopolityka:/).textContent ?? "";
  expect(message).toContain("6 nowych wydarzeń");
  expect(message).toContain("2 propozycji relacji (+4 dowodów dołączono do istniejących)");
  expect(message).toContain("odrzucone przez walidację: 1");
  expect(message).toContain("Propozycje do zatwierdzenia są niżej");
  expect(message).toContain("Koszt 0.0042 EUR (szacunek), model Bielik-11B-v3.0-Instruct");
  expect(onBusyChange).toHaveBeenLastCalledWith(false);
  expect((screen.getByRole("button", { name: "Zaproponuj relacje geopolityczne" }) as HTMLButtonElement).disabled).toBe(false);
});

it.each(["nothing", "error", "network"])("reports %s of the geopolitics proposal", async (outcome) => {
  if (outcome === "nothing") vi.mocked(axios.post).mockResolvedValue({ data: {
    events_created: 0, events_existing: 0, assessments_proposed: 0, assessments_merged: 0, rejected: {}, model: "m", usage: null,
  } });
  if (outcome === "error") vi.mocked(axios.post).mockRejectedValue({ response: { status: 400, data: { message: "Document has no text content" } } });
  if (outcome === "network") vi.mocked(axios.post).mockRejectedValue({ message: "Network Error" });
  render(<MemoryRouter><EntitiesPanel docId={11205} /></MemoryRouter>);
  await screen.findByRole("button", { name: place.text });
  fireEvent.click(screen.getByRole("button", { name: "Zaproponuj relacje geopolityczne" }));
  const expected = {
    nothing: /model nie znalazł wydarzeń do zapisania.*koszt nieznany/,
    error: /Nie udało się zaproponować relacji geopolitycznych: Document has no text content/,
    network: /Nie udało się zaproponować relacji geopolitycznych: brak odpowiedzi serwera/,
  }[outcome] as RegExp;
  expect(await screen.findByText(expected)).toBeTruthy();
});

it.each(["external", "enrichment"])("disables detection while %s work is active", async (busy) => {
  if (busy === "enrichment") vi.mocked(axios.get).mockResolvedValue({ data: {
    job: { status: "running" }, entities: {},
  } });
  render(<EntitiesPanel docId={10753} externalDisabled={busy === "external"} />);
  await act(async () => {});
  expect((screen.getByRole("button", { name: "Wykryj państwa" }) as HTMLButtonElement).disabled).toBe(true);
});

it.each([false, true])("keeps the place action menu fully opaque (verified: %s)", (verified) => {
  const { container } = render(<EntityChips label="Miejsca"
    items={[{ text: "Arabia", count: 1, entity_type: "placeName", verified }]}
    menuActions={() => [{ label: "Edytuj", action: vi.fn() }]} />);
  const chip = container.querySelector<HTMLElement>('span[style*="position: relative"]');
  expect(chip).not.toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Arabia" }));
  let element: HTMLElement | null = screen.getByRole("menu");
  expect(chip?.contains(element)).toBe(true);
  while (element) {
    expect(["", "1"]).toContain(element.style.opacity);
    if (element === chip) break;
    element = element.parentElement;
  }
  expect(element).toBe(chip);
});

it("offers to split a list of countries and posts the confirmed parts", async () => {
  const compound = { id: 9, text: "Pakistanem Afganistanem", count: 1, split_suggestion: ["Pakistan", "Afganistan"] };
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [], orgName: [], geogName: [], placeName: [compound] } } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", parts: ["Pakistan", "Afganistan"] } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await screen.findByRole("button", { name: compound.text });
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: compound.text }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Podziel na: Pakistan, Afganistan" }));
  expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe("Pakistan, Afganistan");
  fireEvent.click(screen.getByRole("button", { name: "Podziel" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/9/split_place",
    { parts: ["Pakistan", "Afganistan"] }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/podzielone na: Pakistan, Afganistan/)).toBeTruthy();
});

it("offers to split glued organization mentions and posts to split_organization", async () => {
  // doc #10872: "W liście do NATO Moskwa wyraźnie wspomina..." became one orgName span.
  const glued = { id: 15887, text: "NATO Moskwa", count: 2, organization_id: 1136 };
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [], orgName: [glued], geogName: [], placeName: [] } } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", parts: ["NATO", "Moskwa"] } });
  render(<MemoryRouter><EntitiesPanel docId={10872} /></MemoryRouter>);
  await screen.findByRole("button", { name: glued.text });
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: glued.text }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Podziel na: NATO, Moskwa" }));
  expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe("NATO, Moskwa");
  expect(screen.getByText(/osobna organizacja z rejestru/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Podziel" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/15887/split_organization",
    { parts: ["NATO", "Moskwa"] }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/podzielone na: NATO, Moskwa/)).toBeTruthy();
});

it("offers a plain organization split for names without an obvious two-word shape", async () => {
  const long = { id: 31, text: "Rada Bezpieczeństwa ONZ", count: 1, organization_id: 7 };
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [], orgName: [long], geogName: [], placeName: [] } } }));
  vi.mocked(axios.post).mockRejectedValue({ response: { data: { message: "Podaj od 2 do 6 różnych, niepustych nazw." } } });
  render(<MemoryRouter><EntitiesPanel docId={10872} /></MemoryRouter>);
  await screen.findByRole("button", { name: long.text });
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: long.text }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Podziel na kilka organizacji…" }));
  expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe(long.text);
  expect((screen.getByRole("button", { name: "Podziel" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "Rada Bezpieczeństwa, ONZ" } });
  fireEvent.click(screen.getByRole("button", { name: "Podziel" }));
  expect(await screen.findByText(/Nie udało się podzielić organizacji: Podaj od 2 do 6/)).toBeTruthy();
});

it("changes a person into a place with an editable name", async () => {
  const person = { id: 11, text: "Kandaharem", count: 1 };
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [person], orgName: [], geogName: [], placeName: [] } } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", place_name: "Kandahar" } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await screen.findByRole("button", { name: person.text });
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: person.text }));
  clickRetype("Miejsce");
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "Kandahar" } });
  fireEvent.click(screen.getByRole("button", { name: "Zmień na miejsce" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/website_entities/11/to_place",
    { text: "Kandahar" }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/zmienione na miejsce: Kandahar/)).toBeTruthy();
});

it("excludes a mis-heard person (\"To nie jest osoba\") globally with the reason preselected", async () => {
  const person = { id: 21, text: "Egekwo", count: 1 };
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [person], orgName: [], geogName: [], placeName: [] } } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  vi.mocked(axios.delete).mockResolvedValue({ data: { status: "success" } });
  render(<MemoryRouter><EntitiesPanel docId={10872} /></MemoryRouter>);
  await screen.findByRole("button", { name: person.text });
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: person.text }));
  expect(screen.getByRole("menuitem", { name: "× Usuń encję" })).toBeTruthy();
  fireEvent.click(screen.getByRole("menuitem", { name: "🚫 To nie jest osoba" }));
  expect((screen.getByLabelText(/Powód/) as HTMLSelectElement).value).toBe("not_a_person");
  fireEvent.click(screen.getByRole("button", { name: "Globalnie" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/ner_exclusions",
    { entity_text: "Egekwo", entity_type: "persName", scope: "global", document_id: 10872 },
    { headers: expect.any(Object) }));
  await waitFor(() => expect(axios.delete).toHaveBeenCalledWith("/website_entities/21",
    expect.objectContaining({ data: expect.objectContaining({ reason_code: "not_a_person" }) })));
});

it("saves a Wikipedia article for a place and shows the 📖 link", async () => {
  const withWiki = { ...place, wikipedia_url: "https://en.wikipedia.org/wiki/Aden" };
  vi.mocked(axios.put).mockResolvedValue({ data: { status: "success" } });
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  await openMenu();
  expect(screen.getByRole("menuitem", { name: "Otwórz w rejestrze miejsc" }).getAttribute("href"))
    .toBe("/places?name=Jemenu%20P%C3%B3%C5%82nocnego");
  fireEvent.click(screen.getByRole("menuitem", { name: "Dodaj stronę Wikipedii" }));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: " https://en.wikipedia.org/wiki/Aden " } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));
  await waitFor(() => expect(axios.put).toHaveBeenCalledWith("/places/profile",
    { name: place.text, wikipedia_url: "https://en.wikipedia.org/wiki/Aden" }, { headers: expect.any(Object) }));
  expect(await screen.findByText(/Zapisano artykuł Wikipedii/)).toBeTruthy();
  cleanup();
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [], orgName: [], geogName: [withWiki], placeName: [] } } }));
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  expect((await screen.findByRole("link", { name: `Wikipedia: ${place.text}` })).getAttribute("href"))
    .toBe("https://en.wikipedia.org/wiki/Aden");
});

const relevanceLabel = { related: "Pośrednio", figurative: "Przenośnie" } as const;

it.each(["related", "figurative"] as const)("sets person and place relevance to %s from the chip menu", async (relevance) => {
  const person = { id: 11, text: "Trump", count: 1 };
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: [person], orgName: [], geogName: [place], placeName: [] } } }));
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  for (const item of [person, place]) {
    fireEvent.click(await screen.findByRole("button", { name: item.text }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Związek z tematem: Główny temat/ }));
    expect(screen.getByRole("menuitem", { name: "✓ Główny temat" })).toBeTruthy();
    fireEvent.click(screen.getByRole("menuitem", { name: `○ ${relevanceLabel[relevance]}` }));
    await waitFor(() => expect(axios.patch).toHaveBeenCalledWith(`/website_entities/${item.id}/relevance`,
      { relevance }, { headers: expect.objectContaining({ "Content-Type": "application/json" }) }));
  }
});

it("reports an error and keeps the previous relevance when saving fails", async () => {
  vi.mocked(axios.patch).mockRejectedValue(new Error("offline"));
  render(<MemoryRouter><EntitiesPanel docId={10753} /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: place.text }));
  fireEvent.click(screen.getByRole("menuitem", { name: /Związek z tematem: Główny temat/ }));
  fireEvent.click(screen.getByRole("menuitem", { name: "○ Przenośnie" }));
  expect(await screen.findByText("Nie udało się zapisać związku encji z tematem.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: place.text }));
  expect(screen.getByRole("menuitem", { name: /Związek z tematem: Główny temat/ })).toBeTruthy();
});

it.each(["related", "figurative"] as const)("styles %s chips and explains their relevance", (relevance) => {
  render(<EntityChips label="Miejsca" items={[{ ...place, relevance }]} />);
  const chip = screen.getByText(place.text).closest(".entity-chip");
  expect(chip?.classList.contains(`entity-chip--${relevance}`)).toBe(true);
  expect(chip?.getAttribute("title")).toContain(relevance === "related" ? "Pośredni związek" : "Wzmianka przenośna");
});

it("folds several persons into one target from a single merge dialog", async () => {
  const persons = [
    { id: 1, text: "Luka Nikulesku", count: 7 },
    { id: 2, text: "Nikuleswsku", count: 1 },
    { id: 3, text: "Ninkulesko", count: 1 },
  ];
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url.endsWith("enrichment_job")
    ? { job: null } : { entities: { persName: persons, orgName: [], geogName: [], placeName: [] } } }));
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
  render(<MemoryRouter><EntitiesPanel docId={11139} /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: /Nikuleswsku/ }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Połącz z inną osobą w dokumencie…" }));
  // Also take the third spelling along, then merge both into the full name.
  const ninkulesko = screen.getByText("Ninkulesko", { selector: "strong" }).parentElement as HTMLElement;
  fireEvent.click(within(ninkulesko).getByRole("checkbox", { name: "dołącz" }));
  const target = screen.getByText("Luka Nikulesku", { selector: "strong" }).parentElement as HTMLElement;
  fireEvent.click(within(target).getByRole("button", { name: "scal 2 do tej osoby" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledTimes(2));
  expect(axios.post).toHaveBeenNthCalledWith(1, "/document/11139/persons/merge",
    { source_entity_id: 2, target_entity_id: 1 }, { headers: expect.any(Object) });
  expect(axios.post).toHaveBeenNthCalledWith(2, "/document/11139/persons/merge",
    { source_entity_id: 3, target_entity_id: 1 }, { headers: expect.any(Object) });
  expect(await screen.findByText(/Połączono 2 osoby/)).toBeTruthy();
});

it("keeps the document-level extras under the chapters on the review page", async () => {
  vi.mocked(axios.get).mockImplementation(async (url: string) => ({ data: url.endsWith("/website_entities")
    ? { entities: { facility: [{ text: "Nord Stream", count: 1 }] }, countries: [], place_tags: ["miejsce-aden"] }
    : { job: null } }));
  render(<MemoryRouter><EntitiesPanel docId={10753} chapterRenderer={() => <div />} /></MemoryRouter>);
  expect(await screen.findByText(/Tagi miejsc: miejsce-aden/)).toBeTruthy();
  expect(screen.getByText("Nord Stream")).toBeTruthy();
});


it("shows a base once alongside an ordinary place and a pipeline in the NER chapter", async () => {
  const baseName = "Baza lotnicza Kleine-Brogel";
  const groups = {
    placeName: [
      { id: 1, text: "Kleine-Brogel", count: 2, base_mentions: [{ kind: "air_base", count: 2 }] },
      { id: 2, text: "Bruksela", count: 3 },
      { id: 3, text: "Rurociąg testowy", count: 1, place_kind: "pipeline" },
    ],
    facility: [{ id: 1, text: baseName, count: 2, facility_type: "air_base", place_kind: "air_base" }],
  };
  render(<MemoryRouter initialEntries={["/ner/11416"]}><EntitiesPanel docId={11416}
    chapterRenderer={(renderGroups) => renderGroups(groups, { position: 0, title: "", wholeDocument: false })} />
  </MemoryRouter>);
  expect(await screen.findByRole("button", { name: baseName })).toBeTruthy();
  expect(screen.getByText("×2")).toBeTruthy();
  expect(screen.getByText("×3")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Rurociąg testowy" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Kleine-Brogel" })).toBeNull();
});

it("lists concepts with a menu outside chapter mode (reader) and opens its own registry dialog", async () => {
  vi.mocked(axios.get).mockImplementation(async url => ({ data: url.endsWith("enrichment_job") ? { job: null }
    : url.endsWith("/concepts/candidates") ? { candidates: [] }
    : { entities: { persName: [], orgName: [], geogName: [], placeName: [],
      conceptName: [{ id: 91, text: "FIMI", count: 2, registry_concept: null }] } } }));
  render(<MemoryRouter><EntitiesPanel docId={11423} /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "FIMI" }));
  fireEvent.click(screen.getByText("Dodaj do rejestru pojęć…"));
  expect(await screen.findByRole("dialog", { name: "Rejestr pojęć: FIMI" })).toBeTruthy();
  expect(screen.getByLabelText(/Rozwinięcie polskie/)).toBeTruthy();
  await act(async () => {});
});

it("opens the concept menu for a mention clicked in the text", async () => {
  const item = { id: 91, text: "FIMI", count: 2,
    registry_concept: { id: 9, name: "FIMI", surface: "FIMI", expansion_pl: "zagraniczna manipulacja" } };
  vi.mocked(axios.get).mockImplementation(async url => ({ data: url.endsWith("enrichment_job") ? { job: null }
    : { entities: { persName: [], orgName: [], geogName: [], placeName: [], conceptName: [] } } }));
  render(<MemoryRouter><EntitiesPanel docId={11423} onLinkConcept={() => {}}
    mentionMenu={{ item, kind: "concept", x: 10, y: 10 }} /></MemoryRouter>);
  const menu = await screen.findByRole("menu", { name: "Działania: FIMI" });
  for (const label of ["🔗 W rejestrze: #9 FIMI", "Zmień powiązanie z rejestrem…", "Odłącz od pojęcia z rejestru",
    "Popraw nazwę", "× Usuń encję"]) expect(within(menu).getByText(label)).toBeTruthy();
  await act(async () => {});
});

it("opens the event menu for a mention clicked in the text", async () => {
  const item = { id: 64124, text: "Impact Leading Minds", count: 2 };
  vi.mocked(axios.get).mockImplementation(async url => ({ data: url.endsWith("enrichment_job") ? { job: null }
    : { entities: { persName: [], orgName: [], geogName: [], placeName: [], eventName: [] } } }));
  render(<MemoryRouter><EntitiesPanel docId={11443} onLinkEvent={() => {}}
    mentionMenu={{ item, kind: "event", x: 10, y: 10 }} /></MemoryRouter>);
  const menu = await screen.findByRole("menu", { name: "Działania: Impact Leading Minds" });
  for (const label of ["Dodaj do rejestru wydarzeń…", "× Usuń encję"]) expect(within(menu).getByText(label)).toBeTruthy();
  await act(async () => {});
});

it.each([
  ["product", "Starlink", "Otwórz stronę produktu"], ["ethnicGroup", "Kurdowie", "Szukaj dokumentów o tej grupie"],
] as const)("opens the %s menu for a mention clicked in the text", async (kind, text, label) => {
  vi.mocked(axios.get).mockImplementation(async url => ({ data: url.endsWith("enrichment_job") ? { job: null }
    : { entities: { persName: [], orgName: [], geogName: [], placeName: [] } } }));
  render(<MemoryRouter><EntitiesPanel docId={11443} onDebugData={() => {}}
    mentionMenu={{ item: { id: 5, text, count: 1 }, kind, x: 10, y: 10 }} /></MemoryRouter>);
  const menu = await screen.findByRole("menu", { name: `Działania: ${text}` });
  for (const entry of [label, "Dane do debug"]) expect(within(menu).getByText(entry)).toBeTruthy();
  await act(async () => {});
});

it("the registry dialog stores further forms of a new concept", async () => {
  vi.mocked(axios.get).mockImplementation((url: string) => Promise.resolve({ data: url.endsWith("/concepts/candidates")
    ? { candidates: [] } : {} }));
  vi.mocked(axios.post).mockResolvedValue({ data: { concept: { id: 21, name: "interregnum" } } });
  vi.mocked(axios.patch).mockResolvedValue({ data: {} });
  const onDone = vi.fn();
  render(<ConceptRegistryDialog name="Interregna" docId={5} apiUrl="http://x" headers={{}}
    onClose={vi.fn()} onDone={onDone} />);
  fireEvent.change(screen.getByLabelText("Nazwa pojęcia"), { target: { value: "interregnum" } });
  fireEvent.change(screen.getByLabelText(/Inne formy/), { target: { value: "bezkrólewie\n\n interregnami " } });
  fireEvent.click(screen.getByRole("button", { name: "Utwórz pojęcie i powiąż" }));
  await waitFor(() => expect(onDone).toHaveBeenCalled());
  expect(axios.post).toHaveBeenCalledWith("http://x/concepts",
    { name: "interregnum", aliases: ["Interregna", "bezkrólewie", "interregnami"] }, { headers: {} });
  expect(axios.patch).toHaveBeenCalledWith("http://x/concepts/21",
    { aliases: ["bezkrólewie", "interregnami"] }, { headers: {} });
});
