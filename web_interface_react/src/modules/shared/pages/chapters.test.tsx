import axios from "axios";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Chapters from "./chapters";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});
vi.mock("../components/AnalysisProgressBar/analysisProgressBar", () => ({ default: () => <div data-testid="bar" /> }));
vi.mock("../components/TranscriptChaptersSuggest/transcriptChaptersSuggest", () => ({ default: () => <div data-testid="suggest" /> }));
vi.mock("../components/ChapterBoundariesPanel/chapterBoundariesPanel", () => ({
  default: ({ docId }: { docId: string }) => <div data-testid="boundaries">{`granice ${docId}`}</div>,
}));

const open = () => render(
  <MemoryRouter initialEntries={["/chapters/42"]}>
    <Routes><Route path="/chapters/:id" element={<Chapters />} /></Routes>
  </MemoryRouter>);
const doc = (text: string) => ({ data: { title: "Film", document_type: "youtube", text } });

beforeEach(() => { vi.resetAllMocks(); });
afterEach(() => cleanup());

it("a transcript with chapters shows the boundary editor", async () => {
  vi.mocked(axios.get).mockResolvedValue(doc("## Wstęp\n\nTekst."));
  open();
  expect((await screen.findByTestId("boundaries")).textContent).toBe("granice 42");
  expect(screen.queryByTestId("suggest")).toBeNull();
});

it("a transcript without chapters offers the AI split instead", async () => {
  vi.mocked(axios.get).mockResolvedValue(doc("Sam tekst."));
  open();
  expect(await screen.findByTestId("suggest")).toBeTruthy();
  expect(screen.queryByTestId("boundaries")).toBeNull();
});

it("a missing transcript points to the editor", async () => {
  vi.mocked(axios.get).mockResolvedValue(doc(""));
  open();
  expect((await screen.findByRole("link", { name: "edytorze" })).getAttribute("href")).toBe("/youtube/42");
});
