import { describe, expect, it } from "vitest";
import { describeLifeDates, formatLifeDate } from "./lifeDates";

const today = new Date(2026, 11, 22);

describe("life dates", () => {
  it("formats every stored precision", () => {
    expect(formatLifeDate("1937-02-21")).toBe("21 lutego 1937");
    expect(formatLifeDate("1937-02")).toBe("luty 1937");
    expect(formatLifeDate("-0100")).toBe("100 p.n.e.");
  });

  it("counts the age of the living and at death", () => {
    expect(describeLifeDates("1946-12-23", null, today)).toBe("ur. 23 grudnia 1946 (79 lat)");
    expect(describeLifeDates("1937-02-21", "2026-05-01", today)).toBe("ur. 21 lutego 1937 · zm. 1 maja 2026 (89 lat)");
    expect(describeLifeDates("1964", null, today)).toBe("ur. 1964 (ok. 62 lata)");
    expect(describeLifeDates("-0100", "-0044", today)).toBe("ur. 100 p.n.e. · zm. 44 p.n.e. (ok. 56 lat)");
  });

  it("shows no age for a long-dead person without a death date, and nothing without dates", () => {
    expect(describeLifeDates("1810", null, today)).toBe("ur. 1810");
    expect(describeLifeDates(null, "2001", today)).toBe("zm. 2001");
    expect(describeLifeDates(null, null, today)).toBe("");
  });
});
