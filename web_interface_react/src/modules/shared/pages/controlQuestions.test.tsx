import React from "react";
import axios from "axios";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AuthorizationContext } from "../context/authorizationContext";
import ControlQuestions from "./controlQuestions";

vi.mock("axios");

const questions = [
  { id: 1, section_header: "Jakie ma sojusze?", body: "Opis współpracy", tags: ["sojusze"], source_file: "a.md", position: 0, active: true },
  { id: 2, section_header: "Jaką ma armię?", body: null, tags: [], source_file: "a.md", position: 1, active: false },
  { id: 3, section_header: "Jaki ma ustrój?", body: null, tags: ["ustroj"], source_file: "lenie", position: 0, active: true },
];
const endpoint = "http://api.test/control_questions";
const config = { headers: { "Content-Type": "application/json", "x-api-key": "test-key" } };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(axios.get).mockResolvedValue({ data: { questions, tags: ["sojusze", "ustroj", "wojsko"] } });
});
afterEach(cleanup);

function renderPage() {
  render(
    <AuthorizationContext.Consumer>
      {auth => (
        <AuthorizationContext.Provider value={{ ...auth, apiUrl: "http://api.test", apiKey: "test-key" }}>
          <ControlQuestions />
        </AuthorizationContext.Provider>
      )}
    </AuthorizationContext.Consumer>,
  );
}

it("groups active and inactive questions, filters the list, and offers known tags", async () => {
  renderPage();
  const imported = (await screen.findByRole("heading", { name: "a.md (2)" })).closest("section")!;
  expect(screen.getByRole("heading", { name: "lenie (1)" })).toBeTruthy();
  expect(within(imported).getByText("Jakie ma sojusze?")).toBeTruthy();
  expect(within(imported).getByText("Jaką ma armię?").closest("li")?.textContent).toContain("Nieaktywne");
  expect(screen.getByText("Pytanie bez tagu nigdy nie jest używane w analizie.")).toBeTruthy();
  expect(axios.get).toHaveBeenCalledWith(endpoint, config);

  const tags = screen.getByLabelText("Tagi (oddzielone przecinkami)");
  const list = document.getElementById(tags.getAttribute("list")!);
  expect(list?.querySelector('option[value="wojsko"]')).toBeTruthy();
  fireEvent.change(tags, { target: { value: "sojusze, wo" } });
  expect(list?.querySelector('option[value="sojusze, wojsko"]')).toBeTruthy();

  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "WSPÓŁPRACY" } });
  expect(screen.getByRole("heading", { name: "a.md (1)" })).toBeTruthy();
  expect(screen.queryByText("Jaką ma armię?")).toBeNull();
  expect(screen.queryByRole("heading", { name: "lenie (1)" })).toBeNull();
});

it("adds and edits a question, shows validation errors, then deactivates it", async () => {
  const created = { ...questions[2], id: 4, section_header: "Gdzie podpisano umowę?", tags: ["sojusze"], position: 1 };
  const moved = { ...created, section_header: "Kiedy podpisano umowę?", source_file: "umowy", position: 0 };
  vi.mocked(axios.post).mockResolvedValue({ data: { question: created } });
  vi.mocked(axios.patch)
    .mockRejectedValueOnce({ response: { data: { message: "Tagi mogą mieć najwyżej 255 znaków." } } })
    .mockResolvedValueOnce({ data: { question: moved } })
    .mockResolvedValueOnce({ data: { question: { ...moved, active: false } } });

  renderPage();
  await screen.findByRole("heading", { name: "lenie (1)" });
  fireEvent.change(screen.getByLabelText("Pytanie"), { target: { value: created.section_header } });
  fireEvent.change(screen.getByLabelText("Tagi (oddzielone przecinkami)"), { target: { value: " sojusze, " } });
  fireEvent.click(screen.getByRole("button", { name: "Dodaj pytanie" }));
  const row = (await screen.findByText(created.section_header)).closest("li")!;
  expect(axios.post).toHaveBeenCalledWith(endpoint, {
    section_header: created.section_header, body: null, tags: ["sojusze"], source_file: "lenie",
  }, config);

  fireEvent.click(within(row).getByRole("button", { name: "Edytuj" }));
  fireEvent.change(within(row).getByLabelText("Kategoria"), { target: { value: "umowy" } });
  fireEvent.change(within(row).getByLabelText("Pytanie"), { target: { value: moved.section_header } });
  fireEvent.click(within(row).getByRole("button", { name: "Zapisz" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Tagi mogą mieć najwyżej 255 znaków.");
  fireEvent.click(within(row).getByRole("button", { name: "Zapisz" }));
  await screen.findByRole("heading", { name: "umowy (1)" });
  const movedRow = screen.getByText(moved.section_header).closest("li")!;
  fireEvent.click(within(movedRow).getByRole("button", { name: "Dezaktywuj" }));
  await within(movedRow).findByRole("button", { name: "Aktywuj" });
  expect(axios.patch).toHaveBeenLastCalledWith(`${endpoint}/4`, { active: false }, config);
});
