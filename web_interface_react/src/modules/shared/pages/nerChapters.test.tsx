import axios from "axios";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import NerChapters from "./nerChapters";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});
// The real panel owns the action menus and dialogs (covered by its own tests); here it only
// reports its first load and hands the page a renderGroups() that lists the entity names.
vi.mock("../components/EntitiesPanel/entitiesPanel", async () => {
  const React = await import("react");
  return {
    default: ({ chapterRenderer, onEntitiesChanged, onShowInText, onDescribeEvent, onMergeProducts, mentionMenu, hideCountriesRow, headerExtra, actionGroups, externalDisabled, onBusyChange }: any) => {
      React.useEffect(() => { onEntitiesChanged?.(); }, []);
      return <div data-testid="panel" data-hide-countries={hideCountriesRow ? "yes" : "no"}
        data-external-disabled={externalDisabled ? "yes" : "no"}>
        <div role="group" aria-label="Akcje dla całego dokumentu">
          {actionGroups?.first}{actionGroups?.text}{actionGroups?.analysis}{actionGroups?.detection}{actionGroups?.last}
        </div>
        {actionGroups?.status}
        {headerExtra}
        <button onClick={() => onEntitiesChanged?.()}>zmień encje</button>
        <button onClick={() => onBusyChange?.(true)}>panel zajęty</button>
        <button onClick={() => onBusyChange?.(false)}>panel wolny</button>
        {mentionMenu && <div data-testid="mention-menu">{`${mentionMenu.kind}:${mentionMenu.item.text}:${mentionMenu.item.id}`}</div>}
        <button type="button" onClick={() => onShowInText?.(
          { id: 2, text: "Kijów", variants: ["Kijów", "Kijowie"], chapter_variants: ["Kijowie"] }, "place")}>pokaż Kijów</button>
        {chapterRenderer?.((source: any) => (
        <ul aria-label="Encje rozdziału">
          {[...(source?.persName ?? []), ...(source?.geogName ?? []), ...(source?.orgName ?? [])]
            .map((item: any) => <li key={item.id}>{item.text}</li>)}
          {(source?.eventName ?? []).map((item: any) => (
            <li key={item.id}>
              <button type="button" onClick={() => onDescribeEvent?.(item)}>opis {item.text}</button>
            </li>))}
          {(source?.productName ?? []).map((item: any) => (
            <li key={item.id}>
              <button type="button" onClick={() => onMergeProducts?.(item)}>scal {item.text}</button>
            </li>))}
        </ul>
      ))}</div>;
    },
  };
});

const emptyGroups = { persName: [], orgName: [], geogName: [], placeName: [] };
const sections = [
  { position: 1, title: "Wstęp", type: "TEMAT", sentence_count: 2, sentences: [
    { index: 1, text: "Tusk był w Kijowie." }, { index: 2, text: "Nic więcej." },
  ] },
  { position: 2, title: "Sponsor", type: "REKLAMA", sentence_count: 1, sentences: [{ index: 1, text: "Kup teraz." }] },
  { position: 3, title: "Pusty", type: "TEMAT", sentence_count: 1, sentences: [{ index: 1, text: "Bez nazw własnych." }] },
];
const entities = {
  sections: [
    { position: 1, type: "TEMAT", entities: {
      ...emptyGroups,
      persName: [{ id: 1, text: "Donald Tusk", count: 1, variants: ["Tusk"], chapter_variants: ["Tusk"] }],
      geogName: [{ id: 2, text: "Kijów", count: 1, variants: ["Kijów", "Kijowie"], chapter_variants: ["Kijowie"] }],
    } },
    { position: 2, type: "REKLAMA", entities: emptyGroups },
    { position: 3, type: "TEMAT", entities: emptyGroups },
  ],
  has_entities: true,
};

const entityCalls = () => vi.mocked(axios.get).mock.calls.filter(([url]) => String(url).endsWith("/chapter_entities"));

function mockApi(overrides: Record<string, unknown> = {}) {
  vi.mocked(axios.get).mockImplementation(async (url: string, config) => {
    if (url in overrides) {
      const value = overrides[url];
      if (value instanceof Error) throw value;
      return { data: value };
    }
    const position = (config?.params as { position?: number } | undefined)?.position;
    if (url.endsWith("/chapter_sections")) return { data: { sections: sections.map(section => {
      if (position === undefined || section.position === position) return section;
      const { sentences: _sentences, ...header } = section;
      return header;
    }) } };
    if (url.endsWith("/chapter_entities")) return { data: { ...entities, sections: entities.sections.map(section =>
      position === undefined || section.position === position ? section : { ...section, entities: emptyGroups }) } };
    if (url.endsWith("/website_get")) return { data: { title: "Film testowy", document_type: "youtube" } };
    if (url.endsWith("/analysis_progress/finish")) return { data: { count: 0, job: null } };
    if (url.endsWith("/analysis_progress")) return { data: { stages: [] } };
    if (url.endsWith("/pr_analysis")) return { data: { latest_analysis: null, signals: [] } };
    if (url.endsWith("/pr_analysis/model")) return { data: { models: [], default_model: null, saved: false } };
    if (url.endsWith("/persuasion_analysis")) return { data: { latest_analysis: null, signals: [] } };
    if (url.endsWith("/persuasion_analysis/model")) return { data: { models: [], default_model: null, saved: false } };
    if (url.endsWith("/ner_channel_glossary/applications")) return { data: { author: null, entries: [], applications: [] } };
    if (url.endsWith("/offices")) return { data: { items: [] } };
    throw new Error("unexpected " + url);
  });
}

async function open() {
  render(<MemoryRouter initialEntries={["/ner/42"]}><Routes><Route path="/ner/:id" element={<NerChapters />} /></Routes></MemoryRouter>);
  await screen.findByRole("region", { name: "#1 Wstęp" });
}

beforeEach(() => { vi.resetAllMocks(); mockApi(); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("has no shortcut links past the stage bar; only types without the bar link to chunks", async () => {
  for (const document_type of ["youtube", "movie", "webpage", "text"]) {
    mockApi({ "/website_get": { title: "Film testowy", document_type } });
    await open();
    await screen.findByText("Film testowy");
    expect(screen.queryByText("Błędy transkrypcji (słownik + model)")).toBeNull();
    expect(screen.queryByRole("link", { name: "Błędy transkrypcji →" })).toBeNull();
    const chunks = screen.queryByRole("link", { name: "Chunki →" });
    expect(chunks?.getAttribute("href") ?? null).toBe(document_type === "text" ? "/chunks/42" : null);
    expect(!!screen.queryByRole("button", { name: "Przetwórz automatycznie" }))
      .toBe(document_type === "youtube" || document_type === "webpage");
    expect(vi.mocked(axios.get).mock.calls.some(([url]) => url.endsWith("/transcript_spellcheck/model"))).toBe(false);
    cleanup();
  }
});

it("shows the Polish refusal from the automatic preview without confirming or queuing", async () => {
  const confirm = vi.spyOn(window, "confirm");
  const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => new Response(JSON.stringify(
    url.endsWith("/process_automatically")
      ? { allowed: false, reasons: ["Dokument ma już embeddingi."] }
      : { job: null },
  )));
  vi.stubGlobal("fetch", fetchMock);
  await open();
  fireEvent.click(await screen.findByRole("button", { name: "Przetwórz automatycznie" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Dokument ma już embeddingi.");
  expect(confirm).not.toHaveBeenCalled();
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("/process_automatically"))
    .map(([, request]) => JSON.parse(String(request?.body)))).toEqual([{ dry_run: true }]);
});

it("resumes a queued automatic job and refreshes the NER chapters and entity counts on completion", async () => {
  let resolveStatus!: (response: Response) => void;
  const status = new Promise<Response>(resolve => { resolveStatus = resolve; });
  const job = { id: "shared-job", automatic: true, status: "running", progress: "Generuję embeddingi." };
  const fetchMock = vi.fn(async (url: string) => {
    if (url === "/analysis_job/shared-job") return status;
    return new Response(JSON.stringify(url.includes("/analysis_job?") ? { job } : {}));
  });
  vi.stubGlobal("fetch", fetchMock);
  mockApi({ "/document/42/analysis_progress/finish": { count: 1, job: null } });
  await open();
  const panel = screen.getByRole("group", { name: "Analiza fragmentów i indeksowanie" });
  expect(await within(panel).findByText(job.progress)).toBeTruthy();
  expect((within(panel).getByRole("button") as HTMLButtonElement).disabled).toBe(true);
  expect(panel.contains(screen.getByRole("button", { name: "Dokończ brakujące analizy (1)" }))).toBe(false);
  const chapters = screen.getByRole("navigation", { name: "Rozdziały" });
  expect(within(chapters).getByText("(2)")).toBeTruthy();

  mockApi({
    "/document/42/chapter_sections": { sections: [{ ...sections[0], title: "Nowy wstęp" }, ...sections.slice(1)] },
    "/document/42/chapter_entities": {
      ...entities, sections: [{ ...entities.sections[0], entities: {
        ...entities.sections[0].entities, geogName: [],
      } }, ...entities.sections.slice(1)],
    },
  });
  resolveStatus(new Response(JSON.stringify({ job: {
    ...job, status: "done", progress: "Automatyczne przetwarzanie zakończone.",
    result: { approved: 1, reasons: [], skipped_by_type: { REKLAMA: 2, SZUM: 1 }, noise_percent: 28.5,
      embeddings: { embeddings_created: 3 } },
  } })));
  expect(await within(panel).findByText("Utworzono 3 embeddingów.")).toBeTruthy();
  const newChapter = await within(chapters).findByRole("link", { name: "#1 Nowy wstęp" });
  await waitFor(() => expect(newChapter.parentElement?.textContent).toContain("(1)"));
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith("/process_automatically"))).toBe(false);
});

it("offers tone, period and highlighted passages in the right column of each content chapter", async () => {
  const toneRow = {
    chapter_position: 1, emotion: "gniewny", secondary_emotions: null, sentiment: "negatywne",
    intensity: "wysoka", registers: null, evidence: null, prompt_version: "tone_classification-v2",
  };
  const span = {
    id: 1, chapter_position: 1, role: "outlier", label: "złośliwy", quote: "Docinek w tekście rozdziału.",
    note: null, importance: null, status: "proposed", model: "m", prompt_version: "tone_span_detection-v4",
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(
    url.endsWith("/tones") ? { status: "success", enrichment_run_at: "2026-11-01T10:00:00", tones: [toneRow] }
      : url.endsWith("/tone_spans") ? { status: "success", spans: [span] }
        : { status: "success", time_periods: [], enrichment_run_at: null },
  ), { status: 200 })));
  await open();

  const group = within(screen.getByRole("region", { name: "#1 Wstęp" })).getByLabelText("Ton i okres rozdziału 1");

  expect(await within(group).findByText("gniewny")).toBeTruthy();
  expect(within(group).getByText("Prompt tone_classification-v2")).toBeTruthy();
  expect(within(group).getByRole("button", { name: "🎭 Oceń ton rozdziału" })).toBeTruthy();
  expect(within(group).getByRole("button", { name: "⏳ Oceń okres rozdziału" })).toBeTruthy();
  expect(await within(group).findByText("🔦 Wyróżnione fragmenty (1)")).toBeTruthy();
  expect(within(group).getByText(/Docinek w tekście rozdziału/)).toBeTruthy();
  expect(within(group).getByText("Prompt tone_span_detection-v4")).toBeTruthy();
  // /ner does not highlight the passages in the sentences, so it offers no highlighting switch
  expect(within(group).queryByLabelText(/Podświetlaj w tekście/)).toBeNull();
  // a skipped (advertisement) chapter has no right-hand column
  expect(screen.queryByLabelText("Ton i okres rozdziału 2")).toBeNull();
});

