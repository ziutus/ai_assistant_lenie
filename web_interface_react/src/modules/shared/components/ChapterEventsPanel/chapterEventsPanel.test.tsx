import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import axios from "axios";
import { MemoryRouter } from "react-router-dom";
import ChapterEventsPanel, { ChapterEventsDetectButton, withoutDateNote } from "./chapterEventsPanel";

vi.mock("axios");
const mocked = vi.mocked(axios, true);

afterEach(() => { cleanup(); vi.resetAllMocks(); });

const proposal = {
  date_text: "1 września 1939", event_date: "1939-09-01", event_date_end: null,
  description: "Atak na Polskę", anchor_quote: "1 września 1939 roku",
};

it("loads saved proposals of the chapter when opened", async () => {
  mocked.get.mockResolvedValue({ data: { events: [proposal] } });
  render(<ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />);


  expect(await screen.findByText(/Atak na Polskę/)).toBeTruthy();
  expect(mocked.get).toHaveBeenCalledWith(
    "http://api/document/5/events", expect.objectContaining({ params: { chapter_position: 2, include_ignored: 1 } }),
  );
});

it("lists registry events that cite the chapter even without a timeline proposal", async () => {
  mocked.get.mockResolvedValue({
    data: {
      events: [],
      registry_sources: [{
        id: 36, stance: "supports", anchor_quote: "wybrano przewodniczącego Knesetu",
        event: { id: 57, title: "Rozstrzygnięcie władzy w Izraelu", status: "proposed", event_date: "2026-11-01" },
      }],
    },
  });
  render(
    <MemoryRouter>
      <ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={11234} position={2} />
    </MemoryRouter>,
  );


  const link = await screen.findByRole("link", { name: /#57 Rozstrzygnięcie władzy w Izraelu/ });
  expect(link.getAttribute("href")).toBe("/world-events?id=57");
  expect(link.getAttribute("target")).toBe("_blank");
  expect(screen.getByText(/propozycja/)).toBeTruthy();
  expect(screen.getByText(/wybrano przewodniczącego Knesetu/)).toBeTruthy();
  expect(screen.queryByText(/Brak zapisanych propozycji/)).toBeNull();
  expect(await screen.findByText(/Wydarzenia z datą w rozdziale \(1\):/)).toBeTruthy();
});

it("detects events for this chapter only and lists the result", async () => {
  mocked.get.mockImplementation(async (url: string) => ({
    data: { events: url.endsWith("/events") && mocked.post.mock.calls.length > 0 ? [proposal] : [] },
  }));
  mocked.post.mockResolvedValue({
    data: { events: [proposal], model: "m1", rejected_without_quote: 1, rejected_without_date: 0 },
  });
  render(<ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />);

  fireEvent.click(await screen.findByRole("button", { name: /Wykryj wydarzenia/ }));

  await waitFor(() => expect(screen.getByText(/Atak na Polskę/)).toBeTruthy());
  expect(mocked.post.mock.calls[0][0]).toBe("http://api/document/5/chapter/2/detect_events");
  expect(screen.getByRole("status").textContent).toContain("1 wydarzeń");
});

it("sends the model chosen in the picker with the detection", async () => {
  mocked.get.mockImplementation(async (url: string) => {
    if (url.endsWith("/chapter_analysis/model")) {
      return {
        data: {
          default_model: "Bielik-11B-v3.0-Instruct", saved: false,
          models: [
            { id: "Bielik-11B-v3.0-Instruct", label: "Bielik 11B v3" },
            { id: "gemini-3.1-flash-lite", label: "Gemini 3.1 Flash Lite", input_price_per_million: "0.1", output_price_per_million: "0.4", currency: "USD" },
          ],
        },
      };
    }
    return { data: { events: [] } };
  });
  mocked.post.mockResolvedValue({ data: { events: [proposal], model: "gemini-3.1-flash-lite", rejected_without_quote: 0, rejected_without_date: 0 } });
  render(<ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />);

  const summary = await screen.findByText(/^Model wykrywania: /);
  const details = summary.closest("details") as HTMLDetailsElement;
  details.open = true;
  fireEvent(details, new Event("toggle"));
  await screen.findByRole("option", { name: /Gemini 3.1 Flash Lite/ });
  fireEvent.change(screen.getByLabelText("Model do analizy rozdziału"), { target: { value: "gemini-3.1-flash-lite" } });
  fireEvent.click(screen.getByRole("button", { name: /Wykryj wydarzenia/ }));

  await waitFor(() => expect(mocked.post).toHaveBeenCalled());
  expect(mocked.post.mock.calls[0][1]).toEqual({ model: "gemini-3.1-flash-lite" });
});

it("asks for the model's historical knowledge only when the box is ticked and reports the years it supplied", async () => {
  mocked.get.mockResolvedValue({ data: { events: [] } });
  mocked.post.mockResolvedValue({
    data: { events: [proposal], model: "m1", rejected_without_quote: 0, rejected_without_date: 0, knowledge_dates: 2 },
  });
  render(<ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />);

  fireEvent.click(await screen.findByRole("button", { name: /Wykryj wydarzenia/ }));
  await waitFor(() => expect(mocked.post).toHaveBeenCalledTimes(1));
  expect(mocked.post.mock.calls[0][1]).toEqual({});

  fireEvent.click(screen.getByLabelText(/Analogie historyczne/));
  fireEvent.click(screen.getByRole("button", { name: /Wykryj wydarzenia/ }));

  await waitFor(() => expect(mocked.post).toHaveBeenCalledTimes(2));
  expect(mocked.post.mock.calls[1][1]).toEqual({ knowledge: true });
  expect((await screen.findByRole("status")).textContent).toContain("2 lat ustalił model z własnej wiedzy");
});

const withId = { ...proposal, id: 77, world_events: [] };

const renderOpen = async () => {
  render(
    <MemoryRouter>
      <ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByRole("button", { name: /Do rejestru wydarzeń/ }));
};

const mockGets = (candidates: unknown[]) => {
  mocked.get.mockImplementation(async (url: string) => {
    if (url.endsWith("/events")) return { data: { events: [withId] } };
    if (url.endsWith("/geo_event_kinds")) {
      return { data: { kinds: [{ code: "other", label: "inne" }, { code: "market", label: "rynek" }] } };
    }
    if (url.endsWith("/world_events/candidates")) return { data: { candidates } };
    if (url.endsWith("/countries")) return { data: { countries: [{ id: 1, slug: "polska", name_pl: "Polska" }] } };
    if (url.endsWith("/geo_event_roles")) {
      return { data: { roles: [{ code: "location", label: "miejsce" }, { code: "actor", label: "sprawca" }] } };
    }
    return { data: {} };
  });
};

it("promotes a proposal under a corrected title and marks it as registered", async () => {
  mockGets([]);
  mocked.post.mockResolvedValue({ data: { created: true, event: { id: 9, title: "Nord Stream 2 wybuchł" } } });
  await renderOpen();

  const input = await screen.findByLabelText(/Tytuł wydarzenia/);
  fireEvent.change(input, { target: { value: "Nord Stream 2 wybuchł" } });
  const submit = screen.getByRole("button", { name: "Dodaj do rejestru" }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  expect(screen.getByText(/Wskaż kraj lub osobę/)).toBeTruthy();

  await screen.findByRole("option", { name: "Polska" });
  fireEvent.change(screen.getByLabelText("Kraj uczestnika"), { target: { value: "polska" } });
  fireEvent.click(screen.getByRole("button", { name: "Dodaj uczestnika" }));
  expect(screen.getByLabelText("Wybrani uczestnicy").textContent).toContain("Polska");
  expect(submit.disabled).toBe(false);
  fireEvent.click(submit);

  await waitFor(() => expect(screen.getByText(/W rejestrze wydarzeń/)).toBeTruthy());
  expect(mocked.post).toHaveBeenCalledWith(
    "http://api/document_events/77/to_world_event",
    { title: "Nord Stream 2 wybuchł", kind: "other", status: "confirmed", participants: [{ type: "country", ref: "polska", role: "location" }] },
    expect.anything(),
  );
});

it("lets the reviewer state that a new event has no country or person, then sends no participants", async () => {
  mockGets([]);
  mocked.post.mockResolvedValue({ data: { created: true, event: { id: 10, title: "Awaria CrowdStrike" } } });
  await renderOpen();

  fireEvent.change(await screen.findByLabelText(/Tytuł wydarzenia/), { target: { value: "Awaria CrowdStrike" } });
  const submit = screen.getByRole("button", { name: "Dodaj do rejestru" }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  fireEvent.click(screen.getByLabelText(/nie dotyczy żadnego kraju ani osoby/));
  expect(submit.disabled).toBe(false);
  fireEvent.click(submit);

  await waitFor(() => expect(mocked.post).toHaveBeenCalled());
  expect(mocked.post.mock.calls[0][1]).toEqual({ title: "Awaria CrowdStrike", kind: "other", status: "confirmed" });
});

it("attaches the proposal as a source of an existing event the reviewer confirms", async () => {
  mockGets([{ reason: "alias", score: 1, event: { id: 4, title: "Eksplozja Nord Stream", event_date: "2022-09-26" } }]);
  mocked.post.mockResolvedValue({ data: { created: false, event: { id: 4, title: "Eksplozja Nord Stream" } } });
  await renderOpen();

  fireEvent.click(await screen.findByRole("button", { name: /Sprawdź, czy już jest/ }));
  fireEvent.click(await screen.findByLabelText(/Tak, dodaj jako źródło: #4/));
  fireEvent.click(screen.getByRole("button", { name: "Dodaj jako źródło" }));

  await waitFor(() => expect(mocked.post).toHaveBeenCalled());
  expect(mocked.post.mock.calls[0][1]).toEqual({ event_id: 4 });
});

it("is always expanded: loads the chapter's proposals on its own, with a bold label and no toggle", async () => {
  mocked.get.mockResolvedValue({ data: { events: [proposal] } });
  render(<ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />);

  expect(await screen.findByText(/Atak na Polskę/)).toBeTruthy();
  const label = screen.getByText(/^Wydarzenia z datą w rozdziale \(1\):$/);
  expect(label.tagName).toBe("STRONG");
  expect(screen.queryByRole("button", { name: /Wydarzenia z datą w rozdziale/ })).toBeNull();
  expect(mocked.get).toHaveBeenCalledWith("http://api/document/5/events", expect.objectContaining({ params: { chapter_position: 2, include_ignored: 1 } }));
});

it("runs the detection when the host bumps detectSignal and has no button of its own then", async () => {
  mocked.get.mockImplementation(async (url: string) => ({
    data: { events: url.endsWith("/events") && mocked.post.mock.calls.length > 0 ? [proposal] : [] },
  }));
  mocked.post.mockResolvedValue({ data: { events: [proposal], model: "m1", rejected_without_quote: 0, rejected_without_date: 0 } });
  const onBusyChange = vi.fn();
  const { rerender } = render(
    <ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} detectSignal={0} onBusyChange={onBusyChange} />,
  );
  expect(screen.queryByRole("button", { name: /Wykryj wydarzenia/ })).toBeNull();
  expect(mocked.post).not.toHaveBeenCalled();

  rerender(<ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} detectSignal={1} onBusyChange={onBusyChange} />);

  expect(await screen.findByText(/Atak na Polskę/)).toBeTruthy();
  expect(mocked.post.mock.calls[0][0]).toBe("http://api/document/5/chapter/2/detect_events");
  expect(onBusyChange).toHaveBeenCalledWith(true);
  expect(onBusyChange).toHaveBeenLastCalledWith(false);
});

const studyProposal = {
  id: 91, world_events: [], date_text: "2015", event_date: "2015-01-01", event_date_end: "2015-12-31",
  description: "Badanie Sherry Towers i współautorów na temat efektu zarażania przemocą po masowych atakach.",
  anchor_quote: "badanie Towers",
};

it("turns a publication into an information source and removes it from the list", async () => {
  mocked.get.mockResolvedValue({ data: { events: [studyProposal] } });
  mocked.post.mockResolvedValue({ data: { status: "success", name: "Towers i in. (2015)", created: true } });
  render(
    <MemoryRouter>
      <ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />
    </MemoryRouter>,
  );

  fireEvent.click(await screen.findByRole("button", { name: /To źródło, nie wydarzenie/ }));
  const name = screen.getByLabelText(/Nazwa źródła/) as HTMLInputElement;
  expect(name.value.startsWith("Badanie Sherry Towers")).toBe(true);
  fireEvent.change(name, { target: { value: "Towers i in. (2015)" } });
  fireEvent.change(screen.getByLabelText(/Rodzaj źródła/), { target: { value: "study" } });
  fireEvent.click(screen.getByRole("button", { name: "Zamień na źródło" }));

  await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Towers i in. (2015)"));
  expect(mocked.post).toHaveBeenCalledWith(
    "http://api/document_events/91/to_information_source",
    { name: "Towers i in. (2015)", source_type: "study", role: "cited" },
    expect.anything(),
  );
  expect(screen.queryByText(/Badanie Sherry Towers i współautorów/)).toBeNull();
});

const pirates = {
  id: 55, world_events: [], date_text: "XIX wieku", event_date: "1801-01-01", event_date_end: "1900-12-31",
  description: "Okres, w którym używany był symbol piratów.", anchor_quote: "To jest symbol XIX wieku",
};

it("ignores a proposal that is no event, hides it and lets the reviewer restore it", async () => {
  mocked.get.mockResolvedValue({ data: { events: [pirates] } });
  mocked.post.mockResolvedValue({ data: { status: "success", id: 55, ignored: true } });
  render(
    <MemoryRouter>
      <ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />
    </MemoryRouter>,
  );

  fireEvent.click(await screen.findByRole("button", { name: /Ignoruj/ }));

  await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Zignorowano"));
  expect(mocked.post).toHaveBeenCalledWith("http://api/document_events/55/ignore", { ignored: true }, expect.anything());
  // hidden from the list, listed under "Zignorowane"
  expect(screen.queryByRole("button", { name: /Ignoruj/ })).toBeNull();
  expect(screen.getByText(/Zignorowane \(1\)/)).toBeTruthy();
  expect(screen.getByText(/Brak zapisanych propozycji/)).toBeTruthy();

  mocked.post.mockResolvedValue({ data: { status: "success", id: 55, ignored: false } });
  fireEvent.click(screen.getByRole("button", { name: /Przywróć/ }));

  await waitFor(() => expect(screen.getByRole("button", { name: /Ignoruj/ })).toBeTruthy());
  expect(mocked.post).toHaveBeenLastCalledWith("http://api/document_events/55/ignore", { ignored: false }, expect.anything());
  expect(screen.queryByText(/Zignorowane \(/)).toBeNull();
});

it("keeps dismissed proposals through a new detection and reports how many fragments it skipped", async () => {
  mocked.get.mockResolvedValue({ data: { events: [{ ...pirates, ignored: true }] } });
  mocked.post.mockResolvedValue({
    data: { events: [proposal], model: "m1", rejected_without_quote: 0, rejected_without_date: 0, skipped_ignored: 1 },
  });
  render(<ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />);
  await screen.findByText(/Zignorowane \(1\)/);

  fireEvent.click(screen.getByRole("button", { name: /Wykryj wydarzenia/ }));

  await waitFor(() => expect(screen.getByText(/Atak na Polskę/)).toBeTruthy());
  expect(screen.getByText(/Zignorowane \(1\)/)).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain("pominięto 1 zignorowanych");
});

it("does not offer the source conversion for an entry already in the registry", async () => {
  mocked.get.mockResolvedValue({
    data: { events: [{ ...studyProposal, world_events: [{ id: 3, title: "Wydarzenie" }] }] },
  });
  render(
    <MemoryRouter>
      <ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />
    </MemoryRouter>,
  );

  await screen.findByText(/Badanie Sherry Towers/);
  expect(screen.queryByRole("button", { name: /To źródło, nie wydarzenie/ })).toBeNull();
});

it("tells how many publications the detection stored as information sources", async () => {
  mocked.get.mockResolvedValue({ data: { events: [] } });
  mocked.post.mockResolvedValue({
    data: { events: [proposal], model: "m1", rejected_without_quote: 0, rejected_without_date: 0, publications_as_sources: 2 },
  });
  render(<ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} />);

  fireEvent.click(await screen.findByRole("button", { name: /Wykryj wydarzenia/ }));

  await waitFor(() => expect(screen.getByRole("status").textContent).toContain("2 publikacji zapisano jako źródła"));
});

it("exports the detect button for hosts that keep it among their own buttons", () => {
  const onClick = vi.fn();
  render(<ChapterEventsDetectButton onClick={onClick} />);
  fireEvent.click(screen.getByRole("button", { name: "🔎 Wykryj wydarzenia" }));
  expect(onClick).toHaveBeenCalledTimes(1);
});

it("fills the promote form from the model's proposal and sends it only after Dodaj", async () => {
  mockGets([]);
  const baseGet = mocked.get.getMockImplementation()!;
  mocked.get.mockImplementation(async (url: string, ...rest: unknown[]) => {
    if (url.endsWith("/world_events/participants/model")) {
      return { data: { default_model: "m-cheap", models: [{ id: "m-cheap", label: "Tani model" }] } };
    }
    if (url.endsWith("/country_suggestions")) return { data: { in_entry: [], in_document: [] } };
    return (baseGet as (u: string, ...r: unknown[]) => Promise<unknown>)(url, ...rest);
  });
  mocked.post.mockImplementation(async (url: string) => {
    if (url.endsWith("/suggest_participants")) {
      return {
        data: {
          proposal: {
            title: "Nord Stream 2 wybuchł", kind: "market", no_entities: false,
            participants: [{ ref: "polska", role: "actor", label: "Polska" }],
          },
          rejected: { unknown_country: 1 },
          usage: { llm_cost_amount: "0.0001", llm_cost_currency: "USD" },
        },
      };
    }
    return { data: { created: true, event: { id: 9, title: "Nord Stream 2 wybuchł" } } };
  });
  await renderOpen();

  fireEvent.click(await screen.findByRole("button", { name: /Zaproponuj \(LLM\)/ }));

  await waitFor(() => expect(screen.getByLabelText("Wybrani uczestnicy").textContent).toContain("Polska"));
  expect((screen.getByLabelText(/Tytuł wydarzenia/) as HTMLInputElement).value).toBe("Nord Stream 2 wybuchł");
  expect(mocked.post).toHaveBeenCalledWith(
    "http://api/document_events/77/suggest_participants", { model: "m-cheap" }, expect.anything(),
  );
  expect(screen.getByRole("status").textContent).toContain("Odrzucono 1");
  expect(mocked.post).toHaveBeenCalledTimes(1); // nothing is promoted before "Dodaj"

  fireEvent.click(screen.getByRole("button", { name: "Dodaj do rejestru" }));
  await waitFor(() => expect(mocked.post).toHaveBeenCalledTimes(2));
  expect(mocked.post.mock.calls[1][1]).toEqual({
    title: "Nord Stream 2 wybuchł", kind: "market", status: "confirmed", participants: [{ type: "country", ref: "polska", role: "actor" }],
  });
});

it("offers the countries of the entry and the document as buttons, selects none, and keeps the manual row folded after a proposal", async () => {
  mockGets([]);
  const baseGet = mocked.get.getMockImplementation()!;
  mocked.get.mockImplementation(async (url: string, ...rest: unknown[]) => {
    if (url.endsWith("/country_suggestions")) {
      return { data: { in_entry: [{ slug: "arabia-saudyjska", name: "Arabia Saudyjska" }], in_document: [{ slug: "wielka-brytania", name: "Wielka Brytania", mentions: 10 }] } };
    }
    return (baseGet as (u: string, ...r: unknown[]) => Promise<unknown>)(url, ...rest);
  });
  await renderOpen();

  const group = await screen.findByLabelText("Podpowiedziane kraje");
  expect(group.textContent).toContain("Arabia Saudyjska");
  expect(group.textContent).toContain("Wielka Brytania");
  expect(screen.queryByLabelText("Wybrani uczestnicy")).toBeNull(); // nothing pre-selected
  expect(screen.getByLabelText("Typ uczestnika")).toBeTruthy(); // no participants yet: manual row is open

  fireEvent.click(screen.getByRole("button", { name: "+ Arabia Saudyjska" }));
  expect(screen.getByLabelText("Wybrani uczestnicy").textContent).toContain("Arabia Saudyjska");
  expect(screen.queryByLabelText("Typ uczestnika")).toBeNull(); // folded once something is selected
  fireEvent.click(screen.getByRole("button", { name: /Dodaj kolejny kraj/ }));
  expect(screen.getByLabelText("Typ uczestnika")).toBeTruthy();
});

it("lets the reviewer change a role, report the model's mistake and copy the data", async () => {
  mockGets([]);
  const baseGet = mocked.get.getMockImplementation()!;
  mocked.get.mockImplementation(async (url: string, ...rest: unknown[]) => {
    if (url.endsWith("/world_events/participants/model")) {
      return { data: { default_model: "m-cheap", models: [{ id: "m-cheap", label: "Tani model" }] } };
    }
    if (url.endsWith("/geo_event_roles")) {
      return { data: { roles: [{ code: "location", label: "miejsce" }, { code: "affected", label: "dotknięty" }, { code: "subject", label: "podmiot" }] } };
    }
    if (url.endsWith("/country_suggestions")) return { data: { in_entry: [{ slug: "szwecja", name: "Szwecja" }], in_document: [] } };
    return (baseGet as (u: string, ...r: unknown[]) => Promise<unknown>)(url, ...rest);
  });
  mocked.post.mockImplementation(async (url: string) => {
    if (url.endsWith("/suggest_participants")) {
      return {
        data: {
          proposal: { title: "Spotkanie", kind: null, no_entities: false, participants: [{ ref: "szwecja", role: "location", label: "Szwecja" }] },
          rejected: {}, model: "m-cheap", prompt_version: "world_event_participants-builtin",
          response_text: "surowa odpowiedź", usage: { usage_log_ids: [5] },
        },
      };
    }
    return { data: { review_comment: "Szwecja nie jest miejscem" } };
  });
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
  await renderOpen();

  fireEvent.click(await screen.findByRole("button", { name: /Zaproponuj \(LLM\)/ }));
  fireEvent.change(await screen.findByLabelText("Rola: Szwecja"), { target: { value: "affected" } });
  fireEvent.change(screen.getByLabelText(/Co powinno być/), { target: { value: "Szwecja nie jest miejscem" } });
  fireEvent.click(screen.getByRole("button", { name: /Oznacz błąd analizy/ }));

  await waitFor(() => expect(mocked.post).toHaveBeenCalledTimes(2));
  expect(mocked.post.mock.calls[1][0]).toBe("http://api/document_events/77/review");
  expect(mocked.post.mock.calls[1][1]).toMatchObject({
    requested: true, comment: "Szwecja nie jest miejscem",
    analysis: {
      proposal: { model: "m-cheap", prompt_version: "world_event_participants-builtin", proposal: { participants: [{ role: "location" }] } },
      form: { title: "Spotkanie", participants: [{ ref: "szwecja", role: "affected" }] },
    },
  });

  fireEvent.click(screen.getByRole("button", { name: /Kopiuj dane dla agenta/ }));
  await waitFor(() => expect(writeText).toHaveBeenCalled());
  const report = writeText.mock.calls[0][0] as string;
  expect(report).toContain("#77");
  expect(report).toContain("Szwecja [szwecja] — dotknięty (affected)");
  expect(report).toContain("prompt world_event_participants-builtin, llm_usage 5");
  expect(report).toContain("Uwaga czytelnika: Szwecja nie jest miejscem");
  expect(report).not.toContain("x-api-key");
});

it("keeps the remark about the date source out of the event title", () => {
  expect(withoutDateNote("Spotkanie we Lwowie (rok ustalony z daty publikacji dokumentu, nie podany w tekście)"))
    .toBe("Spotkanie we Lwowie");
  expect(withoutDateNote("Szczyt (rok ustalony przez model z jego wiedzy, nie odczytany z tekstu)")).toBe("Szczyt");
  expect(withoutDateNote("Spotkanie (drugie)")).toBe("Spotkanie (drugie)");
});


it("shows a registry match inline and counts registry-only and timeline entries once each", async () => {
  const title = "Rok wyborczy w Polsce";
  mocked.get.mockResolvedValue({
    data: {
      events: [{
        id: 2629, date_text: "2027", event_date: "2027-01-01", event_date_end: "2027-12-31",
        date_precision: "year", description: title + ".", anchor_quote: "2027 to w Polsce rok wyborczy.",
        world_events: [{ id: 197, title }],
      }],
      registry_sources: [{
        id: 36, stance: "supports", anchor_quote: "Inny zapisany cytat.",
        event: { id: 57, title: "Inne wydarzenie", status: "confirmed" },
      }],
    },
  });
  render(
    <MemoryRouter>
      <ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={11423} position={0} />
    </MemoryRouter>,
  );

  const link = await screen.findByRole("link", { name: "#197 Rok wyborczy w Polsce" });
  expect(link.getAttribute("href")).toBe("/world-events?id=197");
  expect(link.closest("li")?.textContent).toContain("2027 to w Polsce rok wyborczy.");
  expect(screen.queryByRole("button", { name: /Do rejestru wydarzeń/ })).toBeNull();
  expect(screen.getByRole("button", { name: "Fragment dotyczy też innego wydarzenia" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "#57 Inne wydarzenie" })).toBeTruthy();
  expect(screen.getByText(/Wydarzenia z dat. w rozdziale \(2\):/)).toBeTruthy();
});

it("lists a registry event once and hides a passage contained in a longer one", async () => {
  const event = { id: 195, title: "Kryzys szwedzko-turecki", status: "proposed", event_date: null };
  mocked.get.mockResolvedValue({
    data: {
      events: [],
      registry_sources: [
        { id: 183, stance: "supports", anchor_quote: "doszło do spalenia Koranu", event },
        { id: 199, stance: "supports", anchor_quote: "Następnie doszło do spalenia Koranu.", event },
        { id: 200, stance: "supports", anchor_quote: "Inne zdanie o kryzysie.", event },
      ],
    },
  });
  render(
    <MemoryRouter>
      <ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={11423} position={0} />
    </MemoryRouter>,
  );

  expect(await screen.findAllByRole("link", { name: "#195 Kryzys szwedzko-turecki" })).toHaveLength(1);
  expect(screen.getAllByText(/spalenia Koranu/)).toHaveLength(1);
  expect(screen.getByText(/Następnie doszło do spalenia Koranu/)).toBeTruthy();
  expect(screen.getByText(/Inne zdanie o kryzysie/)).toBeTruthy();
  expect(screen.getByText(/Tylko do decyzji \(0\)/)).toBeTruthy();
});

it("lists timeline and registry entries in one chronological list and can narrow it to the undecided", async () => {
  const onMarksChange = vi.fn();
  const registry = (id: number, title: string, date: string | null) => ({
    id, stance: "supports", anchor_quote: `cytat ${title}`,
    event: { id, title, status: "confirmed", event_date: date, date_precision: "year" },
  });
  mocked.get.mockResolvedValue({
    data: {
      events: [
        { ...proposal, id: 1, description: "Wpis z 2015", event_date: "2015-01-01", world_events: [] },
        { ...proposal, id: 2, description: "Wpis z 2022", event_date: "2022-01-01", world_events: [{ id: 9, title: "W rejestrze" }] },
      ],
      registry_sources: [registry(5, "Bez daty", null), registry(6, "Z roku 2018", "2018-01-01")],
    },
  });
  render(
    <MemoryRouter>
      <ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} onMarksChange={onMarksChange} />
    </MemoryRouter>,
  );

  await screen.findByText(/Wpis z 2015/);
  const order = () => screen.getAllByRole("listitem").map((item) => (
    ["Wpis z 2015", "Z roku 2018", "Wpis z 2022", "Bez daty"].find((name) => item.textContent?.includes(name))
  ));
  expect(order()).toEqual(["Wpis z 2015", "Z roku 2018", "Wpis z 2022", "Bez daty"]);
  expect(onMarksChange.mock.lastCall?.[0].map((mark: { quote: string }) => mark.quote)).toContain("cytat Bez daty");

  fireEvent.click(screen.getByLabelText(/Tylko do decyzji \(1\)/));
  expect(order()).toEqual(["Wpis z 2015"]);
});

it("ignores a dated event from its dropdown menu", async () => {
  mocked.get.mockResolvedValue({ data: { events: [withId] } });
  mocked.post.mockResolvedValue({ data: {} });
  render(<MemoryRouter><ChapterEventsPanel apiUrl="http://api" apiKey="k" docId={5} position={2} /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Menu: Atak na Polskę" }));
  expect(screen.getByRole("menuitem", { name: "Do rejestru wydarzeń" })).toBeTruthy();
  fireEvent.click(screen.getByRole("menuitem", { name: "Ignoruj" }));
  await waitFor(() => expect(mocked.post).toHaveBeenCalledWith(
    "http://api/document_events/77/ignore", { ignored: true }, expect.anything()));
});
