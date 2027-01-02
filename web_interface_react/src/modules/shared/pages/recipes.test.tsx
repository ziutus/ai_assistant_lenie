import axios from "axios";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Recipes from "./recipes";
import Recipe from "./recipe";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});

const list = {
  total: 2,
  recipes: [
    { id: 11, title: "Gulasz z soczewicą", tags: ["przepis", "obiad", "wege"], servings: "2", meals: ["obiad"], wege: true, ingredient_count: 7, note: null, thumb_url: "http://minio/t11.jpg" },
    { id: 12, title: "Guacamole", tags: ["przepis"], servings: null, meals: [], wege: false, ingredient_count: 4, note: "Książka, s. 62" },
  ],
  meals: [
    { tag: "obiad", label: "Obiad", count: 40 },
    { tag: "kolacja", label: "Kolacja", count: 30 },
  ],
  wege_count: 25,
};
const detail = {
  id: 11, title: "Gulasz z soczewicą", tags: ["przepis"], byline: "Autorka", note: "s. 91", servings: "2", meals: ["obiad"],
  section: null, nutrition: null, notes: ["Gotowy w 20 minut."],
  ingredients: [{ text: "spód", label: true }, { text: "300 g soczewicy", label: false }],
  method: ["Podduś cebulę.", "Dodaj soczewicę."], menu_slots: ["miesiąc I, tydzień 1, obiad"],
  photos: [{ url: "http://minio/11.jpg", thumb_url: "http://minio/t11.jpg", caption: "gulasz" }],
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(axios.get).mockImplementation(async (url: string) => (
    url.endsWith("/recipes/11") ? { data: { recipe: detail } } : { data: list }));
});
afterEach(cleanup);

it("lists recipes with meal counts and sends the filters from the URL", async () => {
  render(<MemoryRouter initialEntries={["/recipes?q=soczewica&meal=obiad&wege=1"]}><Routes><Route path="/recipes" element={<Recipes />} /></Routes></MemoryRouter>);
  expect(await screen.findByRole("link", { name: "Gulasz z soczewicą" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Obiad (40)" })).toBeTruthy();
  expect(document.querySelector('img[src="http://minio/t11.jpg"]')).toBeTruthy();
  expect(screen.getByRole("button", { name: "Z wersją wege (25)" })).toBeTruthy();
  expect(vi.mocked(axios.get)).toHaveBeenCalledWith("/recipes", expect.objectContaining({
    params: { limit: "50", offset: "0", meal: "obiad", wege: "1", q: "soczewica" } }));
});

it("searches when the user submits a query", async () => {
  render(<MemoryRouter initialEntries={["/recipes"]}><Routes><Route path="/recipes" element={<Recipes />} /></Routes></MemoryRouter>);
  await screen.findByRole("link", { name: "Guacamole" });
  fireEvent.change(screen.getByPlaceholderText(/soczewica/), { target: { value: "pęczak" } });
  fireEvent.click(screen.getByRole("button", { name: "Szukaj" }));
  await waitFor(() => expect(vi.mocked(axios.get)).toHaveBeenCalledWith("/recipes", expect.objectContaining({
    params: expect.objectContaining({ q: "pęczak" }) })));
});

it("shows one recipe split into ingredients, method and meal-plan slots", async () => {
  render(<MemoryRouter initialEntries={["/recipes/11"]}><Routes><Route path="/recipes/:id" element={<Recipe />} /></Routes></MemoryRouter>);
  expect(await screen.findByRole("heading", { name: "Gulasz z soczewicą" })).toBeTruthy();
  expect(screen.getByText("300 g soczewicy")).toBeTruthy();
  expect(screen.getByText("Dodaj soczewicę.")).toBeTruthy();
  expect(screen.getByText("miesiąc I, tydzień 1, obiad")).toBeTruthy();
  expect(screen.getByText("Gotowy w 20 minut.")).toBeTruthy();
  expect((screen.getByAltText("gulasz") as HTMLImageElement).src).toBe("http://minio/11.jpg");
});

const olek = { user_id: 2, name: "Olek", liked: false, comment: "za ostre", mine: false };

it("rates a recipe and shows what the others think", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { recipe: { ...detail, ratings: [olek], can_rate: true } } });
  const mine = { user_id: 1, name: "Ala", liked: true, comment: null, mine: true };
  vi.mocked(axios.put).mockResolvedValueOnce({ data: { ratings: [mine, olek] } })
    .mockResolvedValueOnce({ data: { ratings: [{ ...mine, comment: "pyszne" }, olek] } });
  render(<MemoryRouter initialEntries={["/recipes/11"]}><Routes><Route path="/recipes/:id" element={<Recipe />} /></Routes></MemoryRouter>);
  expect(await screen.findByText("👎 Olek nie lubi: za ostre")).toBeTruthy();
  // Content first, the opinion last.
  const rating = screen.getByRole("region", { name: "Oceny przepisu" });
  expect(screen.getByText("Dodaj soczewicę.").compareDocumentPosition(rating) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "👍 Lubię" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "👍 Lubię" }).getAttribute("aria-pressed")).toBe("true"));
  expect(vi.mocked(axios.put)).toHaveBeenLastCalledWith("/recipes/11/rating", { liked: true }, expect.anything());

  fireEvent.change(screen.getByLabelText("Moja opinia i wrażenia"), { target: { value: "pyszne" } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz opinię" }));
  expect(await screen.findByText("Zapisano opinię.")).toBeTruthy();
  expect(vi.mocked(axios.put)).toHaveBeenLastCalledWith("/recipes/11/rating", { comment: "pyszne" }, expect.anything());
});

