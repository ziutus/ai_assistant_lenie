import { describe, expect, it } from "vitest";

import { formatPreciseRange } from "./worldEventCard";

describe("formatPreciseRange", () => {
  it.each([
    ["2026-01-01", "2026-12-31", "year", "2026"],
    ["2014-01-01", "2016-12-31", "year", "2014 – 2016"],
    ["2026-06-01", "2026-08-31", "year", "2026-06-01 – 2026-08-31"],
    ["2026-02-01", "2026-02-28", "month", "2026-02"],
    ["2026-12-01", "2027-02-28", "month", "2026-12 – 2027-02"],
    ["2026-08-12", "2026-08-12", "day", "2026-08-12"],
    ["1801-01-01", "1900-12-31", "century", "1801-01-01 – 1900-12-31"],
    ["2026-01-01", null, "year", "2026"],
  ])("%s..%s (%s) reads %s", (start, end, precision, expected) => {
    expect(formatPreciseRange(start, end, precision)).toBe(expected);
  });
});
