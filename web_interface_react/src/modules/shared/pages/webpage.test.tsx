import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import axios from "axios";
import Webpage from "./webpage";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key", apiType: "Docker" }) };
});
vi.mock("../components/SharedInputs/sharedInputs", () => ({ default: ({ formik }: any) => (
  <input aria-label="Tytuł" value={formik.values.title} onChange={(e) => formik.setFieldValue("title", e.target.value)} />
) }));
vi.mock("../components/SharedInputs/InputsForAllExceptLink", () => ({ default: ({ formik, section }: any) =>
  section === "content" ? <textarea aria-label="Markdown" value={formik.values.text_md}
    onChange={(e) => formik.setFieldValue("text_md", e.target.value)} /> : null
}));
vi.mock("../components/ArticlePreparationPanel/articlePreparationPanel", () => ({ default: () => null }));
vi.mock("../components/DocumentLinksPanel/documentLinksPanel", () => ({ default: () => null }));
vi.mock("../components/DocumentImagesPanel/documentImagesPanel", () => ({ default: () => null }));

const document = { id: 11336, document_type: "webpage", title: "Artykuł", text_md: "Tekst artykułu",
  processing_status: "NEED_CLEAN_MD", content_locked: false };
let loadedDocument = document;

beforeEach(() => {
  vi.resetAllMocks();
  loadedDocument = document;
  vi.spyOn(console, "log").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.mocked(axios.get).mockImplementation(async (url) => ({ data: url === "/website_get" ? loadedDocument
    : url === "/website_get_next_to_correct" ? { next_type: "webpage", next_id: 7 }
    : { stages: [
      { key: "metadata", label: "Metadane", state: "todo", detail: "sprawdź metadane dokumentu", marked_at: null },
      { key: "cleanup", label: "Czyszczenie tekstu", state: "todo", detail: "Markdown wymaga sprawdzenia", marked_at: null },
      { key: "ner", label: "NER", state: "todo", blocked_reason: "Najpierw przygotuj tekst" },
      { key: "chunks", label: "Chunki", state: "todo", detail: "Brak chunków", marked_at: null },
    ] } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { message: "Zapisano" } });
  vi.mocked(axios.delete).mockResolvedValue({ data: {} });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function mount(content = false) {
  render(<MemoryRouter initialEntries={[content ? "/webpage/11336/content" : "/webpage/11336"]}><Routes>
    <Route path="/webpage/:id" element={<Webpage />} />
    <Route path="/webpage/:id/content" element={<Webpage key="content" content />} />
    <Route path="/chunks/11336" element={<div>Strona chunków</div>} />
    <Route path="/webpage/7" element={<div>Następny dokument</div>} />
  </Routes></MemoryRouter>);
}

it("marks metadata as done, without saving, when the unchanged form continues from the header", async () => {
  mount();
  await screen.findByRole("heading", { name: "Metadane · Artykuł" });
  const buttons = await screen.findAllByRole("button", { name: "Dalej: Czyszczenie tekstu →" });
  expect(buttons).toHaveLength(2);
  fireEvent.click(buttons[0]);

  await screen.findByLabelText("Markdown");
  expect(axios.post).not.toHaveBeenCalled();
  expect(axios.put).toHaveBeenCalledWith("/document/11336/analysis_progress/metadata", { done: true }, expect.anything());
});

it("offers the next step again at the bottom of the metadata screen, next to the save button", async () => {
  mount();
  await screen.findByRole("heading", { name: "Metadane · Artykuł" });
  const save = screen.getByRole("button", { name: "Zapisz metadane" });
  const bottom = (await screen.findAllByRole("button", { name: "Dalej: Czyszczenie tekstu →" }))[1];
  expect(save.closest("form")).toBe(bottom.closest("form"));
  expect(save.compareDocumentPosition(bottom) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.click(bottom);
  await screen.findByLabelText("Markdown");
});

it("saves edited metadata before the bottom button opens the next step", async () => {
  mount();
  fireEvent.change(await screen.findByLabelText("Tytuł"), { target: { value: "Zmieniony na dole" } });
  const buttons = await screen.findAllByRole("button", { name: "Zapisz i dalej: Czyszczenie tekstu →" });
  expect(buttons).toHaveLength(2);
  fireEvent.click(buttons[1]);

  await screen.findByLabelText("Markdown");
  expect(axios.post).toHaveBeenCalledWith("/website_save", {
    id: 11336, url: "", title: "Zmieniony na dole",
  }, expect.anything());
});

it("offers the content screen at the bottom of a text document's metadata screen", async () => {
  loadedDocument = { ...document, document_type: "text" };
  render(<MemoryRouter initialEntries={["/text/11336"]}><Routes>
    <Route path="/text/:id" element={<Webpage documentType="text" />} />
    <Route path="/text/:id/content" element={<div>Ekran treści</div>} />
  </Routes></MemoryRouter>);
  await screen.findByLabelText("Tytuł");
  const buttons = await screen.findAllByRole("button", { name: "Dalej: Treść →" });
  expect(buttons).toHaveLength(2);
  fireEvent.click(buttons[1]);
  await screen.findByText("Ekran treści");
});

it("saves only edited metadata before opening the cleanup screen", async () => {
  mount();
  const title = await screen.findByLabelText("Tytuł");
  await waitFor(() => expect((title as HTMLInputElement).value).toBe("Artykuł"));
  expect(screen.queryByLabelText("Markdown")).toBeNull();
  fireEvent.change(title, { target: { value: "Poprawiony tytuł" } });
  const cleanupStage = await screen.findByRole("button", { name: "Czyszczenie tekstu: do zrobienia" });
  expect(cleanupStage.getAttribute("title")).toContain("Otwiera ekran treści");
  fireEvent.click(cleanupStage);
  await screen.findByLabelText("Markdown");
  expect(screen.queryByLabelText("Tytuł")).toBeNull();
  expect((await screen.findByRole("button", { name: "Czyszczenie tekstu: do zrobienia" }))
    .getAttribute("aria-current")).toBe("step");
  expect(screen.queryByRole("button", { name: "Usuń dokument" })).toBeNull();
  expect(axios.post).toHaveBeenCalledTimes(1);
  expect(axios.post).toHaveBeenCalledWith("/website_save", {
    id: 11336, url: "", title: "Poprawiony tytuł",
  }, expect.anything());
  fireEvent.click(await screen.findByRole("button", { name: "Metadane: do zrobienia" }));
  await screen.findByLabelText("Tytuł");
});

it("saves metadata changes before marking the first workflow step as done", async () => {
  vi.mocked(axios.put).mockResolvedValue({ data: { stages: [
    { key: "metadata", label: "Metadane", state: "done", detail: "metadane sprawdzone", marked_at: "2026-12-16" },
  ] } });
  mount();
  await screen.findByRole("heading", { name: "Metadane · Artykuł" });
  const stage = await screen.findByRole("button", { name: "Metadane: do zrobienia" });
  expect(stage.getAttribute("aria-current")).toBe("step");
  fireEvent.change(screen.getByLabelText("Tytuł"), { target: { value: "Tytuł po przeglądzie" } });
  fireEvent.click(stage);
  fireEvent.click(screen.getByRole("button", { name: "Oznacz jako zrobione" }));

  await screen.findByRole("button", { name: "Metadane: zrobione" });
  expect(axios.post).toHaveBeenCalledWith("/website_save", {
    id: 11336, url: "", title: "Tytuł po przeglądzie",
  }, expect.anything());
  expect(axios.put).toHaveBeenCalledWith("/document/11336/analysis_progress/metadata", { done: true }, expect.anything());
  expect(vi.mocked(axios.post).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(axios.put).mock.invocationCallOrder[0]);
});

it("keeps the metadata step pending if saving the edited fields fails", async () => {
  vi.mocked(axios.post).mockRejectedValue(new Error("Zapis odrzucony"));
  mount();
  await screen.findByRole("heading", { name: "Metadane · Artykuł" });
  fireEvent.change(screen.getByLabelText("Tytuł"), { target: { value: "Tytuł po przeglądzie" } });
  fireEvent.click(await screen.findByRole("button", { name: "Metadane: do zrobienia" }));
  fireEvent.click(screen.getByRole("button", { name: "Oznacz jako zrobione" }));

  await screen.findByText("Nie udało się zapisać dokumentu: Zapis odrzucony");
  expect(screen.getByRole("button", { name: "Metadane: do zrobienia" })).toBeTruthy();
  expect(axios.put).not.toHaveBeenCalled();
});

it("approves the edited Markdown and moves on without generating chunks", async () => {
  mount(true);
  const markdown = await screen.findByLabelText("Markdown");
  await waitFor(() => expect((markdown as HTMLTextAreaElement).value).toBe("Tekst artykułu"));
  fireEvent.change(markdown, { target: { value: "Poprawiony Markdown" } });
  fireEvent.click(await screen.findByRole("button", { name: "Zatwierdź Markdown i dalej: Chunki →" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledTimes(1));
  expect(axios.post).toHaveBeenCalledWith("/website_save", {
    id: 11336, url: "", text_md: "Poprawiony Markdown", processing_status: "MD_SIMPLIFIED",
  }, expect.anything());
});

it("keeps Markdown on the cleanup screen when saving before navigation fails", async () => {
  mount(true);
  const markdown = await screen.findByLabelText("Markdown");
  await waitFor(() => expect((markdown as HTMLTextAreaElement).value).toBe("Tekst artykułu"));
  vi.mocked(axios.post).mockRejectedValue(new Error("Zapis odrzucony"));
  fireEvent.change(markdown, { target: { value: "Nie zgub tego" } });
  fireEvent.click(await screen.findByRole("button", { name: "Zatwierdź Markdown i dalej: Chunki →" }));
  await screen.findByText("Nie udało się zapisać dokumentu: Zapis odrzucony");
  expect(screen.queryByText("Strona chunków")).toBeNull();
  expect((markdown as HTMLTextAreaElement).value).toBe("Nie zgub tego");
});

it("offers deletion directly on the metadata screen and requires confirmation", async () => {
  mount();
  await screen.findByRole("heading", { name: "Metadane · Artykuł" });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  fireEvent.click(screen.getByRole("button", { name: "Usuń dokument" }));
  expect(axios.delete).not.toHaveBeenCalled();
  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByRole("button", { name: "Usuń dokument" }));
  await screen.findByText("Następny dokument");
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("Usunąć cały dokument „Artykuł”"));
  expect(axios.delete).toHaveBeenCalledWith("/website_delete", expect.objectContaining({ params: { id: 11336 } }));
});

it("can edit metadata with embeddings while the cleanup screen stays locked", async () => {
  loadedDocument = { ...document, content_locked: true };
  mount();
  const title = await screen.findByLabelText("Tytuł");
  await waitFor(() => expect((title as HTMLInputElement).value).toBe("Artykuł"));
  fireEvent.change(title, { target: { value: "Tytuł przy zablokowanej treści" } });
  fireEvent.click((await screen.findAllByRole("button", { name: "Zapisz i dalej: Czyszczenie tekstu →" }))[0]);
  await screen.findByText(/Treść i dane pochodne są zablokowane/);
  fireEvent.click(await screen.findByRole("button", { name: "Czyszczenie tekstu: do zrobienia" }));
  expect(screen.queryByRole("button", { name: /Zatwierdź Markdown/ })).toBeNull();
  expect(axios.post).toHaveBeenCalledTimes(1);
  expect(axios.post).toHaveBeenCalledWith("/website_save", {
    id: 11336, url: "", title: "Tytuł przy zablokowanej treści",
  }, expect.anything());
});