it("marks ratings on the list and filters by my own", async () => {
  const rated = { ...list, can_rate: true, recipes: [{ ...list.recipes[0], ratings: [{ ...olek, liked: true }] }] };
  vi.mocked(axios.get).mockResolvedValue({ data: rated });
  render(<MemoryRouter initialEntries={["/recipes?rated=liked"]}><Routes><Route path="/recipes" element={<Recipes />} /></Routes></MemoryRouter>);
  expect(await screen.findByText("👍 Olek lubi")).toBeTruthy();
  expect(vi.mocked(axios.get)).toHaveBeenCalledWith("/recipes", expect.objectContaining({
    params: { limit: "50", offset: "0", rated: "liked" } }));
  fireEvent.click(screen.getByRole("button", { name: "Bez „nie lubię”" }));
  await waitFor(() => expect(vi.mocked(axios.get)).toHaveBeenCalledWith("/recipes", expect.objectContaining({
    params: { limit: "50", offset: "0", rated: "not_disliked" } })));
});

const meals = [{ tag: "śniadanie", label: "Śniadanie" }, { tag: "obiad", label: "Obiad" }];
const plan = (slots: unknown[]) => ({ week: "2027-01-04", meals, slots });
const openPlanForm = async (slots: unknown[]) => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2027, 0, 5, 12)); // Tuesday of the week of 2027-01-04
  vi.mocked(axios.get).mockImplementation(async (url: string) => (
    url.endsWith("/recipes/11")
      ? { data: { recipe: { ...detail, tags: ["przepis", "obiad"] } } }
      : { data: plan(slots) }));
  render(<MemoryRouter initialEntries={["/recipes/11"]}><Routes><Route path="/recipes/:id" element={<Recipe />} /></Routes></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: /Dodaj do planu posiłków/ }));
  await screen.findByRole("button", { name: /^pn 04\.01/ });
};
const day = (name: RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;
const put = (body: object) => expect(vi.mocked(axios.put)).toHaveBeenLastCalledWith("/meal_plan/slot", body, expect.anything());

it("shows on which days the meal is planned or missing and adds the recipe with one click", async () => {
  const soup = { date: "2027-01-04", meal: "obiad", recipe_id: 99, title: "Zupa dyniowa" };
  const empty = { date: "2027-01-06", meal: "obiad", recipe_id: null, title: null };
  const added = { date: "2027-01-05", meal: "obiad", recipe_id: 11, title: detail.title };
  vi.mocked(axios.put).mockResolvedValue({ data: plan([soup, added, empty]) });
  await openPlanForm([soup, empty]);
  expect((screen.getByLabelText("Posiłek") as HTMLSelectElement).value).toBe("obiad");
  expect(day(/^pn 04\.01: Zupa dyniowa$/)).toBeTruthy();
  expect(day(/^wt 05\.01 \(dziś\): nie włączone$/)).toBeTruthy();
  expect(day(/^śr 06\.01: brak przepisu$/)).toBeTruthy();

  fireEvent.click(day(/^wt 05\.01/));
  await waitFor(() => expect(day(/^wt 05\.01 \(dziś\): ✓ ten przepis$/).disabled).toBe(false));
  put({ date: "2027-01-05", meal: "obiad", enabled: true, recipe_id: 11, portions: 1, wege: false });

  // A second click takes it off again; the meal was switched off before, so it is switched off.
  fireEvent.click(day(/^wt 05\.01/));
  put({ date: "2027-01-05", meal: "obiad", enabled: false });
  const link = screen.getByRole("link", { name: "Cały plan tygodnia" });
  expect(link.getAttribute("href")).toBe("/meal-plan?week=2027-01-04");
  expect(link.getAttribute("target")).toBe("_blank");
  expect(link.querySelector('[data-new-tab="lenie"]')).toBeTruthy();
  vi.useRealTimers();
});

it("replaces another recipe only after a second click", async () => {
  const soup = { date: "2027-01-04", meal: "obiad", recipe_id: 99, title: "Zupa dyniowa" };
  vi.mocked(axios.put).mockResolvedValue({ data: plan([soup]) });
  await openPlanForm([soup]);
  fireEvent.click(day(/^pn 04\.01/));
  expect(day(/^pn 04\.01: kliknij jeszcze raz, aby zastąpić „Zupa dyniowa”$/)).toBeTruthy();
  expect(vi.mocked(axios.put)).not.toHaveBeenCalled();
  fireEvent.click(day(/^pn 04\.01/));
  put({ date: "2027-01-04", meal: "obiad", enabled: true, recipe_id: 11, portions: 1, wege: false });
  vi.useRealTimers();
});

it("puts the ingredients on the shopping list without choosing a day", async () => {
  vi.mocked(axios.put).mockResolvedValue({ data: { status: "success" } });
  render(<MemoryRouter initialEntries={["/recipes/11"]}><Routes><Route path="/recipes/:id" element={<Recipe />} /></Routes></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: /Dodaj do listy zakupów/ }));
  fireEvent.change(screen.getByLabelText("Porcje"), { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: "Dodaj składniki" }));
  expect(await screen.findByRole("link", { name: "Zobacz listę zakupów" })).toBeTruthy();
  expect(vi.mocked(axios.put)).toHaveBeenLastCalledWith(
    "/shopping_list/dish",
    expect.objectContaining({ recipe_id: 11, portions: 3, wege: false, week: expect.any(String) }),
    expect.anything(),
  );
});