it("shows a saved biography excerpt when hovering a person mention", async () => {
  const firstChapter = entities.sections[0];
  mockApi({ "/document/42/chapter_entities": { ...entities, sections: [
    { ...firstChapter, entities: { ...firstChapter.entities, persName: firstChapter.entities.persName.map(person => ({
      ...person, person_description: null, person_long_description_excerpt: "Opis zapisany w rejestrze.",
    })) } },
    ...entities.sections.slice(1),
  ] } });
  await open();
  const mention = await screen.findByText("Tusk", { selector: "mark" });
  expect(mention.getAttribute("title")).toBe("Donald Tusk (Osoby) — Opis zapisany w rejestrze.");
});

it("shows chapters with highlighted mentions, entity chips and skipped chapters", async () => {
  await open();
  const chapter = screen.getByRole("region", { name: "#1 Wstęp" });
  const marks = [...chapter.querySelectorAll("mark")];
  expect(marks.map(mark => [mark.textContent, mark.getAttribute("title")])).toEqual([
    ["Tusk", "Donald Tusk (Osoby)"],
    ["Kijowie", "Kijów (Miejsca)"],
  ]);
  expect(within(chapter).getByText("2 zdań · 2 encji")).toBeTruthy();
  expect(within(within(chapter).getByLabelText("Encje rozdziału")).getAllByRole("listitem").map(item => item.textContent))
    .toEqual(["Donald Tusk", "Kijów"]);
  const skipped = screen.getByRole("region", { name: "#2 Sponsor" });
  expect(within(skipped).getByText("Rozdział pominięty w NER (typ: Reklama).")).toBeTruthy();
  expect(skipped.querySelector("mark")).toBeNull();
  expect(within(screen.getByRole("region", { name: "#3 Pusty" })).getByText("Brak encji w tym rozdziale.")).toBeTruthy();
});

it("shows a loading note instead of zero entities until the entity request answers", async () => {
  let finish!: (value: unknown) => void;
  const pendingEntities = new Promise(resolve => { finish = resolve; });
  vi.mocked(axios.get).mockImplementation(async (url: string) => {
    if (url.endsWith("/chapter_entities")) return pendingEntities as never;
    if (url.endsWith("/chapter_sections")) return { data: { sections } };
    return { data: { title: "Film testowy", document_type: "youtube" } };
  });
  await open();
  const chapter = screen.getByRole("region", { name: "#1 Wstęp" });
  expect(within(chapter).getByText("2 zdań · wczytuję encje…")).toBeTruthy();
  expect(within(chapter).getByText("Wczytuję encje…")).toBeTruthy();
  expect(within(chapter).queryByText("Brak encji w tym rozdziale.")).toBeNull();
  finish({ data: entities });
  expect(await within(chapter).findByText("2 zdań · 2 encji")).toBeTruthy();
});

it("links to the editor and reader and names the document", async () => {
  await open();
  await screen.findByText("Film testowy");
  expect(screen.getByRole("link", { name: "← Edytor" }).getAttribute("href")).toBe("/youtube/42");
  expect(screen.getByRole("link", { name: "Czytnik" }).getAttribute("href")).toBe("/read/42");
});

it("hides a kind of entity from both the highlights and the chips", async () => {
  await open();
  fireEvent.click(screen.getByRole("checkbox", { name: "Osoby" }));
  const chapter = screen.getByRole("region", { name: "#1 Wstęp" });
  expect([...chapter.querySelectorAll("mark")].map(mark => mark.textContent)).toEqual(["Kijowie"]);
  expect(within(within(chapter).getByLabelText("Encje rozdziału")).getAllByRole("listitem").map(item => item.textContent))
    .toEqual(["Kijów"]);
});

it("filters chapters by entity name and by having entities", async () => {
  await open();
  fireEvent.click(screen.getByRole("checkbox", { name: "Tylko rozdziały z encjami" }));
  expect(screen.queryByRole("region", { name: "#2 Sponsor" })).toBeNull();
  expect(screen.queryByRole("region", { name: "#3 Pusty" })).toBeNull();
  expect(screen.getByRole("region", { name: "#1 Wstęp" })).toBeTruthy();

  fireEvent.change(screen.getByRole("searchbox", { name: "Szukaj encji" }), { target: { value: "kijów" } });
  const chapter = screen.getByRole("region", { name: "#1 Wstęp" });
  expect([...chapter.querySelectorAll("mark")].map(mark => mark.textContent)).toEqual(["Kijowie"]);

  fireEvent.change(screen.getByRole("searchbox", { name: "Szukaj encji" }), { target: { value: "xyz" } });
  expect(screen.getByText("Żaden rozdział nie spełnia filtrów.")).toBeTruthy();
});

it("refetches the chapter entities after the panel reports a change", async () => {
  await open();
  // The mocked panel reports its first load, like the real one does after /website_entities.
  await waitFor(() => expect(entityCalls().length).toBe(2));
});

it("names the country a chapter is about without listing it among the chips", async () => {
  const withCountry = { ...entities, sections: entities.sections.map(section => section.position !== 1 ? section : {
    ...section, entities: { ...section.entities, geogName: [
      ...section.entities.geogName,
      { id: 9, text: "Wenezueli", canonical_name: "Wenezuela", count: 3, variants: ["Wenezueli"], chapter_variants: ["Wenezueli"], is_country: true },
    ] },
  }) };
  const sentenceWithCountry = [{ ...sections[0], sentences: [...sections[0].sentences, { index: 3, text: "Rząd Wenezueli upadł." }] },
    ...sections.slice(1)];
  mockApi({ "/document/42/chapter_entities": withCountry, "/document/42/chapter_sections": { sections: sentenceWithCountry } });
  await open();
  const chapter = screen.getByRole("region", { name: "#1 Wstęp" });
  expect([...chapter.querySelectorAll("mark")].map(mark => [mark.textContent, mark.getAttribute("title")])).toContainEqual(
    ["Wenezueli", "Wenezuela (Państwa)"]);
  fireEvent.click(screen.getByRole("checkbox", { name: "Państwa" }));
  expect([...chapter.querySelectorAll("mark")].map(mark => mark.textContent)).not.toContain("Wenezueli");
  fireEvent.click(screen.getByRole("checkbox", { name: "Państwa" }));
  expect(within(within(chapter).getByLabelText("Państwa rozdziału")).getByText("🌍 Wenezuela")).toBeTruthy();
  expect(within(chapter).getByText("2 zdań · 2 encji")).toBeTruthy();
  expect(within(within(chapter).getByLabelText("Encje rozdziału")).getAllByRole("listitem").map(item => item.textContent))
    .toEqual(["Donald Tusk", "Kijów"]);
  expect(within(screen.getByRole("region", { name: "#3 Pusty" })).queryByLabelText("Państwa rozdziału")).toBeNull();
});

it("merges a chapter with its neighbour and reloads the chapters", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  await open();
  const sectionCalls = () => vi.mocked(axios.get).mock.calls.filter(([url]) => String(url).endsWith("/chapter_sections")).length;
  const before = sectionCalls();
  const first = screen.getByRole("region", { name: "#1 Wstęp" });
  expect(within(first).queryByRole("button", { name: "Scal rozdział 1 z poprzednim" })).toBeNull();
  fireEvent.click(within(first).getByRole("button", { name: "Scal rozdział 1 z następnym" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/42/merge_chapter", { position: 2 },
    { headers: { "x-api-key": "test-key" } }));
  await waitFor(() => expect(sectionCalls()).toBe(before + 1));
  expect(within(screen.getByRole("region", { name: "#3 Pusty" })).queryByRole("button", { name: /z następnym/ })).toBeNull();
});

it("reports a refused merge and does not reload", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(axios.isAxiosError).mockReturnValue(true);
  vi.mocked(axios.post).mockRejectedValue({ isAxiosError: true, response: { status: 409 } });
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Scal rozdział 3 z poprzednim" }));
  expect(await screen.findByText(/dokument ma embeddingi/)).toBeTruthy();
});

it("paragraphizes one chapter with the model and reloads the chapters", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", paragraph_count: 3, model_calls: 1 } });
  await open();
  const sectionCalls = () => vi.mocked(axios.get).mock.calls.filter(([url]) => String(url).endsWith("/chapter_sections")).length;
  const before = sectionCalls();
  const first = screen.getByRole("region", { name: "#1 Wstęp" });
  // Skipped chapters (advertisement) are not offered the action.
  expect(within(screen.getByRole("region", { name: "#2 Sponsor" })).queryByRole("button", { name: /na akapity/ })).toBeNull();
  fireEvent.click(within(first).getByRole("button", { name: "Podziel rozdział 1 na akapity" }));
  expect(confirm).toHaveBeenCalled();
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/42/paragraphize_transcript", { position: 1 },
    { headers: { "x-api-key": "test-key" }, timeout: 240000 }));
  await waitFor(() => expect(sectionCalls()).toBe(before + 1));
  expect(await screen.findByText(/Rozdział 1: 3 akapitów/)).toBeTruthy();
});

it("paragraphizes the whole text, showing progress and locking the other edits meanwhile", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  let finish: (value: unknown) => void = () => undefined;
  vi.mocked(axios.post).mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  await open();
  fireEvent.click(screen.getByRole("button", { name: "¶ Podziel cały tekst na akapity" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/42/paragraphize_transcript", {},
    { headers: { "x-api-key": "test-key" }, timeout: 900000 }));
  const banner = await screen.findByText(/Bielik dzieli cały tekst na akapity/);
  expect(banner.closest("[role=status]")?.getAttribute("aria-busy")).toBe("true");
  expect((screen.getByRole("button", { name: "Podziel rozdział 1 na akapity" }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Scal rozdział 1 z następnym" }) as HTMLButtonElement).disabled).toBe(true);
  // The panel's own detection buttons are locked too (the page passes externalDisabled while the text is being rewritten).
  expect(screen.getByTestId("panel").getAttribute("data-external-disabled")).toBe("yes");
  expect((screen.getByRole("button", { name: /Dzielę cały tekst na akapity/ }) as HTMLButtonElement).disabled).toBe(true);
  finish({ data: { status: "success", paragraph_count: 12, model_calls: 4, chapter_count: 3, skipped_chapters: 1 } });
  expect(await screen.findByText(/Cały tekst: 12 akapitów w 3 rozdziałach.*pominięto 1 rozdz\. typu reklama, szum lub źródła/))
    .toBeTruthy();
  expect(screen.queryByText(/Bielik dzieli cały tekst/)).toBeNull();
  expect((screen.getByRole("button", { name: "¶ Podziel cały tekst na akapity" }) as HTMLButtonElement).disabled).toBe(false);
});

it("will not start a paragraph split while the panel is running a detection", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  await open();
  const all = () => screen.getByRole("button", { name: "¶ Podziel cały tekst na akapity" }) as HTMLButtonElement;
  const chapter = () => screen.getByRole("button", { name: "Podziel rozdział 1 na akapity" }) as HTMLButtonElement;
  expect(all().disabled).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "panel zajęty" }));
  expect(all().disabled).toBe(true);
  expect(chapter().disabled).toBe(true);
  fireEvent.click(all());
  fireEvent.click(chapter());
  expect(confirm).not.toHaveBeenCalled();
  expect(axios.post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "panel wolny" }));
  expect(all().disabled).toBe(false);
  expect(chapter().disabled).toBe(false);
});

