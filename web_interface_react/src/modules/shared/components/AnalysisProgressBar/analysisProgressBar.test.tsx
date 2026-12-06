import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import axios from "axios";
import { afterEach, expect, test, vi } from "vitest";
import AnalysisProgressBar from "./analysisProgressBar";
import type { AnalysisPage } from "../../utils/analysisProgress";

vi.mock("axios");
const mocked = vi.mocked(axios, true);

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const stage = (key: string, label: string, state: string, marked_at: string | null = null) =>
  ({ key, label, state, detail: "opis", marked_at });

const Where = () => <div data-testid="where">{useLocation().pathname}</div>;

/** The bar on `page`, at the path of that page, next to a probe showing where the app is. */
function renderBar(page: AnalysisPage, editorPath?: string) {
  return render(
    <MemoryRouter initialEntries={["/start"]}>
      <AnalysisProgressBar apiUrl="http://api" apiKey="k" docId="5" page={page} editorPath={editorPath} />
      <Routes><Route path="*" element={<Where />} /></Routes>
    </MemoryRouter>);
}

test("shows the stages, highlights the first unfinished one and marks it by hand", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [
    stage("chapter_list", "Lista rozdziałów", "done"),
    stage("chapter_review", "Poprawienie rozdziałów", "todo"),
  ] } });
  mocked.put.mockResolvedValue({ data: { stages: [
    stage("chapter_list", "Lista rozdziałów", "done"),
    stage("chapter_review", "Poprawienie rozdziałów", "done", "2026-12-05T10:00:00"),
  ] } });
  renderBar("chapters");

  const step = await screen.findByRole("button", { name: "Poprawienie rozdziałów: do zrobienia" });
  expect(step.getAttribute("aria-current")).toBe("step");
  fireEvent.click(step);
  fireEvent.click(screen.getByRole("button", { name: "Oznacz jako zrobione" }));

  expect(await screen.findByRole("button", { name: "Cofnij oznaczenie" })).toBeTruthy();
  expect(mocked.put.mock.calls[0].slice(0, 2)).toEqual(
    ["http://api/document/5/analysis_progress/chapter_review", { done: true }]);
});

test("a stage of another page navigates to that page at once", async () => {
  const all = [
    ["chapter_list", "Lista rozdziałów", "/youtube/5"],
    ["formatting", "Formatowanie transkrypcji", "/formatting/5"],
    ["chapter_review", "Poprawienie rozdziałów", "/chapters/5"],
    ["spellcheck", "Błędy transkrypcji", "/spellcheck/5"],
    ["countries", "Państwa", "/ner/5"],
    ["tones", "Ton rozdziału", "/ner/5"],
    ["chunk_review", "Przegląd chunków", "/chunks/5"],
    ["embeddings", "Embeddingi", "/chunks/5"],
  ] as const;
  mocked.get.mockResolvedValue({ data: { stages: all.map(([key, label]) => stage(key, label, "todo")) } });
  renderBar("ner");
  for (const [, label, path] of all) {
    if (path === "/ner/5") continue;
    fireEvent.click(await screen.findByRole("button", { name: `${label}: do zrobienia` }));
    expect(screen.getByTestId("where").textContent).toBe(path);
  }
});

test("a blocked stage is disabled with the reason, does not navigate and is never the highlighted one", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [
    stage("chapter_list", "Lista rozdziałów", "done"),
    { ...stage("formatting", "Formatowanie transkrypcji", "todo"), blocked_reason: "Najpierw ustal rozdziały." },
    stage("spellcheck", "Błędy transkrypcji", "todo"),
  ] } });
  renderBar("chapters");
  const blocked = await screen.findByRole("button", { name: "Formatowanie transkrypcji: do zrobienia" }) as HTMLButtonElement;
  expect(blocked.disabled).toBe(true);
  expect(blocked.title).toBe("Najpierw ustal rozdziały.");
  expect(blocked.getAttribute("aria-current")).toBeNull();
  fireEvent.click(blocked);
  expect(screen.getByTestId("where").textContent).toBe("/start");
  expect(screen.getByRole("button", { name: "Błędy transkrypcji: do zrobienia" }).getAttribute("aria-current")).toBe("step");
});

test("the editor path of a movie is used for the first stage", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [stage("chapter_list", "Lista rozdziałów", "todo")] } });
  renderBar("ner", "/movie/5");
  fireEvent.click(await screen.findByRole("button", { name: "Lista rozdziałów: do zrobienia" }));
  expect(screen.getByTestId("where").textContent).toBe("/movie/5");
});

test("a stage of the own page opens its detail instead of navigating, and the bar reloads after an analysis", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [stage("ner", "NER", "todo")] } });
  renderBar("ner");
  fireEvent.click(await screen.findByRole("button", { name: "NER: do zrobienia" }));
  expect(screen.getByTestId("where").textContent).toBe("/start");
  expect(screen.getByRole("button", { name: "Oznacz jako zrobione" })).toBeTruthy();

  window.dispatchEvent(new Event("lenie:analysis-changed"));
  expect(mocked.get).toHaveBeenCalledTimes(2);
});
