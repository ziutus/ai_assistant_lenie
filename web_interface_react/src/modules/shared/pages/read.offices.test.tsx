import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { buildEntityDescriptions, renderMarkdown } from "./read";
import type { OfficeMention } from "../components/OfficesPanel/officesPanel";
import { splitByEntities } from "../utils/entityHighlight";

afterEach(cleanup);
const row: OfficeMention = { id: 1, chapter_position: 0, phrase: "premier Norwegii", anchor_quote: "To premier Norwegii.",
  office_code: "premier", person_id: null, person_name: "Jan Test", wikidata_qid: "Q1", evidence: "rok 1945 w zdaniu",
  manual_year: null, status: "proposed", candidates: [] };
function show(offices: OfficeMention[]) {
  const described = buildEntityDescriptions([], [], [], null, null, offices);
  described.terms.push("Norwegii"); described.descriptionByTerm.set("norwegii", "Kraj");
  render(<MemoryRouter><div>{renderMarkdown("To premier Norwegii.", [], undefined, undefined, undefined,
    undefined, undefined, undefined, described)}</div></MemoryRouter>);
}
describe("office tooltips", () => {
  it("gives the whole office phrase precedence over an inner entity", () => {
    show([row]);
    expect(screen.getByTitle("Jan Test — premier Norwegii; rok 1945 w zdaniu (przypuszczenie)").textContent).toBe("premier Norwegii");
    expect(screen.queryByTitle("Kraj")).toBeNull();
  });
  it("shows ambiguous candidates and excludes rejected mentions", () => {
    show([{ ...row, person_name: null, candidates: [
      { name: "A", qid: "Q1", start: null, end: null, person_id: null },
      { name: "B", qid: "Q2", start: null, end: null, person_id: null },
    ] }]);
    expect(screen.getByTitle(/A lub B/)).toBeTruthy();
    cleanup(); show([{ ...row, status: "rejected" }]);
    expect(screen.queryByTitle(/Jan Test/)).toBeNull();
    expect(screen.getByTitle("Kraj")).toBeTruthy();
  });
  it("does not apply another sentence's historical person", () => {
    show([{ ...row, anchor_quote: "W 1900 premier Norwegii mówił." }]);
    expect(screen.queryByTitle(/Jan Test/)).toBeNull();
  });
  it("NER highlighting keeps the full phrase and country overlap intact", () => {
    const parts = splitByEntities("To premier Norwegii.", [
      { kind: "country", label: "Norwegia", variants: ["Norwegii"] },
      { kind: "office", label: "Jan Test", variants: ["premier Norwegii"] },
    ]);
    expect(parts.filter(p => p.kind)).toEqual([{ text: "premier Norwegii", kind: "office", label: "Jan Test", hint: undefined, substitute: undefined }]);
  });
});

describe("element menu markers", () => {
  it("marks a highlighted fragment so the reader's click handler can open its menu", () => {
    show([row]);
    expect(screen.getByTitle(/Jan Test/).getAttribute("data-element")).toBe("Encja z opisem");
  });
});
