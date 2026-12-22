import axios from "axios";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import NextStageButton from "./nextStageButton";
import { nextStage } from "../../utils/analysisProgress";

vi.mock("axios");
afterEach(() => { cleanup(); vi.resetAllMocks(); });

const order = ["chapter_list", "chapter_review", "formatting", "spellcheck", "countries", "ner", "time_periods",
  "events", "tones", "chunks", "chunk_review", "embeddings"];
const stages = order.map((key) => ({ key, label: `etap ${key}` }));

it("picks the first stage of another page after the last stage of this one", () => {
  expect(nextStage([{ key: "metadata" }, ...stages], "editor")?.key).toBe("chapter_list");
  expect(nextStage(stages, "chapters")?.key).toBe("formatting");
  expect(nextStage(stages, "formatting")?.key).toBe("spellcheck");
  expect(nextStage(stages, "spellcheck")?.key).toBe("countries");
  expect(nextStage(stages, "ner")?.key).toBe("chunks");
  expect(nextStage(stages, "chunks")).toBeNull();
  expect(nextStage([], "chapters")).toBeNull();
});

it("follows the order the server lists, so a reorder needs no change", () => {
  const swapped = [stages[0], stages[2], stages[1], ...stages.slice(3)]; // formatting before chapter_review
  expect(nextStage(swapped, "formatting")?.key).toBe("chapter_review");
  expect(nextStage(swapped, "chapters")?.key).toBe("spellcheck");
});

it("skips a blocked stage", () => {
  const blocked = stages.map((stage) => stage.key === "formatting" ? { ...stage, blocked_reason: "Najpierw rozdziały" } : stage);
  expect(nextStage(blocked, "chapters")?.key).toBe("spellcheck");
});

const renderButton = (page: "editor" | "chapters" | "formatting" | "chunks") => render(
  <MemoryRouter>
    <Routes>
      <Route path="/" element={<NextStageButton apiUrl="http://api" apiKey="k" docId="5" page={page} />} />
      <Route path="*" element={<p>next page</p>} />
    </Routes>
  </MemoryRouter>);

it("links to the page of the next stage", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { stages } });
  renderButton("formatting");
  const link = await screen.findByRole("link", { name: "Dalej: etap spellcheck →" });
  expect(link.getAttribute("href")).toBe("/spellcheck/5");
  expect(axios.put).not.toHaveBeenCalled();
});

it("marks the chapter review as done when leaving the chapters page", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { stages } });
  vi.mocked(axios.put).mockResolvedValue({ data: {} });
  renderButton("chapters");
  fireEvent.click(await screen.findByRole("button", { name: "Dalej: etap formatting →" }));
  await screen.findByText("next page");
  expect(axios.put).toHaveBeenCalledWith("http://api/document/5/analysis_progress/chapter_review", { done: true },
    { headers: { "x-api-key": "k" } });
});

it("marks the metadata as done when leaving the editor", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { stages: [{ key: "metadata", label: "Metadane" }, ...stages] } });
  vi.mocked(axios.put).mockResolvedValue({ data: {} });
  renderButton("editor");
  fireEvent.click(await screen.findByRole("button", { name: "Dalej: etap chapter_list →" }));
  await screen.findByText("next page");
  expect(axios.put).toHaveBeenCalledWith("http://api/document/5/analysis_progress/metadata", { done: true },
    { headers: { "x-api-key": "k" } });
});

it("stays on the chapters page when the mark cannot be saved", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { stages } });
  vi.mocked(axios.put).mockRejectedValue(new Error("down"));
  renderButton("chapters");
  fireEvent.click(await screen.findByRole("button", { name: "Dalej: etap formatting →" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Nie udało się zapisać");
  expect(screen.queryByText("next page")).toBeNull();
});

it("does not mark the review of a text without chapters", async () => {
  const blocked = stages.map((stage) => stage.key === "formatting" ? { ...stage, blocked_reason: "Najpierw rozdziały" } : stage);
  vi.mocked(axios.get).mockResolvedValue({ data: { stages: blocked } });
  renderButton("chapters");
  await screen.findByRole("link", { name: "Dalej: etap spellcheck →" });
});

it("shows nothing on the page that holds the last stage or when the stages cannot be read", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { stages } });
  renderButton("chunks");
  await vi.waitFor(() => expect(axios.get).toHaveBeenCalled());
  expect(screen.queryByRole("link")).toBeNull();
  cleanup();
  vi.mocked(axios.get).mockRejectedValue(new Error("down"));
  renderButton("chapters");
  await vi.waitFor(() => expect(axios.get).toHaveBeenCalledTimes(2));
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
});