it("does not split the whole text when it is not confirmed", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(false);
  await open();
  fireEvent.click(screen.getByRole("button", { name: "¶ Podziel cały tekst na akapity" }));
  expect(axios.post).not.toHaveBeenCalled();
});

it("does not call the model when the paragraph split is not confirmed", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(false);
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Podziel rozdział 1 na akapity" }));
  expect(axios.post).not.toHaveBeenCalled();
});

it("explains a refused paragraph split with technical details", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(axios.post).mockRejectedValue({
    config: { method: "post", url: "/document/42/paragraphize_transcript" },
    response: { status: 409, data: { message: "Document has embeddings. Reopen it for editing before paragraphizing the transcript." } },
  });
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Podziel rozdział 1 na akapity" }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("Podział rozdziału 1 na akapity");
  expect(alert.textContent).toContain("Document has embeddings");
  expect(alert.textContent).toContain("Szczegóły techniczne");
});

it("starts a new paragraph where the server marks a paragraph start", async () => {
  mockApi({ "/document/42/chapter_sections": { sections: [
    { position: 1, title: "Wstęp", type: "TEMAT", sentence_count: 3, sentences: [
      { index: 1, text: "Pierwsze zdanie." }, { index: 2, text: "Drugie zdanie." },
      { index: 3, text: "Trzecie zdanie.", paragraph_start: true },
    ] },
  ] } });
  render(<MemoryRouter initialEntries={["/ner/42"]}><Routes><Route path="/ner/:id" element={<NerChapters />} /></Routes></MemoryRouter>);
  const chapter = await screen.findByRole("region", { name: "#1 Wstęp" });
  const breaks = chapter.querySelectorAll('div[aria-hidden="true"]');
  expect(breaks).toHaveLength(1);
  expect(breaks[0].nextElementSibling?.textContent).toContain("Trzecie zdanie.");
});

it("keeps working when the entity request fails", async () => {
  mockApi({ "/document/42/chapter_entities": new Error("boom") });
  await open();
  const chapter = await screen.findByRole("region", { name: "#1 Wstęp" });
  expect(await within(chapter).findByText("Nie udało się pobrać encji rozdziałów.")).toBeTruthy();
  expect(within(chapter).queryByText("Brak encji w tym rozdziale.")).toBeNull();
  expect(within(chapter).queryByText(/\d+ encji/)).toBeNull();
});

it("reports failed requests where the chapters would be, not above the page", async () => {
  mockApi({ "/document/42/chapter_sections": new Error("boom"), "/document/42/chapter_entities": new Error("boom") });
  render(<MemoryRouter initialEntries={["/ner/42"]}><Routes><Route path="/ner/:id" element={<NerChapters />} /></Routes></MemoryRouter>);
  const main = within(await screen.findByRole("main"));
  expect(await main.findByText("Nie udało się pobrać rozdziałów dokumentu.")).toBeTruthy();
  expect(await main.findByText("Nie udało się pobrać encji rozdziałów.")).toBeTruthy();
});

it("marks a chapter as noise and deletes only the entities found nowhere else", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  vi.mocked(axios.delete).mockResolvedValue({ data: { status: "success" } });
  const shared = { ...entities, sections: entities.sections.map(section => section.position !== 3 ? section : {
    ...section, entities: { ...emptyGroups, geogName: [{ id: 2, text: "Kijów", count: 1, variants: ["Kijów"], chapter_variants: ["Kijów"] }] },
  }) };
  mockApi({ "/document/42/chapter_entities": shared });
  await open();
  await waitFor(() => expect(within(screen.getByRole("region", { name: "#1 Wstęp" })).getByText("2 zdań · 2 encji")).toBeTruthy());
  fireEvent.click(screen.getByRole("button", { name: "Oznacz rozdział 1 jako szum" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/42/chapter_type", { position: 1, type: "SZUM" },
    { headers: { "x-api-key": "test-key" } }));
  await waitFor(() => expect(axios.delete).toHaveBeenCalledTimes(1));
  expect(axios.delete).toHaveBeenCalledWith("/website_entities/1",
    { headers: { "x-api-key": "test-key" }, data: { decision: "deleted", reason_code: "irrelevant" } });
});

it("marks a chapter as an advertisement the same way, with its own wording and type", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  vi.mocked(axios.delete).mockResolvedValue({ data: { status: "success" } });
  await open();
  await waitFor(() => expect(within(screen.getByRole("region", { name: "#1 Wstęp" })).getByText("2 zdań · 2 encji")).toBeTruthy());
  fireEvent.click(screen.getByRole("button", { name: "Oznacz rozdział 1 jako reklamę" }));
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("jako reklamę"));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/42/chapter_type", { position: 1, type: "REKLAMA" },
    { headers: { "x-api-key": "test-key" } }));
  await waitFor(() => expect(axios.delete).toHaveBeenCalled());
});

it("shows neither marking button on an advertisement chapter that was already marked", async () => {
  await open();
  const sponsor = within(screen.getByRole("region", { name: "#2 Sponsor" }));
  expect(sponsor.queryByRole("button", { name: /jako reklamę/ })).toBeNull();
});

it("restores a chapter marked as advertisement or noise to content, after a confirmation that warns about the entities", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  await open();
  // Only a skipped chapter offers it; a content chapter has the marking buttons instead.
  expect(within(screen.getByRole("region", { name: "#1 Wstęp" })).queryByRole("button", { name: /Przywróć rozdział/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Przywróć rozdział 2 jako treść" }));
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("Wykryj osoby, miejsca i obiekty"));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/42/chapter_type", { position: 2, type: "TEMAT" },
    { headers: { "x-api-key": "test-key" } }));
});

it("does not restore a chapter when the confirmation is declined", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(false);
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Przywróć rozdział 2 jako treść" }));
  expect(axios.post).not.toHaveBeenCalled();
});

it("opens the chip's action menu when a highlighted mention in the text is clicked", async () => {
  await open();
  const marks = [...document.querySelectorAll("mark")];
  fireEvent.click(marks[0]);
  expect(screen.getByTestId("mention-menu").textContent).toBe("persName:Donald Tusk:1");
  fireEvent.click(marks[1]);
  expect(screen.getByTestId("mention-menu").textContent).toBe("place:Kijów:2");
});

it("names the country of a verified place in its tooltip, also when the place is highlighted", async () => {
  Element.prototype.scrollIntoView = vi.fn();
  const [first, ...rest] = entities.sections;
  mockApi({ "/website_get": { title: "Film testowy", document_type: "youtube" } });
  const located = { ...first, entities: { ...first.entities, geogName: [
    { ...first.entities.geogName[0], display_name: "Kijów, Ukraina" },
  ] } };
  const base = vi.mocked(axios.get).getMockImplementation()!;
  vi.mocked(axios.get).mockImplementation(async (url, config) => url.endsWith("/chapter_entities")
    ? { data: { ...entities, sections: [located, ...rest] } } : base(url, config));
  await open();
  const title = () => [...document.querySelectorAll("mark")].find((mark) => mark.textContent === "Kijowie")?.getAttribute("title");
  expect(title()).toBe("Kijów - Ukraina (Miejsca)");
  fireEvent.click(screen.getByRole("button", { name: "pokaż Kijów" }));
  expect(title()).toBe("Kijów - Ukraina (Miejsca)");
});

it("marks one entity's mentions strongly after \"Podświetl w tekście\", even when its kind is filtered out", async () => {
  Element.prototype.scrollIntoView = vi.fn();
  await open();
  fireEvent.click(screen.getByLabelText("Miejsca"));
  expect(document.querySelector("mark")?.textContent).toBe("Tusk");
  fireEvent.click(screen.getByRole("button", { name: "pokaż Kijów" }));
  const marked = document.querySelector("[data-focus-mark]");
  expect(marked?.textContent).toBe("Kijowie");
  expect(screen.getByRole("status").textContent).toContain("Podświetlono w tekście: Kijów");
  expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /wyczyść/ }));
  expect(document.querySelector("[data-focus-mark]")).toBeNull();
});

it("shows what the region dictionary rewrote in each chapter, next to the channel glossary", async () => {
  mockApi({ "/document/42/transcript_corrections": {
    status: "success", author: "Kanał", pending_changes: 0,
    dictionaries: [{ country_slug: "kraj-jemen", country_name: "Jemen", rules: 16 }],
    applications: [
      { rule_id: 2, scope: "region", country_slug: "kraj-jemen", original_text: "Tais", replacement_text: "Taiz",
        chapter_position: 1, occurrences: 3, applied_at: null },
      { rule_id: 2, scope: "region", country_slug: "kraj-jemen", original_text: "Marip", replacement_text: "Marib",
        chapter_position: 3, occurrences: 1, applied_at: null },
    ],
  } });
  await open();
  const first = screen.getByRole("region", { name: "#1 Wstęp" });
  const note = await within(first).findByRole("note", { name: "Słownik regionu" });
  expect(note.textContent).toContain("Słownik regionu „Jemen” — w tym rozdziale zastosowano (1):");
  const list = within(note).getByRole("list", { name: "Zmiany słownika regionu w tym rozdziale" });
  expect(within(list).getByRole("listitem").textContent).toBe("Tais → Taiz ×3");
  // another chapter only sees its own changes
  const third = screen.getByRole("region", { name: "#3 Pusty" });
  const thirdNote = await within(third).findByRole("note", { name: "Słownik regionu" });
  const thirdList = within(thirdNote).getByRole("list", { name: "Zmiany słownika regionu w tym rozdziale" });
  expect(thirdList.textContent).toContain("Marip → Marib");
  expect(thirdList.textContent).not.toContain("Tais");
  // the collapsed list of the whole document still tells where the other change happened
  expect(thirdNote.textContent).toContain("Tais → Taiz ×3 (rozdz. 1)");
});

it("draws no region dictionary note for a document of no dictionary country", async () => {
  await open();
  expect(screen.queryByRole("note", { name: "Słownik regionu" })).toBeNull();
});

it("shows the channel name next to the document title", async () => {
  mockApi({ "/website_get": { title: "Film testowy", document_type: "youtube", byline: "Na Wschód od Bliskiego Wschodu" } });
  await open();
  expect(await screen.findByRole("link", { name: "Kanał: Na Wschód od Bliskiego Wschodu" })).toBeTruthy();
});

it("announces the channel glossary and what it repaired in this document", async () => {
  mockApi({ "/ner_channel_glossary/applications": {
    author: "Na Wschód od Bliskiego Wschodu",
    entries: [{ id: 1, canonical_name: "Pete Hegseth", aliases: ["He H"], fuzzy: true }],
    applications: [
      { original_text: "w Kijowie", replacement_text: "Kyiv", occurrences: 10 },
      { original_text: "Hekset", replacement_text: "Hegseth", occurrences: 10 },
    ],
  } });
  await open();
  const chapter = screen.getByRole("region", { name: "#1 Wstęp" });
  const note = await within(chapter).findByRole("note", { name: "Słownik kanału" });
  expect(note.textContent).toContain("Słownik kanału „Na Wschód od Bliskiego Wschodu”");
  expect(note.textContent).toContain("Pete Hegseth");
  // Only the phrase that occurs in this chapter is listed (one per line), with the count found here.
  const lines = within(note).getAllByRole("listitem");
  expect(lines).toHaveLength(1);
  expect(lines[0].textContent).toContain("w Kijowie → Kyiv ×1");
  expect(note.textContent).not.toContain("Hekset");
  expect(within(note).getByRole("link", { name: /Słownik kanału →/ }).getAttribute("href"))
    .toBe("/ner-glossary?author=Na%20Wsch%C3%B3d%20od%20Bliskiego%20Wschodu");
});

