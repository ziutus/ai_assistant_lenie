import { expect, it } from "vitest";
import { anonymousSourcePhrases, anonymousSourceSentences } from "./anonymousSources";

it.each([
  "Przed nadchodzącymi atakami według jak zwykle anonimowych urzędników.",
  "Dwoje z tych anonimowych urzędników stwierdziło, że porozumienie może zostać sfinalizowane.",
  "Jak twierdzą osoby zaznajomione z rozmowami, dane trafią do NATO.",
  "Powiedział to anonimowy wysoki rangą urzędnik.",
  "Urzędnicy, którzy wypowiadali się anonimowo, mówią co innego.",
  "Rozmówca prosił o anonimowość.",
  "Według dwóch źródeł rozmowy trwają.",
])("finds an unnamed informant: %s", (sentence) => {
  expect(anonymousSourceSentences(sentence)).toEqual([sentence]);
});

it.each([
  "Witam dwóch anonimowych, dwoje właściwie anonimowych darczyńców.",
  "Będzie to nieco bardziej anonimowe i nie wiadomo, kto obsługuje system.",
  "Rzecznik rządu oficjalnie potwierdził rozmowy.",
  "Według źródeł historycznych miasto powstało wcześniej.",
])("ignores a sentence without one: %s", (sentence) => {
  expect(anonymousSourceSentences(sentence)).toEqual([]);
});

it("gives the wording to highlight, not the whole sentence", () => {
  expect(anonymousSourcePhrases("Dwoje z tych anonimowych urzędników stwierdziło to.")).toEqual(["anonimowych urzędników"]);
});

it("finds the unnamed informant cited by the newspaper in document 11345", () => {
  const sentence = "Według jednego ze źródeł gazety Holandia jest prawdopodobnie drugim najważniejszym uczestnikiem sieci.";
  expect(anonymousSourceSentences(sentence)).toEqual([sentence]);
  expect(anonymousSourcePhrases(sentence)).toEqual(["Według jednego ze źródeł gazety"]);
});
