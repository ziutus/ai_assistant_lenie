import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import ListItemSearchSimilar from "./utils";

it("shows the lexical score on every card and explains the matched fragment", () => {
  const fragment = "Treść znaleziona przez wyszukiwarkę. ".repeat(20).trim();
  render(
    <>
      <ListItemSearchSimilar query="Legoland" item={{
        id: 13347, document_id: 10149, title: "Turcja", url: "https://example.test/turcja",
        search_match: "semantic", similarity: 0.654864, semantic_similarity: 0.654864, text_score: 0,
        text: "gen",
      }} />
      <ListItemSearchSimilar query="Legoland" item={{
        id: 20, document_id: 11345, title: "Artykuł WP", url: "https://example.test/wp",
        search_match: "hybrid", similarity: 1, semantic_similarity: 0.76, text_score: 1,
        text: fragment, text_original: "Oryginalny zapis fragmentu.",
      }} />
      <ListItemSearchSimilar query="" item={{
        id: null, document_id: 3, title: "Wynik filtra", url: "https://example.test/document",
        search_match: "filters_only", similarity: null,
      }} />
    </>,
  );
  const card = (name: string) => within(screen.getByRole("link", { name }).closest("article")!);
  expect(card("Turcja").getByText("Wynik tekstowy 0%")).toBeTruthy();
  expect(card("Artykuł WP").getByText("Wynik tekstowy 100%")).toBeTruthy();
  expect(card("Wynik filtra").getByText("Wynik tekstowy brak oceny")).toBeTruthy();

  const openDetails = (name: string) => {
    const summary = card(name).getByText("Dlaczego ten wynik?");
    fireEvent.click(summary);
    const details = summary.closest("details")!;
    expect(details.open).toBe(true);
    return within(details);
  };
  const turkey = openDetails("Turcja");
  expect(turkey.getByText("Legoland")).toBeTruthy();
  expect(turkey.getAllByText("65,49%")).toHaveLength(2);
  expect(turkey.getByText("0%")).toBeTruthy();
  expect(turkey.getByText("gen")).toBeTruthy();

  const article = openDetails("Artykuł WP");
  expect(article.getByText(fragment)).toBeTruthy();
  expect(article.getByText("Oryginalny zapis fragmentu.")).toBeTruthy();
  expect(openDetails("Wynik filtra").getByText(/Wyszukiwanie bez frazy/)).toBeTruthy();
});
