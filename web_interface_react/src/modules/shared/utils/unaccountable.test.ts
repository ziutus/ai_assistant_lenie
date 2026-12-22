import { describe, expect, it } from "vitest";
import { unaccountableSentences } from "./unaccountable";

describe("unaccountableSentences", () => {
  it.each([
    ["Ewentualna odpowiedzialność karna uległa przedawnieniu.", "przedawnienie"],
    ["Zaznaczyła jednak, że ewentualna odpowiedzialność karna już się przedawniła.", "przedawnienie"],
    ["Zarzutów nie postawiono z powodu przedawnienia.", "przedawnienie"],
    ["Przed sądem chroni go immunitet.", "immunitet"],
    ["Prezydent ułaskawił ministra.", "ułaskawienie lub amnestia"],
    ["Prokuratura umorzyła śledztwo.", "umorzenie"],
    ["Policja usunęła z dokumentacji ochrony rodziny królewskiej zapisy.", "usunięte lub zniszczone dowody"],
  ])("finds %s", (sentence, reason) => {
    expect(unaccountableSentences(sentence)).toEqual([{ sentence, reasons: [reason] }]);
  });

  it("drops Markdown bold and link placeholders from the quote", () => {
    expect(unaccountableSentences("**Sprawa się przedawniła [link0].**")[0].sentence).toBe("Sprawa się przedawniła.");
  });

  it.each([
    "Ta zbrodnia nie uległa przedawnieniu.",
    "Sprawa się jeszcze nie przedawniła.",
    "Chcą zdążyć, zanim czyny się przedawniły.",
    "Okres przedawnienia wynosi pięć lat.",
    "Sejm uchylił mu immunitet.",
    "Bank umorzył część długu.",
    "Prezydent nie ułaskawił ministra.",
  ])("ignores %s", (sentence) => {
    expect(unaccountableSentences(sentence)).toEqual([]);
  });
});
