import React from "react";
import axios from "axios";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import Search from "../pages/search";
import { emptySearchCriteria } from "../utils/searchCriteria";

afterEach(() => vi.restoreAllMocks());

it("filters and toggles sources on the result cards, then sends only the selected articles", async () => {
  vi.spyOn(axios, "get").mockResolvedValue({ data: {
    default_model: "bielik", max_sources: 5, models: [
      { id: "bielik", label: "Bielik" }, { id: "alternative", label: "Model alternatywny" },
    ],
  } });
  const searchResults = [
    { document_id: 11346, title: "Onet", document_type: "webpage", similarity: 1, text: "Onet opisuje Legoland." },
    { document_id: 44, title: "Nagranie o zabawkach", document_type: "youtube", similarity: 0.9,
      text: "Rozmowa o klockach i parkach tematycznych." },
    { document_id: 11345, title: "WP", document_type: "webpage", similarity: 0.874, text: "WP opisuje Legoland." },
    { document_id: 45, title: "Inny artykuł", document_type: "webpage", similarity: 0.68, text: "Słabe dopasowanie." },
    { document_id: 46, title: "Notatka bez oceny", document_type: "obsidian_note", similarity: null },
    { document_id: 47, title: "Dodatkowy artykuł A", document_type: "webpage", similarity: 0.89 },
    { document_id: 48, title: "Dodatkowy artykuł B", document_type: "webpage", similarity: 0.89 },
    { document_id: 49, title: "Dodatkowy artykuł C", document_type: "webpage", similarity: 0.89 },
    { document_id: 50, title: "Dodatkowy artykuł D", document_type: "webpage", similarity: 0.88 },
  ].map(item => ({ ...item, url: `https://example.test/${item.document_id}` }));
  const post = vi.spyOn(axios, "post").mockResolvedValueOnce({ data: {
    search_id: null, fallback_used: false, clarification_required: false,
    interpretation: { ...emptySearchCriteria(), query: "Legoland" },
    results: searchResults,
  } }).mockResolvedValueOnce({ data: {
    model: "alternative",
    paragraphs: [
      { text: "WP wymienia Wielką Brytanię wśród uczestników.", source_ids: [11345] },
      { text: "Onet podaje, że udział nie jest potwierdzony.", source_ids: [11346] },
    ],
    sources: [{ id: 11346, title: "Onet" }, { id: 11345, title: "WP" }],
    skipped_source_ids: [],
  } });
  render(
    <MemoryRouter initialEntries={["/search?q=Co%20wiemy%20o%20operacji%20Legoland%3F"]}>
      <Search />
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Odpowiedz na podstawie wyników" }));
  fireEvent.change(await screen.findByLabelText("Model odpowiedzi"), { target: { value: "alternative" } });
  const threshold = screen.getByRole("spinbutton", { name: "Minimalne dopasowanie źródła (%)" });
  const checkbox = (title: string) => screen.getByRole<HTMLInputElement>("checkbox", { name: `Użyj jako źródła: ${title}` });
  const offTopic = checkbox("Nagranie o zabawkach");
  expect(offTopic.checked).toBe(true);
  expect(offTopic.nextElementSibling).toBe(screen.getByRole("link", { name: "Nagranie o zabawkach" }));
  expect(within(offTopic.closest("article")!).getByText("Rozmowa o klockach i parkach tematycznych.")).toBeTruthy();
  fireEvent.click(offTopic);

  const generate = screen.getByRole<HTMLButtonElement>("button", { name: "Wygeneruj odpowiedź" });
  fireEvent.change(threshold, { target: { value: "101" } });
  expect(generate.disabled).toBe(true);
  fireEvent.change(threshold, { target: { value: "88" } });
  expect(checkbox("WP").disabled).toBe(true);
  expect(checkbox("Inny artykuł").disabled).toBe(true);
  expect(checkbox("Notatka bez oceny").disabled).toBe(true);
  expect(offTopic.checked).toBe(false);
  expect(screen.getByText("Źródła do wysłania 1/5")).toBeTruthy();

  fireEvent.change(threshold, { target: { value: "87" } });
  expect(checkbox("WP").disabled).toBe(false);
  expect(checkbox("WP").checked).toBe(false);
  const selectAll = screen.getByRole<HTMLButtonElement>("button", { name: "Zaznacz wszystkie" });
  const clearAll = screen.getByRole<HTMLButtonElement>("button", { name: "Odznacz wszystkie" });
  fireEvent.click(clearAll);
  expect(screen.getByText("Źródła do wysłania 0/5")).toBeTruthy();
  expect(generate.disabled).toBe(true);

  fireEvent.click(checkbox("Dodatkowy artykuł D"));
  fireEvent.click(selectAll);
  expect(screen.getByText("Źródła do wysłania 5/5")).toBeTruthy();
  expect(checkbox("Dodatkowy artykuł D").checked).toBe(true);
  expect(checkbox("Dodatkowy artykuł C").checked).toBe(false);
  expect(checkbox("Inny artykuł").checked).toBe(false);
  expect(checkbox("Notatka bez oceny").checked).toBe(false);
  expect(selectAll.disabled).toBe(true);

  fireEvent.click(clearAll);
  fireEvent.click(checkbox("Onet"));
  fireEvent.click(checkbox("WP"));
  fireEvent.click(generate);

  const answer = await screen.findByRole("article", { name: "Odpowiedź modelu" });
  expect(post).toHaveBeenCalledWith(expect.stringMatching(/\/search\/answer$/), {
    question: "Co wiemy o operacji Legoland?", model: "alternative", document_ids: [11346, 11345],
  }, expect.anything());
  const wp = within(answer).getByText(/WP wymienia Wielką Brytanię/);
  const onet = within(answer).getByText(/Onet podaje, że udział/);
  expect(within(wp).getByRole("link", { name: "WP" }).getAttribute("href")).toBe("/read/11345");
  expect(within(onet).getByRole("link", { name: "Onet" }).getAttribute("href")).toBe("/read/11346");
});
