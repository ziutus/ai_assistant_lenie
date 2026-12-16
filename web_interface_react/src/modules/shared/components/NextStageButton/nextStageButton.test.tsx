import axios from "axios";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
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

const renderButton =(page: "chapters" | "chunks") => render(
  <MemoryRouter><NextStageButton apiUrl="http://api" apiKey="k" docId="5" page={page} /></MemoryRouter>);

it("links to the page of the next stage", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { stages } });
  renderButton("chapters");
  const link = await screen.findByRole("link", { name: "Dalej: etap formatting →" });
  expect(link.getAttribute("href")).toBe("/formatting/5");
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
});
