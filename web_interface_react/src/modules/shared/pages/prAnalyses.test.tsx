import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import axios from "axios";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import PrAnalyses from "./prAnalyses";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "http://api.test", apiKey: "test-key" }) };
});

afterEach(() => { cleanup(); vi.clearAllMocks(); });

const article = {
  document_id: 42, document_type: "webpage", title: "Artykuł o wydarzeniu", url: "https://example.test/article",
  created_at: "2026-12-22T11:00:00Z", model: "Sonnet", prompt_version: "pr_analysis-v3",
  cost: { amount: "0.025", currency: "USD", status: "reported", prompt_tokens: 1200, completion_tokens: 300 },
  signals_by_status: { proposed: 2, confirmed: 1, rejected: 0 },
  signals_by_kind: { technique: 2, version_conflict: 1, absent_actor: 0 },
};
const movie = {
  ...article, document_id: 43, document_type: "youtube", title: "Materiał wideo", url: "https://example.test/video",
  prompt_version: "pr_analysis-builtin", cost: null, signals_by_status: { proposed: 0, confirmed: 0, rejected: 1 },
  signals_by_kind: { technique: 0, version_conflict: 0, absent_actor: 1 },
};
const overview = { analyses: [article, movie], total: 22, total_cost: { EUR: "0.08", USD: "0.5" }, waiting_for_review: 9 };

it("lists different document types, signal counts, known costs and links on /pr-analyses", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: overview });
  render(<MemoryRouter initialEntries={["/pr-analyses"]}>
    <Routes><Route path="/pr-analyses" element={<PrAnalyses />} /></Routes>
  </MemoryRouter>);

  const link = await screen.findByRole("link", { name: "Artykuł o wydarzeniu" });
  expect(link.getAttribute("href")).toBe("/ner/42");
  const articleRow = within(link.closest("tr")!);
  expect(articleRow.getByText("Do oceny: 2")).toBeTruthy();
  expect(articleRow.getByText("Potwierdzone: 1")).toBeTruthy();
  expect(articleRow.getByText("Techniki komunikacyjne: 2")).toBeTruthy();
  expect(articleRow.getByText("Prompt: pr_analysis-v3")).toBeTruthy();
  expect(articleRow.getByText("0,025 USD")).toBeTruthy();
  expect(articleRow.getByText("https://example.test/article")).toBeTruthy();

  const movieRow = within(screen.getByRole("link", { name: "Materiał wideo" }).closest("tr")!);
  expect(movieRow.getByText("YouTube")).toBeTruthy();
  expect(movieRow.getByText("Odrzucone: 1")).toBeTruthy();
  expect(movieRow.getByText("Nieobecny sprawca: 1")).toBeTruthy();
  expect(movieRow.getByText("Brak wyceny")).toBeTruthy();
  expect(screen.getByText("0,08 EUR · 0,5 USD")).toBeTruthy();
  expect(screen.getByText(/Sygnały oczekujące na ocenę/).textContent).toContain("9");
});

it("paginates and resets to the first page when filtering by kind or status", async () => {
  vi.mocked(axios.get).mockResolvedValueOnce({ data: overview })
    .mockResolvedValueOnce({ data: { ...overview, analyses: [movie] } })
    .mockResolvedValueOnce({ data: { ...overview, analyses: [article], total: 1, waiting_for_review: 2 } })
    .mockResolvedValueOnce({ data: { analyses: [], total: 0, waiting_for_review: 0, total_cost: {} } });
  render(<MemoryRouter><PrAnalyses /></MemoryRouter>);

  fireEvent.click(await screen.findByRole("button", { name: "Następna" }));
  expect(await screen.findByText("Strona 2 z 2")).toBeTruthy();
  expect(axios.get).toHaveBeenLastCalledWith("http://api.test/pr_analyses",
    expect.objectContaining({ params: expect.objectContaining({ limit: 20, offset: 20 }) }));

  fireEvent.change(screen.getByLabelText("Rodzaj sygnału"), { target: { value: "technique" } });
  expect(await screen.findByRole("link", { name: article.title })).toBeTruthy();
  expect(axios.get).toHaveBeenLastCalledWith("http://api.test/pr_analyses",
    expect.objectContaining({ params: expect.objectContaining({ kind: "technique", offset: 0 }) }));

  fireEvent.change(screen.getByLabelText("Status sygnału"), { target: { value: "rejected" } });
  expect(await screen.findByText("Brak analiz spełniających filtry.")).toBeTruthy();
  expect(axios.get).toHaveBeenLastCalledWith("http://api.test/pr_analyses",
    expect.objectContaining({ params: { kind: "technique", status: "rejected", limit: 20, offset: 0 } }));
});
