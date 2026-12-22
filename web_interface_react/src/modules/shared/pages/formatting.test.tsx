import axios from "axios";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Formatting from "./formatting";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});
vi.mock("../components/AnalysisProgressBar/analysisProgressBar", () => ({ default: () => <div data-testid="bar" /> }));

const open = () => render(
  <MemoryRouter initialEntries={["/formatting/42"]}>
    <Routes><Route path="/formatting/:id" element={<Formatting />} /></Routes>
  </MemoryRouter>);
const doc = (extra: object) => ({ data: { title: "Film", document_type: "youtube", ...extra } });

beforeEach(() => { vi.resetAllMocks(); });
afterEach(() => cleanup());

it("paragraphizes after a confirmation when the transcript has chapters", async () => {
  vi.mocked(axios.get).mockResolvedValue(doc({ text: "## Wstęp\n\nJeden blok tekstu." }));
  vi.mocked(axios.post).mockResolvedValue({ data: { paragraph_count: 3, chapter_count: 1, model_calls: 1 } });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Podziel transkrypcję na akapity (Bielik)" }));
  expect(await screen.findByText(/Gotowe: 3 akapitów w 1 rozdziałach/)).toBeTruthy();
  expect(vi.mocked(axios.post).mock.calls[0][0]).toBe("/document/42/paragraphize_transcript");
});

it("without chapters the split is disabled and points to the chapter boundaries page", async () => {
  vi.mocked(axios.get).mockResolvedValue(doc({ text: "Sam tekst bez nagłówków." }));
  open();
  const button = await screen.findByRole("button", { name: "Podziel transkrypcję na akapity (Bielik)" });
  expect((button as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByRole("link", { name: "Granice rozdziałów" }).getAttribute("href")).toBe("/chapters/42");
  expect(screen.queryByRole("button", { name: "Zastosuj spis treści jako rozdziały" })).toBeNull();
});

it("offers the outline as chapters when there are none and an outline exists", async () => {
  vi.mocked(axios.get).mockResolvedValue(doc({ text: "Sam tekst.", outline_md: "- temat" }));
  vi.mocked(axios.post).mockResolvedValue({ data: { chapter_count: 4, dropped: [], has_analysis_runs: false } });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Zastosuj spis treści jako rozdziały" }));
  await waitFor(() => expect(screen.getByText("Gotowe: 4 rozdziałów.")).toBeTruthy());
});
