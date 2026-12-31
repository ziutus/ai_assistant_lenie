import { describe, expect, it } from "vitest";
import { amountText, ShoppingItem } from "./shoppingList";
import { addDays, mondayOf, weekLabel } from "../utils/week";

const item = (values: Partial<ShoppingItem>): ShoppingItem => ({
  name: "por", category: "warzywa i owoce", grams: null, ml: null, units: [], pieces: [], unquantified: false,
  needs_review: false, optional: false, checked: false, sources: [], ...values,
});

describe("shopping list", () => {
  it("writes weights with piece counts and other units", () => {
    expect(amountText(item({ grams: 450, pieces: [{ unit: "szt", quantity: 3 }], units: [{ unit: "łyżka", quantity: 1.5 }] })))
      .toBe("450 g (ok. 3 szt) + 1,5 łyżka");
    expect(amountText(item({ unquantified: true }))).toBe("do smaku");
  });

  it("starts weeks on Monday", () => {
    expect(mondayOf("2027-01-03")).toBe("2026-12-28");
    expect(mondayOf(null, new Date(2026, 11, 29))).toBe("2026-12-28");
    expect(addDays("2026-12-28", 7)).toBe("2027-01-04");
    expect(weekLabel("2026-12-28")).toBe("28.12 – 03.01.2027");
  });
});
