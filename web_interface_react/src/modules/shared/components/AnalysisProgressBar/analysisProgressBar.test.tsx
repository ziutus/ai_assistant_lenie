import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import axios from "axios";
import { afterEach, expect, test, vi } from "vitest";
import AnalysisProgressBar from "./analysisProgressBar";

vi.mock("axios");
const mocked = vi.mocked(axios, true);

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const stage = (key: string, label: string, state: string, marked_at: string | null = null) =>
  ({ key, label, state, detail: "opis", marked_at });

test("shows the stages, highlights the first unfinished one and marks it by hand", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [
    stage("chapter_list", "Lista rozdziałów", "done"),
    stage("chapter_review", "Poprawienie rozdziałów", "todo"),
  ] } });
  mocked.put.mockResolvedValue({ data: { stages: [
    stage("chapter_list", "Lista rozdziałów", "done"),
    stage("chapter_review", "Poprawienie rozdziałów", "done", "2026-12-05T10:00:00"),
  ] } });
  render(<MemoryRouter><AnalysisProgressBar apiUrl="http://api" apiKey="k" docId="5" /></MemoryRouter>);

  const step = await screen.findByRole("button", { name: "Poprawienie rozdziałów: do zrobienia" });
  expect(step.getAttribute("aria-current")).toBe("step");
  fireEvent.click(step);
  fireEvent.click(screen.getByRole("button", { name: "Oznacz jako zrobione" }));

  expect(await screen.findByRole("button", { name: "Cofnij oznaczenie" })).toBeTruthy();
  expect(mocked.put.mock.calls[0].slice(0, 2)).toEqual(
    ["http://api/document/5/analysis_progress/chapter_review", { done: true }]);
});

test("on the NER review it links to the editor and reloads after an analysis", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [stage("formatting", "Formatowanie transkrypcji", "todo")] } });
  render(<MemoryRouter><AnalysisProgressBar apiUrl="http://api" apiKey="k" docId="5" editorPath="/youtube/5" onNerPage /></MemoryRouter>);

  fireEvent.click(await screen.findByRole("button", { name: "Formatowanie transkrypcji: do zrobienia" }));
  expect(screen.getByRole("link").getAttribute("href")).toBe("/youtube/5");

  window.dispatchEvent(new Event("lenie:analysis-changed"));
  expect(mocked.get).toHaveBeenCalledTimes(2);
});

test("clicking the spellcheck stage goes straight to its page; on that page it opens the detail", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [stage("spellcheck", "Błędy transkrypcji", "todo")] } });
  const bar = (spellcheckPage: boolean) => (
    <MemoryRouter initialEntries={["/ner/5"]}>
      <Routes>
        <Route path="/ner/:id" element={<AnalysisProgressBar apiUrl="http://api" apiKey="k" docId="5" onNerPage={!spellcheckPage} onSpellcheckPage={spellcheckPage} />} />
        <Route path="/spellcheck/:id" element={<div>strona błędów transkrypcji</div>} />
      </Routes>
    </MemoryRouter>);
  const view = render(bar(false));
  fireEvent.click(await screen.findByRole("button", { name: "Błędy transkrypcji: do zrobienia" }));
  expect(await screen.findByText("strona błędów transkrypcji")).toBeTruthy();
  view.unmount();

  render(bar(true));
  fireEvent.click(await screen.findByRole("button", { name: "Błędy transkrypcji: do zrobienia" }));
  expect(screen.getByRole("button", { name: "Oznacz jako zrobione" })).toBeTruthy();
});

test("chunk stages link to the chunk review, except on that page", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [stage("chunks", "Chunki", "todo")] } });
  const view = render(<MemoryRouter><AnalysisProgressBar apiUrl="http://api" apiKey="k" docId="5" /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Chunki: do zrobienia" }));
  expect(screen.getByRole("link").getAttribute("href")).toBe("/chunks/5");

  view.rerender(<MemoryRouter><AnalysisProgressBar apiUrl="http://api" apiKey="k" docId="5" editorPath="/youtube/5" onChunksPage /></MemoryRouter>);
  expect(screen.queryByRole("link")).toBeNull();
});
