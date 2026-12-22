import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import axios from "axios";
import { afterEach, expect, test, vi } from "vitest";
import AnalysisProgressBar from "./analysisProgressBar";
import { ANALYSIS_CHANGED_EVENT, type AnalysisPage } from "../../utils/analysisProgress";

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

test("shows the chunks and embeddings link once all required analyses are complete", async () => {
  const keys = ["time_periods", "events", "tones", "offices", "geopolitics"];
  const progress = (events: "partial" | "done") => ({ data: { stages: [
    ...keys.map((key) => stage(key, key, key === "events" ? events : "done")),
    stage("chunks", "Chunki", "todo"),
  ] } });
  mocked.get.mockResolvedValueOnce(progress("partial")).mockResolvedValue(progress("done"));
  render(<MemoryRouter><AnalysisProgressBar apiUrl="http://api" apiKey="k" docId="5" page="ner"
    nextWhenDone={{ stages: keys, label: "Chunki i embeddingi" }} /></MemoryRouter>);
  await screen.findByRole("button", { name: "events: częściowo" });
  expect(screen.queryByRole("link", { name: /Dalej: Chunki i embeddingi/ })).toBeNull();

  fireEvent(window, new Event(ANALYSIS_CHANGED_EVENT));
  const next = await screen.findByRole("link", { name: /Dalej: Chunki i embeddingi/ });
  expect(next.getAttribute("href")).toBe("/chunks/5");
});

test("shows the stages, highlights the stage of the page and marks it by hand", async () => {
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
    ["metadata", "Metadane", "/youtube/5"],
    ["chapter_list", "Lista rozdziałów", "/youtube/5/content"],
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

test("highlights the stage of the page the reader is on, not the first unfinished one of the flow", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [
    stage("chapter_review", "Poprawienie rozdziałów", "todo"),
    stage("spellcheck", "Błędy transkrypcji", "done"),
    stage("countries", "Państwa", "done"),
    stage("ner", "NER", "todo"),
  ] } });
  const highlighted = () => screen.getAllByRole("button").filter((b) => b.getAttribute("aria-current") === "step")
    .map((b) => b.getAttribute("aria-label"));
  renderBar("spellcheck");
  await screen.findByRole("button", { name: "NER: do zrobienia" });
  expect(highlighted()).toEqual(["Błędy transkrypcji: zrobione"]);
  cleanup();
  renderBar("ner");
  await screen.findByRole("button", { name: "NER: do zrobienia" });
  expect(highlighted()).toEqual(["NER: do zrobienia"]);
});

test("a blocked stage is disabled with the reason and does not navigate", async () => {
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
});

test("the editor path of a movie is used for the first stage", async () => {
  mocked.get.mockResolvedValue({ data: { stages: [stage("chapter_list", "Lista rozdziałów", "todo")] } });
  renderBar("ner", "/movie/5");
  fireEvent.click(await screen.findByRole("button", { name: "Lista rozdziałów: do zrobienia" }));
  expect(screen.getByTestId("where").textContent).toBe("/movie/5/content");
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
