import { describe, expect, it } from "vitest";
import { attributionBadge, attributionLabel } from "./sourceAttribution";

describe("attributionBadge", () => {
  it("draws nothing when the source is not marked or not evaluated", () => {
    expect(attributionBadge(null)).toBeNull();
    expect(attributionBadge(undefined)).toBeNull();
    expect(attributionBadge("unspecified", { anonymous: 0 })).toBeNull();
    expect(attributionBadge("invented")).toBeNull();
  });

  it("marks an anonymous source with the mention count and a breakdown", () => {
    const badge = attributionBadge("anonymous", { anonymous: 5, official: 1 }, "rule");

    expect(badge?.text).toBe("🕵 anonimowe ×5");
    expect(badge?.title).toContain("anonimowe: 5, oficjalne: 1");
    expect(badge?.title).toContain("wykryte regułą");
  });

  it("omits the count for a single mention and says who decided", () => {
    expect(attributionBadge("official", { official: 1 }, "manual")?.text).toBe("🏛 oficjalne");
    expect(attributionBadge("official", { official: 1 }, "manual")?.title).toContain("ustawione ręcznie");
    expect(attributionBadge("leaked_document", { leaked_document: 2 }, "llm")?.title).toContain("ocena modelu");
  });

  it("marks original reporting whose basis the text does not disclose", () => {
    expect(attributionBadge("unspecified", {}, "rule", "original_reporting")?.text)
      .toBe("🔎 ustalenia własne, podstawa nieujawniona");
    expect(attributionBadge("anonymous", { anonymous: 1 }, "rule", "original_reporting")?.text).toBe("🕵 anonimowe");
    expect(attributionBadge("unspecified", {}, "rule", "cited")).toBeNull();
  });

  it("labels the values for the edit form", () => {
    expect(attributionLabel("anonymous")).toBe("anonimowe");
    expect(attributionLabel("unspecified")).toBe("nie ustalono");
    expect(attributionLabel(null)).toBe("nie ustalono");
  });
});