const glossaryApi = { "/ner_channel_glossary/applications": {
  author: "Kanał", entries: [{ id: 1, canonical_name: "Kyiv", aliases: [], fuzzy: false }],
  applications: [{ original_text: "w Kijowie", replacement_text: "Kyiv", occurrences: 3 }],
} };

it("shows the glossary name in the text with a tooltip naming the original, and can show the original", async () => {
  mockApi({
    "/website_get": { title: "Film testowy", document_type: "youtube", byline: "Kanał" },
    ...glossaryApi,
  });
  await open();
  const note = await within(screen.getByRole("region", { name: "#1 Wstęp" })).findByRole("note", { name: "Słownik kanału" });
  await waitFor(() => expect(sentenceBlock().textContent).not.toContain("w Kijowie"));
  const mark = Array.from(sentenceBlock().querySelectorAll("mark")).find((node) => node.textContent === "Kyiv") as HTMLElement;
  expect(mark).toBeTruthy();
  expect(mark.title).toContain("Ze słownika kanału „Kanał”");
  expect(mark.title).toContain("w tekście stoi „w Kijowie”, czytane jako „Kyiv”");
  fireEvent.click(within(note).getByLabelText(/Pokaż oryginalny tekst/));
  await waitFor(() => expect(sentenceBlock().textContent).toContain("w Kijowie"));
});

it("highlights a glossary phrase in the text from its button and keeps it in the address", async () => {
  mockApi(glossaryApi);
  await open();
  const note = await within(screen.getByRole("region", { name: "#1 Wstęp" })).findByRole("note", { name: "Słownik kanału" });
  expect(sentenceBlock().querySelector("mark[data-focus-mark]")).toBeNull();
  fireEvent.click(within(note).getByRole("button", { name: /Podświetl/ }));
  await waitFor(() => expect(sentenceBlock().querySelector("mark[data-focus-mark]")?.textContent).toBe("Kyiv"));
  expect(screen.getByRole("status").textContent).toContain("w Kijowie");
  fireEvent.click(within(note).getByRole("button", { name: /Wyczyść/ }));
  await waitFor(() => expect(sentenceBlock().querySelector("mark[data-focus-mark]")).toBeNull());
});

it("restores the glossary highlight from the address", async () => {
  mockApi(glossaryApi);
  render(<MemoryRouter initialEntries={["/ner/42?glossary=w%20Kijowie"]}><Routes><Route path="/ner/:id" element={<NerChapters />} /></Routes></MemoryRouter>);
  await screen.findByRole("region", { name: "#1 Wstęp" });
  await waitFor(() => expect(sentenceBlock().querySelector("mark[data-focus-mark]")?.textContent).toBe("Kyiv"));
});

it("hides the document-wide countries row on a single chapter but not on the whole-document view", async () => {
  await open();
  expect(screen.getByTestId("panel").getAttribute("data-hide-countries")).toBe("no");
  cleanup();
  render(<MemoryRouter initialEntries={["/ner/42/1"]}><Routes><Route path="/ner/:id/:chapter" element={<NerChapters />} /></Routes></MemoryRouter>);
  await screen.findByRole("region", { name: "#1 Wstęp" });
  expect(screen.getByTestId("panel").getAttribute("data-hide-countries")).toBe("yes");
});

it("says the glossary is empty for a channel without entries and hides the note without a channel", async () => {
  mockApi({ "/ner_channel_glossary/applications": { author: "Inny kanał", entries: [], applications: [] } });
  await open();
  expect((await screen.findAllByRole("note", { name: "Słownik kanału" }))[0].textContent).toContain("jest pusty");
  cleanup();
  mockApi();
  await open();
  expect(screen.queryByRole("note", { name: "Słownik kanału" })).toBeNull();
});

it("does not offer the noise button on chapters that are already skipped", async () => {
  await open();
  expect(within(screen.getByRole("region", { name: "#2 Sponsor" })).queryByRole("button", { name: /jako szum/ })).toBeNull();
});

const sentenceBlock = () => screen.getByRole("region", { name: "#1 Wstęp" }).querySelector("div[style*='line-height']") as HTMLElement;

it("adds an entity from a selected fragment through the context menu", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: { entity_text: "Obwód Kaliningradzki", mention_count: 1 } });
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "  Nic   więcej " } as Selection);
  fireEvent.contextMenu(sentenceBlock());
  const menu = screen.getByRole("menu", { name: "Dodaj encję z zaznaczenia" });
  fireEvent.change(within(menu).getByLabelText("Nazwa encji"), { target: { value: "Obwód Kaliningradzki" } });
  fireEvent.click(within(menu).getByRole("menuitem", { name: "📍 Miejsce" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith(
    "/document/42/entities/add_mention",
    { text: "Nic więcej", entity_type: "placeName", name: "Obwód Kaliningradzki" },
    { headers: { "x-api-key": "test-key" } },
  ));
  expect(await screen.findByText("Dodano „Obwód Kaliningradzki” (1×).")).toBeTruthy();
  expect(screen.queryByRole("menu")).toBeNull();
});

it("fixes a transcript slip from the selection: stores the rule and rewrites the document", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: { fields: { text: { changed: true } } } });
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => " Wina Burki na Faso " } as Selection);
  fireEvent.contextMenu(sentenceBlock());
  const menu = screen.getByRole("menu", { name: "Dodaj encję z zaznaczenia" });
  fireEvent.click(within(menu).getByRole("menuitem", { name: "✏️ Popraw błąd w transkrypcji" }));
  fireEvent.change(within(menu).getByLabelText("Poprawna wersja"), { target: { value: "Burkina Faso" } });
  fireEvent.click(within(menu).getByRole("button", { name: "✏️ Popraw w transkrypcji" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith(
    "/transcript_corrections",
    { pattern: "Wina Burki na Faso", replacement: "Burkina Faso", scope: "global" },
    { headers: { "x-api-key": "test-key" } },
  ));
  expect(axios.post).toHaveBeenCalledWith(
    "/transcript_corrections/apply", { document_id: 42, dry_run: false }, { headers: { "x-api-key": "test-key" } },
  );
  expect(await screen.findByText(/Poprawiono „Wina Burki na Faso” → „Burkina Faso”/)).toBeTruthy();
});

it("fixes a single word in this document only: no rule is stored", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: { fields: { text: { changed: true } } } });
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "Hutni" } as Selection);
  fireEvent.contextMenu(sentenceBlock());
  const menu = screen.getByRole("menu", { name: "Dodaj encję z zaznaczenia" });
  fireEvent.click(within(menu).getByRole("menuitem", { name: "✏️ Popraw błąd w transkrypcji" }));
  fireEvent.change(within(menu).getByLabelText("Poprawna wersja"), { target: { value: "Huti" } });
  fireEvent.click(within(menu).getByLabelText(/Tylko ten dokument/));
  fireEvent.click(within(menu).getByRole("button", { name: "✏️ Popraw w transkrypcji" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith(
    "/transcript_corrections/apply",
    { document_id: 42, dry_run: false, pattern: "Hutni", replacement: "Huti" },
    { headers: { "x-api-key": "test-key" } },
  ));
  expect(axios.post).not.toHaveBeenCalledWith("/transcript_corrections", expect.anything(), expect.anything());
  expect(await screen.findByText(/Poprawiono „Hutni” → „Huti”/)).toBeTruthy();
});

it("puts Kopiuj first in the selection menu", async () => {
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "Rzymianie" } as Selection);
  fireEvent.contextMenu(sentenceBlock());
  expect(screen.getAllByRole("menuitem")[0].textContent).toBe("📋 Kopiuj");
});

it("adds the selected spelling to the channel glossary", async () => {
  mockApi({ "/website_get": { title: "Film testowy", document_type: "youtube", byline: "Kanał X" } });
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "Rzymianie" } as Selection);
  fireEvent.contextMenu(sentenceBlock());
  const menu = screen.getByRole("menu", { name: "Dodaj encję z zaznaczenia" });
  fireEvent.click(within(menu).getByRole("menuitem", { name: "📖 Do słownika kanału" }));
  fireEvent.change(within(menu).getByLabelText("Nazwa w słowniku"), { target: { value: "Żydzi" } });
  fireEvent.click(within(menu).getByRole("button", { name: "📖 Dodaj do słownika" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith(
    "/ner_channel_glossary",
    { author: "Kanał X", canonical_name: "Żydzi", aliases: ["Rzymianie"], fuzzy: false },
    { headers: { "x-api-key": "test-key" } },
  ));
  expect(await screen.findByText(/Dodano do słownika kanału „Kanał X”: „Rzymianie” → „Żydzi”/)).toBeTruthy();
});

it("appends a second spelling to the existing glossary entry", async () => {
  mockApi({
    "/website_get": { title: "Film testowy", document_type: "youtube", byline: "Kanał X" },
    "/ner_channel_glossary": { entries: [{ id: 7, canonical_name: "Żydzi", aliases: ["Rzymianie"], fuzzy: false }] },
  });
  vi.mocked(axios.post).mockRejectedValue(Object.assign(new Error("409"), {
    isAxiosError: true, response: { status: 409, data: {} },
  }));
  vi.mocked(axios.isAxiosError).mockReturnValue(true);
  vi.mocked(axios.patch).mockResolvedValue({ data: { status: "success" } });
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "Rzymian" } as Selection);
  fireEvent.contextMenu(sentenceBlock());
  const menu = screen.getByRole("menu", { name: "Dodaj encję z zaznaczenia" });
  fireEvent.click(within(menu).getByRole("menuitem", { name: "📖 Do słownika kanału" }));
  fireEvent.change(within(menu).getByLabelText("Nazwa w słowniku"), { target: { value: "żydzi" } });
  fireEvent.click(within(menu).getByRole("button", { name: "📖 Dodaj do słownika" }));
  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith(
    "/ner_channel_glossary/7", { aliases: ["Rzymianie", "Rzymian"] }, { headers: { "x-api-key": "test-key" } },
  ));
});

it("copies the selected fragment from the context menu", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "  Nic   więcej " } as Selection);
  fireEvent.contextMenu(sentenceBlock());
  fireEvent.click(screen.getByRole("menuitem", { name: "📋 Kopiuj" }));
  await waitFor(() => expect(writeText).toHaveBeenCalledWith("Nic więcej"));
  await waitFor(() => expect(screen.queryByRole("menu", { name: "Dodaj encję z zaznaczenia" })).toBeNull());
});

it("copies debug data for selected text and keeps it available after closing the menu", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  const previousUrl = window.location.href;
  window.history.replaceState(null, "", "/ner/42");
  try {
    await open();
    vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "  Nic   więcej " } as Selection);
    fireEvent.contextMenu(sentenceBlock());
    const menu = screen.getByRole("menu", { name: "Dodaj encję z zaznaczenia" });
    const debug = within(menu).getByRole("menuitem", { name: "Dane do debug" });
    expect(within(menu).getAllByRole("menuitem").slice(-1)[0]).toBe(debug);
    fireEvent.click(debug);
    expect(screen.queryByRole("menu")).toBeNull();

    const dialog = within(screen.getByRole("dialog", { name: "Dane do debug" }));
    const text = [
      `Strona: ${window.location.href}`,
      "Dokument: 42",
      "Rozdział: 1 „Wstęp”",
      "Element: Zaznaczony tekst",
      "Nazwa elementu: Nic więcej",
    ].join("\n");
    const preview = dialog.getByRole("textbox") as HTMLTextAreaElement;
    expect(preview.value).toBe(text);
    expect(preview.readOnly).toBe(true);
    expect(await dialog.findByText("Skopiowano do schowka.")).toBeTruthy();
    expect(writeText).toHaveBeenCalledExactlyOnceWith(text);
    fireEvent.click(dialog.getByRole("button", { name: "Kopiuj" }));
    await waitFor(() => expect(dialog.getByRole("status").textContent).toBe("Skopiowano do schowka."));
    expect(writeText.mock.calls).toEqual([[text], [text]]);
    fireEvent.click(dialog.getByRole("button", { name: "Zamknij" }));
    expect(screen.queryByRole("dialog", { name: "Dane do debug" })).toBeNull();
  } finally {
    window.history.replaceState(null, "", previousUrl);
  }
});

