import axios from "axios";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Organizations from "./organizations";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});

const WIKI = "https://pl.wikipedia.org/wiki/NATO";
const detail = {
  status: "success", id: 5, canonical_name: "NATO", organization_type: "organizacja międzynarodowa",
  description: "Sojusz wojskowy", headquarters_address: null, latitude: null, longitude: null, website: "https://www.nato.int",
  links: [{ url: WIKI, label: "Wikipedia" }, { url: "https://www.nato.int/cps", label: "" }],
  obsidian_note_path: null, primary_note_document_id: null, aliases: [], document_count: 0, ambiguous_with: [], note: null,
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(axios.get).mockImplementation(async (url: string) => {
    if (url.endsWith("/organizations/5")) return { data: detail };
    if (url.endsWith("/documents")) return { data: { documents: [] } };
    if (url.endsWith("/related")) return { data: { persons: [], places: [] } };
    if (url.endsWith("/countries")) return { data: { countries: [], suggestions: [] } };
    return { data: { entries: [], total: 0 } };
  });
});
afterEach(cleanup);

const open = () => render(
  <MemoryRouter initialEntries={["/organizations/5"]}>
    <Routes><Route path="/organizations/:id" element={<Organizations />} /></Routes>
  </MemoryRouter>,
);

it("shows the organization's external links, labelled by host when no label is stored", async () => {
  open();
  const links = await screen.findByTestId("organization-links");

  const anchors = Array.from(links.querySelectorAll("a"));
  expect(anchors.map((a) => a.getAttribute("href"))).toEqual([WIKI, "https://www.nato.int/cps"]);
  expect(anchors[0].textContent).toBe("Wikipedia");
  expect(anchors[1].textContent).toContain("nato.int");
  expect(anchors.every((a) => a.getAttribute("rel") === "noopener noreferrer")).toBe(true);
});

it("edits the links and sends only filled rows, trimmed, to PATCH /organizations/:id", async () => {
  vi.mocked(axios.patch).mockResolvedValue({ data: { ...detail, links: [{ url: "https://www.nato.int/cps", label: "Strona" }] } });
  open();
  await screen.findByTestId("organization-links");
  fireEvent.click(screen.getByRole("button", { name: /Edytuj/ }));

  // remove the Wikipedia row, label the second one, add an empty row that must be dropped
  fireEvent.click(screen.getAllByRole("button", { name: "Usuń link" })[0]);
  fireEvent.change(screen.getByLabelText("Etykieta linku 1"), { target: { value: " Strona " } });
  fireEvent.click(screen.getByRole("button", { name: "+ Dodaj link" }));
  fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));

  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("/organizations/5",
    expect.objectContaining({ links: [{ url: "https://www.nato.int/cps", label: "Strona" }] }),
    expect.any(Object)));
  expect(await screen.findByText("Zapisano zmiany.")).toBeTruthy();
  const anchors = Array.from((await screen.findByTestId("organization-links")).querySelectorAll("a"));
  expect(anchors.map((a) => a.textContent)).toEqual(["Strona"]);
});

const typesResponse = {
  status: "success", untyped_count: 7,
  types: [
    { code: "country", label: "Państwo", description: null, sort_order: 10, organization_count: 3 },
    { code: "special_unit", label: "Jednostka specjalna", description: "SSO, Prymary", sort_order: 36, organization_count: 1 },
    { code: "military", label: "military", description: null, sort_order: 500, organization_count: 2 },
  ],
};

const withTypes = () => {
  const base = vi.mocked(axios.get).getMockImplementation()!;
  vi.mocked(axios.get).mockImplementation(async (url: string, ...rest: any[]) =>
    url.endsWith("/organization_types") ? { data: typesResponse } : base(url, ...rest));
};

it("edits the type through the dictionary and sends its code", async () => {
  withTypes();
  vi.mocked(axios.patch).mockResolvedValue({ data: { ...detail, organization_type: "special_unit" } });
  open();
  await screen.findByTestId("organization-links");
  fireEvent.click(screen.getByRole("button", { name: /Edytuj/ }));

  const select = await screen.findByLabelText("Typ organizacji") as HTMLSelectElement;
  const labels = Array.from(select.options).map((o) => o.textContent);
  // the old free-text value stays visible instead of being dropped silently
  expect(labels).toContain("organizacja międzynarodowa (spoza słownika)");
  await waitFor(() => expect(Array.from(select.options).map((o) => o.textContent)).toContain("Jednostka specjalna"));
  fireEvent.change(select, { target: { value: "special_unit" } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));

  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("/organizations/5",
    expect.objectContaining({ organization_type: "special_unit" }), expect.any(Object)));
});

it("lists the types with counts and merges one type into another", async () => {
  withTypes();
  vi.mocked(axios.post).mockResolvedValue({ data: { status: "success", moved: 2 } });
  render(
    <MemoryRouter initialEntries={["/organizations"]}>
      <Routes><Route path="/organizations" element={<Organizations />} /></Routes>
    </MemoryRouter>,
  );
  const manager = await screen.findByTestId("organization-types");
  await waitFor(() => expect(manager.textContent).toContain("Jednostka specjalna"));
  expect(manager.textContent).toContain("Bez typu");

  const row = screen.getByText("military", { selector: "code" }).closest("tr") as HTMLElement;
  fireEvent.click(Array.from(row.querySelectorAll("button")).find((b) => b.textContent === "Scal z…")!);
  fireEvent.change(screen.getByLabelText("Scal military z"), { target: { value: "special_unit" } });
  fireEvent.click(Array.from(row.querySelectorAll("button")).find((b) => b.textContent?.startsWith("Scal ("))!);

  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("/organization_types/military/merge",
    { target: "special_unit" }, expect.any(Object)));
  // the country type can be neither merged nor deleted
  const countryRow = screen.getByText("country", { selector: "code" }).closest("tr") as HTMLElement;
  expect(Array.from(countryRow.querySelectorAll("button")).map((b) => b.textContent)).not.toContain("Scal z…");
});
