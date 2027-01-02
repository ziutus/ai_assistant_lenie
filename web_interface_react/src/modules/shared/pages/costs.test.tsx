import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import axios from "axios";
import type { AuthorizationState } from "../../../types";
import { AuthorizationContext } from "../context/authorizationContext";
import { monthBounds, previousMonth } from "../utils/cloudCosts";
import Costs from "./costs";
import GcpCosts from "./gcpCosts";

vi.mock("axios");

const auth: AuthorizationState = {
  apiUrl: "http://api.test", apiKey: "user-key", apiType: "Docker",
  setApiUrl: vi.fn(), setApiKey: vi.fn(), setApiType: vi.fn(),
  searchInDocument: "", setSearchInDocument: vi.fn(), searchType: "strict", setSearchType: vi.fn(),
  selectedDocumentType: "link", setSelectedDocumentType: vi.fn(),
  selectedDocumentState: "NEED_MANUAL_REVIEW", setSelectedDocumentState: vi.fn(),
};

const amounts = { currency: "PLN", cost: "4.35", credits: "-0.50", total: "3.85" };
const gcp = {
  status: "ok", month: "202612", months: ["202612"], last_export: "2027-01-01T10:00:00+00:00",
  currencies: [amounts], history: [{ month: "202612", ...amounts }],
  rows: [{ project: "lenie", service: "Compute Engine", sku: "E2 core", cost_type: "regular", ...amounts }],
};
const llm = { providers: [
  { provider: "google-vertexai", currency: "PLN", cost: "1.00" },
  { provider: "openrouter", currency: "USD", cost: "0.50" },
] };

const serve = (cloud: object) => vi.mocked(axios.get).mockImplementation(
  async url => ({ data: String(url).includes("/cloud_costs/") ? cloud : llm }),
);
const show = (page: React.ReactElement) => render(
  <AuthorizationContext.Provider value={auth}><MemoryRouter initialEntries={["/x?month=2026-12"]}>{page}</MemoryRouter></AuthorizationContext.Provider>,
);

describe("cost pages", () => {
  afterEach(() => { cleanup(); vi.clearAllMocks(); });

  it("does not add Vertex AI on top of the Google Cloud bill", async () => {
    serve(gcp);
    show(<Costs />);

    expect((await screen.findByTestId("total-PLN")).textContent).toBe("3,85 PLN");
    expect(screen.getByTestId("total-USD").textContent).toBe("0,50 USD");
  });

  it("says the sum is incomplete and counts Vertex AI when there is no cloud data", async () => {
    serve({ ...gcp, status: "unavailable", currencies: [], rows: [], history: [] });
    show(<Costs />);

    expect((await screen.findByRole("alert")).textContent).toContain("Google Cloud (błąd odczytu)");
    expect(screen.getByTestId("total-PLN").textContent).toBe("1,00 PLN");
  });

  it("shows the project, service and SKU of the chosen month", async () => {
    serve(gcp);
    show(<GcpCosts />);

    const table = await screen.findByRole("table", { name: "Koszty: lenie" });
    expect(table.textContent).toContain("Compute Engine");
    expect(table.textContent).toContain("E2 core");
    expect(vi.mocked(axios.get).mock.calls[0][1]?.params).toEqual({ month: "2026-12" });
  });

  it("knows the previous month and its bounds", () => {
    expect(previousMonth(new Date(2027, 0, 2))).toBe("2026-12");
    expect(monthBounds("2028-02")).toEqual({ from: "2028-02-01", to: "2028-02-29" });
  });
});