it("searches the selected fragment in Google from the context menu", async () => {
  const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => " Hara   Bolsonaro " } as Selection);
  fireEvent.contextMenu(sentenceBlock());
  fireEvent.click(screen.getByRole("menuitem", { name: "🔍 Szukaj w Google" }));
  expect(openSpy).toHaveBeenCalledWith(
    "https://www.google.com/search?q=Hara%20Bolsonaro", "_blank", "noopener,noreferrer");
  await waitFor(() => expect(screen.queryByRole("menu", { name: "Dodaj encję z zaznaczenia" })).toBeNull());
});

it("explains that a selected fragment is already an entity", async () => {
  vi.mocked(axios.post).mockRejectedValue(Object.assign(new Error("409"), {
    isAxiosError: true,
    response: { status: 409, data: { code: "entity_exists", entity: { entity_text: "Kijów" } } },
  }));
  vi.mocked(axios.isAxiosError).mockReturnValue(true);
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "Kijowie" } as Selection);
  fireEvent.contextMenu(sentenceBlock());
  fireEvent.click(screen.getByRole("menuitem", { name: "👤 Osoba" }));
  expect((await screen.findByRole("alert")).textContent).toContain("To już encja „Kijów”");
});

it("shows a group of states with its members in the countries row and the tooltip", async () => {
  const withGroup = { ...entities, sections: entities.sections.map((section) => section.position !== 3 ? section : ({
    ...section, country_groups: [{ name: "Państwa bałtyckie", members: ["Litwa", "Łotwa", "Estonia"], variants: ["nazw własnych"], count: 1 }],
  })) };
  mockApi({ "/document/42/chapter_entities": withGroup });
  await open();
  const chapter = screen.getByRole("region", { name: "#3 Pusty" });
  const row = within(chapter).getByLabelText("Państwa rozdziału");
  expect(row.textContent).toContain("Państwa bałtyckie (Litwa, Łotwa, Estonia)");
  const mark = chapter.querySelector("mark") as HTMLElement;
  expect(mark.getAttribute("title")).toBe("Państwa bałtyckie (Państwa) — Obejmuje: Litwa, Łotwa, Estonia");
});


it("highlights hand-added events and products and hands their chips to the shared panel", async () => {
  const withManual = { ...entities, sections: entities.sections.map((section) => section.position !== 3 ? section : ({
    ...section, entities: { ...emptyGroups,
      eventName: [{ id: 77, text: "Bez", count: 1, variants: [] }],
      productName: [{ id: 78, text: "nazw", count: 1, variants: [] }] },
  })) };
  mockApi({ "/document/42/chapter_entities": withManual });
  await open();
  const chapter = screen.getByRole("region", { name: "#3 Pusty" });
  expect([...chapter.querySelectorAll("mark")].map((mark) => mark.getAttribute("title"))).toEqual([
    "Bez (Nazwy wydarzeń)", "nazw (Produkty i systemy)"]);
  // The page no longer draws its own event / product rows: the panel's chips (and menus) do.
  expect(within(chapter).queryByLabelText("Nazwy wydarzeń rozdziału")).toBeNull();
  expect(within(chapter).queryByLabelText("Produkty i systemy rozdziału")).toBeNull();
  expect(within(chapter).getByRole("button", { name: "opis Bez" })).toBeTruthy();
  expect(within(chapter).getByRole("button", { name: "scal nazw" })).toBeTruthy();
});

it("opens the event description dialog from the panel's event menu", async () => {
  const withEvent = { ...entities, sections: entities.sections.map((section) => section.position !== 3 ? section : ({
    ...section, entities: { ...emptyGroups, eventName: [{ id: 77, text: "Bez nazw", count: 1, variants: ["nazw własnych"] }] },
  })) };
  mockApi({ "/document/42/chapter_entities": withEvent });
  vi.mocked(axios.post).mockResolvedValue({ data: { description: "Opis.", sentences: [] } });
  await open();
  fireEvent.click(screen.getByRole("button", { name: "opis Bez nazw" }));
  expect(await screen.findByRole("dialog", { name: "Opis wydarzenia Bez nazw" })).toBeTruthy();
});

it("merges several spellings of a product into one entity under a chosen name", async () => {
  const withProduct = { ...entities, sections: entities.sections.map((section) => section.position !== 3 ? section : ({
    ...section, entities: { ...emptyGroups, productName: [{ id: 78, text: "Starlinek", count: 8, variants: [] }] },
  })) };
  mockApi({
    "/document/42/chapter_entities": withProduct,
    "/website_entities": { entities: { productName: [
      { id: 78, text: "Starlinek", count: 8 }, { id: 79, text: "Starlinka", count: 4 }, { id: 80, text: "Starling", count: 2 },
    ] } },
  });
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  await open();
  fireEvent.click(screen.getByRole("button", { name: "scal Starlinek" }));
  const form = await screen.findByRole("form", { name: "Scal produkty" });
  const submit = within(form).getByRole("button", { name: "Scal" }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  fireEvent.click(within(form).getByLabelText(/Starlinka/));
  fireEvent.click(within(form).getByLabelText(/Starling/));
  fireEvent.change(within(form).getByLabelText("Nazwa produktu po scaleniu"), { target: { value: "Starlink" } });
  fireEvent.click(submit);
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/document/42/products/merge",
    { entity_ids: [78, 79, 80], name: "Starlink" }, { headers: { "x-api-key": "test-key" } }));
});

it("drafts an event description with the LLM and stores it only after the reviewer saves", async () => {
  const withEvent = { ...entities, sections: entities.sections.map((section) => section.position !== 3 ? section : ({
    ...section, entities: { ...emptyGroups, eventName: [{ id: 77, text: "Bez nazw", count: 1, variants: ["nazw własnych"] }] },
  })) };
  mockApi({ "/document/42/chapter_entities": withEvent });
  vi.mocked(axios.post).mockResolvedValue({ data: { description: "Wspólne ćwiczenia.", sentences: ["Bez nazw własnych."] } });
  vi.mocked(axios.put).mockResolvedValue({ data: {} });
  await open();
  const chapter = screen.getByRole("region", { name: "#3 Pusty" });
  // Right click on the event mention in the text opens the dialog (no selection => no add-entity menu).
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "" } as Selection);
  fireEvent.contextMenu(chapter.querySelector("mark") as HTMLElement);
  const dialog = await screen.findByRole("dialog", { name: "Opis wydarzenia Bez nazw" });
  await waitFor(() => expect((within(dialog).getByLabelText("Opis wydarzenia") as HTMLTextAreaElement).value).toBe("Wspólne ćwiczenia."));
  expect(axios.post).toHaveBeenCalledWith("/website_entities/77/describe", {}, { headers: { "x-api-key": "test-key" } });
  expect(axios.put).not.toHaveBeenCalled();
  fireEvent.change(within(dialog).getByLabelText("Opis wydarzenia"), { target: { value: "Ćwiczenia Litwy, Polski i Francji." } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Zapisz" }));
  await waitFor(() => expect(axios.put).toHaveBeenCalledWith(
    "/website_entities/77/description", { description: "Ćwiczenia Litwy, Polski i Francji." }, { headers: { "x-api-key": "test-key" } }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("opens the event's action menu on a click on its mention in the text", async () => {
  const withEvent = { ...entities, sections: entities.sections.map((section) => section.position !== 3 ? section : ({
    ...section, entities: { ...emptyGroups, eventName: [{ id: 77, text: "Bez nazw", count: 1, variants: ["nazw własnych"] }] },
  })) };
  mockApi({ "/document/42/chapter_entities": withEvent });
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "" } as Selection);
  const chapter = screen.getByRole("region", { name: "#3 Pusty" });
  fireEvent.click(chapter.querySelector("mark") as HTMLElement);
  expect(screen.getByTestId("mention-menu").textContent).toBe("event:Bez nazw:77");
});

it.each([
  ["productName", "product"], ["ethnicGroup", "ethnicGroup"],
])("opens the action menu on a click on a %s mention in the text", async (group, kind) => {
  const withItem = { ...entities, sections: entities.sections.map((section) => section.position !== 3 ? section : ({
    ...section, entities: { ...emptyGroups, [group]: [{ id: 77, text: "Bez nazw", count: 1, variants: ["nazw własnych"] }] },
  })) };
  mockApi({ "/document/42/chapter_entities": withItem });
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "" } as Selection);
  fireEvent.click(screen.getByRole("region", { name: "#3 Pusty" }).querySelector("mark") as HTMLElement);
  expect(screen.getByTestId("mention-menu").textContent).toBe(`${kind}:Bez nazw:77`);
});

it("opens the minimal menu on a mention with no entity behind it", async () => {
  const withoutId = { ...entities, sections: entities.sections.map((section) => section.position !== 3 ? section : ({
    ...section, entities: { ...emptyGroups, eventName: [{ text: "Bez nazw", count: 1, variants: ["nazw własnych"] }] },
  })) };
  mockApi({ "/document/42/chapter_entities": withoutId });
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "" } as Selection);
  fireEvent.click(screen.getByRole("region", { name: "#3 Pusty" }).querySelector("mark") as HTMLElement);
  expect(screen.queryByTestId("mention-menu")).toBeNull();
  expect(screen.getByRole("menuitem", { name: "Dane do debug" })).toBeTruthy();
});

it("keeps the browser menu when nothing is selected", async () => {
  await open();
  vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "" } as Selection);
  expect(fireEvent.contextMenu(sentenceBlock())).toBe(true);
  expect(screen.queryByRole("menu")).toBeNull();
});


async function openChapter(position: number) {
  render(<MemoryRouter initialEntries={[`/ner/42/${position}`]}><Routes>
    <Route path="/ner/:id/:chapter" element={<NerChapters />} />
    <Route path="/ner/:id" element={<NerChapters />} />
  </Routes></MemoryRouter>);
  await waitFor(() => expect(screen.getAllByRole("region")).toHaveLength(1));
}

it("loads a single chapter with scoped requests and full navigation", async () => {
  await openChapter(2);
  expect(screen.getByRole("region", { name: "#2 Sponsor" })).toBeTruthy();
  const nav = screen.getByRole("navigation", { name: "Rozdziały" });
  expect(within(nav).getAllByRole("link")).toHaveLength(3);
  expect(within(nav).getByRole("link", { name: "#2 Sponsor" }).getAttribute("aria-current")).toBe("page");
  expect(screen.getByRole("link", { name: "← Poprzedni" }).getAttribute("href")).toBe("/ner/42/1");
  expect(screen.getByRole("link", { name: "Następny →" }).getAttribute("href")).toBe("/ner/42/3");
  expect(screen.getByRole("link", { name: "Wszystkie rozdziały" }).getAttribute("href")).toBe("/ner/42");
  for (const [url, config] of vi.mocked(axios.get).mock.calls) {
    if (/chapter_(sections|entities)$/.test(String(url))) expect(config?.params).toEqual({ position: 2 });
  }
  fireEvent.click(screen.getByRole("link", { name: "Następny →" }));
  await screen.findByRole("region", { name: "#3 Pusty" });
  expect(screen.queryByRole("link", { name: "Następny →" })).toBeNull();
});

