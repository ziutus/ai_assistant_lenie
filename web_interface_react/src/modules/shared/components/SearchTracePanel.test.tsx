import { fireEvent, render, screen } from "@testing-library/react";
import axios from "axios";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SearchTracePanel } from "./SearchTracePanel";
import { AuthorizationContext } from "../context/authorizationContext";

const summary = {
  natural_query: "co wiadomo o Legolandzie", executed_query: "Legoland", kind: "hybrid" as const,
  embedding_model: "gemma", embedding_status: "success", lexical_count: 3, semantic_count: 7,
  timings_ms: { total: 5400, interpretation: 4900 },
};

describe("SearchTracePanel", () => {
  afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

  it("shows the rewritten query, copies the id with the comment and stores the comment", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const put = vi.spyOn(axios, "put").mockResolvedValue({ data: {} });
    render(
      <AuthorizationContext.Provider value={{ apiUrl: "http://api", apiKey: "k" } as never}>
        <SearchTracePanel traceId={123} summary={summary} model="Bielik" fallbackUsed={false} />
      </AuthorizationContext.Provider>,
    );
    expect(screen.getByText(/Pytanie przerabiał model Bielik/)).toBeTruthy();
    expect(screen.getByText(/„Legoland”/)).toBeTruthy();

    fireEvent.change(screen.getByLabelText(/Czego oczekiwałem/), { target: { value: "artykuł z WP" } });
    fireEvent.click(screen.getByRole("button", { name: "Kopiuj dla agenta" }));

    expect(await screen.findByText(/Komentarz zapisany/)).toBeTruthy();
    expect(writeText).toHaveBeenCalledWith(
      "przeanalizuj wyszukiwanie #123 (ślad: GET /search/traces/123)\nOczekiwałem: artykuł z WP");
    expect(put).toHaveBeenCalledWith("http://api/search/traces/123/comment", { comment: "artykuł z WP" },
      { headers: { "x-api-key": "k" } });
  });
});
