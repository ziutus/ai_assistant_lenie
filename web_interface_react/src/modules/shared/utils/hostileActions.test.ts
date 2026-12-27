import { describe, expect, it } from "vitest";
import { hostileActionLines, hostileActionSummary, type HostileAction } from "./hostileActions";

const action: HostileAction = { actors: ["Rosja"], targets: ["Szwecja"], status: "low_priority", quote: "Zdanie A." };

describe("hostile actions", () => {
  it("shows who does it to whom once, with every sentence", () => {
    expect(hostileActionLines([action, { ...action, quote: "Zdanie B." }]))
      .toEqual([{ text: "Rosja → Szwecja (cel niepriorytetowy)", title: "Zdanie A.\nZdanie B." }]);
    expect(hostileActionLines([{ ...action, targets: [], status: "stated" }])[0].text).toBe("Rosja → cel niepodany");
  });

  it("summarizes what was proposed and stays silent without findings", () => {
    expect(hostileActionSummary([{ ...action, label: "Ataki informacyjne", outcomes: ["proposed"] }]))
      .toContain("Ataki informacyjne: Rosja → Szwecja (cel niepriorytetowy) [nowa propozycja]");
    expect(hostileActionSummary(undefined)).toBe("");
  });
});