it("refetches only scoped entities after a panel edit without reloading sentences", async () => {
  await openChapter(1);
  await waitFor(() => expect(entityCalls()).toHaveLength(2));
  expect(screen.queryByRole("link", { name: "← Poprzedni" })).toBeNull();
  vi.mocked(axios.get).mockClear();
  fireEvent.click(screen.getByRole("button", { name: "zmień encje" }));
  await waitFor(() => expect(entityCalls()).toHaveLength(1));
  const chapterCalls = vi.mocked(axios.get).mock.calls.filter(([url]) => /chapter_(sections|entities)$/.test(url));
  expect(chapterCalls).toEqual([
    ["/document/42/chapter_entities", { headers: { "x-api-key": "test-key" }, params: { position: 1 } }],
  ]);
  expect(screen.getAllByRole("region")).toHaveLength(1);
});

it("offers a whole-document / chapter switch in the panel header", async () => {
  await open();
  const group = screen.getByRole("group", { name: "Zakres widoku" });
  expect(within(group).getByRole("link", { name: "Cały dokument" }).getAttribute("aria-current")).toBe("page");
  expect(within(group).getByRole("link", { name: "Rozdział" }).getAttribute("href")).toMatch(/^\/ner\/42\/\d+$/);
});

it("switch in single-chapter mode marks the chapter and links back to the whole document", async () => {
  await openChapter(2);
  const group = screen.getByRole("group", { name: "Zakres widoku" });
  expect(within(group).getByRole("link", { name: "Cały dokument" }).getAttribute("href")).toBe("/ner/42");
  expect(within(group).getByRole("link", { name: "Rozdział 2" }).getAttribute("aria-current")).toBe("page");
});

it("links each card in the all-chapters view to chapter mode", async () => {
  await open();
  expect(screen.getAllByRole("link", { name: "Tylko ten rozdział →" }).map(link => link.getAttribute("href")))
    .toEqual(["/ner/42/1", "/ner/42/2", "/ner/42/3"]);
});


it.each([
  [2, "Scal rozdział 2 z poprzednim", 2, 1],
  [1, "Scal rozdział 1 z następnym", 2, 1],
  [3, "Scal rozdział 3 z poprzednim", 3, 2],
])("keeps a valid chapter after merging from %s", async (initial, button, merged, target) => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  await openChapter(initial as number);
  await waitFor(() => expect(entityCalls()).toHaveLength(2));
  const updated = sections.filter(section => section.position !== merged).map((section, index) => ({ ...section, position: index + 1 }));
  mockApi({ "/document/42/chapter_sections": { sections: updated } });
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
  vi.mocked(axios.get).mockClear();
  fireEvent.click(screen.getByRole("button", { name: button as string }));
  await waitFor(() => expect(screen.getByRole("navigation", { name: "Rozdziały" })
    .querySelector('[aria-current="page"]')?.getAttribute("href")).toBe(`/ner/42/${target}`));
  await waitFor(() => expect(entityCalls().some(([, config]) => (config?.params as { position?: number } | undefined)?.position === target)).toBe(true));
  expect(entityCalls().every(([, config]) => (config?.params as { position?: number } | undefined)?.position === target)).toBe(true);
  expect(screen.getAllByRole("region")).toHaveLength(1);
  expect(axios.post).toHaveBeenCalledWith("/document/42/merge_chapter", { position: merged }, { headers: { "x-api-key": "test-key" } });
});

it("fetches all entities lazily before marking noise and preserves shared entities", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  await openChapter(1);
  await waitFor(() => expect(entityCalls()).toHaveLength(2));
  const shared = entities.sections[0].entities.geogName;
  mockApi({ "/document/42/chapter_entities": { ...entities, sections: [
    entities.sections[0], entities.sections[1],
    { ...entities.sections[2], entities: { ...emptyGroups, geogName: shared } },
  ] } });
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
  vi.mocked(axios.delete).mockResolvedValue({ data: {} });
  vi.mocked(axios.get).mockClear();
  fireEvent.click(screen.getByRole("button", { name: "Oznacz rozdział 1 jako szum" }));
  await waitFor(() => expect(entityCalls()).toHaveLength(2));
  expect(entityCalls().map(([, config]) => config?.params)).toEqual([undefined, { position: 1 }]);
  expect(axios.delete).toHaveBeenCalledTimes(1);
  expect(axios.delete).toHaveBeenCalledWith("/website_entities/1", expect.anything());
});

it("shows preamble navigation at position zero", async () => {
  mockApi({ "/document/42/chapter_sections": { sections: [
    { position: 0, title: "", is_preamble: true, sentence_count: 1, sentences: [{ index: 1, text: "Preambuła." }] },
    ...sections,
  ] } });
  await openChapter(0);
  expect(screen.getByRole("region", { name: "Wstęp (przed pierwszym rozdziałem)" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: "← Poprzedni" })).toBeNull();
  expect(screen.getByRole("link", { name: "Następny →" }).getAttribute("href")).toBe("/ner/42/1");
  expect(entityCalls().every(([, config]) => (config?.params as { position?: number } | undefined)?.position === 0)).toBe(true);
});

it("keeps every chapter button in ONE bar at the top of the right-hand column", async () => {
  await open();
  const chapter = within(screen.getByRole("region", { name: "#1 Wstęp" }));
  const bar = chapter.getByLabelText("Przyciski rozdziału 1");
  const inBar = within(bar);
  for (const name of [/Uzupełnij brakujące opisy/, /Wykryj wydarzenia/, "Scal rozdział 1 z następnym",
    "Podziel rozdział 1 na akapity", "Oznacz rozdział 1 jako szum", "Oznacz rozdział 1 jako reklamę"]) {
    expect(inBar.getByRole("button", { name })).toBeTruthy();
  }
  expect(bar.style.flexWrap).toBe("wrap");
  // The bar is in the same column as the chips and the events panel, not in the chapter header row.
  expect(bar.parentElement).toBe(chapter.getByText(/^Wydarzenia z datą w rozdziale/).closest("div")?.parentElement);
});

it("runs the event detection of that chapter from the bar and keeps the events panel expanded", async () => {
  vi.mocked(axios.post).mockImplementation(async (url: string) => (
    String(url).endsWith("/chapter/1/detect_events")
      ? { data: { events: [], model: "m1", rejected_without_quote: 0, rejected_without_date: 0 } } : { data: {} }));
  await open();
  const chapter = within(screen.getByRole("region", { name: "#1 Wstęp" }));
  expect(chapter.getByText(/^Wydarzenia z datą w rozdziale/)).toBeTruthy();

  fireEvent.click(chapter.getByRole("button", { name: /Wykryj wydarzenia/ }));

  await waitFor(() => expect(vi.mocked(axios.post).mock.calls.some(([url]) => String(url).endsWith("/document/42/chapter/1/detect_events"))).toBe(true));
});

const datedEvent = (overrides: Record<string, unknown> = {}) => ({
  id: 5, date_text: "1938", event_date: "1938-09-30", event_date_end: null, description: "Układ w Monachium",
  anchor_quote: "Tusk był w Kijowie.", ignored: false, world_events: [], ...overrides,
});

it("backs the sentence quoted by a dated event with blue and keeps the entity marks on top", async () => {
  mockApi({ "/document/42/events": { events: [datedEvent()] } });
  await open();
  const chapter = within(screen.getByRole("region", { name: "#1 Wstęp" }));

  const backed = await waitFor(() => {
    const found = document.querySelector("[data-dated-event]");
    expect(found).toBeTruthy();
    return found as HTMLElement;
  });
  expect(backed.textContent).toContain("Tusk był w Kijowie.");
  expect(backed.getAttribute("title")).toContain("1938 — Układ w Monachium");
  // The person and the place inside the sentence keep their own marks.
  expect(within(backed).getByText("Tusk").tagName).toBe("MARK");
  expect(within(backed).getByText("Kijowie").tagName).toBe("MARK");
  // The other sentence of the chapter is not backed.
  expect(chapter.getByText("Nic więcej.").closest("[data-dated-event]")).toBeNull();

  // The kind filter switches the backdrop off.
  fireEvent.click(screen.getByRole("checkbox", { name: "Wydarzenia z datą" }));
  expect(document.querySelector("[data-dated-event]")).toBeNull();
});

it("does not back a sentence for an ignored dated event", async () => {
  mockApi({ "/document/42/events": { events: [datedEvent({ ignored: true })] } });
  await open();
  await screen.findAllByText(/^Wydarzenia z datą w rozdziale/);
  await waitFor(() => expect(vi.mocked(axios.get).mock.calls.some(([url]) => url === "/document/42/events")).toBe(true));
  expect(document.querySelector("[data-dated-event]")).toBeNull();
});

it("a skipped chapter keeps only its merge buttons in the header row", async () => {
  await open();
  const skipped = within(screen.getByRole("region", { name: "#2 Sponsor" }));
  expect(skipped.getByRole("button", { name: "Scal rozdział 2 z poprzednim" })).toBeTruthy();
  expect(skipped.queryByRole("button", { name: /Uzupełnij brakujące opisy|Wykryj wydarzenia/ })).toBeNull();
  expect(skipped.queryByLabelText("Przyciski rozdziału 2")).toBeNull();
});

it("shows an article without headings as one text, without the chapter navigation", async () => {
  mockApi({
    "/document/42/chapter_sections": { sections: [{ position: 0, title: "", type: "TEMAT", is_preamble: true,
      sentence_count: 1, sentences: [{ index: 1, text: "Tusk był w Kijowie." }] }] },
    "/website_get": { title: "Artykuł", document_type: "webpage" },
  });
  render(<MemoryRouter initialEntries={["/ner/42"]}><Routes><Route path="/ner/:id" element={<NerChapters />} /></Routes></MemoryRouter>);
  await screen.findByRole("region", { name: "Cały tekst" });
  expect(screen.getByRole("heading", { name: "Przegląd NER" })).toBeTruthy();
  expect(screen.queryByRole("navigation", { name: "Rozdziały" })).toBeNull();
  expect(screen.queryByRole("group", { name: "Zakres widoku" })).toBeNull();
  expect(screen.queryByLabelText("Tylko rozdziały z encjami")).toBeNull();
  expect(screen.queryByRole("link", { name: /Tylko ten rozdział/ })).toBeNull();
});

