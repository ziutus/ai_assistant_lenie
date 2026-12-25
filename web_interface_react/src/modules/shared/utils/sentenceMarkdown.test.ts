import { describe, expect, it } from "vitest";
import { layoutSentence, opensBold, splitBold } from "./sentenceMarkdown";

describe("sentence markdown", () => {
  it("keeps every list item on its own line", () => {
    expect(layoutSentence("Info:\n\n* **A.**\n* **B.**")).toBe("Info:\n\n• **A.**\n• **B.**");
  });

  it("joins hard-wrapped lines", () => {
    expect(layoutSentence("jedno\nzdanie")).toBe("jedno zdanie");
  });

  it("carries bold across pieces", () => {
    const first = splitBold("a **b", false);
    expect(first.pieces).toEqual([{ text: "a ", bold: false }, { text: "b", bold: true }]);
    expect(splitBold("c** d", first.bold).pieces).toEqual([{ text: "c", bold: true }, { text: " d", bold: false }]);
    expect(opensBold("a **b")).toBe(true);
  });
});
