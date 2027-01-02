import { describe, expect, it } from "vitest";
import {
  entityDescription, officePersonEntries, placeWithCountry, sentenceIndexesForQuote, splitByEntities, type HighlightEntry,
} from "./entityHighlight";

describe("officePersonEntries", () => {
  const text = "Prezydent Francji Macron i premier Wielkiej Brytanii Burnham nie rozmawiali.";
  const persons = [
    { label: "Emmanuel Macron", variants: ["Macron"] },
    { label: "Andy Burnham", variants: ["Burnham"] },
  ];
  const entries: HighlightEntry[] = [
    ...officePersonEntries(["Prezydent Francji", "premier Wielkiej Brytanii"], persons),
    { kind: "office", label: "Prezydent Francji", variants: ["Prezydent Francji"] },
    { kind: "persName", label: "Emmanuel Macron", variants: ["Macron"] },
  ];

  it("marks an office phrase and the surname after it as one person mention", () => {
    const marked = splitByEntities(text, entries).filter((segment) => segment.kind);
    expect(marked.map((segment) => segment.text)).toEqual(["Prezydent Francji Macron", "premier Wielkiej Brytanii Burnham"]);
    expect(marked.map((segment) => segment.kind)).toEqual(["persName", "persName"]);
    expect(marked[0].label).toBe("Emmanuel Macron");
  });

  it("keeps the plain office mark when no surname follows", () => {
    const marked = splitByEntities("Prezydent Francji przemawiał.", entries).filter((segment) => segment.kind);
    expect(marked.map((segment) => segment.kind)).toEqual(["office"]);
  });
});

describe("sentenceIndexesForQuote", () => {
  const sentences = ["Wstęp do tematu.", "W 1938 roku podpisano układ w Monachium.", "Potem  wybuchła wojna.", "Koniec."];

  it("finds the one sentence that contains the quote", () => {
    expect(sentenceIndexesForQuote(sentences, "podpisano układ w Monachium")).toEqual([1]);
  });

  it("returns every sentence a quote running across sentences touches", () => {
    expect(sentenceIndexesForQuote(sentences, "w Monachium. Potem wybuchła wojna.")).toEqual([1, 2]);
  });

  it("ignores case and whitespace differences", () => {
    expect(sentenceIndexesForQuote(sentences, "  POTEM wybuchła\nwojna. ")).toEqual([2]);
  });

  it("ignores [linkN] and [imgN] markers in the text and in the quote", () => {
    const marked = ["Wstęp.", "W grudniu 2012 r. Epstein [link3] przyjechał do Oslo [img2].", "Koniec."];
    expect(sentenceIndexesForQuote(marked, "W grudniu 2012 r. Epstein przyjechał do Oslo")).toEqual([1]);
    expect(sentenceIndexesForQuote(marked, "Epstein [link3] przyjechał do Oslo")).toEqual([1]);
  });

  it("returns nothing for a missing or empty quote", () => {
    expect(sentenceIndexesForQuote(sentences, "tego nie ma")).toEqual([]);
    expect(sentenceIndexesForQuote(sentences, "   ")).toEqual([]);
  });
});

const person: HighlightEntry = { kind: "persName", label: "Donald Tusk", variants: ["Donald Tusk", "Tuska"] };
const place: HighlightEntry = { kind: "place", label: "Kijów", variants: ["Kijów", "Kijowa"] };

describe("splitByEntities", () => {
  it("returns the sentence untouched without entries or matches", () => {
    expect(splitByEntities("Zwykłe zdanie.", [])).toEqual([{ text: "Zwykłe zdanie." }]);
    expect(splitByEntities("Zwykłe zdanie.", [person])).toEqual([{ text: "Zwykłe zdanie." }]);
  });

  it("splits around inflected surface forms and keeps the text lossless", () => {
    const text = "Rozmowa Tuska z mieszkańcami Kijowa trwała długo.";
    const segments = splitByEntities(text, [person, place]);
    expect(segments.map(segment => segment.text).join("")).toBe(text);
    expect(segments.filter(segment => segment.kind).map(segment => [segment.text, segment.kind, segment.label])).toEqual([
      ["Tuska", "persName", "Donald Tusk"],
      ["Kijowa", "place", "Kijów"],
    ]);
  });

  it("prefers the longest surface form", () => {
    const segments = splitByEntities("Donald Tusk wrócił.", [
      { kind: "persName", label: "Tusk", variants: ["Tusk"] }, person,
    ]);
    expect(segments[0]).toEqual({ text: "Donald Tusk", kind: "persName", label: "Donald Tusk" });
  });

  it("requires whole tokens, including Polish letters at the edges", () => {
    expect(splitByEntities("Kijówek to inna nazwa.", [place])).toEqual([{ text: "Kijówek to inna nazwa." }]);
    expect(splitByEntities("(Kijów)", [place]).filter(segment => segment.kind)).toHaveLength(1);
  });

  it("matches case-insensitively but a capitalised form needs a capitalised mention", () => {
    const union: HighlightEntry = { kind: "orgName", label: "Unia", variants: ["Unia"] };
    expect(splitByEntities("unia europejska", [union])).toEqual([{ text: "unia europejska" }]);
    expect(splitByEntities("UNIA europejska", [union]).filter(segment => segment.kind)).toHaveLength(1);
  });

  it("escapes regular-expression characters in names", () => {
    const company: HighlightEntry = { kind: "orgName", label: "A+B (SA)", variants: ["A+B (SA)"] };
    expect(splitByEntities("Spółka A+B (SA) ogłosiła.", [company]).filter(segment => segment.kind)).toHaveLength(1);
  });
});

describe("entityDescription", () => {
  it("takes the description from whichever registry holds it", () => {
    expect(entityDescription({ organization_description: "Koalicja" })).toBe("Koalicja");
    expect(entityDescription({ person_description: "Premier" })).toBe("Premier");
    expect(entityDescription({ description: "Szczyt", organization_description: "inne" })).toBe("Szczyt");
    expect(entityDescription({ organization_description: null })).toBeUndefined();
  });

  it("uses the saved biography excerpt only when the short description is blank", () => {
    const item = { person_description: " ", person_long_description_excerpt: "Opis zapisany w rejestrze." };
    expect(entityDescription(item)).toBe("Opis zapisany w rejestrze.");
    expect(entityDescription({ ...item, person_description: "Krótki opis." })).toBe("Krótki opis.");
  });
});

describe("placeWithCountry", () => {
  it("adds the country of a place", () => {
    expect(placeWithCountry("Belgrad", { display_name: "Belgrad, Serbia Centralna, Serbia" })).toBe("Belgrad - Serbia");
    expect(placeWithCountry("Tunbridge Wells", { display_name: "Tunbridge Wells, Anglia, TN1 2BL, Wielka Brytania" }))
      .toBe("Tunbridge Wells - Wielka Brytania");
  });

  it.each([
    ["Serbia", { is_country: true, display_name: "Serbia" }],
    ["Austria", { is_country: true, display_name: "Wiedeń, Austria" }],
    ["indo-Pacyfik", {}],
    ["Morze Czarne", { display_name: "Morze Czarne" }],
  ])("leaves %s alone", (name, item) => {
    expect(placeWithCountry(name, item)).toBe(name);
  });
});
