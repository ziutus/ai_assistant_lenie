import axios from "axios";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Products from "./products";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});

beforeEach(() => vi.resetAllMocks());
afterEach(() => cleanup());

it("lists products with a link to each product page", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { total: 2, products: [
    { name: "Starlink", description: "Satelitarny internet.", mentions: 5, document_count: 2, product_id: 1, children: [] },
    { name: "Star Shield", description: null, mentions: 1, document_count: 1, product_id: null, children: [] },
  ] } });
  render(<MemoryRouter initialEntries={["/products?q=star"]}><Products /></MemoryRouter>);
  const list = await screen.findByRole("list", { name: "Produkty" });
  const [first, second] = within(list).getAllByRole("listitem");
  expect(first.textContent).toContain("Satelitarny internet.");
  expect(within(first).getByRole("link", { name: /Starlink/ }).getAttribute("href")).toBe("/products/Starlink");
  expect(within(second).getByRole("link", { name: /Star Shield/ }).getAttribute("href")).toBe("/products/Star%20Shield");
  await waitFor(() => expect(axios.get).toHaveBeenCalledWith("/entity_products", {
    headers: { "x-api-key": "test-key" }, params: { q: "star", limit: 50, offset: 0 } }));
});

it("shows a family tree with distinct document counts alongside unregistered products", async () => {
  const version = { name: "Aster 30 Block 1NT", product_id: 3, document_count: 1, mentions: 2, children: [] };
  const model = { name: "Aster 30", product_id: 2, document_count: 1, mentions: 3, children: [version] };
  const family = { name: "Aster", product_id: 1, document_count: 1, mentions: 4, children: [model] };
  const standalone = { name: "Aster 17", product_id: null, document_count: 2, mentions: 3, children: [] };
  vi.mocked(axios.get).mockResolvedValue({ data: { total: 2, products: [family, standalone] } });
  render(<MemoryRouter initialEntries={["/products?q=aster"]}><Products /></MemoryRouter>);
  const familyLink = await screen.findByRole("link", { name: "Aster" });
  expect(familyLink.closest("details")?.open).toBe(true);
  expect(familyLink.closest("summary")?.textContent).toContain("1 dok. · 4 wzmianek");
  const modelLink = screen.getByRole("link", { name: "Aster 30" });
  expect(modelLink.closest("details")?.open).toBe(true);
  expect(within(screen.getByRole("list", { name: "Modele produktu Aster 30" }))
    .getByRole("link", { name: version.name }).getAttribute("href")).toBe("/products/Aster%2030%20Block%201NT");
  expect(screen.getByRole("link", { name: "Aster 17" }).closest("details")).toBeNull();
  expect(screen.getByText("2 produktów")).toBeTruthy();
});

it("explains an empty result", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { total: 0, products: [] } });
  render(<MemoryRouter><Products /></MemoryRouter>);
  expect(await screen.findByText("Brak produktów.")).toBeTruthy();
});
