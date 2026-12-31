import axios from "axios";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import MealPlan from "./mealPlan";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});

const slot = (values: object) => ({
  date: "2027-01-04", meal: "obiad", recipe_id: null, title: null, portions: 1, wege: false, has_wege: false, ...values,
});
const plan = {
  meals: [{ tag: "obiad", label: "Obiad" }],
  slots: [
    slot({ recipe_id: 11, title: "Gulasz z soczewicą", portions: 1.5, wege: true, has_wege: true }),
    slot({ date: "2027-01-05" }),
  ],
};
const recipes = { recipes: [{ id: 11, title: "Gulasz z soczewicą", meals: ["obiad"] }] };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(axios.get).mockImplementation(async (url: string) => ({ data: url.endsWith("/recipes") ? recipes : plan }));
});
afterEach(cleanup);

const open = () => render(<MemoryRouter initialEntries={["/meal-plan?week=2027-01-04"]}><MealPlan /></MemoryRouter>);

it("opens as a plan to read, without editing controls", async () => {
  open();
  expect((await screen.findByRole("link", { name: "Gulasz z soczewicą" })).getAttribute("href")).toBe("/recipes/11");
  expect(screen.getByText("porcje: 1,5, wege")).toBeTruthy();
  expect(screen.getByText("brak przepisu")).toBeTruthy();
  expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
  expect(screen.queryAllByRole("combobox")).toHaveLength(0);
  expect(screen.queryAllByRole("spinbutton")).toHaveLength(0);
  expect(screen.queryByRole("button", { name: "Kopiuj poprzedni tydzień" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Obiad" })).toBeNull();
});

it("shows the editing controls after „Edytuj plan” and hides them again", async () => {
  open();
  await screen.findByRole("link", { name: "Gulasz z soczewicą" });
  fireEvent.click(screen.getByRole("button", { name: /Edytuj plan/ }));
  expect(screen.getAllByRole("combobox", { name: /^Przepis: Obiad/ })).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Kopiuj poprzedni tydzień" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Obiad" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Zakończ edycję/ }));
  expect(screen.queryAllByRole("combobox")).toHaveLength(0);
  expect(screen.getByText("brak przepisu")).toBeTruthy();
});
