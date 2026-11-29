import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import axios from "axios";
import OfficesPanel, { type OfficeMention } from "./officesPanel";
import { AuthorizationContext } from "../../context/authorizationContext";

vi.mock("axios");
const mocked = vi.mocked(axios, true);
afterEach(() => { cleanup(); vi.resetAllMocks(); });
export const office: OfficeMention = {
  id: 7, chapter_position: 0, phrase: "premier Norwegii", anchor_quote: "Premier mówił, a premier Norwegii słuchał.",
  office_code: "premier", person_id: null, person_name: "Jan Test", wikidata_qid: "Q1",
  evidence: "rok 1945 w zdaniu", manual_year: null, status: "proposed", candidates: [],
};

function mount(items = [office]) {
  const changed = vi.fn();
  render(<MemoryRouter><AuthorizationContext.Provider value={{
    apiUrl: "http://api", apiKey: "k", apiType: "Docker", setApiUrl: vi.fn(), setApiKey: vi.fn(), setApiType: vi.fn(),
    searchInDocument: "", setSearchInDocument: vi.fn(), searchType: "strict", setSearchType: vi.fn(),
    selectedDocumentType: "link", setSelectedDocumentType: vi.fn(),
    selectedDocumentState: "NEED_MANUAL_REVIEW", setSelectedDocumentState: vi.fn(),
  }}><OfficesPanel docId="1" currentChapter={0} items={items} onChanged={changed} /></AuthorizationContext.Provider></MemoryRouter>);
  return changed;
}

describe("OfficesPanel", () => {
  it("detects only this chapter and refreshes the highlights", async () => {
    mocked.request.mockResolvedValue({ data: { warnings: ["Wikidata niedostępna"] } });
    const changed = mount();
    fireEvent.click(screen.getByText("Wykryj stanowiska"));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(mocked.request).toHaveBeenCalledWith(expect.objectContaining({ method: "post", url: "http://api/document/1/chapter/0/offices/detect" }));
    expect(screen.getByText("Wikidata niedostępna")).toBeTruthy();
  });
  it("recalculates and clears a manual year", async () => {
    mocked.request.mockResolvedValue({ data: {} });
    mount();
    fireEvent.change(screen.getByLabelText("Rok: premier Norwegii"), { target: { value: "1945" } });
    fireEvent.click(screen.getByText("Przelicz"));
    await waitFor(() => expect(mocked.request).toHaveBeenCalledWith(expect.objectContaining({ data: { manual_year: 1945 } })));
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
    fireEvent.change(screen.getByLabelText("Rok: premier Norwegii"), { target: { value: "" } });
    fireEvent.click(screen.getByText("Przelicz"));
    await waitFor(() => expect(mocked.request).toHaveBeenCalledWith(expect.objectContaining({ data: { manual_year: null } })));
  });
  it("shows a linked person and sends review decisions", async () => {
    mocked.request.mockResolvedValue({ data: {} });
    mount([{ ...office, person_id: 3 }]);
    expect(screen.getByRole("link", { name: "Jan Test" }).getAttribute("href")).toBe("/persons/3");
    fireEvent.click(screen.getByText("Odrzuć"));
    await waitFor(() => expect(mocked.request).toHaveBeenCalledWith(expect.objectContaining({ data: { status: "rejected" } })));
  });
  it("reports the failed operation with its URL", async () => {
    mocked.request.mockRejectedValue({ config: { method: "post", url: "http://api/document/1/chapter/0/offices/detect" },
      response: { status: 500, data: { message: "Awaria Wikidata" } } });
    mount(); fireEvent.click(screen.getByText("Wykryj stanowiska"));
    await screen.findByRole("alert");
    expect(screen.getByRole("alert").textContent).toContain("Awaria Wikidata");
    expect(screen.getByRole("alert").textContent).toContain("http://api/document/1/chapter/0/offices/detect");
  });
});
