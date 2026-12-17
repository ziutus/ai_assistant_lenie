import React from "react";
import axios from "axios";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { SearchAnswerPanel } from "./SearchAnswerPanel";

afterEach(() => vi.restoreAllMocks());

it("sends the selected model and both Legoland articles, then renders their distinct citations", async () => {
  vi.spyOn(axios, "get").mockResolvedValue({ data: {
    default_model: "bielik", max_sources: 5, models: [
      { id: "bielik", label: "Bielik" }, { id: "alternative", label: "Model alternatywny" },
    ],
  } });
  const post = vi.spyOn(axios, "post").mockResolvedValue({ data: {
    model: "alternative",
    paragraphs: [
      { text: "WP wymienia Wielką Brytanię wśród uczestników.", source_ids: [11345] },
      { text: "Onet podaje, że udział nie jest potwierdzony.", source_ids: [11346] },
    ],
    sources: [{ id: 11346, title: "Onet" }, { id: 11345, title: "WP" }],
    skipped_source_ids: [],
  } });
  render(
    <MemoryRouter>
      <SearchAnswerPanel initialQuestion="Co wiemy o operacji Legoland?"
        sources={[{ id: 11346, title: "Onet" }, { id: 11345, title: "WP" }]} />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Odpowiedz na podstawie wyników" }));
  fireEvent.change(await screen.findByLabelText("Model odpowiedzi"), { target: { value: "alternative" } });
  fireEvent.click(screen.getByRole("button", { name: "Wygeneruj odpowiedź" }));

  const answer = await screen.findByRole("article", { name: "Odpowiedź modelu" });
  expect(post).toHaveBeenCalledWith(expect.stringMatching(/\/search\/answer$/), {
    question: "Co wiemy o operacji Legoland?", model: "alternative", document_ids: [11346, 11345],
  }, expect.anything());
  const wp = within(answer).getByText(/WP wymienia Wielką Brytanię/);
  const onet = within(answer).getByText(/Onet podaje, że udział/);
  expect(within(wp).getByRole("link", { name: "WP" }).getAttribute("href")).toBe("/read/11345");
  expect(within(onet).getByRole("link", { name: "Onet" }).getAttribute("href")).toBe("/read/11346");
});
