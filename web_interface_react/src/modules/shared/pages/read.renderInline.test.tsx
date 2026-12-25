import { describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { buildEntityDescriptions, renderInline, renderMarkdown } from "./read";

const show = (nodes: React.ReactNode) =>
  render(<MemoryRouter><p>{nodes}</p></MemoryRouter>);

describe("renderInline — links", () => {
  it("linkifies a bare https:// URL", () => {
    show(renderInline("zob. https://training.linuxfoundation.org/resources/kubestronaut-program/"));
    const link = screen.getByRole("link");
    expect(link.getAttribute("href")).toBe(
      "https://training.linuxfoundation.org/resources/kubestronaut-program/",
    );
  });

  it("keeps trailing sentence punctuation outside the bare URL link", () => {
    show(renderInline("patrz https://example.com/x."));
    expect(screen.getByRole("link").getAttribute("href")).toBe("https://example.com/x");
    expect(screen.getByRole("link").parentElement?.textContent).toBe("patrz https://example.com/x.");
  });

  it("renders a [label](url) markdown link with the label as text", () => {
    show(renderInline("[dokumentacja](https://example.com/docs)"));
    const link = screen.getByRole("link", { name: "dokumentacja" });
    expect(link.getAttribute("href")).toBe("https://example.com/docs");
  });

  it("still renders a parenthesized (https://…) URL", () => {
    show(renderInline("Good Times (https://example.com/gt)"));
    expect(screen.getByRole("link").getAttribute("href")).toBe("https://example.com/gt");
  });
});

describe("renderInline — nested inline inside bold/italic", () => {
  it("resolves a wikilink wrapped in **bold** instead of showing raw [[ ]]", () => {
    const wikiLinks = new Map<string, number>([["kubestronaut program", 9999]]);
    show(renderInline("wymagany do **[[Kubestronaut Program]]**", undefined, undefined, undefined, wikiLinks));
    const link = screen.getByRole("link", { name: "Kubestronaut Program" });
    expect(link.getAttribute("href")).toBe("/read/9999");
    expect(screen.queryByText(/\[\[/)).toBeNull();
  });

  it("linkifies a bare URL inside *italic*", () => {
    show(renderInline("*zob. https://example.com/i*"));
    expect(screen.getByRole("link").getAttribute("href")).toBe("https://example.com/i");
  });
});

describe("renderMarkdown — single line breaks within a paragraph", () => {
  it("keeps a single \\n as a real line break instead of flattening it to a space", () => {
    const { container } = render(
      <MemoryRouter>
        <div>{renderMarkdown("Pierwsze zdanie.\nDrugie zdanie.", [])}</div>
      </MemoryRouter>,
    );
    const p = container.querySelector("p");
    expect(p?.style.whiteSpace).toBe("pre-line");
    // The underlying text keeps the real newline (only the CSS turns it into
    // a visual break) — collapsing it to " " would defeat pre-line.
    expect(p?.textContent).toBe("Pierwsze zdanie.\nDrugie zdanie.");
    expect(p?.textContent).not.toContain("Pierwsze zdanie. Drugie zdanie.");
  });

  it("still splits a blank line into two separate <p> blocks", () => {
    const { container } = render(
      <MemoryRouter>
        <div>{renderMarkdown("Akapit pierwszy.\n\nAkapit drugi.", [])}</div>
      </MemoryRouter>,
    );
    expect(container.querySelectorAll("p")).toHaveLength(2);
  });

  it("splits a heading out of the preceding paragraph even with no blank line before it", () => {
    const { container } = render(
      <MemoryRouter>
        <div>{renderMarkdown("Troubleshoot services and networking\n### Workloads & Scheduling 15%", [])}</div>
      </MemoryRouter>,
    );
    const h4 = container.querySelector("h4");
    expect(h4?.textContent).toBe("Workloads & Scheduling 15%");
    const p = container.querySelector("p");
    expect(p?.textContent).toBe("Troubleshoot services and networking");
  });
});

describe("renderMarkdown — channel glossary", () => {
  const described = {
    terms: [], descriptionByTerm: new Map<string, string>(),
    glossary: {
      terms: ["Rzymianie"],
      byTerm: new Map([["rzymianie", { canonical: "Żydzi", hint: "Ze słownika kanału „X”: w tekście stoi „Rzymianie”, czytane jako „Żydzi”." }]]),
    },
  };

  it("shows the glossary name in its own mark with a tooltip naming the original", () => {
    const { container } = render(
      <MemoryRouter><div>{renderMarkdown("Wtedy Rzymianie przyszli.", [], undefined, undefined, null,
        undefined, undefined, undefined, described)}</div></MemoryRouter>);
    const mark = container.querySelector("mark.glossary-substitution") as HTMLElement;
    expect(mark.textContent).toBe("Żydzi");
    expect(mark.title).toContain("w tekście stoi „Rzymianie”");
    expect(container.textContent).toBe("Wtedy Żydzi przyszli.");
  });

  it("leaves the text alone without a glossary", () => {
    const { container } = render(
      <MemoryRouter><div>{renderMarkdown("Wtedy Rzymianie przyszli.", [])}</div></MemoryRouter>);
    expect(container.textContent).toBe("Wtedy Rzymianie przyszli.");
  });
});

describe("renderMarkdown — heading not sharing a blank line with the text below", () => {
  it("keeps a follow-on line out of the <h_> and renders it as its own block", () => {
    const { container } = render(
      <MemoryRouter>
        <div>{renderMarkdown("## Płatne szkolenia\nhttps://learn.kodekloud.com/x", [])}</div>
      </MemoryRouter>,
    );
    const h = container.querySelector("h3");
    expect(h?.textContent).toBe("Płatne szkolenia");
    expect(h?.querySelector("a")).toBeNull();
    const link = screen.getByRole("link");
    expect(link.getAttribute("href")).toBe("https://learn.kodekloud.com/x");
    expect(h?.contains(link)).toBe(false);
  });
});

describe("renderMarkdown — entities shown in the text", () => {
  const colored = {
    terms: ["Frontu Ludowego"],
    byTerm: new Map([["frontu ludowego", { kind: "orgName" as const, title: "Front Ludowy (Organizacje) — Koalicja" }]]),
  };
  const show_ = (highlight?: string[]) => render(
    <MemoryRouter>
      <div>{renderMarkdown("Mianem Frontu Ludowego.", [], undefined, highlight, null,
        undefined, undefined, undefined, { terms: [], descriptionByTerm: new Map(), colored })}</div>
    </MemoryRouter>);

  it("colours a mention by entity type with its description as the tooltip", () => {
    const { container } = show_();
    const mark = container.querySelector("mark.entity-colored");
    expect(mark?.textContent).toBe("Frontu Ludowego");
    expect(mark?.getAttribute("title")).toBe("Front Ludowy (Organizacje) — Koalicja");
  });

  it("lets the chosen chip highlight win over the type colour and keeps the tooltip", () => {
    const { container } = show_(["Frontu Ludowego"]);
    expect(container.querySelector("mark.entity-colored")).toBeNull();
    expect(container.querySelector("mark.entity-highlight")?.getAttribute("title"))
      .toBe("Front Ludowy (Organizacje) — Koalicja");
  });
});

describe("renderMarkdown — dated events shown in the text", () => {
  const colored = {
    terms: ["Frontu Ludowego"],
    byTerm: new Map([["frontu ludowego", { kind: "orgName" as const, title: "Front Ludowy (Organizacje)" }]]),
  };
  const text = "Wstęp bez daty. W 1936 roku do władzy doszło po zwycięstwie Frontu Ludowego. Koniec.";
  const show_ = (datedEvents?: { quote: string; title: string }[]) => render(
    <MemoryRouter>
      <div>{renderMarkdown(text, [], undefined, undefined, null,
        undefined, undefined, undefined, { terms: [], descriptionByTerm: new Map(), colored, datedEvents })}</div>
    </MemoryRouter>);

  it("backs the quoted passage and keeps the entity mark inside it", () => {
    const { container } = show_([{ quote: "W 1936 roku do władzy doszło po zwycięstwie Frontu Ludowego.", title: "1936 — Wybory" }]);
    const backed = container.querySelector("[data-dated-event]") as HTMLElement;
    expect(backed.textContent).toBe("W 1936 roku do władzy doszło po zwycięstwie Frontu Ludowego.");
    expect(backed.getAttribute("title")).toBe("Wydarzenie z datą: 1936 — Wybory");
    expect(backed.querySelector("mark.entity-colored")?.textContent).toBe("Frontu Ludowego");
    // Text outside the quote stays plain.
    expect(container.textContent).toContain("Wstęp bez daty.");
    expect(container.querySelectorAll("[data-dated-event]")).toHaveLength(1);
  });

  it("draws nothing without proposals or when the quote is not in the paragraph", () => {
    expect(show_().container.querySelector("[data-dated-event]")).toBeNull();
    cleanup();
    expect(show_([{ quote: "tego cytatu tu nie ma", title: "x" }]).container.querySelector("[data-dated-event]")).toBeNull();
  });
});

describe("renderMarkdown — marks inside bold", () => {
  it("keeps a bold list item bold when countries in it are marked", () => {
    cleanup();
    const described = {
      terms: [], descriptionByTerm: new Map(),
      countryNotes: new Map([["belgii", { id: 1, name: "Belgia" }]]),
    };
    const { container } = render(<MemoryRouter><div>{renderMarkdown(
      "* **Porozumienie podpisał premier Belgii.**", [], undefined, [], undefined, undefined, undefined, undefined, described,
    )}</div></MemoryRouter>);
    expect(container.textContent).not.toContain("**");
    expect(container.querySelector("li strong [data-country-note]")?.textContent).toBe("Belgii");
  });
});

describe("buildEntityDescriptions — highlight terms", () => {
  it("matches the entity name besides its stored variants", () => {
    const item = { id: 1, text: "NATO", count: 2, variants: ["Sojuszu"], organization_description: "Sojusz" };
    expect(buildEntityDescriptions([], [item as any], []).terms).toEqual(["NATO", "Sojuszu"]);
  });
});

describe("renderMarkdown — office and holder", () => {
  it("marks the office together with the name, keeping the country note", () => {
    cleanup();
    const described = {
      terms: [], descriptionByTerm: new Map(),
      countryNotes: new Map([["francji", { id: 1, name: "Francja" }]]),
      colored: { terms: ["Emmanuel Macron"], byTerm: new Map([["emmanuel macron", { kind: "persName" as const, title: "Macron" }]]) },
      offices: [{ phrase: "prezydent Francji", anchor_quote: "Mówi prezydent Francji Emmanuel Macron.",
        status: "confirmed", person_name: "Emmanuel Macron", candidates: [], evidence: "" } as any],
    };
    const { container } = render(<MemoryRouter><div>{renderMarkdown(
      "**Mówi prezydent Francji Emmanuel Macron.**", [], undefined, [], undefined, undefined, undefined, undefined, described,
    )}</div></MemoryRouter>);
    const marks = [...container.querySelectorAll("mark")].map(mark => mark.textContent);
    expect(marks).toEqual(["prezydent Francji Emmanuel Macron"]);
    expect(container.querySelector("mark [data-country-note]")?.textContent).toBe("Francji");
    expect(container.textContent).not.toContain("**");
  });
});
