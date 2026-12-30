import axios from "axios";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import EntitiesPanel from "./entitiesPanel";
import { groupByCountry, seatShortName, withoutCountrySuffix } from "../../utils/organizationCountry";

vi.mock("axios");
beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

const uk = { slug: "wielka-brytania", name_pl: "Wielka Brytania" };
const usa = { slug: "stany-zjednoczone", name_pl: "Stany Zjednoczone" };
const china = { slug: "chiny", name_pl: "Chiny" };
const org = (id: number, text: string, extra: object = {}) =>
  ({ id, text, count: 1, organization_id: 100 + id, ...extra });
const organizations = [
  org(1, "MI5", { organization_countries: [uk] }),
  org(2, "Izba Gmin", { organization_countries: [uk] }),
  org(3, "Rząd (Chiny)", { organization_countries: [china] }),
  org(4, "FBI", { organization_countries: [usa] }),
  org(5, "Interpol", { organization_type: "international_org", organization_countries: [{ slug: "francja", name_pl: "Francja" }] }),
  org(6, "telegram"),
  org(7, "Państwa Zachodu", { organization_type: "state_bloc" }),
];

const mockEntities = (orgName: object[]) => vi.mocked(axios.get).mockImplementation(async (url) => {
  if (url.endsWith("/countries")) return { data: { countries: [{ id: 9, country_slug: "chiny", name_pl: "Chiny", relation: "based_in" }] } };
  if (url.endsWith("enrichment_job")) return { data: { job: null } };
  return { data: { entities: { persName: [], orgName, geogName: [], placeName: [] } } };
});
const renderPanel = () => render(<MemoryRouter><EntitiesPanel docId={11365} /></MemoryRouter>);

it("orders countries by size, then international and unknown", () => {
  expect(groupByCountry<object>(organizations).map((group) => group.label))
    .toEqual(["Wielka Brytania", "Chiny", "Stany Zjednoczone", "Międzynarodowe", "Bloki państw", "Kraj nieznany"]);
});

it("hides a suffix only when it names the organization's own country", () => {
  expect(withoutCountrySuffix("Rada (USA)", { organization_countries: [usa] })).toBe("Rada");
  expect(withoutCountrySuffix("Rząd (Chiny)", { organization_countries: [uk] })).toBe("Rząd (Chiny)");
  expect(withoutCountrySuffix("Rząd (Chiny)", {})).toBe("Rząd (Chiny)");
  expect(seatShortName({ organization_countries: [uk] })).toBe("UK");
  expect(seatShortName({ organization_countries: [china] })).toBe("Chiny");
});

it("groups many organizations under country headers and can be switched off", async () => {
  mockEntities(organizations);
  renderPanel();
  const china_ = await screen.findByRole("group", { name: "Chiny" });
  expect(within(china_).getByRole("button", { name: "Rząd" })).toBeTruthy();
  expect(within(screen.getByRole("group", { name: "Wielka Brytania" })).getByRole("button", { name: "MI5" })).toBeTruthy();
  expect(within(screen.getByRole("group", { name: "Międzynarodowe" })).getByRole("button", { name: "Interpol" })).toBeTruthy();
  expect(within(screen.getByRole("group", { name: "Bloki państw" })).getByRole("button", { name: "Państwa Zachodu" })).toBeTruthy();
  expect(within(screen.getByRole("group", { name: "Kraj nieznany" })).getByRole("button", { name: "telegram" })).toBeTruthy();

  fireEvent.click(screen.getByRole("checkbox", { name: "grupuj po kraju" }));
  expect(screen.queryByRole("group", { name: "Chiny" })).toBeNull();
  expect(screen.getByRole("button", { name: "MI5" }).parentElement?.textContent).toContain("· UK");
});

it("keeps a short list plain, with the country next to the name", async () => {
  mockEntities(organizations.slice(0, 5));
  renderPanel();
  expect((await screen.findByRole("button", { name: "MI5" })).parentElement?.textContent).toContain("· UK");
  expect(screen.queryByRole("checkbox", { name: "grupuj po kraju" })).toBeNull();
});

it("replaces the headquarters country from the chip menu", async () => {
  mockEntities([organizations[2]]);
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
  vi.mocked(axios.delete).mockResolvedValue({ data: {} });
  renderPanel();
  fireEvent.click(await screen.findByRole("button", { name: "Rząd" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Kraj siedziby…" }));
  const form = screen.getByRole("form", { name: "Kraj siedziby: Rząd (Chiny)" });
  const select = within(form).getByRole("combobox") as HTMLSelectElement;
  await waitFor(() => expect(select.value).toBe("chiny"));
  fireEvent.change(select, { target: { value: "polska" } });
  fireEvent.click(within(form).getByRole("button", { name: "Zapisz" }));

  await waitFor(() => expect(axios.delete).toHaveBeenCalledWith(
    expect.stringContaining("/organizations/103/countries/9"), expect.anything()));
  expect(axios.post).toHaveBeenCalledWith(expect.stringContaining("/organizations/103/countries"),
    { country_slug: "polska", relation: "based_in" }, expect.anything());
});


it("offers a headquarters proposal with the source quote and saves only after confirmation", async () => {
  const name = "Agencja Obrony Psychologicznej";
  const quote = "szwedzkiej Agencji Obrony Psychologicznej";
  mockEntities([org(8, name)]);
  vi.mocked(axios.get).mockImplementationOnce(async () => ({
    data: { entities: { persName: [], orgName: [org(8, name)], geogName: [], placeName: [] } },
  }));
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
  vi.mocked(axios.post).mockClear();
  renderPanel();
  fireEvent.click(await screen.findByRole("button", { name }));
  vi.mocked(axios.get).mockImplementationOnce(async () => ({
    data: { countries: [], seat_suggestions: [{ country_slug: "szwecja", name_pl: "Szwecja", quote, document_id: 11423 }] },
  }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Kraj siedziby…" }));
  const form = screen.getByRole("form", { name: `Kraj siedziby: ${name}` });
  fireEvent.click(await within(form).findByRole("button", { name: "Wybierz Szwecja" }));
  expect(within(form).getByText(quote)).toBeTruthy();
  expect(within(form).getByRole("link", { name: /Dokument #11423/ }).getAttribute("href")).toBe("/read/11423");
  expect(axios.post).not.toHaveBeenCalled();
  fireEvent.click(within(form).getByRole("button", { name: "Zapisz" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith(
    expect.stringContaining("/organizations/108/countries"),
    { country_slug: "szwecja", relation: "based_in", note: `Dokument #11423 – „${quote}”` },
    expect.anything(),
  ));
});
