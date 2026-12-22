import axios from "axios";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Spellcheck from "./spellcheck";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});
vi.mock("../components/AnalysisProgressBar/analysisProgressBar", () => ({ default: () => <div data-testid="bar" /> }));
vi.mock("../components/TranscriptSpellcheckPanel/transcriptSpellcheckPanel", () => ({
  default: ({ docId }: { docId: string }) => <div data-testid="panel">{`panel ${docId}`}</div>,
}));

const open = () => render(
  <MemoryRouter initialEntries={["/spellcheck/42"]}>
    <Routes><Route path="/spellcheck/:id" element={<Spellcheck />} /></Routes>
  </MemoryRouter>);

beforeEach(() => { vi.resetAllMocks(); });
afterEach(() => cleanup());

it("shows the stage bar and the spellcheck panel for a transcript", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { title: "Film testowy", document_type: "youtube", byline: "" } });
  open();
  await screen.findByText("Film testowy");
  expect(screen.getByTestId("panel").textContent).toBe("panel 42");
  expect(screen.getByTestId("bar")).toBeTruthy();
  expect(screen.getByRole("link", { name: "← Edytor" }).getAttribute("href")).toBe("/youtube/42");
  // The flow goes through the stage bar only: no shortcut that skips stages.
  expect(screen.queryByRole("link", { name: "Przegląd NER →" })).toBeNull();
});

it("explains that other document types have no transcription errors", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { title: "Artykuł", document_type: "webpage" } });
  open();
  await screen.findByText(/dotyczy tylko filmów i nagrań/);
  expect(screen.queryByTestId("panel")).toBeNull();
});

it("reports a failed load instead of a wrong document type, and retries", async () => {
  vi.mocked(axios.get).mockRejectedValueOnce({ message: "Network Error" })
    .mockResolvedValue({ data: { title: "Film testowy", document_type: "youtube" } });
  open();
  expect((await screen.findByRole("alert")).textContent).toContain("Nie udało się pobrać dokumentu");
  expect(screen.queryByText(/dotyczy tylko filmów i nagrań/)).toBeNull();
  expect(screen.queryByTestId("panel")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Spróbuj ponownie" }));
  await screen.findByText("Film testowy");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByTestId("panel")).toBeTruthy();
});
