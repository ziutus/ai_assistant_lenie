import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import axios from "axios";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import Search from "./search";
import { AuthorizationContext } from "../context/authorizationContext";

const response = {
  search_id: 5, trace_id: 123, status: "parsed", fallback_used: false, model: "Bielik", results: [],
  clarification_required: false, clarification_question: null,
  interpretation: {
    query: "wojna", document_types: [], languages: [], sort: "relevance", warnings: [],
    interpretation_summary: "Wojna", clarification_required: false,
  },
};

describe("Search page", () => {
  afterEach(() => vi.restoreAllMocks());

  it("asks the backend once per submitted question and shows the trace id", async () => {
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: response });
    render(
      <AuthorizationContext.Provider value={{ apiUrl: "http://api", apiKey: "k" } as never}>
        <MemoryRouter initialEntries={["/search"]}><Search /></MemoryRouter>
      </AuthorizationContext.Provider>,
    );
    fireEvent.change(screen.getByLabelText("Czego szukasz?"), { target: { value: "wojna" } });
    fireEvent.click(screen.getByRole("button", { name: "Szukaj" }));

    expect(await screen.findByText(/Wyszukiwanie #123/)).toBeTruthy();
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    await new Promise(resolve => setTimeout(resolve, 50));
    expect(post).toHaveBeenCalledTimes(1);
  });
});
