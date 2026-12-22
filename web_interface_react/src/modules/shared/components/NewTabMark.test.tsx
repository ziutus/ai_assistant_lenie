import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { isExternalHref, NewTabMark } from "./NewTabMark";

describe("NewTabMark", () => {
  it("tells an external site from a Lenie page", () => {
    expect(isExternalHref("https://pl.wikipedia.org/wiki/Polska")).toBe(true);
    expect(isExternalHref(`${window.location.origin}/ner/1`)).toBe(false);
    expect(isExternalHref("/ner/1?quote=x")).toBe(false);
    expect(isExternalHref("obsidian://open")).toBe(false);
  });

  it("draws ↗ for an external site and ⧉ for a Lenie page, hidden from screen readers", () => {
    const { container, rerender } = render(<NewTabMark to="https://example.com/a" />);
    const mark = () => container.querySelector("[data-new-tab]") as HTMLElement;
    expect(mark().textContent).toContain("↗");
    expect(mark().getAttribute("title")).toBe("Otwiera zewnętrzną stronę w nowej karcie");
    expect(mark().getAttribute("aria-hidden")).toBe("true");
    rerender(<NewTabMark to="/read/5" />);
    expect(mark().textContent).toContain("⧉");
    expect(mark().getAttribute("title")).toBe("Otwiera stronę Lenie w nowej karcie");
  });
});
