import React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AuthorizationState } from "../../../types";
import { AuthorizationContext } from "../context/authorizationContext";
import Chunks from "./chunks";

// The stage bar loads its own data (covered by its own tests).
vi.mock("../components/AnalysisProgressBar/analysisProgressBar", () => ({ default: () => null }));

const auth: AuthorizationState = {
  apiUrl: "http://api.test", apiKey: "test-key", apiType: "Docker",
  setApiUrl: vi.fn(), setApiKey: vi.fn(), setApiType: vi.fn(),
  searchInDocument: "", setSearchInDocument: vi.fn(), searchType: "strict", setSearchType: vi.fn(),
  selectedDocumentType: "link", setSelectedDocumentType: vi.fn(),
  selectedDocumentState: "NEED_MANUAL_REVIEW", setSelectedDocumentState: vi.fn(),
};
const completed = /Proces zakończony — dokument znajduje się w indeksie/;

const initialAnswers = [
  { chapter_position: null, question_header: "Czego dotyczy dokument?", answer_summary: "Dotyczy umowy.", evidence: null },
  { chapter_position: 2, question_header: "Kto podpisał umowę?", answer_summary: "Podpisały ją dwa państwa.", evidence: "podpisano umowę" },
  { chapter_position: 2, question_header: "Jakie ma sojusze?", answer_summary: "Zawarło sojusz.", evidence: null },
  { chapter_position: 3, question_header: "Kiedy zawarto umowę?", answer_summary: "Zawarto ją w maju.", evidence: null },
];
const refreshedAnswer = {
  chapter_position: 3, question_header: "Kiedy zawarto umowę?", answer_summary: "Zawarto ją w czerwcu.", evidence: "w czerwcu",
};

function renderCompletedRun({ withAnswers = false, reviewed = true } = {}) {
  let answers = withAnswers ? initialAnswers : [];
  const chunk = {
    id: 11, position: 1, type: "TEMAT", status: "approved", topic: "Temat testowy",
    original_text: "Tekst testowy", corrected_text: null, has_embeddings: true,
    obsidian_note_paths: [], obsidian_note_not_needed: false,
  };
  const run = { id: 7, status: reviewed ? "reviewed" : "created", mode: "article", chunk_count: 1 };
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input)).pathname;
    let data: unknown = {};
    if (path === "/analysis_runs") data = { runs: [run] };
    if (path === "/document/42/control_questions") data = { status: "success", control_questions: answers };
    if (path === "/document/42/enrich" && init?.method === "POST") {
      answers = [refreshedAnswer];
      data = { status: "success", result: { answers } };
    }
    if (path === "/analysis_run/7/chunks") data = {
      run, chunks: [chunk], document: { document_type: "webpage", processing_status: "EMBEDDING_EXIST" },
    };
    if (path === "/website_get") data = {
      title: "Dokument testowy", document_type: "webpage", processing_status: "EMBEDDING_EXIST",
    };
    if (path === "/chunk/11" && init?.method === "PATCH") data = {
      status: "success", chunk: { ...chunk, ...JSON.parse(String(init.body)), has_embeddings: null },
    };
    if (path === "/analysis_run/7/mark_notes_not_needed") data = { status: "success", chunks_changed: 1 };
    return new Response(JSON.stringify(data), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
  render(
    <AuthorizationContext.Provider value={auth}>
      <MemoryRouter initialEntries={["/chunks/42"]}>
        <Routes><Route path="/chunks/:id" element={<Chunks />} /></Routes>
      </MemoryRouter>
    </AuthorizationContext.Provider>,
  );
  return fetchMock;
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("Completed chunk review", () => {
  it("marks and unmarks a chunk without losing the completed panel after a PATCH with null embeddings", async () => {
    const fetchMock = renderCompletedRun();
    await screen.findByText(completed);
    fireEvent.click(screen.getByRole("button", { name: "Pokaż wynikowe chunki" }));
    fireEvent.click(screen.getByText("oznacz: bez notatki"));
    fireEvent.click(await screen.findByText("🚫📝 bez notatki"));
    await screen.findByText("oznacz: bez notatki");
    expect(screen.getByText(completed)).toBeTruthy();
    const writes = fetchMock.mock.calls.filter(([, init]) => init?.method === "PATCH");
    expect(writes.map(([, init]) => JSON.parse(String(init?.body)))).toEqual([
      { obsidian_note_not_needed: true }, { obsidian_note_not_needed: false },
    ]);
    expect(fetchMock.mock.calls.some(([url]) => /generate_embeddings|reopen_review/.test(String(url)))).toBe(false);
  });

  it("marks the remaining chunks in a completed run and hides the bulk action", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const fetchMock = renderCompletedRun();
    await screen.findByText(completed);
    fireEvent.click(screen.getByRole("button", { name: "Pozostałe bez notatki" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Pozostałe bez notatki" })).toBeNull());
    expect(screen.getByText(completed)).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith("http://api.test/analysis_run/7/mark_notes_not_needed",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ value: true }) }));
    fireEvent.click(screen.getByRole("button", { name: "Pokaż wynikowe chunki" }));
    expect(screen.getByText("🚫📝 bez notatki")).toBeTruthy();
  });
});


it("loads and groups stored control answers on the chunks route, then refreshes after enrichment", async () => {
  const fetchMock = renderCompletedRun({ withAnswers: true });
  const link = await screen.findByRole("link", { name: "Lista pytań" });
  expect(link.getAttribute("href")).toBe("/control-questions");
  const entry = link.parentElement!.parentElement!;
  const chapter = (await within(entry).findByRole("heading", { name: "Rozdział 2" })).parentElement!;
  expect(within(chapter).getByText("Kto podpisał umowę?")).toBeTruthy();
  expect(within(chapter).getByText("Jakie ma sojusze?")).toBeTruthy();
  expect(within(chapter).getByText("podpisano umowę").tagName).toBe("BLOCKQUOTE");
  expect(within(chapter).queryByText("Czego dotyczy dokument?")).toBeNull();
  expect(within(entry).getByText("Dotyczy umowy.")).toBeTruthy();
  expect(within(entry).getByRole("heading", { name: "Rozdział 3" })).toBeTruthy();

  fireEvent.click(await within(entry).findByRole("button", { name: "Uruchom" }));
  expect(await within(entry).findByText(refreshedAnswer.answer_summary)).toBeTruthy();
  expect(within(entry).queryByRole("heading", { name: "Rozdział 2" })).toBeNull();
  const writes = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/enrich"));
  expect(JSON.parse(String(writes[0][1]?.body)).stage).toBe("control_questions");
  const reads = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/control_questions"));
  expect(reads).toHaveLength(2);
  expect(reads[0][1]?.headers).toEqual({ "x-api-key": "test-key" });
});

it("shows saved answers before the current run is reviewed", async () => {
  renderCompletedRun({ withAnswers: true, reviewed: false });
  expect(await screen.findByText("Zawarto ją w maju.")).toBeTruthy();
  const link = screen.getByRole("link", { name: "Lista pytań" });
  expect(within(link.parentElement!.parentElement!).queryByRole("button", { name: "Uruchom" })).toBeNull();
});
