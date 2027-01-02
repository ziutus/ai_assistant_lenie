import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import axios from "axios";
import React from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AuthorizationContext } from "../context/authorizationContext";
import TextAnalyses from "./textAnalyses";

vi.mock("axios");

const document = { document_id: 42, title: "Artykuł testowy", url: "https://example.com/a", document_type: "webpage" };

beforeEach(() => {
  vi.mocked(axios.get).mockImplementation(async (_url, config) => {
    const { view, analysis } = (config as { params: { view: string; analysis: string } }).params;
    return { data: view === "missing"
      ? { view, analysis, total: 1,
        documents: [{ ...document, characters: 1200, ingested_at: "2027-01-01T10:00:00", has_pr: true, has_persuasion: false }] }
      : { view, analysis, total: 1, waiting_for_review: 2, documents: [{ ...document, pr: null,
        persuasion: { created_at: "2027-01-02T10:00:00Z", model: "claude-code/test", prompt_version: "v1", cost: null,
          signals_by_status: { proposed: 2, confirmed: 1, rejected: 0 } } }] } };
  });
});
afterEach(() => { cleanup(); vi.resetAllMocks(); });

it("shows both analyses of a document and lists the missing ones", async () => {
  render(<AuthorizationContext.Provider value={{ apiUrl: "", apiKey: "k" } as never}>
    <MemoryRouter><TextAnalyses /></MemoryRouter>
  </AuthorizationContext.Provider>);

  expect(await screen.findByText("Do oceny: 2 · potwierdzone: 1 · odrzucone: 0")).toBeTruthy();
  expect(screen.getByText(/koszt: abonament/)).toBeTruthy();
  expect(screen.getByText("brak")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Artykuł testowy" }).getAttribute("href")).toBe("/ner/42");
  fireEvent.click(screen.getByRole("button", { name: "Brakuje" }));
  expect(await screen.findByText(/persuasion-analysis --missing 10/)).toBeTruthy();
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "persuasion" } });
  await screen.findByText("jest");
  expect(axios.get).toHaveBeenLastCalledWith("/text_analyses",
    expect.objectContaining({ params: { view: "missing", analysis: "persuasion", limit: 20, offset: 0 } }));
});
