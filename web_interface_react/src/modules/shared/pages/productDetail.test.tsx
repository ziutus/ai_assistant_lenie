import axios from "axios";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ProductDetail from "./productDetail";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});

beforeEach(() => vi.resetAllMocks());
afterEach(() => cleanup());

const product = {
  name: "Starlink", product_id: null, description: null, variants: ["Starlinka", "Starlinek"], mentions: 7,
  parent: null, ancestors: [], aliases: [], siblings: [], children: [], document_count: 1,
  documents: [{ id: 10872, title: "Film o satelitach", product_name: "Starlink", mentions: 7, entity_id: 5, document_type: "youtube", ingested_at: "2026-10-01T10:00:00" }],
};

const renderPage = (name = "Starlink") => render(
  <MemoryRouter initialEntries={[`/products/${encodeURIComponent(name)}`]}>
    <Routes><Route path="/products/:name" element={<ProductDetail />} /></Routes>
  </MemoryRouter>);

it("shows the spellings and the documents mentioning the product", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: product });
  renderPage();
  expect(await screen.findByRole("heading", { name: /Starlink/ })).toBeTruthy();
  expect(screen.getByText("Starlinka, Starlinek")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Film o satelitach" }).getAttribute("href")).toBe("/webpage/10872");
  expect(screen.getByRole("link", { name: "NER" }).getAttribute("href")).toBe("/ner/10872");
  expect(axios.get).toHaveBeenCalledWith("/entity_product", { headers: { "x-api-key": "test-key" }, params: { name: "Starlink" } });
});

const family = { id: 1, name: "Aster" };
const model = { id: 2, name: "Aster 30" };
const version = { product_id: 3, name: "Aster 30 Block 1NT" };
const sharedDocument = { ...product.documents[0], title: "Raport", product_name: model.name };

it("shows the family rule only at the root and labels descendant document entries", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: {
    ...product, name: family.name, product_id: family.id, children: [{ product_id: model.id, name: model.name }],
    aliases: [{ id: 4, alias: "Rodzina Aster" }],
    documents: [sharedDocument, { ...sharedDocument, entity_id: 6, product_name: version.name }],
  } });
  renderPage(family.name);
  expect(await screen.findByText("Samo „Aster” w dokumencie oznacza jedyny wymieniony tam model.")).toBeTruthy();
  expect(screen.getByText("Rodzina Aster")).toBeTruthy();
  expect(screen.getByText("1 dok. · 7 wzmianek")).toBeTruthy();
  expect(within(screen.getByRole("region", { name: "Dokumenty" }))
    .getByRole("link", { name: version.name }).getAttribute("href")).toBe("/products/Aster%2030%20Block%201NT");
});

it("shows a model's family, child and sibling, and detaches it", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: {
    ...product, ...model, product_id: model.id, parent: family, ancestors: [family],
    children: [version], siblings: [{ id: 4, name: "Aster 15" }], documents: [],
  } });
  vi.mocked(axios.patch).mockResolvedValue({ data: {} });
  renderPage(model.name);
  const detach = await screen.findByRole("button", { name: "Odłącz od rodziny" });
  expect(within(screen.getByRole("navigation", { name: "Ścieżka produktu" }))
    .getByRole("link", { name: family.name }).getAttribute("href")).toBe("/products/Aster");
  expect(screen.getByRole("link", { name: version.name })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Aster 15" })).toBeTruthy();
  expect(screen.queryByText(/w dokumencie oznacza/)).toBeNull();
  fireEvent.click(detach);
  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith(
    "/products/2", { parent_id: null }, { headers: { "x-api-key": "test-key" } },
  ));
});

it("registers an unregistered parent and product when setting the family by name", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: product });
  vi.mocked(axios.post).mockResolvedValueOnce({ data: { product: { id: 7, name: "Satelity" } } })
    .mockResolvedValueOnce({ data: { product: { id: 8, name: "Starlink", parent_id: 7 } } });
  renderPage();
  fireEvent.change(await screen.findByLabelText("Nazwa produktu nadrzędnego"), { target: { value: "Satelity" } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz rodzinę" }));
  await waitFor(() => expect(axios.post).toHaveBeenNthCalledWith(
    2, "/products", { name: "Starlink", parent_id: 7 }, { headers: { "x-api-key": "test-key" } },
  ));
});

it("adds a child to the current registry product", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { ...product, name: family.name, product_id: family.id } });
  vi.mocked(axios.post).mockResolvedValue({ data: { product: { ...model, parent_id: family.id } } });
  renderPage(family.name);
  fireEvent.change(await screen.findByLabelText("Nazwa modelu"), { target: { value: model.name } });
  fireEvent.click(screen.getByRole("button", { name: "Dodaj model" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith(
    "/products", { name: model.name, parent_id: 1 }, { headers: { "x-api-key": "test-key" } },
  ));
});

it("points to the skill that writes the description", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: product });
  renderPage();
  await screen.findByRole("heading", { name: /Starlink/ });
  fireEvent.click(screen.getByRole("button", { name: /Skill \/lenie-product-enrich/ }));
  expect(screen.getByText("/lenie-product-enrich /products/Starlink")).toBeTruthy();
});

it("saves the description for the whole product", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: product });
  vi.mocked(axios.put).mockResolvedValue({ data: { description: "Satelitarny internet SpaceX." } });
  renderPage();
  fireEvent.click(await screen.findByRole("button", { name: "Dodaj opis" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Opis produktu" }), { target: { value: "Satelitarny internet SpaceX." } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));
  await waitFor(() => expect(axios.put).toHaveBeenCalledWith("/entity_product/description",
    { name: "Starlink", description: "Satelitarny internet SpaceX." }, { headers: { "x-api-key": "test-key" } }));
  expect(await screen.findByText("Satelitarny internet SpaceX.")).toBeTruthy();
});

it("reports a missing product", async () => {
  vi.mocked(axios.get).mockRejectedValue({ response: { data: { message: "Nie znaleziono produktu." } } });
  renderPage();
  expect((await screen.findByRole("alert")).textContent).toContain("Nie znaleziono produktu.");
});
