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
vi.mock("../components/SharedInputs/InputsForAllExceptLink", () => ({ default: () => null }));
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
      { key: "cleanup", label: "Czyszczenie tekstu", state: "todo", detail: "Markdown wymaga sprawdzenia", marked_at: null },
      { key: "ner", label: "NER", state: "todo", blocked_reason: "Najpierw przygotuj tekst" },
      { key: "chunks", label: "Chunki", state: "todo", detail: "Brak chunków", marked_at: null },
    ] } }));
  vi.mocked(axios.post).mockResolvedValue({ data: { message: "Zapisano" } });
  vi.mocked(axios.delete).mockResolvedValue({ data: {} });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

async function mount() {
  render(<MemoryRouter initialEntries={["/webpage/11336"]}><Routes>
    <Route path="/webpage/:id" element={<Webpage />} />
    <Route path="/chunks/11336" element={<div>Strona chunków</div>} />
    <Route path="/webpage/7" element={<div>Następny dokument</div>} />
  </Routes></MemoryRouter>);
  await waitFor(() => expect((screen.getByLabelText("Tytuł") as HTMLInputElement).value).toBe("Artykuł"));
  await waitFor(() => expect((screen.getByRole("button", { name: "Zapisz" }) as HTMLButtonElement).disabled).toBe(false));
}

it("approves the edited Markdown from its stage without generating chunks or navigating", async () => {
  await mount();
  expect(screen.queryByRole("button", { name: /i przejdź do chunków/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "Usuń" })).toBeNull();
  fireEvent.change(screen.getByLabelText("Tytuł"), { target: { value: "Poprawiony tytuł" } });
  fireEvent.click(await screen.findByRole("button", { name: "Czyszczenie tekstu: do zrobienia" }));
  expect(screen.queryByRole("button", { name: "Oznacz jako zrobione" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Zatwierdź Markdown" }));
  await screen.findByText("Zapisano");
  expect(axios.post).toHaveBeenCalledTimes(1);
  expect(axios.post).toHaveBeenCalledWith("/website_save", expect.objectContaining({
    title: "Poprawiony tytuł", text_md: "Tekst artykułu", processing_status: "MD_SIMPLIFIED",
  }), expect.anything());
  expect(screen.queryByText("Strona chunków")).toBeNull();
});

it.each(["Chunki: do zrobienia", "Zapisz i dalej: Chunki →"])("saves pending edits via %s without approving Markdown", async (action) => {
  await mount();
  fireEvent.change(screen.getByLabelText("Tytuł"), { target: { value: "Nowy tytuł" } });
  fireEvent.click(await screen.findByRole("button", { name: action }));
  await screen.findByText("Strona chunków");
  expect(axios.post).toHaveBeenCalledTimes(1);
  expect(vi.mocked(axios.post).mock.calls[0][1]).toMatchObject({ title: "Nowy tytuł" });
  expect(vi.mocked(axios.post).mock.calls[0][1]).not.toHaveProperty("processing_status");
});

it("keeps edits on the page and reports the error when saving before navigation fails", async () => {
  await mount();
  vi.mocked(axios.post).mockRejectedValue(new Error("Zapis odrzucony"));
  fireEvent.change(screen.getByLabelText("Tytuł"), { target: { value: "Nie zgub tego" } });
  fireEvent.click(await screen.findByRole("button", { name: "Zapisz i dalej: Chunki →" }));
  await screen.findByText("Nie udało się zapisać dokumentu: Zapis odrzucony");
  expect(screen.queryByText("Strona chunków")).toBeNull();
  expect((screen.getByLabelText("Tytuł") as HTMLInputElement).value).toBe("Nie zgub tego");
});

it("deletes from More only after confirmation, then opens the next document", async () => {
  await mount();
  fireEvent.click(screen.getByText("Więcej"));
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  fireEvent.click(screen.getByRole("button", { name: "Usuń dokument" }));
  expect(axios.delete).not.toHaveBeenCalled();
  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByRole("button", { name: "Usuń dokument" }));
  await screen.findByText("Następny dokument");
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("Usunąć cały dokument „Artykuł”"));
  expect(axios.delete).toHaveBeenCalledWith("/website_delete", expect.objectContaining({ params: { id: 11336 } }));
});

it("does not write or offer approval when navigating a locked document", async () => {
  loadedDocument = { ...document, content_locked: true };
  // The disabled save belongs to the locked fieldset; wait for the stage instead.
  render(<MemoryRouter initialEntries={["/webpage/11336"]}><Routes>
    <Route path="/webpage/:id" element={<Webpage />} />
    <Route path="/chunks/11336" element={<div>Strona chunków</div>} />
  </Routes></MemoryRouter>);
  const stage = await screen.findByRole("button", { name: "Czyszczenie tekstu: do zrobienia" });
  await waitFor(() => expect((stage as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(stage);
  expect(screen.queryByRole("button", { name: "Zatwierdź Markdown" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Chunki: do zrobienia" }));
  await screen.findByText("Strona chunków");
  expect(axios.post).not.toHaveBeenCalled();
});