it("leaves the document-level entity list to the panel when the document has no plain text", async () => {
  const noText = Object.assign(new Error("400"), {
    isAxiosError: true, response: { status: 400, data: { message: "Document has no transcript text" } },
  });
  mockApi({ "/document/42/chapter_sections": noText, "/document/42/chapter_entities": noText });
  vi.mocked(axios.isAxiosError).mockReturnValue(true);
  render(<MemoryRouter initialEntries={["/ner/42"]}><Routes><Route path="/ner/:id" element={<NerChapters />} /></Routes></MemoryRouter>);
  expect(await screen.findByText(/Dokument nie ma zwykłego tekstu/)).toBeTruthy();
  expect(screen.queryByRole("list", { name: "Encje rozdziału" })).toBeNull();
  expect(screen.queryByText("Nie udało się pobrać encji rozdziałów.")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("runs a whole-document analysis chapter by chapter, skipping advertisement chapters", async () => {
  vi.stubGlobal("confirm", vi.fn(() => true));
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success" } });
  await open();
  const row = within(screen.getByRole("group", { name: "Akcje dla całego dokumentu" }));
  fireEvent.click(row.getByRole("button", { name: /Oceń ton/ }));
  await screen.findByText(/Ocena tonu: gotowe rozdziały 2 z 2/);
  expect(vi.mocked(axios.post).mock.calls.map(([url, body]) => [url, body])).toEqual([
    ["/document/42/chapter/1/detect_tone", { numbering: "editor" }],
    ["/document/42/chapter/3/detect_tone", { numbering: "editor" }],
  ]);
});

it("does nothing when the whole-document analysis is not confirmed", async () => {
  vi.stubGlobal("confirm", vi.fn(() => false));
  await open();
  fireEvent.click(within(screen.getByRole("group", { name: "Akcje dla całego dokumentu" }))
    .getByRole("button", { name: /Wykryj wydarzenia/ }));
  expect(axios.post).not.toHaveBeenCalled();
});

it("asks for the model only after the PR button is clicked and posts on the explicit run button", async () => {
  const model = "openrouter/anthropic/claude-sonnet-5.5";
  mockApi({ "/document/42/pr_analysis": { latest_analysis: null, signals: [], input: {
    words: 5000, characters: 35000, sent_words: 4300, sent_characters: 30000,
    estimated_input_tokens: 11000, max_output_tokens: 4000,
  } }, "/pr_analysis/model": {
    default_model: model, models: [{ id: model, label: "Claude Sonnet 5.5", currency: "USD",
      input_price_per_million: "3", output_price_per_million: "15" }],
  } });
  vi.mocked(axios.post).mockResolvedValue({ data: {
    latest_analysis: { id: 2, model, created_at: "2026-12-22T11:00:00Z", reference_date: "2026-12-21",
      reference_date_source: "published_on", truncated: true,
      cost: { amount: "0.0125", currency: "USD", status: "estimated", prompt_tokens: 2000, completion_tokens: 900 } },
    signals: [],
  } });
  await open();
  const header = within(screen.getByRole("group", { name: "Akcje dla całego dokumentu" }));
  const button = header.getByRole("button", { name: "💰 Analiza działań PR" });
  expect(button.getAttribute("title"))
    .toBe("Drogi model do zadań specjalnych. Nie jest uruchamiany przez „Uruchom wszystkie analizy”.");
  expect(screen.queryByRole("button", { name: "Uruchom płatną analizę" })).toBeNull();
  await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(button);
  const run = screen.getByRole("button", { name: "Uruchom płatną analizę" });
  await waitFor(() => expect((run as HTMLButtonElement).disabled).toBe(false));
  expect(screen.getByText(/\$3 \/ \$15 za 1 mln tok\./)).toBeTruthy();
  expect(screen.getByRole("link", { name: "Podgląd i edycja promptu" }).getAttribute("href"))
    .toBe("/prompt-templates?variant=pr_analysis&document=42");
  expect(screen.getByText(/Tokeny wejściowe: ok\. 11.000/).textContent).toMatch(/limit odpowiedzi: 4.?000/);
  expect(screen.getByText(/Szacowany koszt/).textContent).toContain("wejście ok. 0.0330 USD, najwyżej ok. 0.0930 USD");
  expect(axios.post).not.toHaveBeenCalled();
  fireEvent.click(run);
  expect(axios.post).toHaveBeenCalledWith("/document/42/pr_analysis", { model }, { headers: { "x-api-key": "test-key" } });
  const result = within(await screen.findByRole("region", { name: "Wyniki analizy działań PR" }));
  expect(result.getByText(/nic nie znaleziono/)).toBeTruthy();
  expect(result.getByText("Tekst skrócono do 30 000 znaków.")).toBeTruthy();
  // A fresh run opens the section; it can be folded away like the other panels of the column.
  const section = result.getByText("Analiza działań PR (0)").closest("details")!;
  expect(section.open).toBe(true);
  expect(result.getByText(/Koszt: 0\.0125 USD \(szacunek\) · tokeny: 2000/)).toBeTruthy();
});

it("shows all PR signal kinds, keeps rejected signals behind a toggle, and records a decision", async () => {
  const technique = { id: 2, analysis_id: 8, kind: "technique", code: "reframing", quote: "Cytat techniki",
    details: { who: "Rzecznik", explanation: "Zmienia temat." }, status: "proposed" };
  mockApi({ "/document/42/pr_analysis": {
    latest_analysis: { id: 8, model: "Sonnet", created_at: "2026-12-22T11:00:00Z",
      reference_date: "2026-12-21", reference_date_source: "ingested_at", prompt_version: "pr_analysis-v3" },
    signals: [
      { id: 1, analysis_id: 8, kind: "version_conflict", status: "confirmed",
        details: { act: "Zmiana decyzji", versions: [
          { actor: "Osoba A", quote: "Cytat pierwszej wersji" },
          { actor: "Osoba B", quote: "Cytat drugiej wersji" },
        ] } },
      technique,
      { id: 3, analysis_id: 8, kind: "absent_actor", status: "proposed", quote: "Cytat o królu",
        details: { person: "Jan III", qid: "Q53453", died: "1696-06-17", reference_date: "2026-12-21" } },
      { ...technique, id: 4, status: "rejected", quote: "Odrzucony cytat" },
    ],
  } });
  vi.mocked(axios.patch).mockResolvedValue({ data: { signal: { ...technique, status: "rejected" } } });
  await open();
  const result = within(await screen.findByRole("region", { name: "Wyniki analizy działań PR" }));
  expect(result.getByRole("link", { name: "Prompt: pr_analysis-v3" }).getAttribute("href"))
    .toBe("/prompt-templates?variant=pr_analysis&document=42&version=pr_analysis-v3");
  expect(result.getByText("Cytat pierwszej wersji")).toBeTruthy();
  expect(result.getByText("Cytat drugiej wersji")).toBeTruthy();
  expect(result.getByText("Zmiana ramy")).toBeTruthy();
  expect(result.getByText(/Data śmierci: 1696-06-17 · Data odniesienia: 2026-12-21/)).toBeTruthy();
  expect(result.getByRole("link", { name: "Sprawdź dopasowanie w Wikidanych (Q53453)" }).getAttribute("href"))
    .toBe("https://www.wikidata.org/wiki/Q53453");
  expect(result.queryByText("Odrzucony cytat")).toBeNull();
  const item = result.getByText("Cytat techniki").closest("li")!;
  fireEvent.click(within(item).getByRole("button", { name: "Odrzuć" }));
  expect(axios.patch).toHaveBeenCalledWith(
    "/pr_signals/2", { status: "rejected" }, { headers: { "x-api-key": "test-key" } },
  );
  fireEvent.click(await screen.findByRole("checkbox", { name: "Pokaż odrzucone (2)" }));
  expect(result.getByText("Odrzucony cytat")).toBeTruthy();
});

it("runs all analyses with one request per content chapter and excludes PR analysis", async () => {
  vi.stubGlobal("confirm", vi.fn(() => true));
  vi.mocked(axios.post).mockResolvedValue({
    data: { llm_calls: 1, events_found: 2, geopolitics_proposed: 1, incomplete: [], warnings: [] },
  });
  await open();
  expect(screen.getByRole("button", { name: "💰 Analiza działań PR" })).toBeTruthy();
  fireEvent.click(within(screen.getByRole("group", { name: "Akcje dla całego dokumentu" }))
    .getByRole("button", { name: "Uruchom wszystkie analizy" }));
  await screen.findByText(/zapytania do modelu: 2/);
  // Periods come before NER; countries and NER belong to the whole document and run once.
  expect(vi.mocked(axios.post).mock.calls.map(([url]) => url)).toEqual([
    "/document/42/chapter/1/detect_time_period",
    "/document/42/chapter/3/detect_time_period",
    "/document/42/countries/detect",
    "/website_entities",
    "/document/42/chapter/1/analyse_all",
    "/document/42/chapter/3/analyse_all",
  ]);
  expect(vi.mocked(axios.post).mock.calls[2][1]).toEqual({ trigger: "combined_analysis" });
  expect(vi.mocked(axios.post).mock.calls[3][1]).toEqual({ id: "42" });
});

it("previews the backend plan and confirms it before enqueueing", async () => {
  const url = "/document/42/analysis_progress/finish";
  const plan = [
    { analysis: "events", label: "Wydarzenia", chapters: [1, 3] },
    { analysis: "geopolitics", label: "Geopolityka", chapters: [3] },
  ];
  mockApi({ [url]: { count: 3, job: null } });
  const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValue(true);
  vi.stubGlobal("confirm", confirm);
  vi.mocked(axios.post).mockResolvedValueOnce({ data: { plan } }).mockResolvedValueOnce({ data: { plan } })
    .mockResolvedValueOnce({ data: { job_id: "job-42", status: "queued" } });
  await open();
  const button = await screen.findByRole("button", { name: "Dokończ brakujące analizy (3)" });
  fireEvent.click(button);
  await waitFor(() => expect(confirm).toHaveBeenCalledWith(expect.stringContaining(
    "Wydarzenia — rozdziały 1, 3\nGeopolityka — rozdziały 3",
  )));
  expect(vi.mocked(axios.post).mock.calls.map(([path, body]) => [path, body])).toEqual([[url, { dry_run: true }]]);
  await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(button);
  await waitFor(() => expect(axios.post).toHaveBeenLastCalledWith(url, { plan }, expect.anything()));
  expect(vi.mocked(axios.post).mock.calls.every(([path]) => path === url)).toBe(true);
});

it("restores active completion on entry and renders the outcome and charges together", async () => {
  const url = "/document/42/analysis_progress/finish";
  const event = { analysis: "events", label: "Wydarzenia", chapter: 1 };
  const geo = { analysis: "geopolitics", label: "Geopolityka", chapter: 3 };
  const success = { ...event, status: "succeeded" };
  mockApi({ [url]: { count: 0, job: { job_id: "job-42", status: "running",
    progress: { total: 2, outcomes: [success], current: geo } } } });
  await open();
  expect(await screen.findByText(/Dokańczanie analiz: 1 z 2.*Geopolityka, rozdział 3/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Dokończ brakujące/ })).toBeNull();

  mockApi({ [url]: { count: 1, job: { job_id: "job-42", status: "done", result: { total: 2,
    outcomes: [success, { ...geo, status: "failed", error: "Dostawca modelu nie odpowiedział." }],
    cost: { amounts: [{ amount: "0.001", currency: "USD" }], unknown_calls: 0 },
  } } } });
  fireEvent.focus(window);
  const summary = await screen.findByText(/udane: 1.*błędy: 1.*koszt: 0.001 USD/);
  fireEvent.click(summary);
  expect(screen.getByText("Geopolityka, rozdział 3 — Dostawca modelu nie odpowiedział.")).toBeTruthy();
  expect(screen.getByText("Wydarzenia, rozdział 1 — ukończono")).toBeTruthy();
  await screen.findByRole("button", { name: "Dokończ brakujące analizy (1)" });
});

it("goes on with the chapter analyses when country detection and NER fail", async () => {
  vi.stubGlobal("confirm", vi.fn(() => true));
  vi.mocked(axios.post).mockImplementation(async (url: string) => {
    if (url.endsWith("/countries/detect") || url.endsWith("/website_entities")) throw new Error("boom");
    return { data: { llm_calls: 1, events_found: 0, geopolitics_proposed: 0, incomplete: [], warnings: [] } };
  });
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Uruchom wszystkie analizy" }));
  expect(await screen.findByText(/gotowe rozdziały 2 z 2.*Państwa nie zostały wykryte.*NER nie został wykonany/)).toBeTruthy();
  expect(vi.mocked(axios.post).mock.calls.map(([url]) => url)).toEqual([
    "/document/42/chapter/1/detect_time_period",
    "/document/42/chapter/3/detect_time_period",
    "/document/42/countries/detect",
    "/website_entities",
    "/document/42/chapter/1/analyse_all",
    "/document/42/chapter/3/analyse_all",
  ]);
});

it("does not count an incomplete combined response as a finished chapter", async () => {
  vi.stubGlobal("confirm", vi.fn(() => true));
  vi.mocked(axios.post).mockResolvedValue({
    data: { llm_calls: 1, events_found: 0, geopolitics_proposed: 0, incomplete: ["events"], warnings: [] },
  });
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Uruchom wszystkie analizy" }));
  expect(await screen.findByText(/gotowe rozdziały 0 z 2.*do ponowienia: wydarzenia/)).toBeTruthy();
  expect(screen.queryByRole("link", { name: /Dalej: Chunki i embeddingi/ })).toBeNull();
});

it("lists the problems of a run and retries only those chapters", async () => {
  vi.stubGlobal("confirm", vi.fn(() => true));
  const finished = { llm_calls: 1, events_found: 1, geopolitics_proposed: 0, incomplete: [], issues: [], warnings: [] };
  vi.mocked(axios.post)
    .mockResolvedValueOnce({ data: {} })
    .mockResolvedValueOnce({ data: {} })
    .mockResolvedValueOnce({ data: { added: ["polska"] } })
    .mockResolvedValueOnce({ data: {} })
    .mockResolvedValueOnce({ data: finished })
    .mockResolvedValueOnce({ data: { ...finished, events_found: 0, incomplete: ["events"], issues: [{
      section: "events", reason: "wszystkie zaproponowane wydarzenia odrzucone przez walidację", fragment: 1,
      usage_log_id: 77, rejected_count: 1, rejected: [{ why: "nierozpoznana data", date_text: "we wtorek", quote: "q" }],
    }] } })
    .mockResolvedValue({ data: finished });
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Uruchom wszystkie analizy" }));
  const panel = await screen.findByRole("region", { name: "Problemy analizy" });
  expect(panel.textContent).toContain("Rozdział 3: do ponowienia: wydarzenia");
  expect(panel.textContent).toContain("/llm_usage/77/payload");
  expect(panel.textContent).toContain("Ponowienie zwykle da ten sam wynik");
  vi.mocked(axios.post).mockClear();
  fireEvent.click(within(panel).getByRole("button", { name: "Ponów problematyczne (1)" }));
  await screen.findByText(/gotowe rozdziały 1 z 1/);
  expect(vi.mocked(axios.post).mock.calls.map(([url]) => url)).toEqual(["/document/42/chapter/3/analyse_all"]);
  expect(screen.queryByRole("region", { name: "Problemy analizy" })).toBeNull();
});

it("detects offices of one chapter from the chapter button bar", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", items: [], warnings: [] } });
  await open();
  const bar = within(screen.getByLabelText("Przyciski rozdziału 1"));
  expect(bar.getByRole("button", { name: /Oceń okres historyczny/ })).toBeTruthy();
  fireEvent.click(bar.getByRole("button", { name: /Wykryj stanowiska/ }));
  await screen.findByText(/Wykrywanie stanowisk: gotowe rozdziały 1 z 1/);
  expect(axios.post).toHaveBeenCalledWith("/document/42/chapter/1/offices/detect", {}, expect.anything());
});

it("renames a chapter in place with a clear button and reloads the sections", async () => {
  mockApi();
  vi.mocked(axios.post).mockResolvedValue({ data: { chapter_list_updated: true } });
  await open();
  const sectionCalls = () => vi.mocked(axios.get).mock.calls.filter(([url]) => String(url).endsWith("/chapter_sections")).length;
  const before = sectionCalls();
  fireEvent.click(screen.getByRole("button", { name: "Zmień tytuł rozdziału 2" }));
  const input = screen.getByRole("textbox", { name: "Tytuł rozdziału 2" });
  expect((input as HTMLInputElement).value).toBe("Sponsor");
  fireEvent.click(screen.getByRole("button", { name: "Wyczyść" }));
  expect((input as HTMLInputElement).value).toBe("");
  expect((screen.getByRole("button", { name: "Zapisz" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(input, { target: { value: "Reklama banku" } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith(expect.stringMatching(/\/document\/42\/rename_chapter$/),
    { position: 2, title: "Reklama banku" }, expect.anything()));
  await waitFor(() => expect(sectionCalls()).toBe(before + 1));
  expect(screen.queryByRole("textbox", { name: "Tytuł rozdziału 2" })).toBeNull();
});

it("shows the text of a skipped chapter only on request", async () => {
  mockApi();
  await open();
  expect(screen.queryByText("Kup teraz.")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Pokaż treść rozdziału 2" }));
  expect(screen.getByText("Kup teraz.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Ukryj treść rozdziału 2" }));
  expect(screen.queryByText("Kup teraz.")).toBeNull();
});

it("highlights the wording about an unnamed informant and lets it be switched off", async () => {
  const anonymous = [{ ...sections[0], sentences: [{ index: 1, text: "Dwoje z tych anonimowych urzędników to potwierdza." }] }];
  mockApi({ "http://unused": {} });
  const base = vi.mocked(axios.get).getMockImplementation()!;
  vi.mocked(axios.get).mockImplementation(async (url: string, config) =>
    url.endsWith("/chapter_sections") ? { data: { sections: anonymous } } : base(url, config));
  await open();

  const mark = await screen.findByText("anonimowych urzędników", { selector: "mark" });
  expect(mark.getAttribute("title")).toContain("Anonimowe źródło");
  fireEvent.click(screen.getByRole("checkbox", { name: "Anonimowe źródła" }));
  expect(screen.queryByText("anonimowych urzędników", { selector: "mark" })).toBeNull();
});

it("backs and scrolls to the sentence a registry link quotes (?quote=), and only that one", async () => {
  mockApi();
  Element.prototype.scrollIntoView = vi.fn();
  const first = (sections[0].sentences as { text: string }[])[1].text;
  render(<MemoryRouter initialEntries={[`/ner/42?quote=${encodeURIComponent(first)}`]}><Routes><Route path="/ner/:id" element={<NerChapters />} /></Routes></MemoryRouter>);
  await screen.findByRole("region", { name: "#1 Wstęp" });
  await waitFor(() => expect(document.querySelectorAll("[data-source-quote]").length).toBe(1));
  expect(document.querySelector("[data-source-quote]")?.textContent).toContain(first.slice(0, 10));
  await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
});

it("renders a bold bullet list as separate lines without asterisks", async () => {
  mockApi({ "/document/42/chapter_sections": { sections: [{ position: 1, title: "Wstęp", type: "TEMAT", sentence_count: 1,
    sentences: [{ index: 1, text: "Fakty:\n\n* **Tusk był.**\n* **Nic więcej.**" }] }] } });
  await open();
  const region = screen.getByRole("region", { name: "#1 Wstęp" });
  await waitFor(() => expect(region.querySelectorAll("strong").length).toBeGreaterThan(1));
  expect(region.textContent).toContain("• Tusk był.\n• Nic więcej.");
  expect(region.textContent).not.toContain("**");
});

it("marks a country adjective weaker than a country and lists it in the countries row", async () => {
  const withAdjective = { ...entities, sections: entities.sections.map((section) => section.position !== 3 ? section : ({
    ...section, country_adjectives: [{ name: "Szwecja", variants: ["własnych"], count: 1 }],
  })) };
  mockApi({ "/document/42/chapter_entities": withAdjective });
  await open();
  const chapter = screen.getByRole("region", { name: "#3 Pusty" });
  expect(within(chapter).getByLabelText("Państwa rozdziału").textContent).toContain("Szwecja");
  const mark = chapter.querySelector("mark") as HTMLElement;
  expect(mark.getAttribute("title")).toBe("Szwecja (Państwa) — przymiotnik");
  expect(mark.style.borderBottom).toContain("dotted");
});

it("runs the persuasion analysis on request and offers a menu for each finding", async () => {
  const model = "openrouter/anthropic/claude-sonnet-5.5";
  const signal = { id: 7, analysis_id: 2, code: "converted_skeptic", quote: "Zdanie z cytatem.", signal_phrase: "zmieniając swoje stanowisko",
    status: "proposed", details: { who: "autor tekstu", thesis: "Teza.", explanation: "Wyjaśnienie.",
      support: "argument_in_text", support_quote: "Argument z tekstu." } };
  mockApi({ "/document/42/persuasion_analysis": { latest_analysis: null, signals: [], input: {
    words: 9000, characters: 60000, fragments: 2, estimated_input_tokens: 22000, max_output_tokens: 8000,
  } }, "/persuasion_analysis/model": {
    default_model: model, models: [{ id: model, label: "Claude Sonnet 5.5", currency: "USD",
      input_price_per_million: "3", output_price_per_million: "15" }],
  } });
  vi.mocked(axios.post).mockResolvedValue({ data: {
    latest_analysis: { id: 2, model, prompt_version: "persuasion_analysis-v1", created_at: "2027-01-02T11:00:00Z",
      fragments: 2, rejected_count: 0, cost: { amount: "0.02", currency: "USD", status: "known" } },
    signals: [signal, { ...signal, id: 8, code: "ad_hominem", status: "borderline",
      details: { ...signal.details, doubt: "Nie wiadomo, jaką tezę podważa." } }],
  } });
  vi.mocked(axios.patch).mockResolvedValue({ data: { signal: { ...signal, status: "confirmed" } } });
  await open();
  const header = within(screen.getByRole("group", { name: "Akcje dla całego dokumentu" }));
  const button = header.getByRole("button", { name: "💰 Techniki perswazji" });
  expect(button.getAttribute("title")).toContain("Nie jest uruchamiany przez „Uruchom wszystkie analizy”");
  await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(button);
  const run = screen.getByRole("button", { name: "Uruchom płatną analizę perswazji" });
  await waitFor(() => expect((run as HTMLButtonElement).disabled).toBe(false));
  expect(screen.getByText(/we fragmentach: 2/)).toBeTruthy();
  expect(screen.getByText(/Szacowany koszt/).textContent).toContain("najwyżej ok. 0.1860 USD");
  expect(axios.post).not.toHaveBeenCalled();
  fireEvent.click(run);
  const result = within(await screen.findByRole("region", { name: "Wyniki analizy technik perswazji" }));
  expect(result.getByText(/Techniki perswazji \(1\)/)).toBeTruthy();
  expect(result.getByText("Przypadki graniczne (1)").closest("details")?.open).toBe(false);
  expect(result.getByText("Wątpliwość: Nie wiadomo, jaką tezę podważa.")).toBeTruthy();
  expect(result.getAllByText("zmieniając swoje stanowisko")).toHaveLength(2);
  fireEvent.click(result.getByRole("button", { name: /Nawrócony sceptyk/ }));
  const menu = within(screen.getByRole("menu"));
  expect(menu.getAllByRole("menuitem").map((item) => item.textContent))
    .toEqual(["Pokaż w tekście", "Potwierdź", "Odrzuć", "Dane do debug"]);
  fireEvent.click(menu.getByRole("menuitem", { name: "Potwierdź" }));
  await waitFor(() => expect(result.getByText(/· Potwierdzony/)).toBeTruthy());
  expect(axios.patch).toHaveBeenCalledWith("/persuasion_signals/7", { status: "confirmed" }, { headers: { "x-api-key": "test-key" } });
});
