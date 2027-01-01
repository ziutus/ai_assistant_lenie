import axios from "axios";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import DocumentRelationProposals from "./documentRelationProposals";

vi.mock("axios");
afterEach(() => { cleanup(); vi.resetAllMocks(); });

const proposal = {
  id: 5, version: 1, axis: "security", score: -1, valid_from: "2026-03-10", detection_method: "rule", rationale: null,
  from_country: { name_pl: "Rosja" }, to_country: { name_pl: "Szwecja" },
};

it("approves a relation proposal of the document in place", async () => {
  vi.mocked(axios.get)
    .mockResolvedValueOnce({ data: { proposals: [proposal] } })
    .mockResolvedValue({ data: { proposals: [] } });
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
  render(<MemoryRouter><DocumentRelationProposals apiUrl="" apiKey="k" docId={11423} refreshKey={0} /></MemoryRouter>);

  fireEvent.click(await screen.findByRole("button", { name: "Zatwierdź" }));

  await waitFor(() => expect(axios.post).toHaveBeenCalledWith(
    "/geopolitics/proposals/5/decision", { decision: "approve", expected_version: 1 }, { headers: { "x-api-key": "k" } },
  ));
  expect((await screen.findByRole("status")).textContent).toContain("Zatwierdzono: Rosja → Szwecja");
  expect(axios.get).toHaveBeenCalledWith("/geopolitics/proposals", { headers: { "x-api-key": "k" }, params: { document_id: 11423 } });
});
